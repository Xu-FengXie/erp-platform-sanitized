"""Prepare release PDFs for existing drawings. Does not write to the database."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from pathlib import Path
import sqlite3

from app.drawing_preview import (
    DrawingPdfFontError, copy_drawing_pdf_atomically, drawing_pdf_digest, drawing_pdf_original,
    prepare_drawing_release_pdf, replace_drawing_pdf,
)


def replace_library_file(
    connection: sqlite3.Connection, *, file_id: int, path: str, database_digest: str,
    original_digest: str, source: Path, target: Path, data_dir: Path,
) -> None:
    backup = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        record = connection.execute(
            "SELECT storage_path, sha256 FROM drawing_files WHERE id=? AND deleted_at IS NULL AND file_type='pdf'",
            (file_id,),
        ).fetchone()
        if record != (path, database_digest):
            raise DrawingPdfFontError("图纸记录已变更，请重新扫描")
        size, digest = target.stat().st_size, drawing_pdf_digest(target)
        backup = replace_drawing_pdf(source, target, file_id, original_digest, data_dir)
        connection.execute("UPDATE drawing_files SET sha256=?, file_size=? WHERE id=?", (digest, size, file_id))
        if drawing_pdf_digest(source) != digest or source.stat().st_size != size:
            raise DrawingPdfFontError("替换后的文件校验失败")
        connection.commit()
    except Exception:
        try:
            if backup is not None:
                copy_drawing_pdf_atomically(backup, source)
        finally:
            connection.rollback()
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--replace", action="store_true", help="Back up each original and replace it in the library")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    data_dir = root / "data"
    mode = "rw" if args.replace else "ro"
    with sqlite3.connect(f"{(data_dir / 'materials.db').as_uri()}?mode={mode}", uri=True, timeout=15) as connection:
        process_library(connection, root, args.report, replace=args.replace)


def process_library(connection: sqlite3.Connection, root: Path, report: Path, *, replace: bool) -> None:
    data_dir = root / "data"
    rows = connection.execute("""
        SELECT d.drawing_no, f.id, f.revision, f.status, f.original_filename, f.storage_path, f.sha256, f.file_size
          FROM drawing_files f JOIN drawings d ON d.id = f.drawing_id
         WHERE f.file_type = 'pdf' AND f.deleted_at IS NULL AND d.deleted_at IS NULL
         ORDER BY f.status, d.drawing_no, f.id
    """).fetchall()
    counts: Counter[str] = Counter()
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("图号", "文件ID", "版本", "状态", "文件名", "处理结果", "说明", "原件校验",
                         "库内路径", "备份路径", "旧库SHA256", "旧库大小", "备份SHA256", "新库SHA256"))
        for number, file_id, revision, status, name, path, digest, size in rows:
            source = root / path
            integrity = current_digest = new_digest = backup_path = ""
            try:
                current_digest = drawing_pdf_digest(source)
                integrity = "一致" if current_digest == digest else "与历史校验码不一致"
                target = prepare_drawing_release_pdf(source, current_digest, data_dir)
                result, detail = ("已补齐", "") if target != source else ("无需补齐", "")
                if replace and target != source:
                    replace_library_file(
                        connection, file_id=file_id, path=path, database_digest=digest,
                        original_digest=current_digest, source=source, target=target, data_dir=data_dir,
                    )
                    result, new_digest = "已替换", drawing_pdf_digest(target)
                    backup_path = str(drawing_pdf_original(file_id, current_digest, data_dir))
            except (DrawingPdfFontError, OSError, sqlite3.Error) as exc:
                result, detail = "待处理", str(exc)
            counts[result] += 1
            writer.writerow((number, file_id, revision, status, name, result, detail, integrity,
                             path, backup_path, digest, size, current_digest, new_digest))
            if result == "已替换":
                file.flush()
    print(f"PDF: {len(rows)}; {dict(counts)}", flush=True)
    print(report.resolve(), flush=True)


if __name__ == "__main__":
    main()
