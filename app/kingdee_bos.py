from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any, Callable, Protocol
from uuid import uuid4


StatusCallback = Callable[[dict[str, Any]], None]


def classify_exchange_result(text: str) -> str:
    normalized = str(text or "").strip()
    if not normalized:
        return ""
    failure_markers = ("失败", "错误", "异常", "重复编码", "未成功")
    if any(marker in normalized for marker in failure_markers):
        return "failed"
    success_markers = ("交换完成", "传输完成", "导入完成", "执行完成", "成功导入")
    if any(marker in normalized for marker in success_markers):
        return "success"
    return ""


class KingdeeBosAutomation(Protocol):
    def ensure_launcher(self) -> None: ...

    def login_to_data_exchange(self, login_password: str) -> int: ...

    def execute_material_import_task(self, window_handle: int, *, expected_rows: int = 0) -> dict[str, Any]: ...


def result_wait_timeout(expected_rows: int, *, base_timeout: float = 45.0) -> float:
    rows = max(int(expected_rows or 0), 0)
    if rows <= 0:
        return float(base_timeout)
    return min(270.0, max(float(base_timeout), 30.0 + rows * 3.0))


def run_kingdee_bos_import(
    automation: KingdeeBosAutomation,
    report_status: StatusCallback,
    *,
    expected_rows: int = 0,
    login_password: str = "",
) -> dict[str, Any]:
    def report(status: str, note: str, **extra: Any) -> dict[str, Any]:
        payload = {"status": status, "note": note, **extra}
        report_status(payload)
        return payload

    try:
        report("launching", "正在启动金蝶KIS客户端工具包")
        automation.ensure_launcher()
        report("logging_in", "正在打开并登录BOS数据交换平台")
        window_handle = automation.login_to_data_exchange(login_password)
        report("executing", "正在选择“基础资料”并执行“物料导入”的“执行交换任务”")
        result = automation.execute_material_import_task(window_handle, expected_rows=expected_rows)
        return report(
            result.get("status", "task_executed"),
            result.get("note", "BOS物料导入任务已执行"),
            **{key: value for key, value in result.items() if key not in {"status", "note"}},
        )
    except Exception as exc:
        report("failed", f"金蝶BOS物料导入任务失败：{exc}", verification_required=True)
        raise


class Win32KingdeeBosAutomation:
    TOOLKIT_TITLE = "金蝶KIS客户端工具包"
    DATA_EXCHANGE_TITLE = "数据交换平台"
    LOGIN_TITLE = "金蝶KIS系统登录"
    TASK_RUNNING_TITLE = "正在执行任务"

    def __init__(
        self,
        launcher_exe: Path,
        result_file: Path,
        *,
        login_timeout: float = 300.0,
        result_timeout: float = 45.0,
    ) -> None:
        self.launcher_exe = Path(launcher_exe)
        self.result_file = Path(result_file)
        self.login_timeout = login_timeout
        self.result_timeout = result_timeout

    @staticmethod
    def _win32():
        import win32api
        import win32con
        import win32gui

        return win32api, win32con, win32gui

    def _find_window(self, title: str) -> int | None:
        _, _, win32gui = self._win32()
        matches: list[int] = []

        def collect(hwnd: int, _context: object) -> None:
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd).strip() == title:
                matches.append(hwnd)

        win32gui.EnumWindows(collect, None)
        return matches[-1] if matches else None

    def _activate(self, hwnd: int) -> None:
        _, win32con, win32gui = self._win32()
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.BringWindowToTop(hwnd)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            self._activate_with_thread_input(hwnd)

    def _activate_with_thread_input(self, hwnd: int) -> None:
        """Recover when Windows foreground-lock rules reject SetForegroundWindow."""
        import ctypes

        win32api, _, win32gui = self._win32()
        user32 = ctypes.windll.user32
        foreground = win32gui.GetForegroundWindow()
        current_thread = win32api.GetCurrentThreadId()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        attached = bool(
            foreground_thread
            and foreground_thread != current_thread
            and user32.AttachThreadInput(current_thread, foreground_thread, True)
        )
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(current_thread, foreground_thread, False)

    def _find_data_exchange_or_login_window(self) -> int | None:
        return self._find_window(self.DATA_EXCHANGE_TITLE) or self._find_window(self.LOGIN_TITLE)

    def ensure_launcher(self) -> None:
        data_window = self._find_data_exchange_or_login_window()
        if data_window:
            self._activate(data_window)
            return

        toolkit_window = self._find_window(self.TOOLKIT_TITLE)
        if toolkit_window:
            self._activate(toolkit_window)
            return

        if not self.launcher_exe.is_file():
            raise FileNotFoundError(f"金蝶KIS客户端工具包不存在：{self.launcher_exe}")
        subprocess.Popen(
            [str(self.launcher_exe)],
            cwd=str(self.launcher_exe.parent),
            close_fds=True,
        )

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            toolkit_window = self._find_window(self.TOOLKIT_TITLE)
            if toolkit_window:
                self._activate(toolkit_window)
                return
            time.sleep(0.25)
        raise TimeoutError("金蝶KIS客户端工具包已启动，但未检测到可操作窗口")

    def wait_for_data_exchange(self) -> int:
        deadline = time.monotonic() + self.login_timeout
        while time.monotonic() < deadline:
            window = self._find_window(self.DATA_EXCHANGE_TITLE)
            if window:
                self._activate(window)
                return window
            time.sleep(0.5)
        raise TimeoutError("等待BOS登录超时，请重新点击“金蝶新增物料”后完成登录")

    @staticmethod
    def _control_text(control: Any) -> str:
        try:
            return str(control.window_text() or "").strip()
        except Exception:
            return ""

    def _window_contains_text(self, window: Any, *needles: str) -> bool:
        texts = [self._control_text(control) for control in window.descendants()]
        return any(needle in text for needle in needles for text in texts)

    def _is_exchange_workspace(self, window_handle: int) -> bool:
        _, _, win32gui = self._win32()
        classes: set[str] = set()

        def collect(hwnd: int, _context: object) -> None:
            if win32gui.IsWindowVisible(hwnd):
                classes.add(str(win32gui.GetClassName(hwnd) or ""))

        win32gui.EnumChildWindows(window_handle, collect, None)
        return "TreeView20WndClass" in classes and "ListView20WndClass" in classes

    def _open_data_exchange_via_uia(self) -> None:
        from pywinauto import Desktop

        toolkit_handle = self._find_window(self.TOOLKIT_TITLE)
        if not toolkit_handle:
            raise RuntimeError("未检测到金蝶KIS客户端工具包窗口")
        toolkit = Desktop(backend="uia").window(handle=toolkit_handle)
        candidates = [
            control
            for control in toolkit.descendants()
            if "BOS数据交换平台" in self._control_text(control)
        ]
        if not candidates:
            raise RuntimeError("客户端工具包中未找到“BOS数据交换平台”")
        target = candidates[-1]
        target.scroll_into_view()
        target.click_input(double=True)

    def _open_data_exchange(self) -> None:
        toolkit_handle = self._find_window(self.TOOLKIT_TITLE)
        if not toolkit_handle:
            raise RuntimeError("未检测到金蝶KIS客户端工具包窗口")
        self._activate(toolkit_handle)
        _, _, win32gui = self._win32()
        legacy_toolkit = "ThunderRT6" in str(win32gui.GetClassName(toolkit_handle) or "")
        if not legacy_toolkit:
            try:
                self._open_data_exchange_via_uia()
                return
            except Exception:
                pass

        # The legacy VB6 toolkit does not expose item text through UI Automation.
        self._click_window_point(toolkit_handle, 88, 408)  # 左侧“BOS平台”
        time.sleep(0.5)
        self._click_window_point(toolkit_handle, 370, 263)  # 右侧“BOS数据交换平台”
        time.sleep(0.2)
        self._click_window_point(toolkit_handle, 654, 538)  # “打开”

    def _login_via_uia(self, window_handle: int, login_password: str) -> bool:
        from pywinauto import Desktop

        window = Desktop(backend="uia").window(handle=window_handle)
        if self._window_contains_text(window, "基础资料", "物料导入"):
            return True

        edits = []
        for control in window.descendants(control_type="Edit"):
            try:
                is_password = bool(getattr(control.element_info, "is_password", False))
            except Exception:
                is_password = False
            edits.append((control, is_password))
        if not edits:
            return False
        password_control = next((control for control, password in edits if password), edits[-1][0])
        password_control.set_edit_text(login_password)

        buttons = [
            control
            for control in window.descendants(control_type="Button")
            if self._control_text(control) in {"登录", "确定"}
        ]
        if not buttons:
            return False
        buttons[-1].click_input()
        return True

    def _login_via_legacy_controls(self, window_handle: int, login_password: str) -> None:
        win32api, win32con, win32gui = self._win32()
        textboxes: list[tuple[int, tuple[int, int, int, int]]] = []
        window_left, window_top, window_right, window_bottom = win32gui.GetWindowRect(window_handle)

        def collect(hwnd: int, _context: object) -> None:
            if not win32gui.IsWindowVisible(hwnd):
                return
            if "TextBox" in str(win32gui.GetClassName(hwnd) or ""):
                rect = win32gui.GetWindowRect(hwnd)
                left, top, right, bottom = rect
                if (
                    left >= window_left
                    and top >= window_top
                    and right <= window_right
                    and bottom <= window_bottom
                    and right > left
                    and bottom > top
                ):
                    textboxes.append((hwnd, rect))

        win32gui.EnumChildWindows(window_handle, collect, None)
        if not textboxes:
            raise RuntimeError("BOS登录窗口中未找到可用的密码输入框")
        password_handle = max(textboxes, key=lambda item: item[1][1])[0]
        win32gui.SendMessage(password_handle, win32con.WM_SETTEXT, 0, login_password)
        try:
            win32gui.SetFocus(password_handle)
        except Exception:
            pass
        win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
        win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)

    def login_to_data_exchange(self, login_password: str) -> int:
        if not str(login_password or ""):
            raise ValueError("请输入金蝶BOS登录密码")

        window_handle = self._find_data_exchange_or_login_window()
        if not window_handle:
            self._open_data_exchange()
            deadline = time.monotonic() + min(self.login_timeout, 60.0)
            while time.monotonic() < deadline:
                window_handle = self._find_data_exchange_or_login_window()
                if window_handle:
                    break
                time.sleep(0.25)
        if not window_handle:
            raise TimeoutError("未能打开BOS数据交换平台")

        self._activate(window_handle)
        if self._is_exchange_workspace(window_handle):
            return window_handle
        try:
            login_started = self._login_via_uia(window_handle, str(login_password))
        except Exception:
            login_started = False
        if not login_started:
            self._login_via_legacy_controls(window_handle, str(login_password))
        deadline = time.monotonic() + self.login_timeout
        while time.monotonic() < deadline:
            current_handle = self._find_data_exchange_or_login_window() or window_handle
            if self._is_exchange_workspace(current_handle):
                self._activate(current_handle)
                return current_handle
            try:
                from pywinauto import Desktop

                window = Desktop(backend="uia").window(handle=current_handle)
                if self._window_contains_text(window, "基础资料", "物料导入"):
                    self._activate(current_handle)
                    return current_handle
            except Exception:
                pass
            time.sleep(0.5)
        raise TimeoutError("BOS登录超时，请核对密码或查看金蝶登录提示")

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int, str] | None:
        if not path.is_file():
            return None
        stat = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return stat.st_mtime_ns, stat.st_size, digest

    @staticmethod
    def _export_workbook_ready(path: Path, task_name: str = "") -> bool:
        target = Path(path)
        if not target.is_file() or target.stat().st_size <= 0:
            return False
        try:
            with target.open("rb") as stream:
                header = stream.read(8)
            if header == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or target.suffix.casefold() == ".xls":
                import xlrd

                workbook = xlrd.open_workbook(str(target), on_demand=True)
                try:
                    sheet_names = set(workbook.sheet_names())
                finally:
                    workbook.release_resources()
            elif header.startswith(b"PK") or target.suffix.casefold() == ".xlsx":
                from openpyxl import load_workbook

                workbook = load_workbook(target, read_only=True, data_only=True)
                try:
                    sheet_names = set(workbook.sheetnames)
                finally:
                    workbook.close()
            else:
                return True
            if task_name in {"物料导出", "商品品牌导出"}:
                return {"Page1", "t_Schema"}.issubset(sheet_names)
            return bool(sheet_names)
        except Exception:
            return False

    def _click_window_point(self, hwnd: int, x: int, y: int, *, right: bool = False) -> None:
        win32api, win32con, win32gui = self._win32()
        self._activate(hwnd)
        time.sleep(0.12)
        left, top, _, _ = win32gui.GetWindowRect(hwnd)
        if left <= -10000 or top <= -10000:
            raise RuntimeError("金蝶窗口仍处于最小化状态，无法执行操作")
        win32api.SetCursorPos((left + x, top + y))
        if right:
            win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
        else:
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)

    def _press_key(self, key_code: int) -> None:
        win32api, win32con, _ = self._win32()
        win32api.keybd_event(key_code, 0, 0, 0)
        win32api.keybd_event(key_code, 0, win32con.KEYEVENTF_KEYUP, 0)

    @staticmethod
    def _exchange_uia_windows(window_handle: int, desktop: Any) -> list[Any]:
        import win32gui
        import win32process
        from pywintypes import error as WindowError

        _, process_id = win32process.GetWindowThreadProcessId(window_handle)
        if not process_id:
            return []
        handles: list[int] = []

        def collect(hwnd: int, _context: Any) -> bool:
            try:
                if (win32gui.IsWindowVisible(hwnd)
                        and win32process.GetWindowThreadProcessId(hwnd)[1] == process_id):
                    handles.append(hwnd)
            except WindowError:
                pass
            return True

        win32gui.EnumWindows(collect, None)
        windows = []
        for hwnd in handles:
            try:
                windows.append(desktop.window(handle=hwnd))
            except Exception:
                continue
        return windows

    def _execute_named_task_via_uia(
        self,
        window_handle: int,
        *,
        category_name: str,
        task_name: str,
        desktop: Any = None,
    ) -> bool:
        """Locate one exact saved task and invoke its exchange action."""
        try:
            if desktop is None:
                from pywinauto import Desktop

                desktop = Desktop(backend="uia")
            window = desktop.window(handle=window_handle)
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                category_nodes = [
                    control
                    for control in window.descendants()
                    if self._control_text(control) == category_name
                ]
                if category_nodes:
                    category_nodes[-1].scroll_into_view()
                    category_nodes[-1].click_input()
                    time.sleep(0.35)
                candidates = [
                    control
                    for control in window.descendants()
                    if self._control_text(control) == task_name
                ]
                if candidates:
                    task = candidates[-1]
                    task.scroll_into_view()
                    task.click_input(button="right")
                    time.sleep(0.35)
                    visible_controls = []
                    for menu_window in self._exchange_uia_windows(window_handle, desktop):
                        try:
                            visible_controls.append(menu_window)
                            visible_controls.extend(menu_window.descendants(control_type="MenuItem"))
                        except Exception:
                            continue
                    menu_items = [
                        control
                        for control in visible_controls
                        if self._control_text(control) == "执行交换任务"
                    ]
                    if not menu_items:
                        menu_items = [
                            control
                            for control in visible_controls
                            if self._control_text(control) == "执行任务"
                        ]
                    if menu_items:
                        menu_items[-1].click_input()
                        return True
                time.sleep(0.5)
        except Exception:
            return False
        return False

    def _execute_task_via_uia(self, window_handle: int, *, desktop: Any = None) -> bool:
        return self._execute_named_task_via_uia(
            window_handle,
            category_name="基础资料",
            task_name="物料导入",
            desktop=desktop,
        )

    def _visible_child_handles(self, window_handle: int, class_name: str) -> list[int]:
        _, _, win32gui = self._win32()
        matches: list[int] = []

        def collect(hwnd: int, _context: object) -> None:
            if (
                win32gui.IsWindowVisible(hwnd)
                and str(win32gui.GetClassName(hwnd) or "") == class_name
            ):
                matches.append(hwnd)

        win32gui.EnumChildWindows(window_handle, collect, None)
        return matches

    def _select_legacy_basic_data(self, window_handle: int) -> None:
        win32api, win32con, win32gui = self._win32()
        self._activate(window_handle)
        time.sleep(0.12)
        tree_handles = self._visible_child_handles(window_handle, "TreeView20WndClass")
        if not tree_handles:
            raise RuntimeError("BOS数据交换平台中未找到“基础资料”分类树")
        tree_handle = tree_handles[-1]
        tree_left, tree_top, _, _ = win32gui.GetWindowRect(tree_handle)
        item_height = int(win32gui.SendMessage(tree_handle, 0x111C, 0, 0) or 16)
        win32api.SetCursorPos((tree_left + 80, tree_top + max(item_height, 12)))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.45)

    def _legacy_material_import_point(self, window_handle: int) -> tuple[int, int]:
        return self._legacy_named_task_point(window_handle, "物料导入")

    def _legacy_named_task_point(self, window_handle: int, task_name: str) -> tuple[int, int]:
        from pywinauto import Desktop

        _, _, win32gui = self._win32()
        self._activate(window_handle)
        time.sleep(0.12)
        window_left, window_top, _, _ = win32gui.GetWindowRect(window_handle)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            for list_handle in self._visible_child_handles(window_handle, "ListView20WndClass"):
                try:
                    wrapper = Desktop(backend="win32").window(handle=list_handle).wrapper_object()
                    item = next(
                        (candidate for candidate in wrapper.items() if candidate.text() == task_name),
                        None,
                    )
                    if item is None:
                        continue
                    item_rect = item.rectangle()
                    list_left, list_top, _, _ = win32gui.GetWindowRect(list_handle)
                    return (
                        list_left - window_left + (item_rect.left + item_rect.right) // 2,
                        list_top - window_top + (item_rect.top + item_rect.bottom) // 2,
                    )
                except Exception:
                    continue
            time.sleep(0.25)
        raise RuntimeError(f"BOS任务列表中未找到“{task_name}”任务")

    def _click_legacy_execute_menu_item(self, window_handle: int) -> None:
        win32api, win32con, win32gui = self._win32()
        deadline = time.monotonic() + 3.0
        menu_handle = 0
        while time.monotonic() < deadline and not menu_handle:
            candidates: list[int] = []

            def collect(hwnd: int, _context: object) -> None:
                if (
                    win32gui.IsWindowVisible(hwnd)
                    and str(win32gui.GetClassName(hwnd) or "") == "DDFLT"
                ):
                    candidates.append(hwnd)

            win32gui.EnumWindows(collect, None)
            menu_handle = candidates[-1] if candidates else 0
            if not menu_handle:
                time.sleep(0.1)
        if not menu_handle:
            raise RuntimeError("右键“物料导入”后未出现任务菜单")

        left, top, right, bottom = win32gui.GetWindowRect(menu_handle)
        if right <= left or bottom - top < 30:
            raise RuntimeError("BOS任务菜单尺寸异常")
        win32api.SetCursorPos(((left + right) // 2, bottom - 16))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.35)
        if win32gui.IsWindow(menu_handle) and win32gui.IsWindowVisible(menu_handle):
            raise RuntimeError("未能点击BOS菜单中的“执行交换任务”")

    def _execute_task_via_legacy_controls(self, window_handle: int) -> None:
        self._select_legacy_basic_data(window_handle)
        x, y = self._legacy_material_import_point(window_handle)
        self._click_window_point(window_handle, x, y)
        self._click_window_point(window_handle, x, y, right=True)
        self._click_legacy_execute_menu_item(window_handle)

    def _execute_named_task_via_legacy_controls(
        self,
        window_handle: int,
        category_name: str,
        task_name: str,
    ) -> None:
        if category_name == "基础资料":
            self._select_legacy_basic_data(window_handle)
        else:
            from pywinauto import Desktop

            tree_handles = self._visible_child_handles(window_handle, "TreeView20WndClass")
            if not tree_handles:
                raise RuntimeError(f"BOS数据交换平台中未找到“{category_name}”分类树")
            tree = Desktop(backend="win32").window(handle=tree_handles[-1]).wrapper_object()
            try:
                tree.get_item(category_name).click_input()
            except Exception as exc:
                raise RuntimeError(f"BOS数据交换平台中未找到“{category_name}”分类") from exc
            time.sleep(0.45)
        x, y = self._legacy_named_task_point(window_handle, task_name)
        self._click_window_point(window_handle, x, y)
        self._click_window_point(window_handle, x, y, right=True)
        self._click_legacy_execute_menu_item(window_handle)

    def _trigger_material_import_task(self, window_handle: int) -> str:
        _, _, win32gui = self._win32()
        try:
            legacy_window = "ThunderRT6" in str(win32gui.GetClassName(window_handle) or "")
        except Exception:
            legacy_window = False
        if legacy_window:
            self._execute_task_via_legacy_controls(window_handle)
            return "legacy_named_task"
        if self._execute_task_via_uia(window_handle):
            return "uia_named_task"
        self._execute_task_via_legacy_controls(window_handle)
        return "legacy_named_task"

    def _trigger_named_exchange_task(
        self,
        window_handle: int,
        category_name: str,
        task_name: str,
    ) -> str:
        _, _, win32gui = self._win32()
        try:
            legacy_window = "ThunderRT6" in str(win32gui.GetClassName(window_handle) or "")
        except Exception:
            legacy_window = False
        if legacy_window:
            self._execute_named_task_via_legacy_controls(window_handle, category_name, task_name)
            return "legacy_named_task"
        if self._execute_named_task_via_uia(
            window_handle,
            category_name=category_name,
            task_name=task_name,
        ):
            return "uia_named_task"
        self._execute_named_task_via_legacy_controls(window_handle, category_name, task_name)
        return "legacy_named_task"

    def _read_exchange_completion_via_uia(self, window_handle: int) -> tuple[str, str]:
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            for window in self._exchange_uia_windows(window_handle, desktop):
                texts = [self._control_text(window)]
                try:
                    texts.extend(self._control_text(control) for control in window.descendants())
                except Exception:
                    pass
                message = " ".join(text for text in texts if text)
                result = classify_exchange_result(message)
                if not result:
                    continue
                if result == "success":
                    try:
                        buttons = [
                            control
                            for control in window.descendants(control_type="Button")
                            if self._is_completion_button_text(self._control_text(control))
                        ]
                        if buttons:
                            buttons[-1].click_input()
                    except Exception:
                        pass
                return result, message
        except Exception:
            pass
        return "", ""

    @staticmethod
    def _is_completion_button_text(text: str) -> bool:
        normalized = re.sub(r"\s*\(&.\)\s*$", "", str(text or "").strip())
        return normalized in {"确定", "完成", "关闭"}

    def _dismiss_completed_task_dialog(
        self,
        timeout: float = 15.0,
        *,
        desktop: Any = None,
    ) -> bool:
        deadline = time.monotonic() + max(float(timeout), 0.0)
        clicked = False
        while True:
            task_window = self._find_window(self.TASK_RUNNING_TITLE)
            if not task_window:
                return True

            if not clicked:
                button = None
                try:
                    if desktop is None:
                        from pywinauto import Desktop

                        desktop = Desktop(backend="uia")
                    window = desktop.window(handle=task_window)
                    button = next(
                        (
                            control
                            for control in window.descendants(control_type="Button")
                            if self._is_completion_button_text(self._control_text(control))
                            and control.is_enabled()
                        ),
                        None,
                    )
                    if button is not None:
                        button.click_input()
                        clicked = True
                except Exception:
                    button = None

                if button is None:
                    try:
                        _, win32con, win32gui = self._win32()
                        candidates: list[int] = []

                        def collect(hwnd: int, _context: object) -> None:
                            if (
                                win32gui.IsWindowVisible(hwnd)
                                and win32gui.IsWindowEnabled(hwnd)
                                and self._is_completion_button_text(win32gui.GetWindowText(hwnd))
                            ):
                                candidates.append(hwnd)

                        win32gui.EnumChildWindows(task_window, collect, None)
                        if candidates:
                            win32gui.SendMessage(candidates[-1], win32con.BM_CLICK, 0, 0)
                            clicked = True
                    except Exception:
                        pass

            if time.monotonic() >= deadline:
                return self._find_window(self.TASK_RUNNING_TITLE) is None
            time.sleep(0.1)

    def execute_material_import_task(self, window_handle: int, *, expected_rows: int = 0) -> dict[str, Any]:
        win32api, win32con, win32gui = self._win32()
        if not win32gui.IsWindow(window_handle):
            raise RuntimeError("BOS数据交换平台窗口已经关闭")
        if win32gui.GetWindowText(window_handle).strip() != self.DATA_EXCHANGE_TITLE:
            raise RuntimeError("当前窗口不是BOS数据交换平台")
        if not self._dismiss_completed_task_dialog(timeout=1.5):
            raise RuntimeError("已有BOS交换任务正在执行，请等待当前任务完成后再试")

        before = self._file_signature(self.result_file)
        previous_cursor = win32api.GetCursorPos()
        try:
            self._activate(window_handle)
            time.sleep(0.5)
            trigger_mode = self._trigger_material_import_task(window_handle)
        finally:
            time.sleep(0.15)
            win32api.SetCursorPos(previous_cursor)

        wait_timeout = result_wait_timeout(expected_rows, base_timeout=self.result_timeout)
        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            completion, message = self._read_exchange_completion_via_uia(window_handle)
            if completion == "failed":
                raise RuntimeError(message or "BOS交换任务执行失败")
            if completion == "success":
                if not self._dismiss_completed_task_dialog(timeout=15.0):
                    raise RuntimeError("BOS任务已经完成，但未能关闭任务完成窗口")
                return {
                    "status": "task_executed",
                    "note": "BOS“物料导入”交换任务已完成。",
                    "verification_required": False,
                    "result_message": message,
                    "trigger_mode": trigger_mode,
                }
            after = self._file_signature(self.result_file)
            if after is not None and after != before:
                if not self._dismiss_completed_task_dialog(timeout=15.0):
                    raise RuntimeError("BOS临时文件已更新，但任务完成窗口尚未关闭")
                return {
                    "status": "task_executed",
                    "note": "BOS现有“物料导入”任务已执行，临时文件已更新；请刷新金蝶物料列表核对导入结果。",
                    "verification_required": True,
                    "result_file": str(self.result_file),
                    "result_mtime_ns": after[0],
                    "trigger_mode": trigger_mode,
                }
            time.sleep(0.5)
        return {
            "status": "task_sent_unverified",
            "note": (
                f"BOS任务命令已发送，等待{int(wait_timeout)}秒仍未检测到临时文件更新。"
                "这不等于导入失败，请查看BOS任务结果或刷新金蝶物料列表核对。"
            ),
            "verification_required": True,
            "result_file": str(self.result_file),
            "waited_seconds": int(wait_timeout),
            "trigger_mode": trigger_mode,
        }

    def execute_named_exchange_task(
        self,
        window_handle: int,
        *,
        category_name: str,
        task_name: str,
        result_file: Path,
    ) -> dict[str, Any]:
        win32api, _, win32gui = self._win32()
        if not win32gui.IsWindow(window_handle):
            raise RuntimeError("BOS数据交换平台窗口已经关闭")
        if win32gui.GetWindowText(window_handle).strip() != self.DATA_EXCHANGE_TITLE:
            raise RuntimeError("当前窗口不是BOS数据交换平台")
        if not self._dismiss_completed_task_dialog(timeout=1.5):
            raise RuntimeError("已有BOS交换任务正在执行，请等待当前任务完成后再试")

        target = Path(result_file)
        before = self._file_signature(target)
        previous_cursor = win32api.GetCursorPos()
        try:
            self._activate(window_handle)
            time.sleep(0.5)
            trigger_mode = self._trigger_named_exchange_task(window_handle, category_name, task_name)
        finally:
            time.sleep(0.15)
            win32api.SetCursorPos(previous_cursor)

        deadline = time.monotonic() + max(float(self.result_timeout), 1.0)
        stable_signature = None
        stable_checks = 0
        while time.monotonic() < deadline:
            completion, message = self._read_exchange_completion_via_uia(window_handle)
            if completion == "failed":
                raise RuntimeError(message or f"BOS“{task_name}”任务执行失败")
            after = self._file_signature(target)
            if after is not None and after != before and self._export_workbook_ready(target, task_name):
                if after == stable_signature:
                    stable_checks += 1
                else:
                    stable_signature = after
                    stable_checks = 1
            else:
                stable_signature = None
                stable_checks = 0
            if stable_checks >= 2:
                if not self._dismiss_completed_task_dialog(timeout=15.0):
                    raise RuntimeError(f"BOS“{task_name}”导出文件已更新，但任务完成窗口尚未关闭")
                return {
                    "status": "task_executed",
                    "note": f"BOS“{task_name}”交换任务已完成。",
                    "verification_required": False,
                    "result_file": str(target),
                    "result_message": message,
                    "trigger_mode": trigger_mode,
                }
            time.sleep(0.3)
        raise TimeoutError(f"BOS“{task_name}”任务已发送，但未检测到导出文件更新")


class KingdeeBosImportJobs:
    TERMINAL_STATUSES = {"task_executed", "task_sent_unverified", "failed"}

    def __init__(
        self,
        automation_factory: Callable[[], KingdeeBosAutomation],
        *,
        log_path: Path | None = None,
    ) -> None:
        self.automation_factory = automation_factory
        self.log_path = Path(log_path) if log_path else None
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start(self, source_file: Path, rows: int, *, login_password: str = "") -> dict[str, Any]:
        source = Path(source_file)
        if not source.is_file():
            raise FileNotFoundError(f"金蝶物料导入文件不存在：{source}")
        password = str(login_password or "")
        if not password:
            raise ValueError("请输入金蝶BOS登录密码")
        job_id = uuid4().hex
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        initial = {
            "job_id": job_id,
            "status": "queued",
            "note": "金蝶BOS物料导入任务已排队",
            "source_file": str(source),
            "rows": int(rows),
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            active = next(
                (
                    job
                    for job in self._jobs.values()
                    if job.get("status") not in self.TERMINAL_STATUSES
                ),
                None,
            )
            if active:
                raise RuntimeError(
                    f"已有金蝶BOS物料导入任务正在执行：{active.get('job_id', '')[:8]}"
                )
            self._jobs[job_id] = initial
        thread = threading.Thread(
            target=self._run,
            args=(job_id, password),
            name=f"kingdee-bos-{job_id[:8]}",
            daemon=True,
        )
        thread.start()
        return dict(initial)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def _record(self, job_id: str, payload: dict[str, Any]) -> None:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock:
            current = self._jobs[job_id]
            current.update(payload)
            current["updated_at"] = now
            snapshot = dict(current)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(snapshot, ensure_ascii=False) + "\n")

    def _run(self, job_id: str, login_password: str) -> None:
        automation = self.automation_factory()
        try:
            with self._lock:
                expected_rows = int(self._jobs[job_id].get("rows") or 0)
            run_kingdee_bos_import(
                automation,
                lambda payload: self._record(job_id, payload),
                expected_rows=expected_rows,
                login_password=login_password,
            )
        except Exception:
            return
