"""Safely refresh draft single-level module BOMs without deleting assembled BOMs."""

from __future__ import annotations
import os

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app.database import DB_PATH, SessionLocal, init_db
from app.main import (
    BomHeaderDraft,
    BomImportDefinition,
    BomItem,
    BomHeader,
    BomImportPackage,
    consolidate_draft_definition_items,
    deduplicate_bom_definitions,
    ensure_bom_structure_acyclic,
    read_bom_import_package,
    synchronize_bom_material_attributes,
)
from app.models import BomImportBatch


DRAFT_DIR = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "bom"
LEGACY_DRAFT_DIR = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom"
BACKUP_DIR = PROJECT_DIR / "data" / "backups"
OUTPUT_DIR = PROJECT_DIR / "output"


def clean_text(value: Any) -> str:
    return str(value or "").strip()


def merge_remarks(*remarks: str) -> str:
    parts: list[str] = []
    for remark in remarks:
        for part in clean_text(remark).replace("；", ";").split(";"):
            part = clean_text(part)
            if part and part not in parts:
                parts.append(part)
    return "；".join(parts)


def item_key(item: BomItem) -> tuple[str, str]:
    return clean_text(item.level) or "1", clean_text(item.child_code)


def definition_identity(definition: BomImportDefinition) -> tuple[str, str]:
    header = definition.header
    code = clean_text(header.structure_code)
    if code and not code.startswith("DRAFT."):
        return "code", code
    return "source", f"{clean_text(header.source_file)}\x00{clean_text(header.source_sheet)}"


def consolidate_safe_definitions(
    definitions: list[BomImportDefinition],
) -> tuple[list[BomImportDefinition], list[dict[str, Any]]]:
    """Merge exact duplicate module definitions, rejecting code/quantity conflicts."""
    grouped: dict[tuple[str, str], BomImportDefinition] = {}
    conflicts: list[dict[str, Any]] = []
    for definition in definitions:
        consolidate_draft_definition_items(definition)
        key = definition_identity(definition)
        previous = grouped.get(key)
        if previous is None:
            grouped[key] = definition
            continue

        previous_items = {item_key(item): item for item in previous.items if clean_text(item.child_code)}
        current_items = {item_key(item): item for item in definition.items if clean_text(item.child_code)}
        mismatch: list[dict[str, Any]] = []
        for child_key in sorted(set(previous_items) | set(current_items)):
            left = previous_items.get(child_key)
            right = current_items.get(child_key)
            if left is None or right is None:
                mismatch.append({
                    "key": child_key,
                    "reason": "子物料代码集合不同",
                    "left": left.child_code if left else "",
                    "right": right.child_code if right else "",
                })
                continue
            if clean_text(left.quantity) != clean_text(right.quantity):
                mismatch.append({
                    "key": child_key,
                    "reason": "数量不同",
                    "left": clean_text(left.quantity),
                    "right": clean_text(right.quantity),
                })
        if mismatch:
            conflicts.append({
                "identity": key[1],
                "structure_code": clean_text(previous.header.structure_code),
                "files": [clean_text(previous.header.source_file), clean_text(definition.header.source_file)],
                "mismatches": mismatch,
            })
            continue

        for child_key, left in previous_items.items():
            right = current_items.get(child_key)
            if right is not None:
                left.remark = merge_remarks(left.remark, right.remark)
        previous.header.source_file = merge_remarks(previous.header.source_file, definition.header.source_file)
    return list(grouped.values()) if not conflicts else [], conflicts


def load_draft_definitions(draft_dir: Path = DRAFT_DIR) -> tuple[list[BomImportDefinition], dict[str, Any]]:
    draft_dir = Path(draft_dir)
    if not any(draft_dir.glob("*.xlsx")) and LEGACY_DRAFT_DIR.is_dir():
        draft_dir = LEGACY_DRAFT_DIR
    paths = sorted(
        (path for path in draft_dir.glob("*.xlsx") if not path.name.startswith("~$")),
        key=lambda path: (path.stat().st_mtime, path.name.casefold()),
        reverse=True,
    )
    definitions: list[BomImportDefinition] = []
    skipped_rows = 0
    source_files: list[str] = []
    for path in paths:
        package = read_bom_import_package(path.read_bytes(), path.name)
        # Some draft workbooks use the sheet name as the BOM code and omit a
        # code in the parsed header. Recover the code from the filename/sheet.
        filename_code = re.match(r"^(\d+(?:\.[A-Za-z]+|\.[A-Za-z0-9]+)*\.\d+)", path.stem)
        for definition in package.definitions:
            if not clean_text(definition.header.structure_code) and filename_code:
                definition.header.structure_code = filename_code.group(1)
            if not clean_text(definition.header.parent_name) and path.stem.startswith(filename_code.group(1) if filename_code else "__never__"):
                definition.header.parent_name = clean_text(path.stem[len(filename_code.group(1)):].strip()) or definition.header.parent_name
        definitions.extend(package.definitions)
        skipped_rows += package.skipped_rows
        source_files.append(path.name)
    if not definitions:
        raise ValueError(f"未在草稿目录找到可识别的BOM：{draft_dir}")
    definitions, conflicts = consolidate_safe_definitions(definitions)
    if conflicts:
        raise ValueError("草稿BOM存在代码或数量冲突，已停止同步，请先核对：" + json.dumps(conflicts, ensure_ascii=False))
    return definitions, {
        "source_files": source_files,
        "skipped_rows": skipped_rows,
        "definition_count": len(definitions),
    }


def backup_database() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"materials_before_safe_draft_bom_{datetime.now():%Y%m%d_%H%M%S}.db"
    source = sqlite3.connect(DB_PATH)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return target


def _header_has_bom_children(
    header: BomHeader,
    rows_by_header: dict[int, list[BomItem]],
    known_bom_codes: set[str],
) -> bool:
    return any(
        clean_text(row.child_code) in known_bom_codes
        for row in rows_by_header.get(header.id, [])
        if clean_text(row.child_code)
    )


def _definition_has_bom_children(
    definition: BomImportDefinition,
    known_bom_codes: set[str],
) -> bool:
    definition_code = clean_text(definition.header.structure_code)
    return any(
        clean_text(item.child_code) in known_bom_codes
        and clean_text(item.child_code) != definition_code
        for item in definition.items
        if clean_text(item.child_code)
    )


def _is_safe_refresh_target(
    header: BomHeader,
    definition: BomImportDefinition,
    rows_by_header: dict[int, list[BomItem]],
    known_bom_codes: set[str],
) -> bool:
    """Only source-owned single-level draft headers may be refreshed."""
    if _header_has_bom_children(header, rows_by_header, known_bom_codes):
        return False
    if clean_text(header.source_format) == "草稿模块BOM":
        return True
    return (
        clean_text(header.source_file) == clean_text(definition.header.source_file)
        and clean_text(header.source_sheet) == clean_text(definition.header.source_sheet)
    )


def _find_existing_header(
    session: Session,
    definition: BomImportDefinition,
    headers: list[BomHeader],
    rows_by_header: dict[int, list[BomItem]],
    known_bom_codes: set[str],
) -> tuple[BomHeader | None, str]:
    if _definition_has_bom_children(definition, known_bom_codes):
        return None, "草稿包含子级BOM，已保护并跳过"
    incoming_code = clean_text(definition.header.structure_code)
    candidates = [
        header for header in headers
        if header.is_current and clean_text(header.approval_status) != "已删除"
        and clean_text(header.structure_code) == incoming_code
    ]
    same_source = [
        header for header in headers
        if header.is_current and clean_text(header.approval_status) != "已删除"
        and clean_text(header.source_file) == clean_text(definition.header.source_file)
        and clean_text(header.source_sheet) == clean_text(definition.header.source_sheet)
    ]
    ordered = list(dict.fromkeys(candidates + same_source))
    for header in ordered:
        if _is_safe_refresh_target(header, definition, rows_by_header, known_bom_codes):
            return header, "更新已有单级模块"
    if ordered:
        return None, "代码命中已组合BOM，已保护并跳过"
    return None, "新增单级模块"


def _make_item(definition: BomImportDefinition, header: BomHeader, source_item: BomItem) -> BomItem:
    return BomItem(
        bom_header_id=header.id,
        bom_code=header.structure_code,
        bom_name=header.bom_name,
        version=header.version or "001",
        parent_code=header.structure_code,
        parent_name=header.parent_name,
        parent_spec=header.parent_spec,
        child_code=clean_text(source_item.child_code),
        child_name="",
        child_spec="",
        child_brand="",
        quantity=clean_text(source_item.quantity) or "1",
        unit="",
        level=clean_text(source_item.level) or "1",
        position=clean_text(source_item.position),
        status="未使用",
        remark=clean_text(source_item.remark),
        manual_override=False,
        source_file=clean_text(definition.header.source_file),
        source_sheet=clean_text(definition.header.source_sheet),
        source_row=source_item.source_row,
    )


def _update_header(header: BomHeader, definition: BomImportDefinition) -> None:
    draft = definition.header
    header.parent_name = clean_text(draft.parent_name) or header.parent_name
    header.parent_spec = clean_text(draft.parent_spec) or header.parent_spec
    header.bom_name = clean_text(draft.bom_name) or f"{header.structure_code} {header.parent_name} BOM".strip()
    header.source_type = "手动导入"
    header.source_format = "草稿模块BOM"
    header.source_file = clean_text(draft.source_file)
    header.source_sheet = clean_text(draft.source_sheet)
    header.version = clean_text(header.version) or clean_text(draft.version) or "001"
    header.use_status = clean_text(header.use_status) or "未使用"
    header.approval_status = clean_text(header.approval_status) or "待审批"


def _validate_replacement_graph(
    session: Session,
    replacements: dict[int, list[BomItem]],
) -> None:
    all_rows = session.scalars(select(BomItem)).all()
    rows = [row for row in all_rows if row.bom_header_id not in replacements]
    for replacement in replacements.values():
        rows.extend(replacement)
    ensure_bom_structure_acyclic(rows)


def sync_draft_module_boms(
    session: Session,
    definitions: list[BomImportDefinition],
) -> dict[str, Any]:
    """Refresh only draft module-owned rows; commit atomically or roll back."""
    definitions, conflicts = consolidate_safe_definitions(definitions)
    if conflicts:
        raise ValueError("草稿BOM存在代码或数量冲突，未执行同步")

    headers = session.scalars(select(BomHeader).order_by(BomHeader.id)).all()
    all_codes = {clean_text(header.structure_code) for header in headers if clean_text(header.structure_code)}
    rows_by_header: dict[int, list[BomItem]] = defaultdict(list)
    for row in session.scalars(select(BomItem)).all():
        if row.bom_header_id is not None:
            rows_by_header[row.bom_header_id].append(row)

    definition_codes = {
        clean_text(definition.header.structure_code)
        for definition in definitions
        if clean_text(definition.header.structure_code)
    }
    known_bom_codes = all_codes | definition_codes
    replacements: dict[int, list[BomItem]] = {}
    actions: list[dict[str, Any]] = []
    added = 0
    updated = 0
    skipped = 0
    try:
        for definition in definitions:
            header, action = _find_existing_header(session, definition, headers, rows_by_header, known_bom_codes)
            if header is None and (action.startswith("代码命中") or action.startswith("草稿包含")):
                skipped += 1
                actions.append({"structure_code": definition.header.structure_code, "action": action})
                continue
            if header is None:
                draft = definition.header
                header = BomHeader(
                    structure_code=clean_text(draft.structure_code),
                    kingdee_bom_code=clean_text(draft.kingdee_bom_code),
                    bom_name=clean_text(draft.bom_name) or f"{draft.structure_code} {draft.parent_name} BOM".strip(),
                    parent_name=clean_text(draft.parent_name),
                    parent_spec=clean_text(draft.parent_spec),
                    unit=clean_text(draft.unit) or "个",
                    product_quantity="1",
                    yield_rate="100",
                    version=clean_text(draft.version) or "001",
                    is_current=True,
                    use_status="未使用",
                    type_code="0",
                    audit_status="未审核",
                    template_remark="30",
                    approval_status="待审批",
                    source_type="手动导入",
                    source_format="草稿模块BOM",
                    source_file=clean_text(draft.source_file),
                    source_sheet=clean_text(draft.source_sheet),
                )
                session.add(header)
                session.flush()
                headers.append(header)
                all_codes.add(header.structure_code)
                added += 1
                action_name = "新增单级模块"
            else:
                _update_header(header, definition)
                updated += 1
                action_name = "更新已有单级模块"

            new_items = [_make_item(definition, header, item) for item in definition.items]
            replacements[header.id] = new_items
            actions.append({
                "structure_code": header.structure_code,
                "incoming_structure_code": definition.header.structure_code,
                "source_file": definition.header.source_file,
                "source_sheet": definition.header.source_sheet,
                "action": action_name,
                "item_count": len(new_items),
            })

        _validate_replacement_graph(session, replacements)
        for header_id, new_items in replacements.items():
            old_items = rows_by_header.get(header_id, [])
            for old_item in old_items:
                session.delete(old_item)
            session.flush()
            for new_item in new_items:
                session.add(new_item)
            session.flush()
            synchronize_bom_material_attributes(session, new_items)
        session.flush()
        session.commit()
    except Exception:
        session.rollback()
        raise

    return {
        "added_boms": added,
        "updated_boms": updated,
        "skipped_boms": skipped,
        "updated_items": sum(len(items) for items in replacements.values()),
        "actions": actions,
    }


def run_sync(draft_dir: Path | None = None) -> dict[str, Any]:
    if draft_dir is None:
        raise ValueError("桌面BOM默认关联已解除，重新导入时必须显式指定源目录")
    init_db()
    definitions, source_info = load_draft_definitions(draft_dir)
    backup_path = backup_database()
    session = SessionLocal()
    try:
        before_headers = session.query(BomHeader).count()
        before_items = session.query(BomItem).count()
        result = sync_draft_module_boms(session, definitions)
        after_headers = session.query(BomHeader).count()
        after_items = session.query(BomItem).count()
        batch = BomImportBatch(
            source_file="；".join(source_info["source_files"]),
            sheet_name="草稿bom文件夹",
            import_mode="安全更新单级模块",
            imported_rows=result["updated_items"],
            skipped_rows=source_info["skipped_rows"],
            note="仅更新草稿对应的单级模块；已组合多级BOM及父子引用保留",
        )
        session.add(batch)
        session.commit()
    finally:
        session.close()

    report = {
        "backup_path": str(backup_path),
        "draft_dir": str(draft_dir),
        "source_files": source_info["source_files"],
        "skipped_source_rows": source_info["skipped_rows"],
        "definition_count": source_info["definition_count"],
        "before": {"headers": before_headers, "items": before_items},
        "after": {"headers": after_headers, "items": after_items},
        **result,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = OUTPUT_DIR / f"draft_module_bom_sync_{datetime.now():%Y%m%d_%H%M%S}.json"
    return write_sync_report(report, report_path)


def write_sync_report(report: dict[str, Any], report_path: Path) -> dict[str, Any]:
    report = dict(report)
    report["report_path"] = str(report_path)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run_sync(), ensure_ascii=False, indent=2))
