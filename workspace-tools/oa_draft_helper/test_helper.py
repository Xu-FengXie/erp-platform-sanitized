import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from openpyxl import Workbook

from oa_data import build_fields, date_value, read_pending
from oa_helper import main
from wecom_form import FormError, WeComForm, approval_route, current_month_slots, normalized_choice, viewport_point


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.form = object.__new__(WeComForm)
        self.form.guard = Mock()

    def test_startup_looks_up_exact_native_window_without_enumerating_uia_desktop(self):
        def enum(callback, _):
            for handle in (11, 22, 33):
                callback(handle, None)

        with (patch("win32gui.EnumWindows", side_effect=enum),
              patch("win32gui.GetClassName", side_effect={11: "Unrelated", 22: "WeWorkWindow", 33: "WeWorkWindow"}.get),
              patch("win32gui.GetWindowText", side_effect={11: "企业微信", 22: "企业微信", 33: "Other"}.get),
              patch("pywinauto.Desktop") as desktop):
            native = desktop.return_value
            native.windows.side_effect = AssertionError("Whole-desktop UI Automation can block")
            native.window.return_value.wrapper_object.return_value.handle = 22
            form = WeComForm(open_template=True)

        self.assertEqual(form.handle, 22)
        native.window.assert_called_once_with(handle=22)

    def test_approval_detail_is_not_a_draft(self):
        base = "https://app.work.weixin.qq.com/wework_admin/approval_v3?termid=1"
        self.assertEqual(approval_route(base + "#/detail?sp_id=prior"), "detail")
        self.assertEqual(approval_route(base + "#/home"), "home")
        self.assertEqual(approval_route(base + "#/home/myapply"), "history")
        self.assertEqual(approval_route(base + "#/?template_id=purchase&sp_id="), "draft")
        self.assertNotEqual(approval_route(base + "#/?template_id=purchase&sp_id=prior"), "draft")
        self.assertIsNone(approval_route(base.replace("app.work.weixin.qq.com", "example.com") + "#/home"))

    def test_field_lookup_accepts_required_marker_between_label_and_edit(self):
        reason = SimpleNamespace(element_info=SimpleNamespace(name="Apply Reason", control_type="Text"))
        marker = SimpleNamespace(element_info=SimpleNamespace(name="*", control_type="Text"))
        edit = SimpleNamespace(element_info=SimpleNamespace(name="input overview", control_type="Edit"))
        self.assertEqual(self.form.field("Apply Reason", [reason, marker, edit]), (2, edit))

    def test_waits_for_edits_and_rebinds_to_the_ready_document(self):
        loading, ready = Mock(), Mock()
        self.form.draft_candidates = Mock(side_effect=[[(loading, loading.children())], [(ready, ready.children())]])
        self.form.field = Mock(side_effect=[FormError("not ready"), (1, Mock(is_enabled=lambda: True))])
        with patch("wecom_form.sleep"):
            self.form.wait_for_form(("Apply Reason",))
        self.assertIs(self.form.document, ready)
        self.assertEqual(self.form.field.call_count, 2)

    def test_submitted_detail_returns_before_opening_a_new_template(self):
        detail, home, draft = Mock(), Mock(), Mock()
        template = Mock()
        template.rectangle.return_value.mid_point.return_value = SimpleNamespace(x=600, y=500)
        self.form.approval_page = Mock(side_effect=[("detail", detail), ("home", home)])
        self.form.leave_detail = Mock()
        self.form.open_approval = Mock()
        self.form.template_choice = Mock(return_value=(home, template))
        self.form.click_point = Mock()
        self.form.wait_for_form = Mock(side_effect=lambda labels: setattr(self.form, "document", draft))
        self.form.ensure_form(("Apply Reason",))
        self.form.leave_detail.assert_called_once_with(detail)
        self.form.click_point.assert_called_once_with((600, 500))
        self.form.wait_for_form.assert_called_once_with(("Apply Reason",))
        self.assertIs(self.form.document, draft)

    def test_submitted_list_uses_start_application_instead_of_record_titles(self):
        history, home = Mock(), Mock()
        self.form.approval_page = Mock(side_effect=[("history", history), ("home", home)])
        self.form.show_templates = Mock()
        template = Mock()
        template.rectangle.return_value.mid_point.return_value = SimpleNamespace(x=600, y=500)
        self.form.template_choice = Mock(return_value=(home, template))
        self.form.click_point = Mock()
        self.form.wait_for_form = Mock()
        self.form.ensure_form(("Apply Reason",))
        self.form.show_templates.assert_called_once_with(history)
        self.form.click_point.assert_called_once_with((600, 500))


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "source.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "物料请购"
        sheet.append([
            "OA 流程号", "请购人", "用途/申请原因(如用于何设备/项目）Project name",
            "代码", "名称", "规格型号", "产品描述", "Product name__",
            "Product description", "商品品牌_FName", "Brand__",
            "计量单位组_FName", "数量", "需求时间", "备注",
        ])
        sheet.append([None, " 示例申请人 ", "Project A", "01.001", "测试件", "ABC+1",
                      " 中文 ", "English", " Description\r\n ", "*", "BRAND",
                      "个\r", 5, date(2026, 11, 29), "供应商"])
        sheet.append(["200001010004", "陈某", "Project B", "b", "已处理"])
        sheet.append([None, " ", "Project C", "c", "空申请人"])
        sheet.append([None, "周某", "Project A", "d", "同项目另一行"])
        book.save(self.path)

    def test_pending_uses_headers_real_row_numbers_and_does_not_write(self):
        original = hashlib.sha256(self.path.read_bytes()).digest()
        pending = read_pending(self.path)
        self.assertEqual([r.number for r in pending], [5, 2])
        self.assertEqual(pending[1].applicant, "示例申请人")
        self.assertEqual(pending[1].project, "Project A")
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), original)

    def test_fields_keep_original_quantity_model_and_no_fake_brand(self):
        row = read_pending(self.path)[1]
        fields = build_fields(row, False, date(2026, 11, 25))
        self.assertEqual(fields["QTY"], "5")
        self.assertEqual(fields["Drawing No."], "NA")
        self.assertEqual(fields["Type/Main Spec."], "ABC+1")
        self.assertEqual(fields["Basic Unit"], "个")
        self.assertEqual(fields["Brandname(CN&EN)"], "BRAND")
        self.assertEqual(fields["Product Description(EN)"], "Description")
        self.assertEqual(fields["Expect Date"], date(2026, 11, 29))
        self.assertNotIn("PO No.", fields)
        self.assertNotIn("提交", fields)
        custom = build_fields(row, True, date(2026, 11, 25))
        self.assertEqual((custom["Drawing No."], custom["Type/Main Spec."]), ("ABC+1", "NA"))

    def test_incomplete_row_cannot_be_filled(self):
        row = read_pending(self.path)[0]
        with self.assertRaisesRegex(ValueError, "需求时间"):
            build_fields(row, False, date(2026, 11, 25))

    def test_remark_defaults_to_slash_only_when_blank(self):
        row = read_pending(self.path)[1]
        for remark, expected in (("", "/"), (" \r\n ", "/"), (row.remark, "供应商")):
            with self.subTest(remark=remark):
                fields = build_fields(replace(row, remark=remark), False, date(2026, 11, 25))
                self.assertEqual(fields["Remark"], expected)

    def test_calendar_uses_current_month_not_adjacent_duplicate_days(self):
        values = list(range(25, 32)) + list(range(1, 31)) + list(range(1, 6))
        self.assertEqual(current_month_slots(values, 2026, 11)[29], 35)
        self.assertEqual(current_month_slots(values, 2026, 11)[1], 7)
        self.assertEqual(current_month_slots([1, 2, 3], 2026, 11), {})

    def test_project_comparison_only_normalizes_whitespace_and_case(self):
        self.assertEqual(normalized_choice(" DEMO-SYS-C1 "), "demo-sys-c1")
        self.assertNotEqual(normalized_choice("DEMO-SYS-C"), normalized_choice("DEMO-SYS-C1"))
        self.assertNotEqual(normalized_choice("HANDLER-A"), normalized_choice("HANDLER8"))

    def test_fill_finishes_after_verified_remark_without_touching_cc(self):
        form = object.__new__(WeComForm)
        for name in ("activate", "ensure_form", "preflight", "dismiss_picker", "guard", "edit"):
            setattr(form, name, Mock())
        form.add_cc = Mock(side_effect=AssertionError("CC belongs to the user"))
        progress = Mock()
        result = form.fill({"Remark": "/"}, lambda: False, progress)
        form.edit.assert_called_once_with("Remark", "/")
        form.add_cc.assert_not_called()
        self.assertEqual(result.filled, ["Remark"])
        self.assertEqual(result.manual, [])
        self.assertEqual(progress.call_args.args, ("Remark",))

    def test_direct_fill_reads_only_system_selection_and_never_creates_helper_window(self):
        row = replace(read_pending(self.path)[1], custom=True, remark="")
        output = io.StringIO()
        with (
            patch("sys.argv", ["oa_helper.py", "--demand-items", str(row.number), "--fill-oa"]),
            patch("oa_helper.read_system_requests", return_value=[row]) as read_system,
            patch("oa_helper.read_pending") as read_excel,
            patch("oa_helper.tk.Tk") as helper_window,
            patch("oa_helper.WeComForm") as form,
            redirect_stdout(output),
        ):
            form.return_value.fill.return_value = SimpleNamespace(filled=["Remark"], manual=["Basic Unit：未找到匹配"])
            main()
        read_system.assert_called_once_with((row.number,))
        read_excel.assert_not_called()
        helper_window.assert_not_called()
        form.assert_called_once_with(open_template=True)
        fields = form.return_value.fill.call_args.args[0]
        self.assertTrue(form.return_value.fill.call_args.kwargs["require_blank"])
        self.assertEqual((fields["Project name"], fields["Drawing No."], fields["Remark"]), ("Project A", "ABC+1", "/"))
        self.assertEqual(json.loads(output.getvalue()), {"filled": 1, "manual": ["单位：未找到匹配"]})

    def test_direct_preflight_protects_existing_draft_even_for_same_material(self):
        form = object.__new__(WeComForm)
        form.parts = lambda: []
        form.field = lambda label, items: (0, label)
        form.value = {"Apply Date": "2026-12-03", "Purchase Type": "material purchase",
                      "Product Classification": "", "Remark": "已有手工备注"}.get
        fields = {"Apply Date": date(2026, 12, 3), "Purchase Type": "material purchase",
                  "Product Classification": "M-01", "Remark": "/"}
        with self.assertRaisesRegex(FormError, "已有.*内容"):
            form.preflight(fields, require_blank=True)
        form.value = lambda field: "M-01" if field == "Product Classification" else ""
        with self.assertRaisesRegex(FormError, "已有.*内容"):
            form.preflight(fields, require_blank=True)
        form.value = lambda field: "2026-12-03" if field == "Apply Date" else ""
        form.preflight(fields, require_blank=True)

    def test_remark_scrolls_past_sticky_footer_even_if_center_is_visible(self):
        from pywinauto.win32structures import RECT

        form = object.__new__(WeComForm)
        form.content_rect = lambda: RECT(416, 163, 1432, 756)
        form.guard = Mock()
        field = Mock()
        field.element_info.control_type = "Edit"
        field.rectangle.return_value = RECT(739, 704, 1195, 793)
        form.parts = lambda: [field]

        def scroll(point, amount):
            self.assertLess(amount, 0)
            field.rectangle.return_value = RECT(739, 550, 1195, 639)

        form.scroll_at = Mock(side_effect=scroll)
        self.assertIs(form.scroll_field(lambda items: (0, items[0]), fully_visible=True), field)
        form.scroll_at.assert_called_once()

    def test_dotted_excel_date(self):
        self.assertEqual(date_value("2026.12.25"), date(2026, 12, 25))
        self.assertIsNone(date_value("2026.11.31"))

    def test_popup_anchor_is_inside_viewport(self):
        self.assertEqual(viewport_point((618, 342, 1061, 1504), (294, 197, 1310, 790)), (839, 566))
        self.assertIsNone(viewport_point((100, 800, 200, 900), (294, 197, 1310, 790)))

    def test_window_transition_does_not_query_invalid_handle(self):
        class WindowApi:
            def IsWindow(self, hwnd):
                return hwnd in {100, 101}

            def GetAncestor(self, hwnd, kind):
                if not self.IsWindow(hwnd):
                    raise AssertionError("Invalid HWND sent to GetAncestor")
                return 100

        form = object.__new__(WeComForm)
        form.gui = WindowApi()
        self.assertFalse(form.belongs_to(0, 100))
        self.assertTrue(form.belongs_to(101, 100))


if __name__ == "__main__":
    unittest.main()
