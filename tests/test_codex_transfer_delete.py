from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import delete_codex_transfer, list_codex_transfers
from app.models import DataSourceBinding


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


class CodexTransferDeleteTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.temp_dir = TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.original = self.root / "original.xlsx"
        self.converted = self.root / "converted.xlsx"
        self.original.write_bytes(b"original")
        self.converted.write_bytes(b"converted")
        self.transfer = {
            "id": "transfer-1",
            "name": "converted.xlsx",
            "source_path": str(self.original),
            "converted_path": str(self.converted),
            "modules": ["material_source"],
        }

    def tearDown(self):
        self.session.close()
        self.temp_dir.cleanup()

    def test_delete_removes_transfer_copy_and_registry_but_keeps_original(self):
        with (
            patch("app.main.load_codex_transfer_registry", return_value=[self.transfer]),
            patch("app.main.save_codex_transfer_registry") as save_registry,
        ):
            result = delete_codex_transfer("transfer-1", self.session)

        self.assertTrue(result["ok"])
        self.assertTrue(result["converted_file_deleted"])
        self.assertTrue(self.original.exists())
        self.assertFalse(self.converted.exists())
        save_registry.assert_called_once_with([])

    def test_delete_is_blocked_while_transfer_is_a_platform_data_source(self):
        self.session.add(
            DataSourceBinding(
                source_key="material_master",
                transfer_id="transfer-1",
                label="物料基础数据",
            )
        )
        self.session.commit()

        with (
            patch("app.main.load_codex_transfer_registry", return_value=[self.transfer]),
            patch("app.main.save_codex_transfer_registry") as save_registry,
            self.assertRaises(HTTPException) as raised,
        ):
            delete_codex_transfer("transfer-1", self.session)

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("物料基础数据", str(raised.exception.detail))
        self.assertTrue(self.converted.exists())
        save_registry.assert_not_called()

    def test_shared_converted_file_is_kept_for_remaining_registry_item(self):
        second = {**self.transfer, "id": "transfer-2"}

        with (
            patch("app.main.load_codex_transfer_registry", return_value=[self.transfer, second]),
            patch("app.main.save_codex_transfer_registry") as save_registry,
        ):
            result = delete_codex_transfer("transfer-1", self.session)

        self.assertFalse(result["converted_file_deleted"])
        self.assertTrue(self.converted.exists())
        save_registry.assert_called_once_with([second])

    def test_transfer_list_marks_files_used_by_platform_data_sources(self):
        self.session.add(
            DataSourceBinding(
                source_key="material_master",
                transfer_id="transfer-1",
                label="物料基础数据",
            )
        )
        self.session.commit()

        with patch("app.main.load_codex_transfer_registry", return_value=[self.transfer]):
            rows = list_codex_transfers("", self.session)

        self.assertEqual(rows[0]["source_binding_labels"], ["物料基础数据"])


if __name__ == "__main__":
    unittest.main()
