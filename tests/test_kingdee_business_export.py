from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.kingdee_business_export import Win32KingdeeBusinessExportAutomation
from app.kingdee_data_export import KINGDEE_EXPORT_DEFINITIONS


class KingdeeBusinessExportTests(unittest.TestCase):
    def test_export_resolves_only_native_kis_owned_handles(self):
        driver = Win32KingdeeBusinessExportAutomation()
        desktop = Mock()
        desktop.windows.side_effect = AssertionError("Desktop-wide UIA can block")
        wrapper = SimpleNamespace(handle=20)
        desktop.window.return_value.wrapper_object.return_value = wrapper

        def enum(callback, context):
            for handle in (10, 20, 30):
                callback(handle, context)

        with (patch.object(driver, "_desktop", return_value=desktop),
              patch.object(driver, "_window_process_name", side_effect=lambda w: "KdMain.exe" if w.handle != 10 else "Other.exe"),
              patch("win32gui.EnumWindows", side_effect=enum),
              patch("win32gui.IsWindowVisible", side_effect=lambda h: h != 30),
              patch("win32process.GetWindowThreadProcessId", side_effect=lambda h: (0, h))):
            self.assertEqual(driver._visible_windows("uia"), [wrapper])
        desktop.window.assert_called_once_with(handle=20)

    def test_click_window_point_uses_pywinauto_mouse_for_legacy_menu(self):
        with (
            patch("win32gui.GetWindowRect", return_value=(144, 160, 1127, 955)),
            patch("pywinauto.mouse.move") as move,
            patch("pywinauto.keyboard.send_keys") as send_keys,
            patch("app.kingdee_business_export.time.sleep") as sleep,
        ):
            Win32KingdeeBusinessExportAutomation._click_window_point(11472460, 160, 135)

        move.assert_called_once_with(coords=(304, 295))
        sleep.assert_any_call(0.6)
        send_keys.assert_called_once_with("{ENTER}", pause=0.2)

    def test_activate_window_handle_does_not_show_visible_window(self):
        with (
            patch("win32gui.IsIconic", return_value=False),
            patch("win32gui.ShowWindow") as show_window,
            patch("win32gui.GetForegroundWindow", return_value=0),
            patch("win32api.GetCurrentThreadId", return_value=100),
            patch("win32gui.BringWindowToTop"),
            patch("win32gui.SetForegroundWindow"),
        ):
            Win32KingdeeBusinessExportAutomation._activate_window_handle(321)

        show_window.assert_not_called()

    def test_activate_window_handle_restores_minimized_kis_window_without_resizing(self):
        with (
            patch("win32gui.IsIconic", return_value=True),
            patch("win32gui.ShowWindow") as show_window,
            patch("win32gui.GetForegroundWindow", return_value=0),
            patch("win32api.GetCurrentThreadId", return_value=100),
            patch("win32gui.BringWindowToTop"),
            patch("win32gui.SetForegroundWindow"),
        ):
            Win32KingdeeBusinessExportAutomation._activate_window_handle(321)

        show_window.assert_called_once_with(321, 9)

    def test_legacy_file_menu_shortcut_sends_alt_f_only(self):
        with patch("win32api.keybd_event") as keybd_event:
            Win32KingdeeBusinessExportAutomation._send_legacy_export_shortcut()

        key_codes = [call.args[0] for call in keybd_event.call_args_list]
        self.assertEqual(key_codes, [0x12, ord("F"), ord("F"), 0x12])

    def test_legacy_export_shortcut_distinguishes_stock_export_action(self):
        self.assertEqual(Win32KingdeeBusinessExportAutomation._legacy_export_shortcut_for_action("引出"), "o")
        self.assertEqual(Win32KingdeeBusinessExportAutomation._legacy_export_shortcut_for_action("数据引出"), "e")

    def test_wait_exact_control_ignores_matching_text_outside_kis_main(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeControl:
            def __init__(self, text):
                self.text = text

            def window_text(self):
                return self.text

        expected = FakeControl("确定")
        external = FakeControl("确定")

        class FakeRoot(FakeControl):
            def __init__(self, text, children):
                super().__init__(text)
                self.children = children

            def descendants(self):
                return self.children

        kis_main = FakeRoot("采购管理(供应链)系统 - [主界面]", [expected])
        other_app = FakeRoot("ChatGPT", [external])
        automation._find_main_window = lambda: kis_main
        automation._visible_windows = lambda _backend="uia": [kis_main, other_app]

        self.assertIs(automation._wait_exact_control("确定", timeout=0.1), expected)

    def test_find_main_window_accepts_logged_in_kis_module_title(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeWindow:
            def __init__(self, text):
                self.text = text
                self.handle = id(self)

            def window_text(self):
                return self.text

        expected = FakeWindow("即时库存查询-仓存管理 - [主界面]")
        automation._visible_windows = lambda _backend="uia": [
            FakeWindow("桌面申请管理系统"),
            expected,
        ]

        self.assertIs(automation._find_main_window(), expected)

    def test_find_main_window_uses_kdmain_process_when_module_title_changes(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeWindow:
            def __init__(self, text, process_name):
                self.text = text
                self.process_name = process_name

            def window_text(self):
                return self.text

        expected = FakeWindow("采购管理(供应链)系统 - [采购申请单序时簿]", "KdMain.exe")
        automation._visible_windows = lambda _backend="uia": [expected]
        automation._window_process_name = lambda window: window.process_name

        self.assertIs(automation._find_main_window(), expected)

    def test_find_main_window_prefers_real_main_title_over_blank_kdmain_helper(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeWindow:
            def __init__(self, text, process_name):
                self.text = text
                self.process_name = process_name

            def window_text(self):
                return self.text

        expected = FakeWindow("收料通知单 - 新增-采购管理 - [主界面]", "KdMain.exe")
        helper = FakeWindow("", "KdMain.exe")
        automation._visible_windows = lambda _backend="uia": [expected, helper]
        automation._window_process_name = lambda window: window.process_name

        self.assertIs(automation._find_main_window(), expected)

    def test_find_main_window_falls_back_to_win32_for_vb6_kis_console(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeWindow:
            def __init__(self, text, process_name):
                self.text = text
                self.process_name = process_name

            def window_text(self):
                return self.text

        expected = FakeWindow("KIS主控台", "KdMain.exe")
        automation._visible_windows = lambda backend="uia": (
            [] if backend == "uia" else [FakeWindow("", "KdMain.exe"), expected]
        )
        automation._window_process_name = lambda window: window.process_name

        self.assertIs(automation._find_main_window(), expected)

    def test_find_main_window_prefers_business_main_with_function_code_control(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeWindow:
            def __init__(self, text):
                self.text = text
                self.handle = id(self)

            def window_text(self):
                return self.text

        console = FakeWindow("KIS主控台")
        business = FakeWindow("采购申请单 - 维护-采购管理 - [采购申请单序时簿]")
        automation._visible_windows = lambda backend="uia": (
            [] if backend == "uia" else [console, business]
        )
        automation._window_process_name = lambda _window: "KdMain.exe"
        automation._find_legacy_function_code_control = lambda window_handle: (
            10 if window_handle is business else None
        )

        self.assertIs(automation._find_main_window(), business)

    def test_function_code_mapping_uses_verified_kis_codes(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        self.assertEqual(automation.FUNCTION_CODES["采购申请单-维护"], "14008")
        self.assertEqual(automation.FUNCTION_CODES["采购订单-维护"], "14010")
        self.assertEqual(automation.FUNCTION_CODES["收料通知单-维护"], "14015")
        self.assertNotIn("即时库存查询", automation.FUNCTION_CODES)
        self.assertTrue(
            automation._function_code_entry_matches(
                "14008|采购申请单 - 维护",
                "14008",
                "采购申请单-维护",
            )
        )

    def test_clear_function_code_control_selects_full_vb6_autocomplete_text(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeControl:
            text = "14008|采购申请11804840154010008 - 维护"

            def click_input(self):
                calls.append("click")

            def type_keys(self, keys, pause=0):
                calls.append(keys)
                if keys == "{HOME}+{END}{BACKSPACE}":
                    self.text = ""

            def window_text(self):
                return self.text

        control = FakeControl()

        automation._clear_function_code_control(control)

        self.assertEqual(control.window_text(), "")
        self.assertIn("{HOME}+{END}{BACKSPACE}", calls)
        self.assertTrue(
            automation._function_code_entry_matches(
                "14010|采购订单 14010 维护",
                "14010",
                "采购订单-维护",
            )
        )
        self.assertTrue(
            automation._function_code_entry_matches(
                "14010|采购订单 140104010 维护",
                "14010",
                "采购订单-维护",
            )
        )
        self.assertFalse(
            automation._function_code_entry_matches(
                "1400814010",
                "14008",
                "采购申请单-维护",
            )
        )
        self.assertEqual(
            automation._function_search_point(
                (863, 163, 1062, 177),
                (863, 160, 1085, 181),
            ),
            (1073, 170),
        )

    def test_open_business_window_uses_function_code_for_legacy_kis_main(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMain:
            handle = 321

            def restore(self):
                calls.append(("restore",))

            def set_focus(self):
                calls.append(("focus",))

        main = FakeMain()
        automation.navigation_timeout = 5
        automation._find_main_window = lambda: main
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._is_legacy_main_window = lambda _window: True
        automation._open_business_window_by_code = lambda window, code, title: calls.append(
            ("code", window.handle, code, title)
        ) or 654

        result = automation._open_business_window(
            ("供应链", "采购管理", "采购申请", "采购申请单-维护"),
            "采购申请单-维护",
        )

        self.assertEqual(result, 654)
        self.assertIn(("activate", 321), calls)
        self.assertIn(("code", 321, "14008", "采购申请单-维护"), calls)
        self.assertNotIn(("restore",), calls)

    def test_open_stock_window_uses_click_navigation_without_function_code(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMain:
            handle = 321

        main = FakeMain()
        automation._find_main_window = lambda: main
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._is_legacy_main_window = lambda _window: True
        automation._return_to_kis_console = lambda window: calls.append(("console", window.handle)) or window
        automation._open_stock_window_by_click = lambda window: calls.append(("stock_click", window.handle)) or 987

        result = automation._open_business_window(
            ("供应链", "仓存管理", "库存查询", "即时库存查询"),
            "即时库存查询",
        )

        self.assertIsInstance(result, int)
        self.assertNotIn(("code", 321, "18048", "即时库存查询"), calls)
        self.assertIn(("console", 321), calls)
        self.assertIn(("stock_click", 321), calls)

    def test_open_stock_window_returns_to_console_before_click_navigation(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMain:
            handle = 321

        main = FakeMain()
        console = FakeMain()
        console.handle = 654
        automation._find_main_window = lambda: main
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._is_legacy_main_window = lambda _window: True
        automation._return_to_kis_console = lambda window: calls.append(("console", window.handle)) or console
        automation._open_stock_window_by_click = lambda window: calls.append(("stock_click", window.handle)) or 987

        result = automation._open_business_window(
            ("供应链", "仓存管理", "库存查询", "即时库存查询"),
            "即时库存查询",
        )

        self.assertEqual(result, 987)
        self.assertEqual(calls, [("activate", 321), ("console", 321), ("stock_click", 654)])

    def test_return_to_kis_console_clicks_the_console_control(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.navigation_timeout = 5
        calls = []

        class FakeMain:
            handle = 321

            def window_text(self):
                return "采购申请单 - 维护-采购管理 - [主界面]"

        class FakeControl:
            def click_input(self):
                calls.append("click_console")

        console = FakeMain()
        console.handle = 654
        automation._find_exact_control = lambda roots, label: FakeControl() if label == "主控台" else None
        automation._find_main_window = lambda: console
        automation._control_text = lambda window: "KIS主控台" if window is console else window.window_text()

        with patch("app.kingdee_business_export.time.sleep"):
            result = automation._return_to_kis_console(FakeMain())

        self.assertIs(result, console)
        self.assertEqual(calls, ["click_console"])

    def test_return_to_kis_console_accepts_legacy_console_without_a_title_change(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.navigation_timeout = 5
        calls = []

        class FakeMain:
            handle = 321

            def window_text(self):
                return "采购申请单 - 维护-采购管理 - [主界面]"

        class FakeControl:
            def click_input(self):
                calls.append("click_console")

        main = FakeMain()
        automation._find_exact_control = lambda roots, label: FakeControl() if label == "主控台" else None
        automation._find_main_window = lambda: main
        automation._control_text = lambda window: window.window_text()

        with patch("app.kingdee_business_export.time.sleep"):
            result = automation._return_to_kis_console(main)

        self.assertIs(result, main)
        self.assertEqual(calls, ["click_console"])

    def test_return_to_kis_console_uses_the_legacy_console_tab_position(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMain:
            handle = 321

            def window_text(self):
                return "生产领料 - 维护-仓存管理 - [生产领料序时簿]"

        main = FakeMain()
        automation._find_exact_control = lambda _roots, _label: None
        automation._find_main_window = lambda: main
        automation._control_text = lambda window: window.window_text()

        with patch("win32gui.GetWindowRect", return_value=(0, 0, 1920, 1080)), patch(
            "pywinauto.mouse.click", side_effect=lambda **kwargs: calls.append(kwargs["coords"])
        ), patch("app.kingdee_business_export.time.sleep"):
            result = automation._return_to_kis_console(main)

        self.assertIs(result, main)
        self.assertEqual(calls, [(48, 115)])

    def test_stock_click_navigation_enters_supply_chain_before_opening_immediate_inventory(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMain:
            handle = 321

        automation._wait_business_or_filter_window = lambda title: calls.append(("wait", title)) or 987
        with patch("win32gui.GetWindowRect", return_value=(100, 50, 1100, 850)), patch(
            "pywinauto.mouse.click", side_effect=lambda **kwargs: calls.append(("click", kwargs["coords"]))
        ), patch(
            "pywinauto.mouse.double_click", side_effect=lambda **kwargs: calls.append(("double_click", kwargs["coords"]))
        ), patch("app.kingdee_business_export.time.sleep"):
            result = automation._open_stock_window_by_click(FakeMain())

        self.assertEqual(result, 987)
        self.assertEqual(
            [item for item in calls if item[0] in {"click", "double_click"}],
            [
                ("click", (116, 401)),
                ("click", (226, 457)),
                ("click", (386, 368)),
                ("double_click", (685, 246)),
            ],
        )

    def test_activate_stock_search_result_double_clicks_legacy_result_row_when_control_is_hidden(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation._wait_exact_control = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("hidden"))

        with patch("win32gui.GetWindowRect", return_value=(100, 50, 1100, 850)), patch(
            "pywinauto.mouse.double_click"
        ) as double_click, patch("app.kingdee_business_export.time.sleep"):
            automation._activate_stock_search_result(321)

        double_click.assert_called_once_with(coords=(685, 246), interval=0.12)

    def test_wait_business_or_filter_window_reads_legacy_win32_dialogs(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.navigation_timeout = 0.2
        calls = []

        class FakeDialog:
            handle = 777

            def window_text(self):
                return "条件过滤"

        def visible_windows(backend="uia"):
            calls.append(backend)
            return [FakeDialog()] if backend == "win32" else []

        automation._visible_windows = visible_windows

        self.assertEqual(automation._wait_business_or_filter_window("采购订单-维护"), 777)
        self.assertIn("win32", calls)

    def test_stock_window_timeout_does_not_claim_function_code_navigation(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.navigation_timeout = 0
        automation._visible_windows = lambda _backend="uia": []

        with self.assertRaisesRegex(RuntimeError, "库存菜单已点击") as raised:
            automation._wait_business_or_filter_window("即时库存查询")

        self.assertNotIn("功能代码", str(raised.exception))

    def test_confirm_default_scheme_returns_verified_main_window(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeButton:
            def click_input(self):
                calls.append("confirm")

        automation._wait_exact_control = lambda _label, timeout=0: FakeButton()
        automation._find_main_window = lambda: (_ for _ in ()).throw(
            AssertionError("must not guess the business window after closing the filter")
        )
        automation._visible_windows = lambda _backend="uia": []

        self.assertIsNone(automation._confirm_default_scheme(777))
        self.assertEqual(calls, ["confirm"])

    def test_confirm_default_scheme_finds_vb6_button_inside_given_window(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeButton:
            def window_text(self):
                return "确定(O)"

            def click_input(self):
                calls.append("confirm")

        class FakeWindow:
            def window_text(self):
                return "条件过滤"

            def descendants(self):
                return [FakeButton()]

        class FakeWindowSpec:
            def wrapper_object(self):
                return FakeWindow()

        class FakeDesktop:
            def window(self, handle):
                calls.append(("window", handle))
                return FakeWindowSpec()

        automation._desktop = lambda backend="uia": FakeDesktop()
        automation._wait_exact_control = lambda _label, timeout=0: (_ for _ in ()).throw(
            RuntimeError("UIA cannot see VB6 button")
        )
        automation._find_main_window = lambda: (_ for _ in ()).throw(
            AssertionError("must not guess the business window after closing the filter")
        )

        self.assertIsNone(automation._confirm_default_scheme(777))
        self.assertIn(("window", 777), calls)
        self.assertIn("confirm", calls)

    def test_invoke_export_selects_excel_97_format_then_saves_target_file(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeControl:
            def __init__(self, label):
                self.label = label

            def window_text(self):
                return self.label

            def click_input(self):
                calls.append(("click", self.label))

        class FakeFormatWindow:
            def descendants(self):
                return [FakeControl("确定")]

        automation._invoke_file_menu_action = lambda handle, action: calls.append(("menu", handle, action))
        automation._select_export_format = lambda label, timeout=0: (
            calls.append(("click", label)),
            FakeFormatWindow(),
        )[1]
        automation._wait_export_control = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("format confirm should be found in the selected format window")
        )
        automation._save_export_file = lambda path: calls.append(("save_path", path.name))

        automation._invoke_export(101, "数据引出", "请购文件", Path("请购.xls"))

        self.assertEqual(
            [call for call in calls if call[0] == "click"],
            [
                ("click", "MS Excel 97-2002 (*.xls)"),
                ("click", "确定"),
            ],
        )
        self.assertIn(("menu", 101, "数据引出"), calls)
        self.assertIn(("save_path", "请购.xls"), calls)

    def test_wait_export_control_finds_control_in_export_dialog(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        class FakeControl:
            def window_text(self):
                return "确定(O)"

        class FakeRoot:
            handle = 123

            def window_text(self):
                return "引出 '采购申请单序时簿'"

            def descendants(self):
                return [FakeControl()]

        automation._visible_windows = lambda backend="uia": [] if backend == "uia" else [FakeRoot()]
        automation._window_process_name = lambda _window: "KdMain.exe"

        self.assertIsNotNone(automation._wait_export_control("确定", timeout=0.1))

    def test_select_export_format_supports_legacy_listbox_items(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []
        backends = []

        class FakeNonListControl:
            def window_text(self):
                return ""

            def class_name(self):
                return "Edit"

            def texts(self):
                calls.append(("unexpected_texts", "Edit"))
                return []

        class FakeListBox:
            def window_text(self):
                return ""

            def class_name(self):
                return "ThunderRT6ListBox"

            def texts(self):
                return ["", "MS Excel 97-2002 (*.xls)", "MS Excel 2007-2019 (*.xlsx)"]

            def select(self, text):
                calls.append(("select", text))

        class FakeRoot:
            def window_text(self):
                return "引出 '采购申请单序时簿'"

            def is_enabled(self):
                return True

            def descendants(self):
                return [FakeNonListControl(), FakeListBox()]

        class FakeDisabledExportRoot:
            def window_text(self):
                return "引出 '旧采购申请单序时簿'"

            def is_enabled(self):
                return False

            def descendants(self):
                calls.append(("unexpected_descendants", "disabled_export"))
                return [FakeListBox()]

        class FakeBusinessRoot:
            def window_text(self):
                return "采购管理(供应链)系统 - [采购订单序时簿]"

            def descendants(self):
                calls.append(("unexpected_descendants", "business"))
                return []

        def visible_windows(backend="uia"):
            backends.append(backend)
            return [] if backend == "uia" else [
                FakeRoot(),
                FakeDisabledExportRoot(),
                FakeBusinessRoot(),
            ]

        automation._visible_windows = visible_windows
        automation._window_process_name = lambda _window: "KdMain.exe"

        automation._select_export_format("MS Excel 97-2002 (*.xls)", timeout=0.1)

        self.assertEqual(backends[0], "win32")
        self.assertEqual(calls, [("select", "MS Excel 97-2002 (*.xls)")])

    def test_invoke_file_menu_action_selects_matching_legacy_menu_item(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeMenuItem:
            def __init__(self, text, children=None):
                self._text = text
                self._children = children or []

            def text(self):
                return self._text

            def sub_menu(self):
                return FakeMenu(self._children)

            def select(self):
                calls.append(("select", self._text))

        class FakeMenu:
            def __init__(self, items):
                self._items = items

            def items(self):
                return self._items

        class FakeWindow:
            def restore(self):
                raise AssertionError("maximized Kingdee window must not be restored to normal size")

            def set_focus(self):
                calls.append(("focus",))

            def menu(self):
                return FakeMenu([
                    FakeMenuItem("文件(&F)", [FakeMenuItem("打印(&P)"), FakeMenuItem("引出(&O)...")]),
                    FakeMenuItem("查看(&V)"),
                ])

        class FakeDesktop:
            def window(self, handle):
                calls.append(("window", handle))
                return FakeWindow()

        automation._desktop = lambda backend="uia": FakeDesktop()
        automation._invoke_file_menu_action(201, "引出")

        self.assertIn(("select", "引出(&O)..."), calls)

    def test_invoke_file_menu_action_keeps_legacy_child_focus_for_export_shortcut(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeWindow:
            def restore(self):
                calls.append(("restore",))

            def set_focus(self):
                calls.append(("focus",))

            def type_keys(self, keys, **kwargs):
                calls.append(("type_keys", keys, kwargs))

        class FakeDesktop:
            def window(self, handle):
                calls.append(("window", handle))
                return FakeWindow()

        automation._desktop = lambda backend="uia": FakeDesktop()
        automation._is_legacy_window_handle = lambda _handle: True
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._send_legacy_export_shortcut = lambda: calls.append(("alt_f",))
        automation._click_window_point = lambda *_args: self.fail("legacy export must not rely on menu coordinates")

        with patch("pywinauto.keyboard.send_keys") as send_keys:
            automation._invoke_file_menu_action(201, "引出")

        self.assertIn(("activate", 201), calls)
        self.assertNotIn(("restore",), calls)
        self.assertNotIn(("focus",), calls)
        self.assertIn(("alt_f",), calls)
        send_keys.assert_called_once_with("o", pause=0.2)
        self.assertLess(
            calls.index(("activate", 201)),
            calls.index(("alt_f",)),
        )

    def test_legacy_data_export_clicks_the_visible_menu_item(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class MenuItem:
            def Click(self, **kwargs):
                calls.append(("click", kwargs))

        automation._is_legacy_window_handle = lambda _handle: True
        automation._activate_window_handle = lambda _handle: calls.append("activate")
        automation._send_legacy_export_shortcut = lambda: calls.append("open_file_menu")
        automation._find_accessible_menu_item = lambda handle, text: calls.append(("find", handle, text)) or MenuItem()

        with patch("app.kingdee_business_export.time.sleep"):
            automation._invoke_file_menu_action(201, "数据引出")

        self.assertEqual(
            calls,
            [
                "activate",
                "open_file_menu",
                ("find", 201, "数据引出"),
                ("click", {"simulateMove": False, "waitTime": 0.2}),
            ],
        )

    def test_save_export_file_selects_existing_target_then_clicks_save(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeItem:
            def window_text(self):
                return "库存.xls"

            def select(self):
                calls.append(("select", "库存.xls"))

        class FakeButton:
            def window_text(self):
                return "保存(S)"

            def invoke(self):
                calls.append(("click", "保存(S)"))

        class FakeRawWindow:
            handle = 55

            def window_text(self):
                return "选择 EXCEL 文件"

            def is_enabled(self):
                return True

        class FakeBusinessWindow:
            handle = 66

            def window_text(self):
                return "采购管理(供应链)系统 - [采购订单序时簿]"

        class FakeStaleWindow:
            handle = 77

            def window_text(self):
                return "选择 EXCEL 文件"

            def is_enabled(self):
                return False

        class FakeDialog:
            def descendants(self, control_type=None):
                if control_type == "ListItem":
                    return [FakeItem()]
                if control_type == "Button":
                    return [FakeButton()]
                return []

        class FakeDesktop:
            def window(self, handle):
                if handle == 66:
                    calls.append(("unexpected_window", handle))
                if handle == 77:
                    calls.append(("unexpected_stale_window", handle))
                self.handle = handle
                return FakeDialog()

        automation._visible_windows = lambda _backend="uia": [
            FakeStaleWindow(),
            FakeRawWindow(),
            FakeBusinessWindow(),
        ]
        automation._foreground_window_handle = lambda: 0
        automation._window_process_name = lambda window: "KdMain.exe" if window.handle == 66 else ""
        automation._desktop = lambda _backend="uia": FakeDesktop()
        target = Path(r"C:\demo-fixtures\erp-exports\库存.xls")

        automation._save_export_file(target)

        self.assertNotIn(("unexpected_window", 66), calls)
        self.assertNotIn(("unexpected_stale_window", 77), calls)
        self.assertEqual(calls[0], ("select", "库存.xls"))
        self.assertEqual(calls[1], ("click", "保存(S)"))

    def test_save_export_file_enters_filename_when_target_is_missing(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []

        class FakeRawWindow:
            handle = 88

            def window_text(self):
                return "选择 EXCEL 文件"

            def is_enabled(self):
                return True

        class FakeEdit:
            def class_name(self):
                return "Edit"

            def set_edit_text(self, text):
                calls.append(("filename", text))

        class FakeButton:
            def window_text(self):
                return "保存(S)"

            def invoke(self):
                calls.append(("click", "保存(S)"))

        class FakeDialog:
            def descendants(self, control_type=None):
                if control_type == "ListItem":
                    return []
                if control_type == "Button":
                    return [FakeButton()]
                return [FakeEdit()]

        class FakeDesktop:
            def window(self, handle):
                return FakeDialog()

        automation._visible_windows = lambda _backend="uia": [FakeRawWindow()]
        automation._foreground_window_handle = lambda: 88
        automation._desktop = lambda _backend="uia": FakeDesktop()

        with patch("app.kingdee_business_export.time.monotonic", side_effect=[0, 0, 46]), patch(
            "app.kingdee_business_export.time.sleep"
        ):
            automation._save_export_file(Path(r"C:\demo-fixtures\erp-exports\待入库.xls"))

        self.assertEqual(
            calls,
            [("filename", str(Path(r"C:\demo-fixtures\erp-exports\待入库.xls").resolve())), ("click", "保存(S)")],
        )

    def test_business_window_title_aliases_match_actual_sequence_book_windows(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)

        self.assertTrue(automation._matches_business_window_title("采购申请单序时簿", "采购申请单-维护"))
        self.assertTrue(automation._matches_business_window_title("采购订单序时簿", "采购订单-维护"))
        self.assertTrue(automation._matches_business_window_title("收货单据序时簿", "收料通知单-维护"))
        self.assertTrue(automation._matches_business_window_title("库存查询", "即时库存查询"))
        self.assertFalse(automation._matches_business_window_title("采购申请单序时簿", "采购订单-维护"))

    def test_dismiss_export_confirmations_uses_win32_message_click(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []
        clicked = [False]

        class FakeControl:
            def window_text(self):
                return "是(Y)"

            def click(self):
                calls.append(("click", "是(Y)"))
                clicked[0] = True

        control = FakeControl()

        class FakeWindow:
            def window_text(self):
                return "确认另存为"

            def is_enabled(self):
                return True

            def descendants(self):
                return [] if clicked[0] else [control]

        class FakeDisabledWindow:
            def window_text(self):
                return "数据引出"

            def is_enabled(self):
                return False

            def descendants(self):
                calls.append(("unexpected_descendants", "disabled_confirmation"))
                return [FakeControl()]

        def visible_windows(backend="uia"):
            calls.append(("backend", backend))
            if len([call for call in calls if call == ("backend", backend)]) == 1:
                return []
            return [FakeWindow(), FakeDisabledWindow()]

        automation._visible_windows = visible_windows
        automation._dismiss_export_confirmations()

        self.assertIn(("backend", "win32"), calls)
        self.assertIn(("click", "是(Y)"), calls)
        self.assertNotIn(("unexpected_descendants", "disabled_confirmation"), calls)

    def test_dismiss_export_confirmations_waits_through_processing_gap_for_final_confirms(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        calls = []
        clock = [0.0]
        visible_call = [0]

        class FakeControl:
            def __init__(self, label):
                self.label = label

            def window_text(self):
                return self.label

            def click(self):
                calls.append(("click", self.label))

        class FakeWindow:
            def __init__(self, title, label):
                self.title = title
                self.control = FakeControl(label)

            def window_text(self):
                return self.title

            def is_enabled(self):
                return True

            def descendants(self):
                return [self.control]

        windows = [
            [FakeWindow("确认另存为", "是(Y)")],
            [],
            [FakeWindow("数据引出", "确定")],
            [FakeWindow("成功引出", "确定")],
            [],
        ]

        def visible_windows(backend="uia"):
            self.assertEqual(backend, "win32")
            index = visible_call[0]
            visible_call[0] += 1
            if index == 1:
                clock[0] = 7.0
            return windows[index] if index < len(windows) else []

        automation._visible_windows = visible_windows
        with patch("app.kingdee_business_export.time.monotonic", side_effect=lambda: clock[0]), patch(
            "app.kingdee_business_export.time.sleep"
        ):
            automation._dismiss_export_confirmations()

        self.assertEqual(
            calls,
            [("click", "是(Y)"), ("click", "确定"), ("click", "确定")],
        )

    def test_purchase_export_opens_module_confirms_scheme_and_exports_target(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.export_timeout = 1
        calls = []
        definition = KINGDEE_EXPORT_DEFINITIONS["requested"]

        with TemporaryDirectory() as folder:
            target = Path(folder) / definition.filename
            automation._file_signature = lambda path: None if not path.exists() else (1, path.stat().st_size)
            automation._open_business_window = lambda menu, title: calls.append(("open", menu, title)) or 100
            automation._confirm_default_scheme = lambda hwnd: calls.append(("confirm_scheme", hwnd)) or 100

            def export(hwnd, action, scheme, path):
                calls.append(("export", hwnd, action, scheme, path.name))
                path.write_bytes(b"purchase")

            automation._invoke_export = export
            automation._dismiss_export_confirmations = lambda: calls.append(("confirm_export",))

            result = automation.export_business_data(definition, target, lambda status, note: calls.append((status, note)))

        self.assertEqual(calls[0], ("opening", "正在打开请购查询"))
        self.assertIn(("open", definition.menu_path, "采购申请单-维护"), calls)
        self.assertIn(("confirm_scheme", 100), calls)
        self.assertIn(("export", 100, "数据引出", "请购文件", "请购.xls"), calls)
        self.assertEqual(result, target)

    def test_stock_export_does_not_confirm_filter_scheme(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.export_timeout = 1
        calls = []
        definition = KINGDEE_EXPORT_DEFINITIONS["stock"]

        with TemporaryDirectory() as folder:
            target = Path(folder) / definition.filename
            automation._file_signature = lambda path: None if not path.exists() else (1, path.stat().st_size)
            automation._open_business_window = lambda menu, title: calls.append(("open", menu, title)) or 200
            automation._confirm_default_scheme = lambda hwnd: calls.append(("confirm_scheme", hwnd))
            automation._invoke_export = lambda hwnd, action, scheme, path: (calls.append(("export", action, scheme)), path.write_bytes(b"stock"))
            automation._dismiss_export_confirmations = lambda: None

            automation.export_business_data(definition, target, lambda _status, _note: None)

        self.assertNotIn(("confirm_scheme", 200), calls)
        self.assertIn(("export", "引出", "库存文件"), calls)

    def test_export_requires_target_file_to_change(self):
        automation = object.__new__(Win32KingdeeBusinessExportAutomation)
        automation.export_timeout = 0.01
        definition = KINGDEE_EXPORT_DEFINITIONS["in_transit"]
        with TemporaryDirectory() as folder:
            target = Path(folder) / definition.filename
            target.write_bytes(b"old")
            automation._file_signature = lambda _path: (1, 3)
            automation._open_business_window = lambda _menu, _title: 300
            automation._confirm_default_scheme = lambda _hwnd: 300
            automation._invoke_export = lambda _hwnd, _action, _scheme, _path: None
            automation._dismiss_export_confirmations = lambda: None

            with self.assertRaisesRegex(TimeoutError, "未检测到.*文件更新"):
                automation.export_business_data(definition, target, lambda _status, _note: None)


if __name__ == "__main__":
    unittest.main()
