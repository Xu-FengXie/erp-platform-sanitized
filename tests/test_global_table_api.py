import unittest
import asyncio
from io import BytesIO

from openpyxl import load_workbook

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AdditionRecord, Material, ProductionMaterialIssue, ProductionOrder, PurchaseRequisition
from app import main


class GlobalTableApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session.add_all([Material(code=f"M{i:03}", name=f"Name{i}", spec=f"S{i}", unit="个", category_prefix="1.TEST",
            normalized_name=f"name{i}", normalized_spec=f"s{i}", normalized_brand="") for i in range(230)])
        self.session.add_all([AdditionRecord(code=f"M{i:03}", name=f"Name{i}", item_type="物料") for i in range(230)])
        self.session.add(ProductionOrder(work_order_no="WO1", planned_quantity="1"))
        self.session.add_all([ProductionMaterialIssue(work_order_no="WO1", material_code=f"M{i:03}",
            issue_no="ISS1", required_quantity="2", issued_quantity="1", unissued_quantity="1", unit="个", source_row=i+2) for i in range(230)])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_material_search_options_and_filter_include_last_page(self):
        options = main.list_materials(option_column="code", session=self.session)
        self.assertIn("M229", options["values"])
        result = main.list_materials(page=1, page_size=10, column_filters='{"code":["M229"]}', session=self.session)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0]["code"], "M229")

    def test_admin_filter_and_sort_are_global(self):
        options = main.admin_table("materials", option_column="code", session=self.session)
        self.assertEqual(len(options["values"]), 230)
        result = main.admin_table("materials", page=1, page_size=10, column_filters='{"code":["M229"]}', session=self.session)
        self.assertEqual(result["rows"][0]["code"], "M229")
        self.assertEqual(result["total"], 1)

    def test_history_and_metrics_filter_beyond_original_limit(self):
        for function, args in [(main.addition_records, {}), (main.metric_details, {"metric_type": "materials"})]:
            with self.subTest(function=function.__name__):
                result = function(**args, page=1, page_size=10, column_filters='{"code":["M229"]}', session=self.session)
                self.assertEqual(result["total"], 1)
                self.assertEqual(result["rows"][0]["code"], "M229")

    def test_shortage_and_issue_filter_beyond_first_page(self):
        for function, args in [(main.production_material_shortages_api, {}),
                               (main.production_order_material_issues_api, {"order_id": 1})]:
            with self.subTest(function=function.__name__):
                options = function(**args, option_column="material_code", session=self.session)
                self.assertEqual(len(options["values"]), 230)
                result = function(**args, page=1, page_size=10, column_filters='{"material_code":["M229"]}', session=self.session)
                self.assertEqual(result["total"], 1)
                self.assertEqual(result["rows"][0]["material_code"], "M229")

    def test_invalid_filter_is_user_error_and_empty_selection_is_zero(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as error:
            main.admin_table("materials", column_filters='{"bad":["x"]}', session=self.session)
        self.assertEqual(error.exception.status_code, 400)
        result = main.production_material_shortages_api(column_filters='{"material_code":[]}', session=self.session)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["rows"], [])

    def test_purchase_lists_filter_beyond_original_limit(self):
        self.session.add_all([PurchaseRequisition(request_no=f"PR{i:03}", project_name=f"Project{i:03}") for i in range(205)])
        self.session.commit()
        for function in [main.list_purchase_requisitions]:
            with self.subTest(function=function.__name__):
                options = function(page=1, option_column="project_name", session=self.session)
                self.assertEqual(len(options["values"]), 205)
                result = function(page=1, column_filters='{"project_name":["Project000"]}', session=self.session)
                self.assertEqual(result["total"], 1)

    def test_admin_export_uses_same_global_filter(self):
        response = main.export_admin_table("materials", column_filters='{"code":["M229"]}', session=self.session)

        async def content():
            return b"".join([chunk async for chunk in response.body_iterator])

        workbook = load_workbook(BytesIO(asyncio.run(content())), read_only=True)
        self.assertEqual(workbook.active.max_row, 2)
        self.assertIn("M229", list(workbook.active.values)[1])
        workbook.close()


if __name__ == "__main__":
    unittest.main()
