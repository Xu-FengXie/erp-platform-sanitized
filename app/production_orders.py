from __future__ import annotations
import os

from io import BytesIO
from pathlib import Path
import re
from typing import Any

from docx import Document
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.importer import workbook_dict_rows
from app.models import BomHeader, Material, ProductionOrder
from app.projects import resolve_project_reference
from app.time_utils import network_beijing_now


KINGDEE_FIELDS = {
    "work_order_no": "编号",
    "document_status": "单据状态",
    "material_code": "物料长代码",
    "material_name": "物料名称",
    "spec": "规格型号",
    "unit": "单位",
    "planned_quantity": "计划生产数量",
    "planned_start_date": "计划开工日期",
    "planned_finish_date": "计划完工日期",
    "bom_code": "BOM编号",
    "cost_object": "成本对象",
    "sales_order_no": "销售订单号",
    "source_remark": "备注",
}

CLOSED_AT_HEADERS = ("结案时间", "结案日期", "实际完工时间", "实际完工日期")

DOCUMENT_SUPPLEMENT_FIELDS = {
    "项目": "project_name",
    "SN码": "serial_no",
    "物料属性": "material_attr",
    "生产类型": "production_type",
    "生产车间": "production_workshop",
    "批号": "batch_no",
    "完工入库超收比例(%)": "over_receipt_ratio",
    "完工入库欠收比例(%)": "under_receipt_ratio",
    "需求评审编号": "demand_review_no",
    "图纸编号及版本": "drawing_no",
    "SOP编号及版本": "sop_no",
    "单据下达日期": "issued_date",
    "制单人": "maker",
    "主责生产人员": "owner",
    "备注": "work_order_remark",
    "随附资料": "attachments",
}

PROJECT_NO_HEADERS = ("项目代码", "项目编号", "项目号", "工程号", "工作令号")
PROJECT_NAME_HEADERS = ("项目", "项目名称", "工程项目", "工作清单", "项目简称")
SALES_ORDER_RE = re.compile(
    r"销售订单(?:号|编号)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9._/\\-]*)",
    flags=re.I,
)
DEFAULT_PRODUCTION_MAKER = "示例管理员"
DEFAULT_PRODUCTION_OWNER = "示例生产员"


def normalized_quantity(value: Any) -> str:
    text = clean_text(value)
    if re.fullmatch(r"-?\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def serial_from_remark(value: str) -> str:
    match = re.search(r"(?:^|[\r\n])\s*SN\s*[:：]\s*([^\r\n]+)", clean_text(value), flags=re.I)
    return clean_text(match.group(1)) if match else ""


def sales_order_from_remark(value: str) -> str:
    match = SALES_ORDER_RE.search(clean_text(value))
    return clean_text(match.group(1)) if match else ""


def first_source_value(row: dict[str, str], headers: tuple[str, ...]) -> str:
    for header in headers:
        value = clean_text(row.get(header, ""))
        if value:
            return value
    return ""


def source_payload(row: dict[str, str], source: Path, source_row: int) -> dict[str, Any]:
    payload = {field: clean_text(row.get(header, "")) for field, header in KINGDEE_FIELDS.items()}
    # Kingdee exports use slightly different labels across versions. Keep the
    # source column optional and preserve an empty value for open work orders.
    payload["closed_at"] = first_source_value(row, CLOSED_AT_HEADERS)
    raw_project_no = first_source_value(row, PROJECT_NO_HEADERS)
    raw_project_name = first_source_value(row, PROJECT_NAME_HEADERS)
    payload["project_no"] = raw_project_no
    payload["project_name"] = raw_project_name
    if not payload["sales_order_no"]:
        payload["sales_order_no"] = sales_order_from_remark(payload["source_remark"])
    payload["planned_quantity"] = normalized_quantity(payload["planned_quantity"])
    payload["source_file"] = str(source)
    payload["source_sheet"] = "生产任务单序时簿"
    payload["source_row"] = source_row
    payload["imported_at"] = network_beijing_now()
    return payload


def resolve_source_project(session: Session, payload: dict[str, Any]) -> dict[str, Any]:
    reference = resolve_project_reference(
        session,
        payload.get("project_no", ""),
        payload.get("project_name", ""),
    )
    payload["project_no"] = reference["project_no"]
    payload["project_name"] = reference["project_name"]
    return payload


def apply_production_defaults(row: ProductionOrder) -> None:
    """Fill controlled work-order defaults without replacing supplied values."""
    if not clean_text(row.cost_object):
        row.cost_object = clean_text(row.material_name)
    if not clean_text(row.batch_no) or clean_text(row.batch_no) == "-":
        row.batch_no = clean_text(row.serial_no) or "-"
    if not clean_text(row.maker):
        row.maker = DEFAULT_PRODUCTION_MAKER
    if not clean_text(row.owner):
        row.owner = DEFAULT_PRODUCTION_OWNER


def existing_work_order_supplement(path: Path) -> dict[str, str]:
    if not path.exists() or not path.is_file():
        return {}
    try:
        document = Document(str(path))
    except Exception:
        return {}
    if len(document.tables) < 2:
        return {}
    values: dict[str, str] = {}
    table = document.tables[1]
    for row in table.rows:
        for index, cell in enumerate(row.cells[:-1]):
            field = DOCUMENT_SUPPLEMENT_FIELDS.get(clean_text(cell.text))
            if field:
                values[field] = clean_text(row.cells[index + 1].text)
    return values


def apply_existing_work_order_supplement(row: ProductionOrder, task_folder: Path) -> None:
    if row.manual_override:
        return
    path = task_folder / f"{row.work_order_no}.docx"
    for field, value in existing_work_order_supplement(path).items():
        if value:
            if field == "project_name" and clean_text(row.project_name):
                continue
            setattr(row, field, value)


def refresh_production_orders(
    session: Session,
    source: Path,
    task_folder: Path | None = None,
) -> dict[str, Any]:
    source = Path(source)
    task_folder = Path(task_folder) if task_folder else Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "生产任务单"
    if not source.exists() or not source.is_file():
        raise ValueError(f"生产工单数据源不存在：{source}")
    source_rows = workbook_dict_rows(source)
    existing = {
        row.work_order_no: row
        for row in session.scalars(select(ProductionOrder)).all()
    }
    seen: set[str] = set()
    added = 0
    updated = 0
    skipped = 0
    for source_row, values in source_rows:
        work_order_no = clean_text(values.get("编号", ""))
        if not work_order_no or work_order_no.startswith("合计"):
            skipped += 1
            continue
        payload = source_payload(values, source, source_row)
        resolve_source_project(session, payload)
        row = existing.get(work_order_no)
        original_project_name = ""
        if row is None:
            row = ProductionOrder(**payload)
            row.serial_no = serial_from_remark(row.source_remark)
            row.issued_date = row.planned_start_date
            material = session.scalar(select(Material).where(Material.code == row.material_code))
            if material:
                row.material_attr = clean_text(material.material_attr) or "自制"
            apply_production_defaults(row)
            session.add(row)
            existing[work_order_no] = row
            added += 1
        else:
            changed = False
            original_project_name = clean_text(row.project_name)
            for field, value in payload.items():
                if field in {"project_no", "project_name", "project_match_status", "project_match_message"} and row.manual_override:
                    continue
                if field not in ProductionOrder.__table__.columns:
                    continue
                if getattr(row, field) != value:
                    setattr(row, field, value)
                    changed = True
            if not clean_text(row.serial_no):
                row.serial_no = serial_from_remark(row.source_remark)
            if not clean_text(row.issued_date):
                row.issued_date = row.planned_start_date
            if changed:
                updated += 1
        apply_existing_work_order_supplement(row, task_folder)
        if not row.manual_override:
            existing_project_name = original_project_name or clean_text(row.project_name)
            reference = resolve_project_reference(session, row.project_no, row.project_name)
            row.project_no = reference["project_no"]
            # 项目主数据匹配不应无故改写已有任务单的大小写/显示写法；
            # 只有实际名称不同才采用主数据标准名称。
            if (
                existing_project_name
                and clean_text(reference["project_name"]).casefold() == existing_project_name.casefold()
            ):
                row.project_name = existing_project_name
            else:
                row.project_name = reference["project_name"]
        apply_production_defaults(row)
        seen.add(work_order_no)
    if not seen:
        raise ValueError("生产表中未读取到有效工单，请核对表头和工作表")
    removed = session.execute(
        delete(ProductionOrder).where(ProductionOrder.work_order_no.not_in(seen))
    ).rowcount or 0
    session.commit()
    return {
        "source_file": str(source),
        "source_rows": len(seen),
        "added": added,
        "updated": updated,
        "removed": removed,
        "skipped": skipped,
    }


def production_order_bom_reference_index(headers: list[BomHeader]) -> dict[str, dict[str, BomHeader]]:
    by_kingdee: dict[str, BomHeader] = {}
    by_structure: dict[str, BomHeader] = {}
    for header in sorted(headers, key=lambda row: (row.updated_at, row.id or 0), reverse=True):
        if clean_text(header.kingdee_bom_code):
            by_kingdee.setdefault(clean_text(header.kingdee_bom_code), header)
        if clean_text(header.structure_code):
            by_structure.setdefault(clean_text(header.structure_code), header)
    return {"kingdee": by_kingdee, "structure": by_structure}


def production_order_bom_reference(
    session: Session,
    order: ProductionOrder,
    index: dict[str, dict[str, BomHeader]] | None = None,
) -> dict[str, Any]:
    if index is None:
        index = production_order_bom_reference_index(list(session.scalars(select(BomHeader)).all()))
    header = (
        index["kingdee"].get(clean_text(order.bom_code))
        or index["structure"].get(clean_text(order.material_code))
    )
    if not header:
        return {
            "matched": False,
            "structure_code": clean_text(order.material_code),
            "kingdee_bom_code": clean_text(order.bom_code),
            "message": "未在BOM管理中找到对应产品BOM",
        }
    return {
        "matched": True,
        "header_id": header.id,
        "structure_code": header.structure_code,
        "kingdee_bom_code": header.kingdee_bom_code,
        "bom_name": header.bom_name,
        "version": header.version,
        "approval_status": header.approval_status,
        "path": f"/bom?bom_code={header.structure_code}",
    }


def default_production_work_order_template() -> Path:
    folder = Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "生产任务单"
    explicit = folder / "生产任务单_空白模板_V0.1.docx"
    if explicit.is_file():
        return explicit
    preferred = sorted(folder.glob("*空白模板*.docx"), key=lambda path: path.stat().st_mtime, reverse=True)
    if preferred:
        return preferred[0]
    samples = sorted(folder.glob("WO*.docx"), key=lambda path: path.stat().st_mtime, reverse=True)
    if samples:
        return samples[0]
    raise FileNotFoundError("桌面生产任务单文件夹中未找到Word工单模板")


def format_date(value: str) -> str:
    return clean_text(value).replace("/", ".").replace("-", ".")


def display_document_status(value: str) -> str:
    status = clean_text(value)
    return {"下达": "开工中", "结案": "已结案"}.get(status, status or "-")


def display_production_type(sales_order_no: str) -> str:
    return (
        "☑销售订单任务单  □备货任务单"
        if clean_text(sales_order_no)
        else "□销售订单任务单  ☑备货任务单"
    )


def replace_cell_text(cell, value: Any) -> None:
    text = clean_text(value)
    paragraph = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)
    for extra in cell.paragraphs[1:]:
        for run in extra.runs:
            run.text = ""


def set_labeled_value(table, label: str, value: Any) -> bool:
    for row in table.rows:
        for index, cell in enumerate(row.cells[:-1]):
            if clean_text(cell.text) == label:
                replace_cell_text(row.cells[index + 1], value)
                return True
    return False


def build_production_work_order_document(order: ProductionOrder, template: Path | None = None) -> BytesIO:
    template = Path(template) if template else default_production_work_order_template()
    if not template.exists():
        raise FileNotFoundError(f"生产任务单模板不存在：{template}")
    document = Document(str(template))
    if len(document.tables) < 2:
        raise ValueError("生产任务单模板结构不完整")
    table = document.tables[1]
    quantity = normalized_quantity(order.planned_quantity)
    unit = clean_text(order.unit)
    upper_limit = quantity or "-"
    values = {
        "销售订单号": order.sales_order_no,
        "制单日期": format_date(order.issued_date or order.planned_start_date),
        "编号": order.work_order_no,
        "物料代码": order.material_code,
        "物料名称": order.material_name,
        "规格型号": order.spec,
        "单位": unit,
        "成本对象": clean_text(order.cost_object) or clean_text(order.material_name),
        "物料属性": order.material_attr or "自制",
        "生产类型": display_production_type(order.sales_order_no),
        "BOM编号及版本": order.bom_code,
        "批号": clean_text(order.serial_no) or clean_text(order.batch_no) or "-",
        "计划生产数量": f"{quantity}{unit}" if quantity else "-",
        "完工入库超收比例(%)": order.over_receipt_ratio or "100%",
        "完工入库上限": upper_limit,
        "生产车间": order.production_workshop,
        "完工入库欠收比例(%)": order.under_receipt_ratio or "100%",
        "完工入库下限": upper_limit,
        "计划开工日期": format_date(order.planned_start_date),
        "计划完工日期": format_date(order.planned_finish_date),
        "项目": order.project_name,
        "SN码": order.serial_no,
        "需求评审编号": order.demand_review_no or "-",
        "单据状态": display_document_status(order.document_status),
        "图纸编号及版本": order.drawing_no or "-",
        "SOP编号及版本": order.sop_no or "-",
        "单据下达日期": format_date(order.issued_date or order.planned_start_date),
        "打印次数": "-",
        "制单人": clean_text(order.maker) or DEFAULT_PRODUCTION_MAKER,
        "主责生产人员": clean_text(order.owner) or DEFAULT_PRODUCTION_OWNER,
        "备注": order.work_order_remark or order.source_remark,
        "随附资料": order.attachments,
    }
    # 模板版本之间字段集合不同：只写入当前模板实际存在的标签，避免新版模板
    # 因为删除了旧版审批/控制字段而被误判为结构损坏；仍保留旧模板的完整兼容性。
    present_labels = {
        clean_text(cell.text)
        for row in table.rows
        for cell in row.cells
    }
    missing_labels = [
        label for label, value in values.items()
        if label in present_labels and not set_labeled_value(table, label, value)
    ]
    if missing_labels:
        raise ValueError(f"生产任务单模板缺少字段：{'、'.join(missing_labels)}")
    buffer = BytesIO()
    document.save(buffer)
    buffer.seek(0)
    return buffer
