"""Shared parsing and matching helpers for server-side table filters."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.coding import clean_text


def parse_column_filters(value: str | Mapping[str, Any] | None, allowed: set[str] | None = None) -> dict[str, list[str]]:
    if not value:
        return {}
    if isinstance(value, Mapping):
        raw = value
    else:
        try:
            raw = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("表头筛选条件格式错误") from exc
    if not isinstance(raw, Mapping):
        raise ValueError("表头筛选条件格式错误")
    result: dict[str, list[str]] = {}
    for field, values in raw.items():
        field = clean_text(field)
        if allowed is not None and field not in allowed:
            raise ValueError(f"不支持筛选列：{field}")
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            raise ValueError(f"筛选列 {field} 的选项格式错误")
        result[field] = list(dict.fromkeys(clean_text(item) for item in values))
    return result


def row_filter_candidates(row: Mapping[str, Any], field: str) -> list[str]:
    aliases = {
        "work_order_no": "work_order_nos",
        "project_name": "project_names",
        "issue_no": "issue_nos",
    }
    raw = row.get(aliases.get(field, field), row.get(field, ""))
    if isinstance(raw, (list, tuple, set)):
        return [clean_text(item) for item in raw]
    condition = row.get("material_condition")
    if field not in row and isinstance(condition, Mapping):
        raw = condition.get(field, "")
    return [clean_text(raw)]


def row_matches_column_filters(row: Mapping[str, Any], filters: Mapping[str, Sequence[str]]) -> bool:
    return all(
        any(clean_text(value) in row_filter_candidates(row, field) for value in values)
        for field, values in filters.items()
    )


def column_filter_values(rows: Sequence[Mapping[str, Any]], field: str) -> list[str]:
    values = {candidate for row in rows for candidate in row_filter_candidates(row, field)}
    return sorted(values, key=lambda value: value.casefold())


def filter_table_rows(
    rows: list[dict[str, Any]], filters: Mapping[str, Sequence[str]],
    sort_field: str = "", sort_direction: str = "",
) -> list[dict[str, Any]]:
    result = [row for row in rows if row_matches_column_filters(row, filters)]
    if not sort_field:
        return result
    if sort_direction not in {"asc", "desc"}:
        raise ValueError("排序方向必须为 asc 或 desc")

    def sort_key(row: Mapping[str, Any]) -> tuple:
        text = "、".join(row_filter_candidates(row, sort_field))
        try:
            number = Decimal(text.replace(",", ""))
            if number.is_finite():
                return (0, number)
        except InvalidOperation:
            pass
        return (1, tuple((0, int(part)) if part.isdigit() else (1, part.casefold())
                         for part in re.split(r"(\d+)", text)))

    populated = [row for row in result if any(row_filter_candidates(row, sort_field))]
    empty = [row for row in result if not any(row_filter_candidates(row, sort_field))]
    return sorted(populated, key=sort_key, reverse=sort_direction == "desc") + empty


def table_page(
    rows: list[dict[str, Any]], *, allowed: set[str], column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    page: int = 1, page_size: int = 100, max_page_size: int = 500,
) -> dict[str, Any]:
    filters = parse_column_filters(column_filters, allowed)
    if sort_field and sort_field not in allowed:
        raise ValueError(f"不支持排序列：{sort_field}")
    if option_column:
        if option_column not in allowed:
            raise ValueError(f"不支持筛选列：{option_column}")
        filters.pop(option_column, None)
    result = filter_table_rows(rows, filters, sort_field, sort_direction)
    if option_column:
        return {"column": option_column, "values": column_filter_values(result, option_column), "matched_rows": len(result)}
    total = len(result)
    size = min(max(int(page_size or 1), 1), max_page_size)
    pages = max(1, (total + size - 1) // size)
    current = min(max(int(page or 1), 1), pages)
    start = (current - 1) * size
    return {"rows": result[start:start + size], "total": total, "page": current, "pages": pages, "page_size": size}
