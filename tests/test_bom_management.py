from __future__ import annotations

import unittest
import zipfile

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    BomChildCreateRequest,
    BomCreateRequest,
    create_bom_header,
    delete_bom_header,
    export_multilevel_bom,
    export_terminal_bom_summary,
)
from app.models import BomChangeRecord, BomHeader, BomItem, Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def material(code: str, name: str = "测试物料", spec: str = "SPEC-1") -> Material:
    return Material(
        code=code,
        name=name,
        spec=spec,
        brand="测试品牌",
        unit="个",
        category_prefix="1.TEST.1",
        normalized_name=name.casefold(),
        normalized_spec=spec.casefold(),
        normalized_brand="测试品牌",
    )


class BomManagementTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(material("MAT-001"))
        self.session.add(
            BomHeader(
                structure_code="MOD-001",
                bom_name="已有模块",
                parent_name="已有模块",
                parent_spec="MOD-SPEC",
                unit="个",
                approval_status="已批准",
                is_current=True,
            )
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_create_bom_accepts_material_bom_and_incomplete_new_material(self):
        result = create_bom_header(
            self.session,
            BomCreateRequest(
                structure_code="FG-001",
                parent_name="测试成品",
                parent_spec="FG-SPEC",
                unit="台",
                children=[
                    BomChildCreateRequest(child_type="material", child_code=" MAT-001 ", quantity="2"),
                    BomChildCreateRequest(child_type="bom", child_code="MOD-001", quantity="1"),
                    BomChildCreateRequest(child_type="new", child_name="待补充物料", quantity="3"),
                ],
            ),
        )

        header = self.session.get(BomHeader, result["id"])
        items = self.session.scalars(select(BomItem).where(BomItem.bom_header_id == header.id).order_by(BomItem.position)).all()
        self.assertEqual(header.approval_status, "待审批")
        self.assertEqual(header.use_status, "未使用")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].child_code, "MAT-001")
        self.assertEqual(items[0].child_name, "测试物料")
        self.assertEqual(items[0].child_match_status, "已匹配")
        self.assertEqual(items[1].child_match_status, "BOM模块")
        self.assertEqual(items[2].child_name, "待补充物料")
        self.assertEqual(items[2].child_match_status, "待维护")
        self.assertIn("物料代码缺失", items[2].remark)

    def test_create_bom_rejects_unknown_existing_types(self):
        with self.assertRaisesRegex(ValueError, "物料代码未在物料基础数据库中找到"):
            create_bom_header(
                self.session,
                BomCreateRequest(
                    structure_code="FG-002",
                    parent_name="测试成品",
                    children=[BomChildCreateRequest(child_type="material", child_code="UNKNOWN", quantity="1")],
                ),
            )
        with self.assertRaisesRegex(ValueError, "BOM代码未找到"):
            create_bom_header(
                self.session,
                BomCreateRequest(
                    structure_code="FG-003",
                    parent_name="测试成品",
                    children=[BomChildCreateRequest(child_type="bom", child_code="MOD-404", quantity="1")],
                ),
            )

    def test_create_bom_rejects_duplicate_children_at_the_same_level(self):
        with self.assertRaisesRegex(ValueError, "同一层级子物料代码重复"):
            create_bom_header(
                self.session,
                BomCreateRequest(
                    structure_code="FG-DUPLICATE",
                    parent_name="重复子件测试BOM",
                    children=[
                        BomChildCreateRequest(child_type="material", child_code="MAT-001", quantity="1"),
                        BomChildCreateRequest(child_type="material", child_code="MAT-001", quantity="2"),
                    ],
                ),
            )

    def test_delete_bom_is_soft_delete_and_records_change(self):
        result = create_bom_header(
            self.session,
            BomCreateRequest(
                structure_code="FG-004",
                parent_name="待删除成品",
                children=[BomChildCreateRequest(child_type="new", child_name="待维护物料", quantity="1")],
            ),
        )
        deleted = delete_bom_header(self.session, result["id"])
        header = self.session.get(BomHeader, result["id"])
        item = self.session.scalar(select(BomItem).where(BomItem.bom_header_id == header.id))
        record = self.session.scalar(
            select(BomChangeRecord).where(
                BomChangeRecord.bom_header_id == header.id,
                BomChangeRecord.action_type == "整张BOM删除",
            )
        )
        self.assertEqual(deleted["approval_status"], "已删除")
        self.assertFalse(header.is_current)
        self.assertEqual(header.use_status, "已禁用")
        self.assertEqual(item.status, "已禁用")
        self.assertIsNotNone(record)
        self.assertEqual(record.action_type, "整张BOM删除")

    def test_delete_bom_rejects_header_referenced_by_parent_bom(self):
        module = self.session.scalar(select(BomHeader).where(BomHeader.structure_code == "MOD-001"))
        parent = BomHeader(
            structure_code="FG-005",
            parent_name="父级成品",
            approval_status="待审批",
            is_current=True,
        )
        self.session.add(parent)
        self.session.flush()
        self.session.add(
            BomItem(
                bom_header_id=parent.id,
                bom_code="FG-005",
                bom_name="父级成品",
                parent_code="FG-005",
                parent_name="父级成品",
                child_code=module.structure_code,
                child_name="已有模块",
                quantity="1",
                unit="个",
                level="1",
                status="使用中",
            )
        )
        self.session.commit()

        with self.assertRaisesRegex(ValueError, "已被上级BOM FG-005（父级成品） 引用"):
            delete_bom_header(self.session, module.id)

    def test_current_bom_exports_include_pending_boms(self):
        create_bom_header(
            self.session,
            BomCreateRequest(
                structure_code="FG-EXPORT",
                parent_name="待审批导出成品",
                children=[BomChildCreateRequest(child_type="new", child_name="待维护子项", quantity="1")],
            ),
        )

        multilevel = export_multilevel_bom("FG-EXPORT", self.session)
        terminal = export_terminal_bom_summary("FG-EXPORT", "", self.session)
        self.assertEqual(multilevel.media_type, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(terminal.media_type, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def test_multilevel_export_contains_complete_xlsx_and_content_length(self):
        create_bom_header(
            self.session,
            BomCreateRequest(
                structure_code="FG-EXPORT",
                parent_name="待审批导出成品",
                children=[BomChildCreateRequest(child_type="new", child_name="待维护子项", quantity="1")],
            ),
        )
        response = export_multilevel_bom("FG-EXPORT", self.session)
        body = response.body
        self.assertTrue(body.startswith(b"PK"))
        self.assertEqual(response.headers["content-length"], str(len(body)))
        with zipfile.ZipFile(__import__("io").BytesIO(body)) as workbook:
            self.assertIsNone(workbook.testzip())


if __name__ == "__main__":
    unittest.main()
