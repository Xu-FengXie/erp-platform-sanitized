"""Clear BOM records and import all single-level draft BOM workbooks."""

from __future__ import annotations
import os

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from sqlalchemy import delete, select

from app.database import DB_PATH, SessionLocal, init_db
from app.main import (
    BomChangeRecord,
    BomHeader,
    BomImportBatch,
    BomItem,
    BomImportDefinition,
    deduplicate_bom_definitions,
    draft_definition_signature,
    ensure_bom_structure_acyclic,
    read_bom_import_package,
    synchronize_bom_material_attributes,
)


DRAFT_DIR = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom"
BACKUP_DIR = PROJECT_DIR / "data" / "backups"
OUTPUT_DIR = PROJECT_DIR / "output"


def is_importable_draft_workbook(filename: str) -> bool:
    """Exclude Excel lock files created while a workbook is open."""
    return bool(filename) and not Path(filename).name.startswith("~$")


def backup_database() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"materials_before_draft_bom_{datetime.now():%Y%m%d_%H%M%S}.db"
    source = sqlite3.connect(DB_PATH)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return target


def load_draft_definitions() -> tuple[list[BomImportDefinition], int, list[str]]:
    definitions: list[BomImportDefinition] = []
    skipped_rows = 0
    source_files: list[str] = []
    for path in sorted(
        (
            path for path in DRAFT_DIR.glob("*.xlsx")
            if is_importable_draft_workbook(path.name)
        ),
        key=lambda item: (item.stat().st_mtime, item.name.casefold()),
        reverse=True,
    ):
        package = read_bom_import_package(path.read_bytes(), path.name)
        definitions.extend(package.definitions)
        skipped_rows += package.skipped_rows
        source_files.append(path.name)
    if not definitions:
        raise ValueError(f"未在草稿目录找到可识别的BOM：{DRAFT_DIR}")
    before = len(definitions)
    package = deduplicate_bom_definitions(definitions, skipped_rows)
    duplicate_definitions = before - len(package.definitions)
    return package.definitions, package.skipped_rows, source_files + [f"重复模块跳过：{duplicate_definitions}"]


def assign_versions(definitions: list[BomImportDefinition]) -> None:
    versions: dict[str, set[str]] = defaultdict(set)
    for definition in definitions:
        code = definition.header.structure_code
        wanted = definition.header.version or "001"
        if wanted not in versions[code]:
            version = wanted
        else:
            number = 2
            while f"{number:03d}" in versions[code]:
                number += 1
            version = f"{number:03d}"
        versions[code].add(version)
        definition.header.version = version
        for item in definition.items:
            item.version = version


def import_definitions(definitions: list[BomImportDefinition], skipped_rows: int, source_files: list[str]) -> dict:
    init_db()
    backup_path = backup_database()
    assign_versions(definitions)
    session = SessionLocal()
    try:
        session.execute(delete(BomChangeRecord))
        session.execute(delete(BomItem))
        session.execute(delete(BomHeader))
        session.execute(delete(BomImportBatch))

        headers: list[BomHeader] = []
        items: list[BomItem] = []
        for definition in definitions:
            draft = definition.header
            header = BomHeader(
                structure_code=draft.structure_code,
                kingdee_bom_code=draft.kingdee_bom_code,
                bom_name=draft.bom_name,
                parent_name=draft.parent_name,
                parent_spec=draft.parent_spec,
                unit=draft.unit,
                product_quantity=draft.product_quantity,
                yield_rate=draft.yield_rate,
                version=draft.version or "001",
                is_current=True,
                use_status="未使用",
                type_code=draft.type_code,
                audit_status="未审核",
                template_remark=draft.template_remark,
                jump_layer=draft.jump_layer,
                approval_status="待审批",
                source_type="手动导入",
                source_format="草稿模块BOM",
                source_file=draft.source_file,
                source_sheet=draft.source_sheet,
            )
            session.add(header)
            session.flush()
            headers.append(header)
            for item in definition.items:
                item.bom_header_id = header.id
                item.bom_code = header.structure_code
                item.bom_name = header.bom_name
                item.parent_code = header.structure_code
                item.parent_name = header.parent_name
                item.parent_spec = header.parent_spec
                item.version = header.version
                item.status = "未使用"
                session.add(item)
                items.append(item)
        session.flush()
        ensure_bom_structure_acyclic(items)
        synchronize_bom_material_attributes(session, items)
        unmatched = sum(1 for item in items if item.child_match_status != "已匹配")
        batch = BomImportBatch(
            source_file="；".join(source_files[:4]),
            sheet_name="草稿bom文件夹",
            import_mode="清空后导入",
            imported_rows=len(items),
            skipped_rows=skipped_rows,
            note=f"草稿模块BOM；{len(headers)} 个BOM；重复定义已跳过；同代码差异定义按版本区分",
        )
        session.add(batch)
        session.commit()
        result = {
            "backup_path": str(backup_path),
            "source_files": source_files,
            "imported_boms": len(headers),
            "imported_rows": len(items),
            "skipped_rows": skipped_rows,
            "unmatched_rows": unmatched,
            "versioned_codes": {
                code: sorted({header.version for header in headers if header.structure_code == code})
                for code in sorted({header.structure_code for header in headers})
                if sum(1 for header in headers if header.structure_code == code) > 1
            },
        }
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        report = OUTPUT_DIR / f"draft_bom_import_{datetime.now():%Y%m%d_%H%M%S}.json"
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["report_path"] = str(report)
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    definitions, skipped_rows, source_files = load_draft_definitions()
    result = import_definitions(definitions, skipped_rows, source_files)
    print(json.dumps(result, ensure_ascii=False, indent=2))
