from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app import kingdee_material_units as units


class MaterialUnitCleanupTests(unittest.TestCase):
    def make_source(self, root):
        path = root / "material.xls"
        book = Workbook()
        sheet = book.active
        sheet.title = "Page1"
        sheet.append(["代码", "计量单位组_FName", "采购计量单位_FName", "产品描述", "单位换算率"])
        sheet.append(["M001", " 个\r\n ", "10个/\n包\t", "保留\n换行 ", 10])
        sheet.append(["M002", "个", "套", "=1+2", 1])
        schema = book.create_sheet("t_Schema")
        schema.append(["FCaption", "FValueType"])
        schema.append(["计量单位组", "text"])
        book.save(path)
        book.close()
        return path

    def test_cleans_only_unit_data_and_keeps_backup_and_source_format(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = self.make_source(root)
            before = path.read_bytes()
            result = units.clean_material_export_units(path, root / "backups")
            book = load_workbook(BytesIO(path.read_bytes()), data_only=False)
            self.assertEqual(book["Page1"]["B2"].value, "个")
            self.assertEqual(book["Page1"]["C2"].value, "10个/包")
            self.assertEqual(book["Page1"]["D2"].value, "保留\n换行 ")
            self.assertEqual(book["Page1"]["D3"].value, "=1+2")
            self.assertEqual(book["Page1"]["E2"].value, 10)
            self.assertEqual(book["t_Schema"]["A2"].value, "计量单位组")
            self.assertEqual(result["changed_cells"], 2)
            self.assertEqual(Path(result["backup"]).read_bytes(), before)
            book.close()
            cleaned = path.read_bytes()
            self.assertEqual(units.clean_material_export_units(path, root / "backups")["changed_cells"], 0)
            self.assertEqual(path.read_bytes(), cleaned)

    def test_validation_failure_preserves_original(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = self.make_source(root)
            original = path.read_bytes()
            with patch.object(units, "_write_patches", return_value=None):
                with self.assertRaisesRegex(ValueError, "校验"):
                    units.clean_material_export_units(path, root / "backups")
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(list(root.glob(".*.units*")))

    def test_schema_field_codes_resolve_to_unit_captions(self):
        snapshot = {
            "Page1": [["FNumber", "FUnitGroupID_FName", "FUnitID_FName"], ["M001", "个\r\n", "个\r"]],
            "t_Schema": [["FType", "FFieldName", "FCaption", "FPage"],
                         ["FieldInfo", "FUnitGroupID", "计量单位组", 1],
                         ["FieldInfo", "FUnitID", "基本计量单位", 1]],
        }
        self.assertEqual(units.unit_cell_patches(snapshot), {"Page1": [(2, 2, "个"), (2, 3, "个")]})

    def test_barcode_and_scale_unit_fields_are_also_cleaned(self):
        snapshot = {"Page1": [["条码标签打印单位_FGroupName", "电子秤导出单位_FGroupName"], ["个\r\n", "个\r\n"]]}
        self.assertEqual(units.unit_cell_patches(snapshot), {"Page1": [(2, 1, "个"), (2, 2, "个")]})

    def test_non_material_export_does_not_run_cleanup(self):
        from app import main
        from app.kingdee_data_export import KINGDEE_EXPORT_DEFINITIONS
        with patch.object(main, "clean_material_export_units") as cleanup, \
             patch.object(main, "SessionLocal") as session, \
             patch.object(main, "refresh_kingdee_export_transfer", return_value={}) as refresh:
            main.process_kingdee_export_file(KINGDEE_EXPORT_DEFINITIONS["requested"], Path("requested.xls"))
        cleanup.assert_not_called()
        refresh.assert_called_once()

    def test_material_source_is_cleaned_before_transfer_refresh(self):
        from app import main
        from app.kingdee_data_export import KINGDEE_EXPORT_DEFINITIONS
        calls = []
        with patch.object(main, "clean_material_export_units", side_effect=lambda *a: calls.append("clean") or {"changed_cells": 3}) as cleanup, \
             patch.object(main, "SessionLocal"), \
             patch.object(main, "refresh_kingdee_export_transfer", side_effect=lambda *a: calls.append("refresh") or {}):
            result = main.process_kingdee_export_file(KINGDEE_EXPORT_DEFINITIONS["material"], Path("material.xls"))
        self.assertEqual(calls, ["clean", "refresh"])
        self.assertEqual(result["unit_cleanup"]["changed_cells"], 3)
        self.assertEqual(cleanup.call_args.args[0], Path("material.xls"))

    def test_cleanup_failure_stops_transfer_sync(self):
        from app import main
        from app.kingdee_data_export import KINGDEE_EXPORT_DEFINITIONS
        with patch.object(main, "clean_material_export_units", side_effect=ValueError("校验失败")), \
             patch.object(main, "refresh_kingdee_export_transfer") as refresh:
            with self.assertRaisesRegex(ValueError, "校验失败"):
                main.process_kingdee_export_file(KINGDEE_EXPORT_DEFINITIONS["material"], Path("material.xls"))
        refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
