from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from app.main import (
    BomHeaderUpdateRequest,
    BomItemRequest,
    build_bom_multilevel,
    build_draft_module_bom_workbook,
    bom_detail_workbook,
    update_bom_header,
)
from app.models import BomChangeRecord, BomHeader, BomItem
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app.database import Base


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def write_formula_template(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "原始草稿"
    sheet.append([
        None, "父级物料代码", "P-001", "名称", "=XLOOKUP(C1,物料!A:A,物料!B:B)",
        "规格型号", "=XLOOKUP(C1,物料!A:A,物料!C:C)", "BOM编号", "", "", "", "",
    ])
    sheet.append([
        "序号", "物料代码", "名称", "规格型号", "描述", "Product name",
        "Product description", "供应商", "Brand", "单位", "单位用量", "备注",
    ])
    sheet.cell(3, 1).value = '=IF(B3<>0,ROW()-2,"")'
    sheet.cell(3, 3).value = ArrayFormula(
        ref="C3:J3", text='=XLOOKUP(SINGLE(B:B),物料!A:A,物料!B:I,"")'
    )
    sheet.cell(3, 2).value = "OLD-CODE"
    sheet.cell(3, 11).value = 99
    sheet.row_dimensions[2].height = 16.5
    sheet.row_dimensions[3].height = 16.5
    workbook.save(path)
    workbook.close()


class BomRequestedFixTests(unittest.TestCase):
    def tearDown(self):
        self.session.close() if hasattr(self, "session") else None

    def test_export_uses_template_formula_structure_and_fixed_rows(self):
        with TemporaryDirectory() as folder:
            template = Path(folder) / "草稿模板.xlsx"
            write_formula_template(template)
            workbook = build_draft_module_bom_workbook(
                [{
                    "structure_code": "P-001",
                    "bom_name": "父项 BOM",
                    "parent_name": "父项",
                    "parent_spec": "P-SPEC",
                    "rows": [{"child_code": "NEW-CODE", "quantity": "2", "remark": "备注"}],
                }],
                template_path=template,
            )
            sheet = workbook.active
            self.assertEqual(sheet["E1"].value, "=XLOOKUP(C1,物料!A:A,物料!B:B)")
            self.assertEqual(sheet["C3"].value.text, '=XLOOKUP(SINGLE(B:B),物料!A:A,物料!B:I,"")')
            self.assertEqual(sheet["C3"].value.ref, "C3:J3")
            self.assertEqual(sheet["C4"].value.text, '=XLOOKUP(SINGLE(B:B),物料!A:A,物料!B:I,"")')
            self.assertEqual(sheet["C4"].value.ref, "C4:J4")
            self.assertEqual(sheet["B3"].value, "NEW-CODE")
            self.assertEqual(sheet["K3"].value, 2)
            self.assertEqual(sheet["L3"].value, "备注")
            self.assertEqual(sheet.row_dimensions[104].height, 16.5)
            workbook.close()

    def test_comprehensive_export_sets_a_fixed_detail_row_height(self):
        workbook = bom_detail_workbook({
            "title": "综合BOM",
            "columns": [{"key": "code", "label": "物料代码"}],
            "rows": [{"code": "MAT-001"}],
        })
        self.assertEqual(workbook.active.row_dimensions[2].height, 20)
        workbook.close()

    def test_continue_module_expands_during_export_without_ui_click(self):
        rows = [
            BomItem(bom_code="A", parent_code="A", child_code="B", quantity="2", level="1"),
            BomItem(bom_code="B", parent_code="B", child_code="C", quantity="3", level="1"),
        ]
        result = build_bom_multilevel(rows, "A", terminal_module_codes=set())
        self.assertIn("A > B > C", {row["path"] for row in result["rows"]})

    def test_update_bom_header_changes_identity_and_references(self):
        self.session = make_session()
        module = BomHeader(
            structure_code="MOD-001", bom_name="旧模块", parent_name="旧模块",
            parent_spec="OLD", unit="个", version="001", is_current=True,
            approval_status="待审批",
        )
        parent = BomHeader(
            structure_code="FG-001", bom_name="父项", parent_name="父项",
            is_current=True, approval_status="待审批",
        )
        self.session.add_all([module, parent])
        self.session.flush()
        self.session.add_all([
            BomItem(
                bom_header_id=module.id, bom_code="MOD-001", parent_code="MOD-001",
                child_code="MAT-001", quantity="1", unit="个", level="1",
            ),
            BomItem(
                bom_header_id=parent.id, bom_code="FG-001", parent_code="FG-001",
                child_code="MOD-001", quantity="1", unit="个", level="1",
            ),
        ])
        self.session.commit()

        result = update_bom_header(self.session, module.id, BomHeaderUpdateRequest(
            structure_code="MOD-002", bom_name="新模块", parent_name="新模块",
            kingdee_bom_code="BOM-002", parent_spec="NEW", unit="套", version="002", bom_note="已修改",
        ))

        item = self.session.scalar(select(BomItem).where(BomItem.bom_header_id == module.id))
        parent_ref = self.session.scalar(select(BomItem).where(BomItem.bom_header_id == parent.id))
        change = self.session.scalar(select(BomChangeRecord).where(
            BomChangeRecord.bom_header_id == module.id,
            BomChangeRecord.action_type == "BOM头信息修改",
        ))
        self.assertEqual(result["structure_code"], "MOD-002")
        self.assertEqual(result["kingdee_bom_code"], "BOM-002")
        self.assertEqual(result["bom_name"], "新模块")
        self.assertEqual(item.bom_code, "MOD-002")
        self.assertEqual(item.parent_code, "MOD-002")
        self.assertEqual(item.version, "002")
        self.assertEqual(parent_ref.child_code, "MOD-002")
        self.assertIsNotNone(change)


if __name__ == "__main__":
    unittest.main()
