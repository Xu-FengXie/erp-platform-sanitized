"""Compare effective issue definitions per product, without editing source orders."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from typing import Any

from app.coding import clean_text, normalize
from app.importer import decimal_text
from app.production_reconciliation import _number


def is_open_released_order(status: str) -> bool:
    return clean_text(status) in {"下达", "已下达", "开工中"}


def _text(value: Fraction) -> str:
    divisor = value.denominator
    for prime in (2, 5):
        while divisor % prime == 0:
            divisor //= prime
    if divisor != 1:
        return f"{value.numerator}/{value.denominator}"
    return decimal_text(Decimal(value.numerator) / Decimal(value.denominator))


def compare_work_orders(
    expected: list[dict[str, Any]], orders: list[dict[str, Any]], base_quantity: Decimal,
) -> dict[str, Any]:
    """Normalize by batch size; exact ratios prevent false recurring-decimal differences."""
    if len(orders) < 2 or base_quantity <= 0:
        raise ValueError("至少选择两个工单，且BOM基准数量必须大于0")
    metadata: dict[str, dict[str, str]] = {}

    def collect(items: list[dict[str, Any]], field: str, factor: Fraction) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for item in items:
            quantity = _number(item.get(field))
            if field == "required_quantity" and quantity == 0:
                continue
            code = clean_text(item.get("material_code"))
            entry = result.setdefault(code, {"amounts": defaultdict(Fraction), "invalid": False, "issue_nos": set()})
            info = metadata.setdefault(code, {"material_name": "", "spec": ""})
            for key in info:
                info[key] = info[key] or clean_text(item.get(key))
            unit = clean_text(item.get("unit"))
            entry["amounts"][unit] += Fraction(quantity) * factor if quantity is not None else Fraction(0)
            entry["invalid"] |= quantity is None or not code
            if item.get("issue_no"):
                entry["issue_nos"].add(clean_text(item["issue_no"]))
        return result

    bom = collect(expected, "quantity", Fraction(1) / Fraction(base_quantity))
    actual = []
    missing_sources = []
    for order in orders:
        planned = _number(order["planned_quantity"])
        if planned is None or planned <= 0:
            raise ValueError(f"{order['work_order_no']} 的工单生产数量无效")
        if not order["issues"]:
            missing_sources.append(order["work_order_no"])
        actual.append(collect(order["issues"], "required_quantity", Fraction(1) / Fraction(planned)))

    def describe(amounts: dict[str, Fraction]) -> str:
        return "；".join(f"{_text(qty)} {unit or '未填单位'}" for unit, qty in sorted(amounts.items()))

    rows = []
    for code, info in metadata.items():
        empty = {"amounts": {}, "invalid": False, "issue_nos": set()}
        source = bom.get(code, empty)
        bom_amounts = source["amounts"]
        entries = [group.get(code, empty) for group in actual]
        quantities = [sum(entry["amounts"].values(), Fraction(0)) for entry in entries]
        order_units = {unit for entry in entries for unit in entry["amounts"]}
        target = quantities[0]
        bom_qty = sum(bom_amounts.values(), Fraction(0))
        unit = next(iter(order_units)) if len(order_units) == 1 else ""
        bom_unit = next(iter(bom_amounts)) if len(bom_amounts) == 1 else ""
        reason, status, kind = "", "一致", "无需变更"
        if missing_sources:
            status, reason = "无投料记录", "工单缺少投料数据，不能按零投料处理"
        elif source["invalid"] or any(entry["invalid"] for entry in entries):
            status, reason = "数量异常", "物料代码或数量无效"
        elif len(bom_amounts) > 1 or (bom_amounts and not bom_unit) or len(order_units) > 1 or "" in order_units:
            status, reason = "单位不一致", "同一物料存在多种或空白单位，需先核对"
        elif any(quantity != target for quantity in quantities):
            status, reason = "工单不一致", "各工单每台产品的有效投料用量不一致"
        elif code not in bom:
            kind, status, reason = "新增", "待工程变更", "各工单均有有效投料，BOM缺项"
        elif target == 0 and bom_qty != 0:
            kind, status, reason = "删除", "待工程变更", "各工单均无有效投料，BOM仍有此项"
        elif bom_qty != target or (unit and bom_unit != unit):
            kind, status = "修改", "待工程变更"
            reason = "BOM与统一投料的单位不一致" if unit and bom_unit != unit else "BOM用量与统一投料用量不一致"
        blocked = status not in {"一致", "待工程变更"}
        order_inconsistent = not missing_sources and not any(entry["invalid"] for entry in entries) and any(
            entry["amounts"] != entries[0]["amounts"] for entry in entries[1:]
        )
        row = {"material_code": code, **info, "order_inconsistent": order_inconsistent,
               "bom_quantity": _text(bom_qty) if not source["invalid"] and len(bom_amounts) <= 1 else describe(bom_amounts),
               "bom_units": "、".join(bom_amounts), "status": status, "change_type": "待核对" if blocked else kind,
               "suggested_quantity": "" if blocked else _text(target * Fraction(base_quantity)),
               "suggested_unit": "" if blocked else unit or bom_unit, "reason": reason,
               "issue_no": "、".join(sorted({no for entry in entries for no in entry["issue_nos"]}))}
        for order, entry, quantity in zip(orders, entries, quantities):
            prefix = f"order_{order['id']}"
            row[prefix + "_quantity"] = "" if order["work_order_no"] in missing_sources or entry["invalid"] else (
                _text(quantity) if len(entry["amounts"]) <= 1 else describe(entry["amounts"]))
            row[prefix + "_unit"] = "、".join(entry["amounts"])
        rows.append(row)
    priorities = {"删除": 0, "修改": 1, "新增": 2, "待核对": 3, "无需变更": 4}
    rows.sort(key=lambda row: (priorities[row["change_type"]], normalize(row["material_code"])))
    counts = Counter(row["change_type"] for row in rows)
    return {"rows": rows, "change_summary": {key: counts[key] for key in priorities},
            "blocked_count": counts["待核对"], "change_count": sum(counts[key] for key in ("删除", "修改", "新增")),
            "can_export_changes": not missing_sources and not counts["待核对"] and any(counts[key] for key in ("删除", "修改", "新增")),
            "warnings": [f"以下工单无投料记录：{'、'.join(missing_sources)}"] if missing_sources else []}
