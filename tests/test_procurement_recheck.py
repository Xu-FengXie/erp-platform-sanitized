import json
import unittest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ApprovalHandoff, DemandEvent, DemandItem, DemandRequest, ProcurementDemandSnapshot, Project
from app.procurement_live_progress import apply_snapshot
from scripts.recheck_procurement_review import collect, bind


class ProcurementRecheckTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add_all([
            Project(project_code="P1", project_name="Project A"),
            DemandRequest(id=1, flow_no="D1", idempotency_key="D1", project_no="P1", oa_no="OA1"),
            self.item(1, "2"),
        ])
        self.session.commit()
        self.today = date(2026, 12, 3)
        self.remote = dict(uid="r1", pr="PR1", oa="OA1", code="M01", project="Project A",
                           qty="2.00", status="生产备货中", po="PO1")

    def item(self, row_id, quantity):
        return DemandItem(id=row_id, demand_id=1, trace_no=f"D1-{row_id}", status="待提单",
                          material_code="M01", requested_qty=quantity, pr_no="PR1",
                          procurement_progress="待核对", procurement_match_note="采购候选不唯一或字段不一致",
                          remark="Keep")

    def test_confident_match_enters_existing_refresh_without_changing_business_fields(self):
        rows = collect(self.session, [self.remote])
        self.assertEqual([row.remote for row in rows], [self.remote])
        bind(self.session, rows, self.today)
        self.session.commit()
        item = self.session.get(DemandItem, 1)
        self.assertEqual((item.pr_no, item.requested_qty, item.remark), ("PR1", "2", "Keep"))
        self.assertEqual(self.session.get(ProcurementDemandSnapshot, 1).po_no, "PO1")
        self.assertEqual(apply_snapshot(self.session, [{**self.remote, "po": "PO2"}], today=self.today)["updated"], 1)

    def test_duplicate_pr_material_is_separated_by_project_and_quantity(self):
        self.session.add(self.item(2, "3"))
        self.session.commit()
        rows = collect(self.session, [self.remote, {**self.remote, "uid": "r2", "qty": "3"}])
        self.assertEqual([row.remote["uid"] for row in rows], ["r1", "r2"])

    def test_scheduled_sync_matches_pending_review_and_refreshes_its_progress(self):
        item = self.session.get(DemandItem, 1)
        item.oa_no_override = "Different OA"
        self.session.add(self.item(2, "3"))
        self.session.commit()
        other = {**self.remote, "uid": "r2", "qty": "3"}
        sync = apply_snapshot(self.session, [other, self.remote], today=self.today)
        self.assertEqual(sync, {"eligible": 2, "matched": 2, "updated": 2})
        self.session.commit()
        self.assertEqual(self.session.get(ProcurementDemandSnapshot, 1).remote_uid, "r1")
        self.assertEqual(self.session.get(ProcurementDemandSnapshot, 2).remote_uid, "r2")
        self.assertEqual((item.pr_no, item.oa_no_override, item.remark), ("PR1", "Different OA", "Keep"))
        self.assertEqual(apply_snapshot(self.session, [other, self.remote], today=self.today)["updated"], 0)
        self.assertEqual(apply_snapshot(self.session, [{**self.remote, "po": "PO2"}], today=self.today)["updated"], 1)

    def test_scheduled_sync_preserves_manual_status_and_does_not_steal_a_uid(self):
        item = self.session.get(DemandItem, 1)
        item.procurement_progress_override = "未下单"
        self.session.commit()
        self.assertEqual(apply_snapshot(self.session, [self.remote], today=self.today)["updated"], 0)
        item.procurement_progress_override = ""
        second = self.item(2, "3")
        second.procurement_progress = "已到货"
        self.session.add_all([second, ProcurementDemandSnapshot(item_id=2, remote_uid="r1", progress="已到货")])
        self.session.commit()
        self.assertEqual(apply_snapshot(self.session, [self.remote], today=self.today)["updated"], 0)
        self.assertIsNone(self.session.get(ProcurementDemandSnapshot, 1))

    def test_scheduled_sync_retries_missing_pr_only_with_independent_evidence(self):
        item = self.session.get(DemandItem, 1)
        item.pr_no = ""
        self.session.commit()
        self.assertEqual(apply_snapshot(self.session, [self.remote], today=self.today)["updated"], 0)
        verified = {**self.remote, "pmcSourceTrace": item.trace_no}
        self.assertEqual(apply_snapshot(self.session, [verified], today=self.today)["updated"], 1)
        self.session.commit()
        self.assertEqual(item.pr_no, "")
        self.assertEqual(apply_snapshot(self.session, [{**verified, "supplier": "Next"}], today=self.today)["updated"], 1)

    def test_confirmed_relink_refreshes_only_its_orphaned_receipt_and_pinned_snapshot(self):
        s = self.session
        item = s.get(DemandItem, 1)
        item.procurement_match_note = "采购系统唯一匹配；人工确认历史追踪号"
        receipt = ApprovalHandoff(trace_no="OLD-TRACE", demand_id=99, item_id=99, payload="{}",
                                  state="sent", remote_uid="r1")
        s.add_all([receipt, ProcurementDemandSnapshot(item_id=1, remote_uid="r1", progress="未下单")])
        s.commit()
        candidate = {**self.remote, "pmcSourceTrace": receipt.trace_no}
        self.assertEqual(apply_snapshot(s, [candidate], today=self.today)["matched"], 0)
        s.add(DemandEvent(demand_id=1, demand_item_id=1, event_type="采购同步关联校正",
                          snapshot=json.dumps({"remote_uid": "r1", "legacy_trace": "OLD-TRACE"})))
        s.commit()
        self.assertEqual(apply_snapshot(s, [candidate], today=self.today)["updated"], 1)
        s.commit()
        self.assertEqual(s.get(ProcurementDemandSnapshot, 1).po_no, "PO1")
        self.assertEqual((receipt.item_id, receipt.demand_id, receipt.payload), (99, 99, "{}"))
        for changes in ({"pmcSourceTrace": "OTHER"}, {"uid": "r2"}, {"qty": "3"},
                        {"project": "Other"}, {"pr": "OTHER"}, {"code": "OTHER"}):
            self.assertEqual(apply_snapshot(s, [{**candidate, **changes}], today=self.today)["matched"], 0)
        s.add(DemandRequest(id=99, flow_no="OLD", idempotency_key="OLD"))
        s.add(DemandItem(id=99, demand_id=99, trace_no="OLD-TRACE", material_code="OTHER"))
        s.commit()
        self.assertEqual(apply_snapshot(s, [candidate], today=self.today)["matched"], 0)

    def test_missing_or_different_oa_does_not_block_a_unique_match(self):
        item = self.session.get(DemandItem, 1)
        for local_oa in ("", "OTHER"):
            with self.subTest(local_oa=local_oa):
                item.oa_no_override = local_oa
                rows = collect(self.session, [self.remote])
                self.assertEqual([row.remote for row in rows], [self.remote])
        bind(self.session, rows, self.today)
        self.assertEqual(item.oa_no_override, "OTHER")

    def test_duplicate_local_rows_are_not_bound_even_with_one_remote_candidate(self):
        second = self.item(2, "2")
        second.oa_no_override = "OA2"
        self.session.add(second)
        self.session.commit()
        self.assertTrue(all(row.remote is None for row in collect(self.session, [self.remote])))

    def test_mismatching_pr_or_existing_owner_is_not_overridden(self):
        rows = collect(self.session, [{**self.remote, "pr": "OTHER"}])
        self.assertIsNone(rows[0].remote)
        self.assertIn("PR", rows[0].reason)
        self.session.add_all([self.item(2, "3"), ProcurementDemandSnapshot(item_id=2, remote_uid="r1")])
        self.session.commit()
        rows = collect(self.session, [self.remote])
        self.assertIsNone(rows[0].remote)
        self.assertIn("已绑定", rows[0].reason)

    def test_verified_po_allows_cross_pr_sync_without_overwriting_local_pr(self):
        item = self.session.get(DemandItem, 1)
        item.po_no = "PO1"
        item.po_check = "待核对"
        self.session.commit()
        remote = {**self.remote, "pr": "OTHER", "oa": "OTHER-OA"}
        self.assertIsNone(collect(self.session, [remote])[0].remote)
        item.po_check = "一致（金蝶）"
        rows = collect(self.session, [remote])
        self.assertEqual(rows[0].remote, remote)
        bind(self.session, rows, self.today)
        self.session.commit()
        self.assertEqual(item.pr_no, "PR1")
        self.assertEqual(apply_snapshot(self.session, [{**remote, "supplier": "Verified"}], today=self.today)["updated"], 1)
        self.assertEqual(apply_snapshot(self.session, [{**remote, "po": "PO2"}], today=self.today)["matched"], 0)

    def test_matching_trace_confirms_cross_pr_but_conflicting_trace_overrides_po(self):
        item = self.session.get(DemandItem, 1)
        remote = {**self.remote, "pr": "OTHER", "pmcSourceTrace": item.trace_no}
        self.assertEqual(collect(self.session, [remote])[0].remote, remote)
        item.po_no, item.po_check = "PO1", "一致"
        self.assertIsNone(collect(self.session, [{**remote, "pmcSourceTrace": "not-mine"}])[0].remote)
