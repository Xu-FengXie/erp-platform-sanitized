from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app, inferred_source_transfer_ids
from app.models import BomHeader, BomItem, Material, PurchaseRequisition


class MrpApiTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, autoflush=False, future=True)()
        self.session.add(BomHeader(structure_code="FG", kingdee_bom_code="BOM000004", parent_name="测试成品"))
        self.session.add(BomItem(bom_code="FG", parent_code="FG", child_code="MAT", quantity="2", unit="个", status="使用中"))
        self.session.add(Material(
            code="MAT", name="测试物料", spec="S1", unit="个", material_status="使用中",
            stock_qty="1", allocated_qty="0", requested_qty="0", in_transit_qty="0", pending_inbound_qty="0",
            moq_qty="0", safety_stock_qty="0", category_prefix="1.MEC", category_full_name="原材料",
            serial_number=1, serial_width=3, normalized_name="测试物料", normalized_spec="s1", normalized_brand="",
        ))
        self.session.commit()

        def override_session():
            yield self.session

        app.dependency_overrides[get_session] = override_session
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()

    def test_create_approve_and_convert_flow(self):
        created = self.client.post("/api/mrp/runs", json={"bom_code": "BOM000004", "demand_quantity": "3", "requester": "PMC"})
        self.assertEqual(created.status_code, 200, created.text)
        run = created.json()
        self.assertEqual(run["items"][0]["gross_requirement_qty"], "6")
        self.assertEqual(run["items"][0]["planned_purchase_qty"], "5")

        approved = self.client.post(f"/api/mrp/runs/{run['id']}/approve", json={"operator": "PMC"})
        self.assertEqual(approved.status_code, 200, approved.text)
        converted = self.client.post(f"/api/mrp/runs/{run['id']}/purchase-requisition", json={"operator": "PMC"})
        self.assertEqual(converted.status_code, 200, converted.text)
        self.assertRegex(converted.json()["request_no"], r"^PR-\d{8}-\d{4}$")
        self.assertEqual(self.session.query(PurchaseRequisition).one().source_method, "MRP运算")

    def test_mrp_page_and_platform_module_exist(self):
        page = self.client.get("/mrp")
        self.assertEqual(page.status_code, 200)
        self.assertIn("MRP物料需求运算", page.content.decode("utf-8"))
        modules = self.client.get("/api/platform/modules").json()
        self.assertTrue(any(row["id"] == "mrp" and row["path"] == "/mrp" for row in modules))

    def test_platform_modules_accepts_transfer_without_module_binding(self):
        transfers = [{"id": "unbound-transfer", "modules": None}]
        with patch("app.main.load_codex_transfer_registry", return_value=transfers):
            response = self.client.get("/api/platform/modules")

        self.assertEqual(response.status_code, 200, response.text)
        transfer_module = next(row for row in response.json() if row["id"] == "codex-transfer")
        self.assertEqual(transfer_module["metrics"][1]["value"], 0)

    def test_source_inference_accepts_transfer_without_module_binding(self):
        inferred = inferred_source_transfer_ids([{"id": "unbound-transfer", "modules": None}])

        self.assertEqual(inferred["bom_master"], "")
        self.assertEqual(inferred["production_orders"], "")


if __name__ == "__main__":
    unittest.main()
