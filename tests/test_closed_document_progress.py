import unittest
from datetime import date

from scripts.reconcile_closed_document_progress import ClosureIndex, classify, document_lines
from scripts.apply_closure_exception_review import append_notice


class ClosedDocumentProgressTests(unittest.TestCase):
    def test_prescribed_combinations_and_unspecified_case(self):
        self.assertEqual(classify(True, [True]), "已到货")
        self.assertEqual(classify(True, []), "已取消")
        self.assertEqual(classify(True, [False]), "生产备货中")
        self.assertEqual(classify(True, [True, False]), "生产备货中")
        self.assertEqual(classify(False, []), "未下单")
        self.assertEqual(classify(False, [True]), "已到货")
        self.assertEqual(classify(False, [True, True]), "已到货")
        self.assertEqual(classify(False, [True, False]), "")
        self.assertEqual(classify(None, []), "")
        self.assertEqual(classify(True, [None]), "")

    def test_header_closed_is_inherited_but_line_closed_is_not(self):
        def line(number="", document="", closed=""):
            return {"编号": number, "日期": "2026/07/01" if number else "", "关闭标志": document,
                    "行业务关闭标志": closed, "物料长代码": "M1", "数量": 1}
        rows = document_lines([line("PR1", "Y"), line(), line("PR2", "", "Y"), line()], "编号")
        self.assertEqual([r["_closed"] for r in rows], [True, True, True, False])

    def test_association_uses_oa_and_does_not_treat_out_of_scope_as_absent(self):
        pr = {"编号": "PR1", "物料长代码": "M1", "OA流程编码": "OA1", "_closed": True}
        po = {"单据编号": "PO1", "物料长代码": "M1", "OA流程编号": "OA1", "_closed": True,
              "日期": date(2026, 7, 1)}
        demand = dict(pr="PR1", code="M1", oa="OA1", po="", po_verified=False)
        self.assertEqual(ClosureIndex([pr], [po]).resolve(demand)[0], "已到货")
        self.assertEqual(ClosureIndex([pr], [{**po, "OA流程编号": "OA2"}]).resolve(demand)[0], "已取消")
        self.assertEqual(ClosureIndex([pr], [{**po, "日期": date(2026, 6, 30)}]).resolve(demand)[0], "")
        self.assertEqual(ClosureIndex([pr], [po]).resolve({**demand, "po": "UNKNOWN"})[0], "")
        self.assertEqual(ClosureIndex([pr, {**pr, "编号": "PR2"}], [po]).resolve(demand)[0], "")

    def test_main_oa_remains_authoritative_without_assuming_no_po(self):
        pr = {"编号": "PR1", "物料长代码": "M1", "OA流程编码": "OA2", "_closed": True}
        po = {"单据编号": "PO1", "物料长代码": "M1", "OA流程编号": "OA2", "_closed": True,
              "日期": date(2026, 7, 1)}
        demand = dict(pr="PR1", code="M1", oa="OA1", po="", po_verified=False)
        mismatch = ClosureIndex([pr], [po]).resolve(demand, main_oa_authoritative=True)
        self.assertEqual(mismatch[0], "")
        self.assertIn("金蝶 OA 下有", mismatch[1])
        self.assertIn("PO1", mismatch[3])
        tied = ClosureIndex([pr], [{**po, "OA流程编号": "OA1"}]).resolve(demand, main_oa_authoritative=True)
        self.assertEqual(tied[0], "已到货")
        self.assertEqual(demand["oa"], "OA1")

    def test_append_notice_preserves_previous_remarks_and_is_idempotent(self):
        self.assertEqual(append_notice("原备注"), "原备注；采购未关闭PR")
        self.assertEqual(append_notice("原备注；采购未关闭PR"), "原备注；采购未关闭PR")
        self.assertEqual(append_notice(""), "采购未关闭PR")
