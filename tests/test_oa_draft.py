import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.models import DemandItem, DemandRequest, Material, Project
from app.oa_draft import router


class OADraftTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add_all([
            Project(project_code="P-1", project_name="Test project"),
            DemandRequest(id=1, flow_no="MR-TEST", idempotency_key="oa-test", project_no="P-1",
                          applicant_name="Test applicant", status="待提单"),
            Material(code="M.001", name="Current name", product_name="Current English name", spec="A-1",
                     unit="个", category_prefix="M", normalized_name="currentname", normalized_spec="a1", normalized_brand=""),
            DemandItem(id=1, demand_id=1, trace_no="MR-TEST-L001", status="待提单", material_code="M.001",
                       requested_qty="2", required_date="2026-12-09", material_name="Old name", remark="Keep note",
                       is_custom_override="是"),
            DemandItem(id=2, demand_id=1, trace_no="MR-TEST-L002", status="待提单", material_code="M.001",
                       requested_qty="3", required_date="2026-12-10", oa_no_override="OA-ALREADY"),
        ])
        self.session.commit()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_session] = lambda: self.session
        self.url = "/api/demand-requests/oa-draft"
        self.client = TestClient(app, client=("127.0.0.1", 50001))
        self.addCleanup(self.client.close)

    def test_selected_line_uses_current_master_and_unchanged_request_fields(self):
        response = self.client.post(self.url + "/selection", json={"item_ids": [1]})
        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["rows"]
        self.assertEqual([r["number"] for r in rows], [1])
        self.assertEqual((rows[0]["trace"], rows[0]["project"], rows[0]["name"], rows[0]["name_en"]),
                         ("MR-TEST-L001", "Test project", "Current name", "Current English name"))
        self.assertEqual((rows[0]["unit"], rows[0]["quantity"], rows[0]["needed"], rows[0]["remark"], rows[0]["custom"]),
                         ("个", "2", "2026-12-09", "Keep note", True))

    def test_launch_is_explicit_local_and_never_reopens_a_line_with_an_oa(self):
        with patch("app.oa_draft.launch_helper") as launch:
            self.assertEqual(self.client.post(self.url + "/launch", json={}).status_code, 400)
            self.assertEqual(self.client.post(self.url + "/launch", json={"item_ids": [2]}).status_code, 400)
            self.assertEqual(self.client.post(self.url + "/launch", json={"item_ids": [1]},
                                             headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
            launch.assert_not_called()
            launch.return_value = {"filled": 16, "manual": ["单位需核对"]}
            response = self.client.post(self.url + "/launch", json={"item_ids": [1]})
            self.assertEqual(response.json(), {"count": 1, "trace": "MR-TEST-L001", "filled": 16, "manual": ["单位需核对"]})
            launch.assert_called_once_with(1)

    def test_one_request_fills_only_its_first_selected_line(self):
        self.session.get(DemandItem, 2).oa_no_override = None
        self.session.commit()
        with patch("app.oa_draft.launch_helper", return_value={"filled": 17, "manual": []}) as launch:
            response = self.client.post(self.url + "/launch", json={"item_ids": [2, 1]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((response.json()["count"], response.json()["trace"]), (2, "MR-TEST-L001"))
            launch.assert_called_once_with(1)

    def test_no_window_worker_receives_only_the_selected_id(self):
        import subprocess
        from types import SimpleNamespace
        from app.oa_draft import launch_helper

        worker = SimpleNamespace(stdout='{"filled": 17, "manual": []}', returncode=0)
        with patch("app.oa_draft.subprocess.run", return_value=worker) as run:
            self.assertEqual(launch_helper(123), {"filled": 17, "manual": []})
            args = run.call_args.args[0]
            self.assertEqual(args[-3:], ["--demand-items", "123", "--fill-oa"])
            self.assertEqual(run.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    def test_launch_rejects_mixed_demands_without_starting_worker(self):
        self.session.add(DemandRequest(id=2, flow_no="MR-OTHER", idempotency_key="oa-other", status="待提单"))
        self.session.add(DemandItem(id=3, demand_id=2, trace_no="MR-OTHER-L001", status="待提单",
                                    material_code="M.001", requested_qty="1"))
        self.session.commit()
        with patch("app.oa_draft.launch_helper") as launch:
            response = self.client.post(self.url + "/launch", json={"item_ids": [1, 3]})
            self.assertEqual(response.status_code, 400)
            self.assertIn("同一张需求单", response.json()["detail"])
            launch.assert_not_called()

    def test_launch_rejects_concurrent_worker(self):
        filling = False

        def fill(_):
            nonlocal filling
            if filling:
                self.fail("A second worker started while the first one was running")
            filling = True
            response = self.client.post(self.url + "/launch", json={"item_ids": [1]})
            self.assertEqual(response.status_code, 409)
            return {"filled": 17, "manual": []}

        with patch("app.oa_draft.launch_helper", side_effect=fill) as launch:
            response = self.client.post(self.url + "/launch", json={"item_ids": [1]})
            self.assertEqual(response.status_code, 200, response.text)
            launch.assert_called_once_with(1)

    def test_refresh_skips_completed_selection_but_does_not_enable_duplicate_launch(self):
        chosen = {"item_ids": [2, 1]}
        response = self.client.post(self.url + "/selection?skip_submitted=true", json=chosen)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["number"] for row in response.json()["rows"]], [1])
        with patch("app.oa_draft.launch_helper") as launch:
            self.assertEqual(self.client.post(self.url + "/launch?skip_submitted=true", json=chosen).status_code, 400)
            launch.assert_not_called()
