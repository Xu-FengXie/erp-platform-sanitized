"""Backed-up one-time upgrade; verify every drawing byte before and after moving."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3

from sqlalchemy import select

from app.database import DB_PATH, PROJECT_DIR, SessionLocal, init_db
from app.main import ensure_drawing_storage_layout
from app.models import DrawingFile


import os


def main() -> None:
    backup = Path(os.getenv("DRAWING_UPGRADE_BACKUP_DIR") or (PROJECT_DIR / "data/backups/drawing-revision-import-backup"))
    with sqlite3.connect(DB_PATH) as db:
        records = db.execute("select id, storage_path, sha256 from drawing_files where deleted_at is null").fetchall()
        if not (backup / "materials-before-deploy.db").exists():
            with sqlite3.connect(backup / "materials-before-deploy.db") as target:
                db.backup(target)
    before_file = backup / "files-before-deploy.json"
    before = {int(key): value for key, value in json.loads(before_file.read_text(encoding="utf-8")).items()} if before_file.exists() else {}
    for identifier, stored_path, stored_hash in records:
        source = PROJECT_DIR / stored_path
        content = source.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        relative = Path(stored_path).relative_to("data/drawings")
        copied = backup / "drawings" / relative
        if not copied.is_file() or hashlib.sha256(copied.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"图纸备份不一致，未执行迁移：{identifier}")
        if identifier in before:
            if before[identifier]["actual_hash"] != digest:
                raise RuntimeError(f"图纸内容与首次备份不一致：{identifier}")
        else:
            before[identifier] = {"storage_path": stored_path, "stored_hash": stored_hash, "actual_hash": digest}
    (backup / "files-before-deploy.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    init_db()
    with SessionLocal() as session:
        ensure_drawing_storage_layout(session)
        files = session.scalars(select(DrawingFile).where(DrawingFile.deleted_at.is_(None))).all()
        if {item.id for item in files} != set(before):
            raise RuntimeError("图纸文件记录数量发生异常变化")
        for item in files:
            content = (PROJECT_DIR / item.storage_path).read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            if digest != before[item.id]["actual_hash"]:
                raise RuntimeError(f"迁移后内容校验失败：{item.id}")
            item.sha256 = digest
            item.file_size = len(content)
        session.commit()
        report = {"files_verified": len(files), "missing_files": 0, "changed_file_contents": 0,
                  "fingerprints_normalized": sum(row["stored_hash"] != row["actual_hash"] for row in before.values()),
                  "file_statuses": dict(Counter(item.status for item in files)),
                  "moved_files": sum(item.storage_path != before[item.id]["storage_path"] for item in files)}
    (backup / "drawing-upgrade-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
