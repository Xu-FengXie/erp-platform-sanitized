from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from app.legacy_purchase_import import parse_legacy_purchase_workbook


HEADERS = [
    "序号",
    "请购人",
    "代码",
    "名称",
    "规格型号",
    "产品描述",
    "Product name",
    "Product description",
    "商品品牌",
    "Brand",
    "计量单位组",
    "数量",
    "需求时间",
    "用途/申请原因(如用于何设备/项目）Project name",
    "备注",
    "申请日期",
    "OA流程号",
    "PR单号",
    "在途",
    "库存",
    "待入库",
    "到货日期",
    "是否新建物料号",
    "现有物料号",
    "差值",
    "采购数",
]


def source_row(
    sequence: int,
    *,
    requester: str = "张三",
    code: str = "1.MEC.1.01",
    name: str = "安装座",
    spec: str = "BASE-01",
    quantity: int = 1,
    project: str = "DEMO1000001",
    oa_number: str = "",
    existing_code: str = "",
    new_flag: str = "",
) -> list[object]:
    row: list[object] = [None] * 26
    row[0] = sequence
    row[1] = requester
    row[2] = code
    row[3] = name
    row[4] = spec
    row[5] = "产品描述"
    row[6] = "Product name"
    row[7] = "Product description"
    row[8] = "品牌"
    row[9] = "Brand"
    row[10] = "个"
    row[11] = quantity
    row[13] = project
    row[16] = oa_number
    row[22] = new_flag
    row[23] = existing_code
    return row


def make_workbook(rows: list[list[object]]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物料请购"
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    handle.close()
    path = Path(handle.name)
    workbook.save(path)
    return path


class LegacyPurchaseImportTests(unittest.TestCase):
    def test_groups_rows_by_oa_and_prefers_existing_material_code(self):
        path = make_workbook(
            [
                source_row(1, oa_number="200001010001", existing_code="1.MEC.1.01.001"),
                source_row(2, code="1.MEC.1.02", name="压板", spec="PLATE-01", quantity=2),
            ]
        )
        self.addCleanup(path.unlink)

        result = parse_legacy_purchase_workbook(path, {"1.MEC.1.01.001"})

        self.assertEqual(len(result.groups), 1)
        group = result.groups[0]
        self.assertEqual(group.request_no, "200001010001")
        self.assertEqual(group.application_date, "2026-07-13")
        self.assertEqual(group.status, "已提交")
        self.assertEqual(len(group.items), 2)
        self.assertEqual(group.items[0]["material_code"], "1.MEC.1.01.001")
        self.assertEqual(group.items[1]["material_code"], "1.MEC.1.02")

    def test_reports_group_with_missing_requester_and_group_without_material_data(self):
        empty = source_row(2, requester="李四", code="", name="0", spec="0", quantity=5, oa_number="200001010003")
        path = make_workbook(
            [
                source_row(1, requester="", oa_number="200001010002"),
                empty,
            ]
        )
        self.addCleanup(path.unlink)

        result = parse_legacy_purchase_workbook(path, set())

        self.assertEqual(result.groups, [])
        messages = [issue.message for issue in result.issues]
        self.assertTrue(any("请购人" in message for message in messages))
        self.assertTrue(any("物料代码、名称和规格" in message for message in messages))


if __name__ == "__main__":
    unittest.main()
