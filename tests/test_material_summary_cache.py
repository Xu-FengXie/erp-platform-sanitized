from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.material_summary_cache import MaterialSummaryCache


class MaterialSummaryCacheTests(unittest.TestCase):
    def test_cache_never_returns_result_from_before_another_writer_committed(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "data.sqlite")) as writer:
            writer.execute("CREATE TABLE items (id INTEGER)")
            writer.commit()
            cache = MaterialSummaryCache(Path(tmp) / "data.sqlite")
            try:
                calls = []

                def read():
                    calls.append(1)
                    return {"total": writer.execute("SELECT COUNT(*) FROM items").fetchone()[0]}

                self.assertEqual(cache.get("", read), {"total": 0})
                self.assertEqual(cache.get("", read), {"total": 0})
                self.assertEqual(len(calls), 1)
                writer.execute("INSERT INTO items VALUES (1)")
                writer.commit()
                self.assertEqual(cache.get("", read), {"total": 1})
                self.assertEqual(len(calls), 2)
            finally:
                cache.close()
