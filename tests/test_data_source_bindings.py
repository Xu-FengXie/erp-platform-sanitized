from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.importer import management_source_paths, material_source_path
from app.models import DataSourceBinding
from app.source_bindings import resolve_bound_transfer_path


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


class DataSourceBindingTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.temp_dir = TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.session.close()
        self.temp_dir.cleanup()

    def transfer(self, transfer_id: str, filename: str, modules: list[str]) -> dict[str, object]:
        path = self.root / filename
        path.write_bytes(b"source")
        return {
            "id": transfer_id,
            "name": filename,
            "source_name": filename,
            "converted_path": str(path),
            "modules": modules,
            "sheets": [],
        }

    def test_bound_transfer_path_uses_database_selection(self):
        chosen = self.transfer("chosen", "chosen.xlsx", ["material_source"])
        other = self.transfer("other", "other.xlsx", ["material_source"])
        self.session.add(DataSourceBinding(source_key="material_master", transfer_id="chosen"))
        self.session.commit()

        with patch("app.source_bindings.load_transfer_registry", return_value=[other, chosen]):
            path = resolve_bound_transfer_path(self.session, "material_master")

        self.assertEqual(path, Path(chosen["converted_path"]))

    def test_material_source_prefers_binding_over_automatic_match(self):
        chosen = self.transfer("chosen", "selected-material.xlsx", ["material_source"])
        self.session.add(DataSourceBinding(source_key="material_master", transfer_id="chosen"))
        self.session.commit()

        with (
            patch("app.source_bindings.load_transfer_registry", return_value=[chosen]),
            patch("app.importer.latest_transfer_path", return_value=self.root / "automatic.xlsx"),
        ):
            path = material_source_path(self.session)

        self.assertEqual(path, Path(chosen["converted_path"]))

    def test_management_role_uses_its_bound_transfer(self):
        chosen = self.transfer("stock-source", "selected-stock.xlsx", ["material_management"])
        self.session.add(DataSourceBinding(source_key="management_stock", transfer_id="stock-source"))
        self.session.commit()

        with (
            patch("app.source_bindings.load_transfer_registry", return_value=[chosen]),
            patch("app.importer.latest_transfer_path", return_value=None),
        ):
            sources = management_source_paths(self.session)

        self.assertEqual(sources["stock"][0], Path(chosen["converted_path"]))
        self.assertEqual(sources["stock"][1], "")


if __name__ == "__main__":
    unittest.main()
