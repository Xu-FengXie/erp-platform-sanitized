import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.main import app, get_session, production_comparison_expected_rows, resolve_bom_rows
from app.models import BomHeader, BomItem, ProductionMaterialIssue, ProductionOrder


class ProductionBomSummaryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        header = BomHeader(structure_code="ROOT", kingdee_bom_code="B1", approval_status="已批准", product_quantity="2")
        self.session.add(header)
        self.session.flush()
        for code in ("A", "DELETED"):
            self.session.add(BomItem(bom_header_id=header.id, bom_code="ROOT", parent_code="ROOT",
                child_code=code, unit="个", quantity="2", level="1"))
        for number, status in ((1, "下达"), (2, "结案")):
            self.session.add(ProductionOrder(id=number, work_order_no=f"WO{number}", material_code="ROOT",
                material_name="服务器柜", spec="DEMO-CAB-71", project_name=f"项目{number}", bom_code="B1",
                planned_quantity="2", document_status=status))
            for index, (code, unit, quantity) in enumerate((("A", "包", "3"), ("EXTRA", "个", "1"), ("ZERO", "个", "0")), 2):
                self.session.add(ProductionMaterialIssue(work_order_no=f"WO{number}", issue_no=f"PB{number}",
                    material_code=code, unit=unit, required_quantity=quantity, source_row=index))
        self.session.commit()
        app.dependency_overrides[get_session] = lambda: self.session
        self.env = patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1"})
        self.env.start()
        self.client = TestClient(app)
        self.path = "/api/public/production-orders/bom-comparison-summary"

    def tearDown(self):
        self.client.close()
        self.env.stop()
        app.dependency_overrides.pop(get_session, None)
        self.session.close()
        self.engine.dispose()

    def read(self, **params):
        response = self.client.get(self.path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_all_orders_including_closed_match_single_comparison_and_sort_by_change(self):
        with patch("app.main.production_comparison_expected_rows", wraps=production_comparison_expected_rows) as loader:
            body = self.read()
            self.assertEqual(loader.call_count, 1, "same BOM is expanded once per request")
        self.assertEqual(body["checked_orders"], 2)
        self.assertEqual(body["different_orders"], 2)
        self.assertEqual(body["total"], 6)
        self.assertEqual([row["change_type"] for row in body["rows"]], ["删除"] * 2 + ["修改"] * 2 + ["新增"] * 2)
        self.assertEqual({row["work_order_no"] for row in body["rows"]}, {"WO1", "WO2"})
        for order_id in (1, 2):
            single = self.client.get(f"/api/public/production-orders/{order_id}/bom-comparison").json()
            actual = {row["material_code"]: row for row in body["rows"] if row["order_id"] == order_id}
            self.assertEqual(set(actual), {row["material_code"] for row in single["rows"]})
            for row in single["rows"]:
                for key in ("status", "change_type", "expected_quantity", "required_quantity", "difference_quantity", "bom_units", "issue_units"):
                    self.assertEqual(actual[row["material_code"]][key], row[key])
        unit_row = next(row for row in body["rows"] if row["material_code"] == "A")
        self.assertEqual((unit_row["bom_units"], unit_row["issue_units"]), ("个", "包"))
        self.assertNotIn("ZERO", {row["material_code"] for row in body["rows"]})

    def test_full_scope_options_filters_search_reset_and_empty_results(self):
        self.assertEqual(len(self.read(page_size=1)["rows"]), 1)
        options = self.read(option_column="work_order_no", page_size=1)
        self.assertEqual(set(options["values"]), {"WO1", "WO2"})
        filtered = self.read(column_filters=json.dumps({"work_order_no": ["WO2"], "change_type": ["修改"]}), page_size=1)
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["rows"][0]["material_code"], "A")
        self.assertEqual(self.read(query="项目2")["total"], 3)
        self.assertEqual(self.read(column_filters=json.dumps({"material_code": []}))["total"], 0)
        self.assertEqual(self.read(query="not found")["total"], 0)
        self.assertEqual(self.read()["total"], 6)

    def test_missing_sources_warn_instead_of_generating_false_deletions(self):
        self.session.query(ProductionMaterialIssue).filter_by(work_order_no="WO1").delete()
        self.session.add(ProductionOrder(id=3, work_order_no="WO3", material_code="UNKNOWN", bom_code="MISSING", planned_quantity="1"))
        self.session.commit()
        body = self.read()
        self.assertEqual(body["total_orders"], 3)
        self.assertEqual(body["checked_orders"], 1)
        self.assertEqual(body["different_orders"], 1)
        self.assertEqual(body["total"], 3)
        self.assertTrue(any("WO1" in warning for warning in body["warnings"]))
        self.assertTrue(any("WO3" in warning for warning in body["warnings"]))

    def test_modes_validation_main_public_parity_and_share_readonly(self):
        self.assertEqual(self.read(mode="terminal")["total"], 6)
        self.assertEqual(self.client.get(self.path, params={"mode": "invalid"}).status_code, 400)
        public = self.read()
        with patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "0"}):
            main = self.client.get("/api/production-orders/bom-comparison-summary")
            self.assertEqual(main.status_code, 200, main.text)
            self.assertEqual(main.json(), public)
        self.assertEqual(self.client.post(self.path).status_code, 403)

    def test_shared_source_snapshot_keeps_root_and_module_base_quantities_independent(self):
        header = BomHeader(structure_code="TOP", kingdee_bom_code="B2", approval_status="已批准", product_quantity="1")
        self.session.add(header)
        self.session.flush()
        self.session.add(BomItem(bom_header_id=header.id, bom_code="TOP", parent_code="TOP",
            child_code="ROOT", unit="个", quantity="1", level="1"))
        self.session.add(ProductionOrder(id=3, work_order_no="WO3", material_code="TOP", bom_code="B2", planned_quantity="3"))
        self.session.add(ProductionMaterialIssue(work_order_no="WO3", issue_no="PB3", material_code="A",
            unit="个", required_quantity="5", source_row=2))
        self.session.commit()
        with patch("app.main.resolve_bom_rows", wraps=resolve_bom_rows) as loader:
            body = self.read(mode="terminal")
            self.assertEqual(loader.call_count, 1)
        for order_id in (1, 2, 3):
            single = self.client.get(f"/api/public/production-orders/{order_id}/bom-comparison", params={"mode": "terminal"}).json()
            actual = {row["material_code"]: row for row in body["rows"] if row["order_id"] == order_id}
            self.assertEqual(set(actual), {row["material_code"] for row in single["rows"]})
            for row in single["rows"]:
                self.assertEqual(actual[row["material_code"]]["expected_quantity"], row["expected_quantity"])


if __name__ == "__main__":
    unittest.main()
