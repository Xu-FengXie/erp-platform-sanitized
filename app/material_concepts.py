from __future__ import annotations

import re
from typing import Iterable

from app.coding import clean_text, normalize


MATERIAL_COMPONENT_CONCEPT_KEYWORDS = {
    "storage_drive": (
        "硬盘", "固态盘", "hard disk", "harddisk", "hard drive", "harddrive",
        "solid state drive", "ssd", "hdd",
    ),
    "memory_ram": (
        "内存条", "内存模块", "内存卡", "memory module", "memory stick", "ram stick", "ram",
    ),
    "motherboard": ("主板", "motherboard", "mainboard"),
    "graphics_card": ("显卡", "graphics card", "video card", "gpu"),
    "power_supply": ("电源供应器", "电脑电源", "计算机电源", "power supply", "psu"),
    "cpu": ("中央处理器", "central processing unit", "cpu"),
    "cooling": ("电脑散热模块", "散热器", "cpu cooler", "heat sink", "heatsink"),
    "optical_drive": ("光驱", "optical drive", "dvd drive", "blu ray drive"),
    "network_card": ("网卡", "network card", "network interface card", "ethernet adapter", "nic"),
    "expansion_card": (
        "扩展卡", "串口卡", "raid卡", "raid 卡", "expansion card", "serial card",
        "raid controller", "raid controller card",
    ),
}

MATERIAL_COMPONENT_COMPATIBLE_CONCEPTS = {
    frozenset(("network_card", "expansion_card")),
}


def _ascii_words(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", clean_text(value).casefold()).strip()


_COMPILED_CONCEPT_KEYWORDS = {
    concept: tuple(
        (keyword.isascii(), _ascii_words(keyword) if keyword.isascii() else normalize(keyword))
        for keyword in keywords
    )
    for concept, keywords in MATERIAL_COMPONENT_CONCEPT_KEYWORDS.items()
}


def semantic_keyword_matches(text: str, keyword: str) -> bool:
    source = clean_text(text).casefold()
    keyword = clean_text(keyword).casefold()
    if not source or not keyword:
        return False
    if keyword.isascii():
        source_words = _ascii_words(source)
        keyword_words = _ascii_words(keyword)
        return bool(keyword_words) and f" {keyword_words} " in f" {source_words} "
    return normalize(keyword) in normalize(source)


def material_component_concepts_from_text(text: str) -> set[str]:
    source = clean_text(text)
    if not source:
        return set()
    source_words = f" {_ascii_words(source)} "
    source_normalized = normalize(source)
    return {
        concept
        for concept, keywords in _COMPILED_CONCEPT_KEYWORDS.items()
        if any(
            (f" {keyword} " in source_words) if is_ascii else (keyword in source_normalized)
            for is_ascii, keyword in keywords
        )
    }


def material_concepts_from_fields(
    primary_fields: Iterable[str],
    secondary_fields: Iterable[str] = (),
) -> set[str]:
    primary = " ".join(clean_text(value) for value in primary_fields if clean_text(value))
    concepts = material_component_concepts_from_text(primary)
    if concepts:
        return concepts
    secondary = " ".join(clean_text(value) for value in secondary_fields if clean_text(value))
    return material_component_concepts_from_text(secondary)


def material_concept_sets_compatible(left: set[str], right: set[str]) -> bool:
    if not left or not right:
        return True
    if left & right:
        return True
    return any(
        frozenset((left_concept, right_concept)) in MATERIAL_COMPONENT_COMPATIBLE_CONCEPTS
        for left_concept in left
        for right_concept in right
    )
