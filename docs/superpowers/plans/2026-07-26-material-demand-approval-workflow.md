# Material Demand Approval Workflow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a traceable material-demand submission, PMC line approval, new-material coding, formal requisition conversion, and status-tracking workflow on top of the existing platform.

**Architecture:** Add a separate demand domain while retaining `purchase_requisitions` as the formal downstream requisition. Public endpoints are narrowly allow-listed; internal approval uses append-only events, immutable supply snapshots, and quantity-bearing links to formal requisition lines.

**Tech Stack:** FastAPI, SQLAlchemy 2, SQLite, vanilla JavaScript, HTML/CSS, Python unittest, Node test runner, Playwright.

## Global Constraints

- Preserve all existing material, BOM, management, purchase-requisition, and new-material-summary data.
- Keep `materials` as the source of truth for material base attributes.
- Public sharing must not expose internal approval or database mutation APIs.
- A new material cannot convert to a formal requisition until its final code exists in `materials`.
- Use Beijing network-adjusted timestamps through `network_beijing_now`.
- Back up `data/materials.db` and changed source files before schema migration.

---

### Task 1: Demand domain and database migration

**Files:**
- Modify: `app/models.py`
- Modify: `app/database.py`
- Create: `app/demand_workflow.py`
- Create: `tests/test_demand_workflow.py`

**Interfaces:**
- Produces: `create_demand_request`, `track_demand_request`, `list_demand_requests`, `decide_demand_item`, `convert_approved_demands`, and demand serialization helpers.

- [ ] Write failing tests for unique flow numbers, idempotent submit, hashed query codes, immutable submit snapshots, line decisions, and conversion guards.
- [ ] Run `python -m unittest tests.test_demand_workflow -v` and confirm failures are caused by the missing domain.
- [ ] Add `DemandRequest`, `DemandItem`, `DemandSupplySnapshot`, `DemandEvent`, and `DemandDocumentLink` models with indexes and uniqueness constraints.
- [ ] Implement demand creation, supply calculation, tracking authorization, event creation, line decisions, header status recomputation, and formal requisition conversion.
- [ ] Run the focused test until all cases pass.

### Task 2: Public submission and tracking API

**Files:**
- Modify: `app/main.py`
- Create: `tests/test_demand_api.py`

**Interfaces:**
- Produces: `POST /api/public/demand-requests`, `POST /api/public/demand-requests/track`, and internal demand list/detail/decision/conversion endpoints.

- [ ] Write failing API tests for valid submission, duplicate idempotency, invalid query code, request limits, and blocked public approval calls.
- [ ] Run the focused Python and Node tests and confirm expected failures.
- [ ] Add Pydantic request schemas, endpoint handlers, size limits, formula-safe text normalization, and share allow-list entries.
- [ ] Keep public write restrictions in the port 8766 read-only middleware and expose only the approved demand endpoints.
- [ ] Run the focused tests until all cases pass.

### Task 3: Share-page submission and applicant tracking

**Files:**
- Modify: `app/static/material_share.html`
- Modify: `app/static/material_share.js`
- Modify: `app/static/styles.css`
- Create: `tests/test_share_demand_submission.js`

**Interfaces:**
- Consumes: public demand submission and tracking APIs.
- Produces: applicant header, submit confirmation, downloadable tracking receipt, and demand status dialog.

- [ ] Write failing DOM-oriented tests for applicant validation, payload creation, idempotency-key reuse, submit confirmation, and tracking display.
- [ ] Run `node --test tests/test_share_demand_submission.js` and confirm the missing UI behavior fails.
- [ ] Add compact applicant controls, `提交需求单`, `申请查询`, confirmation dialog, and timeline rendering without changing existing row-entry behavior.
- [ ] Preserve row data after submission and prevent duplicate clicks while a request is in flight.
- [ ] Run the focused test until it passes.

### Task 4: PMC demand approval workbench

**Files:**
- Modify: `app/main.py`
- Create: `app/static/demand_approval.html`
- Create: `app/static/demand_approval.js`
- Modify: `app/static/styles.css`
- Modify: `app/static/platform.html`
- Create: `tests/test_demand_approval_ui.js`

**Interfaces:**
- Consumes: internal demand list/detail/decision/conversion APIs.
- Produces: filters, request detail, supply freshness warning, line decision editor, event timeline, and conversion action.

- [ ] Write failing UI tests for platform navigation, demand filters, line decisions, mandatory decision notes, snapshots, and conversion controls.
- [ ] Run the focused Node test and confirm expected failures.
- [ ] Add `/demand-approval`, internal APIs, approval page markup and behavior, status badges, quantity fields, and stale-source warnings.
- [ ] Update each decision through the API and reload the full document chain after a successful action.
- [ ] Run focused Python and Node tests until they pass.

### Task 5: New-material summary and formal requisition linkage

**Files:**
- Modify: `app/main.py`
- Modify: `app/models.py`
- Modify: `app/database.py`
- Modify: `tests/test_new_material_summary.py`
- Modify: `tests/test_purchase_requisition.py`

**Interfaces:**
- Consumes: approved demand items marked as new material.
- Produces: demand-backed new-material summaries and exact demand-to-requisition quantity links.

- [ ] Write failing tests showing demand new-material rows enter the summary, approved final codes flow back, unsynced codes block conversion, and grouped requisitions preserve source quantities.
- [ ] Run the focused tests and confirm expected failures.
- [ ] Extend summary synchronization with demand source IDs and update demand items after approval and material-master refresh.
- [ ] Add demand-chain data to formal requisition detail and export remarks without changing the visible project-name-only requirement.
- [ ] Run focused tests until they pass.

### Task 6: Verification, rollback evidence, and live UI check

**Files:**
- Modify: `README.md`
- Create: `docs/物料需求申请审批操作说明.md`

**Interfaces:**
- Produces: operator instructions, backup path, test evidence, and verified local URLs.

- [ ] Run the complete Python test suite and complete Node test suite.
- [ ] Start both platform and share services and verify health endpoints.
- [ ] Use Playwright at desktop width to submit a controlled request, track it, approve it, and generate a formal requisition; verify no browser console errors.
- [ ] Confirm the original material, BOM, management, and purchase pages still load.
- [ ] Record backup location, database counts before/after, and any remaining Kingdee manual step in the operator document.
