from ipaddress import ip_address

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_session
from app.approved_procurement import connection_config, preview, prepare, deliver
from app.procurement_live_progress import progress_sync


def require_local_main(request: Request):
    try:
        local = bool(request.client and ip_address(request.client.host).is_loopback)
    except ValueError:
        local = False
    if not local or request.headers.get("x-forwarded-for"):
        raise HTTPException(403, "仅本机主系统可以执行采购交接")
    if request.method == "POST":
        origin = request.headers.get("origin")
        if (origin and origin.rstrip("/") != str(request.base_url).rstrip("/")) or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "请从主系统执行")


router = APIRouter(prefix="/api/demand-requests/procurement-handoff",
                   dependencies=[Depends(require_local_main)])


class Selection(BaseModel):
    demand_ids: list[int] = Field(default_factory=list, max_length=200)
    item_ids: list[int] = Field(default_factory=list, max_length=200)


@router.get("/progress")
def procurement_progress_status():
    return progress_sync.status()


@router.post("/preview")
def preview_handoff(body: Selection, session: Session = Depends(get_session)):
    try:
        connection_config()
        enabled = True
    except ValueError:
        enabled = False
    try:
        return {"enabled": enabled, "rows": preview(session, body.demand_ids, body.item_ids)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/send")
def send_handoff(body: Selection, session: Session = Depends(get_session)):
    try:
        url, key = connection_config()
        rows = prepare(session, body.demand_ids, body.item_ids)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        result = deliver(session, rows, client, url, key)
    if result["sent"]:
        progress_sync.wake()
    return result
