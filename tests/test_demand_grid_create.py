import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.demand_workflow import create_demand_grid_requests, create_demand_request, list_demand_requests, list_pending_demand_items
from app.models import DemandItem, DemandRequest, Material, MaterialCategory, Project


class DemandGridCreateTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.s = Session(engine)
        self.addCleanup(self.s.close)
        self.s.add_all([
            Project(project_code="P1", project_name="Project One"),
            Project(project_code="P2", project_name="Project Two"),
            MaterialCategory(prefix="M", name="Materials", level=1),
            Material(code="M.001", name="Master name", unit="套", spec="OLD1", material_status="使用中",
                     category_prefix="M", normalized_name="mastername", normalized_spec="old1", normalized_brand=""),
            Material(code="M.002", name="Disabled", material_status="未使用", category_prefix="M",
                     normalized_name="disabled", normalized_spec="", normalized_brand=""),
        ])
        self.s.commit()
        self.base = dict(project="Project One", applicant_name="测试", quantity="2")

    def test_picked_category_is_saved_separately_from_material_code(self):
        row = {**self.base, "material_name": "New spacer", "unit": "个", "spec": "SP-1"}
        for extra, error in [
            ({"category_prefix": "NO.SUCH"}, "分类"),
            ({"material_code": "M.001", "category_prefix": "M"}, "不能同时"),
        ]:
            with self.assertRaisesRegex(ValueError, error):
                create_demand_grid_requests(self.s, [{**row, **extra}], batch_key="category-error")
            self.s.rollback()
        ids, count = create_demand_grid_requests(self.s, [{**row, "category_prefix": "M"}], batch_key="category")
        self.s.commit()
        item = self.s.scalar(select(DemandItem).where(DemandItem.demand_id == ids[0]))
        self.assertEqual((count, item.category_prefix, item.material_code, item.original_material_code,
                          item.is_new_material), (1, "M", "", "", "是"))

    def test_existing_and_new_rows_are_saved_without_blank_rows_or_duplicates(self):
        rows = [
            {**self.base, "material_code": "ｍ。001", "material_name": "not authoritative",
             "oa_no": "000123", "pr_no": "INQ001", "required_date": "2026/12/1"},
            {},
            {**self.base, "project": "P2", "material_name": "定制夹具", "spec": "NEW-X",
             "unit": "个", "brand": "B", "product_name": "Fixture"},
        ]
        ids, count = create_demand_grid_requests(self.s, rows, batch_key="test")
        self.s.commit()
        self.assertEqual((len(ids), count), (2, 2))
        self.assertEqual(create_demand_grid_requests(self.s, rows, batch_key="test"), (ids, count))
        items = self.s.scalars(select(DemandItem).order_by(DemandItem.id)).all()
        self.assertEqual(len(items), 2)
        existing, new = items
        self.assertEqual((existing.material_code, existing.material_name, existing.unit), ("M.001", "Master name", "套"))
        self.assertEqual((existing.oa_no_override, existing.pr_no, existing.required_date), ("000123", "INQ001", "2026-12-01"))
        self.assertEqual((new.material_code, new.is_new_material, new.product_name), ("", "是", "Fixture"))
        self.assertEqual(len(self.s.scalars(select(Material)).all()), 2)

    def test_invalid_rows_do_not_create_any_demands(self):
        for bad in ({**self.base, "material_code": "M.002"}, {**self.base, "material_code": "WRONG"},
                    {**self.base, "material_code": "M.001", "quantity": ""},
                    {**self.base, "material_name": "新料", "unit": "个", "spec": "OLD1"}):
            with self.assertRaises(ValueError):
                create_demand_grid_requests(self.s, [{**self.base, "material_code": "M.001"}, bad], batch_key="bad")
            self.s.rollback()
            self.assertEqual(self.s.scalars(select(DemandRequest)).all(), [])

    def test_classification_overrides_are_saved_without_creating_blank_rows(self):
        ids, count = create_demand_grid_requests(self.s, [
            {**self.base, "material_code": "M.001", "is_custom": "是", "demand_kind": "售后"}, {},
        ], batch_key="manual-classification")
        self.s.commit()
        self.assertEqual(count, 1)
        item = self.s.scalar(select(DemandItem).where(DemandItem.demand_id == ids[0]))
        self.assertEqual((item.is_custom_override, item.demand_kind_override), ("是", "售后"))

    def test_new_draft_uses_default_unit_without_saving_reserve_rows(self):
        ids, count = create_demand_grid_requests(self.s, [
            {}, {**self.base, "material_name": "Default-unit part", "spec": "NEW-UNIT"},
        ], batch_key="default-unit")
        item = self.s.scalar(select(DemandItem).where(DemandItem.demand_id == ids[0]))
        self.assertEqual((count, item.unit), (1, "个"))

    def test_worklist_identifies_manual_rows_without_exposing_submission_keys(self):
        ids, _ = create_demand_grid_requests(
            self.s, [{**self.base, "material_code": "M.001"}], batch_key="source-test",
        )
        self.s.commit()
        shared = create_demand_request(
            self.s, dict(project_no="P1", applicant_name="QA", items=[
                dict(material_code="M.001", quantity="1"),
                dict(material_code="M.001", quantity="2"),
            ]), idempotency_key="share-test",
        )
        imported = DemandRequest(flow_no="LEG-1", idempotency_key="LEG-1")
        self.s.add(imported)
        self.s.flush()
        self.s.add(DemandItem(demand_id=imported.id, trace_no="LEG-1-L001"))
        self.s.commit()
        expected = {ids[0]: "manual", shared["id"]: "share", imported.id: "manual"}
        for rows in (list_demand_requests(self.s), list_pending_demand_items(self.s, all_items=True)):
            actual = {row.get("demand_id", row["id"]): row["entry_source"] for row in rows}
            self.assertEqual(actual, expected)
            self.assertTrue(all("idempotency_key" not in row for row in rows))
