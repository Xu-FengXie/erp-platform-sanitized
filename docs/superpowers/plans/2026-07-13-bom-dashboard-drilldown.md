# BOM Dashboard Drilldown Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add metric drilldowns, current-view Excel export, compact terminal-BOM specification width, and derived BOM rule checks.

**Architecture:** Build all dashboard datasets in Python and return a common `{metric, title, hint, columns, rows}` contract. Reuse the same contract to render HTML and generate Excel so counts and exports stay aligned.

**Tech Stack:** FastAPI, SQLAlchemy, openpyxl, vanilla JavaScript, CSS, Python unittest, Node test, Playwright.

## Global Constraints

- Do not modify existing BOM records while viewing or exporting.
- Material master remains authoritative for matched component attributes.
- Existing direct, tree, compare, import, edit, and change-record workflows must remain available.

---

### Task 1: Dashboard datasets and rule audit

**Files:**
- Create: `tests/test_bom_dashboard.py`
- Modify: `app/main.py`

**Interfaces:**
- Produces: `build_bom_dashboard_detail(session, metric) -> dict[str, Any]`
- Produces: `build_bom_rule_issues(rows) -> list[dict[str, Any]]`

- [ ] Write tests for BOM summaries, unique component grouping, unmatched rows, and rule issues.
- [ ] Run `python -m unittest discover -s tests -p 'test_bom_dashboard.py'` and confirm missing-interface failures.
- [ ] Implement the shared builders and `/api/bom/dashboard-detail` endpoint.
- [ ] Re-run the focused tests and confirm they pass.

### Task 2: Current-view Excel export

**Files:**
- Modify: `tests/test_bom_dashboard.py`
- Modify: `app/main.py`

**Interfaces:**
- Produces: `bom_dashboard_workbook(data) -> Workbook`
- Produces: `/api/bom/dashboard-export`
- Produces: `/api/bom/terminal-summary/export`

- [ ] Add failing workbook tests for header order and exported row count.
- [ ] Implement dashboard and terminal workbook builders using the screen datasets.
- [ ] Verify workbook tests and response headers.

### Task 3: Clickable summary and active export

**Files:**
- Modify: `tests/test_bom_ui.js`
- Modify: `app/static/bom.html`
- Modify: `app/static/bom.js`

**Interfaces:**
- Consumes: `/api/bom/dashboard-detail?metric=...`
- Produces: `loadDashboardMetric(metric)` and `exportCurrentBomView()`.

- [ ] Add failing static tests for summary buttons, dashboard loading, and current-view export.
- [ ] Render summary cards as buttons and attach metric actions.
- [ ] Render generic dashboard columns and rows in `#bomTable`.
- [ ] Add the result-area export button and route export by active view.

### Task 4: Terminal table layout and browser QA

**Files:**
- Modify: `tests/test_bom_ui.js`
- Modify: `app/static/bom.js`
- Modify: `app/static/styles.css`

**Interfaces:**
- Produces: `.terminal-spec-cell` and fixed terminal table column sizing.

- [ ] Add a failing CSS/static test requiring the 220 px specification column.
- [ ] Add a terminal `colgroup`, wrapping specification cells, and a wide source-path column.
- [ ] Run all Python and Node tests.
- [ ] Restart ports 8765/8766 and verify desktop/mobile with Playwright.
