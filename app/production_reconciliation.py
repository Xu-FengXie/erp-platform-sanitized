"""Read-only shortage reporting and quantity reconciliation for production orders."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Numeric, cast, func, or_, select
from sqlalchemy.orm import Session

from app.coding import clean_text, normalize
from app.importer import decimal_text
from app.models import Material, ProductionMaterialIssue, ProductionOrder
from app.table_filters import row_matches_column_filters


COMPARISON_STATUS_ORDER = {
    status: index for index, status in enumerate((
        "投料缺项", "多投", "少投", "单位不一致", "数量异常", "投料多项", "一致",
    ))
}
COMPARISON_CHANGE_TYPES = {
    "多投": "修改", "少投": "修改", "单位不一致": "修改", "数量异常": "修改",
    "投料多项": "新增", "投料缺项": "删除", "一致": "无需变更",
}


def material_shortage_statement(query: str = ""):
    issue = ProductionMaterialIssue
    stmt = select(issue, ProductionOrder, Material).outerjoin(
        ProductionOrder, func.upper(func.trim(ProductionOrder.work_order_no)) == issue.work_order_no,
    ).outerjoin(Material, Material.code == issue.material_code).where(
        cast(issue.unissued_quantity, Numeric(30, 10)) > 0,
    )
    term = clean_text(query)
    if term:
        stmt = stmt.where(or_(*(column.contains(term, autoescape=True) for column in (
            issue.work_order_no, issue.issue_no, issue.project_name, issue.material_code,
            issue.material_name, issue.spec, issue.product_name, issue.product_spec,
            Material.name, Material.spec, ProductionOrder.project_name, ProductionOrder.material_name,
        ))))
    return stmt


def list_material_shortages(
    session: Session, *, query: str = "", column_filters: dict[str, list[str]] | None = None,
    page: int = 1, page_size: int = 100, include_all: bool = False,
) -> dict[str, Any]:
    # The report is a material summary.  Search first identifies matching
    # material keys, then all shortage rows for those materials are included
    # so a project search does not show only a partial quantity.
    all_rows = list(session.execute(material_shortage_statement()).all())
    term = clean_text(query)
    matching_rows = all_rows if not term else list(session.execute(material_shortage_statement(term)).all())

    def shortage_key(issue: ProductionMaterialIssue) -> tuple[str, str]:
        code = clean_text(issue.material_code)
        return ("code", normalize(code)) if code else ("row", str(issue.id))

    matched_keys = {shortage_key(issue) for issue, _order, _material in matching_rows}
    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    def unique_values(values: set[str]) -> list[str]:
        return sorted(value for value in values if value)

    for issue, order, material in all_rows:
        key = shortage_key(issue)
        if key not in matched_keys:
            continue
        code = clean_text(material.code if material else issue.material_code)
        group = grouped.setdefault(key, {
            "id": None, "material_code": code, "material_name": clean_text(material.name if material else issue.material_name),
            "spec": clean_text(material.spec if material else issue.spec), "unit_values": set(),
            "required_quantity": Decimal("0"), "issued_quantity": Decimal("0"), "unissued_quantity": Decimal("0"),
            "work_order_values": {}, "project_names": set(), "product_names": set(), "issue_nos": set(),
            "source_rows": set(), "source_ids": set(), "imported_at": "",
        })
        group["id"] = group["id"] or issue.id
        group["material_name"] = group["material_name"] or clean_text(issue.material_name)
        group["spec"] = group["spec"] or clean_text(issue.spec)
        group["unit_values"].add(clean_text(issue.unit))
        for field in ("required_quantity", "issued_quantity", "unissued_quantity"):
            value = _number(getattr(issue, field))
            if value is not None:
                group[field] += value
        work_order_no = clean_text(issue.work_order_no).upper()
        if work_order_no:
            group["work_order_values"][work_order_no] = order.id if order else None
        project_name = clean_text(issue.project_name or (order.project_name if order else ""))
        if project_name:
            group["project_names"].add(project_name)
        product_name = clean_text((order.material_name if order else "") or issue.product_name)
        if product_name:
            group["product_names"].add(product_name)
        issue_no = clean_text(issue.issue_no)
        if issue_no:
            group["issue_nos"].add(issue_no)
        if issue.source_row is not None:
            group["source_rows"].add(str(issue.source_row))
        group["source_ids"].add(issue.id)
        imported_at = issue.imported_at.isoformat(timespec="seconds")
        group["imported_at"] = max(group["imported_at"], imported_at)

    summary_order_nos: set[str] = set()
    summary_unmatched_orders: set[str] = set()
    for group in grouped.values():
        for work_order_no, order_id in group["work_order_values"].items():
            summary_order_nos.add(work_order_no)
            if order_id is None:
                summary_unmatched_orders.add(work_order_no)

    aggregated_rows: list[dict[str, Any]] = []
    for group in sorted(grouped.values(), key=lambda item: (normalize(item["material_code"]), min(item["source_ids"]))):
        order_refs = [
            {"work_order_no": work_order_no, "order_id": order_id}
            for work_order_no, order_id in sorted(group["work_order_values"].items())
        ]
        work_order_nos = [item["work_order_no"] for item in order_refs]
        project_names = unique_values(group["project_names"])
        aggregated_rows.append({
            "id": group["id"], "work_order_no": "、".join(work_order_nos), "work_order_nos": work_order_nos,
            "order_refs": order_refs, "order_id": order_refs[0]["order_id"] if len(order_refs) == 1 else None,
            "project_name": "、".join(project_names), "project_names": project_names,
            "product_name": "、".join(unique_values(group["product_names"])),
            "issue_no": "、".join(unique_values(group["issue_nos"])),
            "material_code": group["material_code"], "material_name": group["material_name"],
            "spec": group["spec"], "unit": "、".join(unique_values(group["unit_values"])),
            "required_quantity": decimal_text(group["required_quantity"]),
            "issued_quantity": decimal_text(group["issued_quantity"]),
            "unissued_quantity": decimal_text(group["unissued_quantity"]),
            "source_row": "、".join(sorted(group["source_rows"], key=lambda value: (not value.isdigit(), value))),
            "source_ids": sorted(group["source_ids"]), "imported_at": group["imported_at"],
        })

    if column_filters:
        aggregated_rows = [row for row in aggregated_rows if row_matches_column_filters(row, column_filters)]
    total = len(aggregated_rows)
    page_size = max(total, 1) if include_all else min(max(int(page_size), 1), 500)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(int(page), 1), pages)
    rows = aggregated_rows[(page - 1) * page_size:page * page_size]
    for row in rows:
        row.update({"brand": "", "brand_en": "", "product_desc": "", "product_desc_en": "", "drawing_no": ""})
    return {"rows": rows, "total": total, "page": page, "page_size": page_size, "pages": pages,
            "summary": {"order_count": len(summary_order_nos), "material_count": total,
                        "unmatched_order_count": len(summary_unmatched_orders)}}


def _number(value: Any) -> Decimal | None:
    try:
        result = Decimal(clean_text(value).replace(",", ""))
        return result if result.is_finite() and result >= 0 else None
    except InvalidOperation:
        return None


def reconcile_materials(
    expected: list[dict[str, Any]], actual: list[dict[str, Any]], production_quantity: Decimal,
) -> list[dict[str, Any]]:
    """One material per row; only compare or sum quantities with like units."""
    groups: dict[str, dict[str, Any]] = {}
    units: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"expected": set(), "actual": set()})
    for side, source, field in (("expected", expected, "quantity"), ("actual", actual, "required_quantity")):
        for item in source:
            number = _number(item.get(field))
            # Zero planned issues are absent from the engineering definition;
            # exclude them before collecting units, but retain invalid quantities.
            if side == "actual" and number == 0:
                continue
            code, unit = clean_text(item.get("material_code")), clean_text(item.get("unit"))
            group = groups.setdefault(code, {
                "material_code": code, "material_name": "", "spec": "", "unit": "",
                "expected": defaultdict(Decimal), "actual": defaultdict(Decimal), "invalid": False,
                "invalid_expected": False, "invalid_actual": False,
                "expected_lines": 0, "actual_lines": 0, "issue_nos": set(),
            })
            for name in ("material_name", "spec"):
                group[name] = group[name] or clean_text(item.get(name))
            group[f"{side}_lines"] += 1
            units[code][side].add(unit)
            if number is None:
                group["invalid"] = True
                group[f"invalid_{side}"] = True
            else:
                group[side][unit] += number * production_quantity if side == "expected" else number
            if item.get("issue_no"):
                group["issue_nos"].add(item["issue_no"])
    rows = []
    for code, group in sorted(groups.items()):
        all_units = units[code]["expected"] | units[code]["actual"]
        mismatch = len(all_units) > 1 or "" in all_units
        group["unit"] = next(iter(all_units)) if len(all_units) == 1 else ""
        # Unit conversion requires an explicit ratio; do not infer one from names.
        delta = None if mismatch else sum(group["actual"].values(), Decimal(0)) - sum(group["expected"].values(), Decimal(0))

        def quantity_text(side: str) -> str:
            if group[f"invalid_{side}"]:
                return ""
            quantities = group[side]
            if len(units[code][side]) <= 1:
                return decimal_text(sum(quantities.values(), Decimal(0)))
            return "；".join(f"{decimal_text(value)} {unit or '未填单位'}" for unit, value in sorted(quantities.items()))

        if group["invalid"]:
            status = "数量异常"
        elif mismatch:
            status = "单位不一致"
        elif not group["expected_lines"]:
            status = "投料多项"
        elif not group["actual_lines"]:
            status = "投料缺项"
        else:
            status = "一致" if delta == 0 else "多投" if delta > 0 else "少投"
        rows.append({key: group[key] for key in ("material_code", "material_name", "spec", "unit")} | {
            "expected_quantity": quantity_text("expected"),
            "required_quantity": quantity_text("actual"),
            "difference_quantity": "" if status in {"单位不一致", "数量异常"} else decimal_text(delta),
            "issue_no": "、".join(sorted(group["issue_nos"])), "status": status,
            "change_type": COMPARISON_CHANGE_TYPES[status],
            "bom_units": "、".join(sorted(units[code]["expected"])),
            "issue_units": "、".join(sorted(units[code]["actual"])),
        })
    return sorted(rows, key=lambda row: (
        COMPARISON_STATUS_ORDER[row["status"]], normalize(row["material_code"]), row["unit"],
    ))
