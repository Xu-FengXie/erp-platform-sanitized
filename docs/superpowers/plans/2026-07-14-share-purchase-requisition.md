# Share Purchase Requisition Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the read-only material-code suggestion share page into a material requisition page while retaining classification, search, paste import, and new-code suggestions.

**Architecture:** Keep the existing share route and read-only API boundary. Existing materials are selected from the master-data search and copied into requisition lines; only lines whose `new_code_flag` is `是` are sent to the suggestion API. Preview and Excel export consume the same normalized requisition payload, and the backend replaces existing-material attributes with current master data before writing the workbook.

**Tech Stack:** FastAPI, SQLModel/SQLAlchemy, vanilla JavaScript, HTML/CSS, openpyxl, Node test runner, Python unittest.

## Global Constraints

- `是否新增物料代码` defaults to `否` and is the only switch that determines whether a line receives a code suggestion.
- Do not add another suggestion checkbox.
- The share page remains read-only and cannot modify material master data.
- Existing-material names, specifications, brands, units, attributes, and descriptions come from the backend material master by code.
- Remove share-page Excel suggestion import; support clipboard paste for approved tabular exports.
- Every requisition line supports deletion; the whole requisition supports preview before export.

---

### Task 1: Clipboard requisition parser

**Files:**
- Modify: `app/static/material_suggest_paste.js`
- Test: `tests/test_material_suggest_paste.js`

**Interfaces:**
- Consumes: copied Excel/WPS tabular text.
- Produces: `MaterialSuggestPaste.parsePurchase(text, options)` returning all purchase rows with request fields and defaults.

- [ ] **Step 1: Write failing tests** for importing both existing and new-material rows, preserving quantity/date/project/remark/flags, and defaulting remark and flags.
- [ ] **Step 2: Run** `node --test tests/test_material_suggest_paste.js` and confirm failure because `parsePurchase` is missing.
- [ ] **Step 3: Implement** `parsePurchase` using the existing quoted-cell parser and alias mapping without changing legacy `parse` behavior.
- [ ] **Step 4: Re-run** the parser tests and confirm pass.

### Task 2: Requisition UI and interaction rules

**Files:**
- Modify: `app/static/material_share.html`
- Modify: `app/static/material_share.js`
- Modify: `app/static/styles.css`
- Test: `tests/test_share_purchase_requisition.js`
- Test: `tests/test_share_suggest_toolbar.js`
- Test: `tests/test_batch_purchase_export.js`

**Interfaces:**
- Consumes: material search API rows and `parsePurchase` output.
- Produces: normalized requisition rows, selective new-code suggestion requests, preview dialog, and delete actions.

- [ ] **Step 1: Write failing DOM/source contract tests** for removal of Excel import, search selection/add button, request fields, `是/否` defaults, delete, preview, and selective suggestion generation.
- [ ] **Step 2: Run** the focused Node tests and confirm expected failures.
- [ ] **Step 3: Update HTML** to requisition wording and controls: add selected-material action, preview, export, request columns, and preview dialog; remove the file input and Excel-import button.
- [ ] **Step 4: Update JavaScript** so search selections add master-data-backed lines, new-code `否` rows never call the suggestion endpoint, new-code `是` rows do, and preview/export share validation.
- [ ] **Step 5: Update CSS** for a compact two-band requisition layout and responsive preview without horizontal dependence.
- [ ] **Step 6: Re-run** focused Node tests and confirm pass.

### Task 3: Master-backed requisition export

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_purchase_template_export.py`

**Interfaces:**
- Consumes: `SuggestedPurchaseExportRequest` rows with request fields and new/existing flags.
- Produces: a purchase-request workbook named `物料请购单_<timestamp>.xlsx`.

- [ ] **Step 1: Write failing API tests** proving request fields are exported, existing codes are refreshed from master data, and missing existing codes are rejected.
- [ ] **Step 2: Run** the focused Python test and confirm failures against the current suggestion-only schema.
- [ ] **Step 3: Extend request models** with quantity, required date, project, remark, and two flags.
- [ ] **Step 4: Update the endpoint** to fetch existing-material rows from `Material`, preserve request fields, allow unsaved new suggestions, and reject unknown codes marked as existing.
- [ ] **Step 5: Re-run** the focused Python test and confirm pass.

### Task 4: Full verification and service refresh

**Files:**
- Verify only.

**Interfaces:**
- Consumes: completed implementation.
- Produces: verified share page and refreshed service.

- [ ] **Step 1: Run** `node --test tests/*.js` and confirm zero failures.
- [ ] **Step 2: Run** `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` and confirm zero failures.
- [ ] **Step 3: Restart** the share service on port `8766`, verify `/material-share`, static assets, material APIs, and export endpoint return expected status codes.
- [ ] **Step 4: Review the requirements** and report any remaining usability or data-governance risks.
