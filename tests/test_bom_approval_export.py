from __future__ import annotations

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    BomApprovalDecisionRequest,
    BomItemRequest,
    decide_bom_header,
    export_approved_boms,
    import_bom_content,
    next_kingdee_bom_code,
    read_bom_import_package,
    update_bom_item,
)
from app.models import BomChangeRecord, BomHeader, BomItem


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def kingdee_template(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet6"
    sheet.append(["[G]组别"])
    sheet.append(["组别代码", "组别名称"])
    sheet.append(["999", "成品"])
    sheet.append(["[P]产品"])
    sheet.append([
        "BOM代码", "代码", "物料名称", "规格型号", "单位", "数量", "成品率", "版本号",
        "使用状态", "类型", "审核状态", "备注", "跳层",
    ])
    sheet.append(["BOM000001", "P-SAMPLE", "样板父项", "SAMPLE", "台", 1, 100, "001", "未使用", 0, "未审核", 30, "否"])
    sheet.append(["[D]材料"])
    sheet.append([
        "代码", "物料名称", "规格型号", "单位", "数量", "损耗率", "工位", "位置号",
        "坯料尺寸", "坯料数", "是否倒冲", "配置属性", "提前期偏置", "计划百分比",
        "发料仓位", "发料仓库", "子项类型", "备注", "备注1", "备注2", "备注3",
    ])
    sheet.append(["C-SAMPLE", "样板子项", "SAMPLE", "个", 1, 0, 30, 30, 30, 30, "否", "通用", 0, 100, "*", 30, "普通件", 30, 30, 30, 30])
    workbook.save(path)


class BomWorkbookFormatTests(unittest.TestCase):
    def test_kingdee_system_format_preserves_header_and_rows(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Sheet1"
        sheet.append(["[G]组别"])
        sheet.append(["组别代码", "组别名称"])
        sheet.append(["999", "成品"])
        sheet.append(["[P]产品"])
        sheet.append(["BOM代码", "代码", "物料名称", "规格型号", "单位", "数量", "成品率", "版本号", "使用状态", "类型", "审核状态", "备注", "跳层"])
        sheet.append(["BOM000003", "P-001", "父项", "P-SPEC", "台", 1, 100, "003", "使用", 0, "已审核", 30, "否"])
        sheet.append(["[D]材料"])
        sheet.append(["代码", "物料名称", "规格型号", "单位", "数量", "损耗率", "工位", "位置号", "坯料尺寸", "坯料数", "是否倒冲", "配置属性", "提前期偏置", "计划百分比", "发料仓位", "发料仓库", "子项类型", "备注", "备注1", "备注2", "备注3"])
        sheet.append(["C-001", "子项", "C-SPEC", "个", 2, 0, 30, 30, 30, 30, "否", "通用", 0, 100, "*", 30, "普通件", 30, 30, 30, 30])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(buffer.getvalue(), "BOM.xlsx")

        self.assertEqual(package.source_format, "金蝶系统BOM")
        self.assertEqual(len(package.definitions), 1)
        definition = package.definitions[0]
        self.assertEqual(definition.header.kingdee_bom_code, "BOM000003")
        self.assertEqual(definition.header.structure_code, "P-001")
        self.assertEqual(definition.header.approval_status, "已批准")
        self.assertEqual(definition.header.jump_layer, "否")
        self.assertEqual(definition.items[0].child_code, "C-001")
        self.assertEqual(definition.items[0].quantity, "2")

    def test_finished_bom_multilevel_sheet_creates_independent_boms(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "多级BOM"
        sheet.append(["层级", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "Brand", "供应商", "单位", "单层用量", "累计用量", "备注"])
        sheet.append([1, "PRODUCT", "成品", "P-01", "", "", "", "", "", "台", 1, 1, ""])
        sheet.append([2, "MODULE", "模块", "M-01", "", "", "", "", "", "套", 2, 2, ""])
        sheet.append([3, "PART", "零件", "X-01", "", "", "", "", "", "个", 3, 6, ""])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(buffer.getvalue(), "成品BOM.xlsx")

        self.assertEqual(package.source_format, "成品多级BOM")
        by_code = {definition.header.structure_code: definition for definition in package.definitions}
        self.assertEqual(set(by_code), {"PRODUCT", "MODULE"})
        self.assertEqual(by_code["PRODUCT"].items[0].child_code, "MODULE")
        self.assertEqual(by_code["PRODUCT"].items[0].quantity, "2")
        self.assertEqual(by_code["MODULE"].items[0].child_code, "PART")
        self.assertEqual(by_code["MODULE"].items[0].quantity, "3")

    def test_module_bom_uses_filename_parent_and_comprehensive_rows(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "综合BOM"
        sheet.append(["序号", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "供应商", "Brand", "单位", "综合用量", "备注"])
        sheet.append([1, "C-001", "子项", "C-SPEC", "", "", "", "供应商", "Brand", "个", 4, "通用"])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(
            buffer.getvalue(),
            "2.00.01.005-样例装配体A-DEMO1000001-01.xlsx",
        )

        self.assertEqual(package.source_format, "模块综合BOM")
        definition = package.definitions[0]
        self.assertEqual(definition.header.structure_code, "2.00.01.005")
        self.assertEqual(definition.header.parent_name, "样例装配体A")
        self.assertEqual(definition.header.parent_spec, "DEMO1000001-01")
        self.assertEqual(definition.items[0].quantity, "4")

    def test_standard_template_uses_populated_comprehensive_sheet_when_multilevel_is_blank(self):
        workbook = Workbook()
        multilevel = workbook.active
        multilevel.title = "多级BOM"
        multilevel.append([
            "层级", "物料代码", "名称", "规格型号", "描述", "Product name",
            "Product description", "供应商", "Brand", "单层用量", "累计用量",
            "计量单位", "位号", "备注", "主数据核对",
        ])
        comprehensive = workbook.create_sheet("综合BOM")
        comprehensive.append([
            "序号", "物料代码", "名称", "规格型号", "描述", "Product name",
            "Product description", "供应商", "Brand", "计量单位", "综合用量",
            "备注", "主数据核对",
        ])
        comprehensive.append([1, "C-002", "子项二", "C-SPEC-2", "", "", "", "供应商", "Brand", "个", 5, "", "已匹配"])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(
            buffer.getvalue(),
            "2.00.01.006-样例装配体B-DEMO1000001-02.xlsx",
        )

        self.assertEqual(package.source_format, "模块综合BOM")
        self.assertEqual(package.definitions[0].items[0].child_code, "C-002")
        self.assertEqual(package.definitions[0].items[0].quantity, "5")

    def test_multilevel_without_parent_codes_falls_back_to_comprehensive_rows(self):
        workbook = Workbook()
        multilevel = workbook.active
        multilevel.title = "多级BOM"
        multilevel.append(["层级", "物料代码", "名称", "规格型号", "单位", "单位用量"])
        multilevel.append([1, None, "示例模组A", None, None, 250])
        multilevel.append([2, None, "总装", None, None, 104])
        multilevel.append([3, "C-003", "子项", "C-SPEC-3", "个", 2])
        comprehensive = workbook.create_sheet("综合BOM")
        comprehensive.append(["序号", "物料代码", "名称", "规格型号", "单位", "综合用量"])
        comprehensive.append([1, "C-003", "子项", "C-SPEC-3", "个", 2])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(
            buffer.getvalue(),
            "9.01.00.01.001-示例传输模组A-DEMO-SPEC-001-A01.xlsx",
        )

        self.assertEqual(package.source_format, "模块综合BOM")
        self.assertEqual(package.definitions[0].header.structure_code, "9.01.00.01.001")
        self.assertEqual(package.definitions[0].items[0].child_code, "C-003")

    def test_comprehensive_bom_accepts_unit_quantity_header(self):
        workbook = Workbook()
        multilevel = workbook.active
        multilevel.title = "多级BOM"
        multilevel.append(["层级", "物料代码", "名称", "规格型号", "单位", "单位用量"])
        multilevel.append([1, None, "示例模组A", None, None, 250])
        comprehensive = workbook.create_sheet("综合BOM")
        comprehensive.append(["序号", "物料代码", "名称", "规格型号", "单位", "单位用量"])
        comprehensive.append([1, "C-004", "子项四", "C-SPEC-4", "个", 6])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(
            buffer.getvalue(),
            "9.01.00.01.001-示例传输模组A-DEMO-SPEC-001-A01.xlsx",
        )

        self.assertEqual(package.source_format, "模块综合BOM")
        self.assertEqual(package.definitions[0].items[0].quantity, "6")

    def test_multilevel_keeps_incomplete_child_material_instead_of_dropping_it(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "多级BOM"
        sheet.append(["层级", "物料代码", "名称", "规格型号", "单位", "单层用量", "备注"])
        sheet.append([1, "P-001", "成品", "P-SPEC", "台", 1, ""])
        sheet.append([2, "", "待补编码模块", "M-SPEC", "个", 1, "待补代码"])
        sheet.append([3, "", "待补编码物料", "C-SPEC", "个", 2, "待补代码"])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(buffer.getvalue(), "P-001-成品-P-SPEC.xlsx")

        self.assertEqual(len(package.definitions), 1)
        self.assertEqual(len(package.definitions[0].items), 2)
        self.assertEqual(package.definitions[0].items[0].child_code, "")
        self.assertEqual(package.definitions[0].items[0].child_name, "待补编码模块")
        self.assertEqual(package.definitions[0].items[1].child_name, "待补编码物料")

    def test_module_bom_filename_accepts_combined_model_suffix(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "综合BOM"
        sheet.append(["序号", "物料代码", "名称", "规格型号", "单位", "综合用量"])
        sheet.append([1, "M-A", "样例子组件A", "DEMO1000001-03", "PCS", 1])
        sheet.append([2, "M-B", "样例子组件B", "DEMO1000001-04", "PCS", 1])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(
            buffer.getvalue(),
            "2.00.01.010-样例子组件-DEMO1000001-03、04BOM.xlsx",
        )

        definition = package.definitions[0]
        self.assertEqual(definition.header.structure_code, "2.00.01.010")
        self.assertEqual(definition.header.parent_name, "样例子组件")
        self.assertEqual(definition.header.parent_spec, "DEMO1000001-03、04")
        self.assertEqual(len(definition.items), 2)

    def test_legacy_finished_bom_finds_root_after_material_sheet_and_chinese_headers(self):
        workbook = Workbook()
        material = workbook.active
        material.title = "物料信息"
        material.append(["代码", "名称", "规格型号"])
        material.append(["1.ELC", "电气类", ""])
        root = workbook.create_sheet("DEMO1000001 样例设备 BOM")
        root.append(["标题"])
        root.append(["Serial number", "Material Code", "Part name*", "Drawing number/Model number*", "Specification*", "Vendor*", "Quantity*", "Unit"])
        root.append([1, "2.MEC", "模块一", "DEMO1000001-01", "", "", 1, "PCS"])
        root.append([2, "2.MEC", "模块二", "DEMO1000001-02", "", "", 1, "PCS"])
        for suffix in ("01", "02"):
            sheet = workbook.create_sheet(f"DEMO1000001-{suffix}模块BOM")
            sheet.append(["标题"])
            sheet.append(["Serial number", "代码", "名称", "规格型号", "描述", "Product name", "Product description", "商品品牌_FName", "计量单位组_FName", "单位用量"])
            sheet.append([1, f"C-{suffix}", f"子项{suffix}", f"SPEC-{suffix}", "", "", "", "品牌", "个", 2])
        buffer = BytesIO()
        workbook.save(buffer)

        package = read_bom_import_package(buffer.getvalue(), "旧版成品BOM.xlsx")

        self.assertEqual(package.source_format, "成品多工作表BOM")
        by_code = {definition.header.structure_code: definition for definition in package.definitions}
        self.assertEqual(set(by_code), {"DEMO1000001", "DEMO1000001-01", "DEMO1000001-02"})
        self.assertEqual(by_code["DEMO1000001-01"].items[0].child_code, "C-01")
        self.assertEqual(by_code["DEMO1000001-01"].items[0].quantity, "2")


class BomApprovalAndExportTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()

    def tearDown(self):
        self.session.close()

    def add_header(self, structure_code: str, kingdee_code: str = "", status: str = "待审批") -> BomHeader:
        header = BomHeader(
            structure_code=structure_code,
            kingdee_bom_code=kingdee_code,
            bom_name=f"{structure_code} BOM",
            parent_name=f"父项{structure_code}",
            parent_spec=f"SPEC-{structure_code}",
            unit="台",
            version="001",
            approval_status=status,
            jump_layer="",
            source_type="手动导入",
        )
        self.session.add(header)
        self.session.flush()
        self.session.add(
            BomItem(
                bom_header_id=header.id,
                bom_code=structure_code,
                bom_name=header.bom_name,
                version="001",
                parent_code=structure_code,
                parent_name=header.parent_name,
                parent_spec=header.parent_spec,
                child_code=f"{structure_code}-CHILD",
                child_name="子项",
                child_spec="CHILD-SPEC",
                quantity="2",
                unit="个",
                level="1",
                position="1",
            )
        )
        self.session.commit()
        return header

    def test_next_code_continues_after_existing_bom(self):
        self.add_header("P-OLD", "BOM000003", "已批准")

        self.assertEqual(next_kingdee_bom_code(self.session), "BOM000004")

    def test_multilevel_bom_requires_explicit_jump_layer_before_approval(self):
        parent = self.add_header("PARENT")
        self.add_header("PARENT-CHILD", "", "待审批")

        with self.assertRaisesRegex(ValueError, "跳层"):
            decide_bom_header(
                self.session,
                parent.id,
                BomApprovalDecisionRequest(action="批准", operator="PMC", jump_layer=""),
            )

        decided = decide_bom_header(
            self.session,
            parent.id,
            BomApprovalDecisionRequest(action="批准", operator="PMC", jump_layer="否"),
        )
        self.assertEqual(decided["approval_status"], "已批准")
        self.assertEqual(decided["kingdee_bom_code"], "BOM000001")
        self.assertEqual(decided["jump_layer"], "否")

    def test_approval_persists_module_as_terminal_independently_of_jump_layer(self):
        header = self.add_header("TERMINAL-MODULE")

        decided = decide_bom_header(
            self.session,
            header.id,
            BomApprovalDecisionRequest(
                action="批准",
                operator="PMC",
                jump_layer="否",
                module_as_terminal=True,
            ),
        )

        self.session.expire_all()
        stored = self.session.get(BomHeader, header.id)
        self.assertTrue(decided["module_as_terminal"])
        self.assertEqual(stored.jump_layer, "否")
        self.assertTrue(stored.module_as_terminal)

    def test_approval_keeps_manually_entered_kingdee_bom_code(self):
        header = self.add_header("P-MANUAL-CODE")

        decided = decide_bom_header(
            self.session,
            header.id,
            BomApprovalDecisionRequest(
                action="批准",
                operator="PMC",
                jump_layer="否",
                kingdee_bom_code="BOM-MANUAL-001",
            ),
        )

        self.assertEqual(decided["kingdee_bom_code"], "BOM-MANUAL-001")

    def test_approval_rejects_duplicate_manually_entered_kingdee_bom_code(self):
        existing = self.add_header("P-EXISTING-CODE", "BOM-MANUAL-002", "已批准")
        pending = self.add_header("P-DUPLICATE-CODE")

        with self.assertRaisesRegex(ValueError, "金蝶BOM代码已存在"):
            decide_bom_header(
                self.session,
                pending.id,
                BomApprovalDecisionRequest(
                    action="批准",
                    operator="PMC",
                    jump_layer="否",
                    kingdee_bom_code=existing.kingdee_bom_code,
                ),
            )

    def test_export_selected_approved_bom_uses_template_defaults(self):
        header = self.add_header("P-NEW", "BOM000004", "已批准")
        header.jump_layer = "否"
        self.session.commit()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "bom-模板.xlsx"
            output = root / "物料导入" / "BOM.xlsx"
            kingdee_template(template)

            result = export_approved_boms(
                self.session,
                [header.id],
                template_path=template,
                output_path=output,
            )

            workbook = load_workbook(output, data_only=False)
            sheet = workbook["BOM000004"]
            self.assertEqual(sheet.cell(6, 1).value, "BOM000004")
            self.assertEqual(sheet.cell(6, 2).value, "P-NEW")
            self.assertEqual(sheet.cell(6, 7).value, 100)
            self.assertEqual(sheet.cell(6, 9).value, "未使用")
            self.assertEqual(sheet.cell(6, 11).value, "未审核")
            self.assertEqual(sheet.cell(6, 13).value, "否")
            self.assertEqual(sheet.cell(9, 1).value, "P-NEW-CHILD")
            self.assertEqual(sheet.cell(9, 6).value, 0)
            self.assertEqual(sheet.cell(9, 7).value, 30)
            self.assertEqual(sheet.cell(9, 12).value, "通用")
            self.assertEqual(sheet.cell(9, 17).value, "普通件")
            self.assertEqual(result["rows"], 1)
            self.assertEqual(result["boms"], 1)

    def test_modified_exported_bom_returns_to_exportable_state_and_exports_latest_values(self):
        header = self.add_header("P-EDIT", "BOM000005", "已导出")
        header.jump_layer = "否"
        header.export_file = "旧版BOM.xlsx"
        self.session.commit()
        item = self.session.scalar(select(BomItem).where(BomItem.bom_header_id == header.id))

        updated = update_bom_item(
            item.id,
            BomItemRequest(
                bom_code=item.bom_code,
                child_code=item.child_code,
                quantity="7",
                status="使用中",
                remark="修改后重新导出",
            ),
            self.session,
        )

        self.session.refresh(header)
        self.assertEqual(updated["quantity"], "7")
        self.assertEqual(header.approval_status, "已批准")
        self.assertEqual(header.export_file, "")
        self.assertIn("待重新导出", header.approval_note)

        with TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "bom-模板.xlsx"
            output = root / "物料导入" / "BOM.xlsx"
            kingdee_template(template)

            export_approved_boms(
                self.session,
                [header.id],
                template_path=template,
                output_path=output,
            )

            workbook = load_workbook(output, data_only=False)
            self.assertEqual(workbook["BOM000005"].cell(9, 5).value, 7)
            workbook.close()

    def test_source_refresh_preserves_platform_approval_without_row_change_noise(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["[G]组别"])
        sheet.append(["组别代码", "组别名称"])
        sheet.append(["999", "成品"])
        sheet.append(["[P]产品"])
        sheet.append(["BOM代码", "代码", "物料名称", "规格型号", "单位", "数量", "成品率", "版本号", "使用状态", "类型", "审核状态", "备注", "跳层"])
        sheet.append(["BOM000001", "P-021", "父项", "P-SPEC", "台", 1, 100, "001", "未使用", 0, "未审核", 30, "否"])
        sheet.append(["[D]材料"])
        sheet.append(["代码", "物料名称", "规格型号", "单位", "数量"])
        sheet.append(["C-001", "子项", "C-SPEC", "个", 1])
        buffer = BytesIO()
        workbook.save(buffer)
        content = buffer.getvalue()

        import_bom_content(content, "BOM.xlsx", "source", self.session)
        header = self.session.scalar(select(BomHeader).where(BomHeader.kingdee_bom_code == "BOM000001"))
        decide_bom_header(
            self.session,
            header.id,
            BomApprovalDecisionRequest(action="批准", operator="PMC", jump_layer="否"),
        )
        import_bom_content(content, "BOM.xlsx", "source", self.session)

        refreshed = self.session.scalar(select(BomHeader).where(BomHeader.kingdee_bom_code == "BOM000001"))
        self.assertEqual(refreshed.approval_status, "已批准")
        self.assertEqual(refreshed.approved_by, "PMC")
        self.assertEqual(self.session.scalar(select(func.count()).select_from(BomChangeRecord)), 0)

    def test_existing_bom_allowed_manual_fields_survive_source_refresh(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["[G]组别"])
        sheet.append(["组别代码", "组别名称"])
        sheet.append(["999", "成品"])
        sheet.append(["[P]产品"])
        sheet.append(["BOM代码", "代码", "物料名称", "规格型号", "单位", "数量", "成品率", "版本号", "使用状态", "类型", "审核状态", "备注", "跳层"])
        sheet.append(["BOM000003", "P-024", "父项", "P-SPEC", "台", 1, 100, "001", "未使用", 0, "未审核", 30, "否"])
        sheet.append(["[D]材料"])
        sheet.append(["代码", "物料名称", "规格型号", "单位", "数量", "损耗率", "工位", "位置号"])
        sheet.append(["C-001", "子项", "C-SPEC", "个", 1, 0, 30, "A1"])
        buffer = BytesIO()
        workbook.save(buffer)
        content = buffer.getvalue()

        import_bom_content(content, "BOM.xlsx", "source", self.session)
        item = self.session.scalar(select(BomItem).where(BomItem.child_code == "C-001"))
        update_bom_item(
            item.id,
            BomItemRequest(
                bom_code=item.bom_code,
                bom_name=item.bom_name,
                version="002",
                parent_code=item.parent_code,
                parent_name=item.parent_name,
                parent_spec=item.parent_spec,
                child_code=item.child_code,
                child_name=item.child_name,
                child_spec=item.child_spec,
                child_brand=item.child_brand,
                quantity="3",
                unit=item.unit,
                level=item.level,
                position="B2",
                status="待维护",
                remark="现场调整用量",
                bom_note="整机试制版本",
            ),
            self.session,
        )

        import_bom_content(content, "BOM.xlsx", "source", self.session)

        refreshed_header = self.session.scalar(select(BomHeader).where(BomHeader.kingdee_bom_code == "BOM000003"))
        refreshed_item = self.session.scalar(select(BomItem).where(BomItem.bom_header_id == refreshed_header.id))
        self.assertTrue(refreshed_header.manual_override)
        self.assertEqual(refreshed_header.bom_note, "")
        self.assertEqual(refreshed_header.version, "001")
        self.assertTrue(refreshed_item.manual_override)
        self.assertEqual(refreshed_item.quantity, "3")
        self.assertEqual(refreshed_item.position, "A1")
        self.assertEqual(refreshed_item.status, "待维护")
        self.assertEqual(refreshed_item.remark, "现场调整用量")


if __name__ == "__main__":
    unittest.main()
