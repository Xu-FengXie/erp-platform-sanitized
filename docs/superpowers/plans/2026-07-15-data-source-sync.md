# Platform Data Source Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make refreshed transfer files update the backend database through explicit, user-editable source bindings.

**Architecture:** Persist one binding per source role in SQLite. Source resolvers prefer the binding and retain the existing automatic matcher only as a first-run fallback. Transfer refresh endpoints invoke one grouped database sync, while module pages continue reading database APIs.

**Tech Stack:** FastAPI, SQLAlchemy 2, SQLite, openpyxl/xlrd, vanilla JavaScript.

## Global Constraints

- Preserve existing manually added materials, categories and unrelated BOMs.
- Do not rebuild the whole database during normal refresh.
- Keep the read-only share service read-only.
- Back up the live SQLite database before the first real synchronization.

---

### Task 1: Persist and resolve data-source bindings

**Files:**
- Modify: `app/models.py`
- Create: `app/source_bindings.py`
- Modify: `app/importer.py`
- Test: `tests/test_data_source_bindings.py`

- [ ] Write failing tests for bound material and management source precedence.
- [ ] Add the `DataSourceBinding` model and source definitions.
- [ ] Make material and management resolvers prefer valid bindings.
- [ ] Run focused tests and confirm they pass.

### Task 2: Synchronize bound sources after transfer refresh

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_data_source_sync.py`

- [ ] Write failing tests for source update and grouped refresh synchronization.
- [ ] Add source binding, source path update and manual sync APIs.
- [ ] Trigger grouped database synchronization from single and all-file refresh.
- [ ] Record status, message and synchronization time.
- [ ] Run focused tests and confirm they pass.

### Task 3: Add shared source controls

**Files:**
- Create: `app/static/data_sources.js`
- Modify: `app/static/codex_transfer.html`
- Modify: `app/static/codex_transfer.js`
- Modify: `app/static/index.html`
- Modify: `app/static/bom.html`
- Modify: `app/static/material_management.html`
- Modify: `app/static/stale_materials.html`
- Modify: `app/static/styles.css`
- Test: `tests/test_data_source_ui.js`

- [ ] Write failing DOM/source-contract tests.
- [ ] Add compact source selectors to the relevant modules.
- [ ] Add editable original source paths to the transfer table.
- [ ] Show last synchronization status and result.
- [ ] Run JavaScript tests and syntax checks.

### Task 4: Migrate current sources and verify live data

**Files:**
- Modify: `data/materials.db` through application APIs.
- Create: `data/backups/materials-before-source-sync-<timestamp>.db`.

- [ ] Back up the current database.
- [ ] Restart the platform to create the binding table.
- [ ] Establish defaults from the current transfer registry.
- [ ] Refresh all bound sources and inspect returned counts.
- [ ] Run all JavaScript and Python tests.
- [ ] Verify the material, BOM, material-management and aging pages in a browser.
