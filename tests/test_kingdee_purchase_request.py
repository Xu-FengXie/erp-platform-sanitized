from __future__ import annotations

import os
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.kingdee_purchase_request import TEMPLATE_HEADERS, build_export, confirm_import, latest_export, repair_import_file, resolve_template
from app.models import DemandItem, DemandRequest, KingdeePurchaseExport, Material, Project


class KingdeePurchaseRequestExportTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://", future=True)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine, future=True)()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_kingdee_template_headers_keep_required_trailing_spaces(self) -> None:
        self.assertEqual(TEMPLATE_HEADERS[0], "日期    ")
        self.assertEqual(TEMPLATE_HEADERS[3], "编号    ")
        self.assertEqual(TEMPLATE_HEADERS[4], "申请人  ")
        self.assertEqual(TEMPLATE_HEADERS[5], "制单    ")

    def test_desktop_template_preserves_reordered_columns_and_exports_only_selected_lines(self) -> None:
        self.session.add_all([
            Project(project_code="PRJ-A", project_name="测试项目A", status="已结项"),
            Project(project_code="PRJ-B", project_name="测试项目B", status="进行中"),
            Material(code="1.MEC.01", name="测试件", unit="个\r\n",
                     category_prefix="1.MEC", normalized_name="测试件", normalized_spec="", normalized_brand=""),
            DemandRequest(id=1, flow_no="MR-KIS", idempotency_key="kis-export-lines",
                          project_name="测试项目A", oa_no="OA-HEADER"),
            DemandItem(id=1, demand_id=1, line_no=1, trace_no="MR-KIS-L001",
                       status="待提单", material_code="1.MEC.01", requested_qty="999"),
            DemandItem(id=2, demand_id=1, line_no=2, trace_no="MR-KIS-L002",
                       status="待提单", material_code="1.MEC.01", requested_qty="2.5", purpose="PRJ-B",
                       oa_no_override="OA-LINE", required_date_override="2026-12-09", demand_kind_override="售后"),
            DemandItem(id=3, demand_id=1, line_no=3, trace_no="MR-KIS-L003",
                       status="待提单", material_code="1.MEC.01", requested_qty="3", purpose="PRJ-A"),
        ])
        self.session.commit()
        template = Path.home() / "Desktop" / "物料导入" / "采购申请.xls"
        original = template.read_bytes()
        source = load_workbook(BytesIO(original)).active
        headers = [cell.value for cell in source[1]]
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
            "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": str(Path(folder) / "结果.xls"),
        }):
            result = build_export(self.session, [], [3, 2])
            path = Path(result["file_path"])
            self.assertEqual(latest_export(self.session)["file_path"], str(path))
            repair_import_file(path)
            sheet = load_workbook(BytesIO(path.read_bytes()))[source.title]
        self.assertEqual(template.read_bytes(), original)
        self.assertEqual([cell.value for cell in sheet[1]], headers)
        self.assertEqual((result["count"], sheet.max_row), (2, 3))
        cols = {header.strip(): index for index, header in enumerate(headers, 1)}
        for row, values in [(2, ("测试项目B", "OA-LINE", 2.5, "售后")), (3, ("测试项目A", "OA-HEADER", 3, "生产"))]:
            self.assertEqual(tuple(sheet.cell(row, cols[label]).value for label in ("项目", "OA流程编码", "数量", "需求类型")), values)
            self.assertEqual(sheet.cell(row, cols["单位"]).value, "个")
            self.assertIsNone(sheet.cell(row, cols["用途"]).value)
        self.assertEqual(sheet.cell(2, cols["到货日期"]).value, datetime(2026, 12, 9))
        self.assertEqual(self.session.get(DemandItem, 2).pr_no, "")
        confirmed = confirm_import(self.session, result["document_no"], result["document_no"])
        self.assertEqual(confirmed["item_count"], 2)
        self.assertEqual(self.session.get(DemandItem, 1).pr_no, "")
        self.assertEqual(self.session.get(DemandRequest, 1).pr_no, "")
        self.assertEqual(self.session.get(DemandItem, 2).pr_no, result["document_no"])
        self.assertEqual(confirm_import(self.session, result["document_no"], result["document_no"])["item_count"], 2)
        with self.assertRaisesRegex(ValueError, "已回填"):
            confirm_import(self.session, result["document_no"], "PR-DEMO-9999")

    def test_latest_export_cannot_feed_template_into_desktop_import(self) -> None:
        template = Path.home() / "Desktop" / "物料导入" / "采购申请.xls"
        self.session.add(KingdeePurchaseExport(document_no="PR-DEMO-1234", file_path=str(template), status="已导出"))
        self.session.commit()
        with patch.dict(os.environ, {"KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template)}):
            with self.assertRaisesRegex(ValueError, "模板.*重新导出"):
                latest_export(self.session)

    def test_default_output_replaces_template_and_rejects_modified_file(self) -> None:
        self.session.add_all([
            DemandRequest(id=1, flow_no="MR-KIS", idempotency_key="kis-overwrite", project_name="项目A", oa_no="OA-TEST"),
            DemandItem(id=1, demand_id=1, trace_no="MR-KIS-L001", status="待提单",
                       material_code="M1", requested_qty="2"),
            Material(code="M1", name="测试物料", unit="个", category_prefix="M",
                     normalized_name="测试物料", normalized_spec="", normalized_brand=""),
        ])
        self.session.commit()
        original = (Path.home() / "Desktop" / "物料导入" / "采购申请.xls").read_bytes()
        with TemporaryDirectory() as folder:
            template = Path(folder) / "采购申请.xls"
            workbook = load_workbook(BytesIO(original))
            purpose_col = next(cell.column for cell in workbook.active[1] if cell.value == "用途")
            workbook.active.cell(2, purpose_col).value = "上次导出的用途"
            workbook.save(template)
            with patch.dict(os.environ, {"KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                                         "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": ""}):
                first = build_export(self.session, [], [1])
                self.assertEqual(Path(first["file_path"]), template)
                self.assertEqual(latest_export(self.session)["document_no"], first["document_no"])
                self.session.get(DemandItem, 1).requested_qty = "3"
                second = build_export(self.session, [], [1])
                self.assertEqual(Path(second["file_path"]), template)
                self.assertNotEqual(second["document_no"], first["document_no"])
                self.assertEqual(latest_export(self.session)["document_no"], second["document_no"])
                workbook = load_workbook(BytesIO(template.read_bytes()))
                self.assertEqual(workbook.active["I2"].value, 3)
                self.assertIsNone(workbook.active.cell(2, purpose_col).value)
                workbook.active["I2"] = 9
                workbook.save(template)
                with self.assertRaisesRegex(ValueError, "修改.*重新导出"):
                    latest_export(self.session)

    def test_export_rejects_manual_unit_when_material_master_unit_is_blank(self) -> None:
        self.session.add(Material(
            code="1.MEC.1.01.001",
            name="测试物料",
            unit="",
            category_prefix="1.MEC.1.01",
            normalized_name="测试物料",
            normalized_spec="",
            normalized_brand="",
        ))
        self.session.add(DemandRequest(
            id=1,
            flow_no="MR-UNIT-001",
            idempotency_key="unit-export-test",
            project_name="测试项目",
            oa_no="OA-UNIT-001",
        ))
        self.session.add(DemandItem(
            id=1,
            demand_id=1,
            trace_no="MR-UNIT-001-L001",
            material_code="1.MEC.1.01.001",
            unit="个",
            requested_qty="1",
            approved_qty="1",
            purchase_qty="1",
            status="待请购",
        ))
        self.session.commit()

        template = resolve_template()
        self.assertTrue(template.is_file())
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
            "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": str(Path(folder) / "采购申请.XLS"),
        }):
            with self.assertRaisesRegex(ValueError, "物料主数据.*计量单位为空"):
                build_export(self.session, [1], [])

    def test_export_writes_the_exact_material_master_unit(self) -> None:
        self.session.add(Material(
            code="1.MEC.1.01.002",
            name="测试物料",
            unit="套",
            category_prefix="1.MEC.1.01",
            normalized_name="测试物料",
            normalized_spec="",
            normalized_brand="",
        ))
        self.session.add(DemandRequest(
            id=2,
            flow_no="MR-UNIT-002",
            idempotency_key="unit-export-test-2",
            project_name="测试项目",
            oa_no="OA-UNIT-002",
        ))
        self.session.add(DemandItem(
            id=2,
            demand_id=2,
            trace_no="MR-UNIT-002-L001",
            material_code="1.MEC.1.01.002",
            unit="个",
            requested_qty="1",
            approved_qty="1",
            purchase_qty="1",
            status="待请购",
        ))
        self.session.commit()

        template = resolve_template()
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
            "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": str(Path(folder) / "采购申请.XLS"),
        }):
            result = build_export(self.session, [2], [])
            workbook = load_workbook(BytesIO(Path(result["file_path"]).read_bytes()), data_only=False)

        sheet = workbook["采购申请"]
        self.assertEqual(sheet["H2"].value, "套")

    def test_export_normalizes_control_characters_from_material_master_unit(self) -> None:
        self.session.add(Material(
            code="1.MEC.1.01.004",
            name="带控制字符单位的测试物料",
            unit="个\r\n",
            category_prefix="1.MEC.1.01",
            normalized_name="带控制字符单位的测试物料",
            normalized_spec="",
            normalized_brand="",
        ))
        self.session.add(DemandRequest(
            id=5,
            flow_no="MR-UNIT-003",
            idempotency_key="unit-export-test-3",
            project_name="测试项目",
            oa_no="OA-UNIT-003",
        ))
        self.session.add(DemandItem(
            id=5,
            demand_id=5,
            trace_no="MR-UNIT-003-L001",
            material_code="1.MEC.1.01.004",
            unit="个\r",
            requested_qty="1",
            approved_qty="1",
            purchase_qty="1",
            status="待请购",
        ))
        self.session.commit()

        template = resolve_template()
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
            "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": str(Path(folder) / "采购申请.XLS"),
        }):
            result = build_export(self.session, [5], [])
            workbook = load_workbook(BytesIO(Path(result["file_path"]).read_bytes()), data_only=False)

        value = workbook["采购申请"]["H2"].value
        self.assertEqual(value, "个")
        self.assertNotIn("\r", value)
        self.assertNotIn("\n", value)

    def test_repair_import_file_normalizes_headers_and_units_before_erp_import(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "采购申请.xls"
            workbook = load_workbook(
                BytesIO(resolve_template().read_bytes()),
                data_only=False,
            )
            sheet = workbook[workbook.sheetnames[0]]
            sheet.cell(1, 1).value = "日期"
            sheet.cell(1, 8).value = "单位"
            sheet.cell(2, 8).value = "个\r"
            sheet.cell(2, 7).value = "1.MEC.1.01.001 \r\n"
            sheet.cell(2, 13).value = "项目A\t"
            workbook.save(path)

            result = repair_import_file(path)
            repaired = load_workbook(BytesIO(path.read_bytes()), data_only=False)
            repaired_sheet = repaired[repaired.sheetnames[0]]

        self.assertGreater(result["header_changes"], 0)
        self.assertEqual(result["unit_changes"], 1)
        self.assertEqual(result["data_changes"], 3)
        self.assertEqual(repaired_sheet.cell(1, 1).value, "日期    ")
        self.assertEqual(repaired_sheet.cell(2, 8).value, "个")
        self.assertEqual(repaired_sheet.cell(2, 7).value, "1.MEC.1.01.001")
        self.assertEqual(repaired_sheet.cell(2, 13).value, "项目A")

    def test_export_sets_oa_number_for_a_single_selected_demand(self) -> None:
        self.session.add(Material(
            code="1.MEC.1.01.003",
            name="测试物料",
            unit="个",
            category_prefix="1.MEC.1.01",
            normalized_name="测试物料",
            normalized_spec="",
            normalized_brand="",
        ))
        demand = DemandRequest(
            id=3,
            flow_no="MR-OA-001",
            idempotency_key="oa-export-test",
            project_name="测试项目",
        )
        self.session.add(demand)
        self.session.add(DemandItem(
            id=3,
            demand_id=3,
            trace_no="MR-OA-001-L001",
            material_code="1.MEC.1.01.003",
            requested_qty="1",
            approved_qty="1",
            purchase_qty="1",
            status="待请购",
        ))
        self.session.commit()

        template = resolve_template()
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
            "KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH": str(Path(folder) / "采购申请.XLS"),
        }):
            result = build_export(self.session, [3], [], oa_no="OA-20000101-001")
            workbook = load_workbook(BytesIO(Path(result["file_path"]).read_bytes()), data_only=False)

        self.assertEqual(self.session.get(DemandRequest, 3).oa_no, "OA-20000101-001")
        sheet = workbook["采购申请"]
        oa_col = next(cell.column for cell in sheet[1] if cell.value == "OA流程编码")
        self.assertEqual(sheet.cell(2, oa_col).value, "OA-20000101-001")

    def test_export_groups_missing_new_material_master_codes_by_demand(self) -> None:
        self.session.add(DemandRequest(
            id=4,
            flow_no="MR-NEW-001",
            idempotency_key="new-master-check",
            project_name="测试项目",
        ))
        for index, code in enumerate(("1.MEC.1.01.099", "1.MEC.1.01.100"), start=1):
            self.session.add(DemandItem(
                id=40 + index,
                demand_id=4,
                line_no=index,
                trace_no=f"MR-NEW-001-L{index:03d}",
                final_material_code=code,
                material_name=f"新增物料{index}",
                is_new_material="是",
                requested_qty="1",
                approved_qty="1",
                purchase_qty="1",
                status="待建码",
            ))
        self.session.commit()

        template = resolve_template()
        with patch.dict(os.environ, {"KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH": str(template)}):
            with self.assertRaisesRegex(ValueError, "以下新增物料代码尚未进入物料主数据") as raised:
                build_export(self.session, [4], [])

        self.assertIn("1.MEC.1.01.099", str(raised.exception))
        self.assertIn("未填写 OA 流程编号", str(raised.exception))
        self.assertNotIn("第1行物料代码不完整", str(raised.exception))
