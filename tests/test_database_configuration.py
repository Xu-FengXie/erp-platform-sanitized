import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.database import configure_sqlite_connection


class DatabaseConfigurationTests(unittest.TestCase):
    def test_sqlite_connection_uses_wal_and_waits_for_concurrent_writers(self):
        with TemporaryDirectory() as temp_dir:
            connection = sqlite3.connect(Path(temp_dir) / "test.db")
            try:
                configure_sqlite_connection(connection, None)

                self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 15000)
                self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 1)
            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
