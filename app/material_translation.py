from __future__ import annotations

from collections import Counter
from functools import lru_cache
import logging
import os
import re
from threading import Lock, Thread
from time import monotonic
from typing import Any, Callable, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Material


FIELD_PAIRS = (
    ("name", "product_name"),
    ("product_desc", "product_desc_en"),
    ("brand", "brand_en"),
)

_CJK_PATTERN = re.compile(r"[\u3400-\u9fff]")
_SPACE_PATTERN = re.compile(r"\s+")
_OFFLINE_TRANSLATION_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)
_LAST_MODEL_ERROR_AT = float("-inf")
_TRANSLATION_PREWARM_LOCK = Lock()
_TRANSLATION_PREWARM_STARTED = False
_SPECIAL_TRANSLATIONS = {
    "无": "None",
    "不适用": "N/A",
    "国产": "Domestic",
    "自制": "In-house",
}


def clean_value(value: Any) -> str:
    return "" if value is None else str(value).strip()


def source_key(value: Any) -> str:
    return _SPACE_PATTERN.sub(" ", clean_value(value)).casefold()


def contains_chinese(value: Any) -> bool:
    return bool(_CJK_PATTERN.search(clean_value(value)))


def valid_history_translation(source: str, target: str) -> bool:
    if not source or not target:
        return False
    if contains_chinese(source) and contains_chinese(target):
        return False
    return source_key(source) != source_key(target) or not contains_chinese(source)


def build_translation_memory(session: Session) -> dict[str, dict[str, str]]:
    counters: dict[str, dict[str, Counter[str]]] = {
        target_field: {} for _, target_field in FIELD_PAIRS
    }
    rows = session.execute(
        select(
            Material.name,
            Material.product_name,
            Material.product_desc,
            Material.product_desc_en,
            Material.brand,
            Material.brand_en,
        )
    ).all()
    for row in rows:
        values = row._mapping
        for source_field, target_field in FIELD_PAIRS:
            source = clean_value(values[source_field])
            target = clean_value(values[target_field])
            if not valid_history_translation(source, target):
                continue
            key = source_key(source)
            counters[target_field].setdefault(key, Counter())[target] += 1

    memory: dict[str, dict[str, str]] = {}
    for target_field, by_source in counters.items():
        memory[target_field] = {
            key: sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))[0][0]
            for key, counts in by_source.items()
        }
    return memory


def _translate_with_model(value: str) -> str:
    os.environ.setdefault("ARGOS_CHUNK_TYPE", "MINISBD")
    from argostranslate import translate

    # Argos logs raw input and translation hypotheses at INFO by default.
    logging.getLogger("argostranslate.utils").setLevel(logging.WARNING)
    return translate.translate(value, "zh", "en")


@lru_cache(maxsize=4096)
def _cached_model_translation(value: str) -> str:
    return clean_value(_translate_with_model(value))


def offline_translate(text: str) -> str:
    global _LAST_MODEL_ERROR_AT
    value = clean_value(text)
    if not value:
        return ""
    if not contains_chinese(value):
        return value
    if value in _SPECIAL_TRANSLATIONS:
        return _SPECIAL_TRANSLATIONS[value]

    with _OFFLINE_TRANSLATION_LOCK:
        try:
            result = _cached_model_translation(value)
        except Exception as error:
            now = monotonic()
            if now - _LAST_MODEL_ERROR_AT >= 60:
                _LAST_MODEL_ERROR_AT = now
                _LOGGER.warning("Offline zh-en translation unavailable: %s", type(error).__name__)
            return ""
    return result if result and not contains_chinese(result) else ""


def _prewarm_offline_translation() -> None:
    offline_translate("物料")


def start_offline_translation_warmup() -> bool:
    global _TRANSLATION_PREWARM_STARTED
    with _TRANSLATION_PREWARM_LOCK:
        if _TRANSLATION_PREWARM_STARTED:
            return False
        _TRANSLATION_PREWARM_STARTED = True
    Thread(
        target=_prewarm_offline_translation,
        name="material-translation-warmup",
        daemon=True,
    ).start()
    return True


def item_value(item: Any, field: str) -> str:
    if isinstance(item, Mapping):
        return clean_value(item.get(field, ""))
    return clean_value(getattr(item, field, ""))


def translate_material_items(
    session: Session,
    items: Iterable[Any],
    machine_translate: Callable[[str], str] = offline_translate,
) -> list[dict[str, Any]]:
    memory = build_translation_memory(session)
    results: list[dict[str, Any]] = []
    for item in items:
        result: dict[str, Any] = {"sources": {}}
        for source_field, target_field in FIELD_PAIRS:
            source = item_value(item, source_field)
            provided = item_value(item, target_field)
            if provided:
                translated = provided
                translation_source = "provided"
            elif not source:
                translated = ""
                translation_source = "empty"
            else:
                translated = memory[target_field].get(source_key(source), "")
                translation_source = "history" if translated else ""
                if not translated and not contains_chinese(source):
                    translated = source
                    translation_source = "original"
                if not translated:
                    translated = clean_value(machine_translate(source))
                    translation_source = "offline" if translated else "unavailable"
            result[target_field] = translated
            result["sources"][target_field] = translation_source
        results.append(result)
    return results
