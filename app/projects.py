from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import re
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.models import Project
from app.time_utils import network_beijing_now


SELECTABLE_PROJECT_STATUSES = frozenset({"进行中", "已结项"})


PROJECT_HEADER_ALIASES = {
    "source_code": ("代码", "内部代码"),
    "project_name": ("名称", "项目名称"),
    "full_name": ("全名", "项目全名"),
    "project_code": ("项目代码", "项目编号", "项目号"),
    "start_date": ("立项时间", "开始时间", "启动时间"),
    "completion_date": ("结项时间", "完成时间", "关闭时间"),
    "auditor": ("审核人",),
    "created_at_source": ("创建时间",),
    "created_by": ("创建人",),
    "modified_at_source": ("修改时间", "更新时间"),
    "modified_by": ("修改人", "更新人"),
    "disabled_at": ("禁用时间",),
    "disabled_by": ("禁用人",),
}


def normalize_project_header(value: Any) -> str:
    return re.sub(r"[\s：:]", "", clean_text(value)).casefold()


def resolve_project_headers(values: list[Any]) -> dict[str, int]:
    normalized = [normalize_project_header(value) for value in values]
    result: dict[str, int] = {}
    for field, aliases in PROJECT_HEADER_ALIASES.items():
        alias_values = {normalize_project_header(alias) for alias in aliases}
        for index, header in enumerate(normalized):
            if header in alias_values:
                result[field] = index
                break
    return result


def project_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean_text(value)
    if not text:
        return None
    normalized = re.sub(r"[年/.]", "-", text).replace("月", "-").replace("日", "")
    normalized = normalized.split(" ", 1)[0].strip("-")
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m%d"):
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            continue
    return None


def project_date_text(value: Any) -> str:
    parsed = project_date(value)
    return parsed.isoformat() if parsed else clean_text(value)


def project_status(project: Project | dict[str, Any], today: date | None = None) -> str:
    get = project.get if isinstance(project, dict) else lambda key, default="": getattr(project, key, default)
    current = today or network_beijing_now().date()
    if clean_text(get("disabled_at")):
        return "已禁用"
    if clean_text(get("completion_date")):
        return "已结项"
    started = project_date(get("start_date"))
    if not started or started > current:
        return "未开始"
    return "进行中"


def project_to_dict(project: Project, today: date | None = None) -> dict[str, Any]:
    status = project_status(project, today)
    selectable_override = getattr(project, "selectable_override", None)
    is_selectable = (
        bool(selectable_override)
        if selectable_override is not None
        else status in SELECTABLE_PROJECT_STATUSES
    )
    return {
        column.name: getattr(project, column.name)
        for column in Project.__table__.columns
    } | {
        "status": status,
        "is_active": status == "进行中",
        "is_selectable": is_selectable,
    }


def read_project_workbook(path: Path) -> list[dict[str, Any]]:
    source = Path(path)
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        sheet = workbook["项目"] if "项目" in workbook.sheetnames else workbook.active
        header_row = 0
        header_map: dict[str, int] = {}
        for row_index in range(1, min(sheet.max_row or 1, 12) + 1):
            values = [cell.value for cell in sheet[row_index]]
            candidate = resolve_project_headers(values)
            if {"project_code", "project_name"} <= set(candidate) and len(candidate) > len(header_map):
                header_row = row_index
                header_map = candidate
        if not header_row:
            raise ValueError("项目文件未识别到项目代码和项目名称表头")

        rows: list[dict[str, Any]] = []
        for source_row, values in enumerate(
            sheet.iter_rows(min_row=header_row + 1, values_only=True),
            start=header_row + 1,
        ):
            def value(field: str) -> Any:
                index = header_map.get(field)
                return values[index] if index is not None and index < len(values) else ""

            project_code = clean_text(value("project_code"))
            project_name = clean_text(value("project_name"))
            if not project_code and not project_name:
                continue
            if not project_code:
                raise ValueError(f"项目文件第 {source_row} 行缺少项目代码")
            row = {
                "source_code": clean_text(value("source_code")),
                "project_code": project_code,
                "project_name": project_name,
                "full_name": clean_text(value("full_name")) or project_name,
                "start_date": project_date_text(value("start_date")),
                "completion_date": project_date_text(value("completion_date")),
                "auditor": clean_text(value("auditor")),
                "created_at_source": clean_text(value("created_at_source")),
                "created_by": clean_text(value("created_by")),
                "modified_at_source": clean_text(value("modified_at_source")),
                "modified_by": clean_text(value("modified_by")),
                "disabled_at": clean_text(value("disabled_at")),
                "disabled_by": clean_text(value("disabled_by")),
                "source_sheet": sheet.title,
                "source_row": source_row,
            }
            row["status"] = project_status(row)
            rows.append(row)
        if not rows:
            raise ValueError("项目文件中没有可导入的数据")
        codes = [row["project_code"] for row in rows]
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        if duplicates:
            raise ValueError(f"项目代码重复：{'、'.join(duplicates[:10])}")
        return rows
    finally:
        workbook.close()


def refresh_project_master_data(
    session: Session,
    path: Path,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    source = Path(path)
    rows = read_project_workbook(source)
    current = today or network_beijing_now().date()
    imported_at = network_beijing_now()
    existing = {
        project.project_code: project
        for project in session.scalars(select(Project)).all()
    }
    source_codes: set[str] = set()
    for row in rows:
        source_codes.add(row["project_code"])
        row["status"] = project_status(row, current)
        project = existing.get(row["project_code"])
        if project is not None and bool(getattr(project, "manual_override", False)):
            continue
        if project is None:
            project = Project(project_code=row["project_code"])
            session.add(project)
        for field, value in row.items():
            setattr(project, field, value)
        project.source_file = str(source)
        project.imported_at = imported_at
        project.manual_override = False
        project.selectable_override = None
        project.managed_by = ""
        project.managed_at = None
    for code, project in existing.items():
        if code not in source_codes and not bool(getattr(project, "manual_override", False)):
            session.delete(project)
    session.commit()
    statuses = [project_status(row, current) for row in rows]
    return {
        "total": len(rows),
        "active": statuses.count("进行中"),
        "closed": statuses.count("已结项"),
        "not_started": statuses.count("未开始"),
        "disabled": statuses.count("已禁用"),
        "source_file": str(source),
        "sheet": rows[0]["source_sheet"],
    }


def list_project_rows(
    session: Session,
    *,
    active_only: bool = False,
    selectable_only: bool = False,
    query: str = "",
    status: str = "",
    limit: int = 1000,
    today: date | None = None,
) -> dict[str, Any]:
    query = clean_text(query)
    stmt = select(Project)
    if query:
        pattern = f"%{query}%"
        stmt = stmt.where(or_(
            Project.project_code.like(pattern),
            Project.project_name.like(pattern),
            Project.full_name.like(pattern),
            Project.source_code.like(pattern),
        ))
    projects = session.scalars(stmt.order_by(Project.project_code).limit(max(1, min(limit, 5000)))).all()
    rows = [project_to_dict(project, today) for project in projects]
    if active_only:
        rows = [row for row in rows if row["is_active"]]
    if selectable_only:
        rows = [row for row in rows if row["is_selectable"]]
    if clean_text(status):
        rows = [row for row in rows if row["status"] == clean_text(status)]
    all_rows = [project_to_dict(project, today) for project in session.scalars(select(Project)).all()]
    status_counts: dict[str, int] = {}
    for row in all_rows:
        status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
    return {
        "rows": rows,
        "total": len(rows),
        "source_total": len(all_rows),
        "active_count": status_counts.get("进行中", 0),
        "selectable_count": sum(1 for row in all_rows if row["is_selectable"]),
        "status_counts": status_counts,
    }


def _project_reference_key(value: Any) -> str:
    return re.sub(r"\s+", " ", clean_text(value)).casefold()


def resolve_project_reference(
    session: Session,
    project_no: str = "",
    project_name: str = "",
) -> dict[str, Any]:
    """Resolve source project values to the project master without losing raw input."""
    raw_no = clean_text(project_no)
    raw_name = clean_text(project_name)
    code_key = _project_reference_key(raw_no)
    name_key = _project_reference_key(raw_name)
    projects = list(session.scalars(select(Project)).all())

    code_matches = [
        project for project in projects
        if code_key and code_key in {
            _project_reference_key(project.project_code),
            _project_reference_key(project.source_code),
        }
    ]
    name_matches = [
        project for project in projects
        if name_key and name_key in {
            _project_reference_key(project.project_name),
            _project_reference_key(project.full_name),
        }
    ]

    candidates: list[Project]
    match_field = ""
    if code_matches and name_matches:
        code_ids = {project.id for project in code_matches}
        name_ids = {project.id for project in name_matches}
        if code_ids != name_ids:
            return {
                "matched": False,
                "project_no": raw_no,
                "project_name": raw_name,
                "match_field": "冲突",
                "message": "项目代码与项目名称不属于同一项目",
            }
        candidates = [project for project in code_matches if project.id in name_ids]
        match_field = "代码+名称"
    elif code_matches:
        candidates = code_matches
        match_field = "代码"
    elif name_matches:
        candidates = name_matches
        match_field = "名称"
    else:
        return {
            "matched": False,
            "project_no": raw_no,
            "project_name": raw_name,
            "match_field": "",
            "message": "未在项目清单中找到对应项目" if (raw_no or raw_name) else "未提供项目",
        }

    unique = {project.id: project for project in candidates}
    if len(unique) != 1:
        return {
            "matched": False,
            "project_no": raw_no,
            "project_name": raw_name,
            "match_field": "重复",
            "message": "项目引用对应多个项目，需人工核对",
        }
    project = next(iter(unique.values()))
    return {
        "matched": True,
        "project_no": clean_text(project.project_code),
        "project_name": clean_text(project.project_name or project.full_name),
        "match_field": match_field,
        "message": "",
    }


PROJECT_MANAGED_FIELDS = (
    "project_name",
    "full_name",
    "start_date",
    "completion_date",
    "auditor",
)


def create_managed_project(
    session: Session,
    values: dict[str, Any],
    *,
    operator: str = "PMC",
) -> Project:
    project_code = clean_text(values.get("project_code"))
    project_name = clean_text(values.get("project_name"))
    if not project_code:
        raise ValueError("项目代码不能为空")
    if not project_name:
        raise ValueError("项目名称不能为空")
    if session.scalar(select(Project).where(Project.project_code == project_code)) is not None:
        raise ValueError(f"项目代码已存在：{project_code}")
    now = network_beijing_now()
    project = Project(
        project_code=project_code,
        project_name=project_name,
        full_name=clean_text(values.get("full_name")) or project_name,
        start_date=project_date_text(values.get("start_date")),
        completion_date=project_date_text(values.get("completion_date")),
        auditor=clean_text(values.get("auditor")),
        source_code=clean_text(values.get("source_code")) or project_code,
        source_file="系统项目明细管理",
        source_sheet="手动维护",
        imported_at=now,
        manual_override=True,
        selectable_override=bool(values.get("is_selectable", True)),
        managed_by=clean_text(operator) or "PMC",
        managed_at=now,
    )
    project.status = project_status(project)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def update_managed_project(
    session: Session,
    project_code: str,
    values: dict[str, Any],
    *,
    operator: str = "PMC",
) -> Project:
    code = clean_text(project_code)
    project = session.scalar(select(Project).where(Project.project_code == code))
    if project is None:
        raise ValueError(f"项目不存在：{code}")
    for field in PROJECT_MANAGED_FIELDS:
        if field not in values or values[field] is None:
            continue
        value = project_date_text(values[field]) if field in {"start_date", "completion_date"} else clean_text(values[field])
        setattr(project, field, value)
    if not clean_text(project.project_name):
        raise ValueError("项目名称不能为空")
    if not clean_text(project.full_name):
        project.full_name = project.project_name
    if "is_selectable" in values and values["is_selectable"] is not None:
        project.selectable_override = bool(values["is_selectable"])
    project.manual_override = True
    project.managed_by = clean_text(operator) or "PMC"
    project.managed_at = network_beijing_now()
    project.status = project_status(project)
    session.commit()
    session.refresh(project)
    return project


def require_selectable_project(
    session: Session,
    project_code: str = "",
    project_name: str = "",
    *,
    today: date | None = None,
) -> Project:
    code = clean_text(project_code)
    name = clean_text(project_name)
    if not code and not name:
        raise ValueError("必须选择进行中或已结项的项目")
    project = None
    if code:
        project = session.scalar(select(Project).where(or_(
            Project.project_code == code,
            Project.source_code == code,
        )))
        if project is None and " " in code:
            first = code.split(" ", 1)[0]
            project = session.scalar(select(Project).where(Project.project_code == first))
    if project is None and name:
        project = session.scalar(select(Project).where(or_(
            Project.project_name == name,
            Project.full_name == name,
        )))
    if project is None and code:
        project = session.scalar(select(Project).where(or_(
            Project.project_name == code,
            Project.full_name == code,
        )))
    if project is None:
        raise ValueError(f"项目不存在或尚未同步：{code or name}")
    status_value = project_status(project, today)
    if not project_to_dict(project, today).get("is_selectable"):
        raise ValueError(
            f"项目 {project.project_code} {project.project_name} 当前状态为{status_value}，"
            "当前未启用为请购用途可选项"
        )
    return project


def require_active_project(
    session: Session,
    project_code: str = "",
    project_name: str = "",
    *,
    today: date | None = None,
) -> Project:
    """兼容旧调用；当前可选项目包括进行中和已结项。"""
    return require_selectable_project(session, project_code, project_name, today=today)


def normalize_project_remark(
    project: Project | dict[str, Any],
    remark: str = "",
    *,
    today: date | None = None,
) -> str:
    text = clean_text(remark)
    if project_status(project, today) != "已结项":
        return text
    if not text or text == "无":
        return "生产备料"
    if text == "备料":
        return "生产备料"
    if re.search(r"[；;]\s*备料\s*$", text):
        return re.sub(r"[；;]\s*备料\s*$", "；生产备料", text)
    if "生产备料" in text:
        return text
    return f"{text}；生产备料"
