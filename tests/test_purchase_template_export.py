import os
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.purchase_export import build_purchase_request_workbook
from app.main import app, read_purchase_requisition_workbook
from app.models import Material, Project


HEADERS = [
    "序号",
    "请购人",
    "分类前缀",
    "物料名称",
    "规格型号",
    "产品描述",
    "Product name",
    "Product description",
    "商品品牌",
    "Brand",
    "计量单位",
    "数量",
    "需求到货时间",
    "用途/申请原因(如用于何设备/项目）Project name",
    "备注",
    "是否需要新增物料代码/物料分类（默认或空白为否）",
    "是否代购物料（默认或空白为否）",
]


def make_template(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "请购单"
    sheet.append(HEADERS)
    fill = PatternFill("solid", fgColor="D9EAD3")
    for row in range(2, 4):
        sheet.cell(row, 1, f'=IF(C{row}<>"",ROW()-1,"")')
        for column in range(4, 12):
            sheet.cell(row, column, f'=IF(C{row}="","","lookup")')
        for column in range(1, 18):
            sheet.cell(row, column).fill = fill
    validation = DataValidation(type="list", formula1='"是,否"')
    validation.add("P2:Q3")
    sheet.add_data_validation(validation)
    detail_validation = DataValidation(
        type="custom",
        formula1='OR(AND($P2<>"是",_xlfn.ISFORMULA(D2)),AND($P2="是",LEN(TRIM(D2))>0))',
    )
    detail_validation.add("D2:K3")
    sheet.add_data_validation(detail_validation)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = "A1:Q3"
    workbook.create_sheet("物料明细")
    workbook.save(path)


def material(index: int) -> dict[str, str]:
    return {
        "code": f"1.MEC.1.01.{index:03d}",
        "category_prefix": "1.MEC.1.01",
        "name": f"安装支架{index}",
        "spec": f"MODEL-{index}",
        "product_desc": "表面喷砂处理",
        "product_name": "Mounting bracket",
        "product_desc_en": "Sandblasted surface",
        "brand": "米思米",
        "brand_en": "MISUMI",
        "unit": "个",
    }


def active_project() -> Project:
    return Project(
        source_code="003",
        project_code="PRJ92",
        project_name="DEMO-PRJ-B",
        full_name="DEMO-PRJ-B",
        start_date="2024-01-02",
        completion_date="",
        status="进行中",
    )


def closed_project() -> Project:
    return Project(
        source_code="001",
        project_code="PRJ91",
        project_name="已结项设备",
        full_name="已结项设备",
        start_date="2022-12-01",
        completion_date="2025-12-31",
        status="已结项",
    )


def make_api_session(*rows):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = factory()
    session.add(active_project())
    session.add_all(rows)
    session.commit()
    return session


class PurchaseTemplateExportTests(unittest.TestCase):
    def test_share_export_filename_contains_requester_and_minute_timestamp(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            fixture = material(18)
            fixture.update(normalized_name="定位支架18", normalized_spec="MODEL-18", normalized_brand="米思米")
            session = make_api_session(Material(**fixture))
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }), patch("app.main.network_beijing_now", return_value=datetime(2026, 10, 20, 14, 35, 42)):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json={"items": [{
                            "code": "1.MEC.1.01.018",
                            "name": "定位支架",
                            "quantity": "1",
                            "requester": "示例管理员",
                            "project_code": "PRJ92",
                            "new_code_flag": "是",
                        }]},
                    )
            finally:
                app.dependency_overrides.clear()
                session.close()

            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn(
                "filename*=UTF-8''%E8%AF%B7%E8%B4%AD%E5%8D%95-%E7%A4%BA%E4%BE%8B%E7%AE%A1%E7%90%86%E5%91%98-20261020-1435.xlsx",
                response.headers["content-disposition"],
            )

    def test_export_writes_material_codes_and_attributes_into_template(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)

            output = build_purchase_request_workbook(template, [material(1)])
            workbook = load_workbook(output, data_only=False)
            sheet = workbook["请购单"]

            self.assertEqual(sheet["A2"].value, 1)
            self.assertEqual(sheet["C2"].value, "1.MEC.1.01.001")
            self.assertEqual(sheet["D2"].value, "安装支架1")
            self.assertEqual(sheet["E2"].value, "MODEL-1")
            self.assertEqual(sheet["F2"].value, "表面喷砂处理")
            self.assertEqual(sheet["G2"].value, "Mounting bracket")
            self.assertEqual(sheet["H2"].value, "Sandblasted surface")
            self.assertEqual(sheet["I2"].value, "米思米")
            self.assertEqual(sheet["J2"].value, "MISUMI")
            self.assertEqual(sheet["K2"].value, "个")
            self.assertIsNone(sheet["L2"].value)
            self.assertIsNone(sheet["P2"].value)
            self.assertIn("物料明细", workbook.sheetnames)
            detail_validation = next(
                validation
                for validation in sheet.data_validations.dataValidation
                if "D2:K3" in str(validation.sqref)
            )
            self.assertIn('AND($C2<>"",LEN(TRIM(D2))>0)', detail_validation.formula1)

    def test_export_uses_only_the_existing_purpose_column_for_project_name(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            row = material(1) | {
                "project_code": "PRJ92",
                "project_name": "DEMO-PRJ-B",
                "purpose": "设备装配",
            }

            output = build_purchase_request_workbook(template, [row])
            workbook = load_workbook(output, data_only=False)
            sheet = workbook["请购单"]

            self.assertEqual(sheet["N2"].value, "DEMO-PRJ-B")
            self.assertEqual(sheet.max_column, 17)
            self.assertEqual(sheet.auto_filter.ref, "A1:Q3")

    def test_export_enforces_project_selection_from_established_project_list(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            workbook = load_workbook(template)
            sheet = workbook["请购单"]
            project_sheet = workbook.create_sheet("项目清单")
            project_sheet["I1"] = "可选项目名称"
            project_sheet["I2"] = "DEMO-PRJ-B"
            project_sheet["I3"] = "已结项设备"
            weak_validation = DataValidation(
                type="list",
                formula1="项目清单!$H$2:$H$3",
                allow_blank=True,
            )
            weak_validation.add("N2:N3")
            sheet.add_data_validation(weak_validation)
            workbook.save(template)

            output = build_purchase_request_workbook(template, [])
            workbook = load_workbook(output, data_only=False)
            sheet = workbook["请购单"]
            project_validation = next(
                validation
                for validation in sheet.data_validations.dataValidation
                if validation.type == "list"
                and any(cell_range.min_col <= 14 <= cell_range.max_col for cell_range in validation.ranges.ranges)
            )

            self.assertEqual(project_validation.formula1, '=INDIRECT("\'项目清单\'!$I$2:$I$3")')
            self.assertFalse(project_validation.allow_blank)
            self.assertTrue(project_validation.showErrorMessage)
            self.assertEqual(project_validation.errorStyle, "stop")
            self.assertEqual(project_validation.errorTitle, "项目不在已立项清单中")
            self.assertIn("下拉清单", project_validation.error)
            self.assertTrue(project_validation.showInputMessage)

    def test_template_master_sheets_refresh_from_database_and_keep_blank_values_blank(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            workbook = load_workbook(template)
            workbook["请购单"]["D2"] = (
                '=IFERROR(INDEX(物料明细!$B$2:$I$4582,'
                'MATCH($C2,物料明细!$A$2:$A$4582,0),1),"")'
            )
            detail = workbook["物料明细"]
            detail.append(["旧编码", "旧物料", "", "41", "", "41", "41", "41", "", ""])
            category = workbook.create_sheet("物料分类")
            category["M2"] = "1.ELC.1.41"
            category["G2"] = "41"
            category["N2"] = "41"
            category_index = workbook.create_sheet("分类索引")
            category_index["L2"] = "41"
            category_index["N2"] = "41"
            category_index["O2"] = "41"
            category_index["P2"] = "41"
            project_sheet = workbook.create_sheet("项目清单")
            project_sheet.append(["项目代码", "项目名称", "立项时间", "结项时间", "状态", "审核人", "原表代码", "已立项项目代码", "已立项项目名称"])
            project_sheet.append(["OLD", "旧项目", "", "", "", "", "", "OLD", "旧项目"])
            workbook.save(template)

            output = build_purchase_request_workbook(
                template,
                [],
                material_master=[{
                    "code": "1.MEC.1.01.001",
                    "name": "安装支架",
                    "spec": "MODEL-1",
                    "product_desc": "",
                    "product_name": "Mounting bracket",
                    "product_desc_en": "",
                    "brand": "",
                    "brand_en": "",
                    "unit": "个",
                    "material_attr": "外购",
                }],
                project_master=[{
                    "project_code": "PRJ92",
                    "project_name": "DEMO-PRJ-B",
                    "start_date": "2024-01-02",
                    "completion_date": "",
                    "status": "进行中",
                    "auditor": "PMC",
                    "source_code": "003",
                    "is_selectable": True,
                }, {
                    "project_code": "PRJ99",
                    "project_name": "未开放项目",
                    "start_date": "",
                    "completion_date": "",
                    "status": "未开始",
                    "auditor": "",
                    "source_code": "099",
                    "is_selectable": False,
                }],
            )
            refreshed = load_workbook(output, data_only=False)

            detail = refreshed["物料明细"]
            self.assertEqual(detail["A2"].value, "1.MEC.1.01.001")
            self.assertEqual(detail["B2"].value, "安装支架")
            self.assertIsNone(detail["D2"].value)
            self.assertIsNone(detail["F2"].value)
            self.assertIsNone(detail["G2"].value)
            self.assertIsNone(detail["H2"].value)
            self.assertIsNone(detail["A3"].value)
            self.assertIn("'物料明细'!$B$2:$I$2", refreshed["请购单"]["D2"].value)
            self.assertIn("'物料明细'!$A$2:$A$2", refreshed["请购单"]["D2"].value)
            self.assertIn("'物料明细'!", refreshed["请购单"]["D2"].value)
            self.assertNotIn("4582", refreshed["请购单"]["D2"].value)
            self.assertEqual(refreshed["物料分类"]["M2"].value, "1.ELC.1.41")
            self.assertIsNone(refreshed["物料分类"]["G2"].value)
            self.assertIsNone(refreshed["物料分类"]["N2"].value)
            self.assertNotIn("分类索引", refreshed.sheetnames)

            project_sheet = refreshed["项目清单"]
            self.assertEqual(project_sheet["A2"].value, "PRJ92")
            self.assertEqual(project_sheet["A3"].value, "PRJ99")
            self.assertEqual(project_sheet["H2"].value, "是")
            self.assertEqual(project_sheet["H3"].value, "否")
            self.assertEqual(project_sheet["I2"].value, "DEMO-PRJ-B")
            self.assertTrue(project_sheet.column_dimensions["I"].hidden)
            validation = next(
                item for item in refreshed["请购单"].data_validations.dataValidation
                if item.type == "list" and "N2" in str(item.sqref)
            )
            self.assertEqual(validation.formula1, '=INDIRECT("\'项目清单\'!$I$2:$I$2")')

    def test_import_resolves_project_name_from_the_existing_purpose_column(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            output = build_purchase_request_workbook(template, [material(1) | {
                "project_code": "PRJ92",
                "project_name": "DEMO-PRJ-B",
            }])

            payload = read_purchase_requisition_workbook(output.getvalue(), "request.xlsx")

            self.assertEqual(payload.project_no, "")
            self.assertEqual(payload.project_name, "DEMO-PRJ-B")
            self.assertEqual(payload.purpose, "DEMO-PRJ-B")

    def test_import_recognizes_export_template_code_header(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            workbook = load_workbook(template)
            workbook["请购单"]["C1"] = "代码"
            workbook.save(template)
            output = build_purchase_request_workbook(template, [material(1)])

            payload = read_purchase_requisition_workbook(output.getvalue(), "request.xlsx")

            self.assertEqual(payload.items[0].material_code, "1.MEC.1.01.001")

    def test_export_extends_template_rows_and_validation_for_large_batch(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)

            output = build_purchase_request_workbook(template, [material(index) for index in range(1, 5)])
            workbook = load_workbook(output, data_only=False)
            sheet = workbook["请购单"]

            self.assertEqual(sheet["C5"].value, "1.MEC.1.01.004")
            self.assertEqual(sheet["C5"].fill.fgColor.rgb, sheet["C3"].fill.fgColor.rgb)
            self.assertEqual(sheet.auto_filter.ref, "A1:Q5")
            self.assertTrue(any("P2:Q5" in str(validation.sqref) for validation in sheet.data_validations.dataValidation))

    def test_share_readonly_exports_unsaved_suggestion_rows(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            payload = {
                "items": [{
                    "code": "1.MEC.1.01.018",
                    "category_prefix": "1.MEC.1.01",
                    "name": "定位支架",
                    "spec": "BRACKET-18",
                    "product_desc": "铝合金定位支架",
                    "product_name": "Positioning bracket",
                    "product_desc_en": "Aluminum positioning bracket",
                    "brand": "无",
                    "brand_en": "N/A",
                    "unit": "个",
                    "quantity": "4",
                    "required_date": "2026-07-31",
                    "project_code": "PRJ92",
                    "project_name": "DEMO-PRJ-B",
                    "purpose": "设备装配",
                    "remark": "优先采购",
                    "new_code_flag": "是",
                    "proxy_purchase_flag": "否",
                }],
            }

            session = make_api_session()
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json=payload,
                    )
            finally:
                app.dependency_overrides.clear()
                session.close()

            self.assertEqual(response.status_code, 200)
            workbook = load_workbook(BytesIO(response.content), data_only=False)
            sheet = workbook["请购单"]
            self.assertEqual(sheet["C2"].value, "1.MEC.1.01.018")
            self.assertEqual(sheet["D2"].value, "定位支架")
            self.assertEqual(sheet["E2"].value, "BRACKET-18")
            self.assertEqual(sheet["G2"].value, "Positioning bracket")
            self.assertEqual(sheet["L2"].value, "4")
            self.assertEqual(sheet["M2"].value, "2026-07-31")
            self.assertEqual(sheet["N2"].value, "DEMO-PRJ-B")
            self.assertEqual(sheet["O2"].value, "优先采购")
            self.assertEqual(sheet["P2"].value, "是")
            self.assertEqual(sheet["Q2"].value, "否")
            self.assertEqual(sheet.max_column, 17)

    def test_share_export_accepts_closed_project_and_adds_stock_preparation_remark(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            session = make_api_session(closed_project())
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json={"items": [{
                            "code": "1.MEC.1.01.018",
                            "name": "定位支架",
                            "quantity": "1",
                            "project_code": "PRJ91",
                            "remark": "无",
                            "new_code_flag": "是",
                        }]},
                    )
            finally:
                app.dependency_overrides.clear()
                session.close()

            self.assertEqual(response.status_code, 200)
            workbook = load_workbook(BytesIO(response.content), data_only=False)
            sheet = workbook["请购单"]
            self.assertEqual(sheet["N2"].value, "已结项设备")
            self.assertEqual(sheet["O2"].value, "生产备料")
            self.assertEqual(sheet.max_column, 17)

    def test_share_export_uses_page_snapshot_for_existing_and_new_materials(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
        session = session_factory()
        session.add(Material(
            code="1.MEC.5.6.01.003",
            name="数据库接头",
            full_name="原材料_机械类_数据库接头",
            spec="DB-SPEC-003",
            brand="数据库品牌",
            product_desc="数据库产品描述",
            product_name="Database fitting",
            brand_en="Database Brand",
            product_desc_en="Database product description",
            material_attr="外购",
            unit="个",
            category_prefix="1.MEC.5.6.01",
            category_full_name="原材料_机械类_接头",
            serial_number=3,
            serial_width=3,
            normalized_name="数据库接头",
            normalized_spec="db-spec-003",
            normalized_brand="数据库品牌",
        ))
        session.add(active_project())
        session.commit()

        def override_session():
            yield session

        app.dependency_overrides[get_session] = override_session
        try:
            with TemporaryDirectory() as temp_dir:
                template = Path(temp_dir) / "template.xlsx"
                make_template(template)
                payload = {
                    "items": [{
                        "code": "1.MEC.5.6.01.003",
                        "requester": "张三",
                        "category_prefix": "1.MEC.5.6.01",
                        "name": "页面名称",
                        "spec": "PAGE-SPEC",
                        "product_desc": "页面描述",
                        "product_name": "Page fitting",
                        "product_desc_en": "",
                        "brand": "页面品牌",
                        "brand_en": "Page Brand",
                        "unit": "台",
                        "quantity": "2.5",
                        "required_date": "2026-08-01",
                        "project_code": "PRJ92",
                        "project_name": "DEMO-PRJ-B",
                        "purpose": "设备装配",
                        "remark": "导出前已修改备注",
                        "new_code_flag": "否",
                        "proxy_purchase_flag": "是",
                    }, {
                        "code": "1.MEC.5.6.01.019",
                        "name": "手填编码物料",
                        "spec": "HAND-TYPED-19",
                        "quantity": "3",
                        "project_code": "PRJ92",
                        "required_date": "2026-08-20",
                        "new_code_flag": "是",
                    }],
                }
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json=payload,
                    )

                self.assertEqual(response.status_code, 200)
                workbook = load_workbook(BytesIO(response.content), data_only=False)
                sheet = workbook["请购单"]
                self.assertEqual(sheet["B2"].value, "张三")
                self.assertEqual(sheet["C2"].value, "1.MEC.5.6.01.003")
                self.assertEqual(sheet["D2"].value, "页面名称")
                self.assertEqual(sheet["E2"].value, "PAGE-SPEC")
                self.assertEqual(sheet["F2"].value, "页面描述")
                self.assertEqual(sheet["G2"].value, "Page fitting")
                self.assertIsNone(sheet["H2"].value)
                self.assertEqual(sheet["I2"].value, "页面品牌")
                self.assertEqual(sheet["J2"].value, "Page Brand")
                self.assertEqual(sheet["K2"].value, "台")
                self.assertEqual(sheet["L2"].value, "2.5")
                self.assertEqual(sheet["M2"].value, "2026-08-01")
                self.assertEqual(sheet["N2"].value, "DEMO-PRJ-B")
                self.assertEqual(sheet["O2"].value, "导出前已修改备注")
                self.assertEqual(sheet["P2"].value, "否")
                self.assertEqual(sheet["Q2"].value, "是")
                self.assertEqual(sheet["C3"].value, "1.MEC.5.6.01.019")
                self.assertEqual(sheet["D3"].value, "手填编码物料")
                self.assertEqual(sheet["E3"].value, "HAND-TYPED-19")
                self.assertEqual(sheet["L3"].value, "3")
                self.assertEqual(sheet["P3"].value, "是")
                self.assertEqual(workbook["物料明细"]["B2"].value, "数据库接头")
        finally:
            app.dependency_overrides.clear()
            session.close()

    def test_share_existing_material_export_rejects_unknown_code(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            payload = {
                "items": [{
                    "code": "1.MEC.9.9.99.999",
                    "name": "不存在的已有物料",
                    "quantity": "1",
                    "project_code": "PRJ92",
                    "new_code_flag": "否",
                }],
            }
            session = make_api_session()
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json=payload,
                    )
            finally:
                app.dependency_overrides.clear()
                session.close()

            self.assertEqual(response.status_code, 404)
            self.assertIn("不存在", response.text)

    def test_share_export_allows_incomplete_row_after_explicit_confirmation(self):
        with TemporaryDirectory() as temp_dir:
            template = Path(temp_dir) / "template.xlsx"
            make_template(template)
            payload = {
                "allow_incomplete": True,
                "items": [{
                    "code": "",
                    "category_prefix": "1.MEC.1",
                    "name": "待补充物料",
                    "spec": "",
                    "quantity": "1",
                    "project_code": "",
                    "project_name": "",
                    "new_code_flag": "是",
                }],
            }
            session = make_api_session()
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, {
                    "MATERIAL_SHARE_READONLY": "1",
                    "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                }):
                    response = TestClient(app).post(
                        "/api/suggest/materials/export-purchase-template",
                        json=payload,
                    )
            finally:
                app.dependency_overrides.clear()
                session.close()

            self.assertEqual(response.status_code, 200)
            workbook = load_workbook(BytesIO(response.content), data_only=False)
            sheet = workbook["请购单"]
            self.assertIsNone(sheet["C2"].value)
            self.assertEqual(sheet["D2"].value, "待补充物料")
            self.assertEqual(sheet["L2"].value, "1")
            self.assertIsNone(sheet["N2"].value)
            self.assertEqual(sheet["P2"].value, "是")


if __name__ == "__main__":
    unittest.main()
