import unittest

from app.table_filters import parse_column_filters, table_page


class TableFilterTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"code": f"M{index}", "quantity": str(index), "project_name": "P1" if index % 2 else "P2"}
                     for index in range(1, 251)]
        self.allowed = {"code", "quantity", "project_name"}

    def test_filter_happens_before_pagination(self):
        page = table_page(self.rows, allowed=self.allowed, page_size=20,
                          column_filters='{"code":["M249","M250"]}')
        self.assertEqual(page["total"], 2)
        self.assertEqual([row["code"] for row in page["rows"]], ["M249", "M250"])

    def test_options_include_other_pages_and_ignore_own_filter(self):
        result = table_page(self.rows, allowed=self.allowed, option_column="code",
                            column_filters='{"code":["M1"],"project_name":["P2"]}')
        self.assertEqual(len(result["values"]), 125)
        self.assertIn("M250", result["values"])
        self.assertNotIn("M249", result["values"])

    def test_numeric_sort_before_paging(self):
        result = table_page(self.rows, allowed=self.allowed, sort_field="quantity", sort_direction="desc", page_size=2)
        self.assertEqual([row["quantity"] for row in result["rows"]], ["250", "249"])

    def test_empty_selection_is_empty_and_clearing_restores_rows(self):
        self.assertEqual(table_page(self.rows, allowed=self.allowed, column_filters='{"code":[]}')["total"], 0)
        self.assertEqual(table_page(self.rows, allowed=self.allowed)["total"], 250)

    def test_aggregated_project_and_supply_fields(self):
        rows = [{"code": "M", "project_names": ["P1", "P2"], "material_condition": {"stock_qty": "5"}}]
        result = table_page(rows, allowed={"project_name", "stock_qty"},
                            column_filters='{"project_name":["P2"],"stock_qty":["5"]}')
        self.assertEqual(result["total"], 1)

    def test_unknown_field_and_invalid_json_are_rejected(self):
        for value in ['{"unknown":["a"]}', '{"code":"a"}', '[]', 'invalid']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_column_filters(value, self.allowed)


if __name__ == "__main__":
    unittest.main()
