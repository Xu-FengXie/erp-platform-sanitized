from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.models import Material, MaterialBrand
from app.time_utils import network_beijing_now


BRAND_HEADER_ALIASES = {
    "code": {"代码", "品牌代码", "商品品牌代码"},
    "name": {"名称", "品牌名称", "商品品牌"},
    "remark": {"备注", "英文名称", "Brand"},
}
EMPTY_BRAND_ALIASES = {"", "无", "无品牌", "na", "n/a", "none"}
_BRAND_TRANSLATION_PLACEHOLDERS = {"", "*", "na", "n/a", "none", "无", "无品牌"}
_CJK_PATTERN = re.compile(r"[\u3400-\u9fff]")


def normalize_brand_key(value: Any) -> str:
    text = unicodedata.normalize("NFKC", clean_text(value)).casefold()
    return re.sub(r"[\s._/\\-]+", "", text)


def _usable_brand_key(value: Any) -> str:
    key = normalize_brand_key(value)
    return "" if key in _BRAND_TRANSLATION_PLACEHOLDERS else key


def _usable_english_brand(value: Any) -> str:
    text = clean_text(value)
    if not text or normalize_brand_key(text) in _BRAND_TRANSLATION_PLACEHOLDERS:
        return ""
    return "" if _CJK_PATTERN.search(text) else text


def _preferred_brand_translation(candidates: dict[str, Counter[str]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for source_key, counts in candidates.items():
        if not counts:
            continue
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))
        result[source_key] = ranked[0][0]
    return result


def build_brand_translation_memory(session: Session) -> dict[str, str]:
    """Build a cheap, deterministic brand -> English label index for read queries."""
    master_candidates: dict[str, Counter[str]] = defaultdict(Counter)
    for name, remark in session.execute(select(MaterialBrand.name, MaterialBrand.remark)):
        source_key = _usable_brand_key(name)
        target = _usable_english_brand(remark)
        if source_key and target:
            master_candidates[source_key][target] += 1

    history_candidates: dict[str, Counter[str]] = defaultdict(Counter)
    identity_candidates: dict[str, str] = {}
    rows = session.execute(
        select(Material.brand, Material.brand_en, func.count())
        .where(Material.brand != "")
        .group_by(Material.brand, Material.brand_en)
        .order_by(func.min(Material.id))
    )
    for brand, brand_en, votes in rows:
        source = clean_text(brand)
        source_key = _usable_brand_key(source)
        target = _usable_english_brand(brand_en)
        if source_key and target:
            history_candidates[source_key][target] += votes
        if source_key and not _CJK_PATTERN.search(source):
            identity_candidates.setdefault(source_key, source)

    memory = _preferred_brand_translation(history_candidates)
    memory.update(_preferred_brand_translation(master_candidates))
    memory.update(identity_candidates)
    return memory


def _find_header_row(sheet) -> tuple[int, dict[str, int]]:
    aliases = {
        field: {normalize_brand_key(alias) for alias in values}
        for field, values in BRAND_HEADER_ALIASES.items()
    }
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 1, 10), values_only=True),
        start=1,
    ):
        columns: dict[str, int] = {}
        for column_index, value in enumerate(row):
            normalized = normalize_brand_key(value)
            for field, names in aliases.items():
                if field not in columns and normalized in names:
                    columns[field] = column_index
        if {"code", "name", "remark"} <= columns.keys():
            return row_index, columns
    raise ValueError("物料品牌表缺少“代码、名称、备注”表头")


def refresh_material_brands(session: Session, path: Path) -> dict[str, Any]:
    source = Path(path)
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        sheet = workbook["Page1"] if "Page1" in workbook.sheetnames else workbook.worksheets[0]
        header_row, columns = _find_header_row(sheet)
        imported: list[MaterialBrand] = []
        codes: set[str] = set()
        names: set[str] = set()
        for source_row, values in enumerate(
            sheet.iter_rows(min_row=header_row + 1, values_only=True),
            start=header_row + 1,
        ):
            code = clean_text(values[columns["code"]] if columns["code"] < len(values) else "")
            name = clean_text(values[columns["name"]] if columns["name"] < len(values) else "")
            remark = clean_text(values[columns["remark"]] if columns["remark"] < len(values) else "")
            if not code and not name:
                continue
            if not code or not name:
                raise ValueError(f"物料品牌表第 {source_row} 行缺少代码或名称")
            code_key = normalize_brand_key(code)
            name_key = normalize_brand_key(name)
            if code_key in codes:
                raise ValueError(f"物料品牌表存在重复品牌代码：{code}")
            if name_key in names:
                raise ValueError(f"物料品牌表存在重复品牌名称：{name}")
            codes.add(code_key)
            names.add(name_key)
            imported.append(MaterialBrand(
                code=code,
                name=name,
                remark=remark,
                source_file=str(source),
                source_sheet=sheet.title,
                source_row=source_row,
                imported_at=network_beijing_now(),
            ))
        if not imported:
            raise ValueError("物料品牌表未读取到有效品牌数据")
        session.execute(delete(MaterialBrand))
        session.add_all(imported)
        session.flush()
        return {"brands": len(imported), "source_file": str(source), "sheet": sheet.title}
    finally:
        workbook.close()


def resolve_material_brand(
    session: Session,
    brand_name: Any,
    brand_remark: Any = "",
) -> MaterialBrand | None:
    name_key = normalize_brand_key(brand_name)
    remark_key = normalize_brand_key(brand_remark)
    if name_key in EMPTY_BRAND_ALIASES and remark_key in EMPTY_BRAND_ALIASES:
        name_key = normalize_brand_key("NA")
    rows = session.scalars(select(MaterialBrand).order_by(MaterialBrand.code)).all()
    by_name = [row for row in rows if normalize_brand_key(row.name) == name_key]
    if len(by_name) == 1:
        return by_name[0]
    candidate_keys = {key for key in (name_key, remark_key) if key and key not in EMPTY_BRAND_ALIASES}
    by_remark = [row for row in rows if normalize_brand_key(row.remark) in candidate_keys]
    if len(by_remark) == 1:
        return by_remark[0]
    return None


def resolve_material_brand_name(
    session: Session,
    brand_name: Any,
    min_similarity: float = 0.80,
    ambiguity_margin: float = 0.08,
) -> MaterialBrand | None:
    query = normalize_brand_key(brand_name)
    if not query or query in EMPTY_BRAND_ALIASES:
        return None
    rows = session.scalars(select(MaterialBrand).order_by(MaterialBrand.code)).all()
    exact = [row for row in rows if normalize_brand_key(row.name) == query]
    if len(exact) == 1:
        return exact[0]

    scored = sorted(
        (
            (SequenceMatcher(None, query, normalize_brand_key(row.name)).ratio(), row)
            for row in rows
            if normalize_brand_key(row.name)
        ),
        key=lambda item: (-item[0], item[1].code),
    )
    if not scored or scored[0][0] < min_similarity:
        return None
    second_score = scored[1][0] if len(scored) > 1 else 0.0
    if scored[0][0] - second_score < ambiguity_margin:
        return None
    return scored[0][1]
