"""Dry-run on a SQLite copy by default; --apply atomically replaces demand records."""
from __future__ import annotations
import os

import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, time
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session

from app import database
from app.coding import material_status_is_inactive
from app.demand_reconciliation import KingdeeIndex, cell, key, procurement_candidates, procurement_index, procurement_status, qty
from app.demand_workflow import _json_list, format_quantity, refresh_new_material_summary_sources
from app.models import ApprovalHandoff, DemandDocumentLink, DemandEvent, DemandItem, DemandRequest, DemandSupplySnapshot, KingdeePurchaseExport, Material, NewMaterialSummary

ACTIVE = "物料请购"
HISTORY = "物料请购记录"
FIELDS = {"请购人": "requester", "代码": "code", "名称": "name", "规格型号": "spec",
          "产品描述": "description", "Product name__": "name_en", "Product description": "desc_en",
          "商品品牌_FName": "brand", "Brand__": "brand_en", "计量单位组_FName": "unit",
          "数量": "qty", "需求时间": "required", "备注": "note", "申请日期": "applied",
          "OA流程号": "oa", "PR单号": "pr"}


def date_text(value, epoch) -> str:
    if isinstance(value, (float, int)) and 25000 < value < 80000:
        value = from_excel(value, epoch)
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = cell(value)
    for pattern in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            pass
    return text


def read_legacy_workbook(path: Path):
    wb = load_workbook(path, read_only=True, data_only=True)
    rows = []
    issues = []
    try:
        for sheet in (HISTORY, ACTIVE):
            data = iter(wb[sheet].values)
            headers = next(data)
            mapping = {i: FIELDS[h] for i, h in enumerate(headers) if h in FIELDS}
            projects = [i for i, h in enumerate(headers) if cell(h).startswith("用途/申请原因")]
            if len(projects) != 1 or set(FIELDS.values()) - {"applied"} - set(mapping.values()):
                raise ValueError(f"{sheet} 表头不完整")
            mapping[projects[0]] = "project"
            for i, raw in enumerate(data, 2):
                row = {f: date_text(raw[j], wb.epoch) if f in {"applied", "required"} else cell(raw[j])
                       for j, f in mapping.items()}
                row.update(sheet=sheet, row=i)
                amount = qty(row["qty"])
                if not amount:
                    if row["qty"] or any(row[f] for f in ("oa", "pr")):
                        issues.append({**row, "issue": "数量无效，未导入"})
                    continue
                row["qty"] = format_quantity(amount)
                rows.append(row)
    finally:
        wb.close()
    return rows, issues


def resolve(rows: list[dict], remote: list[dict]):
    # Only pair identical lines across sheets, retaining all repeats within a sheet.
    def fingerprint(row):
        return tuple(row.get(field, "") for field in (*FIELDS.values(), "project") if field != "applied")

    history = defaultdict(list)
    duplicate_ids = set()
    for i, row in enumerate(rows):
        f = fingerprint(row)
        if row["sheet"] == HISTORY:
            history[f].append(i)
        elif (row["oa"] or row["pr"]) and history[f]:
            j = history[f].pop()
            row["duplicate_ref"] = f"{HISTORY}!{rows[j]['row']}"
            row["applied"] = rows[j].get("applied", "")
            duplicate_ids.add(j)
    rows = [r for i, r in enumerate(rows) if i not in duplicate_ids]
    index = procurement_index(remote)
    edges = []
    uses = Counter()
    for row in rows:
        candidates = {id(r): r for n in (key(row["oa"]), key(row["pr"])) if n
                      for r in index.get((n, key(row["code"])), [])}
        subset = list(candidates.values())
        matches = [subset[i] for i in procurement_candidates(row, subset)]
        uses.update(id(match) for match in matches)
        edges.append((row, matches, len(candidates)))
    return [(row, matches[0] if len(matches) == 1 and uses[id(matches[0])] == 1 else None, bool(count))
            for row, matches, count in edges], len(duplicate_ids)


def write_report(path: Path, records: list[dict]) -> None:
    fields = ("sheet", "row", "duplicate_ref", "requester", "project", "code", "name", "spec", "qty", "unit",
              "oa", "pr", "po_no", "status", "procurement_match_note", "pr_check", "po_check", "issue", "note")
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fields, extrasaction="ignore")
        writer.writeheader()
        for row in records:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                             for k, v in row.items()})


def rebuild(session: Session, matches, issues: list[dict], kd: KingdeeIndex, stamp: datetime):
    if session.scalar(select(DemandItem.id).where(DemandItem.source_ref != "").limit(1)):
        raise ValueError("已存在历史表迁移记录，拒绝重复清空")
    masters = {key(row.code): row for row in session.scalars(select(Material))}
    max_demand = max(session.scalar(select(func.max(DemandRequest.id))) or 0,
                     session.scalar(select(func.max(ApprovalHandoff.demand_id))) or 0)
    max_item = max(session.scalar(select(func.max(DemandItem.id))) or 0,
                   session.scalar(select(func.max(ApprovalHandoff.item_id))) or 0)
    if session.scalar(select(func.count()).select_from(ApprovalHandoff).where(ApprovalHandoff.state != "sent")):
        raise ValueError("存在未完成的采购交接，请处理后再重建")
    if session.scalar(select(func.count()).select_from(KingdeePurchaseExport).where(KingdeePurchaseExport.status == "已导出")):
        raise ValueError("存在未完成的金蝶导出，请处理后再重建")
    for summary in session.scalars(select(NewMaterialSummary)):
        source = _json_list(summary.source_details)
        kept = [r for r in source if isinstance(r, dict) and r.get("source_type") != "demand"]
        if len(kept) != len(source) or _json_list(summary.source_demand_ids) or _json_list(summary.source_demand_item_ids):
            count = refresh_new_material_summary_sources(summary, kept)
            if not count and summary.approval_status not in {"已新增", "已删除", "已驳回"}:
                summary.approval_status = "已取消"
                summary.approval_note = "原需求记录已重建，历史来源见迁移备份"
    for model in (DemandEvent, DemandDocumentLink, DemandSupplySnapshot, DemandItem, DemandRequest):
        session.execute(delete(model))
    groups = {}
    report = list(issues)
    totals = Counter()
    old_handoffs = []
    for raw in session.scalars(select(ApprovalHandoff.payload)):
        old_handoffs.append(json.loads(raw))
    sent_anchors = {(key(r.get("code")), key(r.get("project")), key(r.get("requester"))) for r in old_handoffs}
    for i, (row, remote, possible) in enumerate(matches, 1):
        source_ref = f"{row['sheet']}!{row['row']}"
        master = masters.get(key(row["code"]))
        canceled = "取消" in row["note"] or bool(remote and procurement_status(remote) == "已取消")
        sent = (key(row["code"]), key(row["project"]), key(row["requester"])) in sent_anchors
        pending = row["sheet"] == ACTIVE and not row["pr"] and not possible and not remote and not sent and not canceled
        new = pending and master is None and bool(row["name"])
        if canceled:
            progress, item_status = "已取消", "已取消"
        elif remote:
            progress, item_status = procurement_status(remote), "采购跟踪"
        elif new:
            progress, item_status = "", "待提单"
        elif pending and master and not material_status_is_inactive(master.material_status):
            progress, item_status = "待提单", "待提单"
        else:
            progress, item_status = "待核对", "采购跟踪"
        display = "待新增物料编码" if new else progress
        pr = row["pr"] or cell(remote.get("pr") if remote else "")
        oa = row["oa"] or cell(remote.get("oa") if remote else "")
        checked = kd.compare(pr=pr, oa=oa, code=row["code"], quantity=row["qty"], unit=row["unit"])
        matched = "采购系统唯一匹配" if remote else "采购候选不唯一或字段不一致" if possible else "采购系统未匹配"
        if sent:
            matched += "；历史已交接"
        notes = [row["note"]]
        if remote:
            notes.append(cell(remote.get("note")))
            if remote.get("status") == "代购" and not any("代购" in n for n in notes):
                notes.append("代购")
        note = "；".join(dict.fromkeys(filter(None, notes)))
        group_key = (row["sheet"], oa, pr, row["requester"], row["project"]) if oa or pr else (source_ref,)
        request = groups.get(group_key)
        if request is None:
            order = len(groups) + 1
            flow = f"LEG-{stamp:%Y%m%d%H%M%S}-{order:04d}"
            try:
                applied = datetime.combine(date.fromisoformat(row.get("applied", "")), time())
            except ValueError:
                applied = stamp
            request = DemandRequest(id=max_demand + order, flow_no=flow, idempotency_key=flow, applicant_name=row["requester"],
                                    project_name=row["project"], purpose=row["project"], required_date=row["required"],
                                    oa_no=oa, pr_no=pr, status="需求记录", line_count=0, submitted_at=applied)
            groups[group_key] = request
            session.add(request)
        request.line_count += 1
        if pending and item_status == "待提单":
            request.status = "待提单"
        item = DemandItem(id=max_item + i, demand_id=request.id, line_no=request.line_count,
                          trace_no=f"{request.flow_no}-L{request.line_count:03d}", original_material_code=row["code"],
                          material_code=master.code if master else "", suggested_code=row["code"] if new else "",
                          material_name=row["name"] or (master.name if master else ""), spec=row["spec"],
                          brand=row["brand"] if row["brand"] != "*" else (master.brand if master else ""),
                          product_desc=row["description"], product_name=row["name_en"], product_desc_en=row["desc_en"],
                          brand_en=row["brand_en"], unit=row["unit"], requested_qty=row["qty"], purpose=row["project"],
                          is_new_material="是" if new else "否", is_proxy_purchase="是" if "代购" in note else "否",
                          required_date=row["required"], remark=note, status=item_status, pr_no=pr, source_ref=source_ref,
                          procurement_progress="" if item_status == "待提单" else progress, procurement_match_note=matched,
                          procurement_agreed_date=cell(remote.get("agreedDate")) if remote else "",
                          procurement_warning=cell(remote.get("warning")) if remote else "", **checked)
        session.add(item)
        missing = [label for label, field in (("申请人", "requester"), ("项目", "project"), ("物料编码", "code"),
                                                 ("单位", "unit")) if not row[field]]
        report.append({**row, **checked, "status": display, "procurement_match_note": matched,
                       "issue": "缺：" + "、".join(missing) if missing else ""})
        totals[display] += 1
        totals["采购唯一匹配"] += int(remote is not None)
        totals["PR一致"] += int(checked["pr_check"] == "一致")
        totals["PO一致"] += int(checked["po_check"].startswith("一致"))
    session.flush()
    if session.scalar(select(func.count()).select_from(DemandItem)) != len(matches):
        raise RuntimeError("明细行数不一致，已停止")
    return report, totals, len(groups)


def backup(source: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(destination)
    with sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("数据库备份校验失败")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "业务示例.xlsm")
    parser.add_argument("--kingdee", type=Path, default=Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "数据库")
    parser.add_argument("--procurement", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with args.workbook.open("rb") as file:
        source_hash = hashlib.file_digest(file, "sha256").hexdigest()
    raw, issues = read_legacy_workbook(args.workbook)
    with args.procurement.open(encoding="utf-8") as file:
        snap = json.load(file)
    remote = [r for section in ("standard", "custom", "archived") for r in snap[section] if qty(r.get("qty"))]
    matches, duplicates = resolve(raw, remote)
    if not matches or not remote or {r["sheet"] for r in raw} != {ACTIVE, HISTORY}:
        raise ValueError("需求或采购源为空，拒绝替换")
    kd = KingdeeIndex(args.kingdee)
    args.output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now()
    tag = stamp.strftime("%Y%m%d-%H%M%S")
    db_backup = args.output / f"demand-{'backup' if args.apply else 'trial'}-{tag}.db"
    if not args.apply:
        backup(database.DB_PATH.resolve(), db_backup)
    report_path = args.output / f"demand-check-{tag}.csv"
    database.engine = create_engine(f"sqlite:///{database.DB_PATH if args.apply else db_backup}", connect_args={"timeout": 20})
    database.ensure_schema_columns()
    with Session(database.engine, autoflush=False) as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if args.apply:
            backup(database.DB_PATH.resolve(), db_backup)
        report, totals, groups = rebuild(session, matches, issues, kd, stamp)
        write_report(report_path, report)
        session.commit()
    print(json.dumps(dict(applied=args.apply, backup=str(db_backup), report=str(report_path), requests=groups,
                          rows=len(matches), duplicates=duplicates, invalid_rows=len(issues), workbook_sha256=source_hash,
                          procurement_snapshot=snap.get("capturedAt"), procurement_rows=len(remote), counts=totals), ensure_ascii=False))


if __name__ == "__main__":
    main()
