import json
import unittest
from datetime import date

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.demand_workflow import delete_demand_grid_items, demand_grid_values, demand_to_dict, list_pending_demand_items, update_demand_grid
from app.models import ApprovalHandoff, DemandEvent, DemandItem, DemandRequest, KingdeePurchaseExport, Material, Project
from app.procurement_live_progress import apply_snapshot, enrich_procurement_progress


class DemandGridTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add(DemandRequest(id=1, flow_no="MR1", idempotency_key="req",
                                       status="待提单", oa_no="OA0", required_date="2026-12-01"))
        self.session.add_all(DemandItem(id=i, demand_id=1, trace_no=f"ITEM{i}", status="待提单", requested_qty="2")
                             for i in (1, 2))
        self.session.commit()

    @staticmethod
    def edit(item_id, field, previous, value):
        return dict(item_id=item_id, field=field, previous=previous, value=value)

    def test_grid_normalizes_short_and_pasted_dates(self):
        from datetime import datetime
        from unittest.mock import patch

        with patch("app.demand_workflow.network_beijing_now", return_value=datetime(2026, 12, 2)):
            for value in ("12/9", "12-9", "12.9", "12月9日", "１２／９", "2026/12/9", "20261209", "2026-12-09 00:00:00"):
                result = update_demand_grid(self.session, [self.edit(1, "required_date", "2026-12-01", value)])
                self.assertEqual(result["rows"][0]["required_date"], "2026-12-09")
                self.session.rollback()
            for value in ("2/30", "13.1", "2025-2-29", "2026-12-09 text"):
                with self.assertRaises(ValueError):
                    update_demand_grid(self.session, [self.edit(1, "required_date", "2026-12-01", value)])
                self.session.rollback()

    def test_project_edit_uses_the_listed_line_value_not_the_request_default(self):
        s = self.session
        demand = s.get(DemandRequest, 1)
        demand.purpose = ""
        s.get(DemandItem, 1).purpose = "Original Project"
        s.get(DemandItem, 2).purpose = "Sibling Project"
        s.add(Project(project_code="P-NEW", project_name="Next Project"))
        s.commit()

        rows = list_pending_demand_items(s, query="MR1", all_items=True)
        row = next(row for row in rows if row["id"] == 1)
        edit = self.edit(1, "purpose", row["purpose"], "P-NEW")
        result = update_demand_grid(s, [edit])
        s.commit()
        self.assertEqual(result["rows"][0]["purpose"], "Next Project")
        self.assertEqual(s.get(DemandItem, 2).purpose, "Sibling Project")
        self.assertEqual(s.get(DemandRequest, 1).purpose, "")
        with self.assertRaisesRegex(RuntimeError, "内容已变化"):
            update_demand_grid(s, [edit])
        s.rollback()
        self.assertEqual(s.get(DemandItem, 1).purpose, "Next Project")

    def test_batch_updates_per_line_and_invalidates_stale_export(self):
        s = self.session
        s.add(KingdeePurchaseExport(document_no="EXPORT1", item_ids="[1]", status="已导出"))
        s.commit()
        update_demand_grid(s, [
            self.edit(1, "oa_no", "OA0", "000345"),
            self.edit(1, "pr_no", "", "INQ-1"),
            self.edit(1, "remark", "", "原料\n换版"),
            self.edit(1, "required_date", "2026-12-01", "2027/2/1"),
            self.edit(1, "requested_qty", "2", "1,234.56"),
            self.edit(2, "required_date", "2026-12-01", ""),
        ])
        s.commit()
        d = s.get(DemandRequest, 1)
        first, second = [demand_grid_values(s.get(DemandItem, i), d) for i in (1, 2)]
        self.assertEqual(first, dict(oa_no="000345", pr_no="INQ-1", remark="原料\n换版",
                                     required_date="2027-02-01", requested_qty="1234.56"))
        self.assertEqual((d.oa_no, second["oa_no"], second["required_date"]), ("OA0", "OA0", ""))
        self.assertEqual(s.scalar(select(KingdeePurchaseExport.status)), "需重新导出")
        self.assertEqual(len(s.scalars(select(DemandEvent)).all()), 2)

    def test_invalid_or_conflicting_batch_does_not_apply_first_cell(self):
        s = self.session
        first = self.edit(1, "remark", "", "not saved")
        for bad in (self.edit(2, "requested_qty", "2", "-3"),
                    self.edit(2, "required_date", "2026-12-01", "2027/2/30"),
                    self.edit(2, "remark", "stale", "new")):
            with self.assertRaises((ValueError, RuntimeError)):
                update_demand_grid(s, [first, bad])
            s.rollback()
            self.assertEqual(s.get(DemandItem, 1).remark, "")

    def test_handoff_payload_locks_row(self):
        s = self.session
        s.add(ApprovalHandoff(trace_no="ITEM1", demand_id=1, item_id=1, payload="{}", state="pending"))
        s.commit()
        with self.assertRaises(RuntimeError):
            update_demand_grid(s, [self.edit(1, "pr_no", "", "PR1")])

    def test_pending_review_can_be_edited_and_reset_without_changing_procurement_binding(self):
        s = self.session
        item = s.get(DemandItem, 1)
        item.status = "采购跟踪"
        item.procurement_progress = "待核对"
        item.pr_no = "PR1"
        s.add(ApprovalHandoff(trace_no="ITEM1", demand_id=1, item_id=1, payload="{}", state="sent", remote_uid="UID1"))
        s.commit()
        field = "procurement_progress_override"
        for previous, value in (("", "未下单"), ("未下单", "已到货"), ("已到货", "")):
            saved = update_demand_grid(s, [self.edit(1, field, previous, value)])
            self.assertEqual(saved["rows"][0][field], value)
            s.commit()
            for rows in (list_pending_demand_items(s, all_items=True), demand_to_dict(s, s.get(DemandRequest, 1))["items"]):
                enrich_procurement_progress(s, rows)
                row = next(row for row in rows if row["id"] == 1)
                self.assertTrue(row["grid_progress_editable"])
                self.assertEqual(row[field], value)
        self.assertEqual((item.status, item.procurement_progress, item.pr_no, item.po_no),
                         ("采购跟踪", "待核对", "PR1", ""))
        self.assertEqual(s.get(ApprovalHandoff, "ITEM1").remote_uid, "UID1")
        events = list(s.scalars(select(DemandEvent).order_by(DemandEvent.id)))
        self.assertEqual(len(events), 3)
        self.assertEqual(json.loads(events[0].snapshot)["after"][field], "未下单")
        for edit, error in ((self.edit(1, field, "stale", "已到货"), RuntimeError),
                            (self.edit(1, field, "", "乱填"), ValueError),
                            (self.edit(2, field, "", "已到货"), RuntimeError),
                            (self.edit(1, "pr_no", "PR1", "PR2"), RuntimeError)):
            with self.assertRaises(error):
                update_demand_grid(s, [edit])
            s.rollback()

    def test_matched_procurement_snapshot_takes_priority_over_manual_override(self):
        s = self.session
        item = s.get(DemandItem, 1)
        item.status, item.pr_no, item.material_code = "采购跟踪", "PR1", "M.001"
        s.add(ApprovalHandoff(trace_no="ITEM1", demand_id=1, item_id=1, payload="{}", state="sent", remote_uid="UID1"))
        s.commit()
        field = "procurement_progress_override"
        update_demand_grid(s, [self.edit(1, field, "", "已到货")])
        s.commit()
        sync = apply_snapshot(s, [dict(uid="UID1", pmcSourceTrace="ITEM1", code="M.001", status="生产备货中")],
                              today=date(2026, 12, 3))
        s.commit()
        self.assertEqual(sync["matched"], 1)
        rows = list_pending_demand_items(s, all_items=True)
        enrich_procurement_progress(s, rows)
        row = next(row for row in rows if row["id"] == 1)
        self.assertFalse(row["grid_progress_editable"])
        self.assertEqual(row["procurement_progress"], "生产备货中")
        with self.assertRaises(RuntimeError):
            update_demand_grid(s, [self.edit(1, field, "已到货", "已取消")])

    def test_linked_demand_uses_current_master_without_rewriting_application(self):
        s = self.session
        item = s.get(DemandItem, 1)
        pending = s.get(DemandItem, 2)
        item.is_new_material = pending.is_new_material = "是"
        item.material_name, item.brand_en = "原申请名称", "Obsolete brand"
        pending.suggested_code = "M.001"
        s.add(Material(code="M.001", name="当前名称", spec="NEW-SPEC", product_desc="当前描述", brand="当前品牌",
                       unit="套", category_prefix="M", normalized_name="当前名称", normalized_spec="newspec",
                       normalized_brand="当前品牌"))
        s.commit()
        self.assertEqual(list_pending_demand_items(s, all_items=True)[0]["product_name"], "")
        self.assertTrue(list_pending_demand_items(s, all_items=True)[0]["grid_material_editable"])
        item.final_material_code = "M.001"
        master = s.scalar(select(Material).where(Material.code == "M.001"))
        master.product_name = "Updated name"
        master.product_desc_en = "Updated description"
        s.commit()

        expected = dict(material_code="M.001", material_name="当前名称", spec="NEW-SPEC", product_desc="当前描述",
                        brand="当前品牌", unit="套", product_name="Updated name", product_desc_en="Updated description",
                        brand_en="", requested_qty="2", grid_material_editable=False)
        listed = list_pending_demand_items(s, all_items=True)
        detail = demand_to_dict(s, s.get(DemandRequest, 1))["items"]
        self.assertEqual([row["id"] for row in list_pending_demand_items(s, query="Updated description")], [1])
        for source in (listed, detail):
            by_id = {row["id"]: row for row in source}
            self.assertEqual({key: by_id[1][key] for key in expected}, expected)
            self.assertTrue(by_id[1]["grid_editable"])
            self.assertTrue(by_id[2]["grid_material_editable"])
            self.assertEqual(by_id[2]["product_name"], "")
        with self.assertRaisesRegex(RuntimeError, "物料主数据不可修改"):
            update_demand_grid(s, [self.edit(1, "product_name", "Updated name", "Wrong name")])
        s.rollback()
        saved = update_demand_grid(s, [self.edit(1, "requested_qty", "2", "4")])["rows"][0]
        self.assertEqual({key: saved[key] for key in expected}, expected | {"requested_qty": "4"})
        s.commit()
        self.assertEqual((item.material_name, item.product_name, item.brand_en), ("原申请名称", "", "Obsolete brand"))

    def test_unhanded_demand_can_edit_project_requester_and_pending_material(self):
        s = self.session
        s.add(Project(project_code="P2", source_code="EXT-2", project_name="Line Two"))
        s.get(DemandItem, 1).is_new_material = "是"
        s.get(DemandItem, 2).material_code = "M.001"
        s.commit()
        update_demand_grid(s, [
            self.edit(1, "purpose", "", " ext-2 "),
            self.edit(1, "applicant_name", "", "New Requester"),
            self.edit(1, "material_name", "", "New Part"),
            self.edit(1, "product_desc_en", "", "Anodized aluminum"),
            self.edit(1, "is_proxy_purchase", "否", "是"),
        ])
        s.commit()
        rows = {row["id"]: row for row in list_pending_demand_items(s, all_items=True)}
        self.assertEqual(rows[1]["procurement_project"], "Line Two")
        self.assertEqual(rows[2]["applicant_name"], "New Requester")
        self.assertEqual(rows[1]["material_name"], "New Part")
        self.assertEqual(rows[1]["product_desc_en"], "Anodized aluminum")
        self.assertEqual(rows[1]["is_proxy_purchase"], "是")
        self.assertTrue(rows[1]["grid_material_editable"])
        self.assertFalse(rows[2]["grid_material_editable"])
        for edit in (self.edit(2, "material_name", "", "Cannot edit master"),
                     self.edit(1, "purpose", rows[1]["purpose"], "No project")):
            with self.assertRaises((ValueError, RuntimeError)):
                update_demand_grid(s, [edit])
            s.rollback()

    def test_classification_defaults_and_manual_overrides_are_per_line(self):
        s = self.session
        s.add_all([Project(project_code="R", project_name="Research", status="进行中"),
                   Project(project_code="P", project_name="Production", status="已结项"),
                   Project(project_code="N", project_name="Not started", status="未开始")])
        s.get(DemandRequest, 1).project_no = "R"
        s.get(DemandItem, 1).spec = "DEMO-MECH-91-1042B"
        s.get(DemandItem, 2).spec = "AB-DEMO-MECH-91-1042B- vendor"
        s.get(DemandItem, 2).purpose = "Production"
        s.add(DemandItem(id=3, demand_id=1, trace_no="ITEM3", purpose="N", spec="plain",
                         material_code="M.01", status="待提单"))
        s.add(Material(code="M.01", drawing_no="MM-EXISTING", name="Bound", category_prefix="M",
                       normalized_name="bound", normalized_spec="", normalized_brand=""))
        s.commit()

        def values():
            return {row["id"]: (row["is_custom"], row["demand_kind"])
                    for row in list_pending_demand_items(s, all_items=True)}

        self.assertEqual(values(), {1: ("是", "研发"), 2: ("否", "生产"), 3: ("是", "生产")})
        update_demand_grid(s, [self.edit(1, "is_custom", "", "否"),
                               self.edit(1, "demand_kind", "", "售后")])
        s.commit()
        self.assertEqual(values()[1], ("否", "售后"))
        self.assertEqual(values()[2], ("否", "生产"))
        with self.assertRaises(ValueError):
            update_demand_grid(s, [self.edit(1, "demand_kind", "售后", "采购")])
        s.rollback()
        update_demand_grid(s, [self.edit(1, "is_custom", "否", ""), self.edit(1, "demand_kind", "售后", "")])
        s.commit()
        self.assertEqual(values()[1], ("是", "研发"))

    def test_clear_cells_keeps_row_and_clears_inherited_values(self):
        s = self.session
        update_demand_grid(s, [self.edit(1, field, previous, "") for field, previous in (
            ("oa_no", "OA0"), ("requested_qty", "2"), ("required_date", "2026-12-01"),
        )])
        s.commit()
        d = s.get(DemandRequest, 1)
        first = demand_grid_values(s.get(DemandItem, 1), d)
        self.assertEqual([first[k] for k in ("oa_no", "requested_qty", "required_date")], ["", "", ""])
        self.assertEqual(s.get(DemandItem, 1).status, "待提单")
        self.assertEqual(d.oa_no, "OA0")
        self.assertEqual(s.get(DemandItem, 2).requested_qty, "2")

    def test_batch_delete_rejects_locked_rows_then_soft_deletes(self):
        s = self.session
        s.add(KingdeePurchaseExport(document_no="EXPORT2", item_ids="[1,2]", status="已导出"))
        s.get(DemandItem, 2).status = "采购跟踪"
        s.commit()
        with self.assertRaises(RuntimeError):
            delete_demand_grid_items(s, [1, 2])
        s.rollback()
        self.assertEqual(s.get(DemandItem, 1).status, "待提单")
        s.get(DemandItem, 2).status = "待提单"
        s.commit()
        self.assertEqual(delete_demand_grid_items(s, [1, 2, 1]), 2)
        s.commit()
        self.assertEqual(s.get(DemandRequest, 1).status, "已删除")
        self.assertEqual(s.get(DemandItem, 1).status, "已删除")
        self.assertEqual(s.get(DemandItem, 2).status, "已删除")
        self.assertEqual(s.scalar(select(KingdeePurchaseExport.status)), "需重新导出")
        self.assertEqual(len(s.scalars(select(DemandEvent)).all()), 2)
