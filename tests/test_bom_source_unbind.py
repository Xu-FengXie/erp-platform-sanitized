import unittest
from contextlib import closing
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import sqlite3

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BomHeader, BomItem, DataSourceBinding, ProductionOrder
from app.main import ensure_default_source_bindings, refresh_desktop_draft_boms, next_kingdee_bom_code
from scripts.sync_draft_module_boms_preserve_multilevel import run_sync
from scripts.clear_bom_and_unbind_sources import clear_bom


class BomSourceUnbindTests(unittest.TestCase):
    def test_clearing_bom_does_not_restart_the_kingdee_number_sequence(self):
        with TemporaryDirectory() as directory:
            sequence = Path(directory) / "bom_number_sequence.json"
            sequence.write_text('{"last_number": 10}', encoding="utf-8")
            engine = create_engine("sqlite:///:memory:")
            Base.metadata.create_all(engine)
            with Session(engine) as session:
                self.assertEqual(next_kingdee_bom_code(session, sequence_path=sequence), "BOM000011")
            engine.dispose()

    def test_clear_archives_bom_and_preserves_orders_and_other_bindings(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.db"
            engine = create_engine(f"sqlite:///{path}")
            Base.metadata.create_all(engine)
            with Session(engine) as session:
                session.add_all([BomHeader(structure_code="ROOT"), BomItem(bom_code="ROOT", child_code="A"),
                    ProductionOrder(work_order_no="WO1"),
                    DataSourceBinding(source_key="bom_master", transfer_id="old-bom"),
                    DataSourceBinding(source_key="production_orders", transfer_id="keep")])
                session.commit()
            engine.dispose()
            backup_dir = Path(directory) / "backup"
            result = clear_bom(path, backup_dir)
            self.assertEqual(result["deleted"]["bom_headers"], 1)
            with closing(sqlite3.connect(path)) as current, closing(sqlite3.connect(backup_dir / "materials-before.db")) as saved:
                self.assertEqual(current.execute("SELECT count(*) FROM bom_headers").fetchone()[0], 0)
                self.assertEqual(saved.execute("SELECT count(*) FROM bom_headers").fetchone()[0], 1)
                self.assertEqual(current.execute("SELECT count(*) FROM production_orders").fetchone()[0], 1)
                self.assertEqual(current.execute("SELECT transfer_id FROM data_source_bindings WHERE source_key='production_orders'").fetchone()[0], "keep")
                self.assertEqual(current.execute("SELECT last_sync_status FROM data_source_bindings WHERE source_key='bom_master'").fetchone()[0], "已解绑")

    def test_explicitly_unbound_source_is_not_automatically_rebound(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(DataSourceBinding(source_key="bom_master", transfer_id="", last_sync_status="已解绑"))
            session.commit()
            registry = [{"id": "old-bom", "modules": ["bom"], "created_at": "2026-10-28"}]
            ensure_default_source_bindings(session, registry)
            self.assertEqual(session.get(DataSourceBinding, "bom_master").transfer_id, "")
            self.assertEqual(session.get(DataSourceBinding, "bom_master").last_sync_status, "已解绑")
        engine.dispose()

    def test_retired_desktop_entry_cannot_reload_old_files(self):
        with patch("scripts.sync_draft_module_boms_preserve_multilevel.run_sync") as sync:
            with self.assertRaises(HTTPException) as context:
                refresh_desktop_draft_boms(session=None)
            self.assertEqual(context.exception.status_code, 410)
            sync.assert_not_called()

    def test_standalone_sync_requires_an_explicit_directory(self):
        with (patch("scripts.sync_draft_module_boms_preserve_multilevel.init_db") as initialize,
              patch("scripts.sync_draft_module_boms_preserve_multilevel.load_draft_definitions", side_effect=AssertionError("Must not read desktop files"))):
            with self.assertRaisesRegex(ValueError, "指定"):
                run_sync()
            initialize.assert_not_called()
