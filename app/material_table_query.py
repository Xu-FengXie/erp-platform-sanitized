"""SQLite table queries over the pre-enrichment /api/materials payload."""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any

from sqlalchemy import Select, false, func, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.models import Material
from app.table_filters import parse_column_filters


_ALLOWED_COLUMNS = set(Material.__table__.columns.keys()) | {"material_condition", "review_status"}
# Only fields whose legacy table candidates come directly from Material are safe.
_RAW_COLUMNS = {
    "id", "code", "name", "full_name", "spec", "drawing_no", "brand", "brand_en",
    "product_desc", "product_name", "product_desc_en", "account_code", "material_attr",
    "unit_group", "unit", "material_status", "review_status", "review_note",
    "is_auxiliary", "auxiliary_usage", "category_prefix", "category_full_name",
    "serial_number", "serial_width", "source_row",
}
_CLEANED_IN_PAYLOAD = {"brand_en", "drawing_no"}
_DIGIT_CHUNKS = re.compile(r"(\d+)")


def _candidate(field: str):
    value = func.pmc_material_clean(Material.__table__.c[field])
    return func.pmc_material_clean(value) if field in _CLEANED_IN_PAYLOAD else value


def _sort_key(text: str) -> tuple:
    # Keep in sync with table_filters.filter_table_rows; REAL loses Decimal precision.
    try:
        number = Decimal(text.replace(",", ""))
        if number.is_finite():
            return (0, number)
    except InvalidOperation:
        pass
    return (1, tuple((0, int(part)) if part.isdigit() else (1, part.casefold())
                     for part in _DIGIT_CHUNKS.split(text)))


class _SqlSort:
    def __init__(self, connection: sqlite3.Connection):
        self.key = lru_cache(maxsize=16384)(_sort_key)
        self.needs_fallback = False
        connection.create_function("pmc_material_sort_candidate", 1, self.prepare, deterministic=True)
        connection.create_collation("pmc_material_natural", self.compare)

    def prepare(self, value: str) -> str:
        if value:
            try:
                self.key(value)
            except ValueError:
                # The legacy key can reject digit-like chunks such as superscripts.
                self.needs_fallback = True
                return ""
        return value

    def compare(self, left: str, right: str) -> int:
        left_key, right_key = self.key(left), self.key(right)
        return (left_key > right_key) - (left_key < right_key)


def _options(session: Session, filtered: Select, field: str, order, sorted_rows: bool) -> dict[str, Any]:
    value = _candidate(field)
    if sorted_rows:
        ranked = filtered.with_only_columns(
            value.label("value"), func.row_number().over(order_by=order).label("position"),
        ).subquery()
        statement = select(ranked.c.value, func.count()).group_by(ranked.c.value).order_by(func.min(ranked.c.position))
    else:
        statement = filtered.with_only_columns(value, func.count()).group_by(value).order_by(func.min(Material.code))
    counts = session.execute(statement).all()
    # Match the legacy set's insertion order before its stable casefold sort.
    return {"column": field, "values": sorted({value for value, _ in counts}, key=str.casefold),
            "matched_rows": sum(count for _, count in counts)}


def query_material_table(
    session: Session,
    base_stmt: Select[tuple[Material]],
    *,
    column_filters: str | Mapping[str, Any] | None = "",
    sort_field: str = "",
    sort_direction: str = "",
    option_column: str = "",
    page: int | None = None,
    page_size: int = 50,
) -> dict[str, Any] | None:
    """Use the route's unpaginated select(Material); leave its WHERE clauses intact.

    Return table_page metadata with Material objects, or an option response.
    None delegates to the existing route path; ValueError is an HTTP 400.
    """
    if page is None and not option_column:
        return None
    filters = parse_column_filters(column_filters, _ALLOWED_COLUMNS)
    if sort_field and sort_field not in _ALLOWED_COLUMNS:
        raise ValueError(f"不支持排序列：{sort_field}")
    if option_column and option_column not in _ALLOWED_COLUMNS:
        raise ValueError(f"不支持筛选列：{option_column}")
    if sort_field and sort_direction not in {"asc", "desc"}:
        raise ValueError("排序方向必须为 asc 或 desc")

    fields = set(filters) | {field for field in (sort_field, option_column) if field}
    if not fields <= _RAW_COLUMNS or session.get_bind(mapper=Material).dialect.name != "sqlite":
        return None
    connection = session.connection(bind_arguments={"mapper": Material}).connection.driver_connection
    if not isinstance(connection, sqlite3.Connection) or sqlite3.sqlite_version_info < (3, 38, 0):
        return None
    connection.create_function("pmc_material_clean", 1, clean_text, deterministic=True)

    filtered = base_stmt.order_by(None)
    for field, selected in filters.items():
        if field == option_column:
            continue
        if not selected:
            filtered = filtered.where(false())
            break
        # One bind per column, including large cross-page selections.
        selected_values = func.json_each(json.dumps([clean_text(value) for value in selected])).table_valued("value")
        filtered = filtered.where(_candidate(field).in_(select(selected_values.c.value)))

    sql_sort = _SqlSort(connection) if sort_field else None
    try:
        order = (Material.code.asc(),)
        if sql_sort is not None:
            candidate = _candidate(sort_field)
            natural = func.pmc_material_sort_candidate(candidate).collate("pmc_material_natural")
            order = (candidate == "", natural.desc() if sort_direction == "desc" else natural.asc(), *order)
        if option_column:
            result = _options(session, filtered, option_column, order, bool(sort_field))
        else:
            ids = filtered.with_only_columns(Material.id)
            total = session.scalar(select(func.count()).select_from(ids.subquery())) or 0
            size = min(max(int(page_size or 1), 1), 200)
            pages = max(1, (total + size - 1) // size)
            current = min(max(int(page or 1), 1), pages)
            rows = []
            if total:
                statement = filtered.order_by(*order).limit(size).offset((current - 1) * size)
                rows = session.scalars(statement).all()
            result = {"rows": rows, "total": total, "page": current, "pages": pages, "page_size": size}
        return None if sql_sort is not None and sql_sort.needs_fallback else result
    finally:
        if sql_sort is not None:
            sql_sort.key.cache_clear()
