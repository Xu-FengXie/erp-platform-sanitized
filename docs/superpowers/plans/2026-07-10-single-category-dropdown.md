# Single Category Dropdown Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Present material classification as one drill-down dropdown and tighten the code/name spacing in both category trees.

**Architecture:** Refactor only the rendering and interaction layer of `CategoryCascade`; retain the hidden input, cached source, selected path, and controller API. Adjust shared tree CSS without changing tree markup or click behavior.

**Tech Stack:** Browser JavaScript, CSS, Node test runner, Playwright CLI.

## Global Constraints

- Keep `category_prefix`, `setValue`, `getValue`, `getSelectedPath`, and `refresh` compatible.
- Preserve imported full material-code and pending-code recognition.
- Apply the same category control to main single, main batch, and share batch entry points.
- Do not change database APIs or write permissions.

---

### Task 1: Single Drill-Down Dropdown

**Files:**
- Modify: `tests/test_category_cascade.js`
- Modify: `app/static/category_cascade.js`
- Modify: `app/static/styles.css`
- Modify: `app/static/index.html`
- Modify: `app/static/material_share.html`

**Interfaces:**
- Consumes: `source.roots()` and `source.children(prefix)`.
- Produces: one `.category-dropdown-trigger`, one `.category-dropdown-popover`, and the unchanged controller API.

- [ ] Add failing tests that require one trigger, one active option list, drill-down, back navigation, and leaf commit.
- [ ] Run `node --test tests/test_category_cascade.js` and confirm failure against the current multiple-select implementation.
- [ ] Replace level-select rendering with a trigger and popover while keeping the hidden input and source cache.
- [ ] Add compact dropdown, focus, mobile, and open-state styles; bump static asset versions.
- [ ] Rerun the focused test and confirm all assertions pass.

### Task 2: Compact Tree Code And Name Spacing

**Files:**
- Modify: `tests/test_tree_click_behavior.js`
- Modify: `app/static/styles.css`

**Interfaces:**
- Produces: `max-content minmax(0, 1fr)` code/name columns with a 5px gap for main and share trees.

- [ ] Add failing CSS assertions for both tree selectors.
- [ ] Run the focused tree test and confirm failure on the current fixed minimum widths.
- [ ] Update the two tree grid rules and rerun the focused test.

### Task 3: Regression And Browser Verification

**Files:**
- No production file changes expected.

**Interfaces:**
- Verifies: `http://127.0.0.1:8765/material` and `http://127.0.0.1:8766/`.

- [ ] Run all Node tests, Python tests, JavaScript syntax checks, and Python compile checks.
- [ ] Restart both local services.
- [ ] Verify drill-down, back, leaf selection, trigger text, outside close, desktop spacing, mobile width, and console errors.
