from __future__ import annotations

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app, detect_codex_transfer_modules
from app.models import Project
from app.projects import (
    create_managed_project,
    list_project_rows,
    normalize_project_remark,
    project_to_dict,
    refresh_project_master_data,
    require_selectable_project,
    update_managed_project,
)
from app.source_bindings import SOURCE_DEFINITIONS


def make_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def make_project_workbook(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "项目"
    sheet.append([
        "代码", "名称", "全名", "项目代码", "立项时间", "结项时间", "审核人", "附件",
        "图片", "创建时间", "创建人", "修改时间", "修改人", "禁用时间", "禁用人",
    ])
    sheet.append(["001", "已结项设备", "已结项设备", "PRJ91", "2022/12/1", "2025/12/31", "", "", "", "", "", "", "", "", ""])
    sheet.append(["003", "DEMO-PRJ-B", "DEMO-PRJ-B", "PRJ92", "2024/1/2", "", "", "", "", "", "", "", "", "", ""])
    sheet.append(["101", "Production Dept.(PRD)", "Production Dept.(PRD)", "101", "", "", "", "", "", "", "", "", "", "", ""])
    sheet.append(["020", "已禁用设备", "已禁用设备", "PRJ93", "2026/1/2", "", "", "", "", "", "", "", "", "2026/7/1", "管理员"])
    workbook.save(path)


class ProjectRequisitionTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.close()

    def test_project_transfer_detection_and_source_bindings_are_available(self):
        modules = detect_codex_transfer_modules(
            ["项目"],
            ["代码", "名称", "全名", "项目代码", "立项时间", "结项时间", "禁用时间"],
        )

        self.assertIn("project_master", modules)
        self.assertIn("project_master", SOURCE_DEFINITIONS)
        self.assertIn("purchase_request_template", SOURCE_DEFINITIONS)

    def test_refresh_projects_derives_active_closed_and_non_project_statuses(self):
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "projects.xlsx"
            make_project_workbook(source)

            result = refresh_project_master_data(self.session, source, today=date(2026, 7, 22))
            rows = list_project_rows(self.session, today=date(2026, 7, 22))["rows"]

        self.assertEqual(result["total"], 4)
        self.assertEqual(result["active"], 1)
        self.assertEqual({row["project_code"]: row["status"] for row in rows}, {
            "PRJ91": "已结项",
            "PRJ92": "进行中",
            "101": "未开始",
            "PRJ93": "已禁用",
        })

    def test_started_and_closed_projects_can_be_selected(self):
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "projects.xlsx"
            make_project_workbook(source)
            refresh_project_master_data(self.session, source, today=date(2026, 7, 22))

        selected = require_selectable_project(self.session, "PRJ92", today=date(2026, 7, 22))
        self.assertEqual(selected.project_name, "DEMO-PRJ-B")

        closed = require_selectable_project(self.session, "PRJ91", today=date(2026, 7, 22))
        self.assertEqual(closed.project_name, "已结项设备")

        with self.assertRaisesRegex(ValueError, "未开始"):
            require_selectable_project(self.session, "101", today=date(2026, 7, 22))
        with self.assertRaisesRegex(ValueError, "必须选择"):
            require_selectable_project(self.session, "", today=date(2026, 7, 22))

        active = list_project_rows(self.session, active_only=True, today=date(2026, 7, 22))["rows"]
        self.assertEqual([row["project_code"] for row in active], ["PRJ92"])
        selectable = list_project_rows(self.session, selectable_only=True, today=date(2026, 7, 22))["rows"]
        self.assertEqual([row["project_code"] for row in selectable], ["PRJ91", "PRJ92"])

    def test_closed_project_remark_adds_production_preparation_without_losing_manual_text(self):
        project = Project(project_code="PRJ91", project_name="已结项设备", completion_date="2025-12-31")

        self.assertEqual(normalize_project_remark(project, ""), "生产备料")
        self.assertEqual(normalize_project_remark(project, "无"), "生产备料")
        self.assertEqual(normalize_project_remark(project, "现场加急"), "现场加急；生产备料")
        self.assertEqual(normalize_project_remark(project, "现场加急；生产备料"), "现场加急；生产备料")
        self.assertEqual(normalize_project_remark(project, "备料"), "生产备料")
        self.assertEqual(normalize_project_remark(project, "现场加急；备料"), "现场加急；生产备料")

        active = Project(project_code="PRJ92", project_name="在制设备", start_date="2024-01-02")
        self.assertEqual(normalize_project_remark(active, "现场加急"), "现场加急")

    def test_managed_projects_control_purpose_options_and_survive_source_refresh(self):
        created = create_managed_project(self.session, {
            "project_code": "PRJ99",
            "project_name": "示例项目乙",
            "full_name": "示例项目乙",
            "start_date": "2026-07-01",
            "completion_date": "",
            "auditor": "PMC",
            "is_selectable": True,
        })
        self.assertTrue(created.manual_override)
        self.assertTrue(project_to_dict(created, today=date(2026, 7, 22))["is_selectable"])

        updated = update_managed_project(self.session, "PRJ99", {
            "project_name": "示例项目乙（暂停选用）",
            "is_selectable": False,
        })
        self.assertEqual(updated.project_name, "示例项目乙（暂停选用）")
        self.assertFalse(project_to_dict(updated, today=date(2026, 7, 22))["is_selectable"])

        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "projects.xlsx"
            make_project_workbook(source)
            refresh_project_master_data(self.session, source, today=date(2026, 7, 22))

        persisted = self.session.query(Project).filter_by(project_code="PRJ99").one()
        self.assertEqual(persisted.project_name, "示例项目乙（暂停选用）")
        self.assertFalse(project_to_dict(persisted, today=date(2026, 7, 22))["is_selectable"])
        selectable = list_project_rows(self.session, selectable_only=True, today=date(2026, 7, 22))["rows"]
        self.assertNotIn("PRJ99", [row["project_code"] for row in selectable])

    def test_project_management_api_adds_and_updates_purpose_option(self):
        app.dependency_overrides[get_session] = lambda: (yield self.session)
        try:
            client = TestClient(app)
            created = client.post("/api/projects", json={
                "project_code": "PRJ88",
                "project_name": "示例项目丙",
                "start_date": "2026-07-01",
                "is_selectable": True,
                "operator": "PMC",
            })
            updated = client.put("/api/projects/PRJ88", json={
                "project_name": "示例项目丙（暂停）",
                "is_selectable": False,
                "operator": "PMC",
            })
            selectable = client.get("/api/projects?selectable_only=true")
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()["is_selectable"])
        self.assertEqual(updated.status_code, 200)
        self.assertFalse(updated.json()["is_selectable"])
        self.assertNotIn("PRJ88", [row["project_code"] for row in selectable.json()["rows"]])


if __name__ == "__main__":
    unittest.main()
