from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BomHeader, BomItem, Material, MrpRun, MrpRunItem, PurchaseRequisition, PurchaseRequisitionItem
from app.mrp import approve_mrp_run, create_mrp_run, create_purchase_requisition_from_mrp, update_mrp_item


def make_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, future=True)()


def material(code: str, **overrides) -> Material:
    values = {
        "code": code, "name": code, "spec": "S-1", "unit": "个", "material_status": "使用中",
        "requested_qty": "0", "in_transit_qty": "0", "pending_inbound_qty": "0",
        "stock_qty": "0", "allocated_qty": "0", "moq_qty": "0", "safety_stock_qty": "0",
        "category_prefix": "1.MEC.1", "category_full_name": "原材料_机械类",
        "serial_number": 1, "serial_width": 3, "normalized_name": code,
        "normalized_spec": "s1", "normalized_brand": "",
    }
    values.update(overrides)
    return Material(**values)


class MrpCalculationTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(BomHeader(structure_code="FG-01", kingdee_bom_code="BOM000004", parent_name="成品", parent_spec="FG-S"))
        self.session.add_all([
            BomItem(bom_code="FG-01", parent_code="FG-01", child_code="MOD-01", child_name="模块", quantity="2", unit="个", status="使用中"),
            BomItem(bom_code="MOD-01", parent_code="MOD-01", child_code="MAT-A", child_name="物料A", quantity="3", unit="个", status="使用中"),
            BomItem(bom_code="FG-01", parent_code="FG-01", child_code="MAT-B", child_name="物料B", quantity="4", unit="个", status="使用中"),
            material("MAT-A", name="物料A", stock_qty="20", allocated_qty="5", requested_qty="8", in_transit_qty="6", pending_inbound_qty="2"),
            material("MAT-B", name="物料B", stock_qty="1", allocated_qty="0", requested_qty="0", in_transit_qty="0", pending_inbound_qty="0"),
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_multilevel_bom_is_exploded_and_pipeline_stages_are_not_double_counted(self):
        run = create_mrp_run(self.session, bom_code="FG-01", demand_quantity="5", requester="PMC")
        lines = self.session.query(MrpRunItem).order_by(MrpRunItem.material_code).all()

        self.assertEqual(run.line_count, 2)
        self.assertEqual(lines[0].material_code, "MAT-A")
        self.assertEqual(lines[0].gross_requirement_qty, "30")
        self.assertEqual(lines[0].available_stock_qty, "20")
        self.assertEqual(lines[0].effective_pipeline_qty, "8")
        self.assertEqual(lines[0].system_net_requirement_qty, "2")
        self.assertEqual(lines[1].gross_requirement_qty, "20")
        self.assertEqual(lines[1].system_net_requirement_qty, "19")

    def test_manual_quantity_requires_note_then_approval_creates_requisition(self):
        run = create_mrp_run(
            self.session, bom_code="BOM000004", demand_quantity="5", requester="张三",
            project_no="P-01", project_name="测试项目", required_date="2026-09-01",
        )
        line = self.session.query(MrpRunItem).filter_by(material_code="MAT-A").one()
        with self.assertRaises(ValueError):
            update_mrp_item(self.session, line.id, planned_purchase_qty="9", adjustment_note="")
        update_mrp_item(self.session, line.id, planned_purchase_qty="9", adjustment_note="现场损耗预留")
        approved = approve_mrp_run(self.session, run.id, operator="PMC主管")
        self.assertEqual(approved.status, "已批准")

        requisition = create_purchase_requisition_from_mrp(self.session, run.id, operator="PMC主管")
        self.assertEqual(requisition.source_method, "MRP运算")
        self.assertEqual(requisition.requester, "张三")
        self.assertEqual(requisition.project_no, "P-01")
        items = self.session.query(PurchaseRequisitionItem).order_by(PurchaseRequisitionItem.material_code).all()
        self.assertEqual([(row.material_code, row.quantity) for row in items], [("MAT-A", "9"), ("MAT-B", "19")])
        self.assertEqual(self.session.get(MrpRun, run.id).status, "已生成请购单")
        self.assertEqual(self.session.query(PurchaseRequisition).count(), 1)

    def test_approval_is_blocked_when_terminal_material_is_missing_from_master(self):
        self.session.add(BomItem(bom_code="FG-01", parent_code="FG-01", child_code="UNKNOWN", quantity="1", unit="个", status="使用中"))
        self.session.commit()
        run = create_mrp_run(self.session, bom_code="FG-01", demand_quantity="1", requester="PMC")
        with self.assertRaisesRegex(ValueError, "主数据"):
            approve_mrp_run(self.session, run.id, operator="PMC")


if __name__ == "__main__":
    unittest.main()
