from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BomChangeRecord, BomHeader, BomItem
from app.time_utils import network_beijing_now


ACTIVE_BOM_APPROVAL_STATUSES = {"已批准", "已导出", "使用中"}


def clean_text(value: object) -> str:
    return str(value or "").strip()


def current_bom_header(session: Session, structure_code: str) -> BomHeader | None:
    code = clean_text(structure_code)
    if not code:
        return None
    return session.scalar(
        select(BomHeader)
        .where(
            BomHeader.structure_code == code,
            BomHeader.is_current.is_(True),
            BomHeader.approval_status.not_in({"已驳回", "已替代"}),
        )
        .order_by(BomHeader.id.desc())
    )


def next_version_label(value: str) -> str:
    source = clean_text(value)
    match = re.fullmatch(r"(.*?)(\d+)", source)
    if match:
        prefix, digits = match.groups()
        return f"{prefix}{int(digits) + 1:0{len(digits)}d}"
    return "002"


def _clone_item(item: BomItem, header_id: int, version: str) -> BomItem:
    values = {
        column.name: getattr(item, column.name)
        for column in BomItem.__table__.columns
        if column.name not in {"id", "created_at"}
    }
    values.update(
        {
            "bom_header_id": header_id,
            "bom_code": item.bom_code,
            "version": version,
            "manual_override": False,
        }
    )
    return BomItem(**values)


def clone_bom_version(
    session: Session,
    header: BomHeader | None,
    *,
    operator: str = "PMC",
    reason: str = "",
    effective_from: str = "",
) -> BomHeader:
    if header is None:
        raise ValueError("BOM版本不存在")
    if not clean_text(header.structure_code):
        raise ValueError("BOM结构代码不能为空")

    current = current_bom_header(session, header.structure_code)
    if current is None:
        raise ValueError(f"没有找到当前有效BOM：{header.structure_code}")
    if current.id != header.id:
        header = current

    version = next_version_label(header.version)
    effective = clean_text(effective_from) or network_beijing_now().strftime("%Y-%m-%d")
    header.is_current = False
    header.effective_to = effective
    header.use_status = "历史版本"

    values = {
        column.name: getattr(header, column.name)
        for column in BomHeader.__table__.columns
        if column.name not in {"id", "created_at", "updated_at"}
    }
    values.update(
        {
            "version": version,
            "is_current": True,
            "effective_from": effective,
            "effective_to": "",
            "approval_status": "待审批",
            "audit_status": "待审批",
            "approval_note": "",
            "approved_by": "",
            "approved_at": None,
            "export_file": "",
            "manual_override": True,
            "change_reason": clean_text(reason),
        }
    )
    new_header = BomHeader(**values)
    session.add(new_header)
    session.flush()

    items = session.scalars(select(BomItem).where(BomItem.bom_header_id == header.id).order_by(BomItem.position, BomItem.id)).all()
    for item in items:
        session.add(_clone_item(item, new_header.id, version))

    session.add(
        BomChangeRecord(
            action_type="版本复制",
            bom_header_id=new_header.id,
            bom_code=header.structure_code,
            bom_name=header.bom_name,
            version=version,
            source_method="版本管理",
            before_data=json.dumps({"version": header.version, "is_current": True}, ensure_ascii=False),
            after_data=json.dumps({"version": version, "is_current": True}, ensure_ascii=False),
            operator=clean_text(operator) or "PMC",
            note=clean_text(reason),
            change_reason=clean_text(reason),
        )
    )
    return new_header
