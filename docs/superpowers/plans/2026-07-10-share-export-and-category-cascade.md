# Share Export And Category Cascade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add read-only suggestion export, collapsed share instructions, and a true multi-level category selector across material suggestion entry points.

**Architecture:** Extend the existing workbook builder to accept suggestion dictionaries, add one share-safe export endpoint, and evolve the shared `CategoryCascade` browser component so all call sites inherit the same level-by-level behavior. Keep the existing hidden form field contract and category APIs.

**Tech Stack:** FastAPI, Pydantic, openpyxl, browser JavaScript, CSS, Node test runner, unittest/TestClient.

## Global Constraints

- The share page remains read-only and cannot create, modify, or mark database records.
- Export uses the existing desktop purchase-request template.
- Imported full material codes and `（待编码）` values retain current detection behavior.
- Existing material suggestion and translation flows must continue to work.

---

### Task 1: Share Suggestion Export

**Files:**
- Modify: `tests/test_purchase_template_export.py`
- Modify: `tests/test_batch_purchase_export.js`
- Modify: `app/main.py`
- Modify: `app/static/material_share.html`
- Modify: `app/static/material_share.js`

**Interfaces:**
- Consumes: `build_purchase_request_workbook(template_path, materials)` and current batch row payloads.
- Produces: `POST /api/suggest/materials/export-purchase-template` accepting `items` with a material `code` and attributes.

- [ ] Add API and browser wiring assertions for exporting unsaved suggestion rows.
- [ ] Run focused tests and confirm failures mention the missing endpoint/button.
- [ ] Add the request model, read-only allowlist entry, endpoint, button state, payload collection, and Blob download.
- [ ] Run focused Python and Node tests and confirm they pass.

### Task 2: Default-Collapsed Usage Instructions

**Files:**
- Modify: `tests/test_batch_purchase_export.js`
- Modify: `app/static/material_share.html`

**Interfaces:**
- Produces: a native `<details>` element without the `open` attribute.

- [ ] Add a failing assertion that the usage details are not open by default.
- [ ] Remove the `open` attribute and rerun the focused test.

### Task 3: Multi-Level Category Selects

**Files:**
- Modify: `tests/test_category_cascade.js`
- Modify: `app/static/category_cascade.js`
- Modify: `app/static/index.html`
- Modify: `app/static/app.js`
- Modify: `app/static/styles.css`

**Interfaces:**
- Consumes: `CategoryCascade.createSource({ loadRoots, loadChildren })`.
- Produces: `CategoryCascade.attach(...)` with persistent level selects and unchanged controller methods.

- [ ] Add failing DOM-behavior tests for root, child, and earlier-level reselection.
- [ ] Add failing wiring assertions for the main single-material form.
- [ ] Replace breadcrumb plus current chooser rendering with a level-select container.
- [ ] Mount the component in the main single-material form and synchronize edit/reset/load behavior.
- [ ] Add compact responsive styles and cache-busting versions.
- [ ] Run focused tests, then all Python and Node tests.

### Task 4: Browser Verification

**Files:**
- No production file changes expected.

**Interfaces:**
- Verifies: main page at `http://127.0.0.1:8765/material` and share page at `http://127.0.0.1:8766/`.

- [ ] Restart services so new assets and routes are loaded.
- [ ] Verify root categories appear first and child selects appear only after selection.
- [ ] Generate a share suggestion and verify the export button becomes enabled.
- [ ] Verify the instruction panel starts collapsed and both pages have no incoherent overlap.
