from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    BomHeader,
    BomItem,
    Material,
    MrpRun,
    MrpRunItem,
    PurchaseRequisition,
    PurchaseRequisitionChange,
    PurchaseRequisitionItem,
    SupplyChainException,
)
from app.time_utils import network_beijing_now


MRP_CALCULATION_POLICY = (
    "末级毛需求=BOM累计用量×成品需求数量；可用库存=max(库存,0)；"
    "有效在途供应=max(已请购,在途,待入库)，避免采购流程阶段数量重复抵扣；"
    "净需求=max(毛需求-可用库存-有效在途供应,0)；已分配仅展示，不参与本次抵扣。"
)
INACTIVE_BOM_STATUSES = {"已禁用", "禁用", "已删除", "删除"}


def clean_text(value: Any) -> str:
    return str(value or "").replace("\x00", "").strip()


def quantity_decimal(value: Any) -> Decimal:
    text = clean_text(value).replace(",", "")
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"数量格式不正确：{value}") from exc


def format_quantity(value: Decimal | Any) -> str:
    number = value if isinstance(value, Decimal) else quantity_decimal(value)
    normalized = number.normalize()
    if normalized == normalized.to_integral():
        return str(normalized.quantize(Decimal("1")))
    return format(normalized, "f").rstrip("0").rstrip(".")


def _next_number(session: Session, model: type, column: Any, prefix: str, width: int = 4) -> str:
    latest = session.scalar(select(column).where(column.like(f"{prefix}%")).order_by(column.desc()).limit(1))
    try:
        serial = int(clean_text(latest).rsplit("-", 1)[-1]) + 1 if latest else 1
    except ValueError:
        serial = 1
    return f"{prefix}{serial:0{width}d}"


def next_mrp_run_no(session: Session) -> str:
    return _next_number(session, MrpRun, MrpRun.run_no, f"MRP-{network_beijing_now():%Y%m%d}-")


def next_purchase_requisition_no(session: Session) -> str:
    return _next_number(session, PurchaseRequisition, PurchaseRequisition.request_no, f"PR-{network_beijing_now():%Y%m%d}-")


def resolve_bom_structure_code(session: Session, value: str) -> tuple[str, BomHeader | None]:
    code = clean_text(value)
    header = session.scalar(select(BomHeader).where(
        ((BomHeader.structure_code == code) | (BomHeader.kingdee_bom_code == code)),
        BomHeader.is_current.is_(True),
        BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    ).order_by(BomHeader.id.desc()))
    if header is None:
        header = session.scalar(select(BomHeader).where(
            (BomHeader.structure_code == code) | (BomHeader.kingdee_bom_code == code)
        ).order_by(BomHeader.id.desc()))
    return (clean_text(header.structure_code) if header else code), header


def _active_bom_rows(session: Session) -> list[BomItem]:
    current_ids = set(session.scalars(select(BomHeader.id).where(
        BomHeader.is_current.is_(True),
        BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all())
    rows = session.scalars(select(BomItem).order_by(BomItem.bom_code, BomItem.id)).all()
    return [row for row in rows if row.bom_header_id is None or row.bom_header_id in current_ids]


def explode_terminal_requirements(session: Session, bom_code: str) -> tuple[str, BomHeader | None, list[dict[str, Any]], list[str]]:
    structure_code, header = resolve_bom_structure_code(session, bom_code)
    rows = [row for row in _active_bom_rows(session) if clean_text(row.status) not in INACTIVE_BOM_STATUSES]
    by_bom: dict[str, list[BomItem]] = defaultdict(list)
    for row in rows:
        key = clean_text(row.bom_code) or clean_text(row.parent_code)
        if key:
            by_bom[key].append(row)
    if structure_code not in by_bom:
        raise ValueError(f"未找到BOM：{bom_code}")

    totals: dict[str, dict[str, Any]] = {}
    issues: list[str] = []
    stack: list[tuple[str, BomItem, Decimal, tuple[str, ...]]] = [
        (structure_code, row, Decimal("1"), (structure_code,)) for row in reversed(by_bom[structure_code])
    ]
    while stack:
        current_bom, row, factor, path = stack.pop()
        child_code = clean_text(row.child_code)
        if not child_code:
            issues.append(f"{current_bom}存在空子物料代码")
            continue
        try:
            cumulative = factor * quantity_decimal(row.quantity)
        except ValueError:
            issues.append(f"{current_bom}>{child_code}用量无法计算：{row.quantity}")
            continue
        child_path = path + (child_code,)
        if child_code in by_bom:
            if child_code in path:
                issues.append(f"BOM循环引用：{' > '.join(child_path)}")
                continue
            stack.extend((child_code, child, cumulative, child_path) for child in reversed(by_bom[child_code]))
            continue
        item = totals.setdefault(child_code, {
            "material_code": child_code,
            "bom_unit_quantity": Decimal("0"),
            "unit": clean_text(row.unit) or "个",
            "source_paths": set(),
        })
        item["bom_unit_quantity"] += cumulative
        item["source_paths"].add(" > ".join(child_path))
    terminal_rows = sorted(totals.values(), key=lambda row: row["material_code"])
    return structure_code, header, terminal_rows, issues


def create_mrp_run(
    session: Session,
    *,
    bom_code: str,
    demand_quantity: Any,
    requester: str = "PMC",
    project_no: str = "",
    project_name: str = "",
    required_date: str = "",
) -> MrpRun:
    demand = quantity_decimal(demand_quantity)
    if demand <= 0:
        raise ValueError("需求数量必须大于0")
    structure_code, header, terminal_rows, issues = explode_terminal_requirements(session, bom_code)
    run = MrpRun(
        run_no=next_mrp_run_no(session),
        bom_code=clean_text(header.kingdee_bom_code) if header and clean_text(header.kingdee_bom_code) else structure_code,
        product_code=structure_code,
        product_name=clean_text(header.parent_name) if header else "",
        product_spec=clean_text(header.parent_spec) if header else "",
        demand_quantity=format_quantity(demand),
        project_no=clean_text(project_no),
        project_name=clean_text(project_name),
        required_date=clean_text(required_date),
        requester=clean_text(requester) or "PMC",
        status="待复核",
        calculation_policy=MRP_CALCULATION_POLICY,
        issue_summary="；".join(issues),
    )
    session.add(run)
    session.flush()
    gross_total = Decimal("0")
    net_total = Decimal("0")
    shortage_count = 0
    pending_exceptions: list[dict[str, Any]] = []
    for line_no, source in enumerate(terminal_rows, start=1):
        code = source["material_code"]
        master = session.scalar(select(Material).where(Material.code == code))
        gross = source["bom_unit_quantity"] * demand
        stock = max(quantity_decimal(master.stock_qty), Decimal("0")) if master else Decimal("0")
        allocated = max(quantity_decimal(master.allocated_qty), Decimal("0")) if master else Decimal("0")
        available_stock = stock
        requested = max(quantity_decimal(master.requested_qty), Decimal("0")) if master else Decimal("0")
        in_transit = max(quantity_decimal(master.in_transit_qty), Decimal("0")) if master else Decimal("0")
        pending = max(quantity_decimal(master.pending_inbound_qty), Decimal("0")) if master else Decimal("0")
        effective_pipeline = max(requested, in_transit, pending)
        net = max(gross - available_stock - effective_pipeline, Decimal("0"))
        gross_total += gross
        net_total += net
        shortage_count += int(net > 0)
        delay_days = 0
        result_status = "充足" if net <= 0 else "缺料"
        if clean_text(required_date):
            try:
                due = date.fromisoformat(clean_text(required_date)[:10])
                delay_days = max((date.today() - due).days, 0) if net > 0 else 0
                if delay_days > 0:
                    result_status = "延期"
            except ValueError:
                issues.append(f"需求日期格式无法识别：{required_date}")
                result_status = "待核对"
        if master is None:
            pending_exceptions.append({"type": "主数据缺失", "severity": "高", "material_code": code, "message": f"末级物料 {code} 未找到物料主数据"})
        elif net > 0:
            pending_exceptions.append({"type": "延期" if result_status == "延期" else "缺料", "severity": "高" if result_status == "延期" else "中", "material_code": code, "message": f"MRP {run.run_no} 净需求 {format_quantity(net)}，可用供应不足"})
        session.add(MrpRunItem(
            mrp_run_id=run.id,
            line_no=line_no,
            material_code=code,
            material_name=clean_text(master.name) if master else "",
            spec=clean_text(master.spec) if master else "",
            unit=clean_text(master.unit) if master else source["unit"],
            bom_unit_quantity=format_quantity(source["bom_unit_quantity"]),
            gross_requirement_qty=format_quantity(gross),
            stock_qty=format_quantity(stock),
            allocated_qty=format_quantity(allocated),
            available_stock_qty=format_quantity(available_stock),
            requested_qty=format_quantity(requested),
            in_transit_qty=format_quantity(in_transit),
            pending_inbound_qty=format_quantity(pending),
            effective_pipeline_qty=format_quantity(effective_pipeline),
            system_net_requirement_qty=format_quantity(net),
            planned_purchase_qty=format_quantity(net),
            required_date=clean_text(required_date),
            project_no=clean_text(project_no),
            project_name=clean_text(project_name),
            shortage_qty=format_quantity(net),
            delay_days=str(delay_days),
            result_status=result_status,
            source_paths=json.dumps(sorted(source["source_paths"]), ensure_ascii=False),
            master_match_status="已匹配" if master else "主数据缺失",
        ))
    run.line_count = len(terminal_rows)
    run.shortage_line_count = shortage_count
    run.gross_requirement_total = format_quantity(gross_total)
    run.net_requirement_total = format_quantity(net_total)
    run.issue_summary = "；".join(issues)
    for issue in issues:
        pending_exceptions.append({"type": "BOM异常", "severity": "高", "material_code": "", "message": issue})
    for item in pending_exceptions:
        existing = session.scalar(select(SupplyChainException).where(
            SupplyChainException.source_type == "MRP",
            SupplyChainException.source_id == run.run_no,
            SupplyChainException.exception_type == item["type"],
            SupplyChainException.material_code == item["material_code"],
            SupplyChainException.status == "待处理",
        ))
        if existing is None:
            session.add(SupplyChainException(
                source_module="MRP", source_type="MRP", source_id=run.run_no,
                material_code=item["material_code"], project_no=clean_text(project_no),
                project_name=clean_text(project_name), exception_type=item["type"],
                severity=item["severity"], status="待处理", message=item["message"],
                details=json.dumps({"required_date": clean_text(required_date)}, ensure_ascii=False),
            ))
    session.commit()
    session.refresh(run)
    return run


def create_multi_mrp_run(
    session: Session,
    *,
    demands: list[dict[str, Any]],
    requester: str = "PMC",
    project_name: str = "",
) -> MrpRun:
    """Calculate several product BOM demands in one run and merge terminal materials."""
    if not demands:
        raise ValueError("至少填写一行产品BOM需求")
    aggregated: dict[str, dict[str, Any]] = {}
    demand_descriptions: list[str] = []
    all_issues: list[str] = []
    for index, demand_line in enumerate(demands, start=1):
        bom_code = clean_text(demand_line.get("bom_code"))
        quantity = quantity_decimal(demand_line.get("demand_quantity"))
        if not bom_code or quantity <= 0:
            raise ValueError(f"第{index}行产品BOM和需求数量必须有效")
        line_project = clean_text(demand_line.get("project_name"))
        line_date = clean_text(demand_line.get("required_date"))
        structure_code, header, terminals, issues = explode_terminal_requirements(session, bom_code)
        all_issues.extend(issues)
        label = clean_text(header.parent_name if header else structure_code) or structure_code
        demand_descriptions.append(f"{structure_code}×{format_quantity(quantity)}")
        for source in terminals:
            code = source["material_code"]
            current = aggregated.setdefault(code, {
                "material_code": code, "bom_unit_quantity": Decimal("0"), "unit": source["unit"],
                "source_paths": set(), "required_dates": set(), "projects": set(), "products": set(),
            })
            current["bom_unit_quantity"] += source["bom_unit_quantity"] * quantity
            current["source_paths"].update(source["source_paths"])
            if line_date: current["required_dates"].add(line_date)
            if line_project: current["projects"].add(line_project)
            current["products"].add(label)
    common_project = clean_text(project_name) or ("、".join(sorted({p for item in aggregated.values() for p in item["projects"]})) if aggregated else "")
    run = MrpRun(
        run_no=next_mrp_run_no(session), bom_code="多产品MRP", product_code="MULTI",
        product_name="多产品需求", product_spec="", demand_quantity="",
        project_name=common_project, requester=clean_text(requester) or "PMC", status="待复核",
        calculation_policy=MRP_CALCULATION_POLICY + "；多产品行先分别展开，再按末级物料代码汇总。",
        issue_summary="；".join(all_issues),
    )
    session.add(run)
    session.flush()
    gross_total = Decimal("0")
    net_total = Decimal("0")
    shortage_count = 0
    exceptions: list[dict[str, Any]] = []
    for line_no, source in enumerate(sorted(aggregated.values(), key=lambda row: row["material_code"]), start=1):
        code = source["material_code"]
        master = session.scalar(select(Material).where(Material.code == code))
        gross = source["bom_unit_quantity"]
        stock = max(quantity_decimal(master.stock_qty), Decimal("0")) if master else Decimal("0")
        allocated = max(quantity_decimal(master.allocated_qty), Decimal("0")) if master else Decimal("0")
        available_stock = stock
        requested = max(quantity_decimal(master.requested_qty), Decimal("0")) if master else Decimal("0")
        in_transit = max(quantity_decimal(master.in_transit_qty), Decimal("0")) if master else Decimal("0")
        pending = max(quantity_decimal(master.pending_inbound_qty), Decimal("0")) if master else Decimal("0")
        pipeline = max(requested, in_transit, pending)
        net = max(gross - available_stock - pipeline, Decimal("0"))
        due_dates = sorted(source["required_dates"])
        delay_days = 0
        result_status = "充足" if net <= 0 else "缺料"
        for due_text in due_dates:
            try:
                delay_days = max(delay_days, max((date.today() - date.fromisoformat(due_text[:10])).days, 0))
            except ValueError:
                all_issues.append(f"需求日期格式无法识别：{due_text}")
        if delay_days and net > 0: result_status = "延期"
        if master is None:
            exceptions.append({"type": "主数据缺失", "severity": "高", "message": f"末级物料 {code} 未找到物料主数据"})
        elif net > 0:
            exceptions.append({"type": result_status, "severity": "高" if result_status == "延期" else "中", "message": f"多产品MRP净需求 {format_quantity(net)}，可用供应不足"})
        gross_total += gross; net_total += net; shortage_count += int(net > 0)
        session.add(MrpRunItem(
            mrp_run_id=run.id, line_no=line_no, material_code=code,
            material_name=clean_text(master.name) if master else "", spec=clean_text(master.spec) if master else "",
            unit=clean_text(master.unit) if master else source["unit"], bom_unit_quantity=format_quantity(gross),
            gross_requirement_qty=format_quantity(gross), stock_qty=format_quantity(stock), allocated_qty=format_quantity(allocated),
            available_stock_qty=format_quantity(available_stock), requested_qty=format_quantity(requested), in_transit_qty=format_quantity(in_transit),
            pending_inbound_qty=format_quantity(pending), effective_pipeline_qty=format_quantity(pipeline),
            system_net_requirement_qty=format_quantity(net), planned_purchase_qty=format_quantity(net),
            required_date="、".join(due_dates), project_name="、".join(sorted(source["projects"])),
            shortage_qty=format_quantity(net), delay_days=str(delay_days), result_status=result_status,
            source_paths=json.dumps(sorted(source["source_paths"]), ensure_ascii=False), master_match_status="已匹配" if master else "主数据缺失",
        ))
    run.line_count = len(aggregated); run.shortage_line_count = shortage_count
    run.gross_requirement_total = format_quantity(gross_total); run.net_requirement_total = format_quantity(net_total)
    run.issue_summary = "；".join(all_issues)
    for issue in all_issues:
        exceptions.append({"type": "MRP异常", "severity": "高", "message": issue})
    for item in exceptions:
        session.add(SupplyChainException(
            source_module="MRP", source_type="MRP", source_id=run.run_no, material_code="",
            project_name=common_project, exception_type=item["type"], severity=item["severity"],
            status="待处理", message=item["message"], details=json.dumps({"products": demand_descriptions}, ensure_ascii=False),
        ))
    session.commit(); session.refresh(run)
    return run


def update_mrp_item(session: Session, item_id: int, *, planned_purchase_qty: Any, adjustment_note: str = "") -> MrpRunItem:
    item = session.get(MrpRunItem, item_id)
    if not item:
        raise ValueError("MRP明细不存在")
    run = session.get(MrpRun, item.mrp_run_id)
    if not run or run.status != "待复核":
        raise ValueError("只有待复核MRP可以修改")
    planned = quantity_decimal(planned_purchase_qty)
    if planned < 0:
        raise ValueError("计划请购数量不能小于0")
    if planned != quantity_decimal(item.system_net_requirement_qty) and not clean_text(adjustment_note):
        raise ValueError("人工调整净需求时必须填写调整原因")
    item.planned_purchase_qty = format_quantity(planned)
    item.adjustment_note = clean_text(adjustment_note)
    item.updated_at = network_beijing_now()
    lines = list(session.scalars(select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id)).all())
    run.net_requirement_total = format_quantity(sum((quantity_decimal(row.planned_purchase_qty) for row in lines), Decimal("0")))
    run.shortage_line_count = sum(quantity_decimal(row.planned_purchase_qty) > 0 for row in lines)
    run.updated_at = network_beijing_now()
    session.commit()
    session.refresh(item)
    return item


def delete_mrp_run(session: Session, run_id: int) -> dict[str, Any]:
    run = session.get(MrpRun, run_id)
    if not run:
        raise ValueError("MRP运算不存在")
    if run.purchase_requisition_id or clean_text(run.status) == "已生成请购单":
        raise ValueError("该MRP已生成物料请购单，不能删除；请先处理下游请购单")
    item_count = int(session.scalar(select(func.count()).select_from(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id)) or 0)
    exception_count = int(session.scalar(select(func.count()).select_from(SupplyChainException).where(
        SupplyChainException.source_type == "MRP", SupplyChainException.source_id == run.run_no,
    )) or 0)
    session.execute(delete(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id))
    session.execute(delete(SupplyChainException).where(
        SupplyChainException.source_type == "MRP", SupplyChainException.source_id == run.run_no,
    ))
    session.delete(run)
    session.commit()
    return {"id": run_id, "run_no": run.run_no, "deleted_items": item_count, "deleted_exceptions": exception_count}


def approve_mrp_run(session: Session, run_id: int, *, operator: str) -> MrpRun:
    run = session.get(MrpRun, run_id)
    if not run:
        raise ValueError("MRP运算不存在")
    if run.status != "待复核":
        raise ValueError("只有待复核MRP可以批准")
    lines = list(session.scalars(select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id)).all())
    missing = [row.material_code for row in lines if row.master_match_status != "已匹配"]
    if missing:
        raise ValueError(f"以下末级物料缺少主数据，不能批准：{'、'.join(missing[:10])}")
    if clean_text(run.issue_summary):
        raise ValueError(f"BOM存在异常，不能批准：{run.issue_summary}")
    run.status = "已批准"
    run.approved_by = clean_text(operator) or "PMC"
    run.approved_at = network_beijing_now()
    run.updated_at = network_beijing_now()
    session.commit()
    session.refresh(run)
    return run


def create_purchase_requisition_from_mrp(session: Session, run_id: int, *, operator: str) -> PurchaseRequisition:
    run = session.get(MrpRun, run_id)
    if not run:
        raise ValueError("MRP运算不存在")
    if run.status == "已生成请购单" and run.purchase_requisition_id:
        existing = session.get(PurchaseRequisition, run.purchase_requisition_id)
        if existing:
            return existing
    if run.status != "已批准":
        raise ValueError("请先批准MRP净需求清单")
    source_lines = list(session.scalars(
        select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id).order_by(MrpRunItem.line_no)
    ).all())
    source_lines = [line for line in source_lines if quantity_decimal(line.planned_purchase_qty) > 0]
    if not source_lines:
        raise ValueError("当前MRP没有需要请购的物料")
    requisition = PurchaseRequisition(
        request_no=next_purchase_requisition_no(session), requester=run.requester, department="PMC",
        project_no=run.project_no, project_name=run.project_name, required_date=run.required_date,
        priority="普通", status="草稿", purpose=f"{run.product_name or run.product_code}生产备料",
        remark=f"来源MRP：{run.run_no}；BOM：{run.bom_code}；成品需求：{run.demand_quantity}",
        line_count=len(source_lines), shortage_line_count=len(source_lines), unmatched_line_count=0,
        risk_level="中", source_method="MRP运算", source_file=run.run_no,
    )
    session.add(requisition)
    session.flush()
    for line_no, source in enumerate(source_lines, start=1):
        master = session.scalar(select(Material).where(Material.code == source.material_code))
        if not master:
            raise ValueError(f"物料主数据已变化，无法生成请购单：{source.material_code}")
        session.add(PurchaseRequisitionItem(
            requisition_id=requisition.id, line_no=line_no, material_code=master.code,
            material_name=master.name, spec=master.spec, brand=master.brand,
            product_desc=master.product_desc, product_name=master.product_name,
            brand_en=master.brand_en, product_desc_en=master.product_desc_en,
            material_attr=master.material_attr, unit=master.unit or source.unit or "个",
            quantity=source.planned_purchase_qty, required_date=run.required_date,
            purpose=requisition.purpose, remark=f"来源MRP：{run.run_no}", material_match_status="已匹配",
            material_status=master.material_status, requested_qty=source.requested_qty,
            in_transit_qty=source.in_transit_qty, pending_inbound_qty=source.pending_inbound_qty,
            stock_qty=source.stock_qty, allocated_qty=source.allocated_qty,
            available_qty=source.available_stock_qty,
            supply_qty=format_quantity(quantity_decimal(source.available_stock_qty) + quantity_decimal(source.effective_pipeline_qty)),
            shortage_qty=source.planned_purchase_qty, moq_qty=master.moq_qty,
            safety_stock_qty=master.safety_stock_qty, risk_level="中",
            risk_message=f"MRP批准净需求，来源 {run.run_no}",
        ))
    session.add(PurchaseRequisitionChange(
        requisition_id=requisition.id, request_no=requisition.request_no,
        action_type="MRP生成", after_status="草稿", operator=clean_text(operator) or "PMC",
        note=f"由{run.run_no}批准净需求生成",
    ))
    run.status = "已生成请购单"
    run.purchase_requisition_id = requisition.id
    run.purchase_requisition_no = requisition.request_no
    run.updated_at = network_beijing_now()
    session.commit()
    session.refresh(requisition)
    return requisition


def mrp_item_to_dict(item: MrpRunItem) -> dict[str, Any]:
    data = {column.name: getattr(item, column.name) for column in MrpRunItem.__table__.columns}
    try:
        data["source_paths"] = json.loads(item.source_paths or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        data["source_paths"] = []
    for key in ("created_at", "updated_at"):
        value = data.get(key)
        data[key] = value.isoformat(timespec="seconds") if value else ""
    return data


def mrp_run_to_dict(session: Session, run: MrpRun, *, include_items: bool = True) -> dict[str, Any]:
    data = {column.name: getattr(run, column.name) for column in MrpRun.__table__.columns}
    for key in ("created_at", "updated_at", "approved_at"):
        value = data.get(key)
        data[key] = value.isoformat(timespec="seconds") if value else ""
    if include_items:
        rows = session.scalars(select(MrpRunItem).where(MrpRunItem.mrp_run_id == run.id).order_by(MrpRunItem.line_no)).all()
        data["items"] = [mrp_item_to_dict(row) for row in rows]
    return data


def list_mrp_runs_page(session: Session, *, status: str = "", query: str = "", project_name: str = "", required_date: str = "", page: int = 1, page_size: int = 50) -> dict[str, Any]:
    stmt = select(MrpRun)
    if clean_text(status):
        stmt = stmt.where(MrpRun.status == clean_text(status))
    if clean_text(query):
        pattern = f"%{clean_text(query)}%"
        stmt = stmt.where(
            (MrpRun.run_no.ilike(pattern)) | (MrpRun.bom_code.ilike(pattern)) |
            (MrpRun.product_code.ilike(pattern)) | (MrpRun.product_name.ilike(pattern)) |
            (MrpRun.project_name.ilike(pattern))
        )
    if clean_text(project_name):
        stmt = stmt.where(MrpRun.project_name.ilike(f"%{clean_text(project_name)}%"))
    if clean_text(required_date):
        stmt = stmt.where(MrpRun.required_date == clean_text(required_date))
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page = max(int(page or 1), 1)
    page_size = max(min(int(page_size or 50), 200), 1)
    rows = session.scalars(stmt.order_by(MrpRun.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"rows": [mrp_run_to_dict(session, row, include_items=False) for row in rows], "total": total, "page": page, "page_size": page_size, "pages": (total + page_size - 1) // page_size}


def list_mrp_runs(session: Session, *, status: str = "", query: str = "") -> list[dict[str, Any]]:
    return list_mrp_runs_page(session, status=status, query=query, page=1, page_size=1000)["rows"]


def mrp_summary(session: Session) -> dict[str, Any]:
    total = session.scalar(select(func.count()).select_from(MrpRun)) or 0
    counts = dict(session.execute(select(MrpRun.status, func.count()).group_by(MrpRun.status)).all())
    shortage = int(session.scalar(select(func.count()).select_from(MrpRunItem).where(MrpRunItem.shortage_qty != "0")) or 0)
    delayed = int(session.scalar(select(func.count()).select_from(MrpRunItem).where(MrpRunItem.result_status == "延期")) or 0)
    return {"total": total, "status_counts": counts, "shortage_count": shortage, "delay_count": delayed}
