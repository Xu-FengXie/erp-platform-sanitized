from __future__ import annotations

import hashlib
from pathlib import Path
import re
import time
from types import SimpleNamespace
from typing import Any, Callable

from app.kingdee_data_export import KingdeeExportDefinition


StatusReporter = Callable[[str, str], None]


class Win32KingdeeBusinessExportAutomation:
    MAIN_TITLE_MARKERS = ("我的KIS", "[主界面]")
    FUNCTION_CODES = {
        "采购申请单-维护": "14008",
        "采购订单-维护": "14010",
        "收料通知单-维护": "14015",
    }
    BUSINESS_WINDOW_TITLE_ALIASES = {
        "采购申请单-维护": ("采购申请单-维护", "采购申请单序时簿"),
        "采购订单-维护": ("采购订单-维护", "采购订单序时簿"),
        "收料通知单-维护": ("收料通知单-维护", "收货单据序时簿"),
        "即时库存查询": ("库存查询", "即时库存查询"),
    }

    def __init__(self, *, navigation_timeout: float = 45.0, export_timeout: float = 120.0) -> None:
        self.navigation_timeout = navigation_timeout
        self.export_timeout = export_timeout

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int, str] | None:
        if not path.is_file():
            return None
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def _control_text(control: Any) -> str:
        try:
            return str(control.window_text() or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _control_is_enabled(control: Any) -> bool:
        try:
            return bool(control.is_enabled())
        except Exception:
            return True

    @staticmethod
    def _desktop(backend: str = "uia"):
        from pywinauto import Desktop

        return Desktop(backend=backend)

    def _kis_window_handles(self, process_id: int | None = None) -> list[int]:
        import win32gui
        import win32process
        from pywintypes import error as WindowError

        handles: list[int] = []
        owners: dict[int, bool] = {}

        def visit(handle: int, _context: Any) -> bool:
            try:
                if win32gui.IsWindowVisible(handle):
                    _, owner = win32process.GetWindowThreadProcessId(handle)
                    if owner not in owners:
                        owners[owner] = (owner == process_id if process_id is not None else
                                         self._window_process_name(SimpleNamespace(handle=handle)).casefold() == "kdmain.exe")
                    if owners[owner]:
                        handles.append(handle)
            except WindowError:
                pass
            return True

        win32gui.EnumWindows(visit, None)
        return handles

    def _visible_windows(self, backend: str = "uia") -> list[Any]:
        # Resolve accessibility only after Win32 has identified KIS-owned windows.
        desktop = self._desktop(backend)
        windows = []
        for handle in self._kis_window_handles():
            try:
                windows.append(desktop.window(handle=handle).wrapper_object())
            except Exception:
                continue
        return windows

    @staticmethod
    def _window_process_name(window: Any) -> str:
        try:
            import ctypes

            process_id = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(int(window.handle), ctypes.byref(process_id))
            process_handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, process_id.value)
            if not process_handle:
                return ""
            try:
                size = ctypes.c_ulong(32768)
                buffer = ctypes.create_unicode_buffer(size.value)
                if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
                    process_handle,
                    0,
                    buffer,
                    ctypes.byref(size),
                ):
                    return ""
                return Path(buffer.value).name
            finally:
                ctypes.windll.kernel32.CloseHandle(process_handle)
        except Exception:
            return ""

    def _find_main_window(self) -> Any:
        windows = self._visible_windows("uia")
        titled_candidates = [
            window
            for window in windows
            if any(marker in self._control_text(window) for marker in self.MAIN_TITLE_MARKERS)
        ]
        if titled_candidates:
            return titled_candidates[-1]
        candidates = [
            window
            for window in windows
            if self._window_process_name(window).casefold() == "kdmain.exe"
            and bool(self._control_text(window))
        ]
        if not candidates:
            # KIS VB6 windows are sometimes invisible to UIA even while the
            # logged-in console is active. Win32 still exposes the real title.
            win32_windows = self._visible_windows("win32")
            candidates = [
                window
                for window in win32_windows
                if self._window_process_name(window).casefold() == "kdmain.exe"
                and bool(self._control_text(window))
            ]
        if not candidates:
            raise RuntimeError("未找到已登录的金蝶KIS主界面，请先登录金蝶")

        def rank(window: Any) -> tuple[int, int, int]:
            title = self._control_text(window)
            has_function_code = 0
            try:
                handle = int(window.handle)
                has_function_code = int(bool(self._find_legacy_function_code_control(handle)))
            except Exception:
                pass
            return (
                has_function_code,
                int("[主界面]" in title),
                int("KIS主控台" not in title),
            )

        return max(candidates, key=rank)

    @staticmethod
    def _activate_window_handle(window_handle: int) -> None:
        import ctypes
        import win32api
        import win32con
        import win32gui

        handle = int(window_handle)
        if win32gui.IsIconic(handle):
            # Restore only when the user or another application minimized KIS;
            # do not maximize, minimize, move, or resize the window.
            win32gui.ShowWindow(handle, win32con.SW_RESTORE)
        foreground = win32gui.GetForegroundWindow()
        current_thread = win32api.GetCurrentThreadId()
        foreground_thread = ctypes.windll.user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        attached = bool(
            foreground_thread
            and foreground_thread != current_thread
            and ctypes.windll.user32.AttachThreadInput(current_thread, foreground_thread, True)
        )
        try:
            win32gui.BringWindowToTop(handle)
            win32gui.SetForegroundWindow(handle)
        finally:
            if attached:
                ctypes.windll.user32.AttachThreadInput(current_thread, foreground_thread, False)

    def _find_exact_control(self, roots: list[Any], text: str) -> Any | None:
        for root in reversed(roots):
            controls = [root]
            try:
                controls.extend(root.descendants())
            except Exception:
                pass
            matches = [
                control
                for control in controls
                if self._control_label_matches(self._control_text(control), text)
            ]
            if matches:
                return matches[-1]
        return None

    def _wait_exact_control(self, text: str, timeout: float = 10.0) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                roots = [self._find_main_window()]
            except RuntimeError:
                roots = []
            control = self._find_exact_control(roots, text)
            if control is not None:
                return control
            time.sleep(0.25)
        raise RuntimeError(f"金蝶界面中未找到“{text}”")

    @staticmethod
    def _control_label_matches(actual: str, expected: str) -> bool:
        actual = str(actual or "").strip()
        expected = str(expected or "").strip()
        return actual == expected or actual.startswith(f"{expected}(")

    @classmethod
    def _matches_business_window_title(cls, actual: str, expected: str) -> bool:
        aliases = cls.BUSINESS_WINDOW_TITLE_ALIASES.get(expected, (expected,))
        return any(alias in str(actual or "") for alias in aliases)

    def _wait_window_title(self, title_marker: str, timeout: float | None = None) -> Any:
        deadline = time.monotonic() + (timeout or self.navigation_timeout)
        while time.monotonic() < deadline:
            matches = [
                window
                for window in self._visible_windows("uia")
                if self._matches_business_window_title(self._control_text(window), title_marker)
            ]
            if matches:
                return matches[-1]
            time.sleep(0.3)
        raise RuntimeError(f"未能打开金蝶窗口“{title_marker}”")

    def _is_legacy_main_window(self, window: Any) -> bool:
        try:
            import win32gui

            return "ThunderRT6" in str(win32gui.GetClassName(int(window.handle)) or "")
        except Exception:
            return False

    @staticmethod
    def _find_legacy_function_code_control(window_handle: int) -> int | None:
        import win32gui

        matches: list[int] = []

        def collect(hwnd: int, _context: object) -> None:
            if (
                win32gui.IsWindowVisible(hwnd)
                and win32gui.GetClassName(hwnd) == "ThunderRT6TextBox"
                and win32gui.GetDlgCtrlID(hwnd) == 10
            ):
                matches.append(hwnd)

        win32gui.EnumChildWindows(window_handle, collect, None)
        return matches[-1] if matches else None

    @staticmethod
    def _function_code_entry_matches(value: str, function_code: str, window_title: str) -> bool:
        entered = str(value or "").strip()
        if entered == str(function_code):
            return True
        if "|" not in entered:
            return False
        code, label = entered.split("|", 1)
        normalize = lambda text: re.sub(r"[\s\-_]+", "", str(text or ""))
        normalized_label = re.sub(r"\d+", "", normalize(label))
        return code.strip() == str(function_code) and normalized_label == normalize(window_title)

    @staticmethod
    def _function_search_point(
        textbox_rect: tuple[int, int, int, int],
        container_rect: tuple[int, int, int, int],
    ) -> tuple[int, int]:
        _, _, textbox_right, _ = textbox_rect
        _, container_top, container_right, container_bottom = container_rect
        return (textbox_right + container_right) // 2, (container_top + container_bottom) // 2

    def _wait_business_or_filter_window(self, window_title: str) -> int:
        deadline = time.monotonic() + self.navigation_timeout
        while time.monotonic() < deadline:
            windows = self._visible_windows("win32")
            target = next(
                (
                    window
                    for window in reversed(windows)
                    if self._matches_business_window_title(self._control_text(window), window_title)
                ),
                None,
            )
            if target is not None:
                return int(target.handle)
            dialog = next(
                (
                    window
                    for window in reversed(windows)
                    if any(marker in self._control_text(window) for marker in ("过滤", "条件", "方案"))
                ),
                None,
            )
            if dialog is not None:
                return int(dialog.handle)
            time.sleep(0.25)
        if window_title == "即时库存查询":
            raise RuntimeError(
                "库存菜单已点击，但未检测到即时库存查询或默认过滤方案窗口；"
                "请确认金蝶未最小化且没有其它对话框遮挡"
            )
        raise RuntimeError(f"未能打开{window_title}或默认过滤方案窗口")

    def _clear_function_code_control(self, control: Any) -> None:
        for _ in range(3):
            control.click_input()
            control.type_keys("{HOME}+{END}{BACKSPACE}", pause=0.05)
            time.sleep(0.15)
            if not self._control_text(control):
                return
        raise RuntimeError("金蝶功能代码输入框无法清空")

    def _open_business_window_by_code(
        self,
        main: Any,
        function_code: str,
        window_title: str,
    ) -> int:
        import win32api
        import win32con
        import win32gui

        main_handle = int(main.handle)
        control_handle = self._find_legacy_function_code_control(main_handle)
        if not control_handle:
            raise RuntimeError("金蝶主界面中未找到功能代码输入框")

        control = self._desktop("win32").window(handle=control_handle).wrapper_object()
        previous_cursor = win32api.GetCursorPos()
        try:
            self._clear_function_code_control(control)
            control.type_keys(str(function_code), with_spaces=True, pause=0.05)
            completion_deadline = time.monotonic() + 5.0
            completed_value = ""
            while time.monotonic() < completion_deadline:
                completed_value = self._control_text(control)
                if self._function_code_entry_matches(completed_value, function_code, window_title):
                    break
                time.sleep(0.15)
            else:
                raise RuntimeError(
                    f"金蝶功能代码输入未正确补全：应为{function_code} {window_title}，"
                    f"实际为{completed_value or '空'}"
                )
            container_handle = win32gui.GetParent(control_handle)
            search_point = self._function_search_point(
                win32gui.GetWindowRect(control_handle),
                win32gui.GetWindowRect(container_handle),
            )
            win32api.SetCursorPos(search_point)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        finally:
            time.sleep(0.15)
            win32api.SetCursorPos(previous_cursor)
        return self._wait_business_or_filter_window(window_title)

    def _activate_stock_search_result(self, main_handle: int) -> None:
        try:
            result = self._wait_exact_control("即时库存查询", timeout=2.0)
            result.click_input(double=True)
        except RuntimeError:
            import win32gui
            from pywinauto import mouse

            left, top, right, _ = win32gui.GetWindowRect(int(main_handle))
            relative_x = max(300, int((right - left) * 0.585))
            mouse.double_click(coords=(left + relative_x, top + 196), interval=0.12)
        time.sleep(0.8)

    def _open_business_window(self, menu_path: tuple[str, ...], window_title: str) -> int:
        main = self._find_main_window()
        self._activate_window_handle(int(main.handle))
        function_code = self.FUNCTION_CODES.get(window_title)
        if window_title == "即时库存查询" and self._is_legacy_main_window(main):
            return self._open_stock_window_by_click(self._return_to_kis_console(main))
        if function_code and self._is_legacy_main_window(main):
            return self._open_business_window_by_code(main, function_code, window_title)
        for index, label in enumerate(menu_path):
            control = self._wait_exact_control(label, timeout=self.navigation_timeout)
            try:
                control.scroll_into_view()
            except Exception:
                pass
            control.click_input(double=index == len(menu_path) - 1)
            time.sleep(0.35 if index < len(menu_path) - 1 else 0.7)

        # Maintenance pages first open a filter dialog; return that dialog or the page.
        deadline = time.monotonic() + self.navigation_timeout
        while time.monotonic() < deadline:
            windows = self._visible_windows("uia")
            target = next(
                (
                    window
                    for window in reversed(windows)
                    if self._matches_business_window_title(self._control_text(window), window_title)
                    and not any(marker in self._control_text(window) for marker in self.MAIN_TITLE_MARKERS)
                ),
                None,
            )
            if target is not None:
                return int(target.handle)
            dialog = next(
                (
                    window
                    for window in reversed(windows)
                    if any(marker in self._control_text(window) for marker in ("过滤", "条件", "方案"))
                ),
                None,
            )
            if dialog is not None:
                return int(dialog.handle)
            time.sleep(0.3)
        raise RuntimeError(f"未能打开{window_title}或默认过滤方案窗口")

    def _return_to_kis_console(self, main: Any) -> Any:
        """Return an open KIS business page to the console before stock navigation."""
        title = self._control_text(main)
        if "KIS主控台" in title:
            return main

        control = self._find_exact_control([main], "主控台")
        if control is not None:
            control.click_input()
        else:
            # Legacy KIS renders the console tab without an accessible control.
            import win32gui
            from pywinauto import mouse

            left, top, _right, _bottom = win32gui.GetWindowRect(int(main.handle))
            mouse.click(coords=(left + 48, top + 115))

        # Some KIS builds keep the original business-page title after the
        # console tab is activated. Reacquire the active main window instead
        # of treating the unchanged title as a failed console switch.
        time.sleep(1.0)
        return self._find_main_window()

    def _open_stock_window_by_click(self, main: Any) -> int:
        """Open immediate inventory through KIS's custom-painted stock menu."""
        import win32gui
        from pywinauto import mouse

        left, top, right, _bottom = win32gui.GetWindowRect(int(main.handle))
        # The legacy KIS module draws these entries without accessible text
        # controls. Start from the Supply Chain tab so the navigation does not
        # depend on the module that happened to be open before the export.
        points = (
            (left + 16, top + 351),  # 供应链
            (left + 126, top + 407),  # 仓存管理
            (left + 286, top + 318),  # 库存查询
            (left + max(300, int((right - left) * 0.585)), top + 196),  # 即时库存查询
        )
        mouse.click(coords=points[0])
        time.sleep(0.8)
        mouse.click(coords=points[1])
        time.sleep(0.8)
        mouse.click(coords=points[2])
        time.sleep(0.8)
        mouse.double_click(coords=points[3])
        return self._wait_business_or_filter_window("即时库存查询")

    def _confirm_default_scheme(self, window_handle: int) -> int | None:
        button = None
        try:
            window = self._desktop("win32").window(handle=int(window_handle)).wrapper_object()
            for label in ("确定", "确认"):
                button = self._find_exact_control([window], label)
                if button is not None:
                    break
        except Exception:
            button = None
        for label in ("确定", "确认"):
            if button is not None:
                break
            try:
                button = self._wait_exact_control(label, timeout=3.0)
                break
            except RuntimeError:
                continue
        if button is None:
            raise RuntimeError("金蝶默认方案窗口中未找到确认按钮")
        button.click_input()
        time.sleep(0.8)
        return None

    @staticmethod
    def _foreground_window_handle() -> int:
        import win32gui

        return int(win32gui.GetForegroundWindow() or 0)

    def _save_export_file(self, target_path: Path) -> None:
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            raw_windows = [
                raw_window
                for raw_window in self._visible_windows("win32")
                if self._control_is_enabled(raw_window)
                if any(
                    marker in self._control_text(raw_window)
                    for marker in ("选择 EXCEL 文件", "另存为", "保存")
                )
            ]
            foreground = self._foreground_window_handle()
            raw_windows.sort(key=lambda window: int(window.handle) != foreground)
            for raw_window in raw_windows:
                try:
                    window = self._desktop("uia").window(handle=int(raw_window.handle))
                    items = list(window.descendants(control_type="ListItem"))
                except Exception:
                    items = []
                target_item = next(
                    (
                        item
                        for item in items
                        if self._control_text(item).casefold() == target_path.name.casefold()
                    ),
                    None,
                )
                if target_item is not None:
                    target_item.select()
                else:
                    try:
                        win32_window = self._desktop("win32").window(handle=int(raw_window.handle))
                        edits = [
                            control
                            for control in win32_window.descendants()
                            if str(control.class_name() or "") == "Edit"
                        ]
                        if not edits:
                            continue
                        edits[0].set_edit_text(str(target_path.expanduser().resolve()))
                    except Exception:
                        continue
                buttons = []
                try:
                    buttons = [
                        control
                        for control in window.descendants(control_type="Button")
                        if any(
                            self._control_label_matches(self._control_text(control), label)
                            for label in ("保存", "确定", "确认")
                        )
                    ]
                except Exception:
                    pass
                if buttons:
                    buttons[-1].invoke()
                    return
            time.sleep(0.25)
        raise RuntimeError(f"金蝶保存窗口中未找到现有文件“{target_path.name}”")

    @staticmethod
    def _normalized_menu_text(value: str) -> str:
        text = re.sub(r"\(&.\)", "", str(value or ""))
        return text.split("\t", 1)[0].replace("...", "").strip()

    @staticmethod
    def _is_legacy_window_handle(window_handle: int) -> bool:
        try:
            import win32gui

            return "ThunderRT6" in str(win32gui.GetClassName(int(window_handle)) or "")
        except Exception:
            return False

    @staticmethod
    def _click_window_point(window_handle: int, x: int, y: int) -> None:
        import win32gui
        from pywinauto import mouse
        from pywinauto.keyboard import send_keys

        left, top, _, _ = win32gui.GetWindowRect(int(window_handle))
        point = (left + int(x), top + int(y))
        mouse.move(coords=point)
        time.sleep(0.6)
        send_keys("{ENTER}", pause=0.2)

    @staticmethod
    def _send_legacy_export_shortcut() -> None:
        import win32api
        import win32con

        def press(key_code: int) -> None:
            win32api.keybd_event(key_code, 0, 0, 0)
            win32api.keybd_event(key_code, 0, win32con.KEYEVENTF_KEYUP, 0)

        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        try:
            press(ord("F"))
        finally:
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)

    @staticmethod
    def _legacy_export_shortcut_for_action(action: str) -> str:
        return "o" if str(action or "").strip() == "引出" else "e"

    def _find_accessible_menu_item(self, window_handle: int, text: str) -> Any | None:
        import uiautomation as auto
        import win32process

        expected = str(text or "").strip()
        _, process_id = win32process.GetWindowThreadProcessId(int(window_handle))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            for handle in self._kis_window_handles(process_id):
                try:
                    top = auto.ControlFromHandle(handle)
                    if top is None:
                        continue
                    for control, _depth in auto.WalkControl(top, includeTop=True, maxDepth=4):
                        if str(control.ControlTypeName or "") != "MenuItemControl":
                            continue
                        name = str(control.Name or "").strip()
                        normalized = re.sub(r"\([&A-Za-z]\)", "", name).replace("...", "").strip()
                        if normalized == expected:
                            return control
                except Exception:
                    continue
            time.sleep(0.1)
        return None

    def _invoke_file_menu_action(self, window_handle: int, action: str) -> None:
        if self._is_legacy_window_handle(window_handle):
            self._activate_window_handle(window_handle)
            time.sleep(0.3)
            # The visible inventory grid is an MDI child. Re-focusing the
            # outer KIS frame sends File shortcuts to the wrong menu.
            self._send_legacy_export_shortcut()
            time.sleep(0.8)
            if str(action or "").strip() == "数据引出":
                target = self._find_accessible_menu_item(window_handle, "数据引出")
                if target is None:
                    raise RuntimeError("金蝶文件菜单已打开，但未找到可点击的“数据引出”选项")
                target.Click(simulateMove=False, waitTime=0.2)
                time.sleep(0.8)
                return

            from pywinauto.keyboard import send_keys

            send_keys(self._legacy_export_shortcut_for_action(action), pause=0.2)
            time.sleep(0.8)
            return
        window = self._desktop("win32").window(handle=window_handle)
        window.set_focus()
        menu = window.menu()
        file_item = next(
            (
                item
                for item in menu.items()
                if self._normalized_menu_text(item.text()) == "文件"
            ),
            None,
        )
        if file_item is None:
            raise RuntimeError("金蝶业务窗口中未找到文件菜单")
        target_item = next(
            (
                item
                for item in file_item.sub_menu().items()
                if self._normalized_menu_text(item.text()) == action
            ),
            None,
        )
        if target_item is None:
            raise RuntimeError(f"金蝶文件菜单中未找到“{action}”")
        target_item.select()
        time.sleep(0.35)

    def _wait_export_control(self, text: str, timeout: float = 10.0) -> Any:
        deadline = time.monotonic() + timeout
        markers = ("格式", "引出", "导出", "Excel", "选择")
        while time.monotonic() < deadline:
            for backend in ("win32", "uia"):
                try:
                    roots = self._visible_windows(backend)
                except Exception:
                    continue
                for root in reversed(roots):
                    title = self._control_text(root)
                    if not self._control_is_enabled(root):
                        continue
                    if not any(marker in title for marker in markers):
                        continue
                    control = self._find_exact_control([root], text)
                    if control is not None:
                        return control
            time.sleep(0.2)
        raise RuntimeError(f"金蝶引出窗口中未找到“{text}”")

    def _select_export_format(self, text: str, timeout: float = 10.0) -> Any:
        deadline = time.monotonic() + timeout
        markers = ("格式", "引出", "导出", "Excel", "选择")
        while time.monotonic() < deadline:
            for backend in ("win32", "uia"):
                try:
                    roots = self._visible_windows(backend)
                except Exception:
                    continue
                for root in reversed(roots):
                    title = self._control_text(root)
                    if not self._control_is_enabled(root):
                        continue
                    if not any(marker in title for marker in markers):
                        continue
                    controls = [root]
                    try:
                        controls.extend(root.descendants())
                    except Exception:
                        pass
                    for control in controls:
                        if self._control_label_matches(self._control_text(control), text):
                            control.click_input()
                            return root
                        try:
                            if "listbox" not in str(control.class_name() or "").casefold():
                                continue
                            if text in control.texts():
                                control.select(text)
                                return root
                        except Exception:
                            continue
            time.sleep(0.2)
        raise RuntimeError(f"金蝶引出窗口中未找到“{text}”")

    def _invoke_export(
        self,
        window_handle: int,
        action: str,
        export_scheme: str,
        target_path: Path,
    ) -> None:
        self._invoke_file_menu_action(window_handle, action)
        _ = export_scheme  # 保存文件名，不是金蝶界面中的导出方案。
        format_window = self._select_export_format("MS Excel 97-2002 (*.xls)", timeout=10.0)
        confirm = self._find_exact_control([format_window], "确定")
        for label in ("确定", "确认"):
            if confirm is not None:
                break
            try:
                confirm = self._wait_export_control(label, timeout=3.0)
                break
            except RuntimeError:
                continue
        if confirm is None:
            raise RuntimeError("金蝶数据引出格式窗口中未找到确认按钮")
        confirm.click_input()
        self._save_export_file(target_path)

    def _dismiss_export_confirmations(self) -> None:
        deadline = time.monotonic() + 30.0
        terminal_seen = False
        while time.monotonic() < deadline:
            clicked = False
            windows = [
                window
                for window in self._visible_windows("win32")
                if self._control_is_enabled(window)
                if any(
                    marker in self._control_text(window)
                    for marker in ("确认", "提示", "引出", "导出", "Excel")
                )
            ]
            for label in ("是", "确定", "确认", "完成"):
                control = self._find_exact_control(windows, label)
                if control is None:
                    continue
                try:
                    message = " ".join(
                        self._control_text(item)
                        for window in windows
                        for item in [window, *list(window.descendants())]
                    )
                    message_click = getattr(control, "click", None)
                    if callable(message_click):
                        message_click()
                    else:
                        control.click_input()
                    clicked = True
                    terminal_seen = terminal_seen or "成功引出" in message
                    time.sleep(0.35)
                    break
                except Exception:
                    continue
            if clicked:
                continue
            if terminal_seen:
                return
            time.sleep(0.2)

    def export_business_data(
        self,
        definition: KingdeeExportDefinition,
        target_path: Path,
        report: StatusReporter,
    ) -> Path:
        if definition.mode != "business":
            raise ValueError(f"{definition.label}不是KIS业务数据引出任务")
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        before = self._file_signature(target)
        report("opening", f"正在打开{definition.label}查询")
        window_handle = self._open_business_window(definition.menu_path, definition.window_title)
        if definition.key != "stock":
            confirmed_handle = self._confirm_default_scheme(window_handle)
            if confirmed_handle:
                window_handle = confirmed_handle
            else:
                window_handle = int(self._wait_window_title(definition.window_title).handle)
        report("exporting", f"正在引出{definition.label}文件")
        self._invoke_export(
            window_handle,
            definition.export_action,
            definition.export_scheme,
            target,
        )
        self._dismiss_export_confirmations()

        deadline = time.monotonic() + max(float(self.export_timeout), 0.01)
        while time.monotonic() < deadline:
            after = self._file_signature(target)
            if after is not None and after != before:
                return target
            time.sleep(0.25)
        raise TimeoutError(f"已执行{definition.label}引出，但未检测到{target.name}文件更新")
