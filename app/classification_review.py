from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.classification_learning import (
    FEATURE_FIELDS,
    classification_experience_fingerprint,
    payload_value,
    upsert_classification_experience,
)
from app.coding import clean_text
from app.models import MaterialClassificationExperience, MaterialClassificationReview
from app.time_utils import network_beijing_now


REVIEWED_STATUSES = ("已确认", "已纠正")
REVIEW_ACTIONS = ("确认", "纠正", "驳回")
CALIBRATION_MINIMUM_SAMPLES = 20


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _json_load(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value) if clean_text(value) else fallback
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _payload_data(payload: Any) -> dict[str, str]:
    data = {field: payload_value(payload, field) for field in FEATURE_FIELDS}
    data["category_prefix"] = payload_value(payload, "category_prefix")
    return data


def classification_review_fingerprint(payload: Any) -> str:
    name = payload_value(payload, "name")
    spec = payload_value(payload, "spec")
    if not name or not spec:
        return ""
    return classification_experience_fingerprint({"name": name, "spec": spec})


def capture_classification_review(
    session: Session,
    payload: Any,
    result: dict[str, Any],
    source: str = "智能分类",
    *,
    occurrences: int = 1,
) -> MaterialClassificationReview | None:
    fingerprint = classification_review_fingerprint(payload)
    if not fingerprint:
        return None
    data = _payload_data(payload)
    recommended = result.get("recommended_category") or {}
    confidence = result.get("confidence") or {}
    decision = result.get("decision") or {}
    row = session.scalar(
        select(MaterialClassificationReview).where(
            MaterialClassificationReview.fingerprint == fingerprint
        )
    )
    initial_status = "待抽检" if decision.get("action") == "自动采用" else "待审核"
    if row is None:
        row = MaterialClassificationReview(
            fingerprint=fingerprint,
            occurrence_count=occurrences,
            status=initial_status,
        )
        session.add(row)
    else:
        row.occurrence_count += occurrences
        if row.status not in (*REVIEWED_STATUSES, "已驳回"):
            row.status = initial_status

    row.input_data = _json_dump(data)
    row.name = data["name"]
    row.spec = data["spec"]
    row.brand = data["brand"] or data["brand_en"]
    row.input_category_prefix = data["category_prefix"]
    row.suggested_category_prefix = clean_text(recommended.get("prefix"))
    row.suggested_category_name = clean_text(recommended.get("name"))
    row.confidence_level = clean_text(confidence.get("level"))
    row.confidence_percent = int(confidence.get("percent") or 0)
    row.evidence_score = str(confidence.get("score") or 0)
    row.candidate_gap = str(confidence.get("gap") or 0)
    row.decision_action = clean_text(decision.get("action"))
    row.decision_reason = clean_text(decision.get("reason"))
    row.candidates_data = _json_dump(result.get("candidates") or [])
    row.hierarchy_data = _json_dump(result.get("hierarchy") or {})
    row.search_data = _json_dump(result.get("search") or {})
    row.source = clean_text(source) or "智能分类"
    row.updated_at = network_beijing_now()
    session.flush()
    return row


def decide_classification_review(
    session: Session,
    review: MaterialClassificationReview,
    action: str,
    final_category_prefix: str = "",
    reviewer: str = "物料管理员",
    note: str = "",
) -> MaterialClassificationReview:
    action = clean_text(action)
    if action not in REVIEW_ACTIONS:
        raise ValueError("审核动作必须是确认、纠正或驳回")
    final_prefix = clean_text(final_category_prefix)
    if action != "驳回" and not final_prefix:
        raise ValueError("确认或纠正分类时必须填写最终分类")

    if action == "驳回":
        review.status = "已驳回"
        review.final_category_prefix = ""
    else:
        review.status = "已确认" if action == "确认" else "已纠正"
        review.final_category_prefix = final_prefix
        payload = _json_load(review.input_data, {})
        upsert_classification_experience(
            session,
            payload,
            final_prefix,
            review.suggested_category_prefix,
            "后台人工确认" if action == "确认" else "后台人工纠正",
        )

    review.review_note = clean_text(note)
    review.reviewed_by = clean_text(reviewer) or "物料管理员"
    review.reviewed_at = network_beijing_now()
    review.updated_at = network_beijing_now()
    session.flush()
    return review


def classification_review_to_dict(row: MaterialClassificationReview) -> dict[str, Any]:
    return {
        "id": row.id,
        "fingerprint": row.fingerprint,
        "name": row.name,
        "spec": row.spec,
        "brand": row.brand,
        "input_category_prefix": row.input_category_prefix,
        "suggested_category_prefix": row.suggested_category_prefix,
        "suggested_category_name": row.suggested_category_name,
        "final_category_prefix": row.final_category_prefix,
        "confidence_level": row.confidence_level,
        "confidence_percent": row.confidence_percent,
        "evidence_score": row.evidence_score,
        "candidate_gap": row.candidate_gap,
        "decision_action": row.decision_action,
        "decision_reason": row.decision_reason,
        "status": row.status,
        "source": row.source,
        "occurrence_count": row.occurrence_count,
        "review_note": row.review_note,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat(timespec="seconds") if row.reviewed_at else "",
        "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
        "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else "",
        "input": _json_load(row.input_data, {}),
        "candidates": _json_load(row.candidates_data, []),
        "hierarchy": _json_load(row.hierarchy_data, {}),
        "search": _json_load(row.search_data, {}),
    }


def classification_review_summary(session: Session) -> dict[str, Any]:
    status_rows = session.execute(
        select(MaterialClassificationReview.status, func.count(MaterialClassificationReview.id))
        .group_by(MaterialClassificationReview.status)
    ).all()
    status_counts = {clean_text(status): int(count or 0) for status, count in status_rows}
    reviewed = session.scalars(
        select(MaterialClassificationReview).where(
            MaterialClassificationReview.status.in_(REVIEWED_STATUSES)
        )
    ).all()
    correct = sum(
        1
        for row in reviewed
        if clean_text(row.suggested_category_prefix) == clean_text(row.final_category_prefix)
    )
    buckets = []
    for label, lower, upper in (("高置信度", 90, 100), ("中置信度", 75, 90), ("低置信度", 0, 75)):
        rows = [row for row in reviewed if lower <= int(row.confidence_percent or 0) < upper]
        bucket_correct = sum(
            1 for row in rows
            if clean_text(row.suggested_category_prefix) == clean_text(row.final_category_prefix)
        )
        buckets.append({
            "label": label,
            "count": len(rows),
            "correct": bucket_correct,
            "accuracy": round(bucket_correct / len(rows) * 100, 1) if rows else None,
        })

    trusted_experiences = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == "已确认",
        )
    ) or 0)
    pending_experiences = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == "待审核",
        )
    ) or 0)
    return {
        "total_count": sum(status_counts.values()),
        "pending_count": status_counts.get("待审核", 0) + status_counts.get("待抽检", 0),
        "reviewed_count": len(reviewed),
        "correct_count": correct,
        "corrected_count": status_counts.get("已纠正", 0),
        "rejected_count": status_counts.get("已驳回", 0),
        "trusted_experience_count": trusted_experiences,
        "pending_experience_count": pending_experiences,
        "status_counts": status_counts,
        "calibration": {
            "status": "已校准" if len(reviewed) >= CALIBRATION_MINIMUM_SAMPLES else "样本不足",
            "minimum_samples": CALIBRATION_MINIMUM_SAMPLES,
            "sample_count": len(reviewed),
            "overall_accuracy": round(correct / len(reviewed) * 100, 1) if reviewed else None,
            "buckets": buckets,
        },
    }
