from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook


def load_kingdee_bos_module():
    if importlib.util.find_spec("app.kingdee_bos") is None:
        return None
    return importlib.import_module("app.kingdee_bos")


class FakeAutomation:
    def __init__(self, *, result=None, error=None):
        self.calls = []
        self.result = result or {
            "status": "task_executed",
            "note": "task executed",
            "verification_required": True,
        }
        self.error = error

    def ensure_launcher(self):
        self.calls.append("ensure_launcher")

    def login_to_data_exchange(self, login_password):
        self.calls.append(("login_to_data_exchange", login_password))
        return 123

    def execute_material_import_task(self, window_handle, *, expected_rows=0):
        self.calls.append(("execute_material_import_task", window_handle, expected_rows))
        if self.error:
            raise self.error
        return dict(self.result)


class KingdeeBosWorkflowTests(unittest.TestCase):
    def test_bos_uia_windows_resolve_only_native_handles_of_the_exchange_process(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        desktop = Mock()
        desktop.windows.side_effect = AssertionError("Desktop-wide UIA can block")
        wrapper = Mock()
        desktop.window.return_value = wrapper

        def enum(callback, context):
            for handle in (10, 20, 30):
                callback(handle, context)

        with (patch("win32gui.EnumWindows", side_effect=enum),
              patch("win32gui.IsWindowVisible", side_effect=lambda h: h != 30),
              patch("win32process.GetWindowThreadProcessId", side_effect=lambda h: (0, 7 if h in (20, 30, 123) else 8))):
            self.assertEqual(automation._exchange_uia_windows(123, desktop), [wrapper])
        desktop.window.assert_called_once_with(handle=20)

    def test_open_data_exchange_falls_back_through_bos_platform_navigation(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []
        automation._find_window = lambda title: 55 if title == automation.TOOLKIT_TITLE else None
        automation._activate = lambda hwnd: calls.append(("activate", hwnd))
        class FakeGui:
            @staticmethod
            def GetClassName(_hwnd):
                return "ThunderRT6FormDC"

        automation._win32 = lambda: (object(), object(), FakeGui)
        automation._open_data_exchange_via_uia = lambda: calls.append(("uia",))
        automation._click_window_point = lambda hwnd, x, y, **kwargs: calls.append(
            ("click", hwnd, x, y, kwargs)
        )

        automation._open_data_exchange()

        self.assertEqual(calls[0], ("activate", 55))
        self.assertIn(("click", 55, 88, 408, {}), calls)
        self.assertIn(("click", 55, 370, 263, {}), calls)
        self.assertIn(("click", 55, 654, 538, {}), calls)
        self.assertNotIn(("uia",), calls)

    def test_login_window_is_accepted_while_data_exchange_is_starting(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        automation._find_window = lambda title: 77 if title == "金蝶KIS系统登录" else None

        self.assertEqual(automation._find_data_exchange_or_login_window(), 77)

    def test_legacy_login_uses_bottom_textbox_inside_login_window(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        sent = []

        class FakeApi:
            @staticmethod
            def keybd_event(*args):
                sent.append(("key",) + args)

        class FakeCon:
            WM_SETTEXT = 12
            VK_RETURN = 13
            KEYEVENTF_KEYUP = 2

        class FakeGui:
            @staticmethod
            def EnumChildWindows(_hwnd, callback, context):
                for child in (1, 2, 3):
                    callback(child, context)

            @staticmethod
            def IsWindowVisible(_hwnd):
                return True

            @staticmethod
            def GetClassName(_hwnd):
                return "ThunderRT6TextBox"

            @staticmethod
            def GetWindowRect(hwnd):
                return {
                    99: (100, 100, 500, 500),
                    1: (250, 220, 420, 240),
                    2: (250, 260, 420, 280),
                    3: (250, 700, 420, 720),
                }[hwnd]

            @staticmethod
            def SendMessage(hwnd, message, _wparam, value):
                sent.append(("text", hwnd, message, value))

            @staticmethod
            def SetFocus(hwnd):
                sent.append(("focus", hwnd))

        automation._win32 = lambda: (FakeApi, FakeCon, FakeGui)

        automation._login_via_legacy_controls(99, "temporary-secret")

        self.assertIn(("text", 2, FakeCon.WM_SETTEXT, "temporary-secret"), sent)
        self.assertNotIn(("text", 3, FakeCon.WM_SETTEXT, "temporary-secret"), sent)

    def test_exchange_workspace_is_detected_from_legacy_tree_and_list_controls(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)

        class FakeWin32Gui:
            @staticmethod
            def EnumChildWindows(_hwnd, callback, context):
                callback(1, context)
                callback(2, context)

            @staticmethod
            def IsWindowVisible(_hwnd):
                return True

            @staticmethod
            def GetClassName(hwnd):
                return "TreeView20WndClass" if hwnd == 1 else "ListView20WndClass"

        automation._win32 = lambda: (object(), object(), FakeWin32Gui)

        self.assertTrue(automation._is_exchange_workspace(88))

    def test_activate_preserves_a_visible_non_minimized_window_size(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        show_calls = []

        class FakeWin32Con:
            SW_SHOW = 5
            SW_RESTORE = 9

        class FakeWin32Gui:
            @staticmethod
            def IsIconic(_hwnd):
                return False

            @staticmethod
            def ShowWindow(hwnd, command):
                show_calls.append((hwnd, command))

            @staticmethod
            def BringWindowToTop(_hwnd):
                return None

            @staticmethod
            def SetForegroundWindow(_hwnd):
                return None

        automation._win32 = lambda: (object(), FakeWin32Con, FakeWin32Gui)

        automation._activate(88)

        self.assertEqual(show_calls, [])

    def test_activate_uses_thread_input_fallback_when_windows_rejects_foreground(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeWin32Con:
            SW_SHOW = 5
            SW_RESTORE = 9

        class FakeWin32Gui:
            @staticmethod
            def IsIconic(_hwnd):
                return True

            @staticmethod
            def ShowWindow(hwnd, command):
                calls.append(("show", hwnd, command))

            @staticmethod
            def BringWindowToTop(hwnd):
                calls.append(("bring", hwnd))

            @staticmethod
            def SetForegroundWindow(_hwnd):
                raise RuntimeError("foreground denied")

        automation._win32 = lambda: (object(), FakeWin32Con, FakeWin32Gui)
        automation._activate_with_thread_input = lambda hwnd: calls.append(("attach", hwnd))

        automation._activate(88)

        self.assertIn(("show", 88, FakeWin32Con.SW_RESTORE), calls)
        self.assertIn(("attach", 88), calls)

    def test_coordinate_click_reactivates_target_window_before_mouse_input(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeApi:
            @staticmethod
            def SetCursorPos(point):
                calls.append(("cursor", point))

            @staticmethod
            def mouse_event(*args):
                calls.append(("mouse",) + args)

        class FakeCon:
            MOUSEEVENTF_LEFTDOWN = 1
            MOUSEEVENTF_LEFTUP = 2

        class FakeGui:
            @staticmethod
            def GetWindowRect(_hwnd):
                return (100, 200, 900, 800)

        automation._win32 = lambda: (FakeApi, FakeCon, FakeGui)
        automation._activate = lambda hwnd: calls.append(("activate", hwnd))

        automation._click_window_point(88, 20, 30)

        self.assertEqual(calls[0], ("activate", 88))
        self.assertIn(("cursor", (120, 230)), calls)

    def test_named_task_flow_selects_basic_data_and_exact_exchange_action(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeControl:
            def __init__(self, text):
                self.text = text

            def window_text(self):
                return self.text

            def scroll_into_view(self):
                calls.append((self.text, "scroll"))

            def click_input(self, button="left", double=False):
                calls.append((self.text, button, double))

        basic = FakeControl("基础资料")
        task = FakeControl("物料导入")
        execute = FakeControl("执行交换任务")

        class FakeWindow:
            @staticmethod
            def descendants():
                return [task, basic]

        class FakeDesktop:
            @staticmethod
            def window(handle):
                self.assertEqual(handle, 123)
                return FakeWindow()

            @staticmethod
            def windows(**_kwargs):
                return [execute]

        automation._exchange_uia_windows = lambda hwnd, desktop: [execute]
        result = automation._execute_task_via_uia(123, desktop=FakeDesktop())

        self.assertTrue(result)
        self.assertLess(calls.index(("基础资料", "left", False)), calls.index(("物料导入", "right", False)))
        self.assertIn(("执行交换任务", "left", False), calls)

    def test_named_export_task_selects_material_category_and_exact_task(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeControl:
            def __init__(self, text):
                self.text = text

            def window_text(self):
                return self.text

            def scroll_into_view(self):
                calls.append((self.text, "scroll"))

            def click_input(self, button="left", double=False):
                calls.append((self.text, button, double))

        category = FakeControl("物料")
        material_export = FakeControl("物料导出")
        brand_export = FakeControl("商品品牌导出")
        execute = FakeControl("执行交换任务")

        class FakeWindow:
            @staticmethod
            def descendants(**_kwargs):
                return [brand_export, category, material_export]

        class FakeDesktop:
            @staticmethod
            def window(handle):
                self.assertEqual(handle, 123)
                return FakeWindow()

            @staticmethod
            def windows(**_kwargs):
                return [execute]

        automation._exchange_uia_windows = lambda hwnd, desktop: [execute]
        result = automation._execute_named_task_via_uia(
            123,
            category_name="物料",
            task_name="物料导出",
            desktop=FakeDesktop(),
        )

        self.assertTrue(result)
        self.assertLess(calls.index(("物料", "left", False)), calls.index(("物料导出", "right", False)))
        self.assertNotIn(("商品品牌导出", "right", False), calls)
        self.assertIn(("执行交换任务", "left", False), calls)

    def test_named_exchange_task_waits_for_requested_export_file(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        automation.result_timeout = 1
        calls = []

        class FakeGui:
            @staticmethod
            def IsWindow(_hwnd):
                return True

            @staticmethod
            def GetWindowText(_hwnd):
                return "数据交换平台"

        automation._win32 = lambda: (type("Api", (), {"GetCursorPos": staticmethod(lambda: (0, 0)), "SetCursorPos": staticmethod(lambda _point: None)}), object(), FakeGui)
        automation._find_window = lambda _title: None
        automation._activate = lambda _hwnd: None
        automation._trigger_named_exchange_task = lambda hwnd, category, task: calls.append((hwnd, category, task)) or "uia_named_task"
        automation._read_exchange_completion_via_uia = lambda _hwnd: ("", "")
        signatures = iter([
            None,
            (1, 6144, "partial"),
            (2, 19795456, "complete"),
            (2, 19795456, "complete"),
        ])
        signature_calls = []

        def file_signature(path):
            signature_calls.append(path)
            return next(signatures, (2, 19795456, "complete"))

        automation._file_signature = file_signature
        automation._export_workbook_ready = lambda _path, _task: len(signature_calls) >= 3

        result = automation.execute_named_exchange_task(
            456,
            category_name="物料",
            task_name="商品品牌导出",
            result_file=Path("商品品牌.XLS"),
        )

        self.assertEqual(calls, [(456, "物料", "商品品牌导出")])
        self.assertEqual(result["status"], "task_executed")
        self.assertIn("商品品牌导出", result["note"])
        self.assertGreaterEqual(len(signature_calls), 4)

    def test_material_export_is_not_ready_until_schema_sheet_exists(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        with TemporaryDirectory() as folder:
            target = Path(folder) / "物料.xlsx"
            workbook = Workbook()
            workbook.active.title = "Page1"
            workbook.save(target)
            self.assertFalse(automation._export_workbook_ready(target, "物料导出"))

            workbook.create_sheet("t_Schema")
            workbook.save(target)
            self.assertTrue(automation._export_workbook_ready(target, "物料导出"))

    def test_task_trigger_prefers_named_uia_task_after_login(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []
        automation._execute_task_via_uia = lambda hwnd: calls.append(("uia", hwnd)) or True
        automation._execute_task_via_legacy_controls = lambda hwnd: calls.append(("legacy", hwnd))

        method = getattr(automation, "_trigger_material_import_task", None)
        self.assertIsNotNone(method, "登录后应主动定位并执行名为物料导入的任务")
        mode = method(123)

        self.assertEqual(mode, "uia_named_task")
        self.assertEqual(calls, [("uia", 123)])

    def test_task_trigger_falls_back_to_legacy_controls_when_uia_is_unavailable(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []
        automation._execute_task_via_uia = lambda hwnd: calls.append(("uia", hwnd)) or False
        automation._execute_task_via_legacy_controls = lambda hwnd: calls.append(("legacy", hwnd))

        mode = automation._trigger_material_import_task(456)

        self.assertEqual(mode, "legacy_named_task")
        self.assertEqual(calls, [("uia", 456), ("legacy", 456)])

    def test_task_trigger_skips_uia_scan_for_legacy_exchange_window(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeGui:
            @staticmethod
            def GetClassName(_hwnd):
                return "ThunderRT6FormDC"

        automation._win32 = lambda: (object(), object(), FakeGui)
        automation._execute_task_via_uia = lambda hwnd: calls.append(("uia", hwnd)) or True
        automation._execute_task_via_legacy_controls = lambda hwnd: calls.append(("legacy", hwnd))

        mode = automation._trigger_material_import_task(456)

        self.assertEqual(mode, "legacy_named_task")
        self.assertEqual(calls, [("legacy", 456)])

    def test_legacy_task_flow_selects_basic_data_and_clicks_named_exchange_action(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []
        automation._select_legacy_basic_data = lambda hwnd: calls.append(("basic", hwnd))
        automation._legacy_material_import_point = lambda hwnd: (314, 142)
        automation._click_window_point = lambda hwnd, x, y, **kwargs: calls.append(
            ("click", hwnd, x, y, kwargs)
        )
        automation._click_legacy_execute_menu_item = lambda hwnd: calls.append(("execute", hwnd))

        automation._execute_task_via_legacy_controls(456)

        self.assertEqual(calls[0], ("basic", 456))
        self.assertIn(("click", 456, 314, 142, {}), calls)
        self.assertIn(("click", 456, 314, 142, {"right": True}), calls)
        self.assertEqual(calls[-1], ("execute", 456))

    def test_legacy_basic_data_reactivates_window_before_calculating_tree_position(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []

        class FakeApi:
            @staticmethod
            def SetCursorPos(point):
                calls.append(("cursor", point))

            @staticmethod
            def mouse_event(*args):
                calls.append(("mouse",) + args)

        class FakeCon:
            MOUSEEVENTF_LEFTDOWN = 1
            MOUSEEVENTF_LEFTUP = 2

        class FakeGui:
            @staticmethod
            def GetWindowRect(hwnd):
                calls.append(("rect", hwnd))
                return (0, 0, 800, 600) if hwnd == 456 else (10, 100, 250, 500)

            @staticmethod
            def SendMessage(_hwnd, _message, _wparam, _lparam):
                return 16

        automation._win32 = lambda: (FakeApi, FakeCon, FakeGui)
        automation._visible_child_handles = lambda hwnd, class_name: [789]
        automation._activate = lambda hwnd: calls.append(("activate", hwnd))

        automation._select_legacy_basic_data(456)

        self.assertEqual(calls[0], ("activate", 456))
        self.assertIn(("cursor", (90, 116)), calls)

    def test_existing_manual_exchange_task_blocks_automatic_trigger(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        automation._find_window = lambda title: 999 if title == "正在执行任务" else None
        automation._dismiss_completed_task_dialog = lambda timeout=15.0: False

        class FakeGui:
            @staticmethod
            def IsWindow(_hwnd):
                return True

            @staticmethod
            def GetWindowText(_hwnd):
                return "数据交换平台"

        automation._win32 = lambda: (object(), object(), FakeGui)

        with self.assertRaisesRegex(RuntimeError, "已有BOS交换任务正在执行"):
            automation.execute_material_import_task(456, expected_rows=1)

    def test_completion_button_text_accepts_legacy_keyboard_suffix(self):
        module = load_kingdee_bos_module()

        self.assertTrue(module.Win32KingdeeBosAutomation._is_completion_button_text("完成(&D)"))
        self.assertTrue(module.Win32KingdeeBosAutomation._is_completion_button_text("完成"))
        self.assertFalse(module.Win32KingdeeBosAutomation._is_completion_button_text("取消(&C)"))

    def test_dismiss_completed_task_dialog_clicks_finish_and_waits_until_closed(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        calls = []
        windows = iter([999, 999, None])
        automation._find_window = lambda _title: next(windows, None)

        class FakeButton:
            def window_text(self):
                return "完成(&D)"

            def is_enabled(self):
                return True

            def click_input(self):
                calls.append("finish")

        class FakeWindow:
            def descendants(self, control_type=None):
                return [FakeButton()] if control_type == "Button" else []

        testcase = self

        class FakeDesktop:
            def window(self, handle):
                testcase.assertEqual(handle, 999)
                return FakeWindow()

        result = automation._dismiss_completed_task_dialog(timeout=0.2, desktop=FakeDesktop())

        self.assertTrue(result)
        self.assertEqual(calls, ["finish"])

    def test_named_exchange_task_closes_completion_dialog_before_returning(self):
        module = load_kingdee_bos_module()
        automation = object.__new__(module.Win32KingdeeBosAutomation)
        automation.result_timeout = 1
        calls = []

        class FakeGui:
            @staticmethod
            def IsWindow(_hwnd):
                return True

            @staticmethod
            def GetWindowText(_hwnd):
                return "数据交换平台"

        class FakeApi:
            @staticmethod
            def GetCursorPos():
                return (0, 0)

            @staticmethod
            def SetCursorPos(_point):
                return None

        automation._win32 = lambda: (FakeApi, object(), FakeGui)
        automation._find_window = lambda _title: None
        automation._activate = lambda _hwnd: None
        automation._trigger_named_exchange_task = lambda *_args: "legacy_named_task"
        automation._read_exchange_completion_via_uia = lambda _hwnd: ("", "")
        signatures = iter([None, (1, 100, "done"), (1, 100, "done")])
        automation._file_signature = lambda _path: next(signatures, (1, 100, "done"))
        automation._export_workbook_ready = lambda _path, _task: True
        automation._dismiss_completed_task_dialog = lambda timeout=15.0: calls.append(timeout) or True

        result = automation.execute_named_exchange_task(
            456,
            category_name="物料",
            task_name="物料导出",
            result_file=Path("物料.XLS"),
        )

        self.assertEqual(result["status"], "task_executed")
        self.assertGreaterEqual(len(calls), 2)

    def test_runner_waits_for_login_then_executes_existing_material_task(self):
        module = load_kingdee_bos_module()
        self.assertIsNotNone(module, "app.kingdee_bos module is missing")
        automation = FakeAutomation()
        states = []

        result = module.run_kingdee_bos_import(
            automation,
            states.append,
            expected_rows=76,
            login_password="secret-value",
        )

        self.assertEqual(
            automation.calls,
            [
                "ensure_launcher",
                ("login_to_data_exchange", "secret-value"),
                ("execute_material_import_task", 123, 76),
            ],
        )
        self.assertEqual(
            [state["status"] for state in states],
            ["launching", "logging_in", "executing", "task_executed"],
        )
        self.assertEqual(result["status"], "task_executed")
        self.assertTrue(result["verification_required"])

    def test_large_import_uses_row_aware_wait_timeout(self):
        module = load_kingdee_bos_module()
        self.assertGreater(module.result_wait_timeout(76, base_timeout=45), 180)
        self.assertEqual(module.result_wait_timeout(0, base_timeout=45), 45)

    def test_unverified_task_is_terminal_but_not_reported_as_failed(self):
        module = load_kingdee_bos_module()
        automation = FakeAutomation(result={
            "status": "task_sent_unverified",
            "note": "task sent but result not observed",
            "verification_required": True,
        })
        states = []

        result = module.run_kingdee_bos_import(
            automation,
            states.append,
            expected_rows=76,
            login_password="secret-value",
        )

        self.assertEqual(result["status"], "task_sent_unverified")
        self.assertNotEqual(states[-1]["status"], "failed")
        self.assertIn("task_sent_unverified", module.KingdeeBosImportJobs.TERMINAL_STATUSES)

    def test_runner_records_actionable_failure_without_claiming_success(self):
        module = load_kingdee_bos_module()
        self.assertIsNotNone(module, "app.kingdee_bos module is missing")
        automation = FakeAutomation(error=RuntimeError("task window unavailable"))
        states = []

        with self.assertRaisesRegex(RuntimeError, "task window unavailable"):
            module.run_kingdee_bos_import(automation, states.append, login_password="secret-value")

        self.assertEqual(states[-1]["status"], "failed")
        self.assertIn("task window unavailable", states[-1]["note"])

    def test_job_registry_rejects_a_second_active_import(self):
        module = load_kingdee_bos_module()
        self.assertIsNotNone(module, "app.kingdee_bos module is missing")
        started = threading.Event()
        release = threading.Event()

        class BlockingAutomation(FakeAutomation):
            def login_to_data_exchange(self, login_password):
                self.calls.append(("login_to_data_exchange", login_password))
                started.set()
                release.wait(timeout=2)
                return 123

        with TemporaryDirectory() as folder:
            source = Path(folder) / "material.XLS"
            source.write_bytes(b"test")
            jobs = module.KingdeeBosImportJobs(BlockingAutomation)
            jobs.start(source, 1, login_password="secret-value")
            self.assertTrue(started.wait(timeout=1))

            with self.assertRaisesRegex(RuntimeError, "已有金蝶BOS物料导入任务正在执行"):
                jobs.start(source, 1, login_password="secret-value")

            release.set()

    def test_exchange_result_text_distinguishes_success_and_failure(self):
        module = load_kingdee_bos_module()
        self.assertEqual(module.classify_exchange_result("数据交换完成，成功导入 3 条"), "success")
        self.assertEqual(module.classify_exchange_result("交换失败：物料代码重复"), "failed")
        self.assertEqual(module.classify_exchange_result("正在传输数据，请稍候"), "")


if __name__ == "__main__":
    unittest.main()
