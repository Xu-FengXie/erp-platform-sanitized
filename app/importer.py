from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from openpyxl import load_workbook
import xlrd
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.coding import (
    category_name_from_full_name,
    clean_text,
    code_level,
    is_material_code,
    material_serial_profile,
    material_status_is_inactive,
    next_category_code,
    next_material_code,
    normalize,
    parent_prefix,
    serial_number,
    serial_width,
)
from app.category_knowledge import rebuild_category_knowledge_cards
from app.models import DuplicateReview, ImportBatch, Material, MaterialCategory, MaterialManagementDetail
from app.source_bindings import resolve_bound_transfer_path, resolve_bound_transfer_selection
from app.time_utils import network_beijing_now


PROJECT_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_DIR = PROJECT_DIR.parent
MATERIAL_XLS = WORKSPACE_DIR / "物料.xls"
LEGACY_XLSM = WORKSPACE_DIR / "业务示例.xlsm"
IN_TRANSIT_XLS = WORKSPACE_DIR / "在途.xls"
PENDING_INBOUND_XLS = WORKSPACE_DIR / "待入库.xls"
STOCK_XLS = WORKSPACE_DIR / "库存.xls"
AUXILIARY_SUMMARY_XLSX = WORKSPACE_DIR / "辅料清单汇总.xlsx"
AGING_ANALYSIS_XLSX = WORKSPACE_DIR / "库龄分析.xlsx"
CODEX_TRANSFER_REGISTRY_PATH = PROJECT_DIR / "data" / "codex_transfers" / "registry.json"
SERIAL_WIDTH_REVIEW_PREFIX = "流水号位数异常："
DUPLICATE_REVIEW_SUPPRESSED_STATUSES = frozenset({"无需处理", "已修正", "已合并"})
MATERIAL_SYNC_BACKUP_DIR = PROJECT_DIR / "data" / "material_master_sync_backups"


def load_transfer_registry() -> list[dict[str, Any]]:
    if not CODEX_TRANSFER_REGISTRY_PATH.exists():
        return []
    try:
        data = json.loads(CODEX_TRANSFER_REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def sorted_transfer_registry() -> list[dict[str, Any]]:
    return sorted(load_transfer_registry(), key=lambda item: clean_text(item.get("created_at")), reverse=True)


def transfer_converted_path(item: dict[str, Any]) -> Path | None:
    path = Path(clean_text(item.get("converted_path", "")))
    return path if path.exists() and path.is_file() else None


def transfer_text(item: dict[str, Any]) -> str:
    parts = [
        clean_text(item.get("name")),
        clean_text(item.get("source_name")),
        clean_text(item.get("source_path")),
    ]
    return " ".join(parts).lower()


def transfer_sheet_names(item: dict[str, Any]) -> set[str]:
    return {clean_text(sheet.get("name")) for sheet in item.get("sheets", []) if isinstance(sheet, dict)}


def transfer_headers(item: dict[str, Any]) -> set[str]:
    headers: set[str] = set()
    for sheet in item.get("sheets", []):
        if not isinstance(sheet, dict):
            continue
        headers.update(clean_text(header) for header in sheet.get("headers", []) if clean_text(header))
    return headers


def latest_transfer_path(
    *,
    source_stems: tuple[str, ...] = (),
    source_keywords: tuple[str, ...] = (),
    sheet_names: tuple[str, ...] = (),
    required_headers: tuple[str, ...] = (),
    any_headers: tuple[str, ...] = (),
) -> Path | None:
    normalized_stems = {clean_text(stem).lower() for stem in source_stems if clean_text(stem)}
    required = {clean_text(header) for header in required_headers if clean_text(header)}
    optional = {clean_text(header) for header in any_headers if clean_text(header)}
    wanted_sheets = {clean_text(name) for name in sheet_names if clean_text(name)}
    keywords = [clean_text(keyword).lower() for keyword in source_keywords if clean_text(keyword)]
    for item in sorted_transfer_registry():
        path = transfer_converted_path(item)
        if not path:
            continue
        text = transfer_text(item)
        source_stem = Path(clean_text(item.get("source_name") or item.get("name"))).stem.lower()
        if normalized_stems and source_stem not in normalized_stems:
            continue
        if keywords and not all(keyword in text for keyword in keywords):
            continue
        sheets = transfer_sheet_names(item)
        if wanted_sheets and not (wanted_sheets & sheets):
            continue
        headers = transfer_headers(item)
        if required and not required.issubset(headers):
            continue
        if optional and not (optional & headers):
            continue
        return path
    return None


def material_source_path(session: Session | None = None) -> Path:
    bound_path = resolve_bound_transfer_path(session, "material_master") if session is not None else None
    return (
        bound_path
        or
        latest_transfer_path(
            source_stems=("物料",),
            required_headers=("代码", "名称", "规格型号"),
        )
        or latest_transfer_path(
            sheet_names=("物料",),
            required_headers=("代码", "名称", "规格型号"),
        )
        or MATERIAL_XLS
    )


def management_source_paths(session: Session | None = None) -> dict[str, tuple[Path, str]]:
    legacy_path = latest_transfer_path(source_stems=("业务示例",), sheet_names=("MRP",)) or latest_transfer_path(sheet_names=("MRP",)) or LEGACY_XLSM
    requested_path = (
        latest_transfer_path(
            source_stems=("请购",),
            required_headers=("数量",),
            any_headers=("物料长代码", "物料代码", "代码", "现有物料号"),
        )
        or legacy_path
    )
    in_transit_path = latest_transfer_path(source_stems=("在途",), any_headers=("在途数量", "入库数量", "数量"))
    pending_path = latest_transfer_path(source_stems=("待入库",), any_headers=("待入库数量", "入库关联数量", "数量"))
    stock_path = latest_transfer_path(source_stems=("库存",), any_headers=("常用单位数量", "基本单位数量"))
    auxiliary_path = latest_transfer_path(source_stems=("辅料清单汇总",), any_headers=("物料代码", "Part Number", "Material Code"))
    aging_path = latest_transfer_path(
        source_stems=("库龄分析",),
        any_headers=("361-540天数量", "361-540天金额", ">540天数量", ">540天金额", "540天以上"),
    )
    sources = {
        "requested": (requested_path, "" if requested_path != legacy_path else "物料请购"),
        "allocated": (legacy_path, "MRP"),
        "in_transit": (in_transit_path or legacy_path, "" if in_transit_path else "在途"),
        "pending_inbound": (pending_path or legacy_path, "" if pending_path else "待入库"),
        "stock": (stock_path or legacy_path, "" if stock_path else "库存"),
        "auxiliary": (auxiliary_path or AUXILIARY_SUMMARY_XLSX, ""),
        "aging": (aging_path or AGING_ANALYSIS_XLSX, "数据"),
    }
    binding_keys = {
        "requested": "management_requested",
        "allocated": "management_allocated",
        "in_transit": "management_in_transit",
        "pending_inbound": "management_pending_inbound",
        "stock": "management_stock",
        "auxiliary": "management_auxiliary",
        "aging": "management_aging",
    }
    if session is not None:
        for role, source_key in binding_keys.items():
            bound = resolve_bound_transfer_selection(session, source_key)
            if bound:
                sources[role] = bound
    return sources


def rebuild_database(session: Session, material_path: Path | None = None) -> ImportBatch:
    material_path = material_path or material_source_path(session)
    session.execute(delete(Material))
    session.execute(delete(MaterialCategory))
    session.execute(delete(ImportBatch))
    session.execute(delete(DuplicateReview))
    session.commit()

    category_rows, material_rows, duplicates = import_material_table(session, material_path)
    recompute_category_rules(session)
    rebuild_category_knowledge_cards(session)
    session.commit()
    refresh_material_management_data(session)

    batch = ImportBatch(
        source_file=str(material_path),
        category_file="",
        material_rows=material_rows,
        category_rows=category_rows,
        duplicate_rows=duplicates,
    )
    session.add(batch)
    session.commit()
    return batch


def refresh_material_master_data(session: Session, material_path: Path | None = None) -> dict[str, object]:
    material_path = material_path or material_source_path(session)
    if not material_path.is_file():
        raise ValueError("物料源文件不存在，未修改现有物料数据")
    before = material_path.stat()
    source_rows = workbook_dict_rows(material_path)
    after = material_path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("物料源文件正在更新，请待文件引出完成后重新同步")
    if not source_rows or not {"代码", "名称", "规格型号"}.issubset(source_rows[0][1]):
        raise ValueError("物料源表为空或缺少代码、名称、规格型号列，未修改现有物料数据")
    # Validate the complete source before removing records absent from it.
    source_payloads: dict[str, dict[str, object]] = {}
    for source_row, row in source_rows:
        code = clean_text(row.get("代码", ""))
        if not is_material_code(code):
            continue
        payload = material_source_payload(row, source_row)
        previous = source_payloads.get(code)
        if previous and any(previous[field] != value for field, value in payload.items() if field != "source_row"):
            raise ValueError(f"源表中物料代码重复且信息冲突：{code}，请修正后重新同步")
        source_payloads.setdefault(code, payload)
    if not source_payloads:
        raise ValueError("源表未读取到有效物料，未修改现有物料数据")
    known_categories = {
        category.prefix: category
        for category in session.scalars(select(MaterialCategory)).all()
    }
    existing_by_code = {
        material.code: material
        for material in session.scalars(select(Material)).all()
    }
    removed = [existing_by_code[code] for code in sorted(existing_by_code.keys() - source_payloads.keys())]
    backup_file = ""
    if removed:
        MATERIAL_SYNC_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup_path = MATERIAL_SYNC_BACKUP_DIR / f"{network_beijing_now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.json"
        snapshot = {
            "source_file": str(material_path),
            "created_at": network_beijing_now().isoformat(),
            "source_materials": len(source_payloads),
            "removed_materials": [
                {column.name: getattr(material, column.name) for column in Material.__table__.columns}
                for material in removed
            ],
        }
        with backup_path.open("x", encoding="utf-8") as stream:
            json.dump(snapshot, stream, ensure_ascii=False, indent=2, default=str)
        backup_file = str(backup_path)
    seen_codes: set[str] = set()
    source_material_rows = 0
    added_materials = 0
    updated_materials = 0
    category_rows = 0
    duplicate_rows = 0

    for source_row, row in source_rows:
        code = clean_text(row.get("代码", ""))
        if not code:
            continue
        full_name = material_source_value(row, "全名", "物料全名")
        name = clean_text(row.get("名称", "")) or category_name_from_full_name(full_name)
        if is_material_code(code):
            source_material_rows += 1
            if code in seen_codes:
                duplicate_rows += 1
                continue
            seen_codes.add(code)
            payload = material_source_payload(row, source_row)
            material = existing_by_code.get(code)
            if material:
                changed = False
                for field, value in payload.items():
                    if field == "code":
                        continue
                    if getattr(material, field) != value:
                        setattr(material, field, value)
                        changed = True
                if changed:
                    updated_materials += 1
            else:
                material = Material(**payload)
                session.add(material)
                session.flush()
                existing_by_code[code] = material
                added_materials += 1
            ensure_category_chain(
                session,
                known_categories,
                material.category_prefix,
                material.category_full_name,
                "物料父级",
                source_row,
                overwrite=True,
            )
        else:
            if upsert_category(session, known_categories, code, name, full_name, "物料", source_row, overwrite=True):
                category_rows += 1

    for material in removed:
        session.delete(material)
    session.flush()
    recompute_material_review_statuses(session, commit=False)
    session.flush()
    recompute_category_rules(session, commit=False)
    session.flush()
    knowledge_result = rebuild_category_knowledge_cards(session)
    batch = ImportBatch(
        source_file=str(material_path),
        category_file="刷新来源数据",
        material_rows=source_material_rows,
        category_rows=category_rows,
        duplicate_rows=duplicate_rows,
    )
    session.add(batch)
    session.commit()
    return {
        "source_file": str(material_path),
        "source_material_rows": source_material_rows,
        "added_materials": added_materials,
        "updated_materials": updated_materials,
        "removed_materials": len(removed),
        "removed_codes": [material.code for material in removed],
        "backup_file": backup_file,
        "category_rows": category_rows,
        "duplicate_rows": duplicate_rows,
        "batch_id": batch.id,
        "knowledge_cards": knowledge_result,
    }


def ensure_imported(session: Session) -> None:
    material_count = session.scalar(select(func.count()).select_from(Material)) or 0
    category_count = session.scalar(select(func.count()).select_from(MaterialCategory)) or 0
    if material_count == 0 or category_count == 0:
        rebuild_database(session)
    else:
        refresh_material_management_data(session)


def material_source_value(row: dict[str, str], *headers: str) -> str:
    for header in headers:
        value = clean_text(row.get(header, ""))
        if value:
            return value
    return ""


def material_source_payload(row: dict[str, str], source_row: int | None) -> dict[str, object]:
    code = clean_text(row.get("代码", ""))
    full_name = material_source_value(row, "全名", "物料全名")
    name = clean_text(row.get("名称", "")) or category_name_from_full_name(full_name)
    spec = clean_text(row.get("规格型号", ""))
    brand = material_source_value(row, "商品品牌", "商品品牌_FName")
    return {
        "code": code,
        "name": name,
        "full_name": full_name,
        "spec": spec,
        "brand": brand,
        "product_desc": clean_text(row.get("产品描述", "")),
        "product_name": clean_text(row.get("Product name", "")),
        "brand_en": clean_text(row.get("Brand", "")),
        "product_desc_en": clean_text(row.get("Product description", "")),
        "account_code": material_source_value(row, "存货科目代码", "存货科目代码_FNumber"),
        "material_attr": material_source_value(row, "物料属性", "物料属性_FName"),
        "unit_group": material_source_value(row, "计量单位组", "计量单位组_FName"),
        "unit": material_source_value(
            row,
            "采购计量单位",
            "采购计量单位_FName",
            "计量单位",
            "基本计量单位_FName",
        ),
        "material_status": material_status_from_row(row),
        "disabled_at": clean_text(row.get("禁用时间", "")),
        "disabled_by": clean_text(row.get("禁用人", "")),
        "category_prefix": parent_prefix(code),
        "category_full_name": "_".join(full_name.split("_")[:-1]) if "_" in full_name else "",
        "serial_number": serial_number(code),
        "serial_width": serial_width(code),
        "normalized_name": normalize(name),
        "normalized_spec": normalize(spec),
        "normalized_brand": normalize(brand),
        "source_row": source_row,
    }


def import_material_table(session: Session, path: Path) -> tuple[int, int, int]:
    known_categories: dict[str, MaterialCategory] = {}
    category_rows = 0
    material_rows = 0
    duplicates = 0

    for source_row, row in workbook_dict_rows(path):
        code = row.get("代码", "")
        if not code:
            continue
        full_name = material_source_value(row, "全名", "物料全名")
        name = row.get("名称", "") or category_name_from_full_name(full_name)
        if is_material_code(code):
            material = Material(**material_source_payload(row, source_row))
            session.add(material)
            try:
                session.flush()
                material_rows += 1
            except IntegrityError:
                session.rollback()
                duplicates += 1
            ensure_category_chain(session, known_categories, material.category_prefix, material.category_full_name, "物料父级", source_row)
        else:
            if upsert_category(session, known_categories, code, name, full_name, "物料", source_row):
                category_rows += 1
    session.commit()
    recompute_material_review_statuses(session)
    return category_rows, material_rows, duplicates


def recompute_category_rules(session: Session, *, commit: bool = True) -> None:
    categories = session.scalars(select(MaterialCategory)).all()
    materials = session.scalars(select(Material)).all()
    children_by_parent: dict[str, list[str]] = defaultdict(list)
    serials_by_prefix: dict[str, list[tuple[int, int]]] = defaultdict(list)
    material_count_by_prefix: Counter[str] = Counter()
    disabled_count_by_prefix: Counter[str] = Counter()
    pending_count_by_prefix: Counter[str] = Counter()
    marked_count_by_prefix: Counter[str] = Counter()

    for category in categories:
        if category.parent_prefix:
            children_by_parent[category.parent_prefix].append(category.prefix)
    for material in materials:
        serials_by_prefix[material.category_prefix].append((material.serial_number, material.serial_width))
        material_count_by_prefix[material.category_prefix] += 1
        for prefix in category_prefix_and_ancestors(material.category_prefix):
            if material.material_status == "已禁用":
                disabled_count_by_prefix[prefix] += 1
            if material.review_status == "待维护":
                pending_count_by_prefix[prefix] += 1
            if material.review_status == "已标记":
                marked_count_by_prefix[prefix] += 1

    for category in categories:
        child_suggestion = next_category_code(
            category.prefix,
            children_by_parent.get(category.prefix, []),
            peer_child_prefixes(category.prefix, children_by_parent),
        )
        material_suggestion = next_material_code(category.prefix, serials_by_prefix.get(category.prefix, []))
        category.child_count = len(children_by_parent.get(category.prefix, []))
        category.material_count = material_count_by_prefix[category.prefix]
        category.disabled_material_count = disabled_count_by_prefix[category.prefix]
        category.pending_material_count = pending_count_by_prefix[category.prefix]
        category.marked_material_count = marked_count_by_prefix[category.prefix]
        material_width, max_material_serial = material_serial_profile(serials_by_prefix.get(category.prefix, []))
        category.max_material_serial = max_material_serial
        category.material_serial_width = material_width
        category.next_material_code = material_suggestion.code
        category.next_category_code = child_suggestion.code
        notes = []
        if child_suggestion.status == "已用完":
            notes.append(child_suggestion.note)
        if material_suggestion.status == "需维护":
            notes.append(material_suggestion.note)
        if category.child_count:
            notes.append(f"下级分类 {category.child_count} 个")
        if category.material_count:
            notes.append(f"已有物料 {category.material_count} 个")
        category.rule_note = "；".join(notes)
    if commit:
        session.commit()


def material_status_from_row(row: dict[str, str]) -> str:
    disabled_flag = material_source_value(row, "是否禁用").casefold()
    usage_status = material_source_value(row, "使用状态", "使用状态_FName").casefold()
    if disabled_flag in {"1", "1.0", "是", "true", "已禁用", "禁用", "停用"}:
        return "已禁用"
    if "禁用" in usage_status or "停用" in usage_status:
        return "已禁用"
    if clean_text(row.get("禁用时间", "")) or clean_text(row.get("禁用人", "")):
        return "已禁用"
    if usage_status in {"未使用", "未启用"}:
        return "未使用"
    return "使用中"


def recompute_material_review_statuses(session: Session, *, commit: bool = True) -> None:
    materials = session.scalars(select(Material)).all()
    active_materials = [item for item in materials if not material_status_is_inactive(item.material_status)]
    name_counter = Counter(item.normalized_name for item in active_materials if item.normalized_name)
    spec_counter = Counter(item.normalized_spec for item in active_materials if item.normalized_spec)
    serial_widths_by_category: dict[str, set[int]] = defaultdict(set)
    for material in active_materials:
        if material.category_prefix and material.serial_width >= 3:
            serial_widths_by_category[material.category_prefix].add(material.serial_width)
    mixed_serial_widths = {
        prefix: sorted(widths)
        for prefix, widths in serial_widths_by_category.items()
        if len(widths) > 1
    }
    identity_counter = Counter(
        (item.normalized_name, item.normalized_spec, item.normalized_brand)
        for item in active_materials
        if item.normalized_name and item.normalized_spec
    )
    review_statuses: dict[tuple[str, str], str] = {}
    for review in session.scalars(
        select(DuplicateReview).order_by(DuplicateReview.updated_at.desc(), DuplicateReview.id.desc())
    ).all():
        key = (clean_text(review.group_type), clean_text(review.group_key))
        review_statuses.setdefault(key, clean_text(review.status))

    for material in materials:
        note_parts = [
            part.strip()
            for part in clean_text(material.review_note).split("；")
            if part.strip() and not part.strip().startswith(SERIAL_WIDTH_REVIEW_PREFIX)
        ]
        mixed_widths = mixed_serial_widths.get(material.category_prefix)
        if mixed_widths:
            width_text = "、".join(f"{width}位" for width in mixed_widths)
            note_parts.append(
                f"{SERIAL_WIDTH_REVIEW_PREFIX}同一分类 {material.category_prefix} 存在 {width_text} 流水号混用"
            )
        material.review_note = "；".join(note_parts)
        if material.review_status == "已标记":
            continue
        if material_status_is_inactive(material.material_status):
            material.review_status = "正常"
            continue
        identity_key = "|".join((
            material.normalized_name,
            material.normalized_spec,
            material.normalized_brand,
        ))
        needs_review = (
            (
                name_counter[material.normalized_name] > 1
                and review_statuses.get(("name", material.normalized_name), "")
                not in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
            )
            or (
                spec_counter[material.normalized_spec] > 1
                and review_statuses.get(("spec", material.normalized_spec), "")
                not in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
            )
            or (
                identity_counter[(material.normalized_name, material.normalized_spec, material.normalized_brand)] > 1
                and review_statuses.get(("identity", identity_key), "")
                not in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
            )
            or bool(mixed_widths)
        )
        material.review_status = "待维护" if needs_review else "正常"
    if commit:
        session.commit()


def peer_child_prefixes(parent: str, children_by_parent: dict[str, list[str]]) -> list[str]:
    grandparent = parent_prefix(parent)
    if not grandparent:
        return []
    peers = [prefix for prefix in children_by_parent.get(grandparent, []) if prefix != parent]
    related: list[str] = []
    for peer in peers:
        related.extend(children_by_parent.get(peer, []))
    return related


def category_prefix_and_ancestors(prefix: str) -> list[str]:
    parts = prefix.split(".")
    return [".".join(parts[:idx]) for idx in range(1, len(parts) + 1)]


def upsert_category(
    session: Session,
    cache: dict[str, MaterialCategory],
    prefix: str,
    name: str,
    full_name: str,
    source: str,
    source_row: int | None,
    overwrite: bool = False,
) -> bool:
    prefix = clean_text(prefix)
    if not prefix:
        return False
    existing = cache.get(prefix) or session.scalar(select(MaterialCategory).where(MaterialCategory.prefix == prefix))
    if existing:
        if (overwrite and name) or (not existing.name and name):
            existing.name = name
        if (overwrite and full_name) or (not existing.full_name and full_name):
            existing.full_name = full_name
        if overwrite:
            existing.parent_prefix = parent_prefix(prefix) or None
            existing.level = code_level(prefix)
            existing.source = source
            existing.source_row = source_row
        cache[prefix] = existing
        return False
    category = MaterialCategory(
        prefix=prefix,
        name=clean_text(name) or category_name_from_full_name(full_name, prefix),
        full_name=clean_text(full_name) or clean_text(name) or prefix,
        parent_prefix=parent_prefix(prefix) or None,
        level=code_level(prefix),
        source=source,
        source_row=source_row,
    )
    session.add(category)
    session.flush()
    cache[prefix] = category
    return True


def ensure_category_chain(
    session: Session,
    cache: dict[str, MaterialCategory],
    prefix: str,
    full_name: str,
    source: str,
    source_row: int | None,
    overwrite: bool = False,
) -> None:
    parts = prefix.split(".")
    name_parts = [part for part in full_name.split("_") if part]
    for idx in range(1, len(parts) + 1):
        current = ".".join(parts[:idx])
        current_full = "_".join(name_parts[:idx]) if len(name_parts) >= idx else current
        name = name_parts[idx - 1] if len(name_parts) >= idx else current
        upsert_category(session, cache, current, name, current_full, source, source_row, overwrite=overwrite)


def workbook_dict_rows(path: Path, sheet_name: str = "", sheet_index: int = 0) -> list[tuple[int, dict[str, str]]]:
    if not path.exists():
        return []
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet_name and sheet_name in workbook.sheetnames:
                sheet = workbook[sheet_name]
            else:
                sheet = workbook.worksheets[min(sheet_index, len(workbook.worksheets) - 1)]
            header_values = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
            headers = [clean_text(value) for value in header_values]
            max_col = max((index + 1 for index, header in enumerate(headers) if header), default=len(headers))
            rows: list[tuple[int, dict[str, str]]] = []
            for row_number, values in enumerate(sheet.iter_rows(min_row=2, max_col=max_col, values_only=True), start=2):
                row = {
                    header: clean_text(values[index] if len(values) > index else "")
                    for index, header in enumerate(headers[:max_col])
                    if header
                }
                if any(row.values()):
                    rows.append((row_number, row))
            return rows
        finally:
            workbook.close()

    workbook = xlrd.open_workbook(str(path))
    sheet = workbook.sheet_by_name(sheet_name) if sheet_name and sheet_name in workbook.sheet_names() else workbook.sheet_by_index(sheet_index)
    headers = [cell_text(sheet, 0, col) for col in range(sheet.ncols)]
    header_map = {name: idx for idx, name in enumerate(headers) if name}
    rows = []
    for row_idx in range(1, sheet.nrows):
        row = {header: cell_text(sheet, row_idx, col_idx) for header, col_idx in header_map.items()}
        if any(row.values()):
            rows.append((row_idx + 1, row))
    return rows


def refresh_material_management_data(session: Session) -> dict[str, object]:
    sources = management_source_paths(session)
    requested_path, requested_sheet = sources["requested"]
    allocated_path, allocated_sheet = sources["allocated"]
    in_transit_path, in_transit_sheet = sources["in_transit"]
    pending_path, pending_sheet = sources["pending_inbound"]
    stock_path, stock_sheet = sources["stock"]
    auxiliary_path, _ = sources["auxiliary"]
    aging_path, aging_sheet = sources["aging"]

    requested_details = requested_detail_rows(requested_path, requested_sheet)
    allocated_details = mrp_allocated_detail_rows(allocated_path, allocated_sheet)
    in_transit_details = source_quantity_detail_rows(
        in_transit_path,
        source_type="在途",
        sheet_index=0,
        sheet_name=in_transit_sheet,
        code_header="物料长代码",
        quantity_headers=("未入库数", "在途数量"),
        fallback_quantity_header="数量",
        received_header="入库数量",
        skip_closed=True,
        require_approved=False,
    )
    pending_details = source_quantity_detail_rows(
        pending_path,
        source_type="待入库",
        sheet_index=0,
        sheet_name=pending_sheet,
        code_header="物料长代码",
        quantity_headers=("待入库数量",),
        fallback_quantity_header="数量",
        received_header="入库关联数量",
        skip_closed=True,
        require_approved=False,
    )
    stock_details = source_quantity_detail_rows(
        stock_path,
        source_type="库存",
        sheet_index=0,
        sheet_name=stock_sheet,
        code_header="物料代码",
        quantity_headers=("常用单位数量", "基本单位数量"),
    )
    requested = detail_totals(requested_details)
    allocated = detail_totals(allocated_details)
    in_transit = detail_totals(in_transit_details)
    pending_inbound = detail_totals(pending_details)
    stock = detail_totals(stock_details)
    auxiliary_usage = read_auxiliary_summary(auxiliary_path)
    aging = read_inventory_aging_analysis(aging_path, aging_sheet)

    session.execute(delete(MaterialManagementDetail))
    session.add_all(
        detail_to_model(item)
        for item in requested_details + allocated_details + in_transit_details + pending_details + stock_details
    )

    materials = session.scalars(select(Material)).all()
    matched = {
        "requested": 0,
        "in_transit": 0,
        "pending_inbound": 0,
        "stock": 0,
        "allocated": 0,
        "auxiliary": 0,
    }
    for material in materials:
        code = material.code
        material.requested_qty = decimal_text(requested.get(code, Decimal("0")))
        material.in_transit_qty = decimal_text(in_transit.get(code, Decimal("0")))
        material.pending_inbound_qty = decimal_text(pending_inbound.get(code, Decimal("0")))
        material.stock_qty = decimal_text(stock.get(code, Decimal("0")))
        material.allocated_qty = decimal_text(allocated.get(code, Decimal("0")))
        material.is_auxiliary = "是" if code in auxiliary_usage else "否"
        material.auxiliary_usage = "；".join(auxiliary_usage.get(code, [])[:8])
        aging_item = aging.get(code, {})
        material.inventory_unit_price = decimal_text(aging_item.get("inventory_unit_price", Decimal("0")))
        material.inventory_value = decimal_text(aging_item.get("inventory_value", Decimal("0")))
        material.aging_0_180_qty = decimal_text(aging_item.get("aging_0_180_qty", Decimal("0")))
        material.aging_0_180_value = decimal_text(aging_item.get("aging_0_180_value", Decimal("0")))
        material.aging_181_360_qty = decimal_text(aging_item.get("aging_181_360_qty", Decimal("0")))
        material.aging_181_360_value = decimal_text(aging_item.get("aging_181_360_value", Decimal("0")))
        material.aging_361_540_qty = decimal_text(aging_item.get("aging_361_540_qty", Decimal("0")))
        material.aging_361_540_value = decimal_text(aging_item.get("aging_361_540_value", Decimal("0")))
        material.aging_540_plus_qty = decimal_text(aging_item.get("aging_540_plus_qty", Decimal("0")))
        material.aging_540_plus_value = decimal_text(aging_item.get("aging_540_plus_value", Decimal("0")))
        material.stale_qty = decimal_text(aging_item.get("stale_qty", Decimal("0")))
        material.stale_value = decimal_text(aging_item.get("stale_value", Decimal("0")))
        material.stale_warehouse = clean_text(aging_item.get("stale_warehouse", ""))
        material.stale_age_label = clean_text(aging_item.get("stale_age_label", ""))
        for key, value in (
            ("requested", material.requested_qty),
            ("in_transit", material.in_transit_qty),
            ("pending_inbound", material.pending_inbound_qty),
            ("stock", material.stock_qty),
            ("allocated", material.allocated_qty),
        ):
            if decimal_value(value):
                matched[key] += 1
        if material.is_auxiliary == "是":
            matched["auxiliary"] += 1
    session.commit()
    return {
        "materials": len(materials),
        "source_files": {
            "request": str(requested_path),
            "allocated": str(allocated_path),
            "in_transit": str(in_transit_path),
            "pending_inbound": str(pending_path),
            "stock": str(stock_path),
            "auxiliary": str(auxiliary_path),
            "aging": str(aging_path),
        },
        "source_sheets": {
            "request": requested_sheet,
            "allocated": allocated_sheet,
            "in_transit": in_transit_sheet,
            "pending_inbound": pending_sheet,
            "stock": stock_sheet,
            "auxiliary": "",
            "aging": aging_sheet,
        },
        "matched": matched,
        "source_rows": {
            "requested": len(requested_details),
            "allocated": len(allocated_details),
            "in_transit": len(in_transit_details),
            "pending_inbound": len(pending_details),
            "stock": len(stock_details),
            "auxiliary": len(auxiliary_usage),
            "aging": len(aging),
        },
    }


def aggregate_requested_quantities(path: Path, sheet_name: str = "物料请购") -> dict[str, Decimal]:
    rows = read_openpyxl_rows(path, sheet_name)
    if not rows:
        rows = read_openpyxl_rows(path, "")
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        existing_code = clean_text(row.get("现有物料号", ""))
        request_code = clean_text(row.get("代码", "")) or clean_text(row.get("物料长代码", "")) or clean_text(row.get("物料代码", ""))
        code = existing_code if is_material_code(existing_code) else request_code
        if not is_material_code(code):
            continue
        quantity = decimal_value(row.get("数量", ""))
        if quantity > 0:
            totals[code] += quantity
    return totals


ORDER_NO_HEADERS = ("单据编号", "订单号", "采购订单号", "采购申请单号", "收料通知单号", "单号", "合同号")
PROJECT_NO_HEADERS = ("项目号", "项目编号", "项目代码", "工程号", "工作令号")
PROJECT_NAME_HEADERS = ("项目名称", "项目", "工程项目", "工作清单", "项目简称")
SUPPLIER_HEADERS = ("供应商", "供应商名称", "供货单位")
MATERIAL_NAME_HEADERS = ("物料名称", "名称")
SPEC_HEADERS = ("规格型号", "型号")
BRAND_HEADERS = ("商品品牌", "品牌")
UNIT_HEADERS = ("单位", "计量单位", "常用计量单位", "基本计量单位")
DOCUMENT_DATE_HEADERS = ("日期", "单据日期", "申请日期", "业务日期")
DELIVERY_DATE_HEADERS = ("交货日期", "建议采购日期", "预计到货日期", "到货日期")
AUDIT_HEADERS = ("审核标志", "审核状态")
ROW_CLOSED_HEADERS = ("行业关闭标志", "行业务关闭标志", "行关闭标志")
ORDER_CLOSED_HEADERS = ("关闭标志", "关闭标识")


def requested_detail_rows(path: Path, sheet_name: str = "物料请购") -> list[dict[str, Any]]:
    actual_sheet = workbook_sheet_name(path, sheet_name)
    rows = workbook_dict_rows(path, sheet_name=sheet_name)
    if not rows:
        rows = workbook_dict_rows(path, sheet_name="")
        actual_sheet = workbook_sheet_name(path, "")
    details: list[dict[str, Any]] = []
    for source_row, row in rows:
        if management_row_is_closed(row):
            continue
        existing_code = clean_text(row.get("现有物料号", ""))
        request_code = first_row_text(row, ("代码", "物料长代码", "物料代码"))
        code = existing_code if is_material_code(existing_code) else request_code
        if not is_material_code(code):
            continue
        quantity = decimal_value(row.get("数量", ""))
        if quantity > 0:
            details.append(source_detail_payload("已请购", path, actual_sheet, source_row, row, code, quantity, "数量"))
    return details


def source_quantity_detail_rows(
    path: Path,
    source_type: str,
    sheet_index: int,
    code_header: str,
    quantity_headers: tuple[str, ...],
    fallback_quantity_header: str = "",
    received_header: str = "",
    sheet_name: str = "",
    skip_closed: bool = False,
    require_approved: bool = False,
) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    actual_sheet = workbook_sheet_name(path, sheet_name, sheet_index)
    for source_row, row in workbook_dict_rows(path, sheet_name=sheet_name, sheet_index=sheet_index):
        code = clean_text(row.get(code_header, ""))
        if not is_material_code(code):
            continue
        if skip_closed and management_row_is_closed(row):
            continue
        if require_approved and management_row_is_unapproved(row):
            continue
        quantity_column = next((header for header in quantity_headers if clean_text(row.get(header, ""))), "")
        if quantity_column:
            quantity = decimal_value(row.get(quantity_column, ""))
        else:
            quantity = decimal_value(row.get(fallback_quantity_header, "")) if fallback_quantity_header else Decimal("0")
            quantity_column = fallback_quantity_header
            if received_header:
                quantity -= decimal_value(row.get(received_header, ""))
                quantity_column = f"{fallback_quantity_header}-{received_header}"
        if quantity > 0:
            details.append(source_detail_payload(source_type, path, actual_sheet, source_row, row, code, quantity, quantity_column))
    return details


def workbook_sheet_name(path: Path, sheet_name: str = "", sheet_index: int = 0) -> str:
    if not path.exists():
        return sheet_name
    suffix = path.suffix.lower()
    try:
        if suffix in {".xlsx", ".xlsm"}:
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                if sheet_name and sheet_name in workbook.sheetnames:
                    return sheet_name
                return workbook.sheetnames[min(sheet_index, len(workbook.sheetnames) - 1)] if workbook.sheetnames else sheet_name
            finally:
                workbook.close()
        workbook = xlrd.open_workbook(str(path))
        names = workbook.sheet_names()
        if sheet_name and sheet_name in names:
            return sheet_name
        return names[min(sheet_index, len(names) - 1)] if names else sheet_name
    except Exception:
        return sheet_name


def mrp_allocated_detail_rows(path: Path, sheet_name: str = "MRP") -> list[dict[str, Any]]:
    workbook = open_workbook_if_exists(path)
    if workbook is None or sheet_name not in workbook.sheetnames:
        return []
    try:
        sheet = workbook[sheet_name]
        header_row = [clean_text(cell.value) for cell in sheet[2]]
        code_col = 2
        name_col = 3
        spec_col = 4
        total_col = next((index + 1 for index, value in enumerate(header_row) if value == "合计"), 0)
        if not total_col:
            return []
        details: list[dict[str, Any]] = []
        for row_number, values in enumerate(sheet.iter_rows(min_row=3, max_col=max(code_col, name_col, spec_col, total_col), values_only=True), start=3):
            code = clean_text(values[code_col - 1] if len(values) >= code_col else "")
            if not is_material_code(code):
                continue
            quantity = decimal_value(values[total_col - 1] if len(values) >= total_col else "")
            if quantity <= 0:
                continue
            row = {
                "物料代码": code,
                "物料名称": clean_text(values[name_col - 1] if len(values) >= name_col else ""),
                "规格型号": clean_text(values[spec_col - 1] if len(values) >= spec_col else ""),
                "项目名称": "MRP合计",
            }
            details.append(source_detail_payload("已分配", path, sheet_name, row_number, row, code, quantity, "合计"))
        return details
    finally:
        workbook.close()


def detail_totals(details: list[dict[str, Any]]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for item in details:
        code = clean_text(item.get("material_code", ""))
        if is_material_code(code):
            totals[code] += item.get("quantity_value", Decimal("0"))
    return totals


def first_row_text(row: dict[str, str], headers: tuple[str, ...]) -> str:
    for header in headers:
        value = clean_text(row.get(header, ""))
        if value:
            return value
    return ""


def source_detail_payload(
    source_type: str,
    path: Path,
    sheet_name: str,
    source_row: int,
    row: dict[str, str],
    code: str,
    quantity: Decimal,
    source_column: str,
) -> dict[str, Any]:
    return {
        "source_type": source_type,
        "material_code": code,
        "material_name": first_row_text(row, MATERIAL_NAME_HEADERS),
        "spec": first_row_text(row, SPEC_HEADERS),
        "brand": first_row_text(row, BRAND_HEADERS),
        "unit": first_row_text(row, UNIT_HEADERS),
        "quantity": decimal_text(quantity),
        "quantity_value": quantity,
        "order_no": first_row_text(row, ORDER_NO_HEADERS),
        "project_no": first_row_text(row, PROJECT_NO_HEADERS),
        "project_name": first_row_text(row, PROJECT_NAME_HEADERS),
        "supplier": first_row_text(row, SUPPLIER_HEADERS),
        "warehouse_code": first_row_text(row, ("仓库代码",)),
        "warehouse_name": first_row_text(row, ("仓库名称",)),
        "location_code": first_row_text(row, ("仓位代码",)),
        "location_name": first_row_text(row, ("仓位名称",)),
        "document_date": first_row_text(row, DOCUMENT_DATE_HEADERS),
        "delivery_date": first_row_text(row, DELIVERY_DATE_HEADERS),
        "audit_flag": first_row_text(row, AUDIT_HEADERS),
        "row_closed_flag": first_row_text(row, ROW_CLOSED_HEADERS),
        "order_closed_flag": first_row_text(row, ORDER_CLOSED_HEADERS),
        "source_file": str(path),
        "source_sheet": sheet_name,
        "source_row": source_row,
        "source_column": source_column,
        "note": first_row_text(row, ("备注", "业务类型", "条形码", "批号")),
    }


def detail_to_model(item: dict[str, Any]) -> MaterialManagementDetail:
    return MaterialManagementDetail(
        source_type=clean_text(item.get("source_type")),
        material_code=clean_text(item.get("material_code")),
        material_name=clean_text(item.get("material_name")),
        spec=clean_text(item.get("spec")),
        brand=clean_text(item.get("brand")),
        unit=clean_text(item.get("unit")),
        quantity=clean_text(item.get("quantity")),
        order_no=clean_text(item.get("order_no")),
        project_no=clean_text(item.get("project_no")),
        project_name=clean_text(item.get("project_name")),
        supplier=clean_text(item.get("supplier")),
        warehouse_code=clean_text(item.get("warehouse_code")),
        warehouse_name=clean_text(item.get("warehouse_name")),
        location_code=clean_text(item.get("location_code")),
        location_name=clean_text(item.get("location_name")),
        document_date=clean_text(item.get("document_date")),
        delivery_date=clean_text(item.get("delivery_date")),
        audit_flag=clean_text(item.get("audit_flag")),
        row_closed_flag=clean_text(item.get("row_closed_flag")),
        order_closed_flag=clean_text(item.get("order_closed_flag")),
        source_file=clean_text(item.get("source_file")),
        source_sheet=clean_text(item.get("source_sheet")),
        source_row=item.get("source_row"),
        source_column=clean_text(item.get("source_column")),
        note=clean_text(item.get("note")),
    )


def aggregate_mrp_allocated_quantities(path: Path, sheet_name: str = "MRP") -> dict[str, Decimal]:
    workbook = open_workbook_if_exists(path)
    if workbook is None or sheet_name not in workbook.sheetnames:
        return {}
    try:
        sheet = workbook[sheet_name]
        header_row = [clean_text(cell.value) for cell in sheet[2]]
        code_col = 2
        total_col = next((index + 1 for index, value in enumerate(header_row) if value == "合计"), 0)
        if not total_col:
            return {}
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for row in sheet.iter_rows(min_row=3, max_col=max(code_col, total_col), values_only=True):
            code = clean_text(row[code_col - 1] if len(row) >= code_col else "")
            if not is_material_code(code):
                continue
            totals[code] += decimal_value(row[total_col - 1] if len(row) >= total_col else "")
        return totals
    finally:
        workbook.close()


def aggregate_xls_quantity(
    path: Path,
    sheet_index: int,
    code_header: str,
    quantity_headers: tuple[str, ...],
    fallback_quantity_header: str = "",
    received_header: str = "",
    sheet_name: str = "",
    skip_closed: bool = False,
    require_approved: bool = False,
) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for _, row in workbook_dict_rows(path, sheet_name=sheet_name, sheet_index=sheet_index):
        code = clean_text(row.get(code_header, ""))
        if not is_material_code(code):
            continue
        if skip_closed and management_row_is_closed(row):
            continue
        if require_approved and management_row_is_unapproved(row):
            continue
        quantity_text = next((row.get(header, "") for header in quantity_headers if clean_text(row.get(header, ""))), "")
        if quantity_text:
            quantity = decimal_value(quantity_text)
        else:
            quantity = decimal_value(row.get(fallback_quantity_header, "")) if fallback_quantity_header else Decimal("0")
            if received_header:
                quantity -= decimal_value(row.get(received_header, ""))
        if quantity > 0:
            totals[code] += quantity
    return totals


def management_flag_is_true(value: object) -> bool:
    text = clean_text(value).upper()
    return text in {"Y", "YES", "TRUE", "1", "是", "已关闭", "关闭", "已审核"}


def management_row_is_closed(row: dict[str, str]) -> bool:
    return any(clean_text(row.get(header, "")) for header in (*ROW_CLOSED_HEADERS, *ORDER_CLOSED_HEADERS))


def management_row_is_unapproved(row: dict[str, str]) -> bool:
    if "审核标志" not in row:
        return False
    return not management_flag_is_true(row.get("审核标志", ""))


def read_auxiliary_summary(path: Path) -> dict[str, list[str]]:
    workbook = open_workbook_if_exists(path)
    if workbook is None:
        return {}
    usage: dict[str, list[str]] = defaultdict(list)
    for sheet in workbook.worksheets:
        header_row_index, header_map = detect_auxiliary_header(sheet)
        if not header_map:
            continue
        code_col = header_map.get("code")
        if code_col is None:
            continue
        usage_col = header_map.get("usage")
        qty_col = header_map.get("quantity")
        for row in sheet.iter_rows(min_row=header_row_index + 1, values_only=True):
            code = clean_text(row[code_col] if len(row) > code_col else "")
            if not is_material_code(code):
                continue
            parts = [sheet.title]
            if qty_col is not None:
                qty = clean_text(row[qty_col] if len(row) > qty_col else "")
                if qty:
                    parts.append(f"用量 {qty}")
            if usage_col is not None:
                text = clean_text(row[usage_col] if len(row) > usage_col else "")
                if text:
                    parts.append(text)
            note = "：".join(parts)
            if note not in usage[code]:
                usage[code].append(note)
    return usage


def read_inventory_aging_analysis(path: Path, sheet_name: str = "数据") -> dict[str, dict[str, Any]]:
    rows = workbook_dict_rows(path, sheet_name=sheet_name)
    if not rows and sheet_name:
        rows = workbook_dict_rows(path, sheet_name="")
    result: dict[str, dict[str, Any]] = {}
    for _, row in rows:
        code = first_row_text(row, ("物料长代码", "物料代码", "代码", "Material Code", "Part Number"))
        if not is_material_code(code):
            continue
        item = result.setdefault(
            code,
            {
                "inventory_qty": Decimal("0"),
                "inventory_value": Decimal("0"),
                "inventory_unit_price_weighted_sum": Decimal("0"),
                "inventory_unit_price_weighted_qty": Decimal("0"),
                "inventory_unit_price_sum": Decimal("0"),
                "inventory_unit_price_count": Decimal("0"),
                "aging_0_180_qty": Decimal("0"),
                "aging_0_180_value": Decimal("0"),
                "aging_181_360_qty": Decimal("0"),
                "aging_181_360_value": Decimal("0"),
                "aging_361_540_qty": Decimal("0"),
                "aging_361_540_value": Decimal("0"),
                "aging_540_plus_qty": Decimal("0"),
                "aging_540_plus_value": Decimal("0"),
                "stale_qty": Decimal("0"),
                "stale_value": Decimal("0"),
                "warehouses": set(),
                "age_labels": set(),
            },
        )
        inventory_qty = decimal_value(first_row_text(row, ("库存数量", "库存", "数量")))
        inventory_value = decimal_value(first_row_text(row, ("金额", "库存金额", "货值", "库存货值")))
        inventory_unit_price = decimal_value(first_row_text(row, ("单价", "库存单价", "单位成本", "成本单价", "Unit Price")))
        if inventory_unit_price and inventory_qty > 0:
            item["inventory_unit_price_weighted_sum"] += inventory_unit_price * inventory_qty
            item["inventory_unit_price_weighted_qty"] += inventory_qty
        elif inventory_unit_price:
            item["inventory_unit_price_sum"] += inventory_unit_price
            item["inventory_unit_price_count"] += Decimal("1")
        if inventory_value == 0 and inventory_unit_price and inventory_qty > 0:
            inventory_value = inventory_unit_price * inventory_qty
        aging_0_180_qty = decimal_value(first_row_text(row, ("0-180天数量", "0-180天")))
        aging_0_180_value = decimal_value(first_row_text(row, ("0-180天金额",)))
        aging_181_360_qty = decimal_value(first_row_text(row, ("181-360天数量", "181-360天")))
        aging_181_360_value = decimal_value(first_row_text(row, ("181-360天金额",)))
        aging_361_540_qty = decimal_value(first_row_text(row, ("361-540天数量", "361-540天")))
        aging_361_540_value = decimal_value(first_row_text(row, ("361-540天金额",)))
        aging_540_plus_qty = decimal_value(first_row_text(row, (">540天数量", "540天以上数量", "540天以上")))
        aging_540_plus_value = decimal_value(first_row_text(row, (">540天金额", "540天以上金额")))
        item["inventory_qty"] += inventory_qty
        item["inventory_value"] += inventory_value
        item["aging_0_180_qty"] += aging_0_180_qty
        item["aging_0_180_value"] += aging_0_180_value
        item["aging_181_360_qty"] += aging_181_360_qty
        item["aging_181_360_value"] += aging_181_360_value
        item["aging_361_540_qty"] += aging_361_540_qty
        item["aging_361_540_value"] += aging_361_540_value
        item["aging_540_plus_qty"] += aging_540_plus_qty
        item["aging_540_plus_value"] += aging_540_plus_value
        stale_qty = aging_361_540_qty + aging_540_plus_qty
        stale_value = aging_361_540_value + aging_540_plus_value
        item["stale_qty"] += stale_qty
        item["stale_value"] += stale_value
        if stale_qty > 0 or stale_value > 0:
            warehouse = first_row_text(row, ("发料仓库", "仓库名称", "仓库"))
            if warehouse:
                item["warehouses"].add(warehouse)
            if aging_361_540_qty > 0 or aging_361_540_value > 0:
                item["age_labels"].add("361-540天")
            if aging_540_plus_qty > 0 or aging_540_plus_value > 0:
                item["age_labels"].add("540天以上")
    for item in result.values():
        inventory_qty = item.pop("inventory_qty", Decimal("0"))
        unit_price_weighted_qty = item.pop("inventory_unit_price_weighted_qty", Decimal("0"))
        unit_price_weighted_sum = item.pop("inventory_unit_price_weighted_sum", Decimal("0"))
        unit_price_count = item.pop("inventory_unit_price_count", Decimal("0"))
        unit_price_sum = item.pop("inventory_unit_price_sum", Decimal("0"))
        if unit_price_weighted_qty > 0:
            item["inventory_unit_price"] = unit_price_weighted_sum / unit_price_weighted_qty
        elif unit_price_count > 0:
            item["inventory_unit_price"] = unit_price_sum / unit_price_count
        else:
            item["inventory_unit_price"] = item["inventory_value"] / inventory_qty if inventory_qty > 0 else Decimal("0")
        item["stale_warehouse"] = "；".join(sorted(item.pop("warehouses", set())))
        item["stale_age_label"] = "、".join(sorted(item.pop("age_labels", set())))
    return result


def detect_auxiliary_header(sheet) -> tuple[int, dict[str, int]]:
    for row_index in range(1, min(sheet.max_row, 6) + 1):
        values = [clean_text(cell.value) for cell in sheet[row_index]]
        header_map: dict[str, int] = {}
        for index, value in enumerate(values):
            low = value.lower()
            if value == "物料代码" or "material code" in low or value == "Part Number":
                header_map["code"] = index
            elif value in {"用量", "Quantity*", "Quantity"}:
                header_map["quantity"] = index
            elif value in {"消耗途径", "Remark"}:
                header_map["usage"] = index
        if "code" in header_map:
            return row_index, header_map
    return 0, {}


def read_openpyxl_rows(path: Path, sheet_name: str) -> list[dict[str, str]]:
    return [row for _, row in workbook_dict_rows(path, sheet_name=sheet_name)]


def open_workbook_if_exists(path: Path):
    if not path.exists():
        return None
    return load_workbook(path, read_only=True, data_only=True)


def decimal_value(value) -> Decimal:
    text = clean_text(value).replace(",", "")
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return Decimal("0")


def decimal_text(value: Decimal) -> str:
    if not value:
        return "0"
    normalized = value.normalize()
    return format(normalized, "f").rstrip("0").rstrip(".") if "." in format(normalized, "f") else format(normalized, "f")


def cell_text(sheet, row: int, col: int) -> str:
    if col >= sheet.ncols:
        return ""
    cell = sheet.cell(row, col)
    value = cell.value
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        if float(value).is_integer():
            return str(int(value))
        return str(value).rstrip("0").rstrip(".")
    return clean_text(value)
