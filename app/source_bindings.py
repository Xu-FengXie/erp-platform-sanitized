from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.coding import clean_text
from app.models import DataSourceBinding


PROJECT_DIR = Path(__file__).resolve().parents[1]
TRANSFER_REGISTRY_PATH = PROJECT_DIR / "data" / "codex_transfers" / "registry.json"

SOURCE_DEFINITIONS: dict[str, dict[str, str]] = {
    "material_master": {"label": "物料基础数据", "module": "material_source", "group": "material", "sheet": "物料"},
    "material_brand": {"label": "物料品牌主数据", "module": "material_brand", "group": "material_brand", "sheet": "Page1"},
    "bom_master": {"label": "BOM数据", "module": "bom", "group": "bom", "sheet": "bom"},
    "production_orders": {"label": "生产工单", "module": "production_order", "group": "production", "sheet": "生产任务单序时簿"},
    "production_issues": {"label": "生产投料／领料", "module": "production_issue", "group": "production_issue", "sheet": "生产投料单序时簿"},
    "project_master": {"label": "项目清单", "module": "project_master", "group": "project", "sheet": "项目"},
    "purchase_request_template": {"label": "物料采购申请单模板", "module": "purchase_requisition", "group": "purchase_requisition_template", "sheet": "请购单"},
    "management_requested": {"label": "已请购", "module": "material_management", "group": "material_management", "sheet": "物料请购"},
    "management_in_transit": {"label": "在途", "module": "material_management", "group": "material_management", "sheet": "在途"},
    "management_pending_inbound": {"label": "待入库", "module": "material_management", "group": "material_management", "sheet": "待入库"},
    "management_stock": {"label": "库存", "module": "material_management", "group": "material_management", "sheet": "库存"},
    "management_allocated": {"label": "已分配/MRP", "module": "material_management", "group": "material_management", "sheet": "MRP"},
    "management_auxiliary": {"label": "辅料标签", "module": "material_management", "group": "material_management", "sheet": ""},
    "management_aging": {"label": "库龄与单价", "module": "material_management", "group": "material_management", "sheet": "数据"},
}


def load_transfer_registry() -> list[dict[str, Any]]:
    if not TRANSFER_REGISTRY_PATH.exists():
        return []
    try:
        data = json.loads(TRANSFER_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def source_definition(source_key: str) -> dict[str, str]:
    return SOURCE_DEFINITIONS.get(clean_text(source_key), {})


def resolve_bound_transfer_item(
    session: Session,
    source_key: str,
    registry: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    binding = session.get(DataSourceBinding, clean_text(source_key))
    if not binding or not clean_text(binding.transfer_id):
        return None
    items = load_transfer_registry() if registry is None else registry
    return next((item for item in items if clean_text(item.get("id")) == binding.transfer_id), None)


def resolve_bound_transfer_path(
    session: Session,
    source_key: str,
    registry: list[dict[str, Any]] | None = None,
) -> Path | None:
    item = resolve_bound_transfer_item(session, source_key, registry)
    if not item:
        return None
    path = Path(clean_text(item.get("converted_path")))
    return path if path.exists() and path.is_file() else None


def resolve_bound_transfer_selection(
    session: Session,
    source_key: str,
    registry: list[dict[str, Any]] | None = None,
) -> tuple[Path, str] | None:
    item = resolve_bound_transfer_item(session, source_key, registry)
    if not item:
        return None
    path = Path(clean_text(item.get("converted_path")))
    if not path.exists() or not path.is_file():
        return None
    preferred_sheet = source_definition(source_key).get("sheet", "")
    available_sheets = {
        clean_text(sheet.get("name"))
        for sheet in item.get("sheets", [])
        if isinstance(sheet, dict)
    }
    sheet_name = preferred_sheet if preferred_sheet and preferred_sheet in available_sheets else ""
    return path, sheet_name
