from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

import pymupdf

from app.drawing_compare import compare_files, fingerprint, ROOT


def make_pdf(text: str, author: str) -> bytes:
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((80, 80), text)
        document.set_metadata({"author": author})
        return document.tobytes()


class DrawingContentCompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def compare(self, first: bytes, second: bytes, kind: str):
        old, new = self.root / f"old.{kind}", self.root / f"new.{kind}"
        old.write_bytes(first)
        new.write_bytes(second)
        return compare_files(new, old, kind, self.root / "cache")

    def test_pdf_metadata_change_requires_review_but_small_dimension_change_is_different(self):
        self.assertEqual(self.compare(make_pdf("10.000 +/-0.01", "a"), make_pdf("10.000 +/-0.01", "b"), "pdf")["result"],
                         "内容重复但文件字节不同")
        self.assertEqual(self.compare(make_pdf("10.000 +/-0.01", "a"), make_pdf("10.001 +/-0.01", "a"), "pdf")["result"], "内容有差异")

    def test_pdf_later_page_is_compared(self):
        def document(label):
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((80, 80), "same first page")
                pdf.new_page().insert_text((80, 80), label)
                return pdf.tobytes()
        self.assertEqual(self.compare(document("second A"), document("second B"), "pdf")["result"], "内容有差异")

    def test_invalid_files_cannot_be_classified_as_content_duplicate(self):
        for kind in ("pdf", "dwg"):
            with self.subTest(kind=kind):
                self.assertEqual(self.compare(b"invalid first", b"invalid second", kind)["result"], "无法比对")

    def test_step_file_only_mode_never_reads_model_even_for_readable_step(self):
        from unittest.mock import patch
        with patch("app.drawing_compare.fingerprint", side_effect=AssertionError("STEP parser must not run")):
            result = compare_files(self.root / "new.step", self.root / "old.step", "step", self.root / "cache")
        self.assertEqual(result["result"], "未进行内容比对")
        self.assertIn("原文件归档", result["detail"])

    def test_real_dwg_entities_compared_after_metadata_change(self):
        converter = ROOT / "tools" / "libredwg-0.14" / "dwgread.exe"
        if not converter.is_file():
            self.skipTest("LibreDWG not installed")
        # Upstream LibreDWG reference files exercise real binary DWG decoding.
        fixtures = ROOT / "tests/fixtures/drawing_compare"
        original = (fixtures / "Line.dwg").read_bytes()
        metadata = original + b"\nnon-geometric export trailer\n"
        self.assertNotEqual(original, metadata)
        result = self.compare(original, metadata, "dwg")
        self.assertEqual(result["result"], "内容重复但文件字节不同", result)
        self.assertEqual(self.compare(original, (fixtures / "Arc.dwg").read_bytes(), "dwg")["result"], "内容有差异")

    def test_successful_summary_is_cached(self):
        path = self.root / "sample.pdf"
        path.write_bytes(make_pdf("same", "same"))
        cache = self.root / "cache"
        self.assertTrue(fingerprint(path, "pdf", cache)["available"])
        from unittest.mock import patch
        with patch("app.drawing_compare.subprocess.run", side_effect=AssertionError("cache should avoid a new process")):
            self.assertTrue(fingerprint(path, "pdf", cache)["available"])
