from __future__ import annotations

import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import models as _models  # noqa: F401
from app.database import Base
from app.models import BomHeader, BomItem
from app.bom_versioning import clone_bom_version, current_bom_header


class BomVersionedMultilevelTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, future=True)()

        root = BomHeader(
            structure_code="FG-001",
            kingdee_bom_code="BOM-001",
            parent_name="Finished",
            version="001",
            approval_status="已批准",
            is_current=True,
        )
        module = BomHeader(
            structure_code="MOD-001",
            kingdee_bom_code="BOM-002",
            parent_name="Module",
            version="001",
            approval_status="已批准",
            is_current=True,
        )
        self.session.add_all([root, module])
        self.session.flush()
        self.session.add_all(
            [
                BomItem(
                    bom_header_id=root.id,
                    bom_code="FG-001",
                    version="001",
                    parent_code="FG-001",
                    child_code="MOD-001",
                    quantity="2",
                    level="1",
                    status="使用中",
                ),
                BomItem(
                    bom_header_id=module.id,
                    bom_code="MOD-001",
                    version="001",
                    parent_code="MOD-001",
                    child_code="MAT-001",
                    quantity="3",
                    level="1",
                    status="使用中",
                ),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_clone_creates_current_version_and_preserves_parent_child_relation(self):
        old = self.session.scalar(select(BomHeader).where(BomHeader.structure_code == "MOD-001"))
        new = clone_bom_version(self.session, old, operator="PMC", reason="规格变更")
        self.session.commit()

        self.assertEqual(new.version, "002")
        self.assertTrue(new.is_current)
        self.assertFalse(old.is_current)
        self.assertEqual(current_bom_header(self.session, "MOD-001").id, new.id)
        cloned_items = self.session.scalars(select(BomItem).where(BomItem.bom_header_id == new.id)).all()
        self.assertEqual(len(cloned_items), 1)
        self.assertEqual(cloned_items[0].child_code, "MAT-001")
        self.assertEqual(cloned_items[0].version, "002")

    def test_parent_bom_references_module_bom_without_flattening(self):
        root_item = self.session.scalar(
            select(BomItem).where(BomItem.bom_code == "FG-001", BomItem.child_code == "MOD-001")
        )
        module_header = current_bom_header(self.session, root_item.child_code)

        self.assertIsNotNone(module_header)
        self.assertEqual(root_item.quantity, "2")
        self.assertEqual(module_header.structure_code, "MOD-001")


if __name__ == "__main__":
    unittest.main()
