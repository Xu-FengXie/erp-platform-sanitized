from __future__ import annotations

import json
import subprocess
import sys
from threading import Lock
from typing import TypedDict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.approved_procurement import amount, selected
from app.approved_procurement_routes import Selection, require_local_main
from app.coding import clean_text, material_status_is_inactive
from app.database import PROJECT_DIR, get_session
from app.demand_classification import classification_defaults
from app.demand_workflow import (
    DIRECT_HANDOFF_ITEM_STATUSES, GRID_INACTIVE_DEMAND, _classification_inputs, _classification_values,
    _confirmed_demand_code, effective_demand_date, effective_demand_oa, match_grid_project,
)
from app.material_master import load_material_master_map, normalize_material_lookup_code
from app.models import ApprovalHandoff, DemandRequest, Project
from app.procurement_live_progress import CLOSED_PROGRESS


HELPER_DIR = PROJECT_DIR.parent / "tools" / "oa_draft_helper"
FILL_LOCK = Lock()
router = APIRouter(prefix="/api/demand-requests/oa-draft", dependencies=[Depends(require_local_main)])


class FillResult(TypedDict):
    filled: int
    manual: list[str]


class LaunchResult(FillResult):
    count: int
    trace: str


def selection_rows(session: Session, body: Selection, *, skip_submitted: bool = False,
                   single_demand: bool = False) -> list[dict]:
    if not body.demand_ids and not body.item_ids:
        raise ValueError("请先勾选已保存的物料需求")
    items = selected(session, body.demand_ids, body.item_ids)
    if single_demand and len({item.demand_id for item in items}) != 1:
        raise ValueError("请勾选同一张需求单的明细，不同需求单请分别提单")
    if single_demand:
        items.sort(key=lambda item: (item.line_no, item.id))
    demands = {demand.id: demand for demand in session.scalars(
        select(DemandRequest).where(DemandRequest.id.in_({item.demand_id for item in items})))}
    handed_off = set(session.scalars(select(ApprovalHandoff.item_id).where(
        ApprovalHandoff.item_id.in_([item.id for item in items]), ApprovalHandoff.state == "sent")))
    projects = list(session.scalars(select(Project)))
    masters = load_material_master_map(session, (_confirmed_demand_code(item) for item in items))
    pairs = []
    for item in items:
        demand = demands.get(item.demand_id)
        if demand is not None and clean_text(effective_demand_oa(item, demand)) not in {"", "/", "-", "\\", "—"}:
            if skip_submitted:
                continue
            raise ValueError(f"{item.trace_no} 已有 OA 流程号，不能重复发起")
        if (demand is None or demand.status in GRID_INACTIVE_DEMAND | CLOSED_PROGRESS
                or item.status not in DIRECT_HANDOFF_ITEM_STATUSES or item.status in CLOSED_PROGRESS
                or item.procurement_progress in CLOSED_PROGRESS or item.id in handed_off):
            raise ValueError(f"{item.trace_no} 已关闭或已交接，不能发起 OA")
        pairs.append((item, demand))
    defaults = classification_defaults(session, _classification_inputs(pairs, masters), projects=projects)
    rows = []
    for (item, demand), classification in zip(pairs, defaults, strict=True):
        master = masters.get(normalize_material_lookup_code(_confirmed_demand_code(item)))
        if master is None or material_status_is_inactive(master.material_status):
            raise ValueError(f"{item.trace_no} 物料编码未确认或已停用")
        project = match_grid_project(projects, item.purpose or demand.project_no or demand.project_name)
        rows.append({
            "number": item.id, "trace": item.trace_no, "applicant": clean_text(demand.applicant_name),
            "project": project.project_name or project.project_code, "code": master.code, "name": clean_text(master.name),
            "model": clean_text(master.spec), "desc_cn": clean_text(master.product_desc),
            "name_en": clean_text(master.product_name), "desc_en": clean_text(master.product_desc_en),
            "brand_cn": clean_text(master.brand), "brand_en": clean_text(master.brand_en),
            "unit": clean_text(master.unit), "quantity": format(amount(item.requested_qty), "f"),
            "needed": effective_demand_date(item, demand), "remark": clean_text(item.remark),
            "custom": _classification_values(item, classification)["is_custom"] == "是",
        })
    return rows


def launch_helper(item_id: int) -> FillResult:
    python = HELPER_DIR / ".venv" / "Scripts" / "python.exe"
    helper = HELPER_DIR / "oa_helper.py"
    if sys.platform != "win32" or not python.is_file() or not helper.is_file():
        raise OSError("未找到本机 OA 填单组件")
    process = subprocess.run(
        [str(python), "-X", "utf8", str(helper), "--demand-items", str(item_id), "--fill-oa"],
        cwd=HELPER_DIR, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=150, check=False,
    )
    try:
        payload = json.loads(process.stdout)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        if process.returncode and isinstance(payload.get("error"), str):
            raise HTTPException(409, payload["error"])
        filled, manual = payload.get("filled"), payload.get("manual")
        if (process.returncode == 0 and type(filled) is int and filled >= 0
                and isinstance(manual, list) and all(isinstance(item, str) for item in manual)):
            return {"filled": filled, "manual": manual}
    raise HTTPException(502, "未收到有效的企业微信填写结果，请先检查当前表单再重试")


@router.post("/selection")
def oa_selection(body: Selection, session: Session = Depends(get_session),
                 skip_submitted: bool = False) -> dict[str, list[dict]]:
    try:
        return {"rows": selection_rows(session, body, skip_submitted=skip_submitted)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/launch")
def oa_launch(body: Selection, session: Session = Depends(get_session)) -> LaunchResult:
    if not FILL_LOCK.acquire(blocking=False):
        raise HTTPException(409, "有一笔 OA 正在填写，请等待完成")
    try:
        try:
            rows = selection_rows(session, body, single_demand=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        # The worker rereads the selected line. Do not hold the DB transaction while it drives WeCom.
        session.rollback()
        result = launch_helper(rows[0]["number"])
        return {"count": len(rows), "trace": rows[0]["trace"], **result}
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "企业微信填写超时，OA 未提交。请检查是否留下部分内容") from exc
    except OSError as exc:
        raise HTTPException(503, "无法启动本机 OA 填单组件，请检查安装") from exc
    finally:
        FILL_LOCK.release()
