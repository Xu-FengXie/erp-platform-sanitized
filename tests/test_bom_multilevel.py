import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    BOM_COMPREHENSIVE_COLUMNS,
    BOM_MULTILEVEL_TEMPLATE_COLUMNS,
    build_bom_standard_template_workbook,
    build_bom_multilevel,
    build_bom_relationships,
    build_bom_tree,
    build_terminal_bom_export_data,
    build_terminal_bom_summary,
    create_bom_items,
    create_bom_item,
    delete_bom_items,
    delete_bom_item,
    get_bom_item,
    bom_terminal_summary,
    bom_tree,
    ensure_bom_structure_acyclic,
    ensure_live_bom_standard_template,
    read_bom_workbook,
    resolve_bom_rows,
    synchronize_bom_material_attributes,
    update_bom_item,
    BomItemBulkDeleteRequest,
    BomItemBulkCreateRequest,
    BomItemRequest,
)
from app.models import BomChangeRecord, BomHeader, BomItem, Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def bom_row(bom_code, parent_code, child_code, quantity="1", unit="个", **kwargs):
    return BomItem(
        bom_code=bom_code,
        bom_name=f"{bom_code} BOM",
        version=kwargs.get("version", "001"),
        parent_code=parent_code,
        parent_name=kwargs.get("parent_name", parent_code),
        parent_spec=kwargs.get("parent_spec", ""),
        child_code=child_code,
        child_name=kwargs.get("child_name", child_code),
        child_spec=kwargs.get("child_spec", "源表型号"),
        child_brand=kwargs.get("child_brand", "源表品牌"),
        quantity=quantity,
        unit=unit,
        level=kwargs.get("level", "1"),
        position=kwargs.get("position", ""),
        status=kwargs.get("status", "使用中"),
        remark=kwargs.get("remark", ""),
        parent_match_status="未核对",
        child_match_status="未核对",
    )


class BomMaterialMasterTests(unittest.TestCase):
    def test_material_master_overrides_name_and_spec(self):
        session = make_session()
        session.add(
            Material(
                code="M-001",
                name="数据库名称",
                spec="DB-MODEL",
                brand="数据库品牌",
                unit="",
                category_prefix="1.MEC.1",
                normalized_name="数据库名称",
                normalized_spec="db-model",
                normalized_brand="数据库品牌",
            )
        )
        session.commit()
        row = bom_row(
            "A",
            "A",
            "M-001",
            child_name="源表名称",
            child_spec="SOURCE-MODEL",
            child_brand="源表品牌",
            unit="PCS",
        )

        synchronize_bom_material_attributes(session, [row])

        self.assertEqual(row.child_name, "数据库名称")
        self.assertEqual(row.child_spec, "DB-MODEL")
        self.assertEqual(row.child_brand, "数据库品牌")
        self.assertEqual(row.unit, "PCS")
        self.assertEqual(row.child_match_status, "已匹配")

    def test_resolved_bom_rows_include_full_material_master_attributes(self):
        session = make_session()
        session.add(
            Material(
                code="M-EN-001",
                name="伺服驱动器",
                spec="SD-100",
                brand="供应商中文名",
                product_desc="交流伺服驱动器",
                product_name="Servo drive",
                product_desc_en="AC servo drive",
                brand_en="Supplier EN",
                unit="台",
                category_prefix="1.ELC.1",
                normalized_name="伺服驱动器",
                normalized_spec="sd-100",
                normalized_brand="供应商中文名",
            )
        )
        session.commit()
        row = bom_row("A", "A", "M-EN-001")

        resolved = resolve_bom_rows(session, [row])[0]

        self.assertEqual(resolved.child_description, "交流伺服驱动器")
        self.assertEqual(resolved.child_product_name, "Servo drive")
        self.assertEqual(resolved.child_product_description, "AC servo drive")
        self.assertEqual(resolved.child_supplier, "供应商中文名")
        self.assertEqual(resolved.child_brand_en, "Supplier EN")
        self.assertEqual(resolved.unit, "个")

    def test_unmatched_and_incomplete_codes_are_marked(self):
        session = make_session()
        incomplete = bom_row("A", "A", "1.MEC.6.1.01.")
        missing = bom_row("A", "A", "", child_name="无编码零件")

        synchronize_bom_material_attributes(session, [incomplete, missing])

        self.assertEqual(incomplete.child_match_status, "编码不完整")
        self.assertEqual(missing.child_match_status, "无物料代码")


class BomExplosionTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all(
            [
                bom_row("A", "A", "B", quantity="2", level="1"),
                bom_row("A", "A", "D", quantity="1", level="1"),
                bom_row("B", "B", "C", quantity="3", level="2"),
                bom_row("B", "B", "D", quantity="4", level="2"),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_terminal_summary_expands_independent_sub_boms(self):
        result = bom_terminal_summary(bom_code="A", session=self.session)
        rows = {row["child_code"]: row for row in result["rows"]}

        self.assertEqual(rows["C"]["quantity_display"], "6个")
        self.assertEqual(rows["D"]["quantity_display"], "9个")
        self.assertNotIn("B", rows)

    def test_terminal_summary_keeps_terminal_module_without_exploding_its_children(self):
        result = build_terminal_bom_summary(
            self.session.query(BomItem).all(),
            "A",
            "A",
            terminal_module_codes={"B"},
        )
        rows = {row["child_code"]: row for row in result["rows"]}

        self.assertEqual(rows["B"]["quantity_display"], "2个")
        self.assertEqual(rows["D"]["quantity_display"], "1个")
        self.assertNotIn("C", rows)

    def test_tree_expands_independent_sub_boms(self):
        result = bom_tree(bom_code="A", session=self.session)
        root = result["tree"][0]
        child_b = next(child for child in root["children"] if child["code"] == "B")

        self.assertTrue(child_b["has_bom"])
        self.assertEqual([child["code"] for child in child_b["children"]], ["C", "D"])

    def test_tree_labels_module_terminal_property_separately_from_terminal_materials(self):
        rows = self.session.query(BomItem).all()

        tree = build_bom_tree(rows, "A", terminal_module_codes={"B"})
        root = tree[0]
        module = next(child for child in root["children"] if child["code"] == "B")
        material = next(child for child in root["children"] if child["code"] == "D")

        self.assertTrue(module["has_bom"])
        self.assertTrue(module["module_as_terminal"])
        self.assertEqual(module["module_property_label"], "模块（末端）")
        self.assertEqual(material["module_property_label"], "末级物料")

    def test_tree_summary_includes_root_specification(self):
        row = self.session.query(BomItem).filter_by(bom_code="A").first()
        row.parent_spec = "PRODUCT-SPEC-A"
        self.session.commit()

        result = bom_tree(bom_code="A", session=self.session)

        summary = next(item for item in result["summaries"] if item["bom_code"] == "A")
        self.assertEqual(summary["root_spec"], "PRODUCT-SPEC-A")
        self.assertEqual(summary["status_display"], "使用中 2")

    def test_relationships_distinguish_finished_and_module_boms(self):
        rows = self.session.query(BomItem).order_by(BomItem.id).all()

        finished = build_bom_relationships(rows, "A")
        module = build_bom_relationships(rows, "B")

        self.assertEqual(finished["current"]["bom_type"], "成品BOM")
        self.assertEqual(finished["current"]["status_display"], "使用中 2")
        self.assertEqual([item["bom_code"] for item in finished["child_boms"]], ["B"])
        self.assertEqual(module["current"]["bom_type"], "模块BOM")
        self.assertEqual([item["bom_code"] for item in module["parent_boms"]], ["A"])
        self.assertEqual(module["parent_boms"][0]["quantity"], "2")

    def test_multilevel_view_keeps_modules_paths_and_cumulative_quantity(self):
        rows = self.session.query(BomItem).order_by(BomItem.id).all()

        result = build_bom_multilevel(rows, "A")
        by_path = {row["path"]: row for row in result["rows"]}

        self.assertEqual(by_path["A > B"]["node_type"], "模块BOM")
        self.assertEqual(by_path["A > B"]["cumulative_quantity"], "2")
        self.assertEqual(by_path["A > B > C"]["level"], 2)
        self.assertEqual(by_path["A > B > C"]["cumulative_quantity"], "6")
        self.assertEqual(by_path["A > B > D"]["cumulative_quantity"], "8")
        self.assertEqual(by_path["A > D"]["cumulative_quantity"], "1")
        self.assertEqual(result["max_depth"], 2)
        self.assertEqual(result["structure_level_count"], 3)

    def test_multilevel_and_comprehensive_columns_share_material_master_order(self):
        rows = self.session.query(BomItem).order_by(BomItem.id).all()
        multilevel = build_bom_multilevel(rows, "A")
        terminal = build_terminal_bom_export_data(build_terminal_bom_summary(rows, "A", "A"))

        material_labels = [
            "物料代码",
            "名称",
            "规格型号",
            "描述",
            "Product name",
            "Product description",
            "供应商",
            "Brand",
        ]
        self.assertEqual(
            [column["label"] for column in multilevel["columns"] if column["label"] in material_labels],
            material_labels,
        )
        terminal_labels = [column["label"] for column in terminal["columns"]]
        self.assertEqual(terminal_labels[1:9], material_labels)
        self.assertEqual(terminal_labels[9:], ["综合用量", "计量单位", "模块类型", "备注", "主数据核对"])
        multilevel_labels = [column["label"] for column in multilevel["columns"]]
        self.assertNotIn("状态", multilevel_labels)
        self.assertLess(multilevel_labels.index("单层用量"), multilevel_labels.index("计量单位"))
        self.assertEqual(terminal_labels[-1], "主数据核对")
        self.assertNotIn("出现次数", terminal_labels)
        self.assertNotIn("来源路径", terminal_labels)


    def test_parent_comprehensive_bom_reflects_child_bom_changes_without_copying(self):
        child_row = self.session.query(BomItem).filter_by(bom_code="B", child_code="C").one()
        child_row.quantity = "5"
        self.session.commit()

        result = bom_terminal_summary(bom_code="A", session=self.session)
        rows = {row["child_code"]: row for row in result["rows"]}

        self.assertEqual(rows["C"]["quantity_display"], "10个")

    def test_comprehensive_bom_includes_aggregated_status(self):
        row = self.session.query(BomItem).filter_by(bom_code="A", child_code="D").one()
        row.status = "待维护"
        self.session.commit()

        result = build_terminal_bom_summary(self.session.query(BomItem).all(), "A", "A")
        row_d = next(item for item in result["rows"] if item["child_code"] == "D")

        self.assertEqual(row_d["status"], "使用中 / 待维护")

    def test_comprehensive_bom_keeps_each_editable_source_row(self):
        result = build_terminal_bom_summary(self.session.query(BomItem).all(), "A", "A")
        row_d = next(item for item in result["rows"] if item["child_code"] == "D")

        self.assertEqual(len(row_d["source_items"]), 2)
        self.assertEqual({item["bom_code"] for item in row_d["source_items"]}, {"A", "B"})
        self.assertTrue(all(item["row_id"] for item in row_d["source_items"]))

    def test_cycle_references_are_rejected(self):
        rows = [
            bom_row("A", "A", "B"),
            bom_row("B", "B", "A"),
        ]

        with self.assertRaisesRegex(ValueError, "循环引用"):
            ensure_bom_structure_acyclic(rows)

    def test_bom_hierarchy_has_no_configured_depth_limit(self):
        depth = 1100
        rows = [
            bom_row(f"N{index:04d}", f"N{index:04d}", f"N{index + 1:04d}")
            for index in range(depth)
        ]
        rows.append(bom_row(f"N{depth:04d}", f"N{depth:04d}", "TERMINAL"))

        ensure_bom_structure_acyclic(rows)
        multilevel = build_bom_multilevel(rows, "N0000", limit=depth + 10)
        terminal = build_terminal_bom_summary(rows, "N0000", "N0000", limit=10)
        tree = build_bom_tree(rows, root_code="N0000")

        self.assertEqual(multilevel["max_depth"], depth + 1)
        self.assertEqual(multilevel["structure_level_count"], depth + 2)
        self.assertEqual(multilevel["rows"][-1]["child_code"], "TERMINAL")
        self.assertEqual(terminal["terminal_count"], 1)
        self.assertEqual(terminal["rows"][0]["child_code"], "TERMINAL")
        node = tree[0]
        for _ in range(depth + 1):
            self.assertEqual(len(node["children"]), 1)
            node = node["children"][0]
        self.assertEqual(node["code"], "TERMINAL")


class BomRestrictedEditingTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all(
            [
                Material(
                    code="P-001", name="产品", spec="PRODUCT", brand="品牌P", unit="台",
                    category_prefix="2.MEC", normalized_name="产品", normalized_spec="product", normalized_brand="品牌p",
                ),
                Material(
                    code="C-001", name="数据库子项一", spec="DB-ONE", brand="供应商一", unit="个",
                    category_prefix="1.ELC", normalized_name="数据库子项一", normalized_spec="db-one", normalized_brand="供应商一",
                ),
                Material(
                    code="C-002", name="数据库子项二", spec="DB-TWO", brand="供应商二", unit="套",
                    category_prefix="1.ELC", normalized_name="数据库子项二", normalized_spec="db-two", normalized_brand="供应商二",
                ),
                BomHeader(
                    structure_code="MOD-001",
                    bom_name="测试模块BOM",
                    parent_name="测试模块",
                    parent_spec="MOD-SPEC",
                    unit="套",
                    approval_status="已批准",
                    is_current=True,
                ),
                bom_row("P-001", "P-001", "C-001", position="A1"),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_single_item_endpoint_returns_an_editable_row_from_any_bom(self):
        item = self.session.query(BomItem).filter_by(child_code="C-001").one()

        result = get_bom_item(item.id, self.session)

        self.assertEqual(result["id"], item.id)
        self.assertEqual(result["child_code"], "C-001")
        self.assertEqual(result["child_name"], "数据库子项一")

    def test_manual_edit_only_changes_allowed_fields_and_uses_master_data(self):
        item = self.session.query(BomItem).filter_by(child_code="C-001").one()

        result = update_bom_item(
            item.id,
            BomItemRequest(
                bom_code="MALICIOUS-BOM",
                version="999",
                parent_code="MALICIOUS-PARENT",
                child_code="C-002",
                child_name="手工名称不得保存",
                child_spec="手工规格不得保存",
                unit="箱",
                quantity="3",
                position="B9",
                status="待维护",
                remark="人工调整",
            ),
            self.session,
        )

        self.assertEqual(result["bom_code"], "P-001")
        self.assertEqual(result["version"], "001")
        self.assertEqual(result["parent_code"], "P-001")
        self.assertEqual(result["position"], "A1")
        self.assertEqual(result["child_name"], "数据库子项二")
        self.assertEqual(result["child_spec"], "DB-TWO")
        self.assertEqual(result["unit"], "套")
        self.assertEqual(result["quantity"], "3")
        self.assertEqual(result["status"], "待维护")

        tree = bom_tree(bom_code="P-001", session=self.session)
        child = tree["tree"][0]["children"][0]
        self.assertEqual(child["modified_fields"], ["child_code", "quantity", "remark", "status"])

    def test_manual_add_and_delete_are_recorded(self):
        result = create_bom_item(
            BomItemRequest(
                bom_code="P-001",
                child_code="C-002",
                quantity="2",
                status="使用中",
                remark="新增子项",
            ),
            self.session,
        )

        self.assertEqual(result["child_name"], "数据库子项二")
        self.assertEqual(result["child_spec"], "DB-TWO")
        self.assertEqual(result["unit"], "套")
        tree = bom_tree(bom_code="P-001", session=self.session)
        added = next(child for child in tree["tree"][0]["children"] if child["code"] == "C-002")
        self.assertEqual(added["modified_fields"], ["child_code", "quantity", "remark", "status"])

        delete_bom_item(result["id"], self.session)

        actions = [record.action_type for record in self.session.query(BomChangeRecord).order_by(BomChangeRecord.id)]
        self.assertEqual(actions, ["手动新增", "手动删除"])

    def test_quantity_edit_preserves_existing_bom_source_unit(self):
        item = self.session.query(BomItem).filter_by(child_code="C-001").one()
        item.unit = "PCS"
        self.session.commit()
        result = update_bom_item(item.id, BomItemRequest(
            child_code="C-001", quantity="3", unit="箱"), self.session)
        self.assertEqual(result["unit"], "PCS")
        self.assertEqual(item.unit, "PCS")

    def test_manual_add_accepts_an_existing_module_bom_as_child(self):
        result = create_bom_item(
            BomItemRequest(
                bom_code="P-001",
                child_type="bom",
                child_code="MOD-001",
                quantity="1",
                status="使用中",
                remark="组装模块",
            ),
            self.session,
        )

        self.assertEqual(result["child_code"], "MOD-001")
        self.assertEqual(result["child_name"], "测试模块")
        self.assertEqual(result["child_match_status"], "BOM模块")
        self.assertEqual(result["unit"], "套")

    def test_manual_bulk_add_creates_multiple_children_atomically(self):
        result = create_bom_items(
            BomItemBulkCreateRequest(
                bom_code="P-001",
                children=[
                    BomItemRequest(child_type="material", child_code="C-002", quantity="2", remark="子项二"),
                    BomItemRequest(child_type="bom", child_code="MOD-001", quantity="1", remark="模块"),
                ],
            ),
            self.session,
        )

        self.assertEqual(result["created_count"], 2)
        self.assertEqual(result["rows"][0]["modified_reason"], "批量新增，新增字段待复核")
        self.assertEqual(
            {row.child_code for row in self.session.query(BomItem).filter_by(bom_code="P-001")},
            {"C-001", "C-002", "MOD-001"},
        )

    def test_manual_bulk_add_rolls_back_all_rows_when_one_child_is_invalid(self):
        with self.assertRaisesRegex(ValueError, "找到"):
            create_bom_items(
                BomItemBulkCreateRequest(
                    bom_code="P-001",
                    children=[
                        BomItemRequest(child_code="C-002", quantity="2"),
                        BomItemRequest(child_type="material", child_code="MISSING", quantity="1"),
                    ],
                ),
                self.session,
            )

        self.assertIsNone(self.session.query(BomItem).filter_by(child_code="C-002").first())

    def test_batch_delete_removes_only_selected_bom_child_rows(self):
        selected = self.session.query(BomItem).filter_by(child_code="C-001").one()
        retained = bom_row("P-001", "P-001", "C-002", position="A2")
        self.session.add(retained)
        self.session.commit()

        result = delete_bom_items(
            BomItemBulkDeleteRequest(item_ids=[selected.id]),
            self.session,
        )

        self.assertEqual(result["deleted_count"], 1)
        self.assertEqual(result["deleted_ids"], [selected.id])
        self.assertIsNone(self.session.get(BomItem, selected.id))
        self.assertIsNotNone(self.session.get(BomItem, retained.id))
        record = self.session.query(BomChangeRecord).one()
        self.assertEqual(record.action_type, "手动删除")
        self.assertEqual(record.note, "BOM结构树批量删除子项")


class BomStandardTemplateTests(unittest.TestCase):
    def test_standard_template_contains_live_bom_index_and_material_master(self):
        session = make_session()
        session.add(
            Material(
                code="M-001",
                name="数据库物料",
                spec="MODEL-1",
                brand="供应商",
                product_desc="描述",
                product_name="Material",
                product_desc_en="Description",
                brand_en="Supplier",
                unit="个",
                category_prefix="1.MEC.1",
                normalized_name="数据库物料",
                normalized_spec="model-1",
                normalized_brand="供应商",
            )
        )
        session.add(bom_row("BOM-A", "BOM-A", "M-001"))
        session.commit()

        workbook = build_bom_standard_template_workbook(session)

        self.assertEqual(
            workbook.sheetnames,
            ["使用说明", "多级BOM", "综合BOM", "BOM索引", "物料数据库"],
        )
        self.assertEqual(
            [cell.value for cell in workbook["多级BOM"][1]],
            [column["label"] for column in BOM_MULTILEVEL_TEMPLATE_COLUMNS],
        )
        self.assertEqual(
            [cell.value for cell in workbook["综合BOM"][1]],
            [column["label"] for column in BOM_COMPREHENSIVE_COLUMNS],
        )
        self.assertEqual(workbook["BOM索引"]["A2"].value, "BOM-A")
        self.assertEqual(workbook["物料数据库"]["A2"].value, "M-001")
        self.assertEqual(workbook["物料数据库"]["F2"].value, "Material")

    def test_standard_template_refreshes_after_material_master_changes(self):
        session = make_session()
        material = Material(
            code="M-REFRESH",
            name="刷新前名称",
            spec="MODEL-R",
            brand="供应商",
            unit="个",
            category_prefix="1.MEC.1",
            normalized_name="刷新前名称",
            normalized_spec="model-r",
            normalized_brand="供应商",
        )
        session.add(material)
        session.add(bom_row("BOM-R", "BOM-R", "M-REFRESH"))
        session.commit()

        with TemporaryDirectory() as directory:
            target = Path(directory) / "BOM标准模板.xlsx"
            ensure_live_bom_standard_template(session, target)
            first = load_workbook(target, read_only=True, data_only=True)
            self.assertEqual(first["物料数据库"]["B2"].value, "刷新前名称")
            first.close()

            material.name = "刷新后名称"
            session.commit()
            ensure_live_bom_standard_template(session, target)
            refreshed = load_workbook(target, read_only=True, data_only=True)
            self.assertEqual(refreshed["物料数据库"]["B2"].value, "刷新后名称")
            refreshed.close()


class EquipmentWorkbookTests(unittest.TestCase):
    def build_workbook(self):
        workbook = Workbook()
        root = workbook.active
        root.title = "DEMO1000001 样例设备 BOM"
        root.append(["DEMO1000001 样例设备 BOM"])
        root.append(
            [
                "Serial number",
                "Material Code",
                "Part name*",
                "Vendor*",
                "Drawing number/Model number*",
                "Specification*",
                "Quantity*",
                "Unit",
                "Remark",
            ]
        )
        root.append([1, "2.MEC.01", "样例装配体A", "/", "DEMO1000001-01", "整机规格", 1, "PCS", ""])
        root.append([2, "2.MEC.02", "样例装配体B", "/", "DEMO1000001-02", "整机规格", 1, "PCS", ""])

        asm_a = workbook.create_sheet("DEMO1000001-01 样例装配体ABOM")
        asm_a.append(["DEMO1000001-01 样例装配体ABOM"])
        asm_a.append([cell.value for cell in root[2]])
        asm_a.append([1, "M-01", "零件01", "品牌", "MODEL-01", "描述", 1, "PCS", ""])

        asm_b = workbook.create_sheet("DEMO1000001-02 样例装配体BBOM")
        asm_b.append(["DEMO1000001-02 样例装配体BBOM"])
        asm_b.append([cell.value for cell in root[2]])
        asm_b.append([1, "2.MEC.02", "样例子组件", "/", "DEMO1000001-03", "", 1, "PCS", ""])

        names = {
            "03": "样例子组件A",
            "04": "样例子组件B",
        }
        for suffix, name in names.items():
            sheet = workbook.create_sheet(f"DEMO1000001-{suffix} {name}BOM")
            sheet.append([f"DEMO1000001-{suffix} {name}BOM"])
            sheet.append(
                [
                    "Serial number",
                    "Material Code",
                    "Part name*",
                    "Vendor*",
                    "Drawing number/Model number*",
                    "Specification*",
                    "Quantity*",
                    "Unit",
                    "Remark",
                ]
            )
            sheet.append([1, f"M-{suffix}", f"零件{suffix}", "品牌", f"MODEL-{suffix}", "描述", 1, "PCS", ""])
        return workbook

    def test_multisheet_import_creates_independent_boms_and_fixes_sub_links(self):
        from unittest.mock import patch
        workbook = self.build_workbook()
        buffer = BytesIO()
        workbook.save(buffer)

        rule_map = {
            ("DEMO1000001", "DEMO1000001-02"): {
                "target_codes": ["DEMO1000001-03", "DEMO1000001-04"],
                "notes": {("DEMO1000001-04", "DEMO1000001-03"): "结构校正：补充样例子组件B独立BOM"},
            }
        }
        with patch.dict("app.main.EQUIPMENT_BOM_RECONCILIATION", rule_map, clear=True):
            rows, skipped, sheet_name = read_bom_workbook(buffer.getvalue(), "DEMO1000001样例设备.xlsx")

        self.assertEqual(skipped, 0)
        self.assertIn("个子BOM优先", sheet_name)
        self.assertEqual(rows[-1].bom_code, "DEMO1000001")
        sub_children = [row.child_code for row in rows if row.bom_code == "DEMO1000001-02"]
        sub_names = [row.child_name for row in rows if row.bom_code == "DEMO1000001-02"]
        sub_specs = [row.child_spec for row in rows if row.bom_code == "DEMO1000001-02"]
        self.assertEqual(sub_children, ["DEMO1000001-03", "DEMO1000001-04"])
        self.assertTrue(all(not name.upper().endswith("BOM") for name in sub_names))
        self.assertEqual([spec.split("；", 1)[0] for spec in sub_specs], sub_children)
        self.assertEqual(
            {row.bom_code for row in rows},
            {"DEMO1000001", "DEMO1000001-01", "DEMO1000001-02", "DEMO1000001-03", "DEMO1000001-04"},
        )

    def test_generic_multisheet_import_finds_the_bom_header_sheet(self):
        workbook = Workbook()
        material_sheet = workbook.active
        material_sheet.title = "采购记录"
        material_sheet.append(["单据编号", "物料代码", "物料名称", "数量"])
        material_sheet.append(["PO-001", "1.MEC.1.01.001", "测试物料", 10])
        bom_sheet = workbook.create_sheet("bom")
        bom_sheet.append(["父物料号", "子物料号", "单位用量"])
        bom_sheet.append(["PARENT-01", "CHILD-01", 2])
        buffer = BytesIO()
        workbook.save(buffer)

        rows, skipped, sheet_name = read_bom_workbook(buffer.getvalue(), "多页签数据.xlsx")

        self.assertEqual(sheet_name, "bom")
        self.assertEqual(skipped, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].bom_code, "PARENT-01")
        self.assertEqual(rows[0].parent_code, "PARENT-01")
        self.assertEqual(rows[0].child_code, "CHILD-01")


if __name__ == "__main__":
    unittest.main()
