from io import BytesIO
import unittest

from openpyxl import Workbook, load_workbook

from app.main import (
    build_draft_module_bom_workbook,
    read_bom_import_package,
)
from scripts.import_draft_boms import is_importable_draft_workbook


def draft_workbook_bytes() -> bytes:
    workbook = Workbook()
    first = workbook.active
    first.title = "模块一"
    second = workbook.create_sheet("模块二")
    for sheet, parent_code, child_code in (
        (first, "2.00.02.002", "1.OPT.3.2.07.003"),
        (second, "", "NEW-MATERIAL-001"),
    ):
        sheet.append([None, "父级物料代码", parent_code, "名称", "父项名称公式", "规格型号", "父项规格公式", "BOM编号", None, None, None, None])
        sheet.append(["序号", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "供应商", "Brand", "单位", "单位用量", "备注"])
        sheet.append(["=IF(B3<>0,ROW()-2,\"\")", child_code, "物料名称", "MODEL-001", "描述", "Product", "Description", "供应商", "Brand", "个", 2, "备注"])
        sheet.append(["=IF(B4<>0,ROW()-2,\"\")", None, None, 0, 0, 0, 0, "*", 0, "个", 1, None])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def duplicate_draft_workbook_bytes() -> bytes:
    workbook = Workbook()
    for sheet_name, parent_code in (("模块A", "M-001"), ("模块B", "M-001"), ("模块C", ""), ("模块D", "")):
        sheet = workbook.create_sheet(sheet_name)
        sheet.append([None, "父级物料代码", parent_code, "名称", "模块", "规格型号", "S-1", "BOM编号", None, None, None, None])
        sheet.append(["序号", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "供应商", "Brand", "单位", "单位用量", "备注"])
        quantity = 1 if sheet_name != "模块B" else 2
        sheet.append([1, "M-CHILD", "子件", "MODEL", "描述", "Product", "Description", "供应商", "Brand", "个", quantity, ""])
    workbook.remove(workbook.worksheets[0])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def duplicate_child_draft_workbook_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "模块重复子项"
    sheet.append([None, "父级物料代码", "M-001", "名称", "模块", "规格型号", "S-1", "BOM编号", None, None, None, None])
    sheet.append(["序号", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "供应商", "Brand", "单位", "单位用量", "备注"])
    sheet.append([1, "M-CHILD", "子件", "MODEL", "描述", "Product", "Description", "供应商", "Brand", "个", 2, "安装位A"])
    sheet.append([2, "M-CHILD", "子件", "MODEL", "描述", "Product", "Description", "供应商", "Brand", "个", 3, "安装位B"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def comprehensive_quantity_draft_workbook_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "服务器柜"
    sheet.append([None, "父级物料代码", "2.DEMO.01.01.001", "名称", "服务器柜", "规格型号", "DEMO-CAB-71"])
    sheet.append(["序号", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "供应商", "Brand", "单位", "综合用量", "备注"])
    sheet.append([1, "1.ELC.1.9.01.003", "电涌保护器", "iPRU 40r 2P", "描述", "Surge", "Description", "施耐德", "Schneider", "个", 4, "通用"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


class BomDraftFormatTests(unittest.TestCase):
    def test_draft_import_ignores_excel_lock_files(self):
        self.assertFalse(is_importable_draft_workbook("~$DemoSys1001.xlsx"))
        self.assertTrue(is_importable_draft_workbook("DemoSys1001.xlsx"))

    def test_draft_workbook_reads_each_sheet_as_single_level_module_bom(self):
        package = read_bom_import_package(draft_workbook_bytes(), "示例模组A.xlsx")

        self.assertEqual(package.source_format, "草稿模块BOM")
        self.assertEqual(len(package.definitions), 2)
        self.assertEqual(package.definitions[0].header.structure_code, "2.00.02.002")
        self.assertTrue(package.definitions[1].header.structure_code.startswith("DRAFT.示例模组A."))
        self.assertEqual(len(package.definitions[0].items), 1)
        self.assertEqual(package.definitions[0].items[0].level, "1")
        self.assertEqual(package.definitions[0].items[0].quantity, "2")
        self.assertEqual(package.definitions[0].items[0].child_name, "")
        self.assertEqual(package.definitions[0].items[0].child_spec, "")

    def test_draft_export_keeps_fixed_headers_and_formula_shapes(self):
        workbook = build_draft_module_bom_workbook(
            [
                {
                    "structure_code": "2.00.02.002",
                    "bom_name": "模块一 BOM",
                    "parent_name": "模块一",
                    "parent_spec": "SPEC-1",
                    "kingdee_bom_code": "",
                    "rows": [
                        {
                            "child_code": "M-001",
                            "child_name": "物料名称",
                            "child_spec": "MODEL-001",
                            "child_description": "描述",
                            "child_product_name": "Product",
                            "child_product_description": "Description",
                            "child_supplier": "供应商",
                            "child_brand_en": "Brand",
                            "unit": "个",
                            "quantity": "2",
                            "remark": "备注",
                        }
                    ],
                }
            ]
        )

        self.assertEqual(workbook.sheetnames, ["模块一 BOM"])
        sheet = workbook.active
        self.assertEqual([sheet.cell(2, col).value for col in range(1, 13)], [
            "序号", "物料代码", "名称", "规格型号", "描述", "Product name",
            "Product description", "供应商", "Brand", "单位", "单位用量", "备注",
        ])
        self.assertEqual(sheet["A3"].value, '=IF(B3<>0,ROW()-2,"")')
        self.assertEqual(sheet["C3"].value.text, '=_xlfn.XLOOKUP(_xlfn.SINGLE(B:B),[1]物料!$A:$A,[1]物料!$B:$I,"")')
        self.assertEqual(sheet["C3"].value.ref, "C3:J3")
        self.assertEqual(sheet["K3"].value, 2)
        self.assertEqual(sheet.max_row, 104)
        self.assertEqual(sheet.row_dimensions[2].height, 16.5)
        self.assertEqual(sheet.row_dimensions[3].height, 16.5)
        self.assertEqual(sheet.row_dimensions[104].height, 16.5)
        self.assertEqual(sheet["A104"].value, '=IF(B104<>0,ROW()-2,"")')
        self.assertEqual(sheet["C104"].value.text, '=_xlfn.XLOOKUP(_xlfn.SINGLE(B:B),[1]物料!$A:$A,[1]物料!$B:$I,"")')
        self.assertEqual(sheet.freeze_panes, "A5")

    def test_draft_reader_keeps_only_one_module_when_sources_share_the_same_code(self):
        package = read_bom_import_package(duplicate_draft_workbook_bytes(), "草稿设备.xlsx")

        shared_code_definitions = [
            definition for definition in package.definitions
            if definition.header.structure_code == "M-001"
        ]
        self.assertEqual(len(shared_code_definitions), 1)
        self.assertEqual(shared_code_definitions[0].items[0].quantity, "1")
        self.assertGreaterEqual(package.skipped_rows, 1)

    def test_draft_reader_combines_duplicate_children_within_the_same_level(self):
        package = read_bom_import_package(duplicate_child_draft_workbook_bytes(), "模块重复子项.xlsx")

        items = package.definitions[0].items
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].child_code, "M-CHILD")
        self.assertEqual(items[0].quantity, "5")
        self.assertEqual(items[0].remark, "安装位A；安装位B")
        self.assertGreaterEqual(package.skipped_rows, 1)

    def test_draft_reader_uses_comprehensive_quantity_column(self):
        package = read_bom_import_package(
            comprehensive_quantity_draft_workbook_bytes(),
            "2.DEMO.01.01.001样例机柜DEMO-CAB-71.xlsx",
        )

        self.assertEqual(package.definitions[0].items[0].quantity, "4")


if __name__ == "__main__":
    unittest.main()
