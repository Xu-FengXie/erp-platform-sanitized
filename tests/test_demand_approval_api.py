import unittest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app
from app.models import ApprovalHandoff, DemandItem, DemandRequest, Material, MaterialCategory, MaterialManagementDetail, NewMaterialSummary, ProcurementDemandSnapshot, Project, PurchaseRequisition


def make_session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def demand_payload(*, new_material=False):
    code = "1.ELC.1.01.待编码" if new_material else "1.ELC.1.01.001"
    return {
        "idempotency_key": f"approval-api-{'new' if new_material else 'existing'}-001",
        "applicant_name": "张三",
        "department": "研发部",
        "project_no": "P-001",
        "project_name": "示例项目甲",
        "required_date": "2026-08-15",
        "purpose": "示例项目甲",
        "items": [{
            "material_code": code,
            "suggested_code": "1.ELC.1.01.002" if new_material else "",
            "category_prefix": "1.ELC.1.01",
            "material_name": "测试新物料" if new_material else "测试物料",
            "spec": "SPEC-NEW" if new_material else "SPEC-1",
            "unit": "个",
            "quantity": "2",
            "required_date": "2026-08-15",
            "purpose": "示例项目甲",
            "is_new_material": new_material,
        }],
    }


class DemandApprovalApiTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(Project(project_code="P-001", project_name="示例项目甲", status="进行中"))
        self.session.add(MaterialCategory(
            prefix="1.ELC.1.01",
            name="测试细分",
            full_name="原材料_电气类_测试细分",
            level=4,
            parent_prefix="1.ELC.1",
            material_serial_width=3,
        ))
        self.session.add(Material(
            code="1.ELC.1.01.001",
            name="测试物料",
            spec="SPEC-1",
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

    def submit(self, *, new_material=False):
        response = self.client.post("/api/public/demand-requests", json=demand_payload(new_material=new_material))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_pending_summary_and_grid_include_both_sources_until_procurement_import(self):
        shared = self.submit()["id"]
        manual = self.submit(new_material=True)["id"]
        self.session.get(DemandRequest, manual).idempotency_key = "grid:manual-test"
        self.session.add_all([
            DemandItem(demand_id=demand_id, trace_no=trace, status=status, pr_no=pr_no)
            for demand_id, trace, status, pr_no in [
                (shared, "kingdee-only", "已转请购", "PR1"),
                (shared, "sent", "待提单", ""),
                (manual, "matched", "待提单", ""),
                (manual, "retry", "待提单", ""),
                (manual, "cancelled", "已取消", ""),
                (manual, "historical", "采购跟踪", ""),
            ]
        ])
        self.session.flush()
        items = {item.trace_no: item for item in self.session.query(DemandItem)}
        for trace, state in [("sent", "sent"), ("retry", "error")]:
            item = items[trace]
            self.session.add(ApprovalHandoff(trace_no=trace, demand_id=item.demand_id, item_id=item.id,
                                             payload="{}", state=state))
        self.session.add(ProcurementDemandSnapshot(item_id=items["matched"].id, remote_uid="existing", progress="未下单"))
        self.session.commit()

        summary = self.client.get("/api/demand-requests/summary").json()
        rows = self.client.get("/api/demand-requests/pending-items?all_items=true").json()["rows"]
        pending = {r["trace_no"]: r for r in rows if r["grid_pending"]}
        self.assertEqual(summary["pending_count"], 4)
        self.assertEqual(summary["waiting_code_count"], 1)
        self.assertNotIn("waiting_purchase_count", summary)
        self.assertEqual(len(pending), 4)
        self.assertEqual({r["entry_source"] for r in pending.values()}, {"manual", "share"})
        self.assertIn("kingdee-only", pending)
        self.assertIn("retry", pending)
        self.assertNotIn("matched", pending)
        self.assertNotIn("sent", pending)
        detail = self.client.get(f"/api/demand-requests/{shared}").json()["items"]
        self.assertEqual(sum(row["grid_pending"] for row in detail), 2)

    def test_supply_columns_use_material_totals_not_line_quantity(self):
        code = "1.ELC.1.01.001"
        material = self.session.query(Material).filter_by(code=code).one()
        material.requested_qty = "7"
        material.stock_qty = "10"
        self.session.add_all([
            MaterialManagementDetail(material_code=code, source_type=source, quantity=quantity)
            for source, quantity in [("库存", "0"), ("在途", "4"), ("待入库", "5")]
        ])
        self.session.commit()
        self.submit()
        self.submit(new_material=True)
        response = self.client.get("/api/demand-requests/pending-items", params={"all_items": True})
        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["rows"]
        known = next(row for row in rows if row["material_code"] == code)
        expected = {"requested_qty": "7", "in_transit_qty": "4", "pending_inbound_qty": "5", "stock_qty": "0"}
        self.assertEqual(known["requested_qty"], "2")
        self.assertEqual(known["material_condition"], expected)
        self.assertNotIn("material_condition", next(row for row in rows if row["material_code"] != code))
        detail = self.client.get(f"/api/demand-requests/{known['demand_id']}")
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["items"][0]["material_condition"], expected)
        lookup = self.client.post("/api/materials/lookup", json={"codes": [code], "include_condition": True})
        self.assertEqual(lookup.status_code, 200, lookup.text)
        self.assertEqual(lookup.json()["items"][0]["material_condition"], expected)

    def test_approval_workbench_lists_decides_and_converts_with_document_number(self):
        receipt = self.submit()

        summary = self.client.get("/api/demand-requests/summary")
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertEqual(summary.json()["request_count"], 1)
        self.assertEqual(summary.json()["pending_count"], 1)

        rows = self.client.get("/api/demand-requests", params={"status": "待审批"})
        self.assertEqual(rows.status_code, 200, rows.text)
        demand_id = rows.json()["rows"][0]["id"]

        detail = self.client.get(f"/api/demand-requests/{demand_id}")
        self.assertEqual(detail.status_code, 200, detail.text)
        item_id = detail.json()["items"][0]["id"]

        decision = self.client.post(f"/api/demand-requests/{demand_id}/items/{item_id}/decision", json={
            "action": "批准",
            "operator": "示例审批员A",
            "approved_qty": "2",
            "note": "需求合理",
        })
        self.assertEqual(decision.status_code, 200, decision.text)
        self.assertEqual(decision.json()["status"], "待请购")
        self.assertEqual(decision.json()["purchase_qty"], "2")

        self.submit(new_material=True)
        waiting_rows = self.client.get("/api/demand-requests", params={"item_status": "待请购"})
        self.assertEqual(waiting_rows.status_code, 200, waiting_rows.text)
        self.assertEqual([row["id"] for row in waiting_rows.json()["rows"]], [demand_id])

        converted = self.client.post("/api/demand-requests/convert", json={
            "demand_ids": [demand_id],
            "operator": "示例审批员A",
        })
        self.assertEqual(converted.status_code, 200, converted.text)
        request_no = converted.json()["requisitions"][0]["request_no"]
        self.assertIsNotNone(self.session.query(PurchaseRequisition).filter_by(request_no=request_no).one_or_none())

        updated = self.client.get(f"/api/demand-requests/{demand_id}").json()
        self.assertEqual(updated["status"], "已转请购")
        self.assertEqual(updated["links"][0]["external_document_no"], request_no)
        self.assertEqual(updated["links"][0]["quantity"], "2")
        self.assertEqual(updated["items"][0]["trace_no"].split("-L")[0], receipt["flow_no"])

    def test_new_material_final_code_is_recorded_before_master_sync(self):
        self.submit(new_material=True)
        summary_row = self.session.query(NewMaterialSummary).one()
        self.assertEqual(summary_row.material_name, "测试新物料")
        self.assertEqual(summary_row.request_numbers.startswith("MR-"), True)
        row = self.client.get("/api/demand-requests").json()["rows"][0]
        detail = self.client.get(f"/api/demand-requests/{row['id']}").json()
        item = detail["items"][0]

        decision = self.client.post(f"/api/demand-requests/{row['id']}/items/{item['id']}/decision", json={
            "action": "批准",
            "operator": "示例审批员A",
            "approved_qty": "2",
            "note": "批准新增",
        })
        self.assertEqual(decision.status_code, 200, decision.text)
        self.assertEqual(decision.json()["status"], "待建码")

        assigned = self.client.post(f"/api/demand-requests/{row['id']}/items/{item['id']}/final-code", json={
            "final_material_code": "1.ELC.1.01.002",
            "operator": "示例审批员A",
            "note": "编码已确认",
        })
        self.assertEqual(assigned.status_code, 200, assigned.text)
        self.assertEqual(assigned.json()["final_material_code"], "1.ELC.1.01.002")

    def test_whole_request_action_endpoint_approves_and_soft_deletes(self):
        receipt = self.submit()
        row = self.client.get("/api/demand-requests").json()["rows"][0]

        approved = self.client.post(f"/api/demand-requests/{row['id']}/action", json={
            "action": "批准",
            "operator": "PMC主管",
            "note": "整单批准",
        })
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "已批准")

        deleted = self.client.post(f"/api/demand-requests/{row['id']}/action", json={
            "action": "删除",
            "operator": "PMC主管",
            "note": "测试单据作废",
        })
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["status"], "已删除")
        self.assertEqual(self.client.get("/api/demand-requests").json()["count"], 0)
        archived = self.client.get("/api/demand-requests", params={"status": "已删除"}).json()["rows"]
        self.assertEqual(archived[0]["flow_no"], receipt["flow_no"])

    def test_pending_items_endpoint_aggregates_all_requests_and_removes_decided_rows(self):
        first = self.submit()
        second = self.submit(new_material=True)

        response = self.client.get("/api/demand-requests/pending-items")

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["request_count"], 2)
        self.assertEqual(payload["item_count"], 2)
        self.assertEqual({row["flow_no"] for row in payload["rows"]}, {first["flow_no"], second["flow_no"]})
        self.assertTrue(all(row["status"] == "待审批" for row in payload["rows"]))
        self.assertTrue(all(row["snapshots"][0]["snapshot_type"] == "提交" for row in payload["rows"]))

        existing = next(row for row in payload["rows"] if row["flow_no"] == first["flow_no"])
        decision = self.client.post(
            f"/api/demand-requests/{existing['demand_id']}/items/{existing['id']}/decision",
            json={"action": "批准", "operator": "PMC", "approved_qty": "2", "note": "批准"},
        )
        self.assertEqual(decision.status_code, 200, decision.text)

        refreshed = self.client.get("/api/demand-requests/pending-items").json()
        self.assertEqual(refreshed["item_count"], 1)
        self.assertEqual(refreshed["rows"][0]["flow_no"], second["flow_no"])


if __name__ == "__main__":
    unittest.main()
