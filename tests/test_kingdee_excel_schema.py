import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.kingdee_excel_schema import repair_material_schema_file, schema_text_patches


class KingdeeExcelSchemaTests(unittest.TestCase):
    def test_legacy_text_uses_unicode_bounded_type_without_256_space_path(self):
        rows = [["FType", "FKey", "FValueType", "FPrecision"],
                ["FieldInfo", "F_103", "text", "999"],
                ["FieldInfo", "F_102", "text", "999"],
                ["FieldInfo", "FNumber", " Varchar(255)", "255"]]
        original = [row[:] for row in rows]
        self.assertEqual(schema_text_patches(rows), [(2, 3, "nvarchar(999)"), (3, 3, "nvarchar(999)")])
        self.assertEqual(rows, original)

    def test_fixed_schema_is_idempotent(self):
        self.assertEqual(schema_text_patches([["FType", "FValueType", "FPrecision"],
                                             ["FieldInfo", "nvarchar(999)", "999"]]), [])

    def test_unsupported_lengths_fail_instead_of_truncating(self):
        for precision in ("", "bad", "0", "8000"):
            with self.subTest(precision=precision), self.assertRaises(ValueError):
                schema_text_patches([["FType", "FValueType", "FPrecision"],
                                     ["FieldInfo", "text", precision]])

    def test_invalid_workbook_has_readable_error_and_is_not_changed(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "broken.xls"
            source.write_bytes(b"not an Excel workbook")
            with self.assertRaisesRegex(ValueError, "不是有效的 XLS"):
                repair_material_schema_file(source, Path(folder) / "backups")
            self.assertEqual(source.read_bytes(), b"not an Excel workbook")
            self.assertFalse((Path(folder) / "backups").exists())


if __name__ == "__main__":
    unittest.main()
