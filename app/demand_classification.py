from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.drawing_group_settings import drawing_prefixes, group_settings
from app.drawing_import import drawing_no_key, parse_drawing_filename
from app.material_master import normalize_material_lookup_code
from app.models import Drawing, Material, Project


CLASSIFICATION_OPTIONS = {"is_custom": ("是", "否"), "demand_kind": ("生产", "研发", "售后")}
PROJECT_DEMAND_KIND = {"进行中": "研发", "未开始": "生产", "已结项": "生产"}


@dataclass(frozen=True)
class ClassificationInput:
    code: str
    spec: str
    projects: tuple[str, ...]


def classification_defaults(
    session: Session, rows: list[ClassificationInput], *, projects: list[Project] | None = None,
) -> list[dict[str, str]]:
    if not rows:
        return []
    if projects is None:
        projects = list(session.scalars(select(Project)))
    project_codes = {clean_text(p.project_code).casefold(): p for p in projects}
    project_names: dict[str, Project | None] = {}
    for project in projects:
        name = clean_text(project.project_name).casefold()
        if name:
            project_names[name] = None if name in project_names else project

    codes = sorted({normalize_material_lookup_code(row.code) for row in rows} - {""})
    masters: dict[str, tuple[str, str]] = {}
    for start in range(0, len(codes), 500):
        masters.update({code: (spec, drawing_no) for code, spec, drawing_no in session.execute(
            select(Material.code, Material.spec, Material.drawing_no).where(Material.code.in_(codes[start:start + 500]))
        )})
    specs = [clean_text(row.spec) or clean_text(masters.get(normalize_material_lookup_code(row.code), ("", ""))[0])
             for row in rows]
    keys = sorted({drawing_no_key(spec) for spec in specs} - {""})
    known = set()
    for start in range(0, len(keys), 500):
        known.update(session.scalars(select(Drawing.drawing_no_key).where(
            Drawing.drawing_no_key.in_(keys[start:start + 500]), Drawing.deleted_at.is_(None),
        )))
    prefixes = drawing_prefixes(group_settings(session)["groups"]) if keys else []
    recognized = {}
    for spec in set(specs) - {""}:
        # Require the entire model to be a drawing number, not a substring in a vendor model.
        key = drawing_no_key(spec)
        parsed = None if key in known else parse_drawing_filename(f"{spec}.pdf", drawing_prefixes=prefixes)
        recognized[spec] = key in known or bool(parsed and drawing_no_key(parsed["drawing_no"]) == key)

    result = []
    for row, spec in zip(rows, specs, strict=True):
        project = None
        for reference in row.projects:
            key = clean_text(reference).casefold()
            project = (project_codes.get(key) or project_names.get(key)) if key else None
            if project is not None:
                break
        linked = clean_text(masters.get(normalize_material_lookup_code(row.code), ("", ""))[1])
        result.append({
            "is_custom": "是" if linked or recognized.get(spec) else "否",
            "demand_kind": PROJECT_DEMAND_KIND.get(project.status, "") if project else "",
        })
    return result
