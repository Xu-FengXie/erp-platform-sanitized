from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.time_utils import network_beijing_now


class MaterialCategory(Base):
    __tablename__ = "material_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prefix: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    full_name: Mapped[str] = mapped_column(String(600), default="")
    parent_prefix: Mapped[str | None] = mapped_column(String(80), index=True, nullable=True)
    level: Mapped[int] = mapped_column(Integer, index=True)
    source: Mapped[str] = mapped_column(String(60), default="物料")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    material_count: Mapped[int] = mapped_column(Integer, default=0)
    disabled_material_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_material_count: Mapped[int] = mapped_column(Integer, default=0)
    marked_material_count: Mapped[int] = mapped_column(Integer, default=0)
    child_count: Mapped[int] = mapped_column(Integer, default=0)
    max_material_serial: Mapped[int] = mapped_column(Integer, default=0)
    material_serial_width: Mapped[int] = mapped_column(Integer, default=3)
    next_material_code: Mapped[str] = mapped_column(String(120), default="")
    next_category_code: Mapped[str] = mapped_column(String(120), default="")
    rule_note: Mapped[str] = mapped_column(String(255), default="")


class Material(Base):
    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    full_name: Mapped[str] = mapped_column(String(600), default="")
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    brand: Mapped[str] = mapped_column(String(255), default="", index=True)
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    account_code: Mapped[str] = mapped_column(String(80), default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="")
    unit_group: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    material_status: Mapped[str] = mapped_column(String(40), default="使用中", index=True)
    disabled_at: Mapped[str] = mapped_column(String(120), default="")
    disabled_by: Mapped[str] = mapped_column(String(120), default="")
    review_status: Mapped[str] = mapped_column(String(40), default="正常", index=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    requested_qty: Mapped[str] = mapped_column(String(80), default="0")
    in_transit_qty: Mapped[str] = mapped_column(String(80), default="0")
    pending_inbound_qty: Mapped[str] = mapped_column(String(80), default="0")
    stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    allocated_qty: Mapped[str] = mapped_column(String(80), default="0")
    moq_qty: Mapped[str] = mapped_column(String(80), default="0")
    safety_stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    inventory_unit_price: Mapped[str] = mapped_column(String(80), default="0")
    inventory_value: Mapped[str] = mapped_column(String(80), default="0")
    aging_0_180_qty: Mapped[str] = mapped_column(String(80), default="0")
    aging_0_180_value: Mapped[str] = mapped_column(String(80), default="0")
    aging_181_360_qty: Mapped[str] = mapped_column(String(80), default="0")
    aging_181_360_value: Mapped[str] = mapped_column(String(80), default="0")
    aging_361_540_qty: Mapped[str] = mapped_column(String(80), default="0")
    aging_361_540_value: Mapped[str] = mapped_column(String(80), default="0")
    aging_540_plus_qty: Mapped[str] = mapped_column(String(80), default="0")
    aging_540_plus_value: Mapped[str] = mapped_column(String(80), default="0")
    stale_qty: Mapped[str] = mapped_column(String(80), default="0")
    stale_value: Mapped[str] = mapped_column(String(80), default="0")
    stale_warehouse: Mapped[str] = mapped_column(String(255), default="")
    stale_age_label: Mapped[str] = mapped_column(String(120), default="")
    aging_action_plan: Mapped[str] = mapped_column(Text, default="")
    is_auxiliary: Mapped[str] = mapped_column(String(10), default="否", index=True)
    auxiliary_usage: Mapped[str] = mapped_column(Text, default="")
    management_mark: Mapped[str] = mapped_column(String(40), default="", index=True)
    management_note: Mapped[str] = mapped_column(Text, default="")
    category_prefix: Mapped[str] = mapped_column(String(80), index=True)
    category_full_name: Mapped[str] = mapped_column(String(600), default="")
    serial_number: Mapped[int] = mapped_column(Integer, default=0)
    serial_width: Mapped[int] = mapped_column(Integer, default=3)
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)
    normalized_spec: Mapped[str] = mapped_column(String(500), index=True)
    normalized_brand: Mapped[str] = mapped_column(String(255), index=True)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now)


class MaterialManagementDetail(Base):
    __tablename__ = "material_management_details"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_type: Mapped[str] = mapped_column(String(40), index=True)
    material_code: Mapped[str] = mapped_column(String(120), index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    spec: Mapped[str] = mapped_column(String(500), default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    quantity: Mapped[str] = mapped_column(String(80), default="0")
    order_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    supplier: Mapped[str] = mapped_column(String(255), default="")
    warehouse_code: Mapped[str] = mapped_column(String(120), default="")
    warehouse_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    location_code: Mapped[str] = mapped_column(String(120), default="")
    location_name: Mapped[str] = mapped_column(String(255), default="")
    document_date: Mapped[str] = mapped_column(String(80), default="")
    delivery_date: Mapped[str] = mapped_column(String(80), default="")
    audit_flag: Mapped[str] = mapped_column(String(80), default="")
    row_closed_flag: Mapped[str] = mapped_column(String(80), default="")
    order_closed_flag: Mapped[str] = mapped_column(String(80), default="")
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_column: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class DataSourceBinding(Base):
    __tablename__ = "data_source_bindings"

    source_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    transfer_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    module: Mapped[str] = mapped_column(String(80), default="", index=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    last_sync_status: Mapped[str] = mapped_column(String(40), default="待同步", index=True)
    last_sync_message: Mapped[str] = mapped_column(Text, default="")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now)


class MaterialBrand(Base):
    __tablename__ = "material_brands"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    remark: Mapped[str] = mapped_column(String(500), default="", index=True)
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="Page1")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_code: Mapped[str] = mapped_column(String(80), default="", index=True)
    project_code: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    project_name: Mapped[str] = mapped_column(String(500), default="", index=True)
    full_name: Mapped[str] = mapped_column(String(800), default="")
    start_date: Mapped[str] = mapped_column(String(40), default="", index=True)
    completion_date: Mapped[str] = mapped_column(String(40), default="", index=True)
    status: Mapped[str] = mapped_column(String(40), default="未开始", index=True)
    auditor: Mapped[str] = mapped_column(String(120), default="")
    created_at_source: Mapped[str] = mapped_column(String(120), default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    modified_at_source: Mapped[str] = mapped_column(String(120), default="")
    modified_by: Mapped[str] = mapped_column(String(120), default="")
    disabled_at: Mapped[str] = mapped_column(String(120), default="", index=True)
    disabled_by: Mapped[str] = mapped_column(String(120), default="")
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="项目")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    selectable_override: Mapped[bool | None] = mapped_column(Boolean, nullable=True, index=True)
    managed_by: Mapped[str] = mapped_column(String(120), default="")
    managed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class PurchaseRequisition(Base):
    __tablename__ = "purchase_requisitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_no: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    requester: Mapped[str] = mapped_column(String(120), default="", index=True)
    department: Mapped[str] = mapped_column(String(120), default="PMC", index=True)
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    required_date: Mapped[str] = mapped_column(String(80), default="", index=True)
    priority: Mapped[str] = mapped_column(String(40), default="普通", index=True)
    status: Mapped[str] = mapped_column(String(40), default="草稿", index=True)
    purpose: Mapped[str] = mapped_column(Text, default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    shortage_line_count: Mapped[int] = mapped_column(Integer, default=0)
    unmatched_line_count: Mapped[int] = mapped_column(Integer, default=0)
    risk_level: Mapped[str] = mapped_column(String(40), default="低", index=True)
    source_method: Mapped[str] = mapped_column(String(80), default="手动新增", index=True)
    source_file: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class PurchaseRequisitionItem(Base):
    __tablename__ = "purchase_requisition_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requisition_id: Mapped[int] = mapped_column(Integer, index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    spec: Mapped[str] = mapped_column(String(500), default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(120), default="个")
    quantity: Mapped[str] = mapped_column(String(80), default="0")
    required_date: Mapped[str] = mapped_column(String(80), default="")
    purpose: Mapped[str] = mapped_column(Text, default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    material_match_status: Mapped[str] = mapped_column(String(40), default="未匹配", index=True)
    material_status: Mapped[str] = mapped_column(String(40), default="")
    requested_qty: Mapped[str] = mapped_column(String(80), default="0")
    in_transit_qty: Mapped[str] = mapped_column(String(80), default="0")
    pending_inbound_qty: Mapped[str] = mapped_column(String(80), default="0")
    stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    allocated_qty: Mapped[str] = mapped_column(String(80), default="0")
    available_qty: Mapped[str] = mapped_column(String(80), default="0")
    supply_qty: Mapped[str] = mapped_column(String(80), default="0")
    shortage_qty: Mapped[str] = mapped_column(String(80), default="0")
    moq_qty: Mapped[str] = mapped_column(String(80), default="0")
    safety_stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    risk_level: Mapped[str] = mapped_column(String(40), default="低", index=True)
    risk_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class PurchaseRequisitionChange(Base):
    __tablename__ = "purchase_requisition_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requisition_id: Mapped[int] = mapped_column(Integer, index=True)
    request_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    action_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    before_status: Mapped[str] = mapped_column(String(40), default="")
    after_status: Mapped[str] = mapped_column(String(40), default="")
    operator: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    snapshot: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class DemandRequest(Base):
    __tablename__ = "demand_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    flow_no: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    payload_fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    query_code_hash: Mapped[str] = mapped_column(String(64), default="")
    applicant_name: Mapped[str] = mapped_column(String(120), default="", index=True)
    department: Mapped[str] = mapped_column(String(120), default="", index=True)
    contact: Mapped[str] = mapped_column(String(160), default="")
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    required_date: Mapped[str] = mapped_column(String(80), default="", index=True)
    oa_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    demand_type: Mapped[str] = mapped_column(String(120), default="002研发", index=True)
    pr_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    purpose: Mapped[str] = mapped_column(Text, default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="待审批", index=True)
    risk_level: Mapped[str] = mapped_column(String(40), default="低", index=True)
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class DemandItem(Base):
    __tablename__ = "demand_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_id: Mapped[int] = mapped_column(Integer, index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    trace_no: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    original_material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    suggested_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    final_material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    category_prefix: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    brand: Mapped[str] = mapped_column(String(255), default="", index=True)
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="外购")
    unit: Mapped[str] = mapped_column(String(120), default="个")
    is_new_material: Mapped[str] = mapped_column(String(10), default="否", index=True)
    is_proxy_purchase: Mapped[str] = mapped_column(String(10), default="否", index=True)
    requested_qty: Mapped[str] = mapped_column(String(80), default="0")
    approved_qty: Mapped[str] = mapped_column(String(80), default="0")
    stock_cover_qty: Mapped[str] = mapped_column(String(80), default="0")
    inbound_cover_qty: Mapped[str] = mapped_column(String(80), default="0")
    purchase_qty: Mapped[str] = mapped_column(String(80), default="0")
    converted_qty: Mapped[str] = mapped_column(String(80), default="0")
    ordered_qty: Mapped[str] = mapped_column(String(80), default="0")
    received_qty: Mapped[str] = mapped_column(String(80), default="0")
    required_date: Mapped[str] = mapped_column(String(80), default="", index=True)
    pr_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    oa_no_override: Mapped[str | None] = mapped_column(String(160), nullable=True)
    required_date_override: Mapped[str | None] = mapped_column(String(80), nullable=True)
    po_no: Mapped[str] = mapped_column(String(500), default="")
    procurement_progress: Mapped[str] = mapped_column(String(40), default="")
    procurement_progress_override: Mapped[str] = mapped_column(String(40), default="", server_default="")
    overdue_manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    overdue_dismissed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    overdue_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    procurement_agreed_date: Mapped[str] = mapped_column(String(80), default="")
    procurement_warning: Mapped[str] = mapped_column(String(120), default="")
    procurement_match_note: Mapped[str] = mapped_column(Text, default="")
    pr_check: Mapped[str] = mapped_column(Text, default="")
    po_check: Mapped[str] = mapped_column(Text, default="")
    source_ref: Mapped[str] = mapped_column(String(160), default="")
    is_custom_override: Mapped[str | None] = mapped_column(String(10), nullable=True)
    demand_kind_override: Mapped[str | None] = mapped_column(String(10), nullable=True)
    purpose: Mapped[str] = mapped_column(Text, default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="待审批", index=True)
    risk_level: Mapped[str] = mapped_column(String(40), default="低", index=True)
    risk_message: Mapped[str] = mapped_column(Text, default="")
    decision_action: Mapped[str] = mapped_column(String(40), default="")
    decision_note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class DemandSupplySnapshot(Base):
    __tablename__ = "demand_supply_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_item_id: Mapped[int] = mapped_column(Integer, index=True)
    snapshot_type: Mapped[str] = mapped_column(String(40), index=True)
    stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    allocated_qty: Mapped[str] = mapped_column(String(80), default="0")
    safety_stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    in_transit_qty: Mapped[str] = mapped_column(String(80), default="0")
    pending_inbound_qty: Mapped[str] = mapped_column(String(80), default="0")
    platform_stock_committed_qty: Mapped[str] = mapped_column(String(80), default="0")
    platform_inbound_committed_qty: Mapped[str] = mapped_column(String(80), default="0")
    available_stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    pipeline_qty: Mapped[str] = mapped_column(String(80), default="0")
    supply_qty: Mapped[str] = mapped_column(String(80), default="0")
    source_sync_at: Mapped[str] = mapped_column(String(80), default="")
    source_state: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class DemandEvent(Base):
    __tablename__ = "demand_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_id: Mapped[int] = mapped_column(Integer, index=True)
    demand_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    flow_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    event_type: Mapped[str] = mapped_column(String(80), default="", index=True)
    before_status: Mapped[str] = mapped_column(String(40), default="")
    after_status: Mapped[str] = mapped_column(String(40), default="")
    operator: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    snapshot: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class DemandDocumentLink(Base):
    __tablename__ = "demand_document_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_demand_id: Mapped[int] = mapped_column(Integer, index=True)
    source_demand_item_id: Mapped[int] = mapped_column(Integer, index=True)
    source_trace_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    target_type: Mapped[str] = mapped_column(String(80), default="正式请购单", index=True)
    target_requisition_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    target_requisition_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    external_document_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    relation_type: Mapped[str] = mapped_column(String(80), default="汇总转换")
    quantity: Mapped[str] = mapped_column(String(80), default="0")
    status: Mapped[str] = mapped_column(String(40), default="已生成", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class ApprovalHandoff(Base):
    __tablename__ = "approval_procurement_handoffs"

    trace_no: Mapped[str] = mapped_column(String(160), primary_key=True)
    demand_id: Mapped[int] = mapped_column(Integer, index=True)
    item_id: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="pending")
    remote_uid: Mapped[str] = mapped_column(String(255), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now)


class ProcurementDemandSnapshot(Base):
    __tablename__ = "procurement_demand_snapshots"

    item_id: Mapped[int] = mapped_column(ForeignKey("demand_items.id", ondelete="CASCADE"), primary_key=True)
    remote_uid: Mapped[str] = mapped_column(String(255))
    progress: Mapped[str] = mapped_column(String(80), default="")
    agreed_date: Mapped[str] = mapped_column(String(80), default="")
    warning: Mapped[str] = mapped_column(String(120), default="")
    po_no: Mapped[str] = mapped_column(String(500), default="")
    contract: Mapped[str] = mapped_column(String(500), default="")
    supplier: Mapped[str] = mapped_column(String(500), default="")


class KingdeePurchaseExport(Base):
    __tablename__ = "kingdee_purchase_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    demand_ids: Mapped[str] = mapped_column(Text, default="[]")
    item_ids: Mapped[str] = mapped_column(Text, default="[]")
    file_path: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(40), default="已导出", index=True)
    imported_pr_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class NewMaterialSummary(Base):
    __tablename__ = "new_material_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_requisition_ids: Mapped[str] = mapped_column(Text, default="[]")
    source_item_ids: Mapped[str] = mapped_column(Text, default="[]")
    source_demand_ids: Mapped[str] = mapped_column(Text, default="[]")
    source_demand_item_ids: Mapped[str] = mapped_column(Text, default="[]")
    source_details: Mapped[str] = mapped_column(Text, default="[]")
    manual_values: Mapped[str] = mapped_column(Text, default="{}")
    request_numbers: Mapped[str] = mapped_column(Text, default="")
    source_material_codes: Mapped[str] = mapped_column(Text, default="")
    source_count: Mapped[int] = mapped_column(Integer, default=1)
    category_prefix: Mapped[str] = mapped_column(String(120), default="", index=True)
    suggested_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    brand: Mapped[str] = mapped_column(String(255), default="", index=True)
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="外购")
    unit: Mapped[str] = mapped_column(String(120), default="个")
    approval_status: Mapped[str] = mapped_column(String(40), default="待新增", index=True)
    approval_note: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    export_file: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file: Mapped[str] = mapped_column(String(500))
    category_file: Mapped[str] = mapped_column(String(500), default="")
    material_rows: Mapped[int] = mapped_column(Integer, default=0)
    category_rows: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now)


class DuplicateReview(Base):
    __tablename__ = "duplicate_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_type: Mapped[str] = mapped_column(String(40), index=True)
    group_key: Mapped[str] = mapped_column(String(800), index=True)
    status: Mapped[str] = mapped_column(String(40), default="待维护")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now)


class AdditionRecord(Base):
    __tablename__ = "addition_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_type: Mapped[str] = mapped_column(String(40), index=True)
    code: Mapped[str] = mapped_column(String(120), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    full_name: Mapped[str] = mapped_column(String(600), default="")
    spec: Mapped[str] = mapped_column(String(500), default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    material_status: Mapped[str] = mapped_column(String(40), default="")
    parent_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    source_method: Mapped[str] = mapped_column(String(40), default="手动新增", index=True)
    status: Mapped[str] = mapped_column(String(40), default="已新增", index=True)
    operator: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class ModificationRecord(Base):
    __tablename__ = "modification_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_type: Mapped[str] = mapped_column(String(40), index=True)
    code: Mapped[str] = mapped_column(String(120), index=True)
    original_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    full_name: Mapped[str] = mapped_column(String(600), default="")
    spec: Mapped[str] = mapped_column(String(500), default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    material_status: Mapped[str] = mapped_column(String(40), default="")
    parent_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    source_method: Mapped[str] = mapped_column(String(40), default="手动修改", index=True)
    changed_fields: Mapped[str] = mapped_column(Text, default="")
    before_data: Mapped[str] = mapped_column(Text, default="")
    after_data: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class MaterialClassificationExperience(Base):
    __tablename__ = "material_classification_experiences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    category_prefix: Mapped[str] = mapped_column(String(80), index=True)
    suggested_category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    name: Mapped[str] = mapped_column(String(255), default="", index=True)
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    brand: Mapped[str] = mapped_column(String(255), default="", index=True)
    product_desc: Mapped[str] = mapped_column(Text, default="")
    product_name: Mapped[str] = mapped_column(String(500), default="")
    brand_en: Mapped[str] = mapped_column(String(255), default="")
    product_desc_en: Mapped[str] = mapped_column(Text, default="")
    material_attr: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    source: Mapped[str] = mapped_column(String(80), default="人工确认", index=True)
    trust_level: Mapped[int] = mapped_column(Integer, default=50, index=True)
    confirmed_count: Mapped[int] = mapped_column(Integer, default=1)
    correction_count: Mapped[int] = mapped_column(Integer, default=0)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[int] = mapped_column(Integer, default=1, index=True)
    review_status: Mapped[str] = mapped_column(String(40), default="待审核", index=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[str] = mapped_column(String(80), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class MaterialCategoryClassificationRule(Base):
    __tablename__ = "material_category_classification_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_prefix: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    aliases: Mapped[str] = mapped_column(Text, default="")
    positive_keywords: Mapped[str] = mapped_column(Text, default="")
    negative_keywords: Mapped[str] = mapped_column(Text, default="")
    spec_keywords: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(80), default="系统默认", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[int] = mapped_column(Integer, default=1, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class MaterialCategoryKnowledgeCard(Base):
    __tablename__ = "material_category_knowledge_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_prefix: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    category_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    full_name: Mapped[str] = mapped_column(String(600), default="")
    terminal: Mapped[int] = mapped_column(Integer, default=0, index=True)
    essential_attributes: Mapped[str] = mapped_column(Text, default="")
    technical_domain: Mapped[str] = mapped_column(Text, default="")
    standard_classification: Mapped[str] = mapped_column(Text, default="")
    typical_uses: Mapped[str] = mapped_column(Text, default="")
    aliases: Mapped[str] = mapped_column(Text, default="")
    positive_keywords: Mapped[str] = mapped_column(Text, default="")
    negative_keywords: Mapped[str] = mapped_column(Text, default="")
    specification_features: Mapped[str] = mapped_column(Text, default="")
    brand_terms: Mapped[str] = mapped_column(Text, default="")
    representative_materials: Mapped[str] = mapped_column(Text, default="[]")
    evidence_sources: Mapped[str] = mapped_column(Text, default="[]")
    search_text: Mapped[str] = mapped_column(Text, default="")
    material_sample_count: Mapped[int] = mapped_column(Integer, default=0)
    experience_sample_count: Mapped[int] = mapped_column(Integer, default=0)
    online_evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    confidence_score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    review_status: Mapped[str] = mapped_column(String(40), default="自动生成", index=True)
    source: Mapped[str] = mapped_column(String(80), default="离线生成", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[int] = mapped_column(Integer, default=1, index=True)
    last_built_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    last_enriched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class MaterialClassificationReview(Base):
    __tablename__ = "material_classification_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    input_data: Mapped[str] = mapped_column(Text, default="")
    name: Mapped[str] = mapped_column(String(255), default="", index=True)
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    brand: Mapped[str] = mapped_column(String(255), default="", index=True)
    input_category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    suggested_category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    suggested_category_name: Mapped[str] = mapped_column(String(255), default="")
    final_category_prefix: Mapped[str] = mapped_column(String(80), default="", index=True)
    confidence_level: Mapped[str] = mapped_column(String(20), default="", index=True)
    confidence_percent: Mapped[int] = mapped_column(Integer, default=0, index=True)
    evidence_score: Mapped[str] = mapped_column(String(40), default="0")
    candidate_gap: Mapped[str] = mapped_column(String(40), default="0")
    decision_action: Mapped[str] = mapped_column(String(40), default="", index=True)
    decision_reason: Mapped[str] = mapped_column(Text, default="")
    candidates_data: Mapped[str] = mapped_column(Text, default="")
    hierarchy_data: Mapped[str] = mapped_column(Text, default="")
    search_data: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="待审核", index=True)
    source: Mapped[str] = mapped_column(String(80), default="智能分类", index=True)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[str] = mapped_column(String(80), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class BomHeader(Base):
    __tablename__ = "bom_headers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    structure_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    kingdee_bom_code: Mapped[str] = mapped_column(String(40), default="", index=True)
    bom_name: Mapped[str] = mapped_column(String(255), default="")
    parent_name: Mapped[str] = mapped_column(String(255), default="")
    parent_spec: Mapped[str] = mapped_column(String(500), default="")
    unit: Mapped[str] = mapped_column(String(80), default="")
    product_quantity: Mapped[str] = mapped_column(String(80), default="1")
    yield_rate: Mapped[str] = mapped_column(String(80), default="100")
    version: Mapped[str] = mapped_column(String(80), default="001", index=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    effective_from: Mapped[str] = mapped_column(String(40), default="", index=True)
    effective_to: Mapped[str] = mapped_column(String(40), default="", index=True)
    change_reason: Mapped[str] = mapped_column(Text, default="")
    use_status: Mapped[str] = mapped_column(String(40), default="未使用")
    type_code: Mapped[str] = mapped_column(String(40), default="0")
    audit_status: Mapped[str] = mapped_column(String(40), default="未审核")
    template_remark: Mapped[str] = mapped_column(String(255), default="30")
    bom_note: Mapped[str] = mapped_column(Text, default="")
    bom_category: Mapped[str] = mapped_column(String(20), default="")
    jump_layer: Mapped[str] = mapped_column(String(10), default="")
    module_as_terminal: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_status: Mapped[str] = mapped_column(String(40), default="待审批", index=True)
    approval_note: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str] = mapped_column(String(80), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    export_file: Mapped[str] = mapped_column(String(500), default="")
    source_type: Mapped[str] = mapped_column(String(80), default="手动导入", index=True)
    source_format: Mapped[str] = mapped_column(String(80), default="")
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class BomItem(Base):
    __tablename__ = "bom_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bom_header_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    bom_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    bom_name: Mapped[str] = mapped_column(String(255), default="")
    version: Mapped[str] = mapped_column(String(80), default="", index=True)
    parent_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    parent_name: Mapped[str] = mapped_column(String(255), default="")
    parent_spec: Mapped[str] = mapped_column(String(500), default="")
    parent_match_status: Mapped[str] = mapped_column(String(40), default="未核对", index=True)
    child_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    child_name: Mapped[str] = mapped_column(String(255), default="")
    child_spec: Mapped[str] = mapped_column(String(500), default="")
    child_brand: Mapped[str] = mapped_column(String(255), default="")
    child_match_status: Mapped[str] = mapped_column(String(40), default="未核对", index=True)
    quantity: Mapped[str] = mapped_column(String(80), default="")
    unit: Mapped[str] = mapped_column(String(80), default="")
    level: Mapped[str] = mapped_column(String(40), default="")
    position: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(40), default="使用中", index=True)
    remark: Mapped[str] = mapped_column(Text, default="")
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False)
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class BomImportBatch(Base):
    __tablename__ = "bom_import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file: Mapped[str] = mapped_column(String(500), default="")
    sheet_name: Mapped[str] = mapped_column(String(120), default="")
    import_mode: Mapped[str] = mapped_column(String(40), default="追加")
    imported_rows: Mapped[int] = mapped_column(Integer, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class BomChangeRecord(Base):
    __tablename__ = "bom_change_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    bom_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    bom_header_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    bom_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    bom_name: Mapped[str] = mapped_column(String(255), default="")
    version: Mapped[str] = mapped_column(String(80), default="")
    parent_code: Mapped[str] = mapped_column(String(120), default="")
    parent_name: Mapped[str] = mapped_column(String(255), default="")
    child_code: Mapped[str] = mapped_column(String(120), default="")
    child_name: Mapped[str] = mapped_column(String(255), default="")
    quantity: Mapped[str] = mapped_column(String(80), default="")
    unit: Mapped[str] = mapped_column(String(80), default="")
    source_method: Mapped[str] = mapped_column(String(80), default="")
    before_data: Mapped[str] = mapped_column(Text, default="")
    after_data: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    change_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class SupplyChainException(Base):
    __tablename__ = "supply_chain_exceptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_module: Mapped[str] = mapped_column(String(60), default="", index=True)
    source_type: Mapped[str] = mapped_column(String(80), default="", index=True)
    source_id: Mapped[str] = mapped_column(String(160), default="", index=True)
    material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    exception_type: Mapped[str] = mapped_column(String(80), default="", index=True)
    severity: Mapped[str] = mapped_column(String(40), default="中", index=True)
    status: Mapped[str] = mapped_column(String(40), default="待处理", index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[str] = mapped_column(String(120), default="")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class ProductionOrder(Base):
    __tablename__ = "production_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_no: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    document_status: Mapped[str] = mapped_column(String(40), default="", index=True)
    material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    spec: Mapped[str] = mapped_column(String(500), default="", index=True)
    unit: Mapped[str] = mapped_column(String(80), default="")
    planned_quantity: Mapped[str] = mapped_column(String(80), default="0")
    planned_start_date: Mapped[str] = mapped_column(String(40), default="", index=True)
    planned_finish_date: Mapped[str] = mapped_column(String(40), default="", index=True)
    closed_at: Mapped[str] = mapped_column(String(40), default="", index=True)
    bom_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    cost_object: Mapped[str] = mapped_column(String(255), default="")
    sales_order_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    source_remark: Mapped[str] = mapped_column(Text, default="")
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    serial_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    material_attr: Mapped[str] = mapped_column(String(80), default="自制")
    production_type: Mapped[str] = mapped_column(String(80), default="普通订单")
    production_workshop: Mapped[str] = mapped_column(String(160), default="电气生产车间")
    batch_no: Mapped[str] = mapped_column(String(120), default="-")
    over_receipt_ratio: Mapped[str] = mapped_column(String(40), default="100%")
    under_receipt_ratio: Mapped[str] = mapped_column(String(40), default="100%")
    demand_review_no: Mapped[str] = mapped_column(String(120), default="-")
    drawing_no: Mapped[str] = mapped_column(String(160), default="-")
    sop_no: Mapped[str] = mapped_column(String(160), default="-")
    issued_date: Mapped[str] = mapped_column(String(40), default="")
    maker: Mapped[str] = mapped_column(String(120), default="")
    owner: Mapped[str] = mapped_column(String(120), default="")
    work_order_remark: Mapped[str] = mapped_column(Text, default="已受控产品无需评审")
    attachments: Mapped[str] = mapped_column(String(500), default="□需求评审资料   ☑图纸   ☑SOP   ☑工序流转卡")
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_sheet: Mapped[str] = mapped_column(String(120), default="生产任务单序时簿")
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class ProductionLabelProfile(Base):
    __tablename__ = "production_label_profiles"

    work_order_no: Mapped[str] = mapped_column(String(120), primary_key=True)
    template_kind: Mapped[str] = mapped_column(String(30), default="module")
    values_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now)


class ProductionLabelBomProfile(Base):
    """Common label values for a BOM; live SN/date values stay on each work order."""

    __tablename__ = "production_label_bom_profiles"

    bom_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    template_kind: Mapped[str] = mapped_column(String(30), default="module")
    values_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now)


class ProductionMaterialIssue(Base):
    __tablename__ = "production_material_issues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_no: Mapped[str] = mapped_column(String(120), index=True)
    issue_no: Mapped[str] = mapped_column(String(120), index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="")
    product_code: Mapped[str] = mapped_column(String(120), default="")
    product_name: Mapped[str] = mapped_column(String(255), default="")
    product_spec: Mapped[str] = mapped_column(String(1000), default="")
    production_quantity: Mapped[str] = mapped_column(String(80), default="")
    audit_flag: Mapped[str] = mapped_column(String(40), default="")
    material_code: Mapped[str] = mapped_column(String(120), index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    spec: Mapped[str] = mapped_column(String(2000), default="")
    unit: Mapped[str] = mapped_column(String(120), default="")
    required_quantity: Mapped[str] = mapped_column(String(80), default="0")
    issued_quantity: Mapped[str] = mapped_column(String(80), default="0")
    unissued_quantity: Mapped[str] = mapped_column(String(80), default="0")
    stock_quantity: Mapped[str] = mapped_column(String(80), default="")
    batch_no: Mapped[str] = mapped_column(String(255), default="")
    source_file: Mapped[str] = mapped_column(String(500), default="")
    source_row: Mapped[int] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now)














class MrpRun(Base):
    __tablename__ = "mrp_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_no: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    bom_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    product_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    product_name: Mapped[str] = mapped_column(String(255), default="")
    product_spec: Mapped[str] = mapped_column(String(500), default="")
    demand_quantity: Mapped[str] = mapped_column(String(80), default="0")
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    required_date: Mapped[str] = mapped_column(String(80), default="", index=True)
    requester: Mapped[str] = mapped_column(String(120), default="PMC")
    status: Mapped[str] = mapped_column(String(40), default="待复核", index=True)
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    shortage_line_count: Mapped[int] = mapped_column(Integer, default=0)
    gross_requirement_total: Mapped[str] = mapped_column(String(80), default="0")
    net_requirement_total: Mapped[str] = mapped_column(String(80), default="0")
    calculation_policy: Mapped[str] = mapped_column(Text, default="")
    issue_summary: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    purchase_requisition_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    purchase_requisition_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class MrpRunItem(Base):
    __tablename__ = "mrp_run_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mrp_run_id: Mapped[int] = mapped_column(Integer, index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    material_code: Mapped[str] = mapped_column(String(120), default="", index=True)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    spec: Mapped[str] = mapped_column(String(500), default="")
    unit: Mapped[str] = mapped_column(String(120), default="个")
    bom_unit_quantity: Mapped[str] = mapped_column(String(80), default="0")
    gross_requirement_qty: Mapped[str] = mapped_column(String(80), default="0")
    stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    allocated_qty: Mapped[str] = mapped_column(String(80), default="0")
    available_stock_qty: Mapped[str] = mapped_column(String(80), default="0")
    requested_qty: Mapped[str] = mapped_column(String(80), default="0")
    in_transit_qty: Mapped[str] = mapped_column(String(80), default="0")
    pending_inbound_qty: Mapped[str] = mapped_column(String(80), default="0")
    effective_pipeline_qty: Mapped[str] = mapped_column(String(80), default="0")
    system_net_requirement_qty: Mapped[str] = mapped_column(String(80), default="0")
    planned_purchase_qty: Mapped[str] = mapped_column(String(80), default="0")
    required_date: Mapped[str] = mapped_column(String(80), default="", index=True)
    project_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    project_name: Mapped[str] = mapped_column(String(255), default="", index=True)
    shortage_qty: Mapped[str] = mapped_column(String(80), default="0")
    delay_days: Mapped[str] = mapped_column(String(40), default="0")
    result_status: Mapped[str] = mapped_column(String(40), default="充足", index=True)
    adjustment_note: Mapped[str] = mapped_column(Text, default="")
    source_paths: Mapped[str] = mapped_column(Text, default="[]")
    master_match_status: Mapped[str] = mapped_column(String(40), default="已匹配", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)


class DrawingGroupConfig(Base):
    __tablename__ = "drawing_group_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    groups_json: Mapped[str] = mapped_column(Text, default="[]")


class Drawing(Base):
    __tablename__ = "drawings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawing_no: Mapped[str] = mapped_column(String(120), index=True)
    drawing_no_key: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name_cn: Mapped[str] = mapped_column(String(255), default="")
    name_en: Mapped[str] = mapped_column(String(255), default="")
    category: Mapped[str] = mapped_column(String(40), default="其他", index=True)
    group_override: Mapped[str] = mapped_column(String(80), default="")
    material: Mapped[str] = mapped_column(String(255), default="")
    surface_treatment: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(40), default="草稿", index=True)
    current_revision: Mapped[str] = mapped_column(String(40), default="A")
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="PMC")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    updated_by: Mapped[str] = mapped_column(String(120), default="PMC")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, onupdate=network_beijing_now, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class DrawingFile(Base):
    __tablename__ = "drawing_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawing_id: Mapped[int] = mapped_column(Integer, index=True)
    file_type: Mapped[str] = mapped_column(String(20), index=True)
    revision: Mapped[str] = mapped_column(String(40), default="A", index=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    status: Mapped[str] = mapped_column(String(40), default="", index=True)
    original_filename: Mapped[str] = mapped_column(String(500), default="")
    storage_path: Mapped[str] = mapped_column(String(1000), default="")
    sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[str] = mapped_column(String(120), default="PMC")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class DrawingMaterialLink(Base):
    __tablename__ = "drawing_material_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawing_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    material_code: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    linked_by: Mapped[str] = mapped_column(String(120), default="PMC")
    linked_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)


class DrawingAuditLog(Base):
    __tablename__ = "drawing_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawing_id: Mapped[int] = mapped_column(Integer, index=True)
    action_type: Mapped[str] = mapped_column(String(40), index=True)
    operator: Mapped[str] = mapped_column(String(120), default="PMC")
    before_data: Mapped[str] = mapped_column(Text, default="")
    after_data: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=network_beijing_now, index=True)
