from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import json
import os
from urllib.parse import urlsplit
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.coding import clean_text, material_status_is_inactive
from app.database import DATA_DIR
from app.demand_classification import classification_defaults
from app.demand_workflow import (
    DIRECT_HANDOFF_ITEM_STATUSES, _begin_demand_write, _classification_inputs,
    _classification_values, _confirmed_demand_code, effective_demand_date, effective_demand_oa,
)
from app.material_master import load_material_master_map, normalize_material_lookup_code
from app.models import ApprovalHandoff, DemandItem, DemandRequest, ProcurementDemandSnapshot, Project
from app.procurement_live_progress import CLOSED_PROGRESS, INACTIVE


IMPORT_PATH = "/api/integrations/demo/approved-demands"
APPROVED_LAN_URL = "https://procurement.example.invalid" + IMPORT_PATH
KEY_PATH = DATA_DIR / "procurement-import-key.bin"


def load_saved_import_key() -> str:
    # Windows user-scoped DPAPI, as used by the existing KIS integration.
    try:
        import win32crypt
        _, protected = win32crypt.CryptUnprotectData(KEY_PATH.read_bytes(), None, None, None, 0)
        return protected.decode("utf-8")
    except Exception:
        return ""


def connection_config() -> tuple[str, str]:
    url = os.getenv("PMC_PROCUREMENT_IMPORT_URL", APPROVED_LAN_URL).strip()
    key = os.getenv("PMC_PROCUREMENT_IMPORT_KEY")
    if key is None:
        key = load_saved_import_key()
    parsed = urlsplit(url)
    if ((parsed.scheme != "https" and url != APPROVED_LAN_URL) or not parsed.hostname or parsed.path != IMPORT_PATH
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not 32 <= len(key) <= 256 or not key.isascii() or any(ch.isspace() for ch in key)):
        raise ValueError("采购接收接口尚未配置，请联系采购系统管理员")
    return url, key


def selected(session, demand_ids, item_ids):
    ids = set(item_ids)
    if demand_ids:
        ids.update(session.scalars(select(DemandItem.id).where(DemandItem.demand_id.in_(demand_ids))))
    if not ids or len(ids) > 200:
        raise ValueError("请选择1至200条需求明细")
    items = session.scalars(select(DemandItem).where(DemandItem.id.in_(ids))
                            .order_by(DemandItem.demand_id, DemandItem.line_no)).all()
    if len(items) != len(ids):
        raise ValueError("部分需求明细不存在")
    return items


def amount(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n <= 0 or n >= 10**12 or n != n.quantize(Decimal("0.000001")):
            raise ValueError
        return n
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("需求数量不合法") from exc


def build_rows(session, demand_ids, item_ids, *, freeze):
    items = selected(session, demand_ids, item_ids)
    stored = list(session.scalars(select(ApprovalHandoff).where(or_(
        ApprovalHandoff.trace_no.in_([item.trace_no for item in items]),
        (ApprovalHandoff.state == "sent") & ApprovalHandoff.item_id.in_([item.id for item in items]),
    ))))
    stored_by_trace = {row.trace_no: row for row in stored}
    sent_by_item = {(row.demand_id, row.item_id): row for row in stored if row.state == "sent"}
    stored_by_id = {item.id: sent_by_item.get((item.demand_id, item.id)) or stored_by_trace.get(item.trace_no)
                    for item in items}
    fresh_items = [item for item in items if stored_by_id[item.id] is None]
    demands = {row.id: row for row in session.scalars(
        select(DemandRequest).where(DemandRequest.id.in_({item.demand_id for item in fresh_items}))
    )} if fresh_items else {}
    projects = session.scalars(select(Project)).all() if fresh_items else []
    pairs = [(item, demands[item.demand_id]) for item in fresh_items if item.demand_id in demands]
    masters = load_material_master_map(session, (_confirmed_demand_code(item) for item in fresh_items))
    defaults = classification_defaults(session, _classification_inputs(pairs, masters), projects=projects)
    custom_by_id = {
        item.id: _classification_values(item, classification)["is_custom"]
        for (item, _), classification in zip(pairs, defaults, strict=True)
    }
    by_code = {clean_text(p.project_code): p for p in projects}
    by_name = {}
    for p in projects:
        name = clean_text(p.project_name)
        by_name.setdefault(name, []).append(p)
    result = []
    for item in items:
        stored = stored_by_id[item.id]
        if stored:
            row = json.loads(stored.payload)
            if not freeze:
                row["handoff_state"] = stored.state
                row["handoff_error"] = stored.error
                row["fixed"] = True
            result.append(row)
            continue
        demand = demands.get(item.demand_id)
        if not demand or item.status not in DIRECT_HANDOFF_ITEM_STATUSES or demand.status in {"已删除", "已退回", "已驳回", "已取消"}:
            raise ValueError(f"{item.trace_no} 当前状态不可交接采购")
        if item.decision_action == "部分批准" or (item.decision_action == "批准" and amount(item.requested_qty) != amount(item.approved_qty)):
            raise ValueError(f"{item.trace_no} 历史批准量与原需求不一致，请先核对")
        master = masters.get(normalize_material_lookup_code(_confirmed_demand_code(item)))
        if not master or material_status_is_inactive(master.material_status):
            raise ValueError(f"{item.trace_no} 物料代码未确认或已停用")
        unit = clean_text(master.unit)
        if not unit or unit != clean_text(item.unit):
            raise ValueError(f"{item.trace_no} 申请单位与物料主数据不一致")
        purpose = clean_text(item.purpose)
        matches = by_name.get(purpose, [])
        if purpose not in by_code and len(matches) > 1:
            raise ValueError(f"{item.trace_no} 项目名称存在歧义")
        project = by_code.get(purpose) or (matches[0] if matches else None)
        project_name = clean_text(project.project_name if project else demand.project_name)
        platform = "processing" if custom_by_id[item.id] == "是" else "standard"
        desired = clean_text(effective_demand_date(item, demand))
        if desired:
            try:
                desired = date.fromisoformat(desired[:10]).isoformat()
            except ValueError as exc:
                raise ValueError(f"{item.trace_no} 需求日期无效") from exc
        row = {
            "trace_no": item.trace_no, "flow_no": demand.flow_no, "platform": platform,
            "project": project_name, "requester": clean_text(demand.applicant_name),
            "code": master.code, "name": clean_text(master.name), "spec": clean_text(master.spec),
            "description": clean_text(master.product_desc), "unit": unit, "qty": format(amount(item.requested_qty), "f"),
            "brand": clean_text(master.brand), "expected_date": desired, "oa": clean_text(effective_demand_oa(item, demand)),
            "pr": clean_text(item.pr_no), "note": clean_text(item.remark),
        }
        if not all(row[k] for k in ("project", "requester", "code", "name", "unit")):
            raise ValueError(f"{item.trace_no} 存在未确认的必要字段")
        if freeze:
            session.add(ApprovalHandoff(trace_no=item.trace_no, demand_id=demand.id, item_id=item.id,
                                       payload=json.dumps(row, ensure_ascii=False, sort_keys=True)))
        else:
            row.update(handoff_state="new", handoff_error="", fixed=True)
        result.append(row)
    return result


def preview(session, demand_ids, item_ids):
    return build_rows(session, demand_ids, item_ids, freeze=False)


def prepare(session, demand_ids, item_ids):
    _begin_demand_write(session)
    rows = build_rows(session, demand_ids, item_ids, freeze=True)
    session.commit()
    return rows


def deliver(session: Session, rows: list[dict], client: Any, url: str, key: str) -> dict:
    sent = [r for r in rows if session.get(ApprovalHandoff, r["trace_no"]).state == "sent"]
    pending = [r for r in rows if r not in sent]
    session.commit()
    if not pending:
        return {"sent": len(sent), "pending": 0, "blocked": 0}
    receipts = {}
    state, message = "pending", "暂未收到确认，可重试原批次"
    try:
        response = client.post(url, headers={"X-Demo-Import-Key": key}, json={"records": pending})
        if response.status_code == 200:
            for receipt in response.json()["results"]:
                if receipt["trace_no"] in receipts or receipt["status"] not in {"created", "existing"} or not receipt["uid"]:
                    raise ValueError("Invalid receipt")
                receipts[receipt["trace_no"]] = (receipt["uid"], receipt["status"])
            if set(receipts) != {r["trace_no"] for r in pending}:
                raise ValueError("Incomplete receipt")
            state, message = "sent", ""
        elif response.status_code in {400, 401, 403, 409, 422}:
            state, message = "blocked", f"采购端返回 HTTP {response.status_code}，请核对后重试"
    except Exception:
        pass
    _begin_demand_write(session)
    created_item_ids = set()
    for row in pending:
        entry = session.get(ApprovalHandoff, row["trace_no"], populate_existing=True)
        if entry.state == "sent":
            continue
        entry.attempts += 1
        entry.state, entry.error = state, message
        if state == "sent":
            entry.remote_uid, receipt_status = receipts[row["trace_no"]]
            if receipt_status == "created":
                created_item_ids.add(entry.item_id)
    if created_item_ids:
        # An idempotent replay or a live procurement snapshot must never reset progress.
        session.execute(update(DemandItem).where(
            DemandItem.id.in_(created_item_ids),
            DemandItem.status.notin_(CLOSED_PROGRESS | INACTIVE),
            DemandItem.demand_id.in_(select(DemandRequest.id).where(DemandRequest.status.notin_(CLOSED_PROGRESS | INACTIVE))),
            or_(DemandItem.procurement_progress.is_(None),
                DemandItem.procurement_progress.in_(("", "待提单", "已提单", "待核对"))),
            DemandItem.id.notin_(select(ProcurementDemandSnapshot.item_id)),
        ).values(procurement_progress="未下单"))
    session.commit()
    counts = {"sent": 0, "pending": 0, "blocked": 0}
    for row in rows:
        counts[session.get(ApprovalHandoff, row["trace_no"]).state] += 1
    return counts
