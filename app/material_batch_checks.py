from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any, Iterable

from app.coding import INVISIBLE_TEXT_RE
from app.coding import material_status_is_inactive
from app.models import Material
from sqlalchemy import select
from sqlalchemy.orm import Session


SPEC_PLACEHOLDERS = {"", '""', "''", "“”", "‘’", "无", "/", "-", "--", "n/a", "na", "none", "null", "待定", "暂无", "不适用", "待补充", "未填写"}


def batch_spec_key(value: object) -> str:
    # Keep punctuation: A-1, A1, A/1 and numeric models such as 1.0 may differ.
    text = unicodedata.normalize("NFKC", str(value if value is not None else ""))
    key = re.sub(r"\s+", "", INVISIBLE_TEXT_RE.sub("", text)).lower()
    return "" if key in SPEC_PLACEHOLDERS else key


def duplicate_spec_groups(indexed_specs: Iterable[tuple[int, object]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for row, spec in indexed_specs:
        key = batch_spec_key(spec)
        if key:
            grouped[key].append((row, str(spec).strip()))
    result = []
    for matches in grouped.values():
        if len(matches) < 2:
            continue
        rows = [row for row, _ in matches]
        label = "、".join(str(row) for row in rows)
        spec = matches[0][1]
        result.append({
            "rows": rows, "spec": spec,
            "message": f"第 {label} 行新增物料规格型号重复（{spec}），请核对并修改错误型号；同一物料请合并新增申请，已有物料请选择已有编码",
        })
    return result


def require_unique_new_specs(indexed_specs: Iterable[tuple[int, object]]) -> None:
    conflicts = duplicate_spec_groups(indexed_specs)
    if conflicts:
        raise ValueError("；".join(group["message"] for group in conflicts))


def active_material_codes_by_spec(session: Session, keys: set[str]) -> dict[str, list[str]]:
    if not keys:
        return {}
    codes_by_key: dict[str, list[str]] = defaultdict(list)
    for code, spec, status in session.execute(
        select(Material.code, Material.spec, Material.material_status).where(Material.spec != "").order_by(Material.code)
    ):
        if not material_status_is_inactive(status):
            key = batch_spec_key(spec)
            if key in keys:
                codes_by_key[key].append(code)
    return dict(codes_by_key)


def existing_spec_conflicts(session: Session, indexed_specs: Iterable[tuple[int, object]]) -> list[dict[str, Any]]:
    requested = [(row, batch_spec_key(value)) for row, value in indexed_specs]
    codes_by_key = active_material_codes_by_spec(session, {key for _, key in requested if key})
    return [{"row": row, "codes": codes_by_key[key][:10],
             "message": f"第 {row} 行规格型号已存在，请选择已有物料：{'、'.join(codes_by_key[key][:10])}"}
            for row, key in requested if key in codes_by_key]


def require_new_specs_not_in_master(session: Session, indexed_specs: Iterable[tuple[int, object]]) -> None:
    conflicts = existing_spec_conflicts(session, indexed_specs)
    if conflicts:
        raise ValueError("；".join(conflict["message"] for conflict in conflicts))


def batch_duplicate_suggestion(group: dict[str, Any]) -> dict[str, Any]:
    message = group["message"]
    return {
        "status": "批内重复", "suggested_code": "", "category": None,
        "batch_duplicate": group, "warnings": [message],
        "risk_assessment": {
            "level": "高风险", "rank": 4, "action": "请先修正批内重复型号",
            "allow_create": False, "requires_review": True,
            "items": [{"rule": "duplicate_batch_spec", "level": "高风险", "message": message}],
        },
    }
