import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.main import app, get_session, share_readonly_allowed
from app.models import BomHeader, BomItem, ProductionMaterialIssue, ProductionOrder


class ProductionShareTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        header = BomHeader(structure_code="ROOT", kingdee_bom_code="B1", approval_status="已批准", product_quantity="1")
        self.session.add(header)
        self.session.flush()
        self.session.add(BomItem(bom_header_id=header.id, bom_code="ROOT", parent_code="ROOT", child_code="A", unit="个", quantity="1", level="1"))
        for number, status in ((1, "下达"), (2, "下达"), (3, "结案")):
            self.session.add(ProductionOrder(id=number, work_order_no=f"WO{number}", material_code="ROOT", material_name="服务器柜", spec="DEMO-CAB-71",
                project_name=f"工单项目{number}", bom_code="B1", planned_quantity="1", document_status=status))
            self.session.add(ProductionMaterialIssue(work_order_no=f"WO{number}", issue_no=f"PB{number}", material_code="A",
                unit="个", required_quantity="2", issued_quantity="1", unissued_quantity="1", source_row=2))
        self.session.commit()
        app.dependency_overrides[get_session] = lambda: self.session
        self.env = patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1"})
        self.env.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.env.stop()
        app.dependency_overrides.pop(get_session, None)
        self.session.close()
        self.engine.dispose()

    def test_share_entry_and_page_reuse_shared_views_without_loading_admin_scripts(self):
        home = self.client.get("/material-share")
        self.assertEqual(home.status_code, 200)
        self.assertIn('href="/production-share"', home.text)
        page = self.client.get("/production-share")
        self.assertEqual(page.status_code, 200)
        self.assertIn('data-production-public="true"', page.text)
        self.assertNotIn('<script src="/static/data_sources.js', page.text)
        self.assertNotIn('<script src="/static/production_transfers.js', page.text)
        self.assertIn('id="productionCrossDialog"', page.text)
        self.assertIn('id="productionIssueDialog"', page.text)
        self.assertIn('no-store', page.headers['cache-control'])

    def test_public_list_issues_shortages_and_single_comparison(self):
        for path, field, value in (
            ("?page=1", "total", 3),
            ("/1/material-issues", "total", 1),
            ("/material-shortages", "total", 1),
            ("/1/bom-comparison", "total", 1),
        ):
            with self.subTest(path=path):
                response = self.client.get("/api/public/production-orders" + path)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()[field], value)
        details = self.client.get("/api/public/production-orders/1/material-issues").json()
        self.assertEqual(details["rows"][0]["unissued_quantity"], "1")

    def test_issue_supply_is_only_shown_for_shortages_in_both_views_and_filters(self):
        self.session.add_all([
            ProductionMaterialIssue(work_order_no="WO1", issue_no="PB1", material_code=code,
                unit="个", required_quantity="2", issued_quantity=issued,
                unissued_quantity=unissued, source_row=index)
            for index, code, issued, unissued in ((3, "B", "2", "0"), (4, "C", "3", "-1"))
        ])
        self.session.commit()
        condition = {"requested_qty": "5", "in_transit_qty": "6", "pending_inbound_qty": "7",
                     "stock_qty": "8", "location_text": "仓位1", "warehouse_stock_text": "生产仓8"}
        with patch("app.main.material_condition_index", return_value={code: condition for code in "ABC"}):
            for prefix in ("/api/production-orders", "/api/public/production-orders"):
                os.environ["MATERIAL_SHARE_READONLY"] = "1" if "/public/" in prefix else "0"
                path = prefix + "/1/material-issues"
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.text)
                rows = response.json()["rows"]
                by_code = {row["material_code"]: row for row in rows}
                self.assertEqual(by_code["A"]["material_condition"], condition)
                for code in ("B", "C"):
                    self.assertEqual(by_code[code]["status"], "已领齐")
                    self.assertTrue(all(value == "" for value in by_code[code]["material_condition"].values()))
                options = self.client.get(path + "/filter-options", params={"column": "stock_qty"}).json()
                self.assertEqual(set(options["values"]), {"", "8"})
                filtered = self.client.get(path, params={"column_filters": json.dumps({"stock_qty": ["8"]})}).json()
                self.assertEqual([row["material_code"] for row in filtered["rows"]], ["A"])
                shortages = self.client.get(path, params={"only_shortage": True}).json()
                self.assertEqual([row["material_code"] for row in shortages["rows"]], ["A"])
            summary = self.client.get("/api/public/production-orders/material-shortages").json()
            self.assertEqual(summary["rows"][0]["material_condition"], condition)

    def test_public_cross_comparison_uses_same_rules_and_excludes_closed_orders(self):
        path = "/api/public/production-orders/bom-cross-comparison"
        response = self.client.get(path, params={"order_ids": "1,2"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["rows"][0]["suggested_quantity"], "2")
        candidates = self.client.get(path + "/candidates", params={"order_id": 1}).json()
        self.assertEqual([row["id"] for row in candidates["orders"]], [1, 2])
        self.assertEqual(self.client.get(path, params={"order_ids": "1,3"}).status_code, 400)
        exported = self.client.get(path + "/export", params={"order_ids": "1,2", "changes_only": "true"})
        self.assertEqual(exported.status_code, 200)
        self.assertTrue(exported.content.startswith(b"PK"))

    def test_order_list_requires_a_single_issue_number_and_filters_before_pagination(self):
        normal = self.client.get("/api/public/production-orders", params={"query": "PB1", "page": 1}).json()
        self.assertEqual(normal["rows"][0]["issue_no"], "PB1")
        self.assertFalse(normal["rows"][0]["issue_summary"]["issue_no_conflict"])
        self.session.add(ProductionMaterialIssue(work_order_no="WO1", issue_no="PB-EXTRA", material_code="B",
            unit="个", required_quantity="1", source_row=3))
        self.session.commit()
        path = "/api/public/production-orders"
        body = self.client.get(path, params={"query": "PB-EXTRA", "page": 1, "page_size": 1}).json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["rows"][0]["work_order_no"], "WO1")
        self.assertEqual(body["rows"][0]["issue_summary"]["issue_nos"], ["PB-EXTRA", "PB1"])
        self.assertEqual(body["rows"][0]["issue_no"], "")
        self.assertTrue(body["rows"][0]["issue_summary"]["issue_no_conflict"])
        options = self.client.get(path, params={"option_column": "issue_no", "page_size": 1}).json()
        self.assertIn("PB3", options["values"])
        filtered = self.client.get(path, params={"page": 1, "column_filters": json.dumps({"issue_no": ["PB3"]})}).json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["rows"][0]["work_order_no"], "WO3")

    def test_filters_are_available_on_public_endpoints(self):
        response = self.client.get("/api/public/production-orders/1/material-issues", params={"option_column": "material_code"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["values"], ["A"])
        empty = self.client.get("/api/public/production-orders/1/bom-comparison", params={"column_filters": json.dumps({"material_code": []})})
        self.assertEqual(empty.json()["total"], 0)

    def test_comparison_header_includes_full_unfiltered_product_and_issue_context(self):
        self.session.add(ProductionMaterialIssue(work_order_no="WO1", issue_no="PB-EXTRA", material_code="B", unit="个",
            project_name="另一个项目", required_quantity="1", source_row=3))
        self.session.commit()
        response = self.client.get("/api/public/production-orders/1/bom-comparison", params={"query": "不存在"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["order"]["material_name"], "服务器柜")
        self.assertEqual(body["order"]["spec"], "DEMO-CAB-71")
        self.assertEqual(body["header"]["issue_no"], ["PB-EXTRA", "PB1"])
        self.assertEqual(set(body["header"]["project_name"]), {"另一个项目", "工单项目1"})
        cross = self.client.get("/api/public/production-orders/bom-cross-comparison", params={"order_ids": "1,2", "query": "不存在"}).json()
        self.assertEqual(cross["product"]["material_code"], "ROOT")
        self.assertEqual(cross["header"]["work_order_no"], ["WO1", "WO2"])
        self.assertIn("PB-EXTRA", cross["header"]["issue_no"])

    def test_detail_headers_include_source_bom_numbers_before_pagination_and_filtering(self):
        endpoints = ("/1/material-issues", "/1/bom-comparison", "/bom-cross-comparison?order_ids=1,2",
                     "/material-shortages")
        for public in (False, True):
            prefix = "/api/public/production-orders" if public else "/api/production-orders"
            with patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1" if public else "0"}):
                for endpoint in endpoints:
                    with self.subTest(public=public, endpoint=endpoint):
                        separator = "&" if "?" in endpoint else "?"
                        response = self.client.get(prefix + endpoint + separator + "page_size=1")
                        self.assertEqual(response.status_code, 200, response.text)
                        self.assertEqual(response.json()["header"]["bom_code"], ["B1"])
                empty = self.client.get(prefix + "/1/bom-comparison", params={"query": "不存在"})
                self.assertEqual(empty.json()["header"]["bom_code"], ["B1"])
                self.session.get(ProductionOrder, 3).bom_code = " B2 "
                self.session.commit()
                summary = self.client.get(prefix + "/material-shortages", params={"page_size": 1})
                self.assertEqual(summary.json()["header"]["bom_code"], ["B1", "B2"])
                self.session.get(ProductionOrder, 3).bom_code = "B1"
                self.session.commit()

    def test_public_cross_groups_resolve_products_and_do_not_include_closed_orders(self):
        other = BomHeader(structure_code="OTHER", kingdee_bom_code="B2", approval_status="已批准", product_quantity="1")
        self.session.add(other)
        self.session.add(ProductionOrder(id=4, work_order_no="WO4", material_code="OTHER", material_name="另一个产品", bom_code="B2",
                                        planned_quantity="1", document_status="下达"))
        self.session.commit()
        response = self.client.get("/api/public/production-orders/bom-cross-comparison/groups")
        self.assertEqual(response.status_code, 200, response.text)
        groups = response.json()["groups"]
        self.assertEqual(len(groups), 2)
        group = next(item for item in groups if item["product"]["material_code"] == "ROOT")
        self.assertEqual(group["order_ids"], [1, 2])
        self.assertEqual(group["product"]["material_name"], "服务器柜")

    def test_admin_and_all_public_mutations_remain_blocked(self):
        for method, path in (
            ("GET", "/production-orders"),
            ("GET", "/api/production-orders"),
            ("POST", "/api/production-orders/refresh-material-issues"),
            ("PUT", "/api/production-orders/1"),
            ("POST", "/api/public/production-orders/export"),
            ("POST", "/api/public/production-orders/refresh-material-issues"),
            ("PUT", "/api/public/production-orders/1"),
            ("DELETE", "/api/public/production-orders/1"),
            ("GET", "/api/public/production-orders/refresh-material-issues"),
        ):
            with self.subTest(method=method, path=path):
                self.assertFalse(share_readonly_allowed(method, path))
                self.assertEqual(self.client.request(method, path).status_code, 403)
        self.assertEqual(self.session.get(ProductionOrder, 1).document_status, "下达")

    def test_inconsistency_summary_only_contains_between_order_differences_and_filters_all_rows(self):
        endpoint = "/api/public/production-orders/bom-cross-comparison/inconsistencies"
        self.assertEqual(self.client.get(endpoint).json()["total"], 0)
        self.session.add(ProductionMaterialIssue(work_order_no="WO1", issue_no="PB1", material_code="EXTRA",
            unit="个", required_quantity="3", source_row=4))
        self.session.add(ProductionMaterialIssue(work_order_no="WO2", issue_no="PB2", material_code="UNITS",
            unit="包", required_quantity="1", source_row=5))
        self.session.add(ProductionMaterialIssue(work_order_no="WO1", issue_no="PB1", material_code="UNITS",
            unit="个", required_quantity="1", source_row=5))
        self.session.commit()
        response = self.client.get(endpoint, params={"page_size": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total"], 2)
        self.assertEqual(response.json()["inconsistent_groups"], 1)
        self.assertNotIn("WO3", response.text)
        options = self.client.get(endpoint, params={"option_column": "material_code", "page_size": 1}).json()
        self.assertEqual(set(options["values"]), {"EXTRA", "UNITS"})
        filtered = self.client.get(endpoint, params={"column_filters": json.dumps({"material_code": ["UNITS"]})}).json()
        self.assertEqual(filtered["total"], 1)
        self.assertIn("WO1：1 个", filtered["rows"][0]["order_quantities"])
        self.assertIn("WO2：1 包", filtered["rows"][0]["order_quantities"])
        self.assertEqual(filtered["rows"][0]["product_name"], "服务器柜")
        self.assertEqual(self.client.post(endpoint).status_code, 403)

    def test_inconsistency_summary_reports_missing_sources_instead_of_assuming_zero(self):
        self.session.query(ProductionMaterialIssue).filter_by(work_order_no="WO1").delete()
        self.session.commit()
        body = self.client.get("/api/public/production-orders/bom-cross-comparison/inconsistencies").json()
        self.assertEqual(body["total"], 0)
        self.assertTrue(body["warnings"])
        self.assertIn("WO1", body["warnings"][0])


if __name__ == "__main__":
    unittest.main()
