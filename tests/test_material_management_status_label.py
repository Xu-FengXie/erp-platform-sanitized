import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    MaterialManagementMarkRequest,
    MaterialManagementUpdateRequest,
    mark_material_management,
    update_material_management_item,
)
from app.models import Material, ModificationRecord


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def add_material(session):
    material = Material(
        code="1.MEC.1.01.001",
        name="测试物料",
        category_prefix="1.MEC.1.01",
        normalized_name="测试物料",
        normalized_spec="",
        normalized_brand="",
        stock_qty="2",
    )
    session.add(material)
    session.commit()
    return material


class MaterialManagementStatusLabelTests(unittest.TestCase):
    def test_edit_can_set_and_clear_manual_status_label(self):
        session = make_session()
        material = add_material(session)

        updated = update_material_management_item(
            material.code,
            MaterialManagementUpdateRequest(management_mark="重点关注"),
            session,
        )

        self.assertEqual(updated["management_mark"], "重点关注")
        self.assertIn("重点关注", updated["management_statuses"])
        self.assertIn("库存", updated["management_statuses"])
        self.assertEqual(session.scalar(select(Material).where(Material.code == material.code)).management_mark, "重点关注")
        self.assertEqual(len(session.scalars(select(ModificationRecord)).all()), 1)

        cleared = update_material_management_item(
            material.code,
            MaterialManagementUpdateRequest(management_mark=""),
            session,
        )

        self.assertEqual(cleared["management_mark"], "")
        self.assertNotIn("重点关注", cleared["management_statuses"])
        self.assertIn("库存", cleared["management_statuses"])

    def test_status_label_rejects_more_than_forty_characters(self):
        session = make_session()
        material = add_material(session)

        with self.assertRaises(HTTPException) as raised:
            update_material_management_item(
                material.code,
                MaterialManagementUpdateRequest(management_mark="标" * 41),
                session,
            )
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, "状态标签不能超过 40 个字符")

    def test_auxiliary_manual_label_becomes_the_real_auxiliary_flag(self):
        session = make_session()
        material = add_material(session)

        updated = update_material_management_item(
            material.code,
            MaterialManagementUpdateRequest(management_mark="辅料"),
            session,
        )

        self.assertEqual(updated["is_auxiliary"], "是")
        self.assertEqual(updated["management_mark"], "")
        self.assertIn("辅料", updated["management_statuses"])

        removed = update_material_management_item(
            material.code,
            MaterialManagementUpdateRequest(is_auxiliary="否"),
            session,
        )
        self.assertEqual(removed["is_auxiliary"], "否")
        self.assertNotIn("辅料", removed["management_statuses"])

        quick_marked = mark_material_management(
            material.code,
            MaterialManagementMarkRequest(mark="辅料"),
            session,
        )
        self.assertEqual(quick_marked["is_auxiliary"], "是")
        self.assertEqual(quick_marked["management_mark"], "")


if __name__ == "__main__":
    unittest.main()
