from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable
from unicodedata import normalize

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.coding import clean_text, material_status_is_inactive
from app.database import DATA_DIR
from app.demand_classification import CLASSIFICATION_OPTIONS, ClassificationInput, classification_defaults
from app.demand_reconciliation import KingdeeIndex, reconcile_document_rows
from app.material_batch_checks import batch_spec_key, duplicate_spec_groups, require_new_specs_not_in_master, require_unique_new_specs
from app.material_master import load_material_master_map, normalize_material_lookup_code
from app.models import (
    ApprovalHandoff,
    DataSourceBinding,
    DemandDocumentLink,
    DemandEvent,
    DemandItem,
    DemandRequest,
    DemandSupplySnapshot,
    KingdeePurchaseExport,
    Material,
    MaterialCategory,
    NewMaterialSummary,
    Project,
    ProcurementDemandSnapshot,
    PurchaseRequisition,
    PurchaseRequisitionChange,
    PurchaseRequisitionItem,
)
from app.procurement_live_progress import REVIEW_PROGRESS_OPTIONS, procurement_review_pending
from app.time_utils import network_beijing_now


DEMAND_MAX_LINES = 200
TRACKING_SECRET_PATH = DATA_DIR / "demand_tracking_secret.key"
APPROVED_ITEM_STATUSES = {
    "库存满足",
    "在途满足",
    "待请购",
    "待建码",
    "已转请购",
    "采购中",
    "部分到货",
    "已完成",
}
LOCKED_ITEM_STATUSES = {"已转请购", "采购中", "部分到货", "已完成", "采购跟踪"}
COMMITTED_ITEM_STATUSES = APPROVED_ITEM_STATUSES - {"已完成"}
INACTIVE_NEW_MATERIAL_SOURCE_STATUSES = {"已退回", "已驳回", "已删除"}
PENDING_NEW_MATERIAL_STATUSES = {"待新增", "待审批", "已批准", "已导出"}
DIRECT_PENDING_ITEM_STATUSES = {"待提单", "待审批", "待建码", "待请购", "已批准", "部分批准", "库存满足", "在途满足"}
DIRECT_HANDOFF_ITEM_STATUSES = DIRECT_PENDING_ITEM_STATUSES | APPROVED_ITEM_STATUSES
DIRECT_WORKLIST_STATUSES = DIRECT_PENDING_ITEM_STATUSES | {"已转请购"}
GRID_INACTIVE_DEMAND = {"已删除", "已退回", "已驳回", "已取消"}
GRID_REQUEST_FIELDS = {"applicant_name": "applicant_name", "demand_remark": "remark"}
GRID_MATERIAL_LIMITS = {
    "category_prefix": 80, "material_name": 255, "spec": 500, "product_desc": 4000,
    "brand": 255, "unit": 120, "product_name": 500, "product_desc_en": 4000,
    "brand_en": 255, "material_attr": 120,
}
GRID_FIELDS = {"oa_no", "pr_no", "remark", "required_date", "requested_qty", "purpose",
               "is_proxy_purchase", "procurement_progress_override", *GRID_REQUEST_FIELDS, *GRID_MATERIAL_LIMITS,
               *CLASSIFICATION_OPTIONS}
STALE_KINGDEE_EXPORT = "需重新导出"
SOURCE_KEYS = (
    "management_stock",
    "management_allocated",
    "management_in_transit",
    "management_pending_inbound",
)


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


def yes_value(value: Any) -> bool:
    return clean_text(value).lower() in {"1", "true", "yes", "y", "是", "新增", "需要"}


def new_material_source_is_active(detail: dict[str, Any]) -> bool:
    return clean_text(detail.get("source_status")) not in INACTIVE_NEW_MATERIAL_SOURCE_STATUSES


def _json_list(value: str) -> list[Any]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def _source_ids(details: list[dict[str, Any]], *, demand_source: bool, field: str) -> list[Any]:
    values = {
        detail.get(field)
        for detail in details
        if (detail.get("source_type") == "demand") == demand_source and clean_text(detail.get(field))
    }
    return sorted(values, key=lambda value: str(value))


def refresh_new_material_summary_sources(row: NewMaterialSummary, details: list[dict[str, Any]]) -> int:
    active_details = [detail for detail in details if new_material_source_is_active(detail)]
    row.source_requisition_ids = json.dumps(
        _source_ids(active_details, demand_source=False, field="source_id"),
        ensure_ascii=False,
    )
    row.source_item_ids = json.dumps(
        _source_ids(active_details, demand_source=False, field="item_id"),
        ensure_ascii=False,
    )
    row.source_demand_ids = json.dumps(
        _source_ids(active_details, demand_source=True, field="source_id"),
        ensure_ascii=False,
    )
    row.source_demand_item_ids = json.dumps(
        _source_ids(active_details, demand_source=True, field="item_id"),
        ensure_ascii=False,
    )
    row.request_numbers = "、".join(sorted({
        clean_text(detail.get("application_no"))
        for detail in active_details
        if clean_text(detail.get("application_no"))
    }))
    row.source_material_codes = "、".join(sorted({
        clean_text(detail.get("material_code"))
        for detail in active_details
        if clean_text(detail.get("material_code"))
    }))
    row.source_count = len(active_details)
    row.source_details = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    return len(active_details)


def sync_demand_new_material_task_state(
    session: Session,
    item: DemandItem,
    demand: DemandRequest,
    *,
    action: str,
    operator: str,
    note: str,
) -> None:
    if item.is_new_material != "是":
        return
    item_id = clean_text(item.id)
    source_status = {
        "退回": "已退回",
        "驳回": "已驳回",
        "删除": "已删除",
    }.get(action, "")
    now = network_beijing_now()
    summaries = session.scalars(select(NewMaterialSummary).order_by(NewMaterialSummary.id)).all()
    for row in summaries:
        details = [detail for detail in _json_list(row.source_details) if isinstance(detail, dict)]
        matched = False
        updated_details: list[dict[str, Any]] = []
        for detail in details:
            if detail.get("source_type") != "demand" or clean_text(detail.get("item_id")) != item_id:
                updated_details.append(detail)
                continue
            matched = True
            updated = dict(detail)
            if source_status:
                updated.update({
                    "source_status": source_status,
                    "source_note": note,
                    "source_operator": operator,
                    "source_updated_at": now.isoformat(timespec="seconds"),
                })
            else:
                for key in ("source_status", "source_note", "source_operator", "source_updated_at"):
                    updated.pop(key, None)
            updated_details.append(updated)
        if not matched:
            continue

        active_count = refresh_new_material_summary_sources(row, updated_details)
        if row.approval_status == "已新增":
            continue
        if active_count == 0 and source_status:
            row.approval_status = source_status
            row.approval_note = f"需求单{source_status.removeprefix('已')}：{note}"
            row.approved_by = operator
            row.approved_at = now
        elif active_count > 0 and row.approval_status in INACTIVE_NEW_MATERIAL_SOURCE_STATUSES:
            row.approval_status = "待新增"
            row.approval_note = ""
            row.approved_by = ""
            row.approved_at = None
        row.updated_at = now


def _tracking_secret() -> bytes:
    configured = clean_text(os.getenv("MATERIAL_DEMAND_TRACKING_SECRET"))
    if configured:
        return configured.encode("utf-8")
    if TRACKING_SECRET_PATH.exists():
        return TRACKING_SECRET_PATH.read_bytes().strip()
    TRACKING_SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    secret = base64.urlsafe_b64encode(secrets.token_bytes(32))
    try:
        TRACKING_SECRET_PATH.write_bytes(secret)
    except FileExistsError:
        return TRACKING_SECRET_PATH.read_bytes().strip()
    return secret


def _query_code(idempotency_key: str, flow_no: str) -> str:
    digest = hmac.new(
        _tracking_secret(),
        f"{idempotency_key}|{flow_no}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b32encode(digest).decode("ascii").rstrip("=")[:10]


def _query_code_hash(query_code: str) -> str:
    return hashlib.sha256(clean_text(query_code).upper().encode("utf-8")).hexdigest()


def _payload_fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _next_number(session: Session, model: Any, field: Any, prefix: str, width: int = 3) -> str:
    latest = session.scalar(select(field).where(field.like(f"{prefix}%")).order_by(field.desc()).limit(1))
    try:
        serial = int(clean_text(latest).rsplit("-", 1)[-1]) + 1 if latest else 1
    except ValueError:
        serial = 1
    return f"{prefix}{serial:0{width}d}"


def next_demand_flow_no(session: Session) -> str:
    return _next_number(session, DemandRequest, DemandRequest.flow_no, f"MR-{network_beijing_now():%Y%m%d}-")


def next_purchase_requisition_no(session: Session) -> str:
    return _next_number(session, PurchaseRequisition, PurchaseRequisition.request_no, f"PR-{network_beijing_now():%Y%m%d}-")


def _project_for_payload(session: Session, payload: dict[str, Any]) -> Project:
    project_no = clean_text(payload.get("project_no"))
    project_name = clean_text(payload.get("project_name"))
    project = None
    if project_no:
        project = session.scalar(select(Project).where(Project.project_code == project_no))
    if project is None and project_name:
        project = session.scalar(select(Project).where(Project.project_name == project_name))
    if project is None:
        raise ValueError("请选择平台项目清单中的项目")
    if project.status == "已禁用":
        raise ValueError("已禁用项目不可提交物料需求")
    return project


def _source_state(session: Session) -> tuple[str, str]:
    rows = session.scalars(select(DataSourceBinding).where(DataSourceBinding.source_key.in_(SOURCE_KEYS))).all()
    state = {
        row.source_key: {
            "status": row.last_sync_status,
            "synced_at": row.last_synced_at.isoformat(timespec="seconds") if row.last_synced_at else "",
        }
        for row in rows
    }
    synced = [row.last_synced_at for row in rows if row.last_synced_at]
    oldest = min(synced).isoformat(timespec="seconds") if synced else ""
    return oldest, json.dumps(state, ensure_ascii=False)


def _platform_commitments(
    session: Session,
    material_code: str,
    *,
    exclude_item_id: int | None = None,
    refresh: bool = False,
) -> tuple[Decimal, Decimal]:
    if not material_code:
        return Decimal("0"), Decimal("0")
    statement = select(DemandItem).where(
        DemandItem.status.in_(COMMITTED_ITEM_STATUSES),
        or_(DemandItem.material_code == material_code, DemandItem.final_material_code == material_code),
    )
    if exclude_item_id:
        statement = statement.where(DemandItem.id != exclude_item_id)
    rows = session.scalars(statement.execution_options(populate_existing=refresh)).all()
    return (
        sum((quantity_decimal(row.stock_cover_qty) for row in rows), Decimal("0")),
        sum((quantity_decimal(row.inbound_cover_qty) for row in rows), Decimal("0")),
    )


def build_supply_snapshot(
    session: Session,
    item: DemandItem,
    snapshot_type: str,
    *,
    material: Material | None = None,
) -> DemandSupplySnapshot:
    code = clean_text(item.final_material_code or item.material_code)
    material = material or (session.scalar(select(Material).where(Material.code == code)) if code else None)
    stock = quantity_decimal(material.stock_qty) if material else Decimal("0")
    allocated = quantity_decimal(material.allocated_qty) if material else Decimal("0")
    safety = quantity_decimal(material.safety_stock_qty) if material else Decimal("0")
    in_transit = quantity_decimal(material.in_transit_qty) if material else Decimal("0")
    pending = quantity_decimal(material.pending_inbound_qty) if material else Decimal("0")
    stock_committed, inbound_committed = _platform_commitments(
        session, code, exclude_item_id=item.id, refresh=snapshot_type == "审批",
    )
    available_stock = max(stock - allocated - safety - stock_committed, Decimal("0"))
    # The two imported pipeline sources may represent overlapping stages. Use the
    # larger open quantity until source-line linkage can prove they are disjoint.
    pipeline = max(max(in_transit, pending) - inbound_committed, Decimal("0"))
    source_sync_at, source_state = _source_state(session)
    row = DemandSupplySnapshot(
        demand_item_id=item.id,
        snapshot_type=snapshot_type,
        stock_qty=format_quantity(stock),
        allocated_qty=format_quantity(allocated),
        safety_stock_qty=format_quantity(safety),
        in_transit_qty=format_quantity(in_transit),
        pending_inbound_qty=format_quantity(pending),
        platform_stock_committed_qty=format_quantity(stock_committed),
        platform_inbound_committed_qty=format_quantity(inbound_committed),
        available_stock_qty=format_quantity(available_stock),
        pipeline_qty=format_quantity(pipeline),
        supply_qty=format_quantity(available_stock + pipeline),
        source_sync_at=source_sync_at,
        source_state=source_state,
    )
    session.add(row)
    session.flush()
    return row


def _event(
    session: Session,
    demand: DemandRequest,
    event_type: str,
    *,
    item: DemandItem | None = None,
    before_status: str = "",
    after_status: str = "",
    operator: str = "",
    note: str = "",
    snapshot: dict[str, Any] | None = None,
) -> None:
    session.add(DemandEvent(
        demand_id=demand.id,
        demand_item_id=item.id if item else None,
        flow_no=demand.flow_no,
        event_type=event_type,
        before_status=before_status,
        after_status=after_status,
        operator=clean_text(operator),
        note=clean_text(note),
        snapshot=json.dumps(snapshot or {}, ensure_ascii=False, default=str),
    ))


def _material_values(material: Material | None, payload: dict[str, Any]) -> dict[str, str]:
    if material:
        return {
            "material_name": clean_text(material.name),
            "spec": clean_text(material.spec),
            "brand": clean_text(material.brand),
            "product_desc": clean_text(material.product_desc),
            "product_name": clean_text(material.product_name),
            "brand_en": clean_text(material.brand_en),
            "product_desc_en": clean_text(material.product_desc_en),
            "material_attr": clean_text(material.material_attr) or "外购",
            "unit": clean_text(material.unit) or "个",
            "category_prefix": clean_text(material.category_prefix),
        }
    return {
        "material_name": clean_text(payload.get("material_name")),
        "spec": clean_text(payload.get("spec")),
        "brand": clean_text(payload.get("brand")),
        "product_desc": clean_text(payload.get("product_desc")),
        "product_name": clean_text(payload.get("product_name")),
        "brand_en": clean_text(payload.get("brand_en")),
        "product_desc_en": clean_text(payload.get("product_desc_en")),
        "material_attr": clean_text(payload.get("material_attr")) or "外购",
        "unit": clean_text(payload.get("unit")) or "个",
        "category_prefix": clean_text(payload.get("category_prefix")),
    }


def create_demand_request(
    session: Session,
    payload: dict[str, Any],
    *,
    idempotency_key: str,
    commit: bool = True,
    grid: bool = False,
) -> dict[str, Any]:
    key = clean_text(idempotency_key)
    if not key or len(key) > 160:
        raise ValueError("提交识别码无效，请刷新页面后重试")
    payload = {
        key: clean_text(value) if isinstance(value, str) else value
        for key, value in payload.items()
    }
    payload["items"] = [
        {
            key: clean_text(value) if isinstance(value, str) else value
            for key, value in item.items()
        }
        for item in list(payload.get("items") or [])
    ]
    applicant = clean_text(payload.get("applicant_name"))
    if not applicant:
        raise ValueError("申请人姓名不能为空")
    items_payload = list(payload.get("items") or [])
    if not items_payload:
        raise ValueError("需求单至少需要一条物料明细")
    if len(items_payload) > DEMAND_MAX_LINES:
        raise ValueError(f"单张需求单最多允许 {DEMAND_MAX_LINES} 条明细")
    fingerprint = _payload_fingerprint(payload)
    _begin_demand_write(session)
    existing = session.scalar(select(DemandRequest).where(DemandRequest.idempotency_key == key))
    if existing:
        if existing.payload_fingerprint and existing.payload_fingerprint != fingerprint:
            raise ValueError("同一提交识别码对应的内容已发生变化，请重新提交")
        return {
            "created": False,
            "id": existing.id,
            "flow_no": existing.flow_no,
            "query_code": _query_code(key, existing.flow_no),
            "status": existing.status,
        }

    masters = {
        material.code: material
        for material in session.scalars(select(Material).where(Material.code.in_([
            clean_text(item.get("material_code")) for item in items_payload
        ])))
    }
    for line_no, item in enumerate(items_payload, 1):
        master = masters.get(clean_text(item.get("material_code")))
        if master and material_status_is_inactive(master.material_status):
            raise ValueError(f"第 {line_no} 行物料 {master.code} 状态为{master.material_status}，不可提交请购")
    new_specs = [
        (index, item.get("spec")) for index, item in enumerate(items_payload, 1)
        if yes_value(item.get("is_new_material")) or clean_text(item.get("material_code")) not in masters
    ]
    require_unique_new_specs(new_specs)
    if not grid:
        require_new_specs_not_in_master(session, new_specs)
    project = _project_for_payload(session, payload)
    flow_no = next_demand_flow_no(session)
    query_code = _query_code(key, flow_no)
    now = network_beijing_now()
    demand = DemandRequest(
        flow_no=flow_no,
        idempotency_key=key,
        payload_fingerprint=fingerprint,
        query_code_hash=_query_code_hash(query_code),
        applicant_name=applicant,
        department=clean_text(payload.get("department")),
        contact=clean_text(payload.get("contact")),
        project_no=project.project_code,
        project_name=project.project_name,
        required_date=clean_text(payload.get("required_date")),
        oa_no=clean_text(payload.get("oa_no")),
        demand_type=clean_text(payload.get("demand_type")) or "002研发",
        purpose=clean_text(payload.get("purpose")),
        remark=clean_text(payload.get("remark")) or "无",
        status="待提单",
        line_count=len(items_payload),
        submitted_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(demand)
    session.flush()

    risk_levels: list[str] = []
    for line_no, item_payload in enumerate(items_payload, start=1):
        requested = quantity_decimal(item_payload.get("quantity"))
        if requested <= 0:
            raise ValueError(f"第 {line_no} 行申请数量必须大于 0")
        original_code = clean_text(item_payload.get("material_code"))
        master = masters.get(original_code)
        is_new = yes_value(item_payload.get("is_new_material")) or master is None
        values = _material_values(master, item_payload)
        risk = "高" if is_new else "低"
        risk_message = "新增物料需完成查重、分类和编码确认" if is_new else "待提单"
        item = DemandItem(
            demand_id=demand.id,
            line_no=line_no,
            trace_no=f"{flow_no}-L{line_no:03d}",
            original_material_code=original_code,
            suggested_code=clean_text(item_payload.get("suggested_code")),
            material_code=original_code if master else "",
            final_material_code="",
            oa_no_override=item_payload.get("oa_no") if grid else None,
            pr_no=item_payload.get("pr_no", "") if grid else "",
            is_custom_override=(item_payload.get("is_custom") or None) if grid else None,
            demand_kind_override=(item_payload.get("demand_kind") or None) if grid else None,
            is_new_material="是" if is_new else "否",
            is_proxy_purchase="是" if yes_value(item_payload.get("is_proxy_purchase")) else "否",
            requested_qty=format_quantity(requested),
            required_date=clean_text(item_payload.get("required_date")) or demand.required_date,
            purpose=clean_text(item_payload.get("purpose")) or demand.purpose,
            remark=clean_text(item_payload.get("remark")) or ("" if grid else demand.remark),
            status="待提单",
            risk_level=risk,
            risk_message=risk_message,
            **values,
        )
        session.add(item)
        session.flush()
        snapshot = build_supply_snapshot(session, item, "提交", material=master)
        _event(
            session,
            demand,
            "提交明细",
            item=item,
            after_status="待提单",
            operator=applicant,
            note=risk_message,
            snapshot={"requested_qty": item.requested_qty, "supply_qty": snapshot.supply_qty},
        )
        risk_levels.append(risk)
    demand.risk_level = "高" if "高" in risk_levels else "中" if "中" in risk_levels else "低"
    _event(session, demand, "提交需求", after_status="待提单", operator=applicant, note=f"共{demand.line_count}条明细")
    if commit:
        session.commit()
    return {
        "created": True,
        "id": demand.id,
        "flow_no": demand.flow_no,
        "query_code": query_code,
        "status": demand.status,
    }


def _snapshot_to_dict(row: DemandSupplySnapshot) -> dict[str, Any]:
    data = {column.name: getattr(row, column.name) for column in DemandSupplySnapshot.__table__.columns}
    if isinstance(data.get("created_at"), datetime):
        data["created_at"] = data["created_at"].isoformat(timespec="seconds")
    try:
        data["source_state"] = json.loads(data.get("source_state") or "{}")
    except json.JSONDecodeError:
        pass
    return data


def _item_to_dict(session: Session, item: DemandItem) -> dict[str, Any]:
    data = {column.name: getattr(item, column.name) for column in DemandItem.__table__.columns}
    for key in ("decided_at", "created_at", "updated_at"):
        if isinstance(data.get(key), datetime):
            data[key] = data[key].isoformat(timespec="seconds")
    snapshots = session.scalars(
        select(DemandSupplySnapshot)
        .where(DemandSupplySnapshot.demand_item_id == item.id)
        .order_by(DemandSupplySnapshot.id)
    ).all()
    data["snapshots"] = [_snapshot_to_dict(row) for row in snapshots]
    return data


def _demand_entry_source(demand: DemandRequest) -> str:
    return "manual" if demand.idempotency_key.startswith("grid:") or demand.flow_no.startswith("LEG-") else "share"


def _confirmed_demand_code(item: DemandItem) -> str:
    return clean_text(item.final_material_code) or clean_text(item.material_code)


def _current_demand_material_values(item: DemandItem, masters: dict[str, Material]) -> dict[str, str]:
    master = masters.get(normalize_material_lookup_code(_confirmed_demand_code(item)))
    if master is None:
        return {}
    # Render the current master without modifying the submitted line or its audit history.
    return {
        **_material_values(master, {}),
        "material_code": master.code,
        "unit": clean_text(master.unit),
        "material_attr": clean_text(master.material_attr),
        "drawing_no": clean_text(master.drawing_no),
    }


def _classification_inputs(
    pairs: Iterable[tuple[DemandItem, DemandRequest]], masters: dict[str, Material],
) -> list[ClassificationInput]:
    rows = []
    for item, demand in pairs:
        code = _confirmed_demand_code(item)
        master = masters.get(normalize_material_lookup_code(code))
        rows.append(ClassificationInput(code or item.original_material_code, master.spec if master else item.spec,
                                        (item.purpose, demand.project_no, demand.project_name)))
    return rows


def _classification_values(item: DemandItem, defaults: dict[str, str]) -> dict[str, str | None]:
    return {
        key: value for field, default in defaults.items()
        for key, value in ((field, getattr(item, field + "_override") or default),
                           (field + "_override", getattr(item, field + "_override")),
                           (field + "_default", default))
    }


def demand_waiting_procurement() -> ColumnElement[bool]:
    """An open local line with no procurement receipt or matched remote record."""
    return and_(
        DemandRequest.status.notin_(GRID_INACTIVE_DEMAND),
        DemandItem.status.in_(DIRECT_WORKLIST_STATUSES),
        func.coalesce(DemandItem.po_no, "") == "",
        func.coalesce(DemandItem.procurement_progress, "").in_(("", "待提单", "待新增物料编码", "待核对")),
        ~func.coalesce(DemandItem.source_ref, "").startswith("物料请购记录!"),
        ~select(ApprovalHandoff.item_id).where(
            ApprovalHandoff.item_id == DemandItem.id, ApprovalHandoff.state == "sent",
        ).exists(),
        ~select(ProcurementDemandSnapshot.item_id).where(ProcurementDemandSnapshot.item_id == DemandItem.id).exists(),
    )


def list_pending_demand_items(
    session: Session,
    *,
    query: str = "",
    limit: int = 5000,
    all_items: bool = False,
) -> list[dict[str, Any]]:
    query_text = clean_text(query)
    pending_condition = demand_waiting_procurement()
    statement = (
        select(DemandItem, DemandRequest, pending_condition.label("grid_pending"))
        .join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
        .where(
            DemandRequest.status.notin_(["已删除", "已退回", "已驳回", "已取消"]),
        )
    )
    if all_items:
        statement = statement.where(DemandItem.status != "已删除")
    else:
        statement = statement.where(pending_condition)
    if query_text:
        pattern = f"%{query_text}%"
        confirmed_code = func.coalesce(func.nullif(func.trim(DemandItem.final_material_code), ""),
                                       func.trim(DemandItem.material_code))
        matching_masters = select(Material.code).where(or_(
            Material.name.like(pattern), Material.spec.like(pattern), Material.product_desc.like(pattern),
            Material.product_name.like(pattern), Material.brand.like(pattern), Material.brand_en.like(pattern),
            Material.product_desc_en.like(pattern), Material.unit.like(pattern),
        ))
        statement = statement.where(or_(
            func.upper(confirmed_code).in_(matching_masters),
            DemandItem.final_material_code.like(pattern),
            DemandRequest.flow_no.like(pattern),
            DemandRequest.applicant_name.like(pattern),
            DemandRequest.project_name.like(pattern),
            DemandRequest.purpose.like(pattern),
            DemandItem.material_code.like(pattern),
            DemandItem.original_material_code.like(pattern),
            DemandItem.suggested_code.like(pattern),
            DemandItem.category_prefix.like(pattern),
            DemandItem.material_name.like(pattern),
            DemandItem.spec.like(pattern),
            DemandItem.product_desc.like(pattern),
            DemandItem.product_name.like(pattern),
            DemandItem.brand.like(pattern),
            DemandItem.brand_en.like(pattern),
            DemandItem.product_desc_en.like(pattern),
            DemandItem.unit.like(pattern),
            DemandItem.requested_qty.like(pattern),
            DemandItem.required_date.like(pattern),
            DemandItem.purpose.like(pattern),
            DemandItem.remark.like(pattern),
            DemandItem.status.like(pattern),
            DemandRequest.oa_no.like(pattern),
            DemandItem.oa_no_override.like(pattern),
            DemandItem.required_date_override.like(pattern),
            DemandItem.pr_no.like(pattern),
            DemandItem.po_no.like(pattern),
            DemandItem.procurement_progress.like(pattern),
        ))
    records = session.execute(
        statement
        .order_by(DemandRequest.id.desc(), DemandItem.line_no, DemandItem.id)
        .limit(max(1, min(limit, 10000)))
    ).all()
    if not records:
        return []
    pairs = [(item, demand) for item, demand, _ in records]

    item_ids = [item.id for item, _demand in pairs]
    handoffs = {row.item_id: row.state for row in session.scalars(select(ApprovalHandoff).where(ApprovalHandoff.item_id.in_(item_ids)))}
    project_rows = list(session.scalars(select(Project)))
    projects = {key: row.project_name for row in project_rows for key in (clean_text(row.project_code), clean_text(row.project_name)) if key}
    masters = load_material_master_map(session, (_confirmed_demand_code(item) for item, _ in pairs))
    defaults = classification_defaults(session, _classification_inputs(pairs, masters), projects=project_rows)
    snapshots = [] if all_items else session.scalars(
        select(DemandSupplySnapshot)
        .where(DemandSupplySnapshot.demand_item_id.in_(item_ids))
        .order_by(DemandSupplySnapshot.demand_item_id, DemandSupplySnapshot.id)
    ).all()
    snapshots_by_item: dict[int, list[DemandSupplySnapshot]] = defaultdict(list)
    for snapshot in snapshots:
        snapshots_by_item[snapshot.demand_item_id].append(snapshot)

    omitted = {"decided_at", "created_at", "updated_at", "risk_level", "risk_message", "decision_action",
               "decision_note", "decided_by", "approved_qty", "stock_cover_qty", "inbound_cover_qty",
               "purchase_qty", "converted_qty", "ordered_qty"
               } if all_items else set()
    rows: list[dict[str, Any]] = []
    for (item, demand, pending), classification in zip(records, defaults, strict=True):
        data = {column.name: getattr(item, column.name) for column in DemandItem.__table__.columns if column.name not in omitted}
        for key in ("decided_at", "created_at", "updated_at"):
            if isinstance(data.get(key), datetime):
                data[key] = data[key].isoformat(timespec="seconds")
        if not all_items:
            data["snapshots"] = [_snapshot_to_dict(row) for row in snapshots_by_item.get(item.id, [])]
        data.update({
            "demand_id": demand.id,
            "flow_no": demand.flow_no,
            "entry_source": _demand_entry_source(demand),
            "applicant_name": demand.applicant_name,
            "project_no": demand.project_no,
            "project_name": demand.project_name,
            "demand_status": demand.status,
            "demand_submitted_date": demand_submitted_date(demand),
            "demand_remark": demand.remark,
            "demand_required_date": demand.required_date,
            "grid_pending": pending,
            "grid_editable": demand_grid_editable(item, demand, item.id in handoffs),
            "grid_material_editable": demand_grid_editable(item, demand, item.id in handoffs) and demand_grid_material_editable(item),
            **demand_grid_values(item, demand),
            **_classification_values(item, classification),
            "demand_type": demand.demand_type,
            "pr_no": item.pr_no,
            "procurement_project": projects.get(clean_text(item.purpose), demand.project_name),
            "handoff_state": handoffs.get(item.id, ""),
            "direct_pending": pending,
            **_current_demand_material_values(item, masters),
        })
        rows.append(data)
    return rows


def effective_demand_oa(item: DemandItem, demand: DemandRequest) -> str:
    return item.oa_no_override if item.oa_no_override is not None else (demand.oa_no or "")


def effective_demand_date(item: DemandItem, demand: DemandRequest) -> str:
    return item.required_date_override if item.required_date_override is not None else (item.required_date or demand.required_date or "")


def demand_submitted_date(demand: DemandRequest) -> str:
    timestamp = demand.submitted_at or demand.created_at
    return timestamp.date().isoformat() if timestamp else ""


def demand_grid_values(item: DemandItem, demand: DemandRequest) -> dict[str, str]:
    return dict(oa_no=effective_demand_oa(item, demand), required_date=effective_demand_date(item, demand),
                pr_no=item.pr_no or "", remark=item.remark or "", requested_qty=item.requested_qty or "")


def demand_grid_editable(item: DemandItem, demand: DemandRequest, frozen: bool) -> bool:
    return (not frozen and item.status in DIRECT_HANDOFF_ITEM_STATUSES
            and demand.status not in GRID_INACTIVE_DEMAND and not item.po_no
            and item.procurement_progress in (None, "", "待提单", "待新增物料编码", "待核对")
            and not (item.source_ref or "").startswith("物料请购记录!"))

def demand_grid_material_editable(item: DemandItem) -> bool:
    return item.is_new_material == "是" and not _confirmed_demand_code(item)


def grid_project_key(value: str) -> str:
    return " ".join(normalize("NFKC", clean_text(value)).split()).casefold()


def match_grid_project(projects: list[Project], value: str) -> Project:
    key = grid_project_key(value)
    if not key:
        raise ValueError("请填写项目名称或代码")
    exact = [p for p in projects if grid_project_key(p.project_code) == key]
    matches = exact or [p for p in projects if key in (
        grid_project_key(p.source_code), grid_project_key(p.project_name), grid_project_key(p.full_name)
    )]
    if not matches:
        raise ValueError(f"项目「{clean_text(value)}」未匹配，请核对名称或代码")
    if len(matches) != 1:
        raise ValueError(f"项目「{clean_text(value)}」有多个匹配，请输入准确项目代码")
    if matches[0].status == "已禁用":
        raise ValueError(f"项目「{clean_text(value)}」已禁用")
    return matches[0]


def grid_edit_value(item: DemandItem, demand: DemandRequest, field: str) -> str:
    if field in GRID_REQUEST_FIELDS:
        return getattr(demand, GRID_REQUEST_FIELDS[field]) or ""
    if field in GRID_MATERIAL_LIMITS or field in {"purpose", "is_proxy_purchase", "procurement_progress_override"}:
        return getattr(item, field) or ""
    if field in CLASSIFICATION_OPTIONS:
        return getattr(item, field + "_override") or ""
    return demand_grid_values(item, demand)[field]


def normalize_grid_value(field: str, source: str) -> str:
    if len(source) > 4000:
        raise ValueError("单元格内容过长")
    value = clean_text(source)
    if field in GRID_MATERIAL_LIMITS and len(value) > GRID_MATERIAL_LIMITS[field]:
        raise ValueError("物料字段内容过长")
    if field in {"material_name", "unit", "applicant_name"} and not value:
        raise ValueError("物料名称、单位和需求人不能留空")
    if field == "applicant_name" and len(value) > 120:
        raise ValueError("需求人最多 120 个字符")
    if field == "is_proxy_purchase":
        if value not in {"", "是", "否"}:
            raise ValueError("代购字段请选择是或否")
        return value or "否"
    if field in CLASSIFICATION_OPTIONS and value and value not in CLASSIFICATION_OPTIONS[field]:
        raise ValueError("请选择" + "、".join(CLASSIFICATION_OPTIONS[field]) + "，或恢复自动判断")
    if field == "procurement_progress_override":
        value = {"待核对": "", "待下单": "未下单"}.get(value, value)
        if value and value not in REVIEW_PROGRESS_OPTIONS:
            raise ValueError("请选择有效的采购进展，或恢复自动")
    if field == "requested_qty":
        try:
            number = quantity_decimal(value)
            if not number.is_finite() or not 0 < number < 10**12 or number != number.quantize(Decimal("0.000001")):
                raise ValueError
            return format_quantity(number)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("数量必须大于 0，最多保留六位小数") from exc
    if field == "required_date" and value:
        try:
            text = normalize("NFKC", value).translate(str.maketrans("。—–−", ".---"))
            if re.fullmatch(r"[0-9]{5}(?:\.[0-9]+)?", text):
                serial = Decimal(text)
                if not 20000 <= serial <= 80000:
                    raise ValueError
                return (date(1899, 12, 30) + timedelta(days=int(serial))).isoformat()
            text = re.sub(r"(?:\s+|T)(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]+)?)?$", "", text)
            full = re.fullmatch(r"([0-9]{4}|[0-9]{2})\s*[-/.年]\s*([0-9]{1,2})\s*[-/.月]\s*([0-9]{1,2})\s*日?", text)
            full = full or re.fullmatch(r"([0-9]{4})([0-9]{2})([0-9]{2})", text)
            short = re.fullmatch(r"([0-9]{1,2})\s*[-/.月]\s*([0-9]{1,2})\s*日?", text)
            if full:
                raw_year, month, day = full.groups()
                year = int(raw_year) + (2000 if len(raw_year) == 2 else 0)
            elif short:
                month, day = short.groups()
                year = network_beijing_now().year
            else:
                raise ValueError
            if year < 1900:
                raise ValueError
            return date(year, int(month), int(day)).isoformat()
        except ValueError as exc:
            raise ValueError("期望交期不是有效日期，请核对月份和日期") from exc
    if field in {"oa_no", "pr_no"} and (len(value) > 160 or "\n" in value or "\t" in value):
        raise ValueError("单号须为一行且不超过 160 个字符")
    return value


def create_demand_grid_requests(
    session: Session, rows: list[dict[str, str]], *, batch_key: str,
) -> tuple[list[int], int]:
    _begin_demand_write(session)
    entered = [(i, {field: clean_text(value) for field, value in row.items()})
               for i, row in enumerate(rows, 1) if any(clean_text(value) for value in row.values())]
    if not entered or len(rows) > DEMAND_MAX_LINES:
        raise ValueError(f"请填写 1 至 {DEMAND_MAX_LINES} 行需求")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", batch_key):
        raise ValueError("批次编号无效")
    fingerprint = _payload_fingerprint(dict(rows=rows))
    prefix = f"grid:{batch_key}:"
    existing = session.scalars(select(DemandRequest).where(DemandRequest.idempotency_key.startswith(prefix))
                               .order_by(DemandRequest.id)).all()
    if existing:
        if any(not row.idempotency_key.startswith(prefix + fingerprint + ":") for row in existing):
            raise ValueError("这批需求已保存，请刷新核对")
        return [row.id for row in existing], sum(row.line_count for row in existing)

    masters = load_material_master_map(session, (row.get("material_code", "") for _, row in entered))
    requested_categories = {row["category_prefix"] for _, row in entered if row.get("category_prefix")}
    valid_categories = set(session.scalars(select(MaterialCategory.prefix).where(
        MaterialCategory.prefix.in_(requested_categories)
    ))) if requested_categories else set()
    projects = session.scalars(select(Project)).all()
    new_specs = []
    groups = defaultdict(list)
    active_specs = None
    for i, row in entered:
        try:
            project = match_grid_project(projects, row.pop("project", ""))
            applicant = row.pop("applicant_name", "")
            if not applicant:
                raise ValueError("请填写需求人")
            code = normalize_material_lookup_code(row.get("material_code"))
            category = row.get("category_prefix", "")
            if code and category:
                raise ValueError("物料编码和新物料分类不能同时填写")
            if category and category not in valid_categories:
                raise ValueError(f"分类 {category} 不存在，请重新选择")
            master = masters.get(code)
            if master is not None and material_status_is_inactive(master.material_status):
                raise ValueError(f"物料 {master.code} 已停用或未使用")
            if master is None:
                if not row.get("material_name") or code and not batch_spec_key(row.get("spec")):
                    raise ValueError("物料代码未匹配；新物料需填写名称，有代码时还需填写规格")
                row["unit"] = row.get("unit") or "个"
                spec = row.get("spec", "")
                spec_key = batch_spec_key(spec)
                if spec_key:
                    if active_specs is None:
                        active_specs = {batch_spec_key(model): material_code for model, material_code, status in
                                        session.execute(select(Material.spec, Material.code, Material.material_status))
                                        if not material_status_is_inactive(status)}
                    if spec_key in active_specs:
                        raise ValueError(f"规格已存在，请核对后填写已有编码 {active_specs[spec_key]}")
                new_specs.append((i, spec))
            for field in ("oa_no", "pr_no", "required_date", "remark", "is_proxy_purchase", *CLASSIFICATION_OPTIONS):
                row[field] = normalize_grid_value(field, row.get(field, ""))
            row.update(material_code=master.code if master else code, is_new_material=master is None,
                       quantity=normalize_grid_value("requested_qty", row.get("quantity", "")), purpose=project.project_name)
            groups[project.project_code, applicant, row.pop("demand_remark", "")].append(row)
        except ValueError as exc:
            raise ValueError(f"第 {i} 行：{exc}") from exc
    require_unique_new_specs(new_specs)
    ids = []
    for i, ((project_code, applicant, remark), items) in enumerate(groups.items()):
        result = create_demand_request(
            session, dict(project_no=project_code, applicant_name=applicant, remark=remark, items=items),
            idempotency_key=f"{prefix}{fingerprint}:{i}", commit=False, grid=True,
        )
        ids.append(result["id"])
    return ids, len(entered)


def update_demand_grid(session: Session, edits: list[dict[str, Any]]) -> dict[str, Any]:
    _begin_demand_write(session)
    ids = {edit["item_id"] for edit in edits}
    records = {item.id: (item, demand) for item, demand in session.execute(
        select(DemandItem, DemandRequest).join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
        .where(DemandItem.id.in_(ids)))}
    frozen = set(session.scalars(select(ApprovalHandoff.trace_no).where(
        ApprovalHandoff.trace_no.in_([item.trace_no for item, _ in records.values()]))))
    review_ids = {edit["item_id"] for edit in edits if edit["field"] == "procurement_progress_override"}
    if review_ids:
        matched_ids = set(session.scalars(select(ProcurementDemandSnapshot.item_id).where(
            ProcurementDemandSnapshot.item_id.in_(review_ids))))
        sent_ids = set(session.scalars(select(ApprovalHandoff.item_id).where(
            ApprovalHandoff.item_id.in_(review_ids), ApprovalHandoff.state == "sent")))
    request_ids = {records[e["item_id"]][1].id for e in edits
                   if e["field"] in GRID_REQUEST_FIELDS and e["item_id"] in records}
    siblings = list(session.scalars(select(DemandItem).where(DemandItem.demand_id.in_(request_ids)))) if request_ids else []
    sibling_frozen = set(session.scalars(select(ApprovalHandoff.trace_no).where(
        ApprovalHandoff.demand_id.in_(request_ids)))) if request_ids else set()
    demands = {demand.id: demand for _, demand in records.values()}
    locked_requests = {item.demand_id for item in siblings if item.status != "已删除"
                       and not demand_grid_editable(item, demands[item.demand_id], item.trace_no in sibling_frozen)}
    projects = list(session.scalars(select(Project))) if any(e["field"] == "purpose" for e in edits) else []
    request_edits: dict[tuple[int, str], str] = {}
    changes: dict[int, dict[str, str]] = defaultdict(dict)
    seen = set()
    for edit in edits:
        item_id, field = edit["item_id"], edit["field"]
        if field not in GRID_FIELDS or (item_id, field) in seen:
            raise ValueError("同一单元格不能重复修改")
        seen.add((item_id, field))
        if item_id not in records:
            raise RuntimeError("需求明细已不存在，请刷新")
        item, demand = records[item_id]
        if field == "procurement_progress_override":
            if item_id in matched_ids or not procurement_review_pending(
                item.status, demand.status, item.procurement_progress, item.pr_no, "sent" if item_id in sent_ids else "",
            ):
                raise RuntimeError(f"{item.trace_no} 不再待核对或已由采购系统同步，请刷新")
        elif not demand_grid_editable(item, demand, item.trace_no in frozen):
            raise RuntimeError(f"{item.trace_no} 已锁定，不能批量修改")
        if field in GRID_MATERIAL_LIMITS and not demand_grid_material_editable(item):
            raise RuntimeError(f"{item.trace_no} 已有物料编码，物料主数据不可修改")
        if field in GRID_REQUEST_FIELDS and demand.id in locked_requests:
            raise RuntimeError(f"{item.trace_no} 同单存在已交接或锁定的明细，不能修改整单信息")
        current = grid_edit_value(item, demand, field)
        if current != edit["previous"]:
            raise RuntimeError(f"{item.trace_no} 内容已变化，请刷新后重试")
        try:
            value = "" if field == "requested_qty" and not clean_text(edit["value"]) else normalize_grid_value(field, edit["value"])
            if field == "purpose":
                project = match_grid_project(projects, value)
                unique_name = sum(grid_project_key(p.project_name) == grid_project_key(project.project_name) for p in projects) == 1
                value = project.project_name if project.project_name and unique_name else project.project_code
            if field == "category_prefix" and value and not session.scalar(
                select(MaterialCategory.id).where(MaterialCategory.prefix == value)
            ):
                raise ValueError("分类不存在，请核对分类前缀")
            if field == "spec" and value and batch_spec_key(value) != batch_spec_key(current):
                require_new_specs_not_in_master(session, [(item.line_no, value)])
        except ValueError as exc:
            raise ValueError(f"{item.trace_no}：{exc}") from exc
        if current != value:
            if field in GRID_REQUEST_FIELDS:
                key = (demand.id, field)
                if key in request_edits and request_edits[key] != value:
                    raise ValueError("同一需求单不能同时填写不同的需求人或申请说明")
                request_edits[key] = value
            changes[item_id][field] = value

    spec_ids = {item_id for item_id, values in changes.items()
                if "spec" in values and batch_spec_key(values["spec"]) != batch_spec_key(records[item_id][0].spec)}
    if spec_ids:
        spec_demands = {records[item_id][1].id for item_id in spec_ids}
        specs_by_demand: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for line in session.scalars(select(DemandItem).where(DemandItem.demand_id.in_(spec_demands),
                                                             DemandItem.status != "已删除")):
            if demand_grid_material_editable(line):
                specs_by_demand[line.demand_id].append((line.id, changes.get(line.id, {}).get("spec", line.spec)))
        for group in specs_by_demand.values():
            for duplicate in duplicate_spec_groups(group):
                if spec_ids.intersection(duplicate["rows"]):
                    raise ValueError(f"同一需求单存在重复的新物料规格型号：{duplicate['spec']}")

    stale_ids = set()
    before_by_item = {item_id: {field: grid_edit_value(*records[item_id], field) for field in values}
                      for item_id, values in changes.items()}
    for item_id, values in changes.items():
        item, demand = records[item_id]
        before = before_by_item[item_id]
        for field, value in values.items():
            if field in CLASSIFICATION_OPTIONS:
                setattr(item, field + "_override", value or None)
            elif field in GRID_REQUEST_FIELDS:
                setattr(demand, GRID_REQUEST_FIELDS[field], value)
            else:
                setattr(item, {"oa_no": "oa_no_override", "required_date": "required_date_override"}.get(field, field), value)
        if values.keys() & {"oa_no", "pr_no", "requested_qty"}:
            item.pr_check = ""
        if values.keys() & {"oa_no", "requested_qty"}:
            item.po_check = ""
        if values.keys() & {"oa_no", "pr_no", "requested_qty", "required_date", "purpose"}:
            stale_ids.add(item_id)
        if values.keys() & GRID_REQUEST_FIELDS.keys():
            stale_ids.update(row.id for row in siblings if row.demand_id == demand.id)
        review_value = values.get("procurement_progress_override")
        note = f"手动核对采购进展：{review_value or '恢复自动'}" if review_value is not None else "修改需求明细"
        _event(session, demand, "表格修改", item=item, operator="PMC", note=note,
               snapshot={"before": {field: before[field] for field in values}, "after": values})
    invalidate_demand_exports(session, stale_ids)
    masters = load_material_master_map(session, (_confirmed_demand_code(item) for item, _ in records.values()))
    defaults = classification_defaults(session, _classification_inputs(records.values(), masters))
    project_names = {key: p.project_name for p in projects for key in (p.project_code, p.project_name)}
    return {"changed": sum(len(row) for row in changes.values()),
            "changed_material_fields": {item_id: values.keys() & GRID_MATERIAL_LIMITS.keys()
                                        for item_id, values in changes.items() if values.keys() & GRID_MATERIAL_LIMITS.keys()},
            "rows": [{"id": item.id, **demand_grid_values(item, demand), **_classification_values(item, classification),
                      **{field: grid_edit_value(item, demand, field) for field in
                         (*GRID_REQUEST_FIELDS, *GRID_MATERIAL_LIMITS, "purpose", "is_proxy_purchase",
                          "procurement_progress_override")},
                      **_current_demand_material_values(item, masters),
                      "final_material_code": item.final_material_code,
                      "grid_material_editable": demand_grid_material_editable(item),
                      **({"procurement_project": project_names.get(item.purpose, item.purpose or demand.project_name)}
                         if "purpose" in changes.get(item.id, {}) else {}),
                      "pr_check": item.pr_check, "po_check": item.po_check}
                     for (item, demand), classification in zip(records.values(), defaults, strict=True)]}


def invalidate_demand_exports(session: Session, item_ids: set[int]) -> None:
    if not item_ids:
        return
    exports = session.scalars(select(KingdeePurchaseExport).where(
        KingdeePurchaseExport.status.in_(("已导出", "引入中", "待核对引入结果")),
    ))
    for export in exports:
        if any(str(value).isdigit() and int(value) in item_ids for value in _json_list(export.item_ids)):
            export.status = STALE_KINGDEE_EXPORT


def delete_demand_grid_items(session: Session, item_ids: list[int]) -> int:
    _begin_demand_write(session)
    ids = set(item_ids)
    records = session.execute(select(DemandItem, DemandRequest)
                              .join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
                              .where(DemandItem.id.in_(ids)).order_by(DemandItem.id)).all()
    if len(records) != len(ids):
        raise RuntimeError("部分需求明细已不存在，请刷新")
    frozen = set(session.scalars(select(ApprovalHandoff.trace_no).where(
        ApprovalHandoff.trace_no.in_([item.trace_no for item, _ in records]))))
    for item, demand in records:
        if not demand_grid_editable(item, demand, item.trace_no in frozen) or item.status in LOCKED_ITEM_STATUSES:
            raise RuntimeError(f"{item.trace_no} 已锁定，未删除任何行")
    for item, _ in records:
        decide_demand_item(session, item.id, action="删除", operator="PMC", note="表格批量删除", commit=False)
    invalidate_demand_exports(session, ids)
    return len(ids)


def update_demand_item_remark(session: Session, demand_id: int, item_id: int, remark: str, previous: str) -> str:
    _begin_demand_write(session)
    item = session.get(DemandItem, item_id)
    demand = session.get(DemandRequest, demand_id)
    if not item or not demand or item.demand_id != demand_id or item.status == "已删除" or demand.status == "已删除":
        raise LookupError("需求明细不存在或已删除")
    before = item.remark or ""
    if before != previous:
        raise ValueError("备注已被其他操作修改，请刷新后重试")
    item.remark = remark.strip()
    if item.remark != before:
        _event(session, demand, "修改备注", item=item, operator="PMC", note="修改需求明细备注",
               snapshot={"before": before, "after": item.remark})
    session.commit()
    return item.remark


def update_demand_item_overdue(
    session: Session, demand_id: int, item_id: int, marked: bool | None = None, *,
    dismissed: bool | None = None, reason: str | None = None, previous: str | None = None,
) -> dict[str, bool | str]:
    _begin_demand_write(session)
    item = session.get(DemandItem, item_id, populate_existing=True)
    demand = session.get(DemandRequest, demand_id, populate_existing=True)
    if not item or not demand or item.demand_id != demand_id or item.status in GRID_INACTIVE_DEMAND or demand.status in GRID_INACTIVE_DEMAND:
        raise LookupError("需求明细不存在或已关闭")
    def state() -> dict[str, bool | str]:
        return {"overdue_manual": item.overdue_manual, "overdue_dismissed": item.overdue_dismissed,
                "overdue_reason": item.overdue_reason}

    before = state()
    event_type = "逾期标记"
    if reason is not None:
        if item.overdue_reason != previous:
            raise ValueError("逾期原因已被其他操作修改，请刷新后重试")
        item.overdue_reason = reason.strip()
        event_type, note = "逾期原因", "修改逾期原因" if item.overdue_reason else "清空手填逾期原因"
    elif dismissed is not None:
        item.overdue_dismissed = dismissed
        if dismissed:
            item.overdue_manual = False
        note = "取消逾期标记" if dismissed else "恢复自动判定"
    else:
        assert marked is not None
        item.overdue_manual = marked
        if marked:
            item.overdue_dismissed = False
        note = "手动标记逾期" if marked else "取消手动逾期标记"
    after = state()
    if before != after:
        _event(session, demand, event_type, item=item, operator="PMC", note=note,
               snapshot={"before": before, "after": after})
    session.commit()
    return after


def demand_to_dict(session: Session, demand: DemandRequest, *, include_detail: bool = True) -> dict[str, Any]:
    data = {column.name: getattr(demand, column.name) for column in DemandRequest.__table__.columns}
    data.pop("query_code_hash", None)
    data.pop("idempotency_key", None)
    data.pop("payload_fingerprint", None)
    for key in ("submitted_at", "created_at", "updated_at"):
        if isinstance(data.get(key), datetime):
            data[key] = data[key].isoformat(timespec="seconds")
    if include_detail:
        items = session.scalars(select(DemandItem).where(DemandItem.demand_id == demand.id).order_by(DemandItem.line_no)).all()
        pending_ids = set(session.scalars(select(DemandItem.id).join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
                                          .where(DemandItem.demand_id == demand.id, demand_waiting_procurement())))
        events = session.scalars(select(DemandEvent).where(DemandEvent.demand_id == demand.id).order_by(DemandEvent.id)).all()
        links = session.scalars(select(DemandDocumentLink).where(DemandDocumentLink.source_demand_id == demand.id).order_by(DemandDocumentLink.id)).all()
        data["items"] = [_item_to_dict(session, row) for row in items]
        handoffs = {row.item_id: row.state for row in session.scalars(select(ApprovalHandoff).where(ApprovalHandoff.demand_id == demand.id))}
        projects = {key: row.project_name for row in session.scalars(select(Project)) for key in (clean_text(row.project_code), clean_text(row.project_name)) if key}
        masters = load_material_master_map(session, (_confirmed_demand_code(item) for item in items))
        defaults = classification_defaults(session, _classification_inputs(((item, demand) for item in items), masters))
        for item, row, classification in zip(items, data["items"], defaults, strict=True):
            row.update(_classification_values(item, classification))
            row.update(_current_demand_material_values(item, masters))
            editable = demand_grid_editable(item, demand, item.id in handoffs)
            row.update(grid_pending=item.id in pending_ids, grid_editable=editable,
                       grid_material_editable=editable and demand_grid_material_editable(item),
                       demand_remark=demand.remark, applicant_name=demand.applicant_name)
            row["oa_no"] = row["oa_no_override"] if row["oa_no_override"] is not None else demand.oa_no
            row["required_date"] = row["required_date_override"] if row["required_date_override"] is not None else (row["required_date"] or demand.required_date)
            row.update(applicant_name=demand.applicant_name, flow_no=demand.flow_no,
                       project_name=demand.project_name, demand_status=demand.status,
                       demand_submitted_date=demand_submitted_date(demand),
                       demand_required_date=demand.required_date, demand_remark=demand.remark,
                       procurement_project=projects.get(clean_text(row.get("purpose")), demand.project_name),
                       handoff_state=handoffs.get(row["id"], ""))
        data["events"] = [
            {
                **{column.name: getattr(row, column.name) for column in DemandEvent.__table__.columns if column.name != "snapshot"},
                "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
            }
            for row in events
        ]
        data["links"] = [
            {
                **{column.name: getattr(row, column.name) for column in DemandDocumentLink.__table__.columns},
                "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
                "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else "",
            }
            for row in links
        ]
    return data


def track_demand_request(session: Session, flow_no: str, query_code: str) -> dict[str, Any]:
    demand = session.scalar(select(DemandRequest).where(DemandRequest.flow_no == clean_text(flow_no)))
    supplied_hash = _query_code_hash(query_code)
    if demand is None or not hmac.compare_digest(demand.query_code_hash, supplied_hash):
        raise ValueError("需求单号或查询码不正确")
    return demand_to_dict(session, demand, include_detail=True)


def list_demand_requests(
    session: Session,
    *,
    status: str = "",
    item_status: str = "",
    query: str = "",
    limit: int = 500,
) -> list[dict[str, Any]]:
    statement = select(DemandRequest)
    status_text = clean_text(status)
    query_text = clean_text(query)
    sent_ids = select(ApprovalHandoff.item_id).where(ApprovalHandoff.state == "sent")
    waiting_demands = select(DemandItem.demand_id).join(DemandRequest, DemandRequest.id == DemandItem.demand_id).where(
        demand_waiting_procurement(),
    ).distinct()
    submitted_demands = select(DemandItem.demand_id).where(
        DemandItem.status != "已删除", or_(DemandItem.pr_no != "", DemandItem.id.in_(sent_ids)),
    )
    if status_text == "待提单":
        statement = statement.where(DemandRequest.id.in_(waiting_demands), DemandRequest.status.notin_(["已删除", "已退回", "已驳回", "已取消"]))
    elif status_text == "已提单":
        statement = statement.where(DemandRequest.id.in_(submitted_demands), DemandRequest.id.notin_(waiting_demands), DemandRequest.status != "已删除")
    elif status_text:
        statement = statement.where(DemandRequest.status == status_text)
    else:
        statement = statement.where(DemandRequest.status != "已删除")
    item_status_text = clean_text(item_status)
    if item_status_text:
        statement = statement.where(DemandRequest.id.in_(
            select(DemandItem.demand_id).where(DemandItem.status == item_status_text)
        ))
    if query_text:
        pattern = f"%{query_text}%"
        statement = statement.where(or_(
            DemandRequest.flow_no.like(pattern),
            DemandRequest.applicant_name.like(pattern),
            DemandRequest.department.like(pattern),
            DemandRequest.project_name.like(pattern),
            DemandRequest.oa_no.like(pattern),
            DemandRequest.pr_no.like(pattern),
            DemandRequest.purpose.like(pattern),
            DemandRequest.remark.like(pattern),
            DemandRequest.id.in_(select(DemandItem.demand_id).where(or_(
                DemandItem.material_code.like(pattern),
                DemandItem.original_material_code.like(pattern),
                DemandItem.final_material_code.like(pattern),
                DemandItem.suggested_code.like(pattern),
                DemandItem.material_name.like(pattern),
                DemandItem.spec.like(pattern),
                DemandItem.product_desc.like(pattern),
                DemandItem.product_name.like(pattern),
                DemandItem.brand.like(pattern),
                DemandItem.brand_en.like(pattern),
                DemandItem.product_desc_en.like(pattern),
                DemandItem.unit.like(pattern),
                DemandItem.requested_qty.like(pattern),
                DemandItem.required_date.like(pattern),
                DemandItem.required_date_override.like(pattern),
                DemandItem.oa_no_override.like(pattern),
                DemandItem.purpose.like(pattern),
                DemandItem.remark.like(pattern),
                DemandItem.status.like(pattern),
                DemandItem.po_no.like(pattern),
                DemandItem.procurement_progress.like(pattern),
            ))),
        ))
    rows = session.scalars(statement.order_by(DemandRequest.id.desc()).limit(max(1, min(limit, 2000)))).all()
    waiting = set(session.scalars(waiting_demands))
    submitted = set(session.scalars(submitted_demands))
    result = []
    for row in rows:
        data = demand_to_dict(session, row, include_detail=False)
        data["entry_source"] = _demand_entry_source(row)
        inactive = row.status in {"已删除", "已退回", "已驳回", "已取消"}
        data["direct_pending"] = row.id in waiting
        data["procurement_progress"] = row.status if inactive else "待提单" if row.id in waiting or row.id not in submitted else "已提单"
        result.append(data)
    return result


def recompute_demand_status(session: Session, demand: DemandRequest, *, refresh: bool = False) -> None:
    items = session.scalars(
        select(DemandItem).where(DemandItem.demand_id == demand.id).execution_options(populate_existing=refresh)
    ).all()
    active_items = [item for item in items if item.status != "已删除"]
    statuses = [item.status for item in active_items]
    demand.line_count = len(active_items)
    if items and not active_items:
        demand.status = "已删除"
    elif not statuses:
        demand.status = "待提单"
    elif all(status == "已完成" for status in statuses):
        demand.status = "已关闭"
    elif all(status == "已转请购" for status in statuses):
        demand.status = "已转请购"
    elif any(status == "已转请购" for status in statuses):
        demand.status = "部分转请购"
    elif all(status == "已驳回" for status in statuses):
        demand.status = "已驳回"
    elif any(status == "待补充" for status in statuses) and not any(status in APPROVED_ITEM_STATUSES for status in statuses):
        demand.status = "已退回"
    elif any(status in APPROVED_ITEM_STATUSES for status in statuses) and any(status in {"待审批", "待提单", "待补充", "已驳回"} for status in statuses):
        demand.status = "部分批准"
    elif all(status in APPROVED_ITEM_STATUSES or status == "已驳回" for status in statuses):
        demand.status = "已批准" if all(status in APPROVED_ITEM_STATUSES for status in statuses) else "部分批准"
    elif any(status not in {"待审批", "待提单"} for status in statuses):
        demand.status = "审批中"
    else:
        demand.status = "待提单" if "待提单" in statuses else "待审批"
    levels = {item.risk_level for item in active_items}
    demand.risk_level = "高" if "高" in levels else "中" if "中" in levels else "低"
    demand.updated_at = network_beijing_now()


def _begin_demand_write(session: Session) -> None:
    connection = session.connection()
    if connection.dialect.name != "sqlite":
        return
    # A legacy SQLite SELECT starts no DBAPI transaction, even after the
    # caller's item lookup. Nested approvals reuse the outer write transaction.
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def reconcile_kingdee_documents(session: Session, index: KingdeeIndex, *, apply: bool = False) -> list[dict]:
    if apply:
        _begin_demand_write(session)
    pairs = session.execute(select(DemandItem, DemandRequest).join(
        DemandRequest, DemandRequest.id == DemandItem.demand_id
    ).where(DemandItem.status != "已删除", DemandRequest.status != "已删除").order_by(DemandItem.id)).all()
    inputs = [dict(pr=item.pr_no, oa=effective_demand_oa(item, demand), code=item.final_material_code or item.material_code or item.original_material_code,
                   quantity=item.requested_qty, unit=item.unit, existing_po=item.po_no)
              for item, demand in pairs]
    results = reconcile_document_rows(index, inputs)
    report = []
    for (item, demand), values, source in zip(pairs, results, inputs, strict=True):
        previous = {name: getattr(item, name) or "" for name in values}
        if apply and previous != values:
            session.execute(update(DemandItem).where(DemandItem.id == item.id)
                            .values(**values, updated_at=DemandItem.updated_at)
                            .execution_options(synchronize_session=False))
        report.append({"id": item.id, "flow_no": demand.flow_no, "source_ref": item.source_ref,
                       "project": demand.project_name, **source,
                       "old_pr_check": previous["pr_check"], "old_po_check": previous["po_check"], **values})
    return report


def decide_demand_item(
    session: Session,
    item_id: int,
    *,
    action: str,
    operator: str,
    approved_qty: Any = "0",
    note: str = "",
    oa_no: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    _begin_demand_write(session)
    item = session.get(DemandItem, item_id, populate_existing=True)
    if item is None:
        raise ValueError("需求明细不存在")
    if session.get(ApprovalHandoff, item.trace_no):
        raise ValueError("该明细已进入采购交接，请在采购端核对处理")
    demand = session.get(DemandRequest, item.demand_id, populate_existing=True)
    action_text = clean_text(action)
    operator_text = clean_text(operator) or "PMC"
    note_text = clean_text(note)
    if clean_text(oa_no):
        demand.oa_no = clean_text(oa_no)
    if action_text not in {"批准", "部分批准", "退回", "驳回", "删除"}:
        raise ValueError("审批动作仅支持批准、部分批准、退回、驳回或删除")
    if action_text in {"部分批准", "退回", "驳回", "删除"} and not note_text:
        raise ValueError("部分批准、退回、驳回或删除必须填写原因")
    if item.status in LOCKED_ITEM_STATUSES:
        raise ValueError("该明细已进入下游单据，不能重新审批")

    before_status = item.status
    if action_text in {"退回", "驳回", "删除"}:
        item.approved_qty = "0"
        item.stock_cover_qty = "0"
        item.inbound_cover_qty = "0"
        item.purchase_qty = "0"
        item.status = "待补充" if action_text == "退回" else "已驳回" if action_text == "驳回" else "已删除"
        if action_text == "删除":
            item.risk_level = "低"
            item.risk_message = "明细已删除，流程记录保留"
    else:
        approved = quantity_decimal(approved_qty)
        requested = quantity_decimal(item.requested_qty)
        if approved <= 0:
            raise ValueError("批准数量必须大于 0")
        if approved > requested:
            raise ValueError("批准数量不能大于申请数量")
        if approved < requested and not note_text:
            raise ValueError("减少批准数量必须填写原因")
        master_code = clean_text(item.final_material_code or item.material_code)
        master = session.scalar(
            select(Material).where(Material.code == master_code).execution_options(populate_existing=True)
        ) if master_code else None
        if master and material_status_is_inactive(master.material_status):
            raise ValueError(f"物料 {master.code} 状态为{master.material_status}，不可批准请购")
        snapshot = build_supply_snapshot(session, item, "审批", material=master)
        available_stock = quantity_decimal(snapshot.available_stock_qty)
        pipeline = quantity_decimal(snapshot.pipeline_qty)
        if item.is_new_material == "是" and master is None:
            stock_cover = Decimal("0")
            inbound_cover = Decimal("0")
            purchase = approved
            item.status = "待建码"
        else:
            stock_cover = min(approved, available_stock)
            remaining = approved - stock_cover
            inbound_cover = min(remaining, pipeline)
            purchase = max(remaining - inbound_cover, Decimal("0"))
            item.status = "待请购" if purchase > 0 else "在途满足" if inbound_cover > 0 else "库存满足"
        item.approved_qty = format_quantity(approved)
        item.stock_cover_qty = format_quantity(stock_cover)
        item.inbound_cover_qty = format_quantity(inbound_cover)
        item.purchase_qty = format_quantity(purchase)
        item.risk_level = "中" if purchase > 0 else "低"
        item.risk_message = (
            "新增物料待完成编码并同步主数据"
            if item.status == "待建码"
            else f"需正式请购 {format_quantity(purchase)}{item.unit}"
            if purchase > 0
            else "现有供应可满足需求"
        )
    item.decision_action = action_text
    item.decision_note = note_text
    item.decided_by = operator_text
    item.decided_at = network_beijing_now()
    item.updated_at = network_beijing_now()
    session.flush()
    sync_demand_new_material_task_state(
        session,
        item,
        demand,
        action=action_text,
        operator=operator_text,
        note=note_text,
    )
    recompute_demand_status(session, demand, refresh=True)
    _event(
        session,
        demand,
        "审批明细",
        item=item,
        before_status=before_status,
        after_status=item.status,
        operator=operator_text,
        note=note_text or "批准",
        snapshot={
            "approved_qty": item.approved_qty,
            "stock_cover_qty": item.stock_cover_qty,
            "inbound_cover_qty": item.inbound_cover_qty,
            "purchase_qty": item.purchase_qty,
        },
    )
    if commit:
        session.commit()
    else:
        session.flush()
    return _item_to_dict(session, item)


def decide_demand_request(
    session: Session,
    demand_id: int,
    *,
    action: str,
    operator: str,
    note: str = "",
    oa_no: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    _begin_demand_write(session)
    demand = session.get(DemandRequest, demand_id, populate_existing=True)
    if demand is None:
        raise ValueError("需求单不存在")
    action_text = clean_text(action)
    operator_text = clean_text(operator) or "PMC"
    note_text = clean_text(note)
    if clean_text(oa_no):
        demand.oa_no = clean_text(oa_no)
    if action_text not in {"批准", "退回", "驳回", "删除"}:
        raise ValueError("整单操作仅支持批准、退回、驳回或删除")
    if action_text in {"退回", "驳回", "删除"} and not note_text:
        raise ValueError("整单退回、驳回或删除必须填写原因")

    items = session.scalars(
        select(DemandItem)
        .where(DemandItem.demand_id == demand.id)
        .order_by(DemandItem.line_no, DemandItem.id)
        .execution_options(populate_existing=True)
    ).all()
    active_items = [item for item in items if item.status != "已删除"]
    if not active_items:
        raise ValueError("需求单没有可操作的明细")
    if any(item.status in LOCKED_ITEM_STATUSES for item in active_items):
        raise ValueError("需求单已有明细进入下游单据，不能执行整单操作")

    before_status = demand.status
    for item in active_items:
        decide_demand_item(
            session,
            item.id,
            action=action_text,
            operator=operator_text,
            approved_qty=item.requested_qty if action_text == "批准" else "0",
            note=note_text or "整单批准",
            oa_no=oa_no,
            commit=False,
        )
    recompute_demand_status(session, demand)
    _event(
        session,
        demand,
        "整单审批",
        before_status=before_status,
        after_status=demand.status,
        operator=operator_text,
        note=note_text or "整单批准",
        snapshot={"action": action_text, "item_ids": [item.id for item in active_items]},
    )
    if commit:
        session.commit()
    else:
        session.flush()
    return demand_to_dict(session, demand, include_detail=True)


def assign_demand_final_code(
    session: Session,
    item_id: int,
    *,
    final_material_code: str,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    _begin_demand_write(session)
    item = session.get(DemandItem, item_id)
    if item is None or item.is_new_material != "是":
        raise ValueError("新增物料需求明细不存在")
    if session.get(ApprovalHandoff, item.trace_no):
        raise ValueError("该明细已进入采购交接，请在采购端核对处理")
    code = clean_text(final_material_code)
    if not code:
        raise ValueError("最终物料代码不能为空")
    master = session.scalar(select(Material).where(Material.code == code))
    if master and material_status_is_inactive(master.material_status):
        raise ValueError(f"物料 {code} 状态为{master.material_status}，不可选择为最终物料代码")
    item.final_material_code = code
    item.updated_at = network_beijing_now()
    demand = session.get(DemandRequest, item.demand_id)
    _event(session, demand, "确认物料代码", item=item, operator=operator, note=note or code)
    session.commit()
    return _item_to_dict(session, item)


def _formal_item_values(material: Material, quantity: Decimal, source_item: DemandItem, line_no: int) -> dict[str, Any]:
    stock = quantity_decimal(material.stock_qty)
    allocated = quantity_decimal(material.allocated_qty)
    in_transit = quantity_decimal(material.in_transit_qty)
    pending = quantity_decimal(material.pending_inbound_qty)
    available = max(stock - allocated, Decimal("0"))
    supply = available + max(in_transit, pending)
    shortage = max(quantity - supply, Decimal("0"))
    return {
        "line_no": line_no,
        "material_code": material.code,
        "material_name": material.name,
        "spec": material.spec,
        "brand": material.brand,
        "product_desc": material.product_desc,
        "product_name": material.product_name,
        "brand_en": material.brand_en,
        "product_desc_en": material.product_desc_en,
        "material_attr": material.material_attr,
        "unit": material.unit or source_item.unit or "个",
        "quantity": format_quantity(quantity),
        "required_date": source_item.required_date,
        "purpose": source_item.purpose,
        "remark": f"来源需求：{source_item.trace_no}",
        "material_match_status": "已匹配",
        "material_status": material.material_status,
        "requested_qty": material.requested_qty,
        "in_transit_qty": format_quantity(in_transit),
        "pending_inbound_qty": format_quantity(pending),
        "stock_qty": format_quantity(stock),
        "allocated_qty": format_quantity(allocated),
        "available_qty": format_quantity(available),
        "supply_qty": format_quantity(supply),
        "shortage_qty": format_quantity(shortage),
        "moq_qty": material.moq_qty,
        "safety_stock_qty": material.safety_stock_qty,
        "risk_level": "中" if shortage > 0 else "低",
        "risk_message": f"需求审批汇总，来源 {source_item.trace_no}",
    }


def synchronize_new_material_registration(session: Session) -> int:
    """Reconcile requested codes against the imported ERP master, never the export file."""
    session.flush()
    rows = session.scalars(select(NewMaterialSummary).where(
        NewMaterialSummary.approval_status.in_(PENDING_NEW_MATERIAL_STATUSES | {"已新增"})
    )).all()
    codes = sorted({clean_text(row.suggested_code) for row in rows if clean_text(row.suggested_code)})
    masters = {}
    for start in range(0, len(codes), 500):
        masters.update({m.code: m for m in session.scalars(select(Material).where(Material.code.in_(codes[start:start + 500])))})
    pending_items = {item.id: item for item in session.scalars(select(DemandItem).where(
        DemandItem.is_new_material == "是", DemandItem.status.in_({"待审批", "待提单", "待建码"}),
    ))}
    changed = 0
    for row in rows:
        master = masters.get(clean_text(row.suggested_code))
        matches = bool(master and clean_text(master.spec).casefold() == clean_text(row.spec).casefold()
                       and clean_text(master.name).casefold() == clean_text(row.material_name).casefold())
        if row.approval_status != "已新增":
            confirmed = matches or bool(master and (row.export_file or row.approval_status == "已导出"))
            status = "已新增" if confirmed else "待新增"
            if row.approval_status != status:
                row.approval_status = status
                row.updated_at = network_beijing_now()
                changed += 1
        warning = "物料编码已存在，但名称或规格与申请不一致，请核对物料基础信息" if master and not matches else ""
        if warning and warning not in (row.approval_note or ""):
            row.approval_note = "；".join(filter(None, [row.approval_note, warning]))
            changed += 1
        for value in _json_list(row.source_demand_item_ids):
            if not str(value).isdigit():
                continue
            item = pending_items.get(int(value))
            if item is None:
                continue
            if matches and not clean_text(item.final_material_code):
                item.final_material_code = master.code
                item.updated_at = network_beijing_now()
                demand = session.get(DemandRequest, item.demand_id)
                if demand:
                    _event(session, demand, "确认物料代码", item=item, before_status=item.status,
                           after_status=item.status, operator="系统", note=f"主数据确认新增物料：{master.code}")
                changed += 1
            elif master and not matches and item.final_material_code == row.suggested_code:
                item.final_material_code = ""
                changed += 1
    session.flush()
    return changed


def synchronize_demand_material_items(session: Session) -> dict[str, int]:
    synchronize_new_material_registration(session)
    items = session.scalars(
        select(DemandItem)
        .where(
            DemandItem.is_new_material == "是",
            DemandItem.status == "待建码",
            DemandItem.final_material_code != "",
        )
        .order_by(DemandItem.id)
    ).all()
    matched = 0
    affected_demands: set[int] = set()
    for item in items:
        master = session.scalar(select(Material).where(Material.code == item.final_material_code))
        if master is None:
            continue
        before_status = item.status
        item.material_code = master.code
        for field, value in _material_values(master, {}).items():
            setattr(item, field, value)
        approved = quantity_decimal(item.approved_qty)
        if material_status_is_inactive(master.material_status):
            item.stock_cover_qty = "0"
            item.inbound_cover_qty = "0"
            item.purchase_qty = "0"
            item.status = "待补充"
            item.risk_level = "高"
            item.risk_message = f"最终物料代码已进入主数据，但物料状态为{master.material_status}"
        else:
            snapshot = build_supply_snapshot(session, item, "主数据同步", material=master)
            stock_cover = min(approved, quantity_decimal(snapshot.available_stock_qty))
            remaining = approved - stock_cover
            inbound_cover = min(remaining, quantity_decimal(snapshot.pipeline_qty))
            purchase = max(remaining - inbound_cover, Decimal("0"))
            item.stock_cover_qty = format_quantity(stock_cover)
            item.inbound_cover_qty = format_quantity(inbound_cover)
            item.purchase_qty = format_quantity(purchase)
            item.status = "待请购" if purchase > 0 else "在途满足" if inbound_cover > 0 else "库存满足"
            item.risk_level = "中" if purchase > 0 else "低"
            item.risk_message = (
                f"主数据已同步，需正式请购 {format_quantity(purchase)}{item.unit}"
                if purchase > 0
                else "主数据已同步，现有供应可满足需求"
            )
        item.updated_at = network_beijing_now()
        demand = session.get(DemandRequest, item.demand_id)
        if demand:
            _event(
                session,
                demand,
                "主数据同步",
                item=item,
                before_status=before_status,
                after_status=item.status,
                operator="系统",
                note=f"物料代码 {master.code} 已进入物料主数据",
            )
            affected_demands.add(demand.id)
        matched += 1
    for demand_id in affected_demands:
        demand = session.get(DemandRequest, demand_id)
        if demand:
            recompute_demand_status(session, demand)
    session.flush()
    return {"total_rows": len(items), "matched_rows": matched}


def convert_approved_demands(
    session: Session,
    demand_ids: Iterable[int],
    *,
    operator: str,
) -> dict[str, Any]:
    synchronize_demand_material_items(session)
    ids = sorted({int(value) for value in demand_ids})
    if not ids:
        raise ValueError("请选择需要转换的需求单")
    demands = session.scalars(select(DemandRequest).where(DemandRequest.id.in_(ids))).all()
    if len(demands) != len(ids):
        raise ValueError("存在无法找到的需求单")
    items = session.scalars(select(DemandItem).where(DemandItem.demand_id.in_(ids)).order_by(DemandItem.demand_id, DemandItem.line_no)).all()
    pending_new = [item for item in items if item.status == "待建码"]
    if pending_new:
        names = "、".join(item.material_name or item.trace_no for item in pending_new[:5])
        raise ValueError(f"以下新增物料尚未同步至物料主数据：{names}")

    convertible: list[tuple[DemandItem, Decimal, Material]] = []
    for item in items:
        remaining = max(quantity_decimal(item.purchase_qty) - quantity_decimal(item.converted_qty), Decimal("0"))
        if remaining <= 0 or item.status not in {"待请购", "已批准"}:
            continue
        code = clean_text(item.final_material_code or item.material_code)
        master = session.scalar(select(Material).where(Material.code == code)) if code else None
        if master is None:
            raise ValueError(f"物料 {item.material_name or item.trace_no} 的最终代码尚未进入主数据")
        if material_status_is_inactive(master.material_status):
            raise ValueError(f"物料 {code} 状态为{master.material_status}，不可转换为请购单")
        convertible.append((item, remaining, master))
    if not convertible:
        raise ValueError("所选需求没有可转换的待请购数量")

    demand_by_id = {row.id: row for row in demands}
    project_rows = session.scalars(select(Project)).all()
    projects_by_name = {clean_text(row.project_name): row for row in project_rows if clean_text(row.project_name)}
    projects_by_code = {clean_text(row.project_code): row for row in project_rows if clean_text(row.project_code)}
    grouped_by_project: dict[tuple[str, str, str], list[tuple[DemandItem, Decimal, Material]]] = defaultdict(list)
    for item, quantity, master in convertible:
        demand = demand_by_id[item.demand_id]
        requester = clean_text(demand.applicant_name) or "未填写申请人"
        line_project_text = clean_text(item.purpose)
        line_project = projects_by_code.get(line_project_text) or projects_by_name.get(line_project_text)
        project_no = line_project.project_code if line_project else demand.project_no
        project_name = line_project.project_name if line_project else demand.project_name
        grouped_by_project[(project_no, project_name, requester)].append((item, quantity, master))

    created: list[PurchaseRequisition] = []
    for (project_no, project_name, requester), project_items in grouped_by_project.items():
        source_demands = sorted({demand_by_id[item.demand_id].flow_no for item, _, _ in project_items})
        requisition = PurchaseRequisition(
            request_no=next_purchase_requisition_no(session),
            requester=requester,
            department="",
            project_no=project_no,
            project_name=project_name,
            required_date=min((item.required_date for item, _, _ in project_items if item.required_date), default=""),
            priority="普通",
            status="草稿",
            purpose="需求审批汇总",
            remark=f"来源需求：{'、'.join(source_demands)}",
            source_method="需求审批汇总",
            source_file="、".join(source_demands),
        )
        session.add(requisition)
        session.flush()

        grouped_lines: dict[tuple[str, str, str], list[tuple[DemandItem, Decimal, Material]]] = defaultdict(list)
        for item, quantity, master in project_items:
            grouped_lines[(master.code, item.required_date, item.purpose)].append((item, quantity, master))
        for line_no, source_rows in enumerate(grouped_lines.values(), start=1):
            total = sum((quantity for _, quantity, _ in source_rows), Decimal("0"))
            representative, _, master = source_rows[0]
            requisition_item = PurchaseRequisitionItem(
                requisition_id=requisition.id,
                **_formal_item_values(master, total, representative, line_no),
            )
            session.add(requisition_item)
            session.flush()
            for source_item, quantity, _ in source_rows:
                session.add(DemandDocumentLink(
                    source_demand_id=source_item.demand_id,
                    source_demand_item_id=source_item.id,
                    source_trace_no=source_item.trace_no,
                    target_type="正式请购单",
                    target_requisition_id=requisition.id,
                    target_requisition_item_id=requisition_item.id,
                    external_document_no=requisition.request_no,
                    relation_type="汇总转换",
                    quantity=format_quantity(quantity),
                    status="已生成",
                ))
                source_item.converted_qty = format_quantity(quantity_decimal(source_item.converted_qty) + quantity)
                source_item.status = "已转请购"
                source_item.updated_at = network_beijing_now()
        requisition.line_count = len(grouped_lines)
        requisition.shortage_line_count = sum(
            quantity_decimal(row.shortage_qty) > 0
            for row in session.scalars(select(PurchaseRequisitionItem).where(PurchaseRequisitionItem.requisition_id == requisition.id)).all()
        )
        requisition.unmatched_line_count = 0
        requisition.risk_level = "中" if requisition.shortage_line_count else "低"
        session.add(PurchaseRequisitionChange(
            requisition_id=requisition.id,
            request_no=requisition.request_no,
            action_type="需求汇总生成",
            after_status="草稿",
            operator=clean_text(operator) or "PMC",
            note=requisition.remark,
        ))
        created.append(requisition)

    for demand in demands:
        before = demand.status
        recompute_demand_status(session, demand)
        if demand.status != before:
            _event(
                session,
                demand,
                "转正式请购",
                before_status=before,
                after_status=demand.status,
                operator=operator,
                note="已生成正式请购单",
            )
    session.commit()
    return {
        "requisitions": [
            {"id": row.id, "request_no": row.request_no, "project_name": row.project_name, "status": row.status}
            for row in created
        ],
        "converted_item_count": len(convertible),
    }
