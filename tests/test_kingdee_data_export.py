from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.kingdee_data_export import (
    KINGDEE_EXPORT_DEFINITIONS,
    KingdeeDataExportJobs,
    selected_export_definitions,
)
from app.models import DataSourceBinding


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


class KingdeeDataExportDefinitionTests(unittest.TestCase):
    def test_definitions_cover_six_sources_in_business_order(self):
        self.assertEqual(list(KINGDEE_EXPORT_DEFINITIONS), [
            "material",
            "material_brand",
            "requested",
            "in_transit",
            "pending_inbound",
            "stock",
        ])
        self.assertEqual(
            [item.source_key for item in KINGDEE_EXPORT_DEFINITIONS.values()],
            [
                "material_master",
                "material_brand",
                "management_requested",
                "management_in_transit",
                "management_pending_inbound",
                "management_stock",
            ],
        )
        self.assertEqual(KINGDEE_EXPORT_DEFINITIONS["material"].bos_category, "基础资料")
        self.assertEqual(KINGDEE_EXPORT_DEFINITIONS["material_brand"].bos_category, "基础资料")

    def test_selected_definitions_follow_fixed_order_and_reject_unknown_values(self):
        selected = selected_export_definitions(["stock", "material", "requested"])
        self.assertEqual([item.key for item in selected], ["material", "requested", "stock"])
        with self.assertRaisesRegex(ValueError, "不支持的金蝶数据类型"):
            selected_export_definitions(["unknown"])
        with self.assertRaisesRegex(ValueError, "至少选择一项"):
            selected_export_definitions([])


class KingdeeDataExportJobTests(unittest.TestCase):
    def test_material_cleanup_count_is_visible_in_job_result(self):
        jobs = KingdeeDataExportJobs(
            lambda definition, _password, _report: Path(definition.filename),
            lambda _definition, _path: {"unit_cleanup": {"changed_cells": 18}},
        )
        started = jobs.start(["material"])
        result = jobs.wait(started["job_id"], timeout=3)
        self.assertIn("18", result["items"]["material"]["note"])
        self.assertEqual(result["items"]["material"]["transfer"]["unit_cleanup"]["changed_cells"], 18)

    def test_job_continues_after_one_item_fails_and_reports_partial_failure(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            executed = []
            processed = []

            def execute(definition, _password, report):
                executed.append(definition.key)
                report("exporting", f"正在引出{definition.label}")
                if definition.key == "requested":
                    raise RuntimeError("请购窗口未打开")
                path = root / definition.filename
                path.write_bytes(definition.key.encode("utf-8"))
                return path

            def process(definition, path):
                processed.append((definition.key, path.name))
                return {"database_sync": {"success": 1, "failed_count": 0}}

            jobs = KingdeeDataExportJobs(execute, process)
            started = jobs.start(["material", "requested", "stock"], login_password="secret")
            result = jobs.wait(started["job_id"], timeout=3)

        self.assertEqual(executed, ["material", "requested", "stock"])
        self.assertEqual([key for key, _ in processed], ["material", "stock"])
        self.assertEqual(result["status"], "partial_failed")
        self.assertEqual(result["items"]["material"]["status"], "success")
        self.assertEqual(result["items"]["requested"]["status"], "failed")
        self.assertEqual(result["items"]["stock"]["status"], "success")
        self.assertNotIn("secret", str(result))

    def test_job_registry_rejects_second_active_job(self):
        started = threading.Event()
        release = threading.Event()

        def execute(definition, _password, _report):
            started.set()
            release.wait(timeout=2)
            return Path(definition.filename)

        jobs = KingdeeDataExportJobs(execute, lambda _definition, _path: {})
        first = jobs.start(["material"])
        self.assertTrue(started.wait(timeout=1))
        with self.assertRaisesRegex(RuntimeError, "已有金蝶数据引出任务正在执行"):
            jobs.start(["stock"])
        release.set()
        jobs.wait(first["job_id"], timeout=3)


class KingdeeDataExportTransferTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.close()

    def test_target_path_prefers_bound_transfer_source_file(self):
        from app import main as main_module

        definition = KINGDEE_EXPORT_DEFINITIONS["stock"]
        self.session.add(DataSourceBinding(source_key=definition.source_key, transfer_id="stock-transfer"))
        self.session.commit()
        registry = [{
            "id": "stock-transfer",
            "source_path": r"C:\demo-fixtures\erp-exports\库存.xls",
        }]

        target = main_module.resolve_kingdee_export_target(self.session, definition, registry)

        self.assertEqual(target, Path(r"C:\demo-fixtures\erp-exports\库存.xls"))

    def test_stock_target_always_uses_the_desktop_database_file(self):
        from app import main as main_module

        definition = KINGDEE_EXPORT_DEFINITIONS["stock"]
        self.session.add(DataSourceBinding(source_key=definition.source_key, transfer_id="old-stock-transfer"))
        self.session.commit()
        registry = [{
            "id": "old-stock-transfer",
            "source_path": r"D:\demo-fixtures\stock-old.xls",
        }]

        target = main_module.resolve_kingdee_export_target(self.session, definition, registry)

        self.assertEqual(target, Path(r"C:\demo-fixtures\erp-exports\库存.xls"))

    def test_all_kingdee_exports_ignore_bound_transfer_paths(self):
        from app import main as main_module

        registry = []
        for definition in KINGDEE_EXPORT_DEFINITIONS.values():
            transfer_id = f"old-{definition.key}-transfer"
            self.session.add(DataSourceBinding(source_key=definition.source_key, transfer_id=transfer_id))
            registry.append({
                "id": transfer_id,
                "source_path": rf"D:\demo-fixtures\{definition.filename}",
            })
        self.session.commit()

        targets = {
            definition.key: main_module.resolve_kingdee_export_target(self.session, definition, registry)
            for definition in KINGDEE_EXPORT_DEFINITIONS.values()
        }

        self.assertEqual(
            targets,
            {
                definition.key: Path(r"C:\demo-fixtures\erp-exports") / definition.filename
                for definition in KINGDEE_EXPORT_DEFINITIONS.values()
            },
        )

    def test_export_file_must_remain_stable_before_transfer_sync(self):
        from app import main as main_module

        with TemporaryDirectory() as folder:
            target = Path(folder) / "库存.xls"
            target.write_bytes(b"completed export")

            resolved = main_module.wait_for_stable_kingdee_export_file(
                target,
                stable_checks=2,
                interval_seconds=0,
            )

        self.assertEqual(resolved, target)

    def test_refresh_export_updates_existing_transfer_binding_and_syncs_database(self):
        from app import main as main_module

        definition = KINGDEE_EXPORT_DEFINITIONS["requested"]
        self.session.add(DataSourceBinding(source_key=definition.source_key, transfer_id="requested-transfer"))
        self.session.commit()
        registry = [{
            "id": "requested-transfer",
            "source_path": "old.xls",
            "modules": ["material_management"],
        }]
        refreshed = {
            "id": "requested-transfer",
            "source_path": "请购.xls",
            "converted_path": "请购.xlsx",
            "modules": ["material_management"],
        }

        with TemporaryDirectory() as folder:
            source = Path(folder) / "请购.xls"
            source.write_bytes(b"exported")
            with (
                patch.object(main_module, "load_codex_transfer_registry", return_value=registry),
                patch.object(main_module, "refresh_codex_transfer_file", return_value=refreshed) as refresh,
                patch.object(main_module, "save_codex_transfer_registry") as save,
                patch.object(main_module, "ensure_default_source_bindings"),
                patch.object(main_module, "sync_bound_data_sources", return_value={"success": 1, "failed_count": 0}) as sync,
            ):
                result = main_module.refresh_kingdee_export_transfer(
                    definition,
                    source,
                    self.session,
                )

        refresh.assert_called_once()
        save.assert_called_once_with(registry)
        sync.assert_called_once_with(self.session, {"management_requested"})
        self.assertEqual(result["database_sync"]["success"], 1)
        binding = self.session.get(DataSourceBinding, definition.source_key)
        self.assertEqual(binding.transfer_id, "requested-transfer")


class KingdeeDataExportApiTests(unittest.TestCase):
    def test_start_api_uses_saved_password_for_bos_exports(self):
        from app import main as main_module

        client = TestClient(main_module.app)
        expected = {"job_id": "job-1", "status": "queued", "items": {}}
        with (
            patch.object(main_module, "load_saved_kingdee_bos_password", return_value="saved-secret"),
            patch.object(main_module.KINGDEE_DATA_EXPORT_JOBS, "start", return_value=expected) as start,
        ):
            response = client.post(
                "/api/codex-transfers/kingdee-import",
                json={"selected": ["material", "stock"]},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["job_id"], "job-1")
        start.assert_called_once_with(["material", "stock"], login_password="saved-secret")

    def test_start_api_requires_password_only_when_bos_option_is_selected(self):
        from app import main as main_module

        client = TestClient(main_module.app)
        with patch.object(main_module, "load_saved_kingdee_bos_password", return_value=""):
            bos_response = client.post(
                "/api/codex-transfers/kingdee-import",
                json={"selected": ["material_brand"]},
            )
        self.assertEqual(bos_response.status_code, 400)
        self.assertIn("BOS登录密码", bos_response.json()["detail"])

        expected = {"job_id": "job-2", "status": "queued", "items": {}}
        with (
            patch.object(main_module, "load_saved_kingdee_bos_password", return_value=""),
            patch.object(main_module.KINGDEE_DATA_EXPORT_JOBS, "start", return_value=expected) as start,
        ):
            business_response = client.post(
                "/api/codex-transfers/kingdee-import",
                json={"selected": ["requested"]},
            )
        self.assertEqual(business_response.status_code, 200)
        start.assert_called_once_with(["requested"], login_password="")


if __name__ == "__main__":
    unittest.main()
