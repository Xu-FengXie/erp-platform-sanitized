from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    PurchaseRequisitionCreateRequest,
    PurchaseRequisitionLineRequest,
    create_purchase_requisition_record,
    resolved_admin_table_row_dicts,
    synchronize_all_material_dependencies,
)
from app.material_master import (
    resolve_bom_rows,
    resolve_material_management_detail_rows,
    synchronize_bom_rows,
    synchronize_material_management_detail_rows,
)
from app.models import (
    BomChangeRecord,
    BomItem,
    Material,
    MaterialManagementDetail,
    Project,
    PurchaseRequisitionChange,
    PurchaseRequisitionItem,
)


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def material(code: str, name: str, spec: str, brand: str = "主数据品牌", unit: str = "个") -> Material:
    return Material(
        code=code,
        name=name,
        spec=spec,
        brand=brand,
        unit=unit,
        category_prefix="1.TEST.1",
        normalized_name=name.casefold(),
        normalized_spec=spec.casefold(),
        normalized_brand=brand.casefold(),
    )


def bom_item(child_code: str, child_name: str = "来源子项", child_spec: str = "OLD-C") -> BomItem:
    return BomItem(
        bom_code="PARENT",
        bom_name="测试BOM",
        version="V1.0",
        parent_code="PARENT",
        parent_name="来源父项",
        parent_spec="OLD-P",
        parent_match_status="未核对",
        child_code=child_code,
        child_name=child_name,
        child_spec=child_spec,
        child_brand="来源品牌",
        child_match_status="未核对",
        quantity="2",
        unit="套",
        level="1",
        status="使用中",
    )


class MaterialMasterSourceTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all(
            [
                material("PARENT", "主数据父项", "MASTER-P"),
                material("CHILD", "主数据子项", "MASTER-C", brand="MASTER-BRAND", unit="件"),
                Project(
                    source_code="TEST-PROJECT",
                    project_code="TEST-PROJECT",
                    project_name="测试项目",
                    full_name="测试项目",
                    start_date="2026-01-01",
                    status="进行中",
                ),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_bom_live_resolution_uses_master_without_mutating_snapshot(self):
        stored = bom_item("CHILD")
        self.session.add(stored)
        self.session.commit()

        resolved = resolve_bom_rows(self.session, [stored])[0]

        self.assertEqual(resolved.parent_name, "主数据父项")
        self.assertEqual(resolved.parent_spec, "MASTER-P")
        self.assertEqual(resolved.child_name, "主数据子项")
        self.assertEqual(resolved.child_spec, "MASTER-C")
        self.assertEqual(resolved.child_brand, "MASTER-BRAND")
        self.assertEqual(resolved.unit, "套")
        self.assertEqual(resolved.parent_match_status, "已匹配")
        self.assertEqual(resolved.child_match_status, "已匹配")
        self.assertEqual(stored.child_name, "来源子项")
        self.assertEqual(stored.child_spec, "OLD-C")

    def test_unmatched_bom_row_keeps_source_snapshot_and_marks_review_status(self):
        stored = bom_item("UNKNOWN", child_name="待核对子项", child_spec="SOURCE-SPEC")
        self.session.add(stored)
        self.session.commit()

        resolved = resolve_bom_rows(self.session, [stored])[0]

        self.assertEqual(resolved.child_name, "待核对子项")
        self.assertEqual(resolved.child_spec, "SOURCE-SPEC")
        self.assertEqual(resolved.child_match_status, "未匹配")

    def test_persisted_bom_sync_updates_only_master_attributes(self):
        stored = bom_item("CHILD")
        self.session.add(stored)
        self.session.commit()

        result = synchronize_bom_rows(self.session, [stored])
        self.session.commit()

        self.assertEqual(result["updated_rows"], 1)
        self.assertEqual(stored.child_name, "主数据子项")
        self.assertEqual(stored.quantity, "2")
        self.assertEqual(stored.level, "1")
        self.assertEqual(stored.unit, "套")

    def test_missing_bom_source_unit_is_not_replaced_by_master_unit(self):
        stored = bom_item("CHILD")
        stored.unit = ""
        self.session.add(stored)
        self.session.commit()
        self.assertEqual(resolve_bom_rows(self.session, [stored])[0].unit, "")
        synchronize_bom_rows(self.session, [stored])
        self.assertEqual(stored.unit, "")

    def test_management_detail_live_and_persisted_resolution_use_master(self):
        detail = MaterialManagementDetail(
            source_type="库存",
            material_code="CHILD",
            material_name="来源名称",
            spec="SOURCE-SPEC",
            brand="来源品牌",
            unit="套",
            quantity="8",
            order_no="STOCK-01",
        )
        self.session.add(detail)
        self.session.commit()

        resolved = resolve_material_management_detail_rows(self.session, [detail])[0]
        self.assertEqual(resolved.material_name, "主数据子项")
        self.assertEqual(resolved.spec, "MASTER-C")
        self.assertEqual(resolved.brand, "MASTER-BRAND")
        self.assertEqual(resolved.unit, "件")
        self.assertEqual(detail.material_name, "来源名称")

        result = synchronize_material_management_detail_rows(self.session, [detail])
        self.session.commit()
        self.assertEqual(result["updated_rows"], 1)
        self.assertEqual(detail.material_name, "主数据子项")
        self.assertEqual(detail.quantity, "8")
        self.assertEqual(detail.order_no, "STOCK-01")

    def test_admin_rows_resolve_basic_attributes_before_persisted_sync(self):
        stored = bom_item("CHILD")
        self.session.add(stored)
        self.session.commit()
        columns = list(BomItem.__table__.columns.keys())

        row = resolved_admin_table_row_dicts(self.session, "bom_items", [stored], columns)[0]

        self.assertEqual(row["parent_name"], "主数据父项")
        self.assertEqual(row["child_name"], "主数据子项")
        self.assertEqual(row["child_spec"], "MASTER-C")
        self.assertEqual(stored.child_name, "来源子项")

    def test_full_sync_updates_snapshots_without_rewriting_audit_history(self):
        stored_bom = bom_item("CHILD")
        detail = MaterialManagementDetail(
            source_type="库存",
            material_code="CHILD",
            material_name="来源名称",
            spec="SOURCE-SPEC",
            brand="来源品牌",
            unit="套",
            quantity="8",
            order_no="STOCK-01",
        )
        history = BomChangeRecord(
            action_type="导入新增",
            bom_code="PARENT",
            parent_code="PARENT",
            parent_name="历史父项名称",
            child_code="CHILD",
            child_name="历史子项名称",
            quantity="2",
            unit="套",
        )
        self.session.add_all([stored_bom, detail, history])
        self.session.commit()
        requisition = create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                requester="测试人",
                project_no="TEST-PROJECT",
                items=[PurchaseRequisitionLineRequest(material_code="CHILD", quantity="5")],
            ),
        )
        master = self.session.query(Material).filter_by(code="CHILD").one()
        master.name = "同步后的子项"
        master.spec = "SYNC-SPEC"
        master.stock_qty = "10"
        self.session.commit()
        bom_history_count = self.session.query(BomChangeRecord).count()
        requisition_history_count = self.session.query(PurchaseRequisitionChange).count()

        result = synchronize_all_material_dependencies(self.session)
        item = self.session.query(PurchaseRequisitionItem).filter_by(requisition_id=requisition.id).one()

        self.assertEqual(result["bom"]["total_rows"], 1)
        self.assertEqual(result["purchase_requisition"]["total_rows"], 1)
        self.assertEqual(result["material_management_detail"]["total_rows"], 1)
        self.assertEqual(stored_bom.child_name, "同步后的子项")
        self.assertEqual(stored_bom.child_spec, "SYNC-SPEC")
        self.assertEqual(stored_bom.quantity, "2")
        self.assertEqual(detail.material_name, "同步后的子项")
        self.assertEqual(detail.quantity, "8")
        self.assertEqual(item.material_name, "同步后的子项")
        self.assertEqual(item.spec, "SYNC-SPEC")
        self.assertEqual(item.shortage_qty, "0")
        self.assertEqual(item.quantity, "5")
        self.assertEqual(self.session.query(BomChangeRecord).count(), bom_history_count)
        self.assertEqual(self.session.query(PurchaseRequisitionChange).count(), requisition_history_count)
        self.assertEqual(history.child_name, "历史子项名称")


if __name__ == "__main__":
    unittest.main()
