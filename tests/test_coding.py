from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.coding import clean_text, next_material_code
from app.database import Base
from app.main import material_risk_assessment, rules


class MaterialSerialWidthTests(unittest.TestCase):
    def test_clean_text_removes_whitespace_around_embedded_line_breaks(self):
        self.assertEqual(clean_text("ABC  \n  DEF\t"), "ABC\nDEF")

    def test_clean_text_removes_invisible_characters_inside_text(self):
        self.assertEqual(clean_text("air guide\u200b plate\ufeff02"), "air guide plate02")

    def test_clean_text_removes_non_printing_control_characters_without_flattening_lines(self):
        self.assertEqual(clean_text("A\x00B\nC\x07D"), "AB\nCD")

    def test_mixed_serial_widths_under_one_parent_stop_code_generation(self):
        suggestion = next_material_code(
            "1.ELC.2.3.10",
            [(1, 3), (2, 3), (1000, 4)],
        )

        self.assertEqual(suggestion.code, "")
        self.assertEqual(suggestion.status, "需维护")
        self.assertIn("同一上级分类", suggestion.note)

    def test_three_digit_category_keeps_three_digit_serials(self):
        suggestion = next_material_code(
            "1.ELC.2.3.10",
            [(1, 3), (2, 3)],
        )

        self.assertEqual(suggestion.code, "1.ELC.2.3.10.003")

    def test_existing_four_digit_category_keeps_four_digit_serials(self):
        suggestion = next_material_code(
            "1.MEC.6.1.01",
            [(1, 4), (2, 4)],
        )

        self.assertEqual(suggestion.code, "1.MEC.6.1.01.0003")

    def test_empty_category_starts_with_three_digits(self):
        suggestion = next_material_code("1.ELC.2.3.10", [])

        self.assertEqual(suggestion.code, "1.ELC.2.3.10.001")

    def test_mixed_serial_width_status_is_high_risk(self):
        assessment = material_risk_assessment(
            duplicate_risk={"items": []},
            missing=[],
            empty_char_warnings=[],
            category_exists=True,
            suggestion_status="需维护",
        )

        self.assertEqual(assessment["level"], "高风险")
        self.assertFalse(assessment["allow_create"])

    def test_rule_page_explains_parent_category_serial_width_consistency(self):
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            future=True,
        )
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine, future=True)()

        result = rules(session=session)

        self.assertTrue(any("同一上级分类" in item for item in result["recommendations"]))
        serial_rule = next(item for item in result["details"] if item["rule"] == "物料流水号")
        self.assertIn("位数必须一致", serial_rule["explain"])


if __name__ == "__main__":
    unittest.main()
