from __future__ import annotations

import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import models as _models  # noqa: F401
from app.database import Base
from app.models import BomHeader, BomItem, Material, MrpRunItem, SupplyChainException
from app.mrp import create_mrp_run, create_multi_mrp_run, delete_mrp_run


class MrpDateProjectTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, future=True)()
        header = BomHeader(
            structure_code="FG-001", kingdee_bom_code="BOM-001", parent_name="设备",
            version="001", approval_status="已批准", is_current=True,
        )
        self.session.add(header)
        self.session.flush()
        self.session.add(BomItem(
            bom_header_id=header.id, bom_code="FG-001", version="001",
            parent_code="FG-001", child_code="MAT-001", quantity="2", level="1", status="使用中",
        ))
        self.session.add(Material(
            code="MAT-001", name="测试物料", spec="S-1", unit="个",
            category_prefix="CAT-001", normalized_name="测试物料", normalized_spec="S-1", normalized_brand="",
            stock_qty="1", allocated_qty="99", requested_qty="0", in_transit_qty="0", pending_inbound_qty="0",
        ))
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_project_and_date_are_saved_and_allocated_is_not_double_deducted(self):
        run = create_mrp_run(
            self.session, bom_code="FG-001", demand_quantity=2,
            requester="PMC", project_no="P-01", project_name="项目一", required_date="2020-01-01",
        )
        mrp_item = self.session.scalar(select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id))
        self.assertEqual(run.project_no, "P-01")
        self.assertEqual(run.required_date, "2020-01-01")
        self.assertEqual(mrp_item.shortage_qty, "3")
        self.assertEqual(mrp_item.result_status, "延期")
        self.assertEqual(mrp_item.project_name, "项目一")
        self.assertGreaterEqual(self.session.scalar(select(SupplyChainException.id).where(SupplyChainException.source_id == run.run_no)) or 0, 1)

    def test_multi_product_mrp_merges_same_terminal_material(self):
        second = BomHeader(
            structure_code="FG-002", kingdee_bom_code="BOM-002", parent_name="模块",
            version="001", approval_status="已批准", is_current=True,
        )
        self.session.add(second)
        self.session.flush()
        self.session.add(BomItem(
            bom_header_id=second.id, bom_code="FG-002", version="001",
            parent_code="FG-002", child_code="MAT-001", quantity="3", level="1", status="使用中",
        ))
        self.session.commit()
        run = create_multi_mrp_run(self.session, demands=[
            {"bom_code": "FG-001", "demand_quantity": "2", "project_name": "项目一"},
            {"bom_code": "FG-002", "demand_quantity": "1", "project_name": "项目二"},
        ])
        item = self.session.scalar(select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id))
        self.assertEqual(item.gross_requirement_qty, "7")
        self.assertEqual(item.project_name, "项目一、项目二")
        self.assertEqual(item.result_status, "缺料")

    def test_delete_mrp_run_removes_items_and_exceptions(self):
        run = create_mrp_run(self.session, bom_code="FG-001", demand_quantity="2")
        result = delete_mrp_run(self.session, run.id)
        self.assertEqual(result["run_no"], run.run_no)
        self.assertIsNone(self.session.get(_models.MrpRun, run.id))
        self.assertEqual(self.session.scalar(select(MrpRunItem.id).where(MrpRunItem.mrp_run_id == run.id)), None)
        self.assertEqual(self.session.scalar(select(SupplyChainException.id).where(SupplyChainException.source_id == run.run_no)), None)


if __name__ == "__main__":
    unittest.main()
