from decimal import Decimal
from io import BytesIO
from pathlib import Path
import unittest
import random

from openpyxl import load_workbook
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Material, MaterialManagementDetail, ProductionOrder, ProductionMaterialIssue
from app.production_transfers import (plan_transfers, export_transfer_workbook, scope_transfers,
                                     prepare_transfer_plan, TransferRequest, export_transfer)


def demand(order, project, qty, code="M1", unit="个"):
    return dict(work_order_no=order, project_name=project, material_code=code,
                material_name="物料", spec="SPEC", unit=unit, quantity=str(qty), issue_ids=[1])


def stock(warehouse, qty, code="M1", unit="个", location="原材料"):
    return dict(warehouse_code=warehouse, warehouse_name=warehouse, location_code=location,
                location_name=location, material_code=code, unit=unit, quantity=str(qty))


class ProductionTransferTests(unittest.TestCase):
    def plan(self, demands, stocks, **kwargs):
        return plan_transfers(demands, stocks, **kwargs)

    def test_local_stock_is_used_before_transfer_and_never_counted_twice(self):
        result = self.plan([demand("WO1", "A", 5), demand("WO2", "B", 4)],
                           [stock("A", 7), stock("B", 1), stock("C", 1)])
        self.assertFalse(result["conflicts"])
        self.assertEqual(sum(Decimal(r["quantity"]) for r in result["transfers"]), Decimal(3))
        self.assertEqual([r["remaining_quantity"] for r in result["demands"]], ["0", "0"])
        outgoing = sum(Decimal(r["quantity"]) for r in result["transfers"] if r["source_warehouse"] == "A")
        self.assertEqual(outgoing, Decimal(2))

    def test_shared_short_stock_blocks_allocation_until_user_prioritizes(self):
        demands = [demand("WO1", "A", 5), demand("WO2", "B", 5)]
        stocks = [stock("C", 6)]
        result = self.plan(demands, stocks, targets={"A": "A", "B": "B"})
        self.assertTrue(result["conflicts"][0]["unresolved"])
        self.assertEqual(result["transfers"], [])
        result = self.plan(demands, stocks, targets={"A": "A", "B": "B"}, priorities={"WO2": 1, "WO1": 2})
        self.assertFalse(result["conflicts"][0]["unresolved"])
        self.assertEqual({r["work_order_no"]: r["transfer_quantity"] for r in result["demands"]}, {"WO1": "1", "WO2": "5"})
        self.assertEqual(sum(Decimal(r["quantity"]) for r in result["transfers"]), Decimal(6))

    def test_equal_priorities_do_not_resolve_competition(self):
        result = self.plan([demand("WO1", "A", 4), demand("WO2", "B", 4)], [stock("C", 3)],
                           targets={"A": "A", "B": "B"}, priorities={"WO1": 1, "WO2": 1})
        self.assertTrue(result["conflicts"][0]["unresolved"])

    def test_user_priority_can_assign_stock_to_another_project_before_local_order(self):
        result = self.plan([demand("WO1", "A", 5), demand("WO2", "B", 5)], [stock("A", 6)],
                           targets={"A": "A", "B": "B"}, priorities={"WO2": 1, "WO1": 2})
        rows = {r["work_order_no"]: r for r in result["demands"]}
        self.assertEqual(rows["WO2"]["transfer_quantity"], "5")
        self.assertEqual(rows["WO1"]["local_quantity"], "1")
        self.assertEqual(rows["WO1"]["remaining_quantity"], "4")

    def test_fixed_allocations_are_not_silently_spent(self):
        result = self.plan([demand("WO1", "A", 3)], [stock("B", 5)], targets={"A": "A"}, reserved_codes={"M1"})
        self.assertEqual(result["transfers"], [])
        self.assertTrue(result["blocking"])

    def test_generated_multi_order_allocations_conserve_each_warehouse_stock(self):
        rng = random.Random(29)
        for case in range(100):
            amounts = {project: rng.randint(0, 9) for project in ("A", "B", "C")}
            demands = [demand(f"WO{i}", rng.choice(("A", "B", "C")), rng.randint(1, 7)) for i in range(6)]
            result = self.plan(demands, [stock(project, qty) for project, qty in amounts.items()],
                               priorities={f"WO{i}": i + 1 for i in range(6)})
            used = {project: Decimal("0") for project in amounts}
            for row in result["demands"]:
                used[row["project_name"]] += Decimal(row["local_quantity"])
                self.assertEqual(Decimal(row["local_quantity"]) + Decimal(row["transfer_quantity"]) + Decimal(row["remaining_quantity"]), Decimal(row["quantity"]), case)
            for row in result["transfers"]:
                used[row["source_warehouse"]] += Decimal(row["quantity"])
            for project, qty in amounts.items():
                self.assertLessEqual(used[project], Decimal(qty), (case, project))
            self.assertEqual(sum(used.values()), min(sum(Decimal(r["quantity"]) for r in demands), Decimal(sum(amounts.values()))), case)

    def test_no_stock_is_shortage_not_a_priority_prompt(self):
        result = self.plan([demand("WO1", "A", 2), demand("WO2", "B", 2)], [], targets={"A": "A", "B": "B"})
        self.assertFalse(result["conflicts"])
        self.assertEqual([r["remaining_quantity"] for r in result["demands"]], ["2", "2"])

    def test_only_partial_shared_stock_requires_priority(self):
        demands = [demand("WO1", "A", 2), demand("WO2", "B", 3)]
        for quantity, conflict_count in ((0, 0), (1, 1), (4, 1), (5, 0), (8, 0)):
            with self.subTest(stock=quantity):
                result = self.plan(demands, [stock("C", quantity)], targets={"A": "A", "B": "B"})
                self.assertEqual(len(result["conflicts"]), conflict_count)
        result = self.plan([demand("WO1", "A", 5)], [stock("C", 2)], targets={"A": "A"})
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["transfers"][0]["quantity"], "2")

    def test_negative_stock_offsets_same_location_and_different_units_are_not_combined(self):
        result = self.plan([demand("WO1", "A", "0.4", unit="米")],
                           [stock("B", "0.5", unit="米"), stock("B", "-0.2", unit="米"), stock("B", 100, unit="个")],
                           targets={"A": "A"})
        self.assertEqual(result["demands"][0]["remaining_quantity"], "0.1")
        self.assertEqual(result["transfers"][0]["quantity"], "0.3")

    def test_unknown_target_requires_manual_binding_and_does_not_use_other_project(self):
        result = self.plan([demand("WO1", "unknown", 3)], [stock("A", 5)])
        self.assertTrue(result["blocking"])
        self.assertEqual(result["transfers"], [])

    def test_same_material_source_and_target_are_merged_and_order_trace_is_retained(self):
        result = self.plan([demand("WO1", "A", 2), demand("WO2", "A", 3)], [stock("B", 10)], targets={"A": "A"})
        self.assertEqual(len(result["transfers"]), 1)
        self.assertEqual(result["transfers"][0]["quantity"], "5")
        self.assertEqual(result["transfers"][0]["work_order_nos"], ["WO1", "WO2"])
        partial = scope_transfers(result["transfers"], {"WO1"})
        self.assertEqual(partial[0]["quantity"], "2")
        self.assertEqual(partial[0]["work_order_nos"], ["WO1"])

    def test_unit_or_quantity_errors_are_not_silently_treated_as_zero(self):
        with self.assertRaises(ValueError):
            self.plan([demand("WO1", "A", "NaN")], [stock("A", 2)])
        result = self.plan([demand("WO1", "A", 3, unit="")], [stock("A", 3)])
        self.assertTrue(result["blocking"])

    def test_export_preserves_template_headers_formula_height_and_uses_numeric_quantity(self):
        template = Path("data/templates/production_transfer.xlsx")
        result = self.plan([demand("WO1", "A", "0.25")], [stock("B", 2)], targets={"A": "A"})
        data = export_transfer_workbook(template, result["transfers"])
        original = load_workbook(template)
        output = load_workbook(BytesIO(data))
        self.assertEqual([output.active.cell(1, c).value for c in range(1, 8)],
                         [original.active.cell(1, c).value for c in range(1, 8)])
        self.assertEqual(output.active["A2"].value, "=ROW()-1")
        self.assertEqual(output.active["E2"].value, 0.25)
        self.assertEqual(output.active["E2"].data_type, "n")
        self.assertEqual(output.active.row_dimensions[2].height, original.active.row_dimensions[2].height)
        self.assertEqual(output.active["F2"].value, "B")
        self.assertEqual(output.active["G2"].value, "A")
        self.assertEqual(output.active.max_row, 2)
        original.close()
        output.close()


class ProductionTransferApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session.add_all([
            ProductionOrder(id=1, work_order_no="WO1", project_name="A", document_status="下达"),
            ProductionOrder(id=2, work_order_no="WO2", project_name="B", document_status="下达"),
            ProductionOrder(id=3, work_order_no="WO3", project_name="B", document_status="结案"),
            ProductionOrder(id=4, work_order_no="WO4", project_name="C", document_status="下达"),
            Material(code="M1", name="主数据名称", spec="主数据型号", category_prefix="M", normalized_name="x", normalized_spec="s", normalized_brand=""),
            Material(code="M2", name="非争用物料", spec="非争用型号", category_prefix="M", normalized_name="y", normalized_spec="t", normalized_brand=""),
            MaterialManagementDetail(source_type="库存", material_code="M1", unit="个", quantity="10", warehouse_code="B", warehouse_name="B"),
            MaterialManagementDetail(source_type="库存", material_code="other", unit="个", quantity="0", warehouse_code="A", warehouse_name="A"),
            MaterialManagementDetail(source_type="库存", material_code="M2", unit="个", quantity="5", warehouse_code="C", warehouse_name="C"),
            MaterialManagementDetail(source_type="在途", material_code="M1", unit="个", quantity="100", warehouse_code="B", warehouse_name="B"),
        ])
        for index, qty in enumerate((3, 4, 100), 1):
            self.session.add(ProductionMaterialIssue(work_order_no=f"WO{index}", issue_no=f"I{index}", project_name="A" if index == 1 else "B",
                material_code="M1", unit="个", unissued_quantity=str(qty), source_row=index))
        self.session.add(ProductionMaterialIssue(work_order_no="WO4", issue_no="I4", project_name="C",
            material_code="M2", unit="个", unissued_quantity="1", source_row=4))
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_only_open_orders_and_physical_stock_participate(self):
        result = prepare_transfer_plan(self.session, TransferRequest())
        self.assertEqual(result["summary"]["order_count"], 3)
        self.assertEqual(result["orders"], [])
        self.assertEqual(result["transfers"][0]["quantity"], "3")
        self.assertEqual(result["transfers"][0]["material_name"], "主数据名称")
        self.assertTrue(result["can_export"])
        response = export_transfer(TransferRequest(snapshot=result["snapshot"]), session=self.session)
        self.assertEqual(response.status_code, 200)
        self.assertIn(".xlsx", response.headers["content-disposition"])

    def test_priority_orders_exclude_other_open_orders_in_same_scope(self):
        self.session.get(MaterialManagementDetail, 1).quantity = "5"
        self.session.commit()
        result = prepare_transfer_plan(self.session, TransferRequest())
        self.assertEqual([row["work_order_no"] for row in result["orders"]], ["WO1", "WO2"])

    def test_other_orders_demand_is_reserved_even_when_exporting_one_order(self):
        result = prepare_transfer_plan(self.session, TransferRequest(order_ids=[1]))
        self.assertEqual(result["transfers"][0]["quantity"], "3")
        self.session.get(ProductionMaterialIssue, 2).unissued_quantity = "8"
        self.session.commit()
        result = prepare_transfer_plan(self.session, TransferRequest(order_ids=[1]))
        self.assertEqual(result["summary"]["priority_conflicts"], 1)
        self.assertFalse(result["can_export"])

    def test_bulk_selection_skips_closed_orders_instead_of_blocking_valid_orders(self):
        result = prepare_transfer_plan(self.session, TransferRequest(order_ids=[1, 3]))
        self.assertEqual(result["summary"]["order_count"], 1)
        self.assertTrue(result["can_export"])
        self.assertTrue(any("已结案" in note for note in result["warnings"]))
        with self.assertRaises(ValueError):
            prepare_transfer_plan(self.session, TransferRequest(order_ids=[999]))

    def test_stock_change_between_preview_and_export_requires_recalculation(self):
        result = prepare_transfer_plan(self.session, TransferRequest())
        self.session.get(MaterialManagementDetail, 1).quantity = "9"
        self.session.commit()
        with self.assertRaises(HTTPException) as error:
            export_transfer(TransferRequest(snapshot=result["snapshot"]), session=self.session)
        self.assertEqual(error.exception.status_code, 409)

    def test_filtered_export_only_contains_requested_movement_without_reallocating_stock(self):
        result = prepare_transfer_plan(self.session, TransferRequest())
        selection = {result["transfers"][0]["key"]: ["WO1"]}
        response = export_transfer(TransferRequest(snapshot=result["snapshot"], export_selection=selection), session=self.session)
        book = load_workbook(BytesIO(response.body))
        self.assertEqual(book.active["E2"].value, 3)
        self.assertEqual(book.active.max_row, 2)
        book.close()
        for invalid in ({}, {result["transfers"][0]["key"]: ["WO2"]}, {"missing": ["WO1"]}):
            with self.assertRaises(HTTPException) as error:
                export_transfer(TransferRequest(snapshot=result["snapshot"], export_selection=invalid), session=self.session)
            self.assertEqual(error.exception.status_code, 400)

    def test_priority_conflict_cannot_be_bypassed_by_calling_export_directly(self):
        self.session.get(MaterialManagementDetail, 1).quantity = "5"
        self.session.commit()
        result = prepare_transfer_plan(self.session, TransferRequest())
        self.assertFalse(result["can_export"])
        with self.assertRaises(HTTPException) as error:
            export_transfer(TransferRequest(snapshot=result["snapshot"]), session=self.session)
        self.assertEqual(error.exception.status_code, 409)

    def test_confirmed_priorities_recalculate_and_export_partial_allocation(self):
        self.session.get(MaterialManagementDetail, 1).quantity = "5"
        self.session.commit()
        unresolved = prepare_transfer_plan(self.session, TransferRequest())
        self.assertFalse(unresolved["can_export"])
        priorities = {"WO1": 1, "WO2": 2}
        result = prepare_transfer_plan(self.session, TransferRequest(priorities=priorities))
        self.assertEqual(result["summary"]["priority_conflicts"], 0)
        self.assertTrue(result["can_export"])
        self.assertNotEqual(result["snapshot"], unresolved["snapshot"])
        quantities = {row["work_order_no"]: row for row in result["demands"]}
        self.assertEqual(quantities["WO1"]["transfer_quantity"], "3")
        self.assertEqual(quantities["WO2"]["remaining_quantity"], "2")
        response = export_transfer(TransferRequest(priorities=priorities, snapshot=result["snapshot"]), session=self.session)
        book = load_workbook(BytesIO(response.body))
        self.assertEqual(book.active["E2"].value, 3)
        self.assertEqual(book.active["G2"].value, "A")
        book.close()
        self.assertEqual(self.session.get(MaterialManagementDetail, 1).quantity, "5")
