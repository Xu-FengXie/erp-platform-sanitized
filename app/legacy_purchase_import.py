from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel


def clean_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def decimal_value(value: object) -> Decimal:
    try:
        return Decimal(clean_text(value) or "0")
    except InvalidOperation:
        return Decimal("0")


def format_quantity(value: object) -> str:
    number = decimal_value(value)
    return format(number.normalize(), "f") if number else "0"


def normalized_code(value: object) -> str:
    result = re.sub(r"[（(]\s*待编码\s*[)）]", "", clean_text(value), flags=re.I)
    return re.sub(r"[\s。\.]+$", "", result).strip()


def source_date(value: object, oa_number: str = "") -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and value > 0:
        try:
            return from_excel(value).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            pass
    raw = clean_text(value)
    for pattern in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(raw, pattern).date().isoformat()
        except ValueError:
            continue
    if re.fullmatch(r"\d{12}", oa_number):
        try:
            return datetime.strptime(oa_number[:8], "%Y%m%d").date().isoformat()
        except ValueError:
            pass
    return ""


def is_material_line(values: list[object]) -> bool:
    identity = [clean_text(values[index]) for index in (2, 3, 4)]
    return decimal_value(values[11]) > 0 and any(value not in {"", "0", "/"} for value in identity)


@dataclass
class LegacyPurchaseIssue:
    oa_flow_no: str
    source_rows: list[int]
    message: str


@dataclass
class LegacyPurchaseGroup:
    request_no: str
    requester: str
    application_date: str
    pr_no: str
    project_name: str
    required_date: str
    status: str = "已提交"
    source_rows: list[int] = field(default_factory=list)
    items: list[dict[str, str]] = field(default_factory=list)

    def to_payload(self, source_file: str) -> dict[str, Any]:
        header_notes = [f"来源：{source_file}/物料请购", f"OA流程号：{self.request_no}"]
        if self.application_date:
            header_notes.append(f"申请日期：{self.application_date}")
        if self.pr_no:
            header_notes.append(f"PR单号：{self.pr_no}")
        return {
            "request_no": self.request_no,
            "requester": self.requester,
            "department": "来源表未提供",
            "project_no": "",
            "project_name": self.project_name,
            "required_date": self.required_date,
            "priority": "普通",
            "status": self.status,
            "purpose": self.project_name,
            "remark": "；".join(header_notes),
            "source_method": "历史表格导入",
            "source_file": source_file,
            "items": self.items,
        }


@dataclass
class LegacyPurchaseParseResult:
    groups: list[LegacyPurchaseGroup] = field(default_factory=list)
    issues: list[LegacyPurchaseIssue] = field(default_factory=list)


def line_payload(
    row_number: int,
    values: list[object],
    material_codes: set[str],
) -> dict[str, str]:
    source_code = normalized_code(values[2])
    existing_code = normalized_code(values[23])
    if existing_code and existing_code in material_codes:
        material_code = existing_code
    elif source_code in material_codes:
        material_code = source_code
    else:
        material_code = existing_code or source_code

    notes = [clean_text(values[14])]
    if clean_text(values[22]).lower() in {"是", "yes"}:
        notes.append("需新建物料号")
    if existing_code and existing_code != source_code:
        notes.append(f"申请编码：{source_code or '空'}；现有物料号：{existing_code}")
    purchase_quantity = clean_text(values[25])
    if purchase_quantity and decimal_value(purchase_quantity) > 0:
        notes.append(f"来源采购数：{format_quantity(purchase_quantity)}")
    notes.append(f"来源行：{row_number}")

    return {
        "material_code": material_code,
        "material_name": clean_text(values[3]),
        "spec": clean_text(values[4]),
        "product_desc": clean_text(values[5]),
        "product_name": clean_text(values[6]),
        "product_desc_en": clean_text(values[7]),
        "brand": clean_text(values[8]),
        "brand_en": clean_text(values[9]),
        "material_attr": "外购",
        "unit": clean_text(values[10]) or "个",
        "quantity": format_quantity(values[11]),
        "required_date": source_date(values[12]),
        "purpose": clean_text(values[13]),
        "remark": "；".join(note for note in notes if note),
    }


def parse_legacy_purchase_workbook(
    workbook_path: str | Path,
    material_codes: set[str],
) -> LegacyPurchaseParseResult:
    workbook_path = Path(workbook_path)
    workbook = load_workbook(workbook_path, read_only=True, data_only=True, keep_vba=True)
    if "物料请购" not in workbook.sheetnames:
        raise ValueError("工作簿中未找到“物料请购”工作表")
    sheet = workbook["物料请购"]
    headers = [clean_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, max_col=26, values_only=True))]
    required_headers = {"请购人", "代码", "名称", "规格型号", "数量", "OA流程号"}
    if not required_headers.issubset(headers):
        missing = "、".join(sorted(required_headers.difference(headers)))
        raise ValueError(f"物料请购表头不完整，缺少：{missing}")

    raw_groups: dict[str, list[tuple[int, list[object]]]] = {}
    result = LegacyPurchaseParseResult()
    current_oa = ""
    current_requester = ""
    for row_number, row_values in enumerate(
        sheet.iter_rows(min_row=2, max_col=26, values_only=True),
        start=2,
    ):
        values = list(row_values)
        oa_number = clean_text(values[16])
        requester = clean_text(values[1])
        if oa_number:
            current_oa = oa_number
            current_requester = requester
            raw_groups.setdefault(current_oa, [])
        elif requester and current_oa and current_requester and requester != current_requester:
            if any(clean_text(values[index]) not in {"", "0", "/"} for index in (2, 3, 4, 11)):
                result.issues.append(
                    LegacyPurchaseIssue(
                        oa_flow_no="",
                        source_rows=[row_number],
                        message="该行没有OA流程号，且请购人与上一张申请不同，未自动归入上一张请购单",
                    )
                )
            current_oa = ""
            current_requester = ""
        if current_oa:
            raw_groups[current_oa].append((row_number, values))

    for oa_number, raw_rows in raw_groups.items():
        source_rows = [row_number for row_number, _ in raw_rows]
        item_rows = [(row_number, values) for row_number, values in raw_rows if is_material_line(values)]
        if not item_rows:
            result.issues.append(
                LegacyPurchaseIssue(
                    oa_flow_no=oa_number,
                    source_rows=source_rows,
                    message="该OA组填写了数量，但物料代码、名称和规格均为空，无法录入物料明细",
                )
            )
            continue

        requesters = sorted({clean_text(values[1]) for _, values in item_rows if clean_text(values[1])})
        if not requesters:
            result.issues.append(
                LegacyPurchaseIssue(
                    oa_flow_no=oa_number,
                    source_rows=[row_number for row_number, _ in item_rows],
                    message="请购人为空，无法确认记录归属",
                )
            )
            continue
        if len(requesters) > 1:
            result.issues.append(
                LegacyPurchaseIssue(
                    oa_flow_no=oa_number,
                    source_rows=[row_number for row_number, _ in item_rows],
                    message=f"同一OA组出现多个请购人：{'、'.join(requesters)}",
                )
            )
            continue

        missing_code_rows = [row_number for row_number, values in item_rows if not (normalized_code(values[2]) or normalized_code(values[23]))]
        if missing_code_rows:
            result.issues.append(
                LegacyPurchaseIssue(
                    oa_flow_no=oa_number,
                    source_rows=missing_code_rows,
                    message="物料代码为空，无法录入物料明细",
                )
            )
            continue

        projects = list(dict.fromkeys(clean_text(values[13]) for _, values in item_rows if clean_text(values[13])))
        required_dates = list(dict.fromkeys(source_date(values[12]) for _, values in item_rows if source_date(values[12])))
        application_values = [values[15] for _, values in raw_rows if values[15] not in (None, "")]
        pr_numbers = list(dict.fromkeys(clean_text(values[17]) for _, values in raw_rows if clean_text(values[17])))
        result.groups.append(
            LegacyPurchaseGroup(
                request_no=oa_number,
                requester=requesters[0],
                application_date=source_date(application_values[0] if application_values else None, oa_number),
                pr_no="、".join(pr_numbers),
                project_name=" / ".join(projects),
                required_date=required_dates[0] if len(required_dates) == 1 else "",
                source_rows=[row_number for row_number, _ in item_rows],
                items=[line_payload(row_number, values, material_codes) for row_number, values in item_rows],
            )
        )
    workbook.close()
    return result
