from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "materials.db"

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 15},
    future=True,
)


def configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


event.listen(engine, "connect", configure_sqlite_connection)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()


def ensure_schema_columns() -> None:
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    existing = {
        table: {column["name"] for column in inspector.get_columns(table)}
        for table in inspector.get_table_names()
    }
    additions = {
        "materials": {
            "drawing_no": "VARCHAR(120) DEFAULT ''",
            "material_status": "VARCHAR(40) DEFAULT '使用中'",
            "disabled_at": "VARCHAR(120) DEFAULT ''",
            "disabled_by": "VARCHAR(120) DEFAULT ''",
            "review_status": "VARCHAR(40) DEFAULT '正常'",
            "review_note": "TEXT DEFAULT ''",
            "requested_qty": "VARCHAR(80) DEFAULT '0'",
            "in_transit_qty": "VARCHAR(80) DEFAULT '0'",
            "pending_inbound_qty": "VARCHAR(80) DEFAULT '0'",
            "stock_qty": "VARCHAR(80) DEFAULT '0'",
            "allocated_qty": "VARCHAR(80) DEFAULT '0'",
            "moq_qty": "VARCHAR(80) DEFAULT '0'",
            "safety_stock_qty": "VARCHAR(80) DEFAULT '0'",
            "inventory_unit_price": "VARCHAR(80) DEFAULT '0'",
            "inventory_value": "VARCHAR(80) DEFAULT '0'",
            "aging_0_180_qty": "VARCHAR(80) DEFAULT '0'",
            "aging_0_180_value": "VARCHAR(80) DEFAULT '0'",
            "aging_181_360_qty": "VARCHAR(80) DEFAULT '0'",
            "aging_181_360_value": "VARCHAR(80) DEFAULT '0'",
            "aging_361_540_qty": "VARCHAR(80) DEFAULT '0'",
            "aging_361_540_value": "VARCHAR(80) DEFAULT '0'",
            "aging_540_plus_qty": "VARCHAR(80) DEFAULT '0'",
            "aging_540_plus_value": "VARCHAR(80) DEFAULT '0'",
            "stale_qty": "VARCHAR(80) DEFAULT '0'",
            "stale_value": "VARCHAR(80) DEFAULT '0'",
            "stale_warehouse": "VARCHAR(255) DEFAULT ''",
            "stale_age_label": "VARCHAR(120) DEFAULT ''",
            "aging_action_plan": "TEXT DEFAULT ''",
            "is_auxiliary": "VARCHAR(10) DEFAULT '否'",
            "auxiliary_usage": "TEXT DEFAULT ''",
            "management_mark": "VARCHAR(40) DEFAULT ''",
            "management_note": "TEXT DEFAULT ''",
        },
        "material_categories": {
            "disabled_material_count": "INTEGER DEFAULT 0",
            "pending_material_count": "INTEGER DEFAULT 0",
            "marked_material_count": "INTEGER DEFAULT 0",
        },
        "addition_records": {
            "full_name": "VARCHAR(600) DEFAULT ''",
            "spec": "VARCHAR(500) DEFAULT ''",
            "brand": "VARCHAR(255) DEFAULT ''",
            "product_desc": "TEXT DEFAULT ''",
            "product_name": "VARCHAR(500) DEFAULT ''",
            "brand_en": "VARCHAR(255) DEFAULT ''",
            "product_desc_en": "TEXT DEFAULT ''",
            "material_attr": "VARCHAR(120) DEFAULT ''",
            "unit": "VARCHAR(120) DEFAULT ''",
            "material_status": "VARCHAR(40) DEFAULT ''",
        },
        "bom_items": {
            "bom_header_id": "INTEGER",
            "parent_match_status": "VARCHAR(40) DEFAULT '未核对'",
            "child_match_status": "VARCHAR(40) DEFAULT '未核对'",
            "manual_override": "BOOLEAN DEFAULT 0",
        },
        "bom_headers": {
            "bom_category": "VARCHAR(20) DEFAULT ''",
            "bom_note": "TEXT DEFAULT ''",
            "manual_override": "BOOLEAN DEFAULT 0",
            "is_current": "BOOLEAN DEFAULT 1",
            "effective_from": "VARCHAR(40) DEFAULT ''",
            "effective_to": "VARCHAR(40) DEFAULT ''",
            "change_reason": "TEXT DEFAULT ''",
            "module_as_terminal": "BOOLEAN DEFAULT 0",
        },
        "bom_change_records": {
            "bom_header_id": "INTEGER",
            "change_reason": "TEXT DEFAULT ''",
        },
        "mrp_run_items": {
            "required_date": "VARCHAR(80) DEFAULT ''",
            "project_no": "VARCHAR(160) DEFAULT ''",
            "project_name": "VARCHAR(255) DEFAULT ''",
            "shortage_qty": "VARCHAR(80) DEFAULT '0'",
            "delay_days": "VARCHAR(40) DEFAULT '0'",
            "result_status": "VARCHAR(40) DEFAULT '充足'",
        },
        "material_classification_experiences": {
            "review_status": "VARCHAR(40) DEFAULT '待审核'",
            "review_note": "TEXT DEFAULT ''",
            "reviewed_by": "VARCHAR(80) DEFAULT ''",
            "reviewed_at": "DATETIME",
        },
        "new_material_summaries": {
            "source_demand_ids": "TEXT DEFAULT '[]'",
            "source_demand_item_ids": "TEXT DEFAULT '[]'",
            "source_details": "TEXT DEFAULT '[]'",
            "manual_values": "TEXT DEFAULT '{}'",
        },
        "projects": {
            "manual_override": "BOOLEAN DEFAULT 0",
            "selectable_override": "BOOLEAN",
            "managed_by": "VARCHAR(120) DEFAULT ''",
            "managed_at": "DATETIME",
        },
        "production_orders": {
            "project_no": "VARCHAR(160) DEFAULT ''",
            "closed_at": "VARCHAR(40) DEFAULT ''",
        },
        "demand_requests": {
            "oa_no": "VARCHAR(160) DEFAULT ''",
            "demand_type": "VARCHAR(120) DEFAULT '002研发'",
            "pr_no": "VARCHAR(160) DEFAULT ''",
        },
        "demand_items": {
            "is_custom_override": "VARCHAR(10)",
            "demand_kind_override": "VARCHAR(10)",
            "oa_no_override": "VARCHAR(160)",
            "required_date_override": "VARCHAR(80)",
            "pr_no": "VARCHAR(160) DEFAULT ''",
            "po_no": "VARCHAR(500) DEFAULT ''",
            "procurement_progress": "VARCHAR(40) DEFAULT ''",
            "procurement_progress_override": "VARCHAR(40) NOT NULL DEFAULT ''",
            "overdue_manual": "BOOLEAN NOT NULL DEFAULT 0",
            "overdue_dismissed": "BOOLEAN NOT NULL DEFAULT 0",
            "overdue_reason": "TEXT NOT NULL DEFAULT ''",
            "procurement_agreed_date": "VARCHAR(80) DEFAULT ''",
            "procurement_warning": "VARCHAR(120) DEFAULT ''",
            "procurement_match_note": "TEXT DEFAULT ''",
            "pr_check": "TEXT DEFAULT ''",
            "po_check": "TEXT DEFAULT ''",
            "source_ref": "VARCHAR(160) DEFAULT ''",
        },
        "drawings": {
            "group_override": "VARCHAR(80) DEFAULT ''",
        },
        "drawing_files": {
            "status": "VARCHAR(40) DEFAULT ''",
            "effective_at": "DATETIME",
            "voided_at": "DATETIME",
        },
    }
    with engine.begin() as connection:
        for table, columns in additions.items():
            if table not in existing:
                continue
            for column, definition in columns.items():
                if column not in existing[table]:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
        if "material_classification_experiences" in existing:
            connection.execute(text(
                "UPDATE material_classification_experiences "
                "SET review_status = '已确认' "
                "WHERE trust_level >= 90 AND (review_status IS NULL OR review_status = '' OR review_status = '待审核')"
            ))


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
