from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coding import clean_text, normalize
from app.models import MaterialCategory, MaterialCategoryClassificationRule


DEFAULT_CATEGORY_RULE_TEMPLATES = (
    {
        "selectors": ("存储硬盘", "硬盘"),
        "aliases": "存储硬盘\n存储设备\n硬盘\n机械硬盘\n固态硬盘\nStorage Device\nHard Disk\nHard Drive\nSSD\nHDD",
        "positive_keywords": "SATA\nSAS\nNVMe\nM.2\nTB\nGB\n2.5英寸\n3.5英寸",
        "negative_keywords": "RAM\nDDR\nDIMM\n内存条\n内存卡\nMemory Module",
    },
    {
        "selectors": ("内存卡", "内存条", "内存模块"),
        "aliases": "内存卡\n内存条\n内存模块\nRAM\nMemory Module\nMemory Stick",
        "positive_keywords": "DDR\nDDR3\nDDR4\nDDR5\nDIMM\nSODIMM\nECC",
        "negative_keywords": "硬盘\n机械硬盘\n固态硬盘\nHard Disk\nHard Drive\nSSD\nHDD\nSATA\nNVMe",
    },
    {
        "selectors": ("中央处理器", "处理器（CPU）", "处理器(CPU)"),
        "aliases": "中央处理器\n处理器\nCPU\nCentral Processing Unit",
        "positive_keywords": "Core i\nXeon\nRyzen\nGHz\nLGA",
        "negative_keywords": "GPU\n显卡\n内存条\n硬盘",
    },
    {
        "selectors": ("主板", "Motherboard"),
        "aliases": "主板\nMotherboard\nMainboard",
        "positive_keywords": "芯片组\nLGA\nPCIe\nATX\nMicro-ATX",
        "negative_keywords": "硬盘\n内存条\n显卡",
    },
    {
        "selectors": ("显卡", "Graphics-Card", "Graphics Card"),
        "aliases": "显卡\nGraphics Card\nVideo Card\nGPU",
        "positive_keywords": "RTX\nGTX\nCUDA\nGDDR",
        "negative_keywords": "CPU\n主板\n硬盘\n内存条",
    },
    {
        "selectors": ("电源供应器", "PSU"),
        "aliases": "电脑电源\n计算机电源\n电源供应器\nPower Supply\nPSU",
        "positive_keywords": "ATX\nWatt\n瓦\n80 PLUS",
        "negative_keywords": "开关电源模块\n直流电源模块\n线性电源\n稳压电源\nDC Power Supply Module\nLinear Power Supply\nRegulated Power Supply\n传感器",
    },
    {
        "selectors": ("直流电源模块",),
        "aliases": "直流电源模块\n线性电源\n开关电源\nDC Power Supply Module\nLinear Power Supply\nRegulated Power Supply",
        "positive_keywords": "12V\n24V\n48V\n稳压\n变压器\nTALEMA",
        "negative_keywords": "ATX\n80 PLUS\n电脑电源\n计算机电源",
    },
    {
        "selectors": ("信号转换模块",),
        "aliases": (
            "信号转换模块\n信号转换器\n差分转集电极\n集电极转差分\n单端转差分\n"
            "差分转换\nSignal Converter\nDifferential Converter\nCollector to Differential\n"
            "Differential to Collector"
        ),
        "positive_keywords": "差分\n集电极\nRS422\nTTL\nHTL\nABZ\n脉冲转换\n脉冲分配",
        "negative_keywords": "透镜\n棱镜\n反射镜\n滤光片\n自动对焦",
    },
    {
        "selectors": ("网络类",),
        "aliases": "DAC线缆\nDAC Cable\nDirect Attach Cable\n网络线缆",
        "positive_keywords": "10G\n25G\n40G\n100G\nSFP\nQSFP\nDAC\nEthernet",
        "negative_keywords": "BNC\nSMA\nD-SUB",
    },
    {
        "selectors": ("压力传感器", "压力检测"),
        "aliases": "压力传感器\n压力开关\nPressure Sensor\nPressure Switch",
        "positive_keywords": "MPa\nkPa\nbar\npsi\n真空\n正压\n负压",
        "negative_keywords": "光纤\n激光\n温度传感器",
    },
    {
        "selectors": ("光纤传感器", "光纤单元"),
        "aliases": "光纤传感器\n光纤单元\nFiber Optic Sensor\nFibre-optic Unit",
        "positive_keywords": "NPN\nPNP\n光纤\nFiber",
        "negative_keywords": "压力\nMPa\n硬盘\n内存",
    },
    {
        "selectors": ("滤光片", "滤镜"),
        "aliases": "滤光片\n滤镜\nOptical Filter\nLongpass Filter\nBandpass Filter",
        "positive_keywords": "nm\nOD\n透过率\n截止波长\n带宽",
        "negative_keywords": "硬盘\n内存\n压力",
    },
    {
        "selectors": ("透镜", "镜片"),
        "aliases": "透镜\n镜片\nLens\nDoublet\nSinglet",
        "positive_keywords": "焦距\nFocal Length\nmm\n镀膜\n曲率",
        "negative_keywords": "滤光片\n硬盘\n内存",
        "category_excludes": ("套筒", "转接件", "卡环", "压圈", "安装件", "支架", "配件"),
    },
    {
        "selectors": ("偏振分束镜", "偏振分光镜", "偏振分光棱镜"),
        "aliases": (
            "偏振分束镜\n偏振分光镜\n偏振分光棱镜\n"
            "Polarizing Beamsplitter\nPolarizing Beam Splitter\nPBS"
        ),
        "positive_keywords": "偏振\n分束\n分光\n消光比\nExtinction Ratio\nSplitting Angle\n波长",
        "negative_keywords": "反射镜\n透镜\n硬盘\n内存",
    },
)


def split_rule_terms(value: Any) -> list[str]:
    terms = [clean_text(item) for item in re.split(r"[\r\n,，;；]+", clean_text(value))]
    return list(dict.fromkeys(item for item in terms if item))


def _term_matches(text: str, term: str) -> bool:
    source = clean_text(text).casefold()
    keyword = clean_text(term).casefold()
    if not source or not keyword:
        return False
    if keyword.isascii():
        source_words = re.sub(r"[^a-z0-9.]+", " ", source).strip()
        keyword_words = re.sub(r"[^a-z0-9.]+", " ", keyword).strip()
        return bool(keyword_words) and f" {keyword_words} " in f" {source_words} "
    return normalize(keyword) in normalize(source)


def _group_matches(text: str, terms: list[str]) -> list[str]:
    return [term for term in terms if _term_matches(text, term)]


def category_rule_score(
    payload: Any,
    category: MaterialCategory,
    rule: MaterialCategoryClassificationRule | None,
) -> dict[str, Any]:
    if rule is None or rule.active == 0:
        return {"score": 0.0, "conflict": False, "matched": [], "excluded": [], "reasons": []}

    value = lambda field: clean_text(payload.get(field, "") if isinstance(payload, dict) else getattr(payload, field, ""))
    name_group = " ".join(filter(None, (value("name"), value("product_name"))))
    spec_group = value("spec")
    description_group = " ".join(filter(None, (value("product_desc"), value("product_desc_en"))))
    all_text = " ".join(filter(None, (name_group, spec_group, description_group)))

    aliases = split_rule_terms(rule.aliases)
    positives = split_rule_terms(rule.positive_keywords)
    spec_terms = split_rule_terms(rule.spec_keywords)
    negatives = split_rule_terms(rule.negative_keywords)
    excluded = _group_matches(all_text, negatives)
    if excluded:
        return {
            "score": 0.0,
            "conflict": True,
            "matched": [],
            "excluded": excluded,
            "reasons": ["分类知识排除词命中"],
        }

    matched: list[str] = []
    score = 0.0
    name_aliases = _group_matches(name_group, aliases)
    if name_aliases:
        score += 30.0
        matched.extend(name_aliases)
    elif _group_matches(description_group, aliases):
        score += 12.0
        matched.extend(_group_matches(description_group, aliases))

    name_positives = _group_matches(name_group, positives)
    spec_positives = _group_matches(spec_group, [*positives, *spec_terms])
    description_positives = _group_matches(description_group, positives)
    if name_positives:
        score += 25.0
        matched.extend(name_positives)
    if spec_positives:
        score += 25.0
        matched.extend(spec_positives)
    if description_positives:
        score += 15.0
        matched.extend(description_positives)

    matched = list(dict.fromkeys(matched))
    return {
        "score": min(70.0, score),
        "conflict": False,
        "matched": matched,
        "excluded": [],
        "reasons": ["分类知识正向匹配"] if score else [],
    }


def _template_for_category(category: MaterialCategory) -> dict[str, Any] | None:
    category_text = clean_text(category.name)
    for template in DEFAULT_CATEGORY_RULE_TEMPLATES:
        excluded = template.get("category_excludes", ())
        if any(_term_matches(category_text, term) for term in excluded):
            continue
        if any(_term_matches(category_text, selector) for selector in template["selectors"]):
            return template
    return None


def ensure_default_classification_rules(session: Session) -> int:
    existing = {
        clean_text(rule.category_prefix): rule
        for rule in session.scalars(select(MaterialCategoryClassificationRule)).all()
        if clean_text(rule.category_prefix)
    }
    created = 0
    for category in session.scalars(select(MaterialCategory).order_by(MaterialCategory.prefix)).all():
        template = _template_for_category(category)
        current = existing.get(category.prefix)
        if not template:
            if (
                current is not None
                and clean_text(current.source) == "系统默认"
                and current.active != 0
            ):
                current.active = 0
                current.version = max(1, int(current.version or 1)) + 1
            continue
        if current is not None:
            if clean_text(current.source) != "系统默认":
                continue
            changed = False
            for field in ("aliases", "positive_keywords", "negative_keywords", "spec_keywords"):
                canonical = "\n".join(split_rule_terms(template.get(field, "")))
                if canonical != clean_text(getattr(current, field, "")):
                    setattr(current, field, canonical)
                    changed = True
            if current.active != 1:
                current.active = 1
                changed = True
            if changed:
                current.version = max(1, int(current.version or 1)) + 1
            continue
        session.add(MaterialCategoryClassificationRule(
            category_prefix=category.prefix,
            aliases=template["aliases"],
            positive_keywords=template["positive_keywords"],
            negative_keywords=template["negative_keywords"],
            spec_keywords=template.get("spec_keywords", ""),
            source="系统默认",
        ))
        existing[category.prefix] = None
        created += 1
    session.flush()
    return created
