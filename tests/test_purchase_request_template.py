import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app, read_material_suggest_xlsx_items
from app.models import Material, Project


PURCHASE_HEADERS = [
    "序号",
    "请购人",
    "物料代码",
    "名称",
    "型号规格",
    "全名(中文)",
    "名称(英文)",
    "全名(英文)",
    "商品品牌",
    "商品品牌(英文)",
    "单位",
    "数量",
    "需求到货时间",
    "用途/申请原因(如用于何设备/项目）Project name",
    "备注",
    "是否需要新增物料代码/物料分类（默认或空白为否）",
    "是否代购物料（默认或空白为否）",
]
def purchase_workbook_bytes(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "请购单"
    sheet.append(PURCHASE_HEADERS)
    for row in rows:
        sheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def make_template(path: Path, marker: str) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "请购单"
    sheet.append(PURCHASE_HEADERS)
    sheet["A2"] = marker
    workbook.create_sheet("物料明细")
    workbook.create_sheet("项目清单")
    workbook.save(path)


def make_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = factory()
    session.add(Material(
        code="1.MEC.1.01.001",
        name="数据库支架",
        full_name="数据库支架",
        spec="MODEL-1",
        brand="",
        product_desc="",
        product_name="Database bracket",
        brand_en="",
        product_desc_en="",
        material_attr="外购",
        unit="个",
        category_prefix="1.MEC.1.01",
        category_full_name="机械类",
        serial_number=1,
        serial_width=3,
        normalized_name="数据库支架",
        normalized_spec="model-1",
        normalized_brand="",
    ))
    session.add(Project(
        project_code="PRJ92",
        project_name="DEMO-PRJ-B",
        full_name="DEMO-PRJ-B",
        start_date="2024-01-02",
    ))
    session.commit()
    return session


class PurchaseRequestTemplateTests(unittest.TestCase):
    def test_share_readonly_downloads_latest_purchase_request_template(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            folder = Path(temporary_directory)
            older = folder / "物料采购申请模板_旧.xlsx"
            latest = folder / "物料采购申请模板.xlsx"
            make_template(older, "older-template")
            make_template(latest, "latest-template")
            os.utime(older, (100, 100))
            os.utime(latest, (200, 200))
            environment = {
                "MATERIAL_SHARE_READONLY": "1",
                "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(folder),
                "MATERIAL_PURCHASE_REQUEST_TEMPLATE_CACHE_DIR": str(folder / "cache"),
            }
            session = make_session()
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, environment):
                    client = TestClient(app)
                    info = client.get("/api/suggest/materials/purchase-request-template-info")
                    response = client.get("/api/suggest/materials/purchase-request-template")
                    cached_response = client.get("/api/suggest/materials/purchase-request-template")
                    cache_files = list((folder / "cache").glob("*.xlsx"))
            finally:
                app.dependency_overrides.clear()
                session.close()

        self.assertEqual(info.status_code, 200)
        self.assertTrue(info.json()["available"])
        self.assertEqual(info.json()["filename"], latest.name)
        self.assertTrue(info.json()["version"])
        self.assertEqual(info.json()["material_count"], 1)
        self.assertEqual(info.json()["project_count"], 1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(cached_response.status_code, 200)
        self.assertEqual(cached_response.content, response.content)
        self.assertEqual(len(cache_files), 1)
        self.assertIn("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", response.headers["content-type"])
        workbook = load_workbook(BytesIO(response.content), data_only=False)
        self.assertEqual(workbook["物料明细"]["A2"].value, "1.MEC.1.01.001")
        self.assertEqual(workbook["物料明细"]["B2"].value, "数据库支架")
        self.assertIsNone(workbook["物料明细"]["D2"].value)
        self.assertEqual(workbook["项目清单"]["I2"].value, "DEMO-PRJ-B")

    def test_live_template_cache_refreshes_when_existing_master_values_change(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            folder = Path(temporary_directory)
            template = folder / "物料采购申请模板.xlsx"
            make_template(template, "template")
            environment = {
                "MATERIAL_SHARE_READONLY": "1",
                "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH": str(template),
                "MATERIAL_PURCHASE_REQUEST_TEMPLATE_CACHE_DIR": str(folder / "cache"),
            }
            session = make_session()
            app.dependency_overrides[get_session] = lambda: (yield session)
            try:
                with patch.dict(os.environ, environment):
                    client = TestClient(app)
                    first_info = client.get("/api/suggest/materials/purchase-request-template-info")
                    first = client.get("/api/suggest/materials/purchase-request-template")

                    material_row = session.query(Material).filter_by(code="1.MEC.1.01.001").one()
                    project_row = session.query(Project).filter_by(project_code="PRJ92").one()
                    material_row.name = "数据库支架（已更新）"
                    project_row.project_name = "DEMO-PRJ-B（已更新）"
                    session.commit()

                    second_info = client.get("/api/suggest/materials/purchase-request-template-info")
                    second = client.get("/api/suggest/materials/purchase-request-template")
            finally:
                app.dependency_overrides.clear()
                session.close()

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(first_info.json()["version"], second_info.json()["version"])
        self.assertNotEqual(first.content, second.content)
        workbook = load_workbook(BytesIO(second.content), data_only=False)
        self.assertEqual(workbook["物料明细"]["B2"].value, "数据库支架（已更新）")
        self.assertEqual(workbook["项目清单"]["B2"].value, "DEMO-PRJ-B（已更新）")
        self.assertEqual(workbook["项目清单"]["I2"].value, "DEMO-PRJ-B（已更新）")

    def test_purchase_request_marked_row_maps_to_material_suggestion_fields(self):
        content = purchase_workbook_bytes([[
            1, "张三", "", "隔板接头", "EX2E06-00AJ", "面板安装接头", "Bulkhead fitting",
            "Panel mounted bulkhead fitting", "SMC", "SMC", "个", 2, "2026-07-20", "项目A", "", "是", "",
        ]])

        sheet_name, items = read_material_suggest_xlsx_items(content)

        self.assertEqual(sheet_name, "请购单")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.category_prefix, "")
        self.assertEqual(item.name, "隔板接头")
        self.assertEqual(item.spec, "EX2E06-00AJ")
        self.assertEqual(item.product_desc, "面板安装接头")
        self.assertEqual(item.product_name, "Bulkhead fitting")
        self.assertEqual(item.product_desc_en, "Panel mounted bulkhead fitting")
        self.assertEqual(item.brand, "SMC")
        self.assertEqual(item.brand_en, "SMC")
        self.assertEqual(item.unit, "个")

    def test_purchase_request_unmarked_row_is_not_imported_for_code_suggestion(self):
        content = purchase_workbook_bytes([[
            1, "张三", "1.MEC.5.6.01.001", "隔板接头", "EX2E02-00A", "", "", "", "SMC",
            "SMC", "个", 2, "2026-07-20", "项目A", "", "", "",
        ]])

        _, items = read_material_suggest_xlsx_items(content)

        self.assertEqual(items, [])

    def test_purchase_request_pending_code_keeps_category_prefix(self):
        content = purchase_workbook_bytes([[
            1, "张三", "1.MEC.5.6.01（待编码）", "隔板接头", "EX2E06-00AJ", "面板安装接头",
            "Bulkhead fitting", "Panel mounted bulkhead fitting", "SMC", "SMC", "个", 2,
            "2026-07-20", "项目A", "", "是", "",
        ]])

        _, items = read_material_suggest_xlsx_items(content)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].category_prefix, "1.MEC.5.6.01")


if __name__ == "__main__":
    unittest.main()
