"""Production issue snapshots joined by work order, with source-authoritative shortages."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.importer import decimal_text, workbook_dict_rows
from app.models import Material, ProductionMaterialIssue, ProductionOrder
from app.table_filters import row_matches_column_filters
from app.time_utils import network_beijing_now


HEADER_FIELDS = {
    "生产投料单号": "issue_no", "生产/委外订单号": "work_order_no", "项目": "project_name",
    "产品代码": "product_code", "产品名称": "product_name", "产品规格型号": "product_spec",
    "生产数量": "production_quantity", "审核标志": "audit_flag",
}
REQUIRED_HEADERS = {"生产投料单号", "生产/委外订单号", "子项物料长代码", "应发数量", "已领数量", "未领数量"}


def quantity(value: object, *, header: str, row: int, optional: bool = False) -> str:
    text = clean_text(value).replace(",", "").replace("，", "")
    if optional and not text:
        return ""
    try:
        number = Decimal(text)
        if not number.is_finite():
            raise InvalidOperation
    except InvalidOperation as exc:
        raise ValueError(f"领料表第 {row} 行“{header}”不是有效数量，已保留原领料数据") from exc
    return decimal_text(number)


def refresh_production_material_issues(session: Session, source: Path) -> dict[str, Any]:
    source = Path(source)
    if not source.is_file():
        raise ValueError(f"生产领料数据源不存在：{source}")
    source_rows = workbook_dict_rows(source, sheet_name="生产投料单序时簿")
    if not source_rows or not REQUIRED_HEADERS.issubset(source_rows[0][1]):
        raise ValueError("领料表缺少生产投料单号、生产/委外订单号、子项物料代码或领料数量字段，已保留原领料数据")
    details: list[dict[str, Any]] = []
    context: dict[str, str] = {}
    timestamp = network_beijing_now()
    skipped = 0
    for row_number, values in source_rows:
        issue_no = clean_text(values.get("生产投料单号"))
        if issue_no.startswith(("合计", "小计", "总计")):
            context = {}
            skipped += 1
            continue
        if issue_no == "生产投料单号":
            skipped += 1
            continue
        # Only inherit merged header cells inside the same document. A new
        # document must provide its own work order, even when project is blank.
        if issue_no and issue_no != context.get("issue_no"):
            context = {field: clean_text(values.get(header)) for header, field in HEADER_FIELDS.items()}
        else:
            for header, field in HEADER_FIELDS.items():
                if clean_text(values.get(header)):
                    context[field] = clean_text(values[header])
        code = clean_text(values.get("子项物料长代码"))
        if not code or code.startswith(("合计", "小计", "总计")):
            skipped += 1
            continue
        if not context.get("work_order_no") or not context.get("issue_no"):
            raise ValueError(f"领料表第 {row_number} 行缺少工单号或投料单号，已保留原领料数据")
        detail: dict[str, Any] = {
            **context,
            "work_order_no": context["work_order_no"].upper(),
            "material_code": code,
            "material_name": clean_text(values.get("子项物料名称")),
            "spec": clean_text(values.get("规格型号")),
            "unit": clean_text(values.get("单位")),
            "batch_no": clean_text(values.get("批次")),
            "source_file": str(source), "source_row": row_number, "imported_at": timestamp,
        }
        for header, field in (("应发数量", "required_quantity"), ("已领数量", "issued_quantity"),
                              ("未领数量", "unissued_quantity"), ("库存数量", "stock_quantity")):
            detail[field] = quantity(values.get(header), header=header, row=row_number, optional=header == "库存数量")
        details.append(detail)
    if not details:
        raise ValueError("领料表没有有效子项明细，已保留原领料数据")
    order_nos = {detail["work_order_no"] for detail in details}
    known = {clean_text(value).upper() for value in session.scalars(select(ProductionOrder.work_order_no)).all()}
    # Parse and validate the complete snapshot before replacing any stored rows.
    session.execute(delete(ProductionMaterialIssue))
    session.add_all(ProductionMaterialIssue(**detail) for detail in details)
    session.commit()
    return {
        "source_file": str(source), "detail_rows": len(details),
        "document_count": len({detail["issue_no"] for detail in details}), "order_count": len(order_nos),
        "matched_orders": len(order_nos & known), "unmatched_order_nos": sorted(order_nos - known),
        "skipped_rows": skipped, "imported_at": timestamp.isoformat(timespec="seconds"),
    }


def empty_issue_summary() -> dict[str, Any]:
    return {"status": "无领料记录", "line_count": 0, "shortage_lines": 0,
            "complete_lines": 0, "document_count": 0, "issue_nos": [], "issue_no": "", "issue_no_conflict": False, "imported_at": ""}


def issue_summary_index(session: Session) -> dict[str, dict[str, Any]]:
    summaries: dict[str, dict[str, Any]] = {}
    documents: dict[str, set[str]] = defaultdict(set)
    issued: dict[str, bool] = defaultdict(bool)
    rows = session.execute(select(
        ProductionMaterialIssue.work_order_no, ProductionMaterialIssue.issue_no,
        ProductionMaterialIssue.issued_quantity, ProductionMaterialIssue.unissued_quantity,
        ProductionMaterialIssue.imported_at,
    ))
    for order_no, issue_no, issued_qty, unissued_qty, imported_at in rows:
        key = clean_text(order_no).upper()
        summary = summaries.setdefault(key, empty_issue_summary())
        summary["line_count"] += 1
        if Decimal(unissued_qty) > 0:
            summary["shortage_lines"] += 1
        else:
            summary["complete_lines"] += 1
        issued[key] |= Decimal(issued_qty) > 0
        documents[key].add(issue_no)
        summary["imported_at"] = max(summary["imported_at"], imported_at.isoformat(timespec="seconds"))
    for key, summary in summaries.items():
        summary["status"] = "已领齐" if not summary["shortage_lines"] else ("欠料" if issued[key] else "未领料")
        summary["document_count"] = len(documents[key])
        summary["issue_nos"] = sorted({clean_text(value) for value in documents[key] if clean_text(value)})
        summary["issue_no_conflict"] = len(summary["issue_nos"]) > 1
        summary["issue_no"] = summary["issue_nos"][0] if len(summary["issue_nos"]) == 1 else ""
    return summaries


def list_order_material_issues(
    session: Session, order: ProductionOrder, *, query: str = "", only_shortage: bool = False,
    column_filters: dict[str, list[str]] | None = None, page: int = 1, page_size: int = 100,
    include_all: bool = False,
) -> dict[str, Any]:
    key = clean_text(order.work_order_no).upper()
    details = session.scalars(select(ProductionMaterialIssue).where(
        ProductionMaterialIssue.work_order_no == key,
    ).order_by(ProductionMaterialIssue.issue_no, ProductionMaterialIssue.source_row)).all()
    codes = {row.material_code for row in details}
    materials = {row.code: row for row in session.scalars(select(Material).where(Material.code.in_(codes))).all()} if codes else {}
    summary = issue_summary_index(session).get(key, empty_issue_summary())
    header_values = {
        field: sorted({clean_text(getattr(item, field)) for item in details if clean_text(getattr(item, field))})
        for field in ("issue_no", "project_name", "audit_flag")
    }
    if clean_text(order.project_name):
        header_values["project_name"] = sorted(set(header_values["project_name"]) | {clean_text(order.project_name)})
    header_values["bom_code"] = [clean_text(order.bom_code)] if clean_text(order.bom_code) else []
    term = clean_text(query).casefold()
    rows = []
    for row in details:
        material = materials.get(row.material_code)
        payload = {field: getattr(row, field) for field in (
            "id", "issue_no", "work_order_no", "project_name", "product_code", "product_name", "product_spec",
            "material_code", "required_quantity", "issued_quantity", "unissued_quantity", "stock_quantity",
            "batch_no", "audit_flag", "source_row",
        )}
        payload.update({
            "material_name": clean_text(material.name) if material else row.material_name,
            "spec": clean_text(material.spec) if material else row.spec,
            "brand": clean_text(material.brand) if material else row.brand if hasattr(row, "brand") else "",
            "brand_en": clean_text(material.brand_en) if material else "",
            "product_desc": clean_text(material.product_desc) if material else "",
            "product_desc_en": clean_text(material.product_desc_en) if material else "",
            "drawing_no": clean_text(material.drawing_no) if material else "",
            # Quantities are denominated in the source unit; never substitute a
            # different purchase unit from master data without a conversion.
            "unit": row.unit, "master_matched": material is not None,
            "status": "欠料" if Decimal(row.unissued_quantity) > 0 else "已领齐",
        })
        if only_shortage and Decimal(row.unissued_quantity) <= 0:
            continue
        if term and term not in " ".join(str(value) for value in payload.values()).casefold():
            continue
        if column_filters and not row_matches_column_filters(payload, column_filters):
            continue
        rows.append(payload)
    total = len(rows)
    page_size = max(total, 1) if include_all else min(max(int(page_size), 1), 500)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(int(page), 1), pages)
    start = (page - 1) * page_size
    return {
        "order": {"id": order.id, "work_order_no": order.work_order_no, "material_code": order.material_code,
                  "material_name": order.material_name, "spec": order.spec, "project_name": order.project_name},
        "summary": summary,
        "header": {key: values for key, values in header_values.items()},
        "rows": rows[start:start + page_size], "total": total,
        "page": page, "page_size": page_size, "pages": pages,
    }
