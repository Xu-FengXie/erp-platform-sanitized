"""Compare Kingdee document lines without importing or reclassifying demands."""
from __future__ import annotations
import os

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from app.database import DB_PATH, SessionLocal
from app.demand_reconciliation import KingdeeIndex
from app.demand_workflow import _begin_demand_write, reconcile_kingdee_documents
from scripts.rebuild_demand_from_workbook import backup

HEADERS = {
    "id": "明细ID", "flow_no": "需求单号", "source_ref": "历史表来源", "project": "项目",
    "code": "物料编码", "quantity": "需求数量", "unit": "单位", "oa": "OA流程号", "pr": "PR号",
    "existing_po": "原PO号", "po_no": "现PO号", "old_pr_check": "原PR核对", "pr_check": "现PR核对",
    "old_po_check": "原PO核对", "po_check": "现PO核对",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kingdee", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "数据库")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    index = KingdeeIndex(args.kingdee)
    expected = {"请购单.xls", "采购.xls"}
    if not expected <= index.source_lines.keys() or any(not index.source_lines[n] for n in expected):
        raise ValueError("两份历史导出均需有有效明细")
    args.output.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = args.output / f"kingdee-check-{tag}.csv"
    archive = args.output / f"before-kingdee-check-{tag}.db"
    with SessionLocal() as session:
        if args.apply:
            _begin_demand_write(session)
            backup(DB_PATH.resolve(), archive)
        rows = reconcile_kingdee_documents(session, index, apply=args.apply)
        with destination.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(HEADERS.values())
            for row in rows:
                writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                                 for v in (row[k] for k in HEADERS)])
        if args.apply:
            session.commit()
    print(json.dumps({
        "applied": args.apply, "count": len(rows), "sources": index.source_lines,
        "pr_exact": sum(r["pr_check"] == "一致" for r in rows),
        "pr_partial": sum(r["pr_check"].startswith("部分一致") for r in rows),
        "po_exact": sum(r["po_check"].startswith("一致") for r in rows),
        "po_added": sum(bool(r["po_no"] and not r["existing_po"]) for r in rows),
        "po_review": sum(r["po_check"].startswith("待核对") for r in rows),
        "po_outside_scope": sum(r["po_check"].startswith("不核对") for r in rows),
        "po_excluded_source_lines": index.po_excluded_lines,
        "po_undated_source_lines": index.po_undated_lines,
        "report": str(destination), "backup": str(archive) if args.apply else "",
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
