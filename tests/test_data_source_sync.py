from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    DataSourceBindingRequest,
    ensure_default_source_bindings,
    refresh_bound_transfer_if_stale,
    refresh_codex_transfer,
    set_data_source_binding,
    startup,
    sync_bound_data_sources,
)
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


class DataSourceSyncTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.temp_dir = TemporaryDirectory()
        self.source = Path(self.temp_dir.name) / "source.xlsx"
        self.source.write_bytes(b"source")

    def tearDown(self):
        self.session.close()
        self.temp_dir.cleanup()

    def add_binding(self, source_key: str, transfer_id: str = "transfer-1") -> DataSourceBinding:
        binding = DataSourceBinding(source_key=source_key, transfer_id=transfer_id)
        self.session.add(binding)
        self.session.commit()
        return binding

    def test_material_source_sync_updates_binding_status(self):
        self.add_binding("material_master")

        with (
            patch("app.main.resolve_bound_transfer_path", return_value=self.source),
            patch("app.main.refresh_material_master_data", return_value={"added_materials": 2, "updated_materials": 3}) as refresh_master,
            patch("app.main.synchronize_all_material_dependencies", return_value={"bom": {"updated_rows": 0}}),
        ):
            result = sync_bound_data_sources(self.session, {"material_master"})

        refresh_master.assert_called_once_with(self.session, self.source)
        binding = self.session.get(DataSourceBinding, "material_master")
        self.assertEqual(result["failed_count"], 0)
        self.assertEqual(binding.last_sync_status, "成功")
        self.assertIsNotNone(binding.last_synced_at)

    def test_material_dependency_sync_refreshes_purchase_request_template_cache(self):
        with (
            patch("app.main.synchronize_bom_rows", return_value={"updated_rows": 0}),
            patch("app.main.synchronize_purchase_requisition_items", return_value={"updated_rows": 0}),
            patch("app.main.synchronize_material_management_detail_rows", return_value={"updated_rows": 0}),
            patch("app.main.synchronize_demand_material_items", return_value={"updated_rows": 0}),
            patch("app.main.ensure_live_purchase_request_template", return_value=self.source) as refresh_template,
        ):
            from app.main import synchronize_all_material_dependencies

            result = synchronize_all_material_dependencies(self.session)

        refresh_template.assert_called_once_with(self.session)
        self.assertEqual(result["purchase_request_template"]["status"], "已同步")

    def test_material_management_sources_are_refreshed_once_as_a_group(self):
        self.add_binding("management_stock")
        self.add_binding("management_in_transit")

        with (
            patch("app.main.refresh_material_management_data", return_value={"materials": 10}) as refresh_management,
            patch("app.main.synchronize_all_material_dependencies", return_value={}),
        ):
            result = sync_bound_data_sources(
                self.session,
                {"management_stock", "management_in_transit"},
            )

        refresh_management.assert_called_once_with(self.session)
        self.assertEqual(result["success"], 2)
        self.assertEqual(self.session.get(DataSourceBinding, "management_stock").last_sync_status, "成功")
        self.assertEqual(self.session.get(DataSourceBinding, "management_in_transit").last_sync_status, "成功")

    def test_material_brand_source_refreshes_brand_database(self):
        self.add_binding("material_brand")

        with patch("app.main.resolve_bound_transfer_path", return_value=self.source), patch(
            "app.main.refresh_material_brands",
            return_value={"brands": 254},
        ) as refresh_brands:
            result = sync_bound_data_sources(self.session, {"material_brand"})

        refresh_brands.assert_called_once_with(self.session, self.source)
        self.assertEqual(result["failed_count"], 0)
        self.assertEqual(result["groups"]["material_brand"]["result"]["brands"], 254)

    def test_stale_bound_transfer_is_rebuilt_from_newer_source_file(self):
        self.add_binding("project_master", "transfer-1")
        transfer = {
            "id": "transfer-1",
            "source_path": str(self.source),
            "converted_path": str(self.source),
            "size": 1,
            "source_mtime_ns": 1,
        }
        with (
            patch("app.main.load_codex_transfer_registry", return_value=[transfer]),
            patch("app.main.refresh_codex_transfer_file", return_value={**transfer, "size": self.source.stat().st_size}) as refresh,
            patch("app.main.save_codex_transfer_registry") as save,
        ):
            result = refresh_bound_transfer_if_stale(self.session, "project_master")

        refresh.assert_called_once_with(transfer)
        save.assert_called_once()
        self.assertEqual(result["id"], "transfer-1")

    def test_changing_binding_validates_module_and_syncs_immediately(self):
        transfer = {
            "id": "material-file",
            "name": "物料.xlsx",
            "source_name": "物料.xlsx",
            "converted_path": str(self.source),
            "modules": ["material_source"],
            "sheets": [{"name": "物料"}],
        }
        with (
            patch("app.main.load_codex_transfer_registry", return_value=[transfer]),
            patch("app.main.sync_bound_data_sources", return_value={"success": 1, "failed_count": 0}) as sync_sources,
        ):
            result = set_data_source_binding(
                "material_master",
                DataSourceBindingRequest(transfer_id="material-file", sync_now=True),
                self.session,
            )

        sync_sources.assert_called_once_with(self.session, {"material_master"})
        self.assertEqual(self.session.get(DataSourceBinding, "material_master").transfer_id, "material-file")
        self.assertEqual(result["binding"]["source_key"], "material_master")

    def test_refreshing_transfer_runs_database_sync_for_bound_roles(self):
        self.add_binding("material_master", "material-file")
        transfer = {
            "id": "material-file",
            "name": "物料.xlsx",
            "source_path": str(self.source),
            "converted_path": str(self.source),
            "modules": ["material_source"],
        }
        with (
            patch("app.main.load_codex_transfer_registry", return_value=[transfer]),
            patch("app.main.refresh_codex_transfer_file", return_value=transfer),
            patch("app.main.save_codex_transfer_registry"),
            patch("app.main.ensure_default_source_bindings"),
            patch("app.main.sync_bound_data_sources", return_value={"success": 1, "failed_count": 0}) as sync_sources,
        ):
            result = refresh_codex_transfer("material-file", self.session)

        sync_sources.assert_called_once_with(self.session, {"material_master"})
        self.assertEqual(result["database_sync"]["failed_count"], 0)

    def test_readonly_share_startup_does_not_write_database(self):
        with (
            patch.dict("app.main.os.environ", {"MATERIAL_SHARE_READONLY": "1"}),
            patch("app.main.refresh_network_time_offset"),
            patch("app.main.init_db"),
            patch("app.main.start_offline_translation_warmup") as warmup_translation,
            patch("app.main.ensure_default_source_bindings") as ensure_bindings,
            patch("app.main.ensure_imported") as ensure_imported,
            patch("app.main.normalize_material_management_auxiliary_marks") as normalize_marks,
            patch("app.main.synchronize_all_material_dependencies") as synchronize_dependencies,
        ):
            startup()

        ensure_bindings.assert_not_called()
        ensure_imported.assert_not_called()
        normalize_marks.assert_not_called()
        synchronize_dependencies.assert_not_called()
        warmup_translation.assert_not_called()

    def test_default_detection_fills_an_existing_empty_binding(self):
        self.add_binding("management_aging", "")

        with patch(
            "app.main.inferred_source_transfer_ids",
            return_value={"management_aging": "aging-file"},
        ):
            ensure_default_source_bindings(self.session, [])

        binding = self.session.get(DataSourceBinding, "management_aging")
        self.assertEqual(binding.transfer_id, "aging-file")


if __name__ == "__main__":
    unittest.main()
