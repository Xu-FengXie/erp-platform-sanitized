from __future__ import annotations

from pathlib import Path
import shutil
import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import BomHeaderDraft, BomImportDefinition
from app.models import BomHeader, BomItem
from scripts.sync_draft_module_boms_preserve_multilevel import (
    consolidate_safe_definitions,
    sync_draft_module_boms,
    write_sync_report,
)


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, future=True)()


def definition(code: str, source_file: str, source_sheet: str, children: list[tuple[str, str, str]]):
    header = BomHeaderDraft(
        structure_code=code,
        parent_name=f"{code}模块",
        parent_spec=f"{code}-SPEC",
        source_file=source_file,
        source_sheet=source_sheet,
        source_format="草稿模块BOM",
    )
    items = [
        BomItem(
            bom_code=code,
            parent_code=code,
            parent_name=header.parent_name,
            parent_spec=header.parent_spec,
            child_code=child,
            quantity=quantity,
            level="1",
            remark=remark,
            source_file=source_file,
            source_sheet=source_sheet,
        )
        for child, quantity, remark in children
    ]
    return BomImportDefinition(header=header, items=items)


class SafeDraftModuleBomSyncTests(unittest.TestCase):
    def tearDown(self):
        self.session.close() if hasattr(self, "session") else None

    def test_existing_parent_and_module_reference_are_preserved_while_module_rows_refresh(self):
        self.session = make_session()
        module = BomHeader(
            bom_category="finished",
            structure_code="MOD-001",
            parent_name="旧模块",
            parent_spec="OLD",
            source_file="old.xlsx",
            source_sheet="模块",
            source_format="草稿模块BOM",
            is_current=True,
            approval_status="待审批",
        )
        parent = BomHeader(
            structure_code="FG-001",
            parent_name="成品",
            is_current=True,
            approval_status="已批准",
            source_format="手动BOM",
        )
        self.session.add_all([module, parent])
        self.session.flush()
        old_module_row = BomItem(
            bom_header_id=module.id,
            bom_code="MOD-001",
            parent_code="MOD-001",
            child_code="OLD-MAT",
            quantity="1",
            level="1",
        )
        parent_ref = BomItem(
            bom_header_id=parent.id,
            bom_code="FG-001",
            parent_code="FG-001",
            child_code="MOD-001",
            quantity="2",
            level="1",
        )
        self.session.add_all([old_module_row, parent_ref])
        self.session.commit()

        result = sync_draft_module_boms(
            self.session,
            [definition("MOD-001", "new.xlsx", "模块", [("NEW-MAT", "3", "更新")])],
        )

        self.assertEqual(result["updated_boms"], 1)
        self.assertEqual(result["added_boms"], 0)
        refreshed = self.session.scalars(
            select(BomItem).where(BomItem.bom_header_id == module.id)
        ).all()
        self.assertEqual([(row.child_code, row.quantity, row.remark) for row in refreshed], [("NEW-MAT", "3", "更新")])
        retained_ref = self.session.get(BomItem, parent_ref.id)
        self.assertIsNotNone(retained_ref)
        self.assertEqual(retained_ref.child_code, "MOD-001")
        self.assertEqual(retained_ref.quantity, "2")
        self.assertEqual(self.session.get(BomHeader, module.id).bom_category, "finished")

    def test_missing_module_is_added_without_touching_existing_multilevel_bom(self):
        self.session = make_session()
        parent = BomHeader(
            structure_code="FG-001",
            parent_name="成品",
            is_current=True,
            approval_status="已批准",
            source_format="手动BOM",
        )
        child_module = BomHeader(
            structure_code="OLD-MOD",
            parent_name="旧模块",
            is_current=True,
            approval_status="已批准",
            source_format="手动BOM",
        )
        self.session.add_all([parent, child_module])
        self.session.flush()
        parent_row = BomItem(
            bom_header_id=parent.id,
            bom_code="FG-001",
            parent_code="FG-001",
            child_code="OLD-MOD",
            quantity="1",
            level="1",
        )
        child_row = BomItem(
            bom_header_id=child_module.id,
            bom_code="OLD-MOD",
            parent_code="OLD-MOD",
            child_code="MAT-001",
            quantity="4",
            level="1",
        )
        self.session.add_all([parent_row, child_row])
        self.session.commit()

        result = sync_draft_module_boms(
            self.session,
            [definition("NEW-MOD", "draft.xlsx", "模块", [("MAT-002", "2", "")])],
        )

        self.assertEqual(result["added_boms"], 1)
        self.assertIsNotNone(self.session.scalar(select(BomHeader).where(BomHeader.structure_code == "NEW-MOD")))
        self.assertIsNotNone(self.session.get(BomItem, parent_row.id))
        self.assertIsNotNone(self.session.get(BomItem, child_row.id))

    def test_manual_bom_with_same_code_is_protected(self):
        self.session = make_session()
        manual = BomHeader(
            structure_code="MOD-SAME",
            parent_name="人工BOM",
            is_current=True,
            approval_status="待审批",
            source_type="手动新增",
            source_format="手动BOM",
            source_file="BOM页面手动新增",
        )
        self.session.add(manual)
        self.session.flush()
        row = BomItem(
            bom_header_id=manual.id,
            bom_code="MOD-SAME",
            parent_code="MOD-SAME",
            child_code="MANUAL-MAT",
            quantity="9",
            level="1",
        )
        self.session.add(row)
        self.session.commit()

        result = sync_draft_module_boms(
            self.session,
            [definition("MOD-SAME", "draft.xlsx", "模块", [("DRAFT-MAT", "1", "")])],
        )

        self.assertEqual(result["skipped_boms"], 1)
        retained = self.session.scalars(select(BomItem).where(BomItem.bom_header_id == manual.id)).all()
        self.assertEqual([(item.child_code, item.quantity) for item in retained], [("MANUAL-MAT", "9")])

    def test_composed_draft_header_is_protected_from_single_level_refresh(self):
        self.session = make_session()
        module = BomHeader(
            structure_code="MOD-COMPOSED",
            parent_name="已组合模块",
            is_current=True,
            approval_status="待审批",
            source_type="手动导入",
            source_format="草稿模块BOM",
            source_file="old.xlsx",
        )
        child = BomHeader(
            structure_code="MOD-CHILD",
            parent_name="子模块",
            is_current=True,
            approval_status="待审批",
            source_format="手动BOM",
        )
        self.session.add_all([module, child])
        self.session.flush()
        composed_row = BomItem(
            bom_header_id=module.id,
            bom_code="MOD-COMPOSED",
            parent_code="MOD-COMPOSED",
            child_code="MOD-CHILD",
            quantity="1",
            level="1",
        )
        self.session.add(composed_row)
        self.session.commit()

        result = sync_draft_module_boms(
            self.session,
            [definition("MOD-COMPOSED", "draft.xlsx", "模块", [("NEW-MAT", "2", "不应覆盖")])],
        )

        self.assertEqual(result["skipped_boms"], 1)
        retained = self.session.scalars(
            select(BomItem).where(BomItem.bom_header_id == module.id)
        ).all()
        self.assertEqual([(item.child_code, item.quantity) for item in retained], [("MOD-CHILD", "1")])

    def test_duplicate_definition_merges_remarks_but_rejects_quantity_conflict(self):
        first = definition("MOD-001", "a.xlsx", "模块", [("MAT-001", "1", "通用")])
        second = definition("MOD-001", "b.xlsx", "模块", [("MAT-001", "1", "升级")])
        prepared, conflicts = consolidate_safe_definitions([first, second])
        self.assertEqual(conflicts, [])
        self.assertEqual(prepared[0].items[0].remark, "通用；升级")

        conflicting = definition("MOD-001", "c.xlsx", "模块", [("MAT-001", "2", "")])
        prepared, conflicts = consolidate_safe_definitions([first, conflicting])
        self.assertEqual(prepared, [])
        self.assertEqual(conflicts[0]["structure_code"], "MOD-001")

    def test_invalid_refresh_rolls_back_module_rows(self):
        self.session = make_session()
        module = BomHeader(
            structure_code="MOD-001",
            parent_name="模块",
            is_current=True,
            approval_status="待审批",
            source_format="草稿模块BOM",
        )
        self.session.add(module)
        self.session.flush()
        old_row = BomItem(
            bom_header_id=module.id,
            bom_code="MOD-001",
            parent_code="MOD-001",
            child_code="OLD-MAT",
            quantity="1",
            level="1",
        )
        self.session.add(old_row)
        self.session.commit()

        with self.assertRaisesRegex(ValueError, "循环引用"):
            sync_draft_module_boms(
                self.session,
                [definition("MOD-001", "draft.xlsx", "模块", [("MOD-001", "1", "非法")])],
            )

        rows = self.session.scalars(select(BomItem).where(BomItem.bom_header_id == module.id)).all()
        self.assertEqual([(row.child_code, row.quantity) for row in rows], [("OLD-MAT", "1")])

    def test_sync_report_contains_its_own_path(self):
        folder = Path(__file__).resolve().parent / ".tmp" / "sync-report"
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        target = folder / "sync.json"
        report = write_sync_report({"updated_boms": 1}, target)
        self.assertEqual(report["report_path"], str(target))
        self.assertEqual(__import__("json").loads(target.read_text(encoding="utf-8"))["report_path"], str(target))


if __name__ == "__main__":
    unittest.main()
