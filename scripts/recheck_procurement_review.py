"""Recheck pending demand lines against the authorized procurement feed."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import httpx

from app.database import DB_PATH, SessionLocal
from app.demand_workflow import _begin_demand_write
from app.procurement_live_progress import (
    Review, _field, _local_code, _progress_values, bind_procurement_reviews as bind,
    collect_procurement_reviews as collect, fetch_records, fetch_visitor_records, read_connection, read_visitor_credential,
)
from app.time_utils import BEIJING_TZ
from scripts.rebuild_demand_from_workbook import backup


def report(path: Path, rows: list[Review], today: date):
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["需求追踪号", "原始来源", "物料编码", "本地PR", "本地OA", "项目", "数量",
                         "本地PO", "采购进展", "核对结果", "采购候选(PR / OA / 项目 / 数量 / PO / 状态)"])
        for row in rows:
            candidates = "；".join(" / ".join(_field(candidate.get(k)) for k in ("pr", "oa", "project", "qty", "po", "status"))
                                  for candidate in row.candidates[:5])
            values = [row.item.trace_no, row.item.source_ref, _local_code(row.item), row.item.pr_no, row.oa, row.project,
                      row.item.requested_qty, row.item.po_no, _progress_values(row.remote, today)["progress"] if row.remote else "",
                      row.reason, candidates]
            writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v for v in values])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        connection = read_connection()
        credential = read_visitor_credential() if connection is None else None
        if connection:
            records = fetch_records(client, *connection)
        elif credential:
            records = fetch_visitor_records(client, *credential)
        else:
            raise SystemExit("未配置采购进度授权")
    if not records:
        raise SystemExit("采购接口未返回记录，本次未修改数据")
    args.output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(BEIJING_TZ)
    tag = now.strftime("%Y%m%d-%H%M%S")
    confirmed_path = args.output / f"matched-{tag}.csv"
    unresolved_path = args.output / f"unresolved-{tag}.csv"
    archive = DB_PATH.parent / "backups" / f"before-procurement-recheck-{tag}.db"
    with SessionLocal() as session:
        if args.apply:
            _begin_demand_write(session)
        rows = collect(session, records)
        confirmed = [row for row in rows if row.remote is not None]
        unresolved = [row for row in rows if row.remote is None]
        counts = Counter(_progress_values(row.remote, now.date())["progress"] for row in confirmed)
        reasons = Counter(row.reason for row in unresolved)
        report(confirmed_path, confirmed, now.date())
        report(unresolved_path, unresolved, now.date())
        if args.apply and confirmed:
            archive.parent.mkdir(parents=True, exist_ok=True)
            backup(DB_PATH.resolve(), archive)
            bind(session, confirmed, now.date())
            session.commit()
    print(json.dumps(dict(remote=len(records), reviewed=len(rows), updated=len(confirmed) if args.apply else 0,
                          matches=counts, remaining=reasons, matched_report=str(confirmed_path),
                          unresolved_report=str(unresolved_path),
                          backup=str(archive) if args.apply and confirmed else ""), ensure_ascii=False))


if __name__ == "__main__":
    main()
