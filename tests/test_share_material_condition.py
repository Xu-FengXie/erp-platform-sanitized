from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import list_materials, material_condition_index, material_management_items
from app.models import Material, MaterialManagementDetail


class ShareMaterialConditionTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, autoflush=False, future=True)()
        self.session.add(Material(
            code="MAT-001", name="测试物料", stock_qty="8", in_transit_qty="3",
            category_prefix="1.MEC", normalized_name="测试物料", normalized_spec="", normalized_brand="",
        ))
        self.session.add_all([
            MaterialManagementDetail(source_type="库存", material_code="MAT-001", quantity="5", warehouse_code="G01", warehouse_name="公用原材料仓", location_code="001", location_name="原材料"),
            MaterialManagementDetail(source_type="库存", material_code="MAT-001", quantity="2", warehouse_code="P05", warehouse_name="项目仓", location_code="002", location_name="装配区"),
            MaterialManagementDetail(source_type="库存", material_code="MAT-001", quantity="1", warehouse_code="P05", warehouse_name="项目仓", location_code="003", location_name="暂存区"),
            MaterialManagementDetail(source_type="在途", material_code="MAT-001", quantity="3", warehouse_name="不应作为库位显示"),
            MaterialManagementDetail(source_type="待入库", material_code="MAT-001", quantity="4", warehouse_name="不应作为库位显示"),
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_condition_uses_material_totals_and_live_inventory_locations(self):
        result = material_condition_index(self.session, ["MAT-001"])["MAT-001"]

        self.assertEqual(result["stock_qty"], "8")
        self.assertEqual(result["in_transit_qty"], "3")
        self.assertEqual(result["pending_inbound_qty"], "4")
        self.assertEqual(len(result["locations"]), 3)
        self.assertEqual(result["warehouse_stock_text"], "公用原材料仓5、项目仓3")
        self.assertNotIn("装配区", result["warehouse_stock_text"])
        self.assertNotIn("暂存区", result["warehouse_stock_text"])
        self.assertNotIn("不应作为库位显示", result["warehouse_stock_text"])

    def test_condition_keeps_inventory_locations_when_code_normalization_changes_case(self):
        result = material_condition_index(self.session, ["mat-001"])["MAT-001"]

        self.assertEqual(result["stock_qty"], "8")
        self.assertEqual(len(result["locations"]), 3)
        self.assertEqual(result["warehouse_stock_text"], "公用原材料仓5、项目仓3")

    def test_management_rows_use_the_same_supply_totals_as_share_rows(self):
        material = self.session.query(Material).filter(Material.code == "MAT-001").one()
        material.stock_qty = "99"
        material.in_transit_qty = "88"
        material.pending_inbound_qty = "77"
        self.session.commit()

        share_row = material_condition_index(self.session, [material.code])[material.code]
        management = material_management_items(
            query=material.code,
            page_size=20,
            session=self.session,
        )
        management_row = management["rows"][0]

        self.assertEqual(management_row["stock_qty"], share_row["stock_qty"])
        self.assertEqual(management_row["in_transit_qty"], share_row["in_transit_qty"])
        self.assertEqual(management_row["pending_inbound_qty"], share_row["pending_inbound_qty"])

    def test_condition_filter_labels_follow_displayed_totals(self):
        self.session.add(Material(code="MAT-002", name="无库存物料", category_prefix="1.MEC",
                                  normalized_name="无库存物料", normalized_spec="", normalized_brand=""))
        self.session.commit()
        options = list_materials(compact=True, option_column="material_condition", session=self.session)
        self.assertEqual(set(options["values"]), {"库存 0", "库存 8 在途 3 待入库 4"})
        filtered = list_materials(compact=True, page=1, column_filters='{"material_condition":["库存 0"]}', session=self.session)
        self.assertEqual([row["code"] for row in filtered["rows"]], ["MAT-002"])
        filtered = list_materials(compact=True, page=1, column_filters='{"material_condition":["库存 8 在途 3 待入库 4"]}', session=self.session)
        self.assertEqual([row["code"] for row in filtered["rows"]], ["MAT-001"])

    def test_compact_share_payload_includes_inventory_location_text(self):
        result = list_materials(compact=True, page=1, session=self.session)
        condition = result["rows"][0]["material_condition"]
        self.assertEqual(condition["location_text"], "公用原材料仓/原材料(5)、项目仓/装配区(2)、项目仓/暂存区(1)")
        self.assertNotIn("locations", condition)


if __name__ == "__main__":
    unittest.main()
