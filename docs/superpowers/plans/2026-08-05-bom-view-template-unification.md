# BOM View And Template Unification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver two consistent BOM views, live material-master fields, a synchronized standard BOM template, and view-specific exports.

**Architecture:** Extend the existing material-master resolver with transient BOM display attributes, keep hierarchy/aggregation builders as the source of view rows, and centralize workbook generation in one standard-template builder. The UI keeps the existing expandable structure tree but lays every node out with the same columns as the comprehensive BOM.

**Tech Stack:** FastAPI, SQLAlchemy, openpyxl runtime export, vanilla JavaScript/CSS, Node test runner, pytest, Playwright.

## Global Constraints

- Do not change existing BOM source rows solely to display material attributes.
- Do not remove compatibility API routes used by existing imports or saved links.
- Do not modify source BOM workbooks in `成品BOM`, `模块BOM` or `系统BOM`.
- The checkout has no Git metadata; use the existing database backup and test checkpoints instead of commits.

---

### Task 1: Lock The New UI Contract

**Files:**
- Modify: `tests/test_bom_ui.js`

**Interfaces:**
- Consumes: `app/static/bom.html`, `app/static/bom.js`, `app/static/styles.css`
- Produces: assertions for the two-button toolbar, unified field order and narrower left rail

- [ ] Add a test that rejects `showMultilevelBomBtn`, expects `showDirectBomBtn` text `多级BOM`, and keeps `showTerminalBomBtn` text `综合BOM`.
- [ ] Add a test that rejects `出现次数` and `来源路径` in comprehensive rendering and requires `描述`, `Product name`, `Product description`, `供应商`, `Brand`, `计量单位`, with `主数据核对` last.
- [ ] Add a CSS assertion for a left track no wider than `280px`.
- [ ] Run `node --test tests/test_bom_ui.js` and confirm the new assertions fail for the missing behavior.

### Task 2: Enrich BOM Rows From Material Master

**Files:**
- Modify: `app/material_master.py`
- Modify: `app/main.py`
- Modify: `tests/test_bom_multilevel.py`
- Modify: `tests/test_bom_dashboard.py`

**Interfaces:**
- Produces row keys `child_description`, `child_product_name`, `child_product_description`, `child_supplier`, `child_brand_en`
- Consumers: tree, multi-level and terminal-summary builders

- [ ] Add failing tests that update a `Material` row and expect both hierarchy and terminal-summary rows to return all five new fields.
- [ ] Extend `apply_bom_material_master` to populate the transient fields from `Material.product_desc`, `product_name`, `product_desc_en`, `brand` and `brand_en`.
- [ ] Copy the fields through `bom_item_to_dict`, `build_bom_node`, `build_bom_multilevel` and terminal aggregation.
- [ ] Run the focused Python tests and confirm they pass.

### Task 3: Unify The Two BOM Views

**Files:**
- Modify: `app/static/bom.html`
- Modify: `app/static/bom.js`
- Modify: `app/static/styles.css`

**Interfaces:**
- Consumes: enriched `/api/bom/tree` and `/api/bom/terminal-summary` rows
- Produces: `多级BOM` tree-grid and `综合BOM` table with a shared column sequence

- [ ] Remove the duplicate flat multi-level toolbar button and its event listener.
- [ ] Rename the expandable tree button to `多级BOM`.
- [ ] Add one aligned header over the tree and render every node as a depth-indented grid row.
- [ ] Render comprehensive rows in the shared order and place master-data check at the far right.
- [ ] Change the left structure list track to `260px` and give the right workspace the remaining width.
- [ ] Run `node --test tests/test_bom_ui.js` and confirm green.

### Task 4: Build The Live Standard Template And Current-View Export

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_bom_approval_export.py`
- Create: `data/demo/bom-template.xlsx`

**Interfaces:**
- Produces: `ensure_live_bom_standard_template(session) -> Path`
- Produces: `build_bom_standard_workbook(session, bom_code="", view="template") -> BytesIO`
- Produces routes `/api/templates/bom-standard` and `/api/bom/current-view/export`

- [ ] Add failing tests for the five required sheets, live BOM/material rows and view-specific export content.
- [ ] Add a content-version digest over relevant `Material`, `BomHeader` and `BomItem` fields.
- [ ] Build `使用说明`, blank `多级BOM`, blank `综合BOM`, live `BOM索引` and live `物料数据库` sheets with stable styling and filters.
- [ ] For `view=multilevel`, populate `多级BOM`; for `view=terminal`, populate `综合BOM`.
- [ ] Save the current live template atomically to `data/demo/bom-template.xlsx` and return it from the template route.
- [ ] Point `导出当前表格` at the new current-view export route and add a standard-template download action.
- [ ] Run focused Python and JavaScript tests and confirm green.

### Task 5: End-To-End Verification

**Files:**
- Verify: `data/demo/bom-template.xlsx`
- Verify: BOM page at `http://127.0.0.1:8765/bom`

**Interfaces:**
- Consumes: completed implementation
- Produces: verified UI, workbook and service state

- [ ] Run all Python tests under `tests` with plugin auto-load disabled.
- [ ] Run all JavaScript tests.
- [ ] Reopen and inspect the generated template, scan formulas/errors and render every relevant sheet.
- [ ] Use Playwright to verify the toolbar, both BOM views, aligned columns, narrower left rail, export request and zero console errors.
- [ ] Verify platform and share endpoints return HTTP 200.
