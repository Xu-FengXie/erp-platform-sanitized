"""Apply the confirmed rules to the exceptions from a previous closure reconciliation."""
from __future__ import annotations
import os

import argparse
import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update

from app.database import DB_PATH, SessionLocal
from app.demand_reconciliation import key
from app.demand_workflow import _begin_demand_write
from app.models import DemandItem, DemandRequest
from scripts.rebuild_demand_from_workbook import backup
from scripts.reconcile_closed_document_progress import ClosureIndex, load_documents
from scripts.refresh_procurement_progress import UNMATCHED

NOTICE = "采购未关闭PR"


def append_notice(remark: str) -> str:
    if NOTICE in remark:
        return remark
    return f"{remark}；{NOTICE}" if remark else NOTICE


def review(index: ClosureIndex, demand: dict, previous_reason: str) -> tuple[str, str, str, str]:
    if "PO 归属不清" in previous_reason:
        return "", "PO 归属不清，按要求暂不处理", "", ""
    progress, reason, pr_flag, evidence = index.resolve(demand, main_oa_authoritative=True)
    if reason == "金蝶未查到对应 PR＋物料编码":
        if not demand["code"]:
            return "", "缺物料编码，无法确认 PO 明细", "", ""
        po, code, oa = map(key, (demand["po"], demand["code"], demand["oa"]))
        rows = index.po_by_number.get((po, code), []) if po else index.po.get((oa, code), [])
        evidence = index.po_evidence(rows)
        if not evidence:
            reason = "未查到可定位的范围内 PO 明细，无法反查源 PR"
        else:
            reason = "现有 PO 导出没有源 PR 字段，不能确认对应 PR"
    return progress, reason, pr_flag, evidence


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--kingdee", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "数据库")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with args.report.open(encoding="utf-8-sig", newline="") as file:
        pending = {int(r["明细ID"]): r for r in csv.DictReader(file) if not r["回填进展"]}
    if not pending:
        raise ValueError("没有可复核的异常明细")
    index = ClosureIndex(
        load_documents(args.kingdee / "请购单.xls", "编号", "OA流程编码"),
        load_documents(args.kingdee / "采购.xls", "单据编号", "OA流程编号"),
    )
    args.output.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = args.output / f"before-exception-review-{tag}.db"
    report = args.output / f"exception-review-{tag}.csv"
    columns = dict(id="明细ID", flow="需求单号", pr="PR号", oa="主系统OA", code="物料编码", po="原PO号",
                   previous_reason="原异常", pr_flag="PR关闭状态", evidence="关联或候选PO", progress="回填进展",
                   added_note="追加备注", reason="复核结果")

    with SessionLocal() as session:
        if args.apply:
            _begin_demand_write(session)
        pairs = session.execute(select(DemandItem, DemandRequest).join(
            DemandRequest, DemandRequest.id == DemandItem.demand_id,
        ).where(DemandItem.id.in_(pending)).order_by(DemandItem.id)).all()
        if len(pairs) != len(pending):
            raise ValueError("异常清单与现有记录不一致")
        results = []
        changes = []
        for item, demand in pairs:
            previous = pending[item.id]
            code = item.final_material_code or item.material_code or item.original_material_code
            row = dict(id=item.id, flow=demand.flow_no, pr=item.pr_no, oa=demand.oa_no, code=code,
                       po=item.po_no, po_verified=(item.po_check or "").startswith("一致"),
                       previous_reason=previous["判定依据"])
            if (row["flow"] != previous["需求单号"] or key(row["code"]) != key(previous["物料编码"])
                    or key(row["pr"]) != key(previous["PR号"]) or key(row["oa"]) != key(previous["OA号"])
                    or item.procurement_progress != "待核对" or item.procurement_match_note not in UNMATCHED
                    or item.status != "采购跟踪" or demand.status in {"已删除", "已取消"}):
                progress, reason, pr_flag, evidence = "", "需求已变更、停用或已处理，本次未覆盖", "", ""
            else:
                progress, reason, pr_flag, evidence = review(index, row, row["previous_reason"])
            add_notice = progress == "已到货" and pr_flag == "未关闭"
            if progress:
                values = dict(procurement_progress=progress, procurement_match_note=reason)
                if add_notice:
                    values["remark"] = append_notice(item.remark or "")
                changes.append((item.id, values))
            results.append({**row, "progress": progress, "reason": reason, "pr_flag": pr_flag,
                            "evidence": evidence, "added_note": NOTICE if add_notice else ""})
        if args.apply and changes:
            backup(DB_PATH.resolve(), archive)
            for item_id, values in changes:
                session.execute(update(DemandItem).where(DemandItem.id == item_id).values(
                    **values, updated_at=DemandItem.updated_at,
                ))
        with report.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(columns.values())
            for row in results:
                writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                                 for v in (row[name] for name in columns)])
        if args.apply:
            session.commit()
    print(json.dumps({"applied": args.apply, "total": len(results), "updated": len(changes),
                      "progress": Counter(r["progress"] for r in results if r["progress"]),
                      "remaining": Counter(r["reason"] for r in results if not r["progress"]),
                      "report": str(report), "backup": str(archive) if args.apply and changes else ""}, ensure_ascii=False))


if __name__ == "__main__":
    main()
