"""Production nameplates: approved Excel layout plus order/master-data values."""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
import posixpath
import re
from typing import Any
import unicodedata
import zipfile

from lxml import etree as ET
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.material_translation import contains_chinese, offline_translate
from app.models import BomHeader, Material, ProductionLabelBomProfile, ProductionLabelProfile, ProductionOrder
from app.production_label_docx import DOCX_MEDIA_TYPE, render_equipment_label_docx
from app.production_label_pdf import combine_label_pdfs, render_label_pdf


TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "data/templates/设备标签标准模板.xlsx"
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
SHEET_NAMES = {"module": "普通模块标签", "equipment": "整机设备标签"}
ENGLISH_SHEETS = {"module": "Module Label", "equipment": "Equipment Label"}
FIELD_LABELS = {
    "serial_no": "SN code", "manufacture_date": "Mfg. Date", "product": "Product", "model": "Model",
    "phases_wires": "Number of Phases/Wires", "rated_voltage": "Rated Voltage",
    "frequency": "Frequency", "ocpd_rating": "OCPD Amp Rating", "full_load_current": "Full-load Current",
    "largest_load_current": "Ampere Rating of Largest Motor or Load",
    "short_circuit_rating": "Short-circuit current rating", "mass": "Mass",
    "electrical_diagram": "Electrical diagram number",
}
ELECTRICAL_FIELDS = tuple(list(FIELD_LABELS)[4:])
CORE_FIELDS = ("serial_no", "manufacture_date", "product", "model")
LIVE_BOM_LABEL_FIELDS = frozenset(("serial_no", "manufacture_date"))
LAYOUT_KEY = "_equipment_fields"
_XML_PARSER = ET.XMLParser(resolve_entities=False, no_network=True)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# Optional sample translations when master data lacks an English name.
_NAME_TRANSLATIONS = {
    "样例装配体A": "Example Assembly A",
    "样例装配体B": "Example Assembly B",
    "样例子组件A": "Example Subassembly A",
    "样例子组件B": "Example Subassembly B",
    "总装模块": "Final Assembly Module",
}


def clean_label_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", " ", "".join(c for c in text if unicodedata.category(c) != "Cf")).strip()


def english_product_name(material: Material | None, order: ProductionOrder) -> tuple[str, str]:
    provided = clean_label_text(material.product_name if material else "")
    if provided and not contains_chinese(provided):
        return provided, "物料基础信息英文名称"
    source = clean_label_text((material.name if material else "") or order.material_name)
    if not contains_chinese(source):
        return source, "原名称已为英文"
    translated = _NAME_TRANSLATIONS.get(source, "") or clean_label_text(offline_translate(source))
    return (translated, "缺失英文名，自动翻译，请核对") if translated and not contains_chinese(translated) else ("", "英文翻译不可用，请补填")


def iso_date(value: Any) -> str:
    text = clean_label_text(value)
    for pattern in ("%Y/%m/%d", "%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return ""


def template_fields(kind: str, template: Path = TEMPLATE_PATH) -> list[str]:
    if kind not in SHEET_NAMES:
        raise ValueError("请选择普通模块标签或整机设备标签")
    with zipfile.ZipFile(template) as archive:
        _, sheet_path, _ = _select_sheet(archive, kind)
        root = ET.fromstring(archive.read(sheet_path), _XML_PARSER)
        strings = _shared_strings(archive)
        labels = {_cell_text(c, strings) for c in root.findall("s:sheetData/s:row/s:c", NS) if c.get("r", "").startswith("A")}
    return [key for key, label in FIELD_LABELS.items() if label in labels]


def label_fields(kind: str, equipment_fields: list[dict[str, str]] | None = None,
                 template: Path = TEMPLATE_PATH) -> list[dict[str, str]]:
    if kind != "equipment" or equipment_fields is None:
        return [{"key": key, "label": FIELD_LABELS[key]} for key in template_fields(kind, template)]
    if not 1 <= len(equipment_fields) <= 20:
        raise ValueError("整机标签请保留1至20个科目，以保证100×60mm纸张可读")
    result = []
    used: set[str] = set()
    for field in equipment_fields:
        key = field.get("key", "")
        label = clean_label_text(field.get("label", ""))
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", key) or key in used:
            raise ValueError("标签科目标识无效或重复，请刷新后重试")
        if not label or len(label) > 80 or contains_chinese(label) or any(c in label for c in "[]"):
            raise ValueError("科目名称请填写英文，最多80个字符，不能保留模板占位符")
        result.append({"key": key, "label": label})
        used.add(key)
    return result


def _bom_reference_index(session: Session) -> tuple[dict[str, BomHeader], dict[str, BomHeader]]:
    by_kingdee: dict[str, BomHeader] = {}
    by_structure: dict[str, BomHeader] = {}
    headers = sorted(
        session.scalars(select(BomHeader)).all(),
        key=lambda row: (row.updated_at or datetime.min, row.id or 0),
        reverse=True,
    )
    for header in headers:
        if clean_label_text(header.kingdee_bom_code):
            by_kingdee.setdefault(clean_label_text(header.kingdee_bom_code), header)
        if clean_label_text(header.structure_code):
            by_structure.setdefault(clean_label_text(header.structure_code), header)
    return by_kingdee, by_structure


def _bom_reference(order: ProductionOrder, index: tuple[dict[str, BomHeader], dict[str, BomHeader]]) -> dict[str, Any]:
    by_kingdee, by_structure = index
    header = by_kingdee.get(clean_label_text(order.bom_code)) or by_structure.get(clean_label_text(order.material_code))
    category = clean_label_text(header.bom_category if header else "")
    if category not in {"finished", "module"}:
        material_code = clean_label_text(order.material_code)
        material_name = clean_label_text(order.material_name)
        category = "finished" if material_code.startswith("9.") or any(word in material_name for word in ("成品", "整机")) else "module"
    bom_key = clean_label_text((header.kingdee_bom_code if header else "") or (header.structure_code if header else "")
                               or order.bom_code or order.material_code)
    return {
        "bom_key": bom_key,
        "has_header": bool(header),
        "bom_code": clean_label_text((header.kingdee_bom_code if header else "") or order.bom_code),
        "bom_category": category,
        "bom_type_label": "成品BOM" if category == "finished" else "模块BOM",
        "template_kind": "equipment" if category == "finished" else "module",
        "template_kind_source": "BOM分类" if header and clean_label_text(header.bom_category) in {"finished", "module"} else "BOM代码规则",
    }


def _profile_payload(profile: ProductionLabelBomProfile | ProductionLabelProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    try:
        payload = json.loads(profile.values_json or "{}")
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _common_profile_values(values: dict[str, Any], fields: list[dict[str, str]]) -> dict[str, Any]:
    saved = {
        key: clean_label_text(value)
        for key, value in values.items()
        if key not in LIVE_BOM_LABEL_FIELDS and key != LAYOUT_KEY
    }
    saved[LAYOUT_KEY] = fields
    return saved


def prepare_label_rows(session: Session, order_ids: list[int]) -> list[dict[str, Any]]:
    ids = list(dict.fromkeys(order_ids))
    if not ids or any(value <= 0 for value in ids):
        raise ValueError("请至少选择一张生产工单")
    orders = list(session.scalars(select(ProductionOrder).where(ProductionOrder.id.in_(ids))).all())
    if len(orders) != len(ids):
        raise ValueError("部分生产工单已不存在，请刷新后重试")
    order_index = {order.id: order for order in orders}
    materials = {m.code: m for m in session.scalars(select(Material).where(Material.code.in_({o.material_code for o in orders}))).all()}
    profiles = {p.work_order_no: p for p in session.scalars(select(ProductionLabelProfile).where(ProductionLabelProfile.work_order_no.in_({o.work_order_no for o in orders}))).all()}
    bom_index = _bom_reference_index(session)
    bom_references = {_bom_reference(order, bom_index)["bom_key"]: _bom_reference(order, bom_index) for order in orders}
    bom_keys = [key for key, reference in bom_references.items() if reference["has_header"]]
    bom_profiles = {p.bom_key: p for p in session.scalars(select(ProductionLabelBomProfile).where(ProductionLabelBomProfile.bom_key.in_(bom_keys))).all()} if bom_keys else {}
    default_equipment_fields = label_fields("equipment")
    rows = []
    for order_id in ids:
        order = order_index[order_id]
        material = materials.get(order.material_code)
        product, name_source = english_product_name(material, order)
        profile = profiles.get(order.work_order_no)
        bom = bom_references[_bom_reference(order, bom_index)["bom_key"]]
        bom_profile = bom_profiles.get(bom["bom_key"])
        kind = bom["template_kind"]
        if not bom["has_header"] and profile and profile.template_kind in SHEET_NAMES:
            # Preserve a legacy manual choice when the order has no matched BOM.
            kind = profile.template_kind
        saved = _profile_payload(bom_profile) or _profile_payload(profile)
        values = {key: clean_label_text(value) for key, value in saved.items() if key != LAYOUT_KEY}
        for key in ELECTRICAL_FIELDS:
            values.setdefault(key, "")
        equipment_fields = (
            label_fields("equipment", saved[LAYOUT_KEY])
            if kind == "equipment" and LAYOUT_KEY in saved
            else deepcopy(default_equipment_fields)
        )
        finish_date = clean_label_text(order.closed_at) or clean_label_text(order.planned_finish_date)
        date_source = "结案时间" if clean_label_text(order.closed_at) else "计划完工日期"
        values.update(serial_no=clean_label_text(order.serial_no), product=values.get("product") or product,
                      model=values.get("model") or clean_label_text(order.spec or (material.spec if material else "")),
                      manufacture_date=iso_date(finish_date))
        warnings = [f"生产日期来源：{date_source}"]
        warnings.append(f"{bom['bom_type_label']}自动选择{('整机设备标签' if kind == 'equipment' else '普通模块标签')}（{bom['template_kind_source']}）")
        if name_source != "物料基础信息英文名称":
            warnings.append(name_source)
        if not values["serial_no"]:
            warnings.append("工单缺少SN，请补填")
        rows.append({"order_id": order.id, "work_order_no": order.work_order_no, "material_code": order.material_code,
                     "material_name": order.material_name, "quantity": order.planned_quantity,
                     **{**bom, "template_kind": kind}, "values": values, "equipment_fields": equipment_fields,
                     "warnings": warnings, "name_source": name_source})
    return rows


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    return ["".join(node.itertext()) for node in ET.fromstring(archive.read("xl/sharedStrings.xml"), _XML_PARSER)]


def _cell_text(cell: ET._Element, strings: list[str]) -> str:
    if cell.get("t") == "s":
        return strings[int(cell.findtext("s:v", "0", NS))]
    if cell.get("t") == "inlineStr":
        return "".join(cell.find("s:is", NS).itertext())
    return cell.findtext("s:v", "", NS)


def _select_sheet(archive: zipfile.ZipFile, kind: str) -> tuple[ET._Element, str, str]:
    if kind not in SHEET_NAMES:
        raise ValueError("无效的标签类型")
    workbook = ET.fromstring(archive.read("xl/workbook.xml"), _XML_PARSER)
    sheet = next((s for s in workbook.find("s:sheets", NS) if s.get("name") == SHEET_NAMES[kind]), None)
    if sheet is None:
        raise ValueError(f"新版模板中未找到{SHEET_NAMES[kind]}")
    rel_id = sheet.get(f"{{{NS['r']}}}id")
    relations = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"), _XML_PARSER)
    target = next(r.get("Target") for r in relations if r.get("Id") == rel_id)
    path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
    return workbook, path, rel_id


def validate_values(kind: str, values: dict[str, Any], template: Path = TEMPLATE_PATH,
                    equipment_fields: list[dict[str, str]] | None = None, *, allow_incomplete: bool = False) -> dict[str, str]:
    fields = {field["key"]: field["label"] for field in label_fields(kind, equipment_fields, template)}
    for field in CORE_FIELDS:
        if (kind != "equipment" or equipment_fields is None) and field not in fields:
            raise ValueError(f"标签模板缺少必要字段：{FIELD_LABELS[field]}")
    cleaned = {key: clean_label_text(values.get(key, "")) for key in fields}
    missing = [fields[k] for k in fields if not cleaned[k] or cleaned[k] in {"-", "[SN码]"}]
    if missing and not allow_incomplete:
        raise ValueError("请补全标签信息：" + "、".join(missing))
    for key, value in cleaned.items():
        if contains_chinese(value) or any(c in value for c in "[]"):
            raise ValueError(f"{fields[key]} 必须为英文内容，不能保留中文或模板占位符")
        if len(value) > 110:
            raise ValueError(f"{fields[key]} 内容过长，请精简以适合标签打印")
    if "manufacture_date" in cleaned and (cleaned["manufacture_date"] or not allow_incomplete):
        parsed_date = iso_date(cleaned["manufacture_date"])
        if not parsed_date:
            raise ValueError("生产日期无效，请使用 YYYY-MM-DD 格式")
        dt = date.fromisoformat(parsed_date)
        cleaned["manufacture_date"] = f"{dt.day:02d}-{_MONTHS[dt.month - 1]}-{dt.year}"
    return cleaned


def build_label_workbook(kind: str, values: dict[str, Any], template: Path = TEMPLATE_PATH) -> BytesIO:
    """Patch only label cells in OOXML, retaining the printer's custom paper settings.

    No workbook-engine round trip: printer paperSize=257 and WPS namespaces must
    survive unchanged. Artifact Tool is used separately for visual verification.
    """
    cleaned = validate_values(kind, values, template)
    with zipfile.ZipFile(template) as source:
        workbook, sheet_path, selected_id = _select_sheet(source, kind)
        root = ET.fromstring(source.read(sheet_path), _XML_PARSER)
        strings = _shared_strings(source)
        styles = ET.fromstring(source.read("xl/styles.xml"), _XML_PARSER)
        compact_styles: dict[tuple[int, int], int] = {}
        row_count = int(root.find("s:dimension", NS).get("ref").split(":")[-1][1:])
        for row in root.findall("s:sheetData/s:row", NS):
            cells = {c.get("r"): c for c in row.findall("s:c", NS)}
            label_cell = cells.get(f"A{row.get('r')}")
            if label_cell is None:
                continue
            label = _cell_text(label_cell, strings)
            key = next((k for k, v in FIELD_LABELS.items() if v == label), None)
            if key is None:
                continue
            value_cell = cells.get(f"B{row.get('r')}")
            if value_cell is None:
                value_cell = ET.SubElement(row, f"{{{NS['s']}}}c", r=f"B{row.get('r')}")
            for child in list(value_cell):
                value_cell.remove(child)
            value_cell.set("t", "inlineStr")
            ET.SubElement(ET.SubElement(value_cell, f"{{{NS['s']}}}is"), f"{{{NS['s']}}}t").text = cleaned[key]
            if len(cleaned[key]) > 40:
                # Keep the approved physical row height; two compact text lines
                # prevent long English product names from being clipped.
                font_size = 8 if len(cleaned[key]) > 80 else 10
                old_style = int(value_cell.get("s", "0"))
                style_key = (old_style, font_size)
                if style_key not in compact_styles:
                    fonts = styles.find("s:fonts", NS)
                    formats = styles.find("s:cellXfs", NS)
                    cell_format = deepcopy(formats[old_style])
                    font = deepcopy(fonts[int(cell_format.get("fontId", "0"))])
                    font.find("s:sz", NS).set("val", str(font_size))
                    cell_format.set("fontId", str(len(fonts)))
                    cell_format.set("applyFont", "1")
                    alignment = cell_format.find("s:alignment", NS)
                    if alignment is None:
                        alignment = ET.SubElement(cell_format, f"{{{NS['s']}}}alignment")
                    alignment.set("wrapText", "1")
                    alignment.set("vertical", "center")
                    fonts.append(font)
                    fonts.set("count", str(len(fonts)))
                    compact_styles[style_key] = len(formats)
                    formats.append(cell_format)
                    formats.set("count", str(len(formats)))
                value_cell.set("s", str(compact_styles[style_key]))
        for view in root.findall("s:sheetViews/s:sheetView", NS):
            view.set("tabSelected", "1")
            for sel in view.findall("s:selection", NS):
                sel.set("activeCell", "A1")
                sel.set("sqref", "A1")
        sheets = workbook.find("s:sheets", NS)
        for sheet in list(sheets):
            if sheet.get(f"{{{NS['r']}}}id") != selected_id:
                sheets.remove(sheet)
            else:
                sheet.set("name", ENGLISH_SHEETS[kind])
        for view in workbook.findall("s:bookViews/s:workbookView", NS):
            view.set("activeTab", "0")
            view.set("firstSheet", "0")
        names = workbook.find("s:definedNames", NS)
        if names is not None:
            workbook.remove(names)
        names = ET.SubElement(workbook, f"{{{NS['s']}}}definedNames")
        print_area = ET.SubElement(names, f"{{{NS['s']}}}definedName", name="_xlnm.Print_Area", localSheetId="0")
        print_area.text = f"'{ENGLISH_SHEETS[kind]}'!$A$1:$B${row_count}"
        # definedNames belongs before calcPr/extLst in the workbook schema.
        for successor in ("calcPr", "extLst"):
            node = workbook.find(f"s:{successor}", NS)
            if node is not None:
                workbook.remove(names)
                workbook.insert(workbook.index(node), names)
                break
        relations = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"), _XML_PARSER)
        removed = set()
        for rel in list(relations):
            if rel.get("Type", "").endswith("/worksheet") and rel.get("Id") != selected_id:
                target = rel.get("Target")
                removed.add(target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target)))
                relations.remove(rel)
        types = ET.fromstring(source.read("[Content_Types].xml"), _XML_PARSER)
        for part in list(types):
            if part.get("PartName", "").lstrip("/") in removed:
                types.remove(part)
        replacements = {"xl/workbook.xml": workbook, sheet_path: root,
                        "xl/_rels/workbook.xml.rels": relations, "[Content_Types].xml": types}
        if compact_styles:
            replacements["xl/styles.xml"] = styles
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as output:
            for info in source.infolist():
                if info.filename not in removed:
                    content = ET.tostring(replacements[info.filename], xml_declaration=True, encoding="UTF-8", standalone=True) if info.filename in replacements else source.read(info.filename)
                    output.writestr(info, content)
    buffer.seek(0)
    return buffer


@dataclass
class LabelExport:
    content: BytesIO
    filename: str
    media_type: str


def _label_fixed_text(kind: str, template: Path) -> tuple[str, str, str]:
    with zipfile.ZipFile(template) as source:
        _, sheet_path, _ = _select_sheet(source, kind)
        root = ET.fromstring(source.read(sheet_path), _XML_PARSER)
        strings = _shared_strings(source)
        cells = {cell.get("r"): _cell_text(cell, strings) for cell in root.findall("s:sheetData/s:row/s:c", NS)}
    last_row = max(int(cell[1:]) for cell in cells if cell.startswith("A"))
    return cells["A1"], cells["B1"], cells[f"A{last_row}"]


def build_label_pdf(kind: str, values: dict[str, Any], template: Path = TEMPLATE_PATH,
                    equipment_fields: list[dict[str, str]] | None = None, *, allow_incomplete: bool = False) -> BytesIO:
    fields = label_fields(kind, equipment_fields, template)
    cleaned = validate_values(kind, values, template, equipment_fields, allow_incomplete=allow_incomplete)
    return BytesIO(render_label_pdf(kind, [(field["key"], field["label"]) for field in fields],
                                   cleaned, *_label_fixed_text(kind, template)))


def build_equipment_label_docx(values: dict[str, Any], template: Path = TEMPLATE_PATH,
                               equipment_fields: list[dict[str, str]] | None = None) -> BytesIO:
    fields = label_fields("equipment", equipment_fields, template)
    cleaned = validate_values("equipment", values, template, equipment_fields)
    return BytesIO(render_equipment_label_docx([(field["key"], field["label"]) for field in fields],
                                              cleaned, *_label_fixed_text("equipment", template)))


def export_labels(session: Session, items: list[dict[str, Any]], template: Path = TEMPLATE_PATH) -> LabelExport:
    ids = [item["order_id"] for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("同一生产工单不能重复选择")
    rows = prepare_label_rows(session, ids)
    documents = []
    prepared = []
    used_names: set[str] = set()
    for row, item in zip(rows, items):
        kind = item.get("template_kind") or row["template_kind"]
        values = {**row["values"], **item.get("values", {})}
        try:
            fields = label_fields("equipment", item.get("equipment_fields") if item.get("equipment_fields") is not None else row["equipment_fields"], template)
            document = (build_equipment_label_docx(values, template, fields) if kind == "equipment"
                        else build_label_pdf(kind, values, template))
        except ValueError as exc:
            raise ValueError(f"{row['work_order_no']}：{exc}") from exc
        extension = ".docx" if kind == "equipment" else ".pdf"
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"Label-{row['work_order_no']}-{clean_label_text(values['serial_no'])}")[:160] + extension
        if filename.casefold() in used_names:
            raise ValueError("标签文件名重复，请核对工单和SN")
        used_names.add(filename.casefold())
        documents.append((filename, document))
        prepared.append((row, kind, values, fields))
    if len(documents) == 1:
        media_type = DOCX_MEDIA_TYPE if prepared[0][1] == "equipment" else "application/pdf"
        result = LabelExport(documents[0][1], documents[0][0], media_type)
    elif all(kind == "module" for _, kind, _, _ in prepared):
        result = LabelExport(BytesIO(combine_label_pdfs([content.getvalue() for _, content in documents])),
                             f"Module-Labels-{datetime.now():%Y%m%d-%H%M}.pdf", "application/pdf")
    else:
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for filename, content in documents:
                archive.writestr(filename, content.getvalue())
        buffer.seek(0)
        result = LabelExport(buffer, f"Equipment-Labels-{datetime.now():%Y%m%d-%H%M}.zip", "application/zip")
    # Persist per-work-order compatibility data and one shared common profile per BOM.
    # SN/date remain live per order; all other values default from the first export for that BOM.
    common_profiles: dict[str, tuple[str, dict[str, Any], list[dict[str, str]]]] = {}
    for row, kind, values, fields in prepared:
        profile = session.get(ProductionLabelProfile, row["work_order_no"])
        if profile is None:
            profile = ProductionLabelProfile(work_order_no=row["work_order_no"])
            session.add(profile)
        profile.template_kind = kind
        saved = {key: clean_label_text(values.get(key, "")) for key in set(ELECTRICAL_FIELDS) | {field["key"] for field in fields} if key not in CORE_FIELDS}
        profile.values_json = json.dumps({**saved, LAYOUT_KEY: fields}, ensure_ascii=False)
        if row["has_header"]:
            common_profiles.setdefault(row["bom_key"], (kind, _common_profile_values(values, fields), fields))
    for bom_key, (kind, values, fields) in common_profiles.items():
        bom_profile = session.get(ProductionLabelBomProfile, bom_key)
        if bom_profile is None:
            bom_profile = ProductionLabelBomProfile(bom_key=bom_key)
            session.add(bom_profile)
        bom_profile.template_kind = kind
        bom_profile.values_json = json.dumps(values, ensure_ascii=False)
    session.commit()
    return result
