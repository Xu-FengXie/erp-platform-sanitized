import unittest
from datetime import date

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ApprovalHandoff, DemandItem, DemandRequest, ProcurementDemandSnapshot, Project
from app.procurement_live_progress import apply_snapshot, enrich_procurement_progress, fetch_records, fetch_visitor_records


class ProcurementLiveProgressTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add(DemandRequest(id=1, flow_no="MR-001", idempotency_key="MR-001", oa_no="OA-1"))
        self.session.add_all([
            DemandItem(id=1, demand_id=1, trace_no="TRACE-1", material_code="M.001", requested_qty="2",
                       remark="original remark", po_no="KIS-001", po_check="一致"),
            DemandItem(id=2, demand_id=1, trace_no="TRACE-2", material_code="M.002", pr_no="PR-2",
                       procurement_match_note="采购系统唯一匹配"),
            DemandItem(id=3, demand_id=1, trace_no="TRACE-3", material_code="M.003", pr_no="PR-3"),
        ])
        self.session.add(ApprovalHandoff(trace_no="TRACE-1", demand_id=1, item_id=1, payload="{}",
                                         state="sent", remote_uid="standard:1"))
        self.session.commit()

    def apply(self, *rows):
        counts = apply_snapshot(self.session, list(rows), today=date(2026, 12, 3))
        self.session.commit()
        return counts

    def rows(self):
        rows = [{"id": item.id, "status": item.status, "procurement_progress": item.procurement_progress}
                for item in (self.session.get(DemandItem, i) for i in (1, 2, 3))]
        enrich_procurement_progress(self.session, rows)
        return rows

    def test_receipt_and_unique_historical_match_preserve_local_business_data(self):
        record = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", status="生产备货中",
                      agreedDate="2026-12-05", warning="即将到货", po="PO-1", contract="C-1", supplier="Supplier")
        historical = dict(uid="processing:2", pr="PR-2", code="M.002", status="已到货", po="PO-2")
        self.assertEqual(self.apply(record, historical, dict(uid="standard:3", pr="PR-3", code="M.003",
                                                            status="已到货"))["updated"], 2)
        first, second, unrelated = self.rows()
        self.assertEqual([first[k] for k in ("procurement_progress", "procurement_agreed_date",
            "procurement_warning", "procurement_po_no", "procurement_contract", "procurement_supplier")],
            ["生产备货中", "2026-12-05", "即将到货", "PO-1", "C-1", "Supplier"])
        self.assertEqual(second["procurement_progress"], "已到货")
        self.assertNotIn("procurement_po_no", unrelated)
        self.assertEqual(self.apply(record, historical)["updated"], 0)
        item = self.session.get(DemandItem, 1)
        self.assertEqual((item.requested_qty, item.remark, item.po_no, item.po_check),
                         ("2", "original remark", "KIS-001", "一致"))

    def test_legacy_pmc_status_starts_unordered_and_preserves_purchase_progress(self):
        record = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", pr="PR-1", oa="OA-1")
        for raw, extras, expected in (
            ("", {}, "未下单"),
            ("已提单", {}, "未下单"),
            ("待提单", {}, "未下单"),
            ("未下单", {"contract": "C-1"}, "订单审批中"),
            ("已提单", {"po": "PO-1"}, "生产备货中"),
            ("报价", {}, "报价"),
        ):
            with self.subTest(raw=raw, extras=extras):
                self.assertEqual(self.apply(dict(record, status=raw, **extras))["matched"], 1)
                self.assertEqual(self.rows()[0]["procurement_progress"], expected)

    def test_missing_and_ambiguous_rows_keep_previous_values(self):
        row = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", status="生产备货中",
                   po="PO-1", contract="C-1", agreedDate="2026-12-10", supplier="Supplier")
        self.apply(row)
        self.apply({**row, "pmcSourceTrace": "OTHER", "status": "取消"})
        self.assertEqual(self.rows()[0]["procurement_progress"], "生产备货中")
        self.apply({**row, "status": "取消", "contract": ""})
        self.assertEqual(self.rows()[0]["procurement_progress"], "已取消")
        self.assertEqual(self.rows()[0]["procurement_contract"], "")
        legacy = dict(uid="processing:2", pr="PR-2", code="M.002", status="未下单")
        self.apply(legacy, {**legacy, "uid": "standard:2"})
        self.assertNotIn("procurement_po_no", self.rows()[1])

    def test_rebound_receipt_checks_the_original_trace_and_matching_material(self):
        self.session.get(DemandItem, 1).trace_no = "IMPORTED-TRACE"
        self.session.commit()
        record = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", status="未下单")
        self.assertEqual(self.apply(record)["matched"], 1)
        self.assertEqual(self.rows()[0]["procurement_progress"], "未下单")
        self.assertEqual(self.apply({**record, "pmcSourceTrace": "IMPORTED-TRACE"})["matched"], 0)
        self.assertEqual(self.apply({**record, "code": "M.OTHER"})["matched"], 0)
        self.assertEqual(self.apply({**record, "status": "已到货"})["updated"], 1)
        self.assertEqual(self.rows()[0]["procurement_progress"], "已到货")

    def test_only_open_orders_sync_and_terminal_update_is_kept(self):
        record = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", status="生产备货中",
                      po="PO-1", supplier="Supplier A")
        legacy = dict(uid="processing:2", pr="PR-2", code="M.002", status="未下单")
        self.session.get(DemandItem, 2).procurement_progress = "已到货"
        self.session.commit()
        self.assertEqual(self.apply(record, legacy), {"eligible": 1, "matched": 1, "updated": 1})
        self.assertEqual(self.rows()[1]["procurement_progress"], "已到货")
        self.assertNotIn("procurement_po_no", self.rows()[1])

        self.assertEqual(self.apply({**record, "status": "已到货", "supplier": "Supplier B"})["updated"], 1)
        self.assertEqual(self.rows()[0]["procurement_progress"], "已到货")
        self.assertEqual(self.apply(record), {"eligible": 0, "matched": 0, "updated": 0})
        self.assertEqual(self.rows()[0]["procurement_supplier"], "Supplier B")

    def test_local_closure_takes_precedence_over_last_open_snapshot(self):
        record = dict(uid="standard:1", pmcSourceTrace="TRACE-1", code="M.001", status="生产备货中",
                      po="PO-1", supplier="Supplier A")
        self.apply(record)
        self.session.get(DemandItem, 1).procurement_progress = "已到货"
        self.session.commit()
        self.assertEqual(self.apply(record)["updated"], 0)
        self.assertEqual(self.rows()[0]["procurement_progress"], "已到货")
        self.assertEqual(self.rows()[0]["procurement_supplier"], "Supplier A")

    def test_duplicate_pr_and_material_use_unique_project_and_quantity_without_oa(self):
        first = self.session.get(DemandItem, 2)
        second = self.session.get(DemandItem, 3)
        first.purpose, first.requested_qty = "Project A", "2"
        second.pr_no, second.material_code = first.pr_no, first.material_code
        second.purpose, second.requested_qty = "P-B", "1.0"
        second.procurement_match_note = first.procurement_match_note
        self.session.add(Project(project_code="P-B", project_name="Project B"))
        self.session.commit()
        shared = dict(pr="PR-2", code="M.002", oa="OA-1", status="生产备货中")
        alpha = dict(shared, uid="standard:A", project="project a", qty="2.00", supplier="A", oa="different OA")
        bravo = dict(shared, uid="standard:B", project="Project B", qty=1, supplier="B", oa="")
        ignored = dict(alpha, uid="standard:C", qty=9, oa="OA-1")
        self.assertEqual(self.apply(bravo, ignored, alpha)["updated"], 2)
        self.assertEqual([row["procurement_supplier"] for row in self.rows()[1:]], ["A", "B"])

    def test_duplicate_project_and_quantity_do_not_force_a_match(self):
        first = self.session.get(DemandItem, 2)
        second = self.session.get(DemandItem, 3)
        first.purpose, first.requested_qty = "Project A", "2"
        second.pr_no, second.material_code = first.pr_no, first.material_code
        second.purpose, second.requested_qty = first.purpose, first.requested_qty
        second.procurement_match_note = first.procurement_match_note
        self.session.commit()
        row = dict(uid="standard:A", pr="PR-2", code="M.002", oa="OA-1",
                   project="Project A", qty="2", status="生产备货中")
        second.oa_no_override = "OA-2"
        self.session.commit()
        self.assertEqual(self.apply(row, {**row, "uid": "standard:B", "oa": "OA-2"})["matched"], 0)
        self.assertNotIn("procurement_po_no", self.rows()[1])

    def test_duplicate_with_verified_binding_follows_only_its_own_uid(self):
        first = self.session.get(DemandItem, 2)
        second = self.session.get(DemandItem, 3)
        first.purpose, first.requested_qty = "Project A", "2"
        second.pr_no, second.material_code = first.pr_no, first.material_code
        second.purpose, second.requested_qty = first.purpose, first.requested_qty
        second.procurement_match_note = first.procurement_match_note
        self.session.add_all([
            ProcurementDemandSnapshot(item_id=2, remote_uid="standard:A"),
            ProcurementDemandSnapshot(item_id=3, remote_uid="standard:B"),
        ])
        self.session.commit()
        row = dict(uid="standard:A", pr="PR-2", code="M.002", oa="OA-1",
                   project="Project A", qty="2", status="生产备货中", po="PO-A")
        self.assertEqual(self.apply({**row, "uid": "standard:B", "po": "PO-B"}, row)["matched"], 2)
        self.assertEqual([item["procurement_po_no"] for item in self.rows()[1:]], ["PO-A", "PO-B"])
        self.assertEqual(self.apply({**row, "pr": "other", "po": "unsafe"})["matched"], 0)
        self.assertEqual([item["procurement_po_no"] for item in self.rows()[1:]], ["PO-A", "PO-B"])

    def test_read_only_http_contract_uses_only_authorized_get(self):
        def handle(request):
            self.assertEqual((request.method, request.headers["x-demo-progress-key"]), ("GET", "test-key"))
            return httpx.Response(200, json={"ok": True, "records": [{"uid": "standard:1"}]})

        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            self.assertEqual(fetch_records(client, "https://purchase.test/progress", "test-key"),
                             [{"uid": "standard:1"}])

    def test_visitor_reads_only_authorized_progress_fields_and_closes_session(self):
        fields = ["code", "pr", "oa", "project", "qty", "status", "agreedDate", "warning", "po", "contract", "supplier"]
        calls = []

        def handle(request):
            calls.append((request.method, request.url.path))
            if request.url.path == "/api/login":
                return httpx.Response(200, json={"ok": True, "user": {
                    "role": "visitor", "scope": "all", "visibleColumns": fields,
                }}, headers={"Set-Cookie": "demo_progress_session=qa; Path=/"})
            self.assertIn("demo_progress_session=qa", request.headers.get("cookie", ""))
            if request.url.path == "/api/v1/records":
                return httpx.Response(200, json={"ok": True, "records": [
                    {"uid": "standard:1", "code": "M.001", "po": "PO-1", "note": "private", "expectedDate": "hidden"},
                ]})
            self.assertEqual(request.url.path, "/api/logout")
            return httpx.Response(200)

        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            self.assertEqual(fetch_visitor_records(client, "account", "password"),
                             [{"uid": "standard:1", "code": "M.001", "po": "PO-1"}])
            self.assertFalse(client.cookies)
            self.assertEqual(calls, [("POST", "/api/login"), ("GET", "/api/v1/records"), ("POST", "/api/logout")])
            fields.remove("supplier")
            calls.clear()
            with self.assertRaises(PermissionError):
                fetch_visitor_records(client, "account", "password")
            self.assertEqual(calls, [("POST", "/api/login"), ("POST", "/api/logout")])
