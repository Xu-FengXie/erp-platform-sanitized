"""Backfill previously unmatched demand progress from an authorized procurement snapshot."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database import DB_PATH, SessionLocal
from app.demand_reconciliation import cell, key
from app.demand_workflow import _begin_demand_write
from app.models import DemandItem, DemandRequest
from scripts.rebuild_demand_from_workbook import backup

BOARDS = ("custom", "standard", "archived")
SYNCABLE = {"待提单", "未下单", "订单审批中", "生产备货中", "即将到货", "已到货"}
UNMATCHED = ("采购系统未匹配", "采购系统未匹配；历史已交接")


def index_snapshot(snapshot: dict) -> dict[tuple[str, str], list[dict]]:
    index = defaultdict(list)
    for board in BOARDS:
        for row in snapshot[board]:
            pr, code = key(row.get("pr")), key(row.get("code"))
            if pr and code:
                index[pr, code].append(row)
    return index


def resolve_progress(row: dict, index: dict) -> tuple[str, str]:
    candidates = index.get((key(row.get("pr")), key(row.get("code"))), [])
    if not candidates:
        return "", "当前可见明细无对应 PR＋物料编码"
    oa = key(row.get("oa"))
    if oa:
        same_oa = [r for r in candidates if key(r.get("oa")) == oa]
        if same_oa:
            candidates = same_oa
        elif any(key(r.get("oa")) for r in candidates):
            return "", "同 PR＋物料编码，但 OA 不一致"
    states = {cell(r.get("status")) for r in candidates}
    if len(states) != 1:
        return "", "同 PR＋物料编码的采购明细进展不一致"
    state = next(iter(states))
    if state not in SYNCABLE:
        return "", f"采购进展不在回填范围：{state or '空白'}"
    return state, "采购系统匹配：PR＋物料编码"


def collect(session: Session, snapshot: dict) -> list[dict]:
    index = index_snapshot(snapshot)
    statement = select(DemandItem, DemandRequest).join(DemandRequest, DemandRequest.id == DemandItem.demand_id).where(
        DemandItem.procurement_progress == "待核对", func.trim(DemandItem.pr_no) != "",
        DemandItem.procurement_match_note.in_(UNMATCHED),
        DemandItem.status.notin_(("已删除", "已取消")),
        DemandRequest.status.notin_(("已删除", "已取消")),
    ).order_by(DemandItem.id)
    result = []
    for item, demand in session.execute(statement):
        row = dict(id=item.id, flow=demand.flow_no, pr=item.pr_no, oa=demand.oa_no,
                   code=item.final_material_code or item.material_code or item.original_material_code,
                   project=demand.project_name, old_progress=item.procurement_progress,
                   old_match_note=item.procurement_match_note, po=item.po_no,
                   po_verified=(item.po_check or "").startswith("一致"))
        progress, reason = resolve_progress(row, index)
        result.append({**row, "progress": progress, "reason": reason})
    return result


def report_csv(path: Path, rows: list[dict]) -> None:
    columns = {"id": "明细ID", "flow": "需求单号", "project": "项目", "pr": "PR号", "oa": "OA号",
               "code": "物料编码", "po": "金蝶PO号", "po_verified": "金蝶PO已核实", "old_progress": "原进展",
               "progress": "回填进展", "reason": "匹配结果"}
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(columns.values())
        for row in rows:
            writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                             for v in (row[k] for k in columns)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with args.snapshot.open(encoding="utf-8") as file:
        snapshot = json.load(file)
    args.output.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    report = args.output / f"procurement-progress-{tag}.csv"
    archive = args.output / f"before-procurement-progress-{tag}.db"
    with SessionLocal() as session:
        if args.apply:
            _begin_demand_write(session)
        rows = collect(session, snapshot)
        changed = [r for r in rows if r["progress"]]
        if args.apply and changed:
            backup(DB_PATH.resolve(), archive)
            for r in changed:
                session.execute(update(DemandItem).where(DemandItem.id == r["id"]).values(
                    procurement_progress=r["progress"],
                    procurement_match_note="；".join(filter(None, (r["reason"], snapshot.get("capturedAt"),
                                         "历史已交接" if "历史已交接" in r["old_match_note"] else ""))),
                    updated_at=DemandItem.updated_at,
                ))
        report_csv(report, rows)
        if args.apply:
            session.commit()
    print(json.dumps({
        "applied": args.apply, "target": len(rows), "boards": {b: len(snapshot[b]) for b in BOARDS},
        "matches": Counter(r["progress"] for r in changed),
        "verified_po_and_unordered": sum(r["po_verified"] and r["progress"] == "未下单" for r in changed),
        "remaining": Counter(r["reason"] for r in rows if not r["progress"]),
        "report": str(report), "backup": str(archive) if args.apply and changed else "",
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
