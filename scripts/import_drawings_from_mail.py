from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from app.database import SessionLocal, init_db
from app.drawing_import import import_drawing_directory


def main() -> int:
    parser = argparse.ArgumentParser(description="导入邮件目录中的图纸文件")
    parser.add_argument("source", type=Path)
    parser.add_argument("--report-dir", type=Path, default=Path("outputs/drawing_import"))
    args = parser.parse_args()
    init_db()
    args.report_dir.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as session:
        result = import_drawing_directory(session, args.source)
    (args.report_dir / "drawing_import_report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rows = result.pop("report_rows", [])
    fieldnames = sorted({key for row in rows for key in row})
    with (args.report_dir / "drawing_import_report.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"报告：{(args.report_dir / 'drawing_import_report.json').resolve()}")
    print(f"明细：{(args.report_dir / 'drawing_import_report.csv').resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
