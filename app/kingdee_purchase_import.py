from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any

from app.kingdee_business_export import Win32KingdeeBusinessExportAutomation
from app.kingdee_purchase_request import INQ_PATTERN


class PurchaseImportUncertain(RuntimeError):
    pass


def confirmed_import_number(result: str, expected: str) -> str:
    if not INQ_PATTERN.fullmatch(expected):
        return ""
    numbers = re.findall(r"单据\s*[\[【]\s*([^\]】]+?)\s*[\]】]\s*(?:引入|导入)成功", result)
    succeeded = re.findall(r"(\d+)\s*张\s*单据\s*(?:引入|导入)成功", result)
    failed = re.findall(r"(\d+)\s*张\s*单据\s*(?:引入|导入)失败", result)
    if (numbers == [expected] and succeeded == ["1"] and failed == ["0"]
            and not re.search(r"[\]】]\s*(?:引入|导入)失败", result)
            and ("引入结束" in result or "导入结束" in result)):
        return expected
    return ""


class Win32KingdeePurchaseImportAutomation(Win32KingdeeBusinessExportAutomation):
    IMPORT_DIALOG_TITLE = "业务单据引入-采购申请"
    PURCHASE_MENU_PATH = ("供应链", "采购管理", "采购申请", "采购申请单-维护")

    def __init__(self, *, navigation_timeout: float = 45.0, import_timeout: float = 180.0) -> None:
        super().__init__(navigation_timeout=navigation_timeout, export_timeout=import_timeout)
        self.import_timeout = import_timeout

    def _find_import_dialog(self) -> Any | None:
        import win32gui

        native_matches: list[int] = []
        for root in self._visible_windows("win32"):
            try:
                root_handle = int(root.handle)
            except Exception:
                continue

            def visit(hwnd: int, _extra: Any) -> None:
                try:
                    if not win32gui.IsWindowVisible(hwnd):
                        return
                    if self.IMPORT_DIALOG_TITLE in win32gui.GetWindowText(hwnd):
                        native_matches.append(int(hwnd))
                except Exception:
                    return

            try:
                win32gui.EnumChildWindows(root_handle, visit, None)
            except Exception:
                continue
        if native_matches:
            return self._desktop("win32").window(handle=native_matches[-1]).wrapper_object()

        matches = [
            window
            for window in self._visible_windows("win32")
            if self.IMPORT_DIALOG_TITLE in self._control_text(window)
        ]
        return matches[-1] if matches else None

    def _wait_import_dialog(self) -> Any:
        deadline = time.monotonic() + self.navigation_timeout
        while time.monotonic() < deadline:
            dialog = self._find_import_dialog()
            if dialog is not None:
                return dialog
            time.sleep(0.2)
        raise RuntimeError("未能打开金蝶“业务单据引入-采购申请”窗口")

    def _find_file_chooser(self) -> Any | None:
        import win32gui

        native_matches: list[int] = []

        def visit(hwnd: int, _extra: Any) -> None:
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                title = str(win32gui.GetWindowText(hwnd) or "")
                class_name = str(win32gui.GetClassName(hwnd) or "")
                if class_name != "#32770" and not any(
                    marker in title.casefold() for marker in ("打开", "open", "选择")
                ):
                    return
                child_handles: list[int] = []

                def child(child_hwnd: int, _child_extra: Any) -> None:
                    child_handles.append(int(child_hwnd))

                win32gui.EnumChildWindows(hwnd, child, None)
                child_classes = [win32gui.GetClassName(item) for item in child_handles]
                child_texts = [win32gui.GetWindowText(item) for item in child_handles]
                if any(str(item).casefold() == "edit" for item in child_classes) and any(
                    any(label in str(text) for label in ("打开", "open"))
                    for text in child_texts
                ):
                    native_matches.append(int(hwnd))
            except Exception:
                return

        try:
            for handle in self._kis_window_handles():
                visit(handle, None)
        except Exception:
            pass
        matches = []
        for window in self._visible_windows("win32"):
            title = self._control_text(window)
            if "选择 Excel 文件" in title:
                matches.append(window)
                continue
            try:
                descendants = list(window.descendants())
            except Exception:
                descendants = []
            has_edit = any(str(control.class_name() or "").casefold() == "edit" for control in descendants)
            has_open = any(
                self._control_label_matches(self._control_text(control), label)
                for control in descendants
                for label in ("打开", "open")
            )
            title_matches = any(marker in title.casefold() for marker in ("打开", "open"))
            if has_edit and has_open and (title_matches or not title):
                matches.append(window)
        if matches:
            return matches[-1]
        if native_matches:
            return self._desktop("win32").window(handle=native_matches[-1]).wrapper_object()
        return None

    def _wait_import_entry(self) -> tuple[str, Any]:
        deadline = time.monotonic() + self.navigation_timeout
        while time.monotonic() < deadline:
            dialog = self._find_import_dialog()
            if dialog is not None:
                return "import", dialog
            chooser = self._find_file_chooser()
            if chooser is not None:
                return "chooser", chooser
            time.sleep(0.2)
        raise RuntimeError("未能打开金蝶采购申请Excel选择或单据引入窗口")

    def _open_purchase_window(self) -> int:
        existing = self._find_import_dialog()
        if existing is not None:
            return int(existing.handle)

        def current_windows() -> tuple[Any | None, Any | None]:
            windows = self._visible_windows("win32")
            sequence = next(
                (
                    window
                    for window in reversed(windows)
                    if self._matches_business_window_title(
                        self._control_text(window),
                        "采购申请单-维护",
                    )
                ),
                None,
            )
            filter_dialog = next(
                (
                    window
                    for window in reversed(windows)
                    if any(marker in self._control_text(window) for marker in ("过滤", "条件", "方案"))
                    and self._control_is_enabled(window)
                ),
                None,
            )
            return sequence, filter_dialog

        sequence, filter_dialog = current_windows()
        if sequence is not None and self._control_is_enabled(sequence):
            return int(sequence.handle)
        if sequence is not None and filter_dialog is not None:
            self._confirm_default_scheme(int(filter_dialog.handle))
            return int(self._wait_window_title("采购申请单-维护").handle)

        handle = self._open_business_window(self.PURCHASE_MENU_PATH, "采购申请单-维护")
        sequence, filter_dialog = current_windows()
        if sequence is not None and self._control_is_enabled(sequence):
            return int(sequence.handle)
        if filter_dialog is not None:
            self._confirm_default_scheme(int(filter_dialog.handle))
            return int(self._wait_window_title("采购申请单-维护").handle)
        title = ""
        try:
            title = self._control_text(self._desktop("win32").window(handle=int(handle)))
        except Exception:
            pass
        if self._matches_business_window_title(title, "采购申请单-维护"):
            return int(handle)
        self._confirm_default_scheme(int(handle))
        return int(self._wait_window_title("采购申请单-维护").handle)

    def _open_import_dialog(self, window_handle: int, source_path: Path) -> int:
        existing = self._find_import_dialog()
        if existing is not None:
            return int(existing.handle)

        self._activate_window_handle(window_handle)
        self._select_purchase_import_menu_item(window_handle)
        entry_type, entry = self._wait_import_entry()
        if entry_type == "chooser":
            self._choose_source_file(int(entry.handle), source_path)
            entry_type, entry = self._wait_import_entry()
        if entry_type != "import":
            raise RuntimeError("金蝶采购申请未进入业务单据引入窗口")
        return int(entry.handle)

    def _select_purchase_import_menu_item(self, window_handle: int) -> None:
        try:
            self._select_standard_purchase_import_menu_item(window_handle)
            return
        except Exception:
            pass

        self._send_legacy_export_shortcut()
        time.sleep(0.3)
        target = self._find_accessible_menu_item(window_handle, "按模板从Excel引入")
        if target is None:
            from pywinauto.keyboard import send_keys

            send_keys("{ESC}", pause=0.1)
            raise RuntimeError(
                "金蝶采购申请文件菜单中无法精确定位“按模板从Excel引入”，已停止操作"
            )
        target.Click(simulateMove=False, waitTime=0.2)

    def _select_standard_purchase_import_menu_item(self, window_handle: int) -> None:
        window = self._desktop("win32").window(handle=int(window_handle))
        menu = window.menu()
        file_item = next(
            (
                item
                for item in menu.items()
                if re.sub(
                    r"\([A-Za-z]\)$",
                    "",
                    self._normalized_menu_text(item.text()),
                ).strip()
                == "文件"
            ),
            None,
        )
        if file_item is None:
            raise RuntimeError("未找到文件菜单")
        target_item = next(
            (
                item
                for item in file_item.sub_menu().items()
                if self._normalized_menu_text(item.text()) == "按模板从Excel引入"
            ),
            None,
        )
        if target_item is None:
            raise RuntimeError("未找到按模板从Excel引入")
        target_item.select()

    def _find_accessible_menu_item(self, window_handle: int, text: str) -> Any | None:
        import uiautomation as auto
        import win32process

        _, process_id = win32process.GetWindowThreadProcessId(int(window_handle))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            for handle in self._kis_window_handles(process_id):
                try:
                    top = auto.ControlFromHandle(handle)
                    if top is None:
                        continue
                    for control, _depth in auto.WalkControl(top, includeTop=True, maxDepth=4):
                        if (
                            str(control.ControlTypeName or "") == "MenuItemControl"
                            and str(control.Name or "").strip() == text
                        ):
                            return control
                except Exception:
                    continue
            time.sleep(0.1)
        return None

    def _choose_source_file(self, chooser_handle: int, source_path: Path) -> None:
        source = Path(source_path).resolve()
        if not source.is_file():
            raise FileNotFoundError(f"金蝶采购申请导入文件不存在：{source}")
        window = self._desktop("win32").window(handle=int(chooser_handle)).wrapper_object()
        edits = [
            control
            for control in window.descendants()
            if str(control.class_name() or "") == "Edit"
            and self._control_is_enabled(control)
        ]
        if not edits:
            raise RuntimeError("金蝶选择Excel文件窗口中未找到文件名输入框")

        def edit_rank(control: Any) -> int:
            try:
                return int(control.rectangle().top)
            except Exception:
                return 0

        file_box = max(edits, key=edit_rank)
        # Always replace the chooser's remembered filename with this import's
        # absolute path, even when a different file was selected previously.
        file_box.set_edit_text(str(source))
        button = None
        # This is a standard file chooser: accept only its “打开” action.
        # “确定” belongs to other KIS dialogs and must never be a fallback.
        for label in ("打开", "open"):
            button = self._find_exact_control([window], label)
            if button is not None:
                break
        if button is None:
            raise RuntimeError("金蝶选择Excel文件窗口中未找到打开按钮")
        self._activate_window_handle(chooser_handle)
        button.click_input()
        self._wait_source_file_opened(window)

    def _wait_source_file_opened(self, chooser: Any) -> None:
        from pywinauto.controls.hwndwrapper import InvalidWindowHandle

        deadline = time.monotonic() + min(getattr(self, "navigation_timeout", 8.0), 8.0)
        while time.monotonic() < deadline:
            try:
                if not chooser.is_visible():
                    return
            except InvalidWindowHandle:
                return
            time.sleep(0.1)
        raise RuntimeError(
            "已点击打开，但金蝶文件选择窗口仍未关闭，请检查指定文件路径或窗口中的提示"
        )

    def _dialog(self, dialog_handle: int) -> Any:
        return self._desktop("win32").window(handle=int(dialog_handle)).wrapper_object()

    @staticmethod
    def _legacy_descendants(root: Any) -> list[Any]:
        controls: list[Any] = []
        seen: set[int] = set()

        def add(control: Any) -> None:
            marker = id(control)
            if marker in seen:
                return
            seen.add(marker)
            controls.append(control)
            for getter in ("children", "descendants"):
                try:
                    children = list(getattr(control, getter)())
                except Exception:
                    children = []
                for child in children:
                    add(child)

        add(root)
        return controls

    def _native_child_metadata(self, window_handle: int) -> list[dict[str, Any]]:
        import win32gui

        handles: list[int] = []

        def visit(hwnd: int, _extra: Any) -> None:
            handles.append(int(hwnd))

        try:
            win32gui.EnumChildWindows(int(window_handle), visit, None)
        except Exception:
            return []
        metadata = []
        for hwnd in handles:
            try:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                metadata.append(
                    {
                        "handle": hwnd,
                        "class": str(win32gui.GetClassName(hwnd) or ""),
                        "text": str(win32gui.GetWindowText(hwnd) or ""),
                        "left": int(left),
                        "top": int(top),
                        "right": int(right),
                        "bottom": int(bottom),
                        "enabled": bool(win32gui.IsWindowEnabled(hwnd)),
                    }
                )
            except Exception:
                continue
        return metadata

    @staticmethod
    def _post_native_button_click(window_handle: int) -> None:
        import win32api
        import win32con
        import win32gui

        if win32gui.PostMessage(int(window_handle), win32con.BM_CLICK, 0, 0):
            return
        left, top, right, bottom = win32gui.GetWindowRect(int(window_handle))
        x = left + max(1, (right - left) // 2)
        y = top + max(1, (bottom - top) // 2)
        win32api.SetCursorPos((x, y))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)

    def _import_dialog_candidates(self) -> list[Any]:
        candidates = []
        for backend in ("win32", "uia"):
            try:
                roots = self._visible_windows(backend)
            except Exception:
                continue
            for root in roots:
                title = self._control_text(root)
                if self.IMPORT_DIALOG_TITLE in title:
                    candidates.append(root)
        return candidates

    def _dialog_text_boxes(self, dialog_handle: int) -> list[Any]:
        dialog = self._dialog(dialog_handle)
        return [
            control
            for control in self._legacy_descendants(dialog)
            if str(control.class_name() or "") == "ThunderRT6TextBox"
        ]

    def _select_import_file(self, dialog_handle: int, source_path: Path) -> None:
        source = Path(source_path).resolve()
        if not source.is_file():
            raise FileNotFoundError(f"金蝶采购申请导入文件不存在：{source}")
        self._click_import_file_browse_button(dialog_handle)
        chooser = self._wait_file_chooser()
        self._choose_source_file(int(chooser.handle), source)

    def _click_import_file_browse_button(self, dialog_handle: int) -> None:
        dialog = self._dialog(dialog_handle)
        self._browse_control_debug = []
        try:
            controls = list(dialog.descendants(control_type="Button"))
        except Exception:
            controls = []
        native = self._native_child_metadata(dialog_handle)
        self._browse_control_debug.extend({"native": True, **item} for item in native)
        native_candidates = [
            item
            for item in native
            if item["enabled"]
            and item["class"].casefold()
            in {"button", "thunderrt6commandbutton", "thunderrt6picturebox"}
        ]
        if native_candidates:
            first_top = min(item["top"] for item in native_candidates)
            row = [item for item in native_candidates if item["top"] >= first_top + 25]
            browse = max(row or native_candidates, key=lambda item: item["right"])
            self._post_native_button_click(int(browse["handle"]))
            return
        if not controls:
            controls = [
                control
                for control in self._legacy_descendants(dialog)
                if str(getattr(control, "class_name", lambda: "")() or "").casefold()
                in {"button", "thunderrt6commandbutton"}
            ]
        try:
            for control in self._legacy_descendants(dialog):
                rect = control.rectangle()
                self._browse_control_debug.append(
                    {
                        "class": str(control.class_name() or ""),
                        "text": self._control_text(control),
                        "top": int(rect.top),
                        "right": int(rect.right),
                        "enabled": self._control_is_enabled(control),
                    }
                )
        except Exception:
            pass
        controls = [control for control in controls if self._control_is_enabled(control)]
        if not controls:
            raise RuntimeError("金蝶采购申请引入窗口中未找到文件浏览按钮")

        def top(control: Any) -> int:
            try:
                return int(control.rectangle().top)
            except Exception:
                return 0

        def right(control: Any) -> int:
            try:
                return int(control.rectangle().right)
            except Exception:
                return 0

        first_row = min(top(control) for control in controls)
        form_row = [control for control in controls if top(control) >= first_row + 35]
        browse = max(form_row or controls, key=right)
        invoke = getattr(browse, "invoke", None)
        if callable(invoke):
            invoke()
            return
        click = getattr(browse, "click", None)
        if callable(click):
            click()
            return
        click_input = getattr(browse, "click_input", None)
        if callable(click_input):
            click_input()
            return
        else:
            browse.click_input()

    def _wait_file_chooser(self) -> Any:
        deadline = time.monotonic() + self.navigation_timeout
        while time.monotonic() < deadline:
            chooser = self._find_file_chooser()
            if chooser is not None:
                return chooser
            time.sleep(0.2)
        debug = getattr(self, "_browse_control_debug", [])
        compact = [
            item
            for item in debug
            if item.get("enabled") and item.get("top", 0) < 250
        ][:30]
        raise RuntimeError(
            "点击文件浏览按钮后未打开金蝶Excel文件选择窗口；控件诊断="
            + repr(compact)
        )

    _IMPORT_TOOLBAR_ACTIONS = {
        0: ("validate", ("引入校验", "导入校验", "校验")),
        1: ("import", ("单据引入", "单据导入", "引入")),
    }

    def _find_import_action_control(self, dialog_handle: int, action: str) -> Any | None:
        """Find a named import action when the KIS build exposes toolbar text."""
        labels = next(
            (labels for key, labels in self._IMPORT_TOOLBAR_ACTIONS.values() if key == action),
            (),
        )
        if not labels:
            return None
        try:
            dialog = self._dialog(dialog_handle)
            controls = self._legacy_descendants(dialog)
        except Exception:
            return None
        matches = []
        for control in controls:
            if not self._control_is_enabled(control):
                continue
            text = self._control_text(control)
            if any(text == label or text.startswith(f"{label}(") for label in labels):
                matches.append(control)
        return matches[-1] if matches else None

    @staticmethod
    def _click_control(control: Any) -> bool:
        for method_name in ("invoke", "click", "click_input"):
            method = getattr(control, method_name, None)
            if callable(method):
                method()
                return True
        return False

    def _click_toolbar_button_by_native_order(self, dialog_handle: int, button_index: int) -> bool:
        """Use the real native toolbar button order before using screen coordinates."""
        import win32gui

        try:
            left, top, right, bottom = win32gui.GetWindowRect(int(dialog_handle))
        except Exception:
            return False
        candidates = []
        for item in self._native_child_metadata(dialog_handle):
            class_name = item["class"].casefold()
            if not item["enabled"] or not any(
                marker in class_name
                for marker in ("button", "commandbutton", "picturebox")
            ):
                continue
            # Import-dialog toolbar controls are in the first band below the title bar.
            if not (top + 15 <= item["top"] <= top + 100):
                continue
            if item["right"] <= left or item["left"] >= right:
                continue
            candidates.append(item)
        candidates.sort(key=lambda item: (item["top"], item["left"]))
        if button_index >= len(candidates):
            return False
        self._post_native_button_click(int(candidates[button_index]["handle"]))
        return True

    def _click_toolbar_button_by_coordinates(self, dialog_handle: int, button_index: int) -> None:
        from pywinauto import mouse

        mouse.click(coords=self._toolbar_point(dialog_handle, button_index))

    @staticmethod
    def _toolbar_point(dialog_handle: int, button_index: int) -> tuple[int, int]:
        import win32gui

        left, top, _, _ = win32gui.GetWindowRect(int(dialog_handle))
        return left + 42 + button_index * 60, top + 46

    def _click_toolbar_button(self, dialog_handle: int, button_index: int) -> None:
        self._activate_window_handle(dialog_handle)
        action = self._IMPORT_TOOLBAR_ACTIONS.get(button_index, ("", ()))[0]
        named = self._find_import_action_control(dialog_handle, action)
        if named is not None and self._click_control(named):
            return
        if self._click_toolbar_button_by_native_order(dialog_handle, button_index):
            return
        self._click_toolbar_button_by_coordinates(dialog_handle, button_index)

    def _result_text(self, dialog_handle: int) -> str:
        text_boxes = self._dialog_text_boxes(dialog_handle)
        result_box = self._bottommost_text_box(text_boxes)
        return self._control_text(result_box) if result_box is not None else ""

    def _clear_result_text(self, dialog_handle: int) -> None:
        text_boxes = self._dialog_text_boxes(dialog_handle)
        result_box = self._bottommost_text_box(text_boxes)
        if result_box is None:
            raise RuntimeError("金蝶采购申请引入窗口中未找到结果区域")
        result_box.set_edit_text("")
        if self._control_text(result_box):
            raise RuntimeError("金蝶采购申请引入结果区域无法清空，请关闭引入窗口后重试")

    @staticmethod
    def _text_box_top(control: Any) -> int:
        try:
            return int(control.rectangle().top)
        except Exception:
            return 0

    def _topmost_text_box(self, controls: list[Any]) -> Any | None:
        return min(controls, key=self._text_box_top, default=None)

    def _bottommost_text_box(self, controls: list[Any]) -> Any | None:
        return max(controls, key=self._text_box_top, default=None)

    def _wait_result(self, dialog_handle: int, markers: tuple[str, ...], previous: str) -> str:
        deadline = time.monotonic() + self.import_timeout
        last_text = previous
        while time.monotonic() < deadline:
            try:
                last_text = self._result_text(dialog_handle)
            except Exception:
                if any(marker in last_text for marker in markers):
                    return last_text
                raise RuntimeError("金蝶采购申请引入窗口意外关闭，无法确认执行结果")
            if last_text != previous and any(marker in last_text for marker in markers):
                return last_text
            time.sleep(0.25)
        raise TimeoutError(f"金蝶采购申请处理超时：{last_text or '未返回结果'}")

    def _validate_import(self, dialog_handle: int) -> str:
        self._clear_result_text(dialog_handle)
        self._click_toolbar_button(dialog_handle, 0)
        result = self._wait_result(dialog_handle, ("校验结束", "校验失败"), "")
        failed = re.search(r"(\d+)\s*行校验失败", result)
        if (failed and int(failed.group(1)) > 0) or "校验结束" not in result:
            raise RuntimeError(f"金蝶采购申请校验失败：{result.strip()}")
        return result

    def _run_document_import(self, dialog_handle: int) -> str:
        self._clear_result_text(dialog_handle)
        try:
            self._click_toolbar_button(dialog_handle, 1)
            result = self._wait_result(
                dialog_handle, ("引入结束", "导入结束", "引入失败", "导入失败"), "",
            )
        except (RuntimeError, TimeoutError, OSError) as exc:
            raise PurchaseImportUncertain(f"未能确认金蝶单据引入结果，请先在金蝶查单：{exc}") from exc
        # KIS appends the failure count to every summary, so a successful
        # result can still contain "0 张单据引入失败".
        failure_match = re.search(
            r"(\d+)\s*(?:张|行)?\s*(?:单据)?\s*(?:引入|导入)失败",
            result,
        )
        if (re.search(r"[\]】]\s*(?:引入|导入)失败", result)
                or failure_match and int(failure_match.group(1)) > 0
                or not failure_match and any(marker in result for marker in ("引入失败", "导入失败"))):
            if re.search(r"[\]】]\s*(?:引入|导入)成功", result):
                raise PurchaseImportUncertain(f"金蝶返回了成功和失败记录，请先查单：{result.strip()}")
            raise RuntimeError(f"金蝶采购申请单据引入失败：{result.strip()}")
        return result

    def execute(self, source_path: Path) -> dict[str, str]:
        source = Path(source_path)
        if not source.is_file():
            raise FileNotFoundError(f"金蝶采购申请导入文件不存在：{source}")
        purchase_window = self._open_purchase_window()
        import_dialog = self._open_import_dialog(purchase_window, source)
        self._select_import_file(import_dialog, source)
        imported = self._run_document_import(import_dialog)
        return {
            "status": "completed",
            "message": imported.strip(),
            "file_path": str(source),
        }
