import unittest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app, check_public_demand_rate_limit, share_readonly_allowed
from app.models import DemandItem, Material, Project


def make_session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def payload(item_count=1):
    item = {
        "material_code": "1.ELC.1.01.001",
        "material_name": "测试物料",
        "spec": "SPEC-1",
        "unit": "个",
        "quantity": "2",
        "required_date": "2026-08-15",
        "purpose": "装机",
        "remark": "无",
        "is_new_material": False,
    }
    return {
        "idempotency_key": "public-submit-001",
        "applicant_name": "张三",
        "department": "生产部",
        "contact": "example-contact-01",
        "project_no": "P-001",
        "project_name": "示例项目甲",
        "required_date": "2026-08-15",
        "purpose": "装机",
        "remark": "无",
        "items": [dict(item, material_code=f"1.ELC.1.01.{index + 1:03d}") for index in range(item_count)],
    }


class DemandApiTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(Project(project_code="P-001", project_name="示例项目甲", status="进行中"))
        self.session.add(Material(
            code="1.ELC.1.01.001",
            name="测试物料",
            spec="SPEC-1",
            brand="",
            material_attr="外购",
            unit="个",
            material_status="使用中",
            category_prefix="1.ELC.1.01",
            normalized_name="测试物料",
            normalized_spec="spec1",
            normalized_brand="",
        ))
        self.session.commit()

        def override_session():
            yield self.session

        app.dependency_overrides[get_session] = override_session
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()

    def test_public_submit_is_idempotent_and_track_requires_query_code(self):
        first = self.client.post("/api/public/demand-requests", json=payload())
        self.assertEqual(first.status_code, 200, first.text)
        first_data = first.json()
        self.assertTrue(first_data["created"])
        self.assertRegex(first_data["flow_no"], r"^MR-\d{8}-\d{3}$")
        self.assertEqual(len(first_data["query_code"]), 10)

        second = self.client.post("/api/public/demand-requests", json=payload())
        self.assertEqual(second.status_code, 200, second.text)
        self.assertFalse(second.json()["created"])
        self.assertEqual(second.json()["flow_no"], first_data["flow_no"])

        tracked = self.client.post("/api/public/demand-requests/track", json={
            "flow_no": first_data["flow_no"],
            "query_code": first_data["query_code"],
        })
        self.assertEqual(tracked.status_code, 200, tracked.text)
        self.assertEqual(tracked.json()["items"][0]["material_name"], "测试物料")

        denied = self.client.post("/api/public/demand-requests/track", json={
            "flow_no": first_data["flow_no"],
            "query_code": "WRONGCODE",
        })
        self.assertEqual(denied.status_code, 400)
        self.assertIn("查询码", denied.json()["detail"])

    def test_public_submit_preserves_selected_project_code_and_normalizes_date(self):
        self.session.add(Project(project_code="P-002", project_name="示例项目甲", status="进行中"))
        self.session.commit()
        request = payload()
        request["items"][0].update(project_code="P-002", required_date="2026/12/9")
        response = self.client.post("/api/public/demand-requests", json=request)
        self.assertEqual(response.status_code, 200, response.text)
        item = self.session.query(DemandItem).filter_by(demand_id=response.json()["id"]).one()
        self.assertEqual((item.purpose, item.required_date), ("P-002", "2026-12-09"))
        for updates in ({"project_code": "P-404"}, {"required_date": "2026/2/30"}):
            request["items"][0].update(project_code="P-002", required_date="2026/12/9")
            request["items"][0].update(updates)
            self.assertEqual(self.client.post("/api/public/demand-requests", json=request).status_code, 400)

    def test_public_submit_rejects_more_than_two_hundred_lines(self):
        response = self.client.post("/api/public/demand-requests", json=payload(item_count=201))
        self.assertEqual(response.status_code, 422)

    def test_share_mode_allows_public_demand_only_not_internal_approval(self):
        self.assertTrue(share_readonly_allowed("POST", "/api/public/demand-requests"))
        self.assertTrue(share_readonly_allowed("POST", "/api/public/demand-requests/track"))
        self.assertFalse(share_readonly_allowed("POST", "/api/suggest/materials/import"))
        self.assertFalse(share_readonly_allowed("POST", "/api/demand-requests/1/items/1/decision"))
        self.assertFalse(share_readonly_allowed("POST", "/api/demand-requests/convert"))

    def test_only_main_grid_can_resolve_pending_procurement_progress(self):
        submitted = self.client.post("/api/public/demand-requests", json=payload())
        self.assertEqual(submitted.status_code, 200, submitted.text)
        item = self.session.query(DemandItem).filter_by(demand_id=submitted.json()["id"]).one()
        item.status, item.pr_no, item.procurement_progress = "采购跟踪", "REQ-1", "待核对"
        self.session.commit()
        path = "/api/demand-requests/grid"
        field = "procurement_progress_override"
        edit = dict(item_id=item.id, field=field, previous="", value="已到货")
        share = TestClient(app, base_url="http://testserver:8766")
        self.addCleanup(share.close)
        self.assertEqual(share.patch(path, json={"edits": [edit]}).status_code, 403)
        result = self.client.patch(path, json={"edits": [edit]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["rows"][0][field], "已到货")
        self.assertEqual(self.client.get("/api/demand-requests/summary").json()["arrived_count"], 1)
        result = self.client.patch(path, json={"edits": [{**edit, "previous": "已到货", "value": ""}]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.client.get("/api/demand-requests/summary").json()["arrived_count"], 0)

    def test_main_can_set_and_clear_an_independent_overdue_mark(self):
        from app.models import DemandEvent, DemandRequest

        submitted = self.client.post("/api/public/demand-requests", json=payload())
        self.assertEqual(submitted.status_code, 200, submitted.text)
        demand_id = submitted.json()["id"]
        item = self.session.query(DemandItem).filter_by(demand_id=demand_id).one()
        item.status, item.pr_no, item.procurement_progress = "采购跟踪", "REQ-1", "生产备货中"
        self.session.commit()
        item_id = item.id
        path = f"/api/demand-requests/{demand_id}/items/{item_id}/overdue"
        share = TestClient(app, base_url="http://testserver:8766")
        self.addCleanup(share.close)
        self.assertEqual(share.patch(path, json={"marked": True}).status_code, 403)
        for marked in (True, False):
            result = self.client.patch(path, json={"marked": marked})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json(), {"overdue_manual": marked, "overdue_dismissed": False, "overdue_reason": ""})
            row = self.client.get("/api/demand-requests/pending-items?all_items=true").json()["rows"][0]
            detail = self.client.get(f"/api/demand-requests/{demand_id}").json()["items"][0]
            for current in (row, detail):
                self.assertEqual(current["overdue_manual"], marked)
                self.assertEqual(current["demand_submitted_date"],
                                 self.session.get(DemandRequest, demand_id).submitted_at.date().isoformat())
                self.assertEqual((current["procurement_progress"], current["pr_no"]), ("生产备货中", "REQ-1"))
        self.assertEqual(self.session.query(DemandEvent).filter_by(event_type="逾期标记").count(), 2)

    def test_overdue_reason_and_dismissal_are_saved_per_line_without_changing_remark(self):
        submitted = self.client.post("/api/public/demand-requests", json=payload())
        self.assertEqual(submitted.status_code, 200, submitted.text)
        demand_id = submitted.json()["id"]
        item = self.session.query(DemandItem).filter_by(demand_id=demand_id).one()
        item.status, item.procurement_progress, item.remark = "采购跟踪", "生产备货中", "采购备注"
        self.session.commit()
        path = f"/api/demand-requests/{demand_id}/items/{item.id}/overdue"
        for change, manual, dismissed, reason in [
            ({"reason": " 供应商换料 ", "previous": ""}, False, False, "供应商换料"),
            ({"marked": True}, True, False, "供应商换料"),
            ({"dismissed": True}, False, True, "供应商换料"),
            ({"dismissed": False}, False, False, "供应商换料"),
            ({"reason": "", "previous": "供应商换料"}, False, False, ""),
        ]:
            result = self.client.patch(path, json=change)
            self.assertEqual(result.status_code, 200, result.text)
            expected = {"overdue_manual": manual, "overdue_dismissed": dismissed, "overdue_reason": reason}
            self.assertEqual(result.json(), expected)
            row = self.client.get("/api/demand-requests/pending-items?all_items=true").json()["rows"][0]
            self.assertEqual({key: row[key] for key in expected}, expected)
            self.assertEqual((row["remark"], row["procurement_progress"]), ("采购备注", "生产备货中"))
        self.assertEqual(self.client.patch(path, json={"reason": "旧页面", "previous": "旧值"}).status_code, 409)
        self.assertEqual(self.client.patch(path, json={"marked": True, "dismissed": True}).status_code, 422)

    def test_public_submit_rejects_oversized_material_fields(self):
        oversized = payload()
        oversized["items"][0]["product_desc"] = "X" * 10001

        response = self.client.post("/api/public/demand-requests", json=oversized)

        self.assertEqual(response.status_code, 422)

    def test_cross_origin_state_change_is_rejected_but_same_origin_is_allowed(self):
        rejected = self.client.post(
            "/api/public/demand-requests",
            json=payload(),
            headers={"Origin": "https://malicious.example"},
        )
        accepted = self.client.post(
            "/api/public/demand-requests",
            json=payload(),
            headers={"Origin": "http://testserver"},
        )

        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(accepted.status_code, 200)

    def test_frontend_responses_include_security_headers(self):
        response = self.client.get("/")

        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertIn("script-src 'self'", response.headers.get("content-security-policy", ""))

    def test_public_submission_rate_limit_uses_a_fixed_client_window(self):
        key = "unit-test-client"
        self.assertTrue(check_public_demand_rate_limit(key, now=100, limit=3, window_seconds=60))
        self.assertTrue(check_public_demand_rate_limit(key, now=110, limit=3, window_seconds=60))
        self.assertTrue(check_public_demand_rate_limit(key, now=120, limit=3, window_seconds=60))
        self.assertFalse(check_public_demand_rate_limit(key, now=130, limit=3, window_seconds=60))
        self.assertTrue(check_public_demand_rate_limit(key, now=161, limit=3, window_seconds=60))


if __name__ == "__main__":
    unittest.main()
