import json
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import material_management_filter_options, material_management_items
from app.models import Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


class MaterialManagementRemoteFilterTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        for index in range(1, 121):
            brand = "品牌A" if index <= 70 else "品牌B"
            unit = "个" if index % 2 else "套"
            code = f"1.MEC.1.01.{index:03d}"
            self.session.add(Material(
                code=code,
                name=f"物料{index:03d}",
                spec=f"SPEC-{index:03d}",
                brand=brand,
                unit=unit,
                category_prefix="1.MEC.1.01",
                normalized_name=f"物料{index:03d}",
                normalized_spec=f"spec-{index:03d}",
                normalized_brand=brand,
                stock_qty=str(index),
            ))
        self.session.commit()

    def test_header_filter_counts_all_rows_before_pagination(self):
        result = material_management_items(
            column_filters=json.dumps({"brand": ["品牌B"]}, ensure_ascii=False),
            page=1,
            page_size=20,
            session=self.session,
        )

        self.assertEqual(result["total"], 50)
        self.assertEqual(len(result["rows"]), 20)
        self.assertTrue(all(row["brand"] == "品牌B" for row in result["rows"]))

    def test_filter_options_come_from_all_rows_and_respect_other_columns(self):
        result = material_management_filter_options(
            column="brand",
            column_filters=json.dumps({"unit": ["个"]}, ensure_ascii=False),
            session=self.session,
        )

        self.assertEqual(result["values"], ["品牌A", "品牌B"])
        self.assertEqual(result["matched_rows"], 60)

    def test_header_sort_runs_before_pagination(self):
        result = material_management_items(
            sort_field="name",
            sort_direction="desc",
            page=1,
            page_size=5,
            session=self.session,
        )

        self.assertEqual([row["name"] for row in result["rows"]], [
            "物料120", "物料119", "物料118", "物料117", "物料116",
        ])


if __name__ == "__main__":
    unittest.main()
