from dataclasses import dataclass
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from re import sub
from unicodedata import normalize
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request as HttpRequest, build_opener

from openpyxl import load_workbook


SHEET = "物料请购"
SYSTEM_ORIGIN = "http://127.0.0.1:8765"
HEADERS = {
    "applicant": ("请购人", "需求人", "申请人", "请购人姓名"),
    "oa": ("OA流程号", "OA单号", "OA流程编号"),
    "code": ("编码", "代码", "物料编码", "物料代码"),
    "name": ("名称", "物料名称", "产品名称"),
    "model": ("规格型号", "型号规格", "规格/型号", "规格", "型号"),
    "desc_cn": ("产品描述", "中文描述", "描述"),
    "name_en": ("Product name", "英文名称", "产品英文名称"),
    "desc_en": ("Product description", "英文描述", "产品英文描述"),
    "brand_cn": ("商品品牌_FName", "商品品牌", "中文品牌"),
    "brand_en": ("Brand", "英文品牌", "品牌"),
    "unit": ("计量单位组_FName", "计量单位_FName", "计量单位", "单位"),
    "quantity": ("数量", "需求数量", "请购数量"),
    "needed": ("需求时间", "需求日期", "期望到货日期", "期望交期"),
    "project": ("项目", "用途/请购原因", "用途/申请原因", "Project name", "用途(项目)"),
    "remark": ("备注",),
}
REQUIRED_HEADERS = ("applicant", "oa", "code", "name", "model", "unit", "quantity", "needed", "project")


def clean(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip().strip("\ufeff\u200b").strip()


def header_key(value: object) -> str:
    return sub(r"[\s_]+", "", normalize("NFKC", clean(value))).casefold()


def date_value(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean(value).replace("/", "-").replace(".", "-").split(" ")[0]
    if text:
        try:
            return datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError:
            pass
    return None


@dataclass(frozen=True)
class Request:
    number: int
    applicant: str
    project: str
    code: str
    name: str
    model: str
    desc_cn: str
    name_en: str
    desc_en: str
    brand_cn: str
    brand_en: str
    unit: str
    quantity: str
    needed: date | None
    remark: str
    trace: str = ""
    custom: bool | None = None


def read_system_requests(item_ids: tuple[int, ...], *, skip_submitted: bool = False) -> list[Request]:
    url = SYSTEM_ORIGIN + "/api/demand-requests/oa-draft/selection"
    request = HttpRequest(
        url + ("?skip_submitted=true" if skip_submitted else ""),
        data=json.dumps({"item_ids": item_ids}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=8) as response:
            payload = json.load(response)
    except HTTPError as exc:
        try:
            message = json.load(exc).get("detail")
        except (ValueError, AttributeError):
            message = None
        raise ValueError(message or "主系统无法读取选中需求，请刷新后重新勾选。") from exc
    except URLError as exc:
        raise ValueError("无法连接主系统，请确认本机主系统正在运行。") from exc
    rows = [Request(**{**row, "needed": date_value(row["needed"])}) for row in payload["rows"]]
    returned = {row.number for row in rows}
    if len(rows) != len(returned) or not returned <= set(item_ids) or (not skip_submitted and returned != set(item_ids)):
        raise ValueError("选中的需求已变化，请回主系统重新勾选。")
    return rows


def read_pending(path: Path) -> list[Request]:
    with path.open("rb") as source:
        book = load_workbook(source, read_only=True, data_only=True, keep_links=False)
        try:
            if SHEET not in book.sheetnames:
                raise ValueError(f"未找到工作表「{SHEET}」。")
            rows = iter(book[SHEET].values)
            keys = [header_key(value) for value in next(rows, ())]
            columns: dict[str, int] = {}
            for field, aliases in HEADERS.items():
                accepted = {header_key(alias) for alias in aliases}
                found = [i for i, key in enumerate(keys)
                         if key in accepted or (field == "project" and key.startswith(
                             ("用途/请购原因(", "用途/申请原因(")))]
                if len(found) > 1:
                    raise ValueError(f"「{aliases[0]}」表头有多个匹配，请核对工作簿。")
                if found:
                    columns[field] = found[0]
            missing = [HEADERS[key][0] for key in REQUIRED_HEADERS if key not in columns]
            if missing:
                raise ValueError("缺少表头：" + "、".join(missing))
            pending = []
            for idx, row in enumerate(rows, 2):
                def get(field: str) -> object:
                    col = columns.get(field, len(row))
                    return row[col] if col < len(row) else None

                if not clean(get("applicant")) or clean(get("oa")):
                    continue
                fields = {key: clean(get(key)) for key in HEADERS if key not in {"oa", "needed"}}
                pending.append(Request(number=idx, needed=date_value(get("needed")), **fields))
            return pending[::-1]
        finally:
            book.close()


def build_fields(row: Request, custom: bool, today: date, reason: str = "") -> dict[str, str | date]:
    missing = [
        label for value, label in (
            (row.code, "物料编码"), (row.name, "名称"), (row.model, "规格型号"),
            (row.project, "项目"), (row.unit, "计量单位"), (row.needed, "需求时间"),
        ) if not value or value in ("*", "/", "-")
    ]
    if missing:
        raise ValueError(f"第 {row.number} 行缺少有效信息：" + "、".join(missing))
    try:
        quantity = Decimal(row.quantity)
        if not quantity.is_finite() or quantity <= 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise ValueError(f"第 {row.number} 行数量无效：{row.quantity or '空白'}") from None
    quantity_text = format(quantity, "f")
    if "." in quantity_text:
        quantity_text = quantity_text.rstrip("0").rstrip(".")
    brands = []
    for brand in (row.brand_cn, row.brand_en):
        if brand and brand not in ("*", "/", "-") and brand.casefold() not in {x.casefold() for x in brands}:
            brands.append(brand)
    assert row.needed is not None
    return {
        "Apply Date": today,
        "Apply Reason": clean(reason) or f"{row.project} 项目物料请购",
        "Purchase Type": "material purchase",
        "Project name": row.project,
        "Product Classification": row.code,
        "Product Name(CN)": row.name,
        "Product Name(EN)": row.name_en,
        "Std./None Std.": "None Std." if custom else "Std.",
        "Drawing No.": row.model if custom else "NA",
        "Type/Main Spec.": "NA" if custom else row.model,
        "Product Description(CN)": row.desc_cn,
        "Product Description(EN)": row.desc_en,
        "Brandname(CN&EN)": " / ".join(brands),
        "QTY": quantity_text,
        "Basic Unit": row.unit,
        "Expect Date": row.needed,
        "Request reason": row.project,
        "Remark": clean(row.remark) or "/",
    }
