from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.kingdee_purchase_import import PurchaseImportUncertain, Win32KingdeePurchaseImportAutomation, confirmed_import_number


class KingdeePurchaseImportTests(unittest.TestCase):
    def test_window_lookup_does_not_enumerate_the_uia_desktop(self):
        automation = Win32KingdeePurchaseImportAutomation()
        desktop = Mock()
        desktop.windows.side_effect = AssertionError("Desktop-wide UIA can block")
        wrappers = {handle: SimpleNamespace(handle=handle) for handle in (1, 2, 3)}
        desktop.window.side_effect = lambda *, handle: Mock(wrapper_object=lambda: wrappers[handle])

        def enum(callback, context):
            for handle in (1, 2, 3):
                callback(handle, context)

        with (patch.object(automation, "_desktop", return_value=desktop),
              patch.object(automation, "_window_process_name", side_effect=lambda window: "KdMain.exe" if window.handle in (2, 3) else "Other.exe"),
              patch("win32gui.EnumWindows", side_effect=enum),
              patch("win32gui.IsWindowVisible", side_effect=lambda handle: handle != 3),
              patch("win32process.GetWindowThreadProcessId", side_effect=lambda handle: (0, handle))):
            self.assertEqual(automation._visible_windows("uia"), [wrappers[2]])
        desktop.window.assert_called_once_with(handle=2)

    def test_open_purchase_window_reuses_enabled_sequence_window(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)

        class Window:
            handle = 101

            def window_text(self):
                return "采购管理(供应链)系统 - [采购申请单序时簿]"

            def is_enabled(self):
                return True

        automation._find_import_dialog = lambda: None
        automation._visible_windows = lambda backend: [Window()]
        automation._open_business_window = lambda *_args: self.fail("must reuse the open sequence window")

        self.assertEqual(automation._open_purchase_window(), 101)

    def test_open_purchase_window_uses_sequence_window_without_confirming_filter(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Window:
            def __init__(self, handle, title, enabled):
                self.handle = handle
                self._title = title
                self._enabled = enabled

            def window_text(self):
                return self._title

            def is_enabled(self):
                return self._enabled

        automation._find_import_dialog = lambda: None
        automation._visible_windows = lambda backend: [
            Window(101, "采购管理(供应链)系统 - [采购申请单序时簿]", True),
            Window(202, "条件过滤", True),
        ]
        automation._confirm_purchase_filter = lambda handle: self.fail(
            "purchase import must not confirm the filter"
        )
        automation._open_business_window = lambda *_args: self.fail(
            "must reuse the open sequence window"
        )

        self.assertEqual(automation._open_purchase_window(), 101)
        self.assertEqual(calls, [])

    def test_open_purchase_window_confirms_default_scheme_then_waits_for_sequence(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []
        automation._find_import_dialog = lambda: None
        automation._visible_windows = lambda _backend: []
        automation._open_business_window = lambda *_args: 202
        automation._desktop = lambda _backend: type(
            "Desktop",
            (),
            {"window": lambda self, **kwargs: type(
                "Spec",
                (),
                {"window_text": lambda self: "默认方案"},
            )()},
        )()
        automation._control_text = lambda _window: "默认方案"
        automation._confirm_default_scheme = lambda handle: calls.append(("confirm", handle))
        automation._wait_window_title = lambda title: calls.append(("wait", title)) or type("Sequence", (), {"handle": 101})()

        self.assertEqual(automation._open_purchase_window(), 101)
        self.assertEqual(calls, [("confirm", 202), ("wait", "采购申请单-维护")])

    def test_open_purchase_window_confirms_filter_blocking_existing_sequence(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        sequence = Mock(handle=101)
        sequence.window_text.return_value = "采购申请单序时簿"
        sequence.is_enabled.return_value = False
        dialog = Mock(handle=202)
        dialog.window_text.return_value = "条件过滤"
        dialog.is_enabled.return_value = True
        automation._find_import_dialog = lambda: None
        automation._visible_windows = lambda _backend: [sequence, dialog]
        automation._open_business_window = Mock(side_effect=AssertionError("must reuse existing filter"))
        automation._confirm_default_scheme = Mock()
        automation._wait_window_title = Mock(return_value=Mock(handle=101))
        self.assertEqual(automation._open_purchase_window(), 101)
        automation._confirm_default_scheme.assert_called_once_with(202)
        automation._open_business_window.assert_not_called()

    def test_open_purchase_window_confirms_filter_opened_during_navigation(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        sequence = Mock(handle=101)
        sequence.window_text.return_value = "采购申请单序时簿"
        sequence.is_enabled.return_value = False
        dialog = Mock(handle=202)
        dialog.window_text.return_value = "默认方案"
        dialog.is_enabled.return_value = True
        automation._find_import_dialog = lambda: None
        automation._visible_windows = Mock(side_effect=[[], [sequence, dialog]])
        automation._open_business_window = Mock(return_value=101)
        automation._confirm_default_scheme = Mock()
        automation._wait_window_title = Mock(return_value=Mock(handle=101))
        self.assertEqual(automation._open_purchase_window(), 101)
        automation._confirm_default_scheme.assert_called_once_with(202)

    def test_open_import_dialog_uses_keyboard_navigation_without_coordinates(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class FakeDialog:
            handle = 202

        automation._find_import_dialog = lambda: None
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._select_purchase_import_menu_item = lambda handle: calls.append(("select_import", handle))
        automation._click_window_point = lambda *_args: self.fail("must not use menu coordinates")
        automation._wait_import_entry = lambda: ("import", FakeDialog())

        with patch("app.kingdee_purchase_import.time.sleep"):
            result = automation._open_import_dialog(101, Path("采购申请.XLS"))

        self.assertEqual(result, 202)
        self.assertEqual(calls[:2], [("activate", 101), ("select_import", 101)])

    def test_open_import_dialog_selects_source_when_file_chooser_appears_first(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Window:
            def __init__(self, handle):
                self.handle = handle

        entries = iter([("chooser", Window(303)), ("import", Window(202))])
        automation._find_import_dialog = lambda: None
        automation._activate_window_handle = lambda handle: calls.append(("activate", handle))
        automation._select_purchase_import_menu_item = lambda handle: calls.append(("select_import", handle))
        automation._click_window_point = lambda *_args: self.fail("must not use menu coordinates")
        automation._wait_import_entry = lambda: next(entries)
        automation._choose_source_file = lambda handle, path: calls.append(("choose", handle, path.name))

        with patch("app.kingdee_purchase_import.time.sleep"):
            result = automation._open_import_dialog(101, Path("采购申请.XLS"))

        self.assertEqual(result, 202)
        self.assertIn(("choose", 303, "采购申请.XLS"), calls)

    def test_purchase_import_menu_selects_exact_text(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class MenuItem:
            def __init__(self, text, children=()):
                self._text = text
                self._children = list(children)

            def text(self):
                return self._text

            def sub_menu(self):
                return Menu(self._children)

            def select(self):
                calls.append(self._text)

        class Menu:
            def __init__(self, items):
                self._items = list(items)

            def items(self):
                return self._items

        menu = Menu(
            [
                MenuItem(
                    "文件(F)",
                    [
                        MenuItem("数据引出(E)"),
                        MenuItem("按模板从Excel引入"),
                        MenuItem("按模板引出到Excel"),
                    ],
                )
            ]
        )
        window = type("Window", (), {"menu": lambda self: menu})()
        automation._desktop = lambda backend: type(
            "Desktop",
            (),
            {"window": lambda self, **kwargs: window},
        )()

        automation._select_purchase_import_menu_item(101)

        self.assertEqual(calls, ["按模板从Excel引入"])

    def test_purchase_import_menu_uses_exact_accessible_item_when_legacy_menu_has_no_api(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class MenuItem:
            def Click(self, **kwargs):
                calls.append(("click", kwargs))

        automation._select_standard_purchase_import_menu_item = lambda _handle: (_ for _ in ()).throw(
            RuntimeError("no standard menu")
        )
        automation._send_legacy_export_shortcut = lambda: calls.append("open_file_menu")
        automation._find_accessible_menu_item = lambda handle, text: calls.append(
            ("find", handle, text)
        ) or MenuItem()

        with patch("app.kingdee_purchase_import.time.sleep"):
            automation._select_purchase_import_menu_item(101)

        self.assertEqual(
            calls,
            [
                "open_file_menu",
                ("find", 101, "按模板从Excel引入"),
                ("click", {"simulateMove": False, "waitTime": 0.2}),
            ],
        )

    def test_validate_clears_previous_result_before_clicking(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []
        automation._clear_result_text = lambda dialog: calls.append(("clear", dialog))
        automation._click_toolbar_button = lambda dialog, index: calls.append(("click", dialog, index))
        automation._wait_result = lambda dialog, markers, previous: calls.append(
            ("wait", dialog, markers, previous)
        ) or "校验结束，1 行校验成功，0 行校验失败"

        result = automation._validate_import(202)

        self.assertEqual(calls[0], ("clear", 202))
        self.assertEqual(calls[1], ("click", 202, 0))
        self.assertEqual(calls[2][-1], "")
        self.assertIn("0 行校验失败", result)

    def test_toolbar_action_prefers_named_control_over_fixed_coordinates(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Button:
            def click_input(self):
                calls.append("named")

        automation._find_import_action_control = lambda _dialog, action: (
            Button() if action == "validate" else None
        )
        automation._activate_window_handle = lambda _dialog: calls.append("activate")
        automation._click_toolbar_button_by_native_order = lambda *_args: calls.append("native")
        automation._click_toolbar_button_by_coordinates = lambda *_args: calls.append("coordinates")

        automation._click_toolbar_button(202, 0)

        self.assertEqual(calls, ["activate", "named"])

    def test_toolbar_action_uses_native_order_before_coordinates(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []
        automation._find_import_action_control = lambda *_args: None
        automation._activate_window_handle = lambda _dialog: None
        automation._click_toolbar_button_by_native_order = lambda _dialog, index: calls.append(("native", index)) or True
        automation._click_toolbar_button_by_coordinates = lambda *_args: calls.append("coordinates")

        automation._click_toolbar_button(202, 1)

        self.assertEqual(calls, [("native", 1)])

    def test_select_import_file_does_not_write_import_dialog_text_box_directly(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Chooser:
            handle = 303

        automation._click_import_file_browse_button = lambda dialog: calls.append(
            ("browse", dialog)
        )
        automation._wait_file_chooser = lambda: Chooser()
        automation._choose_source_file = lambda chooser, path: calls.append(
            ("open", chooser, path.name)
        )

        with TemporaryDirectory() as folder:
            source = Path(folder) / "采购申请.XLS"
            source.write_bytes(b"xls")
            automation._select_import_file(202, source)

        self.assertEqual(calls, [("browse", 202), ("open", 303, "采购申请.XLS")])

    def test_find_file_chooser_accepts_standard_open_dialog_title(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)

        class Window:
            handle = 303

            def window_text(self):
                return "打开"

            def descendants(self):
                return [
                    type("Edit", (), {"class_name": lambda self: "Edit"})(),
                    type("Open", (), {"window_text": lambda self: "打开"})(),
                ]

        automation._visible_windows = lambda _backend: [Window()]

        self.assertEqual(automation._find_file_chooser().handle, 303)

    def test_find_file_chooser_accepts_untitled_dialog_with_edit_and_open_button(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)

        class Window:
            handle = 304

            def window_text(self):
                return ""

            def descendants(self):
                return [
                    type("Edit", (), {"class_name": lambda self: "Edit"})(),
                    type("Open", (), {"window_text": lambda self: "打开"})(),
                ]

        automation._visible_windows = lambda _backend: [Window()]

        self.assertEqual(automation._find_file_chooser().handle, 304)

    def test_select_import_file_clicks_browse_then_opens_default_file(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []
        automation._click_import_file_browse_button = lambda dialog: calls.append(
            ("browse", dialog)
        )
        class Chooser:
            handle = 303

        automation._wait_file_chooser = lambda: calls.append("wait_chooser") or Chooser()
        automation._choose_source_file = lambda chooser, path: calls.append(
            ("open", chooser, path.name)
        )

        with TemporaryDirectory() as folder:
            source = Path(folder) / "采购申请.XLS"
            source.write_bytes(b"xls")
            automation._select_import_file(202, source)

        self.assertEqual(
            calls,
            [("browse", 202), "wait_chooser", ("open", 303, "采购申请.XLS")],
        )

    def test_choose_source_file_never_uses_confirm_as_open_button(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Button:
            def click(self):
                calls.append("clicked")

        class FileBox:
            def class_name(self):
                return "Edit"

            def rectangle(self):
                return type("Rect", (), {"top": 100})()

            def set_edit_text(self, _value):
                return None

        class Window:
            def descendants(self):
                return [FileBox()]

        automation._desktop = lambda _backend: type(
            "Desktop",
            (),
            {"window": lambda self, **kwargs: type(
                "Spec",
                (),
                {"wrapper_object": lambda self: Window()},
            )()},
        )()
        automation._control_is_enabled = lambda _control: True
        automation._control_text = lambda _control: ""
        automation._find_exact_control = lambda _roots, text: (
            Button() if text == "确定" else None
        )

        with TemporaryDirectory() as folder:
            source = Path(folder) / "采购申请.XLS"
            source.write_bytes(b"xls")
            with self.assertRaisesRegex(RuntimeError, "未找到打开按钮"):
                automation._choose_source_file(303, source)

        self.assertEqual(calls, [])

    def test_click_import_file_browse_button_uses_rightmost_button_on_file_row(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Rect:
            def __init__(self, top, right):
                self.top = top
                self.right = right

        class Button:
            def __init__(self, top, right):
                self._rect = Rect(top, right)

            def rectangle(self):
                return self._rect

            def is_enabled(self):
                return True

            def click(self):
                calls.append(self._rect.right)

            def click_input(self):
                calls.append(self._rect.right)

        class Dialog:
            def descendants(self, **kwargs):
                return [Button(40, 400), Button(95, 550), Button(95, 670)]

        automation._dialog = lambda _handle: Dialog()
        automation._import_dialog_candidates = lambda: []
        automation._control_is_enabled = lambda control: control.is_enabled()
        automation._control_text = lambda _control: ""

        automation._click_import_file_browse_button(202)

        self.assertEqual(calls, [670])

    def test_click_import_file_browse_button_falls_back_when_standard_button_query_is_empty(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Rect:
            top = 95
            right = 670

        class Button:
            def rectangle(self):
                return Rect()

            def is_enabled(self):
                return True

            def click(self):
                calls.append("clicked")

            def click_input(self):
                calls.append("clicked")

            def class_name(self):
                return "ThunderRT6CommandButton"

        class Dialog:
            def descendants(self, **kwargs):
                if kwargs.get("control_type") == "Button":
                    return []
                return [Button()]

        automation._dialog = lambda _handle: Dialog()
        automation._import_dialog_candidates = lambda: []
        automation._control_is_enabled = lambda control: control.is_enabled()

        automation._click_import_file_browse_button(202)

        self.assertEqual(calls, ["clicked"])

    def test_click_import_file_browse_button_prefers_invoke_for_vb6_control(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []

        class Rect:
            top = 95
            right = 670

        class Button:
            def rectangle(self):
                return Rect()

            def is_enabled(self):
                return True

            def invoke(self):
                calls.append("invoked")

            def click(self):
                calls.append("clicked")

        class Dialog:
            def descendants(self, **kwargs):
                return [Button()]

        automation._dialog = lambda _handle: Dialog()
        automation._import_dialog_candidates = lambda: []
        automation._control_is_enabled = lambda control: control.is_enabled()

        automation._click_import_file_browse_button(202)

        self.assertEqual(calls, ["invoked"])

    def test_legacy_control_scan_includes_direct_child_windows(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)

        class Child:
            def __init__(self, children=()):
                self._children = list(children)

            def children(self):
                return self._children

            def descendants(self):
                return []

        leaf = Child()
        root = Child([Child([leaf])])

        controls = automation._legacy_descendants(root)

        self.assertEqual(len(controls), 3)

    def test_native_browse_click_posts_async_button_event(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        with patch("win32gui.PostMessage", return_value=True) as post_message:
            automation._post_native_button_click(707)
        post_message.assert_called_once()
        self.assertEqual(post_message.call_args.args[0], 707)

    def test_clear_result_text_preserves_import_file_path(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)

        class Rect:
            def __init__(self, top):
                self.top = top

        class TextBox:
            def __init__(self, top, value):
                self.top = top
                self.value = value

            def rectangle(self):
                return Rect(self.top)

            def set_edit_text(self, value):
                self.value = value

        file_box = TextBox(95, r"C:\采购申请.XLS")
        result_box = TextBox(220, "上次校验结果")
        automation._dialog_text_boxes = lambda _handle: [result_box, file_box]
        automation._control_text = lambda control: control.value

        automation._clear_result_text(202)

        self.assertEqual(file_box.value, r"C:\采购申请.XLS")
        self.assertEqual(result_box.value, "")
        result_box.value = "校验结束，1 行校验成功，0 行校验失败"
        self.assertEqual(automation._result_text(202), result_box.value)

    def test_execute_imports_directly_without_validation(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        calls = []
        automation._open_purchase_window = lambda: calls.append("open_purchase") or 101
        automation._open_import_dialog = lambda handle, path: calls.append(("open_dialog", handle, path.name)) or 202
        automation._select_import_file = lambda dialog, path: calls.append(("select_file", dialog, path.name))
        automation._validate_import = lambda dialog: self.fail("must skip validation")
        automation._run_document_import = lambda dialog: calls.append(("import", dialog)) or "引入结束，1 行成功"

        with TemporaryDirectory() as folder:
            source = Path(folder) / "采购申请.XLS"
            source.write_bytes(b"xls")
            result = automation.execute(source)

        self.assertEqual(
            calls,
            [
                "open_purchase",
                ("open_dialog", 101, "采购申请.XLS"),
                ("select_file", 202, "采购申请.XLS"),
                ("import", 202),
            ],
        )
        self.assertEqual(result["status"], "completed")
        self.assertIn("1 行成功", result["message"])
        self.assertNotIn("validation", result)

    def test_execute_still_reports_document_import_failure(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        automation._open_purchase_window = lambda: 101
        automation._open_import_dialog = lambda _handle, _path: 202
        automation._select_import_file = lambda _dialog, _path: None
        automation._validate_import = lambda _dialog: self.fail("must skip validation")
        automation._run_document_import = Mock(side_effect=RuntimeError("单据引入失败"))

        with TemporaryDirectory() as folder:
            source = Path(folder) / "采购申请.XLS"
            source.write_bytes(b"xls")
            with self.assertRaisesRegex(RuntimeError, "单据引入失败"):
                automation.execute(source)

    def test_file_chooser_replaces_stale_filename_with_exact_source_path(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        file_box = Mock()
        file_box.class_name.return_value = "Edit"
        file_box.rectangle.return_value.top = 100
        button = Mock()
        window = Mock()
        window.descendants.return_value = [file_box]
        window.is_visible.return_value = False
        desktop = Mock()
        desktop.window.return_value.wrapper_object.return_value = window
        automation._desktop = lambda _backend: desktop
        automation._activate_window_handle = Mock()
        automation._control_is_enabled = lambda _control: True
        automation._control_text = lambda _control: r"D:\old\wrong.xls"
        automation._find_exact_control = lambda _roots, label: button if label == "打开" else None
        with TemporaryDirectory() as folder:
            source = Path(folder) / "purchase.xls"
            source.write_bytes(b"xls")
            automation._choose_source_file(303, source)
            file_box.set_edit_text.assert_called_once_with(str(source.resolve()))
        button.click_input.assert_called_once()
        button.click.assert_not_called()

    def test_file_chooser_waits_for_open_to_close_dialog(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        automation.navigation_timeout = 0.01
        window = Mock()
        window.is_visible.side_effect = [True, False]
        with patch("app.kingdee_purchase_import.time.sleep"):
            automation._wait_source_file_opened(window)
        self.assertEqual(window.is_visible.call_count, 2)

    def test_file_chooser_remaining_open_stops_import(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        automation.navigation_timeout = 0.01
        window = Mock()
        window.is_visible.return_value = True
        with patch("app.kingdee_purchase_import.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "文件选择窗口仍未关闭"):
                automation._wait_source_file_opened(window)

    def test_execute_api_requires_verifiable_pr_number(self):
        from app import main
        session = Mock()
        with patch.object(main, "latest_kingdee_purchase_export", return_value={
            "file_path": "purchase.xls", "document_no": "PR-DEMO-0001",
        }), patch.object(main, "repair_kingdee_purchase_import_file"), \
             patch.object(main, "Win32KingdeePurchaseImportAutomation") as factory, \
             patch.object(main, "set_kingdee_purchase_import_state") as set_state, \
             patch.object(main, "confirm_kingdee_purchase_import") as confirm:
            factory.return_value.execute.return_value = {"status": "completed", "message": "引入结束"}
            result = main.execute_kingdee_purchase_import_api(session)
        confirm.assert_not_called()
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertFalse(result.get("pr_no"))
        self.assertEqual(result["document_no"], "PR-DEMO-0001")
        set_state.assert_called()
        session.commit.assert_not_called()

    def test_confirmed_number_rejects_mismatches_and_partial_results(self):
        expected = "PR-DEMO-0001"
        completed = "引入结束，1 张单据引入成功，0 张单据引入失败。"
        self.assertEqual(confirmed_import_number(completed, expected), "")
        self.assertEqual(confirmed_import_number("单据[PR-DEMO-0002]引入成功！\n" + completed, expected), "")
        self.assertEqual(confirmed_import_number(f"单据[{expected}]引入成功！", expected), "")
        self.assertEqual(confirmed_import_number(
            f"单据[{expected}]引入成功！\n" + completed.replace("0 张", "1 张"), expected), "")

    def test_log_output_timeout_does_not_treat_the_import_as_retryable(self):
        from app import main
        session = Mock()
        with patch.object(main, "latest_kingdee_purchase_export", return_value={
            "file_path": "purchase.xls", "document_no": "PR-DEMO-0001",
        }), patch.object(main, "repair_kingdee_purchase_import_file"), \
             patch.object(main, "set_kingdee_purchase_import_state") as set_state, \
             patch.object(main, "Win32KingdeePurchaseImportAutomation") as factory, \
             patch.object(main, "confirm_kingdee_purchase_import") as confirm:
            factory.return_value.execute.side_effect = PurchaseImportUncertain("结果窗口关闭")
            result = main.execute_kingdee_purchase_import_api(session)
        self.assertEqual(result["status"], "needs_confirmation")
        set_state.assert_called_with(session, "PR-DEMO-0001", "待核对引入结果")
        confirm.assert_not_called()

    def test_api_writes_back_only_a_confirmed_document_number(self):
        from app import main
        session = Mock()
        with patch.object(main, "latest_kingdee_purchase_export", return_value={
            "file_path": "purchase.xls", "document_no": "PR-DEMO-0001",
        }), patch.object(main, "repair_kingdee_purchase_import_file"), \
             patch.object(main, "set_kingdee_purchase_import_state"), \
             patch.object(main, "Win32KingdeePurchaseImportAutomation") as factory, \
             patch.object(main, "confirm_kingdee_purchase_import", return_value={"pr_no": "PR-DEMO-0001", "item_count": 2}) as confirm:
            factory.return_value.execute.return_value = {
                "status": "completed",
                "message": "单据[PR-DEMO-0001]引入成功！[追加模式]\n引入结束，1 张单据引入成功，0 张单据引入失败。",
            }
            result = main.execute_kingdee_purchase_import_api(session)
        confirm.assert_called_once_with(session, "PR-DEMO-0001", "PR-DEMO-0001")
        self.assertEqual((result["pr_no"], result["item_count"]), ("PR-DEMO-0001", 2))

    def test_run_document_import_accepts_zero_failed_summary(self):
        automation = object.__new__(Win32KingdeePurchaseImportAutomation)
        automation._clear_result_text = lambda _dialog: None
        automation._click_toolbar_button = lambda _dialog, _index: None
        automation._wait_result = lambda *_args: (
            "正在引入，请稍候...\n"
            "单据[PR-DEMO-0029]引入成功！[追加模式]\n"
            "引入结束，1 张单据引入成功，0 张单据引入失败。"
        )

        result = automation._run_document_import(202)

        self.assertIn("PR-DEMO-0029", result)


if __name__ == "__main__":
    unittest.main()
