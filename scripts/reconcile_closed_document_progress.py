"""Apply the closed PR/PO rules to the outstanding rows of a procurement report."""
from __future__ import annotations
import os

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database import DB_PATH, SessionLocal
from app.demand_reconciliation import PO_START_DATE, cell, grouped_document_rows, key, read_xls
from app.demand_workflow import _begin_demand_write
from app.models import DemandItem, DemandRequest
from scripts.rebuild_demand_from_workbook import backup
from scripts.refresh_procurement_progress import UNMATCHED

NOT_VISIBLE = "当前可见明细无对应 PR＋物料编码"


def document_lines(raw: list[dict], column: str) -> list[dict]:
    document_flag = ""
    for row in raw:
        if cell(row.get(column)):
            document_flag = key(row.get("关闭标志"))
        row_flag = key(row.get("行业务关闭标志"))
        row["_closed"] = True if "y" in (document_flag, row_flag) else (
            False if not document_flag and not row_flag else None
        )
    return grouped_document_rows(raw, column)


def classify(pr_closed: bool | None, po_closed: list[bool | None]) -> str:
    if pr_closed is None or None in po_closed:
        return ""
    if not po_closed:
        return "已取消" if pr_closed else "未下单"
    if all(po_closed):
        return "已到货"
    if pr_closed:
        return "生产备货中"
    return ""


class ClosureIndex:
    def __init__(self, pr_rows: list[dict], po_rows: list[dict]):
        self.pr: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.pr_by_oa: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.po: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.po_by_number: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.po_outside_scope: set[tuple[str, str]] = set()
        self.po_unlinked_codes: set[str] = set()
        for row in pr_rows:
            pr, code, oa = map(key, (row["编号"], row["物料长代码"], row["OA流程编码"]))
            self.pr[pr, code].append(row)
            if oa:
                self.pr_by_oa[oa, code].add(pr)
        for row in po_rows:
            po, code, oa = map(key, (row["单据编号"], row["物料长代码"], row["OA流程编号"]))
            if row["日期"] is None or row["日期"] < PO_START_DATE:
                if oa:
                    self.po_outside_scope.add((oa, code))
                self.po_outside_scope.add((po, code))
                continue
            self.po_by_number[po, code].append(row)
            if oa:
                self.po[oa, code].append(row)
            else:
                self.po_unlinked_codes.add(code)

    def resolve(self, demand: dict, *, main_oa_authoritative: bool = False) -> tuple[str, str, str, str]:
        pr, code, oa, po = map(key, (demand["pr"], demand["code"], demand["oa"], demand["po"]))
        matching_pr = self.pr.get((pr, code), [])
        if not matching_pr:
            return "", "金蝶未查到对应 PR＋物料编码", "", ""
        exact_pr = [r for r in matching_pr if oa and key(r["OA流程编码"]) == oa]
        other_oa = set()
        if exact_pr:
            matching_pr = exact_pr
        elif oa and any(key(r["OA流程编码"]) for r in matching_pr):
            if not main_oa_authoritative:
                return "", "同 PR＋物料编码，OA 不一致", "", ""
            other_oa = {key(r["OA流程编码"]) for r in matching_pr if key(r["OA流程编码"])}
        elif not oa:
            source_oa = {key(r["OA流程编码"]) for r in matching_pr if key(r["OA流程编码"])}
            if len(source_oa) > 1:
                return "", "PR 明细对应多个 OA，无法定位需求", "", ""
            oa = next(iter(source_oa), "")
        pr_states = {r["_closed"] for r in matching_pr}
        if len(pr_states) != 1 or None in pr_states:
            return "", "PR 对应明细关闭状态不一致或无效", "", ""
        pr_closed = next(iter(pr_states))
        pr_flag = "关闭" if pr_closed else "未关闭"

        pos = self.po.get((oa, code), []) if oa else []
        if po:
            saved = [r for r in self.po_by_number.get((po, code), []) if not oa
                     or key(r["OA流程编号"]) in ("", oa)]
            if not saved:
                return "", "已有 PO 未在范围内查证，不能判为无 PO", pr_flag, ""
            if not demand["po_verified"] and not any(oa and key(r["OA流程编号"]) == oa for r in saved):
                return "", "已有 PO 缺少有效关联证据", pr_flag, ""
            pos = [*pos, *(r for r in saved if r not in pos)]
        if not pos and (not oa or code in self.po_unlinked_codes or (oa, code) in self.po_outside_scope):
            return "", "PO 关联缺少 OA 或存在范围外记录，不能确认无关联 PO", pr_flag, ""
        if other_oa and not pos:
            candidates = [r for alt in other_oa for r in self.po.get((alt, code), [])]
            if candidates:
                return "", "按主系统 OA 无对应 PO；金蝶 OA 下有候选，不能认定取消", pr_flag, self.po_evidence(candidates)
        if pos and oa and self.pr_by_oa.get((oa, code), set()) - {pr}:
            return "", "同 OA＋物料编码对应多个 PR，PO 归属不清", pr_flag, ""
        po_states = [r["_closed"] for r in pos]
        po_evidence = self.po_evidence(pos)
        progress = classify(pr_closed, po_states)
        if not progress:
            reason = "PO 关闭状态无效" if None in po_states else "PR 未关闭且已有 PO，不属于本次规则"
        else:
            reason = f"金蝶：PR {pr_flag}；{po_evidence or '本次导出无关联 PO'}"
        return progress, reason, pr_flag, po_evidence

    @staticmethod
    def po_evidence(rows: list[dict]) -> str:
        return "、".join(sorted({
            f"{r['单据编号']}（{'未知' if r['_closed'] is None else '关闭' if r['_closed'] else '未关闭'}）"
            for r in rows
        }))


def load_documents(path: Path, column: str, oa: str) -> list[dict]:
    rows = read_xls(path)
    required = {column, oa, "日期", "物料长代码", "数量", "关闭标志", "行业务关闭标志"}
    if not rows or required - rows[0].keys():
        raise ValueError(f"{path.name} 缺少核对字段")
    result = document_lines(rows, column)
    if not result:
        raise ValueError(f"{path.name} 无可核对明细")
    return result


def load_targets(report: Path) -> set[int]:
    with report.open(encoding="utf-8-sig", newline="") as file:
        return {int(r["明细ID"]) for r in csv.DictReader(file) if r["匹配结果"] == NOT_VISIBLE}


def collect(session: Session, ids: set[int], index: ClosureIndex) -> list[dict]:
    pairs = session.execute(select(DemandItem, DemandRequest).join(
        DemandRequest, DemandRequest.id == DemandItem.demand_id,
    ).where(DemandItem.id.in_(ids)).order_by(DemandItem.id)).all()
    if len(pairs) != len(ids):
        raise ValueError("待核对明细已发生变化")
    report = []
    for item, demand in pairs:
        row = dict(id=item.id, flow=demand.flow_no, pr=item.pr_no, oa=demand.oa_no, po=item.po_no,
                   code=item.final_material_code or item.material_code or item.original_material_code,
                   old_progress=item.procurement_progress, po_verified=(item.po_check or "").startswith("一致"))
        if item.procurement_progress != "待核对" or item.procurement_match_note not in UNMATCHED or (
            item.status in {"已取消", "已删除"} or demand.status in {"已取消", "已删除"}
        ):
            progress, reason, pr_flag, evidence = "", "该明细已处理或停用，未覆盖", "", ""
        else:
            progress, reason, pr_flag, evidence = index.resolve(row)
        report.append({**row, "progress": progress, "reason": reason, "pr_flag": pr_flag, "evidence": evidence})
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unmatched-report", type=Path, required=True)
    parser.add_argument("--kingdee", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "数据库")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    source_ids = load_targets(args.unmatched_report)
    if not source_ids:
        raise ValueError("未找到上次未匹配明细")
    pr_rows = load_documents(args.kingdee / "请购单.xls", "编号", "OA流程编码")
    po_rows = load_documents(args.kingdee / "采购.xls", "单据编号", "OA流程编号")
    index = ClosureIndex(pr_rows, po_rows)
    args.output.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = args.output / f"before-kingdee-closure-{tag}.db"
    report = args.output / f"kingdee-closure-{tag}.csv"
    with SessionLocal() as session:
        if args.apply:
            _begin_demand_write(session)
        rows = collect(session, source_ids, index)
        changed = [r for r in rows if r["progress"]]
        if args.apply and changed:
            backup(DB_PATH.resolve(), archive)
            for r in changed:
                session.execute(update(DemandItem).where(DemandItem.id == r["id"]).values(
                    procurement_progress=r["progress"], procurement_match_note=r["reason"], updated_at=DemandItem.updated_at,
                ))
        columns = {"id": "明细ID", "flow": "需求单号", "pr": "PR号", "oa": "OA号", "code": "物料编码",
                   "po": "原PO号", "pr_flag": "PR关闭状态", "evidence": "关联PO及关闭状态",
                   "old_progress": "原进展", "progress": "回填进展", "reason": "判定依据"}
        with report.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(columns.values())
            for row in rows:
                writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                                 for v in (row[k] for k in columns)])
        if args.apply:
            session.commit()
    print(json.dumps({
        "applied": args.apply, "target": len(rows), "progress": Counter(r["progress"] for r in changed),
        "unresolved": Counter(r["reason"] for r in rows if not r["progress"]),
        "report": str(report), "backup": str(archive) if args.apply and changed else "",
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
