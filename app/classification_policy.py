from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from app.coding import clean_text


MIN_VIABLE_SCORE = 45.0
MIN_HIERARCHY_GAP = 10.0
AUTO_SCORE = 90.0
AUTO_GAP = 20.0
AUTO_EVIDENCE_GROUPS = 2


def _value(row: Any, field: str, default: Any = "") -> Any:
    if isinstance(row, dict):
        return row.get(field, default)
    return getattr(row, field, default)


def _category_path(prefix: str, categories: dict[str, Any]) -> list[dict[str, Any]]:
    path: list[dict[str, Any]] = []
    current = clean_text(prefix)
    visited: set[str] = set()
    while current and current not in visited:
        visited.add(current)
        row = categories.get(current)
        if row is None:
            break
        path.append({
            "prefix": current,
            "name": clean_text(_value(row, "name")),
            "parent_prefix": clean_text(_value(row, "parent_prefix")),
        })
        current = clean_text(_value(row, "parent_prefix"))
    path.reverse()
    return path


def build_hierarchy_decision(
    candidates: list[dict[str, Any]],
    categories: Iterable[Any],
) -> dict[str, Any]:
    category_map = {
        clean_text(_value(row, "prefix")): row
        for row in categories
        if clean_text(_value(row, "prefix"))
    }
    prepared: list[dict[str, Any]] = []
    for candidate in candidates:
        category = candidate.get("category") or {}
        prefix = clean_text(category.get("prefix"))
        path = _category_path(prefix, category_map)
        if not prefix or not path:
            continue
        prepared.append({
            "candidate": candidate,
            "prefix": prefix,
            "score": float(candidate.get("score") or 0),
            "path": path,
        })

    if not prepared:
        return {
            "complete": False,
            "stopped": True,
            "stop_reason": "无有效候选",
            "recommended_prefix": "",
            "path": [],
            "levels": [],
        }

    active = prepared
    selected_path: list[dict[str, Any]] = []
    levels: list[dict[str, Any]] = []
    depth = 0
    while active:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in active:
            if depth < len(item["path"]):
                groups[item["path"][depth]["prefix"]].append(item)
        if not groups:
            break

        alternatives: list[dict[str, Any]] = []
        for prefix, rows in groups.items():
            branch_score = max(row["score"] for row in rows)
            node = rows[0]["path"][depth]
            alternatives.append({
                "prefix": prefix,
                "name": node["name"],
                "score": round(branch_score, 1),
                "candidate_count": len(rows),
            })
        alternatives.sort(key=lambda item: (-item["score"], item["prefix"]))
        best = alternatives[0]
        second_score = alternatives[1]["score"] if len(alternatives) > 1 else 0.0
        gap = round(max(0.0, float(best["score"]) - float(second_score)), 1)
        level = {
            "level": depth + 1,
            "selected": best,
            "gap": gap,
            "alternatives": alternatives[:5],
        }
        levels.append(level)

        if float(best["score"]) < MIN_VIABLE_SCORE:
            return {
                "complete": False,
                "stopped": True,
                "stop_reason": "分类证据不足",
                "recommended_prefix": "",
                "path": selected_path,
                "levels": levels,
            }
        if len(alternatives) > 1 and gap < MIN_HIERARCHY_GAP:
            return {
                "complete": False,
                "stopped": True,
                "stop_reason": "同级候选接近",
                "recommended_prefix": "",
                "path": selected_path,
                "levels": levels,
            }

        selected_path.append({
            "prefix": best["prefix"],
            "name": best["name"],
            "score": best["score"],
            "gap": gap,
        })
        active = groups[best["prefix"]]
        depth += 1

        terminal_matches = [item for item in active if len(item["path"]) == depth]
        deeper_matches = [item for item in active if len(item["path"]) > depth]
        if terminal_matches and not deeper_matches:
            winner = max(terminal_matches, key=lambda item: (item["score"], item["prefix"]))
            return {
                "complete": True,
                "stopped": False,
                "stop_reason": "",
                "recommended_prefix": winner["prefix"],
                "path": selected_path,
                "levels": levels,
            }

    return {
        "complete": False,
        "stopped": True,
        "stop_reason": "未到末级分类",
        "recommended_prefix": "",
        "path": selected_path,
        "levels": levels,
    }


def classification_action(
    confidence: dict[str, Any],
    hierarchy: dict[str, Any],
    conflicts: list[Any] | None = None,
) -> dict[str, Any]:
    score = float(confidence.get("score") or 0)
    gap = float(confidence.get("gap") or 0)
    evidence_groups = int(confidence.get("evidence_group_count") or 0)
    level = clean_text(confidence.get("level"))
    conflicts = conflicts or []

    if score < MIN_VIABLE_SCORE or hierarchy.get("stop_reason") in {"无有效候选", "分类证据不足"}:
        return {
            "action": "需新增分类",
            "auto_apply": False,
            "reason": "没有达到可用门槛的现有分类候选",
        }

    can_auto_apply = bool(
        hierarchy.get("complete")
        and not conflicts
        and level == "高"
        and score >= AUTO_SCORE
        and gap >= AUTO_GAP
        and evidence_groups >= AUTO_EVIDENCE_GROUPS
    )
    if can_auto_apply:
        return {
            "action": "自动采用",
            "auto_apply": True,
            "reason": "证据充分、同级候选区分明确且已到末级分类",
        }

    reasons: list[str] = []
    if conflicts:
        reasons.append("存在字段或分类冲突")
    if not hierarchy.get("complete"):
        reasons.append(clean_text(hierarchy.get("stop_reason")) or "逐级判断未完成")
    if level != "高" or score < AUTO_SCORE:
        reasons.append("证据强度未达到自动采用门槛")
    if gap < AUTO_GAP:
        reasons.append("第一、第二候选差距不足")
    if evidence_groups < AUTO_EVIDENCE_GROUPS:
        reasons.append("独立证据组不足")
    return {
        "action": "人工确认",
        "auto_apply": False,
        "reason": "；".join(dict.fromkeys(reasons)) or "需要人工确认分类",
    }
