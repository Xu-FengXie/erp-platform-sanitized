from __future__ import annotations

from io import BytesIO
import json
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from openpyxl import load_workbook
from sqlalchemy import select

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app.database import SessionLocal  # noqa: E402
from app.models import BomItem, Material, PurchaseRequisitionItem  # noqa: E402


MAIN_URL = "http://127.0.0.1:8765"
SHARE_URL = "http://127.0.0.1:8766"


def response_bytes(url: str) -> bytes:
    with urlopen(url, timeout=30) as response:
        if response.status != 200:
            raise AssertionError(f"接口状态异常：{url} -> {response.status}")
        return response.read()


def response_json(url: str):
    return json.loads(response_bytes(url).decode("utf-8"))


def main() -> int:
    with SessionLocal() as session:
        bom_pair = session.execute(
            select(BomItem, Material)
            .join(Material, BomItem.child_code == Material.code)
            .order_by(BomItem.id)
            .limit(1)
        ).first()
        purchase_pair = session.execute(
            select(PurchaseRequisitionItem, Material)
            .join(Material, PurchaseRequisitionItem.material_code == Material.code)
            .order_by(PurchaseRequisitionItem.id)
            .limit(1)
        ).first()
        if not bom_pair or not purchase_pair:
            raise AssertionError("缺少可用于一致性核对的已匹配 BOM 或请购样本")
        bom_item, bom_material = bom_pair
        purchase_item, purchase_material = purchase_pair

    bom_query = urlencode({"query": bom_material.code, "limit": 50})
    bom_rows = response_json(f"{MAIN_URL}/api/bom/items?{bom_query}")["rows"]
    bom_row = next(row for row in bom_rows if row["id"] == bom_item.id)
    assert bom_row["child_name"] == bom_material.name
    assert bom_row["child_spec"] == bom_material.spec
    assert bom_row["child_brand"] == bom_material.brand
    assert bom_row["unit"] == (bom_material.unit or "个")

    purchase = response_json(f"{MAIN_URL}/api/purchase-requisitions/{purchase_item.requisition_id}")
    purchase_row = next(row for row in purchase["items"] if row["id"] == purchase_item.id)
    assert purchase_row["material_name"] == purchase_material.name
    assert purchase_row["spec"] == purchase_material.spec
    assert purchase_row["brand"] == purchase_material.brand
    assert purchase_row["unit"] == (purchase_material.unit or "个")

    admin_query = urlencode({"query": bom_material.code, "column": "child_code", "page_size": 50})
    admin_rows = response_json(f"{MAIN_URL}/api/admin/table/bom_items?{admin_query}")["rows"]
    admin_row = next(row for row in admin_rows if row["id"] == bom_item.id)
    assert admin_row["child_name"] == bom_material.name
    assert admin_row["child_spec"] == bom_material.spec

    bom_export = response_bytes(f"{MAIN_URL}/api/bom/export?{urlencode({'query': bom_material.code})}")
    workbook = load_workbook(BytesIO(bom_export), read_only=True, data_only=True)
    try:
        sheet = workbook.active
        headers = [str(cell.value or "") for cell in sheet[1]]
        indexes = {header: index for index, header in enumerate(headers)}
        export_row = next(
            row
            for row in sheet.iter_rows(min_row=2, values_only=True)
            if str(row[indexes["子项物料代码"]] or "") == bom_material.code
        )
        assert str(export_row[indexes["子项物料名称"]] or "") == bom_material.name
        assert str(export_row[indexes["子项规格型号"]] or "") == bom_material.spec
        assert str(export_row[indexes["子项品牌"]] or "") == bom_material.brand
    finally:
        workbook.close()

    purchase_export = response_bytes(
        f"{MAIN_URL}/api/purchase-requisitions/{purchase_item.requisition_id}/export"
    )
    if len(purchase_export) < 1000:
        raise AssertionError("请购导出文件内容异常")

    main_health = response_json(f"{MAIN_URL}/api/health")
    share_summary = response_json(f"{SHARE_URL}/api/summary")
    share_page = response_bytes(f"{SHARE_URL}/material-share")
    if len(share_page) < 1000:
        raise AssertionError("分享页面内容异常")
    output = {
        "main_health": main_health["status"],
        "share_health": "ok",
        "materials": main_health["materials"],
        "share_materials": share_summary["material_count"],
        "bom_sample": {
            "code": bom_material.code,
            "name": bom_material.name,
            "spec": bom_material.spec,
        },
        "purchase_sample": {
            "code": purchase_material.code,
            "name": purchase_material.name,
            "spec": purchase_material.spec,
        },
        "bom_export_bytes": len(bom_export),
        "purchase_export_bytes": len(purchase_export),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
