"""Editable equipment nameplates following the supplied Word table layout."""
from __future__ import annotations

from io import BytesIO

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.table import _Cell
from app.production_label_pdf import (
    EQUIPMENT_COLUMNS_MM, EQUIPMENT_FONT_NAME, EQUIPMENT_HORIZONTAL_PAD_MM,
    EQUIPMENT_HEADER_RIGHT_PAD_MM, EQUIPMENT_MARGIN_MM, EQUIPMENT_SIZE_MM,
    EquipmentCell, EquipmentRow, equipment_label_rows,
)


DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _set_cell(cell: _Cell, layout: EquipmentCell, row: EquipmentRow) -> None:
    cell.text = f"{layout.text}\t{layout.right_text}" if layout.right_text else "\n".join(layout.lines)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    properties = cell._tc.get_or_add_tcPr()
    margins = OxmlElement("w:tcMar")
    pad = Mm(EQUIPMENT_HORIZONTAL_PAD_MM).twips
    for side, width in (("top", 0), ("bottom", 0), ("left", pad), ("right", pad)):
        margin = OxmlElement(f"w:{side}")
        margin.set(qn("w:w"), str(width))
        margin.set(qn("w:type"), "dxa")
        margins.append(margin)
    properties.append(margins)
    if row.inverse:
        shading = OxmlElement("w:shd")
        shading.set(qn("w:fill"), "000000")
        properties.append(shading)
    paragraph = cell.paragraphs[0]
    paragraph.alignment = {"right": WD_ALIGN_PARAGRAPH.RIGHT, "center": WD_ALIGN_PARAGRAPH.CENTER}.get(
        layout.alignment, WD_ALIGN_PARAGRAPH.LEFT)
    if layout.right_text:
        width = sum(EQUIPMENT_COLUMNS_MM) - EQUIPMENT_HORIZONTAL_PAD_MM - EQUIPMENT_HEADER_RIGHT_PAD_MM
        paragraph.paragraph_format.tab_stops.add_tab_stop(Mm(width), WD_TAB_ALIGNMENT.RIGHT)
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = Pt(row.line_height)
    paragraph.paragraph_format.keep_together = True
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.widow_control = False
    snap = OxmlElement("w:snapToGrid")
    snap.set(qn("w:val"), "0")
    paragraph._p.get_or_add_pPr().append(snap)
    run = paragraph.runs[0] if paragraph.runs else paragraph.add_run()
    run.font.name = EQUIPMENT_FONT_NAME
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "\u7b49\u7ebf")
    run.font.size = Pt(row.size)
    run.font.bold = True
    run.font.color.rgb = RGBColor.from_string("FFFFFF" if row.inverse else "000000")


def render_equipment_label_docx(fields: list[tuple[str, str]], values: dict[str, str],
                                company: str, origin: str, address: str) -> bytes:
    layout = equipment_label_rows(fields, values, company, origin, address)
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = map(Mm, EQUIPMENT_SIZE_MM)
    section.top_margin = section.bottom_margin = section.left_margin = section.right_margin = Mm(EQUIPMENT_MARGIN_MM)
    section.header_distance = section.footer_distance = Mm(0)
    normal = document.styles["Normal"]
    normal.font.name, normal.font.size = EQUIPMENT_FONT_NAME, Pt(layout[1].size)
    normal.paragraph_format.space_after = Pt(0)
    table = document.add_table(rows=len(layout), cols=len(EQUIPMENT_COLUMNS_MM))
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for column, width in zip(table.columns, EQUIPMENT_COLUMNS_MM):
        column.width = Mm(width)
    properties = table._tbl.tblPr
    properties.find(qn("w:tblW")).set(qn("w:w"), str(Mm(sum(EQUIPMENT_COLUMNS_MM)).twips))
    properties.find(qn("w:tblW")).set(qn("w:type"), "dxa")
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{side}")
        for key, value in (("val", "single"), ("sz", "4"), ("color", "000000")):
            border.set(qn(f"w:{key}"), value)
        borders.append(border)
    properties.append(borders)
    for row, measured in zip(table.rows, layout):
        row.height, row.height_rule = Pt(measured.height - .5), WD_ROW_HEIGHT_RULE.AT_LEAST
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for cell, width in zip(row.cells, EQUIPMENT_COLUMNS_MM):
            cell.width = Mm(width)
        column = 0
        for item in measured.cells:
            cell = row.cells[column]
            if item.span > 1:
                cell = cell.merge(row.cells[column + item.span - 1])
            _set_cell(cell, item, measured)
            column += item.span
    table.rows[-1].cells[0].paragraphs[0].paragraph_format.keep_with_next = False
    trailing = document.add_paragraph()
    trailing.paragraph_format.space_before = trailing.paragraph_format.space_after = Pt(0)
    trailing.paragraph_format.line_spacing = Pt(1)
    trailing.add_run().font.size = Pt(1)
    document.core_properties.title = "Equipment Label 100 x 60 mm"
    document.core_properties.author = company
    document.core_properties.subject = "Editable equipment nameplate; print at actual size (100%)."
    output = BytesIO()
    document.save(output)
    return output.getvalue()
