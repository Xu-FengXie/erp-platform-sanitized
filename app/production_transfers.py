"""Project warehouse transfer proposals. No inventory or ERP mutations."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
from io import BytesIO
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coding import clean_text, normalize
from app.database import PROJECT_DIR, get_session
from app.importer import decimal_text
from app.models import Material, MaterialManagementDetail, ProductionMaterialIssue, ProductionOrder
from app.time_utils import network_beijing_now


router = APIRouter(prefix="/api/production-transfers", tags=["生产调仓"])
TEMPLATE = PROJECT_DIR / "data" / "templates" / "production_transfer.xlsx"
ZERO = Decimal("0")


def number(value: Any) -> Decimal:
    try:
        result = Decimal(clean_text(value).replace(",", "").replace("，", ""))
        if not result.is_finite():
            raise InvalidOperation
        return result
    except InvalidOperation as exc:
        raise ValueError(f"调仓计算发现无效数量：{clean_text(value) or '空白'}，请核对领料或库存数据") from exc


def warehouse_key(row: dict[str, Any]) -> str:
    return clean_text(row.get("warehouse_code")) or clean_text(row.get("warehouse_name"))


def plan_transfers(
    demands: list[dict[str, Any]], stocks: list[dict[str, Any]], *,
    targets: dict[str, str] | None = None, priorities: dict[str, int] | None = None,
    reserved_codes: set[str] | None = None,
) -> dict[str, Any]:
    """Consume Decimal quantities from one shared pool across all open work orders.

    With enough stock, reserve each project's own stock first. When stock is
    insufficient, allocate the entire contested pool only in explicit user order.
    """
    targets, priorities = targets or {}, priorities or {}
    reserved_codes = {normalize(code) for code in (reserved_codes or set())}
    warehouses = {warehouse_key(row): clean_text(row.get("warehouse_name")) or warehouse_key(row) for row in stocks if warehouse_key(row)}
    pools: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    warnings: list[str] = []
    for stock in stocks:
        key = (normalize(stock["material_code"]), clean_text(stock["unit"]), warehouse_key(stock),
               clean_text(stock.get("location_code")) or clean_text(stock.get("location_name")))
        if not key[2] or not key[1]:
            warnings.append(f"{stock['material_code']} 库存缺少仓库或单位，未参与调仓")
            continue
        pool = pools.setdefault(key, {**stock, "available": ZERO, "warehouse_key": key[2]})
        pool["available"] += number(stock["quantity"])
    for pool in pools.values():
        pool["available"] = max(pool["available"], ZERO)

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    blocking: list[str] = []
    rows = []
    for source in demands:
        row = dict(source)
        qty = number(row["quantity"])
        if qty <= 0:
            continue
        project = clean_text(row.get("project_name"))
        target = targets.get(project, "")
        if not target and project:
            matches = [key for key, label in warehouses.items() if normalize(label) == normalize(project) or normalize(key) == normalize(project)]
            if len(matches) == 1:
                target = matches[0]
        row.update(target_key=target, target_warehouse=warehouses.get(target, target),
                   demand_quantity=decimal_text(qty), local_quantity=ZERO,
                   transfer_quantity=ZERO, remaining_quantity=qty, status="", source_warehouses=set())
        if not target:
            row["status"] = "待绑定项目仓"
            blocking.append(f"{row['work_order_no']} / {project or '未填写项目'}：请指定调入项目仓")
        elif not clean_text(row.get("unit")):
            row["status"] = "待核对单位"
            blocking.append(f"{row['work_order_no']} / {row['material_code']}：领料单位为空")
        if not clean_text(row.get("material_code")):
            row["status"] = "待核对物料代码"
            blocking.append(f"{row['work_order_no']} / 领料明细物料代码为空")
        if normalize(row["material_code"]) in reserved_codes:
            row["status"] = "待核对已分配"
            blocking.append(f"{row['material_code']} 存在已分配记录，未确定其仓位占用，暂不自动调仓")
        rows.append(row)
        groups[(normalize(row["material_code"]), clean_text(row.get("unit")))].append(row)

    transfers: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    conflicts = []

    def consume(row: dict[str, Any], candidates: list[dict[str, Any]], *, local: bool) -> None:
        for pool in candidates:
            amount = min(row["remaining_quantity"], pool["available"])
            if amount <= 0:
                continue
            pool["available"] -= amount
            row["remaining_quantity"] -= amount
            row["local_quantity" if local else "transfer_quantity"] += amount
            if local:
                continue
            source_name = warehouses[pool["warehouse_key"]]
            location = clean_text(pool.get("location_name")) or clean_text(pool.get("location_code"))
            row["source_warehouses"].add(source_name)
            key = (normalize(row["material_code"]), row["unit"], pool["warehouse_key"],
                   clean_text(pool.get("location_code")) or location, row["target_key"])
            line = transfers.setdefault(key, {
                "material_code": row["material_code"], "material_name": row.get("material_name", ""),
                "spec": row.get("spec", ""), "unit": row["unit"], "quantity": ZERO,
                "source_warehouse": source_name, "source_warehouse_code": pool["warehouse_key"],
                "source_location": location, "source_location_code": clean_text(pool.get("location_code")),
                "target_warehouse": row["target_warehouse"], "target_warehouse_code": row["target_key"],
                "work_order_nos": set(), "project_names": set(), "order_quantities": defaultdict(Decimal),
            })
            line["quantity"] += amount
            line["work_order_nos"].add(row["work_order_no"])
            line["project_names"].add(row["project_name"])
            line["order_quantities"][row["work_order_no"]] += amount

    for (code, unit), items in groups.items():
        candidates = [pool for key, pool in sorted(pools.items()) if key[:2] == (code, unit)]
        other_units = sorted({key[1] for key, pool in pools.items() if key[0] == code and key[1] != unit and pool["available"] > 0})
        if other_units:
            warnings.append(f"{items[0]['material_code']} 另有库存单位 {'、'.join(other_units)}，与领料单位 {unit or '空白'} 不同，未混算")
        total = sum((number(row["quantity"]) for row in items), ZERO)
        available = sum((pool["available"] for pool in candidates), ZERO)
        orders = sorted({row["work_order_no"] for row in items})
        contested = len(orders) > 1 and ZERO < available < total
        if contested:
            ranks = [priorities.get(order, 0) for order in orders]
            unresolved = any(rank <= 0 for rank in ranks) or len(set(ranks)) != len(ranks)
            conflicts.append({"material_code": items[0]["material_code"], "material_name": items[0].get("material_name", ""),
                              "unit": unit, "demand_quantity": decimal_text(total), "stock_quantity": decimal_text(available),
                              "work_order_nos": orders, "unresolved": unresolved})
            if unresolved:
                for row in items:
                    row["status"] = row["status"] or "待指定优先级"
                continue
        # Invalid project mapping must not free stock for other competing orders.
        if any(row["status"] for row in items):
            for row in items:
                row["status"] = row["status"] or "关联工单待核对"
            continue
        ordered = sorted(items, key=lambda row: (priorities.get(row["work_order_no"], 10**9), row["work_order_no"], row["project_name"]))
        if contested:
            for row in ordered:
                consume(row, [pool for pool in candidates if pool["warehouse_key"] == row["target_key"]], local=True)
                consume(row, [pool for pool in candidates if pool["warehouse_key"] != row["target_key"]], local=False)
        else:
            for row in ordered:
                consume(row, [pool for pool in candidates if pool["warehouse_key"] == row["target_key"]], local=True)
            for row in ordered:
                consume(row, [pool for pool in candidates if pool["warehouse_key"] != row["target_key"]], local=False)
        for row in items:
            row["status"] = "仍欠料" if row["remaining_quantity"] > 0 else ("需调仓" if row["transfer_quantity"] > 0 else "本项目仓满足")

    for row in rows:
        for field in ("local_quantity", "transfer_quantity", "remaining_quantity"):
            row[field] = decimal_text(row[field])
        row["source_warehouses"] = "、".join(sorted(row["source_warehouses"]))
    lines = []
    for line in transfers.values():
        line["quantity"] = decimal_text(line["quantity"])
        line["work_order_nos"] = sorted(line["work_order_nos"])
        line["project_names"] = sorted(line["project_names"])
        line["order_quantities"] = {order: decimal_text(qty) for order, qty in line["order_quantities"].items()}
        line["work_order_no"] = "、".join(line["work_order_nos"])
        line["project_name"] = "、".join(line["project_names"])
        line["key"] = hashlib.sha256(json.dumps([
            normalize(line["material_code"]), line["unit"], line["source_warehouse_code"],
            line["source_location_code"] or line["source_location"], line["target_warehouse_code"],
        ], ensure_ascii=False).encode()).hexdigest()[:24]
        lines.append(line)
    return {"demands": rows, "transfers": lines, "conflicts": conflicts,
            "blocking": sorted(set(blocking)), "warnings": sorted(set(warnings))}


def load_transfer_inputs(session: Session) -> dict[str, Any]:
    orders = {clean_text(row.work_order_no).upper(): row for row in session.scalars(select(ProductionOrder)).all()}
    issues = session.scalars(select(ProductionMaterialIssue).order_by(ProductionMaterialIssue.id)).all()
    materials = {normalize(row.code): row for row in session.scalars(select(Material)).all()}
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for issue in issues:
        order_no = clean_text(issue.work_order_no).upper()
        order = orders.get(order_no)
        if order and clean_text(order.document_status) in {"结案", "关闭", "已关闭", "作废", "取消", "已结案"}:
            continue
        qty = number(issue.unissued_quantity)
        if qty <= 0:
            continue
        code = clean_text(issue.material_code)
        material = materials.get(normalize(code))
        # Keep the issue's actual project and unit; do not replace with a different
        # purchase unit or a product-level project when a line specifies its own.
        project = clean_text(issue.project_name) or (clean_text(order.project_name) if order else "")
        key = (order_no, project, normalize(code), clean_text(issue.unit))
        row = groups.setdefault(key, {
            "work_order_no": order_no, "order_id": order.id if order else None,
            "project_name": project, "material_code": material.code if material else code,
            "material_name": clean_text(material.name if material else issue.material_name),
            "spec": clean_text(material.spec if material else issue.spec), "unit": clean_text(issue.unit),
            "quantity": ZERO, "issue_ids": [],
        })
        row["quantity"] += qty
        row["issue_ids"].append(issue.id)
    demands = []
    for row in groups.values():
        row["quantity"] = decimal_text(row["quantity"])
        demands.append(row)
    stocks = [{field: clean_text(getattr(row, field)) for field in (
        "material_code", "unit", "quantity", "warehouse_code", "warehouse_name", "location_code", "location_name",
    )} for row in session.scalars(select(MaterialManagementDetail).where(MaterialManagementDetail.source_type == "库存").order_by(MaterialManagementDetail.id)).all()]
    reserved = {row.material_code for row in session.scalars(select(MaterialManagementDetail).where(
        MaterialManagementDetail.source_type == "已分配",
    )).all() if number(row.quantity) > 0}
    catalog = {warehouse_key(row): {"value": warehouse_key(row), "label": row["warehouse_name"] or warehouse_key(row)}
               for row in stocks if warehouse_key(row)}
    return {"demands": demands, "stocks": stocks, "reserved_codes": sorted(reserved), "warehouses": list(catalog.values())}


class TransferRequest(BaseModel):
    order_ids: list[int] = Field(default_factory=list, max_length=2000)
    priorities: dict[str, int] = Field(default_factory=dict)
    targets: dict[str, str] = Field(default_factory=dict)
    snapshot: str = ""
    export_selection: dict[str, list[str]] | None = None


def prepare_transfer_plan(session: Session, request: TransferRequest) -> dict[str, Any]:
    inputs = load_transfer_inputs(session)
    keys = {row["value"] for row in inputs["warehouses"]}
    if any(value not in keys for value in request.targets.values()):
        raise ValueError("调入仓库不在当前库存仓库清单中，请刷新后重新选择")
    if any(rank <= 0 or rank > 100000 for rank in request.priorities.values()):
        raise ValueError("工单优先级必须是 1 至 100000 的整数，数字越小越优先")
    if request.order_ids:
        known_ids = set(session.scalars(select(ProductionOrder.id).where(ProductionOrder.id.in_(request.order_ids))).all())
        if not set(request.order_ids).issubset(known_ids):
            raise ValueError("部分所选工单已不存在，请刷新工单列表后重新选择")
    result = plan_transfers(inputs["demands"], inputs["stocks"], targets=request.targets,
                            priorities=request.priorities, reserved_codes=set(inputs["reserved_codes"]))
    all_demands = result["demands"]
    selected = set(request.order_ids)
    scope = [row for row in all_demands if not selected or row["order_id"] in selected]
    scope_codes = {normalize(row["material_code"]) for row in scope}
    # All active demand participates even for selected-order exports; otherwise a
    # filtered view could silently spend stock that another work order needs.
    result["demands"] = scope
    if selected:
        ignored = selected - {row["order_id"] for row in scope}
        if ignored:
            result["warnings"].append(f"所选工单中 {len(ignored)} 张已结案或没有未领数量，未参与调仓")
    scope_orders = {row["work_order_no"] for row in scope}
    result["transfers"] = scope_transfers(result["transfers"], scope_orders)
    result["conflicts"] = [row for row in result["conflicts"] if normalize(row["material_code"]) in scope_codes]
    result["blocking"] = [message for message in result["blocking"] if any(
        message.startswith(row["work_order_no"] + " /") or message.startswith(row["material_code"] + " ") for row in scope)]
    result["blocking"].extend(f"{row['material_code']} 的关联工单需要先完成项目仓或单位核对" for row in scope if row["status"] == "关联工单待核对")
    result["warehouses"] = inputs["warehouses"]
    involved = [row for row in all_demands if normalize(row["material_code"]) in scope_codes]
    priority_orders = {order for conflict in result["conflicts"] for order in conflict["work_order_nos"]}
    result["orders"] = [{"work_order_no": order, "project_name": "、".join(sorted({row["project_name"] for row in involved if row["work_order_no"] == order})),
                         "priority": request.priorities.get(order), "in_scope": order in scope_orders}
                        for order in sorted(priority_orders)]
    result["projects"] = [{"project_name": project, "target": next((row["target_key"] for row in involved if row["project_name"] == project), "")}
                          for project in sorted({row["project_name"] for row in involved})]
    result["snapshot"] = hashlib.sha256(json.dumps({"inputs": inputs, "request": request.model_dump(exclude={"snapshot", "export_selection"})}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    result["summary"] = {"order_count": len(scope_orders), "transfer_lines": len(result["transfers"]),
                         "material_count": len({row["material_code"] for row in result["transfers"]}),
                         "priority_conflicts": sum(row["unresolved"] for row in result["conflicts"]),
                         "unmet_lines": sum(number(row["remaining_quantity"]) > 0 for row in scope)}
    result["can_export"] = bool(result["transfers"]) and not result["blocking"] and not result["summary"]["priority_conflicts"]
    return result


def scope_transfers(lines: list[dict[str, Any]], orders: set[str]) -> list[dict[str, Any]]:
    # Each movement keeps per-order quantities so a subset export cannot include
    # quantities assigned to another work order sharing the same source/target.
    result = []
    for line in lines:
        selected_orders = set(line["work_order_nos"]) & orders
        if not selected_orders:
            continue
        result.append({**line, "work_order_nos": sorted(selected_orders), "work_order_no": "、".join(sorted(selected_orders)),
                       "quantity": decimal_text(sum((number(line["order_quantities"][order]) for order in selected_orders), ZERO)),
                       "order_quantities": {order: line["order_quantities"][order] for order in selected_orders}})
    return result


def export_selected_lines(result: dict[str, Any], selection: dict[str, list[str]] | None) -> list[dict[str, Any]]:
    if selection is None:
        return result["transfers"]
    by_key = {line["key"]: line for line in result["transfers"]}
    rows = []
    for key, orders in selection.items():
        line = by_key.get(key)
        if line is None or not orders or not set(orders).issubset(line["work_order_nos"]):
            raise ValueError("调仓筛选范围已失效，请重新计算后再导出")
        rows.extend(scope_transfers([line], set(orders)))
    if not rows:
        raise ValueError("当前筛选结果没有可导出的调仓明细")
    return rows


def export_transfer_workbook(template: Path, lines: list[dict[str, Any]]) -> bytes:
    """Patch only worksheet values in the supplied template, preserving styles."""
    if not template.is_file():
        raise ValueError("调仓申请模板缺失，请恢复 data/templates/production_transfer.xlsx")
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
    tag = lambda name: f"{{{ns}}}{name}"
    output = BytesIO()
    with ZipFile(template) as source, ZipFile(output, "w") as target:
        sheet = ET.fromstring(source.read("xl/worksheets/sheet1.xml"))
        data = sheet.find(tag("sheetData"))
        if data is None:
            raise ValueError("调仓申请模板没有有效明细页")
        sample = deepcopy(data.find(f"{tag('row')}[@r='2']"))
        for row in list(data):
            if row.get("r") != "1":
                data.remove(row)
        for index, line in enumerate(lines, 2):
            row = ET.SubElement(data, tag("row"), {**(sample.attrib if sample is not None else {}), "r": str(index)})
            values = [None, line["material_code"], line["material_name"], line["spec"], line["quantity"],
                      line["source_warehouse"], line["target_warehouse"]]
            for column, value in enumerate(values):
                ref = chr(65 + column)
                sample_cell = sample.find(f"{tag('c')}[@r='{ref}2']") if sample is not None else None
                attrib = {"r": f"{ref}{index}"}
                if sample_cell is not None and sample_cell.get("s"):
                    attrib["s"] = sample_cell.get("s")
                cell = ET.SubElement(row, tag("c"), attrib)
                if column == 0:
                    ET.SubElement(cell, tag("f")).text = "ROW()-1"
                    ET.SubElement(cell, tag("v")).text = str(index - 1)
                elif column == 4:
                    ET.SubElement(cell, tag("v")).text = decimal_text(number(value))
                else:
                    cell.set("t", "inlineStr")
                    ET.SubElement(ET.SubElement(cell, tag("is")), tag("t")).text = str(value or "")
        last = max(len(lines) + 1, 1)
        for name in ("dimension", "autoFilter"):
            element = sheet.find(tag(name))
            if element is not None:
                element.set("ref", f"A1:G{last}")
        for entry in source.infolist():
            content = ET.tostring(sheet, encoding="utf-8", xml_declaration=True) if entry.filename == "xl/worksheets/sheet1.xml" else source.read(entry.filename)
            target.writestr(entry, content)
    return output.getvalue()


@router.post("/preview")
def preview_transfer(request: TransferRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return prepare_transfer_plan(session, request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/export")
def export_transfer(request: TransferRequest, session: Session = Depends(get_session)) -> Response:
    try:
        result = prepare_transfer_plan(session, request)
        if not request.snapshot or request.snapshot != result["snapshot"]:
            raise HTTPException(status_code=409, detail="库存、欠料或分配设置已变化，请重新计算并核对调仓申请后导出")
        if not result["can_export"]:
            raise HTTPException(status_code=409, detail="请先处理项目仓绑定、单位或工单优先级冲突；没有可调仓明细时无需导出")
        content = export_transfer_workbook(TEMPLATE, export_selected_lines(result, request.export_selection))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filename = f"调仓申请-{network_beijing_now():%Y%m%d-%H%M}.xlsx"
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
