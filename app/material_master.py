from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Iterable
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coding import clean_text, is_material_code
from app.models import BomItem, Material, MaterialManagementDetail


DEFAULT_MATERIAL_UNIT = "个"
BOM_MASTER_FIELDS = (
    "parent_name",
    "parent_spec",
    "parent_match_status",
    "child_name",
    "child_spec",
    "child_brand",
    "unit",
    "child_match_status",
)
MANAGEMENT_DETAIL_MASTER_FIELDS = ("material_name", "spec", "brand", "unit")


def normalize_material_lookup_code(value: object) -> str:
    text = unicodedata.normalize("NFKC", clean_text(value))
    text = text.replace("。", ".")
    text = re.sub(r"\(\s*待编码\s*\)", "", text, flags=re.I)
    text = re.sub(r"\s+", "", text)
    return text.rstrip(".").upper()


def load_material_master_map(session: Session, codes: Iterable[str]) -> dict[str, Material]:
    normalized_codes = {
        normalize_material_lookup_code(code)
        for code in codes
        if normalize_material_lookup_code(code)
    }
    if not normalized_codes:
        return {}
    rows = session.scalars(select(Material).where(Material.code.in_(normalized_codes))).all()
    return {normalize_material_lookup_code(row.code): row for row in rows}


def clone_model_row(row: Any) -> SimpleNamespace:
    columns = getattr(getattr(row, "__class__", None), "__table__", None)
    if columns is None:
        return SimpleNamespace(**vars(row))
    return SimpleNamespace(**{column.name: getattr(row, column.name, None) for column in columns.columns})


def bom_material_match_status(code: str, assembly_codes: set[str]) -> str:
    value = clean_text(code)
    if not value:
        return "无物料代码"
    if value in assembly_codes:
        return "BOM组件未入物料库"
    if value.startswith("1.") and not is_material_code(value):
        return "编码不完整"
    return "未匹配"


def apply_bom_material_master(session: Session, rows: list[Any]) -> dict[str, int]:
    codes = {
        clean_text(code)
        for row in rows
        for code in (getattr(row, "parent_code", ""), getattr(row, "child_code", ""))
        if clean_text(code)
    }
    material_by_code = load_material_master_map(session, codes)
    assembly_codes = {
        clean_text(getattr(row, "parent_code", ""))
        for row in rows
        if clean_text(getattr(row, "parent_code", ""))
    }
    if codes:
        assembly_codes.update(
            clean_text(code)
            for code in session.scalars(select(BomItem.parent_code).where(BomItem.parent_code.in_(codes))).all()
            if clean_text(code)
        )

    updated_rows = 0
    matched_parent_rows = 0
    matched_child_rows = 0
    for row in rows:
        row.parent_description = clean_text(getattr(row, "parent_description", ""))
        row.parent_product_name = clean_text(getattr(row, "parent_product_name", ""))
        row.parent_product_description = clean_text(getattr(row, "parent_product_description", ""))
        row.parent_supplier = clean_text(getattr(row, "parent_supplier", ""))
        row.parent_brand_en = clean_text(getattr(row, "parent_brand_en", ""))
        row.child_description = clean_text(getattr(row, "child_description", ""))
        row.child_product_name = clean_text(getattr(row, "child_product_name", ""))
        row.child_product_description = clean_text(getattr(row, "child_product_description", ""))
        row.child_supplier = clean_text(getattr(row, "child_supplier", "")) or clean_text(
            getattr(row, "child_brand", "")
        )
        row.child_brand_en = clean_text(getattr(row, "child_brand_en", ""))
        before = tuple(getattr(row, field, "") for field in BOM_MASTER_FIELDS)
        parent_code = clean_text(getattr(row, "parent_code", ""))
        parent_material = material_by_code.get(parent_code)
        if parent_material:
            row.parent_name = parent_material.name
            row.parent_spec = parent_material.spec
            row.parent_description = parent_material.product_desc
            row.parent_product_name = parent_material.product_name
            row.parent_product_description = parent_material.product_desc_en
            row.parent_supplier = parent_material.brand
            row.parent_brand_en = parent_material.brand_en
            row.parent_match_status = "已匹配"
            matched_parent_rows += 1
        else:
            row.parent_match_status = bom_material_match_status(parent_code, assembly_codes)

        # BOM quantities use the source unit; master units may use another scale.
        child_code = clean_text(getattr(row, "child_code", ""))
        child_material = material_by_code.get(child_code)
        if child_material:
            row.child_name = child_material.name
            row.child_spec = child_material.spec
            row.child_brand = child_material.brand
            row.child_description = child_material.product_desc
            row.child_product_name = child_material.product_name
            row.child_product_description = child_material.product_desc_en
            row.child_supplier = child_material.brand
            row.child_brand_en = child_material.brand_en
            row.child_match_status = "已匹配"
            matched_child_rows += 1
        else:
            row.child_match_status = bom_material_match_status(child_code, assembly_codes)

        after = tuple(getattr(row, field, "") for field in BOM_MASTER_FIELDS)
        if before != after:
            updated_rows += 1

    return {
        "total_rows": len(rows),
        "updated_rows": updated_rows,
        "matched_parent_rows": matched_parent_rows,
        "unmatched_parent_rows": len(rows) - matched_parent_rows,
        "matched_child_rows": matched_child_rows,
        "unmatched_child_rows": len(rows) - matched_child_rows,
    }


def resolve_bom_rows(session: Session, rows: list[BomItem]) -> list[SimpleNamespace]:
    resolved = [clone_model_row(row) for row in rows]
    apply_bom_material_master(session, resolved)
    return resolved


def synchronize_bom_rows(session: Session, rows: list[BomItem]) -> dict[str, int]:
    return apply_bom_material_master(session, rows)


def apply_material_management_detail_master(session: Session, rows: list[Any]) -> dict[str, int]:
    material_by_code = load_material_master_map(
        session,
        (getattr(row, "material_code", "") for row in rows),
    )
    updated_rows = 0
    matched_rows = 0
    for row in rows:
        material = material_by_code.get(clean_text(getattr(row, "material_code", "")))
        if not material:
            continue
        matched_rows += 1
        before = tuple(getattr(row, field, "") for field in MANAGEMENT_DETAIL_MASTER_FIELDS)
        row.material_name = material.name
        row.spec = material.spec
        row.brand = material.brand
        row.unit = material.unit or DEFAULT_MATERIAL_UNIT
        after = tuple(getattr(row, field, "") for field in MANAGEMENT_DETAIL_MASTER_FIELDS)
        if before != after:
            updated_rows += 1
    return {
        "total_rows": len(rows),
        "updated_rows": updated_rows,
        "matched_rows": matched_rows,
        "unmatched_rows": len(rows) - matched_rows,
    }


def resolve_material_management_detail_rows(
    session: Session,
    rows: list[MaterialManagementDetail],
) -> list[SimpleNamespace]:
    resolved = [clone_model_row(row) for row in rows]
    apply_material_management_detail_master(session, resolved)
    return resolved


def synchronize_material_management_detail_rows(
    session: Session,
    rows: list[MaterialManagementDetail],
) -> dict[str, int]:
    return apply_material_management_detail_master(session, rows)
