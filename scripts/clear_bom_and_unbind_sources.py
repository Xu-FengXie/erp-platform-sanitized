"""Archive and clear BOM records without changing other business data."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import re
from typing import Any


BOM_TABLES = ("bom_items", "bom_headers", "bom_import_batches", "bom_change_records")
ROOT = Path(__file__).resolve().parents[1]


def clear_bom(db_path: Path, backup_dir: Path) -> dict[str, Any]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    snapshot = backup_dir / "materials-before.db"
    if snapshot.exists():
        raise ValueError("备份文件已存在，请使用新的备份目录")
    connection = sqlite3.connect(db_path, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN IMMEDIATE")
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
        before = {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}
        binding = connection.execute("SELECT * FROM data_source_bindings WHERE source_key='bom_master'").fetchone()
        if binding is None:
            raise ValueError("未找到BOM数据源绑定记录，已停止清空")
        archive = {name: [dict(row) for row in connection.execute(f'SELECT * FROM "{name}"')]
                   for name in BOM_TABLES}
        archive["bom_source_binding"] = dict(binding)
        sequence_path = db_path.parent / "bom_number_sequence.json"
        sequence = json.loads(sequence_path.read_text(encoding="utf-8")) if sequence_path.exists() else {"last_number": 0}
        if sequence_path.exists():
            (backup_dir / "bom-number-sequence-before.json").write_text(sequence_path.read_text(encoding="utf-8"), encoding="utf-8")
        last_number = max([int(sequence["last_number"])] + [
            int(match.group(1)) for row in archive["bom_headers"]
            if (match := re.fullmatch(r"BOM(\d+)", row["kingdee_bom_code"] or "", flags=re.I))
        ])
        with closing(sqlite3.connect(db_path)) as reader, closing(sqlite3.connect(snapshot)) as destination:
            reader.backup(destination)
        (backup_dir / "bom-records-before.json").write_text(
            json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        sequence_path.write_text(json.dumps({"last_number": last_number}, indent=2), encoding="utf-8")
        for name in BOM_TABLES:
            connection.execute(f'DELETE FROM "{name}"')
        connection.execute(
            "UPDATE data_source_bindings SET transfer_id='', last_sync_status='已解绑', "
            "last_sync_message='用户要求清空全部BOM并解除原桌面BOM数据源关联', "
            "last_synced_at=NULL, updated_at=? WHERE source_key='bom_master'",
            (datetime.now().isoformat(sep=" ", timespec="microseconds"),),
        )
        after = {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}
        assert all(after[name] == 0 for name in BOM_TABLES)
        assert all(before[name] == after[name] for name in tables if name not in BOM_TABLES)
        result = {"time": datetime.now().isoformat(timespec="seconds"), "backup": str(snapshot.resolve()),
                  "deleted": {name: before[name] for name in BOM_TABLES},
                  "remaining": {name: after[name] for name in BOM_TABLES},
                  "other_table_counts_unchanged": True, "source_status": "已解绑", "last_bom_number": last_number}
        connection.commit()
        (backup_dir / "clear-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.apply:
        parser.error("需要 --apply 才会执行清空")
    print(json.dumps(clear_bom(ROOT / "data" / "materials.db", args.backup_dir), ensure_ascii=False, indent=2))
