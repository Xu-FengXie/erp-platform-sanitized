from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
import re
from threading import Lock
from typing import Any, Iterable

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session, aliased

from app.coding import clean_text, normalize
from app.material_intelligence import (
    build_material_search_plan,
    collect_online_evidence,
    material_search_keywords,
)
from app.material_concepts import (
    material_component_concepts_from_text,
    material_concept_sets_compatible,
    material_concepts_from_fields,
    semantic_keyword_matches,
)
from app.models import (
    Material,
    MaterialCategory,
    MaterialCategoryClassificationRule,
    MaterialCategoryKnowledgeCard,
    MaterialClassificationExperience,
)
from app.time_utils import network_beijing_now


TRUSTED_REVIEW_STATUS = "已确认"
DISABLED_MATERIAL_STATUS = "已禁用"
MAX_REPRESENTATIVE_MATERIALS = 10
MAX_FIELD_TERMS = 40
KNOWLEDGE_CARD_SCHEMA_VERSION = 1

_GENERIC_TERMS = {
    "原材料", "电气类", "机械类", "光学类", "气动类", "其它", "其他",
    "物料", "产品", "组件", "部件", "设备", "使用", "适用", "用于", "以及",
}
_IGNORED_BRANDS = {"", "*", "-", "--", "na", "n/a", "none", "null", "无", "未知", "待确认", "jd", "京东"}
_INDEX_CACHE: dict[str, Any] = {}
_INDEX_BUILD_LOCK = Lock()
_NORMALIZED_GENERIC_TERMS = {normalize(item) for item in _GENERIC_TERMS}


@dataclass
class _KnowledgeBuildContext:
    categories: dict[str, MaterialCategory]
    parent_prefixes: set[str]
    materials: dict[str, list[Material]]
    experiences: dict[str, list[MaterialClassificationExperience]]
    rules: dict[str, MaterialCategoryClassificationRule]
    cards: dict[str, MaterialCategoryKnowledgeCard]


def _payload_value(payload: Any, field: str) -> str:
    if isinstance(payload, dict):
        return clean_text(payload.get(field, ""))
    return clean_text(getattr(payload, field, ""))


def _json_load(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value) if clean_text(value) else fallback
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _split_terms(value: Any) -> list[str]:
    values = [clean_text(item) for item in re.split(r"[\r\n,，;；|]+", clean_text(value))]
    return list(dict.fromkeys(item for item in values if item))


def _unique(values: Iterable[Any], limit: int | None = None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = clean_text(raw)
        key = normalize(value)
        if not value or not key or key in seen:
            continue
        seen.add(key)
        result.append(value)
        if limit is not None and len(result) >= limit:
            break
    return result


def _meaningful_brand(value: Any) -> bool:
    return normalize(value) not in _IGNORED_BRANDS


def _category_path(session: Session, category: MaterialCategory) -> list[MaterialCategory]:
    categories = {
        item.prefix: item
        for item in session.scalars(select(MaterialCategory)).all()
    }
    return _category_path_from_map(category, categories)


def _category_path_from_map(
    category: MaterialCategory,
    categories: dict[str, MaterialCategory],
) -> list[MaterialCategory]:
    path: list[MaterialCategory] = []
    current = category
    visited: set[str] = set()
    while current and current.prefix not in visited:
        visited.add(current.prefix)
        path.append(current)
        current = categories.get(clean_text(current.parent_prefix))
    path.reverse()
    return path


def _load_knowledge_build_context(session: Session) -> _KnowledgeBuildContext:
    category_rows = list(session.scalars(
        select(MaterialCategory).order_by(MaterialCategory.level, MaterialCategory.prefix)
    ).all())
    material_rows = list(session.scalars(
        select(Material)
        .where(Material.material_status != DISABLED_MATERIAL_STATUS)
        .order_by(Material.category_prefix, Material.code)
    ).all())
    experience_rows = list(session.scalars(
        select(MaterialClassificationExperience)
        .where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == TRUSTED_REVIEW_STATUS,
        )
        .order_by(
            MaterialClassificationExperience.category_prefix,
            MaterialClassificationExperience.trust_level.desc(),
            MaterialClassificationExperience.confirmed_count.desc(),
        )
    ).all())
    rule_rows = list(session.scalars(
        select(MaterialCategoryClassificationRule).where(
            MaterialCategoryClassificationRule.active == 1
        )
    ).all())
    card_rows = list(session.scalars(select(MaterialCategoryKnowledgeCard)).all())
    materials: dict[str, list[Material]] = defaultdict(list)
    experiences: dict[str, list[MaterialClassificationExperience]] = defaultdict(list)
    for row in material_rows:
        materials[row.category_prefix].append(row)
    for row in experience_rows:
        experiences[row.category_prefix].append(row)
    return _KnowledgeBuildContext(
        categories={row.prefix: row for row in category_rows},
        parent_prefixes={
            clean_text(row.parent_prefix)
            for row in category_rows
            if clean_text(row.parent_prefix)
        },
        materials=dict(materials),
        experiences=dict(experiences),
        rules={row.category_prefix: row for row in rule_rows},
        cards={row.category_prefix: row for row in card_rows},
    )


def _technical_terms(values: Iterable[Any], limit: int = MAX_FIELD_TERMS) -> list[str]:
    counter: Counter[str] = Counter()
    display: dict[str, str] = {}
    for raw in values:
        text = clean_text(raw)
        if not text:
            continue
        tokens = re.findall(
            r"[A-Za-z]+(?:[-./][A-Za-z0-9]+)*|[A-Za-z]+\d+[A-Za-z0-9._/+\-]*|"
            r"\d+(?:\.\d+)?\s*(?:TB|GB|MB|GHz|MHz|kHz|V|A|W|mm|nm|MPa|kPa|bar|psi|英寸)?|"
            r"[\u4e00-\u9fff]{2,10}",
            text,
            flags=re.IGNORECASE,
        )
        for token in tokens:
            token = re.sub(r"\s+", "", token).strip("._-/+，,；;：:（）()[]")
            key = normalize(token)
            if len(key) < 2 or key in _NORMALIZED_GENERIC_TERMS:
                continue
            counter[key] += 1
            display.setdefault(key, token)
    ordered = sorted(counter, key=lambda key: (-counter[key], -len(key), key))
    return [display[key] for key in ordered[:limit]]


def _typical_uses(materials: list[Material], limit: int = 8) -> list[str]:
    statements: list[str] = []
    markers = ("用于", "适用于", "用作", "应用于", "application", "used for", "use for")
    for material in materials:
        for value in (material.product_desc, material.product_desc_en):
            for statement in re.split(r"[。；;\n]+", clean_text(value)):
                statement = clean_text(statement)
                if statement and any(marker in statement.casefold() for marker in markers):
                    statements.append(statement[:240])
    return _unique(statements, limit)


def _representative_materials(materials: list[Material]) -> list[dict[str, str]]:
    ordered = sorted(
        materials,
        key=lambda row: (
            not bool(clean_text(row.spec)),
            not bool(clean_text(row.product_desc) or clean_text(row.product_desc_en)),
            row.code,
        ),
    )
    return [
        {
            "code": row.code,
            "name": row.name,
            "spec": row.spec,
            "brand": row.brand,
            "product_name": row.product_name,
        }
        for row in ordered[:MAX_REPRESENTATIVE_MATERIALS]
    ]


def _record_definition_conflict(
    record: Any,
    category: MaterialCategory,
    rule: MaterialCategoryClassificationRule | None,
) -> str:
    primary_fields = (
        clean_text(getattr(record, "name", "")),
        clean_text(getattr(record, "product_name", "")),
    )
    secondary_fields = (
        clean_text(getattr(record, "spec", "")),
        clean_text(getattr(record, "product_desc", "")),
        clean_text(getattr(record, "product_desc_en", "")),
    )
    record_text = " ".join((*primary_fields, *secondary_fields))
    if rule:
        negative_hits = [
            term
            for term in _split_terms(rule.negative_keywords)
            if semantic_keyword_matches(record_text, term)
        ]
        if negative_hits:
            return f"命中分类排除词：{'、'.join(negative_hits[:3])}"

    category_concepts = material_component_concepts_from_text(category.name)
    record_concepts = material_concepts_from_fields(primary_fields, secondary_fields)
    if (
        category_concepts
        and record_concepts
        and not material_concept_sets_compatible(category_concepts, record_concepts)
    ):
        return (
            f"物料概念 {','.join(sorted(record_concepts))} "
            f"与分类概念 {','.join(sorted(category_concepts))} 冲突"
        )
    return ""


def _partition_definition_consistent_records(
    records: Iterable[Any],
    category: MaterialCategory,
    rule: MaterialCategoryClassificationRule | None,
) -> tuple[list[Any], list[dict[str, str]]]:
    accepted: list[Any] = []
    excluded: list[dict[str, str]] = []
    for record in records:
        reason = _record_definition_conflict(record, category, rule)
        if not reason:
            accepted.append(record)
            continue
        excluded.append({
            "code": clean_text(getattr(record, "code", "")),
            "name": clean_text(getattr(record, "name", "")),
            "spec": clean_text(getattr(record, "spec", "")),
            "reason": reason,
        })
    return accepted, excluded


def _online_rows_from_card(card: MaterialCategoryKnowledgeCard | None) -> list[dict[str, Any]]:
    if card is None:
        return []
    return [
        item
        for item in _json_load(card.evidence_sources, [])
        if isinstance(item, dict) and item.get("kind") == "online"
    ]


def build_category_knowledge_card(
    session: Session,
    category_prefix: str,
    online_evidence: list[dict[str, Any]] | None = None,
    *,
    _context: _KnowledgeBuildContext | None = None,
    _invalidate_index: bool = True,
) -> MaterialCategoryKnowledgeCard:
    prefix = clean_text(category_prefix)
    category = (
        _context.categories.get(prefix)
        if _context is not None
        else session.scalar(select(MaterialCategory).where(MaterialCategory.prefix == prefix))
    )
    if category is None:
        raise ValueError(f"分类不存在：{prefix}")

    if _context is not None:
        terminal = prefix not in _context.parent_prefixes
        materials = list(_context.materials.get(prefix, []))
        experiences = list(_context.experiences.get(prefix, []))
        rule = _context.rules.get(prefix)
        current = _context.cards.get(prefix)
        path = _category_path_from_map(category, _context.categories)
    else:
        terminal = not bool(session.scalar(
            select(MaterialCategory.id).where(MaterialCategory.parent_prefix == prefix).limit(1)
        ))
        materials = list(session.scalars(
            select(Material)
            .where(
                Material.category_prefix == prefix,
                Material.material_status != DISABLED_MATERIAL_STATUS,
            )
            .order_by(Material.code)
        ).all())
        experiences = list(session.scalars(
            select(MaterialClassificationExperience)
            .where(
                MaterialClassificationExperience.category_prefix == prefix,
                MaterialClassificationExperience.active == 1,
                MaterialClassificationExperience.review_status == TRUSTED_REVIEW_STATUS,
            )
            .order_by(
                MaterialClassificationExperience.trust_level.desc(),
                MaterialClassificationExperience.confirmed_count.desc(),
            )
        ).all())
        rule = session.scalar(
            select(MaterialCategoryClassificationRule).where(
                MaterialCategoryClassificationRule.category_prefix == prefix,
                MaterialCategoryClassificationRule.active == 1,
            )
        )
        current = session.scalar(
            select(MaterialCategoryKnowledgeCard).where(
                MaterialCategoryKnowledgeCard.category_prefix == prefix
            )
        )
        path = _category_path(session, category)
    source_materials = materials
    source_experiences = experiences
    materials, material_conflicts = _partition_definition_consistent_records(
        source_materials,
        category,
        rule,
    )
    experiences, experience_conflicts = _partition_definition_consistent_records(
        source_experiences,
        category,
        rule,
    )
    online_rows = _online_rows_from_card(current) if online_evidence is None else [
        {
            "kind": "online",
            "channel": clean_text(item.get("channel", "")),
            "source": clean_text(item.get("source", "")),
            "title": clean_text(item.get("title", "")),
            "url": clean_text(item.get("url", "")),
            "snippet": clean_text(item.get("snippet", "")),
            "query": clean_text(item.get("query", "")),
            "collected_at": clean_text(item.get("collected_at", "")),
        }
        for item in online_evidence[:8]
        if clean_text(item.get("title", "")) or clean_text(item.get("snippet", ""))
    ]

    hierarchy_names = _unique(item.name for item in path)
    aliases = _unique([
        category.name,
        *hierarchy_names,
        *(_split_terms(rule.aliases) if rule else []),
        *(row.name for row in materials),
        *(row.product_name for row in materials),
        *(row.name for row in experiences),
        *(row.product_name for row in experiences),
    ], 80)
    positive_keywords = _unique([
        *(_split_terms(rule.positive_keywords) if rule else []),
    ], MAX_FIELD_TERMS)
    negative_keywords = _unique(
        _split_terms(rule.negative_keywords) if rule else [],
        MAX_FIELD_TERMS,
    )
    source_texts = [
        value
        for row in materials
        for value in (row.spec, row.product_desc, row.product_desc_en)
        if clean_text(value)
    ]
    source_texts.extend(
        value
        for row in experiences
        for value in (row.spec, row.product_desc, row.product_desc_en)
        if clean_text(value)
    )
    online_texts = [f"{item.get('title', '')} {item.get('snippet', '')}" for item in online_rows]
    essential_attributes = _unique([
        *positive_keywords,
        *_technical_terms([*source_texts, *online_texts]),
    ], MAX_FIELD_TERMS)
    specification_features = _unique([
        *(_split_terms(rule.spec_keywords) if rule else []),
        *(row.spec for row in materials if clean_text(row.spec)),
        *(row.spec for row in experiences if clean_text(row.spec)),
    ], MAX_FIELD_TERMS)
    brand_terms = _unique([
        *(row.brand for row in materials if _meaningful_brand(row.brand)),
        *(row.brand_en for row in materials if _meaningful_brand(row.brand_en)),
        *(row.brand for row in experiences if _meaningful_brand(row.brand)),
        *(row.brand_en for row in experiences if _meaningful_brand(row.brand_en)),
    ], 30)
    typical_uses = _typical_uses(materials)
    representative_materials = _representative_materials(materials)
    evidence_sources: list[dict[str, Any]] = [
        {
            "kind": "local_material",
            "count": len(materials),
            "source_count": len(source_materials),
            "accepted_count": len(materials),
            "excluded_count": len(material_conflicts),
            "excluded_samples": material_conflicts[:10],
        },
        {"kind": "classification_rule", "count": 1 if rule else 0},
        {
            "kind": "trusted_experience",
            "count": len(experiences),
            "source_count": len(source_experiences),
            "accepted_count": len(experiences),
            "excluded_count": len(experience_conflicts),
            "excluded_samples": experience_conflicts[:10],
        },
        *online_rows,
    ]
    technical_domain = " > ".join(hierarchy_names[:-1] or hierarchy_names)
    standard_classification = f"{category.full_name or category.name}（{prefix}，{'末级分类' if terminal else '上级分类'}）"
    search_parts = [
        category.name,
        category.full_name,
        " ".join(aliases),
        " ".join(essential_attributes),
        " ".join(positive_keywords),
        " ".join(negative_keywords),
        " ".join(specification_features),
        " ".join(brand_terms),
        " ".join(typical_uses),
        *online_texts,
    ]
    search_text = " ".join(filter(None, (clean_text(item) for item in search_parts)))[:16000]
    conflict_count = len(material_conflicts) + len(experience_conflicts)
    source_record_count = len(source_materials) + len(source_experiences)
    conflict_penalty = min(
        35,
        round((conflict_count / source_record_count) * 50) if source_record_count else 0,
    )
    confidence = max(5, min(
        100,
        30
        + min(40, len(materials) * 2)
        + (15 if rule else 0)
        + min(15, len(experiences) * 3)
        + min(15, len(online_rows) * 3),
    ) - conflict_penalty)
    content = {
        "schema": KNOWLEDGE_CARD_SCHEMA_VERSION,
        "category_prefix": prefix,
        "category_name": category.name,
        "full_name": category.full_name,
        "terminal": terminal,
        "essential_attributes": essential_attributes,
        "technical_domain": technical_domain,
        "standard_classification": standard_classification,
        "typical_uses": typical_uses,
        "aliases": aliases,
        "positive_keywords": positive_keywords,
        "negative_keywords": negative_keywords,
        "specification_features": specification_features,
        "brand_terms": brand_terms,
        "representative_materials": representative_materials,
        "evidence_sources": evidence_sources,
        "search_text": search_text,
        "material_sample_count": len(materials),
        "experience_sample_count": len(experiences),
        "online_evidence_count": len(online_rows),
        "confidence_score": confidence,
    }
    content_hash = hashlib.sha256(_json_dump(content).encode("utf-8")).hexdigest()
    now = network_beijing_now()
    if current is None:
        current = MaterialCategoryKnowledgeCard(category_prefix=prefix)
        session.add(current)
        if _context is not None:
            _context.cards[prefix] = current
    elif current.content_hash and current.content_hash != content_hash:
        current.version = max(1, int(current.version or 1)) + 1

    current.category_name = category.name
    current.full_name = category.full_name
    current.terminal = 1 if terminal else 0
    current.essential_attributes = "\n".join(essential_attributes)
    current.technical_domain = technical_domain
    current.standard_classification = standard_classification
    current.typical_uses = "\n".join(typical_uses)
    current.aliases = "\n".join(aliases)
    current.positive_keywords = "\n".join(positive_keywords)
    current.negative_keywords = "\n".join(negative_keywords)
    current.specification_features = "\n".join(specification_features)
    current.brand_terms = "\n".join(brand_terms)
    current.representative_materials = _json_dump(representative_materials)
    current.evidence_sources = _json_dump(evidence_sources)
    current.search_text = search_text
    current.material_sample_count = len(materials)
    current.experience_sample_count = len(experiences)
    current.online_evidence_count = len(online_rows)
    current.confidence_score = confidence
    current.review_status = (
        "数据冲突"
        if conflict_count
        else "待复核" if online_rows else "自动生成"
    )
    current.source = (
        "离线+联网（已隔离冲突样本）"
        if online_rows and conflict_count
        else "离线生成（已隔离冲突样本）"
        if conflict_count
        else "离线+联网" if online_rows else "离线生成"
    )
    current.content_hash = content_hash
    current.active = 1
    current.last_built_at = now
    if online_evidence is not None:
        current.last_enriched_at = now
    current.updated_at = now
    session.flush()
    if _invalidate_index:
        invalidate_knowledge_index()
    return current


def rebuild_category_knowledge_cards(
    session: Session,
    prefixes: Iterable[str] | None = None,
) -> dict[str, int]:
    selected = _unique(prefixes or [])
    context = _load_knowledge_build_context(session) if not selected or len(selected) > 10 else None
    if context is not None:
        categories = sorted(
            (
                category
                for prefix, category in context.categories.items()
                if not selected or prefix in selected
            ),
            key=lambda row: (row.level, row.prefix),
        )
    elif selected:
        categories = list(session.scalars(
            select(MaterialCategory)
            .where(MaterialCategory.prefix.in_(selected))
            .order_by(MaterialCategory.level, MaterialCategory.prefix)
        ).all())
    else:
        categories = list(session.scalars(
            select(MaterialCategory).order_by(MaterialCategory.level, MaterialCategory.prefix)
        ).all())
    created = 0
    updated = 0
    terminal = 0
    for category in categories:
        existing = (
            context.cards.get(category.prefix)
            if context is not None
            else session.scalar(
                select(MaterialCategoryKnowledgeCard.id).where(
                    MaterialCategoryKnowledgeCard.category_prefix == category.prefix
                )
            )
        )
        card = build_category_knowledge_card(
            session,
            category.prefix,
            _context=context,
            _invalidate_index=False,
        )
        created += 0 if existing else 1
        updated += 1 if existing else 0
        terminal += int(card.terminal == 1)
    if not selected:
        valid = {category.prefix for category in categories}
        all_cards = (
            list(context.cards.values())
            if context is not None
            else list(session.scalars(select(MaterialCategoryKnowledgeCard)).all())
        )
        for card in all_cards:
            if card.category_prefix not in valid:
                card.active = 0
    session.flush()
    invalidate_knowledge_index()
    return {"total": len(categories), "created": created, "updated": updated, "terminal": terminal}


def _online_evidence_relevant(
    card: MaterialCategoryKnowledgeCard,
    evidence: dict[str, Any],
) -> bool:
    evidence_text = f"{clean_text(evidence.get('title', ''))} {clean_text(evidence.get('snippet', ''))}"
    if not clean_text(evidence_text):
        return False
    category_concepts = material_component_concepts_from_text(card.category_name)
    evidence_concepts = material_component_concepts_from_text(evidence_text)
    if (
        category_concepts
        and evidence_concepts
        and not material_concept_sets_compatible(category_concepts, evidence_concepts)
    ):
        return False

    score = 5 if category_concepts and evidence_concepts else 0
    category_name = re.sub(r"[（(].*?[）)]", "", card.category_name).strip()
    if category_name and semantic_keyword_matches(evidence_text, category_name):
        score += 6
    domain_terms = {
        normalize(term)
        for term in re.split(r"\s*>\s*", clean_text(card.technical_domain))
        if normalize(term)
    }
    aliases = [
        term
        for term in _split_terms(card.aliases)
        if normalize(term) not in _NORMALIZED_GENERIC_TERMS
        and normalize(term) not in domain_terms
    ]
    alias_hits = [term for term in aliases if semantic_keyword_matches(evidence_text, term)]
    positive_hits = [
        term
        for term in _split_terms(card.positive_keywords)
        if semantic_keyword_matches(evidence_text, term)
    ]
    specification_hits = [
        term
        for term in _split_terms(card.specification_features)
        if len(normalize(term)) >= 4 and semantic_keyword_matches(evidence_text, term)
    ]
    score += min(8, len(alias_hits) * 4)
    score += min(6, len(positive_hits) * 3)
    score += min(6, len(specification_hits) * 3)
    return score >= 4


def enrich_category_knowledge_card(
    session: Session,
    category_prefix: str,
    search_fetcher: Any | None = None,
) -> dict[str, Any]:
    prefix = clean_text(category_prefix)
    card = session.scalar(
        select(MaterialCategoryKnowledgeCard).where(
            MaterialCategoryKnowledgeCard.category_prefix == prefix,
            MaterialCategoryKnowledgeCard.active == 1,
        )
    )
    if card is None:
        card = build_category_knowledge_card(session, prefix)

    # Keep stored representative materials local; only query explicitly approved public search terms.
    keywords = material_search_keywords([clean_text(public_search_terms)], max_length=300) if clean_text(public_search_terms) else ""
    search_plan = build_material_search_plan(keywords, []) if keywords else {"fetch_queries": []}
    if keywords:
        raw_evidence, status, channel_summary = collect_online_evidence(
            search_plan.get("fetch_queries", [])[:2],
            search_fetcher=search_fetcher,
        )
    else:
        raw_evidence, status, channel_summary = [], "未提供公开搜索词（仅本地卡片）", {}
    evidence = [
        item for item in raw_evidence
        if _online_evidence_relevant(card, item)
    ][:8]
    discarded_count = max(0, len(raw_evidence) - len(evidence))
    if evidence:
        query_by_channel = {
            clean_text(item.get("channel", "")): clean_text(item.get("query", ""))
            for item in search_plan.get("fetch_queries", [])[:2]
        }
        collected_at = network_beijing_now().isoformat(timespec="seconds")
        enriched_evidence = [
            {
                **item,
                "query": query_by_channel.get(clean_text(item.get("channel", "")), keywords),
                "collected_at": collected_at,
            }
            for item in evidence[:8]
        ]
        card = build_category_knowledge_card(session, prefix, online_evidence=enriched_evidence)
    elif raw_evidence:
        card = build_category_knowledge_card(session, prefix, online_evidence=[])
        status = "联网结果相关性不足，已使用本地数据"
    else:
        # A temporary network failure must not erase previously verified evidence.
        card = build_category_knowledge_card(session, prefix)
    return {
        "status": status,
        "query": keywords,
        "channels": channel_summary,
        "raw_evidence_count": len(raw_evidence),
        "evidence_count": len(evidence),
        "discarded_count": discarded_count,
        "card": card,
    }


def _search_normalize(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", clean_text(value).casefold())


def _character_features(value: Any) -> Counter[str]:
    compact = _search_normalize(value)
    features: Counter[str] = Counter()
    for size in (2, 3, 4):
        for index in range(max(0, len(compact) - size + 1)):
            features[f"g{size}:{compact[index:index + size]}"] += 1
    for token in re.findall(r"[a-z]+\d*[a-z0-9]*|\d+(?:\.\d+)*|[\u4e00-\u9fff]{2,}", clean_text(value).casefold()):
        token_key = _search_normalize(token)
        if token_key:
            features[f"w:{token_key}"] += 3
    return features


def _cosine(left: Counter[str], right: Counter[str], right_norm: float) -> float:
    if not left or not right or right_norm <= 0:
        return 0.0
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    if left_norm <= 0:
        return 0.0
    dot = sum(value * right.get(key, 0) for key, value in left.items())
    return dot / (left_norm * right_norm)


@dataclass(frozen=True)
class _IndexedCard:
    category_prefix: str
    category_name: str
    full_name: str
    aliases: str
    essential_attributes: str
    positive_keywords: str
    negative_keywords: str
    specification_features: str
    brand_terms: str
    typical_uses: str
    search_text: str
    material_sample_count: int
    experience_sample_count: int
    online_evidence_count: int
    confidence_score: int
    category_key: str
    category_concepts: frozenset[str]
    alias_terms: tuple[tuple[str, str, bool], ...]
    positive_terms: tuple[tuple[str, str, bool], ...]
    negative_terms: tuple[tuple[str, str, bool], ...]
    specification_terms: tuple[tuple[str, str, bool], ...]
    brand_terms_index: tuple[tuple[str, str, bool], ...]
    features: Counter[str]
    norm: float


def _compile_index_terms(value: str) -> tuple[tuple[str, str, bool], ...]:
    compiled: list[tuple[str, str, bool]] = []
    for term in _split_terms(value):
        ascii_term = term.isascii()
        key = (
            re.sub(r"[^a-z0-9]+", " ", term.casefold()).strip()
            if ascii_term
            else _search_normalize(term)
        )
        if len(key) >= 2:
            compiled.append((term, key, ascii_term))
    return tuple(compiled)


def _index_term_hits(
    terms: tuple[tuple[str, str, bool], ...],
    query_key: str,
    query_words: str,
) -> list[str]:
    return [
        display
        for display, key, ascii_term in terms
        if ((f" {key} " in query_words) if ascii_term else (key in query_key))
    ]


def _database_key(session: Session) -> str:
    bind = session.get_bind()
    return str(bind.url) if bind is not None else "default"


def _knowledge_index(session: Session) -> tuple[tuple[int, str], list[_IndexedCard]]:
    count, latest = session.execute(
        select(
            func.count(MaterialCategoryKnowledgeCard.id),
            func.max(MaterialCategoryKnowledgeCard.updated_at),
        ).where(
            MaterialCategoryKnowledgeCard.active == 1,
            MaterialCategoryKnowledgeCard.terminal == 1,
        )
    ).one()
    version = (int(count or 0), str(latest or ""))
    key = _database_key(session)
    cached = _INDEX_CACHE.get(key)
    if cached and cached[0] == version:
        return cached
    with _INDEX_BUILD_LOCK:
        cached = _INDEX_CACHE.get(key)
        if cached and cached[0] == version:
            return cached
        return _build_knowledge_index(session, key, version)


def _build_knowledge_index(
    session: Session, key: str, version: tuple[int, str],
) -> tuple[tuple[int, str], list[_IndexedCard]]:
    cards = list(session.scalars(
        select(MaterialCategoryKnowledgeCard)
        .where(
            MaterialCategoryKnowledgeCard.active == 1,
            MaterialCategoryKnowledgeCard.terminal == 1,
        )
        .order_by(MaterialCategoryKnowledgeCard.category_prefix)
    ).all())
    indexed: list[_IndexedCard] = []
    for card in cards:
        weighted_text = " ".join([
            card.category_name,
            card.category_name,
            card.full_name,
            card.aliases,
            card.aliases,
            card.essential_attributes,
            card.positive_keywords,
            card.specification_features,
            card.brand_terms,
            card.typical_uses,
            card.search_text,
        ])
        features = _character_features(weighted_text)
        norm = math.sqrt(sum(value * value for value in features.values()))
        indexed.append(_IndexedCard(
            category_prefix=card.category_prefix,
            category_name=card.category_name,
            full_name=card.full_name,
            aliases=card.aliases,
            essential_attributes=card.essential_attributes,
            positive_keywords=card.positive_keywords,
            negative_keywords=card.negative_keywords,
            specification_features=card.specification_features,
            brand_terms=card.brand_terms,
            typical_uses=card.typical_uses,
            search_text=card.search_text,
            material_sample_count=int(card.material_sample_count or 0),
            experience_sample_count=int(card.experience_sample_count or 0),
            online_evidence_count=int(card.online_evidence_count or 0),
            confidence_score=int(card.confidence_score or 0),
            category_key=_search_normalize(card.category_name),
            category_concepts=frozenset(material_component_concepts_from_text(card.category_name)),
            alias_terms=_compile_index_terms(card.aliases),
            positive_terms=_compile_index_terms(card.positive_keywords),
            negative_terms=_compile_index_terms(card.negative_keywords),
            specification_terms=_compile_index_terms(card.specification_features),
            brand_terms_index=_compile_index_terms(card.brand_terms),
            features=features,
            norm=norm,
        ))
    _INDEX_CACHE[key] = (version, indexed)
    return version, indexed


def invalidate_knowledge_index() -> None:
    _INDEX_CACHE.clear()


def warm_category_knowledge_index(session: Session) -> dict[str, int]:
    version, indexed = _knowledge_index(session)
    return {"card_count": version[0], "indexed_count": len(indexed)}


def retrieve_category_knowledge(
    session: Session,
    payload: Any,
    limit: int = 80,
    evidence: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    query_concepts = material_concepts_from_fields(
        (
            _payload_value(payload, "name"),
            _payload_value(payload, "product_name"),
        ),
        (
            _payload_value(payload, "spec"),
            _payload_value(payload, "product_desc"),
            _payload_value(payload, "product_desc_en"),
        ),
    )
    query_parts = [
        _payload_value(payload, field)
        for field in (
            "name", "spec", "product_name", "product_desc", "product_desc_en",
            "brand", "brand_en", "material_attr", "unit",
        )
    ]
    query_parts.extend(
        f"{item.get('title', '')} {item.get('snippet', '')}"
        for item in (evidence or [])[:8]
    )
    query_text = " ".join(filter(None, query_parts))
    query_key = _search_normalize(query_text)
    query_words = f" {re.sub(r'[^a-z0-9]+', ' ', query_text.casefold()).strip()} "
    query_features = _character_features(query_text)
    if not query_features:
        return []
    _, indexed = _knowledge_index(session)
    matches: list[dict[str, Any]] = []
    for card in indexed:
        category_concepts = card.category_concepts
        concept_match = bool(query_concepts and category_concepts)
        if (
            concept_match
            and not material_concept_sets_compatible(query_concepts, category_concepts)
        ):
            continue
        negative_hits = _index_term_hits(card.negative_terms, query_key, query_words)
        if negative_hits:
            continue
        alias_hits = _index_term_hits(card.alias_terms, query_key, query_words)
        positive_hits = _index_term_hits(card.positive_terms, query_key, query_words)
        specification_hits = _index_term_hits(card.specification_terms, query_key, query_words)
        brand_hits = _index_term_hits(card.brand_terms_index, query_key, query_words)
        similarity = _cosine(query_features, card.features, card.norm)
        exact_name = bool(card.category_key and card.category_key in query_key)
        score = (
            similarity * 58
            + (28 if concept_match else 0)
            + (24 if exact_name else 0)
            + min(18, len(alias_hits) * 6)
            + min(15, len(positive_hits) * 5)
            + min(12, len(specification_hits) * 3)
            + min(8, len(brand_hits) * 4)
        )
        if score < 3.5 and not exact_name:
            continue
        reasons = ["知识卡语义相似"] if similarity >= 0.05 else []
        if concept_match:
            reasons.append("技术概念一致")
        if exact_name:
            reasons.append("知识卡分类名称命中")
        if alias_hits:
            reasons.append("知识卡别名命中")
        if positive_hits or specification_hits:
            reasons.append("知识卡技术特征命中")
        if brand_hits:
            reasons.append("知识卡品牌证据命中")
        matches.append({
            "category_prefix": card.category_prefix,
            "category_name": card.category_name,
            "score": round(min(95.0, score), 1),
            "similarity": round(similarity, 4),
            "reasons": list(dict.fromkeys(reasons or ["知识卡弱匹配"])),
            "matched_terms": _unique([*alias_hits, *positive_hits, *specification_hits, *brand_hits], 20),
            "material_sample_count": card.material_sample_count,
            "experience_sample_count": card.experience_sample_count,
            "online_evidence_count": card.online_evidence_count,
            "confidence_score": card.confidence_score,
        })
    matches.sort(key=lambda row: (-float(row["score"]), -float(row["similarity"]), row["category_prefix"]))
    return matches[: max(1, min(int(limit), 200))]


def category_knowledge_card_to_dict(card: MaterialCategoryKnowledgeCard) -> dict[str, Any]:
    return {
        "id": card.id,
        "category_prefix": card.category_prefix,
        "category_name": card.category_name,
        "full_name": card.full_name,
        "terminal": bool(card.terminal),
        "essential_attributes": _split_terms(card.essential_attributes),
        "technical_domain": card.technical_domain,
        "standard_classification": card.standard_classification,
        "typical_uses": _split_terms(card.typical_uses),
        "aliases": _split_terms(card.aliases),
        "positive_keywords": _split_terms(card.positive_keywords),
        "negative_keywords": _split_terms(card.negative_keywords),
        "specification_features": _split_terms(card.specification_features),
        "brand_terms": _split_terms(card.brand_terms),
        "representative_materials": _json_load(card.representative_materials, []),
        "evidence_sources": _json_load(card.evidence_sources, []),
        "material_sample_count": card.material_sample_count,
        "experience_sample_count": card.experience_sample_count,
        "online_evidence_count": card.online_evidence_count,
        "confidence_score": card.confidence_score,
        "review_status": card.review_status,
        "source": card.source,
        "version": card.version,
        "last_built_at": card.last_built_at.isoformat(timespec="seconds") if card.last_built_at else "",
        "last_enriched_at": card.last_enriched_at.isoformat(timespec="seconds") if card.last_enriched_at else "",
        "updated_at": card.updated_at.isoformat(timespec="seconds") if card.updated_at else "",
    }


def category_knowledge_statistics(session: Session) -> dict[str, Any]:
    card = MaterialCategoryKnowledgeCard
    total, terminal, online, empty_terminal, conflict_cards, average_confidence = session.execute(
        select(
            func.count(card.id),
            func.coalesce(func.sum(case((card.terminal == 1, 1), else_=0)), 0),
            func.coalesce(func.sum(case((card.online_evidence_count > 0, 1), else_=0)), 0),
            func.coalesce(func.sum(case((and_(
                card.terminal == 1,
                card.material_sample_count == 0,
            ), 1), else_=0)), 0),
            func.coalesce(func.sum(case((card.review_status == "数据冲突", 1), else_=0)), 0),
            func.avg(case((card.terminal == 1, card.confidence_score), else_=None)),
        ).where(card.active == 1)
    ).one()
    total = int(total or 0)
    terminal = int(terminal or 0)
    online = int(online or 0)
    empty_terminal = int(empty_terminal or 0)
    conflict_cards = int(conflict_cards or 0)
    average_confidence = float(average_confidence or 0)
    child_category = aliased(MaterialCategory)
    terminal_categories = int(session.scalar(
        select(func.count()).select_from(MaterialCategory).where(
            ~select(child_category.id).where(
                child_category.parent_prefix == MaterialCategory.prefix
            ).exists()
        )
    ) or 0)
    terminal_coverage = (
        min(1.0, terminal / terminal_categories)
        if terminal_categories
        else 0.0
    )
    return {
        "total": total,
        "terminal": terminal,
        "terminal_categories": terminal_categories,
        "terminal_coverage": round(terminal_coverage, 4),
        "scope_ready": bool(terminal_categories and terminal_coverage >= 0.98),
        "online_enriched": online,
        "empty_terminal": empty_terminal,
        "conflict_cards": conflict_cards,
        "average_confidence": round(average_confidence, 1),
    }
