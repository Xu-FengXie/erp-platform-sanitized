from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from copy import copy
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.approved_procurement import amount
from app.coding import clean_text, material_status_is_inactive
from app.demand_classification import PROJECT_DEMAND_KIND
from app.demand_workflow import (
    DIRECT_PENDING_ITEM_STATUSES, GRID_INACTIVE_DEMAND, STALE_KINGDEE_EXPORT, _begin_demand_write,
    _confirmed_demand_code, effective_demand_date, effective_demand_oa, match_grid_project, quantity_decimal,
)
from app.material_master import load_material_master_map, normalize_material_lookup_code
from app.models import DemandItem, DemandRequest, KingdeePurchaseExport, Project
from app.time_utils import network_beijing_now


TEMPLATE_HEADERS = [
    "日期    ", "使用部门", "业务类型", "编号    ", "申请人  ", "制单    ", "物料代码", "单位",
    "数量", "建议采购日期", "到货日期", "用途", "项目", "OA流程编码", "需求类型",
]
DEFAULT_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "物料导入" / "采购申请.xls"
PURCHASE_FILE_LOCK = Lock()
INQ_PATTERN = re.compile(r"^INQ(\d{2})(\d{2})(\d{4})$")
EXPORTED = "已导出"
IMPORTING = "引入中"
IMPORT_UNCONFIRMED = "待核对引入结果"
IMPORTED = "已导入"
CHECKSUM_PREFIX = "SHA256:"


def clean(value: Any) -> str:
    return clean_text(value)


def normalize_unit(value: Any) -> str:
    """Return the exact plain-text unit expected by KIS lookup fields."""
    text = clean(value)
    if not text:
        return ""
    return "".join(character for character in text if ord(character) >= 32 and character != "\x7f").strip()


def resolve_template() -> Path:
    configured = clean(os.getenv("KINGDEE_PURCHASE_REQUEST_TEMPLATE_PATH"))
    path = Path(configured).expanduser() if configured else DEFAULT_TEMPLATE
    if not path.is_file():
        raise FileNotFoundError(f"未找到金蝶采购申请实际模板：{path}")
    return path


def resolve_output(template: Path) -> Path:
    configured = clean(os.getenv("KINGDEE_PURCHASE_REQUEST_OUTPUT_PATH"))
    path = Path(configured).expanduser() if configured else template
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _template_workbook(path: Path):
    # The supplied .xls is an OOXML workbook with a legacy extension.
    try:
        return load_workbook(BytesIO(path.read_bytes()), data_only=False)
    except (OSError, ValueError):
        raise
    except Exception as exc:
        raise ValueError(f"无法读取金蝶采购申请工作簿：{path.name}，请检查文件格式") from exc


def _header_map(sheet) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for col in range(1, sheet.max_column + 1):
        value = clean(sheet.cell(1, col).value)
        if value:
            if value in mapping:
                raise ValueError(f"金蝶采购申请模板表头重复：{value}")
            mapping[value] = col
    missing = [header for header in TEMPLATE_HEADERS if clean(header) not in mapping]
    if missing:
        raise ValueError(f"金蝶采购申请模板表头不完整，缺少：{'、'.join(missing)}")
    if sorted(mapping.values()) != list(range(1, len(TEMPLATE_HEADERS) + 1)):
        raise ValueError("金蝶采购申请模板应包含连续 15 列表头")
    return mapping


def _copy_row_style(sheet, source: int, target: int) -> None:
    for col in range(1, 16):
        source_cell, target_cell = sheet.cell(source, col), sheet.cell(target, col)
        if source_cell.has_style:
            target_cell._style = copy(source_cell._style)
        target_cell.number_format = source_cell.number_format
        target_cell.alignment = copy(source_cell.alignment)
        target_cell.protection = copy(source_cell.protection)
    sheet.row_dimensions[target].height = sheet.row_dimensions[source].height


def _next_document_no(session: Session, sheet, number_col: int, today: date) -> str:
    ym = today.strftime("%y%m")
    candidates = []
    for value in session.scalars(select(KingdeePurchaseExport.document_no)).all():
        match = INQ_PATTERN.match(clean(value))
        if match and match.group(1) + match.group(2) == ym:
            candidates.append(int(match.group(3)))
    for row in range(2, sheet.max_row + 1):
        match = INQ_PATTERN.match(clean(sheet.cell(row, number_col).value))
        if match and match.group(1) + match.group(2) == ym:
            candidates.append(int(match.group(3)))
    return f"INQ{ym}{(max(candidates, default=0) + 1):04d}"


def _date_value(value: Any, default: date) -> date:
    text = clean(value)
    if not text:
        return default
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return default


def _selected_items(session: Session, demand_ids: list[int], item_ids: list[int]):
    selected = set(int(value) for value in item_ids if int(value) > 0)
    if demand_ids:
        rows = session.scalars(select(DemandItem).where(DemandItem.demand_id.in_(demand_ids))).all()
        selected.update(row.id for row in rows)
    if not selected:
        raise ValueError("请先选择需求单或需求明细")
    rows = session.scalars(select(DemandItem).where(DemandItem.id.in_(selected))
                           .order_by(DemandItem.demand_id, DemandItem.line_no, DemandItem.id)).all()
    if len(rows) != len(selected):
        raise ValueError("部分选中的需求明细不存在")
    return rows


def build_export(
    session: Session,
    demand_ids: list[int],
    item_ids: list[int],
    *,
    oa_no: str = "",
) -> dict[str, Any]:
    if not PURCHASE_FILE_LOCK.acquire(blocking=False):
        raise ValueError("正在导出或引入请购单，请稍后重试")
    try:
        return _build_export(session, demand_ids, item_ids, oa_no=oa_no)
    finally:
        PURCHASE_FILE_LOCK.release()


def _build_export(session: Session, demand_ids: list[int], item_ids: list[int], *, oa_no: str) -> dict[str, Any]:
    template = resolve_template()
    workbook = _template_workbook(template)
    sheet = workbook["采购申请"] if "采购申请" in workbook.sheetnames else workbook.worksheets[0]
    columns = _header_map(sheet)
    items = _selected_items(session, demand_ids, item_ids)
    demand_map = {row.id: row for row in session.scalars(select(DemandRequest).where(DemandRequest.id.in_({item.demand_id for item in items}))).all()}
    material_map = load_material_master_map(session, (_confirmed_demand_code(item) for item in items))
    projects = list(session.scalars(select(Project)))
    export_items = []
    errors = []
    selected_demand_ids = set(demand_map)
    entered_oa_no = clean(oa_no)
    if entered_oa_no and len(selected_demand_ids) == 1:
        demand_map[next(iter(selected_demand_ids))].oa_no = entered_oa_no
    elif entered_oa_no and len(selected_demand_ids) > 1:
        errors.append("批量导出多张需求单时不能共用 OA 流程编号，请分别在各需求单中补充")
    missing_master: dict[int, list[DemandItem]] = defaultdict(list)
    missing_oa_demand_ids: set[int] = set()
    today = network_beijing_now().date()
    default_date = today + timedelta(days=20)
    for item in items:
        demand = demand_map[item.demand_id]
        code = _confirmed_demand_code(item)
        material = material_map.get(normalize_material_lookup_code(code))
        try:
            quantity = amount(item.requested_qty)
        except ValueError:
            errors.append(f"{demand.flow_no} 第{item.line_no}行申请数量无效")
            continue
        if item.status not in DIRECT_PENDING_ITEM_STATUSES or demand.status in GRID_INACTIVE_DEMAND or clean(item.pr_no) or clean(item.po_no):
            errors.append(f"{demand.flow_no} 第{item.line_no}行状态为{item.status}，不可导出")
        if item.decision_action == "部分批准" or (item.decision_action == "批准" and quantity_decimal(item.approved_qty) != quantity_decimal(quantity)):
            errors.append(f"{demand.flow_no} 第{item.line_no}行历史批准数量与申请不一致，请先核对")
        if not code:
            errors.append(f"{demand.flow_no} 第{item.line_no}行尚未确认完整物料代码")
        elif material is None:
            missing_master[demand.id].append(item)
        elif material_status_is_inactive(material.material_status):
            errors.append(f"{demand.flow_no} 第{item.line_no}行物料 {code} 已停用")
        elif not normalize_unit(material.unit):
            errors.append(
                f"{demand.flow_no} 第{item.line_no}行物料代码 {code} 的物料主数据计量单位为空，请刷新物料主数据后再导出"
            )
        project_name = clean(demand.project_name or demand.project_no)
        project_kind = ""
        for reference in (item.purpose, demand.project_no, demand.project_name):
            if not clean(reference):
                continue
            try:
                project = match_grid_project(projects, reference)
            except ValueError:
                continue
            project_name = clean(project.project_name or project.project_code)
            project_kind = PROJECT_DEMAND_KIND.get(project.status, "")
            break
        if not project_name:
            errors.append(f"{demand.flow_no} 第{item.line_no}行未填写项目")
        oa = clean(effective_demand_oa(item, demand))
        if oa in {"", "/", "-", "\\", "—"}:
            missing_oa_demand_ids.add(demand.id)
        requested_date = _date_value(effective_demand_date(item, demand), default_date)
        legacy_kind = re.sub(r"^\d+\s*(?=生产|研发|售后)", "", clean(demand.demand_type))
        kind = clean(item.demand_kind_override) or project_kind or legacy_kind or "研发"
        if material is not None:
            export_items.append((item.id, {
                "日期": today, "使用部门": "采购部", "业务类型": "外购入库", "申请人": "示例管理员", "制单": "示例管理员",
                "物料代码": material.code, "单位": normalize_unit(material.unit), "数量": quantity,
                "建议采购日期": requested_date, "到货日期": requested_date, "用途": None,
                "项目": project_name, "OA流程编码": oa, "需求类型": kind,
            }))
    for demand_id, missing_items in missing_master.items():
        demand = demand_map[demand_id]
        label = "以下新增物料代码尚未进入物料主数据" if all(
            item.is_new_material == "是" for item in missing_items
        ) else "以下物料代码未在物料主数据中找到"
        codes = "、".join(clean(item.final_material_code or item.material_code) for item in missing_items[:8])
        errors.append(
            f"{demand.flow_no} {label}：{codes}；"
            "请先在新增物料编码中完成金蝶新增物料，再通过文件中转刷新物料主数据后导出"
        )
    for demand_id in missing_oa_demand_ids:
        errors.append(f"{demand_map[demand_id].flow_no} 未填写 OA 流程编号，请补全明细后重试")
    if errors:
        raise ValueError("；".join(errors[:8]))
    if not export_items:
        raise ValueError("选中的需求明细没有待请购数量")

    document_no = _next_document_no(session, sheet, columns["编号"], today)
    last_row = len(export_items) + 1
    if sheet.max_row > last_row:
        sheet.delete_rows(last_row + 1, sheet.max_row - last_row)
    for index, (_item_id, values) in enumerate(export_items, start=2):
        if index > 2:
            _copy_row_style(sheet, 2, index)
        for header, value in {**values, "编号": document_no}.items():
            cell = sheet.cell(index, columns[header])
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"
    output = resolve_output(template)
    temporary = output.with_name(f".{output.stem}.{os.getpid()}.tmp{output.suffix}")
    try:
        workbook.save(temporary)
        digest = sha256(temporary.read_bytes()).hexdigest()
        os.replace(temporary, output)
    except PermissionError as exc:
        raise ValueError(f"无法覆盖金蝶采购申请文件，请关闭正在使用它的程序：{output}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    record = KingdeePurchaseExport(
        document_no=document_no,
        demand_ids=json.dumps(sorted(set(demand_ids)), ensure_ascii=False),
        item_ids=json.dumps([item_id for item_id, _values in export_items], ensure_ascii=False),
        file_path=str(output),
        status=EXPORTED,
        note=f"{CHECKSUM_PREFIX}{digest}",
    )
    session.add(record)
    session.commit()
    return {"document_no": document_no, "file_path": str(output), "count": len(export_items), "status": record.status}


def repair_import_file(file_path: str | Path) -> dict[str, Any]:
    """Normalize the KIS import contract immediately before desktop import."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"金蝶采购申请导入文件不存在：{path}")
    workbook = _template_workbook(path)
    sheet = workbook["采购申请"] if "采购申请" in workbook.sheetnames else workbook.worksheets[0]
    header_map = _header_map(sheet)
    header_changes = 0
    for header in TEMPLATE_HEADERS:
        cell = sheet.cell(1, header_map[clean(header)])
        if cell.value != header:
            cell.value = header
            header_changes += 1

    data_changes = 0
    unit_column = header_map[clean("单位")]
    unit_changes = 0
    for row in range(2, sheet.max_row + 1):
        for column in range(1, sheet.max_column + 1):
            cell = sheet.cell(row, column)
            if not isinstance(cell.value, str):
                continue
            normalized = normalize_unit(cell.value) if column == unit_column else clean(cell.value)
            if normalized != cell.value:
                cell.value = normalized
                data_changes += 1
                if column == unit_column:
                    unit_changes += 1

    if header_changes or data_changes:
        temporary = path.with_name(f".{path.stem}.{os.getpid()}.repair{path.suffix}")
        try:
            workbook.save(temporary)
            os.replace(temporary, path)
        except PermissionError as exc:
            temporary.unlink(missing_ok=True)
            raise ValueError(f"无法修复金蝶采购申请文件，请关闭正在使用它的程序：{path}") from exc
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
    return {
        "file_path": str(path),
        "header_changes": header_changes,
        "unit_changes": unit_changes,
        "data_changes": data_changes,
    }


def prepare_import(file_path: str, document_no: str) -> dict[str, Any]:
    path = Path(file_path)
    if not path.is_file():
        raise ValueError("金蝶采购申请导入文件不存在，请先导出金蝶请购单")
    return {
        "status": "待在金蝶中执行",
        "document_no": document_no,
        "file_path": str(path),
        "steps": [
            "供应链 > 采购管理 > 采购申请 > 采购申请单-维护",
            "在方案选择窗口点击确定或确认，进入采购申请单序时簿后，选择 文件 > 按模板从EXCEL引入",
            "在文件选择框中填写本次导入文件的完整路径，点击打开",
            "点击单据引入；金蝶确认本批单号引入成功后，回填对应需求明细的 PR 单号",
        ],
    }


def latest_export(session: Session) -> dict[str, Any]:
    record = session.scalar(
        select(KingdeePurchaseExport)
        .where(KingdeePurchaseExport.file_path != "")
        .order_by(KingdeePurchaseExport.created_at.desc(), KingdeePurchaseExport.id.desc())
    )
    if record is None:
        raise ValueError("尚未生成金蝶请购单文件，请先点击“导出请购单”")
    if record.status == STALE_KINGDEE_EXPORT:
        raise ValueError("需求明细已修改，请重新导出金蝶请购单")
    if record.status == IMPORTED:
        raise ValueError(f"本批 PR {record.imported_pr_no} 已引入并回填，请勿重复引入")
    if record.status != EXPORTED:
        raise ValueError(f"本批 {record.document_no} 的引入结果待核对，请先在金蝶查单，勿重复引入")
    path = Path(clean(record.file_path))
    if not path.is_file():
        raise ValueError(f"最近一次金蝶请购文件不存在：{path}")
    if record.note.startswith(CHECKSUM_PREFIX):
        if sha256(path.read_bytes()).hexdigest() != record.note.removeprefix(CHECKSUM_PREFIX):
            raise ValueError("金蝶采购申请文件已修改，请重新导出后再引入")
    else:
        # Older exports have no checksum, and their paths may now be reused.
        book = _template_workbook(path)
        sheet = book["采购申请"] if "采购申请" in book.sheetnames else book.worksheets[0]
        columns = _header_map(sheet)
        numbers = [clean(sheet.cell(row, columns["编号"]).value) for row in range(2, sheet.max_row + 1)
                   if clean(sheet.cell(row, columns["物料代码"]).value)]
        if numbers != [record.document_no] * len(_record_item_ids(record)) or not numbers:
            raise ValueError("采购申请模板内容与最近导出批次不一致，请重新导出")
    _import_items(session, record, "")
    return prepare_import(str(path), clean(record.document_no))


def _import_record(session: Session, document_no: str) -> KingdeePurchaseExport:
    record = session.scalar(select(KingdeePurchaseExport).where(KingdeePurchaseExport.document_no == clean(document_no)))
    if record is None:
        raise ValueError("未找到该金蝶导出记录，请先导出金蝶请购单")
    if record.status == STALE_KINGDEE_EXPORT:
        raise ValueError("该请购文件已失效，请重新导出后再确认")
    return record


def _record_item_ids(record: KingdeePurchaseExport) -> set[int]:
    try:
        return {int(value) for value in json.loads(record.item_ids or "[]")}
    except (TypeError, ValueError, json.JSONDecodeError):
        return set()


def _import_items(session: Session, record: KingdeePurchaseExport, formal_pr: str) -> list[DemandItem]:
    item_ids = _record_item_ids(record)
    items = list(session.scalars(select(DemandItem).where(DemandItem.id.in_(item_ids)))) if item_ids else []
    if not items or len(items) != len(item_ids):
        raise ValueError("该导出批次的需求明细缺失，请核对后处理")
    for item in items:
        demand = session.get(DemandRequest, item.demand_id)
        if demand is None or demand.status in GRID_INACTIVE_DEMAND or item.status not in DIRECT_PENDING_ITEM_STATUSES | {"已转请购"}:
            raise ValueError(f"{item.trace_no} 当前状态不可回填，请先核对")
        if clean(item.pr_no) and clean(item.pr_no) != formal_pr:
            raise ValueError(f"{item.trace_no} 已有 PR 单号，不会覆盖")
    return items


def set_import_state(session: Session, document_no: str, state: str) -> None:
    _begin_demand_write(session)
    record = _import_record(session, document_no)
    required = EXPORTED if state == IMPORTING else IMPORTING
    if record.status != required:
        raise ValueError("请购引入状态已变化，请刷新后核对")
    if state == IMPORTING:
        _import_items(session, record, "")
        # The KIS import repair step can normalize header padding before opening the file.
        record.note = CHECKSUM_PREFIX + sha256(Path(record.file_path).read_bytes()).hexdigest()
    record.status = state
    session.commit()


def confirm_import(session: Session, document_no: str, pr_no: str) -> dict[str, Any]:
    formal_pr = clean(pr_no).upper()
    if not INQ_PATTERN.fullmatch(formal_pr):
        raise ValueError("请填写金蝶正式 PR 单号（INQ 加 8 位数字）")
    _begin_demand_write(session)
    record = _import_record(session, document_no)
    if record.status == IMPORTED:
        if record.imported_pr_no != formal_pr:
            raise ValueError(f"本批已回填 {record.imported_pr_no}，不会覆盖")
        return {"document_no": record.document_no, "pr_no": formal_pr,
                "item_count": len(_record_item_ids(record)), "status": record.status}
    items = _import_items(session, record, formal_pr)
    other_batch = session.scalar(select(KingdeePurchaseExport.id).where(
        KingdeePurchaseExport.imported_pr_no == formal_pr, KingdeePurchaseExport.id != record.id,
    ))
    if other_batch is not None:
        raise ValueError(f"PR {formal_pr} 已用于回填另一批次，请核对")
    for item in items:
        item.pr_no = formal_pr
        if item.status in DIRECT_PENDING_ITEM_STATUSES:
            item.status = "已转请购"
    for demand_id in {item.demand_id for item in items}:
        demand = session.get(DemandRequest, demand_id)
        siblings = list(session.scalars(select(DemandItem).where(
            DemandItem.demand_id == demand_id, DemandItem.status.notin_(GRID_INACTIVE_DEMAND),
        )))
        if siblings and all(clean(item.pr_no) == formal_pr for item in siblings):
            demand.pr_no = formal_pr
        demand.updated_at = network_beijing_now()
    record.status = IMPORTED
    record.imported_pr_no = formal_pr
    record.note = "已由用户确认金蝶保存成功"
    session.commit()
    return {"document_no": record.document_no, "pr_no": formal_pr, "item_count": len(items), "status": record.status}
