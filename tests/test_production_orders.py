from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BomHeader, ProductionOrder, Project
from app.production_orders import (
    build_production_work_order_document,
    production_order_bom_reference,
    refresh_production_orders,
)
from app.source_bindings import SOURCE_DEFINITIONS
from app.main import (
    ProductionOrderUpdateRequest,
    detect_codex_transfer_modules,
    list_production_orders_api,
    update_production_order_api,
)


PRODUCTION_HEADERS = [
    "编号",
    "单据状态",
    "物料长代码",
    "物料名称",
    "规格型号",
    "单位",
    "计划生产数量",
    "计划开工日期",
    "计划完工日期",
    "BOM编号",
    "成本对象",
    "销售订单号",
    "备注",
]


def make_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def write_source(path: Path, *, name: str = "控制模块A") -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "生产任务单序时簿"
    sheet.append(PRODUCTION_HEADERS)
    sheet.append([
        "WO-DEMO-001",
        "下达",
        "2.00.01.004",
        name,
        "DEMO1000001-24",
        "个",
        1,
        "2026/08/04",
        "2026/08/24",
        "BOM000002",
        "控制模块A",
        "",
        "SN:DEMO1000001-24-000001\n需求来源：生产物料采购申请",
    ])
    workbook.save(path)


def write_docx_template(path: Path, values: dict[str, str] | None = None) -> None:
    values = values or {}
    document = Document()
    document.add_table(rows=1, cols=3)
    table = document.add_table(rows=16, cols=6)
    rows = [
        ["基本信息", "", "", "", "", ""],
        ["销售订单号", "", "制单日期", "", "编号", ""],
        ["物料代码", "", "物料名称", "", "规格型号", ""],
        ["单位", "", "成本对象", "", "物料属性", ""],
        ["生产类型", "", "BOM编号及版本", "", "批号", ""],
        ["计划与入库控制", "", "", "", "", ""],
        ["计划生产数量", "", "完工入库超收比例(%)", "", "完工入库上限", ""],
        ["生产车间", "", "完工入库欠收比例(%)", "", "完工入库下限", ""],
        ["计划开工日期", "", "计划完工日期", "", "项目", ""],
        ["技术状态与单据控制", "", "", "", "", ""],
        ["SN码", "", "需求评审编号", "", "单据状态", ""],
        ["图纸编号及版本", "", "SOP编号及版本", "", "单据下达日期", ""],
        ["打印次数", "", "制单人", "", "主责生产人员", ""],
        ["备注", "", "", "", "", ""],
        ["随附资料", "", "", "", "", ""],
        ["PMC制单/日期", "", "生产负责人复核/日期", "", "生产人员接收/日期", ""],
    ]
    for row, row_values in zip(table.rows, rows):
        for cell, value in zip(row.cells, row_values):
            cell.text = value
    for row in table.rows:
        for index, cell in enumerate(row.cells[:-1]):
            if cell.text in values:
                row.cells[index + 1].text = values[cell.text]
    document.save(path)


class ProductionOrderTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.temp_dir = TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.session.close()
        self.temp_dir.cleanup()

    def test_refresh_imports_kingdee_order_fields(self):
        source = self.root / "production.xlsx"
        write_source(source)

        result = refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(result["source_rows"], 1)
        self.assertEqual(result["added"], 1)
        self.assertEqual(order.work_order_no, "WO-DEMO-001")
        self.assertEqual(order.material_code, "2.00.01.004")
        self.assertEqual(order.bom_code, "BOM000002")
        self.assertEqual(order.planned_quantity, "1")
        self.assertEqual(order.closed_at, "")

    def test_refresh_imports_actual_close_time_when_source_column_exists(self):
        source = self.root / "production-with-close-time.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        sheet.append(PRODUCTION_HEADERS + ["结案时间"])
        sheet.append([
            "WO-DEMO-002", "结案", "2.00.01.004", "控制模块A", "DEMO1000001-24",
            "个", 1, "2026/08/04", "2026/08/24", "BOM000002", "", "", "",
            "2026/08/27 16:35:00",
        ])
        workbook.save(source)

        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))
        self.assertEqual(order.closed_at, "2026/08/27 16:35:00")

    def test_refresh_accepts_actual_finish_date_alias_and_clears_removed_source_value(self):
        source = self.root / "production-with-finish-date.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        sheet.append(PRODUCTION_HEADERS + ["实际完工日期"])
        sheet.append([
            "WO-DEMO-003", "结案", "2.00.01.004", "控制模块A", "DEMO1000001-24",
            "个", 1, "2026/08/04", "2026/08/24", "BOM000002", "", "", "",
            "2026-08-28",
        ])
        workbook.save(source)
        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))
        self.assertEqual(order.closed_at, "2026-08-28")

        sheet["N2"] = ""
        workbook.save(source)
        refresh_production_orders(self.session, source)
        self.assertEqual(self.session.scalar(select(ProductionOrder)).closed_at, "")

    def test_refresh_links_production_and_sales_order_to_project_master(self):
        self.session.add(Project(
            project_code="PRJ95",
            project_name="DEMO-SYS-1001",
            full_name="DEMO-SYS-1001",
        ))
        self.session.commit()
        source = self.root / "production-with-project.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        headers = PRODUCTION_HEADERS + ["项目"]
        sheet.append(headers)
        values = [
            "WO-DEMO-001", "下达", "2.00.01.004", "控制模块A", "DEMO1000001-24",
            "个", 1, "2026/08/04", "2026/08/24", "BOM000002", "", "SO-DEMO-001", "", "DEMO-SYS-1001",
        ]
        sheet.append(values)
        workbook.save(source)

        refresh_production_orders(self.session, source, task_folder=self.root)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(order.sales_order_no, "SO-DEMO-001")
        self.assertEqual(order.project_name, "DEMO-SYS-1001")
        self.assertEqual(order.project_no, "PRJ95")
        listed = list_production_orders_api(query="PRJ95", session=self.session)
        self.assertEqual(listed["total"], 1)

    def test_refresh_resolves_project_code_and_name_aliases_case_insensitively(self):
        self.session.add(Project(
            project_code="PRJ96",
            project_name="DEMO-HANDLER-A",
            full_name="DEMO-HANDLER-A",
        ))
        self.session.commit()
        source = self.root / "production-with-project-code.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        headers = PRODUCTION_HEADERS + ["项目代码", "项目名称"]
        sheet.append(headers)
        values = [
            "WO-DEMO-004", "确认", "2.01.01.091", "电控板模块(模块A)", "DEMO-MOD-91",
            "个", 1, "2026/09/15", "2026/10/15", "BOM000006", "", "SO-DEMO-005", "", "prj96", " demo-handler-a ",
        ]
        sheet.append(values)
        workbook.save(source)

        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(order.project_no, "PRJ96")
        self.assertEqual(order.project_name, "DEMO-HANDLER-A")

    def test_project_master_name_wins_over_document_case_variant(self):
        self.session.add(Project(
            project_code="PRJ95",
            project_name="DEMO-SYS-1001",
            full_name="DEMO-SYS-1001",
        ))
        self.session.commit()
        source = self.root / "production-with-project.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        sheet.append(PRODUCTION_HEADERS + ["项目"])
        sheet.append([
            "WO-DEMO-002", "下达", "2.00.01.004", "控制模块A", "DEMO1000001-24",
            "个", 1, "2026/08/04", "2026/08/24", "BOM000002", "", "SO-DEMO-001", "", "DEMO-SYS-1001",
        ])
        workbook.save(source)
        write_docx_template(self.root / "WO-DEMO-002.docx", {"项目": "DEMO-SYS-1001"})

        refresh_production_orders(self.session, source, task_folder=self.root)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(order.project_no, "PRJ95")
        self.assertEqual(order.project_name, "DEMO-SYS-1001")

    def test_refresh_extracts_sales_order_from_remark_when_source_column_is_blank(self):
        self.session.add(Project(
            project_code="PRJ96",
            project_name="DEMO-HANDLER-A",
            full_name="DEMO-HANDLER-A",
        ))
        self.session.commit()
        source = self.root / "production-sales-order-in-remark.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "生产任务单序时簿"
        sheet.append(PRODUCTION_HEADERS + ["项目"])
        sheet.append([
            "WO-DEMO-005", "确认", "2.01.01.091", "电控板模块(模块A)", "DEMO-MOD-91",
            "个", 1, "2026/09/15", "2026/10/15", "BOM000006", "", "", "销售订单号SO-DEMO-005\nSN：DEMO-MOD-91-700004", "DEMO-HANDLER-A",
        ])
        workbook.save(source)

        refresh_production_orders(self.session, source, task_folder=self.root)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(order.sales_order_no, "SO-DEMO-005")
        self.assertEqual(order.project_no, "PRJ96")
        self.assertEqual(order.project_name, "DEMO-HANDLER-A")

    def test_manual_project_name_change_relinks_project_code(self):
        self.session.add_all([
            Project(project_code="PRJ95", project_name="DEMO-SYS-1001"),
            Project(project_code="PRJ96", project_name="DEMO-HANDLER-A"),
        ])
        order = ProductionOrder(
            work_order_no="WO-MANUAL-001",
            project_no="PRJ95",
            project_name="DEMO-SYS-1001",
        )
        self.session.add(order)
        self.session.commit()

        updated = update_production_order_api(
            order.id,
            ProductionOrderUpdateRequest(project_name="DEMO-HANDLER-A"),
            session=self.session,
        )

        self.assertEqual(updated["project_no"], "PRJ96")
        self.assertEqual(updated["project_name"], "DEMO-HANDLER-A")

    def test_refresh_keeps_manual_supplement_fields(self):
        source = self.root / "production.xlsx"
        write_source(source)
        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))
        order.project_name = "DEMO-SYS-1001"
        order.serial_no = "DEMO1000001-24-000001"
        order.owner = "示例生产员"
        self.session.commit()

        write_source(source, name="Control Module A模块")
        refresh_production_orders(self.session, source)
        refreshed = self.session.get(ProductionOrder, order.id)

        self.assertEqual(refreshed.material_name, "Control Module A模块")
        self.assertEqual(refreshed.project_name, "DEMO-SYS-1001")
        self.assertEqual(refreshed.serial_no, "DEMO1000001-24-000001")
        self.assertEqual(refreshed.owner, "示例生产员")

    def test_refresh_enriches_supplement_from_matching_existing_work_order(self):
        source = self.root / "production.xlsx"
        write_source(source)
        write_docx_template(
            self.root / "WO-DEMO-001.docx",
            {
                "项目": "DEMO-SYS-1001",
                "SN码": "DEMO1000001-24-000001",
                "制单人": "示例管理员",
                "主责生产人员": "示例生产员",
            },
        )

        refresh_production_orders(self.session, source, task_folder=self.root)
        order = self.session.scalar(select(ProductionOrder))

        self.assertEqual(order.project_name, "DEMO-SYS-1001")
        self.assertEqual(order.serial_no, "DEMO1000001-24-000001")
        self.assertEqual(order.maker, "示例管理员")
        self.assertEqual(order.owner, "示例生产员")

    def test_bom_reference_matches_kingdee_bom_code(self):
        source = self.root / "production.xlsx"
        write_source(source)
        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))
        self.session.add(BomHeader(
            structure_code="2.00.01.004",
            kingdee_bom_code="BOM000002",
            bom_name="Control Module A模块BOM",
            approval_status="已批准",
        ))
        self.session.commit()

        reference = production_order_bom_reference(self.session, order)

        self.assertTrue(reference["matched"])
        self.assertEqual(reference["structure_code"], "2.00.01.004")
        self.assertEqual(reference["kingdee_bom_code"], "BOM000002")

    def test_document_export_fills_existing_template_labels(self):
        template = self.root / "template.docx"
        write_docx_template(template)
        order = ProductionOrder(
            work_order_no="WO-DEMO-001",
            document_status="下达",
            material_code="2.00.01.004",
            material_name="控制模块A",
            spec="DEMO1000001-24",
            unit="个",
            planned_quantity="1",
            planned_start_date="2026/08/04",
            planned_finish_date="2026/08/24",
            bom_code="BOM000002",
            cost_object="控制模块A",
            serial_no="DEMO1000001-24-000001",
            project_name="DEMO-SYS-1001",
            maker="示例管理员",
            owner="示例生产员",
            material_attr="自制",
            production_workshop="电气生产车间",
        )

        output = build_production_work_order_document(order, template)
        document = Document(output)
        table = document.tables[1]

        self.assertEqual(table.cell(1, 5).text, "WO-DEMO-001")
        self.assertEqual(table.cell(2, 1).text, "2.00.01.004")
        self.assertEqual(table.cell(2, 3).text, "控制模块A")
        self.assertEqual(table.cell(4, 3).text, "BOM000002")
        self.assertEqual(table.cell(10, 1).text, "DEMO1000001-24-000001")
        self.assertEqual(table.cell(8, 5).text, "DEMO-SYS-1001")

    def test_document_export_applies_required_production_defaults(self):
        template = self.root / "template-defaults.docx"
        write_docx_template(template)
        order = ProductionOrder(
            work_order_no="WO-DEMO-002",
            material_code="2.00.01.005",
            material_name="控制模块B",
            serial_no="DEMO1000001-25-000001",
            batch_no="-",
            cost_object="",
            maker="",
            owner="",
        )

        output = build_production_work_order_document(order, template)
        document = Document(output)
        table = document.tables[1]
        values = {
            table.cell(row, index).text: table.cell(row, index + 1).text
            for row in range(len(table.rows))
            for index in range(0, len(table.columns) - 1, 2)
        }

        self.assertEqual(values["成本对象"], "控制模块B")
        self.assertEqual(values["批号"], "DEMO1000001-25-000001")
        self.assertEqual(values["制单人"], "示例管理员")
        self.assertEqual(values["主责生产人员"], "示例生产员")

    def test_document_export_checks_sales_order_production_type(self):
        template = self.root / "template-production-type.docx"
        write_docx_template(template)
        with_sales_order = ProductionOrder(
            work_order_no="WO-SALES-001",
            sales_order_no="SO-DEMO-005",
            production_type="普通订单",
        )
        without_sales_order = ProductionOrder(
            work_order_no="WO-STOCK-001",
            sales_order_no="",
            production_type="普通订单",
        )

        sales_doc = Document(build_production_work_order_document(with_sales_order, template))
        stock_doc = Document(build_production_work_order_document(without_sales_order, template))

        self.assertEqual(sales_doc.tables[1].cell(4, 1).text, "☑销售订单任务单  □备货任务单")
        self.assertEqual(stock_doc.tables[1].cell(4, 1).text, "□销售订单任务单  ☑备货任务单")

    def test_production_source_is_available_to_transfer_binding(self):
        modules = detect_codex_transfer_modules(
            ["生产任务单序时簿"],
            PRODUCTION_HEADERS,
        )

        self.assertIn("production_order", modules)
        self.assertNotIn("material_management", modules)
        self.assertEqual(SOURCE_DEFINITIONS["production_orders"]["group"], "production")

    def test_order_api_filters_and_saves_supplement_without_changing_source_fields(self):
        source = self.root / "production.xlsx"
        write_source(source)
        refresh_production_orders(self.session, source)
        order = self.session.scalar(select(ProductionOrder))

        listed = list_production_orders_api(query="DEMO1000001-24", session=self.session)
        updated = update_production_order_api(
            order.id,
            ProductionOrderUpdateRequest(
                project_name="DEMO-SYS-1001",
                serial_no="DEMO1000001-24-000001",
                maker="示例管理员",
                owner="示例生产员",
            ),
            session=self.session,
        )

        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["rows"][0]["work_order_no"], "WO-DEMO-001")
        self.assertEqual(updated["project_name"], "DEMO-SYS-1001")
        self.assertEqual(updated["material_code"], "2.00.01.004")
        self.assertTrue(updated["manual_override"])


if __name__ == "__main__":
    unittest.main()
