"""Printable table nameplates with exact module/equipment paper dimensions."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import fitz


MM = 72 / 25.4
MODULE_SIZE_MM = (50, 30)
EQUIPMENT_SIZE_MM = (100, 60)
EQUIPMENT_COLUMNS_MM = (25, 24, 25, 24)
EQUIPMENT_MARGIN_MM = 1
EQUIPMENT_HORIZONTAL_PAD_MM = .8
EQUIPMENT_HEADER_RIGHT_PAD_MM = 1.25
EQUIPMENT_FONT_NAME = "DengXian"

_PROJECT_FONT_DIR = Path(__file__).resolve().parents[1] / "data" / "fonts"
_FONT_FILES = {
    "regular": _PROJECT_FONT_DIR / "label-deng-regular.ttf",
    "bold": _PROJECT_FONT_DIR / "label-deng-bold.ttf",
    "date": _PROJECT_FONT_DIR / "label-yahei-regular.ttf",
}
_FALLBACK_FONT_FILES = {
    "regular": Path(r"C:\Windows\Fonts\Deng.ttf"),
    "bold": Path(r"C:\Windows\Fonts\Dengb.ttf"),
    "date": Path(r"C:\Windows\Fonts\msyh.ttc"),
}


def _font_for(page: fitz.Page, cache: dict[str, tuple[str, fitz.Font]], *, bold: bool = False, date: bool = False) -> tuple[str, fitz.Font]:
    """Use the same Windows fonts as the source workbook when rendering PDF text."""
    variant = "date" if date else "bold" if bold else "regular"
    if variant in cache:
        return cache[variant]
    font_path = _FONT_FILES[variant]
    if not font_path.is_file():
        font_path = _FALLBACK_FONT_FILES[variant]
    if font_path.is_file():
        font_name = f"label_{variant}"
        page.insert_font(fontname=font_name, fontfile=str(font_path), set_simple=1)
        result = (font_name, fitz.Font(fontfile=str(font_path)))
        cache[variant] = result
        return result
    fallback = "hebo" if bold else "helv"
    result = (fallback, fitz.Font(fallback))
    cache[variant] = result
    return result


def _wrapped_lines(text: str, font: fitz.Font, size: float, width: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        combined = f"{line} {word}" if line else word
        if font.text_length(combined, fontsize=size) <= width:
            line = combined
            continue
        if line:
            lines.append(line)
            line = ""
        # Codes must remain complete even when they have no word boundaries.
        for char in word:
            if line and font.text_length(line + char, fontsize=size) > width:
                lines.append(line)
                line = ""
            line += char
    if line:
        lines.append(line)
    return lines


def _draw_text(
    page: fitz.Page, rect: fitz.Rect, text: str, *, label: str,
    preferred: float, minimum: float, bold: bool = False,
    alignment: str = "left", date: bool = False, white: bool = False,
    font_cache: dict[str, tuple[str, fitz.Font]] | None = None,
) -> None:
    fontname, font = _font_for(page, font_cache if font_cache is not None else {}, bold=bold, date=date)
    if any(not font.has_glyph(ord(char)) for char in text):
        raise ValueError(f"{label} 含有标签字体不支持的字符，请改用英文或常用符号")
    for step in range(math.ceil((preferred - minimum) * 10) + 1):
        size = max(minimum, round(preferred - step / 10, 1))
        lines = _wrapped_lines(text, font, size, rect.width)
        glyph_height = (font.ascender - font.descender) * size
        line_height = size * 1.18
        height = glyph_height + (len(lines) - 1) * line_height
        if height > rect.height:
            continue
        baseline = rect.y0 + (rect.height - height) / 2 + font.ascender * size
        for index, line in enumerate(lines):
            line_width = font.text_length(line, fontsize=size)
            if alignment == "center":
                x = rect.x0 + (rect.width - line_width) / 2
            elif alignment == "right":
                x = rect.x1 - line_width
            else:
                x = rect.x0
            page.insert_text((x, baseline + index * line_height), line, fontname=fontname,
                             fontsize=size, color=(1, 1, 1) if white else (0, 0, 0))
        return
    raise ValueError(f"{label} 内容过长，无法在所选尺寸的标签中清晰显示，请精简后重试")


@dataclass(frozen=True)
class EquipmentCell:
    text: str
    lines: tuple[str, ...]
    span: int = 1
    alignment: str = "left"
    right_text: str = ""


@dataclass(frozen=True)
class EquipmentRow:
    cells: tuple[EquipmentCell, ...]
    size: float
    height: float  # points
    inverse: bool = False

    @property
    def line_height(self) -> float:
        return self.size + 1


@lru_cache(maxsize=1)
def _equipment_font() -> fitz.Font:
    for path in (_FONT_FILES["bold"], _FALLBACK_FONT_FILES["bold"]):
        if path.is_file():
            return fitz.Font(fontfile=str(path))
    return fitz.Font("hebo")


def _equipment_lines(text: str, font: fitz.Font, size: float, width: float, *, identifier: bool = False) -> tuple[str, ...] | None:
    def fits(value: str) -> bool:
        return font.text_length(value, fontsize=size) <= width

    lines = []
    line = gap = ""
    for token in re.split(r"(\s+)|(?<=[,;])(?=[A-Za-z])", text):
        if not token:
            continue
        if token.isspace():
            gap = " "
            continue
        pieces = [token] if not identifier or fits(token) else re.split(r"(?<=-)(?=[A-Za-z0-9])", token)
        for part in pieces:
            if not fits(part):
                return None
            combined = line + gap + part if line else part
            if line and not fits(combined):
                lines.append(line)
                line = part
            else:
                line = combined
            gap = ""
    if line:
        lines.append(line)
    return tuple(lines)


def equipment_label_rows(fields: list[tuple[str, str]], values: dict[str, str],
                         company: str, origin: str, address: str) -> list[EquipmentRow]:
    """Lay out the same editable Word and preview rows in physical print units."""
    font = _equipment_font()

    def measure_row(cells: tuple[tuple[str, int, bool], ...], size: float, inverse: bool = False) -> EquipmentRow | None:
        measured = []
        column = 0
        for text, span, identifier in cells:
            width = sum(EQUIPMENT_COLUMNS_MM[column:column + span])
            lines = _equipment_lines(text, font, size, (width - 2 * EQUIPMENT_HORIZONTAL_PAD_MM - .45) * MM,
                                     identifier=identifier)
            if lines is None:
                return None
            measured.append(EquipmentCell(text, lines, span, "center" if inverse else "left"))
            column += span
        lines = max(1, *(len(cell.lines) for cell in measured))
        return EquipmentRow(tuple(measured), size, lines * (size + 1) + 1.5, inverse)

    header_width = (sum(EQUIPMENT_COLUMNS_MM) - EQUIPMENT_HORIZONTAL_PAD_MM - EQUIPMENT_HEADER_RIGHT_PAD_MM - 2) * MM
    header_size = next((size for size in (8, 7.5, 7, 6.5)
                        if font.text_length(company, fontsize=size) + font.text_length(origin, fontsize=size) <= header_width), None)
    if header_size is None:
        raise ValueError("公司名称和产地过长，无法在整机标签表头单行显示")
    header = EquipmentRow((EquipmentCell(company, (company,), 4, right_text=origin),), header_size, header_size + 2.5, True)
    footer = measure_row(((address, 4, False),), 7, True)
    if footer is None:
        raise ValueError("公司地址过长，无法在整机标签中清晰显示")

    body_cells = []
    pending: tuple[str, str, bool] | None = None

    def single(label: str, value: str, identifier: bool) -> tuple[tuple[str, int, bool], ...]:
        return ((label, 1, False), (value, 3, identifier))

    for key, label in fields:
        identifier = key in {"serial_no", "model", "electrical_diagram"}
        value = values[key]
        if key == "product":
            if pending:
                body_cells.append(single(*pending))
                pending = None
            body_cells.append(single(label, value, False))
        elif pending:
            other_label, other_value, other_identifier = pending
            body_cells.append(((other_label, 1, False), (other_value, 1, other_identifier),
                               (label, 1, False), (value, 1, identifier)))
            pending = None
        else:
            pending = (label, value, identifier)
    if pending:
        body_cells.append(single(*pending))

    # Leave room for Word's closing paragraph and renderer/printer rounding.
    max_height = (EQUIPMENT_SIZE_MM[1] - 2 * EQUIPMENT_MARGIN_MM - 1.8) * MM
    for size in (8.5, 8, 7.5, 7):
        body: list[EquipmentRow] = []
        for cells in body_cells:
            row = measure_row(cells, size)
            if row is None:
                break
            body.append(row)
        else:
            free = max_height - header.height - footer.height - sum(row.height for row in body)
            if free >= 0:
                extra = free / len(body) if body else 0
                return [header, *(EquipmentRow(row.cells, row.size, row.height + extra) for row in body), footer]
    raise ValueError("标签内容过长，无法在100×60mm的整机标签中清晰显示，请精简科目或内容后重试")


def _render_equipment_preview(page: fitz.Page, rows: list[EquipmentRow]) -> None:
    fontname, font = _font_for(page, {}, bold=True)
    left = y = EQUIPMENT_MARGIN_MM * MM
    for row in rows:
        bottom = y + row.height
        column = 0
        x = left
        for cell in row.cells:
            right = x + sum(EQUIPMENT_COLUMNS_MM[column:column + cell.span]) * MM
            ink = (1, 1, 1) if row.inverse else (0, 0, 0)
            page.draw_rect(fitz.Rect(x, y, right, bottom), width=.5, color=(0, 0, 0),
                           fill=(0, 0, 0) if row.inverse else None)
            pad = EQUIPMENT_HORIZONTAL_PAD_MM * MM
            advance = (len(cell.lines) - 1) * row.line_height
            baseline = (y + bottom + (font.ascender + font.descender) * row.size - advance) / 2
            for index, line in enumerate(cell.lines):
                width = font.text_length(line, fontsize=row.size)
                x_pos = {"right": right - pad - width, "center": (x + right - width) / 2}.get(cell.alignment, x + pad)
                page.insert_text((x_pos, baseline + index * row.line_height), line, fontname=fontname,
                                 fontsize=row.size, color=ink)
            if cell.right_text:
                width = font.text_length(cell.right_text, fontsize=row.size)
                page.insert_text((right - EQUIPMENT_HEADER_RIGHT_PAD_MM * MM - width, baseline), cell.right_text,
                                 fontname=fontname, fontsize=row.size, color=ink)
            column += cell.span
            x = right
        y = bottom


def render_label_pdf(kind: str, fields: list[tuple[str, str]], values: dict[str, str], company: str, origin: str, address: str) -> bytes:
    module = kind == "module"
    width_mm, paper_height_mm = MODULE_SIZE_MM if module else EQUIPMENT_SIZE_MM
    with fitz.open() as document:
        page = document.new_page(width=width_mm * MM, height=paper_height_mm * MM)
        if not module:
            _render_equipment_preview(page, equipment_label_rows(fields, values, company, origin, address))
            document.set_metadata({"title": "Equipment Label - 100 x 60 mm", "author": company})
            document.xref_set_key(document.pdf_catalog(), "ViewerPreferences", "<< /PrintScaling /None >>")
            return document.tobytes(garbage=4, deflate=True)
        font_cache: dict[str, tuple[str, fitz.Font]] = {}
        margin = MM
        x0, x1 = margin, (width_mm - 1) * MM
        y = margin
        header_bottom = y + 5.5 * MM
        header = fitz.Rect(x0, y, x1, header_bottom)
        page.draw_rect(header, width=.35, color=(0, 0, 0), fill=(0, 0, 0))
        divider = x0 + (width_mm - 2) * MM / 2
        # Source workbook: A1 is left aligned, B1 is right aligned, both bold
        # white on black in one row.
        _draw_text(page, fitz.Rect(x0 + 1.2, y + .4, divider - 1.2, header_bottom - .4), company,
                   label="公司名称", preferred=5.1, minimum=2.4,
                   bold=True, alignment="left", white=True, font_cache=font_cache)
        _draw_text(page, fitz.Rect(divider + 1.2, y + .4, x1 - 1.2, header_bottom - .4), origin,
                   label="产地", preferred=4.3, minimum=3.0,
                   bold=True, alignment="right", white=True, font_cache=font_cache)
        y = header_bottom
        heights = {"serial_no": 4, "manufacture_date": 3.5, "product": 7, "model": 4}
        for key, label in fields:
            height_mm = heights[key]
            bottom = y + height_mm * MM
            page.draw_line((x0, bottom), (x1, bottom), width=.35, color=(0, 0, 0))
            _draw_text(page, fitz.Rect(x0 + 1.8, y + .5, divider - 1.5, bottom - .5), label,
                       label=label, preferred=5.1, minimum=3.8,
                       bold=True, alignment="left", font_cache=font_cache)
            _draw_text(page, fitz.Rect(divider + 2, y + .5, x1 - 2, bottom - .5), values[key],
                       label=label, preferred=6.3 if key == "serial_no" else 6.0,
                       minimum=3.8, bold=key != "manufacture_date",
                       date=key == "manufacture_date", alignment="left", font_cache=font_cache)
            y = bottom
        page.draw_line((divider, header_bottom), (divider, y), width=.35, color=(0, 0, 0))
        footer_bottom = (paper_height_mm - 1) * MM
        page.draw_rect(fitz.Rect(x0, y, x1, footer_bottom), width=.35, color=(0, 0, 0), fill=(0, 0, 0))
        _draw_text(page, fitz.Rect(x0 + 2, y + .6, x1 - 2, footer_bottom - .6), address,
                   label="公司地址", preferred=4.0, minimum=2.6,
                   bold=True, alignment="center", white=True, font_cache=font_cache)
        page.draw_rect(fitz.Rect(x0, margin, x1, footer_bottom), width=.35, color=(0, 0, 0))
        document.set_metadata({"title": "Module Label - 50 x 30 mm", "author": company,
                               "subject": "One page per label; print at actual size (100%)."})
        # The viewer preference helps compatible print dialogs avoid scaling.
        document.xref_set_key(document.pdf_catalog(), "ViewerPreferences", "<< /PrintScaling /None >>")
        return document.tobytes(garbage=4, deflate=True)


def combine_label_pdfs(documents: list[bytes]) -> bytes:
    with fitz.open() as combined:
        for content in documents:
            with fitz.open(stream=content, filetype="pdf") as source:
                combined.insert_pdf(source)
        combined.set_metadata({"title": "Equipment Labels"})
        combined.xref_set_key(combined.pdf_catalog(), "ViewerPreferences", "<< /PrintScaling /None >>")
        return combined.tobytes(garbage=4, deflate=True)


def label_preview_png(content: bytes) -> bytes:
    with fitz.open(stream=content, filetype="pdf") as document:
        return document[0].get_pixmap(dpi=216).tobytes("png")
