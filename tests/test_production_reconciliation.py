from decimal import Decimal
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BomHeader, BomItem, Material, ProductionMaterialIssue, ProductionOrder
from app.production_reconciliation import list_material_shortages, reconcile_materials


class ProductionReconciliationTests(unittest.TestCase):
    def test_issue_comparison_expands_only_enabled_jump_layers_by_default(self):
        from app.main import production_bom_comparison_api

        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            order = ProductionOrder(work_order_no="JUMP1", material_code="ROOT", planned_quantity="4")
            headers = {
                code: BomHeader(structure_code=code, approval_status="已批准", jump_layer=jump,
                                product_quantity=base, module_as_terminal=code == "PHANTOM")
                for code, jump, base in (
                    ("ROOT", "否", "2"), ("PHANTOM", "是", "2"),
                    ("NESTED", " 开 ", "2"), ("NORMAL", "否", "1"),
                )
            }
            session.add_all([order, *headers.values()])
            session.flush()
            for parent, child, quantity in (
                ("ROOT", "PHANTOM", "4"), ("ROOT", "PART", "1"),
                ("PHANTOM", "NESTED", "3"), ("PHANTOM", "NORMAL", "2"),
                ("NESTED", "PART", "4"), ("NORMAL", "RAW", "5"),
            ):
                session.add(BomItem(bom_header_id=headers[parent].id, bom_code=parent, parent_code=parent,
                                    child_code=child, unit="个", quantity=quantity, level="1"))
            for index, (code, quantity) in enumerate((("PART", "26"), ("NORMAL", "8"), ("PHANTOM", "0")), 2):
                session.add(ProductionMaterialIssue(work_order_no="JUMP1", issue_no="PB1", material_code=code,
                                                    unit="个", required_quantity=quantity, source_row=index))
            session.commit()

            direct = production_bom_comparison_api(order.id, only_differences=False, session=session)
            self.assertEqual(direct["warnings"], [])
            self.assertEqual({row["material_code"]: (row["expected_quantity"], row["status"])
                              for row in direct["rows"]}, {"NORMAL": ("8", "一致"), "PART": ("26", "一致")})
            expanded = production_bom_comparison_api(order.id, mode="terminal", only_differences=False, session=session)
            self.assertEqual({row["material_code"]: row["expected_quantity"]
                              for row in expanded["rows"] if row["expected_quantity"] != "0"},
                             {"PART": "26", "RAW": "40"})

            session.query(BomItem).filter_by(bom_header_id=headers["NESTED"].id).delete()
            session.commit()
            missing = production_bom_comparison_api(order.id, only_differences=False, session=session)
            self.assertEqual(missing["rows"], [])
            self.assertTrue(any("NESTED" in warning and "跳层" in warning for warning in missing["warnings"]))

    def test_comparison_uses_bom_source_unit_in_direct_and_terminal_modes(self):
        from app.main import production_bom_comparison_api
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            order = ProductionOrder(work_order_no="SOURCE-UNIT", material_code="ROOT", planned_quantity="1")
            header = BomHeader(structure_code="ROOT", approval_status="已批准", product_quantity="1")
            session.add_all([order, header, Material(code="PART", name="物料", unit="盒",
                category_prefix="1.TEST", normalized_name="part", normalized_spec="", normalized_brand="")])
            session.flush()
            source = BomItem(bom_header_id=header.id, bom_code="ROOT", parent_code="ROOT",
                             child_code="PART", unit="个", quantity="7", level="1")
            session.add_all([source, ProductionMaterialIssue(work_order_no="SOURCE-UNIT", issue_no="PB1",
                material_code="PART", unit="个", required_quantity="7", source_row=2)])
            session.commit()
            for mode in ("direct", "terminal"):
                with self.subTest(mode=mode):
                    result = production_bom_comparison_api(order.id, mode=mode, only_differences=False, session=session)
                    self.assertEqual(len(result["rows"]), 1)
                    row = result["rows"][0]
                    self.assertEqual(row["bom_units"], "个")
                    self.assertEqual(row["status"], "一致")
                    self.assertEqual(row["difference_quantity"], "0")
                    self.assertEqual(source.unit, "个")
        engine.dispose()

    def test_comparison_groups_difference_types_before_material_codes(self):
        expected = []
        actual = []
        # Interleave types deliberately so material-code ordering splits groups.
        for code, status in (("A", "一致"), ("B", "多投"), ("C", "投料缺项"),
                             ("D", "少投"), ("E", "投料多项"), ("F", "数量异常"),
                             ("G", "单位不一致"), ("H", "少投"), ("I", "多投")):
            if status != "投料多项":
                expected.append({"material_code": code, "unit": "个", "quantity": "2"})
            if status != "投料缺项":
                actual.append({"material_code": code, "unit": "包" if status == "单位不一致" else "个",
                               "required_quantity": "未知" if status == "数量异常" else
                               "1" if status == "少投" else "3" if status == "多投" else "2"})
        rows = reconcile_materials(expected, actual, Decimal("1"))
        self.assertEqual([row["status"] for row in rows],
                         ["投料缺项", "多投", "多投", "少投", "少投", "单位不一致",
                          "数量异常", "投料多项", "一致"])
        self.assertEqual([row["change_type"] for row in rows], ["删除"] + ["修改"] * 6 + ["新增", "无需变更"])
        self.assertEqual([row["material_code"] for row in rows if row["status"] == "少投"], ["D", "H"])

    def test_api_multilevel_respects_terminal_modules_and_bom_base_quantity(self):
        from app.main import production_bom_comparison_api
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            order = ProductionOrder(work_order_no="WO1", material_code="ROOT", bom_code="BOM1", planned_quantity="4")
            root = BomHeader(structure_code="ROOT", kingdee_bom_code="BOM1", product_quantity="2", approval_status="已批准")
            module = BomHeader(structure_code="M", approval_status="已批准")
            alternate = BomHeader(structure_code="ROOT", approval_status="待审批")
            session.add_all([order, root, module, alternate])
            session.flush()
            session.add_all([
                BomItem(bom_header_id=root.id, bom_code="ROOT", parent_code="ROOT", child_code="M", unit="个", quantity="3", level="1"),
                BomItem(bom_header_id=alternate.id, bom_code="ROOT", parent_code="ROOT", child_code="M", unit="个", quantity="100", level="1"),
                BomItem(bom_header_id=module.id, bom_code="M", parent_code="M", child_code="A", unit="个", quantity="0.5", level="1"),
                ProductionMaterialIssue(work_order_no="WO1", issue_no="ISSUE-DEMO-1", material_code="A", unit="个", required_quantity="3", issued_quantity="1", unissued_quantity="2", source_row=2),
            ])
            session.commit()
            result = production_bom_comparison_api(order.id, mode="terminal", only_differences=False, session=session)
            self.assertEqual(result["warnings"], [])
            self.assertEqual(result["rows"][0]["expected_quantity"], "3")
            self.assertEqual(result["rows"][0]["status"], "一致")
            module.product_quantity = "2"
            session.commit()
            module_base = production_bom_comparison_api(order.id, mode="terminal", only_differences=False, session=session)
            self.assertEqual(module_base["rows"][0]["expected_quantity"], "1.5")
            module.product_quantity = "1"
            session.commit()
            direct = production_bom_comparison_api(order.id, mode="direct", only_differences=False, session=session)
            self.assertEqual(next(r for r in direct["rows"] if r["material_code"] == "M")["expected_quantity"], "6")
            module.module_as_terminal = True
            session.commit()
            terminal = production_bom_comparison_api(order.id, mode="terminal", session=session)
            self.assertEqual(next(r for r in terminal["rows"] if r["material_code"] == "M")["expected_quantity"], "6")
            self.assertEqual(next(r for r in terminal["rows"] if r["material_code"] == "A")["status"], "投料多项")
            root.approval_status = "待审批"
            session.commit()
            pending = production_bom_comparison_api(order.id, mode="direct", session=session)
            self.assertEqual(pending["warnings"], [])
            self.assertEqual(pending["reference"]["approval_status"], "待审批")
            self.assertEqual(next(r for r in pending["rows"] if r["material_code"] == "M")["expected_quantity"], "6")
        engine.dispose()

    def test_api_missing_source_is_not_reported_as_consistent(self):
        from app.main import production_bom_comparison_api
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            order = ProductionOrder(work_order_no="EMPTY", material_code="ROOT", planned_quantity="1")
            session.add_all([order, BomHeader(structure_code="ROOT", approval_status="已批准")])
            session.commit()
            result = production_bom_comparison_api(order.id, session=session)
            self.assertIn("无投料记录", result["warnings"][0])
            self.assertEqual(result["summary"], {})
        engine.dispose()

    def test_api_groups_before_pagination_and_keeps_full_scope_filters(self):
        from app.main import production_bom_comparison_api
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            order = ProductionOrder(work_order_no="GROUPED", material_code="ROOT", bom_code="BOM1", planned_quantity="1")
            header = BomHeader(structure_code="ROOT", kingdee_bom_code="BOM1", product_quantity="1", approval_status="已批准")
            session.add_all([order, header])
            session.flush()
            for code, qty in (("A", "3"), ("B", "1"), ("C", "3"), ("D", "1")):
                session.add(BomItem(bom_header_id=header.id, bom_code="ROOT", parent_code="ROOT",
                                    child_code=code, unit="个", quantity="2", level="1"))
                session.add(ProductionMaterialIssue(work_order_no="GROUPED", issue_no="PB1",
                            material_code=code, unit="个", required_quantity=qty, source_row=2))
            session.commit()
            first = production_bom_comparison_api(order.id, page_size=2, session=session)
            second = production_bom_comparison_api(order.id, page_size=2, page=2, session=session)
            self.assertEqual([r["status"] for r in first["rows"]], ["多投", "多投"])
            self.assertEqual([r["status"] for r in second["rows"]], ["少投", "少投"])
            self.assertEqual(first["summary"], {"少投": 2, "多投": 2})
            self.assertEqual(first["change_summary"], {"修改": 4, "新增": 0, "删除": 0, "无需变更": 0})
            changes = production_bom_comparison_api(order.id, column_filters='{"change_type":["修改"]}', session=session)
            self.assertEqual(changes["total"], 4)
            filtered = production_bom_comparison_api(order.id, column_filters='{"status":["多投"]}', session=session)
            self.assertEqual([r["material_code"] for r in filtered["rows"]], ["A", "C"])
            explicit = production_bom_comparison_api(order.id, sort_field="material_code", sort_direction="desc", session=session)
            self.assertEqual([r["material_code"] for r in explicit["rows"]], ["D", "C", "B", "A"])
        engine.dispose()

    def test_zero_issue_quantity_is_absent_and_cannot_create_extra_or_unit_mismatch(self):
        expected = [{"material_code": "A", "unit": "个", "quantity": "2"},
                    {"material_code": "B", "unit": "个", "quantity": "2"}]
        actual = [{"material_code": "A", "unit": "包", "required_quantity": "0"},
                  {"material_code": "B", "unit": "个", "required_quantity": "0"},
                  {"material_code": "B", "unit": "个", "required_quantity": "1"},
                  {"material_code": "C", "unit": "", "required_quantity": "0.000"}]
        rows = reconcile_materials(expected, actual, Decimal("1"))
        self.assertEqual(len(rows), 2)
        by_code = {row["material_code"]: row for row in rows}
        self.assertEqual(by_code["A"]["status"], "投料缺项")
        self.assertEqual(by_code["A"]["change_type"], "删除")
        self.assertEqual(by_code["A"]["required_quantity"], "0")
        self.assertEqual(by_code["B"]["status"], "少投")
        self.assertEqual(by_code["B"]["change_type"], "修改")

    def test_required_quantity_not_issued_quantity_decides_whether_item_was_planned(self):
        rows = reconcile_materials([], [{"material_code": "A", "unit": "个", "required_quantity": "2",
                                        "issued_quantity": "0", "unissued_quantity": "2"}], Decimal("1"))
        self.assertEqual(rows[0]["status"], "投料多项")
        self.assertEqual(rows[0]["change_type"], "新增")

    def test_duplicate_issue_lines_are_summed_with_decimal_precision(self):
        expected = [{"material_code": "A", "unit": "米", "quantity": "0.3"}]
        actual = [{"material_code": "A", "unit": "米", "required_quantity": q} for q in ("0.1", "0.2")]
        rows = reconcile_materials(expected, actual, Decimal("2"))
        self.assertEqual(rows[0]["expected_quantity"], "0.6")
        self.assertEqual(rows[0]["difference_quantity"], "-0.3")
        self.assertEqual(rows[0]["status"], "少投")

    def test_missing_extra_and_unit_mismatch_are_distinct(self):
        expected = [{"material_code": c, "unit": "个", "quantity": "1"} for c in ("A", "B")]
        actual = [{"material_code": "A", "unit": "包", "required_quantity": "1"},
                  {"material_code": "C", "unit": "个", "required_quantity": "2"}]
        rows = reconcile_materials(expected, actual, Decimal("1"))
        self.assertEqual(len([r for r in rows if r["material_code"] == "A"]), 1)
        self.assertEqual({r["status"] for r in rows if r["material_code"] == "A"}, {"单位不一致"})
        merged = next(r for r in rows if r["material_code"] == "A")
        self.assertEqual((merged["expected_quantity"], merged["required_quantity"]), ("1", "1"))
        self.assertEqual((merged["bom_units"], merged["issue_units"]), ("个", "包"))
        self.assertTrue(all(r["difference_quantity"] == "" for r in rows if r["material_code"] == "A"))
        self.assertEqual(next(r for r in rows if r["material_code"] == "B")["status"], "投料缺项")
        self.assertEqual(next(r for r in rows if r["material_code"] == "C")["status"], "投料多项")

    def test_mismatched_units_merge_repeated_lines_without_converting_quantities(self):
        expected = [{"material_code": "A", "unit": "50个/盒", "quantity": "2"},
                    {"material_code": "A", "unit": "50个/盒", "quantity": "1"}]
        actual = [{"material_code": "A", "unit": "个", "required_quantity": "4", "issue_no": "I1"},
                  {"material_code": "A", "unit": "个", "required_quantity": "3", "issue_no": "I2"}]
        rows = reconcile_materials(expected, actual, Decimal("2"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["expected_quantity"], "6")
        self.assertEqual(rows[0]["required_quantity"], "7")
        self.assertEqual(rows[0]["difference_quantity"], "")
        self.assertEqual(rows[0]["status"], "单位不一致")
        self.assertEqual(rows[0]["change_type"], "修改")
        self.assertEqual(rows[0]["issue_no"], "I1、I2")

    def test_multiple_units_on_one_side_are_displayed_separately_in_one_material_row(self):
        expected = [{"material_code": "A", "unit": "包", "quantity": "2"}]
        actual = [{"material_code": "A", "unit": "包", "required_quantity": "1"},
                  {"material_code": "A", "unit": "个", "required_quantity": "3"}]
        rows = reconcile_materials(expected, actual, Decimal("1"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["expected_quantity"], "2")
        self.assertIn("3 个", rows[0]["required_quantity"])
        self.assertIn("1 包", rows[0]["required_quantity"])
        self.assertNotEqual(rows[0]["required_quantity"], "4")
        self.assertEqual(rows[0]["difference_quantity"], "")

    def test_invalid_quantity_does_not_become_zero(self):
        rows = reconcile_materials([{"material_code": "A", "unit": "个", "quantity": "未知"}], [], Decimal("1"))
        self.assertEqual(rows[0]["status"], "数量异常")
        self.assertEqual(rows[0]["expected_quantity"], "")
        rows = reconcile_materials([], [{"material_code": "A", "unit": "个", "required_quantity": "损坏"}], Decimal("1"))
        self.assertEqual(rows[0]["status"], "数量异常")
        self.assertEqual(rows[0]["required_quantity"], "")

    def test_shortages_merge_same_material_across_orders_and_keep_search_ownership(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(ProductionOrder(work_order_no="WO1", project_name="工单项目"))
            for wo, project, qty in (("WO1", "项目A", "0.1"), ("WO1", "项目B", "0.2"), ("WO999", "项目C", "2"), ("WO1", "已完成", "0")):
                session.add(ProductionMaterialIssue(work_order_no=wo, issue_no="ISSUE-DEMO-1", project_name=project,
                    material_code="A", required_quantity="3", issued_quantity="1", unissued_quantity=qty, unit="个", source_row=2))
            session.commit()
            result = list_material_shortages(session, page_size=2)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["summary"]["order_count"], 2)
            self.assertEqual(result["summary"]["material_count"], 1)
            self.assertEqual(result["summary"]["unmatched_order_count"], 1)
            self.assertEqual(result["pages"], 1)
            self.assertEqual(result["rows"][0]["material_code"], "A")
            self.assertEqual(result["rows"][0]["required_quantity"], "9")
            self.assertEqual(result["rows"][0]["issued_quantity"], "3")
            self.assertEqual(result["rows"][0]["unissued_quantity"], "2.3")
            self.assertEqual(set(result["rows"][0]["work_order_nos"]), {"WO1", "WO999"})
            self.assertEqual(set(result["rows"][0]["project_names"]), {"项目A", "项目B", "项目C"})
            filtered = list_material_shortages(session, query="项目B")
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["rows"][0]["unissued_quantity"], "2.3")
            self.assertIn("项目B", filtered["rows"][0]["project_names"])
            filtered_by_code = list_material_shortages(
                session, column_filters={"material_code": ["A"]}, page_size=2,
            )
            self.assertEqual(filtered_by_code["total"], 1)
            filtered_out = list_material_shortages(
                session, column_filters={"material_code": ["B"]}, page_size=2,
            )
            self.assertEqual(filtered_out["total"], 0)
        engine.dispose()
