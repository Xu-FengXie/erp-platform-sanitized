"""Configurable drawing groups and deterministic, local grouping rules."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import Drawing, DrawingAuditLog, DrawingGroupConfig


class GroupRule(BaseModel):
    material_prefix: str = Field(default="", max_length=120)
    drawing_prefix: str = Field(default="", max_length=120)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    priority: int = Field(default=10, ge=-1000, le=1000)
    enabled: bool = True


class GroupDefinition(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=60)
    parent_id: str = ""
    rules: list[GroupRule] = Field(default_factory=list, max_length=30)


class GroupSettingsRequest(BaseModel):
    version: int = Field(ge=0)
    groups: list[GroupDefinition] = Field(min_length=1, max_length=200)
    operator: str = "PMC"


class GroupAssignmentRequest(BaseModel):
    drawing_nos: list[str] = Field(min_length=1, max_length=500)
    group_id: str = ""
    operator: str = "PMC"


def default_groups() -> list[dict[str, Any]]:
    def group(key: str, name: str, parent: str = "", **rule: Any) -> dict[str, Any]:
        return GroupDefinition(id=key, name=name, parent_id=parent,
                               rules=[GroupRule(**rule)] if rule else []).model_dump()
    return [
        group("mechanical", "机械", material_prefix="1.DEMO.M", priority=0),
        group("mechanical-pp", "机加", "mechanical", material_prefix="1.DEMO.M", keywords=["MECH"], priority=20),
        group("mechanical-sm", "钣金", "mechanical", material_prefix="1.DEMO.M", keywords=["SHEET"], priority=20),
        group("mechanical-test", "测试", "mechanical", material_prefix="1.DEMO.M", keywords=["TEST"], priority=20),
        group("mechanical-packaging", "包材", "mechanical", drawing_prefix="DEMO-PKG-", priority=30),
        group("mechanical-other", "其它", "mechanical", material_prefix="1.DEMO.M", priority=0),
        group("optical", "光学", material_prefix="1.DEMO.O", priority=10),
        group("electrical", "电气", material_prefix="1.DEMO.E", priority=10),
    ]


def group_settings(session: Session) -> dict[str, Any]:
    record = session.get(DrawingGroupConfig, 1)
    return {"version": record.version if record else 0,
            "groups": json.loads(record.groups_json) if record else default_groups()}


def group_ancestry(groups: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    index = {group["id"]: group for group in groups}
    path = []
    while key in index and len(path) <= len(index):
        group = index[key]
        path.insert(0, group)
        key = group["parent_id"]
    return path


def normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip().upper()


def drawing_prefixes(groups: list[dict[str, Any]]) -> list[str]:
    return list(dict.fromkeys(rule["drawing_prefix"].strip() for group in groups for rule in group["rules"]
                              if rule["enabled"] and rule["drawing_prefix"].strip()))


def resolve_group(drawing_no: str, material_code: str, override: str,
                  groups: list[dict[str, Any]]) -> dict[str, Any]:
    ids = {group["id"] for group in groups}
    selected = override if override in ids else ""
    manual = bool(selected)
    if not selected:
        number, code = normalized(drawing_no), normalized(material_code)
        tokens = set(re.findall(r"[A-Z0-9]+", number))
        matches = []
        for group in groups:
            for rule in group["rules"]:
                prefix = normalized(rule["material_prefix"])
                drawing_prefix = normalized(rule["drawing_prefix"])
                keywords = [normalized(word) for word in rule["keywords"] if normalized(word)]
                if not rule["enabled"] or not (prefix or drawing_prefix or keywords):
                    continue
                if prefix and not (code == prefix or code.startswith(prefix + ".")):
                    continue
                if drawing_prefix and not number.startswith(drawing_prefix):
                    continue
                if keywords and not any(word in tokens for word in keywords):
                    continue
                matches.append((rule["priority"], len(group_ancestry(groups, group["id"])), group["id"]))
        if matches:
            best_score = max((priority, depth) for priority, depth, _ in matches)
            winners = {key for priority, depth, key in matches if (priority, depth) == best_score}
            if len(winners) == 1:
                selected = winners.pop()
            else:
                paths = [group_ancestry(groups, key) for key in winners]
                common = [node for node in paths[0] if all(node["id"] in {n["id"] for n in path} for path in paths)]
                selected = common[-1]["id"] if common else ""
                if selected == "mechanical" and "mechanical-other" in ids:
                    selected = "mechanical-other"
    path = group_ancestry(groups, selected)
    return {"group_id": selected, "group_ids": [node["id"] for node in path],
            "group_path": [node["name"] for node in path] or ["待归类"],
            "group": path[0]["name"] if path else "待归类",
            "subgroup": path[-1]["name"] if len(path) > 1 else "",
            "group_override": override, "grouping_mode": "手动指定" if manual else "自动规则"}


def validate_groups(groups: list[dict[str, Any]]) -> None:
    ids = {group["id"] for group in groups}
    if len(ids) != len(groups):
        raise HTTPException(400, "分类组标识重复")
    siblings = set()
    for group in groups:
        name = group["name"].strip()
        reserved = re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name, re.I)
        if not name or reserved or name in {".", "..", "待归类"} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith("."):
            raise HTTPException(400, "分类名称不能为空、待归类或包含文件路径特殊字符")
        group["name"] = name
        sibling = (group["parent_id"], name.casefold())
        if sibling in siblings:
            raise HTTPException(400, "同一层级的分类名称不能重复")
        siblings.add(sibling)
        if group["parent_id"] and group["parent_id"] not in ids:
            raise HTTPException(400, "上级分类不存在")
        path = group_ancestry(groups, group["id"])
        if len(path) > 5 or len({node["id"] for node in path}) != len(path):
            raise HTTPException(400, "分类不能循环引用，最多支持五级")
        for rule in group["rules"]:
            if any(len(word) > 120 for word in rule["keywords"]):
                raise HTTPException(400, "图号关键词不能超过120字")


router = APIRouter()


@router.get("/api/drawing-groups")
@router.get("/api/public/drawings/groups")
def get_groups(session: Session = Depends(get_session)) -> dict[str, Any]:
    return group_settings(session)


@router.put("/api/drawing-groups")
def save_groups(payload: GroupSettingsRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    groups = [group.model_dump() for group in payload.groups]
    validate_groups(groups)
    session.execute(text("BEGIN IMMEDIATE"))
    before = group_settings(session)
    if before["version"] != payload.version:
        raise HTTPException(409, "分类规则已被其他人修改，请关闭后重新打开分类管理")
    removed = {group["id"] for group in before["groups"]} - {group["id"] for group in groups}
    if removed and session.scalar(select(Drawing.id).where(Drawing.group_override.in_(removed)).limit(1)) is not None:
        raise HTTPException(400, "该分类仍有手动指定的图纸，请先调整归属或恢复自动归类")
    value = json.dumps(groups, ensure_ascii=False)
    if payload.version == 0:
        session.add(DrawingGroupConfig(id=1, version=1, groups_json=value))
    else:
        changed = session.execute(update(DrawingGroupConfig).where(
            DrawingGroupConfig.id == 1, DrawingGroupConfig.version == payload.version,
        ).values(version=payload.version + 1, groups_json=value))
        if changed.rowcount != 1:
            raise HTTPException(409, "分类规则已更新，请重新打开分类管理")
    session.add(DrawingAuditLog(drawing_id=0, action_type="分类规则调整", operator=payload.operator,
                               before_data=json.dumps(before, ensure_ascii=False), after_data=value))
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "分类规则已更新，请重新打开分类管理") from exc
    session.expire_all()
    return group_settings(session)


@router.post("/api/drawing-groups/assign")
def assign_groups(payload: GroupAssignmentRequest, session: Session = Depends(get_session)) -> dict[str, int]:
    session.execute(text("BEGIN IMMEDIATE"))
    groups = group_settings(session)["groups"]
    if payload.group_id and payload.group_id not in {group["id"] for group in groups}:
        raise HTTPException(400, "目标分类不存在，请刷新分类列表")
    keys = {number.strip().casefold() for number in payload.drawing_nos}
    drawings = session.scalars(select(Drawing).where(Drawing.drawing_no_key.in_(keys), Drawing.deleted_at.is_(None))).all()
    if len(drawings) != len(keys):
        raise HTTPException(404, "部分图纸不存在或已删除，请刷新后重试")
    for drawing in drawings:
        session.add(DrawingAuditLog(drawing_id=drawing.id, action_type="手动调整分类", operator=payload.operator,
                                   before_data=json.dumps({"group_override": drawing.group_override}),
                                   after_data=json.dumps({"group_override": payload.group_id})))
        drawing.group_override = payload.group_id
        drawing.updated_by = payload.operator
    session.commit()
    return {"updated": len(drawings)}
