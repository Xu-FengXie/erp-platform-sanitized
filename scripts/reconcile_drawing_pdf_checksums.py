"""Reconcile pending PDF checksums against a trusted original upload package."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import pymupdf

from app.database import PROJECT_DIR
from app.drawing_uploads import extract_package


def pdf_objects(payload: bytes) -> tuple | None:
    """Compare decoded objects, excluding variable envelope metadata keys."""
    try:
        with pymupdf.open(stream=payload, filetype="pdf") as pdf:
            if pdf.needs_pass or pdf.is_repaired or not pdf.page_count:
                return None
            info_kind, info_value = pdf.xref_get_key(-1, "Info")
            info = int(info_value.split()[0]) if info_kind == "xref" else -1
            objects = []
            for xref in range(1, pdf.xref_length()):
                if xref == info:
                    objects.append(tuple((key, pdf.xref_get_key(xref, key))
                                         for key in sorted(pdf.xref_get_keys(xref))
                                         if key != "_ENC_FID" and not key.startswith("_ENC_FLOW_")))
                else:
                    objects.append((pdf.xref_object(xref), pdf.xref_stream_raw(xref)))
            trailer = tuple((key, pdf.xref_get_key(-1, key)) for key in ("Root", "Info", "ID"))
            return trailer, tuple(objects)
    except (RuntimeError, ValueError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("report_dir", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    root = PROJECT_DIR.resolve()
    library = (root / "data" / "drawings").resolve()
    db = root / "data" / "materials.db"
    mode = "rw" if args.apply else "ro"
    changed = []
    report = []

    args.report_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="drawing-source-", dir=root / "data") as temp:
        folder = Path(temp)
        extract_package(args.archive.resolve(strict=True), folder)
        references: dict[str, list[Path]] = {}
        for source in folder.rglob("*"):
            if not source.is_symlink() and source.is_file() and source.suffix.casefold() == ".pdf":
                references.setdefault(source.name.casefold(), []).append(source)

        with sqlite3.connect(f"{db.as_uri()}?mode={mode}", uri=True, timeout=15) as connection:
            rows = connection.execute("""
                SELECT d.drawing_no, f.id, f.drawing_id, f.revision, f.original_filename,
                       f.storage_path, f.sha256, f.file_size
                FROM drawing_files f JOIN drawings d ON d.id=f.drawing_id
                WHERE f.status='待生效' AND f.file_type='pdf'
                  AND f.deleted_at IS NULL AND d.deleted_at IS NULL
                ORDER BY d.drawing_no, f.id
            """).fetchall()
            for number, file_id, drawing_id, revision, name, relative, previous, size in rows:
                path = (root / relative).resolve()
                if not path.is_relative_to(library):
                    raise ValueError(f"Drawing path is outside the library: {path}")
                actual = path.read_bytes() if path.is_file() else b""
                digest = sha256(actual).hexdigest() if actual else ""
                if digest == previous and len(actual) == size:
                    continue
                candidates = references.get(name.casefold(), [])
                signature = pdf_objects(actual) if actual and len(candidates) == 1 else None
                verified = signature is not None and pdf_objects(candidates[0].read_bytes()) == signature
                report.append((number, revision, file_id, "原件一致" if verified else "未验证", size,
                               len(actual), previous, digest, relative))
                if verified:
                    changed.append((drawing_id, file_id, path, relative, digest, len(actual), previous, size))

            if args.apply and changed:
                backup = args.report_dir / "materials-before.sqlite"
                if backup.exists():
                    raise FileExistsError(backup)
                with sqlite3.connect(backup) as copy:
                    connection.backup(copy)
                    if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise RuntimeError("Database backup verification failed")
                connection.execute("BEGIN IMMEDIATE")
                now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None).isoformat(sep=" ")
                for drawing_id, file_id, path, relative, digest, size, previous, previous_size in changed:
                    if sha256(path.read_bytes()).hexdigest() != digest:
                        raise RuntimeError(f"File changed during reconciliation: {file_id}")
                    updated = connection.execute("""
                        UPDATE drawing_files SET sha256=?, file_size=?
                        WHERE id=? AND storage_path=? AND sha256=? AND file_size=? AND file_type='pdf'
                          AND status='待生效' AND deleted_at IS NULL
                    """, (digest, size, file_id, relative, previous, previous_size))
                    if updated.rowcount != 1:
                        raise RuntimeError(f"Drawing changed during reconciliation: {file_id}")
                    connection.execute("""
                        INSERT INTO drawing_audit_logs
                            (drawing_id, action_type, operator, before_data, after_data, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (drawing_id, "校验记录修复", "系统维护",
                          json.dumps(dict(file_id=file_id, sha256=previous, file_size=previous_size)),
                          json.dumps(dict(file_id=file_id, sha256=digest, file_size=size, source=args.archive.name),
                                     ensure_ascii=False), now))
                connection.commit()

    with (args.report_dir / ("applied.csv" if args.apply else "preview.csv")).open(
        "x", encoding="utf-8-sig", newline="",
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(("图号", "版本", "文件ID", "核对结果", "旧大小", "实际大小",
                         "旧SHA256", "实际SHA256", "路径"))
        writer.writerows(report)
    print(f"verified={len(changed)}, unverified={len(report) - len(changed)}, applied={len(changed) if args.apply else 0}")


if __name__ == "__main__":
    main()
