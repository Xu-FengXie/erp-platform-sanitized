from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any
import re

import xlrd

PO_START_DATE = date(2026, 7, 1)
PO_OUTSIDE_SCOPE = f"不核对：PO 单据日期早于 {PO_START_DATE.isoformat()}"


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return "" if text in {"-", "/", "0", "None"} else text


def qty(value: Any) -> Decimal | None:
    try:
        result = Decimal(cell(value).replace(",", ""))
        return result if result.is_finite() and result > 0 else None
    except InvalidOperation:
        return None


def key(value: Any) -> str:
    return cell(value).casefold()


def read_xls(path: Path) -> list[dict]:
    book = xlrd.open_workbook(str(path), logfile=StringIO())
    sheet = book.sheet_by_index(0)
    headers = [cell(v) for v in sheet.row_values(0)]
    date_index = headers.index("日期") if "日期" in headers else None
    rows = []
    for i in range(1, sheet.nrows):
        values = sheet.row_values(i)
        if date_index is not None and sheet.cell_type(i, date_index) == xlrd.XL_CELL_DATE:
            values[date_index] = xlrd.xldate_as_datetime(values[date_index], book.datemode).date()
        rows.append(dict(zip(headers, values)))
    return rows


def document_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(cell(value).replace("/", "-"), "%Y-%m-%d").date()
    except ValueError:
        return None


def grouped_document_rows(rows: list[dict], number_column: str) -> list[dict]:
    number = ""
    group_date = None
    result = []
    for row in rows:
        value = cell(row.get(number_column))
        if value:
            number = "" if value.rstrip(":：").strip() in {"合计", "小计", "总计", "汇总"} else value
            group_date = document_date(row.get("日期"))
        elif not any(cell(v) for v in row.values()):
            number = ""
        if number and cell(row.get("物料长代码")) and qty(row.get("数量")) is not None:
            result.append({**row, number_column: number, "日期": group_date})
    return result


def merge_document_rows(sources: list[list[dict]], fields: tuple[str, ...]) -> list[dict]:
    result = []
    previous = Counter()
    for source in sources:
        current = Counter()
        for row in source:
            signature = tuple(qty(row.get(field)) if field == "数量" else key(row.get(field)) for field in fields)
            current[signature] += 1
            if current[signature] > previous[signature]:
                result.append(row)
        previous |= current
    return result


def demand_po_key(row: dict) -> tuple:
    return key(row["oa"]), key(row["code"]), qty(row["quantity"]), key(row["unit"])


def reconcile_document_rows(index: KingdeeIndex, rows: list[dict]) -> list[dict[str, str]]:
    demand_counts = Counter(map(demand_po_key, rows))
    return [index.compare(**row, competing_demands=demand_counts[demand_po_key(row)]) for row in rows]


class KingdeeIndex:
    def __init__(self, root: Path):
        self.pr = defaultdict(list)
        self.po = defaultdict(list)
        self.pr_by_oa = defaultdict(list)
        self.po_by_number = defaultdict(list)
        self.po_excluded_numbers = set()
        self.po_excluded_keys = set()
        self.po_excluded_lines = 0
        self.po_undated_lines = 0
        eligible_numbers = set()
        self.root = root
        self.source_lines = {}
        pr_columns = ("编号", "物料长代码", "数量", "单位", "OA流程编码")
        po_columns = ("单据编号", "物料长代码", "数量", "单位", "OA流程编号", "日期")
        pr_rows = self._documents("请购.xls", "请购单.xls", pr_columns)
        po_rows = self._documents("在途.xls", "采购.xls", po_columns)
        for row in pr_rows:
            if cell(row.get("编号")) and cell(row.get("物料长代码")):
                self.pr[key(row["编号"]), key(row["物料长代码"])].append(row)
                if cell(row.get("OA流程编码")):
                    self.pr_by_oa[key(row["OA流程编码"]), key(row["物料长代码"])].append(row)
        for row in po_rows:
            number, code = key(row["单据编号"]), key(row["物料长代码"])
            day = row["日期"]
            if day is None:
                self.po_undated_lines += 1
                continue
            if day < PO_START_DATE:
                self.po_excluded_lines += 1
                self.po_excluded_numbers.add(number)
                if cell(row.get("OA流程编号")):
                    self.po_excluded_keys.add((key(row["OA流程编号"]), code, qty(row["数量"]), key(row["单位"])))
                continue
            eligible_numbers.add(number)
            self.po_by_number[number, code].append(row)
            if cell(row.get("OA流程编号")):
                self.po[key(row["OA流程编号"]), code].append(row)
        self.po_excluded_numbers -= eligible_numbers

    def _documents(self, active: str, history: str, columns: tuple[str, ...]) -> list[dict]:
        sources = []
        # Prefer the current export for identical lines; repeated lines within one export remain distinct.
        for name in (active, history):
            if name == history and not (self.root / name).is_file():
                continue
            rows = read_xls(self.root / name)
            if not rows or not set(columns) <= rows[0].keys():
                raise ValueError(f"{name} 缺少核对所需字段")
            lines = grouped_document_rows(rows, columns[0])
            sources.append([{**row, "_source": name} for row in lines])
            self.source_lines[name] = len(lines)
        return merge_document_rows(sources, columns)

    @staticmethod
    def exact(rows, quantity, unit, oa="", oa_field=""):
        return [r for r in rows if quantity is not None and key(unit) and qty(r.get("数量")) == quantity and key(r.get("单位")) == key(unit)
                and (not oa or not oa_field or key(r.get(oa_field)) == key(oa))]

    def compare(self, *, pr, oa, code, quantity, unit, existing_po="", competing_demands=1) -> dict[str, str]:
        amount = qty(quantity)
        cr = self.pr.get((key(pr), key(code)), []) if pr and code else []
        same_line = self.exact(cr, amount, unit)
        matches = self.exact(cr, amount, unit, oa, "OA流程编码") if oa else []
        if not pr:
            candidates = self.exact(self.pr_by_oa.get((key(oa), key(code)), []), amount, unit) if oa and code and amount else []
            pr_check = "未填PR；候选：" + ", ".join(sorted({cell(r["编号"]) for r in candidates})) if candidates else "未填PR"
        elif len(matches) == 1:
            pr_check = "一致"
        elif len(same_line) == 1 and (not oa or not cell(same_line[0].get("OA流程编码"))):
            pr_check = "部分一致：PR、物料、数量、单位一致，OA缺失"
        elif cr:
            pr_check = "需核对：OA/数量/单位不一致或存在多行"
        else:
            alternatives = self.exact(self.pr_by_oa.get((key(oa), key(code)), []), amount, unit) if oa and code and amount else []
            numbers = sorted({cell(r["编号"]) for r in alternatives})
            pr_check = ("当前PR未找到；同OA、物料、数量、单位候选：" + ", ".join(numbers)) if numbers else (
                "现有请购导出未找到该PR及物料"
            )
        candidates = self.po.get((key(oa), key(code)), []) if oa and code else []
        matched = self.exact(candidates, amount, unit) if amount else []
        po_no = cell(existing_po)
        if po_no and key(po_no) in self.po_excluded_numbers:
            po_check = PO_OUTSIDE_SCOPE
        elif len(matched) == 1 and competing_demands > 1:
            po_check = "待核对：多条需求对应同一OA、物料、数量、单位；候选 " + cell(matched[0]["单据编号"])
        elif len(matched) == 1 and (not po_no or key(po_no) == key(matched[0]["单据编号"])):
            po_no = cell(matched[0]["单据编号"])
            po_check = f"一致（{matched[0].get('_source', '金蝶')}：OA、物料、数量、单位）"
        elif candidates:
            po_check = "待核对：候选 " + ", ".join(sorted({cell(r["单据编号"]) for r in candidates}))
        elif po_no:
            numbered = self.po_by_number.get((key(po_no), key(code)), [])
            same_line = self.exact(numbered, amount, unit)
            if len(same_line) == 1 and (not oa or not cell(same_line[0].get("OA流程编号"))):
                po_check = "部分一致：PO、物料、数量、单位一致，OA缺失"
            elif numbered:
                po_check = "待核对：现有PO存在，OA/数量/单位不一致或存在多行"
            else:
                po_check = "待核对：现有导出未复核该PO及物料，保留已有PO号"
        elif (key(oa), key(code), amount, key(unit)) in self.po_excluded_keys:
            po_check = PO_OUTSIDE_SCOPE
        else:
            po_check = f"{PO_START_DATE.isoformat()} 起的采购导出未找到该OA及物料"
        return {"pr_check": pr_check, "po_no": po_no, "po_check": po_check}


def procurement_key(row: dict) -> tuple:
    return (key(row.get("oa")), key(row.get("pr")), key(row.get("code")), key(row.get("project")),
            key(row.get("requester")), qty(row.get("qty")), key(row.get("unit")))


def procurement_index(rows: list[dict]) -> dict:
    index = defaultdict(list)
    for row in rows:
        k = procurement_key(row)
        if k[2] and k[5] is not None and (k[0] or k[1]):
            for number in k[:2]:
                if number:
                    index[number, k[2]].append(row)
    return index


def procurement_candidates(row: dict, rows: list[dict]) -> list[int]:
    source = procurement_key(row)
    result = []
    for index, candidate in enumerate(rows):
        target = procurement_key(candidate)
        if not source[2] or source[5] is None or not source[6]:
            continue
        if (source[2], *source[5:]) != (target[2], *target[5:]):
            continue
        if not any(a and a == b for a, b in zip(source[:2], target[:2])):
            continue
        if any(a and b and a != b for a, b in zip(source[:5], target[:5])):
            continue
        result.append(index)
    return result


def procurement_status(row: dict) -> str:
    status = cell(row.get("status"))
    if status == "生产备货中" and "还有" in cell(row.get("warning")):
        days = re.search(r"还有\s*(\d+)\s*天", cell(row.get("warning")))
        if days and int(days.group(1)) <= 7:
            return "即将到货"
    if status == "取消":
        return "已取消"
    if status == "代购":
        return "待核对"
    return status or "待核对"
