from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import math
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.coding import clean_text, normalize
from app.models import MaterialClassificationExperience
from app.time_utils import network_beijing_now


SOURCE_TRUST = {
    "正式新增物料": 100,
    "正式修改物料": 100,
    "后台人工确认": 90,
    "后台人工纠正": 90,
    "人工纠正": 75,
    "人工选择分类": 70,
    "分享页人工纠正": 60,
    "请购单导出确认": 50,
    "分享页导出确认": 45,
}

FEATURE_FIELDS = (
    "name",
    "spec",
    "brand",
    "product_desc",
    "product_name",
    "brand_en",
    "product_desc_en",
    "material_attr",
    "unit",
)

TRUSTED_REVIEW_STATUS = "已确认"
PENDING_REVIEW_STATUS = "待审核"


def payload_value(payload: Any, field: str) -> str:
    if isinstance(payload, dict):
        return clean_text(payload.get(field, ""))
    return clean_text(getattr(payload, field, ""))


def classification_experience_fingerprint(payload: Any) -> str:
    stable_values = [normalize(payload_value(payload, field)) for field in FEATURE_FIELDS]
    return hashlib.sha256("\x1f".join(stable_values).encode("utf-8")).hexdigest()


def classification_source_trust(source: str) -> int:
    return SOURCE_TRUST.get(clean_text(source), 50)


def classification_experience_review_status(source: str) -> str:
    return TRUSTED_REVIEW_STATUS if classification_source_trust(source) >= 90 else PENDING_REVIEW_STATUS


def classification_experience_is_trusted(row: MaterialClassificationExperience) -> bool:
    return bool(
        row.active == 1
        and clean_text(row.review_status) == TRUSTED_REVIEW_STATUS
    )


def upsert_classification_experience(
    session: Session,
    payload: Any,
    category_prefix: str,
    suggested_category_prefix: str = "",
    source: str = "人工确认",
) -> MaterialClassificationExperience:
    final_prefix = clean_text(category_prefix)
    suggested_prefix = clean_text(suggested_category_prefix)
    source = clean_text(source) or "人工确认"
    fingerprint = classification_experience_fingerprint(payload)
    incoming_trust = classification_source_trust(source)
    incoming_review_status = classification_experience_review_status(source)
    row = session.scalar(
        select(MaterialClassificationExperience).where(
            MaterialClassificationExperience.fingerprint == fingerprint
        )
    )
    is_correction = bool(suggested_prefix and suggested_prefix != final_prefix)
    if row is None:
        row = MaterialClassificationExperience(
            fingerprint=fingerprint,
            category_prefix=final_prefix,
            suggested_category_prefix=suggested_prefix,
            confirmed_count=1,
            correction_count=1 if is_correction else 0,
            source=source,
            trust_level=incoming_trust,
            review_status=incoming_review_status,
            reviewed_by=source if incoming_review_status == TRUSTED_REVIEW_STATUS else "",
            reviewed_at=network_beijing_now() if incoming_review_status == TRUSTED_REVIEW_STATUS else None,
        )
        session.add(row)
    else:
        row.confirmed_count += 1
        if is_correction:
            row.correction_count += 1
        if incoming_trust >= row.trust_level:
            row.category_prefix = final_prefix
            row.suggested_category_prefix = suggested_prefix
            row.source = source
            row.trust_level = incoming_trust
        if incoming_review_status == TRUSTED_REVIEW_STATUS:
            row.review_status = TRUSTED_REVIEW_STATUS
            row.reviewed_by = source
            row.reviewed_at = network_beijing_now()
        elif clean_text(row.review_status) != TRUSTED_REVIEW_STATUS:
            row.review_status = PENDING_REVIEW_STATUS
        row.active = 1
        row.updated_at = network_beijing_now()

    for field in FEATURE_FIELDS:
        setattr(row, field, payload_value(payload, field))
    session.flush()
    return row


def _similarity(left: str, right: str, exact: float, contains: float, fuzzy: float) -> float:
    left_key = normalize(left)
    right_key = normalize(right)
    if not left_key or not right_key:
        return 0.0
    if left_key == right_key:
        return exact
    if left_key in right_key or right_key in left_key:
        return contains
    matcher = SequenceMatcher(None, left_key, right_key)
    if matcher.real_quick_ratio() < 0.58 or matcher.quick_ratio() < 0.58:
        return 0.0
    ratio = matcher.ratio()
    return ratio * fuzzy if ratio >= 0.58 else 0.0


def classification_experience_match_score(payload: Any, row: MaterialClassificationExperience) -> tuple[float, list[str]]:
    payload_attr = normalize(payload_value(payload, "material_attr"))
    experience_attr = normalize(row.material_attr)
    if payload_attr and experience_attr and payload_attr != experience_attr:
        return 0.0, []
    scores = {
        "型号经验匹配": _similarity(payload_value(payload, "spec"), row.spec, 72, 52, 42),
        "品名经验匹配": max(
            _similarity(payload_value(payload, "name"), row.name, 46, 34, 32),
            _similarity(payload_value(payload, "product_name"), row.product_name, 46, 34, 32),
        ),
        "产品描述经验匹配": max(
            _similarity(payload_value(payload, "product_desc"), row.product_desc, 20, 14, 10),
            _similarity(payload_value(payload, "product_desc_en"), row.product_desc_en, 20, 14, 10),
        ),
    }
    score = sum(scores.values())
    brand_match = (
        normalize(payload_value(payload, "brand"))
        and normalize(payload_value(payload, "brand")) == normalize(row.brand)
    ) or (
        normalize(payload_value(payload, "brand_en"))
        and normalize(payload_value(payload, "brand_en")) == normalize(row.brand_en)
    )
    if brand_match:
        score += 10
    if score < 22:
        return 0.0, []
    trust_factor = 0.68 + min(100, max(0, row.trust_level)) / 312.5
    frequency_bonus = min(18.0, math.log2(max(1, row.confirmed_count) + 1) * 6)
    correction_bonus = min(12.0, max(0, row.correction_count) * 4.0)
    score = score * trust_factor + frequency_bonus + correction_bonus
    reasons = [label for label, value in scores.items() if value > 0]
    if brand_match:
        reasons.append("品牌经验匹配")
    reasons.append("已确认分类经验")
    return round(min(160.0, score), 1), reasons


def matching_classification_experiences(
    session: Session,
    payload: Any,
    limit: int = 12,
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(MaterialClassificationExperience)
        .where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == TRUSTED_REVIEW_STATUS,
        )
        .order_by(
            MaterialClassificationExperience.trust_level.desc(),
            MaterialClassificationExperience.confirmed_count.desc(),
            MaterialClassificationExperience.updated_at.desc(),
        )
        .limit(5000)
    ).all()
    matches = []
    for row in rows:
        score, reasons = classification_experience_match_score(payload, row)
        if score <= 0:
            continue
        matches.append({"experience": row, "score": score, "reasons": reasons})
    matches.sort(
        key=lambda item: (
            -item["score"],
            -item["experience"].trust_level,
            -item["experience"].confirmed_count,
            item["experience"].category_prefix,
        )
    )
    return matches[: max(1, limit)]


def classification_learning_summary(
    session: Session,
    matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    total = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == TRUSTED_REVIEW_STATUS,
        )
    ) or 0)
    matched = matches or []
    return {
        "total_count": total,
        "matched_count": len(matched),
        "top_experience": experience_to_dict(matched[0]["experience"]) if matched else None,
        "message": f"经验库已积累 {total} 条，本次命中 {len(matched)} 条",
    }


def experience_to_dict(row: MaterialClassificationExperience) -> dict[str, Any]:
    return {
        "id": row.id,
        "category_prefix": row.category_prefix,
        "suggested_category_prefix": row.suggested_category_prefix,
        "name": row.name,
        "spec": row.spec,
        "brand": row.brand,
        "source": row.source,
        "trust_level": row.trust_level,
        "review_status": row.review_status,
        "review_note": row.review_note,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat(timespec="seconds") if row.reviewed_at else "",
        "confirmed_count": row.confirmed_count,
        "correction_count": row.correction_count,
        "used_count": row.used_count,
        "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else "",
    }
