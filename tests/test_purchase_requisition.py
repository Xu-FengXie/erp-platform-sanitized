from __future__ import annotations

import unittest

from fastapi import HTTPException

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    PurchaseRequisitionCreateRequest,
    PurchaseRequisitionLineRequest,
    create_purchase_requisition_record,
    purchase_requisition_export_rows,
    purchase_requisition_summary,
    purchase_requisition_to_dict,
)
from app.models import Material, Project, PurchaseRequisition, PurchaseRequisitionItem


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def material(code: str, **overrides) -> Material:
    values = {
        "code": code,
        "name": "精密安装座",
        "spec": "BASE-01",
        "brand": "米思米",
        "product_desc": "铝合金精密安装座",
        "product_name": "Precision mounting base",
        "brand_en": "MISUMI",
        "product_desc_en": "Aluminum precision mounting base",
        "material_attr": "外购",
        "unit": "个",
        "material_status": "使用中",
        "review_status": "正常",
        "requested_qty": "1",
        "in_transit_qty": "2",
        "pending_inbound_qty": "1",
        "stock_qty": "10",
        "allocated_qty": "3",
        "moq_qty": "5",
        "safety_stock_qty": "2",
        "category_prefix": "1.MEC.1.01",
        "category_full_name": "原材料_机械类_安装座",
        "serial_number": 1,
        "serial_width": 3,
        "normalized_name": "精密安装座",
        "normalized_spec": "base01",
        "normalized_brand": "米思米",
    }
    values.update(overrides)
    return Material(**values)


class PurchaseRequisitionTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all([
            material("1.MEC.1.01.001"),
            Project(
                source_code="DEMO1000001",
                project_code="DEMO1000001",
                project_name="样例设备",
                full_name="样例设备",
                start_date="2026-01-01",
                status="进行中",
            ),
            Project(
                source_code="CLOSED",
                project_code="DR-CLOSED",
                project_name="已结项设备",
                full_name="已结项设备",
                start_date="2024-01-01",
                completion_date="2026-06-30",
                status="已结项",
            ),
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_create_requisition_uses_material_master_and_calculates_supply_gap(self):
        payload = PurchaseRequisitionCreateRequest(
            requester="张三",
            department="PMC",
            project_no="DEMO1000001",
            project_name="样例设备",
            required_date="2026-08-01",
            priority="紧急",
            purpose="设备装配",
            items=[
                PurchaseRequisitionLineRequest(
                    material_code="1.MEC.1.01.001",
                    quantity="20",
                )
            ],
        )

        requisition = create_purchase_requisition_record(self.session, payload)
        data = purchase_requisition_to_dict(self.session, requisition, include_items=True)
        line = data["items"][0]

        self.assertTrue(data["request_no"].startswith("PR-"))
        self.assertEqual(line["material_name"], "精密安装座")
        self.assertEqual(line["spec"], "BASE-01")
        self.assertEqual(line["available_qty"], "7")
        self.assertEqual(line["supply_qty"], "10")
        self.assertEqual(line["shortage_qty"], "10")
        self.assertEqual(line["material_match_status"], "已匹配")
        self.assertIn(line["risk_level"], {"中", "高"})

    def test_closed_project_is_allowed_and_automatically_marks_stock_preparation(self):
        requisition = create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                requester="张三",
                project_no="DR-CLOSED",
                remark="无",
                items=[PurchaseRequisitionLineRequest(material_code="1.MEC.1.01.001", quantity="1")],
            ),
        )

        self.assertEqual(requisition.project_name, "已结项设备")
        self.assertEqual(requisition.remark, "生产备料")

    def test_missing_material_is_high_risk(self):
        payload = PurchaseRequisitionCreateRequest(
            requester="李四",
            project_no="DEMO1000001",
            items=[
                PurchaseRequisitionLineRequest(material_code="NOT-FOUND", material_name="待建物料", quantity="2"),
            ],
        )

        requisition = create_purchase_requisition_record(self.session, payload)
        data = purchase_requisition_to_dict(self.session, requisition, include_items=True)

        self.assertEqual(data["items"][0]["risk_level"], "高")
        self.assertEqual(data["items"][0]["material_match_status"], "未匹配")

    def test_disabled_material_cannot_create_new_purchase(self):
        self.session.add(material("1.MEC.1.01.002", material_status="已禁用"))
        self.session.commit()
        with self.assertRaises(HTTPException) as exc:
            create_purchase_requisition_record(self.session, PurchaseRequisitionCreateRequest(
                requester="李四", project_no="DEMO1000001", items=[
                    PurchaseRequisitionLineRequest(material_code="1.MEC.1.01.002", quantity="1"),
                ]))
        self.assertEqual(exc.exception.status_code, 400)
        self.assertIn("已禁用", exc.exception.detail)

    def test_summary_counts_requests_lines_shortages_and_unmatched(self):
        create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                requester="王五",
                project_no="DEMO1000001",
                items=[
                    PurchaseRequisitionLineRequest(material_code="1.MEC.1.01.001", quantity="20"),
                    PurchaseRequisitionLineRequest(material_code="UNKNOWN", material_name="未知物料", quantity="1"),
                ],
            ),
        )

        summary = purchase_requisition_summary(self.session)

        self.assertEqual(summary["request_count"], 1)
        self.assertEqual(summary["draft_count"], 1)
        self.assertEqual(summary["line_count"], 2)
        self.assertEqual(summary["shortage_count"], 1)
        self.assertEqual(summary["unmatched_count"], 1)
        self.assertEqual(self.session.query(PurchaseRequisition).count(), 1)
        self.assertEqual(self.session.query(PurchaseRequisitionItem).count(), 2)

    def test_existing_requisition_reads_latest_material_master_attributes(self):
        requisition = create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                requester="赵六",
                project_no="DEMO1000001",
                items=[PurchaseRequisitionLineRequest(material_code="1.MEC.1.01.001", quantity="20")],
            ),
        )
        master = self.session.query(Material).filter_by(code="1.MEC.1.01.001").one()
        master.name = "更新后的安装座"
        master.spec = "BASE-NEW"
        master.brand = "新品牌"
        master.product_desc = "更新后的产品描述"
        master.stock_qty = "30"
        master.in_transit_qty = "0"
        master.pending_inbound_qty = "0"
        master.allocated_qty = "0"
        self.session.commit()

        detail = purchase_requisition_to_dict(self.session, requisition, include_items=True)
        line = detail["items"][0]
        export_row = purchase_requisition_export_rows(self.session, requisition)[0]
        summary = purchase_requisition_summary(self.session)

        self.assertEqual(line["material_name"], "更新后的安装座")
        self.assertEqual(line["spec"], "BASE-NEW")
        self.assertEqual(line["brand"], "新品牌")
        self.assertEqual(line["product_desc"], "更新后的产品描述")
        self.assertEqual(line["stock_qty"], "30")
        self.assertEqual(line["shortage_qty"], "0")
        self.assertEqual(export_row["name"], "更新后的安装座")
        self.assertEqual(export_row["spec"], "BASE-NEW")
        self.assertEqual(summary["shortage_count"], 0)

    def test_unmatched_requisition_keeps_source_attributes(self):
        requisition = create_purchase_requisition_record(
            self.session,
            PurchaseRequisitionCreateRequest(
                requester="赵六",
                project_no="DEMO1000001",
                items=[
                    PurchaseRequisitionLineRequest(
                        material_code="UNKNOWN",
                        material_name="来源物料名",
                        spec="SOURCE-SPEC",
                        brand="来源品牌",
                        quantity="2",
                    )
                ],
            ),
        )

        line = purchase_requisition_to_dict(self.session, requisition, include_items=True)["items"][0]

        self.assertEqual(line["material_name"], "来源物料名")
        self.assertEqual(line["spec"], "SOURCE-SPEC")
        self.assertEqual(line["brand"], "来源品牌")
        self.assertEqual(line["material_match_status"], "未匹配")


if __name__ == "__main__":
    unittest.main()
