from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app.database import DB_PATH, SessionLocal, init_db  # noqa: E402
from app.main import PurchaseRequisitionCreateRequest, create_purchase_requisition_record  # noqa: E402
from app.models import Material, PurchaseRequisition  # noqa: E402
from app.legacy_purchase_import import parse_legacy_purchase_workbook  # noqa: E402


def backup_database() -> Path:
    backup_dir = DB_PATH.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"materials_before_legacy_purchase_{datetime.now():%Y%m%d_%H%M%S}.db"
    source = sqlite3.connect(DB_PATH)
    destination = sqlite3.connect(backup_path)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return backup_path


def main() -> int:
    parser = argparse.ArgumentParser(description="将业务示例.xlsm中的物料请购按OA流程号录入平台")
    parser.add_argument("source", type=Path)
    parser.add_argument("--apply", action="store_true", help="实际写入数据库；不加时只预检")
    args = parser.parse_args()

    if not args.source.exists():
        raise SystemExit(f"文件不存在：{args.source}")
    init_db()
    session = SessionLocal()
    try:
        material_codes = set(session.scalars(select(Material.code)).all())
        parsed = parse_legacy_purchase_workbook(args.source, material_codes)
        existing_numbers = set(session.scalars(select(PurchaseRequisition.request_no)).all())
        pending_groups = [group for group in parsed.groups if group.request_no not in existing_numbers]
        skipped_existing = [group.request_no for group in parsed.groups if group.request_no in existing_numbers]
        payloads = [
            PurchaseRequisitionCreateRequest.model_validate(group.to_payload(args.source.name))
            for group in pending_groups
        ]

        summary: dict[str, object] = {
            "mode": "apply" if args.apply else "dry-run",
            "source": str(args.source),
            "parsed_requests": len(parsed.groups),
            "parsed_lines": sum(len(group.items) for group in parsed.groups),
            "pending_requests": len(pending_groups),
            "pending_lines": sum(len(group.items) for group in pending_groups),
            "skipped_existing": skipped_existing,
            "issues": [
                {
                    "oa_flow_no": issue.oa_flow_no,
                    "source_rows": issue.source_rows,
                    "message": issue.message,
                }
                for issue in parsed.issues
            ],
        }
        if not args.apply:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        backup_path = backup_database() if pending_groups else None
        imported: list[str] = []
        failures: list[dict[str, str]] = []
        for group, payload in zip(pending_groups, payloads, strict=True):
            try:
                create_purchase_requisition_record(session, payload)
                imported.append(group.request_no)
            except Exception as exc:  # Keep the remaining valid OA groups importable and report the exact failure.
                session.rollback()
                failures.append({"request_no": group.request_no, "error": str(exc)})
        summary.update(
            {
                "backup": str(backup_path) if backup_path else "",
                "imported_requests": len(imported),
                "imported_request_numbers": imported,
                "failures": failures,
            }
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1 if failures else 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
