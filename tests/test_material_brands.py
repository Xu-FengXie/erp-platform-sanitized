from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import materials_with_condition
from app.material_brands import (
    build_brand_translation_memory,
    refresh_material_brands,
    resolve_material_brand,
    resolve_material_brand_name,
)
from app.models import Material, MaterialBrand


def make_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


class MaterialBrandTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.temp_dir = TemporaryDirectory()

    def tearDown(self):
        self.session.close()
        self.temp_dir.cleanup()

    def workbook(self, rows: list[list[object]]) -> Path:
        path = Path(self.temp_dir.name) / "商品品牌.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Page1"
        for row in rows:
            sheet.append(row)
        book.save(path)
        return path

    def test_refresh_imports_code_name_and_remark(self):
        path = self.workbook([
            ["代码", "名称", "明细", "备注"],
            ["006", "米思米", True, "MISUMI"],
            ["198", "三星", True, "Samsung"],
        ])

        result = refresh_material_brands(self.session, path)

        rows = self.session.query(MaterialBrand).order_by(MaterialBrand.code).all()
        self.assertEqual(result["brands"], 2)
        self.assertEqual([(row.code, row.name, row.remark) for row in rows], [
            ("006", "米思米", "MISUMI"),
            ("198", "三星", "Samsung"),
        ])

    def test_resolve_matches_chinese_name_or_english_remark(self):
        self.session.add(MaterialBrand(code="006", name="米思米", remark="MISUMI"))
        self.session.commit()

        self.assertEqual(resolve_material_brand(self.session, "米思米", "").code, "006")
        self.assertEqual(resolve_material_brand(self.session, "", "misumi").name, "米思米")

    def test_resolve_name_accepts_one_clear_high_similarity_match(self):
        self.session.add_all([
            MaterialBrand(code="005", name="施耐德电气", remark="Schneider Electric"),
            MaterialBrand(code="006", name="米思米", remark="MISUMI"),
        ])
        self.session.commit()

        matched = resolve_material_brand_name(self.session, "施耐德电器")

        self.assertIsNotNone(matched)
        self.assertEqual(matched.code, "005")

    def test_resolve_name_rejects_ambiguous_or_low_similarity_matches(self):
        self.session.add_all([
            MaterialBrand(code="101", name="新光电气", remark="A"),
            MaterialBrand(code="102", name="新光电子", remark="B"),
        ])
        self.session.commit()

        self.assertIsNone(resolve_material_brand_name(self.session, "新光电机"))
        self.assertIsNone(resolve_material_brand_name(self.session, "完全不同品牌"))

    def test_refresh_rejects_duplicate_code_or_name(self):
        path = self.workbook([
            ["代码", "名称", "备注"],
            ["006", "米思米", "MISUMI"],
            ["006", "重复品牌", "DUPLICATE"],
        ])

        with self.assertRaisesRegex(ValueError, "重复品牌代码"):
            refresh_material_brands(self.session, path)

    def test_material_query_fills_brand_en_from_master_or_history_without_guessing(self):
        self.session.add_all([
            MaterialBrand(code="006", name="米思米", remark="MISUMI"),
            MaterialBrand(code="007", name="无英文品牌", remark=""),
        ])
        self.session.add_all([
            Material(
                code="1.MEC.1.001", name="测试物料", full_name="测试物料", spec="A",
                brand="米思米", product_name="", brand_en="", product_desc="",
                product_desc_en="", material_attr="外购", unit="个", category_prefix="1.MEC.1",
                category_full_name="机械", serial_number=1, serial_width=3,
                normalized_name="测试物料", normalized_spec="A", normalized_brand="米思米",
            ),
            Material(
                code="1.MEC.1.002", name="测试物料2", full_name="测试物料2", spec="B",
                brand="历史品牌", product_name="", brand_en="Historical Brand", product_desc="",
                product_desc_en="", material_attr="外购", unit="个", category_prefix="1.MEC.1",
                category_full_name="机械", serial_number=2, serial_width=3,
                normalized_name="测试物料2", normalized_spec="B", normalized_brand="历史品牌",
            ),
            Material(
                code="1.MEC.1.003", name="占位物料", full_name="占位物料", spec="C",
                brand="*", product_name="", brand_en="", product_desc="",
                product_desc_en="", material_attr="外购", unit="个", category_prefix="1.MEC.1",
                category_full_name="机械", serial_number=3, serial_width=3,
                normalized_name="占位物料", normalized_spec="C", normalized_brand="*",
            ),
            Material(
                code="1.MEC.1.004", name="英文品牌物料", full_name="英文品牌物料", spec="D",
                brand="JD", product_name="", brand_en="", product_desc="",
                product_desc_en="", material_attr="外购", unit="个", category_prefix="1.MEC.1",
                category_full_name="机械", serial_number=4, serial_width=3,
                normalized_name="英文品牌物料", normalized_spec="D", normalized_brand="JD",
            ),
        ])
        self.session.commit()

        memory = build_brand_translation_memory(self.session)
        self.assertEqual(memory["米思米"], "MISUMI")
        self.assertEqual(memory["历史品牌"], "Historical Brand")
        self.assertEqual(memory["jd"], "JD")
        self.assertNotIn("*", memory)

        rows = materials_with_condition(self.session, self.session.query(Material).order_by(Material.code).all())
        self.assertEqual([row["brand_en"] for row in rows], ["MISUMI", "Historical Brand", "", "JD"])

    def test_history_votes_are_aggregated_in_sql_without_losing_duplicates(self):
        from sqlalchemy import event

        for i, target in enumerate(("Second", "First", "First")):
            self.session.add(Material(code=f"M.{i}", name="Test", category_prefix="M",
                                      normalized_name="test", normalized_spec="", normalized_brand="样本",
                                      brand="样本", brand_en=target))
        self.session.commit()
        statements = []

        def record(_conn, _cursor, sql, _params, _context, _many):
            if "FROM materials" in sql:
                statements.append(sql)

        bind = self.session.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            self.assertEqual(build_brand_translation_memory(self.session)["样本"], "First")
        finally:
            event.remove(bind, "before_cursor_execute", record)
        self.assertEqual(len(statements), 1)
        self.assertIn("GROUP BY", statements[0])


if __name__ == "__main__":
    unittest.main()
