from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    bom_detail_workbook,
    build_bom_dashboard_detail,
    build_bom_standard_template_workbook,
    build_terminal_bom_export_data,
    build_terminal_bom_summary,
    bom_summary,
)
from app.material_master import resolve_bom_rows
from app.models import BomHeader, BomItem, Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def bom_row(
    bom_code: str,
    parent_code: str,
    child_code: str,
    *,
    version: str = "V1.0",
    quantity: str = "1",
    unit: str = "个",
    position: str = "1",
    match_status: str = "已匹配",
) -> BomItem:
    return BomItem(
        bom_code=bom_code,
        bom_name=f"{bom_code} BOM",
        version=version,
        parent_code=parent_code,
        parent_name=f"装配体{parent_code}",
        parent_spec=f"P-{parent_code}",
        parent_match_status="已匹配",
        child_code=child_code,
        child_name=f"物料{child_code}",
        child_spec=f"S-{child_code}",
        child_brand="品牌",
        child_match_status=match_status,
        quantity=quantity,
        unit=unit,
        level="1",
        position=position,
        status="使用中",
        source_file="fixture.xlsx",
    )


def material(code: str, name: str, spec: str, brand: str = "主数据品牌", unit: str = "个") -> Material:
    return Material(
        code=code,
        name=name,
        spec=spec,
        brand=brand,
        unit=unit,
        category_prefix="1.TEST.1",
        normalized_name=name.casefold(),
        normalized_spec=spec.casefold(),
        normalized_brand=brand.casefold(),
    )


class BomDashboardTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all(
            [
                material("A", "主数据装配体A", "MASTER-A"),
                material("B", "主数据装配体B", "MASTER-B"),
                material("X", "主数据物料X", "MASTER-X"),
                bom_row("A", "A", "B", quantity="2", position="1"),
                bom_row("A", "A", "X", quantity="1", position="2"),
                bom_row("B", "B", "X", quantity="3", position="1"),
                bom_row("C", "C", "C", version="", quantity="0", unit="", position="1", match_status="未匹配"),
                bom_row("C", "C", "C", version="", quantity="0", unit="", position="1", match_status="未匹配"),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_management_summary_includes_current_pending_boms(self):
        header = BomHeader(
            structure_code="PENDING-001",
            parent_name="待审批成品",
            approval_status="待审批",
            is_current=True,
        )
        self.session.add(header)
        self.session.flush()
        self.session.add(
            bom_row("PENDING-001", "PENDING-001", "X", position="9")
        )
        self.session.query(BomItem).filter_by(bom_code="PENDING-001").update({"bom_header_id": header.id})
        self.session.commit()

        result = bom_summary(self.session)

        self.assertEqual(result["total_rows"], 6)
        self.assertEqual(result["bom_count"], 4)

    def test_dashboard_metrics_return_drilldown_rows(self):
        self.assertEqual(build_bom_dashboard_detail(self.session, "rows")["total"], 5)
        self.assertEqual(build_bom_dashboard_detail(self.session, "boms")["total"], 3)
        self.assertEqual(build_bom_dashboard_detail(self.session, "assemblies")["total"], 3)
        self.assertEqual(build_bom_dashboard_detail(self.session, "unmatched")["total"], 2)
        self.assertEqual(build_bom_dashboard_detail(self.session, "status")["total"], 5)

    def test_unique_components_group_usage_across_boms(self):
        data = build_bom_dashboard_detail(self.session, "components")
        component_x = next(row for row in data["rows"] if row["child_code"] == "X")

        self.assertEqual(component_x["occurrence_count"], 2)
        self.assertEqual(component_x["bom_count"], 2)
        self.assertEqual(component_x["quantity_display"], "4个")
        self.assertIn("A", component_x["source_boms"])
        self.assertIn("B", component_x["source_boms"])

    def test_rule_audit_reports_governance_and_structure_issues(self):
        data = build_bom_dashboard_detail(self.session, "rules")
        issue_types = {row["issue_type"] for row in data["rows"]}

        self.assertTrue(
            {
                "版本缺失",
                "数量无效",
                "单位缺失",
                "父子自引用",
                "重复明细行",
                "主数据未匹配",
                "循环引用",
            }.issubset(issue_types)
        )

    def test_dashboard_and_terminal_export_use_visible_columns(self):
        dashboard = build_bom_dashboard_detail(self.session, "boms")
        workbook = bom_detail_workbook(dashboard)
        sheet = workbook.active

        self.assertEqual(sheet.cell(1, 1).value, "BOM编码")
        self.assertEqual(sheet.max_row, dashboard["total"] + 1)

        all_rows = resolve_bom_rows(self.session, self.session.query(BomItem).all())
        terminal = build_terminal_bom_summary(all_rows, "A", "A")
        terminal_data = build_terminal_bom_export_data(terminal)
        terminal_workbook = bom_detail_workbook(terminal_data)
        terminal_sheet = terminal_workbook.active

        self.assertEqual(terminal_sheet.cell(1, 4).value, "规格型号")
        self.assertEqual(terminal_sheet.cell(1, 14).value, "主数据核对")
        self.assertEqual(terminal_sheet.cell(2, 10).value, "7")

    def test_terminal_summary_identifies_belonging_modules(self):
        rows = [
            bom_row("A", "A", "B", quantity="2", position="1"),
            bom_row("A", "A", "X", quantity="1", position="2"),
            bom_row("B", "B", "C", quantity="3", position="1"),
            bom_row("A", "A", "D", quantity="1", position="3"),
            bom_row("D", "D", "X", quantity="5", position="1"),
        ]
        summary = build_terminal_bom_summary(rows, "A", "A")
        by_code = {row["child_code"]: row for row in summary["rows"]}

        self.assertEqual(by_code["C"]["belong_module"], "B / 装配体B")
        self.assertEqual(by_code["C"]["module_type"], "B / 装配体B")
        self.assertEqual(by_code["X"]["belong_module"], "A / 装配体A；D / 装配体D")
        self.assertEqual(by_code["X"]["module_type"], "A / 装配体A；D / 装配体D")

    def test_terminal_export_includes_belonging_module_column(self):
        rows = [bom_row("A", "A", "X")]
        data = build_terminal_bom_export_data(build_terminal_bom_summary(rows, "A", "A"))

        labels = [column["label"] for column in data["columns"]]
        self.assertIn("模块类型", labels)
        self.assertNotIn("所属模块", labels)
        self.assertEqual(data["rows"][0]["belong_module"], "A / 装配体A")
        self.assertEqual(data["rows"][0]["module_type"], "A / 装配体A")

        workbook = build_bom_standard_template_workbook(self.session)
        self.assertEqual(workbook["综合BOM"].column_dimensions["L"].width, 20)

    def test_bom_views_use_latest_material_master_attributes(self):
        master = self.session.query(Material).filter_by(code="X").one()
        master.name = "更新后的物料X"
        master.spec = "MASTER-X-NEW"
        master.brand = "更新品牌"
        master.unit = "件"
        self.session.commit()

        components = build_bom_dashboard_detail(self.session, "components")
        component_x = next(row for row in components["rows"] if row["child_code"] == "X")
        all_rows = resolve_bom_rows(self.session, self.session.query(BomItem).all())
        terminal = build_terminal_bom_summary(all_rows, "A", "A")
        terminal_x = next(row for row in terminal["rows"] if row["child_code"] == "X")

        self.assertEqual(component_x["child_name"], "更新后的物料X")
        self.assertEqual(component_x["child_spec"], "MASTER-X-NEW")
        self.assertEqual(component_x["child_brand"], "更新品牌")
        self.assertEqual(terminal_x["child_name"], "更新后的物料X")
        self.assertEqual(terminal_x["child_spec"], "MASTER-X-NEW")
        self.assertEqual(terminal_x["unit"], "个")


if __name__ == "__main__":
    unittest.main()
