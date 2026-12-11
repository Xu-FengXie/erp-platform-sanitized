"""HTTP routes for the MRP page (app/static/mrp.html + mrp.js) backed by app.mrp."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import BomHeader, MrpRun
from app.mrp import (
    INACTIVE_BOM_STATUSES,
    approve_mrp_run,
    clean_text,
    create_multi_mrp_run,
    create_mrp_run,
    create_purchase_requisition_from_mrp,
    delete_mrp_run,
    list_mrp_runs_page,
    mrp_item_to_dict,
    mrp_run_to_dict,
    mrp_summary,
    update_mrp_item,
)

router = APIRouter(prefix="/api/mrp", tags=["MRP"])


class MrpDemandLine(BaseModel):
    bom_code: str = ""
    demand_quantity: str = ""
    required_date: str = ""
    project_name: str = ""


class MrpRunCreateRequest(BaseModel):
    bom_code: str = ""
    demand_quantity: str = ""
    requester: str = "PMC"
    project_no: str = ""
    project_name: str = ""
    required_date: str = ""
    demands: list[MrpDemandLine] = Field(default_factory=list)


class MrpItemUpdateRequest(BaseModel):
    planned_purchase_qty: str = ""
    adjustment_note: str = ""


class MrpOperatorRequest(BaseModel):
    operator: str = "PMC"


def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _get_run(session: Session, run_id: int) -> MrpRun:
    run = session.get(MrpRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="MRP运算不存在")
    return run


@router.get("/boms")
def mrp_bom_options(session: Session = Depends(get_session)) -> dict[str, Any]:
    """Current BOM versions that can be exploded; approved ones first."""
    headers = session.scalars(
        select(BomHeader)
        .where(BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES | {"已驳回", "已替代"}))
        .order_by(BomHeader.structure_code, BomHeader.id.desc())
    ).all()
    seen: set[str] = set()
    rows = []
    for header in headers:
        code = clean_text(header.structure_code)
        if not code or code in seen:
            continue
        seen.add(code)
        rows.append({
            "header_id": header.id,
            "structure_code": code,
            "bom_code": clean_text(header.kingdee_bom_code) or code,
            "product_name": clean_text(header.parent_name),
            "product_spec": clean_text(header.parent_spec),
            "approval_status": clean_text(header.approval_status),
        })
    rows.sort(key=lambda row: (row["approval_status"] not in {"已批准", "已导出"}, row["structure_code"]))
    return {"rows": rows, "total": len(rows)}


@router.get("/runs")
def list_mrp_runs_api(
    status: str = "",
    query: str = "",
    project_name: str = "",
    required_date: str = "",
    page: int = 1,
    page_size: int = 50,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    data = list_mrp_runs_page(
        session, status=status, query=query, project_name=project_name,
        required_date=required_date, page=page, page_size=page_size,
    )
    data["summary"] = mrp_summary(session)
    return data


@router.post("/runs")
def create_mrp_run_api(payload: MrpRunCreateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        if payload.demands:
            run = create_multi_mrp_run(
                session,
                demands=[line.model_dump() for line in payload.demands],
                requester=payload.requester,
                project_name=payload.project_name,
            )
        else:
            run = create_mrp_run(
                session,
                bom_code=payload.bom_code,
                demand_quantity=payload.demand_quantity,
                requester=payload.requester,
                project_no=payload.project_no,
                project_name=payload.project_name,
                required_date=payload.required_date,
            )
    except ValueError as exc:
        session.rollback()
        raise _bad_request(exc) from exc
    return mrp_run_to_dict(session, run)


@router.get("/runs/{run_id}")
def get_mrp_run_api(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    return mrp_run_to_dict(session, _get_run(session, run_id))


@router.delete("/runs/{run_id}")
def delete_mrp_run_api(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_run(session, run_id)
    try:
        return delete_mrp_run(session, run_id)
    except ValueError as exc:
        session.rollback()
        raise _bad_request(exc) from exc


@router.put("/items/{item_id}")
def update_mrp_item_api(item_id: int, payload: MrpItemUpdateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        item = update_mrp_item(
            session, item_id,
            planned_purchase_qty=payload.planned_purchase_qty,
            adjustment_note=payload.adjustment_note,
        )
    except ValueError as exc:
        session.rollback()
        raise _bad_request(exc) from exc
    return mrp_item_to_dict(item)


@router.post("/runs/{run_id}/approve")
def approve_mrp_run_api(run_id: int, payload: MrpOperatorRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_run(session, run_id)
    try:
        run = approve_mrp_run(session, run_id, operator=payload.operator)
    except ValueError as exc:
        session.rollback()
        raise _bad_request(exc) from exc
    return mrp_run_to_dict(session, run)


@router.post("/runs/{run_id}/purchase-requisition")
def create_mrp_purchase_requisition_api(
    run_id: int, payload: MrpOperatorRequest, session: Session = Depends(get_session),
) -> dict[str, Any]:
    _get_run(session, run_id)
    try:
        requisition = create_purchase_requisition_from_mrp(session, run_id, operator=payload.operator)
    except ValueError as exc:
        session.rollback()
        raise _bad_request(exc) from exc
    return {
        "id": requisition.id,
        "request_no": requisition.request_no,
        "status": requisition.status,
        "line_count": requisition.line_count,
    }
