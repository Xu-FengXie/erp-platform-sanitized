from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable


USED_UP_TEXT = "已用完"
INACTIVE_MATERIAL_STATUSES = frozenset({"已禁用", "禁用", "停用", "未使用", "未启用"})
RESERVED_OTHER_RE = re.compile(r"^9+$")
PREFIX_RE = re.compile(r"1(?:\.[A-Z]{3}|\.\d{1,3})+|^1$")
BOUNDARY_EMPTY_RE = re.compile(
    r"^[\s\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff\x00]+"
    r"|[\s\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff\x00]+$"
)
INVISIBLE_TEXT_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b-\u200f\u2060\ufeff]"
)
QUOTED_EMPTY_RE = re.compile(r"^(?:\"\"|''|“”|‘’)$")


def clean_text(value: object) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = INVISIBLE_TEXT_RE.sub("", text)
    # Excel cells can contain spaces or tabs immediately before/after a line
    # break. Trim each logical line while keeping intentional line breaks and
    # ordinary spaces inside a line intact.
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = BOUNDARY_EMPTY_RE.sub("", text)
    if QUOTED_EMPTY_RE.fullmatch(text):
        return ""
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def normalize(value: object) -> str:
    return re.sub(r"\s+", "", clean_text(value)).casefold()


def material_status_is_inactive(value: object) -> bool:
    return clean_text(value) in INACTIVE_MATERIAL_STATUSES


def code_parts(code: str) -> list[str]:
    return [part for part in clean_text(code).split(".") if part]


def parent_prefix(code: str) -> str:
    parts = code_parts(code)
    return ".".join(parts[:-1]) if len(parts) > 1 else ""


def last_segment(code: str) -> str:
    parts = code_parts(code)
    return parts[-1] if parts else ""


def code_level(code: str) -> int:
    return len(code_parts(code))


def is_material_code(code: str) -> bool:
    segment = last_segment(code)
    return segment.isdigit() and len(segment) >= 3 and bool(parent_prefix(code))


def serial_number(code: str) -> int:
    segment = last_segment(code)
    return int(segment) if segment.isdigit() else 0


def serial_width(code: str) -> int:
    segment = last_segment(code)
    return len(segment) if segment.isdigit() else 3


def category_name_from_full_name(full_name: str, fallback: str = "") -> str:
    if full_name:
        return clean_text(full_name).split("_")[-1]
    return clean_text(fallback)


def display_name_from_classification_cell(value: object) -> tuple[str, str]:
    text = clean_text(value)
    if not text:
        return "", ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    prefix = ""
    for line in lines:
        matches = PREFIX_RE.findall(line)
        if matches:
            prefix = matches[-1].strip()
    name = ""
    for line in lines:
        if line == prefix or PREFIX_RE.fullmatch(line):
            continue
        if not re.fullmatch(r"[A-Z]{2,5}", line.strip(), flags=re.I):
            name = line
            break
    if not name and lines:
        name = lines[0]
    return prefix, name


@dataclass
class CodeSuggestion:
    code: str
    status: str
    note: str


def material_serial_profile(serials: Iterable[tuple[int, int]]) -> tuple[int, int]:
    values = [(serial, width) for serial, width in serials if serial >= 0 and width >= 3]
    if not values:
        return 3, 0

    width_counts = Counter(width for _, width in values)
    width = max(
        width_counts,
        key=lambda item: (width_counts[item], item == 3, -abs(item - 3), -item),
    )
    max_serial = max(serial for serial, item_width in values if item_width == width)
    return width, max_serial


def next_material_code(prefix: str, serials: Iterable[tuple[int, int]]) -> CodeSuggestion:
    values = [(serial, width) for serial, width in serials if serial >= 0 and width >= 3]
    if not prefix:
        return CodeSuggestion("", "错误", "缺少分类前缀")
    if not values:
        return CodeSuggestion(f"{prefix}.001", "可用", "该分类暂无物料，从 001 开始")
    widths = sorted({width for _, width in values})
    if len(widths) > 1:
        width_text = "、".join(f"{width}位" for width in widths)
        return CodeSuggestion(
            "",
            "需维护",
            f"同一上级分类 {prefix} 存在 {width_text} 流水号混用，请先维护异常数据",
        )
    width, max_serial = material_serial_profile(values)
    next_value = max_serial + 1
    if next_value >= 10**width:
        return CodeSuggestion(USED_UP_TEXT, "已用完", f"{width} 位物料流水号已满")
    return CodeSuggestion(f"{prefix}.{str(next_value).zfill(width)}", "可用", f"按当前最大流水 {max_serial} 递增")


def next_category_code(
    parent: str,
    child_prefixes: Iterable[str],
    peer_child_prefixes: Iterable[str] = (),
) -> CodeSuggestion:
    children = [clean_text(prefix) for prefix in child_prefixes if parent_prefix(clean_text(prefix)) == parent]
    segments = [last_segment(prefix) for prefix in children]
    numeric_segments = [seg for seg in segments if seg.isdigit()]
    peer_segments = [
        last_segment(prefix)
        for prefix in peer_child_prefixes
        if last_segment(prefix).isdigit()
    ]
    if not parent:
        return CodeSuggestion("", "错误", "缺少上级分类")
    peer_width = max((len(seg) for seg in peer_segments), default=1)
    if not segments:
        first_segment = str(1).zfill(peer_width)
        return CodeSuggestion(f"{parent}.{first_segment}", "可用", "该父级暂无子分类，按同级位数生成")
    if len(numeric_segments) != len(segments):
        return CodeSuggestion("", "需人工判断", "子分类编码包含非数字段")

    width = max(max(len(seg) for seg in numeric_segments), peer_width)
    used = {int(seg) for seg in numeric_segments}

    if width == 1:
        if all(str(value) in numeric_segments for value in range(1, 10)):
            return CodeSuggestion(USED_UP_TEXT, "已用完", "单位数 1-9 已全部占用")
        for value in range(1, 10):
            if value not in used:
                return CodeSuggestion(f"{parent}.{value}", "可用", "单位数仍有空位")
        return CodeSuggestion(USED_UP_TEXT, "已用完", "单位数编码已满")

    max_regular = max((int(seg) for seg in numeric_segments if not RESERVED_OTHER_RE.fullmatch(seg)), default=0)
    limit = 10**width - 1
    next_value = max_regular + 1
    while next_value in used and next_value < limit:
        next_value += 1
    if next_value >= limit:
        return CodeSuggestion(USED_UP_TEXT, "已用完", f"{width} 位分类编码已满或只剩保留号")
    return CodeSuggestion(f"{parent}.{str(next_value).zfill(width)}", "可用", f"跳过 9/99 等其它类保留号")


def summarize_code_pattern(code: str) -> str:
    parts = code_parts(code)
    pattern_parts: list[str] = []
    for part in parts:
        if part.isdigit():
            pattern_parts.append("9" * len(part))
        elif part.isalpha():
            pattern_parts.append("AAA")
        else:
            pattern_parts.append(part)
    return ".".join(pattern_parts)
