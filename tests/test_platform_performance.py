import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.classification_review import classification_review_fingerprint
from app.database import Base
from app.main import app, get_session
from app.models import DemandItem, DemandRequest, MaterialClassificationReview, NewMaterialSummary, PurchaseRequisition


class PlatformPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        app.dependency_overrides[get_session] = lambda: self.session
        self.env = patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "0"})
        self.env.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.env.stop()
        app.dependency_overrides.pop(get_session, None)
        self.session.close()
        self.engine.dispose()

    def test_home_statistics_do_not_load_full_classification_or_requisition_details(self):
        self.session.add_all([
            MaterialClassificationReview(fingerprint="first", status="待审核"),
            MaterialClassificationReview(fingerprint="second", status="待抽检"),
            MaterialClassificationReview(fingerprint="third", status="已确认"),
            PurchaseRequisition(request_no="PR1", status="已提交"),
            PurchaseRequisition(request_no="PR2", status="草稿"),
        ])
        self.session.commit()
        with patch("app.main.classification_review_summary", side_effect=AssertionError("full classification must not run")), \
             patch("app.main.purchase_requisition_summary", side_effect=AssertionError("full requisition must not run")), \
             patch("app.main.load_codex_transfer_registry", return_value=[]):
            response = self.client.get("/api/platform/modules")
            self.assertEqual(response.status_code, 200, response.text)
            modules = {row["id"]: row for row in response.json()}
            metrics = {row["label"]: row["value"] for row in modules["new-material-coding"]["metrics"]}
            self.assertEqual(metrics["待分类审核"], 2)
            metrics = {row["label"]: row["value"] for row in modules["material-requisition"]["metrics"]}
            self.assertEqual(metrics["已提交请购"], 1)
            self.session.add(MaterialClassificationReview(fingerprint="new", status="待审核"))
            self.session.commit()
            fresh = self.client.get("/api/platform/modules").json()
            module = next(row for row in fresh if row["id"] == "new-material-coding")
            self.assertEqual(next(row["value"] for row in module["metrics"] if row["label"] == "待分类审核"), 3)

    def test_compact_summary_preserves_actions_sources_and_classification_without_bulk_evidence(self):
        fingerprint = classification_review_fingerprint({"name": "安装板", "spec": "PP-001"})
        self.session.add(NewMaterialSummary(source_fingerprint="summary", material_name="安装板", spec="PP-001",
            suggested_code="1.MEC.1.001", approval_status="已批准", product_desc="描述", product_name="Plate",
            source_details=json.dumps([{"source_type": "template", "application_no": "申请1", "quantity": "2"}]),
            request_numbers="申请1"))
        self.session.add(MaterialClassificationReview(fingerprint=fingerprint, name="安装板", spec="PP-001",
            suggested_category_prefix="1.MEC.1", final_category_prefix="1.MEC.1", confidence_percent=95,
            decision_reason="型号匹配", candidates_data=json.dumps([{"details": "large" * 20000}]),
            hierarchy_data=json.dumps({"details": "large" * 20000}), search_data="{}", status="已确认"))
        self.session.commit()
        full_response = self.client.get("/api/new-material-summary")
        self.assertEqual(full_response.status_code, 200, full_response.text)
        full = full_response.json()[0]
        statements = []
        def collect(_connection, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", collect)
        try:
            compact_response = self.client.get("/api/new-material-summary?compact=true")
        finally:
            event.remove(self.engine, "before_cursor_execute", collect)
        self.assertEqual(compact_response.status_code, 200, compact_response.text)
        compact = compact_response.json()[0]
        self.assertLess(len(compact_response.content), len(full_response.content) / 10)
        self.assertEqual({key: value for key, value in compact.items() if key != "classification"},
                         {key: value for key, value in full.items() if key != "classification"})
        for key in ("id", "suggested_category_prefix", "final_category_prefix", "confidence_percent", "decision_reason", "status"):
            self.assertEqual(compact["classification"][key], full["classification"][key])
        self.assertNotIn("candidates", compact["classification"])
        review_queries = [statement for statement in statements if "FROM material_classification_reviews" in statement]
        self.assertEqual(len(review_queries), 1)
        self.assertNotIn("candidates_data", review_queries[0])
        self.assertNotIn("hierarchy_data", review_queries[0])
        self.assertNotIn("search_data", review_queries[0])

    def test_static_assets_revalidate_with_etag_and_pages_remain_uncached(self):
        for url in ("/static/styles.css?v=old-version", "/static/platform.js"):
            first = self.client.get(url)
            self.assertEqual(first.status_code, 200)
            self.assertNotIn("no-store", first.headers["cache-control"])
            self.assertIn("no-cache", first.headers["cache-control"])
            second = self.client.get(url, headers={"If-None-Match": first.headers["etag"]})
            self.assertEqual(second.status_code, 304)
            self.assertEqual(second.content, b"")
        for url in ("/", "/material", "/production-orders", "/production-share"):
            self.assertIn("no-store", self.client.get(url).headers["cache-control"])
        with patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1"}):
            self.assertIn("no-store", self.client.get("/material-share").headers["cache-control"])
            self.assertEqual(self.client.get("/api/new-material-summary?compact=true").status_code, 403)

    def test_summary_loads_only_required_demand_fields_and_preserves_source_context(self):
        demand = DemandRequest(flow_no="MR-PERF", idempotency_key="perf", applicant_name="申请人")
        self.session.add(demand)
        self.session.flush()
        item = DemandItem(demand_id=demand.id, trace_no="perf-item", requested_qty="12", risk_message="large" * 20000)
        self.session.add(item)
        self.session.flush()
        self.session.add(NewMaterialSummary(source_fingerprint="perf-summary", material_name="测试物料", spec="PERF-1",
            source_demand_ids=json.dumps([demand.id]), source_details=json.dumps([{
                "source_type": "demand", "source_id": demand.id, "item_id": item.id,
            }])))
        self.session.commit()
        self.session.expire_all()
        statements = []
        def collect(_connection, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", collect)
        try:
            response = self.client.get("/api/new-material-summary?compact=true")
        finally:
            event.remove(self.engine, "before_cursor_execute", collect)
        self.assertEqual(response.status_code, 200, response.text)
        source = response.json()[0]["sources"][0]
        self.assertEqual((source["application_no"], source["applicant"], source["quantity"]), ("MR-PERF", "申请人", "12"))
        item_queries = [sql for sql in statements if "FROM demand_items" in sql]
        self.assertEqual(len(item_queries), 1)
        self.assertNotIn("risk_message", item_queries[0])
        self.assertNotIn("product_desc", item_queries[0])


if __name__ == "__main__":
    unittest.main()
