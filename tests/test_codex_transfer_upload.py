from __future__ import annotations

from io import BytesIO
from pathlib import Path
import unittest
import shutil
from unittest.mock import patch

from openpyxl import Workbook

from app.main import (
    convert_codex_transfer_to_xlsx,
    create_codex_transfer_file,
    detect_codex_transfer_modules,
    kingdee_export_header_caption,
    safe_codex_transfer_upload_name,
    store_codex_transfer_upload,
)

# Some Windows sandbox profiles allow TemporaryDirectory() to create a folder
# but deny writes inside it. Use a plain project-local fixture directory.
PROJECT_TEMP_DIR = Path(__file__).resolve().parent / ".tmp" / "manual"


class CodexTransferUploadTests(unittest.TestCase):
    def test_kingdee_internal_headers_use_schema_captions(self):
        captions = {
            "FNumber": "代码",
            "FComBrandID": "商品品牌",
        }

        self.assertEqual(kingdee_export_header_caption("FNumber", captions), "代码")
        self.assertEqual(
            kingdee_export_header_caption("FComBrandID_FName", captions),
            "商品品牌_FName",
        )
        self.assertEqual(kingdee_export_header_caption("Unknown", captions), "Unknown")

    def workbook_bytes(self) -> bytes:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "物料"
        sheet.append(["物料代码", "物料名称"])
        sheet.append(["1.ELC.1.001", "测试物料"])
        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    def test_selected_file_is_stored_and_converted_with_original_display_name(self):
        folder = self.fixture_folder("upload-flow")
        upload_dir = folder / "uploads"
        transfer_dir = folder / "transfers"
        with (
            patch("app.main.CODEX_TRANSFER_UPLOAD_DIR", upload_dir),
            patch("app.main.CODEX_TRANSFER_DIR", transfer_dir),
        ):
            source = store_codex_transfer_upload(r"C:\fakepath\物料清单.xlsx", self.workbook_bytes())
            item = create_codex_transfer_file(source, display_name="物料清单.xlsx", source_mode="manual_upload")

            self.assertTrue(source.is_file())
            self.assertTrue(Path(item["converted_path"]).is_file())
            self.assertEqual(item["name"], "物料清单.xlsx")
            self.assertEqual(item["source_mode"], "manual_upload")

    def test_upload_name_rejects_non_spreadsheet_files(self):
        self.assertEqual(safe_codex_transfer_upload_name(r"C:\fakepath\BOM.xlsm"), "BOM.xlsm")
        with self.assertRaisesRegex(Exception, "只支持"):
            safe_codex_transfer_upload_name("说明.txt")

    def test_damaged_xlsx_falls_back_to_excel_compatibility_reader(self):
        folder = self.fixture_folder("damaged-reader")
        source = folder / "damaged.xlsx"
        target = folder / "converted.xlsx"
        source.write_bytes(b"PK\x03\x04damaged")
        fallback = Workbook()
        fallback.active.append(["进展", "项目", "需求人", "物料编码", "OA单号", "PR单号", "PO单号"])
        with patch("app.main.workbook_from_openpyxl", side_effect=TypeError("broken styles")), patch(
            "app.main.approved_workbook_reader", return_value=fallback
        ) as excel_reader:
            convert_codex_transfer_to_xlsx(source, target)
        excel_reader.assert_called_once_with(source)
        self.assertTrue(target.is_file())

    def test_locked_conversion_target_keeps_previous_transfer_file(self):
        folder = self.fixture_folder("locked-target")
        source = folder / "source.xlsx"
        target = folder / "transfer.xlsx"
        source.write_bytes(self.workbook_bytes())
        target.write_bytes(self.workbook_bytes())
        original_bytes = target.read_bytes()

        with patch("app.main.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(RuntimeError, "中转文件被占用"):
                convert_codex_transfer_to_xlsx(source, target)

        self.assertEqual(target.read_bytes(), original_bytes)
        self.assertEqual(list(target.parent.glob(".*.tmp")), [])

    def test_retired_progress_workbook_is_not_detected_for_binding(self):
        modules = detect_codex_transfer_modules(
            ["进行中", "定制件", "删除的"],
            ["进展", "项目", "需求人", "物料编码", "OA单号", "PR单号", "PO单号"],
        )
        self.assertNotIn("material_progress", modules)

    def fixture_folder(self, name: str) -> Path:
        folder = PROJECT_TEMP_DIR / name
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        return folder


if __name__ == "__main__":
    unittest.main()
