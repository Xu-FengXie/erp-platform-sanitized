from __future__ import annotations

from collections import Counter, defaultdict
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from io import BytesIO
import csv
import hashlib
import json
import logging
import math
import os
import posixpath
import sqlite3
from pathlib import Path
import re
import unicodedata
import shutil
import subprocess
import base64
import threading
import tempfile
import time
import zipfile
import uuid
from xml.etree import ElementTree as ET
from typing import Any, Callable, Literal
from urllib.parse import quote, urlsplit

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.formula.translate import Translator
from pydantic import BaseModel, Field, SecretStr, StrictBool
from sqlalchemy import Integer, String, and_, case, cast, delete, false, func, or_, select, text
from sqlalchemy.orm import Session, load_only
from starlette.concurrency import run_in_threadpool

from app.coding import (
    INACTIVE_MATERIAL_STATUSES,
    USED_UP_TEXT,
    clean_text,
    code_parts,
    is_material_code,
    material_status_is_inactive,
    next_category_code,
    next_material_code,
    normalize,
    parent_prefix,
    serial_number,
    serial_width,
    summarize_code_pattern,
)
from app.database import DB_PATH, PROJECT_DIR, SessionLocal, engine, get_session, init_db
from app.demand_classification import ClassificationInput, classification_defaults
from app.classification_jobs import classification_jobs
from app.material_summary_cache import MaterialSummaryCache
from app.material_table_query import query_material_table
from app.platform_health import install_platform_health
from app.static_assets import asset_cache_control, fingerprint_html
from app.material_batch_checks import (
    active_material_codes_by_spec, batch_duplicate_suggestion, batch_spec_key, duplicate_spec_groups, existing_spec_conflicts,
    require_new_specs_not_in_master, require_unique_new_specs,
)
from app.importer import (
    ensure_imported,
    management_source_paths,
    material_source_path,
    recompute_category_rules,
    recompute_material_review_statuses,
    rebuild_database,
    refresh_material_master_data,
    refresh_material_management_data,
)
from app.drawing_import import SUPPORTED_FILE_TYPES, parse_drawing_filename, relink_drawing_materials
from app.drawing_group_settings import router as drawing_groups_router, drawing_prefixes, group_settings, resolve_group
from app.drawing_uploads import stage_uploads, save_manifest
from app.drawing_compare import compare_files, step_file_comparison
from app.drawing_preview import (
    DrawingPdfFontError, compatible_pdf_preview, copy_drawing_pdf_atomically, drawing_pdf_digest,
    drawing_pdf_original, prepare_drawing_release_pdf, released_pdf, replace_drawing_pdf,
)
from app.models import (
    ApprovalHandoff,
    AdditionRecord,
    BomHeader,
    BomChangeRecord,
    BomImportBatch,
    BomItem,
    DataSourceBinding,
    DemandDocumentLink,
    DemandEvent,
    DemandItem,
    DemandRequest,
    DemandSupplySnapshot,
    Drawing,
    DrawingAuditLog,
    DrawingFile,
    DrawingMaterialLink,
    DuplicateReview,
    ImportBatch,
    Material,
    MaterialCategory,
    MaterialCategoryClassificationRule,
    MaterialCategoryKnowledgeCard,
    MaterialClassificationExperience,
    MaterialClassificationReview,
    MaterialManagementDetail,
    MaterialBrand,
    ModificationRecord,
    NewMaterialSummary,
    Project,
    PurchaseRequisition,
    PurchaseRequisitionChange,
    PurchaseRequisitionItem,
    ProductionOrder,
    ProductionMaterialIssue,
    SupplyChainException,
)
from app.bom_versioning import clone_bom_version, current_bom_header
from app.demand_workflow import (
    DEMAND_MAX_LINES,
    assign_demand_final_code,
    convert_approved_demands,
    create_demand_request,
    decide_demand_item,
    decide_demand_request,
    demand_to_dict,
    list_pending_demand_items,
    list_demand_requests,
    new_material_source_is_active,
    PENDING_NEW_MATERIAL_STATUSES,
    DIRECT_PENDING_ITEM_STATUSES,
    demand_waiting_procurement,
    synchronize_new_material_registration,
    refresh_new_material_summary_sources,
    synchronize_demand_material_items,
    track_demand_request,
    update_demand_item_remark,
    update_demand_item_overdue,
    update_demand_grid,
    normalize_grid_value,
    match_grid_project,
    grid_project_key,
    delete_demand_grid_items,
    create_demand_grid_requests,
    reconcile_kingdee_documents,
)
from app.demand_reconciliation import KingdeeIndex
from xlrd import XLRDError
from app.classification_learning import (
    classification_learning_summary,
    experience_to_dict,
    matching_classification_experiences,
    upsert_classification_experience,
)
from app.classification_policy import build_hierarchy_decision, classification_action
from app.classification_rules import category_rule_score, ensure_default_classification_rules
from app.classification_review import (
    REVIEWED_STATUSES,
    capture_classification_review,
    classification_review_fingerprint,
    classification_review_summary,
    classification_review_to_dict,
    decide_classification_review,
)
from app.category_knowledge import (
    build_category_knowledge_card,
    category_knowledge_card_to_dict,
    category_knowledge_statistics,
    enrich_category_knowledge_card,
    rebuild_category_knowledge_cards,
    retrieve_category_knowledge,
    warm_category_knowledge_index,
)
from app.source_bindings import (
    SOURCE_DEFINITIONS,
    resolve_bound_transfer_item,
    resolve_bound_transfer_path,
    source_definition,
)
from app.projects import (
    create_managed_project,
    list_project_rows,
    normalize_project_remark,
    project_to_dict,
    refresh_project_master_data,
    resolve_project_reference,
    require_selectable_project,
    update_managed_project,
)
from app.material_translation import start_offline_translation_warmup, translate_material_items
from app.material_intelligence import (
    build_material_search_plan,
    collect_online_evidence,
    material_search_keywords,
    supplier_provider,
    top_material_brands,
)
from app.material_concepts import (
    material_component_concepts_from_text,
    material_concept_sets_compatible,
    material_concepts_from_fields,
)
from app.material_master import (
    load_material_master_map,
    normalize_material_lookup_code,
    resolve_bom_rows,
    resolve_material_management_detail_rows,
    synchronize_bom_rows,
    synchronize_material_management_detail_rows,
)
from app.purchase_export import build_purchase_request_workbook
from app.kingdee_excel_schema import patch_open_workbook_schema, repair_material_schema_file
from app.time_utils import network_beijing_now, network_time_status, refresh_network_time_offset
from app.kingdee_bos import KingdeeBosImportJobs, Win32KingdeeBosAutomation
from app.kingdee_business_export import Win32KingdeeBusinessExportAutomation
from app.kingdee_purchase_import import (
    PurchaseImportUncertain, Win32KingdeePurchaseImportAutomation, confirmed_import_number,
)
from app.kingdee_data_export import (
    KINGDEE_EXPORT_DEFINITIONS,
    KingdeeDataExportJobs,
    KingdeeExportDefinition,
)
from app.kingdee_material_units import clean_material_export_units
from app.production_orders import (
    build_production_work_order_document,
    production_order_bom_reference,
    production_order_bom_reference_index,
    refresh_production_orders,
)
from app.production_labels import FIELD_LABELS as LABEL_FIELDS, SHEET_NAMES as LABEL_TEMPLATES, build_label_pdf, export_labels, prepare_label_rows, template_fields
from app.production_label_pdf import label_preview_png
from app.production_material_issues import (
    empty_issue_summary, issue_summary_index, list_order_material_issues, refresh_production_material_issues,
)
from app.production_reconciliation import list_material_shortages, reconcile_materials
from app.production_cross_comparison import compare_work_orders, is_open_released_order
from app.production_transfers import router as production_transfers_router
from app.table_filters import column_filter_values, parse_column_filters, row_matches_column_filters, table_page
from app.material_brands import (
    build_brand_translation_memory,
    normalize_brand_key,
    refresh_material_brands,
    resolve_material_brand_name,
)
from app.kingdee_purchase_request import (
    EXPORTED as KINGDEE_PURCHASE_EXPORTED,
    IMPORTING as KINGDEE_PURCHASE_IMPORTING,
    IMPORT_UNCONFIRMED as KINGDEE_PURCHASE_IMPORT_UNCONFIRMED,
    PURCHASE_FILE_LOCK as KINGDEE_PURCHASE_FILE_LOCK,
    build_export as build_kingdee_purchase_export,
    confirm_import as confirm_kingdee_purchase_import,
    latest_export as latest_kingdee_purchase_export,
    prepare_import as prepare_kingdee_purchase_import,
    repair_import_file as repair_kingdee_purchase_import_file,
    set_import_state as set_kingdee_purchase_import_state,
)


def int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def normalize_pagination(total: int, page: int, page_size: int, max_page_size: int = 200) -> tuple[int, int, int]:
    size = max(1, min(int(page_size or 1), max_page_size))
    pages = max(1, math.ceil(max(total, 0) / size))
    current = max(1, min(int(page or 1), pages))
    return current, size, pages


def filtered_table_page(rows: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
    try:
        return table_page(rows, **options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


STATIC_DIR = PROJECT_DIR / "app" / "static"
DRAWING_STORAGE_DIR = PROJECT_DIR / "data" / "drawings"
DRAWING_STATUS_DIRS = {
    "待生效": "待生效",
    "已生效": "已生效",
    "已作废": "已作废",
}
DRAWING_EXPORT_DIR = PROJECT_DIR / "data" / "drawing_exports"
DRAWING_UPLOAD_DIR = PROJECT_DIR / "data" / "drawing_upload_staging"
TEMPLATE_PATH = PROJECT_DIR / "data" / "物料批量导入模板.xlsx"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_ENV = "MATERIAL_PURCHASE_REQUEST_TEMPLATE_PATH"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_CACHE_DIR_ENV = "MATERIAL_PURCHASE_REQUEST_TEMPLATE_CACHE_DIR"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_GENERATOR_VERSION = "20260730-v4-content-sync"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_DIR = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_STEM = "物料采购申请模板"
MATERIAL_PURCHASE_REQUEST_TEMPLATE_SUFFIXES = {".xlsx", ".xlsm", ".xls", ".et"}
CODEX_MATERIAL_SUGGEST_STAGING_PATH = PROJECT_DIR / "data" / "codex_material_suggest_staging.json"
CODEX_TRANSFER_DIR = PROJECT_DIR / "data" / "codex_transfers"
CODEX_TRANSFER_UPLOAD_DIR = CODEX_TRANSFER_DIR / "uploads"
CODEX_TRANSFER_REGISTRY_PATH = CODEX_TRANSFER_DIR / "registry.json"
CODEX_TRANSFER_DETECT_VERSION = "20260818-material-progress-v12"
DEFAULT_BOM_SOURCE_PATH = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库" / "BOM" / "系统BOM" / "BOM.xlsx"
DEFAULT_BOM_STANDARD_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库" / "BOM" / "BOM标准模板.xlsx"
DEFAULT_BOM_DRAFT_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom" / "示例模组A.xlsx"
BOM_STANDARD_TEMPLATE_GENERATOR_VERSION = "20260805-v6"
DEFAULT_KINGDEE_BOM_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "物料导入" / "BOM.xlsx"
FALLBACK_KINGDEE_BOM_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库" / "模板" / "bom-模板.xlsx"
DEFAULT_KINGDEE_BOM_OUTPUT = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "物料导入" / "BOM.xlsx"
DEFAULT_MATERIAL_ATTR = "外购"
DEFAULT_MATERIAL_UNIT = "个"
INACTIVE_BOM_STATUSES = {"已禁用", "禁用", "已删除", "删除"}
CLASSIFICATION_KNOWLEDGE_SCOPE_LIMIT = 40
SHARE_READONLY_ENV = "MATERIAL_SHARE_READONLY"
NEW_MATERIAL_SUMMARY_CONFIG_PATH = PROJECT_DIR / "data" / "new_material_summary_config.json"
KINGDEE_BOS_PASSWORD_PATH = PROJECT_DIR / "data" / "kingdee_bos_password.bin"
DEFAULT_NEW_MATERIAL_SOURCE_FOLDER = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "请购"
DEFAULT_KINGDEE_MATERIAL_OUTPUT_FOLDER = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "物料导入"
DEFAULT_KINGDEE_MATERIAL_TEMPLATE = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库" / "物料 - 模板.XLS"
DEFAULT_KINGDEE_MATERIAL_STAGING_FILE = DEFAULT_KINGDEE_MATERIAL_OUTPUT_FOLDER / "物料.XLS"
DEFAULT_KINGDEE_MATERIAL_IMPORTER = Path(os.getenv("ERP_IMPORTER_EXE", str(PROJECT_DIR / "data" / "demo" / "importer.exe")))
DEFAULT_KINGDEE_MATERIAL_IMPORT_RESULT = Path(os.getenv("ERP_IMPORT_RESULT_PATH", str(PROJECT_DIR / "data" / "demo" / "import_result.xls")))
KINGDEE_BOS_IMPORT_JOBS = KingdeeBosImportJobs(
    lambda: Win32KingdeeBosAutomation(
        DEFAULT_KINGDEE_MATERIAL_IMPORTER,
        DEFAULT_KINGDEE_MATERIAL_IMPORT_RESULT,
    ),
    log_path=PROJECT_DIR / "logs" / "kingdee_import_runs.jsonl",
)
KINGDEE_UNIT_NAME_HEADERS = (
    "基本计量单位_FName",
    "采购计量单位_FName",
    "销售计量单位_FName",
    "生产计量单位_FName",
    "库存计量单位_FName",
    "条码标签打印单位_FName",
    "电子秤导出单位_FName",
)
KINGDEE_UNIT_GROUP_HEADERS = (
    "计量单位组_FName",
    "基本计量单位_FGroupName",
    "采购计量单位_FGroupName",
    "销售计量单位_FGroupName",
    "生产计量单位_FGroupName",
    "库存计量单位_FGroupName",
    "条码标签打印单位_FGroupName",
    "电子秤导出单位_FGroupName",
)
KINGDEE_FORCED_BLANK_HEADERS = (
    "助记码",
    "物料全名",
    "全球唯一标识内码",
)
KINGDEE_PRESERVED_HEADERS = ("商品品牌_FName", "商品品牌_FNumber", "Brand")
# 不同版本的金蝶模板对供应商字段命名不完全一致。供应商不是新增物料
# 申请中的主数据来源，遇到这些列时必须显式清空，不能继承样板行内容。
KINGDEE_SUPPLIER_BLANK_HEADERS = (
    "供应商",
    "供应商_FName",
    "供应商_FNumber",
    "Supplier",
    "Supplier_FName",
    "Supplier_FNumber",
    "供应商名称",
    "供应商代码",
    "Supplier name",
    "Supplier code",
)
NEW_MATERIAL_SUMMARY_TEXT_FIELDS = (
    "category_prefix",
    "suggested_code",
    "material_name",
    "spec",
    "brand",
    "product_desc",
    "product_name",
    "brand_en",
    "product_desc_en",
    "material_attr",
    "unit",
)
KINGDEE_REQUIRED_MATERIAL_FIELDS = (
    "代码",
    "名称",
    "规格型号",
    "Product name",
    "物料属性_FName",
)


def normalize_new_material_summary_fields(row: NewMaterialSummary) -> list[str]:
    """清理审批边界的无效空白，返回实际发生变化的字段。"""
    changed: list[str] = []
    for field in NEW_MATERIAL_SUMMARY_TEXT_FIELDS:
        before = getattr(row, field, "")
        after = clean_text(before)
        if field == "material_attr":
            after = after or DEFAULT_MATERIAL_ATTR
        elif field == "unit":
            after = after or DEFAULT_MATERIAL_UNIT
        if before != after:
            setattr(row, field, after)
            changed.append(field)
    return changed


def resolve_material_purchase_request_template(session: Session | None = None) -> Path:
    configured = os.getenv(MATERIAL_PURCHASE_REQUEST_TEMPLATE_ENV, "").strip()
    if not configured and session is not None:
        item = resolve_bound_transfer_item(session, "purchase_request_template")
        if item:
            original = Path(clean_text(item.get("source_path"))).expanduser()
            converted = Path(clean_text(item.get("converted_path"))).expanduser()
            if original.is_file():
                return original
            if converted.is_file():
                return converted
    source = Path(configured).expanduser() if configured else MATERIAL_PURCHASE_REQUEST_TEMPLATE_DIR
    if source.is_file():
        return source
    if configured and not source.is_dir():
        return source

    folder = source
    candidates: list[tuple[int, int, str, Path]] = []
    try:
        paths = folder.iterdir()
    except OSError:
        paths = []
    for path in paths:
        if (
            not path.is_file()
            or path.name.startswith("~$")
            or not path.stem.startswith(MATERIAL_PURCHASE_REQUEST_TEMPLATE_STEM)
            or path.suffix.casefold() not in MATERIAL_PURCHASE_REQUEST_TEMPLATE_SUFFIXES
        ):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        candidates.append((stat.st_mtime_ns, stat.st_size, path.name, path))
    if candidates:
        return max(candidates)[-1]
    return folder / f"{MATERIAL_PURCHASE_REQUEST_TEMPLATE_STEM}.xlsx"
MATERIAL_MANAGEMENT_STATUS_FIELDS = {
    "已请购": "requested_qty",
    "在途": "in_transit_qty",
    "待入库": "pending_inbound_qty",
    "库存": "stock_qty",
    "已分配": "allocated_qty",
}
MATERIAL_MANAGEMENT_EDIT_FIELDS = {
    "requested_qty": "已请购",
    "in_transit_qty": "在途",
    "pending_inbound_qty": "待入库",
    "stock_qty": "库存",
    "allocated_qty": "已分配",
    "moq_qty": "MOQ",
    "safety_stock_qty": "安全库存",
}
MATERIAL_MANAGEMENT_TABLE_COLUMNS = {
    "code",
    "name",
    "spec",
    "brand",
    "unit",
    "management_status_text",
    "requested_qty",
    "in_transit_qty",
    "pending_inbound_qty",
    "stock_qty",
    "inventory_unit_price",
    "allocated_qty",
    "moq_qty",
    "safety_stock_qty",
    "stale_qty",
    "management_remark",
}
MATERIAL_MANAGEMENT_NUMERIC_TABLE_COLUMNS = {
    "requested_qty",
    "in_transit_qty",
    "pending_inbound_qty",
    "stock_qty",
    "inventory_unit_price",
    "allocated_qty",
    "moq_qty",
    "safety_stock_qty",
    "stale_qty",
}
MATERIAL_MANAGEMENT_EXPORT_COLUMNS = [
    ("code", "物料代码"),
    ("name", "名称"),
    ("spec", "规格型号"),
    ("brand", "商品品牌"),
    ("unit", "计量单位"),
    ("material_status", "物料状态"),
    ("management_status_text", "管理状态"),
    ("requested_qty", "已请购"),
    ("in_transit_qty", "在途"),
    ("pending_inbound_qty", "待入库"),
    ("stock_qty", "库存"),
    ("allocated_qty", "已分配"),
    ("moq_qty", "MOQ"),
    ("safety_stock_qty", "安全库存"),
    ("inventory_unit_price", "单价"),
    ("stale_qty", "呆滞数量"),
    ("stale_age_label", "呆滞库龄段"),
    ("stale_warehouse", "呆滞仓库"),
    ("below_safety_stock", "低于安全库存"),
    ("is_auxiliary", "辅料标签"),
    ("auxiliary_usage", "辅料说明"),
    ("management_remark", "备注"),
]
AGING_ANALYSIS_EXPORT_COLUMNS = [
    ("code", "物料代码"),
    ("name", "名称"),
    ("spec", "规格型号"),
    ("brand", "商品品牌"),
    ("unit", "计量单位"),
    ("stock_qty", "库存数量"),
    ("inventory_unit_price", "单价"),
    ("inventory_value", "货值"),
    ("stale_qty", ">360天数量"),
    ("stale_value", ">360天货值"),
    ("stale_age_label", "呆滞库龄段"),
    ("stale_warehouse", "所在仓库"),
    ("aging_361_540_qty", "361-540天数量"),
    ("aging_361_540_value", "361-540天金额"),
    ("aging_540_plus_qty", "540天以上数量"),
    ("aging_540_plus_value", "540天以上金额"),
    ("aging_0_180_qty", "0-180天数量"),
    ("aging_0_180_value", "0-180天金额"),
    ("aging_181_360_qty", "181-360天数量"),
    ("aging_181_360_value", "181-360天金额"),
    ("aging_action_plan", "处理方案"),
    ("management_remark", "备注"),
]
MATERIAL_MANAGEMENT_IMPORT_HEADERS = {
    "物料代码": "code",
    "代码": "code",
    "物料编码": "code",
    "已请购": "requested_qty",
    "已请购数量": "requested_qty",
    "请购": "requested_qty",
    "在途": "in_transit_qty",
    "在途数量": "in_transit_qty",
    "待入库": "pending_inbound_qty",
    "待入库数量": "pending_inbound_qty",
    "库存": "stock_qty",
    "库存数量": "stock_qty",
    "已分配": "allocated_qty",
    "已分配数量": "allocated_qty",
    "MOQ": "moq_qty",
    "最小起订量": "moq_qty",
    "安全库存": "safety_stock_qty",
    "安全库存数量": "safety_stock_qty",
    "辅料标签": "is_auxiliary",
    "是否辅料": "is_auxiliary",
    "标记": "management_mark",
    "物料管理标记": "management_mark",
    "备注": "management_note",
    "标记备注": "management_note",
    "物料管理备注": "management_note",
}

app = FastAPI(title="物料编码管理平台", version="0.1.0")
from app.approved_procurement_routes import router as approved_procurement_router
from app.mrp_routes import router as mrp_router
from app.models import MrpRun
from app.oa_draft import router as oa_draft_router
from app.models import ProcurementDemandSnapshot
from app.procurement_live_progress import CLOSED_PROGRESS, enrich_procurement_progress, progress_sync
app.include_router(approved_procurement_router)
app.include_router(oa_draft_router)
app.include_router(production_transfers_router)
app.include_router(drawing_groups_router)
app.include_router(mrp_router)
install_platform_health(app)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def share_readonly_enabled() -> bool:
    return os.getenv(SHARE_READONLY_ENV, "").strip() == "1"


_PUBLIC_DEMAND_RATE_LOCK = threading.Lock()
_PUBLIC_DEMAND_RATE_EVENTS: dict[str, list[float]] = defaultdict(list)


def check_public_demand_rate_limit(
    client_key: str,
    *,
    now: float | None = None,
    limit: int = 30,
    window_seconds: int = 60,
) -> bool:
    current = time.monotonic() if now is None else float(now)
    key = clean_text(client_key) or "unknown"
    cutoff = current - max(1, window_seconds)
    with _PUBLIC_DEMAND_RATE_LOCK:
        if len(_PUBLIC_DEMAND_RATE_EVENTS) > 4096:
            expired_keys = [
                event_key
                for event_key, values in _PUBLIC_DEMAND_RATE_EVENTS.items()
                if not values or max(values) <= cutoff
            ]
            for event_key in expired_keys:
                _PUBLIC_DEMAND_RATE_EVENTS.pop(event_key, None)
            while len(_PUBLIC_DEMAND_RATE_EVENTS) > 4096:
                _PUBLIC_DEMAND_RATE_EVENTS.pop(next(iter(_PUBLIC_DEMAND_RATE_EVENTS)), None)
        recent = [value for value in _PUBLIC_DEMAND_RATE_EVENTS[key] if value > cutoff]
        if len(recent) >= max(1, limit):
            _PUBLIC_DEMAND_RATE_EVENTS[key] = recent
            return False
        recent.append(current)
        _PUBLIC_DEMAND_RATE_EVENTS[key] = recent
        return True


def public_request_client_key(request: Request, purpose: str) -> str:
    forwarded = clean_text(request.headers.get("x-forwarded-for")).split(",", 1)[0].strip()
    host = forwarded or (request.client.host if request.client else "unknown")
    return f"{purpose}:{host}"


def request_share_readonly(request: Request) -> bool:
    server = request.scope.get("server")
    listener_port = server[1] if isinstance(server, (list, tuple)) and len(server) > 1 else None
    return share_readonly_enabled() or listener_port == 8766 or request.url.port == 8766


def same_origin_request_allowed(request: Request) -> bool:
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return True
    origin = clean_text(request.headers.get("origin"))
    if not origin:
        return True
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    request_host = clean_text(request.headers.get("host")).casefold()
    return parsed.netloc.casefold() == request_host


def share_readonly_allowed(method: str, path: str) -> bool:
    method = method.upper()
    if path.startswith("/static/") or path == "/favicon.ico":
        return True
    if method in {"GET", "HEAD"}:
        if path in {
            "/",
            "/material-share",
            "/drawing-share",
            "/production-share",
            "/health/live",
            "/health/ready",
            "/api/summary",
            "/api/tree",
            "/api/category-children",
            "/api/category-options",
            "/api/categories",
            "/api/materials",
            "/api/materials/name-suggestions",
            "/api/materials/classification-experiences/stats",
            "/api/projects",
            "/api/suggest/materials/import-template",
            "/api/suggest/materials/purchase-request-template",
            "/api/suggest/materials/purchase-request-template-info",
            "/api/public/drawings",
        }:
            return True
        if path == "/api/public/boms":
            return True
        if path.startswith("/api/public/boms/"):
            return True
        if path.startswith("/api/public/drawings/"):
            return True
        if re.fullmatch(
            r"/api/public/production-orders(?:/(?:material-shortages(?:/filter-options)?|"
            r"bom-comparison-summary|"
            r"bom-cross-comparison(?:/(?:candidates|groups|inconsistencies|export))?|"
            r"\d+/(?:material-issues(?:/filter-options)?|bom-comparison|bom)))?", path,
        ):
            return True
        if path.startswith("/api/categories/") and path.endswith("/materials"):
            return True
        if path.startswith("/api/projects/"):
            return True
    if method == "POST" and path in {
        "/api/materials/lookup",
        "/api/materials/lookup-by-spec",
        "/api/public/demand-spec-check",
        "/api/materials/classify",
        "/api/materials/classification-feedback",
        "/api/suggest/materials/batch",
        "/api/suggest/materials/export-purchase-template",
        "/api/translate/material-fields",
        "/api/public/demand-requests",
        "/api/public/demand-requests/track",
        "/api/public/drawings/download",
    }:
        return True
    return False


_PUBLIC_SHARE_POST_RATE_LIMITS = {
    "/api/materials/lookup": (120, 60),
    "/api/materials/lookup-by-spec": (120, 60),
    "/api/public/demand-spec-check": (60, 60),
    "/api/materials/classify": (120, 60),
    "/api/materials/classification-feedback": (180, 60),
    "/api/suggest/materials/batch": (60, 60),
    "/api/suggest/materials/export-purchase-template": (15, 60),
    "/api/translate/material-fields": (120, 60),
}


@app.middleware("http")
async def reject_cross_origin_state_changes(request, call_next):
    if not same_origin_request_allowed(request):
        return Response("拒绝跨站修改请求。", status_code=403)
    return await call_next(request)


@app.middleware("http")
async def enforce_share_readonly_mode(request, call_next):
    if request_share_readonly(request):
        if not share_readonly_allowed(request.method, request.url.path):
            return Response("分享模式仅开放物料查询、请购编制、需求提交和申请进度查询。", status_code=403)
        rate_policy = _PUBLIC_SHARE_POST_RATE_LIMITS.get(request.url.path)
        if request.method.upper() == "POST" and rate_policy:
            limit, window_seconds = rate_policy
            if not check_public_demand_rate_limit(
                public_request_client_key(request, f"share:{request.url.path}"),
                limit=limit,
                window_seconds=window_seconds,
            ):
                return Response("操作过于频繁，请稍后重试。", status_code=429)
    return await call_next(request)


def material_scope_attribute(value: str) -> str:
    return clean_text(value)


def category_prefix_ancestors(prefix: str) -> list[str]:
    parts = code_parts(prefix)
    return [".".join(parts[:index]) for index in range(1, len(parts) + 1)]


def scope_category_prefixes(session: Session, material_attr: str) -> set[str] | None:
    attr = material_scope_attribute(material_attr)
    if not attr:
        return None
    prefixes = session.scalars(select(Material.category_prefix).where(Material.material_attr == attr)).all()
    scope: set[str] = set()
    for prefix in prefixes:
        if not prefix:
            continue
        scope.update(category_prefix_ancestors(prefix))
    return scope


def scope_category_children(prefixes: set[str] | None) -> Counter:
    counter: Counter[str] = Counter()
    if not prefixes:
        return counter
    prefix_set = set(prefixes)
    for prefix in prefixes:
        parent = parent_prefix(prefix)
        if parent and parent in prefix_set:
            counter[parent] += 1
    return counter


def scoped_category_data(
    category: MaterialCategory,
    column_counts: dict[str, Counter] | None = None,
    child_counts: Counter | None = None,
) -> dict[str, Any]:
    payload = category_to_dict(category)
    if column_counts:
        prefix = category.prefix
        payload["material_count"] = int(column_counts["material"].get(prefix, 0))
        payload["disabled_material_count"] = int(column_counts["disabled"].get(prefix, 0))
        payload["pending_material_count"] = int(column_counts["pending"].get(prefix, 0))
        payload["marked_material_count"] = int(column_counts["marked"].get(prefix, 0))
    if child_counts is not None:
        payload["child_count"] = int(child_counts.get(category.prefix, 0))
    return payload


def scoped_category_scope(session: Session, material_attr: str) -> set[str] | None:
    """Return the category prefixes in scope for a material attribute."""
    return scope_category_prefixes(session, material_scope_attribute(material_attr))


def scoped_category_rows(
    session: Session,
    material_attr: str,
) -> list[MaterialCategory]:
    """Return scoped categories for attribute; fall back to all categories when no scope."""
    prefixes = scoped_category_scope(session, material_attr)
    stmt = select(MaterialCategory)
    if prefixes is None:
        stmt = stmt.order_by(MaterialCategory.level.asc(), MaterialCategory.prefix.asc())
    elif not prefixes:
        return []
    else:
        stmt = stmt.where(MaterialCategory.prefix.in_(prefixes))
        stmt = stmt.order_by(MaterialCategory.prefix)
    return list(session.scalars(stmt).all())


def scoped_category_dicts(
    session: Session,
    material_attr: str,
) -> tuple[list[dict[str, Any]], set[str] | None, dict[str, Counter] | None, Counter | None]:
    """Build scoped category payload list and cached counters."""
    prefixes = scoped_category_scope(session, material_attr)
    categories = scoped_category_rows(session, material_attr)
    if prefixes is None:
        return [category_to_dict(item) for item in categories], None, None, None
    counts = scope_columns(session, material_attr)
    child_counts = scope_category_children(prefixes)
    return [scoped_category_data(item, counts, child_counts) for item in categories], prefixes, counts, child_counts


def with_material_attr(stmt, material_attr: str):
    attr = material_scope_attribute(material_attr)
    if not attr:
        return stmt
    return stmt.where(Material.material_attr == attr)


DUPLICATE_REVIEW_SUPPRESSED_STATUSES = frozenset({"无需处理", "已修正", "已合并"})


def duplicate_review_statuses(session: Session, group_type: str) -> dict[str, str]:
    return {
        clean_text(review.group_key): clean_text(review.status)
        for review in session.scalars(
            select(DuplicateReview).where(DuplicateReview.group_type == group_type)
        ).all()
        if clean_text(review.group_key)
    }


def duplicate_review_is_suppressed(
    session: Session,
    group_type: str,
    group_key: str,
    reviews: dict[str, str] | None = None,
) -> bool:
    status_map = reviews if reviews is not None else duplicate_review_statuses(session, group_type)
    return status_map.get(clean_text(group_key), "") in DUPLICATE_REVIEW_SUPPRESSED_STATUSES


def active_duplicate_material_stmt(stmt, material_attr: str = ""):
    return with_material_attr(stmt.where(Material.material_status.not_in(INACTIVE_MATERIAL_STATUSES)), material_attr)


def scope_columns(session: Session, material_attr: str) -> dict[str, Counter]:
    counts: dict[str, Counter] = {
        "material": Counter(),
        "disabled": Counter(),
        "pending": Counter(),
        "marked": Counter(),
    }
    if not material_scope_attribute(material_attr):
        return counts
    materials = session.scalars(select(Material).where(Material.material_attr == material_scope_attribute(material_attr))).all()
    for item in materials:
        counts["material"][item.category_prefix] += 1
        for prefix in category_prefix_ancestors(item.category_prefix):
            if item.material_status == "已禁用":
                counts["disabled"][prefix] += 1
            if item.review_status == "待维护":
                counts["pending"][prefix] += 1
            if item.review_status == "已标记":
                counts["marked"][prefix] += 1
    return counts


@app.middleware("http")
async def prevent_stale_frontend_cache(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    # Only inline drawing PDFs may be embedded by this platform itself.
    inline_pdf = (
        request.url.path.startswith(("/api/drawings/", "/api/public/drawings/"))
        and request.url.path.endswith("/preview")
        and response.headers.get("content-type", "").startswith("application/pdf")
    )
    if inline_pdf:
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "default-src 'self'; object-src 'self'; frame-ancestors 'self'; base-uri 'none'"
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
    )
    path = request.url.path
    frontend_paths = {
        "/",
        "/material",
        "/material-requisition",
        "/material-workbench",
        "/material-share",
        "/bom",
        "/mrp",
        "/admin",
        "/material-management",
        "/classification-review",
        "/purchase-requisition",
        "/demand-approval",
        "/stale-materials",
        "/aging-analysis",
        "/codex-transfer",
        "/auxiliary",
    }
    frontend_suffixes = (".html", ".js", ".css")
    if path.startswith("/static/") and path.endswith((".js", ".css")):
        # Keep ETag revalidation, including old versioned URLs, so updates never serve stale code.
        response.headers["Cache-Control"] = asset_cache_control(STATIC_DIR, path, request.query_params.get("v", ""))
    elif path.startswith("/api/public/drawings/") and path.endswith("/preview"):
        # A preview can change or become unavailable when the active revision changes.
        response.headers["Cache-Control"] = "private, no-store"
    elif path in frontend_paths or path.startswith("/static/") and path.endswith(frontend_suffixes):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

MATERIAL_MANAGEMENT_DETAIL_ADMIN_TABLES = {
    "material_management_requested_details": ("物料管理-请购明细", "已请购"),
    "material_management_in_transit_details": ("物料管理-在途明细", "在途"),
    "material_management_pending_inbound_details": ("物料管理-待入库明细", "待入库"),
    "material_management_stock_details": ("物料管理-库存明细", "库存"),
    "material_management_allocated_details": ("物料管理-已分配明细", "已分配"),
}

ADMIN_TABLE_MAP = {
    "materials": Material,
    "data_source_bindings": DataSourceBinding,
    "projects": Project,
    **{name: MaterialManagementDetail for name in MATERIAL_MANAGEMENT_DETAIL_ADMIN_TABLES},
    "material_categories": MaterialCategory,
    "bom_items": BomItem,
    "bom_change_records": BomChangeRecord,
    "production_orders": ProductionOrder,
    "purchase_requisitions": PurchaseRequisition,
    "purchase_requisition_items": PurchaseRequisitionItem,
    "purchase_requisition_changes": PurchaseRequisitionChange,
    "demand_requests": DemandRequest,
    "demand_items": DemandItem,
    "demand_supply_snapshots": DemandSupplySnapshot,
    "demand_events": DemandEvent,
    "demand_document_links": DemandDocumentLink,
    "new_material_summaries": NewMaterialSummary,
    "addition_records": AdditionRecord,
    "modification_records": ModificationRecord,
    "duplicate_reviews": DuplicateReview,
    "import_batches": ImportBatch,
    "bom_import_batches": BomImportBatch,
}

LEGACY_ADMIN_TABLE_MAP = {
    "material_management_details": MaterialManagementDetail,
}

TABLE_LABELS = {
    "materials": "物料代码数据",
    "data_source_bindings": "平台数据源绑定",
    "projects": "项目清单",
    "material_management_details": "物料管理来源明细",
    **{name: label for name, (label, _) in MATERIAL_MANAGEMENT_DETAIL_ADMIN_TABLES.items()},
    "material_categories": "物料分类数据",
    "bom_items": "BOM明细数据",
    "bom_change_records": "BOM变更记录",
    "production_orders": "生产工单",
    "purchase_requisitions": "物料请购单",
    "purchase_requisition_items": "物料请购明细",
    "purchase_requisition_changes": "物料请购变更记录",
    "demand_requests": "物料需求申请单",
    "demand_items": "物料需求申请明细",
    "demand_supply_snapshots": "需求供应快照",
    "demand_events": "需求审批流程记录",
    "demand_document_links": "需求上下游单据关联",
    "new_material_summaries": "新增物料汇总",
    "addition_records": "新增记录",
    "modification_records": "修改记录",
    "duplicate_reviews": "重复项维护记录",
    "import_batches": "导入批次",
    "bom_import_batches": "BOM导入批次",
}

COLUMN_LABELS = {
    "id": "记录ID",
    "code": "物料代码",
    "prefix": "分类前缀",
    "name": "名称",
    "full_name": "全名",
    "spec": "规格型号",
    "brand": "商品品牌",
    "product_desc": "产品描述",
    "product_name": "英文品名",
    "brand_en": "英文品牌",
    "product_desc_en": "英文产品描述",
    "account_code": "存货科目代码",
    "material_attr": "物料属性",
    "unit_group": "计量单位组",
    "unit": "计量单位",
    "material_status": "物料状态",
    "disabled_at": "禁用时间",
    "disabled_by": "禁用人",
    "review_status": "维护状态",
    "review_note": "维护备注",
    "requested_qty": "已请购数量",
    "in_transit_qty": "在途数量",
    "pending_inbound_qty": "待入库数量",
    "stock_qty": "库存数量",
    "allocated_qty": "已分配数量",
    "moq_qty": "MOQ",
    "safety_stock_qty": "安全库存",
    "is_auxiliary": "辅料标签",
    "auxiliary_usage": "辅料管控说明",
    "management_mark": "物料管理标记",
    "management_note": "物料管理备注",
    "inventory_unit_price": "库存单价",
    "inventory_value": "货值",
    "aging_0_180_qty": "0-180天数量",
    "aging_0_180_value": "0-180天金额",
    "aging_181_360_qty": "181-360天数量",
    "aging_181_360_value": "181-360天金额",
    "aging_361_540_qty": "361-540天数量",
    "aging_361_540_value": "361-540天金额",
    "aging_540_plus_qty": "540天以上数量",
    "aging_540_plus_value": "540天以上金额",
    "stale_qty": "呆滞数量",
    "stale_value": ">360天货值",
    "stale_warehouse": "呆滞仓库",
    "stale_age_label": "呆滞库龄段",
    "aging_action_plan": "处理方案",
    "category_prefix": "分类前缀",
    "category_full_name": "分类全名",
    "serial_number": "流水号",
    "serial_width": "流水位数",
    "normalized_name": "名称查重键",
    "normalized_spec": "型号查重键",
    "normalized_brand": "品牌查重键",
    "source_row": "源表行号",
    "source_type": "来源类型",
    "material_code": "物料代码",
    "material_name": "物料名称",
    "order_no": "订单号/单据编号",
    "project_no": "项目号",
    "project_name": "项目名称",
    "project_code": "项目代码",
    "source_code": "源表代码",
    "start_date": "立项时间",
    "completion_date": "结项时间",
    "auditor": "审核人",
    "created_at_source": "源表创建时间",
    "created_by": "创建人",
    "modified_at_source": "源表修改时间",
    "modified_by": "修改人",
    "imported_at": "导入时间",
    "supplier": "供应商",
    "warehouse_code": "仓库代码",
    "warehouse_name": "仓库名称",
    "location_code": "仓位代码",
    "location_name": "仓位名称",
    "document_date": "单据日期",
    "delivery_date": "交货/到货日期",
    "audit_flag": "审核标志",
    "row_closed_flag": "行业关闭标志",
    "order_closed_flag": "关闭标志",
    "source_column": "来源列",
    "created_at": "创建时间",
    "item_type": "类型",
    "parent_prefix": "上级分类",
    "source_method": "来源方式",
    "status": "状态",
    "operator": "操作人",
    "note": "备注",
    "original_code": "原编码",
    "changed_fields": "修改字段",
    "before_data": "修改前快照",
    "after_data": "修改后快照",
    "level": "层级",
    "source": "来源",
    "material_count": "物料数",
    "disabled_material_count": "禁用数",
    "pending_material_count": "待维护数",
    "marked_material_count": "已标记数",
    "child_count": "下级数",
    "max_material_serial": "最大物料流水",
    "material_serial_width": "物料流水位数",
    "next_material_code": "下个物料代码",
    "next_category_code": "下级分类建议",
    "rule_note": "规则说明",
    "group_type": "重复类型",
    "group_key": "重复键值",
    "updated_at": "更新时间",
    "source_file": "源文件",
    "source_key": "数据源键",
    "transfer_id": "中转文件ID",
    "module": "所属模块",
    "last_sync_status": "同步状态",
    "last_sync_message": "同步结果",
    "last_synced_at": "最后同步时间",
    "category_file": "分类文件",
    "material_rows": "物料行数",
    "category_rows": "分类行数",
    "duplicate_rows": "重复行数",
    "bom_code": "BOM编码",
    "bom_name": "BOM名称",
    "version": "版本",
    "parent_code": "父项物料代码",
    "parent_name": "父项物料名称",
    "parent_spec": "父项规格型号",
    "parent_match_status": "父项主数据核对",
    "child_code": "子项物料代码",
    "child_name": "子项物料名称",
    "child_spec": "子项规格型号",
    "child_brand": "子项品牌",
    "child_match_status": "子项主数据核对",
    "quantity": "数量/用量",
    "position": "位号",
    "remark": "备注",
    "sheet_name": "工作表",
    "import_mode": "导入方式",
    "imported_rows": "导入行数",
    "skipped_rows": "跳过行数",
    "action_type": "操作类型",
    "bom_item_id": "BOM明细ID",
    "request_no": "请购单号",
    "requester": "请购人",
    "department": "部门",
    "required_date": "需求日期",
    "priority": "优先级",
    "purpose": "用途/申请原因",
    "line_count": "明细行数",
    "shortage_line_count": "缺口行数",
    "unmatched_line_count": "待核对行数",
    "risk_level": "风险等级",
    "requisition_id": "请购单ID",
    "line_no": "行号",
    "material_match_status": "物料主数据核对",
    "available_qty": "可用库存",
    "supply_qty": "可用供应量",
    "shortage_qty": "采购缺口",
    "risk_message": "风险提示",
    "before_status": "变更前状态",
    "after_status": "变更后状态",
    "snapshot": "数据快照",
    "source_fingerprint": "物料合并识别码",
    "source_requisition_ids": "来源请购单ID",
    "source_item_ids": "来源明细ID",
    "source_demand_ids": "来源需求单ID",
    "source_demand_item_ids": "来源需求明细ID",
    "request_numbers": "来源请购单号",
    "source_material_codes": "原输入代码/分类",
    "source_count": "来源行数",
    "suggested_code": "建议物料代码",
    "approval_status": "审批状态",
    "approval_note": "审批备注",
    "approved_by": "审批人",
    "approved_at": "审批时间",
    "export_file": "导出文件",
    "flow_no": "需求流程号",
    "idempotency_key": "防重复提交识别码",
    "payload_fingerprint": "提交内容指纹",
    "query_code_hash": "查询码摘要",
    "applicant_name": "申请人姓名",
    "contact": "联系方式",
    "submitted_at": "提交时间",
    "trace_no": "明细追踪号",
    "original_material_code": "原输入物料代码",
    "final_material_code": "最终物料代码",
    "is_new_material": "是否新增物料",
    "is_proxy_purchase": "是否代购物料",
    "approved_qty": "批准数量",
    "stock_cover_qty": "库存覆盖数量",
    "inbound_cover_qty": "在途覆盖数量",
    "purchase_qty": "需请购数量",
    "converted_qty": "已转请购数量",
    "ordered_qty": "已下单数量",
    "received_qty": "已收料数量",
    "decision_action": "审批动作",
    "decision_note": "审批意见",
    "decided_by": "审批人",
    "decided_at": "审批时间",
    "demand_id": "需求单ID",
    "demand_item_id": "需求明细ID",
    "snapshot_type": "快照类型",
    "platform_stock_committed_qty": "平台库存占用",
    "platform_inbound_committed_qty": "平台在途占用",
    "available_stock_qty": "可用库存数量",
    "pipeline_qty": "在途可用数量",
    "source_sync_at": "来源同步时间",
    "source_state": "数据源状态快照",
    "event_type": "流程事件",
    "source_demand_id": "来源需求单ID",
    "source_demand_item_id": "来源需求明细ID",
    "source_trace_no": "来源追踪号",
    "target_type": "下游单据类型",
    "target_requisition_id": "下游请购单ID",
    "target_requisition_item_id": "下游请购明细ID",
    "external_document_no": "下游单据号",
    "relation_type": "关联类型",
}

BOM_TEMPLATE_HEADERS = [
    "BOM编码",
    "BOM名称",
    "版本",
    "父项物料代码",
    "父项物料名称",
    "父项规格型号",
    "子项物料代码",
    "子项物料名称",
    "子项规格型号",
    "子项品牌",
    "用量",
    "计量单位",
    "层级",
    "位号",
    "状态",
    "备注",
]

BOM_HEADER_ALIASES = {
    "bom_code": ["BOM编码", "BOM编号", "BOM号", "BOM Code"],
    "bom_name": ["BOM名称", "BOM Name"],
    "version": ["版本", "版次", "Version"],
    "parent_code": ["父项物料代码", "父件编码", "父项编码", "母件编码", "父物料号", "Parent Code"],
    "parent_name": ["父项物料名称", "父件名称", "父项名称", "母件名称", "Parent Name"],
    "parent_spec": ["父项规格型号", "父件规格型号", "父项型号", "Parent Spec"],
    "child_code": ["子项物料代码", "子件编码", "子项编码", "子物料号", "物料代码", "Child Code"],
    "child_name": ["子项物料名称", "子件名称", "子项名称", "物料名称", "Child Name"],
    "child_spec": ["子项规格型号", "子件规格型号", "规格型号", "Child Spec"],
    "child_brand": ["子项品牌", "商品品牌", "品牌", "Brand"],
    "quantity": ["用量", "单位用量", "综合用量", "数量", "定额", "Quantity", "Qty"],
    "unit": ["计量单位", "单位", "Unit"],
    "level": ["层级", "BOM层级", "Level"],
    "position": ["位号", "位置号", "工位", "Position"],
    "status": ["状态", "使用状态", "Status"],
    "remark": ["备注", "说明", "Remark"],
}


class MaterialClassificationHint(BaseModel):
    recommended_prefix: str = ""
    decision_action: str = ""
    decision_reason: str = ""
    auto_apply: bool = False
    score: float = 0
    confidence_percent: int = 0
    confidence_level: str = ""
    matched_material_code: str = ""


class MaterialSuggestRequest(BaseModel):
    category_prefix: str = Field(default="", max_length=120)
    category_locked: bool = False
    name: str = Field(default="", max_length=500)
    spec: str = Field(default="", max_length=2000)
    brand: str = Field(default="", max_length=500)
    product_desc: str = Field(default="", max_length=10000)
    product_name: str = Field(default="", max_length=1000)
    brand_en: str = Field(default="", max_length=500)
    product_desc_en: str = Field(default="", max_length=10000)
    material_attr: str = Field(default="", max_length=120)
    unit: str = Field(default=DEFAULT_MATERIAL_UNIT, max_length=120)
    material_status: str = Field(default="使用中", max_length=40)
    disabled_at: str = Field(default="", max_length=120)
    disabled_by: str = Field(default="", max_length=120)
    classification_hint: MaterialClassificationHint | None = None


class MaterialClassificationRequest(MaterialSuggestRequest):
    online: bool = False
    public_search_terms: str = Field(default="", max_length=1000)


class MaterialClassificationFeedbackRequest(MaterialSuggestRequest):
    selected_category_prefix: str
    suggested_category_prefix: str = ""
    source: str = "人工确认"


class MaterialClassificationReviewDecisionRequest(BaseModel):
    action: str
    final_category_prefix: str = ""
    reviewer: str = "物料管理员"
    note: str = ""


class MaterialClassificationRuleUpdateRequest(BaseModel):
    aliases: str = ""
    positive_keywords: str = ""
    negative_keywords: str = ""
    spec_keywords: str = ""
    active: bool = True


class ClassificationKnowledgeRebuildRequest(BaseModel):
    prefixes: list[str] = Field(default_factory=list, max_length=500)


class CategorySuggestRequest(BaseModel):
    parent_prefix: str
    name: str
    code_segment: str = ""


class MaterialCreateRequest(MaterialSuggestRequest):
    code: str = ""
    force: bool = False
    source_method: str = "手动新增"


class CategoryCreateRequest(CategorySuggestRequest):
    force: bool = False
    source_method: str = "手动新增"


class MaterialUpdateRequest(BaseModel):
    new_code: str = ""
    category_prefix: str = ""
    name: str = ""
    spec: str = ""
    brand: str = ""
    product_desc: str = ""
    product_name: str = ""
    brand_en: str = ""
    product_desc_en: str = ""
    material_attr: str = ""
    unit: str = ""
    material_status: str = ""
    disabled_at: str = ""
    disabled_by: str = ""
    review_status: str = ""
    review_note: str = ""
    force: bool = False
    source_method: str = "手动修改"
    note: str = ""


class DrawingCreateRequest(BaseModel):
    drawing_no: str
    name_cn: str = ""
    name_en: str = ""
    category: str = "其他"
    group_override: str = ""
    material: str = ""
    surface_treatment: str = ""
    current_revision: str = "001"
    remark: str = ""
    operator: str = "PMC"


class DrawingUpdateRequest(BaseModel):
    name_cn: str = ""
    name_en: str = ""
    category: str = "其他"
    group_override: str = ""
    material: str = ""
    surface_treatment: str = ""
    current_revision: str = "001"
    remark: str = ""
    operator: str = "PMC"


class DrawingApprovalRequest(BaseModel):
    operator: str = "示例管理员"
    note: str = ""


class DrawingRevisionRollbackRequest(BaseModel):
    remove_revision: str = Field(pattern=r"^[0-9]{3}$")
    remove_status: Literal["待生效", "已生效"]
    restore_revision: str = Field(pattern=r"^[0-9]{3}$")
    operator: str = Field(default="PMC", max_length=120)


class DrawingBatchRequest(BaseModel):
    drawing_nos: list[str] = Field(default_factory=list, max_length=500)
    action: Literal["effective", "void", "download", "package"]
    operator: str = "PMC"


class DrawingDownloadRequest(BaseModel):
    drawing_nos: list[str] = Field(min_length=1, max_length=500)


class DrawingImportConfirmRequest(BaseModel):
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    # keep follows the automatic result; new/upgrade allow the reviewer to
    # override that result before confirmation.
    decisions: dict[str, Literal["skip", "new", "upgrade", "keep"]] = Field(default_factory=dict)


class DrawingMaterialLinkRequest(BaseModel):
    material_code: str
    operator: str = "PMC"


class CategoryUpdateRequest(BaseModel):
    name: str = ""
    full_name: str = ""
    source_method: str = "手动修改"
    note: str = ""


class DuplicateReviewRequest(BaseModel):
    group_type: str
    group_key: str
    status: str = "已维护"
    note: str = ""


class MaterialReviewRequest(BaseModel):
    code: str
    status: str = "已标记"
    note: str = ""


class MaterialManagementMarkRequest(BaseModel):
    mark: str = "已标记"
    note: str = ""


class MaterialManagementUpdateRequest(BaseModel):
    requested_qty: str | None = None
    in_transit_qty: str | None = None
    pending_inbound_qty: str | None = None
    stock_qty: str | None = None
    allocated_qty: str | None = None
    moq_qty: str | None = None
    safety_stock_qty: str | None = None
    is_auxiliary: str | None = None
    management_mark: str | None = None
    management_note: str | None = None


class PurchaseRequisitionLineRequest(BaseModel):
    material_code: str = ""
    material_name: str = ""
    spec: str = ""
    brand: str = ""
    product_desc: str = ""
    product_name: str = ""
    brand_en: str = ""
    product_desc_en: str = ""
    material_attr: str = ""
    unit: str = DEFAULT_MATERIAL_UNIT
    quantity: str = "1"
    required_date: str = ""
    purpose: str = ""
    remark: str = ""


class PurchaseRequisitionCreateRequest(BaseModel):
    request_no: str = ""
    requester: str = ""
    department: str = "PMC"
    project_no: str = ""
    project_name: str = ""
    required_date: str = ""
    priority: str = "普通"
    status: str = "草稿"
    purpose: str = ""
    remark: str = ""
    source_method: str = "手动新增"
    source_file: str = ""
    items: list[PurchaseRequisitionLineRequest] = Field(default_factory=list)


class PurchaseRequisitionStatusRequest(BaseModel):
    status: str
    operator: str = ""
    note: str = ""














class PublicDemandItemRequest(BaseModel):
    material_code: str = Field(default="", max_length=120)
    suggested_code: str = Field(default="", max_length=120)
    category_prefix: str = Field(default="", max_length=120)
    material_name: str = Field(default="", max_length=500)
    spec: str = Field(default="", max_length=2000)
    brand: str = Field(default="", max_length=500)
    product_desc: str = Field(default="", max_length=10000)
    product_name: str = Field(default="", max_length=1000)
    brand_en: str = Field(default="", max_length=500)
    product_desc_en: str = Field(default="", max_length=10000)
    material_attr: str = Field(default="外购", max_length=120)
    unit: str = Field(default=DEFAULT_MATERIAL_UNIT, max_length=120)
    quantity: str = Field(default="1", max_length=80)
    required_date: str = Field(default="", max_length=80)
    project_code: str = Field(default="", max_length=160)
    purpose: str = Field(default="", max_length=1000)
    remark: str = Field(default="无", max_length=2000)
    is_new_material: bool = False
    is_proxy_purchase: bool = False


class PublicDemandSubmitRequest(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=160)
    applicant_name: str = Field(min_length=1, max_length=120)
    department: str = Field(default="", max_length=120)
    contact: str = Field(default="", max_length=160)
    project_no: str = Field(default="", max_length=160)
    project_name: str = Field(default="", max_length=255)
    required_date: str = Field(default="", max_length=80)
    purpose: str = Field(default="", max_length=1000)
    remark: str = Field(default="无", max_length=2000)
    items: list[PublicDemandItemRequest] = Field(min_length=1, max_length=DEMAND_MAX_LINES)


class PublicDemandTrackRequest(BaseModel):
    flow_no: str = Field(min_length=8, max_length=120)
    query_code: str = Field(min_length=6, max_length=32)


class DemandItemDecisionRequest(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    operator: str = Field(default="PMC", max_length=120)
    approved_qty: str = "0"
    note: str = Field(default="", max_length=2000)
    oa_no: str = Field(default="", max_length=160)


class DemandRequestActionRequest(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    operator: str = Field(default="PMC", max_length=120)
    note: str = Field(default="", max_length=2000)
    oa_no: str = Field(default="", max_length=160)


class DemandItemFinalCodeRequest(BaseModel):
    final_material_code: str = Field(min_length=1, max_length=120)
    operator: str = Field(default="PMC", max_length=120)
    note: str = Field(default="", max_length=2000)


class DemandConvertRequest(BaseModel):
    demand_ids: list[int] = Field(min_length=1, max_length=500)
    operator: str = Field(default="PMC", max_length=120)


class KingdeePurchaseExportRequest(BaseModel):
    demand_ids: list[int] = Field(default_factory=list, max_length=500)
    item_ids: list[int] = Field(default_factory=list, max_length=5000)
    oa_no: str = Field(default="", max_length=160)


class KingdeePurchaseImportRequest(BaseModel):
    document_no: str = Field(min_length=8, max_length=40)
    file_path: str = Field(min_length=1, max_length=500)


class KingdeePurchaseImportConfirmRequest(BaseModel):
    document_no: str = Field(min_length=8, max_length=40)
    pr_no: str = Field(min_length=1, max_length=160)


class NewMaterialSummaryDecisionRequest(BaseModel):
    action: str
    operator: str = "物料管理员"
    note: str = ""
    final_category_prefix: str = ""
    final_material_code: str = ""


class NewMaterialSummaryEditRequest(BaseModel):
    values: dict[str, str] = Field(min_length=1, max_length=9)
    expected: dict[str, str] = Field(default_factory=dict, max_length=6)


class NewMaterialSummaryBulkDecisionItem(BaseModel):
    summary_id: int = Field(gt=0)
    final_category_prefix: str = ""
    final_material_code: str = ""


class NewMaterialSummaryBulkDecisionRequest(BaseModel):
    action: str = "批准"
    operator: str = "物料管理员"
    note: str = ""
    items: list[NewMaterialSummaryBulkDecisionItem] = Field(min_length=1, max_length=500)


class NewMaterialSummaryGroupDecisionRequest(BaseModel):
    action: str = "驳回"
    operator: str = "物料管理员"
    note: str = Field(min_length=1, max_length=2000)
    source_keys: list[str] = Field(min_length=1, max_length=500)
    summary_ids: list[int] = Field(min_length=1, max_length=500)


class NewMaterialSummaryExportRequest(BaseModel):
    summary_ids: list[int] = Field(min_length=1, max_length=500)
    items: list[NewMaterialSummaryBulkDecisionItem] = Field(default_factory=list, max_length=500)


class NewMaterialSummaryConfigRequest(BaseModel):
    source_folder: str
    output_folder: str
    template_path: str
    staging_file: str = str(DEFAULT_KINGDEE_MATERIAL_STAGING_FILE)
    importer_exe: str = str(DEFAULT_KINGDEE_MATERIAL_IMPORTER)


class KingdeeNewMaterialRequest(BaseModel):
    launch_importer: bool = True
    login_password: SecretStr | None = None


class AgingActionPlanRequest(BaseModel):
    action_plan: str = ""


class BatchMaterialRequest(BaseModel):
    items: list[MaterialCreateRequest]
    force: bool = True
    source_method: str = "手动批量"


class BatchMaterialSuggestRequest(BaseModel):
    items: list[MaterialSuggestRequest] = Field(min_length=1, max_length=500)


class MaterialCodeLookupRequest(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=500)
    include_condition: bool = False


class MaterialSpecLookupRequest(BaseModel):
    spec: str = Field(min_length=1, max_length=2000)


class BatchPurchaseExportRequest(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=1000)


class SuggestedPurchaseExportItem(MaterialSuggestRequest):
    code: str
    requester: str = ""
    quantity: str = "1"
    required_date: str = ""
    project_code: str = ""
    project_name: str = ""
    purpose: str = ""
    remark: str = "无"
    new_code_flag: str = "否"
    proxy_purchase_flag: str = "否"


class SuggestedPurchaseExportRequest(BaseModel):
    items: list[SuggestedPurchaseExportItem] = Field(min_length=1, max_length=1000)
    allow_incomplete: bool = False


class ProjectCreateRequest(BaseModel):
    project_code: str = Field(min_length=1, max_length=160)
    project_name: str = Field(min_length=1, max_length=500)
    full_name: str = ""
    start_date: str = ""
    completion_date: str = ""
    auditor: str = ""
    is_selectable: bool = True
    operator: str = "PMC"


class ProjectUpdateRequest(BaseModel):
    project_name: str | None = None
    full_name: str | None = None
    start_date: str | None = None
    completion_date: str | None = None
    auditor: str | None = None
    is_selectable: bool | None = None
    operator: str = "PMC"


class MaterialTranslationItem(BaseModel):
    name: str = Field(default="", max_length=500)
    product_name: str = Field(default="", max_length=1000)
    product_desc: str = Field(default="", max_length=10000)
    product_desc_en: str = Field(default="", max_length=10000)
    brand: str = Field(default="", max_length=500)
    brand_en: str = Field(default="", max_length=500)


class MaterialTranslationRequest(BaseModel):
    items: list[MaterialTranslationItem] = Field(min_length=1, max_length=200)


MATERIAL_SUGGEST_IMPORT_HEADERS = [
    "分类前缀",
    "物料名称",
    "规格型号",
    "产品描述",
    "Product name",
    "Product description",
    "商品品牌",
    "Brand",
    "计量单位",
]

MATERIAL_SUGGEST_FIELD_ALIASES = {
    "category_prefix": ["分类前缀", "所属分类", "分类代码", "物料分类"],
    "name": ["物料名称", "名称"],
    "spec": ["规格型号", "型号规格", "型号", "规格"],
    "brand": ["商品品牌", "品牌"],
    "product_desc": ["产品描述", "全名(中文)", "全名（中文）", "描述"],
    "product_name": ["Product name", "名称(英文)", "名称（英文）", "英文名称"],
    "brand_en": ["Brand", "商品品牌(英文)", "商品品牌（英文）", "英文品牌"],
    "product_desc_en": ["Product description", "全名(英文)", "全名（英文）", "英文描述"],
    "material_attr": ["物料属性", "属性"],
    "unit": ["计量单位", "单位"],
    "material_status": ["物料状态", "状态", "使用状态"],
}


class BatchCategoryRequest(BaseModel):
    items: list[CategoryCreateRequest]
    force: bool = True
    source_method: str = "手动批量"


class BomItemRequest(BaseModel):
    bom_code: str = ""
    bom_name: str = ""
    version: str = ""
    parent_code: str = ""
    parent_name: str = ""
    parent_spec: str = ""
    child_code: str = ""
    child_type: str = "auto"
    child_name: str = ""
    child_spec: str = ""
    child_brand: str = ""
    quantity: str = ""
    unit: str = ""
    level: str = ""
    position: str = ""
    status: str = "使用中"
    remark: str = ""
    bom_note: str | None = None


class BomChildCreateRequest(BaseModel):
    child_type: str = "material"
    child_code: str = ""
    child_name: str = ""
    child_spec: str = ""
    child_brand: str = ""
    quantity: str = "1"
    unit: str = "个"
    status: str = "使用中"
    remark: str = ""


class BomCreateRequest(BaseModel):
    structure_code: str = ""
    parent_name: str = ""
    parent_spec: str = ""
    unit: str = "个"
    version: str = "001"
    bom_note: str = ""
    children: list[BomChildCreateRequest] = Field(default_factory=list)


class BomHeaderUpdateRequest(BaseModel):
    bom_category: Literal["", "finished", "module"] | None = None
    structure_code: str | None = Field(default=None, max_length=120)
    kingdee_bom_code: str | None = Field(default=None, max_length=40)
    bom_name: str | None = Field(default=None, max_length=255)
    parent_name: str | None = Field(default=None, max_length=255)
    parent_spec: str | None = Field(default=None, max_length=500)
    unit: str | None = Field(default=None, max_length=80)
    version: str | None = Field(default=None, max_length=80)
    bom_note: str | None = Field(default=None, max_length=4000)
    change_reason: str | None = Field(default=None, max_length=2000)


class BomVersionRequest(BaseModel):
    operator: str = Field(default="PMC", max_length=120)
    reason: str = Field(default="", max_length=2000)
    effective_from: str = Field(default="", max_length=40)


class BomItemBulkDeleteRequest(BaseModel):
    item_ids: list[int] = Field(default_factory=list)


class BomItemBulkCreateRequest(BaseModel):
    bom_code: str = ""
    children: list[BomItemRequest] = Field(default_factory=list)


class BomCompareRequest(BaseModel):
    parent_codes: list[str] = Field(default_factory=list)
    bom_codes: list[str] = Field(default_factory=list)


class BomApprovalDecisionRequest(BaseModel):
    action: str
    operator: str = "PMC"
    jump_layer: str = ""
    module_as_terminal: bool | None = None
    note: str = ""
    kingdee_bom_code: str = Field(default="", max_length=40)


class BomApprovalBulkRequest(BaseModel):
    header_ids: list[int] = Field(default_factory=list)
    action: str
    operator: str = "PMC"
    jump_layer: str = ""
    note: str = ""
    kingdee_bom_codes: dict[str, str] = Field(default_factory=dict)


class BomApprovedExportRequest(BaseModel):
    header_ids: list[int] = Field(default_factory=list)


class SupplyChainExceptionUpdateRequest(BaseModel):
    status: str = Field(default="已处理", max_length=40)
    resolved_by: str = Field(default="PMC", max_length=120)
    note: str = Field(default="", max_length=2000)


class DemandRequestBatchActionRequest(BaseModel):
    demand_ids: list[int] = Field(min_length=1, max_length=500)
    action: str = Field(min_length=1, max_length=40)
    operator: str = Field(default="PMC", max_length=120)
    note: str = Field(default="", max_length=2000)
    oa_no: str = Field(default="", max_length=160)


class ProductionOrderUpdateRequest(BaseModel):
    project_no: str | None = None
    project_name: str | None = None
    serial_no: str | None = None
    material_attr: str | None = None
    production_type: str | None = None
    production_workshop: str | None = None
    batch_no: str | None = None
    over_receipt_ratio: str | None = None
    under_receipt_ratio: str | None = None
    demand_review_no: str | None = None
    drawing_no: str | None = None
    sop_no: str | None = None
    issued_date: str | None = None
    maker: str | None = None
    owner: str | None = None
    work_order_remark: str | None = None
    attachments: str | None = None


class ProductionOrderExportRequest(BaseModel):
    order_ids: list[int] = Field(default_factory=list)


class ProductionLabelFieldRequest(BaseModel):
    key: str = Field(min_length=1, max_length=60)
    label: str = Field(max_length=80)


class ProductionLabelItemRequest(BaseModel):
    order_id: int = Field(gt=0)
    template_kind: Literal["module", "equipment"] | None = None
    values: dict[str, str] = Field(default_factory=dict)
    equipment_fields: list[ProductionLabelFieldRequest] | None = Field(default=None, max_length=20)


class ProductionLabelsExportRequest(BaseModel):
    items: list[ProductionLabelItemRequest] = Field(min_length=1, max_length=200)


class LabelPdfPreviewRequest(BaseModel):
    template_kind: Literal["module", "equipment"] = "module"
    values: dict[str, str] = Field(default_factory=dict)
    equipment_fields: list[ProductionLabelFieldRequest] | None = Field(default=None, max_length=20)


@dataclass
class BomHeaderDraft:
    structure_code: str = ""
    kingdee_bom_code: str = ""
    bom_name: str = ""
    parent_name: str = ""
    parent_spec: str = ""
    unit: str = ""
    product_quantity: str = "1"
    yield_rate: str = "100"
    version: str = "001"
    use_status: str = "未使用"
    type_code: str = "0"
    audit_status: str = "未审核"
    template_remark: str = "30"
    jump_layer: str = ""
    approval_status: str = "待审批"
    source_type: str = "手动导入"
    source_format: str = ""
    source_file: str = ""
    source_sheet: str = ""


@dataclass
class BomImportDefinition:
    header: BomHeaderDraft
    items: list[BomItem] = field(default_factory=list)


@dataclass
class BomImportPackage:
    source_format: str
    definitions: list[BomImportDefinition] = field(default_factory=list)
    skipped_rows: int = 0
    sheet_names: list[str] = field(default_factory=list)


class CodexTransferCreateRequest(BaseModel):
    source_path: str
    recursive: bool = True


class CodexTransferSourceUpdateRequest(BaseModel):
    source_path: str


class DataSourceBindingRequest(BaseModel):
    transfer_id: str
    sync_now: bool = True


class DataSourceSyncRequest(BaseModel):
    source_keys: list[str] = Field(default_factory=list)


class KingdeeDataExportRequest(BaseModel):
    selected: list[str] = Field(min_length=1, max_length=6)
    login_password: SecretStr | None = None


def ensure_classification_knowledge_ready(session: Session) -> dict[str, Any]:
    stats = category_knowledge_statistics(session)
    category_count = int(session.scalar(
        select(func.count()).select_from(MaterialCategory)
    ) or 0)
    if category_count and (
        int(stats.get("total") or 0) < category_count
        or not bool(stats.get("scope_ready"))
    ):
        rebuild_category_knowledge_cards(session)
        session.commit()
        stats = category_knowledge_statistics(session)
    return {"stats": stats, "index": warm_category_knowledge_index(session)}


def enrich_classification_knowledge_in_background(prefixes: list[str]) -> None:
    selected = list(dict.fromkeys(
        clean_text(prefix) for prefix in prefixes if clean_text(prefix)
    ))[:20]
    for prefix in selected:
        with SessionLocal() as session:
            try:
                enrich_category_knowledge_card(session, prefix)
                session.commit()
            except Exception:
                session.rollback()


@app.on_event("startup")
def startup() -> None:
    app.state.platform_ready = False
    threading.Thread(target=refresh_network_time_offset, kwargs={"force": True}, name="platform-startup-time", daemon=True).start()
    init_db()
    if share_readonly_enabled():
        with SessionLocal() as session:
            ensure_default_classification_rules(session)
            session.commit()
            ensure_classification_knowledge_ready(session)
        app.state.platform_ready = True
        if os.getenv("ARGOS_PACKAGES_DIR"):
            start_offline_translation_warmup()
        return
    with SessionLocal() as session:
        deduplicate_drawing_files(session)
        ensure_drawing_storage_layout(session)
        ensure_default_source_bindings(session)
        ensure_imported(session)
        normalize_material_management_auxiliary_marks(session)
        synchronize_all_material_dependencies(session)
        ensure_default_classification_rules(session)
        session.commit()
        ensure_classification_knowledge_ready(session)
    classification_jobs.start()
    app.state.platform_ready = True
    progress_sync.start()


@app.on_event("shutdown")
def stop_classification_jobs() -> None:
    progress_sync.stop()
    classification_jobs.stop()
    material_summary_cache.close()


def no_cache_html(filename: str) -> Response:
    response = HTMLResponse(fingerprint_html((STATIC_DIR / filename).read_text(encoding="utf-8"), STATIC_DIR))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


def drawing_no_key(value: str) -> str:
    return clean_text(value).casefold()


def drawing_status_folder(status: str) -> str:
    return DRAWING_STATUS_DIRS.get(clean_text(status), "待生效")


def numeric_drawing_revision(value: str) -> int:
    match = re.fullmatch(r"\d{3}", clean_text(value))
    return int(match.group()) if match else 0


def next_drawing_revision(session: Session, drawing: Drawing) -> str:
    revisions = session.scalars(select(DrawingFile.revision).where(DrawingFile.drawing_id == drawing.id))
    return f"{max(map(numeric_drawing_revision, revisions), default=0) + 1:03d}"


def normalize_drawing_revision(value: str) -> str:
    """将文件名中的 A/B/C 版本转换为图纸库统一的 001/002/003。"""
    text = clean_text(value).upper()
    if re.fullmatch(r"\d{3}", text):
        return text
    if len(text) == 1 and "A" <= text <= "Z":
        return f"{ord(text) - ord('A') + 1:03d}"
    return ""


def upsert_drawing_file(
    session: Session,
    drawing: Drawing,
    *,
    filename: str,
    content: bytes,
    file_type: str,
    revision: str,
    operator: str,
) -> str:
    """Append a file; existing revision bytes must never be overwritten."""
    digest = hashlib.sha256(content).hexdigest()
    duplicate = session.scalar(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id,
        DrawingFile.sha256 == digest,
        DrawingFile.file_type == file_type,
        DrawingFile.deleted_at.is_(None),
    ))
    if duplicate and duplicate.revision == revision:
        return "重复"

    existing = session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id,
        DrawingFile.file_type == file_type,
        DrawingFile.revision == revision,
        DrawingFile.deleted_at.is_(None),
    ).order_by(DrawingFile.id)).all()
    if existing:
        raise HTTPException(status_code=409, detail="该版本已有不同内容，请重新预览后升版，不能覆盖旧文件")
    target_dir = (
        DRAWING_STORAGE_DIR
        / "待生效"
        / drawing_group_path(session, drawing)
        / safe_drawing_filename(drawing.drawing_no)
        / safe_drawing_filename(revision)
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / safe_drawing_filename(filename or f"{drawing.drawing_no}.{file_type}")
    if target.exists():
        raise HTTPException(status_code=409, detail="目标文件已存在，请刷新图纸后重新导入")
    target.write_bytes(content)
    # The storage provider may stamp PDF metadata when the final file is closed.
    # Use the same on-disk bytes for the recorded checksum and later approval.
    if file_type == "pdf":
        content = target.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
    now = network_beijing_now()
    has_effective = session.scalar(select(DrawingFile.id).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.status == "已生效",
        DrawingFile.deleted_at.is_(None),
    ).limit(1)) is not None
    for previous in session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.deleted_at.is_(None),
    )).all():
        if previous.status != "已生效" and previous.revision != revision:
            previous.is_current = False
    session.add(DrawingFile(
            drawing_id=drawing.id,
            file_type=file_type,
            revision=revision,
            is_current=not has_effective,
            status="待生效",
            original_filename=clean_text(filename),
            storage_path=str(target.relative_to(PROJECT_DIR)),
            sha256=digest,
            file_size=len(content),
            uploaded_by=clean_text(operator) or "PMC",
            uploaded_at=now,
        ))
    drawing.current_revision = max(
        normalize_drawing_revision(drawing.current_revision) or "000",
        revision,
        key=lambda item: numeric_drawing_revision(item),
    )
    drawing.updated_by = clean_text(operator) or "PMC"
    if not has_effective:
        drawing.status = "待生效"
    session.flush()
    return "已导入"


def append_drawing_revision(session: Session, drawing: Drawing, entries: list[dict[str, Any]], *, operator: str, revision: str) -> None:
    """A revision contains only the explicitly uploaded and confirmed formats."""
    by_type = {entry["file_type"]: entry for entry in entries}
    for entry in by_type.values():
        upsert_drawing_file(session, drawing, filename=entry["original_filename"], content=entry["content"],
                            file_type=entry["file_type"], revision=revision, operator=operator)


def deduplicate_drawing_files(session: Session) -> int:
    """清理历史导入遗留的重复键，只保留每个图号/版本/格式的一条有效记录。"""
    active_files = session.scalars(select(DrawingFile).where(DrawingFile.deleted_at.is_(None))).all()
    groups: dict[tuple[int, str, str], list[DrawingFile]] = defaultdict(list)
    for item in active_files:
        groups[(item.drawing_id, clean_text(item.file_type), clean_text(item.revision))].append(item)
    removed = 0
    now = network_beijing_now()
    for items in groups.values():
        if len(items) < 2:
            continue
        keep = max(items, key=lambda item: (bool(item.is_current), item.uploaded_at or datetime.min, item.id))
        keep.is_current = True
        for item in items:
            if item.id == keep.id:
                continue
            item.is_current = False
            item.deleted_at = now
            removed += 1
            if item.storage_path:
                old_path = PROJECT_DIR / item.storage_path
                keep_path = PROJECT_DIR / keep.storage_path if keep.storage_path else None
                if old_path != keep_path and old_path.is_file():
                    try:
                        old_path.unlink()
                    except OSError:
                        pass
    session.flush()
    return removed


def drawing_group_path(session: Session, drawing: Drawing) -> Path:
    link = session.scalar(select(DrawingMaterialLink).where(DrawingMaterialLink.drawing_id == drawing.id))
    group = resolve_group(drawing.drawing_no, link.material_code if link else "", drawing.group_override,
                          group_settings(session)["groups"])
    return Path(*group["group_path"])


def drawing_file_target(drawing: Drawing, item: DrawingFile, *, status: str | None = None, group_path: Path | None = None) -> Path:
    folder = drawing_status_folder(status or drawing.status)
    return (
        DRAWING_STORAGE_DIR
        / folder
        / (group_path or Path("待归类"))
        / safe_drawing_filename(drawing.drawing_no)
        / safe_drawing_filename(item.revision)
        / safe_drawing_filename(item.original_filename or f"{drawing.drawing_no}.{item.file_type}")
    )


def move_drawing_files(session: Session, drawing: Drawing, *, status: str) -> None:
    """Move each revision to its own lifecycle folder, preserving historical files."""
    files = session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id,
        DrawingFile.deleted_at.is_(None),
    )).all()
    group_path = drawing_group_path(session, drawing)
    moves = []
    for item in files:
        source = PROJECT_DIR / item.storage_path
        target = drawing_file_target(drawing, item, status=item.status or status, group_path=group_path)
        if source.resolve() != target.resolve() and source.is_file() and target.exists():
            raise HTTPException(status_code=409, detail=f"图纸目标路径已存在，未覆盖：{target.name}")
    try:
        for item in files:
            source = PROJECT_DIR / item.storage_path
            target = drawing_file_target(drawing, item, status=item.status or status, group_path=group_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.resolve() != target.resolve() and source.is_file():
                shutil.move(str(source), str(target))
                moves.append((item, source, target, item.storage_path))
            item.storage_path = str(target.relative_to(PROJECT_DIR))
    except Exception:
        for item, source, target, original_path in reversed(moves):
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(source))
            item.storage_path = original_path
        raise


def sync_drawing_material_links(
    session: Session,
    *,
    material_codes: list[str] | None = None,
    linked_by: str = "物料主数据同步",
) -> int:
    """补齐物料主数据后产生的图纸绑定，并同步已绑定文件的分类目录。"""
    matched = relink_drawing_materials(
        session,
        material_codes=material_codes,
        linked_by=linked_by,
    )
    for drawing, _material in matched:
        move_drawing_files(session, drawing, status=drawing.status)
    return len(matched) + (1 if session.deleted else 0)


class DrawingFileIntegrityError(HTTPException):
    """A pending file failed validation before any stored files were changed."""


@dataclass
class DrawingApprovalPreparation:
    drawing_id: int
    revision: str
    files: dict[int, tuple[str, str, str, str]]
    releases: dict[int, Path]


def drawing_revision_files(session: Session, drawing: Drawing) -> tuple[str, list[DrawingFile]]:
    files = session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.deleted_at.is_(None),
    )).all()
    revision = max((item.revision for item in files), default=drawing.current_revision, key=numeric_drawing_revision)
    return revision, list(files)


def drawing_revision_rollback_plan(drawing: Drawing, files: list[DrawingFile]) -> dict[str, str] | None:
    if drawing.deleted_at is not None or drawing.status not in {"待生效", "已生效"}:
        return None
    versions: dict[str, list[DrawingFile]] = defaultdict(list)
    for item in files:
        if item.deleted_at is None and numeric_drawing_revision(item.revision):
            versions[item.revision].append(item)
    revisions = sorted(versions, key=numeric_drawing_revision, reverse=True)
    if len(revisions) < 2 or revisions[0] != drawing.current_revision:
        return None
    latest, *older = revisions
    status = versions[latest][0].status
    if status not in {"待生效", "已生效"} or any(item.status != status for item in versions[latest]):
        return None
    for revision in older:
        group = versions[revision]
        statuses = {item.status for item in group}
        if status == "已生效":
            eligible = statuses == {"已作废"} and any(item.effective_at for item in group)
        else:
            eligible = statuses in ({"已生效"}, {"待生效"})
        if eligible:
            return {"remove_revision": latest, "remove_status": status, "restore_revision": revision}
    return None


def drawing_approval_file_versions(files: list[DrawingFile]) -> dict[int, tuple[str, str, str, str]]:
    return {item.id: (item.storage_path, item.sha256, item.file_type, item.status) for item in files}


def verify_drawing_approval_file(item: DrawingFile, path: Path) -> None:
    try:
        if not path.is_file():
            raise FileNotFoundError(path)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError as exc:
        raise DrawingFileIntegrityError(status_code=409, detail=f"新版本文件缺失，未生效：{item.original_filename}") from exc
    if digest != item.sha256:
        raise DrawingFileIntegrityError(status_code=409, detail=f"新版本文件与入库校验值不一致，未生效：{item.original_filename}")


def prepare_drawing_approval(session: Session, drawing: Drawing) -> DrawingApprovalPreparation:
    revision, files = drawing_revision_files(session, drawing)
    latest = [item for item in files if item.revision == revision]
    prepared = DrawingApprovalPreparation(drawing.id, revision, drawing_approval_file_versions(latest), {})
    for item in latest:
        path = PROJECT_DIR / item.storage_path
        if item.file_type != "pdf":
            verify_drawing_approval_file(item, path)
            continue
        # Prepare from verified bytes so a concurrent source change cannot poison the digest-keyed cache.
        DRAWING_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=DRAWING_UPLOAD_DIR) as directory:
            staged = Path(directory) / path.with_suffix(".tmp").name
            try:
                if not path.is_file():
                    raise FileNotFoundError(path)
                shutil.copyfile(path, staged)
            except FileNotFoundError as exc:
                raise DrawingFileIntegrityError(status_code=409, detail=f"新版本文件缺失，未生效：{item.original_filename}") from exc
            verify_drawing_approval_file(item, staged)
            try:
                release = prepare_drawing_release_pdf(staged, item.sha256, PROJECT_DIR / "data")
            except DrawingPdfFontError as exc:
                raise DrawingPdfFontError(f"{item.original_filename}：{exc}") from exc
            if release != staged:
                prepared.releases[item.id] = release
    return prepared


def transition_drawing_revision(
    session: Session, drawing: Drawing, *, status: str,
    replaced: list[tuple[DrawingFile, Path]] | None = None,
    prepared: DrawingApprovalPreparation | None = None,
) -> None:
    revision, files = drawing_revision_files(session, drawing)
    if status == "已生效":
        if replaced is None or prepared is None:
            raise ValueError("Activating a drawing requires prepared files and a PDF rollback journal")
        latest = [item for item in files if item.revision == revision]
        if (drawing.id != prepared.drawing_id or revision != prepared.revision
                or drawing_approval_file_versions(latest) != prepared.files):
            raise DrawingFileIntegrityError(status_code=409, detail="图纸版本或文件已变更，未生效，请刷新后重试")
        for item in latest:
            verify_drawing_approval_file(item, PROJECT_DIR / item.storage_path)
        for item in latest:
            if (release := prepared.releases.get(item.id)) is None:
                continue
            path = PROJECT_DIR / item.storage_path
            backup = replace_drawing_pdf(path, release, item.id, item.sha256, PROJECT_DIR / "data")
            replaced.append((item, backup))
            stored = path.read_bytes()
            item.sha256, item.file_size = hashlib.sha256(stored).hexdigest(), len(stored)
    now = network_beijing_now()
    for item in files:
        next_status = status if item.revision == revision else "已作废"
        if item.status != next_status:
            if next_status == "已生效":
                item.effective_at = now
                item.voided_at = None
            elif next_status == "已作废":
                item.voided_at = now
        item.status = next_status
        item.is_current = item.revision == revision and status != "已作废"
    drawing.current_revision = revision
    drawing.status = status
    move_drawing_files(session, drawing, status=status)


def rollback_drawing_transition(
    session: Session, original_paths: list[tuple[DrawingFile, str]], replaced: list[tuple[DrawingFile, Path]],
) -> None:
    try:
        for item, backup in reversed(replaced):
            copy_drawing_pdf_atomically(backup, PROJECT_DIR / item.storage_path)
        for item, original in reversed(original_paths):
            source, target = PROJECT_DIR / item.storage_path, PROJECT_DIR / original
            if source.resolve() != target.resolve() and source.is_file() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
    finally:
        session.rollback()


def ensure_drawing_storage_layout(session: Session) -> None:
    """迁移旧的图纸目录和英文字母版本，启动后统一使用状态目录与三位数字版本。"""
    drawings = session.scalars(select(Drawing).where(Drawing.deleted_at.is_(None))).all()
    changed = False
    for drawing in drawings:
        if drawing.status in {"草稿", "待审核", "驳回"}:
            drawing.status = "待生效"
            changed = True
        elif drawing.status in {"生效", "作废"}:
            drawing.status = "已生效" if drawing.status == "生效" else "已作废"
            changed = True
        files = session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id == drawing.id,
            DrawingFile.deleted_at.is_(None),
        ).order_by(DrawingFile.uploaded_at, DrawingFile.id)).all()
        revision_map: dict[str, str] = {}
        next_revision = 1
        for item in files:
            old_revision = clean_text(item.revision) or "A"
            if old_revision not in revision_map:
                revision_map[old_revision] = normalize_drawing_revision(old_revision) or f"{next_revision:03d}"
                next_revision = max(next_revision, numeric_drawing_revision(revision_map[old_revision])) + 1
            new_revision = revision_map[old_revision]
            if item.revision != new_revision:
                item.revision = new_revision
                changed = True
        current_revision = revision_map.get(clean_text(drawing.current_revision), "")
        if not current_revision and files:
            current_items = [item for item in files if item.is_current]
            current_revision = current_items[-1].revision if current_items else files[-1].revision
        if current_revision and drawing.current_revision != current_revision:
            drawing.current_revision = current_revision
            changed = True
        for item in files:
            if not item.status:
                source = PROJECT_DIR / item.storage_path
                if source.is_file():
                    content = source.read_bytes()
                    item.sha256 = hashlib.sha256(content).hexdigest()
                    item.file_size = len(content)
                item.status = drawing.status if item.revision == drawing.current_revision else "已作废"
                item.is_current = item.revision == drawing.current_revision and item.status != "已作废"
                changed = True
        before_paths = [item.storage_path for item in files]
        move_drawing_files(session, drawing, status=drawing.status)
        if before_paths != [item.storage_path for item in files]:
            changed = True
    if changed:
        session.commit()


def safe_drawing_filename(value: str) -> str:
    name = Path(clean_text(value) or "drawing_file").name
    return re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "_", name) or "drawing_file"


def drawing_file_type(filename: str) -> str:
    suffix = Path(clean_text(filename)).suffix.casefold().lstrip(".")
    if suffix == "stp":
        suffix = "step"
    if suffix not in {"pdf", "dwg", "step"}:
        raise HTTPException(status_code=400, detail="仅支持 PDF、DWG、STEP 文件")
    return suffix


def drawing_material_info_index(session: Session, drawing_ids: list[int]) -> dict[int, dict[str, str]]:
    """Batch-read live master data and supplier history for linked drawings."""
    if not drawing_ids:
        return {}
    linked = session.execute(
        select(DrawingMaterialLink.drawing_id, DrawingMaterialLink.material_code, Material)
        .outerjoin(Material, Material.code == DrawingMaterialLink.material_code)
        .where(DrawingMaterialLink.drawing_id.in_(drawing_ids))
    ).all()
    codes = list({code for _, code, _ in linked})
    suppliers: dict[str, list[str]] = {}
    if codes:
        supplier_rows = session.execute(
            select(MaterialManagementDetail.material_code, MaterialManagementDetail.supplier)
            .where(MaterialManagementDetail.material_code.in_(codes), MaterialManagementDetail.supplier != "")
            .group_by(MaterialManagementDetail.material_code, MaterialManagementDetail.supplier)
            .order_by(func.count(MaterialManagementDetail.id).desc(), MaterialManagementDetail.supplier)
        ).all()
        for code, supplier in supplier_rows:
            name = clean_text(supplier)
            values = suppliers.setdefault(code, [])
            if name and name not in values:
                values.append(name)
    return {
        drawing_id: {
            "material_code": code,
            "material_name": clean_text(material.name) if material else "",
            "material_spec": clean_text(material.spec) if material else "",
            "material_description": clean_text(material.product_desc) if material else "",
            "material_product_name": clean_text(material.product_name) if material else "",
            "material_description_en": clean_text(material.product_desc_en) if material else "",
            "material_supplier": "、".join(suppliers.get(code, [])),
            "material_brand": clean_text(material.brand) if material else "",
            "material_brand_en": clean_text(material.brand_en) if material else "",
            "material_unit": clean_text(material.unit) if material else "",
        }
        for drawing_id, code, material in linked
    }


def drawing_to_dict(session: Session, drawing: Drawing, *, include_deleted: bool = False,
                    material_info: dict[str, str] | None = None,
                    groups: list[dict[str, Any]] | None = None,
                    files: list[DrawingFile] | None = None) -> dict[str, Any]:
    if files is None:
        files_stmt = select(DrawingFile).where(DrawingFile.drawing_id == drawing.id)
        if not include_deleted:
            files_stmt = files_stmt.where(DrawingFile.deleted_at.is_(None))
        files = list(session.scalars(files_stmt.order_by(DrawingFile.file_type, DrawingFile.revision, DrawingFile.id)).all())
    if material_info is None:
        material_info = drawing_material_info_index(session, [drawing.id]).get(drawing.id, {})
    drawing_path = quote(drawing.drawing_no, safe="")
    grouping = resolve_group(drawing.drawing_no, material_info.get("material_code", ""), drawing.group_override,
                             groups if groups is not None else group_settings(session)["groups"])
    return {
        "id": drawing.id,
        "drawing_no": drawing.drawing_no,
        "name_cn": drawing.name_cn,
        "name_en": drawing.name_en,
        "category": drawing.category,
        **grouping,
        "material": drawing.material,
        "surface_treatment": drawing.surface_treatment,
        "status": drawing.status,
        "current_revision": drawing.current_revision,
        "pending_revision": max((item.revision for item in files if item.status == "待生效"), default="", key=numeric_drawing_revision),
        "effective_revision": max((item.revision for item in files if item.status == "已生效"), default="", key=numeric_drawing_revision),
        "revision_rollback": drawing_revision_rollback_plan(drawing, files),
        "remark": drawing.remark,
        "created_by": drawing.created_by,
        "created_at": drawing.created_at.isoformat(timespec="seconds") if drawing.created_at else "",
        "updated_by": drawing.updated_by,
        "updated_at": drawing.updated_at.isoformat(timespec="seconds") if drawing.updated_at else "",
        "deleted_at": drawing.deleted_at.isoformat(timespec="seconds") if drawing.deleted_at else "",
        **{key: material_info.get(key, "") for key in (
            "material_code", "material_name", "material_spec", "material_description",
            "material_product_name", "material_description_en", "material_supplier",
            "material_brand", "material_brand_en", "material_unit",
        )},
        "files": [
            {
                "id": item.id,
                "file_type": item.file_type,
                "revision": item.revision,
                "is_current": bool(item.is_current),
                "status": item.status or (drawing.status if item.is_current else "已作废"),
                "original_filename": item.original_filename,
                "file_size": item.file_size,
                "sha256": item.sha256,
                "uploaded_by": item.uploaded_by,
                "uploaded_at": item.uploaded_at.isoformat(timespec="seconds") if item.uploaded_at else "",
                "effective_at": item.effective_at.isoformat(timespec="seconds") if item.effective_at else "",
                "voided_at": item.voided_at.isoformat(timespec="seconds") if item.voided_at else "",
                "preview_url": f"/api/drawings/{drawing_path}/files/{item.id}/preview" if item.file_type == "pdf" else "",
                "download_url": f"/api/drawings/{drawing_path}/files/{item.id}/download",
            }
            for item in files
        ],
    }


def find_drawing(session: Session, drawing_no: str, *, include_deleted: bool = False) -> Drawing:
    stmt = select(Drawing).where(Drawing.drawing_no_key == drawing_no_key(drawing_no))
    if not include_deleted:
        stmt = stmt.where(Drawing.deleted_at.is_(None))
    drawing = session.scalar(stmt)
    if drawing is None:
        raise HTTPException(status_code=404, detail="图纸不存在")
    return drawing


def record_drawing_audit(session: Session, drawing: Drawing, action: str, operator: str, before: dict[str, Any] | None = None) -> None:
    session.add(DrawingAuditLog(
        drawing_id=drawing.id,
        action_type=action,
        operator=clean_text(operator) or "PMC",
        before_data=json.dumps(before or {}, ensure_ascii=False, default=str),
        after_data=json.dumps(drawing_to_dict(session, drawing), ensure_ascii=False, default=str),
    ))


def auto_link_exact_material_spec(session: Session, drawing: Drawing) -> None:
    candidates = [
        material
        for material in session.scalars(select(Material).where(Material.spec != "")).all()
        if drawing_no_key(material.spec) == drawing.drawing_no_key
    ]
    if len(candidates) != 1:
        return
    material = candidates[0]
    existing = session.scalar(select(DrawingMaterialLink).where(DrawingMaterialLink.material_code == material.code))
    if existing and existing.drawing_id != drawing.id:
        return
    if clean_text(material.drawing_no) and drawing_no_key(material.drawing_no) != drawing.drawing_no_key:
        return
    if not existing:
        session.add(DrawingMaterialLink(drawing_id=drawing.id, material_code=material.code, linked_by=drawing.created_by))
    material.drawing_no = drawing.drawing_no
    session.flush()
    move_drawing_files(session, drawing, status=drawing.status)


def list_drawing_rows(session: Session, *, query: str = "", category: str = "", status: str = "", public: bool = False) -> list[dict[str, Any]]:
    # Main-system lookup retains legacy backfill; public reads use import/update hooks.
    if not public and sync_drawing_material_links(session):
        session.commit()
    stmt = select(Drawing).where(Drawing.deleted_at.is_(None))
    if public:
        stmt = stmt.where(Drawing.status == "已生效")
    if clean_text(category):
        stmt = stmt.where(Drawing.category == clean_text(category))
    if clean_text(status):
        stmt = stmt.where(Drawing.status == clean_text(status))
    candidates = session.scalars(stmt.order_by(Drawing.drawing_no)).all()
    material_index = drawing_material_info_index(session, [item.id for item in candidates])
    groups = group_settings(session)["groups"]
    files_by_drawing: dict[int, list[DrawingFile]] = defaultdict(list)
    if candidates:
        candidate_ids = [item.id for item in candidates]
        for file in session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id.in_(candidate_ids), DrawingFile.deleted_at.is_(None),
        ).order_by(DrawingFile.file_type, DrawingFile.revision, DrawingFile.id)):
            files_by_drawing[file.drawing_id].append(file)

    def normalize_search(value: str) -> str:
        return re.sub(r"[-_\s]+", "", unicodedata.normalize("NFKC", value or "").lower())

    keyword = normalize_search(clean_text(query))
    rows = []
    for item in candidates:
        material_info = material_index.get(item.id, {})
        grouping = resolve_group(item.drawing_no, material_info.get("material_code", ""), item.group_override, groups)
        search_values = (item.drawing_no, item.name_cn, item.name_en, item.category,
                         *grouping["group_path"], *material_info.values())
        if not keyword or any(keyword in normalize_search(value) for value in search_values):
            # Load file versions only after matching the drawing and its live material data.
            rows.append(drawing_to_dict(session, item, material_info=material_info, groups=groups, files=files_by_drawing[item.id]))
    return rows


@app.get("/drawings")
def drawings_page() -> FileResponse:
    return no_cache_html("drawings.html")


@app.get("/api/drawings")
def list_drawings(query: str = "", category: str = "", status: str = "", session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    return list_drawing_rows(session, query=query, category=category, status=status)


@app.get("/api/drawings/{drawing_no}")
def get_drawing(drawing_no: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    if sync_drawing_material_links(session):
        session.commit()
    return drawing_to_dict(session, drawing)


@app.post("/api/drawings")
def create_drawing(payload: DrawingCreateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    raw_no = clean_text(payload.drawing_no)
    if not raw_no:
        raise HTTPException(status_code=400, detail="图号不能为空")
    if payload.group_override and payload.group_override not in {group["id"] for group in group_settings(session)["groups"]}:
        raise HTTPException(status_code=400, detail="目标分类不存在，请刷新后选择")
    if session.scalar(select(Drawing).where(Drawing.drawing_no_key == drawing_no_key(raw_no))):
        raise HTTPException(status_code=409, detail="图号已存在，图号不区分大小写")
    drawing = Drawing(
        drawing_no=raw_no,
        drawing_no_key=drawing_no_key(raw_no),
        name_cn=clean_text(payload.name_cn),
        name_en=clean_text(payload.name_en),
        category=clean_text(payload.category) or "其他",
        group_override=payload.group_override,
        material=clean_text(payload.material),
        surface_treatment=clean_text(payload.surface_treatment),
        current_revision="001",
        status="待生效",
        remark=clean_text(payload.remark),
        created_by=clean_text(payload.operator) or "PMC",
        updated_by=clean_text(payload.operator) or "PMC",
    )
    session.add(drawing)
    session.flush()
    auto_link_exact_material_spec(session, drawing)
    record_drawing_audit(session, drawing, "新增", payload.operator)
    session.commit()
    return drawing_to_dict(session, drawing)


@app.put("/api/drawings/{drawing_no}")
def update_drawing(drawing_no: str, payload: DrawingUpdateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    before = drawing_to_dict(session, drawing)
    if "group_override" in payload.model_fields_set:
        if payload.group_override and payload.group_override not in {group["id"] for group in group_settings(session)["groups"]}:
            raise HTTPException(status_code=400, detail="目标分类不存在，请刷新后选择")
        drawing.group_override = payload.group_override
    for field_name in ("name_cn", "name_en", "category", "material", "surface_treatment", "remark"):
        if field_name in payload.model_fields_set:
            setattr(drawing, field_name, clean_text(getattr(payload, field_name)))
    drawing.updated_by = clean_text(payload.operator) or "PMC"
    record_drawing_audit(session, drawing, "修改", payload.operator, before)
    session.commit()
    return drawing_to_dict(session, drawing)


@app.post("/api/drawings/{drawing_no}/files")
async def upload_drawing_file(
    drawing_no: str,
    file: UploadFile = File(...),
    revision: str = "A",
    revision_form: str | None = Form(None, alias="revision"),
    operator: str = "PMC",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    file_type = drawing_file_type(file.filename or "")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="图纸文件为空")
    DRAWING_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DRAWING_UPLOAD_DIR) as staging:
        readable = Path(staging) / f"upload.{file_type}"
        readable.write_bytes(content)
        content = readable.read_bytes()
    if content.startswith(b"%DEMO-UNREADABLE") and file_type != "step":
        raise HTTPException(status_code=400, detail="文件无法读取，请提供经授权导出的标准格式文件。")
    requested_revision = clean_text(revision_form if revision_form is not None else revision)
    digest = hashlib.sha256(content).hexdigest()
    known = session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.file_type == file_type,
        DrawingFile.deleted_at.is_(None),
    )).all()
    if any(item.sha256 == digest or (
        file_type == "pdf" and drawing_pdf_original(item.id, digest, PROJECT_DIR / "data").is_file()
    ) for item in known):
        return drawing_to_dict(session, drawing) | {"upload_status": "重复", "message": "重复导入，已跳过相同文件"}
    previous = session.scalar(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.file_type == file_type,
        DrawingFile.revision == drawing.current_revision, DrawingFile.deleted_at.is_(None),
    ))
    if previous:
        with tempfile.TemporaryDirectory(dir=DRAWING_UPLOAD_DIR) as staging:
            readable = Path(staging) / f"upload.{file_type}"
            readable.write_bytes(content)
            comparison = await run_in_threadpool(compare_files, readable, PROJECT_DIR / previous.storage_path,
                                                  file_type, DRAWING_UPLOAD_DIR / "content_cache")
        if comparison["result"] == "内容重复但文件字节不同":
            raise HTTPException(status_code=409, detail="内容重复但文件字节不同，请通过图纸导入核对选择跳过或升版")
    next_revision = next_drawing_revision(session, drawing)
    revision_value = max(requested_revision if re.fullmatch(r"\d{3}", requested_revision) else "001", next_revision)
    append_drawing_revision(session, drawing, [{"original_filename": file.filename or "", "content": content, "file_type": file_type}],
                            revision=revision_value, operator=operator)
    record_drawing_audit(session, drawing, "上传文件", operator)
    session.commit()
    return drawing_to_dict(session, drawing) | ({"comparison": step_file_comparison()} if file_type == "step" else {})


@app.post("/api/drawings/import")
@app.post("/api/drawings/import/preview")
async def import_drawing_files(
    files: list[UploadFile] = File(...),
    operator: str = Form("PMC"),
    drawing_no: str = Form(""),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Stage and preview only; no drawing records are written before confirmation."""
    if not files:
        raise HTTPException(status_code=400, detail="请先选择图纸文件")
    # Consume each spooled upload in the staging worker rather than holding the
    # complete batch in memory. Archive expansion safeguards remain in staging.
    uploads = ((clean_text(upload.filename or ""), upload.file.read()) for upload in files)
    try:
        token, entries = await run_in_threadpool(stage_uploads, DRAWING_UPLOAD_DIR, uploads)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    plan = await run_in_threadpool(build_drawing_import_plan, session, entries, drawing_no=drawing_no,
                                  staging_dir=DRAWING_UPLOAD_DIR / token)
    manifest = {"entries": entries, "drawing_no": drawing_no, "operator": clean_text(operator) or "PMC",
                "created_at": time.time(), "plan": plan}
    save_manifest(DRAWING_UPLOAD_DIR / token, manifest)
    return {"token": token, "items": plan["items"], "scanned_files": len(entries)}


def build_drawing_import_plan(session: Session, entries: list[dict[str, Any]], *, drawing_no: str = "",
                              staging_dir: Path | None = None, comparisons: dict[str, Any] | None = None) -> dict[str, Any]:
    items = []
    snapshots = {}
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    known_numbers = sorted(session.scalars(select(Drawing.drawing_no)).all(), key=len, reverse=True)
    prefixes = drawing_prefixes(group_settings(session)["groups"])
    for index, entry in enumerate(entries):
        item = {"filename": entry["filename"], "status": "导入失败", "note": entry.get("error", ""),
                "file_type": entry.get("file_type", ""), "revision": "", "drawing_no": "", "row_id": str(index)}
        items.append(item)
        if entry.get("error"):
            continue
        stem = Path(entry["original_filename"]).stem
        known_number = next((number for number in known_numbers if stem.casefold().startswith(number.casefold())
                             and (len(stem) == len(number) or not re.match(r"[A-Za-z0-9]", stem[len(number)]))), "")
        filename_parsed = {"drawing_no": known_number} if known_number else parse_drawing_filename(entry["original_filename"], drawing_prefixes=prefixes)
        if drawing_no and filename_parsed and drawing_no_key(filename_parsed["drawing_no"]) != drawing_no_key(drawing_no):
            item.update(status="冲突", note="文件中的图号与当前图号不同，请使用批量导入分别归档")
            continue
        parsed = {"drawing_no": drawing_no} if drawing_no else filename_parsed
        if not parsed:
            item["note"] = "文件名中未识别到图号，请规范文件名后重新导入"
            continue
        item["drawing_no"] = parsed["drawing_no"]
        groups[drawing_no_key(parsed["drawing_no"])].append({"entry": entry, "item": item})
    for key, rows in groups.items():
        drawing = session.scalar(select(Drawing).where(Drawing.drawing_no_key == key))
        existing = session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id == drawing.id, DrawingFile.deleted_at.is_(None),
        ).order_by(DrawingFile.id)).all() if drawing else []
        actual_hashes = {}
        for old in existing:
            path = PROJECT_DIR / old.storage_path
            actual_hashes[old.id] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"
        snapshots[key] = None if drawing is None else {
            "id": drawing.id, "revision": drawing.current_revision, "status": drawing.status,
            "deleted": str(drawing.deleted_at),
            "files": [[item.id, item.sha256, item.revision, item.status, item.is_current, actual_hashes[item.id]] for item in existing],
        }
        revision = next_drawing_revision(session, drawing) if drawing else "001"
        type_hashes: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            type_hashes[row["entry"]["file_type"]].add(row["entry"]["sha256"])
        seen = set()
        for row in rows:
            item, entry = row["item"], row["entry"]
            item["revision"] = revision
            if not (drawing and drawing.deleted_at):
                item["import_status"] = "升版" if existing else "新增"
            if drawing and drawing.deleted_at:
                item.update(status="冲突", note="图号在回收站中，请先还原后再导入")
            elif len(type_hashes[entry["file_type"]]) > 1:
                item.update(status="冲突", requires_decision=True, decision_mode="batch_conflict",
                            conflict_group=f"{key}:{entry['file_type']}", import_status="升版" if existing else "新增",
                            note="同一图号同一格式有不同内容，请选择保留的文件，其余跳过；也可全部跳过该格式")
            elif (entry["file_type"], entry["sha256"]) in seen or any(
                old.file_type == entry["file_type"] and (
                    actual_hashes[old.id] == entry["sha256"] or (
                        old.file_type == "pdf" and actual_hashes[old.id] != "missing"
                        and drawing_pdf_original(old.id, entry["sha256"], PROJECT_DIR / "data").is_file()
                    )
                ) for old in existing
            ):
                item.update(status="重复", note="文件字节与已有文件完全一致，确认后跳过")
                item["batch_duplicate"] = (entry["file_type"], entry["sha256"]) in seen
            else:
                item.update(status="升版" if existing else "新增", note="新版本待生效；生效后旧版自动作废" if existing else "确认后新增为待生效图纸")
                candidates = [old for old in existing if old.file_type == entry["file_type"]
                              and old.revision == drawing.current_revision] if drawing else []
                if candidates and staging_dir:
                    old = candidates[-1]
                    comparison = comparisons.get(item["row_id"]) if comparisons is not None else compare_files(
                        staging_dir / entry["stored_name"], PROJECT_DIR / old.storage_path,
                        entry["file_type"], DRAWING_UPLOAD_DIR / "content_cache")
                    if comparison is None:
                        raise HTTPException(status_code=409, detail="比对记录不完整，请重新预览")
                    item["comparison"] = comparison
                    item["compared_revision"] = old.revision
                    item["note"] += f"；对照{old.revision}版：{comparison['result']}；{comparison['detail']}"
                    if comparison["result"] == "内容重复但文件字节不同":
                        item["status"] = "内容重复但文件字节不同"
                        item["requires_decision"] = True
            if entry["file_type"] == "step" and "comparison" not in item:
                item["comparison"] = step_file_comparison()
                item["note"] += f"；{item['comparison']['detail']}"
            seen.add((entry["file_type"], entry["sha256"]))
        uploaded_types = sorted(type_hashes)
        missing = sorted({"pdf", "dwg", "step"} - set(uploaded_types))
        for row in rows:
            row["item"]["uploaded_formats"] = uploaded_types
            row["item"]["missing_formats"] = missing
    return {"items": items, "snapshots": snapshots}


@app.post("/api/drawings/import/confirm")
def confirm_drawing_import(payload: DrawingImportConfirmRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    directory = DRAWING_UPLOAD_DIR / payload.token
    claimed = directory
    marker = directory / ".confirming"
    try:
        if not (directory / "manifest.json").is_file():
            raise FileNotFoundError
        with marker.open("x", encoding="ascii") as claim:
            claim.write(payload.token)
    except OSError as exc:
        raise HTTPException(status_code=409, detail="此导入任务已确认、正在处理或已失效，请重新选择文件") from exc
    created_paths: list[Path] = []
    try:
        manifest = json.loads((claimed / "manifest.json").read_text(encoding="utf-8"))
        if time.time() - manifest["created_at"] > 24 * 3600:
            raise HTTPException(status_code=409, detail="预览已超过24小时，请重新选择文件")
        # Verify staged bytes before reusing expensive preview comparisons.
        for entry in manifest["entries"]:
            if not entry.get("error"):
                content = (claimed / entry["stored_name"]).read_bytes()
                if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                    raise HTTPException(status_code=409, detail="暂存文件校验失败，请重新上传")
        session.execute(text("BEGIN IMMEDIATE"))
        comparisons = {item["row_id"]: item["comparison"] for item in manifest["plan"]["items"] if "comparison" in item}
        plan = build_drawing_import_plan(session, manifest["entries"], drawing_no=manifest["drawing_no"],
                                        staging_dir=claimed, comparisons=comparisons)
        if plan != manifest["plan"]:
            raise HTTPException(status_code=409, detail="图纸库在预览后发生变化，请重新选择文件核对升版结果")
        valid_ids = {item["row_id"] for item in plan["items"]}
        if set(payload.decisions) - valid_ids:
            raise HTTPException(status_code=400, detail="存在无效的导入处理选项，请重新预览")
        for item in plan["items"]:
            if item.get("requires_decision") and item["row_id"] not in payload.decisions:
                options = "跳过还是保留此文件" if item.get("decision_mode") == "batch_conflict" else "跳过还是升版"
                raise HTTPException(status_code=400, detail=f"请人工确认 {item['filename']} 是{options}")
            decision = payload.decisions.get(item["row_id"])
            if decision in {"keep", "new", "upgrade"} and not item.get("import_status"):
                raise HTTPException(status_code=400, detail=f"{item['filename']} 无法入库，请先处理文件或图号问题，也可选择跳过")
        for item in plan["items"]:
            decision = payload.decisions.get(item["row_id"])
            if decision:
                item["review_result"] = item["status"]
                item["decision"] = decision
                if decision in {"keep", "new", "upgrade"}:
                    item["status"] = {"keep": item["import_status"], "new": "新增", "upgrade": "升版"}[decision]
                else:
                    item["status"] = "重复" if item["review_result"] in {"重复", "内容重复但文件字节不同"} else "跳过"
                if decision == "skip" and item.get("requires_decision"):
                    drawing = session.scalar(select(Drawing).where(Drawing.drawing_no_key == drawing_no_key(item["drawing_no"])))
                    if drawing:
                        record_drawing_audit(session, drawing, "人工确认重复跳过", manifest["operator"],
                                             {"filename": item["filename"], "comparison": item.get("comparison"), "decision": "skip"})
        groups: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        for entry, item in zip(manifest["entries"], plan["items"]):
            if item["status"] in {"新增", "升版"}:
                groups[drawing_no_key(item["drawing_no"])].append((entry, item))
        # Recheck all choices, including identical files explicitly included in a revision.
        for rows in groups.values():
            types = [entry["file_type"] for entry, _ in rows]
            if len(types) != len(set(types)):
                raise HTTPException(status_code=400, detail=f"{rows[0][1]['drawing_no']} 同一版本同一格式只能保留一份，请核对处理选项")
        for key, rows in groups.items():
            drawing = session.scalar(select(Drawing).where(Drawing.drawing_no_key == key))
            if drawing is None:
                parsed = parse_drawing_filename(rows[0][0]["original_filename"], drawing_prefixes=drawing_prefixes(group_settings(session)["groups"])) or {}
                drawing = Drawing(
                    drawing_no=rows[0][1]["drawing_no"], drawing_no_key=key,
                    name_cn=parsed.get("name_cn", ""),
                    category=parsed.get("category", "其他"),
                    status="待生效", current_revision="001",
                    created_by=manifest["operator"], updated_by=manifest["operator"],
                )
                session.add(drawing)
                session.flush()
                auto_link_exact_material_spec(session, drawing)
            entries = []
            for entry, item in rows:
                content = (claimed / entry["stored_name"]).read_bytes()
                if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                    raise HTTPException(status_code=409, detail="暂存文件校验失败，请重新上传")
                entries.append(entry | {"content": content})
            revision = rows[0][1]["revision"]
            # Track only this batch's confirmed files; never inherit historical formats.
            target_dir = DRAWING_STORAGE_DIR / "待生效" / drawing_group_path(session, drawing) / safe_drawing_filename(drawing.drawing_no) / revision
            if target_dir.exists() and any(target_dir.iterdir()):
                raise HTTPException(status_code=409, detail="新版本目录已有文件，请刷新后重新导入")
            created_paths.append(target_dir)
            append_drawing_revision(session, drawing, entries, revision=revision, operator=manifest["operator"])
            review = [{"filename": item["filename"], "comparison": item.get("comparison"),
                       "decision": item.get("decision", "import")} for _, item in rows]
            record_drawing_audit(session, drawing, "图纸升版" if rows[0][1]["status"] == "升版" else "导入图纸",
                                 manifest["operator"], {"import_review": review})
        session.commit()
    except Exception:
        session.rollback()
        for path in created_paths:
            shutil.rmtree(path, ignore_errors=True)
        marker.unlink(missing_ok=True)
        raise
    shutil.rmtree(claimed, ignore_errors=True)
    items = plan["items"]
    return {"scanned_files": len(items), "imported_files": sum(item["status"] in {"新增", "升版"} for item in items),
            "duplicate_files": sum(item["status"] == "重复" for item in items),
            "skipped_files": sum(item["status"] == "跳过" for item in items),
            "failed_files": sum(item["status"] in {"导入失败", "冲突"} for item in items), "items": items}


@app.post("/api/drawings/open-folder")
def open_drawing_storage_folder() -> dict[str, Any]:
    DRAWING_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    opener = getattr(os, "startfile", None)
    if opener is not None:
        opener(str(DRAWING_STORAGE_DIR))
    return {"ok": True, "path": str(DRAWING_STORAGE_DIR)}


def drawing_file_response(
    drawing_no: str, file_id: int, *, preview: bool, session: Session, compatible: bool = False,
) -> FileResponse:
    drawing = find_drawing(session, drawing_no, include_deleted=False)
    item = session.scalar(select(DrawingFile).where(DrawingFile.id == file_id, DrawingFile.drawing_id == drawing.id, DrawingFile.deleted_at.is_(None)))
    if item is None:
        raise HTTPException(status_code=404, detail="图纸文件不存在")
    target = PROJECT_DIR / item.storage_path
    if not target.is_file():
        raise HTTPException(status_code=404, detail="图纸文件已丢失")
    if item.file_type == "pdf":
        release = released_pdf(target, PROJECT_DIR / "data")
        if release != target:
            target = release
        elif compatible and preview:
            target = compatible_pdf_preview(target, PROJECT_DIR / "data")
    media = {"pdf": "application/pdf", "dwg": "application/acad", "step": "application/step"}.get(item.file_type, "application/octet-stream")
    response = FileResponse(target, media_type=media)
    disposition = "inline" if preview and item.file_type == "pdf" else "attachment"
    filename = safe_drawing_filename(item.original_filename)
    ascii_filename = f"drawing.{item.file_type}"
    response.headers["Content-Disposition"] = (
        f'{disposition}; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
    return response


@app.get("/api/drawings/{drawing_no}/files/{file_id}/preview")
def preview_drawing_file(drawing_no: str, file_id: int, session: Session = Depends(get_session)) -> FileResponse:
    return drawing_file_response(drawing_no, file_id, preview=True, session=session)


@app.get("/api/drawings/{drawing_no}/files/{file_id}/download")
def download_drawing_file(drawing_no: str, file_id: int, session: Session = Depends(get_session)) -> FileResponse:
    return drawing_file_response(drawing_no, file_id, preview=False, session=session)


@app.post("/api/drawings/{drawing_no}/submit")
def submit_drawing(drawing_no: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="图纸已取消提交审核步骤，请直接执行生效")


def find_approvable_drawing(session: Session, drawing_no: str) -> Drawing:
    drawing = find_drawing(session, drawing_no)
    if drawing.status not in {"待生效", "草稿", "待审核", "驳回"} and not session.scalar(select(DrawingFile.id).where(
        DrawingFile.drawing_id == drawing.id, DrawingFile.status == "待生效", DrawingFile.deleted_at.is_(None),
    ).limit(1)):
        raise HTTPException(status_code=400, detail="当前图纸不能生效")
    return drawing


@app.post("/api/drawings/{drawing_no}/approve")
def approve_drawing(drawing_no: str, payload: DrawingApprovalRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        prepared = prepare_drawing_approval(session, find_approvable_drawing(session, drawing_no))
    except DrawingPdfFontError as exc:
        raise HTTPException(status_code=409, detail=f"未生效：{exc}") from exc
    finally:
        # End the read phase and expire its rows before looking again under the write lock.
        session.rollback()
    original_paths: list[tuple[DrawingFile, str]] = []
    replaced: list[tuple[DrawingFile, Path]] = []
    try:
        session.execute(text("BEGIN IMMEDIATE"))
        drawing = find_approvable_drawing(session, drawing_no)
        original_paths = [(item, item.storage_path) for item in session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id == drawing.id, DrawingFile.deleted_at.is_(None),
        )).all()]
        transition_drawing_revision(session, drawing, status="已生效", replaced=replaced, prepared=prepared)
        drawing.updated_by = clean_text(payload.operator) or "示例管理员"
        drawing.remark = clean_text(drawing.remark)
        if clean_text(payload.note):
            drawing.remark = f"{drawing.remark}；审核：{clean_text(payload.note)}".strip("；")
        record_drawing_audit(session, drawing, "批准", payload.operator)
        session.commit()
    except Exception:
        rollback_drawing_transition(session, original_paths, replaced)
        raise
    return drawing_to_dict(session, drawing)


@app.post("/api/drawings/{drawing_no}/rollback-revision")
def rollback_drawing_revision(drawing_no: str, payload: DrawingRevisionRollbackRequest,
                              session: Session = Depends(get_session)) -> dict[str, Any]:
    moves: list[tuple[Path, Path]] = []
    try:
        session.execute(text("BEGIN IMMEDIATE"))
        drawing = find_drawing(session, drawing_no)
        _, files = drawing_revision_files(session, drawing)
        plan = drawing_revision_rollback_plan(drawing, files)
        if plan is None or plan != payload.model_dump(exclude={"operator"}):
            raise HTTPException(status_code=409, detail="最新版本已变化或没有可恢复的上一版，请刷新后检查。")
        removed = [item for item in files if item.revision == payload.remove_revision]
        previous = [item for item in files if item.revision == payload.restore_revision]
        activating = payload.remove_status == "已生效"
        group = drawing_group_path(session, drawing)
        root = DRAWING_STORAGE_DIR.resolve()
        targets: set[Path] = set()
        planned_moves: list[tuple[DrawingFile, Path, Path]] = []
        for item in removed + previous:
            source = (PROJECT_DIR / item.storage_path).resolve()
            deleting = item.revision == payload.remove_revision
            live_target = drawing_file_target(drawing, item, status="已生效", group_path=group)
            if deleting:
                target = (root / "版本回收站" / live_target.relative_to(DRAWING_STORAGE_DIR / "已生效")).resolve()
            elif activating:
                target = live_target.resolve()
            else:
                target = source
            if not source.is_relative_to(root) or not target.is_relative_to(root):
                raise HTTPException(status_code=409, detail="图纸文件路径异常，未执行降版。")
            if not source.is_file():
                raise HTTPException(status_code=409, detail=f"图纸文件缺失，未执行降版：{item.original_filename}")
            if not deleting:
                with source.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != item.sha256:
                    raise HTTPException(status_code=409, detail=f"上一版文件校验不一致，未执行降版：{item.original_filename}")
            if target != source:
                if target.exists() or target in targets:
                    raise HTTPException(status_code=409, detail=f"目标文件已存在，未执行降版：{target.name}")
                targets.add(target)
                planned_moves.append((item, source, target))

        before = drawing_to_dict(session, drawing, files=files)
        for item, source, target in planned_moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
            moves.append((source, target))
            item.storage_path = str(target.relative_to(PROJECT_DIR))
        now = network_beijing_now()
        for item in removed:
            item.deleted_at = item.voided_at = now
            item.status = "已作废"
            item.is_current = False
        for item in previous:
            if activating:
                item.status = "已生效"
                item.effective_at = now
                item.voided_at = None
                item.is_current = True
            elif drawing.status == "待生效":
                item.is_current = True
        drawing.current_revision = payload.restore_revision
        drawing.updated_by = clean_text(payload.operator) or "PMC"
        drawing.updated_at = now
        session.flush()
        action = "降版并删除新版" if activating else "撤回新版"
        record_drawing_audit(session, drawing, action, payload.operator, before)
        session.commit()
    except Exception as exc:
        try:
            for source, target in reversed(moves):
                target.rename(source)
        finally:
            session.rollback()
        if isinstance(exc, OSError):
            raise HTTPException(status_code=409, detail=f"未执行降版，请检查文件是否被占用：{exc}") from exc
        raise
    return drawing_to_dict(session, drawing)


@app.post("/api/drawings/{drawing_no}/bind-material")
def bind_drawing_material(drawing_no: str, payload: DrawingMaterialLinkRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    material_code = clean_text(payload.material_code)
    material = session.scalar(select(Material).where(Material.code == material_code))
    if material is None:
        raise HTTPException(status_code=404, detail="物料主数据中未找到该物料编码")
    current_drawing = session.scalar(select(DrawingMaterialLink).where(DrawingMaterialLink.material_code == material_code))
    current_link = session.scalar(select(DrawingMaterialLink).where(DrawingMaterialLink.drawing_id == drawing.id))
    if current_drawing and current_drawing.drawing_id != drawing.id:
        raise HTTPException(status_code=409, detail="该物料已绑定其它图号")
    if current_link and current_link.material_code != material_code:
        raise HTTPException(status_code=409, detail="该图号已绑定其它物料")
    if not current_link:
        session.add(DrawingMaterialLink(drawing_id=drawing.id, material_code=material_code, linked_by=clean_text(payload.operator) or "PMC"))
    material.drawing_no = drawing.drawing_no
    record_drawing_audit(session, drawing, "绑定物料", payload.operator)
    session.flush()
    move_drawing_files(session, drawing, status=drawing.status)
    session.commit()
    return drawing_to_dict(session, drawing)


@app.delete("/api/drawings/{drawing_no}")
def delete_drawing(drawing_no: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    drawing.updated_by = "PMC"
    transition_drawing_revision(session, drawing, status="已作废")
    record_drawing_audit(session, drawing, "作废", "PMC")
    session.commit()
    return {"ok": True}


@app.post("/api/drawings/{drawing_no}/restore")
def restore_drawing(drawing_no: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no, include_deleted=True)
    drawing.deleted_at = None
    transition_drawing_revision(session, drawing, status="待生效")
    record_drawing_audit(session, drawing, "回收站还原", "PMC")
    session.commit()
    return drawing_to_dict(session, drawing)


def drawing_zip_response(drawings: list[Drawing], *, include_history: bool, pdf_only: bool = False) -> FileResponse:
    DRAWING_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    label = "PDF图纸" if pdf_only else "全部图纸"
    download_name = f"{label}-{network_beijing_now().strftime('%Y%m%d-%H%M')}.zip"
    archive = DRAWING_EXPORT_DIR / f"{uuid.uuid4().hex}.zip"
    selected = []
    for drawing in drawings:
        for item in drawing._export_files:
            if (not include_history and not item.is_current) or (pdf_only and item.file_type != "pdf"):
                continue
            source = PROJECT_DIR / item.storage_path
            if not source.is_file():
                raise HTTPException(status_code=409, detail=f"图纸文件缺失，已停止打包：{item.original_filename}")
            if item.file_type == "pdf":
                source = released_pdf(source, PROJECT_DIR / "data")
            selected.append((drawing, item, source))
    if not selected:
        raise HTTPException(status_code=400, detail="选中的图纸没有可打包的 PDF 文件" if pdf_only else "选中的图纸没有可打包的文件")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for drawing, item, source in selected:
            arcname = f"{safe_drawing_filename(drawing.drawing_no)}/{safe_drawing_filename(item.revision)}/{safe_drawing_filename(item.original_filename)}"
            bundle.write(source, arcname)
    response = FileResponse(archive, media_type="application/zip", filename="drawings.zip")
    response.headers["Content-Disposition"] = f"attachment; filename=drawings.zip; filename*=UTF-8''{quote(download_name, safe='')}"
    return response


@app.post("/api/drawings/batch", response_model=None)
def batch_drawings(payload: DrawingBatchRequest, session: Session = Depends(get_session)) -> FileResponse | dict[str, Any]:
    drawing_keys = list(dict.fromkeys(drawing_no_key(value) for value in payload.drawing_nos if drawing_no_key(value)))
    if not drawing_keys:
        raise HTTPException(status_code=400, detail="请先选择图纸")
    stmt = select(Drawing).where(
        Drawing.drawing_no_key.in_(drawing_keys),
        Drawing.deleted_at.is_(None),
    )
    preparations: dict[str, DrawingApprovalPreparation | DrawingFileIntegrityError | DrawingPdfFontError] = {}
    if payload.action == "effective":
        try:
            drawings = session.scalars(stmt).all()
            if len(drawings) != len(drawing_keys):
                raise HTTPException(status_code=404, detail="部分图纸不存在或已移入回收站")
            for drawing in drawings:
                try:
                    preparations[drawing.drawing_no_key] = prepare_drawing_approval(session, drawing)
                except (DrawingFileIntegrityError, DrawingPdfFontError) as exc:
                    preparations[drawing.drawing_no_key] = exc
        finally:
            session.rollback()
    if payload.action in {"effective", "void"}:
        session.execute(text("BEGIN IMMEDIATE"))
    drawings = session.scalars(stmt).all()
    if len(drawings) != len(drawing_keys):
        if payload.action == "effective":
            session.rollback()
        raise HTTPException(status_code=404, detail="部分图纸不存在或已移入回收站")
    if payload.action in {"effective", "void"}:
        target_status = "已生效" if payload.action == "effective" else "已作废"
        action_name = "批量生效" if payload.action == "effective" else "批量作废"
        original_paths = [(item, item.storage_path) for item in session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id.in_([drawing.id for drawing in drawings]), DrawingFile.deleted_at.is_(None),
        )).all()]
        failed = []
        replaced: list[tuple[DrawingFile, Path]] = []
        try:
            for drawing in drawings:
                before = drawing_to_dict(session, drawing)
                try:
                    prepared = preparations.get(drawing.drawing_no_key)
                    if isinstance(prepared, (DrawingFileIntegrityError, DrawingPdfFontError)):
                        raise prepared
                    transition_drawing_revision(session, drawing, status=target_status, replaced=replaced, prepared=prepared)
                except DrawingFileIntegrityError as exc:
                    if len(drawings) == 1:
                        raise
                    failed.append({"drawing_no": drawing.drawing_no, "detail": exc.detail})
                    continue
                except DrawingPdfFontError as exc:
                    failed.append({"drawing_no": drawing.drawing_no, "detail": str(exc)})
                    continue
                drawing.updated_by = clean_text(payload.operator) or "PMC"
                record_drawing_audit(session, drawing, action_name, payload.operator, before)
            session.commit()
        except Exception:
            rollback_drawing_transition(session, original_paths, replaced)
            raise
        count = len(drawings) - len(failed)
        return {"ok": count > 0, "count": count, "status": target_status, "failed": failed}
    for drawing in drawings:
        drawing._export_files = session.scalars(select(DrawingFile).where(
            DrawingFile.drawing_id == drawing.id,
            DrawingFile.deleted_at.is_(None),
            DrawingFile.revision == drawing.current_revision,
        ).order_by(DrawingFile.revision, DrawingFile.file_type, DrawingFile.id)).all()
    return drawing_zip_response(drawings, include_history=True, pdf_only=payload.action == "download")


@app.get("/api/public/drawings")
def list_public_drawings(query: str = "", category: str = "", compact: bool = False, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    rows = [public_drawing_dict(row) for row in list_drawing_rows(session, query=query, category=category, public=True)]
    if compact:
        for row in rows:
            files = row.pop("files")
            row["file_count"] = len(files)
            row["has_pdf"] = any(item["file_type"] == "pdf" for item in files)
    return rows


@app.post("/api/public/drawings/download")
def download_public_drawings(payload: DrawingDownloadRequest, session: Session = Depends(get_session)) -> FileResponse:
    keys = list(dict.fromkeys(drawing_no_key(value) for value in payload.drawing_nos if drawing_no_key(value)))
    if not keys:
        raise HTTPException(status_code=400, detail="请先选择图纸")
    drawings = session.scalars(select(Drawing).where(
        Drawing.drawing_no_key.in_(keys), Drawing.deleted_at.is_(None), Drawing.status == "已生效",
    )).all()
    if len(drawings) != len(keys):
        raise HTTPException(status_code=404, detail="部分图纸尚未生效、已作废或已删除，请刷新后重新选择")
    files = session.scalars(select(DrawingFile).where(
        DrawingFile.drawing_id.in_([drawing.id for drawing in drawings]),
        DrawingFile.deleted_at.is_(None), DrawingFile.is_current.is_(True),
        DrawingFile.status == "已生效",
    )).all()
    current_files: dict[tuple[int, str], DrawingFile] = {}
    for item in files:
        key = (item.drawing_id, item.file_type)
        previous = current_files.get(key)
        if previous is None or (numeric_drawing_revision(item.revision), item.id) > (numeric_drawing_revision(previous.revision), previous.id):
            current_files[key] = item
    files_by_drawing: dict[int, list[DrawingFile]] = defaultdict(list)
    for item in current_files.values():
        if not (PROJECT_DIR / item.storage_path).is_file():
            raise HTTPException(status_code=409, detail="部分图纸文件缺失，已停止打包，请联系管理员检查")
        files_by_drawing[item.drawing_id].append(item)
    for drawing in drawings:
        if not files_by_drawing[drawing.id]:
            raise HTTPException(status_code=409, detail=f"图纸 {drawing.drawing_no} 没有可下载的当前文件")
        drawing._export_files = files_by_drawing[drawing.id]
    return drawing_zip_response(drawings, include_history=False)


def public_drawing_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Public clients must use status-checked file routes, never admin routes."""
    row["files"] = [item for item in row["files"] if item["status"] == "已生效" and item["is_current"]]
    row["current_revision"] = row["effective_revision"]
    row.pop("pending_revision", None)
    row.pop("revision_rollback", None)
    for item in row["files"]:
        for key in ("preview_url", "download_url"):
            item[key] = item[key].replace("/api/drawings/", "/api/public/drawings/", 1)
    return row


@app.get("/drawing-share")
def drawing_share_page() -> FileResponse:
    return no_cache_html("drawing_share.html")


@app.get("/api/public/drawings/{drawing_no:path}/files/{file_id}/download")
def download_public_drawing_file(drawing_no: str, file_id: int, session: Session = Depends(get_session)) -> FileResponse:
    drawing = find_drawing(session, drawing_no)
    if drawing.status != "已生效":
        raise HTTPException(status_code=404, detail="图纸尚未生效或已作废")
    ensure_public_drawing_file(session, drawing, file_id)
    return drawing_file_response(drawing_no, file_id, preview=False, session=session)


@app.get("/api/public/drawings/{drawing_no:path}/files/{file_id}/preview")
def preview_public_drawing_file(drawing_no: str, file_id: int, session: Session = Depends(get_session)) -> FileResponse:
    drawing = find_drawing(session, drawing_no)
    if drawing.status != "已生效":
        raise HTTPException(status_code=404, detail="图纸尚未生效")
    ensure_public_drawing_file(session, drawing, file_id)
    return drawing_file_response(drawing_no, file_id, preview=True, session=session, compatible=True)


@app.get("/api/public/drawings/{drawing_no:path}/preview")
def preview_public_drawing(drawing_no: str, session: Session = Depends(get_session)) -> FileResponse:
    drawing = find_drawing(session, drawing_no)
    if drawing.status != "已生效":
        raise HTTPException(status_code=404, detail="图纸尚未生效")
    file_item = session.scalar(select(DrawingFile).where(
        DrawingFile.drawing_id == drawing.id,
        DrawingFile.file_type == "pdf",
        DrawingFile.is_current.is_(True),
        DrawingFile.status == "已生效",
        DrawingFile.deleted_at.is_(None),
    ).order_by(DrawingFile.id.desc()))
    if file_item is None:
        raise HTTPException(status_code=404, detail="该图号没有可预览的 PDF 图纸")
    return drawing_file_response(drawing_no, file_item.id, preview=True, session=session, compatible=True)


@app.get("/api/public/drawings/{drawing_no:path}")
def get_public_drawing(drawing_no: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    drawing = find_drawing(session, drawing_no)
    if drawing.status != "已生效":
        raise HTTPException(status_code=404, detail="图纸尚未生效")
    return public_drawing_dict(drawing_to_dict(session, drawing))


def ensure_public_drawing_file(session: Session, drawing: Drawing, file_id: int) -> None:
    item = session.scalar(select(DrawingFile).where(
        DrawingFile.id == file_id, DrawingFile.drawing_id == drawing.id,
        DrawingFile.deleted_at.is_(None), DrawingFile.status == "已生效", DrawingFile.is_current.is_(True),
    ))
    if item is None:
        raise HTTPException(status_code=404, detail="图纸版本尚未生效或已作废")


@app.get("/")
def index(request: Request) -> FileResponse:
    if request_share_readonly(request):
        return no_cache_html("material_share.html")
    return no_cache_html("platform.html")


@app.get("/material-share")
def material_share_page() -> FileResponse:
    return no_cache_html("material_share.html")


@app.get("/material-workbench")
def material_workbench_page() -> RedirectResponse:
    return RedirectResponse(url="/material", status_code=302)


@app.get("/material")
def material_page() -> FileResponse:
    return no_cache_html("index.html")


@app.get("/bom")
def bom_page() -> FileResponse:
    return no_cache_html("bom.html")


@app.get("/mrp")
def mrp_page() -> Response:
    return no_cache_html("mrp.html")


@app.get("/production-orders")
def production_orders_page() -> FileResponse:
    return no_cache_html("production_orders.html")


@app.get("/production-share")
def production_share_page() -> Response:
    html = (STATIC_DIR / "production_orders.html").read_text(encoding="utf-8")
    html = html.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-production-public="true">', 1)
    html = html.replace("<title>生产工单</title>", "<title>生产工单查询</title>", 1)
    # Reuse the report views but never load data-source or transfer administration.
    html = "\n".join(line for line in html.splitlines() if not any(
        f'<script src="/static/{script}' in line for script in ("data_sources.js", "production_transfers.js")
    ))
    return Response(fingerprint_html(html, STATIC_DIR), media_type="text/html; charset=utf-8", headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache",
    })


@app.get("/admin")
def admin_page() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "admin.html",
        media_type="text/html; charset=utf-8",
    )


@app.get("/classification-review")
def classification_review_page() -> RedirectResponse:
    return RedirectResponse(url="/material#classification-review", status_code=302)


@app.get("/material-management")
def material_management_page() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "material_management.html",
        media_type="text/html; charset=utf-8",
    )


@app.get("/purchase-requisition")
def purchase_requisition_page() -> RedirectResponse:
    return RedirectResponse(url="/material-requisition#downstream-purchase", status_code=302)


@app.get("/demand-approval")
def demand_approval_page() -> RedirectResponse:
    return RedirectResponse(url="/material-requisition", status_code=302)


@app.get("/material-requisition")
def material_requisition_page() -> FileResponse:
    return no_cache_html("demand_approval.html")




@app.get("/stale-materials")
def stale_materials_page() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "stale_materials.html",
        media_type="text/html; charset=utf-8",
    )


@app.get("/aging-analysis")
def aging_analysis_page() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "stale_materials.html",
        media_type="text/html; charset=utf-8",
    )


@app.get("/codex-transfer")
def codex_transfer_page() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "codex_transfer.html",
        media_type="text/html; charset=utf-8",
    )


@app.get("/auxiliary")
def auxiliary_page() -> RedirectResponse:
    return RedirectResponse(url="/material-management", status_code=307)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/templates/batch-import")
def batch_import_template() -> FileResponse:
    if not TEMPLATE_PATH.exists():
        raise HTTPException(status_code=404, detail="模板文件不存在")
    return FileResponse(
        TEMPLATE_PATH,
        filename="物料批量导入模板.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/api/health")
def health(session: Session = Depends(get_session)) -> dict[str, Any]:
    return {
        "status": "ok",
        "materials": session.scalar(select(func.count()).select_from(Material)),
        "categories": session.scalar(select(func.count()).select_from(MaterialCategory)),
    }


@app.get("/api/system-time")
def system_time(force_sync: bool = False) -> dict[str, object]:
    return refresh_network_time_offset(force=force_sync) if force_sync else network_time_status()


@app.post("/api/rebuild")
def rebuild(session: Session = Depends(get_session)) -> dict[str, Any]:
    batch = rebuild_database(session)
    result = import_batch_to_dict(batch)
    result["dependency_sync"] = synchronize_all_material_dependencies(session)
    result["drawing_relinked"] = sync_drawing_material_links(session)
    session.commit()
    return result


material_summary_cache = MaterialSummaryCache(DB_PATH)


@app.get("/api/summary")
def summary(material_attr: str = "", session: Session = Depends(get_session)) -> dict[str, Any]:
    if session.get_bind() is engine and not session.in_transaction():
        return material_summary_cache.get(clean_text(material_attr), lambda: uncached_material_summary(session, material_attr))
    return uncached_material_summary(session, material_attr)


def uncached_material_summary(session: Session, material_attr: str) -> dict[str, Any]:
    scoped_categories, scoped_prefixes, _, _ = scoped_category_dicts(session, material_attr)
    material_count = session.scalar(with_material_attr(select(func.count()).select_from(Material), material_attr)) or 0
    category_count = len(scoped_categories)
    latest_batch = session.scalar(select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(1))
    duplicate_names = duplicate_count(session, Material.normalized_name, material_attr)
    duplicate_specs = duplicate_count(session, Material.normalized_spec, material_attr)
    duplicate_identity = duplicate_identity_count(session, material_attr)
    disabled_materials = session.scalar(
        with_material_attr(
            select(func.count()).select_from(Material).where(Material.material_status == "已禁用"),
            material_attr,
        )
    ) or 0
    pending_materials = session.scalar(
        with_material_attr(
            select(func.count()).select_from(Material).where(Material.review_status == "待维护"),
            material_attr,
        )
    ) or 0
    marked_materials = session.scalar(
        with_material_attr(
            select(func.count()).select_from(Material).where(Material.review_status == "已标记"),
            material_attr,
        )
    ) or 0
    top_categories = sorted(
        scoped_categories,
        key=lambda item: int(item.get("material_count") or 0),
        reverse=True,
    )[:10]
    scoped_category_ids = {item["id"] for item in scoped_categories if item.get("id")}
    used_up = 0
    if scoped_category_ids:
        used_up = session.scalar(
            select(func.count())
            .select_from(MaterialCategory)
            .where(
                MaterialCategory.next_category_code == USED_UP_TEXT,
                MaterialCategory.id.in_(scoped_category_ids),
            )
        ) or 0
    return {
        "material_count": material_count,
        "category_count": category_count,
        "duplicate_name_groups": duplicate_names,
        "duplicate_spec_groups": duplicate_specs,
        "duplicate_identity_groups": duplicate_identity,
        "used_up_category_slots": used_up,
        "disabled_materials": disabled_materials,
        "pending_materials": pending_materials,
        "marked_materials": marked_materials,
        "latest_import": import_batch_to_dict(latest_batch) if latest_batch is not None else None,
        "top_categories": top_categories,
    }


def build_category_tree(categories: list[dict[str, Any]], max_depth: int | None = None) -> list[dict[str, Any]]:
    nodes = {
        item["prefix"]: item
        | {
            "children": [],
            "has_children": False,
            "subtree_material_count": int(item.get("material_count") or 0),
        }
        for item in categories
    }
    roots: list[dict[str, Any]] = []
    for item in sorted(categories, key=lambda category: category["prefix"]):
        node = nodes[item["prefix"]]
        parent = item.get("parent_prefix")
        if parent and parent in nodes:
            nodes[parent]["children"].append(node)
        else:
            roots.append(node)

    def annotate(node: dict[str, Any]) -> int:
        child_total = sum(annotate(child) for child in node["children"])
        node["has_children"] = bool(node["children"])
        node["subtree_material_count"] = int(node.get("material_count") or 0) + child_total
        return node["subtree_material_count"]

    for root in roots:
        annotate(root)

    if max_depth is None:
        return roots
    depth_limit = max(0, max_depth)

    def trim(node: dict[str, Any], depth: int) -> dict[str, Any]:
        result = {key: value for key, value in node.items() if key != "children"}
        result["children"] = [trim(child, depth + 1) for child in node["children"]] if depth < depth_limit else []
        return result

    return [trim(root, 0) for root in roots]


def compact_category_node(node: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "prefix",
        "name",
        "full_name",
        "parent_prefix",
        "level",
        "material_count",
        "disabled_material_count",
        "pending_material_count",
        "marked_material_count",
        "subtree_material_count",
        "has_children",
    )
    return {key: node.get(key) for key in keys}


@app.get("/api/tree")
def category_tree(
    material_attr: str = "",
    max_depth: int | None = None,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    categories, prefixes, _, _ = scoped_category_dicts(session, material_attr)
    if prefixes is not None and not prefixes:
        return []
    return build_category_tree(categories, max_depth)


@app.get("/api/category-children")
def category_children(
    parent_prefix: str = "",
    material_attr: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    # The tree requests one level at a time. For the normal unscoped case,
    # query only that level instead of rebuilding the complete hierarchy.
    if not clean_text(material_attr):
        parent = clean_text(parent_prefix)
        parent_condition = or_(MaterialCategory.parent_prefix == parent, MaterialCategory.parent_prefix.is_(None)) if not parent else MaterialCategory.parent_prefix == parent
        stmt = select(MaterialCategory).where(parent_condition)
        categories = list(session.scalars(stmt.order_by(MaterialCategory.prefix)).all())
        if categories:
            prefixes = [row.prefix for row in categories]
            counts = dict(session.execute(
                select(Material.category_prefix, func.count()).where(Material.category_prefix.in_(prefixes)).group_by(Material.category_prefix)
            ).all())
            child_counts = dict(session.execute(
                select(MaterialCategory.parent_prefix, func.count()).where(MaterialCategory.parent_prefix.in_(prefixes)).group_by(MaterialCategory.parent_prefix)
            ).all())
            return [compact_category_node({
                **category_to_dict(row),
                "material_count": int(counts.get(row.prefix, row.material_count or 0) or 0),
                "has_children": bool(child_counts.get(row.prefix, row.child_count or 0)),
            }) for row in categories]
    categories, prefixes, _, _ = scoped_category_dicts(session, material_attr)
    if prefixes is not None and not prefixes:
        return []
    roots = build_category_tree(categories)
    parent = clean_text(parent_prefix)
    if not parent:
        return [compact_category_node(node) for node in roots]

    stack = list(roots)
    while stack:
        node = stack.pop()
        if node["prefix"] == parent:
            return [compact_category_node(child) for child in node["children"]]
        stack.extend(node["children"])
    return []


@app.get("/api/category-options")
def category_options(
    query: str = "",
    limit: int = 2000,
    material_attr: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, str]]:
    categories, prefixes, _, _ = scoped_category_dicts(session, material_attr)
    if prefixes is not None and not prefixes:
        return []
    text = clean_text(query).casefold()
    rows = sorted(categories, key=lambda item: item["prefix"])
    if text:
        rows = [
            item
            for item in rows
            if text in clean_text(item.get("prefix")).casefold()
            or text in clean_text(item.get("name")).casefold()
            or text in clean_text(item.get("full_name")).casefold()
        ]
    return [
        {
            "prefix": clean_text(item.get("prefix")),
            "name": clean_text(item.get("name")),
            "full_name": clean_text(item.get("full_name")),
        }
        for item in rows[: max(1, min(limit, 5000))]
    ]


@app.get("/api/categories")
def list_categories(query: str = "", limit: int = 200, material_attr: str = "", session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    query_text = query.strip()
    scoped_categories, scoped_prefixes, _, _ = scoped_category_dicts(session, material_attr)
    if scoped_prefixes is not None:
        scoped = scoped_categories
        text = query_text.lower()
        if text:
            scoped = [
                item
                for item in scoped
                if (item["prefix"].lower().find(text) != -1)
                or (item["name"] or "").lower().find(text) != -1
                or (item["full_name"] or "").lower().find(text) != -1
            ]
        scoped = sorted(scoped, key=lambda item: item["prefix"])[: max(1, min(limit, 1000))]
        return scoped
    stmt = select(MaterialCategory)
    if query_text:
        text = f"%{query_text}%"
        stmt = stmt.where(
            or_(
                MaterialCategory.prefix.like(text),
                MaterialCategory.name.like(text),
                MaterialCategory.full_name.like(text),
            )
        )
    stmt = stmt.order_by(MaterialCategory.prefix).limit(max(1, min(limit, 1000)))
    return [category_to_dict(item) for item in session.scalars(stmt).all()]


@app.get("/api/materials")
def list_materials(
    query: str = "",
    limit: int = 200,
    compact: bool = False,
    material_attr: str = "",
    category_prefix: str = "",
    status: str = "",
    page: int | None = None, page_size: int = 50, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]] | dict[str, Any]:
    stmt = select(Material)
    text = f"%{query.strip()}%"
    if query.strip():
        stmt = stmt.where(
            or_(
                Material.code.like(text),
                Material.name.like(text),
                Material.spec.like(text),
                Material.brand.like(text),
                Material.brand_en.like(text),
                Material.product_name.like(text),
                Material.product_desc.like(text),
                Material.product_desc_en.like(text),
                Material.full_name.like(text),
            )
        )
    if material_attr.strip():
        stmt = stmt.where(Material.material_attr == clean_text(material_attr))
    if category_prefix.strip():
        stmt = stmt.where(Material.category_prefix == clean_text(category_prefix))
    if status.strip():
        stmt = stmt.where(Material.material_status == clean_text(status))
    stmt = stmt.order_by(Material.code)
    if page is not None and not (column_filters or sort_field or option_column):
        total = int(session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
        current, size, pages = normalize_pagination(total, page, page_size, 200)
        materials = list(session.scalars(stmt.offset((current - 1) * size).limit(size)).all())
        rows = materials_with_condition(session, materials)
        return {"rows": compact_share_material_rows(rows) if compact else rows,
            "total": total, "page": current, "page_size": size, "pages": pages}
    if page is not None or option_column:
        try:
            result = query_material_table(
                session, stmt, column_filters=column_filters, sort_field=sort_field,
                sort_direction=sort_direction, option_column=option_column, page=page, page_size=page_size,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result is not None:
            if not option_column:
                rows = materials_with_condition(session, result["rows"])
                result["rows"] = compact_share_material_rows(rows) if compact else rows
            return result
        all_materials = list(session.scalars(stmt).all())
        payloads = [material_to_dict(material) for material in all_materials]
        allowed = {column.name for column in Material.__table__.columns} | {"material_condition", "review_status"}
        try:
            filters = parse_column_filters(column_filters, allowed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "material_condition" in filters or option_column == "material_condition" or sort_field == "material_condition":
            conditions = material_condition_index(session, [material.code for material in all_materials])
            for row in payloads:
                condition = conditions.get(row["code"], {})
                stock = clean_text(condition.get("stock_qty", row.get("stock_qty"))) or "0"
                lines = [f"库存 {stock}"]
                for key, label in (("in_transit_qty", "在途"), ("pending_inbound_qty", "待入库")):
                    value = clean_text(condition.get(key, row.get(key))) or "0"
                    if management_quantity(value) > 0:
                        lines.append(f"{label} {value}")
                row["material_condition"] = " ".join(lines)
        result = filtered_table_page(payloads, allowed=allowed, column_filters=column_filters,
            sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
            page=page or 1, page_size=page_size, max_page_size=200)
        if option_column:
            return result
        by_code = {material.code: material for material in all_materials}
        rows = materials_with_condition(session, [by_code[row["code"]] for row in result["rows"]])
        result["rows"] = compact_share_material_rows(rows) if compact else rows
        return result
    stmt = stmt.limit(max(1, min(limit, 1000)))
    materials = list(session.scalars(stmt).all())
    rows = materials_with_condition(session, materials)
    if not compact:
        return rows
    return compact_share_material_rows(rows)


def material_name_suggestion_rows(
    session: Session,
    category_prefix: str,
    limit: int = 8,
) -> list[dict[str, Any]]:
    prefix = clean_text(category_prefix)
    if not prefix:
        return []
    safe_limit = max(1, min(int(limit or 8), 30))
    name_value = func.trim(Material.name)
    rows = session.execute(
        select(name_value.label("name"), func.count(Material.id).label("count"))
        .where(
            Material.category_prefix == prefix,
            Material.material_status.not_in(INACTIVE_MATERIAL_STATUSES),
            name_value != "",
            name_value != "无",
        )
        .group_by(name_value)
        .order_by(func.count(Material.id).desc(), name_value.asc())
        .limit(safe_limit)
    ).all()
    return [
        {"name": clean_text(name), "count": int(count or 0)}
        for name, count in rows
        if clean_text(name)
    ]


@app.get("/api/materials/name-suggestions")
def material_name_suggestions(
    category_prefix: str = "",
    limit: int = 8,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    return material_name_suggestion_rows(session, category_prefix, limit)


@app.post("/api/materials/lookup")
def lookup_materials_by_codes(
    payload: MaterialCodeLookupRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    normalized_codes = list(dict.fromkeys(
        code
        for raw_code in payload.codes
        if (code := normalize_material_lookup_code(raw_code))
    ))
    material_by_code = load_material_master_map(session, normalized_codes)
    items = [
        material_to_dict(material_by_code[code])
        for code in normalized_codes
        if code in material_by_code
    ]
    if payload.include_condition:
        enrich_demand_material_conditions(session, items, code_field="code")
    return {
        "requested": len(normalized_codes),
        "matched": len(items),
        "items": items,
        "missing_codes": [code for code in normalized_codes if code not in material_by_code],
    }


@app.post("/api/materials/lookup-by-spec")
def lookup_materials_by_spec(
    payload: MaterialSpecLookupRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    spec = clean_text(payload.spec)
    if not spec:
        raise HTTPException(status_code=400, detail="请填写规格型号")
    duplicates = material_duplicates(session, MaterialSuggestRequest(spec=spec))
    exact = duplicates.get("spec") or []
    formatted = duplicates.get("spec_format") or []
    items = exact or formatted
    match_type = "exact" if exact else "format" if formatted else "none"
    if len(items) > 1:
        match_type = "multiple"
    return {
        "spec": spec,
        "matched": len(items),
        "match_type": match_type,
        "items": items,
    }


class DemandSpecCheckRequest(BaseModel):
    specs: list[str] = Field(max_length=200)


@app.post("/api/public/demand-spec-check")
def check_public_demand_specs(payload: DemandSpecCheckRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    if any(len(spec) > 500 for spec in payload.specs):
        raise HTTPException(status_code=400, detail="规格型号最长 500 个字符")
    specs = list(enumerate(payload.specs, 1))
    return {"batch": duplicate_spec_groups(specs), "existing": existing_spec_conflicts(session, specs)}


@app.get("/api/materials/auxiliary")
def list_auxiliary_materials(query: str = "", limit: int = 200, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    return list_materials(
        query=query,
        limit=limit,
        material_attr="辅料",
        session=session,
    )


ZERO_QUANTITY_TEXTS = ("", "0", "0.0", "0.00", "0.000", "0.0000")
AGING_COMPLETED_KEYWORDS = ("处理完成", "已处理", "已完成")


def quantity_nonzero_condition(field_name: str):
    return getattr(Material, field_name).notin_(ZERO_QUANTITY_TEXTS)


def stale_quantity_condition():
    return or_(quantity_nonzero_condition("stale_qty"), quantity_nonzero_condition("stale_value"))


def aging_completed_condition():
    return or_(*(Material.aging_action_plan.like(f"%{keyword}%") for keyword in AGING_COMPLETED_KEYWORDS))


def active_stale_condition():
    return and_(stale_quantity_condition(), ~aging_completed_condition())


def aging_action_completed(value: object) -> bool:
    text = clean_text(value)
    return any(keyword in text for keyword in AGING_COMPLETED_KEYWORDS)


def apply_material_management_mark(material: Material, value: object) -> None:
    mark = clean_text(value)
    if mark == "辅料":
        material.is_auxiliary = "是"
        material.management_mark = ""
        return
    material.management_mark = mark


def normalize_material_management_auxiliary_marks(session: Session) -> int:
    rows = session.scalars(select(Material).where(Material.management_mark == "辅料")).all()
    for material in rows:
        apply_material_management_mark(material, "辅料")
    if rows:
        session.commit()
    return len(rows)


def parse_material_management_column_filters(value: str = "") -> dict[str, list[str]]:
    if not clean_text(value):
        return {}
    try:
        raw = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="表头筛选条件格式错误") from exc
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="表头筛选条件格式错误")
    filters: dict[str, list[str]] = {}
    for field, values in raw.items():
        if field not in MATERIAL_MANAGEMENT_TABLE_COLUMNS:
            raise HTTPException(status_code=400, detail=f"不支持筛选列：{field}")
        if not isinstance(values, list):
            raise HTTPException(status_code=400, detail=f"筛选列 {field} 的选项格式错误")
        filters[field] = list(dict.fromkeys(clean_text(item) for item in values))
    return filters


def material_management_column_value(material: Material, field: str) -> str:
    if field not in MATERIAL_MANAGEMENT_TABLE_COLUMNS:
        raise HTTPException(status_code=400, detail=f"不支持的物料管理列：{field}")
    if field == "management_status_text":
        return "、".join(material_management_statuses(material))
    if field == "management_remark":
        return material_management_remark(material)
    value = getattr(material, field, "")
    if field in MATERIAL_MANAGEMENT_NUMERIC_TABLE_COLUMNS:
        number = management_quantity(value)
        return management_quantity_display(number) if number else ""
    return clean_text(value)


def apply_material_management_column_filters(
    rows: list[Material],
    filters: dict[str, list[str]],
) -> list[Material]:
    if not filters:
        return rows
    return [
        material
        for material in rows
        if all(material_management_column_value(material, field) in values for field, values in filters.items())
    ]


def sort_material_management_rows(rows: list[Material], field: str = "", direction: str = "") -> list[Material]:
    field = clean_text(field)
    direction = clean_text(direction).casefold()
    if not field and not direction:
        return rows
    if field not in MATERIAL_MANAGEMENT_TABLE_COLUMNS:
        raise HTTPException(status_code=400, detail=f"不支持排序列：{field}")
    if direction not in {"asc", "desc"}:
        raise HTTPException(status_code=400, detail="排序方向必须为 asc 或 desc")
    populated = [material for material in rows if material_management_column_value(material, field)]
    empty = [material for material in rows if not material_management_column_value(material, field)]
    if field in MATERIAL_MANAGEMENT_NUMERIC_TABLE_COLUMNS:
        key = lambda material: management_quantity(getattr(material, field, ""))
    else:
        key = lambda material: material_management_column_value(material, field).casefold()
    populated.sort(key=key, reverse=direction == "desc")
    return populated + empty


def material_management_filtered_rows(
    session: Session,
    query: str = "",
    status: str = "",
    auxiliary: str = "",
    marked: str = "",
) -> list[Material]:
    stmt = select(Material)
    text = f"%{query.strip()}%"
    if query.strip():
        stmt = stmt.where(
            or_(
                Material.code.like(text),
                Material.name.like(text),
                Material.spec.like(text),
                Material.brand.like(text),
                Material.brand_en.like(text),
                Material.product_name.like(text),
                Material.product_desc.like(text),
                Material.product_desc_en.like(text),
                Material.full_name.like(text),
            )
        )
    status = clean_text(status)
    auxiliary = clean_text(auxiliary)
    marked = clean_text(marked)
    if status in MATERIAL_MANAGEMENT_STATUS_FIELDS:
        stmt = stmt.where(quantity_nonzero_condition(MATERIAL_MANAGEMENT_STATUS_FIELDS[status]))
    if status == "低于安全库存":
        stmt = stmt.where(quantity_nonzero_condition("safety_stock_qty"))
    if status == "呆滞物料":
        stmt = stmt.where(active_stale_condition())
    if auxiliary:
        stmt = stmt.where(Material.is_auxiliary == auxiliary)
    if marked == "是":
        stmt = stmt.where(Material.management_mark != "")
    elif marked == "否":
        stmt = stmt.where(Material.management_mark == "")
    rows = session.scalars(stmt.order_by(Material.code)).all()
    if status == "低于安全库存":
        rows = [row for row in rows if material_below_safety_stock(row)]
    elif status and status not in MATERIAL_MANAGEMENT_STATUS_FIELDS:
        rows = [row for row in rows if status in material_management_statuses(row)]
    return rows


def stale_material_filtered_rows(session: Session, query: str = "") -> list[Material]:
    return aging_analysis_filtered_rows(session, query, status="呆滞物料")


def aging_analysis_base_condition():
    return or_(
        quantity_nonzero_condition("inventory_value"),
        quantity_nonzero_condition("aging_0_180_qty"),
        quantity_nonzero_condition("aging_0_180_value"),
        quantity_nonzero_condition("aging_181_360_qty"),
        quantity_nonzero_condition("aging_181_360_value"),
        quantity_nonzero_condition("aging_361_540_qty"),
        quantity_nonzero_condition("aging_361_540_value"),
        quantity_nonzero_condition("aging_540_plus_qty"),
        quantity_nonzero_condition("aging_540_plus_value"),
        quantity_nonzero_condition("stale_qty"),
        quantity_nonzero_condition("stale_value"),
    )


def aging_analysis_filtered_rows(session: Session, query: str = "", status: str = "") -> list[Material]:
    status = clean_text(status)
    stmt = select(Material).where(aging_analysis_base_condition())
    if status == "呆滞物料":
        stmt = stmt.where(active_stale_condition())
    elif status == "非呆滞":
        stmt = stmt.where(~active_stale_condition())
    text = f"%{query.strip()}%"
    if query.strip():
        stmt = stmt.where(
            or_(
                Material.code.like(text),
                Material.name.like(text),
                Material.spec.like(text),
                Material.brand.like(text),
                Material.full_name.like(text),
                Material.stale_warehouse.like(text),
                Material.aging_action_plan.like(text),
            )
        )
    rows = session.scalars(stmt).all()
    return sorted(
        rows,
        key=lambda row: (
            management_quantity(row.stale_value),
            management_quantity(row.inventory_value),
            management_quantity(row.stale_qty),
        ),
        reverse=True,
    )


@app.get("/api/material-management/summary")
def material_management_summary(session: Session = Depends(get_session)) -> dict[str, Any]:
    total_materials = session.scalar(select(func.count()).select_from(Material)) or 0
    status_counts = {
        label: session.scalar(
            select(func.count()).select_from(Material).where(quantity_nonzero_condition(field))
        )
        or 0
        for label, field in MATERIAL_MANAGEMENT_STATUS_FIELDS.items()
    }
    auxiliary_count = session.scalar(select(func.count()).select_from(Material).where(Material.is_auxiliary == "是")) or 0
    marked_count = session.scalar(select(func.count()).select_from(Material).where(Material.management_mark != "")) or 0
    active_condition = or_(
        *(quantity_nonzero_condition(field) for field in MATERIAL_MANAGEMENT_EDIT_FIELDS),
        Material.is_auxiliary == "是",
        Material.management_mark != "",
        quantity_nonzero_condition("inventory_value"),
        quantity_nonzero_condition("stale_qty"),
        quantity_nonzero_condition("stale_value"),
    )
    active_count = session.scalar(select(func.count()).select_from(Material).where(active_condition)) or 0
    safety_rows = session.execute(
        select(Material.stock_qty, Material.safety_stock_qty).where(quantity_nonzero_condition("safety_stock_qty"))
    ).all()
    below_safety_count = sum(1 for stock_qty, safety_stock_qty in safety_rows if material_below_safety_stock_values(stock_qty, safety_stock_qty))
    stale_count = session.scalar(select(func.count()).select_from(Material).where(active_stale_condition())) or 0
    stale_value_total = sum(
        management_quantity(value)
        for value in session.scalars(
            select(Material.stale_value).where(active_stale_condition())
        ).all()
    )
    inventory_value_total = sum(
        management_quantity(value)
        for value in session.scalars(select(Material.inventory_value).where(quantity_nonzero_condition("inventory_value"))).all()
    )
    return {
        "total_materials": total_materials,
        "active_materials": active_count,
        "status_counts": status_counts,
        "auxiliary_count": auxiliary_count,
        "marked_count": marked_count,
        "below_safety_count": below_safety_count,
        "stale_count": stale_count,
        "stale_value_total": management_quantity_display(stale_value_total),
        "inventory_value_total": management_quantity_display(inventory_value_total),
    }


@app.get("/api/material-management/items")
def material_management_items(
    query: str = "",
    status: str = "",
    auxiliary: str = "",
    marked: str = "",
    column_filters: str = "",
    sort_field: str = "",
    sort_direction: str = "",
    limit: int = 300,
    page: int = 1,
    page_size: int | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    rows = material_management_filtered_rows(session, query, status, auxiliary, marked)
    rows = apply_material_management_column_filters(rows, parse_material_management_column_filters(column_filters))
    rows = sort_material_management_rows(rows, sort_field, sort_direction)
    total = len(rows)
    requested_size = min(limit, 1000) if page_size is None else page_size
    max_size = 1000 if page_size is None else 200
    current, size, pages = normalize_pagination(total, 1 if page_size is None else page, requested_size, max_size)
    start = (current - 1) * size
    limited = rows[start : start + size]
    conditions = material_condition_index(session, [row.code for row in limited])
    row_payloads = []
    for row in limited:
        payload = material_to_dict(row)
        condition = conditions.get(row.code)
        if condition:
            for field in ("stock_qty", "in_transit_qty", "pending_inbound_qty"):
                payload[field] = condition[field]
        row_payloads.append(payload)
    return {
        "total": total,
        "page": current,
        "page_size": size,
        "pages": pages,
        "rows": enrich_material_spec_links(session, row_payloads),
    }


@app.get("/api/material-management/filter-options")
def material_management_filter_options(
    column: str,
    query: str = "",
    status: str = "",
    auxiliary: str = "",
    marked: str = "",
    column_filters: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if column not in MATERIAL_MANAGEMENT_TABLE_COLUMNS:
        raise HTTPException(status_code=400, detail=f"不支持筛选列：{column}")
    filters = parse_material_management_column_filters(column_filters)
    filters.pop(column, None)
    rows = material_management_filtered_rows(session, query, status, auxiliary, marked)
    rows = apply_material_management_column_filters(rows, filters)
    values = sorted(
        {material_management_column_value(material, column) for material in rows},
        key=lambda value: value.casefold(),
    )
    return {"column": column, "values": values, "matched_rows": len(rows)}


@app.put("/api/material-management/items/{code:path}")
def update_material_management_item(
    code: str,
    payload: MaterialManagementUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    before = material_to_dict(material)
    updates = payload.model_dump(exclude_unset=True)
    if "is_auxiliary" in updates and updates["is_auxiliary"] is not None:
        is_auxiliary = clean_text(updates["is_auxiliary"])
        if is_auxiliary not in {"是", "否"}:
            raise HTTPException(status_code=400, detail="辅料标签只能选择“是”或“否”")
        material.is_auxiliary = is_auxiliary
    if "management_mark" in updates and updates["management_mark"] is not None:
        management_mark = clean_text(updates["management_mark"])
        if len(management_mark) > 40:
            raise HTTPException(status_code=400, detail="状态标签不能超过 40 个字符")
        apply_material_management_mark(material, management_mark)
    try:
        for field, label in MATERIAL_MANAGEMENT_EDIT_FIELDS.items():
            if field in updates and updates[field] is not None:
                setattr(material, field, management_quantity_text(updates[field], label))
        if "management_note" in updates and updates["management_note"] is not None:
            material.management_note = clean_text(updates["management_note"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    after = material_to_dict(material)
    if changed_fields(before, after):
        record_modification(
            session,
            item_type="物料管理",
            original_code=material.code,
            before=before,
            after=after,
            source_method="手动修改",
            note="物料管理状态标签/MOQ/安全库存调整",
        )
    session.commit()
    return material_to_dict(material)


@app.get("/api/material-management/export")
def export_material_management(
    query: str = "",
    status: str = "",
    auxiliary: str = "",
    marked: str = "",
    column_filters: str = "",
    sort_field: str = "",
    sort_direction: str = "",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    rows = material_management_filtered_rows(session, query, status, auxiliary, marked)
    rows = apply_material_management_column_filters(rows, parse_material_management_column_filters(column_filters))
    rows = sort_material_management_rows(rows, sort_field, sort_direction)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物料管理数据"
    sheet.append([label for _, label in MATERIAL_MANAGEMENT_EXPORT_COLUMNS])
    for material in rows:
        payload = material_to_dict(material)
        values = []
        for column, _ in MATERIAL_MANAGEMENT_EXPORT_COLUMNS:
            value = payload.get(column, "")
            if isinstance(value, bool):
                value = "是" if value else "否"
            values.append(value)
        sheet.append(values)
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("物料管理数据.xlsx"),
    )


@app.get("/api/aging-analysis")
def aging_analysis(
    query: str = "",
    status: str = "",
    limit: int = 500,
    page: int = 1,
    page_size: int | None = None,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    rows = aging_analysis_filtered_rows(session, query, status)
    if column_filters or sort_field or option_column:
        allowed = {field for field, _label in AGING_ANALYSIS_EXPORT_COLUMNS} | {"code", "name", "spec", "brand", "unit", "stock_qty", "inventory_value", "stale_qty", "stale_value", "stale_age_label", "stale_warehouse", "aging_action_plan"}
        result = filtered_table_page([material_to_dict(row) for row in rows], allowed=allowed,
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page, page_size=page_size or limit, max_page_size=2000)
        if option_column:
            return result
        enrich_material_spec_links(session, result["rows"])
        all_filtered = filtered_table_page([material_to_dict(row) for row in rows], allowed=allowed,
            column_filters=column_filters, page_size=max(len(rows), 1), max_page_size=max(len(rows), 1))["rows"]
        return result | {
            "stale_count": sum(bool(row.get("is_stale_material")) for row in all_filtered),
            "total_stale_qty": management_quantity_display(sum(management_quantity(row.get("stale_qty")) for row in all_filtered)),
            "total_stale_value": management_quantity_display(sum(management_quantity(row.get("stale_value")) for row in all_filtered)),
            "total_inventory_value": management_quantity_display(sum(management_quantity(row.get("inventory_value")) for row in all_filtered)),
        }
    total = len(rows)
    requested_size = min(limit, 2000) if page_size is None else page_size
    max_size = 2000 if page_size is None else 200
    current, size, pages = normalize_pagination(
        total,
        1 if page_size is None else page,
        requested_size,
        max_size,
    )
    start = (current - 1) * size
    limited = rows[start : start + size]
    total_stale_value = sum(management_quantity(row.stale_value) for row in rows)
    total_stale_qty = sum(management_quantity(row.stale_qty) for row in rows)
    total_inventory_value = sum(management_quantity(row.inventory_value) for row in rows)
    stale_count = sum(1 for row in rows if material_is_stale(row))
    return {
        "total": total,
        "page": current,
        "page_size": size,
        "pages": pages,
        "stale_count": stale_count,
        "total_stale_qty": management_quantity_display(total_stale_qty),
        "total_stale_value": management_quantity_display(total_stale_value),
        "total_inventory_value": management_quantity_display(total_inventory_value),
        "rows": enrich_material_spec_links(session, [material_to_dict(row) for row in limited]),
    }


@app.get("/api/stale-materials")
def stale_materials(
    query: str = "",
    limit: int = 500,
    page: int = 1,
    page_size: int | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return aging_analysis(
        query=query,
        status="呆滞物料",
        limit=limit,
        page=page,
        page_size=page_size,
        session=session,
    )


@app.get("/api/aging-analysis/export")
def export_aging_analysis(query: str = "", status: str = "", column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", session: Session = Depends(get_session)) -> StreamingResponse:
    rows = aging_analysis_filtered_rows(session, query, status)
    payloads = filtered_table_page([material_to_dict(row) for row in rows],
        allowed={column.name for column in Material.__table__.columns} | {"stale_age_label", "is_stale_material"},
        column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
        page_size=max(len(rows), 1), max_page_size=max(len(rows), 1))["rows"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "库龄分析"
    sheet.append([label for _, label in AGING_ANALYSIS_EXPORT_COLUMNS])
    for payload in payloads:
        sheet.append([payload.get(column, "") for column, _ in AGING_ANALYSIS_EXPORT_COLUMNS])
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("库龄分析.xlsx"),
    )


@app.get("/api/stale-materials/export")
def export_stale_materials(query: str = "", session: Session = Depends(get_session)) -> StreamingResponse:
    return export_aging_analysis(query=query, status="呆滞物料", session=session)


@app.put("/api/aging-analysis/plan/{code:path}")
def update_aging_action_plan(
    code: str,
    payload: AgingActionPlanRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    before = material_to_dict(material)
    material.aging_action_plan = clean_text(payload.action_plan)
    after = material_to_dict(material)
    if changed_fields(before, after):
        record_modification(
            session,
            item_type="库龄分析",
            original_code=material.code,
            before=before,
            after=after,
            source_method="手动维护",
            note="更新处理方案",
        )
    session.commit()
    return material_to_dict(material)


@app.get("/api/material-management/import-template")
def material_management_import_template() -> StreamingResponse:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物料管理导入模板"
    headers = [
        "物料代码",
        "已请购",
        "在途",
        "待入库",
        "库存",
        "已分配",
        "MOQ",
        "安全库存",
        "辅料标签",
        "标记",
        "备注",
    ]
    sheet.append(headers)
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("物料管理导入模板.xlsx"),
    )


@app.post("/api/material-management/import")
async def import_material_management(session: Session = Depends(get_session)) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.post("/api/material-management/import-transfer/{transfer_id}")
def import_material_management_transfer(transfer_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = codex_transfer_item(transfer_id, module="material_management")
    content = Path(item["converted_path"]).read_bytes()
    return import_material_management_content(content, item.get("name") or item.get("source_name") or transfer_id, session)


def import_material_management_content(content: bytes, filename: str, session: Session) -> dict[str, Any]:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="导入文件无法读取，请检查文件格式") from exc
    sheet = workbook.active
    header_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    header_map: dict[str, int] = {}
    for index, header in enumerate(header_row):
        field = MATERIAL_MANAGEMENT_IMPORT_HEADERS.get(clean_text(header))
        if field:
            header_map[field] = index
    if "code" not in header_map:
        raise HTTPException(status_code=400, detail="导入表必须包含“物料代码”列")

    def cell(row: tuple[Any, ...], field: str) -> Any:
        index = header_map[field]
        return row[index] if index < len(row) else ""

    updated = 0
    unchanged = 0
    skipped = 0
    failed: list[dict[str, Any]] = []
    for row_index, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        if not any(clean_text(value) for value in row):
            skipped += 1
            continue
        code = clean_text(cell(row, "code"))
        if not code:
            failed.append({"row": row_index, "message": "物料代码为空"})
            continue
        material = session.scalar(select(Material).where(Material.code == code))
        if not material:
            failed.append({"row": row_index, "code": code, "message": "物料代码不存在"})
            continue
        updates: dict[str, str] = {}
        try:
            for field, label in MATERIAL_MANAGEMENT_EDIT_FIELDS.items():
                if field in header_map:
                    updates[field] = management_quantity_text(cell(row, field), label)
        except ValueError as exc:
            failed.append({"row": row_index, "code": code, "message": str(exc)})
            continue
        for field in ("is_auxiliary", "management_mark", "management_note"):
            if field in header_map:
                updates[field] = clean_text(cell(row, field))
        before = material_to_dict(material)
        if "is_auxiliary" in updates:
            if updates["is_auxiliary"] not in {"是", "否", ""}:
                failed.append({"row": row_index, "code": code, "message": "辅料标签只能填写“是”或“否”"})
                continue
            if updates["is_auxiliary"]:
                material.is_auxiliary = updates["is_auxiliary"]
        if "management_mark" in updates:
            apply_material_management_mark(material, updates["management_mark"])
        if "management_note" in updates:
            material.management_note = updates["management_note"]
        for field, value in updates.items():
            if field not in {"is_auxiliary", "management_mark", "management_note"}:
                setattr(material, field, value)
        after = material_to_dict(material)
        if changed_fields(before, after):
            record_modification(
                session,
                item_type="物料管理",
                original_code=material.code,
                before=before,
                after=after,
                source_method="表格导入",
                note=filename,
            )
            updated += 1
        else:
            unchanged += 1
    session.commit()
    return {
        "filename": filename,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "failed_count": len(failed),
        "failed": failed[:50],
        "summary": material_management_summary(session),
    }


@app.post("/api/material-management/refresh")
def refresh_material_management(session: Session = Depends(get_session)) -> dict[str, Any]:
    material_result = refresh_material_master_data(session)
    material_result["drawing_relinked"] = sync_drawing_material_links(session)
    session.commit()
    result = refresh_material_management_data(session)
    result["material_master"] = material_result
    result["dependency_sync"] = synchronize_all_material_dependencies(session)
    result["summary"] = material_management_summary(session)
    return result


@app.post("/api/material-master/sync-dependencies")
def sync_material_master_dependencies(session: Session = Depends(get_session)) -> dict[str, Any]:
    return synchronize_all_material_dependencies(session)


@app.post("/api/material-management/mark/{code:path}")
def mark_material_management(code: str, payload: MaterialManagementMarkRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    apply_material_management_mark(material, clean_text(payload.mark) or "已标记")
    note = clean_text(payload.note)
    if note:
        material.management_note = note
    session.commit()
    return material_to_dict(material)


@app.delete("/api/material-management/mark/{code:path}")
def clear_material_management_mark(code: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    material.management_mark = ""
    session.commit()
    return material_to_dict(material)


@app.get("/api/categories/{prefix:path}/materials")
def category_materials(
    prefix: str,
    material_attr: str = "",
    compact: bool = False,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    category = resolve_category(session, prefix)
    if not category:
        raise HTTPException(status_code=404, detail="分类不存在")
    stmt = select(Material).where(Material.category_prefix == category.prefix)
    if clean_text(material_attr):
        stmt = stmt.where(Material.material_attr == clean_text(material_attr))
    materials = list(session.scalars(stmt.order_by(Material.code)).all())
    rows = materials_with_condition(session, materials)
    return {
        "category": category_to_dict(category),
        "materials": compact_share_material_rows(rows) if compact else rows,
        "is_terminal": category.child_count == 0,
    }


@app.get("/api/duplicates")
def duplicate_groups(group_type: str = "name", limit: int = 100, material_attr: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session)) -> list[dict[str, Any]] | dict[str, Any]:
    full_scope = page is not None or bool(option_column)
    rows = build_duplicate_groups(session, group_type, None if full_scope else min(limit, 500), material_attr)
    reviews = {
        item.group_key: item
        for item in session.scalars(select(DuplicateReview).where(DuplicateReview.group_type == group_type)).all()
    }
    out = []
    for row in rows:
        review = reviews.get(row["group_key"])
        row["status"] = review.status if review else "待维护"
        row["note"] = review.note if review else ""
        if full_scope:
            row["materials_text"] = "、".join(" ".join(clean_text(item.get(key)) for key in
                ("code", "name", "spec", "material_status", "review_status")) for item in row["materials"])
        out.append(row)
    if full_scope:
        return filtered_table_page(out, allowed={"label", "count", "status", "materials_text", "note"},
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page or 1, page_size=page_size)
    return out


@app.post("/api/duplicates/review")
def save_duplicate_review(payload: DuplicateReviewRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    group_type = clean_text(payload.group_type)
    group_key = clean_text(payload.group_key)
    if group_type not in {"name", "spec", "identity"} or not group_key:
        raise HTTPException(status_code=400, detail="重复项类型或键值无效")
    review = session.scalar(
        select(DuplicateReview).where(
            DuplicateReview.group_type == group_type,
            DuplicateReview.group_key == group_key,
        )
    )
    if not review:
        review = DuplicateReview(group_type=group_type, group_key=group_key)
        session.add(review)
    review.status = clean_text(payload.status) or "已维护"
    review.note = clean_text(payload.note)
    related_materials = duplicate_group_materials(session, group_type, group_key)
    material_review_status = (
        "正常"
        if review.status in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
        else "已标记"
    )
    review_note = f"重复项维护：{review.status}"
    if review.note:
        review_note = f"{review_note}；{review.note}"
    for material in related_materials:
        material.review_status = material_review_status
        material.review_note = "" if material_review_status == "正常" else review_note
    session.commit()
    recompute_category_rules(session)
    return duplicate_review_to_dict(review) | {"affected_materials": len(related_materials)}


@app.post("/api/materials/review")
def save_material_review(payload: MaterialReviewRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(payload.code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    material.review_status = clean_text(payload.status) or "已标记"
    material.review_note = clean_text(payload.note)
    session.commit()
    recompute_category_rules(session)
    return material_to_dict(material)


@app.delete("/api/materials/review/{code:path}")
def clear_material_review(code: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    material.review_status = "正常"
    material.review_note = ""
    session.commit()
    recompute_material_review_statuses(session)
    recompute_category_rules(session)
    refreshed = session.scalar(select(Material).where(Material.code == material.code))
    return material_to_dict(refreshed or material)


@app.get("/api/metric-details/{metric_type}")
def metric_details(metric_type: str, limit: int = 200, material_attr: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session)) -> dict[str, Any]:
    limit = min(limit, 1000)
    attr = clean_text(material_attr)
    full_scope = page is not None or bool(option_column)

    def result(title: str, kind: str, payload: list[dict[str, Any]]) -> dict[str, Any]:
        if not full_scope:
            return {"title": title, "type": kind, "rows": payload}
        model = MaterialCategory if kind == "categories" else Material
        data = filtered_table_page(payload, allowed=set(model.__table__.columns.keys()), column_filters=column_filters,
            sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
            page=page or 1, page_size=page_size)
        return {"title": title, "type": kind, **data}
    if metric_type == "materials":
        stmt = select(Material).order_by(Material.code)
        stmt = with_material_attr(stmt, attr)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("物料总数", "materials", [material_to_dict(row) for row in rows])
    if metric_type == "categories":
        categories, _, _, _ = scoped_category_dicts(session, attr)
        if attr:
            ordered = sorted(categories, key=lambda item: item["prefix"])
            return result("分类总数", "categories", ordered if full_scope else ordered[:limit])
        stmt = select(MaterialCategory).order_by(MaterialCategory.prefix)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("分类总数", "categories", [category_to_dict(row) for row in rows])
    if metric_type == "used_up":
        prefix_scope = scope_category_prefixes(session, attr)
        stmt = select(MaterialCategory).where(MaterialCategory.next_category_code == USED_UP_TEXT)
        if prefix_scope is not None:
            if prefix_scope:
                stmt = stmt.where(MaterialCategory.prefix.in_(prefix_scope))
            else:
                stmt = stmt.where(False)
        stmt = stmt.order_by(MaterialCategory.prefix)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("已用完分类段", "categories", [category_to_dict(row) for row in rows])
    if metric_type == "disabled":
        stmt = select(Material).where(Material.material_status == "已禁用").order_by(Material.code)
        stmt = with_material_attr(stmt, attr)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("已禁用物料", "materials", [material_to_dict(row) for row in rows])
    if metric_type == "pending":
        stmt = select(Material).where(Material.review_status == "待维护").order_by(Material.code)
        stmt = with_material_attr(stmt, attr)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("待维护物料", "materials", [material_to_dict(row) for row in rows])
    if metric_type == "marked":
        stmt = select(Material).where(Material.review_status == "已标记").order_by(Material.code)
        stmt = with_material_attr(stmt, attr)
        rows = session.scalars(stmt if full_scope else stmt.limit(limit)).all()
        return result("已标记物料", "materials", [material_to_dict(row) for row in rows])
    raise HTTPException(status_code=404, detail="指标不存在")


@app.post("/api/batch/categories")
def batch_create_categories(
    payload: BatchCategoryRequest,
    session: Session = Depends(get_session),
    background_tasks: BackgroundTasks = None,
) -> dict[str, Any]:
    results = []
    created_prefixes: list[str] = []
    for index, item in enumerate(payload.items, start=1):
        request = item.model_copy(update={"force": payload.force or item.force, "source_method": payload.source_method})
        try:
            created = create_category(request, session)
            results.append({"row": index, "ok": True, "item": created})
            created_prefixes.append(clean_text(created.get("prefix", "")))
        except HTTPException as exc:
            results.append({"row": index, "ok": False, "error": exc.detail})
    if background_tasks is not None and created_prefixes:
        background_tasks.add_task(
            enrich_classification_knowledge_in_background,
            created_prefixes,
        )
    return batch_result(results)


@app.post("/api/batch/materials")
def batch_create_materials(payload: BatchMaterialRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        require_unique_new_specs((index, item.spec) for index, item in enumerate(payload.items, 1))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    results = []
    translations = translate_material_items(session, payload.items)
    translated_items = [
        item.model_copy(update={
            "product_name": clean_text(item.product_name) or translation["product_name"],
            "product_desc_en": clean_text(item.product_desc_en) or translation["product_desc_en"],
            "brand_en": clean_text(item.brand_en) or translation["brand_en"],
        })
        for item, translation in zip(payload.items, translations)
    ]
    for index, item in enumerate(translated_items, start=1):
        request = item.model_copy(update={"force": payload.force or item.force, "source_method": payload.source_method})
        try:
            created = create_material(request, session)
            results.append({"row": index, "ok": True, "item": created})
        except HTTPException as exc:
            results.append({"row": index, "ok": False, "error": exc.detail})
    return batch_result(results)


def build_live_purchase_request_workbook(
    session: Session,
    rows: list[Any],
) -> BytesIO:
    cached_template = ensure_live_purchase_request_template(session)
    if not rows:
        return BytesIO(cached_template.read_bytes())
    return build_purchase_request_workbook(cached_template, rows)


def purchase_request_template_data_version(
    session: Session,
    path: Path,
    *,
    material_master: list[Any] | None = None,
    project_master: list[dict[str, Any]] | None = None,
) -> str:
    stat = path.stat()
    materials = material_master
    if materials is None:
        materials = list(session.scalars(select(Material).order_by(Material.code, Material.id)).all())
    projects = project_master
    if projects is None:
        projects = list_project_rows(session, limit=5000)["rows"]

    digest = hashlib.sha256()

    def add_values(*values: Any) -> None:
        for value in values:
            encoded = str(value if value is not None else "").encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)

    add_values(
        MATERIAL_PURCHASE_REQUEST_TEMPLATE_GENERATOR_VERSION,
        str(path.resolve()),
        stat.st_mtime_ns,
        stat.st_size,
    )
    material_fields = (
        "code",
        "name",
        "spec",
        "product_desc",
        "product_name",
        "product_desc_en",
        "brand",
        "brand_en",
        "unit",
        "material_attr",
    )
    for material in materials:
        add_values("material", *(getattr(material, field, "") for field in material_fields))
    project_fields = (
        "project_code",
        "project_name",
        "start_date",
        "completion_date",
        "status",
        "auditor",
        "source_code",
        "is_selectable",
    )
    for project in projects:
        add_values("project", *(project.get(field, "") for field in project_fields))
    return digest.hexdigest()[:20]


def purchase_request_template_info_version(session: Session, path: Path) -> str:
    """生成首屏展示用的轻量版本标识，不遍历整个物料和项目表。"""
    stat = path.stat()
    material_count = session.scalar(select(func.count()).select_from(Material)) or 0
    project_count = session.scalar(select(func.count()).select_from(Project)) or 0
    latest_material = session.scalar(select(func.max(Material.created_at))) or ""
    latest_project_import = session.scalar(select(func.max(Project.imported_at))) or ""
    latest_project_manage = session.scalar(select(func.max(Project.managed_at))) or ""
    source = "|".join(map(str, (
        MATERIAL_PURCHASE_REQUEST_TEMPLATE_GENERATOR_VERSION,
        str(path.resolve()),
        stat.st_mtime_ns,
        stat.st_size,
        material_count,
        project_count,
        latest_material,
        latest_project_import,
        latest_project_manage,
    )))
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:20]


def ensure_live_purchase_request_template(session: Session) -> Path:
    source = resolve_material_purchase_request_template(session)
    if not source.is_file():
        raise FileNotFoundError(source)
    material_master = list(session.scalars(select(Material).order_by(Material.code, Material.id)).all())
    project_master = list_project_rows(session, limit=5000)["rows"]
    version = purchase_request_template_data_version(
        session,
        source,
        material_master=material_master,
        project_master=project_master,
    )
    configured_cache = clean_text(os.getenv(MATERIAL_PURCHASE_REQUEST_TEMPLATE_CACHE_DIR_ENV, ""))
    cache_dir = Path(configured_cache).expanduser() if configured_cache else PROJECT_DIR / "data" / "generated_templates"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"material_purchase_request_template_{version}.xlsx"
    if cached.is_file() and cached.stat().st_size > 0:
        return cached

    buffer = build_purchase_request_workbook(
        source,
        [],
        material_master=material_master,
        project_master=project_master,
    )
    temporary = cache_dir / f".{cached.stem}.{os.getpid()}.tmp"
    temporary.write_bytes(buffer.getvalue())
    try:
        os.replace(temporary, cached)
    except OSError:
        if cached.is_file() and cached.stat().st_size > 0:
            temporary.unlink(missing_ok=True)
        else:
            raise
    return cached


def synchronize_purchase_request_template_cache(session: Session) -> dict[str, Any]:
    try:
        path = ensure_live_purchase_request_template(session)
        return {
            "status": "已同步",
            "filename": path.name,
            "path": str(path),
            "size": path.stat().st_size,
        }
    except (FileNotFoundError, OSError, ValueError) as exc:
        return {"status": "同步失败", "error": str(exc)}


@app.post("/api/batch/materials/export-purchase-template")
def export_batch_materials_purchase_template(
    payload: BatchPurchaseExportRequest,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    codes = list(dict.fromkeys(clean_text(code) for code in payload.codes if clean_text(code)))
    if not codes:
        raise HTTPException(status_code=400, detail="本批次没有可导出的物料代码")
    materials = session.scalars(select(Material).where(Material.code.in_(codes))).all()
    by_code = {material.code: material for material in materials}
    missing = [code for code in codes if code not in by_code]
    if missing:
        raise HTTPException(status_code=404, detail={"message": "部分物料代码已不存在", "codes": missing})
    try:
        buffer = build_live_purchase_request_workbook(session, [by_code[code] for code in codes])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"未找到采购申请模板：{exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(f"本批新增物料请购单_{timestamp}.xlsx"),
    )


def normalize_purchase_yes_no(value: Any) -> str:
    normalized = clean_text(value).lower()
    return "是" if normalized in {"是", "yes", "y", "1", "true", "需要", "新增"} or normalized.startswith("是") else "否"


def share_purchase_export_filename(requesters: list[Any], timestamp: datetime | None = None) -> str:
    names = sorted({clean_text(value) for value in requesters if clean_text(value)})
    applicant = names[0] if len(names) == 1 else ("多人" if names else "未填写申请人")
    applicant = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", applicant).strip(" .") or "未填写申请人"
    current = timestamp or network_beijing_now()
    return f"请购单-{applicant}-{current.strftime('%Y%m%d-%H%M')}.xlsx"


@app.post("/api/suggest/materials/export-purchase-template")
def export_suggested_materials_purchase_template(
    payload: SuggestedPurchaseExportRequest,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    try:
        new_specs = [
            (index, item.spec) for index, item in enumerate(payload.items, 1)
            if normalize_purchase_yes_no(item.new_code_flag) == "是"
        ]
        require_unique_new_specs(new_specs)
        require_new_specs_not_in_master(session, new_specs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rows = []
    for item in payload.items:
        code = clean_text(item.code)
        if (not code or code == USED_UP_TEXT) and not payload.allow_incomplete:
            continue
        if code == USED_UP_TEXT:
            code = ""
        data = item.model_dump() | {"code": code}
        quantity = clean_text(data.get("quantity")) or "1"
        if purchase_decimal(quantity) <= 0:
            raise HTTPException(status_code=400, detail=f"物料 {code} 的请购数量必须大于 0")
        new_code_flag = normalize_purchase_yes_no(data.get("new_code_flag"))
        if new_code_flag == "否":
            material = session.scalar(select(Material).where(Material.code == code))
            if material is None and not payload.allow_incomplete:
                raise HTTPException(status_code=404, detail=f"已有物料代码不存在：{code}")
            if material is not None and material_status_is_inactive(material.material_status):
                raise HTTPException(status_code=400, detail=f"物料 {code} 状态为{material.material_status}，不可用于请购")
        # The master validates existing codes; exported detail comes from the page snapshot.
        project = None
        try:
            project = require_selectable_project(
                session,
                clean_text(item.project_code) or clean_text(item.purpose),
                clean_text(item.project_name),
            )
        except ValueError as exc:
            if not payload.allow_incomplete:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        project_code = project.project_code if project else clean_text(item.project_code)
        project_name = project.project_name if project else clean_text(item.project_name) or clean_text(item.purpose)
        remark = normalize_project_remark(project, item.remark) if project else clean_text(item.remark)
        request_fields = {
            "requester": clean_text(item.requester),
            "quantity": quantity,
            "required_date": clean_text(item.required_date),
            "project_code": project_code,
            "project_name": project_name,
            "purpose": project_name,
            "remark": remark or "无",
            "new_code_flag": new_code_flag,
            "proxy_purchase_flag": normalize_purchase_yes_no(item.proxy_purchase_flag),
        }
        rows.append(data | request_fields)
    if not rows:
        raise HTTPException(status_code=400, detail="当前建议结果没有可导出的物料代码")
    try:
        buffer = build_live_purchase_request_workbook(session, rows)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"未找到采购申请模板：{exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(share_purchase_export_filename([row.get("requester") for row in rows])),
    )


@app.post("/api/batch/import")
async def batch_import(
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.post("/api/batch/import-transfer/{transfer_id}")
def batch_import_transfer(
    transfer_id: str,
    background_tasks: BackgroundTasks,
    force: bool = True,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = codex_transfer_item(transfer_id, module="material_batch")
    content = Path(item["converted_path"]).read_bytes()
    return batch_import_content(content, force, session, background_tasks)


def batch_import_content(
    content: bytes,
    force: bool,
    session: Session,
    background_tasks: BackgroundTasks | None = None,
) -> dict[str, Any]:
    try:
        categories, materials = read_batch_workbook(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    category_result = batch_create_categories(
        BatchCategoryRequest(items=categories, force=force, source_method="表格导入"),
        session,
        background_tasks,
    )
    material_result = batch_create_materials(BatchMaterialRequest(items=materials, force=force, source_method="表格导入"), session)
    return {
        "categories": category_result,
        "materials": material_result,
    }


PURCHASE_REQUISITION_STATUSES = {"草稿", "已提交", "已批准", "已完成", "已取消"}
PURCHASE_REQUISITION_PRIORITIES = {"普通", "紧急", "特急"}
PURCHASE_MATERIAL_LOOKUP_REQUIRED = object()
PURCHASE_REQUISITION_MASTER_SYNC_FIELDS = (
    "material_name",
    "spec",
    "brand",
    "product_desc",
    "product_name",
    "brand_en",
    "product_desc_en",
    "material_attr",
    "unit",
    "material_match_status",
    "material_status",
    "requested_qty",
    "in_transit_qty",
    "pending_inbound_qty",
    "stock_qty",
    "allocated_qty",
    "available_qty",
    "supply_qty",
    "shortage_qty",
    "moq_qty",
    "safety_stock_qty",
    "risk_level",
    "risk_message",
)


def purchase_decimal(value: Any) -> Decimal:
    parsed = parse_quantity_decimal(clean_text(value))
    return parsed if parsed is not None else Decimal("0")


def next_purchase_requisition_no(session: Session) -> str:
    date_text = network_beijing_now().strftime("%Y%m%d")
    prefix = f"PR-{date_text}-"
    latest = session.scalar(
        select(PurchaseRequisition.request_no)
        .where(PurchaseRequisition.request_no.like(f"{prefix}%"))
        .order_by(PurchaseRequisition.request_no.desc())
        .limit(1)
    )
    try:
        serial = int(clean_text(latest).rsplit("-", 1)[-1]) + 1 if latest else 1
    except ValueError:
        serial = 1
    return f"{prefix}{serial:03d}"


def purchase_requisition_item_values(
    session: Session,
    payload: PurchaseRequisitionLineRequest,
    *,
    line_no: int,
    duplicate: bool = False,
    material_override: Material | None | object = PURCHASE_MATERIAL_LOOKUP_REQUIRED,
    allow_inactive: bool = False,
) -> dict[str, Any]:
    code = clean_text(payload.material_code)
    material = (
        session.scalar(select(Material).where(Material.code == code)) if code else None
    ) if material_override is PURCHASE_MATERIAL_LOOKUP_REQUIRED else material_override
    quantity_text = clean_text(payload.quantity)
    quantity = parse_quantity_decimal(quantity_text)
    risks: list[tuple[str, str]] = []

    if quantity is None or quantity <= 0:
        risks.append(("高", "请购数量必须为大于0的数字"))
        quantity = Decimal("0")
    if not material:
        risks.append(("高", "物料代码未在物料主数据中匹配，请先核对编码或申请新增编码"))
    elif material_status_is_inactive(material.material_status):
        message = f"物料 {code} 状态为{material.material_status}，不可用于请购"
        if not allow_inactive:
            raise HTTPException(status_code=400, detail=message)
        risks.append(("高", message))
    if duplicate:
        risks.append(("中", "同一请购单内物料代码重复，请核对是否需要合并"))

    stock = purchase_decimal(material.stock_qty) if material else Decimal("0")
    allocated = purchase_decimal(material.allocated_qty) if material else Decimal("0")
    in_transit = purchase_decimal(material.in_transit_qty) if material else Decimal("0")
    pending_inbound = purchase_decimal(material.pending_inbound_qty) if material else Decimal("0")
    requested = purchase_decimal(material.requested_qty) if material else Decimal("0")
    moq = purchase_decimal(material.moq_qty) if material else Decimal("0")
    safety_stock = purchase_decimal(material.safety_stock_qty) if material else Decimal("0")
    available = max(stock - allocated, Decimal("0"))
    supply = available + in_transit + pending_inbound
    shortage = max(quantity - supply, Decimal("0")) if material else Decimal("0")
    if material and shortage > 0:
        risks.append(("中", f"扣除可用库存、在途和待入库后仍缺口 {format_decimal(shortage)}{material.unit or payload.unit or DEFAULT_MATERIAL_UNIT}"))
    if material and moq > 0 and quantity > 0 and quantity < moq:
        risks.append(("中", f"请购数量低于MOQ {format_decimal(moq)}{material.unit or payload.unit or DEFAULT_MATERIAL_UNIT}"))

    risk_rank = {"低": 0, "中": 1, "高": 2}
    risk_level = max((risk for risk, _ in risks), key=lambda value: risk_rank[value], default="低")
    return {
        "line_no": line_no,
        "material_code": code,
        "material_name": material.name if material else clean_text(payload.material_name),
        "spec": material.spec if material else clean_text(payload.spec),
        "brand": material.brand if material else clean_text(payload.brand),
        "product_desc": material.product_desc if material else clean_text(payload.product_desc),
        "product_name": material.product_name if material else clean_text(payload.product_name),
        "brand_en": material.brand_en if material else clean_text(payload.brand_en),
        "product_desc_en": material.product_desc_en if material else clean_text(payload.product_desc_en),
        "material_attr": material.material_attr if material else clean_text(payload.material_attr),
        "unit": (material.unit if material else clean_text(payload.unit)) or DEFAULT_MATERIAL_UNIT,
        "quantity": quantity_text or "0",
        "required_date": clean_text(payload.required_date),
        "purpose": clean_text(payload.purpose),
        "remark": clean_text(payload.remark),
        "material_match_status": "已匹配" if material else "未匹配",
        "material_status": material.material_status if material else "",
        "requested_qty": format_decimal(requested),
        "in_transit_qty": format_decimal(in_transit),
        "pending_inbound_qty": format_decimal(pending_inbound),
        "stock_qty": format_decimal(stock),
        "allocated_qty": format_decimal(allocated),
        "available_qty": format_decimal(available),
        "supply_qty": format_decimal(supply),
        "shortage_qty": format_decimal(shortage),
        "moq_qty": format_decimal(moq),
        "safety_stock_qty": format_decimal(safety_stock),
        "risk_level": risk_level,
        "risk_message": "；".join(message for _, message in risks) or "校验通过",
    }


def refresh_purchase_requisition_totals(session: Session, requisition: PurchaseRequisition) -> None:
    items = session.scalars(
        select(PurchaseRequisitionItem)
        .where(PurchaseRequisitionItem.requisition_id == requisition.id)
        .order_by(PurchaseRequisitionItem.line_no, PurchaseRequisitionItem.id)
    ).all()
    requisition.line_count = len(items)
    requisition.shortage_line_count = sum(purchase_decimal(item.shortage_qty) > 0 for item in items)
    requisition.unmatched_line_count = sum(item.material_match_status != "已匹配" for item in items)
    levels = {item.risk_level for item in items}
    requisition.risk_level = "高" if "高" in levels else "中" if "中" in levels else "低"
    requisition.updated_at = network_beijing_now()


def create_purchase_requisition_record(
    session: Session,
    payload: PurchaseRequisitionCreateRequest,
) -> PurchaseRequisition:
    if not payload.items:
        raise ValueError("请购单至少需要一条物料明细")
    project = require_selectable_project(session, payload.project_no, payload.project_name)
    request_no = clean_text(payload.request_no) or next_purchase_requisition_no(session)
    if session.scalar(select(PurchaseRequisition.id).where(PurchaseRequisition.request_no == request_no)):
        raise ValueError(f"请购单号已存在：{request_no}")
    status = clean_text(payload.status) or "草稿"
    if status not in PURCHASE_REQUISITION_STATUSES:
        raise ValueError(f"不支持的请购状态：{status}")
    requisition = PurchaseRequisition(
        request_no=request_no,
        requester=clean_text(payload.requester),
        department=clean_text(payload.department) or "PMC",
        project_no=project.project_code,
        project_name=project.project_name,
        required_date=clean_text(payload.required_date),
        priority=clean_text(payload.priority) if clean_text(payload.priority) in PURCHASE_REQUISITION_PRIORITIES else "普通",
        status=status,
        purpose=clean_text(payload.purpose),
        remark=normalize_project_remark(project, payload.remark),
        source_method=clean_text(payload.source_method) or "手动新增",
        source_file=clean_text(payload.source_file),
    )
    session.add(requisition)
    session.flush()

    codes = [clean_text(item.material_code) for item in payload.items if clean_text(item.material_code)]
    duplicates = {code for code, count in Counter(codes).items() if count > 1}
    for index, item_payload in enumerate(payload.items, start=1):
        if not item_payload.required_date:
            item_payload = item_payload.model_copy(update={"required_date": requisition.required_date})
        values = purchase_requisition_item_values(
            session,
            item_payload,
            line_no=index,
            duplicate=clean_text(item_payload.material_code) in duplicates,
        )
        session.add(PurchaseRequisitionItem(requisition_id=requisition.id, **values))
    session.flush()
    refresh_purchase_requisition_totals(session, requisition)
    session.add(
        PurchaseRequisitionChange(
            requisition_id=requisition.id,
            request_no=requisition.request_no,
            action_type="新增",
            after_status=requisition.status,
            operator=requisition.requester,
            note=requisition.source_method,
        )
    )
    session.commit()
    session.refresh(requisition)
    return requisition


def purchase_requisition_item_to_dict(item: PurchaseRequisitionItem) -> dict[str, Any]:
    return {
        column.name: (
            getattr(item, column.name).isoformat(timespec="seconds")
            if isinstance(getattr(item, column.name), datetime)
            else getattr(item, column.name)
        )
        for column in PurchaseRequisitionItem.__table__.columns
    }


def purchase_requisition_line_from_item(item: PurchaseRequisitionItem) -> PurchaseRequisitionLineRequest:
    return PurchaseRequisitionLineRequest(
        material_code=item.material_code,
        material_name=item.material_name,
        spec=item.spec,
        brand=item.brand,
        product_desc=item.product_desc,
        product_name=item.product_name,
        brand_en=item.brand_en,
        product_desc_en=item.product_desc_en,
        material_attr=item.material_attr,
        unit=item.unit,
        quantity=item.quantity,
        required_date=item.required_date,
        purpose=item.purpose,
        remark=item.remark,
    )


def purchase_requisition_live_item_dicts(
    session: Session,
    items: list[PurchaseRequisitionItem],
) -> list[dict[str, Any]]:
    material_by_code = load_material_master_map(session, (item.material_code for item in items))
    duplicate_counts = Counter(
        (item.requisition_id, clean_text(item.material_code))
        for item in items
        if clean_text(item.material_code)
    )
    result = []
    for item in items:
        code = clean_text(item.material_code)
        values = purchase_requisition_item_values(
            session,
            purchase_requisition_line_from_item(item),
            line_no=item.line_no,
            duplicate=bool(code and duplicate_counts[(item.requisition_id, code)] > 1),
            material_override=material_by_code.get(code),
            allow_inactive=True,
        )
        data = purchase_requisition_item_to_dict(item)
        data.update(values)
        result.append(data)
    return result


def synchronize_purchase_requisition_items(
    session: Session,
    items: list[PurchaseRequisitionItem] | None = None,
) -> dict[str, int]:
    stored_items = items if items is not None else session.scalars(
        select(PurchaseRequisitionItem).order_by(PurchaseRequisitionItem.requisition_id, PurchaseRequisitionItem.line_no)
    ).all()
    live_items = purchase_requisition_live_item_dicts(session, stored_items)
    updated_rows = 0
    for item, live in zip(stored_items, live_items):
        before = tuple(getattr(item, field) for field in PURCHASE_REQUISITION_MASTER_SYNC_FIELDS)
        for field in PURCHASE_REQUISITION_MASTER_SYNC_FIELDS:
            setattr(item, field, live[field])
        after = tuple(getattr(item, field) for field in PURCHASE_REQUISITION_MASTER_SYNC_FIELDS)
        if before != after:
            updated_rows += 1
    session.flush()
    requisition_ids = {item.requisition_id for item in stored_items if item.requisition_id}
    if requisition_ids:
        requisitions = session.scalars(select(PurchaseRequisition).where(PurchaseRequisition.id.in_(requisition_ids))).all()
        for requisition in requisitions:
            refresh_purchase_requisition_totals(session, requisition)
    return {
        "total_rows": len(stored_items),
        "updated_rows": updated_rows,
        "matched_rows": sum(item["material_match_status"] == "已匹配" for item in live_items),
        "unmatched_rows": sum(item["material_match_status"] != "已匹配" for item in live_items),
    }


def synchronize_all_material_dependencies(session: Session) -> dict[str, Any]:
    try:
        bom_rows = session.scalars(select(BomItem).order_by(BomItem.id)).all()
        requisition_items = session.scalars(
            select(PurchaseRequisitionItem).order_by(PurchaseRequisitionItem.requisition_id, PurchaseRequisitionItem.line_no)
        ).all()
        management_details = session.scalars(select(MaterialManagementDetail).order_by(MaterialManagementDetail.id)).all()
        result = {
            "materials": session.scalar(select(func.count()).select_from(Material)) or 0,
            "bom": synchronize_bom_rows(session, bom_rows),
            "purchase_requisition": synchronize_purchase_requisition_items(session, requisition_items),
            "material_management_detail": synchronize_material_management_detail_rows(session, management_details),
            "demand_items": synchronize_demand_material_items(session),
            "purchase_request_template": synchronize_purchase_request_template_cache(session),
            "synchronized_at": network_beijing_now().isoformat(timespec="seconds"),
        }
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise


def purchase_requisition_to_dict(
    session: Session,
    requisition: PurchaseRequisition,
    *,
    include_items: bool = False,
) -> dict[str, Any]:
    data = {
        column.name: (
            getattr(requisition, column.name).isoformat(timespec="seconds")
            if isinstance(getattr(requisition, column.name), datetime)
            else getattr(requisition, column.name)
        )
        for column in PurchaseRequisition.__table__.columns
    }
    if include_items:
        items = session.scalars(
            select(PurchaseRequisitionItem)
            .where(PurchaseRequisitionItem.requisition_id == requisition.id)
            .order_by(PurchaseRequisitionItem.line_no, PurchaseRequisitionItem.id)
        ).all()
        live_items = purchase_requisition_live_item_dicts(session, items)
        data["items"] = live_items
        data["line_count"] = len(live_items)
        data["shortage_line_count"] = sum(purchase_decimal(item["shortage_qty"]) > 0 for item in live_items)
        data["unmatched_line_count"] = sum(item["material_match_status"] != "已匹配" for item in live_items)
        levels = {item["risk_level"] for item in live_items}
        data["risk_level"] = "高" if "高" in levels else "中" if "中" in levels else "低"
    return data


def purchase_requisition_summary(session: Session) -> dict[str, Any]:
    requests = session.scalars(select(PurchaseRequisition)).all()
    items = session.scalars(select(PurchaseRequisitionItem)).all()
    live_items = purchase_requisition_live_item_dicts(session, items)
    status_counts = Counter(request.status for request in requests)
    return {
        "request_count": len(requests),
        "draft_count": status_counts.get("草稿", 0),
        "submitted_count": status_counts.get("已提交", 0),
        "approved_count": status_counts.get("已批准", 0),
        "completed_count": status_counts.get("已完成", 0),
        "line_count": len(items),
        "shortage_count": sum(purchase_decimal(item["shortage_qty"]) > 0 for item in live_items),
        "unmatched_count": sum(item["material_match_status"] != "已匹配" for item in live_items),
        "high_risk_count": sum(item["risk_level"] == "高" for item in live_items),
        "status_counts": [{"status": status, "count": count} for status, count in sorted(status_counts.items())],
    }


def update_purchase_requisition_record(
    session: Session,
    requisition: PurchaseRequisition,
    payload: PurchaseRequisitionCreateRequest,
) -> PurchaseRequisition:
    if requisition.status in {"已完成", "已取消"}:
        raise ValueError(f"{requisition.status}的请购单不能直接修改，请先恢复为草稿")
    if not payload.items:
        raise ValueError("请购单至少需要一条物料明细")
    project = require_selectable_project(session, payload.project_no, payload.project_name)
    before_snapshot = json.dumps(purchase_requisition_to_dict(session, requisition, include_items=True), ensure_ascii=False)
    requisition.requester = clean_text(payload.requester)
    requisition.department = clean_text(payload.department) or "PMC"
    requisition.project_no = project.project_code
    requisition.project_name = project.project_name
    requisition.required_date = clean_text(payload.required_date)
    requisition.priority = clean_text(payload.priority) if clean_text(payload.priority) in PURCHASE_REQUISITION_PRIORITIES else "普通"
    requisition.purpose = clean_text(payload.purpose)
    requisition.remark = normalize_project_remark(project, payload.remark)
    session.execute(delete(PurchaseRequisitionItem).where(PurchaseRequisitionItem.requisition_id == requisition.id))
    codes = [clean_text(item.material_code) for item in payload.items if clean_text(item.material_code)]
    duplicates = {code for code, count in Counter(codes).items() if count > 1}
    for index, item_payload in enumerate(payload.items, start=1):
        if not item_payload.required_date:
            item_payload = item_payload.model_copy(update={"required_date": requisition.required_date})
        values = purchase_requisition_item_values(
            session,
            item_payload,
            line_no=index,
            duplicate=clean_text(item_payload.material_code) in duplicates,
        )
        session.add(PurchaseRequisitionItem(requisition_id=requisition.id, **values))
    session.flush()
    refresh_purchase_requisition_totals(session, requisition)
    session.add(
        PurchaseRequisitionChange(
            requisition_id=requisition.id,
            request_no=requisition.request_no,
            action_type="修改",
            before_status=requisition.status,
            after_status=requisition.status,
            operator=requisition.requester,
            note=clean_text(payload.source_method) or "手动修改",
            snapshot=before_snapshot,
        )
    )
    session.commit()
    session.refresh(requisition)
    return requisition


def set_purchase_requisition_status(
    session: Session,
    requisition: PurchaseRequisition,
    payload: PurchaseRequisitionStatusRequest,
) -> PurchaseRequisition:
    target = clean_text(payload.status)
    transitions = {
        "草稿": {"已提交", "已取消"},
        "已提交": {"草稿", "已批准", "已取消"},
        "已批准": {"已完成", "已取消"},
        "已完成": set(),
        "已取消": {"草稿"},
    }
    if target not in transitions.get(requisition.status, set()):
        raise ValueError(f"状态不能从“{requisition.status}”变更为“{target}”")
    before = requisition.status
    requisition.status = target
    requisition.updated_at = network_beijing_now()
    session.add(
        PurchaseRequisitionChange(
            requisition_id=requisition.id,
            request_no=requisition.request_no,
            action_type="状态变更",
            before_status=before,
            after_status=target,
            operator=clean_text(payload.operator) or requisition.requester,
            note=clean_text(payload.note),
        )
    )
    session.commit()
    session.refresh(requisition)
    return requisition


PURCHASE_REQUISITION_HEADER_ALIASES = {
    "request_no": ["请购单号", "申请单号", "单据编号", "申请编号"],
    "requester": ["请购人", "申请人"],
    "project_no": ["项目代码", "项目编号", "项目号"],
    "project_name": ["项目名称", "Project name"],
    "material_code": ["物料代码", "物料编码", "代码", "分类前缀"],
    "material_name": ["物料名称", "名称"],
    "spec": ["规格型号", "型号规格"],
    "product_desc": ["产品描述", "全名(中文)", "全名（中文）"],
    "product_name": ["Product name", "名称(英文)", "名称（英文）"],
    "product_desc_en": ["Product description", "全名(英文)", "全名（英文）"],
    "brand": ["商品品牌", "品牌"],
    "brand_en": ["Brand", "英文品牌"],
    "material_attr": ["物料属性"],
    "unit": ["计量单位", "单位"],
    "quantity": ["数量", "请购数量"],
    "required_date": ["需求到货时间", "需求日期", "要求到货日期"],
    "purpose": ["用途/申请原因", "用途", "申请原因"],
    "remark": ["备注"],
    "new_code_flag": ["是否新增编码", "是否新增物料代码", "是否需要新增物料代码/物料分类"],
    "proxy_purchase_flag": ["是否代购物料", "代购物料"],
}


def normalize_purchase_header(value: Any) -> str:
    return re.sub(r"\s+", "", clean_text(value)).casefold()


def resolve_purchase_requisition_headers(values: list[Any]) -> dict[str, int]:
    normalized = [normalize_purchase_header(value) for value in values]
    result: dict[str, int] = {}
    for field, aliases in PURCHASE_REQUISITION_HEADER_ALIASES.items():
        alias_values = [normalize_purchase_header(alias) for alias in aliases]
        for index, header in enumerate(normalized):
            if any(header == alias or header.startswith(alias) for alias in alias_values):
                result[field] = index
                break
    return result


def purchase_cell_text(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    return clean_text(value)


def read_purchase_requisition_source_rows(
    content: bytes,
    source_file: str = "",
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    rows: list[list[Any]] = []
    read_errors: list[str] = []
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True)
        sheet = workbook["请购单"] if "请购单" in workbook.sheetnames else workbook.active
        rows = [list(values) for values in sheet.iter_rows(values_only=True)]
        workbook.close()
    except Exception as exc:
        read_errors.append(str(exc))
        try:
            import xlrd

            workbook = xlrd.open_workbook(file_contents=content)
            sheet = workbook.sheet_by_name("请购单") if "请购单" in workbook.sheet_names() else workbook.sheet_by_index(0)
            rows = [sheet.row_values(index) for index in range(sheet.nrows)]
        except Exception as legacy_exc:
            read_errors.append(str(legacy_exc))
            raise ValueError("请购文件无法读取，请先通过Codex文件中转转换") from legacy_exc

    header_index = -1
    header_map: dict[str, int] = {}
    for index, values in enumerate(rows[:12]):
        candidate = resolve_purchase_requisition_headers(values)
        if "material_code" in candidate or "material_name" in candidate:
            if len(candidate) > len(header_map):
                header_index = index
                header_map = candidate
    if header_index < 0 or not ({"material_code", "material_name"} & set(header_map)):
        raise ValueError("请购文件未识别到物料代码或物料名称表头")

    parsed: list[dict[str, str]] = []
    for row_number, values in enumerate(rows[header_index + 1 :], start=header_index + 2):
        item = {
            field: purchase_cell_text(values[column]) if column < len(values) else ""
            for field, column in header_map.items()
        }
        if not item.get("material_code") and not item.get("material_name"):
            continue
        item["source_file"] = source_file
        item["source_row"] = str(row_number)
        parsed.append(item)
    return parsed, {
        "source_file": source_file,
        "header_row": header_index + 1,
        "header_fields": sorted(header_map),
        "has_new_code_flag": "new_code_flag" in header_map,
        "read_errors": read_errors,
    }


def read_purchase_requisition_workbook(content: bytes, source_file: str = "") -> PurchaseRequisitionCreateRequest:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError("请购文件无法读取，请先通过Codex文件中转转换") from exc
    sheet = workbook["请购单"] if "请购单" in workbook.sheetnames else workbook.active
    header_row = 0
    header_map: dict[str, int] = {}
    for row_index in range(1, min(sheet.max_row, 12) + 1):
        values = [cell.value for cell in sheet[row_index]]
        candidate = resolve_purchase_requisition_headers(values)
        if "material_code" in candidate or "material_name" in candidate:
            if len(candidate) > len(header_map):
                header_row = row_index
                header_map = candidate
    if not header_row or not ({"material_code", "material_name"} & set(header_map)):
        raise ValueError("请购文件未识别到物料代码或物料名称表头")

    def value_at(values: tuple[Any, ...], field: str) -> str:
        index = header_map.get(field)
        return purchase_cell_text(values[index]) if index is not None and index < len(values) else ""

    items: list[PurchaseRequisitionLineRequest] = []
    requester = ""
    required_date = ""
    purpose = ""
    project_no = ""
    project_name = ""
    for values in sheet.iter_rows(min_row=header_row + 1, values_only=True):
        code = value_at(values, "material_code")
        name = value_at(values, "material_name")
        if not code and not name:
            continue
        row_requester = value_at(values, "requester")
        row_required_date = value_at(values, "required_date")
        row_purpose = value_at(values, "purpose")
        row_project_no = value_at(values, "project_no")
        row_project_name = value_at(values, "project_name")
        requester = requester or row_requester
        required_date = required_date or row_required_date
        purpose = purpose or row_purpose
        project_no = project_no or row_project_no
        project_name = project_name or row_project_name
        items.append(
            PurchaseRequisitionLineRequest(
                material_code=code,
                material_name=name,
                spec=value_at(values, "spec"),
                brand=value_at(values, "brand"),
                product_desc=value_at(values, "product_desc"),
                product_name=value_at(values, "product_name"),
                brand_en=value_at(values, "brand_en"),
                product_desc_en=value_at(values, "product_desc_en"),
                unit=value_at(values, "unit") or DEFAULT_MATERIAL_UNIT,
                quantity=value_at(values, "quantity") or "1",
                required_date=row_required_date,
                purpose=row_purpose,
                remark=value_at(values, "remark"),
            )
        )
    if not items:
        raise ValueError("请购文件中没有可导入的物料行")
    if not project_no and not project_name:
        project_name = purpose
    return PurchaseRequisitionCreateRequest(
        requester=requester,
        project_no=project_no,
        project_name=project_name,
        required_date=required_date,
        purpose=purpose,
        source_method="表格导入",
        source_file=source_file,
        items=items,
    )


def purchase_requisition_export_rows(
    session: Session,
    requisition: PurchaseRequisition,
) -> list[dict[str, Any]]:
    items = session.scalars(
        select(PurchaseRequisitionItem)
        .where(PurchaseRequisitionItem.requisition_id == requisition.id)
        .order_by(PurchaseRequisitionItem.line_no, PurchaseRequisitionItem.id)
    ).all()
    live_items = purchase_requisition_live_item_dicts(session, items)
    result = []
    for item in live_items:
        result.append(
            {
                "code": item["material_code"],
                "name": item["material_name"],
                "spec": item["spec"],
                "product_desc": item["product_desc"],
                "product_name": item["product_name"],
                "product_desc_en": item["product_desc_en"],
                "brand": item["brand"],
                "brand_en": item["brand_en"],
                "unit": item["unit"],
                "requester": requisition.requester,
                "quantity": item["quantity"],
                "required_date": item["required_date"] or requisition.required_date,
                "purpose": requisition.project_name or requisition.purpose,
                "project_name": requisition.project_name,
                "remark": item["remark"] or requisition.remark,
                "new_code_flag": "是" if item["material_match_status"] != "已匹配" else "",
                "proxy_purchase_flag": "",
            }
        )
    return result


def purchase_requisition_change_to_dict(row: PurchaseRequisitionChange) -> dict[str, Any]:
    return {
        "id": row.id,
        "requisition_id": row.requisition_id,
        "request_no": row.request_no,
        "action_type": row.action_type,
        "before_status": row.before_status,
        "after_status": row.after_status,
        "operator": row.operator,
        "note": row.note,
        "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
    }


@app.post("/api/public/demand-requests")
def submit_public_demand_request(
    payload: PublicDemandSubmitRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not check_public_demand_rate_limit(public_request_client_key(request, "submit")):
        raise HTTPException(status_code=429, detail="提交过于频繁，请稍后重试")
    values = payload.model_dump()
    idempotency_key = values.pop("idempotency_key")
    try:
        values["required_date"] = normalize_grid_value("required_date", values["required_date"])
        projects = list(session.scalars(select(Project))) if any(item["project_code"] for item in values["items"]) else []
        name_counts = Counter(grid_project_key(project.project_name) for project in projects)
        for index, item in enumerate(values["items"], 1):
            try:
                item["required_date"] = normalize_grid_value("required_date", item["required_date"])
                if project_code := item.pop("project_code"):
                    project = match_grid_project(projects, project_code)
                    name = clean_text(project.project_name)
                    item["purpose"] = name if name and name_counts[grid_project_key(name)] == 1 else project.project_code
            except ValueError as exc:
                raise ValueError(f"第 {index} 行：{exc}") from exc
        result = create_demand_request(session, values, idempotency_key=idempotency_key)
        if result.get("created") and any(item.is_new_material for item in payload.items):
            try:
                sync_new_material_summary_records(
                    session,
                    demand_new_material_source_records(session),
                    expire_missing=False,
                    generate_suggestions=False,
                )
                result["new_material_summary"] = "已同步"
            except Exception:
                session.rollback()
                result["new_material_summary"] = "待后台刷新"
        return result
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/public/demand-requests/track")
def track_public_demand_request(
    payload: PublicDemandTrackRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not check_public_demand_rate_limit(
        public_request_client_key(request, "track"),
        limit=60,
        window_seconds=60,
    ):
        raise HTTPException(status_code=429, detail="查询过于频繁，请稍后重试")
    try:
        return track_demand_request(session, payload.flow_no, payload.query_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/demand-requests/summary")
def demand_requests_summary_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    sent = select(ApprovalHandoff.item_id).where(ApprovalHandoff.state == "sent")
    active_demands = select(DemandRequest.id).where(DemandRequest.status.notin_(["已删除", "已退回", "已驳回", "已取消"]))
    awaiting = select(func.count()).select_from(DemandItem).join(DemandRequest, DemandRequest.id == DemandItem.demand_id).where(
        demand_waiting_procurement(),
    )
    request_count = session.scalar(
        select(func.count()).select_from(DemandRequest).where(DemandRequest.status != "已删除")
    ) or 0
    line_count = session.scalar(
        select(func.count()).select_from(DemandItem).where(DemandItem.status != "已删除")
    ) or 0
    pending_count = session.scalar(awaiting) or 0
    waiting_code_count = session.scalar(
        awaiting.where(DemandItem.is_new_material == "是", func.coalesce(DemandItem.final_material_code, "") == "")
    ) or 0
    converted_count = session.scalar(
        select(func.count()).select_from(DemandItem).where(DemandItem.status != "已删除", or_(DemandItem.pr_no != "", DemandItem.id.in_(sent)))
    ) or 0
    effective_progress = case(
        (or_(DemandItem.status.in_(CLOSED_PROGRESS), DemandItem.procurement_progress.in_(CLOSED_PROGRESS)),
         DemandItem.procurement_progress),
        else_=func.coalesce(
            ProcurementDemandSnapshot.progress,
            case((and_(DemandItem.demand_id.in_(active_demands), DemandItem.status != "待补充",
                       func.coalesce(DemandItem.procurement_progress, "").in_(("", "待核对"))),
                  func.nullif(DemandItem.procurement_progress_override, ""))),
            DemandItem.procurement_progress,
        ),
    )
    arrived_count = session.scalar(select(func.count()).select_from(DemandItem).outerjoin(
        ProcurementDemandSnapshot, ProcurementDemandSnapshot.item_id == DemandItem.id,
    ).where(
        DemandItem.status.notin_(("已删除", "已取消", "已退回", "已驳回")),
        effective_progress == "已到货",
    )) or 0
    return {
        "request_count": request_count,
        "line_count": line_count,
        "pending_count": pending_count,
        "waiting_code_count": waiting_code_count,
        "converted_count": converted_count,
        "arrived_count": arrived_count,
    }


@app.get("/api/demand-requests")
def demand_requests_api(
    status: str = "",
    item_status: str = "",
    query: str = "",
    limit: int = 500,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    rows = list_demand_requests(session, status=status, item_status=item_status, query=query, limit=limit)
    return {"rows": rows, "count": len(rows)}


def enrich_demand_material_conditions(
    session: Session, rows: list[dict[str, Any]], *, code_field: str = "material_code",
) -> None:
    codes = [clean_text(row.get("final_material_code") or row.get(code_field)) for row in rows]
    index = material_condition_index(session, codes)
    conditions = {normalize_material_lookup_code(code): condition for code, condition in index.items()}
    fields = ("requested_qty", "in_transit_qty", "pending_inbound_qty", "stock_qty")
    for row, code in zip(rows, codes, strict=True):
        if condition := conditions.get(normalize_material_lookup_code(code)):
            row["material_condition"] = {field: condition.get(field, "0") for field in fields}


@app.get("/api/demand-requests/pending-items", response_model=dict[str, Any])
def pending_demand_items_api(
    query: str = "",
    limit: int = 5000,
    all_items: bool = False,
    session: Session = Depends(get_session),
) -> JSONResponse:
    rows = list_pending_demand_items(session, query=query, limit=limit, all_items=all_items)
    enrich_procurement_progress(session, rows)
    enrich_material_spec_links(session, rows)
    enrich_demand_material_conditions(session, rows)
    # The grid serializers already produce JSON-ready values.
    return JSONResponse({
        "rows": rows,
        "request_count": len({row["demand_id"] for row in rows}),
        "item_count": len(rows),
    })


class DemandRemarkEdit(BaseModel):
    remark: str = Field(max_length=4000)
    previous: str


class DemandOverdueEdit(BaseModel):
    marked: StrictBool | None = None
    dismissed: StrictBool | None = None
    reason: str | None = Field(default=None, max_length=4000)
    previous: str | None = Field(default=None, max_length=4000)


class DemandGridCell(BaseModel):
    item_id: int = Field(gt=0)
    field: Literal[
        "oa_no", "pr_no", "remark", "required_date", "requested_qty", "is_custom", "demand_kind",
        "purpose", "applicant_name", "demand_remark", "is_proxy_purchase", "procurement_progress_override",
        "category_prefix", "material_name", "spec", "product_desc", "unit", "brand",
        "product_name", "product_desc_en", "brand_en", "material_attr",
    ]
    previous: str = Field(max_length=8000)
    value: str = Field(max_length=4000)


class DemandGridEdit(BaseModel):
    edits: list[DemandGridCell] = Field(min_length=1, max_length=500)


class DemandGridDelete(BaseModel):
    item_ids: list[int] = Field(min_length=1, max_length=500)


@app.post("/api/demand-requests/grid/delete-rows")
def delete_demand_grid_api(payload: DemandGridDelete, request: Request, session: Session = Depends(get_session)) -> dict[str, int]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可删除需求明细")
    try:
        count = delete_demand_grid_items(session, payload.item_ids)
        session.commit()
        return {"count": count}
    except (ValueError, RuntimeError) as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class DemandGridDraftRow(BaseModel):
    project: str = Field(default="", max_length=255)
    applicant_name: str = Field(default="", max_length=120)
    material_code: str = Field(default="", max_length=120)
    category_prefix: str | None = Field(default=None, max_length=80)
    material_name: str = Field(default="", max_length=255)
    spec: str = Field(default="", max_length=500)
    product_desc: str = Field(default="", max_length=4000)
    brand: str = Field(default="", max_length=255)
    product_name: str = Field(default="", max_length=500)
    brand_en: str = Field(default="", max_length=255)
    product_desc_en: str = Field(default="", max_length=4000)
    unit: str = Field(default="", max_length=120)
    quantity: str = Field(default="", max_length=80)
    oa_no: str = Field(default="", max_length=160)
    pr_no: str = Field(default="", max_length=160)
    remark: str = Field(default="", max_length=4000)
    required_date: str = Field(default="", max_length=80)
    is_custom: str = Field(default="", max_length=10)
    demand_kind: str = Field(default="", max_length=10)
    is_proxy_purchase: str | None = Field(default=None, max_length=10)
    demand_remark: str | None = Field(default=None, max_length=4000)
    material_attr: str | None = Field(default=None, max_length=120)


class DemandClassificationRow(BaseModel):
    project: str = Field(default="", max_length=255)
    material_code: str = Field(default="", max_length=120)
    spec: str = Field(default="", max_length=500)


@app.post("/api/demand-requests/grid/classification")
def demand_classification_api(
    rows: list[DemandClassificationRow] = Body(max_length=DEMAND_MAX_LINES),
    session: Session = Depends(get_session),
) -> dict[str, list[dict[str, str]]]:
    return {"rows": classification_defaults(session, [
        ClassificationInput(row.material_code, row.spec, (row.project,)) for row in rows
    ])}


class DemandGridDraftBatch(BaseModel):
    batch_key: str = Field(min_length=1, max_length=80)
    rows: list[DemandGridDraftRow] = Field(min_length=1, max_length=DEMAND_MAX_LINES)


@app.post("/api/demand-requests/grid")
def create_demand_grid_api(payload: DemandGridDraftBatch, request: Request,
                           session: Session = Depends(get_session)) -> dict[str, Any]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可新增需求明细")
    try:
        ids, count = create_demand_grid_requests(session, [row.model_dump(exclude_none=True) for row in payload.rows],
                                                 batch_key=payload.batch_key)
        session.flush()
        if session.scalar(select(DemandItem.id).where(DemandItem.demand_id.in_(ids), DemandItem.is_new_material == "是").limit(1)):
            sync_new_material_summary_records(session, demand_new_material_source_records(session), expire_missing=False)
        session.commit()
        return {"demand_ids": ids, "count": count}
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/demand-requests/grid")
def demand_grid_api(payload: DemandGridEdit, request: Request, session: Session = Depends(get_session)) -> dict[str, Any]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可修改需求明细")
    try:
        result = update_demand_grid(session, [edit.model_dump() for edit in payload.edits])
        changed_material_fields = result.pop("changed_material_fields")
        if changed_material_fields:
            session.flush()
            sync_edited_demand_materials(session, changed_material_fields)
        enrich_material_spec_links(session, result["rows"])
        session.commit()
        return result
    except (ValueError, RuntimeError) as exc:
        session.rollback()
        raise HTTPException(status_code=409 if isinstance(exc, RuntimeError) else 400, detail=str(exc)) from exc


@app.patch("/api/demand-requests/{demand_id}/items/{item_id}/remark")
def demand_remark_api(demand_id: int, item_id: int, payload: DemandRemarkEdit, request: Request,
                      session: Session = Depends(get_session)) -> dict[str, str]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可修改备注")
    try:
        return {"remark": update_demand_item_remark(session, demand_id, item_id, payload.remark, payload.previous)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.patch("/api/demand-requests/{demand_id}/items/{item_id}/overdue")
def demand_overdue_api(demand_id: int, item_id: int, payload: DemandOverdueEdit, request: Request,
                       session: Session = Depends(get_session)) -> dict[str, bool | str]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可管理逾期标记和原因")
    if (sum(value is not None for value in (payload.marked, payload.dismissed, payload.reason)) != 1
            or (payload.reason is None) != (payload.previous is None)):
        raise HTTPException(status_code=422, detail="每次只可修改一项逾期设置，编辑原因时须提供原值")
    try:
        return update_demand_item_overdue(session, demand_id, item_id, payload.marked,
                                          dismissed=payload.dismissed, reason=payload.reason, previous=payload.previous)
    except LookupError as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/demand-requests/kingdee-compare")
def demand_kingdee_compare_api(request: Request, session: Session = Depends(get_session)) -> dict[str, Any]:
    if request_share_readonly(request):
        raise HTTPException(status_code=403, detail="仅主系统可核对单据")
    try:
        index = KingdeeIndex(Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库")
    except (OSError, ValueError, XLRDError) as exc:
        raise HTTPException(status_code=400, detail=f"不能读取金蝶单据导出文件：{exc}") from exc
    rows = reconcile_kingdee_documents(session, index, apply=True)
    session.commit()
    return {"count": len(rows),
            "pr_matched": sum(row["pr_check"] == "一致" for row in rows),
            "po_matched": sum(row["po_check"].startswith("一致") for row in rows),
            "sources": index.source_lines}


@app.get("/api/demand-requests/{demand_id}")
def demand_request_detail_api(demand_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    demand = session.get(DemandRequest, demand_id)
    if demand is None:
        raise HTTPException(status_code=404, detail="需求单不存在")
    result = demand_to_dict(session, demand, include_detail=True)
    enrich_procurement_progress(session, result.get("items", []))
    enrich_material_spec_links(session, result.get("items", []))
    enrich_demand_material_conditions(session, result.get("items", []))
    return result


@app.post("/api/demand-requests/batch-action")
def demand_request_batch_action_api(
    payload: DemandRequestBatchActionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if clean_text(payload.action) != "删除":
        raise HTTPException(status_code=410, detail="需求审批已取消，请直接导出金蝶请购单")
    try:
        rows = []
        for demand_id in dict.fromkeys(payload.demand_ids):
            rows.append(decide_demand_request(
                session, demand_id, action=payload.action,
                operator=payload.operator, note=payload.note, oa_no=payload.oa_no, commit=False,
            ))
        session.commit()
        return {"processed": len(rows), "rows": rows}
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/{demand_id}/action")
def demand_request_action_api(
    demand_id: int,
    payload: DemandRequestActionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if clean_text(payload.action) != "删除":
        raise HTTPException(status_code=410, detail="需求审批已取消，请直接导出金蝶请购单")
    try:
        return decide_demand_request(
            session,
            demand_id,
            action=payload.action,
            operator=payload.operator,
            note=payload.note,
            oa_no=payload.oa_no,
        )
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/{demand_id}/items/{item_id}/decision")
def demand_item_decision_api(
    demand_id: int,
    item_id: int,
    payload: DemandItemDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if clean_text(payload.action) != "删除":
        raise HTTPException(status_code=410, detail="需求审批已取消，请直接导出金蝶请购单")
    item = session.get(DemandItem, item_id)
    if item is None or item.demand_id != demand_id:
        raise HTTPException(status_code=404, detail="需求明细不存在")
    try:
        return decide_demand_item(
            session,
            item_id,
            action=payload.action,
            operator=payload.operator,
            approved_qty=payload.approved_qty,
            note=payload.note,
            oa_no=payload.oa_no,
        )
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/{demand_id}/items/{item_id}/final-code")
def demand_item_final_code_api(
    demand_id: int,
    item_id: int,
    payload: DemandItemFinalCodeRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = session.get(DemandItem, item_id)
    if item is None or item.demand_id != demand_id:
        raise HTTPException(status_code=404, detail="新增物料需求明细不存在")
    try:
        return assign_demand_final_code(
            session,
            item_id,
            final_material_code=payload.final_material_code,
            operator=payload.operator,
            note=payload.note,
        )
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/convert")
def convert_demand_requests_api(
    payload: DemandConvertRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return convert_approved_demands(session, payload.demand_ids, operator=payload.operator)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/kingdee-purchase-export")
def export_kingdee_purchase_request_api(
    payload: KingdeePurchaseExportRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return build_kingdee_purchase_export(
            session,
            payload.demand_ids,
            payload.item_ids,
            oa_no=payload.oa_no,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/kingdee-purchase-import")
def prepare_kingdee_purchase_import_api(
    payload: KingdeePurchaseImportRequest,
) -> dict[str, Any]:
    try:
        return prepare_kingdee_purchase_import(payload.file_path, payload.document_no)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/demand-requests/kingdee-purchase-import/latest")
def latest_kingdee_purchase_import_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return latest_kingdee_purchase_export(session)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demand-requests/kingdee-purchase-import/execute")
def execute_kingdee_purchase_import_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    if not KINGDEE_PURCHASE_FILE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在导出或引入请购单，请稍后重试")
    try:
        latest = latest_kingdee_purchase_export(session)
        document_no = latest["document_no"]
        repair_kingdee_purchase_import_file(latest["file_path"])
        set_kingdee_purchase_import_state(session, document_no, KINGDEE_PURCHASE_IMPORTING)
        try:
            result = Win32KingdeePurchaseImportAutomation().execute(Path(latest["file_path"]))
            pr_no = confirmed_import_number(result["message"], document_no)
        except PurchaseImportUncertain as exc:
            result = {"message": str(exc), "file_path": latest["file_path"]}
            pr_no = ""
        except (ValueError, RuntimeError, TimeoutError, OSError):
            set_kingdee_purchase_import_state(session, document_no, KINGDEE_PURCHASE_EXPORTED)
            raise
        if pr_no:
            try:
                confirmed = confirm_kingdee_purchase_import(session, document_no, pr_no)
            except ValueError as exc:
                session.rollback()
                return {**result, "status": "needs_confirmation", "document_no": document_no,
                        "pr_no": pr_no, "writeback_message": f"金蝶已引入 {pr_no}，但未回填：{exc}。请勿重复引入。"}
            return {**result, "document_no": document_no, "pr_no": pr_no, "item_count": confirmed["item_count"]}
        set_kingdee_purchase_import_state(session, document_no, KINGDEE_PURCHASE_IMPORT_UNCONFIRMED)
        return {**result, "status": "needs_confirmation", "document_no": document_no,
                "writeback_message": "未能确认金蝶已引入本批单号，未回填 PR。请先在金蝶核对，勿重复引入。"}
    except (ValueError, RuntimeError, TimeoutError, OSError) as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        KINGDEE_PURCHASE_FILE_LOCK.release()


@app.post("/api/demand-requests/kingdee-purchase-import/confirm")
def confirm_kingdee_purchase_import_api(
    payload: KingdeePurchaseImportConfirmRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not KINGDEE_PURCHASE_FILE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在导出或引入请购单，请稍后重试")
    try:
        return confirm_kingdee_purchase_import(session, payload.document_no, payload.pr_no)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        KINGDEE_PURCHASE_FILE_LOCK.release()


@app.get("/api/purchase-requisitions/summary")
def purchase_requisitions_summary_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    return purchase_requisition_summary(session)


@app.get("/api/projects")
def list_projects_api(
    active_only: bool = False,
    selectable_only: bool = False,
    query: str = "",
    status: str = "",
    limit: int = 1000,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return list_project_rows(
        session,
        active_only=active_only,
        selectable_only=selectable_only,
        query=query,
        status=status,
        limit=limit,
    )


@app.post("/api/projects")
def create_project_api(
    payload: ProjectCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        project = create_managed_project(
            session,
            payload.model_dump(exclude={"operator"}),
            operator=payload.operator,
        )
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return project_to_dict(project)


@app.put("/api/projects/{project_code}")
def update_project_api(
    project_code: str,
    payload: ProjectUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        project = update_managed_project(
            session,
            project_code,
            payload.model_dump(exclude_unset=True, exclude={"operator"}),
            operator=payload.operator,
        )
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return project_to_dict(project)


@app.get("/api/projects/{project_code}")
def get_project_api(project_code: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    code = clean_text(project_code)
    project = session.scalar(select(Project).where(or_(
        Project.project_code == code,
        Project.source_code == code,
    )))
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project_to_dict(project)


@app.get("/api/purchase-requisitions/material-lookup")
def purchase_requisition_material_lookup(
    code: str,
    quantity: str = "1",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码未在后台物料数据库中找到")
    preview = purchase_requisition_item_values(
        session,
        PurchaseRequisitionLineRequest(material_code=material.code, quantity=quantity),
        line_no=1,
    )
    return preview


@app.get("/api/purchase-requisitions/history")
def purchase_requisition_history(limit: int = 200, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(PurchaseRequisitionChange).order_by(PurchaseRequisitionChange.created_at.desc(), PurchaseRequisitionChange.id.desc()).limit(min(limit, 1000))
    ).all()
    return [purchase_requisition_change_to_dict(row) for row in rows]


@app.get("/api/purchase-requisitions")
def list_purchase_requisitions(
    query: str = "",
    status: str = "",
    priority: str = "",
    limit: int = 300,
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = select(PurchaseRequisition)
    if clean_text(query):
        pattern = f"%{clean_text(query)}%"
        stmt = stmt.where(
            or_(
                PurchaseRequisition.request_no.like(pattern),
                PurchaseRequisition.requester.like(pattern),
                PurchaseRequisition.project_no.like(pattern),
                PurchaseRequisition.project_name.like(pattern),
            )
        )
    if clean_text(status):
        stmt = stmt.where(PurchaseRequisition.status == clean_text(status))
    if clean_text(priority):
        stmt = stmt.where(PurchaseRequisition.priority == clean_text(priority))
    stmt = stmt.order_by(PurchaseRequisition.created_at.desc(), PurchaseRequisition.id.desc())
    full_scope = page is not None or bool(option_column)
    rows = session.scalars(stmt if full_scope else stmt.limit(min(limit, 2000))).all()
    payload = [purchase_requisition_to_dict(session, row) for row in rows]
    if full_scope:
        for row in payload:
            row["project_label"] = row.get("project_name") or row.get("purpose", "")
        return filtered_table_page(payload, allowed=set(PurchaseRequisition.__table__.columns.keys()) | {
            "line_count", "shortage_line_count", "project_label"}, column_filters=column_filters,
            sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
            page=page or 1, page_size=page_size)
    return {"rows": payload, "total": len(rows)}


@app.post("/api/purchase-requisitions")
def create_purchase_requisition_api(
    payload: PurchaseRequisitionCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        row = create_purchase_requisition_record(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = purchase_requisition_to_dict(session, row, include_items=True)
    enrich_material_spec_links(session, result.get("items", []), code_field="material_code", lookup_master=True)
    return result


@app.post("/api/purchase-requisitions/import")
async def import_purchase_requisition(
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.post("/api/purchase-requisitions/import-transfer/{transfer_id}")
def import_purchase_requisition_transfer(
    transfer_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = codex_transfer_item(transfer_id, module="purchase_requisition")
    content = Path(item["converted_path"]).read_bytes()
    try:
        payload = read_purchase_requisition_workbook(content, item.get("name") or item.get("source_name") or transfer_id)
        row = create_purchase_requisition_record(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return purchase_requisition_to_dict(session, row, include_items=True)


@app.get("/api/purchase-requisitions/{requisition_id}")
def get_purchase_requisition(requisition_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    row = session.get(PurchaseRequisition, requisition_id)
    if not row:
        raise HTTPException(status_code=404, detail="请购单不存在")
    result = purchase_requisition_to_dict(session, row, include_items=True)
    enrich_material_spec_links(session, result.get("items", []), code_field="material_code", lookup_master=True)
    return result


@app.put("/api/purchase-requisitions/{requisition_id}")
def update_purchase_requisition_api(
    requisition_id: int,
    payload: PurchaseRequisitionCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    row = session.get(PurchaseRequisition, requisition_id)
    if not row:
        raise HTTPException(status_code=404, detail="请购单不存在")
    try:
        row = update_purchase_requisition_record(session, row, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return purchase_requisition_to_dict(session, row, include_items=True)


@app.post("/api/purchase-requisitions/{requisition_id}/status")
def update_purchase_requisition_status_api(
    requisition_id: int,
    payload: PurchaseRequisitionStatusRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    row = session.get(PurchaseRequisition, requisition_id)
    if not row:
        raise HTTPException(status_code=404, detail="请购单不存在")
    try:
        row = set_purchase_requisition_status(session, row, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return purchase_requisition_to_dict(session, row, include_items=True)


@app.get("/api/purchase-requisitions/{requisition_id}/export")
def export_purchase_requisition(requisition_id: int, session: Session = Depends(get_session)) -> StreamingResponse:
    row = session.get(PurchaseRequisition, requisition_id)
    if not row:
        raise HTTPException(status_code=404, detail="请购单不存在")
    try:
        buffer = build_live_purchase_request_workbook(session, purchase_requisition_export_rows(session, row))
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"请购模板导出失败：{exc}") from exc
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(f"{row.request_no}_物料请购单.xlsx"),
    )


@app.get("/api/platform/modules")
def platform_modules(session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    material_count = session.scalar(select(func.count()).select_from(Material)) or 0
    category_count = session.scalar(select(func.count()).select_from(MaterialCategory)) or 0
    bom_rows = session.scalar(select(func.count()).select_from(BomItem)) or 0
    bom_count = session.scalar(select(func.count(func.distinct(BomItem.bom_code))).where(BomItem.bom_code != "")) or 0
    production_order_count = session.scalar(select(func.count()).select_from(ProductionOrder)) or 0
    active_production_order_count = session.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.document_status.not_in(["结案", "关闭"]))
    ) or 0
    management_summary = material_management_summary(session)
    submitted_requisition_count = session.scalar(select(func.count()).select_from(PurchaseRequisition).where(
        PurchaseRequisition.status == "已提交",
    )) or 0
    pending_classification_count = session.scalar(select(func.count()).select_from(MaterialClassificationReview).where(
        MaterialClassificationReview.status.in_(["待审核", "待抽检"]),
    )) or 0
    demand_pending_count = session.scalar(
        select(func.count()).select_from(DemandRequest).where(DemandRequest.status.in_(["待提单", "待审批", "审批中"]))
    ) or 0
    demand_waiting_code_count = session.scalar(
        select(func.count()).select_from(DemandItem).where(DemandItem.status == "待建码")
    ) or 0
    demand_waiting_purchase_count = session.scalar(
        select(func.count()).select_from(DemandItem).where(DemandItem.status == "待请购")
    ) or 0
    latest_bom = session.scalar(select(BomImportBatch).order_by(BomImportBatch.created_at.desc()).limit(1))
    drawing_count = session.scalar(select(func.count()).select_from(Drawing).where(Drawing.deleted_at.is_(None))) or 0
    active_drawing_count = session.scalar(select(func.count()).select_from(Drawing).where(Drawing.deleted_at.is_(None), Drawing.status == "已生效")) or 0
    transfer_items = load_codex_transfer_registry()
    return [
        {
            "id": "codex-transfer",
            "title": "Codex文件中转导入",
            "description": "将经授权导出的标准工作簿转换为统一格式，供物料编码、BOM、物料管理等模块选择使用。",
            "path": "/codex-transfer",
            "metrics": [
                {"label": "中转文件", "value": len(transfer_items)},
                {"label": "可用模块", "value": len({module for item in transfer_items for module in codex_transfer_modules(item)})},
            ],
            "status": "已接入",
        },
        {
            "id": "new-material-coding",
            "title": "新增物料编码",
            "description": "统一维护物料主数据、编码规则、新增物料汇总、智能分类审核与分类知识规则。",
            "path": "/material",
            "metrics": [
                {"label": "物料代码", "value": material_count},
                {"label": "分类类型", "value": category_count},
                {"label": "待分类审核", "value": pending_classification_count},
            ],
            "status": "编码与分类",
        },
        {
            "id": "material-requisition",
            "title": "物料需求请购",
            "description": "物料需求登记、金蝶请购与采购系统交接。",
            "path": "/material-requisition",
            "metrics": [
                {"label": "待提单", "value": demand_pending_count},
                {"label": "待确认编码", "value": demand_waiting_code_count},
                {"label": "待生成请购", "value": demand_waiting_purchase_count},
                {"label": "已提交请购", "value": submitted_requisition_count},
            ],
            "status": "需求与请购",
        },
        {
            "id": "bom",
            "title": "BOM管理系统",
            "description": "BOM明细导入、查询、筛选和导出，支持后续继续扩展版本、变更和审批模板。",
            "path": "/bom",
            "metrics": [
                {"label": "BOM明细", "value": bom_rows},
                {"label": "BOM数量", "value": bom_count},
            ],
            "latest_import": bom_import_batch_to_dict(latest_bom) if latest_bom else None,
            "status": "已接入",
        },
        {
            "id": "mrp",
            "title": "MRP物料需求运算",
            "description": "按多级BOM展开末级物料，扣减库存与在途后得到净需求，批准后生成物料请购单。",
            "path": "/mrp",
            "metrics": [
                {"label": "运算记录", "value": session.scalar(select(func.count()).select_from(MrpRun)) or 0},
                {"label": "待复核", "value": session.scalar(select(func.count()).select_from(MrpRun).where(MrpRun.status == "待复核")) or 0},
            ],
            "status": "计划与请购",
        },
        {
            "id": "drawings",
            "title": "物料图纸管控",
            "description": "以图号关联物料主数据，支持 PDF 在线预览、版本留存、审核生效和一图一料异常控制。",
            "path": "/drawings",
            "metrics": [
                {"label": "图号总数", "value": drawing_count},
                {"label": "已生效", "value": active_drawing_count},
            ],
            "status": "工程数据",
        },
        {
            "id": "production-orders",
            "title": "生产工单",
            "description": "同步金蝶生产任务单，补充生产控制信息，联动产品BOM并导出电子工单。",
            "path": "/production-orders",
            "metrics": [
                {"label": "工单总数", "value": production_order_count},
                {"label": "未结案", "value": active_production_order_count},
            ],
            "status": "生产执行",
        },
        {
            "id": "material-management",
            "title": "物料管理系统",
            "description": "基于物料表和中转来源，跟踪已请购、在途、待入库、库存、已分配、辅料标签及呆滞状态。",
            "path": "/material-management",
            "metrics": [
                {"label": "管理涉及物料", "value": management_summary["active_materials"]},
                {"label": "辅料标签", "value": management_summary["auxiliary_count"]},
                {"label": "呆滞物料", "value": management_summary["stale_count"]},
            ],
            "status": "已接入",
        },
        {
            "id": "aging-analysis",
            "title": "库龄分析模块",
            "description": "读取库龄分析表，汇总各库龄段数量、货值、>360天呆滞状态和处理方案。",
            "path": "/aging-analysis",
            "metrics": [
                {"label": "呆滞物料", "value": management_summary["stale_count"]},
                {"label": "总货值", "value": management_summary["inventory_value_total"]},
            ],
            "status": "已接入",
        },
    ]


PRODUCTION_ORDER_EDITABLE_FIELDS = (
    "project_no",
    "project_name",
    "serial_no",
    "material_attr",
    "production_type",
    "production_workshop",
    "batch_no",
    "over_receipt_ratio",
    "under_receipt_ratio",
    "demand_review_no",
    "drawing_no",
    "sop_no",
    "issued_date",
    "maker",
    "owner",
    "work_order_remark",
    "attachments",
)


def production_order_to_dict(
    session: Session,
    row: ProductionOrder,
    bom_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bom = bom_reference or production_order_bom_reference(session, row)
    project_reference = resolve_project_reference(session, row.project_no, row.project_name)
    return {
        "id": row.id,
        "work_order_no": row.work_order_no,
        "document_status": row.document_status,
        "material_code": row.material_code,
        "material_name": row.material_name,
        "spec": row.spec,
        "unit": row.unit,
        "planned_quantity": row.planned_quantity,
        "planned_start_date": row.planned_start_date,
        "planned_finish_date": row.planned_finish_date,
        "closed_at": row.closed_at,
        "bom_code": row.bom_code,
        "cost_object": row.cost_object,
        "sales_order_no": row.sales_order_no,
        "source_remark": row.source_remark,
        "project_no": row.project_no,
        "project_name": row.project_name,
        "project_match_status": "已关联" if project_reference["matched"] else ("待关联" if row.project_name or row.project_no else "未填写"),
        "project_match_message": project_reference["message"],
        "serial_no": row.serial_no,
        "material_attr": row.material_attr,
        "production_type": row.production_type,
        "production_workshop": row.production_workshop,
        "batch_no": row.batch_no,
        "over_receipt_ratio": row.over_receipt_ratio,
        "under_receipt_ratio": row.under_receipt_ratio,
        "demand_review_no": row.demand_review_no,
        "drawing_no": row.drawing_no,
        "sop_no": row.sop_no,
        "issued_date": row.issued_date,
        "maker": row.maker,
        "owner": row.owner,
        "work_order_remark": row.work_order_remark,
        "attachments": row.attachments,
        "manual_override": bool(row.manual_override),
        "source_file": row.source_file,
        "source_sheet": row.source_sheet,
        "source_row": row.source_row,
        "imported_at": row.imported_at.isoformat(timespec="seconds") if row.imported_at else "",
        "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else "",
        "bom_reference": bom,
    }


@app.get("/api/public/production-orders")
@app.get("/api/production-orders")
def list_production_orders_api(
    query: str = "",
    status: str = "",
    bom_match: str = "",
    limit: int = 1000,
    issue_status: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = select(ProductionOrder).order_by(
        ProductionOrder.planned_start_date.desc(),
        ProductionOrder.work_order_no.desc(),
    )
    term = clean_text(query)
    if term:
        pattern = f"%{term}%"
        stmt = stmt.where(or_(
            ProductionOrder.work_order_no.ilike(pattern),
            ProductionOrder.material_code.ilike(pattern),
            ProductionOrder.material_name.ilike(pattern),
            ProductionOrder.spec.ilike(pattern),
            ProductionOrder.bom_code.ilike(pattern),
            ProductionOrder.project_no.ilike(pattern),
            ProductionOrder.project_name.ilike(pattern),
            ProductionOrder.serial_no.ilike(pattern),
            ProductionOrder.sales_order_no.ilike(pattern),
            ProductionOrder.work_order_no.in_(select(ProductionMaterialIssue.work_order_no).where(
                ProductionMaterialIssue.issue_no.ilike(pattern),
            )),
        ))
    if clean_text(status):
        stmt = stmt.where(ProductionOrder.document_status == clean_text(status))
    full_scope = page is not None or bool(option_column)
    rows = list(session.scalars(stmt if full_scope else stmt.limit(min(max(limit, 1), 5000))).all())
    all_rows = list(session.scalars(select(ProductionOrder)).all())
    bom_index = production_order_bom_reference_index(list(session.scalars(select(BomHeader)).all()))
    references = {
        row.id: production_order_bom_reference(session, row, bom_index)
        for row in all_rows
    }
    payload = [production_order_to_dict(session, row, references[row.id]) for row in rows]
    issue_index = issue_summary_index(session)
    for row in payload:
        row["issue_summary"] = issue_index.get(clean_text(row["work_order_no"]).upper(), empty_issue_summary())
        row["issue_no"] = row["issue_summary"]["issue_no"]
    if clean_text(issue_status) == "未领齐":
        payload = [row for row in payload if row["issue_summary"]["shortage_lines"] > 0]
    elif clean_text(issue_status):
        payload = [row for row in payload if row["issue_summary"]["status"] == clean_text(issue_status)]
    if clean_text(bom_match) == "matched":
        payload = [row for row in payload if row["bom_reference"]["matched"]]
    elif clean_text(bom_match) == "unmatched":
        payload = [row for row in payload if not row["bom_reference"]["matched"]]
    pagination = {}
    if full_scope:
        for row in payload:
            row["issue_status"] = row["issue_summary"]["status"]
        pagination = filtered_table_page(payload, allowed=set(ProductionOrder.__table__.columns.keys()) | {"issue_status", "issue_no"},
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page or 1, page_size=page_size)
        if option_column:
            return pagination
    status_counts = [
        {"status": value or "未填写", "count": count}
        for value, count in session.execute(
            select(ProductionOrder.document_status, func.count())
            .group_by(ProductionOrder.document_status)
            .order_by(ProductionOrder.document_status)
        ).all()
    ]
    matched_bom_count = sum(1 for row in all_rows if references[row.id]["matched"])
    enrich_material_spec_links(session, pagination.get("rows", payload), code_field="material_code", lookup_master=True)
    return {
        "rows": payload,
        "total": len(payload),
        "database_total": len(all_rows),
        "status_counts": status_counts,
        "matched_bom_count": matched_bom_count,
        "unmatched_bom_count": len(all_rows) - matched_bom_count,
        "shortage_order_count": sum(
            issue_index.get(clean_text(row.work_order_no).upper(), {}).get("shortage_lines", 0) > 0 for row in all_rows
        ),
        **pagination,
    }


@app.get("/api/public/production-orders/{order_id}/material-issues")
@app.get("/api/production-orders/{order_id}/material-issues")
def production_order_material_issues_api(
    order_id: int, query: str = "", only_shortage: bool = False, page: int = 1, page_size: int = 100,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    order = session.get(ProductionOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    allowed = {"material_code", "material_name", "spec", "unit", "required_quantity", "issued_quantity",
               "unissued_quantity", "status", "requested_qty", "in_transit_qty", "pending_inbound_qty",
               "stock_qty", "warehouse_stock_text"}
    result = list_order_material_issues(
        session, order, query=query, only_shortage=only_shortage, include_all=True,
    )
    enrich_production_material_rows(session, result["rows"], shortage_supply_only=True)
    result.update(filtered_table_page(result["rows"], allowed=allowed, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
        page=page, page_size=page_size))
    if option_column:
        return {key: result[key] for key in ("column", "values", "matched_rows")}
    return result


@app.get("/api/public/production-orders/{order_id}/material-issues/filter-options")
@app.get("/api/production-orders/{order_id}/material-issues/filter-options")
def production_order_material_issue_filter_options_api(
    order_id: int, column: str, query: str = "", only_shortage: bool = False,
    column_filters: str = "", session: Session = Depends(get_session),
) -> dict[str, Any]:
    allowed = {"material_code", "material_name", "spec", "unit", "required_quantity", "issued_quantity",
               "unissued_quantity", "status", "requested_qty", "in_transit_qty", "pending_inbound_qty",
               "stock_qty", "warehouse_stock_text"}
    if column not in allowed:
        raise HTTPException(status_code=400, detail=f"不支持筛选列：{column}")
    order = session.get(ProductionOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    try:
        filters = parse_column_filters(column_filters, allowed)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filters.pop(column, None)
    result = list_order_material_issues(
        session, order, query=query, only_shortage=only_shortage, include_all=True,
    )
    enrich_production_material_rows(session, result["rows"], shortage_supply_only=True)
    rows = [row for row in result["rows"] if row_matches_column_filters(row, filters)]
    return {"column": column, "values": column_filter_values(rows, column), "matched_rows": len(rows)}


def enrich_production_material_rows(
    session: Session, detail_rows: list[dict[str, Any]], *, shortage_supply_only: bool = False,
) -> None:
    conditions = material_condition_index(session, [row["material_code"] for row in detail_rows
        if not shortage_supply_only or row.get("status") == "欠料"])
    condition_by_key = {
        normalize(code): value
        for code, value in conditions.items()
        if normalize(code)
    }
    drawing_index = public_drawing_preview_index(session, detail_rows)
    for row in detail_rows:
        condition = condition_by_key.get(normalize(row["material_code"]), {})
        drawing_value = clean_text(row.get("drawing_no") or row.get("spec"))
        row["material_condition"] = {
            "requested_qty": clean_text(condition.get("requested_qty")) or "0",
            "in_transit_qty": clean_text(condition.get("in_transit_qty")) or "0",
            "pending_inbound_qty": clean_text(condition.get("pending_inbound_qty")) or "0",
            "stock_qty": clean_text(condition.get("stock_qty")) or "0",
            "location_text": clean_text(condition.get("location_text")) or "无库位明细",
            "warehouse_stock_text": clean_text(condition.get("warehouse_stock_text")) or "无库存",
        }
        if shortage_supply_only and row.get("status") != "欠料":
            row["material_condition"] = dict.fromkeys(row["material_condition"], "")
        row["drawing_preview_url"] = drawing_index.get(drawing_no_key(drawing_value), "")


@app.get("/api/public/production-orders/material-shortages")
@app.get("/api/production-orders/material-shortages")
def production_material_shortages_api(
    query: str = "", page: int = 1, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    allowed = {"work_order_no", "project_name", "product_name", "issue_no", "material_code", "material_name",
               "spec", "unit", "required_quantity", "issued_quantity", "unissued_quantity", "requested_qty",
               "in_transit_qty", "pending_inbound_qty", "stock_qty", "warehouse_stock_text", "imported_at"}
    result = list_material_shortages(session, query=query, include_all=True)
    enrich_production_material_rows(session, result["rows"])
    paged = filtered_table_page(result["rows"], allowed=allowed, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
        page=page, page_size=page_size)
    if option_column:
        return paged
    if column_filters:
        filters = parse_column_filters(column_filters, allowed)
        scope = [row for row in result["rows"] if row_matches_column_filters(row, filters)]
        refs = [ref for row in scope for ref in row.get("order_refs", [])]
        result["summary"] = {"material_count": paged["total"],
            "order_count": len({ref["work_order_no"] for ref in refs}),
            "unmatched_order_count": len({ref["work_order_no"] for ref in refs if not ref.get("order_id")})}
    else:
        scope = result["rows"]
        refs = [ref for row in scope for ref in row.get("order_refs", [])]
    order_ids = {ref["order_id"] for ref in refs if ref.get("order_id")}
    orders = session.scalars(select(ProductionOrder).where(ProductionOrder.id.in_(order_ids))).all() if order_ids else []
    result["products"] = list({(row.material_code, row.material_name, row.spec): production_product_context(row) for row in orders}.values())
    result["header"] = {
        "work_order_no": sorted({ref["work_order_no"] for ref in refs}),
        "issue_no": sorted({value for row in scope for value in clean_text(row.get("issue_no")).split("、") if value}),
        "bom_code": sorted({clean_text(row.bom_code) for row in orders if clean_text(row.bom_code)}),
        "project_name": sorted({value for row in scope for value in clean_text(row.get("project_name")).split("、") if value}),
    }
    result.update(paged)
    return result


@app.get("/api/public/production-orders/material-shortages/filter-options")
@app.get("/api/production-orders/material-shortages/filter-options")
def production_material_shortage_filter_options_api(
    column: str, query: str = "", column_filters: str = "", session: Session = Depends(get_session),
) -> dict[str, Any]:
    allowed = {"work_order_no", "project_name", "product_name", "issue_no", "material_code", "material_name",
               "spec", "unit", "required_quantity", "issued_quantity", "unissued_quantity", "requested_qty",
               "in_transit_qty", "pending_inbound_qty", "stock_qty", "warehouse_stock_text", "imported_at"}
    if column not in allowed:
        raise HTTPException(status_code=400, detail=f"不支持筛选列：{column}")
    try:
        filters = parse_column_filters(column_filters, allowed)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filters.pop(column, None)
    result = list_material_shortages(session, query=query, include_all=True)
    enrich_production_material_rows(session, result["rows"])
    rows = [row for row in result["rows"] if row_matches_column_filters(row, filters)]
    return {"column": column, "values": column_filter_values(rows, column), "matched_rows": len(rows)}


def production_product_context(order: ProductionOrder) -> dict[str, str]:
    return {key: clean_text(getattr(order, key)) for key in ("material_code", "material_name", "spec")}


def production_detail_context(
    orders: list[ProductionOrder], issues: list[ProductionMaterialIssue],
) -> dict[str, list[str]]:
    return {
        "work_order_no": sorted({clean_text(row.work_order_no) for row in orders if clean_text(row.work_order_no)}),
        "issue_no": sorted({clean_text(row.issue_no) for row in issues if clean_text(row.issue_no)}),
        "bom_code": sorted({clean_text(row.bom_code) for row in orders if clean_text(row.bom_code)}),
        "project_name": sorted({clean_text(row.project_name) for row in [*orders, *issues] if clean_text(row.project_name)}),
    }


def production_comparison_expected_rows(
    session: Session, reference: dict[str, Any], mode: str, current_headers: list[BomHeader],
    *, resolved_source_rows: list[Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    stored = resolved_source_rows if resolved_source_rows is not None else session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.id),
    ).all()
    selected_headers = dict(production_order_bom_reference_index(current_headers)["structure"])
    selected_headers[reference["structure_code"]] = session.get(BomHeader, reference["header_id"])
    stored = [row for row in stored if (
        row.bom_header_id == selected_headers[clean_text(row.bom_code) or clean_text(row.parent_code)].id
        if (clean_text(row.bom_code) or clean_text(row.parent_code)) in selected_headers
        else row.bom_header_id is None
    )]
    jump_codes = {
        code for code, definition in selected_headers.items() if clean_text(definition.jump_layer) in {"是", "开"}
    }
    if mode == "direct":
        # Follow only phantom modules; ordinary modules are issued as assemblies.
        terminal_codes = {clean_text(row.bom_code) or clean_text(row.parent_code) for row in stored} - jump_codes
    else:
        terminal_codes = {code for code, definition in selected_headers.items() if definition.module_as_terminal} - jump_codes
    resolved = [copy(row) for row in stored] if resolved_source_rows is not None else resolve_bom_rows(session, stored)
    for item in resolved:
        code = clean_text(item.bom_code) or clean_text(item.parent_code)
        if code != reference["structure_code"] and code in selected_headers:
            module_base = parse_quantity_decimal(selected_headers[code].product_quantity)
            amount = parse_quantity_decimal(item.quantity)
            item.quantity = format_decimal(amount / module_base) if (
                amount is not None and module_base is not None and module_base > 0
            ) else ""
    expanded = build_bom_multilevel(resolved, reference["structure_code"], 100000, terminal_codes)
    if not expanded["exists"]:
        return [], ["当前关联BOM没有可用于对比的明细"]
    if expanded["issues"] or expanded["limited"]:
        return [], ["BOM存在循环引用或超出明细上限，请修复后再对比"]
    missing_jump_children = sorted({
        clean_text(row["child_code"]) for row in expanded["rows"]
        if not row["has_bom"] and clean_text(row["child_code"]) in jump_codes
    })
    if missing_jump_children:
        return [], [f"跳层物料缺少可用BOM子项，暂无法对比：{'、'.join(missing_jump_children)}"]
    expected = [{"material_code": row["child_code"], "material_name": row["child_name"],
                 "spec": row["child_spec"], "unit": row["unit"],
                 "quantity": row["quantity"] if row["level"] == 1 and mode == "direct" else row["cumulative_quantity"]}
                for row in expanded["rows"] if not row["has_bom"] or row["module_as_terminal"]]
    return expected, []


def production_cross_comparison_data(session: Session, order_ids: str, mode: str) -> dict[str, Any]:
    if mode not in {"direct", "terminal"}:
        raise HTTPException(status_code=400, detail="请选择按跳层投料或展开末级对比")
    try:
        ids = list(dict.fromkeys(int(value) for value in order_ids.split(",") if value.strip()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="工单选择无效") from exc
    if not 2 <= len(ids) <= 50:
        raise HTTPException(status_code=400, detail="请选择2至50张共用同一BOM的已下达未结案工单")
    found = {row.id: row for row in session.scalars(select(ProductionOrder).where(ProductionOrder.id.in_(ids))).all()}
    if len(found) != len(ids):
        raise HTTPException(status_code=400, detail="部分工单已不存在，请刷新后重选")
    orders = [found[key] for key in ids]
    excluded = [row.work_order_no for row in orders if not is_open_released_order(row.document_status)]
    if excluded:
        raise HTTPException(status_code=400, detail=f"仅可横向对比已下达未结案工单，请取消：{'、'.join(excluded)}")
    headers = session.scalars(select(BomHeader).where(
        BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all()
    index = production_order_bom_reference_index(headers)
    refs = [production_order_bom_reference(session, row, index) for row in orders]
    for row, ref in zip(orders, refs):
        if not ref["matched"] or (clean_text(row.bom_code) and clean_text(row.bom_code) not in {
            ref.get("kingdee_bom_code"), ref.get("structure_code"),
        }):
            raise HTTPException(status_code=400, detail=f"{row.work_order_no} 的BOM代码未准确匹配，请先核对绑定")
    if len({ref["header_id"] for ref in refs}) != 1 or len({clean_text(row.material_code) for row in orders}) != 1:
        raise HTTPException(status_code=400, detail="所选工单必须属于同一产品并共用同一BOM版本")
    header = session.get(BomHeader, refs[0]["header_id"])
    base = parse_quantity_decimal(header.product_quantity)
    if base is None or base <= 0:
        raise HTTPException(status_code=400, detail="BOM基准数量无效，请先核对")
    expected, warnings = production_comparison_expected_rows(session, refs[0], mode, headers)
    if warnings:
        raise HTTPException(status_code=400, detail="；".join(warnings))
    issue_rows = session.scalars(select(ProductionMaterialIssue).where(
        ProductionMaterialIssue.work_order_no.in_([clean_text(row.work_order_no).upper() for row in orders]),
    )).all()
    by_order: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in issue_rows:
        by_order[clean_text(row.work_order_no).upper()].append({field: getattr(row, field) for field in (
            "material_code", "material_name", "spec", "unit", "required_quantity", "issue_no",
        )})
    payloads = [{"id": row.id, "work_order_no": row.work_order_no, "planned_quantity": row.planned_quantity,
                 "project_name": row.project_name, "document_status": row.document_status,
                 "issues": by_order[clean_text(row.work_order_no).upper()]} for row in orders]
    try:
        result = compare_work_orders(expected, payloads, base)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    columns = [["change_type", "变更类型"], ["material_code", "物料代码"], ["material_name", "名称"],
               ["spec", "规格型号"], ["bom_quantity", "BOM用量/台"], ["bom_units", "BOM单位"]]
    for row in orders:
        columns += [[f"order_{row.id}_quantity", row.work_order_no]]
    columns += [["suggested_quantity", f"建议BOM用量（基准{format_decimal(base)}）"], ["suggested_unit", "建议单位"],
                ["status", "核对结果"], ["reason", "变更/异常原因"], ["issue_no", "投料单号"]]
    return result | {"reference": refs[0], "base_quantity": format_decimal(base), "mode": mode, "columns": columns,
                     "product": production_product_context(orders[0]), "header": production_detail_context(orders, issue_rows),
                     "orders": [{key: value for key, value in item.items() if key != "issues"} for item in payloads]}


def production_cross_filtered_rows(
    body: dict[str, Any], query: str, only_differences: bool,
) -> list[dict[str, Any]]:
    term = clean_text(query).casefold()
    return [row for row in body["rows"] if (not only_differences or row["change_type"] != "无需变更")
            and (not term or term in " ".join(str(value) for value in row.values()).casefold())]


@app.get("/api/public/production-orders/bom-comparison-summary")
@app.get("/api/production-orders/bom-comparison-summary")
def production_bom_comparison_summary_api(
    mode: str = "direct", query: str = "", page: int = 1, page_size: int = 100,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if mode not in {"direct", "terminal"}:
        raise HTTPException(status_code=400, detail="请选择按跳层投料或展开末级对比")
    columns = [["change_type", "工程变更类型"], ["work_order_no", "工单号"], ["document_status", "工单状态"],
               ["product_code", "产品代码"], ["product_name", "产品名称"], ["product_spec", "产品规格"],
               ["project_name", "项目"], ["bom_code", "BOM代码"], ["issue_no", "投料单号"],
               ["material_code", "物料代码"], ["material_name", "物料名称"], ["spec", "规格型号"],
               ["unit", "单位"], ["expected_quantity", "理论应发"], ["required_quantity", "投料应发"],
               ["difference_quantity", "差额"], ["bom_units", "BOM单位"], ["issue_units", "投料单位"],
               ["status", "对比结果"]]
    orders = session.scalars(select(ProductionOrder).order_by(ProductionOrder.work_order_no)).all()
    headers = session.scalars(select(BomHeader).where(
        BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all()
    reference_index = production_order_bom_reference_index(headers)
    header_by_id = {header.id: header for header in headers}
    order_nos = {clean_text(order.work_order_no).upper() for order in orders}
    issues_by_order: dict[str, list[ProductionMaterialIssue]] = defaultdict(list)
    for issue in session.scalars(select(ProductionMaterialIssue)).all():
        key = clean_text(issue.work_order_no).upper()
        if key in order_nos:
            issues_by_order[key].append(issue)
    # Reuse each BOM expansion across orders, but reconcile each order's own production quantity.
    expected_cache: dict[int, tuple[list[dict[str, Any]], list[str]]] = {}
    resolved_source_rows = None
    rows, warnings = [], []
    checked_orders = 0
    for order in orders:
        reference = production_order_bom_reference(session, order, reference_index)
        if not reference["matched"]:
            warnings.append(f"{order.work_order_no}：{reference['message']}")
            continue
        actual = issues_by_order[clean_text(order.work_order_no).upper()]
        if not actual:
            warnings.append(f"{order.work_order_no}：无投料记录，暂无法对比")
            continue
        factor = parse_quantity_decimal(order.planned_quantity)
        base = parse_quantity_decimal(header_by_id[reference["header_id"]].product_quantity)
        if factor is None or factor <= 0 or base is None or base <= 0:
            warnings.append(f"{order.work_order_no}：工单生产数量或BOM基准数量无效，请先核对")
            continue
        if reference["header_id"] not in expected_cache:
            if resolved_source_rows is None:
                stored = session.scalars(select(BomItem).where(bom_management_item_condition()).order_by(BomItem.id)).all()
                resolved_source_rows = resolve_bom_rows(session, stored)
            expected_cache[reference["header_id"]] = production_comparison_expected_rows(
                session, reference, mode, headers, resolved_source_rows=resolved_source_rows,
            )
        expected, source_warnings = expected_cache[reference["header_id"]]
        if source_warnings:
            warnings.extend(f"{order.work_order_no}：{warning}" for warning in source_warnings)
            continue
        checked_orders += 1
        context = production_detail_context([order], actual)
        issue_no = context["issue_no"][0] if len(context["issue_no"]) == 1 else ""
        if len(context["issue_no"]) > 1:
            issue_no = "投料单号异常"
            warnings.append(f"{order.work_order_no}：对应多个投料单号，请核对来源数据")
        differences = reconcile_materials(expected, [{field: getattr(issue, field) for field in (
            "material_code", "material_name", "spec", "unit", "required_quantity", "issue_no",
        )} for issue in actual], factor / base)
        rows.extend({**item, "order_id": order.id, "work_order_no": order.work_order_no,
                     "document_status": clean_text(order.document_status), "product_code": clean_text(order.material_code),
                     "product_name": clean_text(order.material_name), "product_spec": clean_text(order.spec),
                     "project_name": "、".join(context["project_name"]), "issue_no": issue_no,
                     "bom_code": reference["kingdee_bom_code"] or reference["structure_code"]}
                    for item in differences if item["status"] != "一致")
    change_order = {kind: index for index, kind in enumerate(("删除", "修改", "新增"))}
    rows.sort(key=lambda row: (change_order[row["change_type"]], row["product_code"], row["work_order_no"], row["material_code"]))
    term = clean_text(query).casefold()
    filtered = [row for row in rows if not term or term in " ".join(str(value) for value in row.values()).casefold()]
    paged = filtered_table_page(filtered, allowed={key for key, _ in columns}, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column, page=page, page_size=page_size)
    if option_column:
        return paged
    enrich_material_spec_links(session, paged["rows"], code_field="material_code", lookup_master=True)
    return paged | {"columns": columns, "mode": mode, "warnings": warnings, "total_orders": len(orders),
                    "checked_orders": checked_orders, "different_orders": len({row["order_id"] for row in rows}),
                    "change_summary": dict(Counter(row["change_type"] for row in rows))}


@app.get("/api/public/production-orders/bom-cross-comparison")
@app.get("/api/production-orders/bom-cross-comparison")
def production_bom_cross_comparison_api(
    order_ids: str = "", mode: str = "direct", query: str = "", only_differences: bool = True,
    page: int = 1, page_size: int = 100, column_filters: str = "", sort_field: str = "",
    sort_direction: str = "", option_column: str = "", session: Session = Depends(get_session),
) -> dict[str, Any]:
    result = production_cross_comparison_data(session, order_ids, mode)
    paged = filtered_table_page(production_cross_filtered_rows(result, query, only_differences),
        allowed={key for key, _ in result["columns"]}, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column, page=page, page_size=page_size)
    if not option_column:
        enrich_material_spec_links(session, paged["rows"], code_field="material_code", lookup_master=True)
    return paged if option_column else result | paged


@app.get("/api/public/production-orders/bom-cross-comparison/groups")
@app.get("/api/production-orders/bom-cross-comparison/groups")
def production_bom_cross_groups_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    headers = session.scalars(select(BomHeader).where(
        BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all()
    index = production_order_bom_reference_index(headers)
    groups: dict[tuple[str, int], dict[str, Any]] = {}
    for row in session.scalars(select(ProductionOrder).order_by(ProductionOrder.work_order_no)).all():
        if not is_open_released_order(row.document_status):
            continue
        ref = production_order_bom_reference(session, row, index)
        if not ref["matched"] or (clean_text(row.bom_code) and clean_text(row.bom_code) not in {
            ref["kingdee_bom_code"], ref["structure_code"],
        }):
            continue
        group = groups.setdefault((clean_text(row.material_code), ref["header_id"]), {
            "product": production_product_context(row), "reference": ref, "seed_order_id": row.id, "order_ids": [],
        })
        group["order_ids"].append(row.id)
    return {"groups": list(groups.values())}


@app.get("/api/public/production-orders/bom-cross-comparison/inconsistencies")
@app.get("/api/production-orders/bom-cross-comparison/inconsistencies")
def production_bom_cross_inconsistencies_api(
    query: str = "", page: int = 1, page_size: int = 100,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    columns = [["product_code", "产品代码"], ["product_name", "产品名称"], ["product_spec", "产品规格"],
               ["bom_code", "BOM代码"], ["material_code", "物料代码"], ["material_name", "物料名称"],
               ["spec", "规格型号"], ["order_quantities", "工单有效投料用量/台"],
               ["project_name", "项目"], ["issue_no", "投料单号"], ["status", "核对结果"], ["reason", "原因"]]
    groups = [group for group in production_bom_cross_groups_api(session)["groups"] if len(group["order_ids"]) >= 2]
    order_ids = {order_id for group in groups for order_id in group["order_ids"]}
    orders = {order.id: order for order in session.scalars(select(ProductionOrder).where(ProductionOrder.id.in_(order_ids))).all()}
    issues_by_order: dict[str, list[dict[str, Any]]] = defaultdict(list)
    issue_rows = session.scalars(select(ProductionMaterialIssue).where(
        ProductionMaterialIssue.work_order_no.in_([clean_text(order.work_order_no).upper() for order in orders.values()]),
    )).all() if orders else []
    for issue in issue_rows:
        issues_by_order[clean_text(issue.work_order_no).upper()].append({field: getattr(issue, field) for field in (
            "material_code", "material_name", "spec", "unit", "required_quantity", "issue_no",
        )})
    rows, warnings = [], []
    checked_groups = 0
    for group in groups:
        product = group["product"]
        group_orders = [orders[order_id] for order_id in group["order_ids"]]
        payloads = [{"id": order.id, "work_order_no": order.work_order_no, "planned_quantity": order.planned_quantity,
                     "issues": issues_by_order[clean_text(order.work_order_no).upper()]} for order in group_orders]
        try:
            # Only compare work orders here; BOM-only changes are outside this summary.
            body = compare_work_orders([], payloads, Decimal(1))
        except ValueError as exc:
            warnings.append(f"{product['material_code']}：{exc}")
            continue
        checked_groups += 1
        warnings.extend(f"{product['material_code']}：{warning}" for warning in body["warnings"])
        for item in body["rows"]:
            if not item["order_inconsistent"]:
                continue
            quantities = []
            for order in payloads:
                prefix = f"order_{order['id']}"
                quantities.append(f"{order['work_order_no']}：{item[prefix + '_quantity']} {item[prefix + '_unit']}".strip())
            rows.append({**item, "product_code": product["material_code"], "product_name": product["material_name"],
                         "product_spec": product["spec"], "bom_code": group["reference"]["kingdee_bom_code"] or group["reference"]["structure_code"],
                         "project_name": "、".join(sorted({clean_text(order.project_name) for order in group_orders if clean_text(order.project_name)})),
                         "order_quantities": "；".join(quantities),
                         "seed_order_id": group["seed_order_id"]})
    term = clean_text(query).casefold()
    filtered = [row for row in rows if not term or term in " ".join(str(value) for value in row.values()).casefold()]
    paged = filtered_table_page(filtered, allowed={key for key, _ in columns}, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column, page=page, page_size=page_size)
    if not option_column:
        enrich_material_spec_links(session, paged["rows"], code_field="material_code", lookup_master=True)
    return paged if option_column else paged | {"columns": columns, "warnings": warnings,
        "checked_groups": checked_groups, "inconsistent_groups": len({row["seed_order_id"] for row in rows})}


@app.get("/api/public/production-orders/bom-cross-comparison/candidates")
@app.get("/api/production-orders/bom-cross-comparison/candidates")
def production_bom_cross_candidates_api(order_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    seed = session.get(ProductionOrder, order_id)
    if seed is None or not is_open_released_order(seed.document_status):
        raise HTTPException(status_code=400, detail="请选择一张已下达未结案的工单")
    headers = session.scalars(select(BomHeader).where(
        BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all()
    index = production_order_bom_reference_index(headers)
    ref = production_order_bom_reference(session, seed, index)
    if not ref["matched"]:
        raise HTTPException(status_code=400, detail="所选工单尚未关联有效BOM")
    candidates = []
    for row in session.scalars(select(ProductionOrder).where(
        ProductionOrder.material_code == seed.material_code,
    ).order_by(ProductionOrder.work_order_no)).all():
        match = production_order_bom_reference(session, row, index)
        if is_open_released_order(row.document_status) and match.get("header_id") == ref["header_id"] and (
            not clean_text(row.bom_code) or clean_text(row.bom_code) in {ref["kingdee_bom_code"], ref["structure_code"]}
        ):
            candidates.append({"id": row.id, "work_order_no": row.work_order_no, "planned_quantity": row.planned_quantity,
                               "bom_code": clean_text(row.bom_code), "project_name": row.project_name,
                               "document_status": row.document_status})
    return {"orders": candidates, "reference": ref, "product": production_product_context(seed),
            "product_name": seed.material_name, "product_spec": seed.spec}


@app.get("/api/public/production-orders/bom-cross-comparison/export")
@app.get("/api/production-orders/bom-cross-comparison/export")
def production_bom_cross_export_api(
    order_ids: str = "", mode: str = "direct", query: str = "", only_differences: bool = True,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", changes_only: bool = False,
    session: Session = Depends(get_session),
):
    body = production_cross_comparison_data(session, order_ids, mode)
    # Eligibility is checked on all selected orders before any view filters.
    if changes_only and not body["can_export_changes"]:
        raise HTTPException(status_code=400, detail="工单仍有待核对项、缺少投料记录或无须变更，请先统一有效投料后再导出工程变更建议")
    rows = production_cross_filtered_rows(body, query, only_differences)
    paged = filtered_table_page(rows, allowed={key for key, _ in body["columns"]}, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, page=1, page_size=max(1, len(rows)), max_page_size=max(1, len(rows)))
    rows = [row for row in paged["rows"] if not changes_only or row["change_type"] in {"删除", "修改", "新增"}]
    if not rows:
        raise HTTPException(status_code=400, detail="当前筛选范围没有可导出的明细")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "工程变更建议" if changes_only else "工单横向对比"
    export_columns = []
    for key, label in body["columns"]:
        is_order = key.startswith("order_") and key.endswith("_quantity")
        export_columns.append([key, label + " 用量/台" if is_order else label])
        if is_order:
            export_columns.append([key.removesuffix("_quantity") + "_unit", label + " 投料单位"])
    sheet.append([label for _, label in export_columns])
    for row in rows:
        # Text cells prevent material codes or imported content becoming Excel formulas.
        sheet.append([str(row.get(key, "")) for key, _ in export_columns])
        for cell in sheet[sheet.max_row]:
            cell.data_type = "s"
    sheet.freeze_panes = "E2"
    sheet.auto_filter.ref = sheet.dimensions
    style_bom_table_sheet(sheet)
    scope = workbook.create_sheet("工单范围")
    scope.append(["BOM代码", "BOM版本", "BOM基准数量", "工单号", "工单状态", "生产数量", "项目", "核算口径"])
    for row in body["orders"]:
        scope.append([body["reference"]["structure_code"], body["reference"]["version"], body["base_quantity"],
            row["work_order_no"], row["document_status"], row["planned_quantity"], row["project_name"],
            "投料应发数量/生产数量；零投料视为未投料；建议用量按BOM基准数量还原"])
    autofit_sheet(scope)
    buffer = BytesIO()
    workbook.save(buffer)
    title = "BOM工程变更建议" if changes_only else "工单横向对比"
    return Response(buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(f"{title}-{datetime.now():%Y%m%d-%H%M}.xlsx"))


@app.get("/api/public/production-orders/{order_id}/bom-comparison")
@app.get("/api/production-orders/{order_id}/bom-comparison")
def production_bom_comparison_api(
    order_id: int, mode: str = "direct", query: str = "", only_differences: bool = True,
    page: int = 1, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if mode not in {"direct", "terminal"}:
        raise HTTPException(status_code=400, detail="请选择按跳层投料或展开末级对比")
    order = session.get(ProductionOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    current_headers = session.scalars(select(BomHeader).where(
        BomHeader.is_current.is_(True), BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )).all()
    reference = production_order_bom_reference(session, order, production_order_bom_reference_index(current_headers))
    warnings: list[str] = []
    result: dict[str, Any] = {
        "order": {"id": order.id, "work_order_no": order.work_order_no, "planned_quantity": order.planned_quantity,
                  **production_product_context(order)},
        "header": production_detail_context([order], []),
        "reference": reference, "mode": mode, "warnings": warnings, "rows": [], "total": 0,
        "page": 1, "pages": 1, "page_size": min(max(page_size, 1), 500), "summary": {},
        "change_summary": {},
    }
    if not reference["matched"]:
        warnings.append(reference["message"])
        return result
    actual = session.scalars(select(ProductionMaterialIssue).where(
        ProductionMaterialIssue.work_order_no == clean_text(order.work_order_no).upper(),
    )).all()
    result["header"] = production_detail_context([order], actual)
    if not actual:
        warnings.append("该工单无投料记录，暂无法对比")
        return result
    factor = parse_quantity_decimal(order.planned_quantity)
    header = session.get(BomHeader, reference["header_id"])
    base = parse_quantity_decimal(header.product_quantity)
    if factor is None or factor <= 0 or base is None or base <= 0:
        warnings.append("工单生产数量或BOM基准数量无效，请先核对")
        return result
    expected, source_warnings = production_comparison_expected_rows(session, reference, mode, current_headers)
    if source_warnings:
        warnings.extend(source_warnings)
        return result
    rows = reconcile_materials(expected, [{field: getattr(row, field) for field in (
        "material_code", "material_name", "spec", "unit", "required_quantity", "issue_no",
    )} for row in actual], factor / base)
    result["summary"] = dict(Counter(row["status"] for row in rows))
    change_counts = Counter(row["change_type"] for row in rows)
    result["change_summary"] = {kind: change_counts[kind] for kind in ("删除", "修改", "新增", "无需变更")}
    term = clean_text(query).casefold()
    rows = [row for row in rows if (not only_differences or row["status"] != "一致")
            and (not term or term in " ".join(str(value) for value in row.values()).casefold())]
    allowed = {"change_type", "material_code", "material_name", "spec", "unit", "expected_quantity", "required_quantity",
               "difference_quantity", "status", "bom_units", "issue_units", "issue_no"}
    paged = filtered_table_page(rows, allowed=allowed, column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
        page=page, page_size=page_size)
    if option_column:
        return paged
    enrich_material_spec_links(session, paged["rows"], code_field="material_code", lookup_master=True)
    result.update(paged)
    return result


@app.post("/api/production-orders/refresh-material-issues")
def refresh_production_material_issues_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    binding = session.get(DataSourceBinding, "production_issues")
    if not binding or not clean_text(binding.transfer_id):
        raise HTTPException(status_code=400, detail="请先在数据源中绑定生产投料／领料中转文件")
    result = sync_bound_data_sources(session, {"production_issues"})
    if result["failed_count"]:
        raise HTTPException(status_code=400, detail=result["failed"][0]["error"])
    return result


@app.put("/api/production-orders/{order_id}")
def update_production_order_api(
    order_id: int,
    payload: ProductionOrderUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    row = session.get(ProductionOrder, order_id)
    if not row:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    changes = payload.model_dump(exclude_unset=True)
    for field in PRODUCTION_ORDER_EDITABLE_FIELDS:
        if field in changes and changes[field] is not None:
            setattr(row, field, clean_text(changes[field]))
    if "project_no" in changes or "project_name" in changes:
        reference = resolve_project_reference(
            session,
            changes.get("project_no", "") if "project_no" in changes else "",
            changes.get("project_name", "") if "project_name" in changes else "",
        )
        if reference["matched"]:
            row.project_no = reference["project_no"]
            row.project_name = reference["project_name"]
        else:
            row.project_no = clean_text(row.project_no)
            row.project_name = clean_text(row.project_name)
    row.manual_override = True
    row.updated_at = network_beijing_now()
    session.commit()
    session.refresh(row)
    return production_order_to_dict(session, row)


@app.get("/api/public/production-orders/{order_id}/bom")
@app.get("/api/production-orders/{order_id}/bom")
def production_order_bom_api(order_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    row = session.get(ProductionOrder, order_id)
    if not row:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    reference = production_order_bom_reference(session, row)
    if not reference["matched"]:
        return {"order": production_order_to_dict(session, row), "reference": reference, "bom": None}
    stored_rows = session.scalars(
        select(BomItem)
        .where(bom_active_item_condition())
        .order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(100000)
    ).all()
    resolved = resolve_bom_rows(session, stored_rows)
    bom = build_bom_multilevel(resolved, reference["structure_code"], 50000)
    enrich_material_spec_links(session, bom["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
    return {"order": production_order_to_dict(session, row), "reference": reference, "bom": bom}


@app.post("/api/production-orders/export")
def export_production_orders_api(
    payload: ProductionOrderExportRequest,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    order_ids = list(dict.fromkeys(int(value) for value in payload.order_ids if int(value) > 0))
    if not order_ids:
        raise HTTPException(status_code=400, detail="请至少选择一张生产工单")
    rows = list(session.scalars(
        select(ProductionOrder).where(ProductionOrder.id.in_(order_ids)).order_by(ProductionOrder.work_order_no)
    ).all())
    if len(rows) != len(order_ids):
        raise HTTPException(status_code=404, detail="部分生产工单不存在，请刷新后重试")
    try:
        documents = [(row.work_order_no, build_production_work_order_document(row)) for row in rows]
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if len(documents) == 1:
        work_order_no, document = documents[0]
        return StreamingResponse(
            document,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers=download_headers(f"{work_order_no}.docx"),
        )
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for work_order_no, document in documents:
            zipped.writestr(f"{work_order_no}.docx", document.getvalue())
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers=download_headers(f"生产任务单_{datetime.now():%Y%m%d%H%M%S}.zip"),
    )


@app.post("/api/production-labels/preview")
def preview_production_labels_api(
    payload: ProductionOrderExportRequest, session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        if len(payload.order_ids) > 200:
            raise ValueError("每次最多导出200张工单标签")
        return {"rows": prepare_label_rows(session, payload.order_ids), "templates": [
            {"kind": kind, "name": name, "fields": [{"key": key, "label": LABEL_FIELDS[key]} for key in template_fields(kind)]}
            for kind, name in LABEL_TEMPLATES.items()
        ]}
    except (ValueError, FileNotFoundError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/production-labels/pdf-preview")
def preview_label_pdf_api(payload: LabelPdfPreviewRequest) -> Response:
    try:
        fields = [field.model_dump() for field in payload.equipment_fields] if payload.equipment_fields is not None else None
        content = label_preview_png(build_label_pdf(payload.template_kind, payload.values, equipment_fields=fields,
                                                   allow_incomplete=payload.template_kind == "equipment" and fields is not None).getvalue())
    except (ValueError, FileNotFoundError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(content, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/production-labels/export")
def export_production_labels_api(
    payload: ProductionLabelsExportRequest, session: Session = Depends(get_session),
) -> StreamingResponse:
    try:
        result = export_labels(session, [item.model_dump() for item in payload.items])
    except (ValueError, FileNotFoundError, OSError, zipfile.BadZipFile) as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return StreamingResponse(result.content, media_type=result.media_type, headers=download_headers(result.filename))


@app.get("/api/supply-chain/exceptions")
def supply_chain_exceptions_api(
    status: str = "", severity: str = "", exception_type: str = "", query: str = "",
    page: int = 1, page_size: int = 50, session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = select(SupplyChainException)
    for field_name, value in (("status", status), ("severity", severity), ("exception_type", exception_type)):
        if clean_text(value):
            stmt = stmt.where(getattr(SupplyChainException, field_name) == clean_text(value))
    if clean_text(query):
        pattern = f"%{clean_text(query)}%"
        stmt = stmt.where(or_(
            SupplyChainException.material_code.ilike(pattern),
            SupplyChainException.project_name.ilike(pattern),
            SupplyChainException.message.ilike(pattern),
            SupplyChainException.source_id.ilike(pattern),
        ))
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page = max(int(page or 1), 1)
    page_size = max(min(int(page_size or 50), 200), 1)
    rows = session.scalars(stmt.order_by(SupplyChainException.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    def to_dict(row: SupplyChainException) -> dict[str, Any]:
        data = {column.name: getattr(row, column.name) for column in SupplyChainException.__table__.columns}
        for key in ("created_at", "updated_at", "resolved_at"):
            value = data.get(key)
            data[key] = value.isoformat(timespec="seconds") if value else ""
        return data
    pending = int(session.scalar(select(func.count()).select_from(SupplyChainException).where(SupplyChainException.status == "待处理")) or 0)
    high = int(session.scalar(select(func.count()).select_from(SupplyChainException).where(SupplyChainException.status == "待处理", SupplyChainException.severity == "高")) or 0)
    return {"rows": [to_dict(row) for row in rows], "total": total, "page": page, "page_size": page_size, "pages": (total + page_size - 1) // page_size, "summary": {"pending": pending, "high": high}}










































@app.put("/api/supply-chain/exceptions/{exception_id}")
def update_supply_chain_exception(
    exception_id: int, payload: SupplyChainExceptionUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    row = session.get(SupplyChainException, exception_id)
    if not row:
        raise HTTPException(status_code=404, detail="异常记录不存在")
    if payload.status not in {"待处理", "已处理", "已忽略"}:
        raise HTTPException(status_code=400, detail="异常状态不正确")
    row.status = payload.status
    row.resolved_by = clean_text(payload.resolved_by)
    row.resolved_at = network_beijing_now() if payload.status != "待处理" else None
    if clean_text(payload.note):
        row.details = (row.details + "\n" if row.details else "") + f"{payload.resolved_by}: {payload.note}"
    row.updated_at = network_beijing_now()
    session.commit()
    return {"id": row.id, "status": row.status, "resolved_at": row.resolved_at.isoformat(timespec="seconds") if row.resolved_at else ""}


def normalized_source_path(path: Path | str | None) -> str:
    value = clean_text(path)
    if not value:
        return ""
    try:
        return os.path.normcase(str(Path(value).resolve()))
    except OSError:
        return os.path.normcase(str(Path(value)))


def codex_transfer_modules(item: dict[str, Any]) -> list[str]:
    modules = item.get("modules")
    return modules if isinstance(modules, list) else []


def inferred_source_transfer_ids(registry: list[dict[str, Any]]) -> dict[str, str]:
    path_to_transfer = {
        normalized_source_path(item.get("converted_path")): clean_text(item.get("id"))
        for item in registry
        if clean_text(item.get("id")) and clean_text(item.get("converted_path"))
    }
    source_path_to_transfer = {
        normalized_source_path(item.get("source_path")): clean_text(item.get("id"))
        for item in registry
        if clean_text(item.get("id")) and clean_text(item.get("source_path"))
    }
    management = management_source_paths()
    inferred = {
        "material_master": path_to_transfer.get(normalized_source_path(material_source_path()), ""),
        "material_brand": source_path_to_transfer.get(
            normalized_source_path(Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "数据库" / "商品品牌.XLS"),
            "",
        ),
        "management_requested": path_to_transfer.get(normalized_source_path(management["requested"][0]), ""),
        "management_allocated": path_to_transfer.get(normalized_source_path(management["allocated"][0]), ""),
        "management_in_transit": path_to_transfer.get(normalized_source_path(management["in_transit"][0]), ""),
        "management_pending_inbound": path_to_transfer.get(normalized_source_path(management["pending_inbound"][0]), ""),
        "management_stock": path_to_transfer.get(normalized_source_path(management["stock"][0]), ""),
        "management_auxiliary": path_to_transfer.get(normalized_source_path(management["auxiliary"][0]), ""),
        "management_aging": path_to_transfer.get(normalized_source_path(management["aging"][0]), ""),
    }
    bom_candidates = sorted(
        (item for item in registry if "bom" in codex_transfer_modules(item)),
        key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")),
        reverse=True,
    )
    inferred["bom_master"] = clean_text(bom_candidates[0].get("id")) if bom_candidates else ""
    production_candidates = sorted(
        (item for item in registry if "production_order" in codex_transfer_modules(item)),
        key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")),
        reverse=True,
    )
    inferred["production_orders"] = clean_text(production_candidates[0].get("id")) if production_candidates else ""
    issue_candidates = sorted(
        (item for item in registry if "production_issue" in codex_transfer_modules(item)),
        key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")), reverse=True,
    )
    inferred["production_issues"] = clean_text(issue_candidates[0].get("id")) if issue_candidates else ""
    project_candidates = sorted(
        (item for item in registry if "project_master" in codex_transfer_modules(item)),
        key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")),
        reverse=True,
    )
    inferred["project_master"] = clean_text(project_candidates[0].get("id")) if project_candidates else ""
    template_candidates = sorted(
        (
            item for item in registry
            if "purchase_requisition" in codex_transfer_modules(item)
            and Path(clean_text(item.get("source_name") or item.get("name"))).stem.startswith(MATERIAL_PURCHASE_REQUEST_TEMPLATE_STEM)
        ),
        key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")),
        reverse=True,
    )
    inferred["purchase_request_template"] = clean_text(template_candidates[0].get("id")) if template_candidates else ""
    default_project_path = MATERIAL_PURCHASE_REQUEST_TEMPLATE_DIR / "项目.xls"
    if not inferred["project_master"]:
        inferred["project_master"] = source_path_to_transfer.get(normalized_source_path(default_project_path), "")
    return inferred


def ensure_default_source_bindings(
    session: Session,
    registry: list[dict[str, Any]] | None = None,
) -> list[DataSourceBinding]:
    items = load_codex_transfer_registry() if registry is None else registry
    inferred = inferred_source_transfer_ids(items)
    changed = False
    bindings: list[DataSourceBinding] = []
    for source_key, definition in SOURCE_DEFINITIONS.items():
        binding = session.get(DataSourceBinding, source_key)
        if binding is None:
            binding = DataSourceBinding(
                source_key=source_key,
                transfer_id=inferred.get(source_key, ""),
                module=definition["module"],
                label=definition["label"],
                last_sync_status="待同步",
            )
            session.add(binding)
            changed = True
        else:
            if (not clean_text(binding.transfer_id) and clean_text(inferred.get(source_key))
                    and binding.last_sync_status != "已解绑"):
                binding.transfer_id = clean_text(inferred[source_key])
                binding.last_sync_status = "待同步"
                binding.last_sync_message = "已自动匹配新增的中转文件"
                changed = True
            if binding.module != definition["module"]:
                binding.module = definition["module"]
                changed = True
            if binding.label != definition["label"]:
                binding.label = definition["label"]
                changed = True
        bindings.append(binding)
    if changed:
        session.commit()
    return bindings


def data_source_binding_to_dict(
    binding: DataSourceBinding,
    registry: list[dict[str, Any]],
) -> dict[str, Any]:
    item = next((row for row in registry if clean_text(row.get("id")) == binding.transfer_id), None)
    definition = source_definition(binding.source_key)
    return {
        "source_key": binding.source_key,
        "label": binding.label or definition.get("label", binding.source_key),
        "module": binding.module or definition.get("module", ""),
        "group": definition.get("group", ""),
        "transfer_id": binding.transfer_id,
        "source_name": clean_text(item.get("source_name") or item.get("name")) if item else "",
        "source_path": clean_text(item.get("source_path")) if item else "",
        "converted_path": clean_text(item.get("converted_path")) if item else "",
        "refreshed_at": clean_text(item.get("refreshed_at") or item.get("created_at")) if item else "",
        "last_sync_status": binding.last_sync_status,
        "last_sync_message": binding.last_sync_message,
        "last_synced_at": binding.last_synced_at.isoformat(timespec="seconds") if binding.last_synced_at else "",
    }


def update_data_source_sync_status(
    session: Session,
    source_keys: set[str],
    status: str,
    message: str,
) -> None:
    timestamp = network_beijing_now()
    for source_key in source_keys:
        binding = session.get(DataSourceBinding, source_key)
        if binding is None:
            continue
        binding.last_sync_status = status
        binding.last_sync_message = clean_text(message)[:4000]
        binding.last_synced_at = timestamp
    session.commit()


def refresh_bound_transfer_if_stale(
    session: Session,
    source_key: str,
) -> dict[str, Any] | None:
    """Rebuild a bound transfer copy when its original source has changed."""
    binding = session.get(DataSourceBinding, clean_text(source_key))
    transfer_id = clean_text(binding.transfer_id) if binding else ""
    if not transfer_id:
        return None
    registry = load_codex_transfer_registry()
    item = next((row for row in registry if clean_text(row.get("id")) == transfer_id), None)
    if item is None:
        return None
    source = Path(clean_text(item.get("source_path", ""))).expanduser()
    if not source.is_file():
        return None
    stat = source.stat()
    recorded_size = int(item.get("size") or -1)
    recorded_mtime_ns = int(item.get("source_mtime_ns") or -1)
    if recorded_mtime_ns < 0:
        refreshed_at = clean_text(item.get("refreshed_at") or item.get("created_at"))
        try:
            refreshed_timestamp = datetime.fromisoformat(refreshed_at).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            refreshed_timestamp = 0
        recorded_mtime_ns = int(refreshed_timestamp * 1_000_000_000)
    if recorded_size == int(stat.st_size) and recorded_mtime_ns == int(stat.st_mtime_ns):
        return None
    refreshed = refresh_codex_transfer_file(item)
    if refreshed is not item:
        item.update(refreshed)
    save_codex_transfer_registry(registry)
    return item


def sync_bound_data_sources(session: Session, source_keys: set[str]) -> dict[str, Any]:
    requested = {clean_text(key) for key in source_keys if clean_text(key) in SOURCE_DEFINITIONS}
    bound_keys = {
        key
        for key in requested
        if (session.get(DataSourceBinding, key) and clean_text(session.get(DataSourceBinding, key).transfer_id))
    }
    management_keys = {
        key for key, definition in SOURCE_DEFINITIONS.items()
        if definition.get("group") == "material_management"
    }
    if requested & management_keys:
        bound_keys.update(
            session.scalars(
                select(DataSourceBinding.source_key).where(
                    DataSourceBinding.source_key.in_(management_keys),
                    DataSourceBinding.transfer_id != "",
                )
            ).all()
        )

    grouped: dict[str, set[str]] = defaultdict(set)
    for source_key in bound_keys:
        grouped[source_definition(source_key).get("group", source_key)].add(source_key)

    results: dict[str, Any] = {}
    failed: list[dict[str, str]] = []
    success = 0
    for group in ("material", "material_brand", "material_management", "bom", "production", "production_issue", "project", "purchase_requisition_template"):
        keys = grouped.get(group, set())
        if not keys:
            continue
        try:
            if group == "material":
                refresh_bound_transfer_if_stale(session, "material_master")
                path = resolve_bound_transfer_path(session, "material_master")
                if not path:
                    raise ValueError("物料基础数据源未绑定有效中转文件")
                group_result = refresh_material_master_data(session, path)
                group_result["drawing_relinked"] = sync_drawing_material_links(session)
                session.commit()
            elif group == "material_brand":
                refresh_bound_transfer_if_stale(session, "material_brand")
                path = resolve_bound_transfer_path(session, "material_brand")
                if not path:
                    raise ValueError("物料品牌主数据源未绑定有效中转文件")
                group_result = refresh_material_brands(session, path)
            elif group == "material_management":
                for source_key in keys:
                    refresh_bound_transfer_if_stale(session, source_key)
                group_result = refresh_material_management_data(session)
            elif group == "bom":
                refresh_bound_transfer_if_stale(session, "bom_master")
                path = resolve_bound_transfer_path(session, "bom_master")
                if not path:
                    raise ValueError("BOM数据源未绑定有效中转文件")
                group_result = import_bom_content(path.read_bytes(), path.name, "source", session)
            elif group == "production":
                refresh_bound_transfer_if_stale(session, "production_orders")
                path = resolve_bound_transfer_path(session, "production_orders")
                if not path:
                    raise ValueError("生产工单数据源未绑定有效中转文件")
                group_result = refresh_production_orders(session, path)
            elif group == "project":
                refresh_bound_transfer_if_stale(session, "project_master")
                path = resolve_bound_transfer_path(session, "project_master")
                if not path:
                    raise ValueError("项目清单数据源未绑定有效中转文件")
                group_result = refresh_project_master_data(session, path)
            elif group == "production_issue":
                refresh_bound_transfer_if_stale(session, "production_issues")
                path = resolve_bound_transfer_path(session, "production_issues")
                if not path:
                    raise ValueError("生产投料／领料数据源未绑定有效中转文件")
                group_result = refresh_production_material_issues(session, path)
            else:
                path = resolve_bound_transfer_path(session, "purchase_request_template")
                if not path:
                    raise ValueError("物料采购申请单模板未绑定有效中转文件")
                workbook = load_workbook(path, read_only=True, data_only=False)
                try:
                    if "请购单" not in workbook.sheetnames:
                        raise ValueError("物料采购申请单模板缺少“请购单”工作表")
                    group_result = {"template": path.name, "sheet": "请购单", "status": "可用"}
                finally:
                    workbook.close()
            dependency_result = (
                synchronize_all_material_dependencies(session)
                if group in {"material", "material_management", "bom"}
                else {}
            )
            message = json.dumps(group_result, ensure_ascii=False, default=str)
            update_data_source_sync_status(session, keys, "成功", message)
            results[group] = {"status": "成功", "result": group_result, "dependency_sync": dependency_result}
            success += len(keys)
        except Exception as exc:
            session.rollback()
            message = str(exc)
            update_data_source_sync_status(session, keys, "失败", message)
            results[group] = {"status": "失败", "error": message}
            failed.extend({"source_key": key, "error": message} for key in sorted(keys))
    return {
        "requested": len(requested),
        "success": success,
        "failed_count": len(failed),
        "failed": failed,
        "groups": results,
    }


@app.get("/api/data-sources")
def list_data_sources(
    keys: str = "",
    module: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    registry = load_codex_transfer_registry()
    bindings = ensure_default_source_bindings(session, registry)
    requested_keys = {clean_text(key) for key in keys.split(",") if clean_text(key)}
    module = clean_text(module)
    if requested_keys:
        bindings = [binding for binding in bindings if binding.source_key in requested_keys]
    if module:
        bindings = [binding for binding in bindings if binding.module == module]
    return {
        "sources": [data_source_binding_to_dict(binding, registry) for binding in bindings],
        "transfers": sorted(
            registry,
            key=lambda item: clean_text(item.get("refreshed_at") or item.get("created_at")),
            reverse=True,
        ),
    }


@app.post("/api/data-sources/sync")
def sync_data_sources(
    payload: DataSourceSyncRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    ensure_default_source_bindings(session)
    source_keys = set(payload.source_keys) if payload.source_keys else set(SOURCE_DEFINITIONS)
    return sync_bound_data_sources(session, source_keys)


@app.put("/api/data-sources/{source_key}")
def set_data_source_binding(
    source_key: str,
    payload: DataSourceBindingRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    source_key = clean_text(source_key)
    definition = source_definition(source_key)
    if not definition:
        raise HTTPException(status_code=404, detail="数据源类型不存在")
    registry = load_codex_transfer_registry()
    transfer_id = clean_text(payload.transfer_id)
    item = next((row for row in registry if clean_text(row.get("id")) == transfer_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="中转文件不存在")
    if definition["module"] not in codex_transfer_modules(item):
        raise HTTPException(status_code=400, detail=f"该文件不能用于{definition['label']}")
    binding = session.get(DataSourceBinding, source_key)
    if binding is None:
        binding = DataSourceBinding(source_key=source_key)
        session.add(binding)
    binding.transfer_id = transfer_id
    binding.module = definition["module"]
    binding.label = definition["label"]
    binding.last_sync_status = "待同步"
    binding.last_sync_message = "数据源已修改，等待同步"
    session.commit()
    sync_result = sync_bound_data_sources(session, {source_key}) if payload.sync_now else None
    return {
        "binding": data_source_binding_to_dict(binding, registry),
        "database_sync": sync_result,
    }


def resolve_kingdee_export_target(
    session: Session,
    definition: KingdeeExportDefinition,
    registry: list[dict[str, Any]] | None = None,
) -> Path:
    # 金蝶引出必须覆盖桌面数据库中的约定主文件。中转绑定只用于
    # 同步已生成的文件，不能改变金蝶实际保存位置。
    return MATERIAL_PURCHASE_REQUEST_TEMPLATE_DIR / definition.filename


def wait_for_stable_kingdee_export_file(
    path: Path,
    *,
    stable_checks: int = 3,
    interval_seconds: float = 0.75,
    max_checks: int = 20,
) -> Path:
    target = Path(path).expanduser()
    required_checks = max(int(stable_checks), 2)
    previous_signature: tuple[int, int] | None = None
    stable_count = 0
    for _attempt in range(max(int(max_checks), required_checks)):
        if target.is_file():
            stat = target.stat()
            signature = (int(stat.st_size), int(stat.st_mtime_ns))
            stable_count = stable_count + 1 if signature == previous_signature else 1
            previous_signature = signature
            if stable_count >= required_checks:
                return target
        time.sleep(max(float(interval_seconds), 0))
    raise RuntimeError(f"金蝶已结束操作，但引出文件仍在写入中：{target}")


def refresh_kingdee_export_transfer(
    definition: KingdeeExportDefinition,
    source_path: Path,
    session: Session,
) -> dict[str, Any]:
    source = Path(source_path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"{definition.label}引出文件不存在：{source}")
    registry = load_codex_transfer_registry()
    binding = session.get(DataSourceBinding, definition.source_key)
    item = None
    if binding and clean_text(binding.transfer_id):
        item = next(
            (row for row in registry if clean_text(row.get("id")) == clean_text(binding.transfer_id)),
            None,
        )
    if item is None:
        normalized_source = normalized_source_path(source)
        item = next(
            (
                row
                for row in registry
                if normalized_source_path(Path(clean_text(row.get("source_path")))) == normalized_source
            ),
            None,
        )
    if item is None:
        item = create_codex_transfer_file(
            source,
            display_name=source.name,
            source_mode="kingdee_export",
        )
        registry.append(item)
    else:
        item["source_path"] = str(source)
        item["source_name"] = source.name
        item["name"] = source.name
        item["source_mode"] = "kingdee_export"
        refreshed = refresh_codex_transfer_file(item)
        if refreshed is not item:
            item.update(refreshed)

    expected_module = source_definition(definition.source_key).get("module", "")
    modules = list(dict.fromkeys([*(item.get("modules") or []), expected_module]))
    item["modules"] = [module for module in modules if module]
    save_codex_transfer_registry(registry)

    if binding is None:
        binding = DataSourceBinding(source_key=definition.source_key)
        session.add(binding)
    binding.transfer_id = clean_text(item.get("id"))
    binding.module = expected_module
    binding.label = source_definition(definition.source_key).get("label", definition.label)
    binding.last_sync_status = "待同步"
    binding.last_sync_message = f"{definition.label}已从金蝶引出，等待同步"
    session.commit()
    ensure_default_source_bindings(session, registry)
    database_sync = sync_bound_data_sources(session, {definition.source_key})
    return {"transfer": dict(item), "database_sync": database_sync}


def execute_kingdee_export_item(
    definition: KingdeeExportDefinition,
    login_password: str,
    report: Callable[[str, str], None],
) -> Path:
    with SessionLocal() as session:
        target = resolve_kingdee_export_target(session, definition)
    target.parent.mkdir(parents=True, exist_ok=True)
    if definition.mode == "bos":
        password = clean_text(login_password)
        if not password:
            raise ValueError(f"引出{definition.label}需要金蝶BOS登录密码")
        automation = Win32KingdeeBosAutomation(
            DEFAULT_KINGDEE_MATERIAL_IMPORTER,
            target,
            result_timeout=120,
        )
        report("opening", "正在打开并登录BOS数据交换平台")
        automation.ensure_launcher()
        window_handle = automation.login_to_data_exchange(password)
        report("exporting", f"正在执行“{definition.bos_task}”交换任务")
        automation.execute_named_exchange_task(
            window_handle,
            category_name=definition.bos_category,
            task_name=definition.bos_task,
            result_file=target,
        )
        return wait_for_stable_kingdee_export_file(target)
    automation = Win32KingdeeBusinessExportAutomation()
    exported_file = automation.export_business_data(definition, target, report)
    return wait_for_stable_kingdee_export_file(exported_file)


def process_kingdee_export_file(
    definition: KingdeeExportDefinition,
    source_path: Path,
) -> dict[str, Any]:
    cleanup = None
    if definition.key == "material":
        cleanup = clean_material_export_units(source_path, PROJECT_DIR / "data" / "backups")
    with SessionLocal() as session:
        result = refresh_kingdee_export_transfer(definition, source_path, session)
    if cleanup is not None:
        result["unit_cleanup"] = cleanup
    return result


KINGDEE_DATA_EXPORT_JOBS = KingdeeDataExportJobs(
    execute_kingdee_export_item,
    process_kingdee_export_file,
)


@app.post("/api/codex-transfers/kingdee-import")
def start_kingdee_data_export(payload: KingdeeDataExportRequest) -> dict[str, Any]:
    try:
        supplied_password = (
            payload.login_password.get_secret_value()
            if payload.login_password is not None
            else ""
        )
        password = supplied_password or load_saved_kingdee_bos_password()
        selected = [clean_text(key) for key in payload.selected]
        needs_bos = any(
            KINGDEE_EXPORT_DEFINITIONS.get(key)
            and KINGDEE_EXPORT_DEFINITIONS[key].mode == "bos"
            for key in selected
        )
        if needs_bos and not clean_text(password):
            raise ValueError("勾选物料或商品品牌时，请输入金蝶BOS登录密码")
        if clean_text(supplied_password):
            save_kingdee_bos_password(supplied_password)
        return KINGDEE_DATA_EXPORT_JOBS.start(selected, login_password=password)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/codex-transfers/kingdee-import/{job_id}")
def get_kingdee_data_export(job_id: str) -> dict[str, Any]:
    try:
        return KINGDEE_DATA_EXPORT_JOBS.get(clean_text(job_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="金蝶数据引出任务不存在或平台已重启") from exc


@app.get("/api/codex-transfers")
def list_codex_transfers(
    module: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    items = load_codex_transfer_registry()
    module = clean_text(module)
    if module:
        items = [item for item in items if module in codex_transfer_modules(item)]
    labels_by_transfer: dict[str, list[str]] = defaultdict(list)
    bindings = session.scalars(
        select(DataSourceBinding).where(DataSourceBinding.transfer_id != "")
    ).all()
    for binding in bindings:
        label = clean_text(binding.label or binding.source_key)
        if label and label not in labels_by_transfer[binding.transfer_id]:
            labels_by_transfer[binding.transfer_id].append(label)
    rows = [
        {
            **item,
            "source_binding_labels": labels_by_transfer.get(clean_text(item.get("id")), []),
        }
        for item in items
    ]
    return sorted(rows, key=lambda item: item.get("refreshed_at") or item.get("created_at", ""), reverse=True)


@app.post("/api/codex-transfers")
def create_codex_transfers(
    payload: CodexTransferCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="路径导入已停用，请使用文件选择框建立中转文件")


@app.post("/api/codex-transfers/upload")
async def upload_codex_transfers(
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="请至少选择一个表格文件")
    created: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    registry = load_codex_transfer_registry()
    existing_by_id = {item.get("id"): item for item in registry}
    for upload in files:
        stored_path: Path | None = None
        filename = safe_codex_transfer_upload_name(upload.filename or "")
        try:
            content = await upload.read()
            stored_path = store_codex_transfer_upload(filename, content)
            item = create_codex_transfer_file(stored_path, display_name=filename, source_mode="manual_upload")
            existing_by_id[item["id"]] = item
            created.append(item)
        except Exception as exc:
            if stored_path and stored_path.exists():
                stored_path.unlink()
            failed.append({"source_name": filename or upload.filename or "未命名文件", "error": str(exc)})
    saved_registry = list(existing_by_id.values())
    save_codex_transfer_registry(saved_registry)
    bindings = ensure_default_source_bindings(session, saved_registry)
    created_ids = {clean_text(item.get("id")) for item in created}
    source_keys = {binding.source_key for binding in bindings if binding.transfer_id in created_ids}
    database_sync = sync_bound_data_sources(session, source_keys) if source_keys else None
    return {"created": created, "failed": failed, "total": len(files), "database_sync": database_sync}


@app.post("/api/codex-transfers/{transfer_id}/replace")
async def replace_codex_transfer_upload(
    transfer_id: str,
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    registry = load_codex_transfer_registry()
    item = next((row for row in registry if clean_text(row.get("id")) == clean_text(transfer_id)), None)
    if not item:
        raise HTTPException(status_code=404, detail="中转文件不存在")
    filename = safe_codex_transfer_upload_name(file.filename or "")
    stored_path = store_codex_transfer_upload(filename, await file.read())
    old_source = Path(clean_text(item.get("source_path"))) if clean_text(item.get("source_path")) else None
    try:
        item["source_path"] = str(stored_path)
        item["source_name"] = filename
        item["name"] = filename
        item["source_mode"] = "manual_upload"
        refreshed = refresh_codex_transfer_file(item)
        save_codex_transfer_registry(registry)
    except Exception:
        stored_path.unlink(missing_ok=True)
        raise
    if old_source and old_source != stored_path and is_managed_codex_transfer_upload(old_source):
        old_source.unlink(missing_ok=True)
    ensure_default_source_bindings(session, registry)
    source_keys = set(
        session.scalars(
            select(DataSourceBinding.source_key).where(DataSourceBinding.transfer_id == transfer_id)
        ).all()
    )
    result = dict(refreshed)
    result["database_sync"] = sync_bound_data_sources(session, source_keys) if source_keys else {
        "requested": 0,
        "success": 0,
        "failed_count": 0,
        "failed": [],
        "groups": {},
    }
    return result


@app.post("/api/codex-transfers/{transfer_id}/refresh")
def refresh_codex_transfer(
    transfer_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    registry = load_codex_transfer_registry()
    item = next((row for row in registry if row.get("id") == transfer_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="中转文件不存在")
    refreshed = refresh_codex_transfer_file(item)
    save_codex_transfer_registry(registry)
    ensure_default_source_bindings(session, registry)
    source_keys = set(
        session.scalars(
            select(DataSourceBinding.source_key).where(DataSourceBinding.transfer_id == transfer_id)
        ).all()
    )
    result = dict(refreshed)
    result["database_sync"] = sync_bound_data_sources(session, source_keys) if source_keys else {
        "requested": 0,
        "success": 0,
        "failed_count": 0,
        "failed": [],
        "groups": {},
    }
    return result


@app.post("/api/codex-transfers/refresh-all")
def refresh_all_codex_transfers(session: Session = Depends(get_session)) -> dict[str, Any]:
    registry = load_codex_transfer_registry()
    refreshed: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    for item in registry:
        try:
            refreshed.append(refresh_codex_transfer_file(item))
        except HTTPException as exc:
            failed.append(
                {
                    "id": clean_text(item.get("id")),
                    "name": clean_text(item.get("name") or item.get("source_name")),
                    "source_path": clean_text(item.get("source_path")),
                    "error": str(exc.detail),
                }
            )
        except Exception as exc:
            failed.append(
                {
                    "id": clean_text(item.get("id")),
                    "name": clean_text(item.get("name") or item.get("source_name")),
                    "source_path": clean_text(item.get("source_path")),
                    "error": str(exc),
                }
            )
    save_codex_transfer_registry(registry)
    ensure_default_source_bindings(session, registry)
    refreshed_ids = {clean_text(item.get("id")) for item in refreshed}
    source_keys = set(
        session.scalars(
            select(DataSourceBinding.source_key).where(DataSourceBinding.transfer_id.in_(refreshed_ids))
        ).all()
    ) if refreshed_ids else set()
    database_sync = sync_bound_data_sources(session, source_keys) if source_keys else {
        "requested": 0,
        "success": 0,
        "failed_count": 0,
        "failed": [],
        "groups": {},
    }
    return {
        "total": len(registry),
        "success": len(refreshed),
        "failed_count": len(failed),
        "refreshed": refreshed,
        "failed": failed,
        "database_sync": database_sync,
    }


@app.put("/api/codex-transfers/{transfer_id}/source")
def update_codex_transfer_source(
    transfer_id: str,
    payload: CodexTransferSourceUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="路径修改已停用，请使用“更新文件”重新选择来源文件")


@app.delete("/api/codex-transfers/{transfer_id}")
def delete_codex_transfer(
    transfer_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    registry = load_codex_transfer_registry()
    item = next((row for row in registry if row.get("id") == transfer_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="中转文件不存在")

    bindings = list(
        session.scalars(
            select(DataSourceBinding).where(DataSourceBinding.transfer_id == transfer_id)
        ).all()
    )
    if bindings:
        labels = "、".join(
            binding.label or source_definition(binding.source_key).get("label") or binding.source_key
            for binding in bindings
        )
        raise HTTPException(
            status_code=409,
            detail=f"该中转文件正在作为平台数据源使用：{labels}。请先更换对应数据源，再删除。",
        )

    remaining_registry = [row for row in registry if row.get("id") != transfer_id]
    converted_path = clean_text(item.get("converted_path"))
    converted_file_deleted = False
    still_referenced = any(
        clean_text(row.get("converted_path")) == converted_path
        for row in remaining_registry
    )
    path = Path(converted_path) if converted_path else None
    if path and not still_referenced and path.exists() and path.is_file():
        path.unlink()
        converted_file_deleted = True
    source_path = clean_text(item.get("source_path"))
    source_file_deleted = False
    source_still_referenced = any(
        clean_text(row.get("source_path")) == source_path
        for row in remaining_registry
    )
    source_file = Path(source_path) if source_path else None
    if source_file and not source_still_referenced and is_managed_codex_transfer_upload(source_file):
        source_file.unlink(missing_ok=True)
        source_file_deleted = True
    save_codex_transfer_registry(remaining_registry)
    return {
        "ok": True,
        "name": clean_text(item.get("name") or item.get("source_name") or transfer_id),
        "converted_file_deleted": converted_file_deleted,
        "source_copy_deleted": source_file_deleted,
        "original_file_preserved": True,
    }


@app.get("/api/codex-transfers/{transfer_id}/download")
def download_codex_transfer(transfer_id: str) -> FileResponse:
    item = codex_transfer_item(transfer_id)
    path = Path(item["converted_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="中转文件已丢失")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=path.name,
    )


@app.get("/api/templates/bom-standard")
@app.get("/api/templates/bom-import")
def bom_import_template(session: Session = Depends(get_session)) -> FileResponse:
    try:
        path = ensure_live_bom_standard_template(session)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="BOM标准模板.xlsx",
    )


def next_kingdee_bom_code(session: Session, sequence_path: Path | None = None) -> str:
    maximum = 0
    database = session.get_bind().url.database
    if sequence_path is None and database and database != ":memory:":
        sequence_path = Path(database).resolve().parent / "bom_number_sequence.json"
    if sequence_path is not None and sequence_path.exists():
        try:
            maximum = max(0, int(json.loads(sequence_path.read_text(encoding="utf-8"))["last_number"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError("BOM编号保留记录无法读取，请先检查编号记录，避免重复编码") from exc
    for value in session.scalars(select(BomHeader.kingdee_bom_code).where(BomHeader.kingdee_bom_code != "")):
        match = re.fullmatch(r"BOM(\d+)", clean_text(value), flags=re.I)
        if match:
            maximum = max(maximum, int(match.group(1)))
    return f"BOM{maximum + 1:06d}"


def find_active_bom_header(session: Session, code: str) -> BomHeader | None:
    value = clean_text(code)
    if not value:
        return None
    return session.scalar(
        select(BomHeader)
        .where(
            BomHeader.is_current.is_(True),
            BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            or_(BomHeader.structure_code == value, BomHeader.kingdee_bom_code == value),
        )
        .order_by(BomHeader.id.desc())
    )


@app.post("/api/bom/refresh-desktop-drafts")
def refresh_desktop_draft_boms(session: Session = Depends(get_session)) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="原桌面BOM数据源关联已解除，请在文件中转中重新选择BOM数据源后导入")


def bom_header_change_record(header: BomHeader, action_type: str, note: str = "") -> BomChangeRecord:
    return BomChangeRecord(
        action_type=action_type,
        bom_header_id=header.id,
        bom_code=header.structure_code,
        bom_name=header.bom_name or header.parent_name,
        version=header.version,
        parent_code=header.structure_code,
        parent_name=header.parent_name,
        quantity=header.product_quantity,
        unit=header.unit,
        source_method="BOM管理",
        after_data=json.dumps(bom_header_to_dict_stub(header), ensure_ascii=False, default=str),
        note=note,
        change_reason=note,
    )


def bom_header_to_dict_stub(header: BomHeader) -> dict[str, Any]:
    return {
        "bom_category": header.bom_category,
        "id": header.id,
        "structure_code": header.structure_code,
        "kingdee_bom_code": header.kingdee_bom_code,
        "bom_name": header.bom_name,
        "parent_name": header.parent_name,
        "parent_spec": header.parent_spec,
        "unit": header.unit,
        "version": header.version,
        "use_status": header.use_status,
        "approval_status": header.approval_status,
        "bom_note": header.bom_note,
    }


def create_bom_header(session: Session, payload: BomCreateRequest) -> dict[str, Any]:
    structure_code = clean_text(payload.structure_code)
    parent_name = clean_text(payload.parent_name)
    parent_spec = clean_text(payload.parent_spec)
    unit = clean_text(payload.unit) or DEFAULT_MATERIAL_UNIT
    if not structure_code:
        raise ValueError("请填写产品/模块代码")
    if not parent_name and not parent_spec:
        parent_name = structure_code

    parent_material = lookup_material_by_code(session, structure_code)
    require_selectable_material(parent_material)
    if parent_material:
        parent_name = parent_material.name or parent_name
        parent_spec = parent_material.spec or parent_spec
        unit = parent_material.unit or unit

    existing = session.scalar(
        select(BomHeader).where(
            BomHeader.structure_code == structure_code,
            BomHeader.version == (clean_text(payload.version) or "001"),
            BomHeader.is_current.is_(True),
            BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
        )
    )
    if existing:
        raise ValueError(f"当前代码和版本的BOM已存在：{structure_code} / {existing.version}")

    children = list(payload.children or [])
    if not children:
        raise ValueError("请至少新增一项子物料或子BOM")
    duplicate_child_codes = {
        code
        for code, count in Counter(
            clean_text(child.child_code)
            for child in children
            if clean_text(child.child_code)
        ).items()
        if count > 1
    }
    if duplicate_child_codes:
        raise ValueError(
            "同一层级子物料代码重复：" + "、".join(sorted(duplicate_child_codes))
        )

    header = BomHeader(
        structure_code=structure_code,
        kingdee_bom_code="",
        bom_name=parent_name or structure_code,
        parent_name=parent_name,
        parent_spec=parent_spec,
        unit=unit,
        product_quantity="1",
        yield_rate="100",
        version=clean_text(payload.version) or "001",
        is_current=True,
        use_status="未使用",
        type_code="0",
        audit_status="未审核",
        template_remark="30",
        bom_note=clean_text(payload.bom_note),
        approval_status="待审批",
        source_type="手动新增",
        source_format="手动BOM",
        source_file="BOM页面手动新增",
        source_sheet="手动新增",
    )
    session.add(header)
    session.flush()

    for position, child in enumerate(children, start=1):
        child_type = clean_text(child.child_type).lower() or "material"
        child_code = clean_text(child.child_code)
        child_name = clean_text(child.child_name)
        child_spec = clean_text(child.child_spec)
        child_brand = clean_text(child.child_brand)
        child_unit = clean_text(child.unit) or DEFAULT_MATERIAL_UNIT
        quantity = clean_text(child.quantity) or "1"
        remark = clean_text(child.remark)
        if not any((child_code, child_name, child_spec, child_brand)):
            raise ValueError(f"第{position}项子级信息不能全部为空")

        item = BomItem(
            bom_header_id=header.id,
            bom_code=structure_code,
            bom_name=header.bom_name,
            version=header.version,
            parent_code=structure_code,
            parent_name=parent_name,
            parent_spec=parent_spec,
            child_code=child_code,
            child_name=child_name,
            child_spec=child_spec,
            child_brand=child_brand,
            quantity=quantity,
            unit=child_unit,
            level="1",
            position=str(position),
            status=clean_text(child.status) or "使用中",
            remark=remark,
            manual_override=True,
            source_file="BOM页面手动新增",
            source_sheet="手动新增",
        )
        if child_type == "material":
            if not child_code or not lookup_material_by_code(session, child_code):
                raise ValueError(f"第{position}项物料代码未在物料基础数据库中找到：{child_code or '未填写'}")
            apply_bom_child_master(session, item, required=True)
        elif child_type == "bom":
            bom_header = find_active_bom_header(session, child_code)
            if not bom_header:
                raise ValueError(f"第{position}项BOM代码未找到：{child_code or '未填写'}")
            item.child_code = bom_header.structure_code
            item.child_name = bom_header.parent_name or bom_header.bom_name
            item.child_spec = bom_header.parent_spec
            item.unit = bom_header.unit or child_unit
            item.child_match_status = "BOM模块"
            if bom_header.kingdee_bom_code and child_code != bom_header.structure_code:
                item.remark = f"来源BOM代码：{child_code}" + (f"；{remark}" if remark else "")
        elif child_type == "new":
            item.status = clean_text(child.status) or "待维护"
            item.child_match_status = "待维护"
            missing = []
            if not item.child_code:
                missing.append("物料代码缺失，待补充")
            if not item.child_name:
                missing.append("名称缺失，待补充")
            if not item.child_spec:
                missing.append("规格型号缺失，待补充")
            item.remark = "；".join(dict.fromkeys([*missing, remark]))
        else:
            raise ValueError(f"第{position}项子级类型不支持：{child.child_type}")
        session.add(item)

    session.flush()
    try:
        ensure_bom_structure_acyclic(session.scalars(select(BomItem)).all())
    except ValueError:
        session.rollback()
        raise
    session.add(bom_header_change_record(header, "整张BOM新增", "BOM页面新增整张BOM"))
    session.commit()
    return bom_header_to_dict(session, header)


def update_bom_header(
    session: Session,
    header_id: int,
    payload: BomHeaderUpdateRequest,
) -> dict[str, Any]:
    header = session.get(BomHeader, header_id)
    if not header:
        raise ValueError("BOM不存在")
    if not header.is_current or header.approval_status in INACTIVE_BOM_STATUSES:
        raise ValueError("该BOM已删除或停用，不能修改")

    before = bom_header_to_dict_stub(header)
    old_code = clean_text(header.structure_code)
    new_code = clean_text(payload.structure_code) if payload.structure_code is not None else old_code
    new_kingdee_code = (
        clean_text(payload.kingdee_bom_code)
        if payload.kingdee_bom_code is not None
        else clean_text(header.kingdee_bom_code)
    )
    new_version = clean_text(payload.version) if payload.version is not None else clean_text(header.version)
    if not new_code:
        raise ValueError("BOM产品/模块代码不能为空")
    if not new_version:
        new_version = "001"

    duplicate = session.scalar(
        select(BomHeader.id).where(
            BomHeader.id != header.id,
            BomHeader.structure_code == new_code,
            BomHeader.version == new_version,
            BomHeader.is_current.is_(True),
            BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
        )
    )
    if duplicate:
        raise ValueError(f"当前代码和版本的BOM已存在：{new_code} / {new_version}")
    if new_kingdee_code:
        duplicate_kingdee = session.scalar(
            select(BomHeader.id).where(
                BomHeader.id != header.id,
                BomHeader.kingdee_bom_code == new_kingdee_code,
                BomHeader.is_current.is_(True),
                BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            )
        )
        if duplicate_kingdee:
            raise ValueError(f"金蝶BOM代码已存在：{new_kingdee_code}")

    header.structure_code = new_code
    header.kingdee_bom_code = new_kingdee_code
    header.version = new_version
    if payload.parent_name is not None:
        header.parent_name = clean_text(payload.parent_name)
    if payload.parent_spec is not None:
        header.parent_spec = clean_text(payload.parent_spec)
    if payload.unit is not None:
        header.unit = clean_text(payload.unit) or DEFAULT_MATERIAL_UNIT
    if payload.bom_name is not None:
        header.bom_name = clean_text(payload.bom_name) or clean_text(header.parent_name) or new_code
    elif not clean_text(header.bom_name):
        header.bom_name = clean_text(header.parent_name) or new_code
    if payload.bom_note is not None:
        header.bom_note = clean_text(payload.bom_note)
    if payload.bom_category is not None:
        header.bom_category = payload.bom_category
    if payload.change_reason is not None:
        header.change_reason = clean_text(payload.change_reason)

    own_items = session.scalars(select(BomItem).where(BomItem.bom_header_id == header.id)).all()
    for item in own_items:
        item.bom_code = new_code
        item.bom_name = header.bom_name
        item.version = header.version
        item.parent_code = new_code
        item.parent_name = header.parent_name
        item.parent_spec = header.parent_spec

    if old_code != new_code:
        referenced_items = session.scalars(
            select(BomItem)
            .join(BomHeader, BomHeader.id == BomItem.bom_header_id)
            .where(
                BomItem.bom_header_id != header.id,
                BomItem.child_code == old_code,
                BomHeader.is_current.is_(True),
                BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            )
        ).all()
        for item in referenced_items:
            item.child_code = new_code
            item.child_name = header.parent_name or header.bom_name
            item.child_spec = header.parent_spec
            item.unit = header.unit or item.unit

    mark_bom_header_modified(header)
    session.flush()
    record = bom_header_change_record(
        header,
        "BOM头信息修改",
        clean_text(payload.change_reason) or "修改BOM名称、代码、规格型号等头信息",
    )
    record.before_data = json.dumps(before, ensure_ascii=False, default=str)
    record.operator = "PMC"
    session.add(record)
    session.commit()
    return bom_header_to_dict(session, header)


def delete_bom_header(session: Session, header_id: int) -> dict[str, Any]:
    header = session.get(BomHeader, header_id)
    if not header:
        raise ValueError("BOM不存在")
    if not header.is_current or header.approval_status in INACTIVE_BOM_STATUSES:
        raise ValueError("该BOM已删除或停用")
    reference_codes = {
        code
        for code in (clean_text(header.structure_code), clean_text(header.kingdee_bom_code))
        if code
    }
    referencing_headers = session.scalars(
        select(BomHeader)
        .where(
            BomHeader.id != header.id,
            BomHeader.is_current.is_(True),
            BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            BomHeader.id.in_(
                select(BomItem.bom_header_id).where(BomItem.child_code.in_(reference_codes))
            ),
        )
        .order_by(BomHeader.structure_code, BomHeader.id)
    ).all() if reference_codes else []
    if referencing_headers:
        reference_labels = "、".join(
            f"{item.structure_code}（{item.parent_name or item.bom_name}）"
            if item.parent_name or item.bom_name
            else item.structure_code
            for item in referencing_headers
        )
        raise ValueError(
            f"该BOM已被上级BOM {reference_labels} 引用，"
            f"请先在上级BOM中删除或替换该模块后再删除：{header.structure_code}"
        )

    header.is_current = False
    header.approval_status = "已删除"
    header.use_status = "已禁用"
    header.approval_note = "BOM管理页面整张删除，历史记录保留"
    header.export_file = ""
    for item in session.scalars(select(BomItem).where(BomItem.bom_header_id == header.id)).all():
        item.status = "已禁用"
    session.add(bom_header_change_record(header, "整张BOM删除", "BOM页面删除整张BOM，保留历史记录"))
    session.commit()
    return bom_header_to_dict(session, header)


def bom_header_has_child_bom(session: Session, header: BomHeader) -> bool:
    child_codes = session.scalars(
        select(BomItem.child_code).where(
            BomItem.bom_header_id == header.id,
            BomItem.child_code != "",
        )
    ).all()
    if not child_codes:
        return False
    return bool(session.scalar(
        select(func.count()).select_from(BomHeader).where(
            BomHeader.structure_code.in_(set(child_codes)),
            BomHeader.id != header.id,
            BomHeader.approval_status.not_in(["已驳回", "已替代"]),
        )
    ))


def bom_header_to_dict(session: Session, header: BomHeader) -> dict[str, Any]:
    item_count = int(session.scalar(
        select(func.count()).select_from(BomItem).where(BomItem.bom_header_id == header.id)
    ) or 0)
    return {
        "bom_category": header.bom_category,
        "id": header.id,
        "structure_code": header.structure_code,
        "kingdee_bom_code": header.kingdee_bom_code,
        "bom_name": header.bom_name,
        "parent_name": header.parent_name,
        "parent_spec": header.parent_spec,
        "unit": header.unit,
        "version": header.version,
        "is_current": bool(header.is_current),
        "effective_from": header.effective_from,
        "effective_to": header.effective_to,
        "change_reason": header.change_reason,
        "bom_note": header.bom_note,
        "manual_override": bool(header.manual_override),
        "jump_layer": header.jump_layer,
        "module_as_terminal": bool(header.module_as_terminal),
        "approval_status": header.approval_status,
        "approval_note": header.approval_note,
        "approved_by": header.approved_by,
        "approved_at": header.approved_at.isoformat(timespec="seconds") if header.approved_at else "",
        "source_type": header.source_type,
        "source_format": header.source_format,
        "source_file": header.source_file,
        "source_sheet": header.source_sheet,
        "export_file": header.export_file,
        "item_count": item_count,
        "has_child_bom": bom_header_has_child_bom(session, header),
        "created_at": header.created_at.isoformat(timespec="seconds") if header.created_at else "",
        "updated_at": header.updated_at.isoformat(timespec="seconds") if header.updated_at else "",
    }


def mark_bom_header_modified(header: BomHeader | None) -> None:
    if header is None:
        return
    header.manual_override = True
    if header.approval_status in {"已批准", "已导出"}:
        header.approval_status = "已批准"
        header.approval_note = "BOM明细已修改，待重新导出"
        header.export_file = ""


def decide_bom_header(
    session: Session,
    header_id: int,
    payload: BomApprovalDecisionRequest,
    commit: bool = True,
) -> dict[str, Any]:
    header = session.get(BomHeader, header_id)
    if not header:
        raise ValueError("BOM审批任务不存在")
    action = clean_text(payload.action)
    if action not in {"批准", "驳回"}:
        raise ValueError("审批动作只能是批准或驳回")
    if action == "批准":
        has_child_bom = bom_header_has_child_bom(session, header)
        jump_layer = clean_text(payload.jump_layer) or clean_text(header.jump_layer)
        if has_child_bom and jump_layer not in {"是", "否"}:
            raise ValueError("多级BOM批准前必须明确选择是否跳层")
        header.jump_layer = jump_layer if jump_layer in {"是", "否"} else "否"
        if payload.module_as_terminal is not None:
            header.module_as_terminal = bool(payload.module_as_terminal)
        requested_kingdee_code = clean_text(payload.kingdee_bom_code)
        if requested_kingdee_code:
            duplicate_kingdee = session.scalar(
                select(BomHeader.id).where(
                    BomHeader.id != header.id,
                    BomHeader.kingdee_bom_code == requested_kingdee_code,
                    BomHeader.is_current.is_(True),
                    BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
                )
            )
            if duplicate_kingdee:
                raise ValueError(f"金蝶BOM代码已存在：{requested_kingdee_code}")
            header.kingdee_bom_code = requested_kingdee_code
        elif not clean_text(header.kingdee_bom_code):
            header.kingdee_bom_code = next_kingdee_bom_code(session)
        previous_headers = session.scalars(
            select(BomHeader).where(
                BomHeader.structure_code == header.structure_code,
                BomHeader.id != header.id,
                BomHeader.approval_status.in_(["已批准", "已导出"]),
            )
        ).all()
        for previous in previous_headers:
            previous.approval_status = "已替代"
            previous.approval_note = f"由 {header.kingdee_bom_code} 替代"
            previous.is_current = False
        header.is_current = True
        header.approval_status = "已批准"
        item_status = "使用中"
    else:
        header.approval_status = "已驳回"
        item_status = "待维护"
    header.approval_note = clean_text(payload.note)
    header.approved_by = clean_text(payload.operator) or "PMC"
    header.approved_at = network_beijing_now()
    for item in session.scalars(select(BomItem).where(BomItem.bom_header_id == header.id)):
        item.status = item_status
    if commit:
        session.commit()
    else:
        session.flush()
    return bom_header_to_dict(session, header)


def excel_number_or_text(value: Any, default: Any = "") -> Any:
    text = clean_text(value)
    if not text:
        return default
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return text
    return int(number) if number == number.to_integral_value() else float(number)


def copy_excel_row(sheet: Any, source_row: int, target_row: int) -> None:
    sheet.row_dimensions[target_row].height = sheet.row_dimensions[source_row].height
    for column in range(1, sheet.max_column + 1):
        source = sheet.cell(source_row, column)
        target = sheet.cell(target_row, column)
        target.value = source.value
        if source.has_style:
            target._style = copy(source._style)
        target.number_format = source.number_format
        target.font = copy(source.font)
        target.fill = copy(source.fill)
        target.border = copy(source.border)
        target.alignment = copy(source.alignment)
        target.protection = copy(source.protection)


def export_approved_boms(
    session: Session,
    header_ids: list[int],
    template_path: Path = DEFAULT_KINGDEE_BOM_TEMPLATE,
    output_path: Path = DEFAULT_KINGDEE_BOM_OUTPUT,
) -> dict[str, Any]:
    selected_ids = list(dict.fromkeys(int(value) for value in header_ids if int(value) > 0))
    if not selected_ids:
        raise ValueError("请先选择已批准BOM")
    headers = session.scalars(
        select(BomHeader).where(BomHeader.id.in_(selected_ids)).order_by(BomHeader.kingdee_bom_code, BomHeader.id)
    ).all()
    if len(headers) != len(selected_ids):
        raise ValueError("选中的BOM审批记录不完整")
    invalid = [header for header in headers if header.approval_status not in {"已批准", "已导出"}]
    if invalid:
        raise ValueError("只能导出已批准或已导出的BOM")
    for header in headers:
        if not clean_text(header.kingdee_bom_code):
            raise ValueError(f"{header.structure_code} 尚未分配金蝶BOM代码")
        if bom_header_has_child_bom(session, header) and header.jump_layer not in {"是", "否"}:
            raise ValueError(f"{header.structure_code} 为多级BOM，尚未确认是否跳层")
    template_path = Path(template_path)
    output_path = Path(output_path)
    if not template_path.exists():
        if FALLBACK_KINGDEE_BOM_TEMPLATE.exists():
            template_path = FALLBACK_KINGDEE_BOM_TEMPLATE
        else:
            raise ValueError(f"金蝶BOM模板不存在：{template_path}")

    workbook = load_workbook(template_path, data_only=False)
    try:
        prototype = workbook[workbook.sheetnames[0]]
        for extra_sheet in list(workbook.worksheets)[1:]:
            workbook.remove(extra_sheet)
        target_sheets = [prototype]
        for _ in range(1, len(headers)):
            target_sheets.append(workbook.copy_worksheet(prototype))
        total_rows = 0
        for header, sheet in zip(headers, target_sheets):
            sheet.title = header.kingdee_bom_code[:31]
            items = session.scalars(
                select(BomItem).where(BomItem.bom_header_id == header.id).order_by(BomItem.position, BomItem.id)
            ).all()
            if not items:
                raise ValueError(f"{header.structure_code} 没有BOM明细")
            resolved_items = resolve_bom_rows(session, items)
            if sheet.max_row > 9:
                sheet.delete_rows(10, sheet.max_row - 9)
            sheet.cell(6, 1).value = header.kingdee_bom_code
            sheet.cell(6, 2).value = header.structure_code
            sheet.cell(6, 3).value = header.parent_name
            sheet.cell(6, 4).value = header.parent_spec
            sheet.cell(6, 5).value = header.unit
            sheet.cell(6, 6).value = excel_number_or_text(header.product_quantity, 1)
            sheet.cell(6, 7).value = excel_number_or_text(header.yield_rate, 100)
            sheet.cell(6, 8).value = header.version or "001"
            sheet.cell(6, 13).value = header.jump_layer or "否"
            for index, item in enumerate(resolved_items):
                target_row = 9 + index
                if index:
                    copy_excel_row(sheet, 9, target_row)
                sheet.cell(target_row, 1).value = clean_text(item.child_code)
                sheet.cell(target_row, 2).value = clean_text(item.child_name)
                sheet.cell(target_row, 3).value = clean_text(item.child_spec)
                sheet.cell(target_row, 4).value = clean_text(item.unit) or "个"
                sheet.cell(target_row, 5).value = excel_number_or_text(item.quantity, 1)
            total_rows += len(items)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if output_path.exists():
            backup_dir = output_path.parent / "备份"
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f"{output_path.stem}_{datetime.now():%Y%m%d_%H%M%S}{output_path.suffix}"
            shutil.copy2(output_path, backup)
            backup_path = str(backup)
        workbook.save(output_path)
    finally:
        workbook.close()

    for header in headers:
        header.approval_status = "已导出"
        header.export_file = str(output_path)
    session.commit()
    return {
        "boms": len(headers),
        "rows": total_rows,
        "output_path": str(output_path),
        "backup_path": backup_path,
        "kingdee_action": "待用户演示，本次未执行",
    }


@app.get("/api/bom/approvals")
def list_bom_approvals(
    scope: str = "pending",
    query: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = select(BomHeader)
    if scope == "pending":
        stmt = stmt.where(BomHeader.approval_status == "待审批")
    elif scope == "history":
        stmt = stmt.where(BomHeader.approval_status != "待审批")
    if clean_text(query):
        pattern = f"%{clean_text(query)}%"
        stmt = stmt.where(or_(
            BomHeader.structure_code.like(pattern),
            BomHeader.kingdee_bom_code.like(pattern),
            BomHeader.bom_name.like(pattern),
            BomHeader.parent_name.like(pattern),
            BomHeader.source_file.like(pattern),
        ))
    stmt = stmt.order_by(
        (BomHeader.approval_status != "待审批"),
        BomHeader.created_at.desc(),
        BomHeader.id.desc(),
    )
    rows = session.scalars(stmt.limit(5000)).all()
    return {
        "rows": [bom_header_to_dict(session, row) for row in rows],
        "pending_count": int(session.scalar(select(func.count()).select_from(BomHeader).where(BomHeader.approval_status == "待审批")) or 0),
        "history_count": int(session.scalar(select(func.count()).select_from(BomHeader).where(BomHeader.approval_status != "待审批")) or 0),
    }


@app.post("/api/bom/headers")
def create_bom_header_endpoint(
    payload: BomCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return create_bom_header(session, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/bom/headers/{header_id}")
def update_bom_header_endpoint(
    header_id: int,
    payload: BomHeaderUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return update_bom_header(session, header_id, payload)
    except ValueError as exc:
        session.rollback()
        message = str(exc)
        status_code = 404 if "不存在" in message else 409 if "已存在" in message else 400
        raise HTTPException(status_code=status_code, detail=message) from exc


@app.delete("/api/bom/headers/{header_id}")
def delete_bom_header_endpoint(
    header_id: int,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return delete_bom_header(session, header_id)
    except ValueError as exc:
        session.rollback()
        message = str(exc)
        status_code = 404 if "不存在" in message else 409 if "引用" in message else 400
        raise HTTPException(status_code=status_code, detail=message) from exc


@app.post("/api/bom/approvals/{header_id}/decision")
def decide_bom_approval(
    header_id: int,
    payload: BomApprovalDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return decide_bom_header(session, header_id, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/bom/approvals/decide")
def decide_bom_approvals(
    payload: BomApprovalBulkRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not payload.header_ids:
        raise HTTPException(status_code=400, detail="请先选择BOM")
    try:
        rows = [
            decide_bom_header(
                session,
                header_id,
                BomApprovalDecisionRequest(
                    action=payload.action,
                    operator=payload.operator,
                    jump_layer=payload.jump_layer,
                    module_as_terminal=payload.module_as_terminal,
                    note=payload.note,
                    kingdee_bom_code=payload.kingdee_bom_codes.get(str(header_id), ""),
                ),
                commit=False,
            )
            for header_id in list(dict.fromkeys(payload.header_ids))
        ]
        session.commit()
        return {"processed": len(rows), "rows": rows}
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/bom/approved-export")
def export_approved_bom_endpoint(
    payload: BomApprovedExportRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return export_approved_boms(session, payload.header_ids)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/bom/summary")
def bom_summary(session: Session = Depends(get_session)) -> dict[str, Any]:
    stored_rows = session.scalars(select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, BomItem.id)).all()
    all_rows = resolve_bom_rows(session, stored_rows)
    summaries = bom_summaries(session, all_rows, include_pending=True)
    status_counts = Counter(row.status or "未填写" for row in all_rows)
    rule_issue_count = len(build_bom_rule_issues(all_rows))
    latest_import = session.scalar(select(BomImportBatch).order_by(BomImportBatch.created_at.desc()))
    return {
        "total_rows": len(all_rows),
        "bom_count": len({row.bom_code for row in all_rows if row.bom_code}),
        "finished_bom_count": sum(item["bom_category"] == "finished" for item in summaries),
        "module_bom_count": sum(item["bom_category"] == "module" for item in summaries),
        "parent_count": len({row.parent_code for row in all_rows if row.parent_code}),
        "child_count": len({row.child_code for row in all_rows if row.child_code}),
        "unmatched_count": sum(row.child_match_status != "已匹配" for row in all_rows),
        "rule_issue_count": rule_issue_count,
        "status_counts": [{"status": status, "count": count} for status, count in sorted(status_counts.items())],
        "latest_import": bom_import_batch_to_dict(latest_import) if latest_import else None,
    }


@app.get("/api/bom/dashboard-detail")
def bom_dashboard_detail(metric: str = "rows", session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        result = build_bom_dashboard_detail(session, metric, include_pending=True)
        enrich_material_spec_links(session, result.get("rows", []), spec_field="child_spec", code_field="child_code", lookup_master=True)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/bom/items")
def list_bom_items(
    query: str = "",
    bom_code: str = "",
    parent_code: str = "",
    status: str = "",
    view: str = "all",
    page: int = 1,
    page_size: int = 300,
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = bom_items_statement(query=query, bom_code=bom_code, parent_code=parent_code, status=status, view=view, include_pending=True)
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page = max(int(page or 1), 1)
    page_size = max(min(int(page_size or 300), 1000), 1)
    full_query = bool(column_filters or sort_field or option_column)
    rows = resolve_bom_rows(session, session.scalars(stmt if full_query else stmt.offset((page - 1) * page_size).limit(page_size)).all())
    apply_bom_modified_fields(session, rows)
    header_ids = {row.bom_header_id for row in rows if row.bom_header_id}
    headers = {
        header.id: header
        for header in session.scalars(select(BomHeader).where(BomHeader.id.in_(header_ids))).all()
    } if header_ids else {}
    module_codes = active_bom_module_codes(session)
    terminal_codes = terminal_module_codes(session)
    payloads = [
            bom_item_to_dict(row, headers.get(row.bom_header_id), module_codes, terminal_codes)
            for row in rows
        ]
    if full_query:
        allowed = set(payloads[0]) if payloads else {"child_code", "module_property_label", "child_name", "child_spec", "child_description", "child_product_name", "child_product_description", "child_supplier", "child_brand_en", "quantity", "unit", "remark", "child_match_status"}
        result = filtered_table_page(payloads, allowed=allowed, column_filters=column_filters,
            sort_field=sort_field, sort_direction=sort_direction, option_column=option_column, page=page, page_size=page_size, max_page_size=1000)
        if not option_column:
            enrich_material_spec_links(session, result["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
        return result
    enrich_material_spec_links(session, payloads, spec_field="child_spec", code_field="child_code", lookup_master=True)
    return {
        "rows": payloads,
        "total": total, "page": page, "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@app.get("/api/public/boms")
def public_bom_list(
    query: str = "",
    limit: int = 60,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    keyword = normalize(query)
    # 分享页应与 BOM 管理左侧结构树保持同一数据范围，包含待审批和未使用 BOM。
    rows = bom_summaries(session, include_pending=True)
    if keyword:
        rows = [
            row for row in rows
            if any(
                keyword in normalize(row.get(field, ""))
                for field in ("bom_code", "kingdee_bom_code", "bom_name", "root_code", "root_name", "root_spec")
            )
        ]
    safe_limit = min(max(int(limit or 1), 1), 200)
    return {"total": len(rows), "rows": rows[:safe_limit]}


@app.get("/api/public/boms/{bom_code:path}/export")
def export_public_bom(
    bom_code: str,
    view: str = "multilevel",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    selected_code = clean_text(bom_code)
    normalized_view = "terminal" if view in {"terminal", "comprehensive"} else "multilevel"
    stored_rows = session.scalars(
        select(BomItem)
        .where(bom_management_item_condition())
        .order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    if selected_code not in {clean_text(row.bom_code) for row in rows}:
        raise HTTPException(status_code=404, detail=f"BOM不存在：{selected_code}")
    if normalized_view == "terminal":
        summary = build_terminal_bom_summary(
            rows,
            selected_code,
            selected_code,
            100000,
            terminal_module_codes(session),
        )
        workbook = bom_detail_workbook(build_terminal_bom_export_data(summary))
        suffix = "综合BOM"
    else:
        data = build_bom_multilevel(
            rows,
            selected_code,
            100000,
            terminal_module_codes(session),
        )
        workbook = bom_detail_workbook(data)
        suffix = "多级BOM"
    filename_code = re.sub(r"[^0-9A-Za-z._-]+", "_", selected_code) or "BOM"
    return bom_workbook_response(workbook, f"{filename_code}_{suffix}.xlsx")


@app.get("/api/public/boms/{bom_code:path}")
def public_bom_detail(
    bom_code: str,
    limit: int = 10000,
    view: str = "multilevel",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    code = clean_text(bom_code)
    stored_rows = session.scalars(
        select(BomItem)
        .where(bom_management_item_condition())
        .order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    normalized_view = "terminal" if view in {"terminal", "comprehensive"} else "multilevel"
    if normalized_view == "terminal":
        result = build_terminal_bom_summary(
            rows,
            code,
            code,
            min(max(int(limit or 1), 1), 20000),
            terminal_module_codes(session),
        )
        if not result.get("root_codes") or code not in {clean_text(row.bom_code) for row in rows}:
            raise HTTPException(status_code=404, detail=f"BOM不存在：{code}")
        result.update({"title": f"{code} 综合BOM", "view": "terminal"})
        enrich_material_spec_links(session, result["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
        return result
    result = build_bom_multilevel(
        rows,
        code,
        min(max(int(limit or 1), 1), 20000),
        terminal_module_codes(session),
    )
    if not result["exists"]:
        raise HTTPException(status_code=404, detail=f"BOM不存在：{code}")
    result["view"] = "multilevel"
    enrich_material_spec_links(session, result["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
    return result


@app.get("/api/bom/items/{item_id}")
def get_bom_item(item_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    stored = session.get(BomItem, item_id)
    if not stored:
        raise HTTPException(status_code=404, detail="BOM明细不存在")
    item = resolve_bom_rows(session, [stored])[0]
    apply_bom_modified_fields(session, [item])
    header = session.get(BomHeader, item.bom_header_id) if item.bom_header_id else None
    return bom_item_to_dict(item, header, active_bom_module_codes(session), terminal_module_codes(session))


@app.get("/api/bom/parents")
def bom_parent_list(
    bom_code: str = "",
    status: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    selected_code = clean_text(bom_code) or default_bom_code(session)
    rows = session.scalars(
        bom_items_statement(bom_code=selected_code, status=status, view="all", include_pending=True).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, rows)
    return build_bom_parent_list(rows, selected_code)


@app.get("/api/bom/terminal-summary")
def bom_terminal_summary(
    bom_code: str = "",
    parent_code: str = "",
    limit: int = 5000,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    selected_code = clean_text(bom_code) or default_bom_code(session)
    rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, rows)
    apply_bom_modified_fields(session, rows)
    root_code = clean_text(parent_code) or selected_code
    result = build_terminal_bom_summary(
        rows,
        selected_code,
        root_code,
        min(limit, 20000),
        terminal_module_codes(session),
    )
    enrich_material_spec_links(session, result["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
    return result


@app.get("/api/bom/tree")
def bom_tree(bom_code: str = "", session: Session = Depends(get_session)) -> dict[str, Any]:
    stored_rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    apply_bom_modified_fields(session, rows)
    summaries = bom_summaries(session, rows, include_pending=True)
    selected_code = clean_text(bom_code) or (summaries[0]["bom_code"] if summaries else "")
    module_codes = active_bom_module_codes(session)
    terminal_codes = terminal_module_codes(session)
    tree = build_bom_tree(rows, root_code=selected_code, terminal_module_codes=terminal_codes)
    nodes = []
    pending = list(tree)
    while pending:
        node = pending.pop()
        nodes.append(node)
        pending.extend(node.get("children", []))
    enrich_material_spec_links(session, nodes, lookup_master=True)
    return {
        "summaries": summaries,
        "selected_bom_code": selected_code,
        "tree": tree,
        "rows": [
            bom_item_to_dict(row, module_codes=module_codes, terminal_module_codes=terminal_codes)
            for row in rows
            if row.bom_code == selected_code
        ],
    }


@app.get("/api/bom/relationships")
def bom_relationships(bom_code: str = "", session: Session = Depends(get_session)) -> dict[str, Any]:
    stored_rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    selected_code = clean_text(bom_code) or default_bom_code(session)
    result = build_bom_relationships(rows, selected_code)
    if not result["current"]["exists"]:
        raise HTTPException(status_code=404, detail=f"BOM不存在：{selected_code}")
    return result


@app.get("/api/bom/multilevel")
def bom_multilevel(
    bom_code: str = "",
    limit: int = 20000,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stored_rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    selected_code = clean_text(bom_code) or default_bom_code(session)
    result = build_bom_multilevel(rows, selected_code, min(max(limit, 1), 50000))
    if not result["exists"]:
        raise HTTPException(status_code=404, detail=f"BOM不存在：{selected_code}")
    enrich_material_spec_links(session, result["rows"], spec_field="child_spec", code_field="child_code", lookup_master=True)
    return result


@app.get("/api/bom/lookup")
def bom_lookup(
    bom_code: str = "",
    parent_code: str = "",
    child_code: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    bom_value = clean_text(bom_code)
    parent_value = clean_text(parent_code)
    child_value = clean_text(child_code)
    return {
        "bom": lookup_bom_header(session, bom_value) if bom_value else None,
        "parent": lookup_bom_material(session, parent_value) if parent_value else None,
        "child": lookup_bom_material(session, child_value) if child_value else None,
    }


@app.post("/api/bom/compare")
def compare_boms(payload: BomCompareRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    parent_codes = []
    source_codes = payload.parent_codes or payload.bom_codes
    for code in source_codes:
        value = clean_text(code)
        if value and value not in parent_codes:
            parent_codes.append(value)
    if len(parent_codes) < 2:
        raise HTTPException(status_code=400, detail="请至少输入两个父级物料代码进行对比")
    if len(parent_codes) > 12:
        raise HTTPException(status_code=400, detail="一次最多对比12个父级物料代码")
    rows_by_parent = {
        code: session.scalars(select(BomItem).where(bom_management_item_condition(), BomItem.parent_code == code).order_by(cast(BomItem.level, Integer), BomItem.position, BomItem.child_code, BomItem.id)).all()
        for code in parent_codes
    }
    missing = [code for code, rows in rows_by_parent.items() if not rows]
    if missing:
        raise HTTPException(status_code=404, detail=f"父级物料代码不存在或无下级明细：{'、'.join(missing)}")
    rows_by_parent = {code: resolve_bom_rows(session, rows) for code, rows in rows_by_parent.items()}
    return build_bom_compare(rows_by_parent, compare_type="parent_code")


@app.get("/api/bom/change-records")
def bom_change_records(
    limit: int = 300,
    bom_code: str = "",
    action_type: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]] | dict[str, Any]:
    stmt = select(BomChangeRecord).order_by(BomChangeRecord.created_at.desc(), BomChangeRecord.id.desc())
    if clean_text(bom_code):
        stmt = stmt.where(BomChangeRecord.bom_code == clean_text(bom_code))
    if clean_text(action_type):
        stmt = stmt.where(BomChangeRecord.action_type == clean_text(action_type))
    full_scope = page is not None or bool(option_column)
    rows = session.scalars(stmt if full_scope else stmt.limit(min(limit, 5000))).all()
    payload = [bom_change_record_to_dict(row) for row in rows]
    if full_scope:
        for row in payload:
            row["parent_label"] = f'{row["parent_code"]} {row["parent_name"]}'.strip()
            row["child_label"] = f'{row["child_code"]} {row["child_name"]}'.strip()
            row["quantity_label"] = f'{row["quantity"]}{row.get("unit", "")}'
        return filtered_table_page(payload, allowed=set(payload[0]) if payload else {
            "created_at", "action_type", "bom_code", "parent_label", "child_label", "quantity_label", "source_method", "note"},
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page or 1, page_size=page_size)
    return payload


@app.get("/api/bom/change-records/export")
def export_bom_change_records(session: Session = Depends(get_session)) -> StreamingResponse:
    rows = session.scalars(select(BomChangeRecord).order_by(BomChangeRecord.created_at.desc(), BomChangeRecord.id.desc()).limit(100000)).all()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOM变更记录"
    headers = [
        "记录ID",
        "操作类型",
        "BOM明细ID",
        "BOM编码",
        "BOM名称",
        "版本",
        "父项代码",
        "父项名称",
        "子项代码",
        "子项名称",
        "用量",
        "单位",
        "来源方式",
        "修改前",
        "修改后",
        "操作人",
        "备注",
        "记录时间",
    ]
    sheet.append(headers)
    for row in rows:
        sheet.append(
            [
                row.id,
                row.action_type,
                row.bom_item_id,
                row.bom_code,
                row.bom_name,
                row.version,
                row.parent_code,
                row.parent_name,
                row.child_code,
                row.child_name,
                row.quantity,
                row.unit,
                row.source_method,
                row.before_data,
                row.after_data,
                row.operator,
                row.note,
                row.created_at.isoformat(timespec="seconds") if row.created_at else "",
            ]
        )
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("BOM变更记录.xlsx"),
    )


def _create_bom_item_record(
    payload: BomItemRequest,
    session: Session,
    duplicate_keys: set[tuple[int, str, str, str]] | None = None,
    source_sheet: str = "手动新增",
) -> BomItem:
    bom_code = clean_text(payload.bom_code)
    child_code = clean_text(payload.child_code)
    quantity = clean_text(payload.quantity)
    if not bom_code:
        raise ValueError("请先选择需要新增子项的BOM")
    if not child_code:
        raise ValueError("请填写子项物料代码")
    if not quantity:
        raise ValueError("请填写用量")
    template = session.scalar(
        select(BomItem)
        .where(bom_management_item_condition(), BomItem.bom_code == bom_code)
        .order_by(cast(BomItem.level, Integer), BomItem.position, BomItem.id)
    )
    if not template:
        raise ValueError(f"BOM不存在：{bom_code}")
    parent_code = clean_text(template.parent_code) or bom_code
    duplicate_key = (template.bom_header_id, parent_code, template.level or "1", child_code)
    duplicate = session.scalar(
        select(BomItem.id).where(
            bom_management_item_condition(),
            BomItem.bom_header_id == template.bom_header_id,
            BomItem.parent_code == parent_code,
            BomItem.level == (template.level or "1"),
            BomItem.child_code == child_code,
        )
    )
    if duplicate or (duplicate_keys is not None and duplicate_key in duplicate_keys):
        raise ValueError(f"当前BOM已存在子项：{child_code}")

    item = BomItem(
        bom_header_id=template.bom_header_id,
        bom_code=template.bom_code,
        bom_name=template.bom_name,
        version=template.version,
        parent_code=parent_code,
        parent_name=template.parent_name,
        parent_spec=template.parent_spec,
        child_code=child_code,
        quantity=quantity,
        level=template.level or "1",
        status=clean_text(payload.status) or "使用中",
        remark=clean_text(payload.remark),
        manual_override=True,
        source_file="BOM页面手动新增",
        source_sheet=source_sheet,
    )
    try:
        apply_bom_child_master(session, item, required=True, child_type=payload.child_type)
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc
    session.add(item)
    if duplicate_keys is not None:
        duplicate_keys.add(duplicate_key)
    return item


def create_bom_items(
    payload: BomItemBulkCreateRequest,
    session: Session,
    source_sheet: str = "批量新增",
) -> dict[str, Any]:
    if not payload.children:
        raise ValueError("请至少新增一项子模块或物料")
    items: list[BomItem] = []
    duplicate_keys: set[tuple[int, str, str, str]] = set()
    try:
        for child in payload.children:
            child_payload = child.model_copy(update={"bom_code": payload.bom_code or child.bom_code})
            items.append(_create_bom_item_record(child_payload, session, duplicate_keys, source_sheet=source_sheet))
        session.flush()
        ensure_bom_structure_acyclic(session.scalars(select(BomItem)).all())
        header = session.get(BomHeader, items[0].bom_header_id) if items[0].bom_header_id else None
        mark_bom_header_modified(header)
        rows = []
        for item in items:
            after = bom_item_to_dict(item, header)
            record_bom_change(session, "手动新增", item, after=after, source_method="手动新增", note="BOM页面批量新增子项")
            item.modified_fields = list(BOM_ITEM_EDITABLE_FIELDS)
            rows.append(bom_item_to_dict(item, header))
        session.commit()
        return {"created_count": len(rows), "rows": rows}
    except Exception:
        session.rollback()
        raise


@app.post("/api/bom/items")
def create_bom_item(payload: BomItemRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        result = create_bom_items(
            BomItemBulkCreateRequest(bom_code=payload.bom_code, children=[payload]),
            session,
            source_sheet="手动新增",
        )
        return result["rows"][0]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/bom/items/batch")
def create_bom_items_endpoint(
    payload: BomItemBulkCreateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return create_bom_items(payload, session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/bom/items/{item_id}")
def update_bom_item(item_id: int, payload: BomItemRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = session.get(BomItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="BOM明细不存在")
    before = bom_item_to_dict(item)
    original_child_code = clean_text(item.child_code)
    child_code = clean_text(payload.child_code)
    quantity = clean_text(payload.quantity)
    if not child_code:
        raise HTTPException(status_code=400, detail="请填写子项物料代码")
    if not quantity:
        raise HTTPException(status_code=400, detail="请填写用量")
    duplicate = session.scalar(
        select(BomItem.id).where(
            bom_management_item_condition(),
            BomItem.id != item.id,
            BomItem.bom_header_id == item.bom_header_id,
            BomItem.parent_code == item.parent_code,
            BomItem.level == item.level,
            BomItem.child_code == child_code,
        )
    )
    if duplicate:
        raise HTTPException(status_code=409, detail=f"当前BOM已存在子项：{child_code}")
    item.child_code = child_code
    item.quantity = quantity
    item.status = clean_text(payload.status) or "使用中"
    item.remark = clean_text(payload.remark)
    apply_bom_child_master(
        session,
        item,
        required=child_code != original_child_code,
        child_type=payload.child_type,
    )
    try:
        ensure_bom_structure_acyclic(session.scalars(select(BomItem)).all())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item.manual_override = True
    header = session.get(BomHeader, item.bom_header_id) if item.bom_header_id else None
    mark_bom_header_modified(header)
    after = bom_item_to_dict(item, header)
    record_bom_change(session, "手动修改", item, before=before, after=after, source_method="手动修改", note="BOM页面手动修改")
    session.commit()
    return bom_item_to_dict(item, header)


@app.delete("/api/bom/items/batch-delete")
def delete_bom_items(
    payload: BomItemBulkDeleteRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item_ids = list(dict.fromkeys(item_id for item_id in payload.item_ids if item_id > 0))
    if not item_ids:
        raise HTTPException(status_code=400, detail="请先选择需要删除的BOM子项")

    rows = session.scalars(
        select(BomItem).where(BomItem.id.in_(item_ids), bom_management_item_condition())
    ).all()
    rows_by_id = {row.id: row for row in rows}
    missing_ids = [item_id for item_id in item_ids if item_id not in rows_by_id]
    if missing_ids:
        missing_text = "、".join(str(item_id) for item_id in missing_ids)
        raise HTTPException(status_code=404, detail=f"BOM子项已不存在或不可删除：{missing_text}，本次未删除任何数据")

    ordered_rows = [rows_by_id[item_id] for item_id in item_ids]
    affected_bom_codes = sorted({clean_text(row.bom_code) for row in ordered_rows if clean_text(row.bom_code)})
    affected_header_ids = {row.bom_header_id for row in ordered_rows if row.bom_header_id is not None}
    for header_id in affected_header_ids:
        mark_bom_header_modified(session.get(BomHeader, header_id))
    for row in ordered_rows:
        before = bom_item_to_dict(row)
        record_bom_change(
            session,
            "手动删除",
            row,
            before=before,
            after={"deleted": True},
            source_method="批量删除",
            note="BOM结构树批量删除子项",
        )
        session.delete(row)
    session.flush()

    empty_bom_codes = []
    for bom_code in affected_bom_codes:
        remaining = session.scalar(
            select(func.count()).select_from(BomItem).where(
                bom_management_item_condition(),
                BomItem.bom_code == bom_code,
            )
        ) or 0
        if remaining == 0:
            empty_bom_codes.append(bom_code)
    session.commit()
    return {
        "ok": True,
        "deleted_count": len(ordered_rows),
        "deleted_ids": item_ids,
        "affected_bom_codes": affected_bom_codes,
        "empty_bom_codes": empty_bom_codes,
    }


@app.delete("/api/bom/items/{item_id}")
def delete_bom_item(item_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = session.get(BomItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="BOM明细不存在")
    before = bom_item_to_dict(item)
    header = session.get(BomHeader, item.bom_header_id) if item.bom_header_id else None
    mark_bom_header_modified(header)
    record_bom_change(session, "手动删除", item, before=before, after={}, source_method="手动删除", note="BOM页面删除子项")
    session.delete(item)
    session.commit()
    return {"ok": True}


@app.post("/api/bom/import")
async def import_bom(session: Session = Depends(get_session)) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.post("/api/bom/import-transfer/{transfer_id}")
def import_bom_transfer(transfer_id: str, mode: str = "append", session: Session = Depends(get_session)) -> dict[str, Any]:
    item = codex_transfer_item(transfer_id, module="bom")
    content = Path(item["converted_path"]).read_bytes()
    return import_bom_content(content, item.get("name") or item.get("source_name") or transfer_id, mode, session)


def bom_source_override_keys(header_key: str, item: BomItem) -> list[str]:
    keys: list[str] = []
    if clean_text(item.source_sheet) and item.source_row is not None:
        keys.append(f"{header_key}|source|{clean_text(item.source_sheet)}|{item.source_row}")
    if clean_text(item.child_code) or clean_text(item.position):
        keys.append(f"{header_key}|detail|{clean_text(item.child_code)}|{clean_text(item.position)}")
    return keys


def import_bom_content(content: bytes, source_file: str, mode: str, session: Session) -> dict[str, Any]:
    try:
        package = read_bom_import_package(content, source_file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    import_mode = "数据源刷新" if mode == "source" else ("替换同BOM编码" if mode == "replace" else "追加")
    previous_source_headers: dict[str, dict[str, Any]] = {}
    previous_source_items: dict[str, dict[str, Any]] = {}
    if mode == "source":
        old_headers = session.scalars(
            select(BomHeader).where(BomHeader.source_type == "系统BOM")
        ).all()
        header_keys: dict[int, str] = {}
        for old_header in old_headers:
            key = clean_text(old_header.kingdee_bom_code) or clean_text(old_header.structure_code)
            if key:
                header_keys[old_header.id] = key
                previous_source_headers[key] = {
                    "approval_status": old_header.approval_status,
                    "approval_note": old_header.approval_note,
                    "approved_by": old_header.approved_by,
                    "approved_at": old_header.approved_at,
                    "export_file": old_header.export_file,
                    "jump_layer": old_header.jump_layer,
                    "module_as_terminal": bool(old_header.module_as_terminal),
                    "bom_note": old_header.bom_note,
                    "bom_category": old_header.bom_category,
                    "version": old_header.version,
                    "manual_override": bool(old_header.manual_override),
                }
        old_header_ids = [header.id for header in old_headers]
        if old_header_ids:
            for old_item in session.scalars(select(BomItem).where(BomItem.bom_header_id.in_(old_header_ids))).all():
                if not old_item.manual_override:
                    continue
                override = {
                    "child_code": old_item.child_code,
                    "quantity": old_item.quantity,
                    "position": old_item.position,
                    "status": old_item.status,
                    "remark": old_item.remark,
                }
                for override_key in bom_source_override_keys(header_keys.get(old_item.bom_header_id, ""), old_item):
                    previous_source_items[override_key] = override
            session.execute(delete(BomItem).where(BomItem.bom_header_id.in_(old_header_ids)))
            session.execute(delete(BomHeader).where(BomHeader.id.in_(old_header_ids)))
    elif mode == "replace":
        structure_codes = {definition.header.structure_code for definition in package.definitions if definition.header.structure_code}
        kingdee_codes = {definition.header.kingdee_bom_code for definition in package.definitions if definition.header.kingdee_bom_code}
        filters = []
        if structure_codes:
            filters.append(BomHeader.structure_code.in_(structure_codes))
        if kingdee_codes:
            filters.append(BomHeader.kingdee_bom_code.in_(kingdee_codes))
        if filters:
            old_header_ids = session.scalars(select(BomHeader.id).where(or_(*filters))).all()
            if old_header_ids:
                session.execute(delete(BomItem).where(BomItem.bom_header_id.in_(old_header_ids)))
                session.execute(delete(BomHeader).where(BomHeader.id.in_(old_header_ids)))

    rows: list[BomItem] = []
    headers: list[BomHeader] = []
    for definition in package.definitions:
        draft = definition.header
        if mode == "source":
            draft.source_type = "系统BOM"
        header = BomHeader(
            structure_code=draft.structure_code,
            kingdee_bom_code=draft.kingdee_bom_code,
            bom_name=draft.bom_name,
            parent_name=draft.parent_name,
            parent_spec=draft.parent_spec,
            unit=draft.unit,
            product_quantity=draft.product_quantity,
            yield_rate=draft.yield_rate,
            version=draft.version or "001",
            use_status=draft.use_status,
            type_code=draft.type_code,
            audit_status=draft.audit_status,
            template_remark=draft.template_remark,
            jump_layer=draft.jump_layer,
            approval_status=draft.approval_status,
            source_type=draft.source_type,
            source_format=draft.source_format,
            source_file=draft.source_file,
            source_sheet=draft.source_sheet,
        )
        previous = previous_source_headers.get(clean_text(draft.kingdee_bom_code) or clean_text(draft.structure_code))
        if previous:
            if previous["approval_status"] != "待审批":
                header.approval_status = previous["approval_status"]
            header.approval_note = previous["approval_note"]
            header.approved_by = previous["approved_by"]
            header.approved_at = previous["approved_at"]
            header.export_file = previous["export_file"]
            header.jump_layer = previous["jump_layer"] or header.jump_layer
            header.module_as_terminal = previous["module_as_terminal"]
            header.bom_category = previous["bom_category"]
            if previous["manual_override"]:
                header.bom_note = previous["bom_note"]
                header.version = previous["version"] or header.version
                header.manual_override = True
        session.add(header)
        session.flush()
        headers.append(header)
        for row in definition.items:
            row.bom_header_id = header.id
            row.bom_code = draft.structure_code or row.bom_code
            row.parent_code = draft.structure_code or row.parent_code
            row.bom_name = draft.bom_name or row.bom_name
            row.parent_name = draft.parent_name or row.parent_name
            row.parent_spec = draft.parent_spec or row.parent_spec
            row.version = header.version or draft.version or row.version
            if header.approval_status in {"已批准", "已导出"}:
                row.status = "使用中"
            header_key = clean_text(header.kingdee_bom_code) or clean_text(header.structure_code)
            override = next(
                (
                    previous_source_items[key]
                    for key in bom_source_override_keys(header_key, row)
                    if key in previous_source_items
                ),
                None,
            )
            if override:
                row.child_code = override["child_code"]
                row.quantity = override["quantity"]
                row.position = override["position"]
                row.status = override["status"]
                row.remark = override["remark"]
                row.manual_override = True
            session.add(row)
            rows.append(row)
    session.flush()
    try:
        ensure_bom_structure_acyclic(session.scalars(select(BomItem)).all())
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    synchronize_bom_material_attributes(session, rows)
    if mode != "source":
        for row in rows:
            record_bom_change(session, "导入新增", row, source_method=import_mode, note=source_file)
    batch = BomImportBatch(
        source_file=source_file,
        sheet_name="、".join(package.sheet_names),
        import_mode=import_mode,
        imported_rows=len(rows),
        skipped_rows=package.skipped_rows,
        note=f"{package.source_format}；{len(headers)} 个BOM",
    )
    session.add(batch)
    session.commit()
    return {
        "imported_rows": len(rows),
        "imported_boms": len(headers),
        "skipped_rows": package.skipped_rows,
        "mode": import_mode,
        "source_format": package.source_format,
        "match_counts": dict(Counter(row.child_match_status for row in rows)),
        "batch": bom_import_batch_to_dict(batch),
    }


@app.get("/api/bom/export")
def export_bom_items(
    query: str = "",
    bom_code: str = "",
    status: str = "",
    view: str = "all",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    stored_rows = session.scalars(
        bom_items_statement(
            query=query,
            bom_code="",
            status=status,
            view=view,
            include_pending=True,
        ).limit(100000)
    ).all()
    resolved_rows = resolve_bom_rows(session, stored_rows)
    selected_code = clean_text(bom_code)
    if selected_code:
        export_codes = bom_export_definition_codes(
            resolved_rows,
            selected_code,
            terminal_module_codes(session),
        )
        resolved_rows = [
            row for row in resolved_rows
            if (clean_text(row.bom_code) or clean_text(row.parent_code)) in export_codes
        ]
    header_ids = {row.bom_header_id for row in stored_rows if row.bom_header_id}
    headers_by_id = {
        header.id: header
        for header in session.scalars(
            select(BomHeader).where(BomHeader.id.in_(header_ids))
        ).all()
    } if header_ids else {}
    workbook = build_draft_module_bom_workbook(
        build_draft_bom_definitions_from_rows(resolved_rows, headers_by_id),
        template_path=bom_draft_template_path(),
    )
    return bom_workbook_response(workbook, "BOM草稿格式导出.xlsx")


@app.get("/api/bom/dashboard-export")
def export_bom_dashboard_detail(
    metric: str = "rows",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    try:
        data = build_bom_dashboard_detail(session, metric, include_pending=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    workbook = bom_detail_workbook(data)
    return bom_workbook_response(workbook, f"{data['title']}导出.xlsx")


@app.get("/api/bom/terminal-summary/export")
def export_terminal_bom_summary(
    bom_code: str = "",
    parent_code: str = "",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    selected_code = clean_text(bom_code) or default_bom_code(session)
    rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, rows)
    root_code = clean_text(parent_code) or selected_code
    summary = build_terminal_bom_summary(
        rows,
        selected_code,
        root_code,
        100000,
        terminal_module_codes(session),
    )
    workbook = bom_detail_workbook(build_terminal_bom_export_data(summary))
    filename_code = re.sub(r"[^0-9A-Za-z._-]+", "_", selected_code) or "BOM"
    return bom_workbook_response(workbook, f"{filename_code}_综合BOM.xlsx")


@app.get("/api/bom/multilevel/export")
def export_multilevel_bom(
    bom_code: str = "",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    selected_code = clean_text(bom_code) or default_bom_code(session)
    stored_rows = session.scalars(
        select(BomItem).where(bom_management_item_condition()).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id).limit(100000)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    data = build_bom_multilevel(
        rows,
        selected_code,
        100000,
        terminal_module_codes(session),
    )
    if not data["exists"]:
        raise HTTPException(status_code=404, detail=f"BOM不存在：{selected_code}")
    workbook = bom_detail_workbook(data)
    filename_code = re.sub(r"[^0-9A-Za-z._-]+", "_", selected_code) or "BOM"
    return bom_workbook_response(workbook, f"{filename_code}_多级BOM.xlsx")


@app.get("/api/addition-records")
def addition_records(
    limit: int = 300,
    item_type: str = "",
    source_method: str = "",
    query: str = "",
    material_attr: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]] | dict[str, Any]:
    stmt = select(AdditionRecord).order_by(AdditionRecord.created_at.desc(), AdditionRecord.id.desc())
    if clean_text(item_type):
        stmt = stmt.where(AdditionRecord.item_type == clean_text(item_type))
    if clean_text(source_method):
        stmt = stmt.where(AdditionRecord.source_method == clean_text(source_method))
    if clean_text(material_attr):
        stmt = stmt.where(AdditionRecord.material_attr == clean_text(material_attr))
    if clean_text(query):
        text = f"%{clean_text(query)}%"
        stmt = stmt.where(
            or_(
                AdditionRecord.code.like(text),
                AdditionRecord.name.like(text),
                AdditionRecord.parent_prefix.like(text),
                AdditionRecord.category_prefix.like(text),
                AdditionRecord.note.like(text),
            )
        )
    full_scope = page is not None or bool(option_column)
    records = session.scalars(stmt if full_scope else stmt.limit(min(limit, 5000))).all()
    payload = [addition_record_to_dict(record) for record in records]
    if full_scope:
        for row in payload:
            row["category_label"] = row.get("parent_prefix") or row.get("category_prefix", "")
        return filtered_table_page(payload, allowed=set(AdditionRecord.__table__.columns.keys()) | {"category_label"},
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page or 1, page_size=page_size)
    return payload


@app.get("/api/modification-records")
def modification_records(
    limit: int = 300,
    item_type: str = "",
    source_method: str = "",
    query: str = "",
    material_attr: str = "",
    page: int | None = None, page_size: int = 100, column_filters: str = "",
    sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> list[dict[str, Any]] | dict[str, Any]:
    stmt = select(ModificationRecord).order_by(ModificationRecord.created_at.desc(), ModificationRecord.id.desc())
    if clean_text(item_type):
        stmt = stmt.where(ModificationRecord.item_type == clean_text(item_type))
    if clean_text(source_method):
        stmt = stmt.where(ModificationRecord.source_method == clean_text(source_method))
    if clean_text(material_attr):
        stmt = stmt.where(ModificationRecord.material_attr == clean_text(material_attr))
    if clean_text(query):
        text = f"%{clean_text(query)}%"
        stmt = stmt.where(
            or_(
                ModificationRecord.code.like(text),
                ModificationRecord.original_code.like(text),
                ModificationRecord.name.like(text),
                ModificationRecord.parent_prefix.like(text),
                ModificationRecord.category_prefix.like(text),
                ModificationRecord.changed_fields.like(text),
                ModificationRecord.note.like(text),
            )
        )
    full_scope = page is not None or bool(option_column)
    records = session.scalars(stmt if full_scope else stmt.limit(min(limit, 5000))).all()
    payload = [modification_record_to_dict(record) for record in records]
    if full_scope:
        return filtered_table_page(payload, allowed=set(ModificationRecord.__table__.columns.keys()),
            column_filters=column_filters, sort_field=sort_field, sort_direction=sort_direction,
            option_column=option_column, page=page or 1, page_size=page_size)
    return payload


@app.get("/api/addition-records/export")
def export_addition_records(session: Session = Depends(get_session)) -> StreamingResponse:
    records = session.scalars(select(AdditionRecord).order_by(AdditionRecord.created_at.desc(), AdditionRecord.id.desc())).all()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "新增记录"
    headers = [
        "记录ID",
        "类型",
        "编码",
        "名称",
        "全名",
        "规格型号",
        "商品品牌",
        "产品描述",
        "Product name",
        "Brand",
        "Product description",
        "物料属性",
        "计量单位",
        "物料状态",
        "上级分类",
        "所属分类",
        "来源方式",
        "状态",
        "操作人",
        "备注",
        "记录时间",
    ]
    sheet.append(headers)
    for record in records:
        sheet.append(
            [
                record.id,
                record.item_type,
                record.code,
                record.name,
                record.full_name,
                record.spec,
                record.brand,
                record.product_desc,
                record.product_name,
                record.brand_en,
                record.product_desc_en,
                record.material_attr,
                record.unit,
                record.material_status,
                record.parent_prefix,
                record.category_prefix,
                record.source_method,
                record.status,
                record.operator,
                record.note,
                record.created_at.isoformat(timespec="seconds") if record.created_at else "",
            ]
        )
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("新增记录.xlsx"),
    )


@app.get("/api/admin/tables")
def admin_tables(session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "label": TABLE_LABELS.get(name, name),
            "rows": admin_table_count(session, name, model),
        }
        for name, model in ADMIN_TABLE_MAP.items()
    ]


@app.get("/api/admin/table/{table_name}")
def admin_table(
    table_name: str,
    limit: int = 300,
    page: int = 1,
    page_size: int | None = None,
    query: str = "",
    column: str = "",
    column_filters: str = "", sort_field: str = "", sort_direction: str = "", option_column: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    model = admin_table_model(table_name)
    if not model:
        raise HTTPException(status_code=404, detail="表不存在")
    stmt, columns = filtered_table_statement(model, query, column, admin_table_source_type(table_name))
    if column_filters or sort_field or option_column:
        # Match the live values displayed in the grid, including resolved master data and dates.
        payload = resolved_admin_table_row_dicts(session, table_name, session.scalars(stmt).all(), columns)
        result = filtered_table_page(payload, allowed=set(columns), column_filters=column_filters,
            sort_field=sort_field, sort_direction=sort_direction, option_column=option_column,
            page=page, page_size=page_size or limit)
        return {"name": table_name, "label": TABLE_LABELS.get(table_name, table_name), "columns": columns,
            "column_labels": {name: COLUMN_LABELS.get(name, name) for name in columns}, **result}
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    requested_size = min(limit, 2000) if page_size is None else page_size
    max_size = 2000 if page_size is None else 200
    current, size, pages = normalize_pagination(total, 1 if page_size is None else page, requested_size, max_size)
    rows = session.scalars(stmt.offset((current - 1) * size).limit(size)).all()
    return {
        "name": table_name,
        "label": TABLE_LABELS.get(table_name, table_name),
        "columns": columns,
        "column_labels": {column_name: COLUMN_LABELS.get(column_name, column_name) for column_name in columns},
        "total": total,
        "page": current,
        "page_size": size,
        "pages": pages,
        "rows": resolved_admin_table_row_dicts(session, table_name, rows, columns),
    }


@app.get("/api/admin/table/{table_name}/export")
def export_admin_table(
    table_name: str,
    query: str = "",
    column: str = "",
    column_filters: str = "", sort_field: str = "", sort_direction: str = "",
    session: Session = Depends(get_session),
) -> StreamingResponse:
    model = admin_table_model(table_name)
    if not model:
        raise HTTPException(status_code=404, detail="表不存在")
    stmt, columns = filtered_table_statement(model, query, column, admin_table_source_type(table_name))
    rows = session.scalars(stmt).all()
    payload = resolved_admin_table_row_dicts(session, table_name, rows, columns)
    payload = filtered_table_page(payload, allowed=set(columns), column_filters=column_filters,
        sort_field=sort_field, sort_direction=sort_direction, page_size=max(len(payload), 1),
        max_page_size=max(len(payload), 1))["rows"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = TABLE_LABELS.get(table_name, table_name)[:31]
    sheet.append([COLUMN_LABELS.get(column_name, column_name) for column_name in columns])
    for row in payload:
        sheet.append([cell_value(row.get(column_name, "")) for column_name in columns])
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"{TABLE_LABELS.get(table_name, table_name)}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(filename),
    )


@app.get("/api/rules")
def rules(material_attr: str = "", session: Session = Depends(get_session)) -> dict[str, Any]:
    categories, _, _, _ = scoped_category_dicts(session, material_attr)
    material_codes_stmt = select(Material.code)
    material_codes_stmt = with_material_attr(material_codes_stmt, material_attr)
    material_codes = session.scalars(material_codes_stmt).all()
    pattern_counter = Counter(summarize_code_pattern(code) for code in material_codes)
    code_patterns = [{"pattern": pattern, "count": count} for pattern, count in pattern_counter.most_common(12)]
    rule_rows = []
    for category in categories:
        if category["child_count"] or category["material_count"] or category["level"] <= 3:
            rule_rows.append(category)
    recommendations = [
        "分类编码用点号分层，点号左边就是上级分类。",
        "新增物料类型时，系统先参考同级位数，再找下一个可用编号。",
        "同一上级分类下的物料流水号位数必须一致；已有 001、002 就继续 003。",
        "编号 9、99 多作为其它/备用类；单位数 1-9 用完后显示“已用完”。",
        "名称、规格型号、品牌会分别查重，确认后才写入后台数据库。",
    ]
    details = [
        {"rule": "分类层级", "explain": "例如 1.ELC.0.2.01 中，1.ELC.0.2 是上级，01 是下一级类型。"},
        {"rule": "同级位数", "explain": "如果同级已有 01、02，则新类型继续使用两位；如果同级是 1、2，则继续使用一位。"},
        {"rule": "指定编码", "explain": "可以只填末段 01，也可以直接填完整编码 1.ELC.0.2.01，完整编码会原样使用。"},
        {"rule": "物料流水号", "explain": "物料代码在末级分类后追加流水号；同一上级分类位数必须一致。已有 001、002 时继续 003，已有 0001、0002 时继续 0003；发现位数混用则停止出号并标记待维护。"},
        {"rule": "状态颜色", "explain": "已禁用、待维护、已标记会在树、查询表和后台数据库中用不同颜色提示。"},
    ]
    return {"patterns": code_patterns, "rules": rule_rows, "recommendations": recommendations, "details": details}


@app.post("/api/suggest/material")
def suggest_material(payload: MaterialSuggestRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    return material_suggestion_data(session, payload)


@app.post("/api/materials/classify")
def classify_material(
    payload: MaterialClassificationRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    result = material_intelligent_classification_data(session, payload)
    try:
        queued = classification_jobs.enqueue_review(
            payload, result, "分享页智能分类" if share_readonly_enabled() else "物料请购智能分类",
        )
        if queued:
            result["review_status"] = "queued"
    except (OSError, sqlite3.Error) as exc:
        logging.getLogger("platform.classification_jobs").error(
            "Could not persist classification review: %s", type(exc).__name__,
        )
        result["review_status"] = "unavailable"
    return result


def record_material_classification_feedback(
    session: Session,
    payload: MaterialClassificationFeedbackRequest,
    readonly_mode: bool | None = None,
    *,
    defer_knowledge: bool = False,
) -> dict[str, Any]:
    category = resolve_category(session, payload.selected_category_prefix)
    if not category:
        raise HTTPException(status_code=400, detail="确认的物料分类不存在")
    if has_category_children(session, category):
        raise HTTPException(status_code=400, detail="分类经验必须确认到末级分类")
    suggested_prefix = clean_text(payload.suggested_category_prefix)
    source = clean_text(payload.source) or "人工确认"
    if share_readonly_enabled() if readonly_mode is None else readonly_mode:
        source = (
            "分享页人工纠正"
            if suggested_prefix and suggested_prefix != category.prefix
            else "分享页导出确认"
        )
    row = upsert_classification_experience(
        session,
        payload,
        category.prefix,
        suggested_prefix,
        source,
    )
    session.commit()
    result = experience_to_dict(row)
    if not defer_knowledge:
        build_category_knowledge_card(session, category.prefix)
        session.commit()
        return result
    try:
        classification_jobs.enqueue_knowledge(result["category_prefix"])
        result["knowledge_status"] = "queued"
    except (OSError, sqlite3.Error) as exc:
        logging.getLogger("platform.classification_jobs").error(
            "Classification feedback saved but knowledge refresh could not be queued: %s", type(exc).__name__,
        )
        result["knowledge_status"] = "unavailable"
    return result


@app.post("/api/materials/classification-feedback")
def record_material_classification_feedback_api(
    payload: MaterialClassificationFeedbackRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return record_material_classification_feedback(session, payload, defer_knowledge=True)


@app.get("/api/materials/classification-experiences/stats")
def material_classification_experience_stats(
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    total = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1
        )
    ) or 0)
    trusted = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == "已确认",
        )
    ) or 0)
    pending = int(session.scalar(
        select(func.count()).select_from(MaterialClassificationExperience).where(
            MaterialClassificationExperience.active == 1,
            MaterialClassificationExperience.review_status == "待审核",
        )
    ) or 0)
    confirmed = int(session.scalar(
        select(func.coalesce(func.sum(MaterialClassificationExperience.confirmed_count), 0)).where(
            MaterialClassificationExperience.active == 1
        )
    ) or 0)
    corrections = int(session.scalar(
        select(func.coalesce(func.sum(MaterialClassificationExperience.correction_count), 0)).where(
            MaterialClassificationExperience.active == 1
        )
    ) or 0)
    return {
        "total_count": total,
        "trusted_count": trusted,
        "pending_count": pending,
        "confirmed_count": confirmed,
        "correction_count": corrections,
    }


@app.get("/api/classification-reviews")
def classification_reviews(
    status: str = "",
    query: str = "",
    page: int = 1,
    page_size: int = 50,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stmt = select(MaterialClassificationReview)
    status = clean_text(status)
    query = clean_text(query)
    if status:
        stmt = stmt.where(MaterialClassificationReview.status == status)
    if query:
        token = f"%{query}%"
        stmt = stmt.where(or_(
            MaterialClassificationReview.name.like(token),
            MaterialClassificationReview.spec.like(token),
            MaterialClassificationReview.brand.like(token),
            MaterialClassificationReview.suggested_category_prefix.like(token),
            MaterialClassificationReview.final_category_prefix.like(token),
        ))
    total = int(session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    current, size, pages = normalize_pagination(total, page, page_size, 200)
    rows = session.scalars(
        stmt.order_by(MaterialClassificationReview.updated_at.desc(), MaterialClassificationReview.id.desc())
        .offset((current - 1) * size)
        .limit(size)
    ).all()
    return {
        "total": total,
        "page": current,
        "page_size": size,
        "pages": pages,
        "items": [classification_review_to_dict(row) for row in rows],
    }


@app.get("/api/classification-reviews/summary")
def classification_reviews_summary(session: Session = Depends(get_session)) -> dict[str, Any]:
    result = classification_review_summary(session)
    try:
        result["background_jobs"] = classification_jobs.status()
    except (OSError, sqlite3.Error):
        result["background_jobs"] = {"available": False}
    return result


@app.post("/api/classification-reviews/{review_id}/decision")
def decide_classification_review_api(
    review_id: int,
    payload: MaterialClassificationReviewDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    review = session.get(MaterialClassificationReview, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="分类审核记录不存在")
    final_prefix = clean_text(payload.final_category_prefix)
    if clean_text(payload.action) != "驳回":
        category = resolve_category(session, final_prefix)
        if not category:
            raise HTTPException(status_code=400, detail="最终分类不存在")
        if has_category_children(session, category):
            raise HTTPException(status_code=400, detail="最终分类必须选择到末级")
    try:
        decide_classification_review(
            session,
            review,
            payload.action,
            final_prefix,
            payload.reviewer,
            payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session.commit()
    session.refresh(review)
    return classification_review_to_dict(review)


def classification_rule_to_dict(
    row: MaterialCategoryClassificationRule,
    category: MaterialCategory | None = None,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "category_prefix": row.category_prefix,
        "category_name": category.name if category else "",
        "category_full_name": category.full_name if category else "",
        "aliases": row.aliases,
        "positive_keywords": row.positive_keywords,
        "negative_keywords": row.negative_keywords,
        "spec_keywords": row.spec_keywords,
        "source": row.source,
        "version": row.version,
        "active": bool(row.active),
        "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else "",
    }


@app.get("/api/classification-knowledge/stats")
def classification_knowledge_stats(session: Session = Depends(get_session)) -> dict[str, Any]:
    return category_knowledge_statistics(session)


@app.get("/api/classification-knowledge")
def classification_knowledge_cards(
    query: str = "",
    terminal_only: bool = False,
    page: int = 1,
    page_size: int = 50,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    conditions = [MaterialCategoryKnowledgeCard.active == 1]
    query_text = clean_text(query)
    if terminal_only:
        conditions.append(MaterialCategoryKnowledgeCard.terminal == 1)
    if query_text:
        pattern = f"%{query_text}%"
        conditions.append(or_(
            MaterialCategoryKnowledgeCard.category_prefix.like(pattern),
            MaterialCategoryKnowledgeCard.category_name.like(pattern),
            MaterialCategoryKnowledgeCard.full_name.like(pattern),
            MaterialCategoryKnowledgeCard.aliases.like(pattern),
            MaterialCategoryKnowledgeCard.essential_attributes.like(pattern),
        ))
    total = int(session.scalar(
        select(func.count()).select_from(MaterialCategoryKnowledgeCard).where(*conditions)
    ) or 0)
    current_page, size, pages = normalize_pagination(total, page, page_size, 200)
    rows = session.scalars(
        select(MaterialCategoryKnowledgeCard)
        .where(*conditions)
        .order_by(
            MaterialCategoryKnowledgeCard.terminal.desc(),
            MaterialCategoryKnowledgeCard.category_prefix,
        )
        .offset((current_page - 1) * size)
        .limit(size)
    ).all()
    return {
        "total": total,
        "page": current_page,
        "page_size": size,
        "pages": pages,
        "items": [category_knowledge_card_to_dict(row) for row in rows],
        "stats": category_knowledge_statistics(session),
    }


@app.post("/api/classification-knowledge/rebuild")
def rebuild_classification_knowledge(
    payload: ClassificationKnowledgeRebuildRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    prefixes = list(dict.fromkeys(
        clean_text(prefix) for prefix in payload.prefixes if clean_text(prefix)
    ))
    if prefixes:
        existing = set(session.scalars(
            select(MaterialCategory.prefix).where(MaterialCategory.prefix.in_(prefixes))
        ).all())
        missing = [prefix for prefix in prefixes if prefix not in existing]
        if missing:
            raise HTTPException(
                status_code=400,
                detail={"message": "部分分类不存在", "missing_prefixes": missing[:20]},
            )
    result = rebuild_category_knowledge_cards(session, prefixes or None)
    session.commit()
    return {**result, "stats": category_knowledge_statistics(session)}


@app.post("/api/classification-knowledge/{category_prefix}/enrich")
def enrich_classification_knowledge(
    category_prefix: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        result = enrich_category_knowledge_card(session, category_prefix)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    session.commit()
    return {
        **{key: value for key, value in result.items() if key != "card"},
        "card": category_knowledge_card_to_dict(result["card"]),
    }


@app.get("/api/classification-knowledge/{category_prefix}")
def classification_knowledge_card_detail(
    category_prefix: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    card = session.scalar(
        select(MaterialCategoryKnowledgeCard).where(
            MaterialCategoryKnowledgeCard.category_prefix == clean_text(category_prefix),
            MaterialCategoryKnowledgeCard.active == 1,
        )
    )
    if card is None:
        raise HTTPException(status_code=404, detail="分类知识卡不存在")
    return category_knowledge_card_to_dict(card)


@app.get("/api/classification-rules")
def classification_rules(query: str = "", session: Session = Depends(get_session)) -> dict[str, Any]:
    ensure_default_classification_rules(session)
    session.commit()
    rows = session.scalars(
        select(MaterialCategoryClassificationRule)
        .order_by(MaterialCategoryClassificationRule.category_prefix)
    ).all()
    categories = {
        row.prefix: row
        for row in session.scalars(select(MaterialCategory)).all()
    }
    query_key = normalize(query)
    items = [
        classification_rule_to_dict(row, categories.get(row.category_prefix))
        for row in rows
    ]
    if query_key:
        items = [
            item for item in items
            if query_key in normalize(" ".join(str(value) for value in item.values()))
        ]
    return {"total": len(items), "items": items}


@app.put("/api/classification-rules/{category_prefix}")
def update_classification_rule(
    category_prefix: str,
    payload: MaterialClassificationRuleUpdateRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    category = resolve_category(session, category_prefix)
    if not category:
        raise HTTPException(status_code=404, detail="物料分类不存在")
    row = session.scalar(
        select(MaterialCategoryClassificationRule).where(
            MaterialCategoryClassificationRule.category_prefix == category.prefix
        )
    )
    if row is None:
        row = MaterialCategoryClassificationRule(category_prefix=category.prefix, source="人工维护")
        session.add(row)
    row.aliases = clean_text(payload.aliases)
    row.positive_keywords = clean_text(payload.positive_keywords)
    row.negative_keywords = clean_text(payload.negative_keywords)
    row.spec_keywords = clean_text(payload.spec_keywords)
    row.active = 1 if payload.active else 0
    row.source = "人工维护"
    row.version = int(row.version or 0) + 1
    session.commit()
    session.refresh(row)
    build_category_knowledge_card(session, category.prefix)
    session.commit()
    return classification_rule_to_dict(row, category)


@app.post("/api/translate/material-fields")
def translate_material_fields(
    payload: MaterialTranslationRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    results = translate_material_items(session, payload.items)
    return {"total": len(results), "results": results}


@app.post("/api/suggest/materials/batch")
def suggest_materials_batch(payload: BatchMaterialSuggestRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    reserved: dict[str, list[tuple[int, int]]] = defaultdict(list)
    results: list[dict[str, Any]] = []
    conflicts = {
        row: group
        for group in duplicate_spec_groups((index, item.spec) for index, item in enumerate(payload.items, 1))
        for row in group["rows"]
    }
    for index, item in enumerate(payload.items, start=1):
        data = batch_duplicate_suggestion(conflicts[index]) if index in conflicts else material_suggestion_data(session, item, reserved)
        data["row"] = index
        results.append(data)
        code = clean_text(data.get("suggested_code", ""))
        if code and code != USED_UP_TEXT and data.get("category"):
            reserved[data["category"]["prefix"]].append((serial_number(code), serial_width(code)))
    return {"total": len(payload.items), "results": results}


@app.get("/api/suggest/materials/import-template")
def material_suggest_import_template() -> StreamingResponse:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "批量编码建议"
    sheet.append(MATERIAL_SUGGEST_IMPORT_HEADERS)
    sheet.freeze_panes = "A2"
    autofit_sheet(sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers("批量新增编码建议模板.xlsx"),
    )


@app.get("/api/suggest/materials/purchase-request-template")
def material_purchase_request_template(session: Session = Depends(get_session)) -> StreamingResponse:
    path = resolve_material_purchase_request_template(session)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"未找到采购申请模板：{path}")
    try:
        buffer = build_live_purchase_request_workbook(session, [])
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"采购申请模板刷新失败：{exc}") from exc
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=download_headers(path.with_suffix(".xlsx").name) | {"Cache-Control": "no-store"},
    )


@app.get("/api/suggest/materials/purchase-request-template-info")
def material_purchase_request_template_info(session: Session = Depends(get_session)) -> dict[str, Any]:
    path = resolve_material_purchase_request_template(session)
    if not path.is_file():
        return {"available": False, "filename": path.name, "modified_at": "", "size": 0, "version": ""}
    stat = path.stat()
    try:
        modified_at = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        modified_at = ""
    material_count = session.scalar(select(func.count()).select_from(Material)) or 0
    project_count = session.scalar(select(func.count()).select_from(Project)) or 0
    return {
        "available": True,
        "filename": path.name,
        "modified_at": modified_at,
        "size": stat.st_size,
        "material_count": material_count,
        "project_count": project_count,
        "version": purchase_request_template_info_version(session, path),
    }


@app.post("/api/suggest/materials/import")
async def import_material_suggestions(
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.get("/api/suggest/materials/codex-staging/status")
def material_suggest_codex_staging_status() -> dict[str, Any]:
    if not CODEX_MATERIAL_SUGGEST_STAGING_PATH.exists():
        return {
            "exists": False,
            "path": str(CODEX_MATERIAL_SUGGEST_STAGING_PATH),
            "message": "未找到中转数据，请先导入标准格式工作簿",
        }
    stat = CODEX_MATERIAL_SUGGEST_STAGING_PATH.stat()
    return {
        "exists": True,
        "path": str(CODEX_MATERIAL_SUGGEST_STAGING_PATH),
        "size": stat.st_size,
        "updated_at": stat.st_mtime,
    }


@app.post("/api/suggest/materials/codex-staging")
def suggest_materials_from_codex_staging(
    material_attr: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    source_name, items = read_material_suggest_codex_staging()
    attr = clean_text(material_attr)
    if attr:
        items = [item.model_copy(update={"material_attr": attr}) for item in items]
    if not items:
        raise HTTPException(status_code=400, detail="Codex中转数据为空，请先让Codex重新生成中转数据")
    suggestion = suggest_materials_batch(BatchMaterialSuggestRequest(items=items), session)
    return {
        "filename": source_name or CODEX_MATERIAL_SUGGEST_STAGING_PATH.name,
        "sheet": "Codex中转数据",
        "total": len(items),
        "items": [material_suggest_payload_to_dict(item) for item in items],
        "results": suggestion["results"],
    }


@app.post("/api/suggest/materials/from-transfer/{transfer_id}")
def suggest_materials_from_transfer(
    transfer_id: str,
    material_attr: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    transfer = codex_transfer_item(transfer_id, module="material_suggest")
    content = Path(transfer["converted_path"]).read_bytes()
    try:
        sheet_name, items = read_material_suggest_import_items(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    attr = clean_text(material_attr)
    if attr:
        items = [row.model_copy(update={"material_attr": attr}) for row in items]
    if not items:
        raise HTTPException(status_code=400, detail="中转文件中未读取到可生成建议的物料数据")
    suggestion = suggest_materials_batch(BatchMaterialSuggestRequest(items=items), session)
    return {
        "filename": transfer.get("name") or transfer.get("source_name") or transfer_id,
        "sheet": sheet_name,
        "total": len(items),
        "items": [material_suggest_payload_to_dict(item) for item in items],
        "results": suggestion["results"],
    }


def material_suggestion_data(
    session: Session,
    payload: MaterialSuggestRequest,
    reserved_serials: list[tuple[int, int]] | dict[str, list[tuple[int, int]]] | None = None,
) -> dict[str, Any]:
    empty_char_warnings = material_empty_char_warnings(payload)
    payload = material_suggest_with_defaults(payload)
    raw_prefix = clean_text(payload.category_prefix)
    duplicates = material_duplicates(session, payload)
    duplicate_risk = material_duplicate_risk(duplicates)
    bilingual_conflicts = material_bilingual_conflicts(payload)
    missing = missing_material_fields(payload)
    existing_material = existing_material_by_code(session, raw_prefix)
    if existing_material:
        category = resolve_category(session, existing_material.category_prefix)
        risk_assessment = material_risk_assessment(
            duplicate_risk=duplicate_risk,
            missing=missing,
            empty_char_warnings=empty_char_warnings,
            category_exists=bool(category),
            existing_material=existing_material,
            bilingual_conflicts=bilingual_conflicts,
        )
        warnings = [
            f"分类前缀填写的是已有物料编码：{existing_material.code}，该物料已存在，所属分类为 {existing_material.category_prefix}",
            f"已有物料信息：{existing_material.name or '-'} / {existing_material.spec or '-'}",
        ]
        warnings.extend(empty_char_warnings)
        return {
            "status": "已有物料",
            "suggested_code": "",
            "category": category_to_dict(category) if category else None,
            "warnings": warnings,
            "duplicates": duplicates,
            "duplicate_risk": duplicate_risk,
            "risk_assessment": risk_assessment,
            "missing_fields": [item for item in missing if item != "分类前缀"],
            "empty_char_warnings": empty_char_warnings,
            "bilingual_conflicts": bilingual_conflicts,
            "naming_rule": {"status": "未检查", "message": "输入内容已命中已有物料，无需生成新增编码", "examples": []},
            "existing_material": material_to_dict(existing_material),
            "category_inference": {
                "status": "已有物料",
                "applied": False,
                "message": f"已识别为已有物料 {existing_material.code}",
            },
        }

    category_input_warning = ""
    category = resolve_category(session, raw_prefix)
    if not category and is_material_code(raw_prefix):
        parent = resolve_category(session, parent_prefix(raw_prefix))
        if parent:
            category = parent
            category_input_warning = f"分类前缀疑似填写了完整物料编码，已按父级分类 {parent.prefix} 处理"

    category_inference = material_category_inference_from_hint(session, payload)
    if category_inference is None:
        category_inference = infer_material_category(session, payload, category)
    category_has_child = bool(category and has_category_children(session, category))
    if category_inference and category_inference.get("auto_apply") and not payload.category_locked and (
        (not category and not raw_prefix)
        or category_has_child
    ):
        inferred_category = category_inference["category"]
        category_inference["applied"] = inferred_category.prefix != (category.prefix if category else "")
        if category_inference["applied"]:
            category = inferred_category
        elif not category:
            category = inferred_category

    if not category:
        needs_manual_category = bool(
            not raw_prefix
            and category_inference
            and (category_inference.get("decision") or {}).get("action") == "人工确认"
        )
        category_message = (
            f"系统找到候选分类 {category_inference['category'].prefix} "
            f"{category_inference['category'].name}，但未达到自动采用门槛，请人工确认分类"
            if needs_manual_category
            else (
                "未找到可适用的现有分类，建议先新增物料分类；"
                "已继续核对物料名称、规格型号和品牌是否重复"
            )
        )
        risk_assessment = material_risk_assessment(
            duplicate_risk=duplicate_risk,
            missing=missing,
            empty_char_warnings=empty_char_warnings,
            category_exists=False,
            bilingual_conflicts=bilingual_conflicts,
        )
        return {
            "status": "需确认分类" if needs_manual_category else "需新增分类",
            "suggested_code": "",
            "category": None,
            "warnings": [category_message],
            "duplicates": duplicates,
            "duplicate_risk": duplicate_risk,
            "risk_assessment": risk_assessment,
            "category_recommendation": {
                "required": not needs_manual_category,
                "status": "需确认分类" if needs_manual_category else "需新增分类",
                "input_prefix": raw_prefix,
                "duplicate_check_completed": True,
                "message": category_message,
            },
            "missing_fields": missing,
            "empty_char_warnings": empty_char_warnings,
            "bilingual_conflicts": bilingual_conflicts,
            "naming_rule": {"status": "未检查", "message": "分类前缀不存在，无法判断同类型命名规律", "examples": []},
            "category_inference": category_inference_response(category_inference),
            "category_validation": {
                "status": "未检查",
                "message": category_message,
            },
        }

    missing = [item for item in missing if item != "分类前缀"] if category else missing
    category_validation = material_category_validation(
        session,
        payload,
        category,
        inference=category_inference,
    )
    serials = [
        (item.serial_number, item.serial_width)
        for item in session.scalars(
            select(Material).where(Material.category_prefix == category.prefix)
        )
    ]
    serials.extend(reserved_serials_for_category(reserved_serials, category.prefix))
    suggestion = next_material_code(category.prefix, serials)
    warnings = []
    if category_input_warning:
        warnings.append(category_input_warning)
    if category_inference and category_inference.get("applied"):
        warnings.append(category_inference["message"])
    if has_category_children(session, category):
        warnings.append("该分类存在下级类型，建议确认是否应选择末级分类")
    if suggestion.status in {"已用完", "需维护"}:
        warnings.append(suggestion.note)
    if duplicates["identity"]:
        warnings.append("名称、规格型号、品牌组合已存在")
    elif duplicates["name"] or duplicates["spec"]:
        warnings.append("名称或规格型号存在相似/重复记录")
    if category_validation["status"] == "需确认":
        warnings.append(category_validation["message"])
    warnings.extend(empty_char_warnings)
    naming_rule = material_naming_rule(session, category, payload)
    if naming_rule["status"] == "提醒":
        warnings.append(naming_rule["message"])
    warnings.extend(conflict["message"] for conflict in bilingual_conflicts)
    final_category_has_children = has_category_children(session, category)
    risk_assessment = material_risk_assessment(
        duplicate_risk=duplicate_risk,
        missing=missing,
        empty_char_warnings=empty_char_warnings,
        category_exists=True,
        category_has_children=final_category_has_children,
        category_validation=category_validation,
        category_inference=category_inference_response(category_inference),
        naming_rule=naming_rule,
        suggestion_status=suggestion.status,
        category_input_warning=category_input_warning,
        bilingual_conflicts=bilingual_conflicts,
    )
    status = suggestion.status
    if suggestion.status == "可用":
        if duplicate_risk["blocking"]:
            status = "重复" if duplicates["identity"] else "高风险"
        elif bilingual_conflicts:
            status = "高风险"
        elif missing:
            status = "需补全"
        elif empty_char_warnings:
            status = "需清理"
        elif category_validation["status"] == "需确认":
            status = "需确认"
        elif duplicate_risk["level"] == "中风险":
            status = "需确认"
        elif duplicates["identity"]:
            status = "重复"
        elif category_inference and category_inference.get("applied"):
            status = "需确认"
        elif naming_rule["status"] == "提醒":
            status = "需确认"
        else:
            status = "可用"
    return {
        "status": status,
        "suggested_code": suggestion.code,
        "category": category_to_dict(category),
        "warnings": warnings,
        "duplicates": duplicates,
        "duplicate_risk": duplicate_risk,
        "risk_assessment": risk_assessment,
        "missing_fields": missing,
        "empty_char_warnings": empty_char_warnings,
        "bilingual_conflicts": bilingual_conflicts,
        "naming_rule": naming_rule,
        "note": suggestion.note,
        "category_inference": category_inference_response(category_inference),
        "category_validation": category_validation,
    }


def default_new_material_summary_config() -> dict[str, str]:
    return {
        "source_folder": str(DEFAULT_NEW_MATERIAL_SOURCE_FOLDER),
        "output_folder": str(DEFAULT_KINGDEE_MATERIAL_OUTPUT_FOLDER),
        "template_path": str(DEFAULT_KINGDEE_MATERIAL_TEMPLATE),
        "staging_file": str(DEFAULT_KINGDEE_MATERIAL_STAGING_FILE),
        "importer_exe": str(DEFAULT_KINGDEE_MATERIAL_IMPORTER),
    }


def discover_kingdee_material_template() -> Path:
    if DEFAULT_KINGDEE_MATERIAL_TEMPLATE.is_file():
        return DEFAULT_KINGDEE_MATERIAL_TEMPLATE
    template_dir = DEFAULT_KINGDEE_MATERIAL_TEMPLATE.parent
    if template_dir.is_dir():
        candidates = sorted(
            (
                path
                for path in template_dir.rglob("*")
                if path.is_file()
                and path.suffix.lower() == ".xls"
                and "物料" in path.stem
                and "模板" in path.stem
                and "采购申请" not in path.stem
            ),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    return DEFAULT_KINGDEE_MATERIAL_TEMPLATE


def save_kingdee_bos_password(password: str) -> None:
    value = str(password or "")
    if not value:
        raise ValueError("金蝶BOS登录密码不能为空")
    import win32crypt

    encrypted = win32crypt.CryptProtectData(
        value.encode("utf-8"),
        "Material Code System - Kingdee BOS",
        None,
        None,
        None,
        0,
    )
    KINGDEE_BOS_PASSWORD_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = KINGDEE_BOS_PASSWORD_PATH.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(KINGDEE_BOS_PASSWORD_PATH)


def load_saved_kingdee_bos_password() -> str:
    if not KINGDEE_BOS_PASSWORD_PATH.is_file():
        return ""
    try:
        import win32crypt

        _, decrypted = win32crypt.CryptUnprotectData(
            KINGDEE_BOS_PASSWORD_PATH.read_bytes(),
            None,
            None,
            None,
            0,
        )
        return decrypted.decode("utf-8")
    except Exception:
        # The encrypted credential can become invalid after a Windows profile
        # change or a copied data directory. Treat it as absent so the API can
        # request a fresh password instead of returning HTTP 500.
        return ""


def load_new_material_summary_config() -> dict[str, Any]:
    config = default_new_material_summary_config()
    try:
        saved = json.loads(NEW_MATERIAL_SUMMARY_CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in config:
                value = clean_text(saved.get(key))
                if value:
                    config[key] = value
    except (OSError, ValueError, TypeError):
        pass
    if Path(config["importer_exe"]).name.casefold() == "fimport.exe":
        config["importer_exe"] = str(DEFAULT_KINGDEE_MATERIAL_IMPORTER)
    legacy_staging = Path(r"C:\erp-demo\import\materials.xls")
    if str(Path(config["staging_file"]).expanduser()).casefold() == str(legacy_staging).casefold():
        config["staging_file"] = str(Path(config["output_folder"]).expanduser() / "物料.XLS")
    if not Path(config["template_path"]).expanduser().is_file():
        config["template_path"] = str(discover_kingdee_material_template())
    config["password_saved"] = bool(load_saved_kingdee_bos_password())
    return config


def save_new_material_summary_config(payload: NewMaterialSummaryConfigRequest) -> dict[str, str]:
    config = {
        key: clean_text(value)
        for key, value in payload.model_dump().items()
    }
    source_folder = Path(config["source_folder"]).expanduser()
    output_folder = Path(config["output_folder"]).expanduser()
    output_folder.mkdir(parents=True, exist_ok=True)
    template_path = Path(config["template_path"]).expanduser()
    if not template_path.is_file():
        raise ValueError(f"金蝶模板文件不存在：{template_path}")
    staging_file = Path(config["staging_file"]).expanduser()
    staging_file.parent.mkdir(parents=True, exist_ok=True)
    importer_exe = Path(config["importer_exe"]).expanduser()
    if config["importer_exe"] and not importer_exe.is_file():
        raise ValueError(f"金蝶导入工具不存在：{importer_exe}")
    normalized = {
        "source_folder": str(source_folder),
        "output_folder": str(output_folder),
        "template_path": str(template_path),
        "staging_file": str(staging_file),
        "importer_exe": str(importer_exe),
    }
    NEW_MATERIAL_SUMMARY_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = NEW_MATERIAL_SUMMARY_CONFIG_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(NEW_MATERIAL_SUMMARY_CONFIG_PATH)
    return normalized


def kingdee_material_import_row(row: NewMaterialSummary, brand: MaterialBrand | None) -> dict[str, Any]:
    unit = clean_text(row.unit) or DEFAULT_MATERIAL_UNIT
    values: dict[str, Any] = {
        "代码": clean_text(row.suggested_code),
        "名称": clean_text(row.material_name),
        "明细": True,
        "规格型号": clean_text(row.spec),
        "产品描述": clean_text(row.product_desc),
        "Product name": clean_text(row.product_name),
        "Product description": clean_text(row.product_desc_en),
        "商品品牌_FName": clean_text(brand.name) if brand else "",
        "商品品牌_FNumber": clean_text(brand.code) if brand else "",
        "Brand": clean_text(row.brand_en),
        "物料属性_FName": clean_text(row.material_attr) or DEFAULT_MATERIAL_ATTR,
    }
    values.update({header: unit for header in KINGDEE_UNIT_NAME_HEADERS})
    values.update({header: f"{unit}\r\n" for header in KINGDEE_UNIT_GROUP_HEADERS})
    values.update({header: "" for header in KINGDEE_FORCED_BLANK_HEADERS})
    values.update({header: "" for header in KINGDEE_SUPPLIER_BLANK_HEADERS})
    return values


def normalize_kingdee_header(value: Any) -> str:
    # 旧版金蝶 XLS 常把表头保存为带前缀单引号的文本；Excel/WPS
    # 重新保存后会去掉该前缀，比较和写入时必须视为同一个表头。
    return clean_text(value).replace("\r", "").replace("\n", "").lstrip("'").strip()


def clean_kingdee_export_value(header: str, value: Any) -> Any:
    """清理金蝶数据单元格的边界空白，保留单位组字段的模板换行。"""
    if not isinstance(value, str):
        return value
    cleaned = clean_text(value)
    if normalize_kingdee_header(header) in KINGDEE_UNIT_GROUP_HEADERS:
        return f"{cleaned}\r\n" if cleaned else ""
    return cleaned


def normalize_kingdee_export_row(values: dict[str, Any]) -> dict[str, Any]:
    return {
        header: clean_kingdee_export_value(header, value)
        for header, value in values.items()
    }


def merge_kingdee_template_row(
    headers: list[Any] | tuple[Any, ...],
    template_values: list[Any] | tuple[Any, ...],
    overrides: dict[str, Any],
) -> list[Any]:
    if len(headers) != len(template_values):
        raise ValueError("金蝶模板表头与样板行列数不一致")
    columns: dict[str, int] = {}
    for index, header in enumerate(headers):
        normalized = normalize_kingdee_header(header)
        if normalized and normalized not in columns:
            columns[normalized] = index
    merged = list(template_values)
    effective = dict(overrides)
    effective.update({header: "" for header in KINGDEE_FORCED_BLANK_HEADERS})
    effective.update({header: "" for header in KINGDEE_SUPPLIER_BLANK_HEADERS})
    for header, value in effective.items():
        index = columns.get(normalize_kingdee_header(header))
        if index is not None:
            merged[index] = value
    return merged


def json_list(value: str) -> list[Any]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def new_material_summary_review(
    session: Session,
    row: NewMaterialSummary,
) -> MaterialClassificationReview | None:
    fingerprint = classification_review_fingerprint(
        MaterialSuggestRequest(name=row.material_name, spec=row.spec)
    )
    if not fingerprint:
        return None
    return session.scalar(
        select(MaterialClassificationReview).where(
            MaterialClassificationReview.fingerprint == fingerprint
        )
    )


def new_material_summary_to_dict(
    row: NewMaterialSummary,
    session: Session | None = None,
) -> dict[str, Any]:
    result = {
        column.name: (
            getattr(row, column.name).isoformat(timespec="seconds")
            if isinstance(getattr(row, column.name), datetime)
            else getattr(row, column.name)
        )
        for column in NewMaterialSummary.__table__.columns
    }
    source_history = [item for item in json_list(row.source_details) if isinstance(item, dict)]
    active_sources = [item for item in source_history if new_material_source_is_active(item)]
    sources = active_sources or source_history
    if not source_history:
        request_numbers = [value for value in row.request_numbers.split("、") if clean_text(value)]
        demand_ids = json_list(row.source_demand_ids)
        requisition_ids = json_list(row.source_requisition_ids)
        if demand_ids:
            sources = [
                {
                    "source_key": f"demand:{demand_id}",
                    "source_type": "demand",
                    "source_label": "物料需求单",
                    "source_id": demand_id,
                    "application_no": request_numbers[index] if index < len(request_numbers) else row.request_numbers,
                    "applicant": "",
                    "source_file": "",
                    "source_row": "",
                    "material_code": row.source_material_codes,
                }
                for index, demand_id in enumerate(demand_ids)
            ]
        else:
            looks_like_template = any(
                str(value).casefold().endswith((".xlsx", ".xlsm", ".xls"))
                for value in requisition_ids
            )
            source_type = "template" if looks_like_template else "legacy"
            source_label = "模板导入（无请购需求）" if looks_like_template else "历史汇总"
            sources = [
                {
                    "source_key": f"{source_type}:{index}:{request_no}",
                    "source_type": source_type,
                    "source_label": source_label,
                    "application_no": request_no,
                    "applicant": "",
                    "source_file": "",
                    "source_row": "",
                    "material_code": row.source_material_codes,
                }
                for index, request_no in enumerate(request_numbers, start=1)
            ]
    result["sources"] = sources
    review = new_material_summary_review(session, row) if session is not None else None
    result["classification"] = classification_review_to_dict(review) if review is not None else {
        "id": 0,
        "suggested_category_prefix": row.category_prefix,
        "suggested_category_name": "",
        "final_category_prefix": "",
        "confidence_level": "",
        "confidence_percent": 0,
        "decision_reason": "尚未生成独立分类审核记录",
        "status": "待审核",
        "candidates": [],
        "hierarchy": {},
    }
    return result


def new_material_source_detail(record: dict[str, Any]) -> dict[str, Any]:
    source_type = clean_text(record.get("source_type")) or "template"
    source_labels = {
        "demand": "物料需求单",
        "template": "模板导入（无请购需求）",
        "folder": "模板导入（无请购需求）",
        "requisition": "历史请购",
    }
    source_id = record.get("source_id", "")
    item_id = record.get("item_id", "")
    item = record.get("item") or {}
    source_file = clean_text(record.get("source_file") or item.get("source_file"))
    source_row = clean_text(record.get("source_row") or item.get("source_row"))
    return {
        "source_key": f"{source_type}:{source_id}:{item_id}",
        "source_type": source_type,
        "source_label": source_labels.get(source_type, "其他来源"),
        "source_id": source_id,
        "item_id": item_id,
        "application_no": clean_text(record.get("request_no")) or source_file or str(source_id),
        "applicant": clean_text(record.get("applicant") or item.get("requester")),
        "source_file": source_file,
        "source_row": source_row,
        "material_code": clean_text(item.get("material_code")),
        "quantity": clean_text(item.get("quantity") or item.get("requested_qty")) or "1",
    }


NEW_MATERIAL_GROUP_REJECT_SCOPE = "新增物料整单驳回"
NEW_MATERIAL_SOURCE_DECISION_FIELDS = (
    "source_status",
    "source_note",
    "source_operator",
    "source_updated_at",
    "source_decision_scope",
)


def merged_new_material_source_details(
    row: NewMaterialSummary | None,
    source_rows: list[dict[str, Any]],
    preserve_existing: bool,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    if preserve_existing and row is not None:
        for detail in json_list(row.source_details):
            if not isinstance(detail, dict):
                continue
            key = clean_text(detail.get("source_key"))
            if key:
                merged[key] = detail
    for source_record in source_rows:
        detail = new_material_source_detail(source_record)
        existing_detail = merged.get(detail["source_key"], {})
        if existing_detail.get("source_decision_scope") == NEW_MATERIAL_GROUP_REJECT_SCOPE:
            for field in NEW_MATERIAL_SOURCE_DECISION_FIELDS:
                if field in existing_detail:
                    detail[field] = existing_detail[field]
        merged[detail["source_key"]] = detail
    return sorted(
        merged.values(),
        key=lambda detail: (
            0 if detail.get("source_type") == "demand" else 1,
            clean_text(detail.get("application_no")),
            clean_text(detail.get("source_row")),
        ),
    )


NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCE = "新增物料汇总自动分类-v4"
LEGACY_NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCES = {
    "新增物料汇总自动分类",
    "新增物料汇总自动分类-v2",
    "新增物料汇总自动分类-v3",
}
LEGACY_NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCES.update({
    "分享页智能分类",
    "物料请购智能分类",
})


def ensure_new_material_summary_classification(
    session: Session,
    payload: MaterialSuggestRequest,
) -> MaterialClassificationReview | None:
    fingerprint = classification_review_fingerprint(payload)
    if not fingerprint:
        return None
    review = session.scalar(
        select(MaterialClassificationReview).where(
            MaterialClassificationReview.fingerprint == fingerprint
        )
    )
    if review is not None:
        review_source = clean_text(review.source)
        if (
            review.status in (*REVIEWED_STATUSES, "已驳回")
            or review_source == NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCE
            or review_source not in LEGACY_NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCES
        ):
            return review
    classification_payload = MaterialClassificationRequest(
        **payload.model_dump(exclude={"classification_hint"}),
        online=False,
    )
    result = material_intelligent_classification_data(session, classification_payload)
    return capture_classification_review(
        session,
        classification_payload,
        result,
        source=NEW_MATERIAL_SUMMARY_CLASSIFICATION_SOURCE,
    )


def new_material_summary_fingerprint(item: dict[str, Any]) -> str:
    identity = [
        normalize(item.get("material_name")),
        normalize(item.get("spec")),
        normalize(item.get("brand") or item.get("brand_en")),
    ]
    if not any(identity):
        identity.extend([
            normalize(item.get("product_desc") or item.get("product_desc_en")),
            normalize(item.get("material_code")),
        ])
    return hashlib.sha256("|".join(identity).encode("utf-8")).hexdigest()


def new_material_category_prefix(
    session: Session,
    material_code: str,
    known_prefixes: set[str] | None = None,
) -> str:
    code = clean_text(material_code)
    if not code:
        return ""
    prefixes = known_prefixes
    if prefixes is None:
        prefixes = set(session.scalars(select(MaterialCategory.prefix)).all())
    if code in prefixes:
        return code
    parent = parent_prefix(code) if is_material_code(code) else ""
    if parent and parent in prefixes:
        return parent
    return ""


def sync_new_material_summary_records(
    session: Session,
    source_records: list[dict[str, Any]],
    *,
    expire_missing: bool = True,
    generate_suggestions: bool = True,
) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in source_records:
        item = record["item"]
        grouped[new_material_summary_fingerprint(item)].append(record)
    existing = {
        row.source_fingerprint: row
        for row in session.scalars(select(NewMaterialSummary).order_by(NewMaterialSummary.id)).all()
    }
    active_fingerprints: set[str] = set()
    category_prefixes = set(session.scalars(select(MaterialCategory.prefix)).all())
    reserved_serials: dict[str, list[tuple[int, int]]] = defaultdict(list)
    if generate_suggestions:
        for category, number, width in session.execute(select(Material.category_prefix, Material.serial_number, Material.serial_width)):
            reserved_serials[category].append((number, width))
    for fingerprint, row in existing.items():
        if row.approval_status in {"已驳回", "已失效", "已退回", "已删除"}:
            continue
        code = clean_text(row.suggested_code)
        code_parent = parent_prefix(code) if is_material_code(code) else ""
        if code_parent and code_parent in category_prefixes:
            reserved_serials[code_parent].append((serial_number(code), serial_width(code)))
    created = 0
    updated = 0
    for fingerprint, source_rows in grouped.items():
        active_fingerprints.add(fingerprint)
        item = source_rows[0]["item"]
        row = existing.get(fingerprint)
        # Keep source identity stable while preserving administrator corrections.
        if row is not None:
            item = {**item, **new_material_summary_manual_values(row)}
            if row.approval_status == "已新增" or row.export_file:
                item.update({field: getattr(row, field) for field in NEW_MATERIAL_SUMMARY_EDIT_LIMITS})
        category_prefix = next(
            (
                prefix
                for source_record in source_rows
                if (prefix := new_material_category_prefix(
                    session,
                    source_record["item"].get("category_prefix") or source_record["item"].get("material_code", ""),
                    category_prefixes,
                ))
            ),
            "",
        )
        if not category_prefix and row is not None and row.category_prefix in category_prefixes:
            category_prefix = row.category_prefix
        payload = MaterialSuggestRequest(
            category_prefix=category_prefix,
            name=clean_text(item.get("material_name")),
            spec=clean_text(item.get("spec")),
            brand=clean_text(item.get("brand")),
            product_desc=clean_text(item.get("product_desc")),
            product_name=clean_text(item.get("product_name")),
            brand_en=clean_text(item.get("brand_en")),
            product_desc_en=clean_text(item.get("product_desc_en")),
            material_attr=clean_text(item.get("material_attr")) or DEFAULT_MATERIAL_ATTR,
            unit=clean_text(item.get("unit")) or DEFAULT_MATERIAL_UNIT,
        )
        resolved_category = category_prefix
        review = ensure_new_material_summary_classification(session, payload) if generate_suggestions else None
        if review is not None:
            reviewed_prefix = clean_text(review.final_category_prefix)
            suggested_prefix = clean_text(review.suggested_category_prefix)
            if reviewed_prefix in category_prefixes:
                resolved_category = reviewed_prefix
            elif not resolved_category and suggested_prefix in category_prefixes:
                resolved_category = suggested_prefix
        payload.category_prefix = resolved_category
        existing_code = clean_text(row.suggested_code) if row is not None else ""
        source_suggested_code = next((
            clean_text(source_record["item"].get("suggested_code"))
            or (
                clean_text(source_record["item"].get("material_code"))
                if is_material_code(clean_text(source_record["item"].get("material_code")))
                else ""
            )
            for source_record in source_rows
            if clean_text(source_record["item"].get("suggested_code"))
            or is_material_code(clean_text(source_record["item"].get("material_code")))
        ), "")
        reserved_numbers = {number for number, _width in reserved_serials[resolved_category]}
        if row is not None and (row.approval_status == "已新增" or row.export_file) and is_material_code(existing_code):
            suggested_code = existing_code
            resolved_category = parent_prefix(existing_code)
        elif existing_code and is_material_code(existing_code) and (
            not generate_suggestions or parent_prefix(existing_code) == resolved_category
        ):
            suggested_code = existing_code
            resolved_category = parent_prefix(existing_code)
        elif (
            generate_suggestions and source_suggested_code
            and is_material_code(source_suggested_code)
            and parent_prefix(source_suggested_code) == resolved_category
            and serial_number(source_suggested_code) not in reserved_numbers
        ):
            suggested_code = source_suggested_code
            reserved_serials[resolved_category].append((serial_number(suggested_code), serial_width(suggested_code)))
        elif generate_suggestions and resolved_category:
            suggestion = next_material_code(resolved_category, reserved_serials[resolved_category])
            suggested_code = suggestion.code
            if suggested_code and suggested_code != USED_UP_TEXT and is_material_code(suggested_code):
                reserved_serials[resolved_category].append((serial_number(suggested_code), serial_width(suggested_code)))
        else:
            suggested_code = ""
        if row is None:
            row = NewMaterialSummary(source_fingerprint=fingerprint)
            session.add(row)
            existing[fingerprint] = row
            created += 1
        else:
            updated += 1
        source_details = merged_new_material_source_details(
            row,
            source_rows,
            preserve_existing=not expire_missing,
        )
        active_source_details = [detail for detail in source_details if new_material_source_is_active(detail)]
        requisition_rows = [detail for detail in active_source_details if detail.get("source_type") != "demand"]
        demand_rows = [detail for detail in active_source_details if detail.get("source_type") == "demand"]
        request_ids = sorted({detail.get("source_id") for detail in requisition_rows}, key=lambda value: str(value))
        item_ids = sorted({detail.get("item_id") for detail in requisition_rows}, key=lambda value: str(value))
        demand_ids = sorted({detail.get("source_id") for detail in demand_rows}, key=lambda value: str(value))
        demand_item_ids = sorted({detail.get("item_id") for detail in demand_rows}, key=lambda value: str(value))
        request_numbers = sorted({
            clean_text(detail.get("application_no"))
            for detail in active_source_details
            if clean_text(detail.get("application_no"))
        })
        source_codes = sorted({
            clean_text(detail.get("material_code"))
            for detail in active_source_details
            if clean_text(detail.get("material_code"))
        })
        row.source_requisition_ids = json.dumps(request_ids, ensure_ascii=False)
        row.source_item_ids = json.dumps(item_ids, ensure_ascii=False)
        row.source_demand_ids = json.dumps(demand_ids, ensure_ascii=False)
        row.source_demand_item_ids = json.dumps(demand_item_ids, ensure_ascii=False)
        row.source_details = json.dumps(source_details, ensure_ascii=False, separators=(",", ":"))
        row.request_numbers = "、".join(request_numbers)
        row.source_material_codes = "、".join(source_codes)
        row.source_count = len(active_source_details)
        row.category_prefix = resolved_category
        row.suggested_code = suggested_code
        row.material_name = payload.name
        row.spec = payload.spec
        row.brand = payload.brand
        row.product_desc = payload.product_desc
        row.product_name = payload.product_name
        row.brand_en = payload.brand_en
        row.product_desc_en = payload.product_desc_en
        row.material_attr = payload.material_attr
        row.unit = payload.unit
        if row.approval_status in {"已失效", "已存在", "已退回", "已删除"}:
            row.approval_status = "待新增"
        row.updated_at = network_beijing_now()

    for fingerprint, row in existing.items():
        if expire_missing and fingerprint not in active_fingerprints and row.approval_status not in {"已驳回", "已导出", "已新增"} and not row.export_file:
            row.approval_status = "已失效"
            row.updated_at = network_beijing_now()
    synchronize_demand_material_items(session)
    session.commit()
    return {
        "source_lines": sum(len(rows) for rows in grouped.values()),
        "summary_count": len(grouped),
        "created": created,
        "updated": updated,
        "synced_at": network_beijing_now().isoformat(timespec="seconds"),
    }


def sync_new_material_summary(
    session: Session,
    *,
    expire_missing: bool = True,
) -> dict[str, Any]:
    requisitions = session.scalars(select(PurchaseRequisition).order_by(PurchaseRequisition.id)).all()
    request_by_id = {row.id: row for row in requisitions if row.status != "已取消"}
    source_items = session.scalars(
        select(PurchaseRequisitionItem).order_by(
            PurchaseRequisitionItem.requisition_id,
            PurchaseRequisitionItem.line_no,
            PurchaseRequisitionItem.id,
        )
    ).all()
    live_items = purchase_requisition_live_item_dicts(session, source_items)
    source_records: list[dict[str, Any]] = []
    for item in live_items:
        requisition = request_by_id.get(item["requisition_id"])
        if requisition is None or item.get("material_match_status") == "已匹配":
            continue
        source_records.append({
            "source_type": "requisition",
            "source_id": requisition.id,
            "item_id": int(item["id"]),
            "request_no": requisition.request_no,
            "applicant": requisition.requester,
            "source_file": requisition.source_file,
            "item": item,
        })
    source_records.extend(demand_new_material_source_records(session))
    return sync_new_material_summary_records(
        session,
        source_records,
        expire_missing=expire_missing,
    )


def demand_new_material_source_records(session: Session, item_ids: set[int] | None = None) -> list[dict[str, Any]]:
    demands = session.scalars(
        select(DemandRequest).where(DemandRequest.status.notin_(["已驳回", "已取消", "已删除"]))
    ).all()
    demand_by_id = {row.id: row for row in demands}
    items = session.scalars(
        select(DemandItem)
        .where(
            DemandItem.demand_id.in_(list(demand_by_id) or [-1]),
            DemandItem.is_new_material == "是",
            DemandItem.status.notin_(["已驳回", "待补充", "已删除"]),
            DemandItem.id.in_(item_ids) if item_ids is not None else True,
        )
        .order_by(DemandItem.demand_id, DemandItem.line_no, DemandItem.id)
    ).all()
    return [
        {
            "source_type": "demand",
            "source_id": item.demand_id,
            "item_id": item.id,
            "request_no": demand_by_id[item.demand_id].flow_no,
            "applicant": demand_by_id[item.demand_id].applicant_name,
            "item": {
                "material_code": item.original_material_code or item.category_prefix,
                "category_prefix": item.category_prefix,
                "suggested_code": item.final_material_code or item.suggested_code,
                "material_name": item.material_name,
                "spec": item.spec,
                "brand": item.brand,
                "product_desc": item.product_desc,
                "product_name": item.product_name,
                "brand_en": item.brand_en,
                "product_desc_en": item.product_desc_en,
                "material_attr": item.material_attr or DEFAULT_MATERIAL_ATTR,
                "unit": item.unit or DEFAULT_MATERIAL_UNIT,
                "quantity": item.requested_qty or "1",
            },
        }
        for item in items
    ]


def sync_edited_demand_materials(session: Session, changed_fields: dict[int, set[str]]) -> None:
    records = demand_new_material_source_records(session, set(changed_fields))
    by_id = {record["item_id"]: new_material_summary_fingerprint(record["item"]) for record in records}
    updated = {record["item_id"]: record["item"] for record in records}
    for row in session.scalars(select(NewMaterialSummary).where(
        NewMaterialSummary.approval_status.in_(PENDING_NEW_MATERIAL_STATUSES)
    )):
        try:
            details = json.loads(row.source_details or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(details, list):
            continue
        detached = False
        for detail in details:
            if not isinstance(detail, dict) or detail.get("source_type") != "demand":
                continue
            item_id = detail.get("item_id")
            if not isinstance(item_id, int) or item_id not in by_id:
                continue
            if row.source_fingerprint != by_id[item_id]:
                detail["source_status"] = "已删除"
                detail["source_note"] = "需求明细的物料信息已修改"
                detached = True
            elif not row.export_file and row.source_count == 1:
                overrides = new_material_summary_manual_values(row)
                row.manual_values = json.dumps({**overrides, **{
                    field: updated[item_id][field] for field in changed_fields[item_id]
                    if field in overrides and field in updated[item_id]
                }}, ensure_ascii=False, separators=(",", ":"))
        if detached and not refresh_new_material_summary_sources(row, details) and not row.export_file:
            row.approval_status = "已失效"
    sync_new_material_summary_records(session, records, expire_missing=False)


def new_material_flag_is_yes(value: Any) -> bool:
    text = clean_text(value).casefold()
    return text in {"是", "yes", "y", "1", "true", "需要", "新增"} or text.startswith("是")


def new_material_summary_records_from_workbook(
    session: Session,
    content: bytes,
    source_file: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows, metadata = read_purchase_requisition_source_rows(content, source_file)
    existing_codes = {
        normalize_material_lookup_code(code)
        for code in session.scalars(select(Material.code)).all()
        if clean_text(code)
    }
    source_records: list[dict[str, Any]] = []
    skipped_existing_rows = 0
    skipped_not_new_rows = 0
    has_explicit_flag = bool(metadata.get("has_new_code_flag"))
    for item in rows:
        code = normalize_material_lookup_code(item.get("material_code"))
        if code and code in existing_codes:
            skipped_existing_rows += 1
            continue
        if has_explicit_flag and not new_material_flag_is_yes(item.get("new_code_flag")):
            skipped_not_new_rows += 1
            continue
        if not clean_text(item.get("material_name")) and not clean_text(item.get("spec")):
            continue
        raw_code = clean_text(item.get("material_code"))
        source_records.append({
            "source_type": "template",
            "source_id": source_file,
            "item_id": f"{source_file}#{item.get('source_row', '')}",
            "request_no": clean_text(item.get("request_no")) or Path(source_file).stem,
            "applicant": clean_text(item.get("requester")),
            "source_file": source_file,
            "source_row": clean_text(item.get("source_row")),
            "item": {
                "material_code": raw_code,
                "suggested_code": raw_code if is_material_code(raw_code) else "",
                "material_name": clean_text(item.get("material_name")),
                "spec": clean_text(item.get("spec")),
                "brand": clean_text(item.get("brand")),
                "product_desc": clean_text(item.get("product_desc")),
                "product_name": clean_text(item.get("product_name")),
                "brand_en": clean_text(item.get("brand_en")),
                "product_desc_en": clean_text(item.get("product_desc_en")),
                "material_attr": clean_text(item.get("material_attr")) or DEFAULT_MATERIAL_ATTR,
                "unit": clean_text(item.get("unit")) or DEFAULT_MATERIAL_UNIT,
                "quantity": clean_text(item.get("quantity")) or "1",
                "requester": clean_text(item.get("requester")),
                "source_file": source_file,
                "source_row": clean_text(item.get("source_row")),
            },
        })
    return source_records, {
        **metadata,
        "imported_lines": len(source_records),
        "skipped_existing_rows": skipped_existing_rows,
        "skipped_not_new_rows": skipped_not_new_rows,
    }


def import_new_material_summary_workbook(
    session: Session,
    content: bytes,
    source_file: str,
) -> dict[str, Any]:
    source_records, metadata = new_material_summary_records_from_workbook(
        session,
        content,
        source_file,
    )
    if not source_records:
        raise ValueError("模板中没有可汇总的新增物料；请核对是否新增编码和物料信息")
    combined_records = [*source_records, *demand_new_material_source_records(session)]
    result = sync_new_material_summary_records(
        session,
        combined_records,
        expire_missing=False,
    )
    return {**result, **metadata, "source_file": source_file}


def sync_new_material_summary_from_folder(
    session: Session,
    source_folder: str | Path,
) -> dict[str, Any]:
    folder = Path(source_folder).expanduser()
    if not folder.is_dir():
        raise ValueError(f"新增物料来源文件夹不存在：{folder}")
    candidates = sorted(
        (
            path
            for path in folder.rglob("*")
            if path.is_file()
            and not path.name.startswith("~$")
            and path.suffix.casefold() in {".xlsx", ".xlsm", ".xls"}
        ),
        key=lambda path: (path.stat().st_mtime_ns, path.name.casefold()),
    )
    source_records: list[dict[str, Any]] = []
    failed_files: list[dict[str, str]] = []
    skipped_files: list[str] = []
    scanned_files = 0
    skipped_existing_rows = 0
    skipped_not_new_rows = 0
    for path in candidates:
        if "模板" in path.stem or "新增物料汇总" in path.stem:
            skipped_files.append(path.name)
            continue
        try:
            file_records, metadata = new_material_summary_records_from_workbook(
                session,
                path.read_bytes(),
                path.name,
            )
        except (OSError, ValueError) as exc:
            failed_files.append({"file": path.name, "error": str(exc)})
            continue
        scanned_files += 1
        source_records.extend(file_records)
        skipped_existing_rows += int(metadata.get("skipped_existing_rows") or 0)
        skipped_not_new_rows += int(metadata.get("skipped_not_new_rows") or 0)
    source_records.extend(demand_new_material_source_records(session))
    result = sync_new_material_summary_records(session, source_records)
    return {
        **result,
        "source_folder": str(folder),
        "candidate_files": len(candidates),
        "scanned_files": scanned_files,
        "skipped_files": skipped_files,
        "failed_files": failed_files,
        "skipped_existing_rows": skipped_existing_rows,
        "skipped_not_new_rows": skipped_not_new_rows,
    }


NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS = (
    "id", "suggested_category_prefix", "suggested_category_name", "final_category_prefix",
    "confidence_level", "confidence_percent", "decision_reason", "status",
)


NEW_MATERIAL_SUMMARY_EDIT_LIMITS = {
    "material_name": 255, "spec": 500, "brand": 255, "product_desc": 10000,
    "product_name": 500, "brand_en": 255, "product_desc_en": 10000,
    "material_attr": 120, "unit": 120,
}


def new_material_summary_manual_values(row: NewMaterialSummary) -> dict[str, str]:
    try:
        values = json.loads(row.manual_values or "{}")
    except (TypeError, ValueError):
        return {}
    return {key: clean_text(value) for key, value in values.items()
            if key in NEW_MATERIAL_SUMMARY_EDIT_LIMITS} if isinstance(values, dict) else {}


def edit_new_material_summary(
    session: Session, summary_id: int, payload: NewMaterialSummaryEditRequest,
) -> dict[str, Any]:
    row = session.get(NewMaterialSummary, summary_id)
    if row is None:
        raise HTTPException(status_code=404, detail="新增物料汇总记录不存在")
    if row.approval_status not in PENDING_NEW_MATERIAL_STATUSES:
        raise HTTPException(status_code=409, detail="仅待新增物料可以修改，请刷新后确认状态")
    if any(field not in NEW_MATERIAL_SUMMARY_EDIT_LIMITS or clean_text(getattr(row, field)) != clean_text(expected)
           for field, expected in payload.expected.items()):
        raise HTTPException(status_code=409, detail="物料内容已修改，请刷新后重试")
    values: dict[str, str] = {}
    for field, value in payload.values.items():
        if field not in NEW_MATERIAL_SUMMARY_EDIT_LIMITS:
            raise HTTPException(status_code=400, detail=f"不允许修改此字段：{field}")
        cleaned = clean_text(value)
        if field in {"material_name", "unit"} and not cleaned:
            raise HTTPException(status_code=400, detail="物料名称和单位不能为空")
        if len(cleaned) > NEW_MATERIAL_SUMMARY_EDIT_LIMITS[field]:
            raise HTTPException(status_code=400, detail=f"字段内容过长：{field}")
        values[field] = cleaned
    overrides = {**new_material_summary_manual_values(row), **values}
    for field, value in values.items():
        setattr(row, field, value)
    row.manual_values = json.dumps(overrides, ensure_ascii=False, separators=(",", ":"))
    row.updated_at = network_beijing_now()
    session.commit()
    session.refresh(row)
    result = new_material_summary_to_dict(row)
    fingerprint = classification_review_fingerprint(MaterialSuggestRequest(name=row.material_name, spec=row.spec))
    review = session.execute(select(
        *(getattr(MaterialClassificationReview, key) for key in NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS),
    ).where(MaterialClassificationReview.fingerprint == fingerprint)).mappings().first()
    result["classification"] = dict(review) if review else {
        key: result["classification"][key] for key in NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS
    }
    result["spec_risk"] = new_material_summary_spec_risks(session, [row]).get(row.id)
    return result


def new_material_summary_spec_risks(
    session: Session, rows: list[NewMaterialSummary],
) -> dict[int, dict[str, Any]]:
    keys = {row.id: batch_spec_key(row.spec) for row in rows
            if row.approval_status in PENDING_NEW_MATERIAL_STATUSES or row.approval_status == "已新增"}
    by_spec = active_material_codes_by_spec(session, set(keys.values()) - {""})
    result = {}
    for row in rows:
        matches = by_spec.get(keys.get(row.id, ""), [])
        if row.approval_status == "已新增":
            code = clean_text(row.suggested_code)
            matches = [match for match in matches if match != code] if code in matches else []
        if matches:
            result[row.id] = {"codes": matches[:10], "message": f"规格型号重复：{'、'.join(matches[:10])}"}
    return result


def list_new_material_summary(
    session: Session,
    status: str = "",
    query: str = "",
    *, compact: bool = False,
) -> list[dict[str, Any]]:
    if synchronize_new_material_registration(session):
        synchronize_demand_material_items(session)
        session.commit()
    statement = select(NewMaterialSummary)
    status_text = clean_text(status)
    query_text = clean_text(query)
    if status_text:
        statement = statement.where(NewMaterialSummary.approval_status == status_text)
    if query_text:
        pattern = f"%{query_text}%"
        statement = statement.where(or_(
            NewMaterialSummary.suggested_code.like(pattern),
            NewMaterialSummary.source_material_codes.like(pattern),
            NewMaterialSummary.material_name.like(pattern),
            NewMaterialSummary.spec.like(pattern),
            NewMaterialSummary.brand.like(pattern),
            NewMaterialSummary.product_name.like(pattern),
            NewMaterialSummary.product_desc_en.like(pattern),
            NewMaterialSummary.brand_en.like(pattern),
            NewMaterialSummary.request_numbers.like(pattern),
            NewMaterialSummary.source_details.like(pattern),
        ))
    priority = {"待新增": 0, "已新增": 1, "已驳回": 2, "已失效": 4}
    rows = session.scalars(statement.order_by(NewMaterialSummary.updated_at.desc(), NewMaterialSummary.id.desc())).all()
    rows.sort(key=lambda row: (priority.get(row.approval_status, 9), -row.id))
    spec_risks = new_material_summary_spec_risks(session, rows)
    fingerprint_by_id = {
        row.id: classification_review_fingerprint(
            MaterialSuggestRequest(name=row.material_name, spec=row.spec)
        )
        for row in rows
    }
    fingerprints = {fingerprint for fingerprint in fingerprint_by_id.values() if fingerprint}
    review_statement = select(MaterialClassificationReview).where(
        MaterialClassificationReview.fingerprint.in_(fingerprints or {"__none__"}),
    )
    if compact:
        review_statement = review_statement.options(load_only(
            MaterialClassificationReview.fingerprint,
            *(getattr(MaterialClassificationReview, key) for key in NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS),
        ))
    reviews = session.scalars(review_statement).all()
    review_by_fingerprint = {review.fingerprint: review for review in reviews}
    demand_ids = {
        int(value)
        for row in rows
        for value in json_list(row.source_demand_ids)
        if str(value).isdigit()
    }
    demand_item_ids = {
        int(detail.get("item_id"))
        for row in rows
        for detail in json_list(row.source_details)
        if isinstance(detail, dict)
        and detail.get("source_type") == "demand"
        and str(detail.get("item_id", "")).isdigit()
    }
    demands = session.scalars(
        select(DemandRequest).options(load_only(
            DemandRequest.id, DemandRequest.flow_no, DemandRequest.applicant_name,
        )).where(DemandRequest.id.in_(demand_ids or {-1}))
    ).all()
    demand_by_id = {demand.id: demand for demand in demands}
    demand_items = session.scalars(
        select(DemandItem).options(load_only(
            DemandItem.id, DemandItem.requested_qty,
        )).where(DemandItem.id.in_(demand_item_ids or {-1}))
    ).all()
    demand_quantity_by_item = {item.id: item.requested_qty for item in demand_items}
    result = []
    for row in rows:
        data = new_material_summary_to_dict(row)
        data["spec_risk"] = spec_risks.get(row.id)
        for source in data["sources"]:
            if source.get("source_type") != "demand":
                continue
            try:
                demand = demand_by_id.get(int(source.get("source_id")))
            except (TypeError, ValueError):
                demand = None
            if demand is not None:
                source["application_no"] = demand.flow_no
                source["applicant"] = demand.applicant_name
            try:
                item_id = int(source.get("item_id"))
            except (TypeError, ValueError):
                item_id = 0
            source["quantity"] = clean_text(source.get("quantity")) or clean_text(
                demand_quantity_by_item.get(item_id)
            ) or "1"
        review = review_by_fingerprint.get(fingerprint_by_id[row.id])
        if review is not None:
            data["classification"] = {key: getattr(review, key) for key in NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS} if compact else classification_review_to_dict(review)
        elif compact:
            data["classification"] = {key: data["classification"][key] for key in NEW_MATERIAL_CLASSIFICATION_LIST_FIELDS}
        result.append(data)
    return result


NEW_MATERIAL_RELEASED_CODE_STATUSES = ("已驳回", "已失效", "已退回", "已删除")


def suggest_new_material_summary_code(
    session: Session,
    summary_id: int,
    category_prefix: str,
) -> dict[str, Any]:
    row = session.get(NewMaterialSummary, summary_id)
    if row is None:
        raise ValueError("新增物料汇总记录不存在")
    prefix = clean_text(category_prefix)
    category = resolve_category(session, prefix)
    if category is None:
        raise ValueError("请选择有效的物料分类")
    if has_category_children(session, category):
        raise ValueError("物料分类必须选择到末级")

    serials = [
        (material.serial_number, material.serial_width)
        for material in session.scalars(
            select(Material).where(Material.category_prefix == prefix)
        ).all()
    ]
    reserved_codes = session.scalars(
        select(NewMaterialSummary.suggested_code).where(
            NewMaterialSummary.id != summary_id,
            NewMaterialSummary.approval_status.notin_(NEW_MATERIAL_RELEASED_CODE_STATUSES),
            NewMaterialSummary.suggested_code.like(f"{prefix}.%"),
        )
    ).all()
    serials.extend(
        (serial_number(code), serial_width(code))
        for code in reserved_codes
        if is_material_code(code) and parent_prefix(code) == prefix
    )
    suggestion = next_material_code(prefix, serials)
    if suggestion.status != "可用" or not is_material_code(suggestion.code):
        raise ValueError(suggestion.note or "该分类暂时无法生成物料代码")
    return {
        "summary_id": row.id,
        "category_prefix": prefix,
        "suggested_code": suggestion.code,
        "status": suggestion.status,
        "note": suggestion.note,
    }


def decide_new_material_summary(
    session: Session,
    summary_id: int,
    payload: NewMaterialSummaryDecisionRequest,
) -> dict[str, Any]:
    row = session.get(NewMaterialSummary, summary_id)
    if row is None:
        raise ValueError("新增物料汇总记录不存在")
    status_by_action = {
        "批准": "已批准",
        "驳回": "已驳回",
        "恢复": "待新增",
        "恢复待审批": "待新增",
    }
    action = clean_text(payload.action)
    if action not in status_by_action:
        raise ValueError("审批动作仅支持批准、驳回或恢复待审批")
    cleaned_fields = normalize_new_material_summary_fields(row)
    final_code = clean_text(payload.final_material_code) or clean_text(row.suggested_code)
    final_category = (
        clean_text(payload.final_category_prefix)
        or (parent_prefix(final_code) if is_material_code(final_code) else "")
        or clean_text(row.category_prefix)
    )
    review = new_material_summary_review(session, row)
    if action == "批准":
        require_new_specs_not_in_master(session, [(1, row.spec)])
        category = resolve_category(session, final_category)
        if category is None:
            raise ValueError("请先确认有效的末级物料分类")
        if has_category_children(session, category):
            raise ValueError("最终分类必须选择到末级")
        if not is_material_code(final_code):
            raise ValueError("请先确认完整且有效的物料代码")
        if parent_prefix(final_code) != final_category and final_category != clean_text(row.category_prefix):
            final_code = suggest_new_material_summary_code(session, row.id, final_category)["suggested_code"]
        elif parent_prefix(final_code) != final_category:
            raise ValueError(
                f"物料代码与最终分类不一致：编码所属分类 {parent_prefix(final_code)}，最终分类 {final_category}"
            )
        if session.scalar(select(Material.id).where(Material.code == final_code).limit(1)):
            raise ValueError(f"物料代码已存在：{final_code}")
        duplicated_summary = session.scalar(
            select(NewMaterialSummary.id).where(
                NewMaterialSummary.id != row.id,
                NewMaterialSummary.suggested_code == final_code,
                NewMaterialSummary.approval_status.notin_(NEW_MATERIAL_RELEASED_CODE_STATUSES),
            ).limit(1)
        )
        if duplicated_summary:
            raise ValueError(f"物料代码已被其他新增物料占用：{final_code}")
        row.category_prefix = final_category
        row.suggested_code = final_code
        if review is None:
            review = ensure_new_material_summary_classification(
                session,
                MaterialSuggestRequest(
                    category_prefix=final_category,
                    name=row.material_name,
                    spec=row.spec,
                    brand=row.brand,
                    product_desc=row.product_desc,
                    product_name=row.product_name,
                    brand_en=row.brand_en,
                    product_desc_en=row.product_desc_en,
                    material_attr=row.material_attr,
                    unit=row.unit,
                ),
            )
        if review is not None and (
            review.status not in {"已确认", "已纠正"}
            or clean_text(review.final_category_prefix) != final_category
        ):
            classification_action_name = (
                "确认"
                if clean_text(review.suggested_category_prefix) == final_category
                else "纠正"
            )
            decide_classification_review(
                session,
                review,
                classification_action_name,
                final_category,
                clean_text(payload.operator) or "物料管理员",
                clean_text(payload.note),
            )
        demand_item_ids = []
        for value in json_list(row.source_demand_item_ids):
            try:
                demand_item_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        for item_id in demand_item_ids:
            item = session.get(DemandItem, item_id)
            if item is None or item.is_new_material != "是" or item.final_material_code == row.suggested_code:
                continue
            item.final_material_code = row.suggested_code
            item.updated_at = network_beijing_now()
            demand = session.get(DemandRequest, item.demand_id)
            session.add(DemandEvent(
                demand_id=item.demand_id,
                demand_item_id=item.id,
                flow_no=demand.flow_no if demand else "",
                event_type="确认物料代码",
                before_status=item.status,
                after_status=item.status,
                operator=clean_text(payload.operator) or "物料管理员",
                note=f"新增物料汇总批准：{row.suggested_code}",
            ))
    elif action == "驳回" and review is not None and review.status in {"待审核", "待抽检"}:
        decide_classification_review(
            session,
            review,
            "驳回",
            "",
            clean_text(payload.operator) or "物料管理员",
            clean_text(payload.note),
        )
    elif action in {"恢复", "恢复待审批"} and review is not None and review.status == "已驳回":
        review.status = "待审核"
        review.review_note = ""
        review.reviewed_by = ""
        review.reviewed_at = None
        review.updated_at = network_beijing_now()
    if action in {"恢复", "恢复待审批"}:
        source_details = [detail for detail in json_list(row.source_details) if isinstance(detail, dict)]
        restored_sources = False
        for detail in source_details:
            if detail.get("source_decision_scope") != NEW_MATERIAL_GROUP_REJECT_SCOPE:
                continue
            restored_sources = True
            for field in NEW_MATERIAL_SOURCE_DECISION_FIELDS:
                detail.pop(field, None)
        if restored_sources:
            refresh_new_material_summary_sources(row, source_details)
    row.approval_status = status_by_action[action]
    row.approval_note = clean_text(payload.note)
    row.approved_by = clean_text(payload.operator) or "物料管理员"
    row.approved_at = network_beijing_now() if row.approval_status in {"已批准", "已驳回"} else None
    row.updated_at = network_beijing_now()
    session.commit()
    session.refresh(row)
    result = new_material_summary_to_dict(row, session)
    if cleaned_fields:
        result["cleaned_fields"] = cleaned_fields
        result["cleaned_notice"] = f"已清理物料基础信息前后空白/空值标记：{'、'.join(cleaned_fields)}"
    else:
        result["cleaned_fields"] = []
        result["cleaned_notice"] = ""
    return result


def decide_new_material_summary_group(
    session: Session,
    payload: NewMaterialSummaryGroupDecisionRequest,
) -> dict[str, Any]:
    action = clean_text(payload.action)
    if action != "驳回":
        raise ValueError("整单审批目前仅支持驳回操作")
    note = clean_text(payload.note)
    if not note:
        raise ValueError("整单驳回必须填写原因")
    operator = clean_text(payload.operator) or "物料管理员"
    source_keys = {clean_text(value) for value in payload.source_keys if clean_text(value)}
    summary_ids = {int(value) for value in payload.summary_ids if int(value) > 0}
    if not source_keys or not summary_ids:
        raise ValueError("未找到需要整单驳回的新增物料任务")

    rows = session.scalars(
        select(NewMaterialSummary)
        .where(NewMaterialSummary.id.in_(summary_ids))
        .order_by(NewMaterialSummary.id)
    ).all()
    plans: list[tuple[NewMaterialSummary, list[dict[str, Any]], list[int]]] = []
    application_numbers: set[str] = set()
    source_types: set[str] = set()
    for row in rows:
        if row.approval_status not in PENDING_NEW_MATERIAL_STATUSES:
            continue
        details = [detail for detail in json_list(row.source_details) if isinstance(detail, dict)]
        matched_indexes = [
            index
            for index, detail in enumerate(details)
            if clean_text(detail.get("source_key")) in source_keys and new_material_source_is_active(detail)
        ]
        if not matched_indexes:
            continue
        for index in matched_indexes:
            application_no = clean_text(details[index].get("application_no"))
            source_type = clean_text(details[index].get("source_type"))
            if application_no:
                application_numbers.add(application_no)
            if source_type:
                source_types.add(source_type)
        plans.append((row, details, matched_indexes))

    if not plans:
        raise ValueError("该申请单已处理或没有可驳回的新增物料任务")
    if len(application_numbers) > 1 or len(source_types) > 1:
        raise ValueError("所选任务不属于同一个申请单，不能执行整单驳回")

    now = network_beijing_now()
    rejected_source_count = 0
    fully_rejected_count = 0
    retained_shared_count = 0
    affected_summary_ids: list[int] = []
    for row, details, matched_indexes in plans:
        for index in matched_indexes:
            details[index] = {
                **details[index],
                "source_status": "已驳回",
                "source_note": note,
                "source_operator": operator,
                "source_updated_at": now.isoformat(timespec="seconds"),
                "source_decision_scope": NEW_MATERIAL_GROUP_REJECT_SCOPE,
            }
        rejected_source_count += len(matched_indexes)
        active_count = refresh_new_material_summary_sources(row, details)
        if active_count == 0:
            row.approval_status = "已驳回"
            row.approval_note = note
            row.approved_by = operator
            row.approved_at = now
            fully_rejected_count += 1
            review = new_material_summary_review(session, row)
            if review is not None and review.status in {"待审核", "待抽检"}:
                decide_classification_review(session, review, "驳回", "", operator, note)
        else:
            retained_shared_count += 1
        row.updated_at = now
        affected_summary_ids.append(row.id)

    session.commit()
    return {
        "action": "驳回",
        "application_no": next(iter(application_numbers), ""),
        "requested_summary_count": len(summary_ids),
        "affected_summary_count": len(affected_summary_ids),
        "rejected_source_count": rejected_source_count,
        "fully_rejected_count": fully_rejected_count,
        "retained_shared_count": retained_shared_count,
        "summary_ids": affected_summary_ids,
    }


def bulk_decide_new_material_summary(
    session: Session,
    payload: NewMaterialSummaryBulkDecisionRequest,
) -> dict[str, Any]:
    if clean_text(payload.action) != "批准":
        raise ValueError("批量审批仅支持批准操作")
    selected_ids = list(dict.fromkeys(item.summary_id for item in payload.items))
    selected_rows = {
        row.id: row for row in session.scalars(
            select(NewMaterialSummary).where(NewMaterialSummary.id.in_(selected_ids))
        )
    }
    require_unique_new_specs(
        (index, selected_rows[summary_id].spec) for index, summary_id in enumerate(selected_ids, 1)
        if summary_id in selected_rows
    )
    approved: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in payload.items:
        if item.summary_id in seen:
            continue
        seen.add(item.summary_id)
        try:
            approved.append(decide_new_material_summary(
                session,
                item.summary_id,
                NewMaterialSummaryDecisionRequest(
                    action="批准",
                    operator=payload.operator,
                    note=payload.note,
                    final_category_prefix=item.final_category_prefix,
                    final_material_code=item.final_material_code,
                ),
            ))
        except ValueError as exc:
            session.rollback()
            failed.append({
                "summary_id": item.summary_id,
                "error": str(exc),
            })
    return {
        "requested_count": len(seen),
        "approved_count": len(approved),
        "failed_count": len(failed),
        "approved": approved,
        "failed": failed,
    }


NEW_MATERIAL_SUMMARY_EXPORT_COLUMNS = [
    ("suggested_code", "物料代码"),
    ("material_name", "物料名称"),
    ("spec", "规格型号"),
    ("category_prefix", "分类前缀"),
    ("product_desc", "产品描述"),
    ("material_attr", "物料属性"),
    ("product_name", "Product name"),
    ("product_desc_en", "Product description"),
    ("brand", "商品品牌"),
    ("brand_en", "Brand"),
    ("unit", "计量单位"),
    ("request_numbers", "来源请购单"),
    ("source_count", "来源行数"),
    ("approval_status", "新增状态"),
    ("approval_note", "备注"),
]


def build_new_material_summary_workbook(session: Session) -> bytes:
    rows = session.scalars(
        select(NewMaterialSummary)
        .where(NewMaterialSummary.approval_status.in_(PENDING_NEW_MATERIAL_STATUSES | {"已新增"}))
        .order_by(NewMaterialSummary.suggested_code, NewMaterialSummary.id)
    ).all()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "新增物料汇总"
    sheet.append([label for _, label in NEW_MATERIAL_SUMMARY_EXPORT_COLUMNS])
    for row in rows:
        sheet.append([getattr(row, field) for field, _ in NEW_MATERIAL_SUMMARY_EXPORT_COLUMNS])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:O{max(1, sheet.max_row)}"
    widths = [22, 22, 24, 18, 34, 12, 24, 36, 18, 18, 12, 28, 12, 12, 24]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def backup_existing_file(path: Path) -> Path | None:
    if not path.is_file():
        return None
    backup_folder = path.parent / '备份'
    backup_folder.mkdir(parents=True, exist_ok=True)
    timestamp = network_beijing_now().strftime('%Y%m%d_%H%M%S_%f')
    backup_path = backup_folder / f'{path.stem}_{timestamp}{path.suffix}'
    try:
        shutil.copy2(path, backup_path)
    except OSError as exc:
        if _is_file_lock_error(exc):
            return None
        raise
    return backup_path



def _kingdee_cell_values_equal(left: Any, right: Any) -> bool:
    if left in (None, "") and right in (None, ""):
        return True
    if isinstance(left, str) and isinstance(right, str):
        normalize_lines = lambda value: value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if normalize_lines(left) == normalize_lines(right):
            return True
        return _normalize_kingdee_text(left) == _normalize_kingdee_text(right)
    return left == right


def _normalize_kingdee_text_legacy(value: Any) -> str:
    text = clean_text(value)
    if not text:
        return ""
    text = text.strip()
    text = text.replace("\r", "").replace("\n", "")
    text = text.replace("\u3000", "").replace("\u00a0", "")
    text = text.replace("；", ";").replace("，", ",").replace(" ", "")
    text = text.replace("×", "x").replace("X", "x")
    return text.casefold()


def _is_kingdee_spec_header(header: str | None) -> bool:
    normalized = normalize_kingdee_header(header)
    return normalized.endswith("规格型号") or normalized == "规格型号"


def _normalize_kingdee_text(value: Any) -> str:
    text = clean_text(value)
    if not text:
        return ""
    text = (
        text.strip()
        .replace("\r", "")
        .replace("\n", "")
        .replace("\u3000", "")
        .replace("\u00a0", "")
        .replace(" ", "")
        .replace("	", "")
        .replace("×", "x")
    )
    text = text.replace(";", ";").replace(",", ";")
    text = text.replace("，", ";")
    text = text.replace("；", ";")
    text = re.sub(r"\s+", "", text)
    return text.casefold()


def _normalize_kingdee_text_tokens(value: Any) -> list[str]:
    text = _normalize_kingdee_text(value)
    if not text:
        return []
    raw_parts = re.split(r"[;\\/]", text)
    parts = []
    for part in raw_parts:
        part = part.strip("()[]{}")
        if not part:
            continue
        tokens = [token.strip() for token in part.replace("；", ";").split(";") if token.strip()]
        for token in tokens:
            token = token.strip("()[]{}")
            if token and token not in parts:
                parts.append(token)
    return parts


def _normalize_kingdee_spec(value: Any) -> str:
    return "|".join(_normalize_kingdee_text_tokens(value))


def _kingdee_cell_values_fuzzy_equal(left: Any, right: Any, header: str | None = None) -> bool:
    if _is_kingdee_spec_header(header):
        left_tokens = sorted(_normalize_kingdee_text_tokens(left))
        right_tokens = sorted(_normalize_kingdee_text_tokens(right))
        if left_tokens == right_tokens:
            return True
        left_norm = _normalize_kingdee_spec(left)
        right_norm = _normalize_kingdee_spec(right)
        if left_norm == right_norm:
            return True
        left_raw = _normalize_kingdee_text(left)
        right_raw = _normalize_kingdee_text(right)
        if left_raw and right_raw:
            similarity = SequenceMatcher(None, left_raw, right_raw).ratio()
            if similarity >= 0.55:
                return True
        return False
    return _kingdee_cell_values_equal(left, right)


def _write_kingdee_cell_value(cell: Any, header: str, value: Any) -> None:
    if isinstance(value, str):
        # 旧版 XLS 的样板行可能携带富文本或不可见尾部字符。先清除单元格
        # 内容再写入，尤其保证真正的空字符串不会继承样板行残留。
        clear_contents = getattr(cell, "ClearContents", None)
        if callable(clear_contents):
            try:
                clear_contents()
            except Exception:
                pass
        cell.NumberFormat = "@"
        cell.Value2 = clean_kingdee_export_value(header, value)
        return
    cell.Value = value


def validate_kingdee_material_xls(
    template_path: str | Path,
    target_path: str | Path,
    rows: list[dict[str, Any]] | None = None,
    *,
    spec_check_session: Session | None = None,
) -> dict[str, Any]:
    import xlrd

    source = Path(template_path).expanduser().resolve()
    target = _next_available_locked_free_staging_file(Path(target_path).expanduser().resolve())
    source_book = target_book = None
    try:
        source_book = xlrd.open_workbook(str(source), formatting_info=False)
        target_book = xlrd.open_workbook(str(target), formatting_info=False)
        source_sheet = source_book.sheet_by_name("Page1")
        target_sheet = target_book.sheet_by_name("Page1")
    except (OSError, xlrd.XLRDError) as exc:
        raise ValueError(f"Kingdee XLS validate failed: {exc}") from exc
    try:
        if source_sheet.nrows < 2:
            raise ValueError("Template Page1 must contain sample row")
        if target_sheet.nrows < 2:
            raise ValueError("Target data is empty")

        source_headers = [source_sheet.cell_value(0, column) for column in range(source_sheet.ncols)]
        normalized_headers = [normalize_kingdee_header(header) for header in source_headers]
        target_headers = [
            normalize_kingdee_header(target_sheet.cell_value(0, column))
            for column in range(target_sheet.ncols)
        ]
        if target_headers[: len(normalized_headers)] != normalized_headers:
            raise ValueError("Target table header / order does not match template")
        header_columns = {
            header: index
            for index, header in enumerate(normalized_headers)
            if header and header not in normalized_headers[:index]
        }

        detail_candidates = ("明细", "详情")
        detail_header = next((header for header in detail_candidates if header in header_columns), None)
        if detail_header is None:
            raise ValueError("Target file missing detail column (明细/详情)")

        unit_name_headers = _resolve_available_headers(header_columns, KINGDEE_UNIT_NAME_HEADERS)
        unit_group_headers = _resolve_available_headers(header_columns, KINGDEE_UNIT_GROUP_HEADERS)
        base_unit_headers = _resolve_available_headers(
            header_columns,
            (
                "基本计量单位_FName",
                "计量单位_FName",
                "订购计量单位_FName",
            ),
        )
        if not base_unit_headers:
            raise ValueError("Target file missing base unit column")
        base_unit_header = base_unit_headers[0]

        required_headers = {
            "代码",
            "名称",
            "规格型号",
            "产品描述",
            "Product name",
            "Product description",
            "物料属性_FName",
            *KINGDEE_PRESERVED_HEADERS,
            detail_header,
            base_unit_header,
            *unit_name_headers,
            *unit_group_headers,
        }
        required_headers.update(header for header in KINGDEE_FORCED_BLANK_HEADERS if header in header_columns)

        missing_headers = sorted(header for header in required_headers if header not in header_columns)
        if missing_headers:
            raise ValueError(f"Template is missing required headers: {', '.join(missing_headers)}")

        template_values = [source_sheet.cell_value(1, column) for column in range(source_sheet.ncols)]
        template_types = [source_sheet.cell_type(1, column) for column in range(source_sheet.ncols)]
        data_row_count = target_sheet.nrows - 1
        if rows is not None and data_row_count != len(rows):
            raise ValueError(f"Row count mismatch: expect {len(rows)}, actual {data_row_count}")
        if rows is None:
            rows = []
            dynamic_headers = {
                "代码",
                "名称",
                "规格型号",
                "产品描述",
                "Product name",
                "Product description",
                *KINGDEE_PRESERVED_HEADERS,
                detail_header,
                base_unit_header,
                *unit_name_headers,
                *unit_group_headers,
                *(header for header in KINGDEE_FORCED_BLANK_HEADERS if header in header_columns),
                *(header for header in KINGDEE_SUPPLIER_BLANK_HEADERS if header in header_columns),
            }
            for row_index in range(1, target_sheet.nrows):
                rows.append({
                    header: target_sheet.cell_value(row_index, header_columns[header])
                    for header in dynamic_headers
                })

        if spec_check_session is not None:
            specs = [(row_number + 1, target_sheet.cell_value(row_number, header_columns["规格型号"]))
                     for row_number in range(1, target_sheet.nrows)]
            require_unique_new_specs(specs)
            require_new_specs_not_in_master(spec_check_session, specs)

        default_columns_checked = 0
        critical_headers = {
            "代码",
            "名称",
            "规格型号",
            "产品描述",
            "Product name",
            "Product description",
            *KINGDEE_PRESERVED_HEADERS,
            "物料属性_FName",
            detail_header,
            base_unit_header,
        }
        critical_headers.update(unit_name_headers)
        critical_headers.update(unit_group_headers)
        critical_headers.update(header for header in KINGDEE_FORCED_BLANK_HEADERS if header in header_columns)
        critical_headers.update(header for header in KINGDEE_SUPPLIER_BLANK_HEADERS if header in header_columns)
        overridden_headers = {normalize_kingdee_header(header) for row in rows for header in row}
        critical_headers = {header for header in critical_headers if header}
        check_headers = {normalize_kingdee_header(header) for header in critical_headers}
        check_headers.update(overridden_headers)
        check_headers &= set(normalized_headers)
        for row_offset, overrides in enumerate(rows, start=1):
            expected_values = merge_kingdee_template_row(source_headers, template_values, overrides)
            code = clean_text(expected_values[header_columns["代码"]])
            name = clean_text(expected_values[header_columns["名称"]])
            if not is_material_code(code) or not name:
                raise ValueError(f"Row {row_offset + 1} invalid material code or name")
            for header in KINGDEE_REQUIRED_MATERIAL_FIELDS:
                column = header_columns.get(header)
                if column is not None and not clean_text(expected_values[column]):
                    raise ValueError(f"Row {row_offset + 1} field {header} is empty; 请先补全物料基础信息并重新导出")

            detail_value = target_sheet.cell_value(row_offset, header_columns[detail_header])
            detail_type = target_sheet.cell_type(row_offset, header_columns[detail_header])
            if not (
                (detail_type == xlrd.XL_CELL_BOOLEAN and detail_value == 1)
                or (detail_type == xlrd.XL_CELL_TEXT and clean_text(detail_value).upper() in {"TRUE", "1", "是"})
                or (detail_type == xlrd.XL_CELL_NUMBER and detail_value == 1)
            ):
                raise ValueError(f"Row {row_offset + 1} detail column is not TRUE")

            unit = clean_text(expected_values[header_columns[base_unit_header]])
            if not unit:
                raise ValueError(f"Row {row_offset + 1} unit is empty")

            for header in unit_name_headers:
                actual = target_sheet.cell_value(row_offset, header_columns[header])
                if clean_text(actual) != unit:
                    raise ValueError(f"Row {row_offset + 1} unit header {header} does not match base unit")

            for header in unit_group_headers:
                actual = target_sheet.cell_value(row_offset, header_columns[header])
                if not (_kingdee_cell_values_equal(actual, f"{unit}\r\n") or _kingdee_cell_values_equal(actual, unit)):
                    raise ValueError(f"Row {row_offset + 1} unit group {header} format invalid")

            for header in KINGDEE_FORCED_BLANK_HEADERS:
                if header in header_columns and clean_text(target_sheet.cell_value(row_offset, header_columns[header])):
                    raise ValueError(f"Row {row_offset + 1} field {header} must be empty")

            for header in KINGDEE_SUPPLIER_BLANK_HEADERS:
                if header in header_columns and clean_text(target_sheet.cell_value(row_offset, header_columns[header])):
                    raise ValueError(f"Row {row_offset + 1} field {header} must be empty")

            # 业务数据列不允许把普通空格、制表符、换行或零宽字符带入金蝶。
            # 计量单位组列的 CRLF 是金蝶模板格式要求，单独保留。
            for column in range(target_sheet.ncols):
                actual = target_sheet.cell_value(row_offset, column)
                header = normalized_headers[column]
                if not isinstance(actual, str) or header in KINGDEE_UNIT_GROUP_HEADERS:
                    continue
                cleaned = clean_kingdee_export_value(header, actual)
                if cleaned != actual:
                    raise ValueError(
                        f"Row {row_offset + 1} field {header or column + 1} contains trailing or invisible whitespace"
                    )

            for column, expected in enumerate(expected_values):
                actual = target_sheet.cell_value(row_offset, column)
                header = normalized_headers[column]
                if header not in check_headers:
                    continue
                if not _kingdee_cell_values_fuzzy_equal(actual, expected, header):
                    detail = ""
                    if header in {"瑙勬牸鍨嬪彿", "规格型号"}:
                        detail = (
                            f" [actual={clean_text(actual)!r}, expected={clean_text(expected)!r}, "
                            f"normalized_actual={_normalize_kingdee_text(actual)!r}, "
                            f"normalized_expected={_normalize_kingdee_text(expected)!r}]"
                        )
                    raise ValueError(f"Row {row_offset + 1} header {header or column + 1} not match template{detail}")
                if header not in overridden_headers:
                    default_columns_checked += 1
                    if target_sheet.cell_type(row_offset, column) != template_types[column]:
                        raise ValueError(f"Row {row_offset + 1} header {header or column + 1} type mismatch")
        return {
            "rows": data_row_count,
            "columns": source_sheet.ncols,
            "default_columns_checked": default_columns_checked,
            "detail_boolean": True,
        }
    finally:
        _close_xlrd_book(target_book)
        _close_xlrd_book(source_book)



def _kingdee_staging_file_path(config: dict[str, str]) -> Path:
    staging_path = clean_text(config.get("staging_file"))
    if staging_path:
        resolved = Path(staging_path).expanduser()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved
    return Path(config["output_folder"]).expanduser() / "\u7269\u6599.XLS"


def _is_file_lock_error(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and (
        getattr(exc, "winerror", None) == 32
        or getattr(exc, "winerror", None) == 33
        or getattr(exc, "errno", None) == 13
    )


def _is_file_locked(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        import pywintypes
        import win32file

        handle = win32file.CreateFile(
            str(path),
            win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            0,
            None,
            win32file.OPEN_EXISTING,
            win32file.FILE_ATTRIBUTE_NORMAL,
            None,
        )
        try:
            win32file.CloseHandle(handle)
            return False
        except OSError:
            return False
    except ImportError:
        try:
            with path.open("r+b"):
                return False
        except OSError as exc:
            if _is_file_lock_error(exc):
                return True
            raise
    except Exception as exc:
        try:
            pywintypes
        except NameError:
            pywintypes = None

        if _is_file_lock_error(exc):
            return True
        if pywintypes is not None and isinstance(exc, pywintypes.error):
            return True
        raise


def _wait_for_file_lock_release(path: Path, max_wait_seconds: float = 4.5, interval_seconds: float = 0.25) -> bool:
    deadline = time.time() + max_wait_seconds
    while time.time() < deadline:
        if not _is_file_locked(path):
            return True
        time.sleep(interval_seconds)
    return not _is_file_locked(path)


def _kill_office_file_lock_processes() -> bool:
    """Close local Excel/WPS related processes when Kingdee export target is occupied."""
    import subprocess

    names = ("EXCEL.EXE", "WPS.EXE", "ET.EXE", "KET.EXE", "wps.exe", "excel.exe", "ket.exe", "et.exe")
    killed = False
    for process_name in names:
        try:
            result = subprocess.run(
                ["taskkill", "/F", "/IM", process_name],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            if result.returncode == 0:
                killed = True
        except Exception:
            continue
    return killed


def _resolve_available_headers(
    header_columns: dict[str, int],
    candidates: tuple[str, ...] | list[str],
) -> list[str]:
    return [header for header in candidates if header in header_columns]


def _close_xlrd_book(book: Any) -> None:
    if book is None:
        return
    for method_name in ("release_resources", "close"):
        closer = getattr(book, method_name, None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass


def _ensure_released_file_path(path: Path, *, max_attempts: int = 16) -> Path:
    if not path.exists():
        return path
    if _is_file_locked(path):
        _wait_for_file_lock_release(path, max_wait_seconds=2.0)
    if path.exists() and not _is_file_locked(path):
        return path
    return _next_available_locked_free_staging_file(path, max_attempts=max_attempts)


def _safe_unlink(path: Path, max_attempts: int = 6) -> bool:
    if not path.exists():
        return True
    for attempt in range(max_attempts):
        try:
            path.unlink()
            return True
        except OSError as exc:
            if not _is_file_lock_error(exc):
                raise
            time.sleep(0.15 + attempt * 0.2)
    if _kill_office_file_lock_processes():
        for attempt in range(3):
            try:
                path.unlink()
                return True
            except OSError as exc:
                if not _is_file_lock_error(exc):
                    raise
                time.sleep(0.25)
    return False


def _build_kingdee_staging_backup_path(staging_file: Path) -> Path:
    timestamp = network_beijing_now().strftime("%Y%m%d_%H%M%S_%f")
    return staging_file.with_name(f"{staging_file.stem}_{timestamp}_{os.getpid()}{staging_file.suffix}")


def _next_available_locked_free_staging_file(staging_file: Path, max_attempts: int = 20) -> Path:
    if not staging_file.is_file() or not _is_file_locked(staging_file):
        return staging_file
    for attempt in range(max_attempts):
        candidate = staging_file.with_name(
            f"{staging_file.stem}_{network_beijing_now().strftime('%Y%m%d_%H%M%S_%f')}_{os.getpid()}_{attempt}{staging_file.suffix}"
        )
        if not candidate.exists():
            return candidate
        time.sleep(0.05)
    return _build_kingdee_staging_backup_path(staging_file)


def _iter_kingdee_staging_candidates(staging_file: Path) -> list[Path]:
    parent = staging_file.parent
    if not parent.is_dir():
        return []

    base_name = staging_file.stem
    return sorted(
        (
            path
            for path in parent.iterdir()
            if path.is_file()
            and path.suffix.lower() in {".xls", ".xlsx"}
            and (path.stem == base_name or path.stem.startswith(f"{base_name}_"))
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


def _copy_staging_to_free_target(source: Path) -> Path:
    target = _next_available_locked_free_staging_file(source)
    if target == source:
        raise ValueError(f"{source} 目标文件未被占用")

    try:
        shutil.copy2(source, target)
    except OSError as exc:
        if _is_file_lock_error(exc):
            if target.exists():
                target = target.with_name(f"{target.stem}_{os.getpid()}{target.suffix}")
            shutil.copy2(source, target)
        else:
            raise
    return target


def _safe_copy2_fallback(source: Path, target: Path) -> Path:
    if not source.is_file():
        raise ValueError(f"Source file not found: {source}")
    target = _ensure_released_file_path(target)
    try:
        os.replace(source, target)
        return target
    except OSError as exc:
        if not _is_file_lock_error(exc):
            raise
    # lock to target should have been handled before; fallback to explicit copy to bypass weird file-state edge cases
    shutil.copy2(source, target)
    return target


def _resolve_latest_kingdee_staging_file(config: dict[str, str]) -> Path:
    staging_file = _kingdee_staging_file_path(config)
    if not staging_file.is_file():
        fallback = Path(config.get("output_folder", "")).expanduser() / staging_file.name
        if fallback.is_file():
            staging_file = fallback
        else:
            return staging_file
    if not _is_file_locked(staging_file):
        return staging_file
    for candidate in _iter_kingdee_staging_candidates(staging_file):
        if not _is_file_locked(candidate):
            return candidate

    candidates = _iter_kingdee_staging_candidates(staging_file)
    if not candidates:
        return staging_file
    for candidate in candidates:
        if candidate.exists():
            try:
                return _copy_staging_to_free_target(candidate)
            except OSError:
                continue
            except ValueError:
                continue
    return candidates[0]


def _safe_replace_file_with_retry(source: Path, target: Path, max_retries: int = 8) -> Path:
    last_error: OSError | None = None
    for attempt in range(max_retries):
        try:
            if _is_file_locked(target):
                if _kill_office_file_lock_processes():
                    time.sleep(0.3)
                _wait_for_file_lock_release(target)
            if _is_file_locked(target):
                _wait_for_file_lock_release(target, max_wait_seconds=1.2, interval_seconds=0.15)
            os.replace(source, target)
            return target
        except OSError as exc:
            last_error = exc
            if not _is_file_lock_error(exc):
                raise
            if attempt < max_retries - 1:
                time.sleep(0.2 + attempt * 0.2)
                continue
            break
    if last_error is not None and _is_file_lock_error(last_error):
        fallback = target.with_name(
            f"{target.stem}_{network_beijing_now().strftime('%Y%m%d_%H%M%S_%f')}{target.suffix}"
        )
        if fallback.exists():
            fallback = _ensure_released_file_path(fallback)
        if _is_file_locked(fallback):
            fallback = _ensure_released_file_path(fallback)
        try:
            return _safe_copy2_fallback(source, fallback)
        except OSError as exc:
            if not _is_file_lock_error(exc):
                raise
            backup_target = _build_kingdee_staging_backup_path(target)
            return _safe_copy2_fallback(source, backup_target)
    raise last_error if last_error else OSError("???????")


def write_kingdee_material_xls(
    template_path: str | Path,
    target_path: str | Path,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    source = Path(template_path).expanduser().resolve()
    target = _next_available_locked_free_staging_file(Path(target_path).expanduser().resolve())
    if not source.is_file():
        raise ValueError(f"Template file not found: {source}")
    if not rows:
        raise ValueError("No rows to export")
    rows = [normalize_kingdee_export_row(row) for row in rows]

    target.parent.mkdir(parents=True, exist_ok=True)
    temp_target = target.with_name(
        f".{target.stem}.{os.getpid()}.{network_beijing_now().strftime('%Y%m%d_%H%M%S_%f')}{target.suffix}"
    )
    temp_target = _ensure_released_file_path(temp_target)
    if temp_target.exists():
        _safe_unlink(temp_target)

    application = None
    workbook = None
    pythoncom = None
    validation: dict[str, Any] | None = None
    final_target = target

    try:
        shutil.copy2(source, temp_target)
        import pythoncom as pythoncom_module
        import win32com.client

        pythoncom = pythoncom_module
        pythoncom.CoInitialize()
        errors: list[str] = []
        for prog_id in ("Excel.Application", "ket.Application", "et.Application"):
            try:
                application = win32com.client.DispatchEx(prog_id)
                break
            except Exception as exc:
                errors.append(f"{prog_id}: {exc}")
        if application is None:
            raise RuntimeError("Cannot initialize Excel/WPS: " + "; ".join(errors))

        application.Visible = False
        application.DisplayAlerts = False
        workbook = application.Workbooks.Open(str(temp_target))
        worksheet = workbook.Worksheets("Page1")
        used_columns = max(int(worksheet.UsedRange.Columns.Count), 1)
        headers = [worksheet.Cells(1, column).Value for column in range(1, used_columns + 1)]
        header_columns: dict[str, int] = {}
        for column, header_value in enumerate(headers, start=1):
            header = normalize_kingdee_header(header_value)
            if header and header not in header_columns:
                header_columns[header] = column
        column_headers = {
            column: header
            for header, column in header_columns.items()
        }

        unit_name_headers = _resolve_available_headers(header_columns, KINGDEE_UNIT_NAME_HEADERS)
        unit_group_headers = _resolve_available_headers(header_columns, KINGDEE_UNIT_GROUP_HEADERS)
        detail_candidates = ("明细", "详情")
        detail_header = next((header for header in detail_candidates if header in header_columns), None)

        required_headers = {
            "代码",
            "名称",
            "规格型号",
            "产品描述",
            "Product name",
            "Product description",
            *KINGDEE_PRESERVED_HEADERS,
        }
        if detail_header:
            required_headers.add(detail_header)
        required_headers.update(unit_name_headers)
        required_headers.update(unit_group_headers)
        required_headers.update(header for header in KINGDEE_FORCED_BLANK_HEADERS if header in header_columns)
        required_headers.update(header for header in KINGDEE_SUPPLIER_BLANK_HEADERS if header in header_columns)

        missing_headers = sorted(header for header in required_headers if header not in header_columns)
        if missing_headers:
            raise ValueError(f"Missing template columns: {', '.join(missing_headers)}")

        template_range = worksheet.Range(worksheet.Cells(2, 1), worksheet.Cells(2, used_columns))
        template_matrix = template_range.Value
        if not template_matrix or not isinstance(template_matrix[0], tuple):
            raise ValueError("Template sample row not found")

        template_values = list(template_matrix[0])
        used_rows = max(int(worksheet.UsedRange.Rows.Count), 1)
        desired_last_row = len(rows) + 1

        for row_index in range(3, desired_last_row + 1):
            template_range.Copy(
                worksheet.Range(worksheet.Cells(row_index, 1), worksheet.Cells(row_index, used_columns))
            )
        if used_rows > desired_last_row:
            worksheet.Range(
                worksheet.Cells(desired_last_row + 1, 1),
                worksheet.Cells(used_rows, used_columns),
            ).ClearContents()

        # 模板第 2 行是样板数据，复制样式时也会复制其字符串值。
        # 先清理样板行带入的边界空白，再写入业务字段，避免问题集中出现在首条数据。
        for row_index in range(2, desired_last_row + 1):
            for column in range(1, used_columns + 1):
                cell = worksheet.Cells(row_index, column)
                if getattr(cell, "HasFormula", False):
                    continue
                value = cell.Value2
                if isinstance(value, str):
                    header = column_headers.get(column, "")
                    cleaned = clean_kingdee_export_value(header, value)
                    if cleaned != value:
                        _write_kingdee_cell_value(cell, header, cleaned)

        for row_index, values in enumerate(rows, start=2):
            effective_values = dict(values)
            effective_values.update({header: "" for header in KINGDEE_FORCED_BLANK_HEADERS if header in header_columns})
            effective_values.update({header: "" for header in KINGDEE_SUPPLIER_BLANK_HEADERS if header in header_columns})
            for header, value in effective_values.items():
                column = header_columns.get(normalize_kingdee_header(header))
                if column is not None:
                    _write_kingdee_cell_value(worksheet.Cells(row_index, column), header, value)

        # 业务字段写入发生在样板行清理之后。Excel/WPS 对首行样板单元格
        # 可能保留原有文本边界字符，因此在保存前以最终单元格内容再清理
        # 一次，确保首条数据与后续数据使用完全相同的边界规则。
        for row_index in range(2, desired_last_row + 1):
            for column in range(1, used_columns + 1):
                cell = worksheet.Cells(row_index, column)
                if getattr(cell, "HasFormula", False):
                    continue
                value = cell.Value2
                if isinstance(value, str):
                    header = column_headers.get(column, "")
                    cleaned = clean_kingdee_export_value(header, value)
                    if cleaned != value:
                        _write_kingdee_cell_value(cell, header, cleaned)

        patch_open_workbook_schema(workbook)
        workbook.Save()
        workbook.Close(SaveChanges=True)
        workbook = None
        validation = validate_kingdee_material_xls(source, temp_target, rows)
        try:
            final_target = _safe_replace_file_with_retry(temp_target, target)
        except OSError as exc:
            if _is_file_lock_error(exc):
                if _kill_office_file_lock_processes():
                    time.sleep(0.8)
                    final_target = _safe_replace_file_with_retry(temp_target, target)
                else:
                    raise
            else:
                raise
    except Exception:
        if workbook is not None:
            try:
                workbook.Close(SaveChanges=False)
            except Exception:
                pass
            workbook = None
        if temp_target.exists():
            _safe_unlink(temp_target)
        raise
    finally:
        if workbook is not None:
            try:
                workbook.Close(SaveChanges=False)
            except Exception:
                pass
            workbook = None
        if application is not None:
            try:
                application.Quit()
            except Exception:
                pass
            application = None
        if pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
            pythoncom = None

    if validation is None:
        raise RuntimeError("Export validation failed")
    return {
        "file": str(final_target),
        "rows": len(rows),
        "validation": validation,
    }



def export_approved_kingdee_material_file(

    session: Session,
    config: dict[str, str],
    summary_ids: list[int],
    items: list[NewMaterialSummaryBulkDecisionItem] | None = None,
) -> dict[str, Any]:
    selected_ids = list(dict.fromkeys(int(summary_id) for summary_id in summary_ids if int(summary_id) > 0))
    if not selected_ids:
        raise ValueError("请先选择需要导出的待新增物料")
    approved = session.scalars(
        select(NewMaterialSummary)
        .where(NewMaterialSummary.id.in_(selected_ids))
        .order_by(NewMaterialSummary.suggested_code, NewMaterialSummary.id)
    ).all()
    found_ids = {row.id for row in approved}
    missing_ids = [str(summary_id) for summary_id in selected_ids if summary_id not in found_ids]
    if missing_ids:
        raise ValueError(f"选中的新增物料记录不存在：{'、'.join(missing_ids[:10])}")
    invalid_status = [
        row.material_name or f"记录{row.id}"
        for row in approved
        if row.approval_status not in PENDING_NEW_MATERIAL_STATUSES
    ]
    if invalid_status:
        raise ValueError(f"仅可导出待新增物料：{'、'.join(invalid_status[:10])}")
    specs = [(index, row.spec) for index, row in enumerate(approved, 1)]
    require_unique_new_specs(specs)
    require_new_specs_not_in_master(session, specs)
    changes = {item.summary_id: item for item in items or []}
    if not changes.keys() <= found_ids:
        raise ValueError("导出编码与勾选记录不一致")
    for row in approved:
        chosen = changes.get(row.id)
        code = clean_text(chosen.final_material_code if chosen else row.suggested_code)
        prefix = parent_prefix(code) if is_material_code(code) else ""
        category = resolve_category(session, prefix)
        if category is None or has_category_children(session, category):
            raise ValueError(f"{row.material_name}：请填写有效末级分类的完整物料代码")
        if chosen and clean_text(chosen.final_category_prefix) not in {"", prefix}:
            raise ValueError(f"{row.material_name}：物料代码与分类不一致")
        if session.scalar(select(Material.id).where(Material.code == code).limit(1)):
            raise ValueError(f"物料代码已存在：{code}，请核对物料基础信息")
        reserved = session.scalar(select(NewMaterialSummary.id).where(
            NewMaterialSummary.id.notin_(selected_ids),
            NewMaterialSummary.suggested_code == code,
            NewMaterialSummary.approval_status.notin_(NEW_MATERIAL_RELEASED_CODE_STATUSES),
        ).limit(1))
        if reserved:
            raise ValueError(f"物料代码已被其他新增物料占用：{code}")
        old_code = row.suggested_code
        row.suggested_code = code
        row.category_prefix = prefix
        if old_code != code:
            for value in json_list(row.source_demand_item_ids):
                if str(value).isdigit():
                    demand_item = session.get(DemandItem, int(value))
                    if demand_item and demand_item.status in {"待审批", "待提单", "待建码"} and demand_item.final_material_code == old_code:
                        demand_item.final_material_code = ""
    invalid = [
        row.material_name or f"记录{row.id}"
        for row in approved
        if not is_material_code(clean_text(row.suggested_code)) or not clean_text(row.material_name)
    ]
    if invalid:
        raise ValueError(f"以下待新增物料缺少有效代码或名称：{'、'.join(invalid[:10])}")
    codes = [clean_text(row.suggested_code) for row in approved]
    duplicated_codes = sorted(code for code, count in Counter(codes).items() if count > 1)
    if duplicated_codes:
        raise ValueError(f"待新增清单存在重复物料代码：{'、'.join(duplicated_codes[:10])}")
    # 导出是审批数据进入金蝶前的最后一道边界，清理历史记录中可能残留的
    # 制表符、换行、零宽字符等边界空字符，并将清洗结果同步回汇总记录。
    for row in approved:
        normalize_new_material_summary_fields(row)
    resolved_brands = [resolve_material_brand_name(session, row.brand) for row in approved]
    values = [kingdee_material_import_row(row, brand) for row, brand in zip(approved, resolved_brands)]
    output_file = _next_available_locked_free_staging_file(_kingdee_staging_file_path(config))
    generated = write_kingdee_material_xls(config["template_path"], output_file, values)
    generated_file = Path(generated["file"])
    now = network_beijing_now()
    for row in approved:
        row.approval_status = "待新增"
        row.export_file = str(generated_file)
        row.updated_at = now
    session.commit()
    return {
        **generated,
        "selected_ids": selected_ids,
        "note": f"已生成金蝶导入文件：{generated_file}，尚未执行金蝶导入。",
    }


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def start_kingdee_new_material_import(
    config: dict[str, str],
    session: Session | None = None,
    launch_importer: bool = True,
) -> dict[str, Any]:
    output_file = _resolve_latest_kingdee_staging_file(config)
    if not output_file.is_file():
        raise ValueError("尚未生成金蝶物料导入文件，请先点击“导出待新增清单”")
    try:
        schema_repair = repair_material_schema_file(output_file, PROJECT_DIR / "data" / "backups")
        validation = validate_kingdee_material_xls(config["template_path"], output_file, spec_check_session=session)
    except ValueError as exc:
        raise ValueError(f"{exc}；请重新点击“导出待新增清单”，按最新模板生成物料.XLS后再试") from exc
    output_hash = _file_sha256(output_file)
    importer = Path(config.get("importer_exe", "")).expanduser()
    result: dict[str, Any] = {
        "file": str(output_file),
        "source_file": str(output_file),
        "rows": validation["rows"],
        "validation": validation,
        "schema_repair": schema_repair,
        "staging_file": str(output_file),
        "staging_backup": "",
        "sha256": output_hash,
        "importer": str(importer),
        "importer_launched": False,
        "requires_demonstration": False,
        "note": "物料.XLS 已按金蝶模板完成校验。",
    }
    if not launch_importer:
        return result

    login_password = clean_text(config.get("login_password", "")) or load_saved_kingdee_bos_password()
    if not login_password:
        raise ValueError("请输入金蝶BOS登录密码")
    job = KINGDEE_BOS_IMPORT_JOBS.start(
        output_file,
        validation["rows"],
        login_password=login_password,
    )
    result.update(job)
    result["importer_launched"] = True
    result["note"] = job["note"]
    return result


@app.get("/api/new-material-summary/config")
def get_new_material_summary_config_api() -> dict[str, Any]:
    return load_new_material_summary_config()


@app.put("/api/new-material-summary/config")
def save_new_material_summary_config_api(payload: NewMaterialSummaryConfigRequest) -> dict[str, str]:
    try:
        return save_new_material_summary_config(payload)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/new-material-summary/kingdee-export")
def export_approved_kingdee_material_file_api(
    payload: NewMaterialSummaryExportRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return export_approved_kingdee_material_file(
            session,
            load_new_material_summary_config(),
            payload.summary_ids,
            payload.items,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/new-material-summary/kingdee-import")
def start_kingdee_new_material_import_api(
    payload: KingdeeNewMaterialRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        login_password = (
            payload.login_password.get_secret_value()
            if payload.login_password is not None
            else ""
        )
        result = start_kingdee_new_material_import(
            {
                **load_new_material_summary_config(),
                "login_password": login_password,
            },
            session=session,
            launch_importer=payload.launch_importer,
        )
        if clean_text(login_password):
            save_kingdee_bos_password(login_password)
        return result
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/new-material-summary/kingdee-import/{job_id}")
def get_kingdee_new_material_import_status_api(job_id: str) -> dict[str, Any]:
    job = KINGDEE_BOS_IMPORT_JOBS.get(clean_text(job_id))
    if not job:
        raise HTTPException(status_code=404, detail="金蝶导入任务不存在或平台已重启")
    return job


@app.post("/api/new-material-summary/sync")
def sync_new_material_summary_api(session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return sync_new_material_summary_records(
            session,
            demand_new_material_source_records(session),
            expire_missing=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/new-material-summary/import")
async def import_new_material_summary_api(
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="本地直传已停用，请先在Codex文件中转站建立中转文件")


@app.post("/api/new-material-summary/import-transfer/{transfer_id}")
def import_new_material_summary_transfer_api(
    transfer_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = codex_transfer_item(transfer_id, module="purchase_requisition")
    source_file = clean_text(item.get("name") or item.get("source_name")) or f"{transfer_id}.xlsx"
    try:
        return import_new_material_summary_workbook(
            session,
            Path(item["converted_path"]).read_bytes(),
            source_file,
        )
    except (OSError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/new-material-summary")
def list_new_material_summary_api(
    status: str = "",
    query: str = "",
    compact: bool = False,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    return list_new_material_summary(session, status=status, query=query, compact=compact)


@app.patch("/api/new-material-summary/{summary_id}")
def edit_new_material_summary_api(
    summary_id: int, payload: NewMaterialSummaryEditRequest, session: Session = Depends(get_session),
) -> dict[str, Any]:
    return edit_new_material_summary(session, summary_id, payload)


@app.post("/api/new-material-summary/bulk-decision")
def bulk_decide_new_material_summary_api(
    payload: NewMaterialSummaryBulkDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="新增物料已取消审批，请直接导出待新增清单")


@app.post("/api/new-material-summary/group-decision")
def decide_new_material_summary_group_api(
    payload: NewMaterialSummaryGroupDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return decide_new_material_summary_group(session, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/new-material-summary/{summary_id}/code-suggestion")
def suggest_new_material_summary_code_api(
    summary_id: int,
    category_prefix: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return suggest_new_material_summary_code(session, summary_id, category_prefix)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/new-material-summary/{summary_id}/decision")
def decide_new_material_summary_api(
    summary_id: int,
    payload: NewMaterialSummaryDecisionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if clean_text(payload.action) == "批准":
        raise HTTPException(status_code=410, detail="新增物料已取消审批，请直接导出待新增清单")
    try:
        return decide_new_material_summary(session, summary_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/new-material-summary/export")
def export_new_material_summary(session: Session = Depends(get_session)) -> StreamingResponse:
    content = build_new_material_summary_workbook(session)
    filename = f"新增物料汇总_{network_beijing_now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


def quick_local_material_for_search(
    session: Session,
    payload: MaterialSuggestRequest,
) -> Material | None:
    material_attr = clean_text(payload.material_attr)
    spec_key = normalize(payload.spec)
    if spec_key:
        row = session.scalar(
            with_material_attr(
                select(Material)
                .where(Material.normalized_spec == spec_key, Material.material_status.not_in(INACTIVE_MATERIAL_STATUSES))
                .order_by(Material.code)
                .limit(1),
                material_attr,
            )
        )
        if row:
            return row

    name_key = normalize(payload.name)
    if not name_key:
        return None
    statement = select(Material).where(Material.normalized_name == name_key, Material.material_status.not_in(INACTIVE_MATERIAL_STATUSES))
    brand_key = normalize(payload.brand)
    if brand_key:
        statement = statement.where(Material.normalized_brand == brand_key)
    return session.scalar(
        with_material_attr(
            statement.order_by(Material.code).limit(1),
            material_attr,
        )
    )


def material_intelligent_classification_data(
    session: Session,
    payload: MaterialClassificationRequest,
    search_fetcher: Callable[[str, int], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    normalized_payload = material_suggest_with_defaults(payload)
    duplicates = material_duplicates(session, normalized_payload)
    duplicate_risk = material_duplicate_risk(duplicates)
    bilingual_conflicts = material_bilingual_conflicts(normalized_payload)
    experience_matches = matching_classification_experiences(session, normalized_payload)
    local_material = quick_local_material_for_search(session, normalized_payload)
    supplier_history = historical_suppliers_for_material(
        session,
        local_material.code if local_material else "",
    )
    public_terms = clean_text(getattr(payload, "public_search_terms", ""))
    keywords = material_search_keywords([public_terms]) if public_terms else ""
    search_plan = build_material_search_plan(
        keywords,
        [
            normalized_payload.brand,
            normalized_payload.brand_en,
            local_material.brand if local_material else "",
            local_material.brand_en if local_material else "",
        ],
        supplier_history=None,
    )
    evidence: list[dict[str, str]] = []
    network_status = "未联网（仅本地判断）"
    channel_summary = {
        "品牌平台": {"status": "未执行", "count": 0},
        "轻量搜索": {"status": "未执行", "count": 0},
    }
    if payload.online and keywords:
        evidence, network_status, channel_summary = collect_online_evidence(
            search_plan["fetch_queries"],
            search_fetcher=search_fetcher,
        )

    knowledge_matches = retrieve_category_knowledge(
        session,
        normalized_payload,
        limit=CLASSIFICATION_KNOWLEDGE_SCOPE_LIMIT,
        evidence=evidence,
    )
    knowledge_scope = {
        clean_text(item.get("category_prefix"))
        for item in knowledge_matches
        if clean_text(item.get("category_prefix"))
    }
    knowledge_scope.update(
        clean_text(item["experience"].category_prefix)
        for item in experience_matches
        if clean_text(item["experience"].category_prefix)
    )
    knowledge_stats = category_knowledge_statistics(session)
    knowledge_enabled = bool(knowledge_stats.get("terminal"))
    knowledge_scope_ready = bool(knowledge_stats.get("scope_ready"))

    candidates = material_classification_candidates(
        session,
        normalized_payload,
        evidence=evidence,
        experience_matches=experience_matches,
        category_prefix_scope=(
            knowledge_scope
            if knowledge_matches and knowledge_scope_ready
            else None
        ),
        knowledge_matches=knowledge_matches,
        limit=30,
    )
    matched_material = candidates[0]["_matched_material"] if candidates else local_material
    supplier_history = historical_suppliers_for_material(
        session,
        matched_material.code if matched_material else "",
    )
    search_plan = build_material_search_plan(
        keywords,
        [
            normalized_payload.brand,
            normalized_payload.brand_en,
            matched_material.brand if matched_material else "",
            matched_material.brand_en if matched_material else "",
        ],
        supplier_history,
    )
    confidence = material_classification_confidence(candidates)
    category_rows = session.scalars(select(MaterialCategory)).all()
    hierarchy = build_hierarchy_decision(candidates, category_rows)
    decision = classification_action(confidence, hierarchy, bilingual_conflicts)
    need_new_category = decision["action"] == "需新增分类"
    recommended_category = None
    hierarchy_prefix = clean_text(hierarchy.get("recommended_prefix"))
    if not need_new_category and candidates and hierarchy_prefix:
        selected_candidate = next(
            (
                item
                for item in candidates
                if clean_text((item.get("category") or {}).get("prefix")) == hierarchy_prefix
            ),
            None,
        )
        if selected_candidate:
            recommended_category = selected_candidate["category"]
    selected_prefix = clean_text(normalized_payload.category_prefix)
    selection_check = material_classification_selection_check(
        selected_prefix,
        recommended_category,
        has_viable_candidates=bool(candidates) and not need_new_category,
    )

    serializable_candidates = []
    for candidate in candidates[:5]:
        serializable_candidates.append({
            key: value
            for key, value in candidate.items()
            if not key.startswith("_")
        })
    return {
        "status": (
            "需新增分类"
            if need_new_category
            else "推荐现有分类" if recommended_category else "需人工确认"
        ),
        "recommended_category": recommended_category,
        "confidence": confidence,
        "hierarchy": hierarchy,
        "decision": decision,
        "selection_check": selection_check,
        "need_new_category": need_new_category,
        "candidates": serializable_candidates,
        "duplicates": duplicates,
        "duplicate_risk": duplicate_risk,
        "bilingual_conflicts": bilingual_conflicts,
        "learning": classification_learning_summary(session, experience_matches),
        "knowledge": {
            "enabled": knowledge_enabled,
            "card_count": int(knowledge_stats.get("total") or 0),
            "terminal_card_count": int(knowledge_stats.get("terminal") or 0),
            "terminal_category_count": int(knowledge_stats.get("terminal_categories") or 0),
            "coverage": float(knowledge_stats.get("terminal_coverage") or 0),
            "scope_ready": knowledge_scope_ready,
            "retrieved_count": len(knowledge_matches),
            "scope_count": len(knowledge_scope),
            "fallback_full_scan": not bool(knowledge_matches and knowledge_scope_ready),
            "top_matches": knowledge_matches[:5],
        },
        "search": {
            "query": search_plan["query"],
            "supplier": search_plan["supplier"],
            "supplier_history": supplier_history,
            "lightweight": search_plan["lightweight"],
            "network_status": network_status,
            "channel_summary": channel_summary,
            "evidence": evidence,
        },
        "top_suppliers": top_material_brands(session),
    }


MATERIAL_CATEGORY_CONCEPT_MATCH_BONUS = 65.0


def material_component_concepts(payload: MaterialSuggestRequest) -> set[str]:
    return material_concepts_from_fields(
        (payload.name, payload.product_name),
        (payload.spec, payload.product_desc, payload.product_desc_en),
    )


def material_pin_counts_from_text(text: str) -> set[int]:
    source = clean_text(text)
    if not source:
        return set()
    return {
        int(value)
        for value in re.findall(
            r"(?<![A-Za-z0-9])(\d{1,3})\s*(?:芯|针|pin(?:s)?(?![A-Za-z])|p(?![A-Za-z]))",
            source,
            flags=re.IGNORECASE,
        )
        if 0 < int(value) <= 256
    }


def material_payload_pin_counts(payload: MaterialSuggestRequest) -> set[int]:
    return material_pin_counts_from_text(" ".join(filter(None, (
        clean_text(payload.name),
        clean_text(payload.spec),
        clean_text(payload.product_name),
        clean_text(payload.product_desc),
        clean_text(payload.product_desc_en),
    ))))


def material_category_pin_relation(
    payload_pin_counts: set[int],
    category: MaterialCategory,
) -> str:
    category_pin_counts = material_pin_counts_from_text(
        f"{clean_text(category.name)} {clean_text(category.full_name)}"
    )
    if not payload_pin_counts or not category_pin_counts:
        return "neutral"
    return "match" if payload_pin_counts & category_pin_counts else "conflict"


def material_record_component_concepts(material: Material) -> set[str]:
    return material_concepts_from_fields(
        (material.name, material.product_name),
        (material.spec, material.product_desc, material.product_desc_en),
    )


def material_category_concept_relation(
    payload_concepts: set[str],
    category: MaterialCategory,
) -> str:
    category_concepts = material_component_concepts_from_text(category.name)
    if not payload_concepts or not category_concepts:
        return "neutral"
    return "match" if material_concept_sets_compatible(payload_concepts, category_concepts) else "conflict"


def material_bilingual_conflicts(payload: MaterialSuggestRequest) -> list[dict[str, str]]:
    conflicts: list[dict[str, str]] = []
    chinese_name_concepts = material_component_concepts_from_text(payload.name)
    english_name_concepts = material_component_concepts_from_text(payload.product_name)
    name_conflict = bool(
        chinese_name_concepts
        and english_name_concepts
        and not material_concept_sets_compatible(chinese_name_concepts, english_name_concepts)
    )
    if name_conflict:
        conflicts.append({
            "type": "name",
            "level": "高风险",
            "message": "物料名称与 Product name 表达的产品类型互相矛盾，请核对翻译或原始数据",
        })

    chinese_description_concepts = material_component_concepts_from_text(payload.product_desc)
    english_description_concepts = material_component_concepts_from_text(payload.product_desc_en)
    if (
        not name_conflict
        and chinese_description_concepts
        and english_description_concepts
        and not material_concept_sets_compatible(chinese_description_concepts, english_description_concepts)
    ):
        conflicts.append({
            "type": "description",
            "level": "高风险",
            "message": "产品描述与 Product description 表达的产品类型互相矛盾，请核对翻译或原始数据",
        })

    chinese_brand = supplier_provider(payload.brand)
    english_brand = supplier_provider(payload.brand_en)
    if (
        chinese_brand
        and english_brand
        and normalize(chinese_brand.get("provider")) != normalize(english_brand.get("provider"))
    ):
        conflicts.append({
            "type": "brand",
            "level": "高风险",
            "message": (
                f"商品品牌与 Brand 指向不同供应商品牌："
                f"{chinese_brand.get('provider')} / {english_brand.get('provider')}，请核对"
            ),
        })
    return conflicts


def material_classification_prefilter_terms(payload: MaterialSuggestRequest) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def add_term(value: str) -> None:
        term = clean_text(value)
        key = term.casefold()
        normalized = normalize(term)
        if not term or key in seen or len(normalized) < 2 or normalized.isdigit():
            return
        if term.isascii() and len(normalized) < 3 and not any(char.isdigit() for char in term):
            return
        seen.add(key)
        terms.append(term)

    primary_values = (
        payload.name,
        payload.product_name,
        payload.spec,
        payload.brand,
        payload.brand_en,
    )
    detail_values = (
        payload.product_desc,
        payload.product_desc_en,
    )
    for value in primary_values:
        source = clean_text(value)
        if source and len(source) <= 80:
            add_term(source)
        for token in re.findall(
            r"[A-Za-z0-9]+(?:[-_.+/][A-Za-z0-9]+)*|[\u4e00-\u9fff]{2,}",
            source,
        ):
            add_term(token)
            if re.fullmatch(r"[\u4e00-\u9fff]{3,}", token):
                for width in range(min(4, len(token)), 2, -1):
                    for index in range(len(token) - width + 1):
                        add_term(token[index:index + width])
    for value in detail_values:
        for token in re.findall(
            r"[A-Za-z0-9]+(?:[-_.+/][A-Za-z0-9]+)*|[\u4e00-\u9fff]{2,}",
            clean_text(value),
        ):
            add_term(token)
            if re.fullmatch(r"[\u4e00-\u9fff]{3,}", token):
                for width in (4, 3):
                    if len(token) < width:
                        continue
                    for index in range(len(token) - width + 1):
                        add_term(token[index:index + width])
    return terms[:32]


def material_classification_candidates(
    session: Session,
    payload: MaterialSuggestRequest,
    evidence: list[dict[str, str]] | None = None,
    experience_matches: list[dict[str, Any]] | None = None,
    category_prefix_scope: set[str] | None = None,
    knowledge_matches: list[dict[str, Any]] | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if not any(clean_text(value) for value in (
        payload.name,
        payload.spec,
        payload.product_name,
        payload.product_desc,
        payload.product_desc_en,
        payload.brand,
        payload.brand_en,
    )):
        return []

    material_stmt = with_material_attr(
        select(Material).where(Material.material_status.not_in(INACTIVE_MATERIAL_STATUSES)),
        clean_text(payload.material_attr),
    )
    normalized_scope = {
        clean_text(prefix)
        for prefix in (category_prefix_scope or set())
        if clean_text(prefix)
    }
    if category_prefix_scope is not None and normalized_scope:
        material_stmt = material_stmt.where(Material.category_prefix.in_(normalized_scope))
    material_terms = material_classification_prefilter_terms(payload)
    if material_terms:
        searchable_fields = (
            Material.name,
            Material.spec,
            Material.product_name,
            Material.product_desc,
            Material.product_desc_en,
            Material.brand,
            Material.brand_en,
        )
        material_stmt = material_stmt.where(or_(*(
            field.contains(term, autoescape=True)
            for term in material_terms
            for field in searchable_fields
        )))
        rows = session.scalars(material_stmt.order_by(Material.code).limit(600)).all()
    else:
        rows = []
    if experience_matches is None:
        experience_matches = matching_classification_experiences(session, payload)
    category_stmt = select(MaterialCategory)
    if category_prefix_scope is not None and normalized_scope:
        category_stmt = category_stmt.where(MaterialCategory.prefix.in_(normalized_scope))
    all_categories = session.scalars(category_stmt).all()
    categories = {
        item.prefix: item
        for item in all_categories
        if clean_text(item.prefix)
    }
    if category_prefix_scope is not None and normalized_scope:
        parent_prefixes = {
            clean_text(prefix)
            for prefix in session.scalars(
                select(MaterialCategory.parent_prefix).where(
                    MaterialCategory.parent_prefix.in_(normalized_scope)
                )
            ).all()
            if clean_text(prefix)
        }
    else:
        parent_prefixes = {
            clean_text(item.parent_prefix)
            for item in all_categories
            if clean_text(item.parent_prefix)
        }
    payload_concepts = material_component_concepts(payload)
    payload_pin_counts = material_payload_pin_counts(payload)
    category_relations = {
        prefix: material_category_concept_relation(payload_concepts, category)
        for prefix, category in categories.items()
    }
    pin_relations = {
        prefix: material_category_pin_relation(payload_pin_counts, category)
        for prefix, category in categories.items()
    }
    rule_stmt = select(MaterialCategoryClassificationRule).where(
        MaterialCategoryClassificationRule.active == 1
    )
    if category_prefix_scope is not None and normalized_scope:
        rule_stmt = rule_stmt.where(
            MaterialCategoryClassificationRule.category_prefix.in_(normalized_scope)
        )
    rules = {
        rule.category_prefix: rule
        for rule in session.scalars(rule_stmt).all()
    }
    rule_results = {
        prefix: category_rule_score(payload, category, rules.get(prefix))
        for prefix, category in categories.items()
    }
    knowledge_by_prefix = {
        clean_text(item.get("category_prefix")): item
        for item in (knowledge_matches or [])
        if clean_text(item.get("category_prefix"))
    }
    evidence_text = " ".join(
        f"{item.get('title', '')} {item.get('snippet', '')}"
        for item in (evidence or [])
    )
    grouped: dict[str, dict[str, Any]] = {}
    for category in all_categories:
        category_relation = category_relations.get(category.prefix)
        pin_relation = pin_relations.get(category.prefix, "neutral")
        rule_result = rule_results.get(category.prefix) or {}
        knowledge_match = knowledge_by_prefix.get(category.prefix) or {}
        knowledge_score = min(40.0, float(knowledge_match.get("score") or 0) * 0.42)
        if (
            category.prefix in parent_prefixes
            or rule_result.get("conflict")
            or pin_relation == "conflict"
            or (
                category_relation != "match"
                and pin_relation != "match"
                and float(rule_result.get("score") or 0) <= 0
                and knowledge_score <= 0
            )
        ):
            continue
        category_score = material_category_semantic_score(payload, category)
        semantic_score = MATERIAL_CATEGORY_CONCEPT_MATCH_BONUS if category_relation == "match" else 0.0
        structured_score = 45.0 if pin_relation == "match" else 0.0
        rule_score = float(rule_result.get("score") or 0)
        knowledge_reasons = list(knowledge_match.get("reasons") or [])
        grouped[category.prefix] = {
            "category": category_to_dict(category),
            "score": category_score + semantic_score + structured_score + rule_score + knowledge_score,
            "local_score": 0.0,
            "category_score": category_score,
            "structured_score": structured_score,
            "rule_score": rule_score,
            "knowledge_score": knowledge_score,
            "online_score": 0.0,
            "experience_score": 0.0,
            "experience_support_count": 0,
            "support_count": 0,
            "matched_material": None,
            "reasons": list(dict.fromkeys([
                *(("分类名称语义匹配",) if category_relation == "match" else ()),
                *(("针芯数量匹配",) if pin_relation == "match" else ()),
                *(("分类名称相似",) if category_score else ()),
                *(rule_result.get("reasons") or []),
                *knowledge_reasons,
            ])),
            "knowledge_match": knowledge_match or None,
            "_category_level": category.level,
            "_matched_material": None,
        }
    for material in rows:
        category = categories.get(clean_text(material.category_prefix))
        if not category:
            continue
        category_relation = category_relations.get(category.prefix, "neutral")
        pin_relation = pin_relations.get(category.prefix, "neutral")
        rule_result = rule_results.get(category.prefix) or {}
        knowledge_match = knowledge_by_prefix.get(category.prefix) or {}
        knowledge_score = min(40.0, float(knowledge_match.get("score") or 0) * 0.42)
        if category_relation == "conflict" or pin_relation == "conflict" or rule_result.get("conflict"):
            continue
        local_score = material_category_match_score(payload, material)
        category_score = material_category_semantic_score(payload, category)
        online_score = material_online_evidence_score(evidence_text, material, category)
        semantic_score = MATERIAL_CATEGORY_CONCEPT_MATCH_BONUS if category_relation == "match" else 0.0
        structured_score = 45.0 if pin_relation == "match" else 0.0
        rule_score = float(rule_result.get("score") or 0)
        score = local_score + category_score + online_score + semantic_score + structured_score + rule_score + knowledge_score
        if score <= 0:
            continue
        if category_relation == "match" and local_score + online_score < 18:
            continue
        reasons = material_classification_reasons(payload, material, category_score, online_score)
        if category_relation == "match":
            reasons = list(dict.fromkeys(["分类名称语义匹配", *reasons]))
        if pin_relation == "match":
            reasons = list(dict.fromkeys(["针芯数量匹配", *reasons]))
        reasons = list(dict.fromkeys([*reasons, *(rule_result.get("reasons") or [])]))
        reasons = list(dict.fromkeys([*reasons, *(knowledge_match.get("reasons") or [])]))
        current = grouped.get(category.prefix)
        if current is None:
            grouped[category.prefix] = {
                "category": category_to_dict(category),
                "score": score,
                "local_score": local_score,
                "category_score": category_score,
                "structured_score": structured_score,
                "rule_score": rule_score,
                "knowledge_score": knowledge_score,
                "online_score": online_score,
                "experience_score": 0.0,
                "experience_support_count": 0,
                "support_count": 1 if score >= 18 else 0,
                "matched_material": material_to_dict(material),
                "reasons": reasons,
                "knowledge_match": knowledge_match or None,
                "_category_level": category.level,
                "_matched_material": material,
            }
            continue
        if score >= 18:
            current["support_count"] += 1
        if score > current["score"]:
            current.update({
                "score": score,
                "local_score": local_score,
                "category_score": category_score,
                "structured_score": structured_score,
                "rule_score": rule_score,
                "knowledge_score": knowledge_score,
                "online_score": online_score,
                "matched_material": material_to_dict(material),
                "reasons": reasons,
                "knowledge_match": knowledge_match or None,
                "_matched_material": material,
            })

    for match in experience_matches:
        experience = match["experience"]
        category = categories.get(clean_text(experience.category_prefix))
        if not category:
            continue
        category_relation = category_relations.get(category.prefix, "neutral")
        pin_relation = pin_relations.get(category.prefix, "neutral")
        rule_result = rule_results.get(category.prefix) or {}
        knowledge_match = knowledge_by_prefix.get(category.prefix) or {}
        knowledge_score = min(40.0, float(knowledge_match.get("score") or 0) * 0.42)
        if category_relation == "conflict" or pin_relation == "conflict" or rule_result.get("conflict"):
            continue
        experience_score = float(match["score"])
        category_score = material_category_semantic_score(payload, category)
        semantic_score = MATERIAL_CATEGORY_CONCEPT_MATCH_BONUS if category_relation == "match" else 0.0
        structured_score = 45.0 if pin_relation == "match" else 0.0
        rule_score = float(rule_result.get("score") or 0)
        learned_score = experience_score + category_score + semantic_score + structured_score + rule_score + knowledge_score
        current = grouped.get(category.prefix)
        if current is None:
            grouped[category.prefix] = {
                "category": category_to_dict(category),
                "score": learned_score,
                "local_score": 0.0,
                "category_score": category_score,
                "structured_score": structured_score,
                "rule_score": rule_score,
                "knowledge_score": knowledge_score,
                "online_score": 0.0,
                "experience_score": experience_score,
                "experience_support_count": 1,
                "support_count": 0,
                "matched_material": None,
                "matched_experience": experience_to_dict(experience),
                "reasons": list(dict.fromkeys([
                    *(("分类名称语义匹配",) if category_relation == "match" else ()),
                    *(("针芯数量匹配",) if pin_relation == "match" else ()),
                    *match["reasons"],
                    *(rule_result.get("reasons") or []),
                    *(knowledge_match.get("reasons") or []),
                ])),
                "knowledge_match": knowledge_match or None,
                "_category_level": category.level,
                "_matched_material": None,
            }
            continue
        current["score"] = max(float(current["score"]), learned_score)
        current["category_score"] = max(float(current.get("category_score", 0)), category_score)
        current["structured_score"] = max(float(current.get("structured_score", 0)), structured_score)
        current["rule_score"] = max(float(current.get("rule_score", 0)), rule_score)
        current["knowledge_score"] = max(float(current.get("knowledge_score", 0)), knowledge_score)
        current["experience_score"] = max(float(current.get("experience_score", 0)), experience_score)
        current["experience_support_count"] = int(current.get("experience_support_count", 0)) + 1
        if experience_score >= float(current.get("experience_score", 0)):
            current["matched_experience"] = experience_to_dict(experience)
        current["reasons"] = list(dict.fromkeys([
            *current.get("reasons", []),
            *match["reasons"],
            *(rule_result.get("reasons") or []),
            *(knowledge_match.get("reasons") or []),
        ]))

    for candidate in grouped.values():
        candidate["score"] = round(
            candidate["score"]
            + min(8, max(0, candidate["support_count"] - 1) * 2)
            + min(12, max(0, candidate.get("experience_support_count", 0) - 1) * 3),
            1,
        )
        candidate["local_score"] = round(candidate["local_score"], 1)
        candidate["category_score"] = round(candidate["category_score"], 1)
        candidate["structured_score"] = round(candidate.get("structured_score", 0), 1)
        candidate["rule_score"] = round(candidate.get("rule_score", 0), 1)
        candidate["knowledge_score"] = round(candidate.get("knowledge_score", 0), 1)
        candidate["online_score"] = round(candidate["online_score"], 1)
        candidate["experience_score"] = round(candidate.get("experience_score", 0), 1)
    ordered = sorted(
        grouped.values(),
        key=lambda item: (-item["score"], -item["_category_level"], item["category"]["prefix"]),
    )
    return ordered[:max(1, limit)]


def material_online_evidence_score(
    evidence_text: str,
    material: Material,
    category: MaterialCategory,
) -> float:
    evidence_key = normalize(evidence_text)
    if not evidence_key:
        return 0.0
    score = 0.0
    spec_key = normalize(material.spec)
    name_key = normalize(material.name)
    product_name_key = normalize(material.product_name)
    category_key = normalize(category.name)
    if len(spec_key) >= 3 and spec_key in evidence_key:
        score += 25
    name_evidence_score = max(
        14 if len(product_name_key) >= 4 and product_name_key in evidence_key else 0,
        14 if len(name_key) >= 2 and name_key in evidence_key else 0,
    )
    score += name_evidence_score
    if len(category_key) >= 2 and category_key in evidence_key:
        score += 8
    for brand in (material.brand, material.brand_en):
        brand_key = normalize(brand)
        if len(brand_key) >= 2 and brand_key in evidence_key:
            score += 4
            break
    return min(score, 45)


def material_classification_reasons(
    payload: MaterialSuggestRequest,
    material: Material,
    category_score: float,
    online_score: float,
) -> list[str]:
    reasons: list[str] = []
    if normalize(payload.spec) and normalize(payload.spec) == normalize(material.spec):
        reasons.append("型号精确匹配")
    elif material_spec_match_score(payload.spec, material.spec) > 0:
        reasons.append("型号相似")
    name_exact = bool(
        normalize(payload.name)
        and normalize(payload.name) == normalize(material.name)
    )
    product_name_exact = bool(
        normalize(payload.product_name)
        and normalize(payload.product_name) == normalize(material.product_name)
    )
    if name_exact or product_name_exact:
        reasons.append("品名精确匹配")
    elif max(
        text_match_score(payload.name, material.name, 1, 1, 1),
        text_match_score(payload.product_name, material.product_name, 1, 1, 1),
    ) > 0:
        reasons.append("品名相似")
    if (
        normalize(payload.brand)
        and normalize(payload.brand) == normalize(material.brand)
    ) or (
        normalize(payload.brand_en)
        and normalize(payload.brand_en) == normalize(material.brand_en)
    ):
        reasons.append("品牌一致")
    if category_score:
        reasons.append("分类名称相似")
    if online_score:
        reasons.append("联网资料支持")
    return reasons or ["历史物料特征相似"]


def material_classification_confidence(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    if not candidates:
        return {
            "level": "低",
            "percent": 0,
            "score": 0.0,
            "gap": 0.0,
            "evidence_groups": [],
            "evidence_group_count": 0,
            "message": "未找到可参考的历史物料",
        }
    score = float(candidates[0]["score"])
    second = float(candidates[1]["score"]) if len(candidates) > 1 else 0.0
    gap = max(0.0, score - second)
    reasons = set(candidates[0].get("reasons") or [])
    evidence_groups: list[str] = []
    reason_text = " ".join(reasons)
    for group, keywords in (
        ("规格型号", ("型号",)),
        ("品名", ("品名", "名称")),
        ("品牌", ("品牌",)),
        ("产品描述", ("描述",)),
        ("分类语义", ("分类名称",)),
        ("分类知识", ("分类知识",)),
        ("联网资料", ("联网",)),
    ):
        if any(keyword in reason_text for keyword in keywords):
            evidence_groups.append(group)
    if float(candidates[0].get("experience_score") or 0) > 0:
        evidence_groups.append("人工分类经验")
    corroborated = score >= 45 and gap >= 5 and len(evidence_groups) >= 3
    semantic_only = (
        "分类名称语义匹配" in reasons
        and not candidates[0].get("matched_material")
        and float(candidates[0].get("experience_score") or 0) <= 0
        and float(candidates[0].get("online_score") or 0) <= 0
    )
    if semantic_only and score >= 60:
        level = "中"
        message = "物料名称与分类名称语义明确匹配，建议人工快速核对后采用"
    elif score >= 90 and (gap >= 10 or "型号精确匹配" in reasons):
        level = "高"
        message = "历史型号/名称证据充分，可优先采用"
    elif (score >= 60 and (gap >= 5 or "型号精确匹配" in reasons)) or corroborated:
        level = "中"
        message = (
            "多个独立属性共同支持该分类，建议人工快速核对后采用"
            if corroborated and score < 60
            else "已有较明确的同类物料，建议人工快速核对后采用"
        )
    else:
        level = "低"
        message = "现有分类证据不足，建议新增分类或补充资料"
    strength_percent = min(100.0, max(0.0, score))
    separation_percent = min(100.0, max(0.0, gap) * 4.0)
    percent = round(strength_percent * 0.7 + separation_percent * 0.3)
    if semantic_only:
        percent = min(percent, 79)
    band_limits = {
        "高": (80, 99),
        "中": (60, 79),
        "低": (0, 59),
    }
    lower, upper = band_limits[level]
    percent = max(lower, min(upper, percent))
    return {
        "level": level,
        "percent": percent,
        "score": round(score, 1),
        "gap": round(gap, 1),
        "evidence_groups": evidence_groups,
        "evidence_group_count": len(evidence_groups),
        "message": message,
    }


def material_classification_selection_check(
    selected_prefix: str,
    recommended_category: dict[str, Any] | None,
    *,
    has_viable_candidates: bool = False,
) -> dict[str, str]:
    if not recommended_category:
        if has_viable_candidates:
            return {
                "status": "待确认",
                "message": "候选分类接近，系统无法唯一确定，请结合规格人工选择",
            }
        return {"status": "需新增分类", "message": "未找到可信的现有细分类型"}
    recommended_prefix = clean_text(recommended_category.get("prefix", ""))
    if not selected_prefix:
        return {"status": "未选择", "message": f"建议选择 {recommended_prefix}"}
    if selected_prefix == recommended_prefix:
        return {"status": "一致", "message": "当前分类与智能判断一致"}
    if recommended_prefix.startswith(f"{selected_prefix}."):
        return {"status": "建议细化", "message": f"建议细化到 {recommended_prefix}"}
    return {"status": "建议调整", "message": f"当前分类建议调整为 {recommended_prefix}"}


def historical_suppliers_for_material(session: Session, material_code: str, limit: int = 5) -> list[str]:
    material_code = clean_text(material_code)
    if not material_code:
        return []
    rows = session.execute(
        select(MaterialManagementDetail.supplier, func.count(MaterialManagementDetail.id))
        .where(
            MaterialManagementDetail.material_code == material_code,
            MaterialManagementDetail.supplier != "",
        )
        .group_by(MaterialManagementDetail.supplier)
        .order_by(func.count(MaterialManagementDetail.id).desc(), MaterialManagementDetail.supplier)
        .limit(limit)
    ).all()
    return [clean_text(supplier) for supplier, _ in rows if clean_text(supplier)]


def existing_material_by_code(session: Session, code: str) -> Material | None:
    code = clean_text(code)
    if not code or not is_material_code(code):
        return None
    return session.scalar(select(Material).where(Material.code == code))


def has_category_children(session: Session, category: MaterialCategory) -> bool:
    if category.child_count:
        return True
    return bool(session.scalar(
        select(func.count())
        .select_from(MaterialCategory)
        .where(MaterialCategory.parent_prefix == category.prefix)
    ))


def reserved_serials_for_category(
    reserved_serials: list[tuple[int, int]] | dict[str, list[tuple[int, int]]] | None,
    category_prefix: str,
) -> list[tuple[int, int]]:
    if not reserved_serials:
        return []
    if isinstance(reserved_serials, dict):
        return reserved_serials.get(category_prefix, [])
    return reserved_serials


def material_category_inference_from_hint(
    session: Session,
    payload: MaterialSuggestRequest,
) -> dict[str, Any] | None:
    hint = payload.classification_hint
    if hint is None:
        return None
    category = resolve_category(session, clean_text(hint.recommended_prefix))
    if not category:
        return None
    matched_material = None
    matched_code = clean_text(hint.matched_material_code)
    if matched_code:
        matched_material = session.scalar(select(Material).where(Material.code == matched_code))
    return {
        "status": "已匹配",
        "applied": False,
        "auto_apply": bool(hint.auto_apply),
        "category": category,
        "score": float(hint.score or 0),
        "confidence": {
            "level": clean_text(hint.confidence_level),
            "percent": int(hint.confidence_percent or 0),
            "score": float(hint.score or 0),
        },
        "hierarchy": {
            "complete": True,
            "recommended_prefix": category.prefix,
        },
        "decision": {
            "action": clean_text(hint.decision_action),
            "auto_apply": bool(hint.auto_apply),
            "reason": clean_text(hint.decision_reason),
        },
        "matched_material": matched_material,
        "message": f"已复用智能分类结果：{category.prefix} {category.name}",
    }


def infer_material_category(
    session: Session,
    payload: MaterialSuggestRequest,
    base_category: MaterialCategory | None,
) -> dict[str, Any] | None:
    if not any(clean_text(value) for value in (
        payload.name,
        payload.spec,
        payload.product_name,
        payload.product_desc,
        payload.product_desc_en,
        payload.brand,
    )):
        return None

    experience_matches = matching_classification_experiences(session, payload)
    knowledge_matches = retrieve_category_knowledge(
        session,
        payload,
        limit=CLASSIFICATION_KNOWLEDGE_SCOPE_LIMIT,
    )
    knowledge_scope = {
        clean_text(item.get("category_prefix"))
        for item in knowledge_matches
        if clean_text(item.get("category_prefix"))
    }
    knowledge_scope.update(
        clean_text(item.get("category_prefix"))
        for item in experience_matches
        if clean_text(item.get("category_prefix"))
    )
    knowledge_scope_ready = bool(category_knowledge_statistics(session).get("scope_ready"))
    candidates = material_classification_candidates(
        session,
        payload,
        experience_matches=experience_matches,
        category_prefix_scope=(
            knowledge_scope
            if knowledge_matches and knowledge_scope_ready
            else None
        ),
        knowledge_matches=knowledge_matches,
        limit=30,
    )
    confidence = material_classification_confidence(candidates)
    category_rows = session.scalars(select(MaterialCategory)).all()
    hierarchy = build_hierarchy_decision(candidates, category_rows)
    decision = classification_action(confidence, hierarchy, material_bilingual_conflicts(payload))
    hierarchy_prefix = clean_text(hierarchy.get("recommended_prefix"))
    if not candidates or decision["action"] == "需新增分类" or not hierarchy_prefix:
        return None

    best = next(
        (
            item
            for item in candidates
            if clean_text((item.get("category") or {}).get("prefix")) == hierarchy_prefix
        ),
        None,
    )
    if best is None:
        return None
    category = resolve_category(session, clean_text(best["category"].get("prefix")))
    if not category:
        return None
    material = best.get("_matched_material")
    reference = f"，参考物料 {material.code}" if material else ""
    message = (
        f"分类前缀未到末级类型，已使用统一智能分类规则匹配到："
        f"{category.prefix} {category.name}{reference}"
    )
    return {
        "status": "已匹配",
        "applied": False,
        "auto_apply": bool(decision.get("auto_apply")),
        "category": category,
        "score": round(float(best.get("score") or 0), 1),
        "confidence": confidence,
        "hierarchy": hierarchy,
        "decision": decision,
        "matched_material": material,
        "message": message,
    }


CLASSIFICATION_INFERENCE_UNSET = object()


def material_category_validation(
    session: Session,
    payload: MaterialSuggestRequest,
    selected_category: MaterialCategory,
    inference: dict[str, Any] | None | object = CLASSIFICATION_INFERENCE_UNSET,
) -> dict[str, Any]:
    selected_relation = material_category_concept_relation(
        material_component_concepts(payload),
        selected_category,
    )
    if selected_relation == "conflict":
        return {
            "status": "需确认",
            "message": (
                f"物料名称/英文名称与当前分类 {selected_category.prefix} "
                f"{selected_category.name} 存在语义冲突，请使用智能分类核对"
            ),
        }
    if inference is CLASSIFICATION_INFERENCE_UNSET:
        inference = infer_material_category(session, payload, None)
    if not inference:
        if selected_relation == "match":
            return {
                "status": "匹配",
                "message": "物料类型与当前分类名称语义一致",
            }
        return {
            "status": "无参考",
            "message": "未找到足够相似的历史物料，暂不判断归类合理性",
        }
    best_category = inference["category"]
    matched_material = inference["matched_material"]
    selected_prefix = selected_category.prefix
    best_prefix = best_category.prefix
    best_payload = category_to_dict(best_category)
    matched_payload = material_to_dict(matched_material) if matched_material else None
    reference = f"，参考物料 {matched_material.code}" if matched_material else ""
    if selected_prefix == best_prefix:
        return {
            "status": "匹配",
            "message": f"与统一智能分类结果一致{reference}",
            "score": inference.get("score"),
            "best_category": best_payload,
            "matched_material": matched_payload,
        }
    if best_prefix.startswith(f"{selected_prefix}."):
        return {
            "status": "需确认",
            "message": f"当前选择的是上级分类，系统判断更像属于下级细分类型 {best_prefix} {best_category.name}",
            "score": inference.get("score"),
            "best_category": best_payload,
            "matched_material": matched_payload,
        }
    if selected_prefix.startswith(f"{best_prefix}."):
        return {
            "status": "匹配",
            "message": f"当前分类属于系统识别的大类 {best_prefix}{reference}",
            "score": inference.get("score"),
            "best_category": best_payload,
            "matched_material": matched_payload,
        }
    return {
        "status": "需确认",
        "message": (
            f"输入信息更像属于 {best_prefix} {best_category.name}，"
            f"当前选择为 {selected_prefix} {selected_category.name}，请核对物料归类"
        ),
        "score": inference.get("score"),
        "best_category": best_payload,
        "matched_material": matched_payload,
    }


def material_category_match_score(payload: MaterialSuggestRequest, material: Material) -> float:
    score = 0.0
    score += material_spec_match_score(payload.spec, material.spec)
    name_score = max(
        material_name_match_score(payload.name, material.name),
        material_name_match_score(payload.product_name, material.product_name),
    )
    score += name_score
    score += max(
        text_match_score(payload.product_desc, material.product_desc, exact=8, contains=5, fuzzy=3),
        text_match_score(payload.product_desc_en, material.product_desc_en, exact=8, contains=5, fuzzy=3),
    )
    brand_match = bool(
        normalize(payload.brand)
        and normalize(payload.brand) == normalize(material.brand)
    )
    brand_en_match = bool(
        normalize(payload.brand_en)
        and normalize(payload.brand_en) == normalize(material.brand_en)
    )
    score += 10 if brand_match or brand_en_match else 0
    if name_score >= 30 and (brand_match or brand_en_match):
        score += 8
    if normalize(payload.unit) and normalize(payload.unit) == normalize(material.unit):
        score += 4
    return score


def material_spec_match_score(query: str, value: str) -> float:
    query_key = normalize(query)
    value_key = normalize(value)
    if not query_key or not value_key:
        return 0.0
    if query_key == value_key:
        return 55.0

    query_code = re.sub(r"[^a-z0-9]", "", query_key)
    value_code = re.sub(r"[^a-z0-9]", "", value_key)
    code_like = bool(
        query_code
        and value_code
        and not re.search(r"[^a-z0-9._/+-]", query_key)
        and not re.search(r"[^a-z0-9._/+-]", value_key)
        and any(character.isalpha() for character in query_code + value_code)
        and any(character.isdigit() for character in query_code + value_code)
    )
    shorter_length = min(len(query_key), len(value_key))
    longer_length = max(len(query_key), len(value_key))
    if query_key in value_key or value_key in query_key:
        if code_like and (shorter_length < 5 or shorter_length / longer_length < 0.55):
            return 0.0
        return 38.0

    matcher = SequenceMatcher(None, query_key, value_key)
    if matcher.real_quick_ratio() < 0.58 or matcher.quick_ratio() < 0.58:
        return 0.0
    ratio = matcher.ratio()
    if code_like:
        return min(10.0, ratio * 10.0) if ratio >= 0.82 else 0.0
    return ratio * 24.0 if ratio >= 0.58 else 0.0


def material_name_match_score(query: str, value: str) -> float:
    score = text_match_score(query, value, exact=45, contains=30, fuzzy=22)
    query_key = normalize(query)
    value_key = normalize(value)
    if not query_key or not value_key:
        return score
    if query_key in value_key or value_key in query_key:
        matched_length = min(len(query_key), len(value_key))
        if matched_length >= 4:
            score += min(12.0, (matched_length - 2) * 6.0)
    return score


def material_category_semantic_score(
    payload: MaterialSuggestRequest,
    category: MaterialCategory,
) -> float:
    category_name = clean_text(category.name)
    if not category_name:
        return 0.0
    direct_score = max(
        text_match_score(payload.name, category_name, exact=36, contains=28, fuzzy=28),
        text_match_score(payload.product_desc, category_name, exact=18, contains=12, fuzzy=8),
        text_match_score(payload.product_name, category_name, exact=12, contains=8, fuzzy=5),
        text_match_score(payload.product_desc_en, category_name, exact=10, contains=6, fuzzy=4),
    )
    hierarchy_names = [
        clean_text(item)
        for item in re.split(r"[_/]+", clean_text(category.full_name))
        if clean_text(item) and normalize(item) != normalize(category_name)
    ]
    generic_names = {
        "原材料",
        "电气类",
        "机械类",
        "光学类",
        "气动类",
        "工器具",
        "其它",
    }
    hierarchy_score = max(
        (
            max(
                text_match_score(payload.name, name, exact=18, contains=16, fuzzy=8),
                text_match_score(payload.product_desc, name, exact=10, contains=8, fuzzy=4),
                text_match_score(payload.product_name, name, exact=8, contains=6, fuzzy=3),
                text_match_score(payload.product_desc_en, name, exact=6, contains=4, fuzzy=2),
            )
            for name in hierarchy_names
            if name not in generic_names
        ),
        default=0.0,
    )
    return max(direct_score, hierarchy_score)


def text_match_score(query: str, value: str, exact: float, contains: float, fuzzy: float) -> float:
    query_key = normalize(query)
    value_key = normalize(value)
    if not query_key or not value_key:
        return 0.0
    if query_key == value_key:
        return exact
    if query_key in value_key or value_key in query_key:
        return contains
    matcher = SequenceMatcher(None, query_key, value_key)
    if matcher.real_quick_ratio() < 0.58 or matcher.quick_ratio() < 0.58:
        return 0.0
    ratio = matcher.ratio()
    return ratio * fuzzy if ratio >= 0.58 else 0.0


def category_inference_response(inference: dict[str, Any] | None) -> dict[str, Any]:
    if not inference:
        return {"status": "未匹配", "applied": False, "message": ""}
    category = inference.get("category")
    material = inference.get("matched_material")
    return {
        "status": inference.get("status", ""),
        "applied": bool(inference.get("applied")),
        "score": inference.get("score"),
        "confidence": inference.get("confidence") or {},
        "hierarchy": inference.get("hierarchy") or {},
        "decision": inference.get("decision") or {},
        "message": inference.get("message", ""),
        "category": category_to_dict(category) if category else None,
        "matched_material": material_to_dict(material) if material else None,
    }


def material_suggest_with_defaults(payload: MaterialSuggestRequest) -> MaterialSuggestRequest:
    updates = {
        field_name: clean_text(value)
        for field_name, value in payload.model_dump().items()
        if isinstance(value, str)
    }
    updates["material_attr"] = updates.get("material_attr", "") or DEFAULT_MATERIAL_ATTR
    updates["unit"] = updates.get("unit", "") or DEFAULT_MATERIAL_UNIT
    updates["product_desc"] = updates.get("product_desc", "") or "无"
    updates["brand"] = updates.get("brand", "") or "无"
    updates["product_desc_en"] = updates.get("product_desc_en", "") or "无"
    updates["brand_en"] = updates.get("brand_en", "") or "无"
    updates["material_status"] = updates.get("material_status", "") or "使用中"
    return payload.model_copy(update=updates)


@app.post("/api/suggest/category")
def suggest_category(payload: CategorySuggestRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    parent = resolve_category(session, payload.parent_prefix)
    if not parent:
        return {"status": "错误", "suggested_prefix": "", "warnings": ["上级分类不存在"], "duplicates": []}
    duplicates = category_duplicates(session, payload.parent_prefix, payload.name)
    warnings = []
    if payload.code_segment:
        suggested_prefix = specified_category_prefix(parent.prefix, payload.code_segment)
        suggestion_status = "可用"
        note = "使用手工指定的完整分类编码" if "." in clean_text(payload.code_segment) else "使用手工填写的分类编码段"
        if parent_prefix(suggested_prefix) != parent.prefix:
            suggestion_status = "错误"
            warnings.append("指定编码必须是所选上级分类的直接下级")
        if resolve_category(session, suggested_prefix):
            suggestion_status = "重复"
            note = "分类前缀已存在"
    else:
        child_prefixes = [item.prefix for item in session.scalars(select(MaterialCategory).where(MaterialCategory.parent_prefix == parent.prefix))]
        suggestion = next_category_code(parent.prefix, child_prefixes, peer_child_prefixes_for(session, parent.prefix))
        suggested_prefix = suggestion.code
        suggestion_status = suggestion.status
        note = suggestion.note
    full_name = f"{parent.full_name}_{payload.name}" if parent.full_name and payload.name else payload.name
    if duplicates:
        if any(item.get("duplicate_scope") == "same_parent" for item in duplicates):
            warnings.append("同一上级下已有相同或高度相似的分类名称")
        if any(item.get("duplicate_scope") == "full_name" for item in duplicates):
            warnings.append("分类全名已存在")
        if any(item.get("duplicate_scope") == "other_parent" for item in duplicates):
            warnings.append("其它父级下已有同名或相似分类，请确认不是重复建类")
    if suggestion_status == "已用完":
        warnings.append("该上级分类编码段已用完")
    if suggestion_status == "可用" and any(item.get("duplicate_scope") in {"same_parent", "full_name"} for item in duplicates):
        suggestion_status = "重复"
    elif suggestion_status == "可用" and duplicates:
        suggestion_status = "需确认"
    return {
        "status": suggestion_status,
        "suggested_prefix": suggested_prefix,
        "full_name": full_name,
        "parent": category_to_dict(parent),
        "warnings": warnings,
        "duplicates": duplicates,
        "note": note,
    }


@app.post("/api/materials")
def create_material(payload: MaterialCreateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    payload = material_suggest_with_defaults(payload)
    preview = suggest_material(payload, session)
    duplicates = preview["duplicates"]
    missing = preview["missing_fields"]
    if missing:
        raise HTTPException(status_code=400, detail={"message": "必填字段缺失", "missing_fields": missing})
    risk_assessment = preview.get("risk_assessment") or {}
    if risk_assessment.get("level") == "高风险":
        raise HTTPException(status_code=409, detail={
            "message": "新增物料属于高风险，已禁止直接写入数据库",
            "risk_assessment": risk_assessment,
            "duplicates": duplicates,
        })
    if risk_assessment.get("level") == "中风险" and not payload.force:
        raise HTTPException(status_code=409, detail={
            "message": "新增物料需要人工复核后才能写入数据库",
            "risk_assessment": risk_assessment,
            "duplicates": duplicates,
        })
    code = clean_text(payload.code) or preview["suggested_code"]
    if not code or code == USED_UP_TEXT:
        raise HTTPException(status_code=400, detail="无法生成可用物料编码")
    if session.scalar(select(Material).where(Material.code == code)):
        raise HTTPException(status_code=409, detail="物料代码已存在")
    preview_category = preview.get("category") or {}
    category_prefix = clean_text(preview_category.get("prefix") or payload.category_prefix)
    category = resolve_category(session, category_prefix)
    if not category:
        raise HTTPException(status_code=400, detail="分类前缀不存在")
    material = Material(
        code=code,
        name=payload.name,
        full_name=f"{category.full_name}_{payload.name}" if category.full_name else payload.name,
        spec=payload.spec,
        brand=payload.brand,
        product_desc=payload.product_desc,
        product_name=payload.product_name,
        brand_en=payload.brand_en,
        product_desc_en=payload.product_desc_en,
        material_attr=clean_text(payload.material_attr) or DEFAULT_MATERIAL_ATTR,
        unit=payload.unit,
        material_status=clean_text(payload.material_status) or "使用中",
        disabled_at=payload.disabled_at,
        disabled_by=payload.disabled_by,
        category_prefix=category.prefix,
        category_full_name=category.full_name,
        serial_number=serial_number(code),
        serial_width=serial_width(code),
        normalized_name=normalize(payload.name),
        normalized_spec=normalize(payload.spec),
        normalized_brand=normalize(payload.brand),
    )
    session.add(material)
    inferred_prefix = clean_text(
        ((preview.get("category_validation") or {}).get("best_category") or {}).get("prefix", "")
    )
    upsert_classification_experience(
        session,
        payload,
        category.prefix,
        inferred_prefix,
        "正式新增物料",
    )
    record_addition(
        session,
        item_type="物料代码",
        code=material.code,
        name=material.name,
        full_name=material.full_name,
        spec=material.spec,
        brand=material.brand,
        product_desc=material.product_desc,
        product_name=material.product_name,
        brand_en=material.brand_en,
        product_desc_en=material.product_desc_en,
        material_attr=material.material_attr,
        unit=material.unit,
        material_status=material.material_status,
        category_prefix=category.prefix,
        source_method=payload.source_method,
        note=material.category_full_name,
    )
    session.commit()
    sync_drawing_material_links(session, material_codes=[material.code], linked_by=payload.source_method or "物料主数据同步")
    session.commit()
    recompute_material_review_statuses(session)
    recompute_category_rules(session)
    rebuild_category_knowledge_cards(session, [category.prefix])
    session.commit()
    return material_to_dict(material)


@app.put("/api/materials/{code:path}")
def update_material(code: str, payload: MaterialUpdateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    material = session.scalar(select(Material).where(Material.code == clean_text(code)))
    if not material:
        raise HTTPException(status_code=404, detail="物料代码不存在")
    before = material_to_dict(material)
    new_code = clean_text(payload.new_code) or material.code
    if new_code != material.code and session.scalar(select(Material).where(Material.code == new_code)):
        raise HTTPException(status_code=409, detail="新物料代码已存在")
    category_prefix = clean_text(payload.category_prefix) or material.category_prefix
    if parent_prefix(new_code) != category_prefix:
        raise HTTPException(status_code=400, detail="物料代码必须归属于所选分类前缀")
    category = resolve_category(session, category_prefix)
    if not category:
        raise HTTPException(status_code=400, detail="分类前缀不存在")
    check_payload = material_suggest_with_defaults(MaterialSuggestRequest(
        category_prefix=category_prefix,
        name=payload.name,
        spec=payload.spec,
        brand=payload.brand,
        product_desc=payload.product_desc,
        product_name=payload.product_name,
        brand_en=payload.brand_en,
        product_desc_en=payload.product_desc_en,
        material_attr=payload.material_attr,
        unit=payload.unit,
        material_status=payload.material_status or material.material_status,
        disabled_at=payload.disabled_at,
        disabled_by=payload.disabled_by,
    ))
    missing = missing_material_fields(check_payload)
    if missing:
        raise HTTPException(status_code=400, detail={"message": "必填字段缺失", "missing_fields": missing})
    duplicates = material_duplicates(session, check_payload)
    identity_duplicates = [
        row for row in duplicates["identity"]
        if row["code"] not in {material.code, new_code}
    ]
    if identity_duplicates and not payload.force:
        raise HTTPException(status_code=409, detail={"message": "物料可能重复", "duplicates": identity_duplicates})

    material.code = new_code
    material.name = clean_text(payload.name)
    material.full_name = f"{category.full_name}_{material.name}" if category.full_name else material.name
    material.spec = clean_text(payload.spec)
    material.brand = clean_text(payload.brand)
    material.product_desc = clean_text(payload.product_desc)
    material.product_name = clean_text(payload.product_name)
    material.brand_en = clean_text(payload.brand_en)
    material.product_desc_en = clean_text(payload.product_desc_en)
    material.material_attr = clean_text(payload.material_attr) or DEFAULT_MATERIAL_ATTR
    material.unit = clean_text(payload.unit)
    material.material_status = clean_text(payload.material_status) or material.material_status or "使用中"
    material.disabled_at = clean_text(payload.disabled_at)
    material.disabled_by = clean_text(payload.disabled_by)
    material.review_status = clean_text(payload.review_status) or material.review_status
    material.review_note = clean_text(payload.review_note)
    material.category_prefix = category.prefix
    material.category_full_name = category.full_name
    material.serial_number = serial_number(new_code)
    material.serial_width = serial_width(new_code)
    material.normalized_name = normalize(material.name)
    material.normalized_spec = normalize(material.spec)
    material.normalized_brand = normalize(material.brand)
    after = material_to_dict(material)
    upsert_classification_experience(
        session,
        check_payload,
        category.prefix,
        clean_text(before.get("category_prefix", "")),
        "正式修改物料",
    )
    record_modification(
        session,
        item_type="物料代码",
        original_code=before["code"],
        before=before,
        after=after,
        source_method=payload.source_method,
        note=payload.note,
    )
    session.commit()
    sync_drawing_material_links(session, material_codes=[new_code], linked_by=payload.source_method or "物料主数据同步")
    session.commit()
    recompute_material_review_statuses(session)
    recompute_category_rules(session)
    rebuild_category_knowledge_cards(
        session,
        {
            clean_text(before.get("category_prefix", "")),
            category.prefix,
        },
    )
    session.commit()
    refreshed = session.scalar(select(Material).where(Material.code == new_code))
    return material_to_dict(refreshed or material)


@app.post("/api/categories")
def create_category(
    payload: CategoryCreateRequest,
    session: Session = Depends(get_session),
    background_tasks: BackgroundTasks = None,
) -> dict[str, Any]:
    preview = suggest_category(payload, session)
    if preview["status"] == "错误":
        raise HTTPException(status_code=400, detail={"message": "分类编码无效", "warnings": preview["warnings"]})
    if category_duplicate_blockers(preview["duplicates"]):
        raise HTTPException(status_code=409, detail={"message": "分类重复或高度相似，已禁止新增", "duplicates": preview["duplicates"]})
    if preview["duplicates"] and not payload.force:
        raise HTTPException(status_code=409, detail={"message": "分类可能重复", "duplicates": preview["duplicates"]})
    prefix = preview["suggested_prefix"]
    if not prefix or prefix == USED_UP_TEXT:
        raise HTTPException(status_code=400, detail="无法生成可用分类编码")
    if resolve_category(session, prefix):
        raise HTTPException(status_code=409, detail="分类前缀已存在")
    category = MaterialCategory(
        prefix=prefix,
        name=payload.name,
        full_name=preview["full_name"],
        parent_prefix=payload.parent_prefix,
        level=len(code_parts(prefix)),
        source="平台新增",
    )
    session.add(category)
    record_addition(
        session,
        item_type="物料类型",
        code=category.prefix,
        name=category.name,
        full_name=category.full_name,
        parent_prefix=payload.parent_prefix,
        source_method=payload.source_method,
        note=category.full_name,
    )
    session.commit()
    recompute_category_rules(session)
    rebuild_category_knowledge_cards(session, [payload.parent_prefix, category.prefix])
    session.commit()
    if background_tasks is not None:
        background_tasks.add_task(
            enrich_classification_knowledge_in_background,
            [category.prefix],
        )
    return category_to_dict(category)


@app.put("/api/categories/{prefix:path}")
def update_category(
    prefix: str,
    payload: CategoryUpdateRequest,
    session: Session = Depends(get_session),
    background_tasks: BackgroundTasks = None,
) -> dict[str, Any]:
    category = resolve_category(session, prefix)
    if not category:
        raise HTTPException(status_code=404, detail="分类不存在")
    before = category_to_dict(category)
    name = clean_text(payload.name)
    if not name:
        raise HTTPException(status_code=400, detail="分类名称不能为空")
    category.name = name
    if clean_text(payload.full_name):
        category.full_name = clean_text(payload.full_name)
    else:
        parent = resolve_category(session, category.parent_prefix or "")
        category.full_name = f"{parent.full_name}_{name}" if parent and parent.full_name else name
    refresh_category_names(session, category.prefix)
    after = category_to_dict(category)
    record_modification(
        session,
        item_type="物料类型",
        original_code=before["prefix"],
        before=before,
        after=after,
        source_method=payload.source_method,
        note=payload.note,
    )
    session.commit()
    recompute_category_rules(session)
    affected_prefixes = session.scalars(
        select(MaterialCategory.prefix).where(
            or_(
                MaterialCategory.prefix == category.prefix,
                MaterialCategory.prefix.like(f"{category.prefix}.%"),
            )
        )
    ).all()
    rebuild_category_knowledge_cards(session, affected_prefixes)
    session.commit()
    if background_tasks is not None:
        background_tasks.add_task(
            enrich_classification_knowledge_in_background,
            [category.prefix],
        )
    refreshed = resolve_category(session, category.prefix)
    return category_to_dict(refreshed or category)


def batch_result(results: list[dict[str, Any]]) -> dict[str, Any]:
    success = sum(1 for row in results if row["ok"])
    return {
        "success": success,
        "failed": len(results) - success,
        "total": len(results),
        "results": results,
    }


def read_batch_workbook(content: bytes) -> tuple[list[CategoryCreateRequest], list[MaterialCreateRequest]]:
    workbook = load_workbook(BytesIO(content), data_only=True)
    categories: list[CategoryCreateRequest] = []
    materials: list[MaterialCreateRequest] = []
    if "新增物料类型" in workbook.sheetnames:
        sheet = workbook["新增物料类型"]
        for row in sheet_to_dicts(sheet):
            if not row.get("上级分类前缀") and not row.get("分类名称"):
                continue
            categories.append(
                CategoryCreateRequest(
                    parent_prefix=row.get("上级分类前缀", ""),
                    name=row.get("分类名称", ""),
                    code_segment=row.get("指定编码", "") or row.get("指定编码段", ""),
                    force=True,
                )
            )
    if "新增物料代码" in workbook.sheetnames:
        sheet = workbook["新增物料代码"]
        for row in sheet_to_dicts(sheet):
            if not row.get("分类前缀") and not row.get("物料名称"):
                continue
            materials.append(
                MaterialCreateRequest(
                    category_prefix=row.get("分类前缀", ""),
                    code=row.get("指定物料代码", ""),
                    name=row.get("物料名称", ""),
                    spec=row.get("规格型号", ""),
                    brand=row.get("商品品牌", ""),
                    product_desc=row.get("产品描述", ""),
                    product_name=row.get("Product name", ""),
                    brand_en=row.get("Brand", ""),
                    product_desc_en=row.get("Product description", ""),
                    material_attr=row.get("物料属性", ""),
                    unit=row.get("计量单位", ""),
                    material_status=row.get("物料状态", "") or "使用中",
                    disabled_at=row.get("禁用时间", ""),
                    disabled_by=row.get("禁用人", ""),
                    force=True,
                )
            )
    if not categories and not materials:
        raise ValueError("未在模板中读取到可导入的数据")
    return categories, materials


def sheet_to_dicts(sheet) -> list[dict[str, str]]:
    header_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    headers = [clean_text(value) for value in header_row]
    rows = []
    for values in sheet.iter_rows(min_row=2, values_only=True):
        row = {
            header: clean_text(value)
            for header, value in zip(headers, values)
            if header
        }
        if any(row.values()):
            rows.append(row)
    return rows


CODEX_TRANSFER_EXTENSIONS = {".xlsx", ".xlsm", ".xls", ".et", ".csv"}
CODEX_TRANSFER_MAX_UPLOAD_BYTES = 256 * 1024 * 1024


def safe_codex_transfer_upload_name(filename: str) -> str:
    name = Path(clean_text(filename).replace("\\", "/")).name
    if not name:
        raise HTTPException(status_code=400, detail="文件名不能为空")
    if Path(name).suffix.lower() not in CODEX_TRANSFER_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持Excel、WPS或CSV表格文件")
    return name


def store_codex_transfer_upload(filename: str, content: bytes) -> Path:
    safe_name = safe_codex_transfer_upload_name(filename)
    if not content:
        raise HTTPException(status_code=400, detail=f"文件为空：{safe_name}")
    if len(content) > CODEX_TRANSFER_MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"文件超过256MB：{safe_name}")
    CODEX_TRANSFER_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    source = Path(safe_name)
    safe_stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", source.stem).strip("._") or "upload"
    digest = hashlib.sha1(content).hexdigest()[:10]
    stored = CODEX_TRANSFER_UPLOAD_DIR / f"{datetime.now():%Y%m%d%H%M%S}_{time.time_ns()}_{safe_stem}_{digest}{source.suffix.lower()}"
    stored.write_bytes(content)
    return stored


def is_managed_codex_transfer_upload(path: Path) -> bool:
    try:
        path.resolve().relative_to(CODEX_TRANSFER_UPLOAD_DIR.resolve())
        return True
    except (OSError, ValueError):
        return False


def load_codex_transfer_registry() -> list[dict[str, Any]]:
    if not CODEX_TRANSFER_REGISTRY_PATH.exists():
        return []
    try:
        data = json.loads(CODEX_TRANSFER_REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    items = refresh_codex_transfer_registry_items([item for item in data if isinstance(item, dict)])
    for item in items:
        modules = codex_transfer_modules(item)
        if "material_progress" in modules:
            item["modules"] = [module for module in modules if module != "material_progress"]
    return items


def refresh_codex_transfer_registry_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    changed = False
    for item in items:
        path = Path(clean_text(item.get("converted_path", "")))
        if not path.exists() or item.get("detect_version") == CODEX_TRANSFER_DETECT_VERSION:
            continue
        try:
            summary = summarize_codex_transfer_workbook(path)
        except Exception:
            continue
        item["sheets"] = summary["sheets"]
        item["row_count"] = summary["row_count"]
        item["modules"] = summary["modules"]
        item["detect_version"] = CODEX_TRANSFER_DETECT_VERSION
        changed = True
    if changed:
        save_codex_transfer_registry(items)
    return items


def save_codex_transfer_registry(items: list[dict[str, Any]]) -> None:
    CODEX_TRANSFER_DIR.mkdir(parents=True, exist_ok=True)
    CODEX_TRANSFER_REGISTRY_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def codex_transfer_source_files(source: Path, recursive: bool = True) -> list[Path]:
    if source.is_file():
        return [source] if source.suffix.lower() in CODEX_TRANSFER_EXTENSIONS else []
    iterator = source.rglob("*") if recursive else source.glob("*")
    return sorted(path for path in iterator if path.is_file() and path.suffix.lower() in CODEX_TRANSFER_EXTENSIONS)


def create_codex_transfer_file(source: Path, display_name: str = "", source_mode: str = "path") -> dict[str, Any]:
    source = source.resolve()
    CODEX_TRANSFER_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(f"{source}|{source.stat().st_mtime_ns}|{source.stat().st_size}".encode("utf-8", "ignore")).hexdigest()[:10]
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    transfer_id = f"{stamp}_{digest}"
    source_name = safe_codex_transfer_upload_name(display_name) if clean_text(display_name) else source.name
    safe_name = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", Path(source_name).stem).strip("._") or "codex_transfer"
    converted_path = CODEX_TRANSFER_DIR / f"{safe_name}_{digest}.xlsx"
    convert_codex_transfer_to_xlsx(source, converted_path)
    summary = summarize_codex_transfer_workbook(converted_path)
    return {
        "id": transfer_id,
        "name": source_name,
        "source_name": source_name,
        "source_path": str(source),
        "source_mode": clean_text(source_mode) or "path",
        "source_mtime_ns": source.stat().st_mtime_ns,
        "converted_path": str(converted_path),
        "size": source.stat().st_size,
        "converted_size": converted_path.stat().st_size,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "sheets": summary["sheets"],
        "row_count": summary["row_count"],
        "modules": summary["modules"],
        "detect_version": CODEX_TRANSFER_DETECT_VERSION,
    }


def refresh_codex_transfer_file(item: dict[str, Any]) -> dict[str, Any]:
    source = Path(clean_text(item.get("source_path", ""))).expanduser()
    if not source.exists() or not source.is_file():
        raise HTTPException(status_code=404, detail="原始来源文件不存在，无法刷新")
    source = source.resolve()
    converted_path = Path(clean_text(item.get("converted_path", "")))
    if not converted_path.name:
        digest = hashlib.sha1(f"{source}|{source.stat().st_mtime_ns}|{source.stat().st_size}".encode("utf-8", "ignore")).hexdigest()[:10]
        safe_name = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", source.stem).strip("._") or "codex_transfer"
        converted_path = CODEX_TRANSFER_DIR / f"{safe_name}_{digest}.xlsx"
    converted_path.parent.mkdir(parents=True, exist_ok=True)
    convert_codex_transfer_to_xlsx(source, converted_path)
    summary = summarize_codex_transfer_workbook(converted_path)
    source_name = clean_text(item.get("source_name") or item.get("name")) or source.name
    item.update(
        {
            "name": source_name,
            "source_name": source_name,
            "source_path": str(source),
            "source_mode": clean_text(item.get("source_mode")) or "path",
            "source_mtime_ns": source.stat().st_mtime_ns,
            "converted_path": str(converted_path),
            "size": source.stat().st_size,
            "converted_size": converted_path.stat().st_size,
            "refreshed_at": datetime.now().isoformat(timespec="seconds"),
            "sheets": summary["sheets"],
            "row_count": summary["row_count"],
            "modules": summary["modules"],
            "detect_version": CODEX_TRANSFER_DETECT_VERSION,
        }
    )
    return item


def convert_codex_transfer_to_xlsx(source: Path, target: Path) -> None:
    content = source.read_bytes()
    suffix = source.suffix.lower()
    if suffix == ".csv":
        workbook = workbook_from_csv(content)
    elif content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        try:
            workbook = workbook_from_openpyxl(content)
        except Exception:
            try:
                workbook = workbook_from_xlsx_xml(content)
            except Exception:
                workbook = approved_workbook_reader(source)
    elif content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") or suffix in {".xls", ".et"}:
        workbook = workbook_from_xlrd(content)
        if workbook_contains_replacement_characters(workbook):
            workbook = approved_workbook_reader(source)
    else:
        try:
            workbook = workbook_from_openpyxl(content)
        except Exception:
            workbook = workbook_from_xlrd(content)
    # Write to a sibling temporary file, then replace the bound transfer only
    # after Excel has produced a complete workbook. This prevents a locked or
    # interrupted refresh from leaving a partial XLSX that breaks startup.
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_target = target.with_name(f".{target.name}.tmp")
    temporary_target.unlink(missing_ok=True)
    try:
        workbook.save(temporary_target)
        try:
            os.replace(temporary_target, target)
        except PermissionError as exc:
            raise RuntimeError(f"中转文件被占用，已保留原文件：{target}") from exc
    finally:
        temporary_target.unlink(missing_ok=True)


def workbook_contains_replacement_characters(workbook: Workbook) -> bool:
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 1, 20), values_only=True):
            if any("\ufffd" in value for value in row if isinstance(value, str)):
                return True
    return False


def approved_workbook_reader(source: Path) -> Workbook:
    """Deployment-local adapter boundary for non-standard workbook formats."""
    raise ValueError(f"本地兼容读取适配器未配置，请提供标准 .xlsx/.xls 工作簿：{Path(source).name}")


def empty_workbook() -> Workbook:
    workbook = Workbook()
    workbook.remove(workbook.active)
    return workbook


def xlsx_xml_column_index(reference: str) -> int:
    letters = "".join(char for char in reference if char.isalpha()).upper()
    index = 0
    for char in letters:
        index = index * 26 + ord(char) - ord("A") + 1
    return max(index - 1, 0)


def xlsx_xml_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return "".join(element.itertext())


def workbook_from_xlsx_xml(content: bytes) -> Workbook:
    """Read XLSX cell values without loading its style table.

    WPS can emit style records that are valid enough for Excel but not accepted
    by the installed openpyxl version. Transfer files only need cell values, so
    parsing the worksheet XML keeps this path independent from those styles.
    """
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    relationships_namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    relation_key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

    def tag(name: str) -> str:
        return f"{{{namespace}}}{name}"

    with zipfile.ZipFile(BytesIO(content)) as archive:
        workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        relationships = {
            relation.attrib.get("Id", ""): relation.attrib.get("Target", "")
            for relation in relationships_root.findall(f"{{{relationships_namespace}}}Relationship")
        }
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            shared_strings = [xlsx_xml_text(item) for item in shared_root.findall(tag("si"))]

        workbook = empty_workbook()
        sheets_node = workbook_root.find(tag("sheets"))
        for sheet_info in sheets_node if sheets_node is not None else ():
            relation_id = sheet_info.attrib.get(relation_key, "")
            target = relationships.get(relation_id, "")
            if not target:
                continue
            worksheet_path = target.lstrip("/")
            if not worksheet_path.startswith("xl/"):
                worksheet_path = posixpath.normpath(posixpath.join("xl", worksheet_path))
            if worksheet_path not in archive.namelist():
                continue
            sheet_root = ET.fromstring(archive.read(worksheet_path))
            output = workbook.create_sheet(safe_sheet_title(sheet_info.attrib.get("name", ""), workbook.sheetnames))
            sheet_data = sheet_root.find(tag("sheetData"))
            parsed_rows: dict[int, dict[int, Any]] = {}
            max_column = 0
            if sheet_data is not None:
                for row in sheet_data.findall(tag("row")):
                    row_index = int(row.attrib.get("r") or (max(parsed_rows, default=0) + 1))
                    cells: dict[int, Any] = {}
                    for cell in row.findall(tag("c")):
                        column_index = xlsx_xml_column_index(cell.attrib.get("r", ""))
                        cell_type = cell.attrib.get("t", "")
                        value_node = cell.find(tag("v"))
                        inline_node = cell.find(tag("is"))
                        if cell_type == "inlineStr":
                            value: Any = xlsx_xml_text(inline_node)
                        elif value_node is None:
                            value = ""
                        else:
                            raw_value = value_node.text or ""
                            if cell_type == "s":
                                try:
                                    value = shared_strings[int(raw_value)]
                                except (IndexError, ValueError):
                                    value = ""
                            elif cell_type == "b":
                                value = raw_value == "1"
                            elif cell_type == "str":
                                value = raw_value
                            else:
                                try:
                                    number = float(raw_value)
                                    value = int(number) if number.is_integer() else number
                                except ValueError:
                                    value = raw_value
                        cells[column_index] = excel_safe_value(value)
                        max_column = max(max_column, column_index)
                    parsed_rows[row_index] = cells
            for row_index in range(1, max(parsed_rows, default=0) + 1):
                cells = parsed_rows.get(row_index, {})
                output.append([cells.get(column_index, "") for column_index in range(max_column + 1)])
            autofit_sheet(output)
        if not workbook.worksheets:
            raise ValueError("XLSX XML读取未发现工作表")
        return workbook


def workbook_from_openpyxl(content: bytes) -> Workbook:
    source = load_workbook(BytesIO(content), data_only=True)
    workbook = empty_workbook()
    for sheet in source.worksheets:
        out = workbook.create_sheet(safe_sheet_title(sheet.title, workbook.sheetnames))
        for row in sheet.iter_rows(values_only=True):
            out.append([excel_safe_value(value) for value in row])
        autofit_sheet(out)
    return workbook


def kingdee_export_header_caption(header: Any, captions: dict[str, str]) -> str:
    source_header = clean_text(header)
    for field_name in sorted(captions, key=len, reverse=True):
        if source_header == field_name:
            return captions[field_name]
        if source_header.startswith(f"{field_name}_"):
            return f"{captions[field_name]}{source_header[len(field_name):]}"
    return source_header


def workbook_from_xlrd(content: bytes) -> Workbook:
    import xlrd

    source = xlrd.open_workbook(file_contents=content)
    caption_maps: dict[str, dict[str, str]] = {}
    if "t_Schema" in source.sheet_names():
        schema = source.sheet_by_name("t_Schema")
        schema_headers = {
            clean_text(schema.cell_value(0, column)): column
            for column in range(schema.ncols)
            if clean_text(schema.cell_value(0, column))
        }
        required = {"FType", "FFieldName", "FCaption", "FPage"}
        if required.issubset(schema_headers):
            for row_index in range(1, schema.nrows):
                if clean_text(schema.cell_value(row_index, schema_headers["FType"])) != "FieldInfo":
                    continue
                field_name = clean_text(schema.cell_value(row_index, schema_headers["FFieldName"]))
                caption = clean_text(schema.cell_value(row_index, schema_headers["FCaption"]))
                page_value = schema.cell_value(row_index, schema_headers["FPage"])
                try:
                    page_name = f"Page{int(float(page_value))}"
                except (TypeError, ValueError):
                    continue
                if field_name and caption:
                    caption_maps.setdefault(page_name, {})[field_name] = caption
    workbook = empty_workbook()
    for sheet in source.sheets():
        out = workbook.create_sheet(safe_sheet_title(sheet.name, workbook.sheetnames))
        for row_index in range(sheet.nrows):
            values = [excel_safe_value(sheet.cell_value(row_index, col_index)) for col_index in range(sheet.ncols)]
            if row_index == 0 and sheet.name in caption_maps:
                values = [kingdee_export_header_caption(value, caption_maps[sheet.name]) for value in values]
            out.append(values)
        autofit_sheet(out)
    return workbook


def workbook_from_csv(content: bytes) -> Workbook:
    text = decode_csv_content(content)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "CSV中转"
    for row in csv.reader(text.splitlines()):
        sheet.append([excel_safe_value(value) for value in row])
    autofit_sheet(sheet)
    return workbook


def decode_csv_content(content: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="ignore")


def safe_sheet_title(title: str, existing: list[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", "_", clean_text(title))[:31] or "Sheet"
    candidate = base
    index = 2
    while candidate in existing:
        suffix = f"_{index}"
        candidate = f"{base[:31 - len(suffix)]}{suffix}"
        index += 1
    return candidate


def excel_safe_value(value: Any) -> Any:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def summarize_codex_transfer_workbook(path: Path) -> dict[str, Any]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = []
        all_headers: list[str] = []
        row_count = 0
        sheet_names = list(workbook.sheetnames)
        for sheet in workbook.worksheets:
            headers = [clean_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())]
            scan_headers = [
                clean_text(value)
                for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 1, 10), values_only=True)
                for value in row
                if clean_text(value)
            ]
            data_rows = max((sheet.max_row or 1) - 1, 0)
            row_count += data_rows
            all_headers.extend(scan_headers)
            sheets.append({"name": sheet.title, "rows": data_rows, "columns": sheet.max_column or 0, "headers": headers[:20]})
        return {"sheets": sheets, "row_count": row_count, "modules": detect_codex_transfer_modules(sheet_names, all_headers)}
    finally:
        workbook.close()


def detect_codex_transfer_modules(sheet_names: list[str], headers: list[str]) -> list[str]:
    normalized_headers = {normalize_bom_header(header) for header in headers if clean_text(header)}
    raw_headers = {clean_text(header) for header in headers if clean_text(header)}
    material_headers = {
        re.sub(r"_(?:FName|FNumber|FGroupName)$", "", header, flags=re.I)
        for header in raw_headers
    }
    if "物料全名" in raw_headers:
        material_headers.add("全名")
    modules: set[str] = set()
    production_headers = {
        "编号", "单据状态", "物料长代码", "物料名称", "规格型号", "单位",
        "计划生产数量", "计划开工日期", "计划完工日期", "BOM编号",
    }
    if production_headers.issubset(raw_headers):
        modules.add("production_order")
    if {"生产投料单号", "生产/委外订单号", "子项物料长代码", "应发数量", "已领数量", "未领数量"}.issubset(raw_headers):
        modules.add("production_issue")
    if {"代码", "名称", "全名", "规格型号"} <= material_headers or {"代码", "名称", "规格型号", "物料属性"} <= material_headers:
        modules.add("material_source")
    if (
        {"Page1", "t_Schema"}.issubset(set(sheet_names))
        and {"代码", "名称", "备注"}.issubset(raw_headers)
        and "规格型号" not in raw_headers
    ):
        modules.add("material_brand")
    if {"分类前缀", "物料名称", "规格型号"}.issubset(raw_headers):
        modules.add("material_suggest")
    if {"新增物料代码", "新增物料类型"} & set(sheet_names):
        modules.add("material_batch")
    if "请购单" in set(sheet_names):
        modules.add("purchase_requisition")
    if (
        "项目" in set(sheet_names)
        and {"代码", "名称", "项目代码", "立项时间", "结项时间"}.issubset(raw_headers)
    ):
        modules.add("project_master")
    management_sheets = {"物料请购", "MRP", "在途", "待入库", "库存"}
    management_headers = {
        "库存", "MOQ", "安全库存", "已请购", "在途", "待入库", "已分配",
        "物料长代码", "入库数量", "入库关联数量", "常用单位数量", "基本单位数量",
        "现有物料号", "采购申请单序时簿", "消耗途径", "Part Number", "Material Code",
        "库存数量", "金额", "0-180天数量", "181-360天数量", "361-540天数量", ">540天数量", ">540天金额",
    }
    if not {"production_order", "production_issue"}.intersection(modules) and (
        ("物料代码" in raw_headers and ({"库存", "MOQ", "安全库存", "已请购", "在途", "待入库", "已分配"} & raw_headers))
        or bool(management_sheets & set(sheet_names))
        or ("物料长代码" in raw_headers and ({"数量", "入库数量", "入库关联数量", "在途数量", "待入库数量"} & raw_headers))
        or bool(management_headers & raw_headers)
    ):
        modules.add("material_management")
    bom_parent_aliases = {
        "BOM编码", "BOM编号", "BOM Code", "父项物料代码", "父件编码", "父项编码", "母件编码", "父物料号",
        "父项物料名称", "父件名称",
    }
    bom_child_aliases = {
        "子项物料代码", "子件编码", "子项编码", "子物料号", "子项物料名称", "子件名称",
    }
    normalized_bom_parent = {normalize_bom_header(alias) for alias in bom_parent_aliases}
    normalized_bom_child = {normalize_bom_header(alias) for alias in bom_child_aliases}
    kingdee_markers = any(value.startswith("[P]") for value in raw_headers) and any(value.startswith("[D]") for value in raw_headers)
    finished_multilevel = {"层级", "物料代码", "单层用量"}.issubset(raw_headers)
    module_comprehensive = "综合BOM" in set(sheet_names) and {"物料代码", "综合用量"}.issubset(raw_headers)
    if (
        ((normalized_headers & normalized_bom_parent) and (normalized_headers & normalized_bom_child))
        or kingdee_markers
        or finished_multilevel
        or module_comprehensive
    ):
        modules.add("bom")
    return sorted(modules)


@app.get("/api/bom/versions")
def list_bom_versions(
    structure_code: str = "",
    include_history: bool = True,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Return BOM versions without changing which version is current."""
    stmt = select(BomHeader)
    if clean_text(structure_code):
        stmt = stmt.where(BomHeader.structure_code == clean_text(structure_code))
    if not include_history:
        stmt = stmt.where(BomHeader.is_current.is_(True))
    rows = session.scalars(stmt.order_by(BomHeader.structure_code, BomHeader.id.desc())).all()
    return {"rows": [bom_header_to_dict(session, row) for row in rows], "total": len(rows)}


@app.post("/api/bom/versions/{header_id}/clone")
def clone_bom_version_api(
    header_id: int,
    payload: BomVersionRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        header = session.get(BomHeader, header_id)
        new_header = clone_bom_version(
            session,
            header,
            operator=payload.operator,
            reason=payload.reason,
            effective_from=payload.effective_from,
        )
        session.commit()
        return bom_header_to_dict(session, new_header)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/bom/kingdee-export")
def export_kingdee_bom_endpoint(
    payload: BomApprovedExportRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Export selected approved BOMs using the live Kingdee workbook template."""
    try:
        return export_approved_boms(session, payload.header_ids)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def codex_transfer_item(transfer_id: str, module: str = "") -> dict[str, Any]:
    item = next((row for row in load_codex_transfer_registry() if row.get("id") == transfer_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="中转文件不存在")
    if module and module not in codex_transfer_modules(item):
        raise HTTPException(status_code=400, detail="该中转文件不适用于当前模块")
    path = Path(item.get("converted_path", ""))
    if not path.exists():
        raise HTTPException(status_code=404, detail="中转文件已丢失，请重新生成")
    return item


def read_material_suggest_import_items(content: bytes) -> tuple[str, list[MaterialSuggestRequest]]:
    if not content:
        raise ValueError("导入文件为空，请重新选择文件")
    stripped = content.lstrip()
    if stripped[:1] == b"<":
        raise ValueError("导入文件看起来是网页/HTML，不是标准 Excel 工作簿；请用模板另存为 .xlsx 后再导入")
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return read_material_suggest_xlsx_items(content)
    if content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return read_material_suggest_xls_items(content)
    try:
        return read_material_suggest_xlsx_items(content)
    except ValueError:
        try:
            return read_material_suggest_xls_items(content)
        except ValueError as exc:
            raise ValueError("导入文件无法读取，请确认文件未加密、未损坏，并另存为标准 .xlsx 后再导入") from exc


def read_material_suggest_codex_staging() -> tuple[str, list[MaterialSuggestRequest]]:
    if not CODEX_MATERIAL_SUGGEST_STAGING_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="未找到中转数据，请先导入标准格式工作簿",
        )
    try:
        payload = json.loads(CODEX_MATERIAL_SUGGEST_STAGING_PATH.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Codex中转数据无法读取，请重新生成") from exc
    source_name = CODEX_MATERIAL_SUGGEST_STAGING_PATH.name
    if isinstance(payload, dict):
        source_name = clean_text(payload.get("source_file") or payload.get("filename")) or source_name
        rows = payload.get("items") or payload.get("rows") or []
    elif isinstance(payload, list):
        rows = payload
    else:
        raise HTTPException(status_code=400, detail="Codex中转数据格式不正确")
    if not isinstance(rows, list):
        raise HTTPException(status_code=400, detail="Codex中转数据中的 items 必须是列表")
    normalized_rows = [row for row in rows if isinstance(row, dict)]
    items = material_suggest_rows_from_dicts(normalized_rows)
    return source_name, items


def read_material_suggest_xlsx_items(content: bytes) -> tuple[str, list[MaterialSuggestRequest]]:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError("导入文件不是可读取的 .xlsx/.xlsm 工作簿") from exc
    sheet = pick_openpyxl_material_suggest_sheet(workbook)
    return sheet.title, material_suggest_rows_from_sheet(sheet)


def pick_openpyxl_material_suggest_sheet(workbook):
    if "批量编码建议" in workbook.sheetnames:
        return workbook["批量编码建议"]
    if "新增物料代码" in workbook.sheetnames:
        return workbook["新增物料代码"]
    return workbook.active


def read_material_suggest_xls_items(content: bytes) -> tuple[str, list[MaterialSuggestRequest]]:
    try:
        import xlrd
        workbook = xlrd.open_workbook(file_contents=content)
    except Exception as exc:
        raise ValueError("导入文件不是可读取的老版 .xls 工作簿") from exc
    sheet_names = workbook.sheet_names()
    if not sheet_names:
        raise ValueError("导入文件没有可读取的工作表")
    if "批量编码建议" in sheet_names:
        sheet = workbook.sheet_by_name("批量编码建议")
    elif "新增物料代码" in sheet_names:
        sheet = workbook.sheet_by_name("新增物料代码")
    else:
        sheet = workbook.sheet_by_index(0)
    return sheet.name, material_suggest_rows_from_xls_sheet(sheet)


def material_suggest_rows_from_xls_sheet(sheet) -> list[MaterialSuggestRequest]:
    if sheet.nrows < 1:
        return []
    headers = [clean_text(sheet.cell_value(0, col)) for col in range(sheet.ncols)]
    rows = []
    for row_index in range(1, sheet.nrows):
        row = {
            header: clean_text(sheet.cell_value(row_index, col))
            for col, header in enumerate(headers)
            if header
        }
        if any(row.values()):
            rows.append(row)
    return material_suggest_rows_from_dicts(rows)


def material_suggest_rows_from_sheet(sheet) -> list[MaterialSuggestRequest]:
    return material_suggest_rows_from_dicts(sheet_to_dicts(sheet))


def material_suggest_rows_from_dicts(rows: list[dict[str, str]]) -> list[MaterialSuggestRequest]:
    items: list[MaterialSuggestRequest] = []
    for row in rows:
        purchase_flag_header = next((
            header
            for header in row
            if re.sub(r"\s+", "", clean_text(header)).startswith("是否需要新增物料代码/物料分类")
        ), "")
        if purchase_flag_header:
            purchase_flag = clean_text(row.get(purchase_flag_header)).casefold()
            if purchase_flag not in {"是", "yes", "y", "1", "true", "需要", "新增"} and not purchase_flag.startswith("是"):
                continue
        payload: dict[str, str] = {}
        for field, aliases in MATERIAL_SUGGEST_FIELD_ALIASES.items():
            payload[field] = clean_text(row.get(field, "")) or next((row[alias] for alias in aliases if alias in row), "")
        source_code = clean_text(row.get("code") or row.get("代码") or row.get("物料代码") or row.get("物料长代码"))
        if not payload.get("category_prefix") and source_code:
            has_pending_marker = bool(re.search(r"[（(]\s*待\s*编\s*码\s*[）)]|待\s*编\s*码$", source_code))
            cleaned_source_code = clean_text(
                re.sub(r"[（(]\s*待\s*编\s*码\s*[）)]|待\s*编\s*码$", "", source_code)
            ).rstrip(". ")
            if has_pending_marker:
                payload["category_prefix"] = cleaned_source_code
            elif is_material_code(cleaned_source_code):
                payload["category_prefix"] = parent_prefix(cleaned_source_code)
            elif re.fullmatch(r"\d+(?:\.[A-Za-z0-9]+)+", cleaned_source_code):
                payload["category_prefix"] = cleaned_source_code
            else:
                continue
        has_value = any(
            value
            for key, value in payload.items()
            if key not in {"material_status", "disabled_at", "disabled_by"}
        )
        if not has_value:
            continue
        payload["material_attr"] = payload.get("material_attr") or DEFAULT_MATERIAL_ATTR
        payload["unit"] = payload.get("unit") or DEFAULT_MATERIAL_UNIT
        payload["material_status"] = payload.get("material_status") or "使用中"
        items.append(MaterialSuggestRequest(**payload))
    return items


def material_suggest_payload_to_dict(item: MaterialSuggestRequest) -> dict[str, str]:
    return {
        "category_prefix": clean_text(item.category_prefix),
        "name": clean_text(item.name),
        "spec": clean_text(item.spec),
        "brand": clean_text(item.brand),
        "product_desc": clean_text(item.product_desc),
        "product_name": clean_text(item.product_name),
        "brand_en": clean_text(item.brand_en),
        "product_desc_en": clean_text(item.product_desc_en),
        "material_attr": clean_text(item.material_attr) or DEFAULT_MATERIAL_ATTR,
        "unit": clean_text(item.unit) or DEFAULT_MATERIAL_UNIT,
        "material_status": clean_text(item.material_status) or "使用中",
    }


def duplicate_count(session: Session, column, material_attr: str = "", group_type: str = "") -> int:
    column_key = getattr(column, "key", "")
    group_type = group_type or {
        "normalized_name": "name",
        "normalized_spec": "spec",
    }.get(column_key, "")
    stmt = active_duplicate_material_stmt(
        select(column, func.count()).where(column != ""),
        material_attr,
    )
    rows = session.execute(
        stmt
        .group_by(column)
        .having(func.count() > 1)
    ).all()
    if not group_type:
        return len(rows)
    reviews = duplicate_review_statuses(session, group_type)
    return sum(
        1 for key, _count in rows
        if reviews.get(clean_text(key), "") not in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
    )


def duplicate_identity_count(session: Session, material_attr: str = "") -> int:
    stmt = select(
        Material.normalized_name,
        Material.normalized_spec,
        Material.normalized_brand,
        func.count(),
    ).where(
        Material.normalized_name != "",
        Material.normalized_spec != "",
    )
    stmt = active_duplicate_material_stmt(stmt, material_attr)
    rows = session.execute(
        stmt
        .group_by(Material.normalized_name, Material.normalized_spec, Material.normalized_brand)
        .having(func.count() > 1)
    ).all()
    reviews = duplicate_review_statuses(session, "identity")
    return sum(
        1 for name_key, spec_key, brand_key, _count in rows
        if reviews.get(f"{name_key}|{spec_key}|{brand_key}", "") not in DUPLICATE_REVIEW_SUPPRESSED_STATUSES
    )


def management_quantity(value: str) -> Decimal:
    try:
        return Decimal(clean_text(value).replace(",", "") or "0")
    except (InvalidOperation, ValueError):
        return Decimal("0")


def management_quantity_text(value: object, label: str = "数量") -> str:
    text = clean_text(value).replace(",", "")
    if not text:
        return "0"
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label}必须为数字") from exc
    if number < 0:
        raise ValueError(f"{label}不能小于 0")
    formatted = format(number, "f")
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted or "0"


def management_quantity_display(value: Decimal) -> str:
    formatted = f"{value:.2f}"
    return formatted.rstrip("0").rstrip(".")


def material_management_statuses(material: Material) -> list[str]:
    statuses = [
        label
        for label, field in MATERIAL_MANAGEMENT_STATUS_FIELDS.items()
        if management_quantity(getattr(material, field, "")) > 0
    ]
    if material.is_auxiliary == "是":
        statuses.insert(0, "辅料")
    mark = clean_text(material.management_mark)
    if mark and mark not in statuses:
        statuses.insert(0, mark)
    if material_is_stale(material):
        statuses.append("呆滞物料")
    return statuses


def material_is_stale(material: Material) -> bool:
    if aging_action_completed(material.aging_action_plan):
        return False
    return management_quantity(material.stale_qty) > 0 or management_quantity(material.stale_value) > 0


def material_has_management_data(material: Material) -> bool:
    return any(management_quantity(getattr(material, field, "")) > 0 for field in MATERIAL_MANAGEMENT_EDIT_FIELDS)


def material_below_safety_stock(material: Material) -> bool:
    return material_below_safety_stock_values(material.stock_qty, material.safety_stock_qty)


def material_below_safety_stock_values(stock_qty: object, safety_stock_qty: object) -> bool:
    safety_stock = management_quantity(safety_stock_qty)
    if safety_stock <= 0:
        return False
    return management_quantity(stock_qty) < safety_stock


def material_management_remark(material: Material) -> str:
    parts: list[str] = []
    note = clean_text(material.management_note)
    if material.is_auxiliary == "是":
        parts.append("辅料")
    if note and note not in parts:
        parts.append(note)
    if management_quantity(material.stale_qty) > 0 or management_quantity(material.stale_value) > 0:
        aging_parts = []
        if management_quantity(material.stale_qty) > 0:
            aging_parts.append(f">360天数量 {material.stale_qty}")
        if management_quantity(material.stale_value) > 0:
            aging_parts.append(f">360天货值 {material.stale_value}")
        if clean_text(material.stale_age_label):
            aging_parts.append(f"库龄段 {material.stale_age_label}")
        if clean_text(material.aging_action_plan):
            aging_parts.append(f"处理方案 {material.aging_action_plan}")
        parts.append(f"库龄：{'，'.join(aging_parts)}")
    return "；".join(parts)


def duplicate_group_materials(session: Session, group_type: str, group_key: str, material_attr: str = "") -> list[Material]:
    if group_type == "name":
        return session.scalars(
            active_duplicate_material_stmt(
                select(Material).where(Material.normalized_name == group_key).order_by(Material.code),
                material_attr,
            )
        ).all()
    if group_type == "spec":
        return session.scalars(
            active_duplicate_material_stmt(
                select(Material).where(Material.normalized_spec == group_key).order_by(Material.code),
                material_attr,
            )
        ).all()
    if group_type == "identity":
        name_key, spec_key, brand_key = (group_key.split("|") + ["", "", ""])[:3]
        return session.scalars(
            active_duplicate_material_stmt(
                select(Material)
                .where(
                    Material.normalized_name == name_key,
                    Material.normalized_spec == spec_key,
                    Material.normalized_brand == brand_key,
                )
                .order_by(Material.code),
                material_attr,
            )
        ).all()
    return []


def build_duplicate_groups(session: Session, group_type: str, limit: int | None, material_attr: str = "") -> list[dict[str, Any]]:
    reviews = duplicate_review_statuses(session, group_type)
    if group_type == "name":
        grouped = session.execute(
            active_duplicate_material_stmt(
                select(Material.normalized_name, func.count())
                .where(Material.normalized_name != "")
                .group_by(Material.normalized_name),
                material_attr,
            )
            .having(func.count() > 1)
            .order_by(func.count().desc())
        ).all()
        rows = []
        for key, count in grouped:
            if reviews.get(clean_text(key), "") in DUPLICATE_REVIEW_SUPPRESSED_STATUSES:
                continue
            materials = duplicate_group_materials(session, group_type, key, material_attr)
            if len(materials) < 2:
                continue
            rows.append(duplicate_group_payload(
                group_type,
                key,
                f"名称：{materials[0].name if materials else key}",
                count,
                materials[:50] if limit is not None else materials,
            ))
            if limit is not None and len(rows) >= limit:
                break
        return rows
    if group_type == "spec":
        grouped = session.execute(
            active_duplicate_material_stmt(
                select(Material.normalized_spec, func.count())
                .where(Material.normalized_spec != "")
                .group_by(Material.normalized_spec),
                material_attr,
            )
            .having(func.count() > 1)
            .order_by(func.count().desc())
        ).all()
        rows = []
        for key, count in grouped:
            if reviews.get(clean_text(key), "") in DUPLICATE_REVIEW_SUPPRESSED_STATUSES:
                continue
            materials = duplicate_group_materials(session, group_type, key, material_attr)
            if len(materials) < 2:
                continue
            rows.append(duplicate_group_payload(
                group_type,
                key,
                f"型号：{materials[0].spec if materials else key}",
                count,
                materials[:50] if limit is not None else materials,
            ))
            if limit is not None and len(rows) >= limit:
                break
        return rows
    if group_type == "identity":
        grouped = session.execute(
            active_duplicate_material_stmt(
                select(
                    Material.normalized_name,
                    Material.normalized_spec,
                    Material.normalized_brand,
                    func.count(),
                )
                .where(Material.normalized_name != "", Material.normalized_spec != "")
                .group_by(Material.normalized_name, Material.normalized_spec, Material.normalized_brand),
                material_attr,
            )
            .having(func.count() > 1)
            .order_by(func.count().desc())
        ).all()
        rows = []
        for name_key, spec_key, brand_key, count in grouped:
            group_key = f"{name_key}|{spec_key}|{brand_key}"
            if reviews.get(group_key, "") in DUPLICATE_REVIEW_SUPPRESSED_STATUSES:
                continue
            materials = session.scalars(
                active_duplicate_material_stmt(
                    select(Material)
                    .where(
                        Material.normalized_name == name_key,
                        Material.normalized_spec == spec_key,
                        Material.normalized_brand == brand_key,
                    )
                    .order_by(Material.code)
                    .limit(50 if limit is not None else None),
                    material_attr,
                )
            ).all()
            if len(materials) < 2:
                continue
            label = f"{materials[0].name if materials else name_key} / {materials[0].spec if materials else spec_key} / {materials[0].brand if materials else brand_key}"
            rows.append(duplicate_group_payload(group_type, group_key, label, count, materials))
            if limit is not None and len(rows) >= limit:
                break
        return rows
    raise HTTPException(status_code=400, detail="重复项类型无效")


def duplicate_group_payload(group_type: str, group_key: str, label: str, count: int, materials: list[Material]) -> dict[str, Any]:
    return {
        "group_type": group_type,
        "group_key": group_key,
        "label": label,
        "count": count,
        "materials": [material_to_dict(item) for item in materials],
    }


MATERIAL_SPEC_FORMAT_SEPARATORS = (
    "-", "_", "/", "\\", ".", "(", ")", "[", "]", "{", "}",
    ":", "：", ";", "；", ",", "，", " ",
)


def material_spec_format_key(value: object) -> str:
    key = normalize(value)
    for separator in MATERIAL_SPEC_FORMAT_SEPARATORS:
        key = key.replace(separator, "")
    return key


def material_duplicates(session: Session, payload: MaterialSuggestRequest) -> dict[str, list[dict[str, Any]]]:
    name_key = normalize(payload.name)
    spec_key = normalize(payload.spec)
    brand_key = normalize(payload.brand)
    material_attr = clean_text(payload.material_attr)
    name_matches = []
    spec_matches = []
    spec_format_matches = []
    identity_matches = []
    name_suppressed = duplicate_review_is_suppressed(session, "name", name_key) if name_key else False
    spec_suppressed = duplicate_review_is_suppressed(session, "spec", spec_key) if spec_key else False
    identity_key = f"{name_key}|{spec_key}|{brand_key}"
    identity_suppressed = (
        duplicate_review_is_suppressed(session, "identity", identity_key)
        if name_key and spec_key else False
    )
    if name_key and not name_suppressed:
        name_matches = session.scalars(active_duplicate_material_stmt(
            select(Material).where(Material.normalized_name == name_key).order_by(Material.code).limit(20),
            material_attr,
        )).all()
    if spec_key and not spec_suppressed:
        spec_matches = session.scalars(active_duplicate_material_stmt(
            select(Material).where(Material.normalized_spec == spec_key).order_by(Material.code).limit(20),
            material_attr,
        )).all()
        if not spec_matches:
            format_key = material_spec_format_key(spec_key)
            if len(format_key) >= 6 and any(character.isdigit() for character in format_key):
                format_expression = Material.normalized_spec
                for separator in MATERIAL_SPEC_FORMAT_SEPARATORS:
                    format_expression = func.replace(format_expression, separator, "")
                spec_format_matches = session.scalars(active_duplicate_material_stmt(
                    select(Material)
                    .where(
                        Material.normalized_spec != spec_key,
                        format_expression == format_key,
                    )
                    .order_by(Material.code)
                    .limit(20),
                    material_attr,
                )).all()
    if name_key and spec_key and not identity_suppressed:
        identity_matches = session.scalars(active_duplicate_material_stmt(
            select(Material)
            .where(
                Material.normalized_name == name_key,
                Material.normalized_spec == spec_key,
                Material.normalized_brand == brand_key,
            )
            .order_by(Material.code)
            .limit(20)
            ,
            material_attr,
        )).all()
    return {
        "name": [material_to_dict(item) for item in name_matches],
        "spec": [material_to_dict(item) for item in spec_matches],
        "spec_format": [material_to_dict(item) for item in spec_format_matches],
        "identity": [material_to_dict(item) for item in identity_matches],
    }


def material_duplicate_risk(duplicates: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    name_rows = duplicates.get("name") or []
    spec_rows = duplicates.get("spec") or []
    spec_format_rows = duplicates.get("spec_format") or []
    identity_rows = duplicates.get("identity") or []
    spec_codes = {
        clean_text(row.get("code"))
        for row in [*spec_rows, *spec_format_rows]
        if clean_text(row.get("code"))
    }
    name_only_rows = [row for row in name_rows if clean_text(row.get("code")) not in spec_codes]
    items: list[dict[str, Any]] = []

    if spec_rows:
        codes = list(dict.fromkeys(
            clean_text(row.get("code")) for row in spec_rows if clean_text(row.get("code"))
        ))[:5]
        message = f"规格型号重复 {len(spec_rows)} 条，可能为同一物料，请优先核对已有编码"
        if codes:
            message += f"：{'、'.join(codes)}"
        if identity_rows:
            message += f"；其中名称、型号和品牌完全一致 {len(identity_rows)} 条，极可能为已有物料"
        items.append({
            "type": "spec",
            "level": "高风险",
            "count": len(spec_rows),
            "codes": codes,
            "message": message,
        })
    elif spec_format_rows:
        codes = list(dict.fromkeys(
            clean_text(row.get("code")) for row in spec_format_rows if clean_text(row.get("code"))
        ))[:5]
        message = (
            f"规格型号仅分隔符或书写格式不同，匹配到 {len(spec_format_rows)} 条历史物料，"
            "需确认是否为同一型号"
        )
        if codes:
            message += f"：{'、'.join(codes)}"
        items.append({
            "type": "spec_format",
            "level": "中风险",
            "count": len(spec_format_rows),
            "codes": codes,
            "message": message,
        })

    if name_only_rows:
        codes = list(dict.fromkeys(
            clean_text(row.get("code")) for row in name_only_rows if clean_text(row.get("code"))
        ))[:5]
        message = f"物料名称重复 {len(name_only_rows)} 条，名称允许复用，但需确认规格型号、品牌和用途"
        if codes:
            message += f"；参考编码：{'、'.join(codes)}"
        items.append({
            "type": "name",
            "level": "中低风险",
            "count": len(name_only_rows),
            "codes": codes,
            "message": message,
        })

    return {
        "level": "高风险" if spec_rows else "中风险" if spec_format_rows else "中低风险" if name_only_rows else "无",
        "blocking": bool(spec_rows),
        "counts": {
            "name": len(name_rows),
            "spec": len(spec_rows),
            "spec_format": len(spec_format_rows),
            "identity": len(identity_rows),
        },
        "items": items,
    }


def material_risk_assessment(
    *,
    duplicate_risk: dict[str, Any],
    missing: list[str],
    empty_char_warnings: list[str],
    category_exists: bool,
    category_has_children: bool = False,
    category_validation: dict[str, Any] | None = None,
    category_inference: dict[str, Any] | None = None,
    naming_rule: dict[str, Any] | None = None,
    suggestion_status: str = "",
    category_input_warning: str = "",
    existing_material: Material | None = None,
    bilingual_conflicts: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    items: list[dict[str, str]] = []

    def add_item(rule: str, level: str, message: str) -> None:
        if not message or any(item["rule"] == rule and item["message"] == message for item in items):
            return
        items.append({"rule": rule, "level": level, "message": message})

    if existing_material:
        add_item(
            "existing_material_code",
            "高风险",
            f"输入的是已有物料编码 {existing_material.code}，应维护原物料而不是创建新编码",
        )
    if not category_exists:
        add_item("category_invalid", "高风险", "未找到适用的现有分类，需先新增分类后再生成受控物料编码")
    if missing:
        add_item("required_fields", "高风险", f"必填数据缺失：{'、'.join(missing)}")
    if suggestion_status == "已用完":
        add_item("code_segment_exhausted", "高风险", "当前编码段已用完，需先扩展或调整编码规则")
    if suggestion_status == "需维护":
        add_item("serial_width_inconsistent", "高风险", "同一上级分类的物料流水号位数不一致，需先维护异常数据")

    for conflict in bilingual_conflicts or []:
        conflict_type = clean_text(conflict.get("type")) or "unknown"
        add_item(
            f"bilingual_{conflict_type}_conflict",
            "高风险",
            clean_text(conflict.get("message")),
        )

    for item in duplicate_risk.get("items") or []:
        rule = {
            "spec": "duplicate_spec",
            "spec_format": "duplicate_spec_format",
            "name": "duplicate_name",
        }.get(item.get("type"), "duplicate_check")
        add_item(rule, clean_text(item.get("level")) or "中风险", clean_text(item.get("message")))

    if empty_char_warnings:
        add_item("text_standardization", "中风险", f"录入内容需清理：{'；'.join(empty_char_warnings)}")
    if category_has_children:
        add_item("category_not_terminal", "中风险", "当前分类仍有下级类型，应复核是否选择到末级分类")
    if category_input_warning:
        add_item("category_input_format", "中风险", category_input_warning)
    if category_validation and category_validation.get("status") == "需确认":
        add_item("category_validation", "中风险", clean_text(category_validation.get("message")))
    if category_inference and category_inference.get("applied"):
        add_item("category_inference", "中风险", clean_text(category_inference.get("message")))
    if naming_rule and naming_rule.get("status") == "提醒":
        add_item("naming_rule", "中风险", clean_text(naming_rule.get("message")))

    rank = {"低风险": 1, "中低风险": 2, "中风险": 3, "高风险": 4}
    level = max((item["level"] for item in items), key=lambda value: rank.get(value, 3), default="低风险")
    action = {
        "低风险": "可直接新增",
        "中低风险": "提示后可继续",
        "中风险": "需人工复核",
        "高风险": "禁止直接新增",
    }[level]
    return {
        "level": level,
        "rank": rank[level],
        "action": action,
        "allow_create": level in {"低风险", "中低风险"},
        "requires_review": level in {"中风险", "高风险"},
        "items": items,
    }


def category_duplicates(session: Session, parent: str, name: str) -> list[dict[str, Any]]:
    name_text = clean_text(name)
    key = category_duplicate_key(name_text)
    if not key:
        return []
    parent_category = resolve_category(session, parent)
    target_full_name = f"{parent_category.full_name}_{name_text}" if parent_category and parent_category.full_name else name_text
    full_name_key = category_duplicate_key(target_full_name)
    rows = session.scalars(select(MaterialCategory).order_by(MaterialCategory.prefix)).all()
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        row_name_key = category_duplicate_key(row.name)
        row_full_key = category_duplicate_key(row.full_name)
        reason = ""
        scope = ""
        if row.parent_prefix == parent and row_name_key == key:
            reason = "同父级名称重复"
            scope = "same_parent"
        elif row.parent_prefix == parent and category_name_similarity(key, row_name_key) >= 0.88:
            reason = "同父级名称高度相似"
            scope = "same_parent"
        elif full_name_key and row_full_key == full_name_key:
            reason = "分类全名重复"
            scope = "full_name"
        elif row.parent_prefix != parent and row_name_key == key:
            reason = "其它父级同名分类"
            scope = "other_parent"
        elif row.parent_prefix != parent and category_name_similarity(key, row_name_key) >= 0.92:
            reason = "其它父级相似分类"
            scope = "other_parent"
        if reason and row.prefix not in seen:
            payload = category_to_dict(row)
            payload["duplicate_reason"] = reason
            payload["duplicate_scope"] = scope
            payload["similarity"] = round(category_name_similarity(key, row_name_key), 3)
            matches.append(payload)
            seen.add(row.prefix)
        if len(matches) >= 20:
            break
    severity = {"same_parent": 0, "full_name": 1, "other_parent": 2}
    return sorted(matches, key=lambda item: (severity.get(item.get("duplicate_scope", ""), 9), item.get("prefix", "")))


def category_duplicate_blockers(duplicates: list[dict[str, Any]]) -> bool:
    return any(item.get("duplicate_scope") in {"same_parent", "full_name"} for item in duplicates)


def category_duplicate_key(value: object) -> str:
    text = normalize(value)
    return re.sub(r"[_\\/\-+（）()【】\[\]{}<>《》:：;；,，.。·|｜]+", "", text)


def category_name_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if left in right or right in left:
        return 0.94
    return SequenceMatcher(None, left, right).ratio()


def specified_category_prefix(parent: str, code_segment: str) -> str:
    value = clean_text(code_segment)
    if not value:
        return ""
    if "." in value:
        return value
    return f"{parent}.{value}"


def peer_child_prefixes_for(session: Session, parent: str) -> list[str]:
    grandparent = parent_prefix(parent)
    if not grandparent:
        return []
    sibling_prefixes = session.scalars(
        select(MaterialCategory.prefix).where(
            MaterialCategory.parent_prefix == grandparent,
            MaterialCategory.prefix != parent,
        )
    ).all()
    if not sibling_prefixes:
        return []
    return session.scalars(
        select(MaterialCategory.prefix).where(MaterialCategory.parent_prefix.in_(sibling_prefixes))
    ).all()


def missing_material_fields(payload: MaterialSuggestRequest) -> list[str]:
    required = {
        "物料名称": payload.name,
        "规格型号": payload.spec,
        "Product name": payload.product_name,
        "计量单位": payload.unit,
        "分类前缀": payload.category_prefix,
    }
    return [label for label, value in required.items() if not clean_text(value)]


def material_empty_char_warnings(payload: MaterialSuggestRequest) -> list[str]:
    fields = {
        "分类前缀": payload.category_prefix,
        "物料名称": payload.name,
        "规格型号": payload.spec,
        "商品品牌": payload.brand,
        "产品描述": payload.product_desc,
        "Product name": payload.product_name,
        "Brand": payload.brand_en,
        "Product description": payload.product_desc_en,
        "物料属性": payload.material_attr,
        "计量单位": payload.unit,
    }
    warnings: list[str] = []
    invisible_pattern = re.compile(r"[\t\r\n\u00a0\u2000-\u200b\u2028\u2029\u3000]")
    for label, value in fields.items():
        raw = "" if value is None else str(value)
        if not raw:
            continue
        if raw != raw.strip():
            warnings.append(f"{label}首尾存在空格")
        if invisible_pattern.search(raw):
            warnings.append(f"{label}包含空格/换行/不可见字符")
        if re.search(r" {2,}", raw):
            warnings.append(f"{label}包含连续空格")
    return warnings


def material_naming_rule(session: Session, category: MaterialCategory, payload: MaterialSuggestRequest) -> dict[str, Any]:
    name = clean_text(payload.name)
    if not name:
        return {"status": "未检查", "message": "物料名称为空，无法判断同类型命名规律", "examples": []}
    rows = session.scalars(
        select(Material)
        .where(Material.category_prefix == category.prefix)
        .order_by(Material.code)
        .limit(500)
    ).all()
    rows = [
        row
        for row in rows
        if material_category_concept_relation(material_record_component_concepts(row), category) != "conflict"
    ]
    existing_names = [clean_text(row.name) for row in rows if clean_text(row.name)]
    examples = [item for item, _ in Counter(existing_names).most_common(5)]
    if not existing_names:
        return {"status": "无参考", "message": "该分类暂无同类型物料，暂不判断命名规律", "examples": []}

    warnings: list[str] = []
    name_key = normalize(name)
    spec_key = normalize(payload.spec)
    brand_key = normalize(payload.brand)
    unit = clean_text(payload.unit)
    if spec_key and spec_key in name_key:
        warnings.append("物料名称包含规格型号，建议规格放在规格型号列")
    if brand_key and brand_key in name_key:
        warnings.append("物料名称包含品牌，建议品牌放在商品品牌列")
    if unit and name.endswith(unit):
        warnings.append("物料名称疑似包含计量单位，建议单位单独填写")

    normalized_existing = [normalize(item) for item in existing_names if normalize(item)]
    exact_match = name_key in set(normalized_existing)
    best_name = ""
    best_ratio = 0.0
    for existing in examples:
        ratio = SequenceMatcher(None, name_key, normalize(existing)).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_name = existing
    distinct_count = len(set(normalized_existing))
    top_count = Counter(normalized_existing).most_common(1)[0][1] if normalized_existing else 0
    concentrated = len(normalized_existing) >= 5 and (distinct_count <= 5 or top_count / len(normalized_existing) >= 0.35)
    if exact_match:
        message = "名称结构符合该分类命名习惯"
    elif concentrated and best_ratio < 0.45:
        warnings.append(f"与该分类常见命名差异较大，可参考：{'、'.join(examples[:3])}")
        message = "；".join(warnings)
    else:
        message = f"已参考同类型命名，最接近：{best_name}" if best_name else "已参考同类型命名"
    if warnings:
        message = "；".join(warnings)
    return {
        "status": "提醒" if warnings else "符合",
        "message": message,
        "examples": examples,
        "best_match": best_name,
        "best_ratio": round(best_ratio, 3),
    }


def resolve_category(session: Session, prefix: str) -> MaterialCategory | None:
    prefix = clean_text(prefix)
    if not prefix:
        return None
    return session.scalar(select(MaterialCategory).where(MaterialCategory.prefix == prefix))


def admin_table_model(table_name: str) -> Any | None:
    return ADMIN_TABLE_MAP.get(table_name) or LEGACY_ADMIN_TABLE_MAP.get(table_name)


def admin_table_source_type(table_name: str) -> str:
    config = MATERIAL_MANAGEMENT_DETAIL_ADMIN_TABLES.get(table_name)
    return config[1] if config else ""


def admin_table_count(session: Session, table_name: str, model: Any) -> int:
    stmt = select(func.count()).select_from(model)
    source_type = admin_table_source_type(table_name)
    if source_type and hasattr(model, "source_type"):
        stmt = stmt.where(model.source_type == source_type)
    return session.scalar(stmt) or 0


def filtered_table_statement(model: Any, query: str, column: str, source_type: str = ""):
    columns = list(model.__table__.columns.keys())
    stmt = select(model)
    if source_type and "source_type" in columns:
        stmt = stmt.where(getattr(model, "source_type") == source_type)
    search = clean_text(query)
    if search:
        target_columns = [column] if column in columns else columns
        text = f"%{search}%"
        stmt = stmt.where(or_(*(cast(getattr(model, item), String).like(text) for item in target_columns)))
    if "id" in columns:
        stmt = stmt.order_by(getattr(model, "id"))
    return stmt, columns


def cell_value(value: Any) -> Any:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat(timespec="seconds")
    return value


def table_row_to_dict(row: Any, columns: list[str]) -> dict[str, Any]:
    return {column: cell_value(getattr(row, column, "")) for column in columns}


def resolved_admin_table_row_dicts(
    session: Session,
    table_name: str,
    rows: list[Any],
    columns: list[str],
) -> list[dict[str, Any]]:
    if table_name == "purchase_requisition_items":
        live_rows = purchase_requisition_live_item_dicts(session, rows)
        return [
            {column: cell_value(row.get(column, "")) for column in columns}
            for row in live_rows
        ]
    if table_name == "bom_items":
        rows = resolve_bom_rows(session, rows)
    elif table_name == "material_management_details" or table_name in MATERIAL_MANAGEMENT_DETAIL_ADMIN_TABLES:
        rows = resolve_material_management_detail_rows(session, rows)
    return [table_row_to_dict(row, columns) for row in rows]


def row_snapshot(row: Any) -> dict[str, Any]:
    if isinstance(row, Material):
        return material_to_dict(row)
    if isinstance(row, MaterialCategory):
        return category_to_dict(row)
    return model_to_dict(row)


def changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    keys = sorted(set(before) | set(after))
    return [key for key in keys if str(before.get(key, "")) != str(after.get(key, ""))]


def refresh_category_names(session: Session, root_prefix: str) -> None:
    categories = session.scalars(select(MaterialCategory).order_by(MaterialCategory.level)).all()
    by_prefix = {item.prefix: item for item in categories}
    root = by_prefix.get(root_prefix)
    if not root:
        return
    for category in categories:
        if category.prefix == root_prefix:
            continue
        if not category.prefix.startswith(f"{root_prefix}."):
            continue
        parent = by_prefix.get(category.parent_prefix or "")
        if parent:
            category.full_name = f"{parent.full_name}_{category.name}" if parent.full_name else category.name
    for material in session.scalars(
        select(Material).where(or_(Material.category_prefix == root_prefix, Material.category_prefix.like(f"{root_prefix}.%")))
    ).all():
        category = by_prefix.get(material.category_prefix)
        if category:
            material.category_full_name = category.full_name
            material.full_name = f"{category.full_name}_{material.name}" if category.full_name else material.name


def autofit_sheet(sheet) -> None:
    for column_cells in sheet.columns:
        column_letter = get_column_letter(column_cells[0].column)
        max_len = 10
        for cell in column_cells:
            value = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, min(len(value) + 2, 48))
        sheet.column_dimensions[column_letter].width = max_len


def download_headers(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename=export.xlsx; filename*=UTF-8''{quote(filename)}"}


def bom_workbook_response(workbook, filename: str) -> Response:
    """Return a complete XLSX payload so interrupted chunked downloads are not mistaken for valid files."""
    buffer = BytesIO()
    try:
        workbook.save(buffer)
    finally:
        workbook.close()
    content = buffer.getvalue()
    headers = download_headers(filename) | {
        "Content-Length": str(len(content)),
        "Cache-Control": "no-store",
    }
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


def category_to_dict(category: MaterialCategory) -> dict[str, Any]:
    return {
        "id": category.id,
        "prefix": category.prefix,
        "name": category.name,
        "full_name": category.full_name,
        "parent_prefix": category.parent_prefix,
        "level": category.level,
        "source": category.source,
        "material_count": category.material_count,
        "disabled_material_count": category.disabled_material_count,
        "pending_material_count": category.pending_material_count,
        "marked_material_count": category.marked_material_count,
        "child_count": category.child_count,
        "max_material_serial": category.max_material_serial,
        "material_serial_width": category.material_serial_width,
        "next_material_code": category.next_material_code,
        "next_category_code": category.next_category_code,
        "rule_note": category.rule_note,
    }


def record_addition(
    session: Session,
    item_type: str,
    code: str,
    name: str,
    source_method: str,
    full_name: str = "",
    spec: str = "",
    brand: str = "",
    product_desc: str = "",
    product_name: str = "",
    brand_en: str = "",
    product_desc_en: str = "",
    material_attr: str = "",
    unit: str = "",
    material_status: str = "",
    parent_prefix: str = "",
    category_prefix: str = "",
    note: str = "",
) -> None:
    session.add(
        AdditionRecord(
            item_type=clean_text(item_type),
            code=clean_text(code),
            name=clean_text(name),
            full_name=clean_text(full_name),
            spec=clean_text(spec),
            brand=clean_text(brand),
            product_desc=clean_text(product_desc),
            product_name=clean_text(product_name),
            brand_en=clean_text(brand_en),
            product_desc_en=clean_text(product_desc_en),
            material_attr=clean_text(material_attr),
            unit=clean_text(unit),
            material_status=clean_text(material_status),
            parent_prefix=clean_text(parent_prefix),
            category_prefix=clean_text(category_prefix),
            source_method=clean_text(source_method) or "手动新增",
            note=clean_text(note),
        )
    )


def record_modification(
    session: Session,
    item_type: str,
    original_code: str,
    after: dict[str, Any],
    before: dict[str, Any],
    source_method: str = "手动修改",
    note: str = "",
) -> None:
    fields = changed_fields(before, after)
    session.add(
        ModificationRecord(
            item_type=clean_text(item_type),
            original_code=clean_text(original_code),
            code=clean_text(after.get("code") or after.get("prefix") or original_code),
            name=clean_text(after.get("name", "")),
            full_name=clean_text(after.get("full_name", "")),
            spec=clean_text(after.get("spec", "")),
            brand=clean_text(after.get("brand", "")),
            product_desc=clean_text(after.get("product_desc", "")),
            product_name=clean_text(after.get("product_name", "")),
            brand_en=clean_text(after.get("brand_en", "")),
            product_desc_en=clean_text(after.get("product_desc_en", "")),
            material_attr=clean_text(after.get("material_attr", "")),
            unit=clean_text(after.get("unit", "")),
            material_status=clean_text(after.get("material_status", "")),
            parent_prefix=clean_text(after.get("parent_prefix", "")),
            category_prefix=clean_text(after.get("category_prefix", "")),
            source_method=clean_text(source_method) or "手动修改",
            changed_fields="、".join(fields),
            before_data=json.dumps(before, ensure_ascii=False, default=str),
            after_data=json.dumps(after, ensure_ascii=False, default=str),
            note=clean_text(note),
        )
    )


def material_to_dict(material: Material, *, brand_en: str | None = None) -> dict[str, Any]:
    return {
        "id": material.id,
        "code": material.code,
        "name": material.name,
        "full_name": material.full_name,
        "spec": material.spec,
        "drawing_no": clean_text(getattr(material, "drawing_no", "")),
        "brand": material.brand,
        "product_desc": material.product_desc,
        "product_name": material.product_name,
        "brand_en": clean_text(material.brand_en if brand_en is None else brand_en),
        "product_desc_en": material.product_desc_en,
        "account_code": material.account_code,
        "material_attr": material.material_attr,
        "unit_group": material.unit_group,
        "unit": material.unit,
        "material_status": material.material_status,
        "disabled_at": material.disabled_at,
        "disabled_by": material.disabled_by,
        "review_status": material.review_status,
        "review_note": material.review_note,
        "requested_qty": material.requested_qty,
        "in_transit_qty": material.in_transit_qty,
        "pending_inbound_qty": material.pending_inbound_qty,
        "stock_qty": material.stock_qty,
        "allocated_qty": material.allocated_qty,
        "moq_qty": material.moq_qty,
        "safety_stock_qty": material.safety_stock_qty,
        "inventory_unit_price": material.inventory_unit_price,
        "inventory_value": material.inventory_value,
        "aging_0_180_qty": material.aging_0_180_qty,
        "aging_0_180_value": material.aging_0_180_value,
        "aging_181_360_qty": material.aging_181_360_qty,
        "aging_181_360_value": material.aging_181_360_value,
        "aging_361_540_qty": material.aging_361_540_qty,
        "aging_361_540_value": material.aging_361_540_value,
        "aging_540_plus_qty": material.aging_540_plus_qty,
        "aging_540_plus_value": material.aging_540_plus_value,
        "stale_qty": material.stale_qty,
        "stale_value": material.stale_value,
        "stale_warehouse": material.stale_warehouse,
        "stale_age_label": material.stale_age_label,
        "aging_action_plan": material.aging_action_plan,
        "is_stale_material": material_is_stale(material),
        "below_safety_stock": material_below_safety_stock(material),
        "management_statuses": material_management_statuses(material),
        "management_status_text": "、".join(material_management_statuses(material)),
        "is_auxiliary": material.is_auxiliary,
        "auxiliary_usage": material.auxiliary_usage,
        "management_mark": material.management_mark,
        "management_note": material.management_note,
        "management_remark": material_management_remark(material),
        "category_prefix": material.category_prefix,
        "category_full_name": material.category_full_name,
        "serial_number": material.serial_number,
        "serial_width": material.serial_width,
        "source_row": material.source_row,
    }


def material_condition_index(session: Session, material_codes: list[str]) -> dict[str, dict[str, Any]]:
    codes = list(dict.fromkeys(clean_text(code) for code in material_codes if clean_text(code)))
    if not codes:
        return {}
    normalized_codes = list(dict.fromkeys(normalize(code) for code in codes if normalize(code)))
    materials = session.scalars(
        select(Material).where(
            or_(
                Material.code.in_(codes),
                func.lower(func.trim(Material.code)).in_(normalized_codes),
            )
        )
    ).all()
    material_code_by_key = {
        normalize(material.code): material.code
        for material in materials
        if normalize(material.code)
    }
    supply_totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    supply_sources: dict[str, set[str]] = defaultdict(set)
    supply_rows = session.scalars(
        select(MaterialManagementDetail).where(
            MaterialManagementDetail.source_type.in_(("库存", "在途", "待入库")),
            or_(
                MaterialManagementDetail.material_code.in_(codes),
                func.lower(func.trim(MaterialManagementDetail.material_code)).in_(normalized_codes),
            ),
        )
    ).all()
    location_quantities: dict[str, dict[tuple[str, str, str, str], Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    for row in supply_rows:
        code_key = normalize(row.material_code)
        source_type = clean_text(row.source_type)
        supply_sources[code_key].add(source_type)
        quantity = parse_quantity_decimal(row.quantity)
        if quantity is not None:
            supply_totals[code_key][source_type] += quantity
            if source_type == "库存" and quantity != 0:
                location_key = (
                    clean_text(row.warehouse_code),
                    clean_text(row.warehouse_name),
                    clean_text(row.location_code),
                    clean_text(row.location_name),
                )
                location_quantities[code_key][location_key] += quantity

    def quantity_text(material: Material, source_type: str, fallback: Any) -> str:
        code_key = normalize(material.code)
        if source_type in supply_sources.get(code_key, set()):
            return format_decimal(supply_totals[code_key][source_type])
        return clean_text(fallback) or "0"

    result = {
        material.code: {
            "requested_qty": clean_text(material.requested_qty) or "0",
            "stock_qty": quantity_text(material, "库存", material.stock_qty),
            "in_transit_qty": quantity_text(material, "在途", material.in_transit_qty),
            "pending_inbound_qty": quantity_text(material, "待入库", material.pending_inbound_qty),
            "locations": [],
            "location_text": "无库位明细",
            "warehouse_stock_text": "无库存",
        }
        for material in materials
    }

    for code, locations in location_quantities.items():
        result_code = material_code_by_key.get(code, code)
        payload = result.setdefault(result_code, {
            "requested_qty": "0",
            "stock_qty": "0",
            "in_transit_qty": "0",
            "locations": [],
            "location_text": "无库位明细",
        })
        location_rows = []
        location_labels = []
        warehouse_quantities: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for (warehouse_code, warehouse_name, location_code, location_name), quantity in sorted(locations.items()):
            warehouse = warehouse_name or warehouse_code or "未指定仓库"
            location = location_name or location_code or "未指定库位"
            quantity_text = format_decimal(quantity)
            location_rows.append({
                "warehouse_code": warehouse_code,
                "warehouse_name": warehouse_name,
                "location_code": location_code,
                "location_name": location_name,
                "quantity": quantity_text,
            })
            location_labels.append(f"{warehouse}/{location}({quantity_text})")
            warehouse_quantities[(warehouse_code, warehouse_name)] += quantity
        payload["locations"] = location_rows
        payload["location_text"] = "、".join(location_labels) or "无库位明细"
        payload["warehouse_stock_text"] = "、".join(
            f"{warehouse_name or warehouse_code or '未指定仓库'}{format_decimal(quantity)}"
            for (warehouse_code, warehouse_name), quantity in sorted(warehouse_quantities.items())
        ) or "无库存"

    # 明细没有仓位时仍要显示主表库存，避免分享页把已有库存误显示成库存0。
    for material in materials:
        payload = result.get(material.code)
        if not payload or payload.get("locations"):
            continue
        stock = parse_quantity_decimal(payload.get("stock_qty"))
        if stock not in (None, Decimal("0")):
            payload["warehouse_stock_text"] = f"未指定仓库{payload['stock_qty']}"
    return result


def materials_with_condition(session: Session, materials: list[Material]) -> list[dict[str, Any]]:
    conditions = material_condition_index(session, [material.code for material in materials])
    brand_memory = build_brand_translation_memory(session)
    rows = []
    for material in materials:
        resolved_brand_en = clean_text(material.brand_en) or brand_memory.get(
            normalize_brand_key(material.brand),
            "",
        )
        row = material_to_dict(material, brand_en=resolved_brand_en)
        row["material_condition"] = conditions.get(material.code, {
            "requested_qty": clean_text(material.requested_qty) or "0",
            "stock_qty": clean_text(material.stock_qty) or "0",
            "in_transit_qty": clean_text(material.in_transit_qty) or "0",
            "pending_inbound_qty": clean_text(material.pending_inbound_qty) or "0",
            "locations": [],
            "location_text": "无库位明细",
            "warehouse_stock_text": (
                f"未指定仓库{clean_text(material.stock_qty)}"
                if parse_quantity_decimal(material.stock_qty) not in (None, Decimal("0"))
                else "无库存"
            ),
        })
        rows.append(row)
    return enrich_material_spec_links(session, rows)


def enrich_material_spec_links(
    session: Session, rows: list[dict[str, Any]], *, spec_field: str = "spec", code_field: str = "code",
    lookup_master: bool = False,
) -> list[dict[str, Any]]:
    """Batch link metadata only; never read PDFs or contact external sites while listing."""
    previews = public_drawing_preview_index(session, [
        {"spec": row.get(spec_field, ""), "drawing_no": row.get("drawing_no", "")} for row in rows
    ])
    masters = {}
    if lookup_master:
        codes = {clean_text(row.get(code_field)) for row in rows if clean_text(row.get(code_field))}
        # Keep large BOMs within SQLite's parameter limit without per-row queries.
        code_list = sorted(codes)
        for start in range(0, len(code_list), 500):
            for material in session.scalars(select(Material).where(Material.code.in_(code_list[start:start + 500]))).all():
                masters[material.code] = {field: getattr(material, field) for field in (
                    "brand", "brand_en", "product_desc", "product_desc_en",
                )}
    for row in rows:
        drawing_value = row.get("drawing_no") or row.get(spec_field, "")
        row["drawing_preview_url"] = previews.get(drawing_no_key(drawing_value), "")
        if lookup_master:
            row["spec_link_context"] = masters.get(clean_text(row.get(code_field)), {})
    return rows


def public_drawing_preview_index(session: Session, rows: list[dict[str, Any]]) -> dict[str, str]:
    """为一批分享页物料一次性建立有效 PDF 预览地址索引。"""
    drawing_keys = {
        drawing_no_key(row.get("drawing_no") or row.get("spec") or "")
        for row in rows
        if drawing_no_key(row.get("drawing_no") or row.get("spec") or "")
    }
    if not drawing_keys:
        return {}
    keys = sorted(drawing_keys)
    drawings = []
    for start in range(0, len(keys), 500):
        drawings.extend(session.scalars(select(Drawing).where(
            Drawing.drawing_no_key.in_(keys[start:start + 500]),
            Drawing.status == "已生效",
            Drawing.deleted_at.is_(None),
        )).all())
    if not drawings:
        return {}
    drawing_ids = [drawing.id for drawing in drawings]
    pdf_ids: dict[int, int] = {}
    for start in range(0, len(drawing_ids), 500):
        pdf_ids.update(session.execute(select(DrawingFile.drawing_id, func.max(DrawingFile.id)).where(
            DrawingFile.drawing_id.in_(drawing_ids[start:start + 500]),
            DrawingFile.file_type == "pdf",
            DrawingFile.is_current.is_(True),
            DrawingFile.status == "已生效",
            DrawingFile.deleted_at.is_(None),
        ).group_by(DrawingFile.drawing_id)).all())
    return {
        # The token separates browser caches; the route always resolves the live file.
        drawing.drawing_no_key: f"/api/public/drawings/{quote(drawing.drawing_no, safe='')}/preview?v={pdf_ids[drawing.id]}"
        for drawing in drawings
        if drawing.id in pdf_ids
    }


SHARE_MATERIAL_FIELDS = (
    "id", "code", "name", "spec", "product_desc", "product_name", "product_desc_en",
    "brand", "brand_en", "unit", "material_attr", "material_status", "category_prefix", "drawing_no",
    "stock_qty", "in_transit_qty", "pending_inbound_qty",
)


def compact_share_material_rows(
    rows: list[dict[str, Any]],
    drawing_preview_index: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """分享页只返回查询和加入请购所需字段，避免把管理字段全部传到浏览器。"""
    compacted: list[dict[str, Any]] = []
    for row in rows:
        condition = row.get("material_condition") or {}
        drawing_value = clean_text(row.get("drawing_no") or row.get("spec"))
        compacted.append({
            field: row.get(field, "")
            for field in SHARE_MATERIAL_FIELDS
        } | {
            "drawing_preview_url": (drawing_preview_index or {}).get(drawing_no_key(drawing_value), "")
                if drawing_preview_index is not None else row.get("drawing_preview_url", ""),
            "material_condition": {
                key: condition.get(key, "")
                for key in ("stock_qty", "in_transit_qty", "pending_inbound_qty", "warehouse_stock_text", "location_text")
            },
        })
    return compacted


def modification_record_to_dict(record: ModificationRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "item_type": record.item_type,
        "code": record.code,
        "original_code": record.original_code,
        "name": record.name,
        "full_name": record.full_name,
        "spec": record.spec,
        "brand": record.brand,
        "product_desc": record.product_desc,
        "product_name": record.product_name,
        "brand_en": record.brand_en,
        "product_desc_en": record.product_desc_en,
        "material_attr": record.material_attr,
        "unit": record.unit,
        "material_status": record.material_status,
        "parent_prefix": record.parent_prefix,
        "category_prefix": record.category_prefix,
        "source_method": record.source_method,
        "changed_fields": record.changed_fields,
        "before_data": record.before_data,
        "after_data": record.after_data,
        "operator": record.operator,
        "note": record.note,
        "created_at": record.created_at.isoformat(timespec="seconds") if record.created_at else "",
    }


def addition_record_to_dict(record: AdditionRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "item_type": record.item_type,
        "code": record.code,
        "name": record.name,
        "full_name": record.full_name,
        "spec": record.spec,
        "brand": record.brand,
        "product_desc": record.product_desc,
        "product_name": record.product_name,
        "brand_en": record.brand_en,
        "product_desc_en": record.product_desc_en,
        "material_attr": record.material_attr,
        "unit": record.unit,
        "material_status": record.material_status,
        "parent_prefix": record.parent_prefix,
        "category_prefix": record.category_prefix,
        "source_method": record.source_method,
        "status": record.status,
        "operator": record.operator,
        "note": record.note,
        "created_at": record.created_at.isoformat(timespec="seconds") if record.created_at else "",
    }


def duplicate_review_to_dict(review: DuplicateReview) -> dict[str, Any]:
    return {
        "id": review.id,
        "group_type": review.group_type,
        "group_key": review.group_key,
        "status": review.status,
        "note": review.note,
        "updated_at": review.updated_at.isoformat(timespec="seconds") if review.updated_at else "",
    }


def model_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, Material):
        return material_to_dict(row)
    if isinstance(row, MaterialCategory):
        return category_to_dict(row)
    if isinstance(row, BomItem):
        return bom_item_to_dict(row)
    if isinstance(row, BomImportBatch):
        return bom_import_batch_to_dict(row)
    if isinstance(row, BomChangeRecord):
        return bom_change_record_to_dict(row)
    if isinstance(row, DuplicateReview):
        return duplicate_review_to_dict(row)
    if isinstance(row, ImportBatch):
        return import_batch_to_dict(row)
    if isinstance(row, AdditionRecord):
        return addition_record_to_dict(row)
    if isinstance(row, ModificationRecord):
        return modification_record_to_dict(row)
    return {}


def import_batch_to_dict(batch: ImportBatch) -> dict[str, Any]:
    return {
        "source_file": batch.source_file,
        "category_file": batch.category_file,
        "material_rows": batch.material_rows,
        "category_rows": batch.category_rows,
        "duplicate_rows": batch.duplicate_rows,
        "created_at": batch.created_at.isoformat(timespec="seconds"),
    }


def bom_item_to_dict(
    item: BomItem,
    header: BomHeader | None = None,
    module_codes: set[str] | None = None,
    terminal_module_codes: set[str] | None = None,
) -> dict[str, Any]:
    child_code = clean_text(item.child_code)
    child_is_bom = child_code in (module_codes or set())
    child_module_as_terminal = child_is_bom and child_code in (terminal_module_codes or set())
    modified_fields = list(getattr(item, "modified_fields", []) or [])
    modified_reason = ""
    if modified_fields:
        if item.source_sheet == "批量新增":
            modified_reason = "批量新增，新增字段待复核"
        elif item.source_file == "BOM页面手动新增":
            modified_reason = "手动新增，新增字段待复核"
        else:
            field_labels = {"child_code": "子项代码", "quantity": "用量", "remark": "备注", "status": "状态"}
            modified_reason = "人工修改：" + "、".join(field_labels.get(field, field) for field in modified_fields)
    return {
        "id": item.id,
        "bom_header_id": item.bom_header_id,
        "bom_code": item.bom_code,
        "bom_name": item.bom_name,
        "version": item.version,
        "parent_code": item.parent_code,
        "parent_name": item.parent_name,
        "parent_spec": item.parent_spec,
        "parent_match_status": item.parent_match_status,
        "child_code": item.child_code,
        "child_name": item.child_name,
        "child_spec": item.child_spec,
        "child_brand": item.child_brand,
        "child_description": getattr(item, "child_description", ""),
        "child_product_name": getattr(item, "child_product_name", ""),
        "child_product_description": getattr(item, "child_product_description", ""),
        "child_supplier": getattr(item, "child_supplier", "") or item.child_brand,
        "child_brand_en": getattr(item, "child_brand_en", ""),
        "child_match_status": item.child_match_status,
        "child_is_bom": child_is_bom,
        "child_module_as_terminal": child_module_as_terminal,
        "quantity": item.quantity,
        "unit": item.unit,
        "level": item.level,
        "position": item.position,
        "status": item.status,
        "remark": item.remark,
        "modified_fields": modified_fields,
        "modified_reason": modified_reason,
        "is_new_module": bool(child_is_bom and (
            item.source_sheet == "批量新增"
            or item.source_file == "BOM页面手动新增"
        )),
        "manual_override": bool(item.manual_override),
        "bom_note": header.bom_note if header else "",
        "source_file": item.source_file,
        "source_sheet": item.source_sheet,
        "source_row": item.source_row,
        "created_at": item.created_at.isoformat(timespec="seconds") if item.created_at else "",
    }


def bom_import_batch_to_dict(batch: BomImportBatch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "source_file": batch.source_file,
        "sheet_name": batch.sheet_name,
        "import_mode": batch.import_mode,
        "imported_rows": batch.imported_rows,
        "skipped_rows": batch.skipped_rows,
        "note": batch.note,
        "created_at": batch.created_at.isoformat(timespec="seconds") if batch.created_at else "",
    }


def bom_change_record_to_dict(record: BomChangeRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "action_type": record.action_type,
        "bom_item_id": record.bom_item_id,
        "bom_header_id": record.bom_header_id,
        "bom_code": record.bom_code,
        "bom_name": record.bom_name,
        "version": record.version,
        "parent_code": record.parent_code,
        "parent_name": record.parent_name,
        "child_code": record.child_code,
        "child_name": record.child_name,
        "quantity": record.quantity,
        "unit": record.unit,
        "source_method": record.source_method,
        "before_data": record.before_data,
        "after_data": record.after_data,
        "operator": record.operator,
        "note": record.note,
        "change_reason": record.change_reason,
        "created_at": record.created_at.isoformat(timespec="seconds") if record.created_at else "",
    }


def bom_item_from_payload(payload: BomItemRequest, source_file: str = "", source_sheet: str = "", source_row: int | None = None) -> BomItem:
    item = BomItem(
        source_file=clean_text(source_file),
        source_sheet=clean_text(source_sheet),
        source_row=source_row,
    )
    apply_bom_payload(item, payload)
    return item


def apply_bom_payload(item: BomItem, payload: BomItemRequest) -> None:
    item.parent_code = clean_text(payload.parent_code)
    item.parent_name = clean_text(payload.parent_name)
    item.parent_spec = clean_text(payload.parent_spec)
    item.bom_code = clean_text(payload.bom_code) or item.parent_code
    item.bom_name = clean_text(payload.bom_name) or item.parent_name
    item.version = clean_text(payload.version)
    item.child_code = clean_text(payload.child_code)
    item.child_name = clean_text(payload.child_name)
    item.child_spec = clean_text(payload.child_spec)
    item.child_brand = clean_text(payload.child_brand)
    item.quantity = clean_text(payload.quantity)
    item.unit = clean_text(payload.unit)
    item.level = clean_text(payload.level) or "1"
    item.position = clean_text(payload.position)
    item.status = clean_text(payload.status) or "使用中"
    item.remark = clean_text(payload.remark)


def record_bom_change(
    session: Session,
    action_type: str,
    item: BomItem,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    source_method: str = "",
    note: str = "",
) -> None:
    after = after or bom_item_to_dict(item)
    session.add(
        BomChangeRecord(
            action_type=clean_text(action_type),
            bom_item_id=item.id,
            bom_header_id=item.bom_header_id,
            bom_code=item.bom_code,
            bom_name=item.bom_name,
            version=item.version,
            parent_code=item.parent_code,
            parent_name=item.parent_name,
            child_code=item.child_code,
            child_name=item.child_name,
            quantity=item.quantity,
            unit=item.unit,
            source_method=clean_text(source_method),
            before_data=json.dumps(before or {}, ensure_ascii=False, default=str),
            after_data=json.dumps(after, ensure_ascii=False, default=str),
            note=clean_text(note),
            change_reason=clean_text(note),
        )
    )


BOM_ITEM_EDITABLE_FIELDS = ("child_code", "quantity", "remark", "status")


def apply_bom_modified_fields(session: Session, rows: list[Any]) -> None:
    item_ids = [row.id for row in rows if getattr(row, "id", None)]
    if not item_ids:
        return
    records: list[BomChangeRecord] = []
    for offset in range(0, len(item_ids), 800):
        records.extend(
            session.scalars(
                select(BomChangeRecord)
                .where(
                    BomChangeRecord.bom_item_id.in_(item_ids[offset : offset + 800]),
                    BomChangeRecord.action_type.in_(["手动新增", "手动修改"]),
                )
                .order_by(BomChangeRecord.id)
            ).all()
        )
    changed_by_item: dict[int, set[str]] = defaultdict(set)
    for record in records:
        if not record.bom_item_id:
            continue
        if record.action_type == "手动新增":
            changed_by_item[record.bom_item_id].update(BOM_ITEM_EDITABLE_FIELDS)
            continue
        try:
            before = json.loads(record.before_data or "{}")
            after = json.loads(record.after_data or "{}")
        except (TypeError, ValueError):
            continue
        for field in BOM_ITEM_EDITABLE_FIELDS:
            if before.get(field) != after.get(field):
                changed_by_item[record.bom_item_id].add(field)
    for row in rows:
        changed = changed_by_item.get(getattr(row, "id", None), set())
        row.modified_fields = [field for field in BOM_ITEM_EDITABLE_FIELDS if field in changed]


def lookup_bom_header(session: Session, bom_code: str) -> dict[str, Any] | None:
    rows = session.scalars(
        select(BomItem)
        .where(bom_management_item_condition(), BomItem.bom_code == bom_code)
        .order_by(cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(100000)
    ).all()
    if not rows:
        return None
    root = next((row for row in rows if row.level == "1" and row.parent_code), rows[0])
    root_material = lookup_material_by_code(session, root.parent_code)
    root_info = material_payload_from_material(root_material) if root_material else {}
    return {
        "bom_code": bom_code,
        "bom_name": root.bom_name,
        "version": root.version,
        "root_code": root.parent_code,
        "root_name": root_info.get("name") or root.parent_name,
        "root_spec": root_info.get("spec") or root.parent_spec,
        "root_brand": root_info.get("brand", ""),
        "root_unit": root_info.get("unit", ""),
        "suggested_level": suggest_bom_level(rows),
        "source": "已有BOM数据库",
        "row_count": len(rows),
    }


def lookup_bom_material(session: Session, code: str) -> dict[str, Any] | None:
    material = lookup_material_by_code(session, code)
    require_selectable_material(material)
    parent_rows = session.scalars(
        select(BomItem)
        .where(bom_management_item_condition(), BomItem.parent_code == code)
        .order_by(cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(2000)
    ).all()
    child_rows = session.scalars(
        select(BomItem)
        .where(bom_management_item_condition(), BomItem.child_code == code)
        .order_by(cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        .limit(2000)
    ).all()

    payload: dict[str, Any] = {
        "code": code,
        "name": "",
        "spec": "",
        "brand": "",
        "unit": "",
        "level": "",
        "source": "",
        "matched_in_materials": False,
        "matched_in_bom": False,
        "parent_usage_count": len(parent_rows),
        "child_usage_count": len(child_rows),
    }
    sources = []
    if material:
        payload.update(material_payload_from_material(material))
        payload["matched_in_materials"] = True
        sources.append("物料数据库")
    if parent_rows:
        first = parent_rows[0]
        payload["name"] = payload["name"] or first.parent_name
        payload["spec"] = payload["spec"] or first.parent_spec
        payload["level"] = most_common_level(parent_rows)
        payload["matched_in_bom"] = True
        sources.append("已有BOM父项")
    elif child_rows:
        first = child_rows[0]
        payload["name"] = payload["name"] or first.child_name
        payload["spec"] = payload["spec"] or first.child_spec
        payload["brand"] = payload["brand"] or first.child_brand
        payload["unit"] = payload["unit"] or first.unit
        payload["level"] = next_level_from_child_rows(child_rows)
        payload["matched_in_bom"] = True
        sources.append("已有BOM子项")
    if not sources:
        return None
    payload["source"] = " / ".join(dict.fromkeys(sources))
    return payload


def lookup_material_by_code(session: Session, code: str) -> Material | None:
    value = clean_text(code)
    if not value:
        return None
    return session.scalar(select(Material).where(Material.code == value))


def require_selectable_material(material: Material | None) -> None:
    if material and material_status_is_inactive(material.material_status):
        raise HTTPException(status_code=400, detail=f"物料 {material.code} 状态为{material.material_status}，不可选择")


def apply_bom_child_master(
    session: Session,
    item: BomItem,
    *,
    required: bool,
    child_type: str = "auto",
) -> None:
    reference_type = clean_text(child_type).lower() or "auto"
    if reference_type not in {"auto", "material", "bom"}:
        raise HTTPException(status_code=400, detail="子级类型仅支持末端物料或模块BOM")
    material = lookup_material_by_code(session, item.child_code)
    require_selectable_material(material)
    module = find_active_bom_header(session, item.child_code)
    if reference_type == "material" and not material:
        raise HTTPException(status_code=400, detail=f"末端物料未在物料基础数据库中找到：{item.child_code}")
    if reference_type == "bom" and not module:
        raise HTTPException(status_code=400, detail=f"模块BOM未找到：{item.child_code}")
    if reference_type != "bom" and material:
        if required:
            item.unit = material.unit or DEFAULT_MATERIAL_UNIT
        synchronize_bom_material_attributes(session, [item])
        return
    if module:
        item.child_name = clean_text(module.parent_name or module.bom_name or module.structure_code)
        item.child_spec = clean_text(module.parent_spec)
        item.unit = clean_text(module.unit) or DEFAULT_MATERIAL_UNIT
        item.child_match_status = "BOM模块"
        return
    existing = lookup_bom_material(session, item.child_code)
    if existing:
        item.child_name = clean_text(existing.get("name"))
        item.child_spec = clean_text(existing.get("spec"))
        item.child_brand = clean_text(existing.get("brand"))
        item.unit = clean_text(existing.get("unit")) or DEFAULT_MATERIAL_UNIT
        item.child_match_status = "BOM模块"
        return
    synchronize_bom_material_attributes(session, [item])
    if required:
        raise HTTPException(status_code=400, detail=f"子项代码未在物料基础数据库或已有BOM中找到：{item.child_code}")


def material_payload_from_material(material: Material) -> dict[str, Any]:
    return {
        "code": material.code,
        "name": material.name,
        "spec": material.spec,
        "brand": material.brand,
        "unit": material.unit,
        "material_status": material.material_status,
        "review_status": material.review_status,
    }


def synchronize_bom_material_attributes(session: Session, rows: list[BomItem]) -> None:
    synchronize_bom_rows(session, rows)


def suggest_bom_level(rows: list[BomItem]) -> str:
    levels = [clean_text(row.level) for row in rows if clean_text(row.level)]
    if not levels:
        return "1"
    return Counter(levels).most_common(1)[0][0]


def most_common_level(rows: list[BomItem]) -> str:
    levels = [clean_text(row.level) for row in rows if clean_text(row.level)]
    return Counter(levels).most_common(1)[0][0] if levels else ""


def next_level_from_child_rows(rows: list[BomItem]) -> str:
    numeric_levels = []
    for row in rows:
        value = clean_text(row.level)
        if value.isdigit():
            numeric_levels.append(int(value))
    if not numeric_levels:
        return ""
    return str(min(numeric_levels) + 1)


def default_bom_code(session: Session) -> str:
    return session.scalar(
        select(BomItem.bom_code)
        .where(bom_active_item_condition(), BomItem.bom_code != "")
        .order_by(BomItem.bom_code)
        .limit(1)
    ) or ""


def build_bom_parent_list(rows: list[BomItem], bom_code: str) -> dict[str, Any]:
    grouped: dict[str, list[BomItem]] = defaultdict(list)
    child_codes = {row.child_code for row in rows if row.child_code}
    for row in rows:
        if row.parent_code:
            grouped[row.parent_code].append(row)

    parents = []
    for code, items in grouped.items():
        first = items[0]
        levels = [int(item.level) for item in items if clean_text(item.level).isdigit()]
        direct_children = {item.child_code or item.child_name for item in items if item.child_code or item.child_name}
        terminal_children = {
            item.child_code or item.child_name
            for item in items
            if (item.child_code or item.child_name) and item.child_code not in grouped
        }
        parents.append(
            {
                "parent_code": code,
                "parent_name": first.parent_name,
                "parent_spec": first.parent_spec,
                "level": str(min(levels)) if levels else "",
                "row_count": len(items),
                "direct_child_count": len(direct_children),
                "terminal_child_count": len(terminal_children),
                "has_children_bom": code in child_codes or code in grouped,
            }
        )
    parents.sort(key=lambda item: (int(item["level"]) if str(item["level"]).isdigit() else 999, item["parent_code"]))
    return {
        "bom_code": bom_code,
        "parents": parents,
        "total": len(parents),
    }


def bom_definition_index(rows: list[BomItem]) -> dict[str, list[BomItem]]:
    grouped: dict[str, list[BomItem]] = defaultdict(list)
    for row in rows:
        code = clean_text(row.bom_code) or clean_text(row.parent_code)
        if code:
            grouped[code].append(row)
    for items in grouped.values():
        items.sort(
            key=lambda item: (
                int(item.level) if clean_text(item.level).isdigit() else 999,
                clean_text(item.position),
                clean_text(item.child_code),
                item.id or 0,
            )
        )
    return grouped


def bom_export_definition_codes(
    rows: list[BomItem],
    root_code: str,
    terminal_module_codes: set[str] | None = None,
) -> set[str]:
    """Return the root and every module BOM that must travel with a multi-level export."""
    by_bom = bom_definition_index(rows)
    root = clean_text(root_code)
    if root not in by_bom:
        return {root} if root else set()
    terminal_codes = {clean_text(code) for code in (terminal_module_codes or set()) if clean_text(code)}
    result: set[str] = set()
    stack = [root]
    while stack:
        code = stack.pop()
        if code in result:
            continue
        result.add(code)
        for row in by_bom.get(code, []):
            child_code = clean_text(row.child_code)
            if child_code in by_bom and child_code not in terminal_codes:
                stack.append(child_code)
    return result


def bom_definition_header(code: str, rows: list[BomItem]) -> dict[str, Any]:
    if not rows:
        return {
            "bom_code": code,
            "bom_name": "",
            "version": "",
            "root_code": code,
            "root_name": "",
            "root_spec": "",
            "row_count": 0,
        }
    root = next((row for row in rows if clean_text(row.parent_code) == code), rows[0])
    return {
        "bom_code": code,
        "bom_name": clean_text(root.bom_name),
        "version": clean_text(root.version),
        "root_code": clean_text(root.parent_code) or code,
        "root_name": clean_text(root.parent_name),
        "root_spec": clean_text(root.parent_spec),
        "row_count": len(rows),
    }


def bom_status_display(rows: list[BomItem]) -> str:
    counts = Counter(clean_text(row.status) or "使用中" for row in rows)
    return " / ".join(f"{status} {count}" for status, count in sorted(counts.items())) or "无明细"


def build_bom_relationships(rows: list[BomItem], bom_code: str) -> dict[str, Any]:
    selected_code = clean_text(bom_code)
    by_bom = bom_definition_index(rows)
    selected_rows = by_bom.get(selected_code, [])

    parent_boms: dict[str, dict[str, Any]] = {}
    for row in rows:
        source_code = clean_text(row.bom_code) or clean_text(row.parent_code)
        if clean_text(row.child_code) != selected_code or not source_code or source_code == selected_code:
            continue
        relation = parent_boms.get(source_code)
        if relation is None:
            relation = {
                **bom_definition_header(source_code, by_bom.get(source_code, [])),
                "quantity": clean_text(row.quantity),
                "unit": clean_text(row.unit),
                "position": clean_text(row.position),
                "relation_count": 0,
            }
            parent_boms[source_code] = relation
        relation["relation_count"] += 1

    child_boms: dict[str, dict[str, Any]] = {}
    for row in selected_rows:
        child_code = clean_text(row.child_code)
        if not child_code or child_code == selected_code or child_code not in by_bom:
            continue
        relation = child_boms.get(child_code)
        if relation is None:
            header = bom_definition_header(child_code, by_bom[child_code])
            relation = {
                **header,
                "name": clean_text(row.child_name) or header["root_name"],
                "spec": clean_text(row.child_spec) or header["root_spec"],
                "quantity": clean_text(row.quantity),
                "unit": clean_text(row.unit),
                "position": clean_text(row.position),
                "relation_count": 0,
            }
            child_boms[child_code] = relation
        relation["relation_count"] += 1

    parent_rows = sorted(parent_boms.values(), key=lambda item: item["bom_code"])
    child_rows = sorted(child_boms.values(), key=lambda item: item["bom_code"])
    header = bom_definition_header(selected_code, selected_rows)
    return {
        "current": {
            **header,
            "exists": bool(selected_rows),
            "bom_type": "模块BOM" if parent_rows else "成品BOM",
            "parent_bom_count": len(parent_rows),
            "child_bom_count": len(child_rows),
            "direct_item_count": len(selected_rows),
            "status_display": bom_status_display(selected_rows),
            "direct_terminal_count": sum(
                clean_text(row.child_code) not in by_bom for row in selected_rows
            ),
        },
        "parent_boms": parent_rows,
        "child_boms": child_rows,
    }


BOM_MATERIAL_COLUMNS = [
    {"key": "child_code", "label": "物料代码"},
    {"key": "child_name", "label": "名称"},
    {"key": "child_spec", "label": "规格型号"},
    {"key": "child_description", "label": "描述"},
    {"key": "child_product_name", "label": "Product name"},
    {"key": "child_product_description", "label": "Product description"},
    {"key": "child_supplier", "label": "供应商"},
    {"key": "child_brand_en", "label": "Brand"},
]

BOM_MULTILEVEL_COLUMNS = [
    {"key": "level", "label": "层级"},
    *BOM_MATERIAL_COLUMNS,
    {"key": "quantity", "label": "单层用量"},
    {"key": "cumulative_quantity", "label": "累计用量"},
    {"key": "unit", "label": "计量单位"},
    {"key": "position", "label": "位号"},
    {"key": "remark", "label": "备注"},
    {"key": "child_match_status", "label": "主数据核对"},
]

BOM_MULTILEVEL_TEMPLATE_COLUMNS = BOM_MULTILEVEL_COLUMNS

BOM_COMPREHENSIVE_COLUMNS = [
    {"key": "serial_number", "label": "序号"},
    *BOM_MATERIAL_COLUMNS,
    {"key": "quantity_total", "label": "综合用量"},
    {"key": "unit", "label": "计量单位"},
    {"key": "module_type", "label": "模块类型"},
    {"key": "remark", "label": "备注"},
    {"key": "match_status", "label": "主数据核对"},
]


def build_bom_multilevel(
    rows: list[BomItem],
    bom_code: str,
    limit: int = 20000,
    terminal_module_codes: set[str] | None = None,
) -> dict[str, Any]:
    selected_code = clean_text(bom_code)
    by_bom = bom_definition_index(rows)
    output: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    module_codes: set[str] = set()
    terminal_codes: set[str] = set()
    collapsed_module_codes = {clean_text(code) for code in (terminal_module_codes or set()) if clean_text(code)}
    max_depth = 0

    exists = selected_code in by_bom
    if exists:
        stack: list[tuple[str, BomItem, Decimal | None, tuple[str, ...], frozenset[str], int]] = [
            (selected_code, row, Decimal("1"), (selected_code,), frozenset({selected_code}), 1)
            for row in reversed(by_bom.get(selected_code, []))
        ]
        while stack:
            current_bom, row, factor, path, visiting, depth = stack.pop()
            child_key = clean_text(row.child_code) or clean_text(row.child_name)
            if not child_key:
                continue
            quantity = parse_quantity_decimal(row.quantity)
            cumulative = factor * quantity if factor is not None and quantity is not None else None
            has_bom = child_key in by_bom
            is_cycle = has_bom and child_key in visiting
            module_as_terminal = has_bom and child_key in collapsed_module_codes
            node_type = "循环引用" if is_cycle else "模块BOM" if has_bom else "末级物料"
            current_path = path + (child_key,)
            path_text = " > ".join(current_path)
            max_depth = max(max_depth, depth)
            if has_bom:
                module_codes.add(child_key)
            else:
                terminal_codes.add(child_key)
            output.append(
                {
                    "row_id": row.id,
                    "level": depth,
                    "path": path_text,
                    "parent_bom_code": current_bom,
                    "parent_code": row.parent_code,
                    "child_code": row.child_code,
                    "child_name": row.child_name,
                    "child_spec": row.child_spec,
                    "child_brand": row.child_brand,
                    "child_description": getattr(row, "child_description", ""),
                    "child_product_name": getattr(row, "child_product_name", ""),
                    "child_product_description": getattr(row, "child_product_description", ""),
                    "child_supplier": getattr(row, "child_supplier", "") or row.child_brand,
                    "child_brand_en": getattr(row, "child_brand_en", ""),
                    "node_type": node_type,
                    "has_bom": has_bom,
                    "module_as_terminal": module_as_terminal,
                    "cycle": is_cycle,
                    "quantity": row.quantity,
                    "unit": row.unit,
                    "cumulative_quantity": format_decimal(cumulative) if cumulative is not None else "",
                    "cumulative_display": f"{format_decimal(cumulative)}{row.unit}" if cumulative is not None else "无法计算",
                    "position": row.position,
                    "status": row.status,
                    "child_match_status": row.child_match_status,
                    "remark": row.remark,
                }
            )
            if is_cycle:
                issues.append({"type": "循环引用", "path": path_text})
            elif has_bom and not module_as_terminal:
                next_visiting = visiting | {child_key}
                stack.extend(
                    (child_key, child_row, cumulative, current_path, next_visiting, depth + 1)
                    for child_row in reversed(by_bom.get(child_key, []))
                )
    header = bom_definition_header(selected_code, by_bom.get(selected_code, []))
    total_rows = len(output)
    return {
        **header,
        "exists": exists,
        "title": f"{selected_code} 多级BOM",
        "hint": "逐级展示模块与末级物料；累计用量按父子用量逐级相乘",
        "columns": BOM_MULTILEVEL_COLUMNS,
        "total": total_rows,
        "max_depth": max_depth,
        "structure_level_count": max_depth + 1 if exists else 0,
        "module_bom_count": len(module_codes),
        "terminal_count": len(terminal_codes),
        "issues": issues,
        "limited": total_rows > limit,
        "rows": output[:limit],
    }


def build_terminal_bom_summary(
    rows: list[BomItem],
    bom_code: str,
    parent_code: str = "",
    limit: int = 5000,
    terminal_module_codes: set[str] | None = None,
) -> dict[str, Any]:
    by_parent: dict[str, list[BomItem]] = defaultdict(list)
    child_codes = set()
    parent_names: dict[str, str] = {}
    for row in rows:
        if row.parent_code:
            by_parent[row.parent_code].append(row)
            parent_names.setdefault(row.parent_code, row.parent_name)
        if row.child_code:
            child_codes.add(row.child_code)
    for children in by_parent.values():
        children.sort(key=lambda item: (int(item.level) if clean_text(item.level).isdigit() else 999, item.position, item.child_code, item.id))

    root_codes = [parent_code] if parent_code else [
        row.parent_code for row in rows if row.level == "1" and row.parent_code
    ]
    if not root_codes:
        root_codes = [code for code in by_parent if code not in child_codes]
    root_codes = list(dict.fromkeys(root_codes))

    aggregate: dict[str, dict[str, Any]] = {}
    terminal_modules = {clean_text(code) for code in (terminal_module_codes or set()) if clean_text(code)}
    issues: list[dict[str, str]] = []
    for root in root_codes:
        collect_terminal_children(root, by_parent, aggregate, Decimal("1"), [root], issues, terminal_modules)

    items = list(aggregate.values())
    for item in items:
        numeric_totals = item.pop("_numeric_totals")
        text_quantities = item.pop("_text_quantities")
        statuses = item.pop("_statuses")
        modified_fields = item.pop("_modified_fields")
        source_items = item.pop("_source_items")
        if numeric_totals:
            item["quantities"] = [
                {"unit": unit, "quantity": format_decimal(quantity), "display": f"{format_decimal(quantity)}{unit}"}
                for unit, quantity in sorted(numeric_totals.items())
            ]
        else:
            item["quantities"] = [{"unit": "", "quantity": value, "display": value} for value in sorted(text_quantities)]
        item["quantity_display"] = " + ".join(entry["display"] for entry in item["quantities"])
        item["quantity_total"] = " + ".join(entry["quantity"] for entry in item["quantities"])
        item["unit"] = " + ".join(dict.fromkeys(entry["unit"] for entry in item["quantities"] if entry["unit"]))
        belong_modules = item.pop("_belong_modules")
        item["belong_module"] = "；".join(
            f"{code} / {name}" if name and name != code else code
            for code, name in sorted(belong_modules.items())
        )
        item["module_type"] = item["belong_module"]
        item["status"] = " / ".join(sorted(statuses))
        item["modified_fields"] = [field for field in BOM_ITEM_EDITABLE_FIELDS if field in modified_fields]
        item["parent_paths"] = sorted(item["parent_paths"])[:12]
        item["source_items"] = sorted(
            source_items.values(),
            key=lambda source: (source["bom_code"], source["parent_code"], source["row_id"] or 0),
        )
    items.sort(key=lambda item: (item["child_code"], item["child_name"]))
    for serial_number, item in enumerate(items, start=1):
        item["serial_number"] = serial_number
    return {
        "bom_code": bom_code,
        "parent_code": parent_code,
        "parent_name": parent_names.get(parent_code, "") if parent_code else "",
        "root_codes": root_codes,
        "terminal_count": len(items),
        "unmatched_count": sum(item.get("match_status") != "已匹配" for item in items),
        "issues": issues,
        "rows": items[:limit],
        "limited": len(items) > limit,
    }


def collect_terminal_children(
    parent_code: str,
    by_parent: dict[str, list[BomItem]],
    aggregate: dict[str, dict[str, Any]],
    factor: Decimal | None,
    path: list[str],
    issues: list[dict[str, str]],
    terminal_module_codes: set[str] | None = None,
) -> None:
    terminal_modules = terminal_module_codes or set()
    initial_path = tuple(path)
    stack: list[tuple[str, BomItem, Decimal | None, tuple[str, ...], frozenset[str]]] = [
        (parent_code, row, factor, initial_path, frozenset(initial_path))
        for row in reversed(by_parent.get(parent_code, []))
    ]
    while stack:
        current_parent, row, current_factor, current_path, visiting = stack.pop()
        quantity = parse_quantity_decimal(row.quantity)
        next_factor = current_factor * quantity if current_factor is not None and quantity is not None else None
        child_code = clean_text(row.child_code) or clean_text(row.child_name)
        child_path = current_path + (child_code,)
        if child_code in by_parent and child_code not in terminal_modules:
            if child_code in visiting:
                issues.append(
                    {
                        "type": "循环引用",
                        "code": child_code,
                        "path": " > ".join(child_path),
                    }
                )
                continue
            next_visiting = visiting | {child_code}
            stack.extend(
                (child_code, child_row, next_factor, child_path, next_visiting)
                for child_row in reversed(by_parent.get(child_code, []))
            )
            continue

        key = child_code or f"{normalize(row.child_name)}|{normalize(row.child_spec)}|{normalize(row.child_brand)}"
        item = aggregate.setdefault(
            key,
            {
                "child_code": row.child_code,
                "child_name": row.child_name,
                "child_spec": row.child_spec,
                "child_brand": row.child_brand,
                "child_description": getattr(row, "child_description", ""),
                "child_product_name": getattr(row, "child_product_name", ""),
                "child_product_description": getattr(row, "child_product_description", ""),
                "child_supplier": getattr(row, "child_supplier", "") or row.child_brand,
                "child_brand_en": getattr(row, "child_brand_en", ""),
                "unit": row.unit,
                "remark": row.remark,
                "match_status": row.child_match_status,
                "occurrence_count": 0,
                "parent_paths": set(),
                "_numeric_totals": defaultdict(lambda: Decimal("0")),
                "_text_quantities": set(),
                "_statuses": set(),
                "_modified_fields": set(),
                "_belong_modules": {},
                "_source_items": {},
            },
        )
        item["occurrence_count"] += 1
        item["parent_paths"].add(" > ".join(child_path))
        item["_belong_modules"][current_parent] = clean_text(row.parent_name)
        item["_statuses"].add(clean_text(row.status) or "使用中")
        item["_modified_fields"].update(getattr(row, "modified_fields", []) or [])
        item["_source_items"][row.id] = {
            "row_id": row.id,
            "bom_code": clean_text(row.bom_code) or current_parent,
            "parent_code": clean_text(row.parent_code) or current_parent,
            "parent_name": clean_text(row.parent_name),
            "child_code": clean_text(row.child_code),
            "quantity": clean_text(row.quantity),
            "unit": clean_text(row.unit),
            "remark": clean_text(row.remark),
            "status": clean_text(row.status) or "使用中",
            "path": " > ".join(child_path),
        }
        if next_factor is not None:
            item["_numeric_totals"][row.unit] += next_factor
        else:
            item["_text_quantities"].add(f"{row.quantity}{row.unit}".strip() or "1")


def terminal_module_codes(session: Session) -> set[str]:
    return {
        clean_text(code)
        for code in session.scalars(
            select(BomHeader.structure_code).where(
                BomHeader.module_as_terminal.is_(True),
                BomHeader.is_current.is_(True),
                BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            )
        ).all()
        if clean_text(code)
    }


def active_bom_module_codes(session: Session) -> set[str]:
    return {
        clean_text(code)
        for code in session.scalars(
            select(BomHeader.structure_code).where(
                BomHeader.is_current.is_(True),
                BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
            )
        ).all()
        if clean_text(code)
    }


def bom_summaries(
    session: Session,
    rows: list[Any] | None = None,
    include_pending: bool = False,
) -> list[dict[str, Any]]:
    if rows is None:
        condition = bom_management_item_condition() if include_pending else bom_active_item_condition()
        stored_rows = session.scalars(select(BomItem).where(condition).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.id)).all()
        rows = resolve_bom_rows(session, stored_rows)
    all_child_codes = {row.child_code for row in rows if row.child_code}
    grouped: dict[str, list[BomItem]] = defaultdict(list)
    for row in rows:
        if row.bom_code:
            grouped[row.bom_code].append(row)
    header_by_structure: dict[str, BomHeader] = {}
    header_query = select(BomHeader)
    if not include_pending:
        header_query = header_query.where(BomHeader.approval_status.in_(["已批准", "已导出"]))
    else:
        header_query = header_query.where(BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES))
    for header in session.scalars(header_query.order_by(BomHeader.id.desc())):
        header_by_structure.setdefault(header.structure_code, header)
    summaries = []
    for index, (bom_code, items) in enumerate(grouped.items()):
        levels = sorted({item.level for item in items if item.level}, key=lambda value: int(value) if value.isdigit() else 999)
        parent_codes = {item.parent_code for item in items if item.parent_code}
        child_codes = {item.child_code for item in items if item.child_code}
        root = next((item for item in items if item.parent_code == bom_code), items[0])
        header = header_by_structure.get(bom_code)
        summaries.append(
            {
                "header_id": header.id if header else None,
                "bom_code": bom_code,
                "kingdee_bom_code": header.kingdee_bom_code if header else "",
                "bom_name": root.bom_name,
                "version": root.version,
                "unit": header.unit if header else "",
                "bom_note": header.bom_note if header else "",
                "root_code": root.parent_code,
                "root_name": root.parent_name,
                "root_spec": root.parent_spec,
                "row_count": len(items),
                "material_count": len(parent_codes | child_codes),
                "levels": levels,
                "unmatched_count": sum(item.child_match_status != "已匹配" for item in items),
                "status_display": bom_status_display(items),
                "is_root": bom_code not in all_child_codes,
                "bom_category": (
                    header.bom_category if header and header.bom_category in ("finished", "module")
                    else "module" if clean_text(root.parent_code).startswith("2.")
                    else "finished" if clean_text(root.parent_code).startswith("9.")
                    else "module" if "模块" in clean_text(root.parent_name)
                    else "finished" if bom_code not in all_child_codes else "module"
                ),
                "color_index": index % 6,
            }
        )
    summaries.sort(key=lambda item: (not item["is_root"], item["bom_code"]))
    for index, item in enumerate(summaries):
        item["color_index"] = index % 6
    return summaries


BOM_DASHBOARD_RAW_COLUMNS = [
    {"key": "bom_code", "label": "BOM编码"},
    {"key": "bom_name", "label": "BOM名称"},
    {"key": "version", "label": "版本"},
    {"key": "parent_code", "label": "父项代码"},
    {"key": "parent_name", "label": "父项名称"},
    {"key": "child_code", "label": "子项代码"},
    {"key": "child_name", "label": "子项名称"},
    {"key": "child_spec", "label": "规格型号"},
    {"key": "child_brand", "label": "品牌"},
    {"key": "quantity", "label": "用量"},
    {"key": "unit", "label": "单位"},
    {"key": "level", "label": "层级"},
    {"key": "position", "label": "位号"},
    {"key": "status", "label": "状态"},
    {"key": "child_match_status", "label": "主数据核对"},
    {"key": "source_file", "label": "来源文件"},
]


def bom_dashboard_raw_row(row: BomItem) -> dict[str, Any]:
    return {
        "id": row.id,
        "bom_code": row.bom_code,
        "bom_name": row.bom_name,
        "version": row.version,
        "parent_code": row.parent_code,
        "parent_name": row.parent_name,
        "child_code": row.child_code,
        "child_name": row.child_name,
        "child_spec": row.child_spec,
        "child_brand": row.child_brand,
        "quantity": row.quantity,
        "unit": row.unit,
        "level": row.level,
        "position": row.position,
        "status": row.status,
        "child_match_status": row.child_match_status,
        "source_file": row.source_file,
    }


def bom_cycle_paths(rows: list[BomItem]) -> list[str]:
    parent_codes = {clean_text(row.parent_code) for row in rows if clean_text(row.parent_code)}
    graph: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        parent = clean_text(row.parent_code)
        child = clean_text(row.child_code)
        if parent and child and child in parent_codes:
            graph[parent].add(child)

    cycles: dict[tuple[str, ...], str] = {}
    state: dict[str, int] = {}
    for start_code in sorted(parent_codes):
        if state.get(start_code, 0):
            continue
        state[start_code] = 1
        path = [start_code]
        path_positions = {start_code: 0}
        stack: list[tuple[str, list[str], int]] = [
            (start_code, sorted(graph.get(start_code, set())), 0)
        ]
        while stack:
            node, children, index = stack[-1]
            if index >= len(children):
                stack.pop()
                state[node] = 2
                path_positions.pop(node, None)
                path.pop()
                continue
            child = children[index]
            stack[-1] = (node, children, index + 1)
            child_state = state.get(child, 0)
            if child_state == 0:
                state[child] = 1
                path_positions[child] = len(path)
                path.append(child)
                stack.append((child, sorted(graph.get(child, set())), 0))
                continue
            if child_state != 1 or child not in path_positions:
                continue
            cycle_nodes = path[path_positions[child]:] + [child]
            core = cycle_nodes[:-1]
            rotations = [tuple(core[index:] + core[:index]) for index in range(len(core))]
            signature = min(rotations) if rotations else tuple(cycle_nodes)
            cycles.setdefault(signature, " > ".join(cycle_nodes))
    return list(cycles.values())


def ensure_bom_structure_acyclic(rows: list[BomItem]) -> None:
    cycles = bom_cycle_paths(rows)
    if cycles:
        raise ValueError(f"BOM存在循环引用：{'；'.join(cycles[:5])}")


def build_bom_rule_issues(rows: list[BomItem]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []

    def append_issue(
        issue_type: str,
        risk_level: str,
        message: str,
        row: BomItem | None = None,
        *,
        bom_code: str = "",
        parent_code: str = "",
        child_code: str = "",
    ) -> None:
        issues.append(
            {
                "issue_type": issue_type,
                "risk_level": risk_level,
                "bom_code": bom_code or (row.bom_code if row else ""),
                "parent_code": parent_code or (row.parent_code if row else ""),
                "child_code": child_code or (row.child_code if row else ""),
                "child_name": row.child_name if row else "",
                "message": message,
                "source_file": row.source_file if row else "",
                "source_row": row.source_row if row else "",
            }
        )

    rows_by_bom: dict[str, list[BomItem]] = defaultdict(list)
    duplicate_rows: dict[tuple[str, ...], list[BomItem]] = defaultdict(list)
    for row in rows:
        rows_by_bom[clean_text(row.bom_code)].append(row)
        quantity = parse_quantity_decimal(row.quantity)
        if quantity is None or quantity <= 0:
            append_issue("数量无效", "高", f"用量“{clean_text(row.quantity) or '空白'}”不是有效正数", row)
        if not clean_text(row.unit):
            append_issue("单位缺失", "中", "子项计量单位未填写", row)
        if clean_text(row.parent_code) and clean_text(row.parent_code) == clean_text(row.child_code):
            append_issue("父子自引用", "高", "父项与子项代码相同，会形成循环结构", row)
        if clean_text(row.child_match_status) != "已匹配":
            append_issue("主数据未匹配", "高", f"子项主数据状态：{clean_text(row.child_match_status) or '未核对'}", row)
        child_key = clean_text(row.child_code) or normalize(row.child_name)
        if child_key:
            duplicate_key = (
                str(row.bom_header_id or "") or f"{clean_text(row.bom_code)}|{clean_text(row.version)}",
                clean_text(row.parent_code),
                clean_text(row.level) or "1",
                child_key,
            )
            duplicate_rows[duplicate_key].append(row)

    for bom_code, bom_rows in rows_by_bom.items():
        if bom_code and not any(clean_text(row.version) for row in bom_rows):
            append_issue("版本缺失", "中", "该BOM未维护版本号", bom_rows[0])

    for duplicate_group in duplicate_rows.values():
        if len(duplicate_group) > 1:
            item = duplicate_group[0]
            append_issue(
                "重复明细行",
                "高",
                f"同一模块第{clean_text(item.level) or '1'}层子物料代码重复 {len(duplicate_group)} 行，需合并用量后保留一行",
                item,
            )

    row_by_parent = {clean_text(row.parent_code): row for row in rows if clean_text(row.parent_code)}
    for path in bom_cycle_paths(rows):
        first_code = path.split(" > ", 1)[0]
        row = row_by_parent.get(first_code)
        append_issue("循环引用", "高", f"检测到BOM循环路径：{path}", row, parent_code=first_code)

    risk_order = {"高": 0, "中": 1, "低": 2}
    issues.sort(key=lambda item: (risk_order.get(item["risk_level"], 9), item["issue_type"], item["bom_code"], item["parent_code"]))
    return issues


def build_bom_dashboard_detail(
    session: Session,
    metric: str,
    include_pending: bool = False,
) -> dict[str, Any]:
    condition = bom_management_item_condition() if include_pending else bom_active_item_condition()
    stored_rows = session.scalars(select(BomItem).where(condition).order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.id)).all()
    rows = resolve_bom_rows(session, stored_rows)
    metric = clean_text(metric).casefold()
    common = {
        "rows": {
            "title": "BOM明细行",
            "hint": "当前数据库内的全部BOM组成明细",
            "columns": BOM_DASHBOARD_RAW_COLUMNS,
            "rows": [bom_dashboard_raw_row(row) for row in rows],
        },
        "unmatched": {
            "title": "待核对BOM明细",
            "hint": "子项物料尚未与物料主数据成功匹配的明细",
            "columns": BOM_DASHBOARD_RAW_COLUMNS,
            "rows": [bom_dashboard_raw_row(row) for row in rows if clean_text(row.child_match_status) != "已匹配"],
        },
        "status": {
            "title": "BOM状态明细",
            "hint": "按状态查看当前BOM明细，可用于识别禁用或待维护数据",
            "columns": BOM_DASHBOARD_RAW_COLUMNS,
            "rows": [bom_dashboard_raw_row(row) for row in sorted(rows, key=lambda item: (clean_text(item.status), item.bom_code, item.id))],
        },
    }
    if metric in common:
        data = common[metric]
    elif metric in ("boms", "finished", "module"):
        source_by_bom: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            if row.source_file:
                source_by_bom[row.bom_code].add(row.source_file)
        data = {
            "title": "BOM清单",
            "hint": "每个BOM一行，显示版本、根父项、层级及主数据核对情况",
            "columns": [
                {"key": "bom_code", "label": "BOM编码"},
                {"key": "bom_name", "label": "BOM名称"},
                {"key": "version", "label": "版本"},
                {"key": "root_code", "label": "根父项代码"},
                {"key": "root_name", "label": "根父项名称"},
                {"key": "row_count", "label": "明细行数"},
                {"key": "material_count", "label": "涉及物料数"},
                {"key": "levels", "label": "层级"},
                {"key": "unmatched_count", "label": "待核对行"},
                {"key": "source_file", "label": "来源文件"},
            ],
            "rows": [
                {
                    **summary,
                    "levels": "、".join(summary["levels"]),
                    "source_file": "；".join(sorted(source_by_bom.get(summary["bom_code"], set()))),
                }
                for summary in bom_summaries(session, rows)
                if metric == "boms" or summary["bom_category"] == metric
            ],
        }
        if metric != "boms":
            data["title"] = "成品BOM" if metric == "finished" else "模块BOM"
    elif metric == "assemblies":
        grouped: dict[str, list[BomItem]] = defaultdict(list)
        for row in rows:
            grouped[clean_text(row.bom_code)].append(row)
        assembly_rows = []
        for bom_code, items in grouped.items():
            if not bom_code:
                continue
            root = next((row for row in items if clean_text(row.parent_code) == bom_code), items[0])
            assembly_rows.append(
                {
                    "bom_code": bom_code,
                    "bom_name": root.bom_name,
                    "version": root.version,
                    "parent_code": root.parent_code,
                    "parent_name": root.parent_name,
                    "parent_spec": root.parent_spec,
                    "direct_child_count": len({row.child_code or normalize(row.child_name) for row in items}),
                    "row_count": len(items),
                    "match_status": root.parent_match_status,
                }
            )
        data = {
            "title": "独立装配体清单",
            "hint": "每个BOM的根父项及其直接组成规模",
            "columns": [
                {"key": "bom_code", "label": "BOM编码"},
                {"key": "bom_name", "label": "BOM名称"},
                {"key": "version", "label": "版本"},
                {"key": "parent_code", "label": "父项代码"},
                {"key": "parent_name", "label": "父项名称"},
                {"key": "parent_spec", "label": "规格型号"},
                {"key": "direct_child_count", "label": "直接子项数"},
                {"key": "row_count", "label": "明细行数"},
                {"key": "match_status", "label": "主数据核对"},
            ],
            "rows": assembly_rows,
        }
    elif metric == "components":
        grouped_components: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = clean_text(row.child_code) or f"{normalize(row.child_name)}|{normalize(row.child_spec)}|{normalize(row.child_brand)}"
            item = grouped_components.setdefault(
                key,
                {
                    "child_code": row.child_code,
                    "child_name": row.child_name,
                    "child_spec": row.child_spec,
                    "child_brand": row.child_brand,
                    "occurrence_count": 0,
                    "_boms": set(),
                    "_totals": defaultdict(lambda: Decimal("0")),
                    "_text_quantities": set(),
                    "_match_statuses": set(),
                },
            )
            item["occurrence_count"] += 1
            item["_boms"].add(row.bom_code)
            item["_match_statuses"].add(clean_text(row.child_match_status) or "未核对")
            quantity = parse_quantity_decimal(row.quantity)
            if quantity is None:
                item["_text_quantities"].add(f"{row.quantity}{row.unit}".strip())
            else:
                item["_totals"][row.unit] += quantity
        component_rows = []
        for item in grouped_components.values():
            numeric = [f"{format_decimal(value)}{unit}" for unit, value in sorted(item.pop("_totals").items())]
            text_values = sorted(value for value in item.pop("_text_quantities") if value)
            boms = sorted(value for value in item.pop("_boms") if value)
            statuses = item.pop("_match_statuses")
            item.update(
                {
                    "bom_count": len(boms),
                    "source_boms": "、".join(boms),
                    "quantity_display": " + ".join(numeric + text_values),
                    "match_status": "已匹配" if statuses == {"已匹配"} else "、".join(sorted(statuses)),
                }
            )
            component_rows.append(item)
        component_rows.sort(key=lambda item: (item["child_code"], item["child_name"]))
        data = {
            "title": "子项物料汇总",
            "hint": "按子项物料合并显示出现次数、涉及BOM和直接用量",
            "columns": [
                {"key": "child_code", "label": "子项代码"},
                {"key": "child_name", "label": "名称"},
                {"key": "child_spec", "label": "规格型号"},
                {"key": "child_brand", "label": "品牌"},
                {"key": "quantity_display", "label": "直接用量汇总"},
                {"key": "occurrence_count", "label": "出现次数"},
                {"key": "bom_count", "label": "涉及BOM数"},
                {"key": "source_boms", "label": "来源BOM"},
                {"key": "match_status", "label": "主数据核对"},
            ],
            "rows": component_rows,
        }
    elif metric == "rules":
        data = {
            "title": "BOM规则异常",
            "hint": "自动检查版本、用量、单位、重复行、主数据匹配、自引用和循环引用；仅提示，不改动原始数据",
            "columns": [
                {"key": "risk_level", "label": "风险等级"},
                {"key": "issue_type", "label": "异常类型"},
                {"key": "bom_code", "label": "BOM编码"},
                {"key": "parent_code", "label": "父项代码"},
                {"key": "child_code", "label": "子项代码"},
                {"key": "child_name", "label": "子项名称"},
                {"key": "message", "label": "检查说明"},
                {"key": "source_file", "label": "来源文件"},
                {"key": "source_row", "label": "源表行号"},
            ],
            "rows": build_bom_rule_issues(rows),
        }
    else:
        raise ValueError(f"不支持的BOM指标：{metric}")

    return {
        "metric": metric,
        "title": data["title"],
        "hint": data["hint"],
        "columns": data["columns"],
        "rows": data["rows"],
        "total": len(data["rows"]),
    }


def build_terminal_bom_export_data(summary: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for row in summary.get("rows", []):
        rows.append(
            {
                "serial_number": row.get("serial_number", len(rows) + 1),
                "child_code": row.get("child_code", ""),
                "child_name": row.get("child_name", ""),
                "child_spec": row.get("child_spec", ""),
                "child_description": row.get("child_description", ""),
                "child_product_name": row.get("child_product_name", ""),
                "child_product_description": row.get("child_product_description", ""),
                "child_supplier": row.get("child_supplier", "") or row.get("child_brand", ""),
                "child_brand_en": row.get("child_brand_en", ""),
                "quantity_total": row.get("quantity_total", row.get("quantity_display", "")),
                "unit": row.get("unit", ""),
                "belong_module": row.get("belong_module", ""),
                "module_type": row.get("module_type", ""),
                "remark": row.get("remark", ""),
                "status": row.get("status", ""),
                "match_status": row.get("match_status", ""),
            }
        )
    return {
        "metric": "terminal",
        "title": "综合BOM",
        "hint": f"{summary.get('bom_code', '')} 的末级物料汇总",
        "columns": BOM_COMPREHENSIVE_COLUMNS,
        "rows": rows,
        "total": len(rows),
    }


def bom_detail_workbook(data: dict[str, Any]) -> Workbook:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = re.sub(r'[:\\/?*\[\]]', "_", clean_text(data.get("title")) or "BOM数据")[:31]
    columns = data.get("columns", [])
    sheet.append([column.get("label", column.get("key", "")) for column in columns])
    for row in data.get("rows", []):
        values = []
        for column in columns:
            value = row.get(column.get("key", ""), "")
            if isinstance(value, (list, tuple, set)):
                value = "；".join(str(item) for item in value)
            elif isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)
            values.append(value)
        sheet.append(values)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    autofit_sheet(sheet)
    style_bom_table_sheet(sheet)
    for row_number in range(2, sheet.max_row + 1):
        sheet.row_dimensions[row_number].height = 20
    return workbook


def style_bom_table_sheet(sheet, *, header_row: int = 1) -> None:
    header_fill = PatternFill("solid", fgColor="17324D")
    header_font = Font(color="FFFFFF", bold=True)
    thin_border = Border(bottom=Side(style="thin", color="C9D6DF"))
    for cell in sheet[header_row]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin_border
    sheet.row_dimensions[header_row].height = 28
    for row in sheet.iter_rows(min_row=header_row + 1):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = thin_border


def bom_standard_template_data_version(materials: list[Any], rows: list[Any]) -> str:
    digest = hashlib.sha256()

    def add_values(*values: Any) -> None:
        for value in values:
            encoded = str(value if value is not None else "").encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)

    add_values(BOM_STANDARD_TEMPLATE_GENERATOR_VERSION)
    for material in materials:
        add_values(
            "material",
            material.code,
            material.name,
            material.spec,
            material.product_desc,
            material.brand,
            material.product_name,
            material.product_desc_en,
            material.brand_en,
            material.material_attr,
            material.unit,
        )
    for row in rows:
        add_values(
            "bom",
            row.bom_code,
            row.bom_name,
            row.version,
            row.parent_code,
            row.child_code,
            row.quantity,
            row.unit,
            row.level,
            row.position,
            row.status,
            row.remark,
        )
    return digest.hexdigest()[:20]


def append_bom_standard_headers(sheet, columns: list[dict[str, str]]) -> None:
    sheet.append([column["label"] for column in columns])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}1"
    style_bom_table_sheet(sheet)
    preferred_widths = {
        "序号": 8,
        "层级": 9,
        "物料代码": 20,
        "名称": 22,
        "规格型号": 26,
        "描述": 34,
        "Product name": 24,
        "Product description": 36,
        "供应商": 18,
        "Brand": 18,
        "单层用量": 12,
        "累计用量": 12,
        "综合用量": 12,
        "计量单位": 12,
        "模块类型": 20,
        "位号": 16,
        "备注": 24,
        "主数据核对": 14,
    }
    for index, column in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = preferred_widths.get(column["label"], 16)


def build_bom_standard_template_workbook(
    session: Session,
    *,
    material_master: list[Any] | None = None,
    bom_rows: list[Any] | None = None,
    data_version: str = "",
) -> Workbook:
    materials = material_master
    if materials is None:
        materials = list(session.scalars(select(Material).order_by(Material.code, Material.id)).all())
    rows = bom_rows
    if rows is None:
        stored_rows = session.scalars(
            select(BomItem)
            .where(bom_active_item_condition())
            .order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id)
        ).all()
        rows = resolve_bom_rows(session, stored_rows)
    version = data_version or bom_standard_template_data_version(materials, rows)

    workbook = Workbook()
    workbook.properties.keywords = f"BOM标准模板;data-version={version}"
    guide = workbook.active
    guide.title = "使用说明"
    guide.merge_cells("A1:H1")
    guide["A1"] = "BOM标准模板"
    guide["A1"].fill = PatternFill("solid", fgColor="17324D")
    guide["A1"].font = Font(color="FFFFFF", bold=True, size=16)
    guide["A1"].alignment = Alignment(horizontal="center", vertical="center")
    guide.row_dimensions[1].height = 34
    guide_rows = [
        ("适用范围", "成品BOM和模块BOM；层级数量不设上限。"),
        ("多级BOM", "按层级逐行填写父子结构；模块作为独立BOM维护，并由上级BOM引用。"),
        ("综合BOM", "仅填写或导出展开到末级物料后的合并用量。"),
        ("录入选择", "同一个文件只填写多级BOM或综合BOM其中一张明细表，另一张保持空白。"),
        ("模块文件名", "使用综合BOM录入模块时，文件名须为“父项物料代码-模块名称-规格型号.xlsx”。"),
        ("主数据规则", "名称、规格型号、描述、中英文名称、供应商、Brand和单位均按物料代码从后台物料数据库带出。"),
        ("导入流程", "请先将经授权导出的工作簿导入中转目录，再在BOM管理系统中选择导入。"),
        ("同步说明", "每次点击下载BOM标准模板时，BOM索引和物料数据库都会按平台当前数据库重新生成。"),
        ("更新时间", network_beijing_now().strftime("%Y-%m-%d %H:%M:%S")),
    ]
    for label, value in guide_rows:
        guide.append([label, value])
    guide.column_dimensions["A"].width = 18
    guide.column_dimensions["B"].width = 90
    for row in guide.iter_rows(min_row=2, max_col=2):
        row[0].font = Font(bold=True, color="17324D")
        row[0].fill = PatternFill("solid", fgColor="EAF1F7")
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    multilevel_sheet = workbook.create_sheet("多级BOM")
    append_bom_standard_headers(multilevel_sheet, BOM_MULTILEVEL_TEMPLATE_COLUMNS)

    comprehensive_sheet = workbook.create_sheet("综合BOM")
    append_bom_standard_headers(comprehensive_sheet, BOM_COMPREHENSIVE_COLUMNS)

    index_sheet = workbook.create_sheet("BOM索引")
    index_columns = [
        ("bom_code", "BOM代码"),
        ("kingdee_bom_code", "金蝶BOM代码"),
        ("root_code", "父项物料代码"),
        ("root_name", "父项名称"),
        ("bom_name", "BOM名称"),
        ("version", "版本"),
        ("bom_type", "BOM类型"),
        ("row_count", "直接子项数"),
        ("material_count", "物料种数"),
        ("unmatched_count", "待核对数"),
    ]
    index_sheet.append([label for _, label in index_columns])
    for item in bom_summaries(session, rows):
        item = {**item, "bom_type": "成品BOM" if item.get("is_root") else "模块BOM"}
        index_sheet.append([item.get(key, "") for key, _ in index_columns])
    index_sheet.freeze_panes = "A2"
    index_sheet.auto_filter.ref = index_sheet.dimensions
    autofit_sheet(index_sheet)
    style_bom_table_sheet(index_sheet)

    material_sheet = workbook.create_sheet("物料数据库")
    material_columns = [
        ("code", "物料代码"),
        ("name", "物料名称"),
        ("spec", "规格型号"),
        ("product_desc", "产品描述"),
        ("brand", "商品品牌"),
        ("product_name", "Product name"),
        ("product_desc_en", "Product description"),
        ("brand_en", "Brand"),
        ("material_attr", "物料属性"),
        ("unit", "计量单位"),
    ]
    material_sheet.append([label for _, label in material_columns])
    for material in materials:
        material_sheet.append([getattr(material, key, "") for key, _ in material_columns])
    material_sheet.freeze_panes = "A2"
    material_sheet.auto_filter.ref = material_sheet.dimensions
    autofit_sheet(material_sheet)
    style_bom_table_sheet(material_sheet)
    return workbook


def ensure_live_bom_standard_template(
    session: Session,
    target_path: Path | None = None,
) -> Path:
    target = Path(target_path or DEFAULT_BOM_STANDARD_TEMPLATE)
    materials = list(session.scalars(select(Material).order_by(Material.code, Material.id)).all())
    stored_rows = session.scalars(
        select(BomItem)
        .where(bom_active_item_condition())
        .order_by(BomItem.bom_code, cast(BomItem.level, Integer), BomItem.position, BomItem.id)
    ).all()
    rows = resolve_bom_rows(session, stored_rows)
    version = bom_standard_template_data_version(materials, rows)
    if target.is_file() and target.stat().st_size > 0:
        try:
            existing = load_workbook(target, read_only=True, data_only=True)
            keywords = clean_text(existing.properties.keywords)
            version_match = re.search(r"(?:^|;)data-version=([0-9a-f]+)(?:;|$)", keywords)
            existing_version = version_match.group(1) if version_match else ""
            existing.close()
            if clean_text(existing_version) == version:
                return target
        except (OSError, KeyError, ValueError):
            pass

    workbook = build_bom_standard_template_workbook(
        session,
        material_master=materials,
        bom_rows=rows,
        data_version=version,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}.{os.getpid()}.tmp.xlsx")
    try:
        workbook.save(temporary)
        os.replace(temporary, target)
    except PermissionError as exc:
        temporary.unlink(missing_ok=True)
        raise ValueError(f"BOM标准模板正在被占用，请关闭后重试：{target}") from exc
    finally:
        workbook.close()
    return target


def build_bom_tree(
    rows: list[BomItem],
    root_code: str = "",
    terminal_module_codes: set[str] | None = None,
) -> list[dict[str, Any]]:
    by_parent: dict[str, list[BomItem]] = defaultdict(list)
    parent_info: dict[str, dict[str, str]] = {}
    child_codes = set()
    for row in rows:
        if row.parent_code:
            by_parent[row.parent_code].append(row)
            parent_info.setdefault(
                row.parent_code,
                {
                    "code": row.parent_code,
                    "name": row.parent_name,
                    "spec": row.parent_spec,
                    "description": getattr(row, "parent_description", ""),
                    "product_name": getattr(row, "parent_product_name", ""),
                    "product_description": getattr(row, "parent_product_description", ""),
                    "supplier": getattr(row, "parent_supplier", ""),
                    "brand_en": getattr(row, "parent_brand_en", ""),
                    "bom_code": row.bom_code,
                    "match_status": row.parent_match_status,
                },
            )
        if row.child_code:
            child_codes.add(row.child_code)
    for items in by_parent.values():
        items.sort(key=lambda item: (int(item.level) if item.level.isdigit() else 999, item.position, item.child_code, item.id))
    root_codes = [clean_text(root_code)] if clean_text(root_code) in by_parent else []
    if not root_codes:
        root_codes = [row.parent_code for row in rows if row.level == "1" and row.parent_code and row.parent_code not in child_codes]
    if not root_codes:
        root_codes = [code for code in by_parent if code not in child_codes]
    seen_roots = []
    for code in root_codes:
        if code not in seen_roots:
            seen_roots.append(code)
    tree = []
    for code in seen_roots:
        info = parent_info.get(
            code,
            {"code": code, "name": "", "spec": "", "bom_code": code, "match_status": "未匹配"},
        )
        tree.append(build_bom_node(code, info, by_parent, set(), terminal_module_codes or set()))
    return tree


def build_bom_node(
    code: str,
    info: dict[str, str],
    by_parent: dict[str, list[BomItem]],
    path: set[str],
    terminal_module_codes: set[str],
) -> dict[str, Any]:
    if code in path:
        return {
            "code": code,
            "name": info.get("name", ""),
            "spec": info.get("spec", ""),
            "match_status": info.get("match_status", "未匹配"),
            "has_bom": True,
            "module_as_terminal": code in terminal_module_codes,
            "module_property_label": "模块（末端）" if code in terminal_module_codes else "模块",
            "children": [],
            "cycle": True,
        }
    root = {
        "code": code,
        "name": info.get("name", ""),
        "spec": info.get("spec", ""),
        "description": info.get("description", ""),
        "product_name": info.get("product_name", ""),
        "product_description": info.get("product_description", ""),
        "supplier": info.get("supplier", ""),
        "brand_en": info.get("brand_en", ""),
        "bom_code": info.get("bom_code", code),
        "match_status": info.get("match_status", "未匹配"),
        "quantity": "",
        "unit": "",
        "remark": "",
        "status": "",
        "modified_fields": [],
        "has_bom": True,
        "module_as_terminal": code in terminal_module_codes,
        "module_property_label": "模块（末端）" if code in terminal_module_codes else "模块",
        "children": [],
    }
    visiting = set(path)
    visiting.add(code)
    stack: list[dict[str, Any]] = [
        {"code": code, "node": root, "rows": by_parent.get(code, []), "index": 0}
    ]
    while stack:
        frame = stack[-1]
        if frame["index"] >= len(frame["rows"]):
            visiting.discard(frame["code"])
            stack.pop()
            continue
        row = frame["rows"][frame["index"]]
        frame["index"] += 1
        child_code = clean_text(row.child_code)
        has_bom = child_code in by_parent
        module_as_terminal = has_bom and child_code in terminal_module_codes
        child = {
            "code": row.child_code,
            "name": row.child_name,
            "spec": row.child_spec,
            "description": getattr(row, "child_description", ""),
            "product_name": getattr(row, "child_product_name", ""),
            "product_description": getattr(row, "child_product_description", ""),
            "supplier": getattr(row, "child_supplier", "") or row.child_brand,
            "brand_en": getattr(row, "child_brand_en", ""),
            "bom_code": row.child_code if has_bom else row.bom_code,
            "match_status": row.child_match_status,
            "has_bom": has_bom,
            "module_as_terminal": module_as_terminal,
            "module_property_label": (
                "模块（末端）" if module_as_terminal
                else "模块" if has_bom
                else "末级物料"
            ),
            "children": [],
            "row_id": row.id,
            "level": row.level,
            "quantity": row.quantity,
            "unit": row.unit,
            "position": row.position,
            "status": row.status,
            "remark": row.remark,
            "modified_fields": list(getattr(row, "modified_fields", []) or []),
            "modified_reason": (
                "批量新增，新增字段待复核" if row.source_sheet == "批量新增"
                else "手动新增，新增字段待复核" if row.source_file == "BOM页面手动新增"
                else ""
            ),
            "is_new_module": bool(has_bom and (
                row.source_sheet == "批量新增"
                or row.source_file == "BOM页面手动新增"
            )),
        }
        frame["node"]["children"].append(child)
        if not has_bom:
            continue
        if child_code in visiting:
            child["cycle"] = True
            continue
        visiting.add(child_code)
        stack.append(
            {"code": child_code, "node": child, "rows": by_parent.get(child_code, []), "index": 0}
        )
    return root


def build_bom_compare(rows_by_group: dict[str, list[BomItem]], compare_type: str = "bom_code") -> dict[str, Any]:
    sets: dict[str, set[str]] = {}
    payloads: dict[str, dict[str, dict[str, Any]]] = {}
    labels: dict[str, str] = {}
    for group_code, rows in rows_by_group.items():
        labels[group_code] = bom_compare_group_label(group_code, rows, compare_type)
        item_map = {}
        for row in rows:
            key = bom_component_key(row)
            if not key:
                continue
            item = item_map.setdefault(
                key,
                {
                    "key": key,
                    "child_code": row.child_code,
                    "child_name": row.child_name,
                    "child_spec": row.child_spec,
                    "child_brand": row.child_brand,
                    "quantity": "",
                    "unit": "",
                    "quantity_display": "",
                    "parent_code": row.parent_code,
                    "parent_name": row.parent_name,
                    "bom_code": row.bom_code,
                    "bom_name": row.bom_name,
                    "level": row.level,
                    "position": row.position,
                    "occurrences": [],
                },
            )
            item["occurrences"].append(
                {
                    "bom_code": row.bom_code,
                    "parent_code": row.parent_code,
                    "quantity": row.quantity,
                    "unit": row.unit,
                    "level": row.level,
                    "position": row.position,
                }
            )
            item["quantity"], item["unit"], item["quantity_display"] = summarize_bom_quantity(item["occurrences"])
        payloads[group_code] = item_map
        sets[group_code] = set(item_map)
    union_set = set().union(*sets.values()) if sets else set()
    common_set = set.intersection(*sets.values()) if sets else set()
    codes = list(rows_by_group)
    pairwise = []
    for index, left in enumerate(codes):
        for right in codes[index + 1:]:
            union = sets[left] | sets[right]
            common = sets[left] & sets[right]
            quantity_diff_count = sum(
                1
                for key in common
                if bom_quantity_key(payloads[left][key]) != bom_quantity_key(payloads[right][key])
            )
            quantity_match_count = len(common) - quantity_diff_count
            pairwise.append(
                {
                    "left": left,
                    "left_label": labels.get(left, left),
                    "right": right,
                    "right_label": labels.get(right, right),
                    "common_count": len(common),
                    "union_count": len(union),
                    "similarity_rate": round(len(common) / len(union) * 100, 2) if union else 100,
                    "quantity_difference_count": quantity_diff_count,
                    "quantity_match_rate": round(quantity_match_count / len(common) * 100, 2) if common else 100,
                }
            )
    only_in = []
    for code in codes:
        other = set().union(*(sets[item] for item in codes if item != code))
        diff = sorted(sets[code] - other)
        only_in.append(
            {
                "group_code": code,
                "label": labels.get(code, code),
                "bom_code": code,
                "count": len(diff),
                "items": [payloads[code][key] for key in diff[:200]],
            }
        )
    quantity_differences = []
    for key in sorted(common_set):
        values = {
            code: {
                "quantity": payloads[code][key].get("quantity", ""),
                "unit": payloads[code][key].get("unit", ""),
                "quantity_display": payloads[code][key].get("quantity_display", ""),
                "level": payloads[code][key].get("level", ""),
                "parent_code": payloads[code][key].get("parent_code", ""),
                "parent_name": payloads[code][key].get("parent_name", ""),
            }
            for code in codes
        }
        unique_values = {(normalize(value["quantity_display"] or value["quantity"]), normalize(value["unit"])) for value in values.values()}
        if len(unique_values) > 1:
            sample = next(payloads[code][key] for code in codes if key in payloads[code])
            quantity_differences.append({"item": sample, "values": values})
    quantity_match_count = len(common_set) - len(quantity_differences)
    return {
        "compare_type": compare_type,
        "compare_codes": codes,
        "labels": labels,
        "bom_codes": codes,
        "bom_count": len(codes),
        "union_count": len(union_set),
        "common_count": len(common_set),
        "similarity_rate": round(len(common_set) / len(union_set) * 100, 2) if union_set else 100,
        "quantity_difference_count": len(quantity_differences),
        "quantity_match_rate": round(quantity_match_count / len(common_set) * 100, 2) if common_set else 100,
        "pairwise": pairwise,
        "only_in": only_in,
        "quantity_differences": quantity_differences[:200],
    }


def bom_compare_group_label(code: str, rows: list[BomItem], compare_type: str) -> str:
    if not rows:
        return code
    first = rows[0]
    if compare_type == "parent_code":
        name = clean_text(first.parent_name)
        return f"{code} {name}".strip()
    name = clean_text(first.bom_name)
    return f"{code} {name}".strip()


def summarize_bom_quantity(occurrences: list[dict[str, Any]]) -> tuple[str, str, str]:
    cleaned = [
        (clean_text(item.get("quantity", "")), clean_text(item.get("unit", "")))
        for item in occurrences
        if clean_text(item.get("quantity", "")) or clean_text(item.get("unit", ""))
    ]
    if not cleaned:
        return "", "", ""
    if len(cleaned) == 1:
        quantity, unit = cleaned[0]
        return quantity, unit, f"{quantity}{unit}"

    totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    all_numeric = True
    for quantity, unit in cleaned:
        value = parse_quantity_decimal(quantity)
        if value is None:
            all_numeric = False
            break
        totals[unit] += value
    if all_numeric:
        if len(totals) == 1:
            unit, total = next(iter(totals.items()))
            quantity = format_decimal(total)
            return quantity, unit, f"{quantity}{unit}"
        display = " + ".join(f"{format_decimal(total)}{unit}" for unit, total in sorted(totals.items()))
        return display, "", display

    parts = []
    for quantity, unit in cleaned:
        display = f"{quantity}{unit}"
        if display not in parts:
            parts.append(display)
    display = " + ".join(parts)
    return display, "", display


def parse_quantity_decimal(value: str) -> Decimal | None:
    text = clean_text(value).replace(",", "")
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def format_decimal(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def bom_quantity_key(item: dict[str, Any]) -> tuple[str, str]:
    return (
        normalize(str(item.get("quantity_display") or item.get("quantity") or "")),
        normalize(str(item.get("unit") or "")),
    )


def bom_component_key(row: BomItem) -> str:
    if clean_text(row.child_code):
        return clean_text(row.child_code)
    fallback = "|".join([normalize(row.child_name), normalize(row.child_spec), normalize(row.child_brand)])
    return fallback.strip("|")


def bom_active_item_condition():
    active_header_ids = select(BomHeader.id).where(
        BomHeader.is_current.is_(True),
        BomHeader.approval_status.in_(["已批准", "已导出"]),
    )
    return or_(BomItem.bom_header_id.is_(None), BomItem.bom_header_id.in_(active_header_ids))


def bom_management_item_condition():
    management_header_ids = select(BomHeader.id).where(
        BomHeader.is_current.is_(True),
        BomHeader.approval_status.not_in(INACTIVE_BOM_STATUSES),
    )
    return or_(BomItem.bom_header_id.is_(None), BomItem.bom_header_id.in_(management_header_ids))


def bom_items_statement(
    query: str = "",
    bom_code: str = "",
    parent_code: str = "",
    status: str = "",
    view: str = "all",
    include_pending: bool = False,
):
    condition = bom_management_item_condition() if include_pending else bom_active_item_condition()
    stmt = select(BomItem).where(condition)
    if clean_text(query):
        text = f"%{clean_text(query)}%"
        stmt = stmt.where(
            or_(
                BomItem.bom_code.like(text),
                BomItem.bom_name.like(text),
                BomItem.parent_code.like(text),
                BomItem.parent_name.like(text),
                BomItem.parent_spec.like(text),
                BomItem.child_code.like(text),
                BomItem.child_name.like(text),
                BomItem.child_spec.like(text),
                BomItem.child_brand.like(text),
                BomItem.position.like(text),
                BomItem.remark.like(text),
            )
        )
    if clean_text(bom_code):
        stmt = stmt.where(BomItem.bom_code == clean_text(bom_code))
    if clean_text(parent_code):
        stmt = stmt.where(BomItem.parent_code == clean_text(parent_code))
    if clean_text(status):
        stmt = stmt.where(BomItem.status == clean_text(status))
    view = clean_text(view) or "all"
    if view == "top":
        stmt = stmt.where(BomItem.level == "1")
    elif view == "parents":
        stmt = stmt.where(BomItem.level.in_(["1", "2", "3"]))
    elif view == "children":
        parent_code_stmt = select(BomItem.parent_code).where(BomItem.parent_code != "")
        if clean_text(bom_code):
            parent_code_stmt = parent_code_stmt.where(BomItem.bom_code == clean_text(bom_code))
        stmt = stmt.where(BomItem.child_code != "", BomItem.child_code.not_in(parent_code_stmt))
    return stmt.order_by(
        BomItem.bom_code,
        cast(BomItem.level, Integer),
        BomItem.parent_code,
        BomItem.position,
        BomItem.child_code,
        BomItem.id,
    )


def bom_text(value: Any, default: str = "") -> str:
    text = clean_text(value)
    return text if text else default


def draft_data_text(value: Any, default: str = "") -> str:
    """Return meaningful draft data, excluding common template placeholders."""
    text = bom_text(value)
    return default if text in {"0", "/"} else (text or default)


def sheet_has_kingdee_bom_layout(sheet: Any) -> bool:
    markers = {
        bom_text(sheet.cell(row_index, 1).value)
        for row_index in range(1, min(sheet.max_row or 0, 20) + 1)
    }
    return any(value.startswith("[P]") for value in markers) and any(value.startswith("[D]") for value in markers)


def read_kingdee_bom_definitions(workbook: Any, source_file: str) -> BomImportPackage:
    definitions: list[BomImportDefinition] = []
    skipped = 0
    for sheet in workbook.worksheets:
        if not sheet_has_kingdee_bom_layout(sheet):
            continue
        product_marker = next(
            row_index
            for row_index in range(1, min(sheet.max_row or 0, 30) + 1)
            if bom_text(sheet.cell(row_index, 1).value).startswith("[P]")
        )
        material_marker = next(
            row_index
            for row_index in range(product_marker + 1, min(sheet.max_row or 0, 40) + 1)
            if bom_text(sheet.cell(row_index, 1).value).startswith("[D]")
        )
        product_row = product_marker + 2
        values = [bom_text(sheet.cell(product_row, column).value) for column in range(1, 14)]
        if not any(values[:4]):
            skipped += 1
            continue
        kingdee_code, structure_code, parent_name, parent_spec, unit = values[:5]
        product_quantity = values[5] or "1"
        yield_rate = values[6] or "100"
        version = values[7] or "001"
        use_status = values[8] or "未使用"
        type_code = values[9] or "0"
        audit_status = values[10] or "未审核"
        template_remark = values[11] or "30"
        jump_layer = values[12]
        approved = audit_status == "已审核" and use_status == "使用"
        header = BomHeaderDraft(
            structure_code=structure_code,
            kingdee_bom_code=kingdee_code,
            bom_name=f"{structure_code} {parent_name} BOM".strip(),
            parent_name=parent_name,
            parent_spec=parent_spec,
            unit=unit,
            product_quantity=product_quantity,
            yield_rate=yield_rate,
            version=version,
            use_status=use_status,
            type_code=type_code,
            audit_status=audit_status,
            template_remark=template_remark,
            jump_layer=jump_layer,
            approval_status="已批准" if approved else "待审批",
            source_type="系统BOM",
            source_format="金蝶系统BOM",
            source_file=source_file,
            source_sheet=sheet.title,
        )
        items: list[BomItem] = []
        for row_number in range(material_marker + 2, (sheet.max_row or 0) + 1):
            row_values = [bom_text(sheet.cell(row_number, column).value) for column in range(1, 22)]
            if not any(row_values):
                skipped += 1
                continue
            child_code, child_name, child_spec, child_unit, quantity = row_values[:5]
            if not any((child_code, child_name, child_spec)):
                skipped += 1
                continue
            items.append(
                bom_item_from_payload(
                    BomItemRequest(
                        bom_code=structure_code,
                        bom_name=header.bom_name,
                        version=version,
                        parent_code=structure_code,
                        parent_name=parent_name,
                        parent_spec=parent_spec,
                        child_code=child_code,
                        child_name=child_name,
                        child_spec=child_spec,
                        quantity=quantity or "1",
                        unit=child_unit,
                        level="1",
                        position=row_values[7],
                        status="使用中" if approved else "待维护",
                        remark=row_values[17],
                    ),
                    source_file=source_file,
                    source_sheet=sheet.title,
                    source_row=row_number,
                )
            )
        definitions.append(BomImportDefinition(header=header, items=items))
    if not definitions:
        raise ValueError("未识别到金蝶系统BOM数据")
    return BomImportPackage(
        source_format="金蝶系统BOM",
        definitions=definitions,
        skipped_rows=skipped,
        sheet_names=[definition.header.source_sheet for definition in definitions],
    )


def sheet_has_finished_multilevel_bom(sheet: Any) -> bool:
    headers = [bom_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())]
    header_set = set(headers)
    if sheet.title != "多级BOM" and not {"层级", "物料代码", "单层用量"}.issubset(header_set):
        return False
    level_index = next((headers.index(name) for name in ("层级", "BOM层级") if name in header_set), None)
    code_index = next((headers.index(name) for name in ("物料代码", "代码") if name in header_set), None)
    if level_index is None or code_index is None:
        return False
    return any(
        level_index < len(row)
        and code_index < len(row)
        and bom_text(row[level_index]).isdigit()
        and bool(bom_text(row[code_index]))
        for row in sheet.iter_rows(min_row=2, values_only=True)
    )


def workbook_has_finished_multilevel_bom(workbook: Any) -> bool:
    return any(sheet_has_finished_multilevel_bom(sheet) for sheet in workbook.worksheets)


def read_finished_multilevel_bom(workbook: Any, source_file: str) -> BomImportPackage:
    sheet = next(
        sheet
        for sheet in workbook.worksheets
        if sheet_has_finished_multilevel_bom(sheet)
    )
    headers = [bom_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())]
    columns = {header: index for index, header in enumerate(headers) if header}

    def value(row: tuple[Any, ...], *names: str) -> str:
        for name in names:
            index = columns.get(name)
            if index is not None and index < len(row):
                result = bom_text(row[index])
                if result:
                    return result
        return ""

    nodes_by_level: dict[int, dict[str, str]] = {}
    definitions_by_code: dict[str, BomImportDefinition] = {}
    skipped = 0
    for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        level_text = value(row, "层级", "BOM层级")
        code = value(row, "物料代码", "代码")
        name = value(row, "名称", "物料名称")
        if not level_text.isdigit():
            if any(bom_text(cell) for cell in row):
                skipped += 1
            continue
        level = int(level_text)
        node = {
            "code": code,
            "name": name,
            "spec": value(row, "规格型号"),
            "unit": value(row, "单位", "计量单位"),
            "brand": value(row, "供应商", "商品品牌", "Brand"),
            "quantity": value(row, "单层用量", "用量", "数量") or "1",
            "remark": value(row, "备注"),
        }
        if not code and level <= 1:
            if any(bom_text(cell) for cell in row):
                skipped += 1
            continue
        for old_level in [item for item in nodes_by_level if item >= level]:
            nodes_by_level.pop(old_level, None)
        if level > 1:
            parent_level = max(
                (
                    item
                    for item in nodes_by_level
                    if item < level and nodes_by_level[item].get("code")
                ),
                default=0,
            )
            parent = nodes_by_level.get(parent_level)
            if parent:
                if not code:
                    node["remark"] = "；".join(
                        part for part in (node["remark"], "物料代码缺失，待补充") if part
                    )
                definition = definitions_by_code.get(parent["code"])
                if definition is None:
                    header = BomHeaderDraft(
                        structure_code=parent["code"],
                        bom_name=f"{parent['code']} {parent['name']} BOM".strip(),
                        parent_name=parent["name"],
                        parent_spec=parent["spec"],
                        unit=parent["unit"],
                        approval_status="待审批",
                        source_type="手动导入",
                        source_format="成品多级BOM",
                        source_file=source_file,
                        source_sheet=sheet.title,
                    )
                    definition = BomImportDefinition(header=header)
                    definitions_by_code[parent["code"]] = definition
                definition.items.append(
                    bom_item_from_payload(
                        BomItemRequest(
                            bom_code=parent["code"],
                            bom_name=definition.header.bom_name,
                            version=definition.header.version,
                            parent_code=parent["code"],
                            parent_name=parent["name"],
                            parent_spec=parent["spec"],
                            child_code=node["code"],
                            child_name=node["name"],
                            child_spec=node["spec"],
                            child_brand=node["brand"],
                            quantity=node["quantity"],
                            unit=node["unit"],
                            level="1",
                            position=str(len(definition.items) + 1),
                            status="待维护",
                            remark=node["remark"],
                        ),
                        source_file=source_file,
                        source_sheet=sheet.title,
                        source_row=row_number,
                    )
                )
        nodes_by_level[level] = node
    if not definitions_by_code:
        raise ValueError("多级BOM中未识别到父子关系")
    return BomImportPackage(
        source_format="成品多级BOM",
        definitions=list(definitions_by_code.values()),
        skipped_rows=skipped,
        sheet_names=[sheet.title],
    )


def sheet_has_module_comprehensive_bom(sheet: Any) -> bool:
    headers = [bom_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())]
    header_set = set(headers)
    if sheet.title != "综合BOM" or "物料代码" not in header_set:
        return False
    if not {"综合用量", "单位用量"}.intersection(header_set):
        return False
    code_index = headers.index("物料代码")
    return any(
        code_index < len(row) and bool(bom_text(row[code_index]))
        for row in sheet.iter_rows(min_row=2, values_only=True)
    )


def workbook_has_module_comprehensive_bom(workbook: Any) -> bool:
    return any(sheet_has_module_comprehensive_bom(sheet) for sheet in workbook.worksheets)


def module_parent_from_filename(source_file: str) -> tuple[str, str, str]:
    stem = re.sub(r"BOM$", "", Path(source_file).stem, flags=re.I).strip(" -_")
    match = re.match(r"^(?P<code>[^-]+)-(?P<name>.+)-(?P<spec>[A-Za-z]{1,12}\d.*)$", stem)
    if not match:
        raise ValueError("模块BOM文件名需包含“父项代码-模块名称-规格型号”")
    return bom_text(match.group("code")), bom_text(match.group("name")), bom_text(match.group("spec"))


def read_module_comprehensive_bom(workbook: Any, source_file: str) -> BomImportPackage:
    structure_code, parent_name, parent_spec = module_parent_from_filename(source_file)
    sheet = next(sheet for sheet in workbook.worksheets if sheet_has_module_comprehensive_bom(sheet))
    headers = [bom_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())]
    columns = {header: index for index, header in enumerate(headers) if header}

    def value(row: tuple[Any, ...], *names: str) -> str:
        for name in names:
            index = columns.get(name)
            if index is not None and index < len(row):
                result = bom_text(row[index])
                if result:
                    return result
        return ""

    header = BomHeaderDraft(
        structure_code=structure_code,
        bom_name=f"{structure_code} {parent_name} BOM".strip(),
        parent_name=parent_name,
        parent_spec=parent_spec,
        approval_status="待审批",
        source_type="手动导入",
        source_format="模块综合BOM",
        source_file=source_file,
        source_sheet=sheet.title,
    )
    items: list[BomItem] = []
    skipped = 0
    for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        child_code = value(row, "物料代码", "代码")
        child_name = value(row, "名称", "物料名称")
        child_spec = value(row, "规格型号")
        if not any((child_code, child_name, child_spec)):
            if any(bom_text(cell) for cell in row):
                skipped += 1
            continue
        items.append(
            bom_item_from_payload(
                BomItemRequest(
                    bom_code=structure_code,
                    bom_name=header.bom_name,
                    version=header.version,
                    parent_code=structure_code,
                    parent_name=parent_name,
                    parent_spec=parent_spec,
                    child_code=child_code,
                    child_name=child_name,
                    child_spec=child_spec,
                    child_brand=value(row, "供应商", "商品品牌", "Brand"),
                    quantity=value(row, "综合用量", "单位用量", "用量", "数量") or "1",
                    unit=value(row, "单位", "计量单位"),
                    level="1",
                    position=value(row, "序号") or str(len(items) + 1),
                    status="待维护",
                    remark=value(row, "备注"),
                ),
                source_file=source_file,
                source_sheet=sheet.title,
                source_row=row_number,
            )
        )
    if not items:
        raise ValueError("模块综合BOM中没有可导入明细")
    return BomImportPackage(
        source_format="模块综合BOM",
        definitions=[BomImportDefinition(header=header, items=items)],
        skipped_rows=skipped,
        sheet_names=[sheet.title],
    )


def draft_module_slug(value: Any) -> str:
    text = bom_text(value)
    text = re.sub(r"BOM$", "", text, flags=re.I)
    text = re.sub(r"[（(]", ".", text)
    text = re.sub(r"[）)]", "", text)
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff.]+", ".", text)
    text = re.sub(r"\.{2,}", ".", text).strip(".")
    return text or "未命名"


def draft_metadata_value(sheet: Any, *labels: str) -> str:
    expected = {normalize_bom_header(label) for label in labels}
    for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 0, 3), values_only=True):
        values = list(row)
        for index, value in enumerate(values[:-1]):
            if normalize_bom_header(value) not in expected:
                continue
            candidate = bom_text(values[index + 1])
            # Cached XLOOKUP results in the source workbook are often zero
            # when the workbook was not recalculated before it was saved.
            if candidate in {"0", "#N/A", "#VALUE!"}:
                continue
            return candidate
    return ""


def sheet_has_draft_module_bom(sheet: Any) -> bool:
    if (sheet.max_row or 0) < 3:
        return False
    header_row = None
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=min(sheet.max_row, 10), values_only=True),
        start=1,
    ):
        fields = set(resolve_bom_headers([bom_text(value) for value in row]).values())
        if {"child_code", "child_name", "child_spec"}.intersection(fields) and "quantity" in fields:
            header_row = row_index
            break
    if header_row is None or header_row <= 1:
        return False
    first_rows = [
        normalize_bom_header(value)
        for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    ]
    return bool({"父级物料代码", "bom编号"}.intersection(first_rows))


def workbook_has_draft_module_bom(workbook: Any) -> bool:
    return any(sheet_has_draft_module_bom(sheet) for sheet in workbook.worksheets)


def draft_item_signature(item: BomItem) -> tuple[str, ...]:
    return tuple(
        bom_text(getattr(item, field, ""))
        for field in (
            "child_code", "child_name", "child_spec", "child_brand",
            "child_description", "child_product_name", "child_product_description",
            "child_supplier", "child_brand_en", "quantity", "unit", "level",
            "position", "status", "remark",
        )
    )


def draft_definition_signature(definition: BomImportDefinition) -> tuple[tuple[str, ...], ...]:
    return tuple(draft_item_signature(item) for item in definition.items)


def merge_bom_remarks(*remarks: str) -> str:
    parts: list[str] = []
    for remark in remarks:
        for part in clean_text(remark).split("；"):
            text = clean_text(part)
            if text and text not in parts:
                parts.append(text)
    return "；".join(parts)


def consolidate_draft_definition_items(definition: BomImportDefinition) -> int:
    """Keep one child code per parent and level in a draft module BOM."""
    kept: list[BomItem] = []
    item_by_key: dict[tuple[str, str], BomItem] = {}
    duplicate_count = 0
    for item in definition.items:
        child_code = clean_text(item.child_code)
        level = clean_text(item.level) or "1"
        if not child_code:
            kept.append(item)
            continue
        key = (level, child_code)
        previous = item_by_key.get(key)
        if previous is None:
            item_by_key[key] = item
            kept.append(item)
            continue
        previous_quantity = parse_quantity_decimal(previous.quantity)
        current_quantity = parse_quantity_decimal(item.quantity)
        if previous_quantity is None or current_quantity is None:
            raise ValueError(
                f"模块BOM {definition.header.structure_code} 第{level}层子物料代码重复，"
                f"且用量无法合并：{child_code}"
            )
        previous.quantity = format_decimal(previous_quantity + current_quantity)
        previous.remark = merge_bom_remarks(previous.remark, item.remark)
        duplicate_count += 1
    definition.items = kept
    return duplicate_count


def deduplicate_bom_definitions(
    definitions: list[BomImportDefinition],
    skipped_rows: int = 0,
) -> BomImportPackage:
    kept: list[BomImportDefinition] = []
    seen: set[tuple[str, str]] = set()
    duplicate_count = 0
    for definition in definitions:
        skipped_rows += consolidate_draft_definition_items(definition)
        code = bom_text(definition.header.structure_code)
        # A BOM source does not create a version. One module code represents
        # one current module BOM; explicit version cloning is handled elsewhere.
        identity = ("draft" if code.startswith("DRAFT.") else "module", code)
        if identity in seen:
            duplicate_count += 1
            skipped_rows += len(definition.items) or 1
            continue
        seen.add(identity)
        kept.append(definition)
    return BomImportPackage(
        source_format=kept[0].header.source_format if kept else "",
        definitions=kept,
        skipped_rows=skipped_rows,
        sheet_names=list(dict.fromkeys(
            definition.header.source_sheet
            for definition in kept
            if definition.header.source_sheet
        )),
    )


def read_draft_module_bom_definitions(workbook: Any, source_file: str) -> BomImportPackage:
    definitions: list[BomImportDefinition] = []
    skipped = 0
    file_slug = draft_module_slug(Path(source_file).stem)
    for sheet in workbook.worksheets:
        if not sheet_has_draft_module_bom(sheet):
            continue
        header_row, header_values = next(
            (
                (row_index, [bom_text(value) for value in row])
                for row_index, row in enumerate(
                    sheet.iter_rows(min_row=1, max_row=min(sheet.max_row, 10), values_only=True),
                    start=1,
                )
                if {"child_code", "child_name", "child_spec"}.intersection(
                    resolve_bom_headers([bom_text(value) for value in row]).values()
                ) and "quantity" in resolve_bom_headers([bom_text(value) for value in row]).values()
            ),
            (0, []),
        )
        if not header_row:
            continue
        field_by_column = resolve_bom_headers(header_values)

        def value(row: tuple[Any, ...], *fields: str) -> str:
            for field in fields:
                index = next((i for i, resolved in field_by_column.items() if resolved == field), None)
                if index is not None and index < len(row):
                    candidate = bom_text(row[index])
                    if candidate:
                        return candidate
            return ""

        structure_code = draft_metadata_value(sheet, "父级物料代码", "父项物料代码", "BOM代码")
        parent_name = draft_metadata_value(sheet, "名称", "父项名称", "父级物料名称") or bom_text(sheet.title)
        parent_spec = draft_metadata_value(sheet, "规格型号", "父项规格型号")
        kingdee_bom_code = draft_metadata_value(sheet, "BOM编号", "金蝶BOM代码")
        if not structure_code:
            structure_code = f"DRAFT.{file_slug}.{draft_module_slug(sheet.title)}"
        header = BomHeaderDraft(
            structure_code=structure_code,
            kingdee_bom_code=kingdee_bom_code,
            bom_name=f"{structure_code} {parent_name} BOM".strip(),
            parent_name=parent_name,
            parent_spec=parent_spec,
            use_status="未使用",
            version=draft_metadata_value(sheet, "版本", "版本号") or "001",
            approval_status="待审批",
            source_type="手动导入",
            source_format="草稿模块BOM",
            source_file=source_file,
            source_sheet=sheet.title,
        )
        items: list[BomItem] = []
        for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
            # Draft BOMs are authoritative only for code, quantity and remark.
            # Template rows may contain formulas, zeros and default units, but
            # without a code they are not BOM items.
            child_code = draft_data_text(value(row, "child_code"))
            if not child_code:
                if any(bom_text(cell) for cell in row):
                    skipped += 1
                continue
            item = bom_item_from_payload(
                BomItemRequest(
                    bom_code=structure_code,
                    bom_name=header.bom_name,
                    version=header.version,
                    parent_code=structure_code,
                    parent_name=parent_name,
                    parent_spec=parent_spec,
                    child_code=child_code,
                    child_name="",
                    child_spec="",
                    child_brand="",
                    quantity=value(row, "quantity") or "1",
                    unit="",
                    level="1",
                    position=value(row, "position") or str(len(items) + 1),
                    status="未使用",
                    remark=draft_data_text(value(row, "remark")),
                ),
                source_file=source_file,
                source_sheet=sheet.title,
                source_row=row_number,
            )
            items.append(item)
        if not items:
            skipped += 1
            continue
        definitions.append(BomImportDefinition(header=header, items=items))
    if not definitions:
        raise ValueError("未识别到草稿模块BOM数据")
    package = deduplicate_bom_definitions(definitions, skipped)
    package.source_format = "草稿模块BOM"
    return package


def _build_recreated_draft_module_bom_workbook(definitions: list[dict[str, Any]]) -> Workbook:
    workbook = Workbook()
    workbook.remove(workbook.active)
    used_sheet_names: set[str] = set()
    headers = [
        "序号", "物料代码", "名称", "规格型号", "描述", "Product name",
        "Product description", "供应商", "Brand", "单位", "单位用量", "备注",
    ]
    for definition in definitions:
        structure_code = bom_text(definition.get("structure_code")) or "DRAFT"
        parent_name = bom_text(definition.get("parent_name"))
        title = bom_text(definition.get("bom_name")) or f"{structure_code} {parent_name} BOM".strip()
        title = re.sub(r'[:\\/?*\[\]]', "_", title)[:31] or "模块BOM"
        base_title = title
        suffix_number = 1
        while title in used_sheet_names:
            suffix = f"_{suffix_number}"
            title = f"{base_title[:31 - len(suffix)]}{suffix}"
            suffix_number += 1
        used_sheet_names.add(title)
        sheet = workbook.create_sheet(title)
        structure_value = bom_text(definition.get("structure_code"))
        kingdee_code = bom_text(definition.get("kingdee_bom_code"))
        sheet.append([
            None, "父级物料代码", structure_value, "名称", None,
            "规格型号", None, "BOM编号", kingdee_code, None, None, None,
        ])
        sheet["E1"] = '=_xlfn.XLOOKUP(C1,[1]物料!$A:$A,[1]物料!$B:$B)'
        sheet["G1"] = '=_xlfn.XLOOKUP(C1,[1]物料!$A:$A,[1]物料!$C:$C)'
        sheet.append(headers)
        detail_rows = list(definition.get("rows", []))
        for row_number in range(3, max(104, len(detail_rows) + 2) + 1):
            sheet.cell(row_number, 1).value = f'=IF(B{row_number}<>0,ROW()-2,"")'
            array_formula = ArrayFormula(
                ref=f"C{row_number}:J{row_number}",
                text='=_xlfn.XLOOKUP(_xlfn.SINGLE(B:B),[1]物料!$A:$A,[1]物料!$B:$I,"")',
            )
            sheet.cell(row_number, 3).value = array_formula
            if row_number - 3 >= len(detail_rows):
                continue
            row = detail_rows[row_number - 3]
            sheet.cell(row_number, 2).value = bom_text(row.get("child_code"))
            quantity = row.get("quantity")
            if isinstance(quantity, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", quantity.strip()):
                quantity = float(quantity) if "." in quantity else int(quantity)
            sheet.cell(row_number, 11).value = (
                quantity if isinstance(quantity, (int, float)) else bom_text(quantity) or "1"
            )
            sheet.cell(row_number, 12).value = bom_text(row.get("remark"))
        sheet.freeze_panes = "A5"
        sheet.auto_filter.ref = f"A2:L{max(sheet.max_row, 104)}"
        style_bom_table_sheet(sheet, header_row=2)
        for cell in sheet[1]:
            cell.alignment = Alignment(vertical="center")
            if bom_text(cell.value) in {"父级物料代码", "名称", "规格型号", "BOM编号"}:
                cell.font = Font(bold=True, color="17324D")
                cell.fill = PatternFill("solid", fgColor="EAF1F7")
        sheet.row_dimensions[1].height = 24
        for row_number in range(2, max(sheet.max_row, 104) + 1):
            sheet.row_dimensions[row_number].height = 16.5
        sheet.column_dimensions["A"].width = 7
        sheet.column_dimensions["B"].width = 18
        sheet.column_dimensions["C"].width = 22
        sheet.column_dimensions["D"].width = 24
        sheet.column_dimensions["E"].width = 30
        sheet.column_dimensions["F"].width = 24
        sheet.column_dimensions["G"].width = 32
        sheet.column_dimensions["H"].width = 14
        sheet.column_dimensions["I"].width = 13
        sheet.column_dimensions["J"].width = 8
        sheet.column_dimensions["K"].width = 10
        sheet.column_dimensions["L"].width = 18
    return workbook


def bom_draft_template_path() -> Path | None:
    candidates = [
        DEFAULT_BOM_DRAFT_TEMPLATE,
        Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom" / "示例模组A.xlsx",
        Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom" / "示例模组A.xlsm",
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    folder = Path(os.getenv("ERP_WORKSPACE_DIR") or (PROJECT_DIR / "data" / "demo")) / "草稿bom"
    if folder.is_dir():
        for candidate in sorted(folder.glob("*.xlsx")):
            if not candidate.name.startswith("~$") and candidate.stat().st_size > 0:
                return candidate
    return None


def _translated_template_formula(value: Any, source_coordinate: str, target_coordinate: str) -> Any:
    if isinstance(value, ArrayFormula):
        ref = value.ref or ""
        match = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", ref, flags=re.I)
        if match:
            ref = f"{match.group(1)}{target_coordinate.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}:" \
                f"{match.group(3)}{target_coordinate.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}"
        return ArrayFormula(ref=ref, text=value.text)
    if isinstance(value, str) and value.startswith("="):
        try:
            return Translator(value, origin=source_coordinate).translate_formula(target_coordinate)
        except (KeyError, ValueError):
            return value
    return value


def _build_draft_module_bom_workbook_from_template(
    definitions: list[dict[str, Any]],
    template_path: Path,
) -> Workbook:
    workbook = load_workbook(template_path, data_only=False, keep_links=True)
    if not workbook.worksheets:
        workbook.close()
        raise ValueError(f"BOM草稿模板没有工作表：{template_path}")
    prototype = workbook.worksheets[0]
    source_row = next(
        (
            row_number
            for row_number in range(3, prototype.max_row + 1)
            if any(prototype.cell(row_number, column).data_type == "f" for column in range(1, prototype.max_column + 1))
        ),
        3,
    )
    formula_templates = {
        column: prototype.cell(source_row, column).value
        for column in range(1, prototype.max_column + 1)
        if prototype.cell(source_row, column).data_type == "f"
    }
    for extra_sheet in list(workbook.worksheets)[1:]:
        workbook.remove(extra_sheet)
    workbook.active = 0
    target_sheets = [prototype]
    for _ in range(1, len(definitions)):
        target_sheets.append(workbook.copy_worksheet(prototype))

    for definition, sheet in zip(definitions, target_sheets):
        structure_code = bom_text(definition.get("structure_code")) or "DRAFT"
        parent_name = bom_text(definition.get("parent_name"))
        title = bom_text(definition.get("bom_name")) or f"{structure_code} {parent_name} BOM".strip()
        title = re.sub(r'[:\\/?*\[\]]', "_", title)[:31] or "模块BOM"
        sheet.title = title
        detail_rows = list(definition.get("rows", []))
        final_row = max(104, len(detail_rows) + 2)
        if sheet.max_row > final_row:
            sheet.delete_rows(final_row + 1, sheet.max_row - final_row)
        for row_number in range(3, final_row + 1):
            if row_number != source_row:
                copy_excel_row(sheet, source_row, row_number)
            for column in range(1, sheet.max_column + 1):
                sheet.cell(row_number, column).value = None
            for column, formula in formula_templates.items():
                target = sheet.cell(row_number, column)
                target.value = _translated_template_formula(
                    formula,
                    f"{get_column_letter(column)}{source_row}",
                    target.coordinate,
                )
            if row_number - 3 < len(detail_rows):
                row = detail_rows[row_number - 3]
                sheet.cell(row_number, 2).value = bom_text(row.get("child_code"))
                quantity = row.get("quantity")
                if isinstance(quantity, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", quantity.strip()):
                    quantity = float(quantity) if "." in quantity else int(quantity)
                sheet.cell(row_number, 11).value = quantity if isinstance(quantity, (int, float)) else bom_text(quantity) or "1"
                sheet.cell(row_number, 12).value = bom_text(row.get("remark"))

        sheet.cell(1, 3).value = structure_code
        sheet.cell(1, 9).value = bom_text(definition.get("kingdee_bom_code"))
        sheet.freeze_panes = "A5"
        sheet.auto_filter.ref = f"A2:L{final_row}"
        for row_number in range(1, final_row + 1):
            sheet.row_dimensions[row_number].height = 24 if row_number == 1 else 16.5
        style_bom_table_sheet(sheet, header_row=2)
        sheet.row_dimensions[1].height = 24

    calculation = getattr(workbook, "calculation", None)
    if calculation is not None:
        calculation.calcMode = "auto"
        calculation.fullCalcOnLoad = True
        calculation.forceFullCalc = True
    return workbook


def build_draft_module_bom_workbook(
    definitions: list[dict[str, Any]],
    template_path: Path | None = None,
) -> Workbook:
    if template_path is not None:
        template = Path(template_path)
        if not template.is_file():
            raise ValueError(f"BOM草稿模板不存在：{template}")
        return _build_draft_module_bom_workbook_from_template(definitions, template)
    return _build_recreated_draft_module_bom_workbook(definitions)


def build_draft_bom_definitions_from_rows(
    rows: list[Any],
    headers_by_id: dict[int, BomHeader],
) -> list[dict[str, Any]]:
    grouped: dict[int, list[Any]] = defaultdict(list)
    for row in rows:
        if row.bom_header_id in headers_by_id:
            grouped[row.bom_header_id].append(row)
    definitions: list[dict[str, Any]] = []
    for header_id, bom_rows in grouped.items():
        header = headers_by_id[header_id]
        definitions.append(
            {
                "structure_code": header.structure_code,
                "kingdee_bom_code": header.kingdee_bom_code,
                "bom_name": header.bom_name,
                "parent_name": header.parent_name,
                "parent_spec": header.parent_spec,
                "version": header.version,
                "rows": [
                    {
                        "child_code": row.child_code,
                        "child_name": row.child_name,
                        "child_spec": row.child_spec,
                        "child_description": getattr(row, "child_description", ""),
                        "child_product_name": getattr(row, "child_product_name", ""),
                        "child_product_description": getattr(row, "child_product_description", ""),
                        "child_supplier": getattr(row, "child_supplier", "") or row.child_brand,
                        "child_brand_en": getattr(row, "child_brand_en", ""),
                        "unit": row.unit,
                        "quantity": row.quantity,
                        "remark": row.remark,
                    }
                    for row in bom_rows
                ],
            }
        )
    return definitions


def read_bom_import_package(content: bytes, source_file: str) -> BomImportPackage:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError("BOM文件无法读取，请使用 .xlsx 或 .xlsm 格式") from exc
    try:
        if workbook_has_draft_module_bom(workbook):
            return read_draft_module_bom_definitions(workbook, source_file)
        if any(sheet_has_kingdee_bom_layout(sheet) for sheet in workbook.worksheets):
            return read_kingdee_bom_definitions(workbook, source_file)
        if workbook_has_finished_multilevel_bom(workbook):
            try:
                return read_finished_multilevel_bom(workbook, source_file)
            except ValueError:
                # Some exported BOMs retain a blank multi-level sheet while
                # their comprehensive sheet still contains usable rows.
                if not workbook_has_module_comprehensive_bom(workbook):
                    raise
        if workbook_has_module_comprehensive_bom(workbook):
            return read_module_comprehensive_bom(workbook, source_file)
    finally:
        workbook.close()

    rows, skipped, sheet_name = read_bom_workbook(content, source_file)
    grouped: dict[tuple[str, str], list[BomItem]] = defaultdict(list)
    for row in rows:
        grouped[(row.bom_code or row.parent_code, row.parent_code)].append(row)
    source_format = "成品多工作表BOM" if "子BOM" in sheet_name else "通用BOM明细"
    definitions = []
    for (bom_code, parent_code), items in grouped.items():
        first = items[0]
        definitions.append(
            BomImportDefinition(
                header=BomHeaderDraft(
                    structure_code=parent_code or bom_code,
                    bom_name=first.bom_name,
                    parent_name=first.parent_name,
                    parent_spec=first.parent_spec,
                    unit=first.unit,
                    version=first.version or "001",
                    approval_status="待审批",
                    source_type="手动导入",
                    source_format=source_format,
                    source_file=source_file,
                    source_sheet=first.source_sheet,
                ),
                items=items,
            )
        )
    return BomImportPackage(
        source_format=source_format,
        definitions=definitions,
        skipped_rows=skipped,
        sheet_names=[sheet_name],
    )


def read_bom_workbook(content: bytes, source_file: str) -> tuple[list[BomItem], int, str]:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError("BOM文件无法读取，请使用 .xlsx 或 .xlsm 格式") from exc

    equipment_context = equipment_bom_context(workbook)
    if equipment_context:
        return read_equipment_bom_workbook(workbook, source_file, equipment_context)

    sheet = workbook[workbook.sheetnames[0]]
    header_row_index = None
    header_cells: list[str] = []
    fallback: tuple[Any, int, list[str]] | None = None
    for candidate in workbook.worksheets:
        for row_index, row in enumerate(
            candidate.iter_rows(min_row=1, max_row=min(candidate.max_row, 10), values_only=True),
            start=1,
        ):
            values = [clean_text(value) for value in row]
            if not any(values):
                continue
            if fallback is None:
                fallback = (candidate, row_index, values)
            fields = set(resolve_bom_headers(values).values())
            has_child = "child_code" in fields or "child_name" in fields
            has_parent = "parent_code" in fields or "bom_code" in fields
            if has_child and has_parent:
                sheet = candidate
                header_row_index = row_index
                header_cells = values
                break
        if header_row_index is not None:
            break
    if header_row_index is None and fallback is not None:
        sheet, header_row_index, header_cells = fallback
    if header_row_index is None:
        raise ValueError("BOM导入表为空")

    field_by_column = resolve_bom_headers(header_cells)
    if "child_code" not in field_by_column.values() and "child_name" not in field_by_column.values():
        raise ValueError("BOM导入表至少需要包含子项物料代码或子项物料名称")

    rows: list[BomItem] = []
    skipped = 0
    for excel_row in sheet.iter_rows(min_row=header_row_index + 1, values_only=False):
        row_number = excel_row[0].row if excel_row else None
        raw_values = [clean_text(cell.value) for cell in excel_row]
        if not any(raw_values):
            skipped += 1
            continue
        values: dict[str, str] = {}
        for index, value in enumerate(raw_values):
            field = field_by_column.get(index)
            if field:
                values[field] = value
        payload = BomItemRequest(**values)
        if not (payload.bom_code or payload.parent_code or payload.child_code or payload.child_name):
            skipped += 1
            continue
        rows.append(bom_item_from_payload(payload, source_file=source_file, source_sheet=sheet.title, source_row=row_number))
    return rows, skipped, sheet.title


def equipment_bom_context(workbook: Any) -> dict[str, Any] | None:
    if not workbook.worksheets:
        return None
    root_codes = Counter(
        match.group(1).upper()
        for sheet in workbook.worksheets
        for match in re.finditer(r"(?<![A-Z0-9])([A-Z]{1,8}\d{4,})(?![A-Z0-9])", clean_text(sheet.title), flags=re.I)
    )
    if not root_codes:
        return None
    root_code = root_codes.most_common(1)[0][0]
    module_pattern = re.compile(rf"^\s*({re.escape(root_code)}-\d{{2}})(?!\d)", flags=re.I)
    module_sheets = []
    for sheet in workbook.worksheets:
        match = module_pattern.search(clean_text(sheet.title))
        if match:
            module_sheets.append((match.group(1).upper(), sheet))
    if len(module_sheets) < 2:
        return None
    root_sheet = next(
        (
            sheet
            for sheet in workbook.worksheets
            if root_code in clean_text(sheet.title).upper()
            and not module_pattern.search(clean_text(sheet.title))
            and "BOM" in clean_text(sheet.title).upper()
        ),
        None,
    )
    if root_sheet is None:
        return None
    return {
        "root_code": root_code,
        "root_sheet": root_sheet,
        "module_sheets": module_sheets,
    }


def read_equipment_bom_workbook(
    workbook: Any,
    source_file: str,
    context: dict[str, Any],
) -> tuple[list[BomItem], int, str]:
    root_code = context["root_code"]
    root_sheet = context["root_sheet"]
    module_sheets = context["module_sheets"]
    version = equipment_bom_version(workbook, source_file)
    module_meta = {
        code: {
            "code": code,
            "name": equipment_bom_name(sheet.title, code),
            "sheet": sheet,
        }
        for code, sheet in module_sheets
    }

    rows: list[BomItem] = []
    skipped = 0
    for parent_code, sheet in module_sheets:
        values, sheet_skipped = read_equipment_bom_sheet(
            sheet,
            root_code=root_code,
            parent_code=parent_code,
            parent_name=module_meta[parent_code]["name"],
            module_codes=set(module_meta),
        )
        skipped += sheet_skipped
        reconcile_rule = EQUIPMENT_BOM_RECONCILIATION.get((root_code, parent_code))
        if reconcile_rule:
            values = reconcile_equipment_bom_rows(values, module_meta, reconcile_rule)
        rows.extend(
            equipment_values_to_bom_items(
                values,
                parent_code=parent_code,
                parent_name=module_meta[parent_code]["name"],
                version=version,
                source_file=source_file,
                source_sheet=sheet.title,
            )
        )

    root_name = equipment_bom_name(root_sheet.title, root_code)
    root_values, root_skipped = read_equipment_bom_sheet(
        root_sheet,
        root_code=root_code,
        parent_code=root_code,
        parent_name=root_name,
        module_codes=set(module_meta),
    )
    skipped += root_skipped
    rows.extend(
        equipment_values_to_bom_items(
            root_values,
            parent_code=root_code,
            parent_name=root_name,
            version=version,
            source_file=source_file,
            source_sheet=root_sheet.title,
        )
    )
    return rows, skipped, f"{len(module_sheets)}个子BOM优先，父BOM最后"


def equipment_bom_version(workbook: Any, source_file: str) -> str:
    match = re.search(r"(20\d{2}[.-]\d{2}[.-]\d{2}(?:\(\d+\))?)", clean_text(source_file))
    if match:
        return match.group(1).replace("-", ".")
    modified = getattr(getattr(workbook, "properties", None), "modified", None)
    return modified.strftime("%Y.%m.%d") if modified else ""


def equipment_bom_name(title: str, code: str) -> str:
    value = re.sub(re.escape(code), "", clean_text(title), flags=re.I)
    value = re.sub(r"BOM", "", value, flags=re.I)
    value = re.sub(r"[_\-]+", " ", value)
    return " ".join(value.split()) or code


def equipment_header_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", clean_text(value).casefold())


def find_equipment_header(sheet: Any) -> tuple[int, list[str]]:
    best: tuple[int, int, list[str]] | None = None
    markers = (
        "serialnumber", "partname", "materialcode", "partnumber", "quantity",
        "代码", "名称", "规格型号", "单位用量",
    )
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=min(sheet.max_row, 12), values_only=True),
        start=1,
    ):
        values = [clean_text(value) for value in row]
        keys = [equipment_header_key(value) for value in values]
        score = sum(any(marker in key for marker in markers) for key in keys)
        if best is None or score > best[0]:
            best = (score, row_index, values)
    if not best or best[0] < 2:
        raise ValueError(f"工作表 {sheet.title} 未识别到BOM表头")
    return best[1], best[2]


def resolve_equipment_headers(headers: list[str]) -> dict[str, int]:
    aliases = {
        "serial": ("serialnumber", "序号"),
        "code": ("materialcode", "partnumber", "物料编码", "零件号", "代码"),
        "name": ("partname", "物料名称", "零件名称", "名称"),
        "brand": ("vendor", "brand", "供应商", "商品品牌fname", "品牌"),
        "model": ("drawingnumbermodelnumber", "modelnumber", "drawingnumber", "model", "规格型号"),
        "description": ("specification", "产品描述", "description", "描述"),
        "quantity": ("quantity", "单位用量", "用量", "数量"),
        "unit": ("unit", "计量单位组fname", "计量单位", "单位"),
        "remark": ("remark", "reamrk", "备注"),
        "required_time": ("requiredtimeworkday", "requiredtime", "需求时间"),
    }
    resolved: dict[str, int] = {}
    keys = [equipment_header_key(header) for header in headers]
    for field, field_aliases in aliases.items():
        for index, key in enumerate(keys):
            if any(alias == key or alias in key for alias in field_aliases):
                resolved[field] = index
                break
    if "code" not in resolved:
        module_index = next((index for index, key in enumerate(keys) if key == "module"), None)
        resolved["code"] = 2 if module_index == 1 else 1
    return resolved


def read_equipment_bom_sheet(
    sheet: Any,
    root_code: str,
    parent_code: str,
    parent_name: str,
    module_codes: set[str],
) -> tuple[list[dict[str, Any]], int]:
    header_row, headers = find_equipment_header(sheet)
    columns = resolve_equipment_headers(headers)
    values: list[dict[str, Any]] = []
    skipped = 0

    def cell(row: tuple[Any, ...], field: str) -> str:
        index = columns.get(field)
        return clean_text(row[index]) if index is not None and index < len(row) else ""

    for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
        raw_code = cell(row, "code")
        child_name = cell(row, "name")
        model = cell(row, "model")
        description = cell(row, "description")
        if not any((raw_code, child_name, model, description)):
            skipped += 1
            continue
        module_match = re.search(rf"(?<![A-Z0-9]){re.escape(root_code)}-\d{{2}}(?!\d)", model, flags=re.I)
        child_code = module_match.group(0).upper() if module_match else raw_code
        child_is_module = child_code in module_codes
        child_spec_parts = [part for part in (model, description) if part and part not in {"/", "0"}]
        remark_parts = []
        source_remark = cell(row, "remark")
        required_time = cell(row, "required_time")
        if source_remark:
            remark_parts.append(source_remark)
        if required_time:
            remark_parts.append(f"需求周期：{required_time}")
        if child_is_module and raw_code and raw_code != child_code:
            remark_parts.append(f"源表分类代码：{raw_code}")
        values.append(
            {
                "source_row": row_number,
                "source_child_code": child_code,
                "child_code": child_code,
                "child_name": child_name,
                "child_spec": "；".join(dict.fromkeys(child_spec_parts)),
                "child_brand": cell(row, "brand"),
                "quantity": cell(row, "quantity") or "1",
                "unit": cell(row, "unit"),
                "position": cell(row, "serial") or str(row_number - header_row),
                "remark": "；".join(remark_parts),
                "parent_code": parent_code,
                "parent_name": parent_name,
            }
        )
    return values, skipped


EQUIPMENT_BOM_RECONCILIATION: dict[tuple[str, str], dict[str, Any]] = {}


def reconcile_equipment_bom_rows(
    values: list[dict[str, Any]],
    module_meta: dict[str, dict[str, Any]],
    rule: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rule = rule or {}
    configured_codes = rule.get("target_codes", [])
    target_codes = [code for code in configured_codes if code in module_meta]
    if not values or not target_codes:
        return values

    custom_notes: dict[tuple[str, str], str] = rule.get("notes", {})
    reconciled = []
    for index, target_code in enumerate(target_codes, start=1):
        target_name = module_meta[target_code]["name"]
        source = max(
            values,
            key=lambda item: SequenceMatcher(
                None,
                normalized_equipment_module_name(target_name),
                normalized_equipment_module_name(item.get("child_name", "")),
            ).ratio(),
        )
        item = dict(source)
        source_code = clean_text(source.get("source_child_code"))
        item["child_code"] = target_code
        item["child_name"] = target_name
        item["position"] = str(index)
        child_spec = clean_text(item.get("child_spec"))
        if source_code and child_spec.startswith(source_code):
            item["child_spec"] = f"{target_code}{child_spec[len(source_code):]}"
        correction = ""
        if source_code != target_code:
            correction = f"结构校正：源表{source_code or '未填代码'}，按工作表映射为{target_code}"
        if (target_code, source_code) in custom_notes:
            correction = custom_notes[(target_code, source_code)]
        item["remark"] = "；".join(part for part in (clean_text(item.get("remark")), correction) if part)
        reconciled.append(item)
    return reconciled


def normalized_equipment_module_name(value: str) -> str:
    text = clean_text(value).casefold()
    for token in ("bom", "模块", " ", "-", "_", "a", "b"):
        text = text.replace(token, "")
    return text


def equipment_values_to_bom_items(
    values: list[dict[str, Any]],
    parent_code: str,
    parent_name: str,
    version: str,
    source_file: str,
    source_sheet: str,
) -> list[BomItem]:
    bom_name = f"{parent_code} {parent_name} BOM".strip()
    items = []
    for value in values:
        payload = BomItemRequest(
            bom_code=parent_code,
            bom_name=bom_name,
            version=version,
            parent_code=parent_code,
            parent_name=parent_name,
            parent_spec="",
            child_code=value.get("child_code", ""),
            child_name=value.get("child_name", ""),
            child_spec=value.get("child_spec", ""),
            child_brand=value.get("child_brand", ""),
            quantity=value.get("quantity", "1"),
            unit=value.get("unit", ""),
            level="1",
            position=value.get("position", ""),
            status="使用中",
            remark=value.get("remark", ""),
        )
        items.append(
            bom_item_from_payload(
                payload,
                source_file=source_file,
                source_sheet=source_sheet,
                source_row=value.get("source_row"),
            )
        )
    return items


def resolve_bom_headers(headers: list[str]) -> dict[int, str]:
    alias_to_field = {
        normalize_bom_header(alias): field
        for field, aliases in BOM_HEADER_ALIASES.items()
        for alias in aliases
    }
    resolved: dict[int, str] = {}
    for index, header in enumerate(headers):
        key = normalize_bom_header(header)
        field = alias_to_field.get(key)
        if field:
            resolved[index] = field
    return resolved


def normalize_bom_header(value: Any) -> str:
    text = clean_text(value).lower()
    for token in (" ", "\t", "\n", "\r", "_", "-", "/", "\\", "：", ":", "（", "）", "(", ")"):
        text = text.replace(token, "")
    return text


def prefix_sort_key(prefix: str) -> tuple:
    key = []
    for part in code_parts(prefix):
        if part.isdigit():
            key.append((0, int(part), len(part)))
        else:
            key.append((1, part))
    return tuple(key)
