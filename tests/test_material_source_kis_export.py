from __future__ import annotations

import unittest

from app.importer import material_source_payload
from app.main import detect_codex_transfer_modules


class MaterialSourceKisExportTests(unittest.TestCase):
    def test_detects_kis_material_export_with_field_suffixes(self):
        modules = detect_codex_transfer_modules(
            ["Page1", "Page2", "Page3", "t_Schema"],
            [
                "代码",
                "名称",
                "规格型号",
                "物料全名",
                "商品品牌_FName",
                "计量单位组_FName",
                "物料属性_FName",
            ],
        )

        self.assertIn("material_source", modules)

    def test_maps_kis_material_export_fields_to_master_data(self):
        payload = material_source_payload(
            {
                "代码": "1.ELC.0.0.01.001",
                "名称": "电柜全套",
                "规格型号": "XTC-80A",
                "物料全名": "原材料_电气类_配电类_配电柜_配电机柜_电柜全套",
                "商品品牌_FName": "测试品牌",
                "计量单位组_FName": "套",
                "采购计量单位_FName": "套",
                "物料属性_FName": "外购",
                "存货科目代码_FNumber": "1403",
                "是否禁用": "1",
            },
            2,
        )

        self.assertEqual(payload["full_name"], "原材料_电气类_配电类_配电柜_配电机柜_电柜全套")
        self.assertEqual(payload["category_full_name"], "原材料_电气类_配电类_配电柜_配电机柜")
        self.assertEqual(payload["brand"], "测试品牌")
        self.assertEqual(payload["unit_group"], "套")
        self.assertEqual(payload["unit"], "套")
        self.assertEqual(payload["material_attr"], "外购")
        self.assertEqual(payload["account_code"], "1403")
        self.assertEqual(payload["material_status"], "已禁用")


if __name__ == "__main__":
    unittest.main()
