from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Material, MaterialManagementDetail, ProductionMaterialIssue, ProductionOrder
from app.production_material_issues import refresh_production_material_issues, issue_summary_index, list_order_material_issues


HEADERS = ["生产投料单号", "生产/委外订单号", "项目", "产品代码", "产品名称", "产品规格型号", "生产数量", "审核标志",
           "子项物料长代码", "子项物料名称", "规格型号", "单位", "应发数量", "已领数量", "批次", "库存数量", "未领数量"]


class ProductionMaterialIssueTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / "issues.xlsx"
        self.session.add_all([ProductionOrder(work_order_no="WO001"), ProductionOrder(work_order_no="WO002")])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()
        self.temp.cleanup()

    def write_source(self, *, outstanding=2):
        book = Workbook()
        sheet = book.active
        sheet.title = "生产投料单序时簿"
        sheet.append(HEADERS)
        sheet.append(["ISSUE-DEMO-001", "wo001 ", "项目A", "MODULE1", "模块一", "MOD-1", 1, "Y", "MAT1", "旧名称", "旧型号", "个", 5, 3, "LOT1", 10, outstanding])
        sheet.append(["", "", "", "", "", "", "", "", "MAT2", "物料二", "SPEC2", "米", 0.3, 0.1, "", 1, 0.2])
        sheet.append(["ISSUE-DEMO-002", "WO001", "项目B", "MODULE2", "模块二", "MOD-2", 1, "Y", "MAT1", "旧名称", "旧型号", "个", 1, 1, "LOT2", 10, 0])
        sheet.append(["ISSUE-DEMO-003", "WO999", "项目C", "MODULE3", "模块三", "MOD-3", 1, "Y", "MAT3", "物料三", "SPEC3", "个", 2, 0, "", 0, 2])
        sheet.append(["合计:", "", "", "", "", "", 3, "", "", "", "", "", 8.3, 4.1, "", "", 4.2])
        book.save(self.path)
        book.close()

    def test_import_inherits_header_and_preserves_multiple_documents_and_projects(self):
        self.write_source()
        result = refresh_production_material_issues(self.session, self.path)
        rows = self.session.scalars(select(ProductionMaterialIssue).order_by(ProductionMaterialIssue.source_row)).all()
        self.assertEqual(result["detail_rows"], 4)
        self.assertEqual(result["matched_orders"], 1)
        self.assertEqual(result["unmatched_order_nos"], ["WO999"])
        self.assertEqual(rows[1].work_order_no, "WO001")
        self.assertEqual(rows[1].issue_no, "ISSUE-DEMO-001")
        self.assertEqual(rows[1].project_name, "项目A")
        self.assertEqual(rows[2].project_name, "项目B")
        self.assertEqual(rows[1].unissued_quantity, "0.2")

    def test_summary_distinguishes_shortage_complete_and_missing_records(self):
        self.write_source()
        refresh_production_material_issues(self.session, self.path)
        index = issue_summary_index(self.session)
        self.assertEqual(index["WO001"]["shortage_lines"], 2)
        self.assertEqual(index["WO001"]["status"], "欠料")
        self.assertEqual(index["WO001"]["line_count"], 3)
        self.assertEqual(index["WO001"]["document_count"], 2)
        self.assertNotIn("WO002", index)
        order = self.session.scalar(select(ProductionOrder).where(ProductionOrder.work_order_no == "WO002"))
        self.assertEqual(list_order_material_issues(self.session, order)["summary"]["status"], "无领料记录")

    def test_details_use_master_info_and_server_side_search_filter_and_paging(self):
        self.write_source()
        self.session.add(Material(code="MAT1", name="主数据名称", spec="NEW-SPEC", unit="个",
                                  category_prefix="MAT", normalized_name="主数据名称", normalized_spec="new-spec", normalized_brand=""))
        self.session.commit()
        refresh_production_material_issues(self.session, self.path)
        order = self.session.scalar(select(ProductionOrder).where(ProductionOrder.work_order_no == "WO001"))
        result = list_order_material_issues(self.session, order, query="NEW-SPEC", page=1, page_size=1)
        self.assertEqual(result["total"], 2)
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["rows"][0]["material_name"], "主数据名称")
        shortage = list_order_material_issues(self.session, order, only_shortage=True)
        self.assertEqual(shortage["total"], 2)
        self.assertEqual(shortage["rows"][0]["unissued_quantity"], "2")
        filtered = list_order_material_issues(
            self.session, order, column_filters={"material_code": ["MAT1"]}, page_size=1,
        )
        self.assertEqual(filtered["total"], 2)
        filtered_out = list_order_material_issues(
            self.session, order, column_filters={"material_code": ["MAT999"]},
        )
        self.assertEqual(filtered_out["total"], 0)

    def test_api_adds_supply_state_and_header_metadata_without_repeating_row_context(self):
        from app import main
        self.write_source()
        self.session.add(Material(code="MAT1", name="主数据名称", spec="DEMO-MECH-001", unit="个",
                                  brand="米思米", product_desc="标准件", product_desc_en="standard",
                                  category_prefix="MAT", normalized_name="主数据名称", normalized_spec="demo-mech-001", normalized_brand="米思米",
                                  requested_qty="3", stock_qty="9", in_transit_qty="4", pending_inbound_qty="2"))
        self.session.add(MaterialManagementDetail(source_type="库存", material_code="MAT1", quantity="9",
                                                  warehouse_name="生产仓", location_name="A-01"))
        self.session.commit()
        refresh_production_material_issues(self.session, self.path)
        order = self.session.scalar(select(ProductionOrder).where(ProductionOrder.work_order_no == "WO001"))
        result = main.production_order_material_issues_api(order.id, session=self.session)
        self.assertEqual(result["header"]["issue_no"], ["ISSUE-DEMO-001", "ISSUE-DEMO-002"])
        self.assertEqual(result["header"]["project_name"], ["项目A", "项目B"])
        row = next(item for item in result["rows"] if item["material_code"] == "MAT1")
        self.assertEqual(row["material_condition"]["requested_qty"], "3")
        self.assertEqual(row["material_condition"]["stock_qty"], "9")
        self.assertIn("生产仓", row["material_condition"]["location_text"])
        self.assertNotIn("batch_no", {"序号", "物料代码", "物料名称", "规格型号", "单位"})

    def test_refresh_replaces_snapshot_without_duplicates_and_keeps_orders(self):
        self.write_source()
        refresh_production_material_issues(self.session, self.path)
        self.write_source(outstanding=0)
        refresh_production_material_issues(self.session, self.path)
        self.assertEqual(len(self.session.scalars(select(ProductionMaterialIssue)).all()), 4)
        self.assertEqual(issue_summary_index(self.session)["WO001"]["shortage_lines"], 1)
        self.assertEqual(len(self.session.scalars(select(ProductionOrder)).all()), 2)

    def test_invalid_quantity_preserves_existing_snapshot(self):
        self.write_source()
        refresh_production_material_issues(self.session, self.path)
        self.write_source(outstanding="无法读取")
        with self.assertRaisesRegex(ValueError, "未领数量"):
            refresh_production_material_issues(self.session, self.path)
        self.assertEqual(issue_summary_index(self.session)["WO001"]["shortage_lines"], 2)

    def test_new_document_without_order_does_not_inherit_previous_order(self):
        self.write_source()
        from openpyxl import load_workbook
        book = load_workbook(self.path)
        book.active["B4"] = None
        book.save(self.path)
        book.close()
        with self.assertRaisesRegex(ValueError, "工单号"):
            refresh_production_material_issues(self.session, self.path)

    def test_same_document_repeated_material_rows_are_not_merged(self):
        self.write_source()
        from openpyxl import load_workbook
        book = load_workbook(self.path)
        sheet = book.active
        sheet.insert_rows(4)
        for column in range(1, len(HEADERS) + 1):
            sheet.cell(4, column, sheet.cell(3, column).value)
        book.save(self.path)
        book.close()
        result = refresh_production_material_issues(self.session, self.path)
        self.assertEqual(result["detail_rows"], 5)
        self.assertEqual(issue_summary_index(self.session)["WO001"]["shortage_lines"], 3)

    def test_complete_unissued_and_source_unit_are_distinct(self):
        self.write_source()
        refresh_production_material_issues(self.session, self.path)
        rows = self.session.scalars(select(ProductionMaterialIssue).where(ProductionMaterialIssue.work_order_no == "WO001")).all()
        for row in rows:
            row.unissued_quantity = "0"
        self.session.commit()
        index = issue_summary_index(self.session)
        self.assertEqual(index["WO001"]["status"], "已领齐")
        self.assertEqual(index["WO999"]["status"], "未领料")
        self.session.add(Material(code="MAT2", name="物料二", spec="SPEC2", unit="卷", category_prefix="MAT",
                                  normalized_name="物料二", normalized_spec="spec2", normalized_brand=""))
        self.session.commit()
        order = self.session.scalar(select(ProductionOrder).where(ProductionOrder.work_order_no == "WO001"))
        detail = list_order_material_issues(self.session, order, query="MAT2")
        self.assertEqual(detail["rows"][0]["unit"], "米")
        self.assertEqual(detail["rows"][0]["required_quantity"], "0.3")

    def test_refresh_endpoint_only_syncs_issue_source_and_unknown_order_is_404(self):
        from app import main
        from app.models import DataSourceBinding
        from fastapi import HTTPException
        self.session.add(DataSourceBinding(source_key="production_issues", transfer_id="issues-1"))
        self.session.commit()
        with patch.object(main, "sync_bound_data_sources", return_value={"failed_count": 0}) as sync:
            main.refresh_production_material_issues_api(session=self.session)
            sync.assert_called_once_with(self.session, {"production_issues"})
        with self.assertRaises(HTTPException) as caught:
            main.production_order_material_issues_api(999999, session=self.session)
        self.assertEqual(caught.exception.status_code, 404)

    def test_source_binding_detection_sync_and_list_api(self):
        from app import main
        from app.models import DataSourceBinding
        from app.source_bindings import SOURCE_DEFINITIONS
        self.assertEqual(SOURCE_DEFINITIONS["production_issues"]["module"], "production_issue")
        self.assertIn("production_issue", main.detect_codex_transfer_modules(["生产投料单序时簿"], HEADERS))
        self.assertNotIn("material_management", main.detect_codex_transfer_modules(["生产投料单序时簿"], HEADERS))
        self.write_source()
        self.session.add(DataSourceBinding(source_key="production_issues", transfer_id="issues-1"))
        self.session.commit()
        with patch.object(main, "refresh_bound_transfer_if_stale"), patch.object(main, "resolve_bound_transfer_path", return_value=self.path):
            result = main.sync_bound_data_sources(self.session, {"production_issues"})
        self.assertEqual(result["failed_count"], 0)
        self.assertEqual(result["success"], 1)
        listed = main.list_production_orders_api(session=self.session)
        by_no = {row["work_order_no"]: row for row in listed["rows"]}
        self.assertEqual(by_no["WO001"]["issue_summary"]["shortage_lines"], 2)
        self.assertEqual(by_no["WO002"]["issue_summary"]["status"], "无领料记录")
        filtered = main.list_production_orders_api(issue_status="欠料", session=self.session)
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(main.list_production_orders_api(issue_status="未领齐", session=self.session)["total"], 1)


if __name__ == "__main__":
    unittest.main()
