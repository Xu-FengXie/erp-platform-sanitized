# Material Master Source Of Truth Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the `materials` table the single source of truth for material basic attributes across BOM, purchase requisition, material-management detail, admin views, and exports.

**Architecture:** Add one focused resolver that bulk-loads material master rows and overlays BOM and source-detail snapshots without N+1 queries. Purchase requisitions keep their business calculations in `main.py`, but resolve existing item snapshots against the same bulk master map. Refresh, rebuild, and startup run a persisted synchronization while all read/export paths resolve live.

**Tech Stack:** Python 3, FastAPI, SQLAlchemy 2, SQLite, unittest/pytest, openpyxl

## Global Constraints

- Material matching is exclusively by exact cleaned material code.
- Matched master data overrides stored snapshots; unmatched rows preserve snapshots and receive a review status.
- Audit/change-history tables must never be rewritten by synchronization.
- BOM quantities, purchase quantities, dates, purpose, remarks, project/order fields, and source trace fields must remain unchanged.
- Use bulk queries for every multi-row resolver.
- This directory is not a Git repository; verification and timestamped database backups replace commit checkpoints.

---

### Task 1: Bulk material-master resolver

**Files:**
- Create: `app/material_master.py`
- Create: `tests/test_material_master_source.py`

**Interfaces:**
- Produces: `load_material_master_map(session, codes) -> dict[str, Material]`
- Produces: `resolve_bom_rows(session, rows) -> list[SimpleNamespace]`
- Produces: `synchronize_bom_rows(session, rows) -> dict[str, int]`
- Produces: `resolve_material_management_detail_rows(session, rows) -> list[SimpleNamespace]`
- Produces: `synchronize_material_management_detail_rows(session, rows) -> dict[str, int]`

- [ ] **Step 1: Write failing resolver tests**

Create tests proving matched BOM parent/child and source-detail fields use `Material`, unmatched rows retain their snapshots, and resolver calls do not mutate stored rows.

- [ ] **Step 2: Run resolver tests and confirm failure**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_material_master_source.py -q`

Expected: FAIL because `app.material_master` does not exist.

- [ ] **Step 3: Implement the minimal bulk resolver**

Use one `SELECT materials WHERE code IN (...)` per row collection, clone rows with `SimpleNamespace`, and share the same overlay functions between live resolution and persisted synchronization.

- [ ] **Step 4: Run resolver tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_material_master_source.py -q`

Expected: all Task 1 tests PASS.

### Task 2: Live and persisted purchase-requisition resolution

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_purchase_requisition.py`
- Modify: `tests/test_material_master_source.py`

**Interfaces:**
- Consumes: `load_material_master_map`
- Produces: `purchase_requisition_live_item_dicts(session, items) -> list[dict[str, Any]]`
- Produces: `synchronize_purchase_requisition_items(session, items=None) -> dict[str, int]`

- [ ] **Step 1: Add failing tests for stale snapshots**

Create a requisition, change the matching `Material` name/spec/stock after creation, then assert detail, summary, and export rows use the new master values and recalculated shortage.

- [ ] **Step 2: Run focused tests and confirm failure**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_purchase_requisition.py tests/test_material_master_source.py -q`

Expected: stale-snapshot assertions FAIL.

- [ ] **Step 3: Add bulk live resolution and synchronization**

Allow `purchase_requisition_item_values` to accept a preloaded material, build request payloads from stored rows, resolve duplicates per requisition, and update only master-derived/risk fields during persisted synchronization.

- [ ] **Step 4: Route requisition detail, summary, and export through live rows**

Update `purchase_requisition_to_dict`, `purchase_requisition_summary`, and `purchase_requisition_export_rows` to consume the live dictionaries.

- [ ] **Step 5: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_purchase_requisition.py tests/test_material_master_source.py -q`

Expected: all focused tests PASS.

### Task 3: Route BOM and admin read/export paths through the resolver

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_bom_dashboard.py`
- Modify: `tests/test_bom_multilevel.py`
- Modify: `tests/test_material_master_source.py`

**Interfaces:**
- Consumes: `resolve_bom_rows`, `resolve_material_management_detail_rows`
- Produces: `resolved_admin_rows(session, table_name, rows) -> list[Any]`
- Produces: live BOM list, parent list, tree, comparison, dashboard, terminal summary, and export responses.

- [ ] **Step 1: Add failing BOM/admin tests**

Assert stale BOM snapshots are replaced in dashboard/tree/terminal/export and admin rows, while BOM change records stay unchanged.

- [ ] **Step 2: Run focused tests and confirm failure**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_bom_dashboard.py tests/test_bom_multilevel.py tests/test_material_master_source.py -q`

Expected: stale BOM values are still returned and tests FAIL.

- [ ] **Step 3: Apply live resolution at API aggregation boundaries**

Resolve queried rows before `bom_item_to_dict`, summaries, tree, comparison, rule audit, terminal aggregation, dashboard detail, workbook export, and admin serialization.

- [ ] **Step 4: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_bom_dashboard.py tests/test_bom_multilevel.py tests/test_material_master_source.py -q`

Expected: all focused tests PASS.

### Task 4: Refresh/rebuild/startup synchronization and production verification

**Files:**
- Modify: `app/main.py`
- Create: `scripts/sync_material_master_dependencies.py`
- Modify: `README.md`

**Interfaces:**
- Produces: `synchronize_all_material_dependencies(session) -> dict[str, Any]`
- Produces: `POST /api/material-master/sync-dependencies`

- [ ] **Step 1: Add a failing end-to-end synchronization test**

Assert BOM, requisition, and material-management detail snapshots update, business quantities remain unchanged, and audit table row counts do not change.

- [ ] **Step 2: Implement the synchronization coordinator**

Call the three persisted synchronizers in one transaction, refresh requisition header totals, and return counts for matched, updated, and unmatched rows.

- [ ] **Step 3: Attach synchronization to startup, rebuild, and material refresh**

Run dependency synchronization after material import and material-management refresh, and expose the manual API for operational recovery.

- [ ] **Step 4: Back up and synchronize the current database**

Create `data/backups/materials_before_master_sync_<timestamp>.db`, then run `.\.venv\Scripts\python.exe scripts\sync_material_master_dependencies.py`.

Expected: JSON output reports synchronized BOM, requisition, and source-detail counts with no database integrity error.

- [ ] **Step 5: Run the complete automated suite**

Run: `.\.venv\Scripts\python.exe -m pytest -q`

Run: `npm test`

Expected: all Python and JavaScript tests PASS.

- [ ] **Step 6: Restart and verify live services**

Restart the main and share services, call health/BOM/requisition/admin endpoints, export sample workbooks, and verify sampled names/specs equal `materials` for the same codes.

