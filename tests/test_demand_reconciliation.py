import unittest
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app
from app.models import DemandEvent, DemandItem, DemandRequest

from app.demand_reconciliation import KingdeeIndex, grouped_document_rows, merge_document_rows, procurement_candidates, procurement_status, qty


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(oa="OA1", pr="PR1", code="M1", project="P1", requester="A", qty="2", unit="个")

    @staticmethod
    def index_fixture():
        kd = KingdeeIndex.__new__(KingdeeIndex)
        kd.pr = defaultdict(list)
        kd.pr_by_oa = defaultdict(list)
        kd.po_by_number = defaultdict(list)
        kd.po_excluded_numbers = set()
        kd.po_excluded_keys = set()
        kd.po = {("oa1", "m1"): [{"单据编号": "PO1", "数量": 2, "单位": "个"}]}
        return kd

    def test_partial_documents_need_oa_anchor_and_matching_fields(self):
        self.assertEqual(procurement_candidates(self.row, [{**self.row, "pr": ""}]), [0])
        for field in ("oa", "pr", "project", "qty", "code", "unit"):
            self.assertEqual(procurement_candidates(self.row, [{**self.row, field: "99"}]), [])
        self.assertEqual(procurement_candidates(self.row, [self.row, self.row]), [0, 1])

    def test_quantity_and_status(self):
        self.assertEqual(qty("1,234.50"), Decimal("1234.50"))
        self.assertIsNone(qty("NaN"))
        self.assertEqual(procurement_status({"status": "生产备货中", "warning": "还有7天到期"}), "即将到货")
        self.assertEqual(procurement_status({"status": "代购"}), "待核对")

    def test_carry_document_only_and_stop_at_summary(self):
        rows = [
            {"编号": "INQ01", "物料长代码": "M1", "数量": 2, "OA流程编码": "OA1"},
            {"编号": "", "物料长代码": "M2", "数量": 1, "OA流程编码": ""},
            {"编号": "合计:", "物料长代码": "", "数量": 3},
            {"编号": "", "物料长代码": "M3", "数量": 1},
        ]
        result = grouped_document_rows(rows, "编号")
        self.assertEqual([(r["编号"], r["物料长代码"], r["OA流程编码"]) for r in result],
                         [("INQ01", "M1", "OA1"), ("INQ01", "M2", "")])

    def test_deduplicate_exports_but_preserve_real_repeated_lines(self):
        row = {"编号": "INQ01", "物料长代码": "M", "数量": 2.0, "单位": "个\r", "OA流程编码": "OA1"}
        fields = ("编号", "物料长代码", "数量", "单位", "OA流程编码")
        a = [row, row]
        b = [{**row, "数量": "2.0", "单位": "个"}]
        self.assertEqual(len(merge_document_rows([a, b], fields)), 2)

    def test_multiple_demand_lines_never_share_autofilled_po(self):
        kd = self.index_fixture()
        result = kd.compare(pr="PR1", oa="OA1", code="M1", quantity=2, unit="个", competing_demands=2)
        self.assertEqual(result["po_no"], "")
        self.assertIn("多条需求", result["po_check"])

    def test_po_cutoff_inherits_document_date_without_changing_pr(self):
        def po(number, day, code="M1"):
            return {"单据编号": number, "日期": day, "物料长代码": code,
                    "数量": 2, "单位": "个", "OA流程编号": "OA1"}

        pr = {"编号": "PR1", "日期": "2026/06/30", "物料长代码": "M1",
              "数量": 2, "单位": "个", "OA流程编码": "OA1"}
        exports = {"请购.xls": [pr], "在途.xls": [
            po("PO-OLD", "2026/6/30"), po("", "", "M2"),
            po("PO-NEW", date(2026, 7, 1)), po("", "", "M3"), po("PO-UNKNOWN", ""),
        ]}
        with patch("app.demand_reconciliation.read_xls", side_effect=lambda path: exports[path.name]):
            with patch.object(Path, "is_file", return_value=False):
                kd = KingdeeIndex(Path("fixtures"))
        values = dict(pr="PR1", oa="OA1", code="M1", quantity=2, unit="个")
        self.assertEqual(kd.compare(**values)["pr_check"], "一致")
        self.assertEqual(kd.compare(**values)["po_no"], "PO-NEW")
        self.assertEqual(kd.compare(**{**values, "code": "M3"})["po_no"], "PO-NEW")
        old = kd.compare(**values, existing_po="PO-OLD")
        self.assertEqual(old["po_no"], "PO-OLD")
        self.assertTrue(old["po_check"].startswith("不核对"))
        skipped = kd.compare(**{**values, "code": "M2"})
        self.assertEqual(skipped["po_no"], "")
        self.assertTrue(skipped["po_check"].startswith("不核对"))

    def test_kingdee_keeps_existing_po_and_does_not_guess(self):
        kd = self.index_fixture()
        kd.pr = {("pr1", "m1"): [{"数量": 2, "单位": "个\r", "OA流程编码": "OA1"}]}
        values = dict(pr="PR1", oa="OA1", code="M1", quantity="2", unit="个")
        self.assertEqual(kd.compare(**values)["po_no"], "PO1")
        self.assertEqual(kd.compare(**values)["pr_check"], "一致")
        self.assertEqual(kd.compare(**values, existing_po="PO2")["po_no"], "PO2")
        self.assertEqual(kd.compare(**{**values, "oa": "OA2"})["po_no"], "")
        self.assertEqual(kd.compare(**{**values, "quantity": "3"})["po_no"], "")


class DemandTrackingApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add(DemandRequest(id=1, flow_no="TEST-1", idempotency_key="TEST-1", status="需求记录"))
            session.add(DemandItem(id=2, demand_id=1, trace_no="TEST-L", status="采购跟踪",
                                   procurement_progress="已到货", pr_no="PR01", po_no="PO01", remark="异常"))
            session.commit()

        def get_test_session():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = get_test_session
        self.addCleanup(app.dependency_overrides.pop, get_session)
        self.addCleanup(self.engine.dispose)
        self.client = TestClient(app)

    def test_all_items_includes_history_but_not_legacy_pending_view(self):
        path = "/api/demand-requests/pending-items"
        self.assertEqual(self.client.get(path).json()["rows"], [])
        rows = self.client.get(path, params={"all_items": "true", "query": "PO01"}).json()["rows"]
        self.assertEqual([(r["id"], r["procurement_progress"], r["po_no"]) for r in rows], [(2, "已到货", "PO01")])
        self.assertEqual(self.client.get("/api/demand-requests/summary").json()["arrived_count"], 1)

    def test_remark_can_clear_and_logs_change_but_rejects_stale_and_share(self):
        path = "/api/demand-requests/1/items/2/remark"
        self.assertEqual(self.client.patch(path, json={"remark": "  ", "previous": "异常"}).json(), {"remark": ""})
        self.assertEqual(self.client.patch(path, json={"remark": "代购", "previous": "异常"}).status_code, 409)
        share = TestClient(app, base_url="http://localhost:8766")
        self.assertEqual(share.patch(path, json={"remark": "代购", "previous": ""}).status_code, 403)
        with Session(self.engine) as session:
            self.assertEqual(session.get(DemandItem, 2).remark, "")
            self.assertEqual(session.scalar(select(DemandEvent.event_type)), "修改备注")
