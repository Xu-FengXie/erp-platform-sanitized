from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app.database import DB_PATH, SessionLocal, init_db  # noqa: E402
from app.main import synchronize_all_material_dependencies  # noqa: E402
from app.models import BomChangeRecord, PurchaseRequisitionChange  # noqa: E402


def backup_database() -> Path:
    backup_dir = DB_PATH.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"materials_before_master_sync_{datetime.now():%Y%m%d_%H%M%S}.db"
    source = sqlite3.connect(DB_PATH)
    destination = sqlite3.connect(backup_path)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return backup_path


def integrity_check() -> str:
    connection = sqlite3.connect(DB_PATH)
    try:
        return str(connection.execute("PRAGMA integrity_check").fetchone()[0])
    finally:
        connection.close()


def audit_counts(session) -> dict[str, int]:
    return {
        "bom_change_records": session.scalar(select(func.count()).select_from(BomChangeRecord)) or 0,
        "purchase_requisition_changes": session.scalar(select(func.count()).select_from(PurchaseRequisitionChange)) or 0,
    }


def main() -> int:
    init_db()
    backup_path = backup_database()
    with SessionLocal() as session:
        before_audit = audit_counts(session)
        result = synchronize_all_material_dependencies(session)
        after_audit = audit_counts(session)
    output = {
        "backup": str(backup_path),
        "integrity_check": integrity_check(),
        "audit_before": before_audit,
        "audit_after": after_audit,
        "audit_unchanged": before_audit == after_audit,
        "sync": result,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if output["integrity_check"] == "ok" and output["audit_unchanged"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

