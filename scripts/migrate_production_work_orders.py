from __future__ import annotations
import os

import argparse
import csv
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select

from app.database import SessionLocal
from app.models import ProductionOrder
from app.production_orders import build_production_work_order_document


def clean(value: object) -> str:
    return str(value or "").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="使用新版生产任务单模板迁移历史工单")
    parser.add_argument("--since", required=True, help="纳入迁移的起始日期（YYYY-MM-DD）")
    parser.add_argument("--folder", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "生产任务单")
    parser.add_argument("--output", type=Path, default=Path("output/production_order_template_migration"))
    args = parser.parse_args()

    folder = args.folder.resolve()
    template = folder / "生产任务单_空白模板_V0.1.docx"
    if not template.is_file():
        raise SystemExit(f"新版模板不存在：{template}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = folder / f"备份_新版替换_{timestamp}"
    backup.mkdir(parents=True, exist_ok=False)
    report_dir = args.output.resolve()
    report_dir.mkdir(parents=True, exist_ok=True)

    candidates = [p for p in folder.glob("WO*.docx") if p.resolve() != template.resolve()]
    for source in candidates:
        shutil.copy2(source, backup / source.name)

    with SessionLocal() as session:
        rows = list(session.scalars(select(ProductionOrder).order_by(ProductionOrder.work_order_no)).all())

    selected = [row for row in rows if clean(row.planned_start_date).replace("/", "-") >= args.since]
    file_names = {p.stem for p in candidates}
    generated: list[dict[str, object]] = []
    for row in selected:
        target = folder / f"{row.work_order_no}.docx"
        document = build_production_work_order_document(row, template)
        target.write_bytes(document.getvalue())
        generated.append({
            "work_order_no": row.work_order_no,
            "target": str(target),
            "replaced_existing": row.work_order_no in file_names,
            "source_database": True,
        })

    selected_numbers = {row.work_order_no for row in selected}
    report = {
        "template": str(template),
        "since": args.since,
        "backup": str(backup),
        "historical_files_backed_up": len(candidates),
        "database_orders_selected": len(selected),
        "generated_files": len(generated),
        "database_orders_without_original_file": sorted(selected_numbers - file_names),
        "original_files_without_database_order": sorted(file_names - selected_numbers),
        "generated": generated,
    }
    (report_dir / "migration_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (report_dir / "migration_report.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["work_order_no", "target", "replaced_existing", "source_database"])
        writer.writeheader()
        writer.writerows(generated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
