from __future__ import annotations

import unittest

from sqlalchemy import create_engine, inspect

from app.database import Base
from app import models as _models  # noqa: F401


class SupplyChainSchemaTests(unittest.TestCase):
    def test_bom_version_and_change_fields_are_persistable(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        inspector = inspect(engine)

        bom_header_columns = {column["name"] for column in inspector.get_columns("bom_headers")}
        change_columns = {column["name"] for column in inspector.get_columns("bom_change_records")}
        mrp_columns = {column["name"] for column in inspector.get_columns("mrp_run_items")}

        self.assertTrue({"is_current", "effective_from", "effective_to", "change_reason"}.issubset(bom_header_columns))
        self.assertTrue({"bom_header_id", "change_reason"}.issubset(change_columns))
        self.assertTrue({"required_date", "project_no", "project_name", "shortage_qty", "delay_days", "result_status"}.issubset(mrp_columns))

    def test_supply_chain_exception_table_is_created(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        columns = {column["name"] for column in inspect(engine).get_columns("supply_chain_exceptions")}

        self.assertTrue(
            {
                "source_module",
                "source_type",
                "source_id",
                "material_code",
                "project_no",
                "exception_type",
                "severity",
                "status",
                "message",
            }.issubset(columns)
        )


if __name__ == "__main__":
    unittest.main()
