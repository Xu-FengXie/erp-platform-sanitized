from __future__ import annotations

import unittest
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    MaterialSuggestRequest,
    NewMaterialSummaryDecisionRequest,
    PurchaseRequisitionCreateRequest,
    PurchaseRequisitionLineRequest,
    build_new_material_summary_workbook,
    create_demand_request,
    create_purchase_requisition_record,
    decide_new_material_summary,
    kingdee_material_import_row,
    normalize_kingdee_header,
    list_new_material_summary,
    sync_new_material_summary,
    sync_new_material_summary_from_folder,
)
from app.classification_review import classification_review_fingerprint
from app.coding import clean_text
from app.demand_workflow import decide_demand_request
from app.models import (
    DemandEvent,
    DemandItem,
    DemandRequest,
    Material,
    MaterialCategory,
    MaterialClassificationReview,
    MaterialBrand,
    NewMaterialSummary,
    Project,
)
import app.main as main_module


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


class NewMaterialSummaryTests(unittest.TestCase):
    def test_kingdee_numeric_description_is_written_as_text(self):
        class Cell:
            NumberFormat = "General"
            Value2 = None

        cell = Cell()
        main_module._write_kingdee_cell_value(cell, "产品描述", "2775375")
        self.assertEqual(cell.NumberFormat, "@")
        self.assertEqual(cell.Value2, "2775375")

    def test_kingdee_empty_text_write_clears_template_cell_contents(self):
        class Cell:
            NumberFormat = "General"
            Value2 = "template residue"

            def __init__(self):
                self.clear_count = 0

            def ClearContents(self):
                self.clear_count += 1
                self.Value2 = None

        cell = Cell()
        main_module._write_kingdee_cell_value(cell, "供应商", "")
        self.assertEqual(cell.clear_count, 1)
        self.assertEqual(cell.Value2, "")

    def test_kingdee_supplier_columns_are_explicitly_blank(self):
        row = NewMaterialSummary(
            suggested_code="1.MEC.1.01.123",
            material_name="测试物料",
            spec="TEST-01",
            product_name="Test material",
            unit="个",
        )
        values = kingdee_material_import_row(row, None)
        for header in main_module.KINGDEE_SUPPLIER_BLANK_HEADERS:
            self.assertEqual(values[header], "")

    def test_clean_text_removes_excel_boundary_invisible_characters(self):
        self.assertEqual(clean_text("\u200b\t产品描述\r\n\u200d"), "产品描述")

    def test_kingdee_export_values_remove_trailing_whitespace_without_breaking_unit_groups(self):
        self.assertEqual(
            main_module.clean_kingdee_export_value("产品描述", "描述\t\r\n"),
            "描述",
        )
        self.assertEqual(
            main_module.clean_kingdee_export_value("计量单位组_FName", "个 \r\n"),
            "个\r\n",
        )

    def test_kingdee_first_data_row_text_fields_are_cleaned_after_business_write(self):
        class Cell:
            HasFormula = False
            NumberFormat = "General"
            Value2 = None

        values = {
            "产品描述": "中文描述\u00a0 ",
            "Product name": "English name\u200b\t",
            "Product description": "English description\r\n",
        }
        cells = {header: Cell() for header in values}
        for header, value in values.items():
            main_module._write_kingdee_cell_value(cells[header], header, value)

        # 模拟保存前的最终清理：首行必须和后续行走同一条清洗路径。
        for header, cell in cells.items():
            cleaned = main_module.clean_kingdee_export_value(header, cell.Value2)
            if cleaned != cell.Value2:
                main_module._write_kingdee_cell_value(cell, header, cleaned)

        self.assertEqual(cells["产品描述"].Value2, "中文描述")
        self.assertEqual(cells["Product name"].Value2, "English name")
        self.assertEqual(cells["Product description"].Value2, "English description")

    def test_kingdee_header_normalization_ignores_legacy_excel_text_prefix(self):
        self.assertEqual(normalize_kingdee_header("'产品描述"), "产品描述")
        self.assertEqual(normalize_kingdee_header("产品描述\r\n"), "产品描述")

    def test_kingdee_descriptions_are_optional_but_other_required_fields_remain_required(self):
        self.assertNotIn("产品描述", main_module.KINGDEE_REQUIRED_MATERIAL_FIELDS)
        self.assertNotIn("Product description", main_module.KINGDEE_REQUIRED_MATERIAL_FIELDS)
        for field in ("代码", "名称", "规格型号", "Product name", "物料属性_FName"):
            self.assertIn(field, main_module.KINGDEE_REQUIRED_MATERIAL_FIELDS)

    def setUp(self):
        self.session = make_session()
        self.session.add(
            MaterialCategory(
                prefix="1.MEC.1.01",
                name="安装件",
                full_name="原材料_机械类_安装件",
                level=4,
                parent_prefix="1.MEC.1",
                material_serial_width=3,
            )
        )
        self.session.add(
            Project(
                source_code="TEST",
                project_code="TEST",
                project_name="测试项目",
                full_name="测试项目",
                start_date="2026-01-01",
                status="进行中",
            )
        )
        self.session.add(
            MaterialBrand(
                code="146",
                name="NA",
                remark="服务类、小品牌、线上品牌选择此项",
            )
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def add_request(self, request_no: str, name: str, spec: str, code: str = "1.MEC.1.01"):
        return create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                request_no=request_no,
                requester="PMC",
                project_name="测试项目",
                items=[
                    PurchaseRequisitionLineRequest(
                        material_code=code,
                        material_name=name,
                        spec=spec,
                        brand="米思米",
                        product_desc="铝合金安装件",
                        product_name="Mounting part",
                        brand_en="MISUMI",
                        product_desc_en="Aluminum mounting part",
                        material_attr="外购",
                        unit="个",
                    )
                ],
            ),
        )

    def add_demand_request(self, key: str, name: str, spec: str):
        receipt = create_demand_request(
            self.session,
            {
                "applicant_name": "张三",
                "project_no": "TEST",
                "project_name": "测试项目",
                "required_date": "2026-08-15",
                "purpose": "测试项目",
                "items": [{
                    "material_code": "1.MEC.1.01.待编码",
                    "suggested_code": "1.MEC.1.01.001",
                    "category_prefix": "1.MEC.1.01",
                    "material_name": name,
                    "spec": spec,
                    "brand": "米思米",
                    "quantity": "2",
                    "is_new_material": True,
                }],
            },
            idempotency_key=key,
        )
        demand = self.session.query(DemandRequest).filter_by(flow_no=receipt["flow_no"]).one()
        return receipt, demand

    def test_sync_collects_unmatched_items_from_multiple_requests_and_deduplicates_same_material(self):
        self.add_request("PR-001", "精密安装座", "BASE-01")
        self.add_request("PR-002", "精密安装座", "BASE-01")
        self.add_request("PR-003", "转接板", "ADAPTER-02")

        result = sync_new_material_summary(self.session)
        rows = list_new_material_summary(self.session)

        self.assertEqual(result["source_lines"], 3)
        self.assertEqual(result["summary_count"], 2)
        self.assertEqual(len(rows), 2)
        duplicate = next(row for row in rows if row["material_name"] == "精密安装座")
        self.assertEqual(duplicate["source_count"], 2)
        self.assertIn("PR-001", duplicate["request_numbers"])
        self.assertIn("PR-002", duplicate["request_numbers"])
        self.assertEqual(duplicate["approval_status"], "待新增")
        self.assertTrue(duplicate["suggested_code"].startswith("1.MEC.1.01."))

    def test_demand_source_quantity_is_exposed_for_the_summary_approval_table(self):
        self.add_demand_request("quantity-source-001", "数量测试物料", "QTY-01")
        sync_new_material_summary(self.session)
        summary = self.session.query(NewMaterialSummary).one()
        details = json.loads(summary.source_details)
        details[0].pop("quantity", None)
        summary.source_details = json.dumps(details, ensure_ascii=False)
        self.session.commit()

        rows = list_new_material_summary(self.session)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sources"][0]["quantity"], "2")

    def test_approved_rows_can_be_exported_with_complete_material_fields(self):
        self.add_request("PR-004", "精密安装座", "BASE-03")
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()

        decided = decide_new_material_summary(
            self.session,
            row.id,
            NewMaterialSummaryDecisionRequest(action="批准", operator="PMC", note="核对通过"),
        )
        content = build_new_material_summary_workbook(self.session)
        workbook = load_workbook(BytesIO(content), data_only=True)
        sheet = workbook["新增物料汇总"]

        self.assertEqual(decided["approval_status"], "已批准")
        self.assertEqual(sheet.cell(1, 1).value, "物料代码")
        self.assertEqual(sheet.cell(2, 2).value, "精密安装座")
        self.assertEqual(sheet.cell(2, 3).value, "BASE-03")
        self.assertEqual(sheet.cell(2, 7).value, "Mounting part")
        self.assertEqual(sheet.cell(2, 10).value, "MISUMI")

    def test_approval_cleans_summary_fields_and_returns_a_notice(self):
        row = NewMaterialSummary(
            source_fingerprint="approval-cleans-fields",
            suggested_code="1.MEC.1.01.201",
            category_prefix="1.MEC.1.01",
            material_name="\u200b 精密安装座 \u00a0",
            spec="''",
            product_desc="\"\"",
            brand="\ufeff 米思米 \u3000",
            brand_en="\u200b''\u200b",
            material_attr="\u00a0 外购 \u00a0",
            unit="\u200b 个 \u200b",
            approval_status="待审批",
        )
        self.session.add(row)
        self.session.commit()

        result = decide_new_material_summary(
            self.session,
            row.id,
            NewMaterialSummaryDecisionRequest(
                action="批准",
                operator="PMC",
                final_category_prefix="1.MEC.1.01",
                final_material_code="1.MEC.1.01.201",
            ),
        )

        self.session.refresh(row)
        self.assertEqual(row.material_name, "精密安装座")
        self.assertEqual(row.spec, "")
        self.assertEqual(row.product_desc, "")
        self.assertEqual(row.brand, "米思米")
        self.assertEqual(row.brand_en, "")
        self.assertEqual(row.material_attr, "外购")
        self.assertEqual(row.unit, "个")
        self.assertTrue(result["cleaned_fields"])
        self.assertIn("已清理", result["cleaned_notice"])

    def test_approved_suggested_code_does_not_change_when_an_earlier_source_is_cancelled(self):
        first = self.add_request("PR-005", "物料A", "A-01")
        self.add_request("PR-006", "物料B", "B-01")
        sync_new_material_summary(self.session)
        rows = {row.material_name: row for row in self.session.query(NewMaterialSummary).all()}
        original_code = rows["物料B"].suggested_code
        decide_new_material_summary(
            self.session,
            rows["物料B"].id,
            NewMaterialSummaryDecisionRequest(action="批准", operator="PMC"),
        )
        first.status = "已取消"
        self.session.commit()

        sync_new_material_summary(self.session)
        refreshed = self.session.get(NewMaterialSummary, rows["物料B"].id)

        self.assertEqual(refreshed.suggested_code, original_code)
        self.assertEqual(refreshed.approval_status, "待新增")

    def test_folder_sync_reads_only_new_material_rows_and_deduplicates_across_files(self):
        headers = [
            "物料代码", "物料名称", "规格型号", "产品描述", "Product name",
            "Product description", "商品品牌", "Brand", "物料属性", "计量单位", "是否新增编码",
        ]
        with TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            for filename in ["PR-101.xlsx", "PR-102.xlsx"]:
                workbook = Workbook()
                sheet = workbook.active
                sheet.title = "请购单"
                sheet.append(headers)
                sheet.append([
                    "1.MEC.1.01", "精密安装座", "BASE-FOLDER-01", "铝合金安装件", "Mounting part",
                    "Aluminum mounting part", "米思米", "MISUMI", "外购", "个", "是",
                ])
                sheet.append([
                    "1.MEC.1.01.999", "无需新增", "OLD-01", "", "", "", "", "", "外购", "个", "否",
                ])
                workbook.save(folder / filename)

            template = Workbook()
            template.active.append(headers)
            template.active.append(["1.MEC.1.01", "模板样例", "SAMPLE", "", "", "", "", "", "外购", "个", "是"])
            template.save(folder / "物料采购申请模板.xlsx")

            result = sync_new_material_summary_from_folder(self.session, folder)
            rows = list_new_material_summary(self.session)

        self.assertEqual(result["scanned_files"], 2)
        self.assertEqual(result["source_lines"], 2)
        self.assertEqual(result["summary_count"], 1)
        self.assertEqual(result["failed_files"], [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_count"], 2)
        self.assertIn("PR-101", rows[0]["request_numbers"])
        self.assertIn("PR-102", rows[0]["request_numbers"])

    def test_kingdee_row_maps_approved_material_to_exact_template_headers(self):
        row = NewMaterialSummary(
            source_fingerprint="kingdee-test",
            suggested_code="1.MEC.1.01.123",
            material_name="精密安装座",
            spec="BASE-KIS-01",
            product_desc="铝合金安装件",
            product_name="Mounting part",
            product_desc_en="Aluminum mounting part",
            brand="米思米",
            brand_en="MISUMI",
            material_attr="外购",
            unit="个",
            approval_status="已批准",
        )

        brand = MaterialBrand(code="006", name="米思米", remark="MISUMI")
        values = kingdee_material_import_row(row, brand)

        self.assertEqual(values["代码"], "1.MEC.1.01.123")
        self.assertEqual(values["名称"], "精密安装座")
        self.assertIs(values["明细"], True)
        self.assertEqual(values["规格型号"], "BASE-KIS-01")
        self.assertEqual(values["商品品牌_FName"], "米思米")
        self.assertEqual(values["商品品牌_FNumber"], "006")
        self.assertEqual(values["Brand"], "MISUMI")
        self.assertEqual(values["计量单位组_FName"], "个\r\n")
        self.assertEqual(values["基本计量单位_FName"], "个")
        self.assertEqual(values["基本计量单位_FGroupName"], "个\r\n")
        self.assertEqual(values["采购计量单位_FName"], "个")
        self.assertEqual(values["采购计量单位_FGroupName"], "个\r\n")
        self.assertEqual(values["库存计量单位_FName"], "个")
        self.assertEqual(values["库存计量单位_FGroupName"], "个\r\n")
        self.assertEqual(values["物料属性_FName"], "外购")
        self.assertEqual(values["助记码"], "")
        self.assertEqual(values["全球唯一标识内码"], "")
        self.assertEqual(values["物料全名"], "")

    def test_kingdee_brand_number_is_written_as_text_to_preserve_leading_zero(self):
        class FakeCell:
            def __init__(self):
                self.NumberFormat = "General"
                self.Value2 = None

        cell = FakeCell()

        main_module._write_kingdee_cell_value(cell, "商品品牌_FNumber", "040")

        self.assertEqual(cell.NumberFormat, "@")
        self.assertEqual(cell.Value2, "040")

    def test_chinese_and_english_brand_are_not_forced_blank_kingdee_headers(self):
        self.assertNotIn("Brand", main_module.KINGDEE_FORCED_BLANK_HEADERS)
        self.assertNotIn("商品品牌_FName", main_module.KINGDEE_FORCED_BLANK_HEADERS)
        self.assertNotIn("商品品牌_FNumber", main_module.KINGDEE_FORCED_BLANK_HEADERS)

    def test_kingdee_template_row_keeps_defaults_and_only_blanks_requested_fields(self):
        headers = [
            "代码",
            "名称",
            "明细",
            "商品品牌_FName",
            "商品品牌_FNumber",
            "Brand",
            "助记码",
            "物料全名",
            "全球唯一标识内码",
            "存货科目代码_FNumber",
            "税率",
        ]
        template_values = [
            "SAMPLE",
            "样板物料",
            True,
            "*",
            "*",
            "Sample brand",
            "SAMPLE",
            "原材料_样板分类",
            "{SAMPLE-GUID}",
            "1403",
            13,
        ]

        merged = main_module.merge_kingdee_template_row(
            headers,
            template_values,
            {
                "代码": "1.MEC.1.01.123",
                "名称": "精密安装座",
                "明细": True,
                "商品品牌_FName": "米思米",
                "商品品牌_FNumber": "不得写入",
                "Brand": "MISUMI",
            },
        )

        self.assertEqual(merged[0], "1.MEC.1.01.123")
        self.assertEqual(merged[1], "精密安装座")
        self.assertIs(merged[2], True)
        self.assertEqual(merged[3:5], ["米思米", "不得写入"])
        self.assertEqual(merged[5], "MISUMI")
        self.assertEqual(merged[6:9], ["", "", ""])
        self.assertEqual(merged[9], "1403")
        self.assertEqual(merged[10], 13)

    def test_saving_kingdee_export_config_does_not_require_legacy_source_folder(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            missing_source = root / "已停用的请购来源"
            output_folder = root / "物料导入"
            template_path = root / "模板" / "物料 - 模板.XLS"
            template_path.parent.mkdir(parents=True)
            template_path.write_bytes(b"kingdee template placeholder")
            config_path = root / "new_material_summary_config.json"
            payload = main_module.NewMaterialSummaryConfigRequest(
                source_folder=str(missing_source),
                output_folder=str(output_folder),
                template_path=str(template_path),
                staging_file=str(root / "staging" / "物料.XLS"),
                importer_exe="",
            )

            with patch.object(main_module, "NEW_MATERIAL_SUMMARY_CONFIG_PATH", config_path):
                saved = main_module.save_new_material_summary_config(payload)

            self.assertEqual(saved["source_folder"], str(missing_source))
            self.assertFalse(missing_source.exists())
            self.assertTrue(output_folder.is_dir())
            self.assertEqual(saved["template_path"], str(template_path))

    def test_kingdee_template_discovery_finds_template_in_nested_template_folder(self):
        with TemporaryDirectory() as folder:
            database_folder = Path(folder) / "数据库"
            default_path = database_folder / "物料 - 模板.XLS"
            nested_path = database_folder / "模板" / "物料 - 模板.XLS"
            nested_path.parent.mkdir(parents=True)
            nested_path.write_bytes(b"nested kingdee template")

            with patch.object(main_module, "DEFAULT_KINGDEE_MATERIAL_TEMPLATE", default_path):
                discovered = main_module.discover_kingdee_material_template()

            self.assertEqual(discovered, nested_path)

    def test_kingdee_staging_file_resolves_unlocked_latest_candidate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = {
                "output_folder": str(root),
                "template_path": str(root / "template.XLS"),
                "staging_file": str(root / "物料.XLS"),
            }

            locked = root / "物料.XLS"
            unlocked = root / "物料_20260806_110000_111111.XLS"
            locked.write_bytes(b"locked placeholder")
            unlocked.write_bytes(b"unlocked placeholder")

            with patch.object(main_module, "_is_file_locked", side_effect=lambda path: path == locked):
                resolved = main_module._resolve_latest_kingdee_staging_file(config)

            self.assertEqual(resolved, unlocked)

    def test_kingdee_staging_file_falls_back_to_copy_when_all_locked(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = {
                "output_folder": str(root),
                "template_path": str(root / "template.XLS"),
                "staging_file": str(root / "物料.XLS"),
            }

            locked = root / "物料.XLS"
            locked.write_bytes(b"locked placeholder")

            with patch.object(main_module, "_is_file_locked", return_value=True):
                resolved = main_module._resolve_latest_kingdee_staging_file(config)

            self.assertNotEqual(resolved, locked)
            self.assertTrue(resolved.name.startswith("物料_"))

    def test_kingdee_export_regenerates_approved_and_previously_exported_rows(self):
        approved = NewMaterialSummary(
            source_fingerprint="kingdee-approved",
            suggested_code="1.MEC.1.01.121",
            material_name="已批准安装座",
            unit="个",
            approval_status="已批准",
        )
        exported = NewMaterialSummary(
            source_fingerprint="kingdee-exported",
            suggested_code="1.MEC.1.01.122",
            material_name="已导出安装座",
            unit="个",
            approval_status="已导出",
        )
        self.session.add_all([approved, exported])
        self.session.commit()

        with TemporaryDirectory() as folder, patch.object(
            main_module,
            "write_kingdee_material_xls",
            return_value={
                "file": str(Path(folder) / "物料.XLS"),
                "backup": "",
                "rows": 2,
                "validation": {"rows": 2, "columns": 167},
            },
        ) as writer:
            result = main_module.export_approved_kingdee_material_file(
                self.session,
                {
                    "output_folder": folder,
                    "template_path": str(Path(folder) / "物料 - 模板.XLS"),
                },
                [approved.id, exported.id],
            )

        self.assertEqual(result["rows"], 2)
        self.assertEqual(writer.call_count, 1)
        self.session.refresh(approved)
        self.session.refresh(exported)
        self.assertEqual(approved.approval_status, "待新增")
        self.assertEqual(exported.approval_status, "待新增")

    def test_kingdee_export_writes_only_selected_approved_rows(self):
        selected = NewMaterialSummary(
            source_fingerprint="kingdee-selected",
            suggested_code="1.MEC.1.01.131",
            material_name="选中安装座",
            unit="个",
            approval_status="已批准",
        )
        unselected = NewMaterialSummary(
            source_fingerprint="kingdee-unselected",
            suggested_code="1.MEC.1.01.132",
            material_name="未选中安装座",
            unit="个",
            approval_status="已批准",
        )
        self.session.add_all([selected, unselected])
        self.session.commit()

        with TemporaryDirectory() as folder, patch.object(
            main_module,
            "write_kingdee_material_xls",
            return_value={
                "file": str(Path(folder) / "物料.XLS"),
                "backup": "",
                "rows": 1,
                "validation": {"rows": 1, "columns": 167},
            },
        ) as writer:
            result = main_module.export_approved_kingdee_material_file(
                self.session,
                {
                    "output_folder": folder,
                    "template_path": str(Path(folder) / "物料 - 模板.XLS"),
                },
                [selected.id],
            )

        exported_values = writer.call_args.args[2]
        self.assertEqual(result["rows"], 1)
        self.assertEqual([row["代码"] for row in exported_values], ["1.MEC.1.01.131"])
        self.session.refresh(selected)
        self.session.refresh(unselected)
        self.assertEqual(selected.approval_status, "待新增")
        self.assertEqual(unselected.approval_status, "已批准")

    def test_kingdee_export_rejects_already_registered_rows(self):
        pending = NewMaterialSummary(
            source_fingerprint="kingdee-pending",
            suggested_code="1.MEC.1.01.133",
            material_name="待审批安装座",
            unit="个",
            approval_status="已新增",
        )
        self.session.add(pending)
        self.session.commit()

        with TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, "仅可导出待新增物料"):
            main_module.export_approved_kingdee_material_file(
                self.session,
                {
                    "output_folder": folder,
                    "template_path": str(Path(folder) / "物料 - 模板.XLS"),
                },
                [pending.id],
            )

    def test_kingdee_export_keeps_input_brand_when_brand_master_has_no_match(self):
        approved = NewMaterialSummary(
            source_fingerprint="kingdee-unmatched-brand",
            suggested_code="1.MEC.1.01.134",
            material_name="未建档品牌安装座",
            brand="未建档品牌",
            brand_en="UNKNOWN BRAND",
            unit="个",
            approval_status="已批准",
        )
        self.session.add(approved)
        self.session.commit()

        with TemporaryDirectory() as folder, patch.object(
            main_module,
            "write_kingdee_material_xls",
            return_value={
                "file": str(Path(folder) / "物料.XLS"),
                "backup": "",
                "rows": 1,
                "validation": {"rows": 1, "columns": 167},
            },
        ) as writer:
            main_module.export_approved_kingdee_material_file(
                self.session,
                {
                    "output_folder": folder,
                    "template_path": str(Path(folder) / "物料 - 模板.XLS"),
                },
                [approved.id],
            )

        values = writer.call_args.args[2][0]
        self.assertEqual(values["商品品牌_FName"], "")
        self.assertEqual(values["商品品牌_FNumber"], "")
        self.assertEqual(values["Brand"], "UNKNOWN BRAND")

    def test_kingdee_export_uses_application_brand_instead_of_master_remark(self):
        self.session.add(MaterialBrand(code="040", name="索雷博", remark=""))
        self.session.add(MaterialCategory(prefix="1.OPT.1.01", name="镜片", full_name="镜片", level=4, parent_prefix="1.OPT.1", material_serial_width=3))
        approved = NewMaterialSummary(
            source_fingerprint="kingdee-empty-brand-remark",
            suggested_code="1.OPT.1.01.135",
            material_name="光学镜片",
            brand="索雷博",
            brand_en="Thorlabs",
            unit="个",
            approval_status="已批准",
        )
        self.session.add(approved)
        self.session.commit()

        with TemporaryDirectory() as folder, patch.object(
            main_module,
            "write_kingdee_material_xls",
            return_value={
                "file": str(Path(folder) / "物料.XLS"),
                "backup": "",
                "rows": 1,
                "validation": {"rows": 1, "columns": 167},
            },
        ) as writer:
            main_module.export_approved_kingdee_material_file(
                self.session,
                {"output_folder": folder, "template_path": str(Path(folder) / "物料 - 模板.XLS")},
                [approved.id],
            )

        values = writer.call_args.args[2][0]
        self.assertEqual(values["商品品牌_FName"], "索雷博")
        self.assertEqual(values["商品品牌_FNumber"], "040")
        self.assertEqual(values["Brand"], "Thorlabs")

    def test_kingdee_row_does_not_replace_application_brand_with_master_remark(self):
        row = NewMaterialSummary(
            source_fingerprint="kingdee-brand-source",
            suggested_code="1.OPT.1.01.136",
            material_name="光学镜片",
            brand="索雷博",
            brand_en="THORLABS APPLICATION",
            unit="个",
            approval_status="已批准",
        )
        brand = MaterialBrand(code="040", name="索雷博", remark="OLD MASTER REMARK")

        values = kingdee_material_import_row(row, brand)

        self.assertEqual(values["商品品牌_FName"], "索雷博")
        self.assertEqual(values["商品品牌_FNumber"], "040")
        self.assertEqual(values["Brand"], "THORLABS APPLICATION")

    def test_kingdee_import_preparation_starts_bos_job_without_standalone_fimport(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output_folder = root / "output"
            output_folder.mkdir()
            output_file = output_folder / "物料.XLS"
            output_file.write_bytes(b"validated kingdee material file")
            staging_file = root / "legacy-staging" / "物料.XLS"
            config = {
                "output_folder": str(output_folder),
                "template_path": str(root / "template.XLS"),
                "staging_file": str(staging_file),
                "importer_exe": str(root / "FImport.exe"),
                "login_password": "temporary-secret",
            }

            class FakeJobs:
                def __init__(self):
                    self.calls = []

                def start(self, source_file, rows, *, login_password=""):
                    self.calls.append((Path(source_file), rows, login_password))
                    return {
                        "job_id": "job-001",
                        "status": "waiting_for_login",
                        "note": "waiting",
                    }

            jobs = FakeJobs()

            with patch.object(
                main_module,
                "validate_kingdee_material_xls",
                return_value={"rows": 1, "columns": 167},
            ), patch.object(main_module, "repair_material_schema_file", return_value={"changed": 0, "backup": ""}), patch.object(main_module, "KINGDEE_BOS_IMPORT_JOBS", jobs, create=True), patch.object(
                main_module.subprocess,
                "Popen",
            ) as popen:
                result = main_module.start_kingdee_new_material_import(
                    config,
                    launch_importer=True,
                )

            popen.assert_not_called()
            self.assertTrue(result["importer_launched"])
            self.assertFalse(result["requires_demonstration"])
            self.assertEqual(result["schema_repair"], {"changed": 0, "backup": ""})
            self.assertEqual(result["job_id"], "job-001")
            self.assertEqual(jobs.calls, [(output_file, 1, "temporary-secret")])
            self.assertNotIn("login_password", result)
            self.assertFalse(staging_file.exists())
            self.assertEqual(Path(result["source_file"]), output_file)

    def test_kingdee_import_uses_saved_password_when_request_omits_password(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output_folder = root / "output"
            output_folder.mkdir()
            output_file = output_folder / "物料.XLS"
            output_file.write_bytes(b"validated kingdee material file")
            config = {
                "output_folder": str(output_folder),
                "template_path": str(root / "template.XLS"),
                "staging_file": str(output_file),
                "importer_exe": "",
                "login_password": "",
            }

            class FakeJobs:
                def __init__(self):
                    self.calls = []

                def start(self, source_file, rows, *, login_password=""):
                    self.calls.append((Path(source_file), rows, login_password))
                    return {"job_id": "job-saved", "status": "queued", "note": "queued"}

            jobs = FakeJobs()
            with patch.object(
                main_module,
                "validate_kingdee_material_xls",
                return_value={"rows": 1, "columns": 167},
            ), patch.object(
                main_module,
                "load_saved_kingdee_bos_password",
                return_value="saved-secret",
                create=True,
            ), patch.object(main_module, "repair_material_schema_file", return_value={"changed": 0, "backup": ""}), patch.object(main_module, "KINGDEE_BOS_IMPORT_JOBS", jobs, create=True):
                result = main_module.start_kingdee_new_material_import(config, launch_importer=True)

            self.assertEqual(result["job_id"], "job-saved")
            self.assertEqual(jobs.calls, [(output_file, 1, "saved-secret")])

    def test_saved_kingdee_password_is_encrypted_for_current_windows_user(self):
        with TemporaryDirectory() as folder:
            password_file = Path(folder) / "kingdee-bos-password.bin"
            with patch.object(main_module, "KINGDEE_BOS_PASSWORD_PATH", password_file, create=True):
                main_module.save_kingdee_bos_password("remember-me")
                encrypted = password_file.read_bytes()
                restored = main_module.load_saved_kingdee_bos_password()

            self.assertNotIn(b"remember-me", encrypted)
            self.assertEqual(restored, "remember-me")

    def test_config_only_exposes_whether_kingdee_password_is_saved(self):
        with patch.object(
            main_module,
            "load_saved_kingdee_bos_password",
            return_value="saved-secret",
            create=True,
        ):
            config = main_module.load_new_material_summary_config()

        self.assertIs(config["password_saved"], True)
        self.assertNotIn("login_password", config)

    def test_config_api_returns_password_saved_as_boolean(self):
        with patch.object(
            main_module,
            "load_saved_kingdee_bos_password",
            return_value="",
        ):
            response = TestClient(main_module.app).get("/api/new-material-summary/config")

        self.assertEqual(response.status_code, 200)
        self.assertIs(response.json()["password_saved"], False)

    def test_kingdee_validation_accepts_excel_normalized_line_endings(self):
        self.assertTrue(main_module._kingdee_cell_values_equal("个\r\n", "个\n"))
        self.assertTrue(main_module._kingdee_cell_values_equal("个\n", "个\r\n"))
        self.assertFalse(main_module._kingdee_cell_values_equal("个\n", "条\n"))

    def test_kingdee_import_explains_how_to_refresh_an_outdated_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output_folder = root / "output"
            output_folder.mkdir()
            (output_folder / "物料.XLS").write_bytes(b"outdated")
            config = {
                "output_folder": str(output_folder),
                "template_path": str(root / "template.XLS"),
                "staging_file": str(output_folder / "物料.XLS"),
                "importer_exe": "",
            }

            with patch.object(
                main_module,
                "validate_kingdee_material_xls",
                side_effect=ValueError("存货科目代码与模板要求不一致"),
            ), patch.object(main_module, "repair_material_schema_file", return_value={"changed": 0, "backup": ""}), self.assertRaisesRegex(ValueError, "重新点击“导出待新增清单”"):
                main_module.start_kingdee_new_material_import(config, launch_importer=False)

    def test_online_demand_new_material_is_collected_and_approval_writes_final_code_back(self):
        receipt = create_demand_request(
            self.session,
            {
                "applicant_name": "张三",
                "department": "研发部",
                "project_no": "TEST",
                "project_name": "测试项目",
                "required_date": "2026-08-15",
                "purpose": "测试项目",
                "items": [{
                    "material_code": "1.MEC.1.01.待编码",
                    "suggested_code": "1.MEC.1.01.001",
                    "category_prefix": "1.MEC.1.01",
                    "material_name": "在线申请安装座",
                    "spec": "ONLINE-01",
                    "brand": "米思米",
                    "quantity": "2",
                    "is_new_material": True,
                }],
            },
            idempotency_key="online-new-material-summary-001",
        )
        demand = self.session.query(DemandRequest).filter_by(flow_no=receipt["flow_no"]).one()
        demand_item = self.session.query(DemandItem).filter_by(demand_id=demand.id).one()

        result = sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()
        listed = list_new_material_summary(self.session)[0]

        self.assertEqual(result["source_lines"], 1)
        self.assertEqual(row.request_numbers, receipt["flow_no"])
        self.assertEqual(json.loads(row.source_demand_ids), [demand.id])
        self.assertEqual(json.loads(row.source_demand_item_ids), [demand_item.id])
        self.assertEqual(row.suggested_code, "1.MEC.1.01.001")
        self.assertEqual(listed["sources"][0]["source_type"], "demand")
        self.assertEqual(listed["sources"][0]["source_label"], "物料需求单")
        self.assertEqual(listed["sources"][0]["application_no"], receipt["flow_no"])
        self.assertEqual(listed["sources"][0]["applicant"], "张三")

        decide_new_material_summary(
            self.session,
            row.id,
            NewMaterialSummaryDecisionRequest(action="批准", operator="PMC", note="编码确认"),
        )
        self.session.refresh(demand_item)
        self.assertEqual(demand_item.final_material_code, "1.MEC.1.01.001")
        event = self.session.query(DemandEvent).filter_by(demand_item_id=demand_item.id, event_type="确认物料代码").one()
        self.assertIn("1.MEC.1.01.001", event.note)

    def test_new_material_summary_trims_boundary_whitespace_from_demand_fields(self):
        create_demand_request(
            self.session,
            {
                "applicant_name": " 张三 ",
                "project_no": "TEST",
                "project_name": "测试项目",
                "items": [{
                    "material_code": "\u200b 1.MEC.1.01 \u3000",
                    "category_prefix": "\ufeff1.MEC.1.01\u200b",
                    "material_name": "\u200b 精密 安装座 \u200b",
                    "spec": "\t BASE 01 \r\n",
                    "brand": "\u00a0 米思米 \u3000",
                    "product_desc": "\n 铝合金 安装件 \t",
                    "product_name": "\u200b Mounting Part \u200b",
                    "brand_en": "\ufeff MISUMI \u200b",
                    "product_desc_en": "\u3000 Aluminum mounting part \u00a0",
                    "material_attr": "\t 外购 \n",
                    "unit": "\u200b 个 \u200b",
                    "quantity": "1",
                    "is_new_material": True,
                }],
            },
            idempotency_key="trim-new-material-summary-001",
        )

        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()

        self.assertEqual(row.category_prefix, "1.MEC.1.01")
        self.assertEqual(row.material_name, "精密 安装座")
        self.assertEqual(row.spec, "BASE 01")
        self.assertEqual(row.brand, "米思米")
        self.assertEqual(row.product_desc, "铝合金 安装件")
        self.assertEqual(row.product_name, "Mounting Part")
        self.assertEqual(row.brand_en, "MISUMI")
        self.assertEqual(row.product_desc_en, "Aluminum mounting part")
        self.assertEqual(row.material_attr, "外购")
        self.assertEqual(row.unit, "个")

    def test_returned_demand_archives_new_material_task_and_reapproval_restores_it(self):
        receipt, demand = self.add_demand_request(
            "return-new-material-summary-001",
            "退回后重提安装座",
            "RETURN-01",
        )
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()

        decide_demand_request(
            self.session,
            demand.id,
            action="退回",
            operator="PMC",
            note="申请资料需补充",
        )
        self.session.refresh(row)

        self.assertEqual(row.approval_status, "已退回")
        self.assertEqual(row.source_count, 0)
        self.assertEqual(json.loads(row.source_demand_ids), [])
        details = json.loads(row.source_details)
        self.assertEqual(details[0]["application_no"], receipt["flow_no"])
        self.assertEqual(details[0]["source_status"], "已退回")
        self.assertEqual(list_new_material_summary(self.session)[0]["sources"][0]["source_status"], "已退回")

        decide_demand_request(
            self.session,
            demand.id,
            action="批准",
            operator="PMC",
            note="资料已补齐",
        )
        self.session.refresh(row)

        self.assertEqual(row.approval_status, "待新增")
        self.assertEqual(row.source_count, 1)
        self.assertEqual(json.loads(row.source_demand_ids), [demand.id])
        self.assertNotIn("source_status", json.loads(row.source_details)[0])

    def test_deleting_one_of_multiple_demands_keeps_task_until_last_source_is_deleted(self):
        first_receipt, first_demand = self.add_demand_request(
            "delete-new-material-summary-001",
            "多来源安装座",
            "MULTI-01",
        )
        second_receipt, second_demand = self.add_demand_request(
            "delete-new-material-summary-002",
            "多来源安装座",
            "MULTI-01",
        )
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()
        self.assertEqual(row.source_count, 2)

        decide_demand_request(
            self.session,
            first_demand.id,
            action="删除",
            operator="PMC",
            note="首张需求单作废",
        )
        self.session.refresh(row)

        self.assertEqual(row.approval_status, "待新增")
        self.assertEqual(row.source_count, 1)
        self.assertEqual(json.loads(row.source_demand_ids), [second_demand.id])
        listed_sources = list_new_material_summary(self.session)[0]["sources"]
        self.assertEqual([source["application_no"] for source in listed_sources], [second_receipt["flow_no"]])

        decide_demand_request(
            self.session,
            second_demand.id,
            action="删除",
            operator="PMC",
            note="第二张需求单作废",
        )
        self.session.refresh(row)

        self.assertEqual(row.approval_status, "已删除")
        self.assertEqual(row.source_count, 0)
        self.assertEqual(json.loads(row.source_demand_ids), [])
        source_statuses = {
            detail["application_no"]: detail.get("source_status")
            for detail in json.loads(row.source_details)
        }
        self.assertEqual(source_statuses[first_receipt["flow_no"]], "已删除")
        self.assertEqual(source_statuses[second_receipt["flow_no"]], "已删除")

    def test_deleting_demand_does_not_remove_matching_template_source(self):
        _receipt, demand = self.add_demand_request(
            "delete-demand-keep-template-001",
            "模板与需求共用安装座",
            "SHARED-01",
        )
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()
        details = json.loads(row.source_details)
        details.append({
            "source_key": "template:共享模板.xlsx:2",
            "source_type": "template",
            "source_label": "模板导入（无请购需求）",
            "source_id": "共享模板.xlsx",
            "item_id": 2,
            "application_no": "TMP-SHARED-001",
            "applicant": "李四",
            "source_file": "共享模板.xlsx",
            "source_row": "2",
            "material_code": "1.MEC.1.01",
        })
        row.source_details = json.dumps(details, ensure_ascii=False)
        row.source_requisition_ids = json.dumps(["共享模板.xlsx"], ensure_ascii=False)
        row.source_item_ids = json.dumps([2], ensure_ascii=False)
        row.request_numbers = f"{row.request_numbers}、TMP-SHARED-001"
        row.source_count = 2
        self.session.commit()

        decide_demand_request(
            self.session,
            demand.id,
            action="删除",
            operator="PMC",
            note="需求取消但模板申请保留",
        )
        self.session.refresh(row)

        self.assertEqual(row.approval_status, "待新增")
        self.assertEqual(row.source_count, 1)
        self.assertEqual(json.loads(row.source_requisition_ids), ["共享模板.xlsx"])
        self.assertEqual(row.request_numbers, "TMP-SHARED-001")
        listed_sources = list_new_material_summary(self.session)[0]["sources"]
        self.assertEqual([source["source_type"] for source in listed_sources], ["template"])

    def test_whole_application_rejection_rejects_every_pending_material_in_that_application(self):
        request_model = getattr(main_module, "NewMaterialSummaryGroupDecisionRequest", None)
        reject_group = getattr(main_module, "decide_new_material_summary_group", None)
        self.assertIsNotNone(request_model)
        self.assertTrue(callable(reject_group))
        receipt = create_demand_request(
            self.session,
            {
                "applicant_name": "张三",
                "project_no": "TEST",
                "project_name": "测试项目",
                "items": [
                    {
                        "category_prefix": "1.MEC.1.01",
                        "suggested_code": "1.MEC.1.01.011",
                        "material_name": "整单驳回安装座A",
                        "spec": "GROUP-REJECT-A",
                        "quantity": "1",
                        "is_new_material": True,
                    },
                    {
                        "category_prefix": "1.MEC.1.01",
                        "suggested_code": "1.MEC.1.01.012",
                        "material_name": "整单驳回安装座B",
                        "spec": "GROUP-REJECT-B",
                        "quantity": "1",
                        "is_new_material": True,
                    },
                ],
            },
            idempotency_key="whole-application-reject-001",
        )
        sync_new_material_summary(self.session)
        rows = self.session.query(NewMaterialSummary).order_by(NewMaterialSummary.id).all()
        source_keys = [json.loads(row.source_details)[0]["source_key"] for row in rows]

        result = reject_group(
            self.session,
            request_model(
                action="驳回",
                operator="PMC",
                note="整单资料不符合建码要求",
                source_keys=source_keys,
                summary_ids=[row.id for row in rows],
            ),
        )

        self.assertEqual(result["application_no"], receipt["flow_no"])
        self.assertEqual(result["rejected_source_count"], 2)
        self.assertEqual(result["fully_rejected_count"], 2)
        self.assertEqual(result["retained_shared_count"], 0)
        self.assertTrue(all(row.approval_status == "已驳回" for row in rows))
        self.assertTrue(all(row.source_count == 0 for row in rows))
        self.assertTrue(all(row.approval_note == "整单资料不符合建码要求" for row in rows))

        main_module.sync_new_material_summary_api(self.session)
        for row in rows:
            self.session.refresh(row)
        self.assertTrue(all(row.approval_status == "已驳回" for row in rows))
        self.assertTrue(all(row.source_count == 0 for row in rows))

        decide_new_material_summary(
            self.session,
            rows[0].id,
            NewMaterialSummaryDecisionRequest(action="恢复待审批", operator="PMC"),
        )
        self.session.refresh(rows[0])
        self.assertEqual(rows[0].approval_status, "待新增")
        self.assertEqual(rows[0].source_count, 1)
        self.assertEqual(rows[0].request_numbers, receipt["flow_no"])

    def test_whole_application_rejection_keeps_same_material_pending_for_another_application(self):
        request_model = getattr(main_module, "NewMaterialSummaryGroupDecisionRequest", None)
        reject_group = getattr(main_module, "decide_new_material_summary_group", None)
        first_receipt, _first_demand = self.add_demand_request(
            "shared-application-reject-001",
            "共享审批安装座",
            "SHARED-REJECT-01",
        )
        second_receipt, second_demand = self.add_demand_request(
            "shared-application-reject-002",
            "共享审批安装座",
            "SHARED-REJECT-01",
        )
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()
        details = json.loads(row.source_details)
        first_source = next(detail for detail in details if detail["application_no"] == first_receipt["flow_no"])

        result = reject_group(
            self.session,
            request_model(
                action="驳回",
                operator="PMC",
                note="第一张申请单整单驳回",
                source_keys=[first_source["source_key"]],
                summary_ids=[row.id],
            ),
        )
        self.session.refresh(row)

        self.assertEqual(result["rejected_source_count"], 1)
        self.assertEqual(result["fully_rejected_count"], 0)
        self.assertEqual(result["retained_shared_count"], 1)
        self.assertEqual(row.approval_status, "待新增")
        self.assertEqual(row.source_count, 1)
        self.assertEqual(json.loads(row.source_demand_ids), [second_demand.id])
        self.assertEqual(row.request_numbers, second_receipt["flow_no"])
        active_sources = list_new_material_summary(self.session)[0]["sources"]
        self.assertEqual([source["application_no"] for source in active_sources], [second_receipt["flow_no"]])

        main_module.sync_new_material_summary_api(self.session)
        self.session.refresh(row)
        self.assertEqual(row.approval_status, "待新增")
        self.assertEqual(row.source_count, 1)
        active_sources = list_new_material_summary(self.session)[0]["sources"]
        self.assertEqual([source["application_no"] for source in active_sources], [second_receipt["flow_no"]])

    def test_purchase_template_without_demand_imports_into_the_same_summary(self):
        headers = [
            "申请单号", "申请人", "物料代码", "物料名称", "规格型号", "产品描述",
            "计量单位", "是否新增编码", "Product name", "Product description", "Brand",
        ]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "请购单"
        sheet.append(headers)
        sheet.append([
            "TMP-20000101-001", "李四", "1.MEC.1.01", "无请购安装块", "BLOCK-01",
            "铝合金安装块", "个", "是", "Mounting block", "Aluminum mounting block", "MISUMI",
        ])
        stream = BytesIO()
        workbook.save(stream)

        importer = getattr(main_module, "import_new_material_summary_workbook", None)
        self.assertTrue(callable(importer), "应提供采购申请模板导入新增物料汇总的统一入口")
        result = importer(self.session, stream.getvalue(), "物料采购申请模板_已填写.xlsx")
        rows = list_new_material_summary(self.session)

        self.assertEqual(result["imported_lines"], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["material_name"], "无请购安装块")
        self.assertEqual(rows[0]["sources"][0]["source_type"], "template")
        self.assertEqual(rows[0]["sources"][0]["source_label"], "模板导入（无请购需求）")
        self.assertEqual(rows[0]["sources"][0]["application_no"], "TMP-20000101-001")
        self.assertEqual(rows[0]["sources"][0]["applicant"], "李四")

    def test_refresh_api_uses_database_sources_without_scanning_the_configured_folder(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "请购单"
        sheet.append(["申请单号", "申请人", "物料代码", "物料名称", "规格型号", "是否新增编码"])
        sheet.append(["TMP-MANUAL-001", "李四", "1.MEC.1.01", "手动导入安装块", "MANUAL-01", "是"])
        stream = BytesIO()
        workbook.save(stream)
        main_module.import_new_material_summary_workbook(
            self.session,
            stream.getvalue(),
            "手动导入采购申请.xlsx",
        )
        create_demand_request(
            self.session,
            {
                "applicant_name": "张三",
                "project_no": "TEST",
                "project_name": "测试项目",
                "items": [{
                    "category_prefix": "1.MEC.1.01",
                    "suggested_code": "1.MEC.1.01.002",
                    "material_name": "需求单安装块",
                    "spec": "DEMAND-01",
                    "quantity": "1",
                    "is_new_material": True,
                }],
            },
            idempotency_key="database-only-summary-refresh-001",
        )
        self.add_request("PR-HISTORY-001", "历史请购物料", "HISTORY-01")

        with patch.object(
            main_module,
            "sync_new_material_summary_from_folder",
            side_effect=AssertionError("刷新汇总不应扫描指定文件夹"),
        ):
            result = main_module.sync_new_material_summary_api(self.session)

        rows = list_new_material_summary(self.session)
        self.assertEqual(result["source_lines"], 1)
        self.assertEqual({row["material_name"] for row in rows}, {"手动导入安装块", "需求单安装块"})
        self.assertTrue(all(row["approval_status"] == "待新增" for row in rows))

    def test_bulk_approval_reports_incomplete_codes_and_approves_valid_rows(self):
        item_model = getattr(main_module, "NewMaterialSummaryBulkDecisionItem", None)
        request_model = getattr(main_module, "NewMaterialSummaryBulkDecisionRequest", None)
        bulk_decide = getattr(main_module, "bulk_decide_new_material_summary", None)
        self.assertIsNotNone(item_model)
        self.assertIsNotNone(request_model)
        self.assertTrue(callable(bulk_decide))
        valid = NewMaterialSummary(
            source_fingerprint="bulk-valid",
            suggested_code="1.MEC.1.01.001",
            category_prefix="1.MEC.1.01",
            material_name="批量审批有效物料",
            spec="BULK-VALID",
            approval_status="待审批",
        )
        incomplete = NewMaterialSummary(
            source_fingerprint="bulk-incomplete",
            suggested_code="1.MEC.1.01",
            category_prefix="1.MEC.1.01",
            material_name="批量审批缺码物料",
            spec="BULK-INCOMPLETE",
            approval_status="待审批",
        )
        self.session.add_all([valid, incomplete])
        self.session.commit()

        result = bulk_decide(
            self.session,
            request_model(
                action="批准",
                operator="PMC",
                items=[
                    item_model(
                        summary_id=valid.id,
                        final_material_code=valid.suggested_code,
                        final_category_prefix=valid.category_prefix,
                    ),
                    item_model(
                        summary_id=incomplete.id,
                        final_material_code=incomplete.suggested_code,
                        final_category_prefix=incomplete.category_prefix,
                    ),
                ],
            ),
        )

        self.session.refresh(valid)
        self.session.refresh(incomplete)
        self.assertEqual(result["approved_count"], 1)
        self.assertEqual(result["failed_count"], 1)
        self.assertIn("完整且有效", result["failed"][0]["error"])
        self.assertEqual(valid.approval_status, "已批准")
        self.assertEqual(incomplete.approval_status, "待审批")

    def test_released_summary_codes_can_be_suggested_and_approved_again(self):
        for serial, status in enumerate(("已删除", "已退回", "已驳回", "已失效"), 1):
            with self.subTest(status=status):
                code = f"1.MEC.1.01.{serial:03d}"
                previous = NewMaterialSummary(source_fingerprint=f"released-{serial}",
                    category_prefix="1.MEC.1.01", suggested_code=code,
                    material_name="历史物料", spec=f"OLD-{serial}", approval_status=status)
                pending = NewMaterialSummary(source_fingerprint=f"replacement-{serial}",
                    category_prefix="1.MEC.1.01", suggested_code=code,
                    material_name="新申请物料", spec=f"NEW-{serial}", approval_status="待审批")
                self.session.add_all([previous, pending])
                self.session.commit()
                suggestion = main_module.suggest_new_material_summary_code(self.session, pending.id, "1.MEC.1.01")
                self.assertEqual(suggestion["suggested_code"], code)
                result = decide_new_material_summary(self.session, pending.id,
                    NewMaterialSummaryDecisionRequest(action="批准", final_material_code=code,
                        final_category_prefix="1.MEC.1.01"))
                self.assertEqual(result["approval_status"], "已批准")
                self.assertEqual(result["suggested_code"], code)
                self.assertEqual(previous.approval_status, status)

    def test_active_summary_records_still_reserve_their_codes(self):
        for serial, status in enumerate(("待审批", "已批准", "已导出"), 1):
            with self.subTest(status=status):
                code = f"1.MEC.1.01.{serial:03d}"
                self.session.add(NewMaterialSummary(source_fingerprint=f"active-{serial}",
                    category_prefix="1.MEC.1.01", suggested_code=code,
                    material_name="占号物料", spec=f"ACTIVE-{serial}", approval_status=status))
                pending = NewMaterialSummary(source_fingerprint=f"conflict-{serial}",
                    category_prefix="1.MEC.1.01", suggested_code=code,
                    material_name="冲突物料", spec=f"CONFLICT-{serial}", approval_status="待审批")
                self.session.add(pending)
                self.session.commit()
                with self.assertRaisesRegex(ValueError, "物料代码已被其他新增物料占用"):
                    decide_new_material_summary(self.session, pending.id,
                        NewMaterialSummaryDecisionRequest(action="批准", final_material_code=code,
                            final_category_prefix="1.MEC.1.01"))
                self.session.rollback()
                self.assertEqual(pending.approval_status, "待审批")

    def test_existing_master_code_is_not_released_by_a_deleted_summary(self):
        code = "1.MEC.1.01.001"
        self.session.add(Material(code=code, name="已有物料", spec="MASTER-1",
            category_prefix="1.MEC.1.01", normalized_name="已有物料", normalized_spec="MASTER-1",
            normalized_brand="", serial_number=1, serial_width=3))
        self.session.add(NewMaterialSummary(source_fingerprint="deleted-master",
            category_prefix="1.MEC.1.01", suggested_code=code, approval_status="已删除"))
        pending = NewMaterialSummary(source_fingerprint="master-conflict",
            category_prefix="1.MEC.1.01", suggested_code=code,
            material_name="新申请物料", spec="NEW-MASTER", approval_status="待审批")
        self.session.add(pending)
        self.session.commit()
        with self.assertRaisesRegex(ValueError, "物料代码已存在"):
            decide_new_material_summary(self.session, pending.id,
                NewMaterialSummaryDecisionRequest(action="批准", final_material_code=code,
                    final_category_prefix="1.MEC.1.01"))

    def test_approval_regenerates_material_code_after_category_is_changed(self):
        self.session.add(
            MaterialCategory(
                prefix="1.ELC.7.3.07",
                name="电源供应器",
                full_name="原材料_电气类_计算机类_电源供应器",
                level=5,
                parent_prefix="1.ELC.7.3",
                material_serial_width=3,
            )
        )
        row = NewMaterialSummary(
            source_fingerprint="category-mismatch",
            suggested_code="1.MEC.1.01.088",
            category_prefix="1.MEC.1.01",
            material_name="分类不一致物料",
            spec="MISMATCH-01",
            approval_status="待审批",
        )
        self.session.add(row)
        self.session.commit()

        decided = decide_new_material_summary(
            self.session,
            row.id,
            NewMaterialSummaryDecisionRequest(
                action="批准",
                operator="PMC",
                final_material_code=row.suggested_code,
                final_category_prefix="1.ELC.7.3.07",
            ),
        )

        self.assertEqual(decided["category_prefix"], "1.ELC.7.3.07")
        self.assertEqual(decided["suggested_code"], "1.ELC.7.3.07.001")
        self.assertEqual(decided["approval_status"], "已批准")

    def test_unified_approval_saves_final_code_and_confirms_classification_review(self):
        self.add_request("PR-APPROVAL-01", "审批安装座", "APPROVAL-01")
        payload = MaterialSuggestRequest(name="审批安装座", spec="APPROVAL-01", brand="米思米")
        review = MaterialClassificationReview(
            fingerprint=classification_review_fingerprint(payload),
            name=payload.name,
            spec=payload.spec,
            brand=payload.brand,
            suggested_category_prefix="1.MEC.1.01",
            suggested_category_name="安装件",
            status="待审核",
        )
        self.session.add(review)
        self.session.commit()
        sync_new_material_summary(self.session)
        row = self.session.query(NewMaterialSummary).one()

        decided = decide_new_material_summary(
            self.session,
            row.id,
            NewMaterialSummaryDecisionRequest(
                action="批准",
                operator="PMC",
                final_category_prefix="1.MEC.1.01",
                final_material_code="1.MEC.1.01.088",
            ),
        )
        self.session.refresh(review)

        self.assertEqual(decided["suggested_code"], "1.MEC.1.01.088")
        self.assertEqual(decided["category_prefix"], "1.MEC.1.01")
        self.assertEqual(review.status, "已确认")
        self.assertEqual(review.final_category_prefix, "1.MEC.1.01")

    def test_pending_summary_classification_is_refreshed_when_algorithm_version_changes(self):
        payload = MaterialSuggestRequest(name="待刷新安装座", spec="REFRESH-01", brand="米思米")
        review = MaterialClassificationReview(
            fingerprint=classification_review_fingerprint(payload),
            name=payload.name,
            spec=payload.spec,
            brand=payload.brand,
            suggested_category_prefix="1.OLD.1",
            suggested_category_name="旧分类",
            status="待审核",
            source="新增物料汇总自动分类-v3",
        )
        self.session.add(review)
        self.session.commit()
        result = {
            "recommended_category": {"prefix": "1.MEC.1.01", "name": "安装件"},
            "confidence": {"level": "中", "percent": 75, "score": 70, "gap": 12},
            "decision": {"action": "人工确认", "reason": "需要人工确认"},
            "candidates": [],
            "hierarchy": {"complete": True, "recommended_prefix": "1.MEC.1.01"},
            "search": {},
        }

        with patch.object(main_module, "material_intelligent_classification_data", return_value=result) as classify:
            refreshed = main_module.ensure_new_material_summary_classification(self.session, payload)

        self.assertEqual(classify.call_count, 1)
        self.assertEqual(refreshed.id, review.id)
        self.assertEqual(refreshed.source, main_module.NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCE)
        self.assertEqual(refreshed.suggested_category_prefix, "1.MEC.1.01")
        self.assertEqual(refreshed.occurrence_count, 2)


if __name__ == "__main__":
    unittest.main()
