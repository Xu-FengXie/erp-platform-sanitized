from decimal import Decimal
from io import BytesIO
import json
import unittest

from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BomHeader, BomItem, ProductionMaterialIssue, ProductionOrder
from app.production_cross_comparison import compare_work_orders, is_open_released_order


def issue(code, quantity, unit="个"):
    return {"material_code": code, "required_quantity": str(quantity), "unit": unit, "issue_no": "PB1"}


def order(order_id, quantity, issues):
    return {"id": order_id, "work_order_no": f"WO{order_id}", "planned_quantity": str(quantity), "issues": issues}


class CrossComparisonTests(unittest.TestCase):
    def test_normalizes_orders_and_bom_base_then_groups_delete_modify_add(self):
        expected = [{"material_code": code, "quantity": qty, "unit": "个"}
                    for code, qty in (("SAME", "6"), ("EDIT", "4"), ("DELETE", "2"))]
        orders = [order(1, 2, [issue("SAME", 6), issue("EDIT", 6), issue("ADD", 2)]),
                  order(2, 4, [issue("SAME", 12), issue("EDIT", 12), issue("ADD", 4)])]
        result = compare_work_orders(expected, orders, Decimal("2"))
        self.assertEqual([r["change_type"] for r in result["rows"]], ["删除", "修改", "新增", "无需变更"])
        rows = {r["material_code"]: r for r in result["rows"]}
        self.assertEqual(rows["EDIT"]["suggested_quantity"], "6")
        self.assertEqual(rows["EDIT"]["bom_quantity"], "2")
        self.assertEqual(rows["EDIT"]["order_1_quantity"], "3")
        self.assertTrue(result["can_export_changes"])
        self.assertFalse(any(row["order_inconsistent"] for row in result["rows"]))

    def test_inconsistent_orders_do_not_choose_average_or_majority(self):
        result = compare_work_orders([], [order(1, 1, [issue("A", 2)]), order(2, 1, [issue("A", 3)])], Decimal(1))
        row = result["rows"][0]
        self.assertEqual(row["status"], "工单不一致")
        self.assertTrue(row["order_inconsistent"])
        self.assertEqual(row["suggested_quantity"], "")
        self.assertFalse(result["can_export_changes"])

    def test_issued_quantity_does_not_replace_effective_planned_issue_quantity(self):
        first = issue("A", 2) | {"issued_quantity": "0"}
        second = issue("A", 4) | {"issued_quantity": "1"}
        result = compare_work_orders([], [order(1, 1, [first]), order(2, 2, [second])], Decimal(1))
        self.assertEqual(result["rows"][0]["suggested_quantity"], "2")

    def test_zero_lines_are_absent_but_missing_issue_source_blocks(self):
        expected = [{"material_code": "A", "quantity": "2", "unit": "个"}]
        result = compare_work_orders(expected, [order(1, 1, [issue("A", 0, "包")]),
                                                order(2, 2, [issue("A", 0)])], Decimal(1))
        self.assertEqual(result["rows"][0]["change_type"], "删除")
        missing = compare_work_orders(expected, [order(1, 1, []), order(2, 1, [issue("A", 2)])], Decimal(1))
        self.assertEqual(missing["rows"][0]["status"], "无投料记录")
        self.assertFalse(missing["rows"][0]["order_inconsistent"])
        self.assertFalse(missing["can_export_changes"])

    def test_order_units_must_agree_but_bom_unit_can_be_an_engineering_change(self):
        expected = [{"material_code": "A", "quantity": "2", "unit": "盒"}]
        same = compare_work_orders(expected, [order(1, 1, [issue("A", 2)]), order(2, 2, [issue("A", 4)])], Decimal(1))
        self.assertEqual(same["rows"][0]["change_type"], "修改")
        self.assertEqual(same["rows"][0]["suggested_unit"], "个")
        mixed = compare_work_orders(expected, [order(1, 1, [issue("A", 2)]), order(2, 1, [issue("A", 2, "包")])], Decimal(1))
        self.assertEqual(mixed["rows"][0]["status"], "单位不一致")
        self.assertTrue(mixed["rows"][0]["order_inconsistent"])
        self.assertFalse(mixed["can_export_changes"])

    def test_duplicate_rows_sum_and_repeating_ratios_compare_exactly(self):
        result = compare_work_orders([], [order(1, 3, [issue("A", 1)]),
            order(2, 6, [issue("A", 1), issue("A", 1)])], Decimal(1))
        self.assertEqual(result["rows"][0]["status"], "待工程变更")
        self.assertTrue(result["can_export_changes"])

    def test_mixed_units_invalid_quantity_and_blank_codes_block_changes(self):
        for bad in ([issue("A", 1), issue("A", 2, "包")], [issue("A", "坏数据")], [issue("", 2)]):
            with self.subTest(bad=bad):
                result = compare_work_orders([], [order(1, 1, bad), order(2, 1, [issue("A", 2)])], Decimal(1))
                self.assertFalse(result["can_export_changes"])

    def test_only_released_unclosed_orders_are_eligible(self):
        for status in ("下达", "已下达", "开工中"):
            self.assertTrue(is_open_released_order(status))
        for status in ("计划", "审核", "结案", "已结案", "", "已下达已结案"):
            self.assertFalse(is_open_released_order(status))


class CrossComparisonApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.header = BomHeader(structure_code="ROOT", kingdee_bom_code="B1", approval_status="已批准", product_quantity="1")
        self.session.add(self.header)
        self.session.flush()
        self.session.add(BomItem(bom_header_id=self.header.id, bom_code="ROOT", parent_code="ROOT", child_code="A", unit="个", quantity="1", level="1"))
        self.orders = []
        for index in range(1, 4):
            row = ProductionOrder(work_order_no=f"WO{index}", material_code="ROOT", bom_code="B1",
                                  planned_quantity=str(index), document_status="下达" if index < 3 else "结案")
            self.session.add(row)
            self.orders.append(row)
            self.session.add(ProductionMaterialIssue(work_order_no=f"WO{index}", issue_no=f"PB{index}",
                material_code="A", unit="个", required_quantity=str(index * 2), source_row=2))
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_full_scope_filter_and_export_keep_one_bom_and_exclude_closed(self):
        from app.main import production_bom_cross_comparison_api, production_bom_cross_export_api
        ids = ",".join(str(row.id) for row in self.orders[:2])
        result = production_bom_cross_comparison_api(order_ids=ids, session=self.session)
        self.assertEqual([r["id"] for r in result["orders"]], [r.id for r in self.orders[:2]])
        self.assertEqual(result["rows"][0]["suggested_quantity"], "2")
        options = production_bom_cross_comparison_api(order_ids=ids, option_column="order_2_quantity", session=self.session)
        self.assertEqual(options["values"], ["2"])
        empty = production_bom_cross_comparison_api(order_ids=ids, column_filters=json.dumps({"status": []}), session=self.session)
        self.assertEqual(empty["total"], 0)
        response = production_bom_cross_export_api(order_ids=ids, changes_only=True, session=self.session)
        workbook = load_workbook(BytesIO(response.body))
        self.assertEqual(workbook.sheetnames, ["工程变更建议", "工单范围"])
        self.assertEqual(workbook.worksheets[0].max_row, 2)

    def test_rejects_closed_orders_other_boms_and_unmatched_explicit_bom(self):
        from app.main import production_bom_cross_comparison_api
        with self.assertRaises(HTTPException):
            production_bom_cross_comparison_api(order_ids=f"{self.orders[0].id},{self.orders[2].id}", session=self.session)
        self.orders[1].bom_code = "NONEXISTENT"
        self.session.commit()
        with self.assertRaises(HTTPException):
            production_bom_cross_comparison_api(order_ids=f"{self.orders[0].id},{self.orders[1].id}", session=self.session)

    def test_inconsistency_blocks_change_export_even_when_filter_hides_it(self):
        from app.main import production_bom_cross_export_api
        self.session.add(ProductionMaterialIssue(work_order_no="WO2", issue_no="PB2", material_code="B", unit="个", required_quantity="1", source_row=3))
        self.session.commit()
        with self.assertRaises(HTTPException):
            production_bom_cross_export_api(order_ids=f"{self.orders[0].id},{self.orders[1].id}", changes_only=True,
                column_filters=json.dumps({"material_code": ["A"]}), session=self.session)

    def test_candidates_only_include_released_unclosed_orders_with_same_bom(self):
        from app.main import production_bom_cross_candidates_api
        result = production_bom_cross_candidates_api(self.orders[0].id, self.session)
        self.assertEqual([row["id"] for row in result["orders"]], [row.id for row in self.orders[:2]])
        with self.assertRaises(HTTPException):
            production_bom_cross_candidates_api(self.orders[2].id, self.session)

    def test_other_bom_revision_is_not_combined(self):
        from app.main import production_bom_cross_comparison_api
        self.session.add(BomHeader(structure_code="OTHER", kingdee_bom_code="B2", approval_status="已批准", product_quantity="1"))
        self.orders[1].bom_code = "B2"
        self.session.commit()
        with self.assertRaises(HTTPException):
            production_bom_cross_comparison_api(order_ids=f"{self.orders[0].id},{self.orders[1].id}", session=self.session)

    def test_dynamic_order_filter_searches_all_pages_and_export_matches(self):
        from app.main import production_bom_cross_comparison_api, production_bom_cross_export_api
        for index in range(105):
            code = f"PART{index:03}"
            self.session.add(BomItem(bom_header_id=self.header.id, bom_code="ROOT", parent_code="ROOT", child_code=code, unit="个", quantity="1", level="1"))
            for row in self.orders[:2]:
                self.session.add(ProductionMaterialIssue(work_order_no=row.work_order_no, issue_no="PB1", material_code=code,
                    unit="个", required_quantity=str(3 * int(row.planned_quantity)), source_row=index + 5))
        self.session.commit()
        ids = f"{self.orders[0].id},{self.orders[1].id}"
        first = production_bom_cross_comparison_api(order_ids=ids, page_size=10, session=self.session)
        self.assertEqual(first["total"], 106)
        options = production_bom_cross_comparison_api(order_ids=ids, option_column="material_code", page_size=10, session=self.session)
        self.assertIn("PART104", options["values"])
        filters = json.dumps({"material_code": ["PART104"]})
        result = production_bom_cross_comparison_api(order_ids=ids, column_filters=filters, session=self.session)
        self.assertEqual(result["total"], 1)
        response = production_bom_cross_export_api(order_ids=ids, column_filters=filters, session=self.session)
        sheet = load_workbook(BytesIO(response.body)).worksheets[0]
        self.assertEqual(sheet.max_row, 2)
        self.assertEqual(sheet.cell(2, 2).value, "PART104")
        self.assertEqual(self.session.get(BomItem, 1).quantity, "1")


if __name__ == "__main__":
    unittest.main()
