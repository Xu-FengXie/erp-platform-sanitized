import sqlite3
import unittest
from datetime import datetime

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.material_table_query import query_material_table
from app.models import Material
from app.table_filters import table_page


class MaterialTableQueryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        Material.__table__.create(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.session.close)
        self.base = select(Material).order_by(Material.code)

    def add_material(self, code, **overrides):
        self.session.add(Material(**({
            "code": code, "name": "Part " + code, "category_prefix": "1.A",
            "unit": "EA", "normalized_name": "internal", "normalized_spec": "",
            "normalized_brand": "", "created_at": datetime(2026, 11, 26),
        } | overrides)))

    def query(self, **kwargs):
        return query_material_table(self.session, self.base, **kwargs)

    def test_global_filter_discovery_other_filters_and_clear(self):
        for i in range(230):
            self.add_material(f"M{i:03}", unit="SET" if i >= 220 else "EA")
        self.add_material("M999", unit="SET", category_prefix="1.B")
        self.add_material("M998", name="Excluded", unit="SET")
        self.session.flush()
        self.base = self.base.where(
            Material.category_prefix == "1.A", Material.material_status == "\u4f7f\u7528\u4e2d",
            Material.name.like("Part%"),
        )
        options = self.query(option_column="code", column_filters='{"code":[],"unit":["SET"]}', page_size=3)
        self.assertEqual(options, {"column": "code", "matched_rows": 10, "values": [f"M{i:03}" for i in range(220, 230)]})
        result = self.query(page=1, page_size=3, column_filters='{"code":["M228"],"unit":["SET"]}')
        self.assertEqual((result["total"], [row.code for row in result["rows"]]), (1, ["M228"]))
        cleared = self.query(page=2, page_size=3, column_filters="{}")
        self.assertEqual((cleared["total"], [row.code for row in cleared["rows"]]), (230, ["M003", "M004", "M005"]))
        last = self.query(page=99, page_size=1000, column_filters='{"unit":["EA","SET"]}')
        self.assertEqual((last["page"], last["page_size"], last["pages"], len(last["rows"])), (2, 200, 2, 30))

    def test_zero_selection_and_zero_match_keep_valid_pagination(self):
        self.add_material("A")
        for filters in ('{"unit":[]}', '{"unit":["not found"]}'):
            with self.subTest(filters=filters):
                self.assertEqual(self.query(page=99, page_size=0, column_filters=filters), {
                    "rows": [], "total": 0, "page": 1, "pages": 1, "page_size": 1,
                })
                self.assertEqual(self.query(option_column="spec", column_filters=filters), {
                    "column": "spec", "values": [], "matched_rows": 0,
                })

    def test_cleaned_text_blanks_names_and_status(self):
        self.add_material("A", name="\u200b\u9600\r\n \t 02.0 \u3000", brand="ACME", brand_en="", source_row=None)
        self.add_material("B", name="\u9600\n02.0", brand="ACME", brand_en="\u3000ACME\u200b", source_row=9,
                          material_status="\u5df2\u7981\u7528")
        self.add_material("C", name="\u9600\n02.0", brand="Other", brand_en="\u201c\u201d", source_row=12)
        cases = (
            ('{"name":["\\u9600\\n02.0"],"material_status":["\\u5df2\\u7981\\u7528"]}', ["B"]),
            ('{"brand_en":[""]}', ["A", "C"]),
            ('{"brand_en":["ACME","ACME"]}', ["B"]),
            ('{"brand_en":["acme"]}', []),
            ('{"source_row":[null,"9.0"]}', ["A", "B"]),
        )
        for filters, expected in cases:
            with self.subTest(filters=filters):
                result = self.query(page=1, column_filters=filters)
                self.assertEqual([row.code for row in result["rows"]], expected)
        self.assertEqual(self.query(option_column="brand_en")["values"], ["", "ACME"])

    def test_sql_sort_matches_legacy_decimal_natural_and_empty_order(self):
        values = ("9007199254740993", "9007199254740992", "1,200", "1.2e3", "-0.2",
                  "v10", "V02", "v2", "Stra\u00dfe3", "STRASSE03", "\u9600\uff12", "\u960010",
                  "\u200b", "''", "-1e-9999", "1e9999", "NaN")
        for i, spec in reversed(list(enumerate(values))):
            self.add_material(f"M{i:02}", spec=spec)
        legacy = [{"code": f"M{i:02}", "spec": spec} for i, spec in enumerate(values)]
        for direction in ("asc", "desc"):
            for page in (1, 2, 3, 4):
                with self.subTest(direction=direction, page=page):
                    args = {"sort_field": "spec", "sort_direction": direction, "page": page, "page_size": 5}
                    expected = table_page(legacy, allowed={"spec"}, **args)
                    result = self.query(**args)
                    result["rows"] = [{"code": row.code, "spec": row.spec} for row in result["rows"]]
                    self.assertEqual(result, expected)

    def test_distinct_options_match_legacy_casefold_and_include_duplicates_in_count(self):
        legacy = []
        for code, name, spec in (("B", "\u212a", "v2"), ("A", "K", "v10"), ("C", "k", "v3"),
                                 ("D", "\uff2b", "v1"), ("E", " K ", "v9"), ("F", "\u200b", "v4")):
            self.add_material(code, name=name, spec=spec)
            legacy.append({"code": code, "name": name, "spec": spec})
        legacy.sort(key=lambda row: row["code"])
        for field, direction in (("", ""), ("spec", "asc"), ("spec", "desc"), ("name", "desc")):
            with self.subTest(field=field, direction=direction):
                args = {"option_column": "name", "sort_field": field, "sort_direction": direction}
                self.assertEqual(self.query(**args), table_page(legacy, allowed={"name", "spec"}, **args))

    def test_only_page_entities_are_loaded_and_options_load_none(self):
        for i in range(50):
            self.add_material(f"M{i:02}", spec=f"A{50-i}")
        self.session.commit()
        loaded = []

        def on_load(_session, row):
            loaded.append(row.code)

        event.listen(self.session, "loaded_as_persistent", on_load)
        self.addCleanup(event.remove, self.session, "loaded_as_persistent", on_load)
        args = {"sort_field": "spec", "sort_direction": "asc"}
        self.assertEqual(self.query(option_column="code", **args)["matched_rows"], 50)
        self.assertEqual(loaded, [])
        result = self.query(page=2, page_size=3, **args)
        self.assertEqual([row.code for row in result["rows"]], ["M46", "M45", "M44"])
        self.assertCountEqual(loaded, ["M46", "M45", "M44"])

    def test_large_selection_keeps_exact_matches(self):
        self.add_material("M004")
        self.add_material("A%_")
        self.add_material("Axx")
        connection = self.session.connection().connection.driver_connection
        previous = connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
        self.addCleanup(connection.setlimit, sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, previous)
        filters = {"code": [f"M{i:05}" for i in range(1500)] + ["A%_"]}
        result = self.query(page=1, column_filters=filters)
        self.assertEqual([row.code for row in result["rows"]], ["A%_"])

    def test_unsupported_and_unpaginated_requests_use_legacy_path(self):
        cases = (
            {"column_filters": '{"name":["N"]}'},
            {"page": 1, "column_filters": '{"name":["N"],"material_condition":[]}'},
            {"option_column": "material_condition"},
            {"page": 1, "sort_field": "stock_qty", "sort_direction": "asc"},
            {"option_column": "normalized_name"},
            {"page": 1, "column_filters": '{"disabled_at":[""]}'},
        )
        for args in cases:
            with self.subTest(args=args):
                self.assertIsNone(self.query(**args))

    def test_validation_errors_match_table_page(self):
        cases = ({"column_filters": "{"}, {"column_filters": '{"name":"N"}'},
                 {"column_filters": '{"not_a_column":[]}'}, {"sort_field": "not_a_column"},
                 {"option_column": "not_a_column"}, {"sort_field": "code", "sort_direction": "ASC"})
        for args in cases:
            with self.subTest(args=args):
                with self.assertRaises(ValueError) as expected:
                    table_page([], allowed={"name", "code"}, **args)
                with self.assertRaises(ValueError) as actual:
                    self.query(page=1, **args)
                self.assertEqual(str(actual.exception), str(expected.exception))

    def test_legacy_sort_rejects_non_decimal_digit_chunks(self):
        self.add_material("A", spec="\u00b2")
        args = {"sort_field": "spec", "sort_direction": "asc"}
        with self.assertRaises(ValueError):
            table_page([{"spec": "\u00b2"}], allowed={"spec"}, **args)
        self.assertIsNone(self.query(page=1, **args))
        self.assertIsNone(self.query(option_column="code", **args))


if __name__ == "__main__":
    unittest.main()
