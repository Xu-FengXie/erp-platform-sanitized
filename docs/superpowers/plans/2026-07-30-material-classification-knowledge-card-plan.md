# Material Classification Knowledge Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a persistent, source-backed category knowledge-card layer and use it for fast hybrid material classification.

**Architecture:** A focused knowledge-card module builds and indexes category evidence. The existing classifier retrieves a bounded category scope from that module, then reuses the current scoring, hierarchy, risk, and approval policies. Online evidence is saved with provenance and never silently overrides manually confirmed facts.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, SQLite WAL, built-in text processing, existing `httpx` search client, Node tests.

## Global Constraints

- Preserve current material-code parent-category approval validation.
- Do not add a heavyweight model/runtime dependency.
- Keep offline classification fully functional.
- Back up `data/materials.db` before rebuilding production knowledge cards.
- Use current project patterns and keep changes outside `app/main.py` where practical.

---

### Task 1: Knowledge-card persistence and deterministic generation

**Files:**
- Modify: `app/models.py`
- Create: `app/category_knowledge.py`
- Test: `tests/test_category_knowledge.py`

**Interfaces:**
- Produces `build_category_knowledge_card(session, category_prefix, online_evidence=None)`.
- Produces `rebuild_category_knowledge_cards(session, prefixes=None)` and card serialization/statistics helpers.

- [ ] Write failing model and generation tests using an in-memory SQLite database.
- [ ] Confirm tests fail because the model/module does not exist.
- [ ] Add the knowledge-card model and deterministic evidence extraction.
- [ ] Verify generation is idempotent and cards retain valid category references.

### Task 2: Fast local retrieval and score integration

**Files:**
- Modify: `app/category_knowledge.py`
- Modify: `app/main.py`
- Test: `tests/test_category_knowledge.py`
- Test: `tests/test_classification_checks.py`

**Interfaces:**
- Produces `retrieve_category_knowledge(session, payload, limit=80)`.
- Extends `material_classification_candidates(..., category_prefix_scope=None, knowledge_matches=None)`.

- [ ] Write failing retrieval tests for hard disk versus memory, pin-count connectors, and an empty terminal category.
- [ ] Implement cached character n-gram retrieval with interpretable matched terms.
- [ ] Scope historical material scoring to retrieved terminal categories and exclude disabled materials.
- [ ] Add knowledge-card score/reasons without double-counting bilingual fields.
- [ ] Verify fallback behavior when cards do not yet exist.

### Task 3: Online enrichment and lifecycle hooks

**Files:**
- Modify: `app/category_knowledge.py`
- Modify: `app/main.py`
- Test: `tests/test_category_knowledge.py`

**Interfaces:**
- Produces `enrich_category_knowledge_card(session, prefix, search_fetcher=None)`.
- Adds read/rebuild/enrich API endpoints under `/api/classification-knowledge`.

- [ ] Write failing tests for source provenance, network failure fallback, and bounded enrichment.
- [ ] Implement enrichment using the existing supplier-platform/lightweight search collector.
- [ ] Rebuild cards after category create/update and material create/update.
- [ ] Add bulk rebuild and selected-card enrichment endpoints with bounded request sizes.

### Task 4: Management UI and operational rebuild

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/classification_review.js`
- Modify: `app/static/styles.css`
- Test: `tests/test_classification_review_ui.js`

**Interfaces:**
- Adds knowledge statistics, rebuild, selected enrichment, and card inspection controls to the existing classification-rule section.

- [ ] Write failing UI contract tests.
- [ ] Add compact knowledge-card controls without creating another duplicate system page.
- [ ] Back up the database and rebuild all cards.
- [ ] Enrich a bounded set of high-use/low-confidence categories and retain evidence provenance.

### Task 5: Evaluation and release verification

**Files:**
- Create: `scripts/evaluate_classification_knowledge.py`
- Modify: tests only when a verified regression is found.

**Interfaces:**
- Produces a JSON evaluation report with top-1/top-3 coverage, unresolved cases, average candidate scope, and timing.

- [ ] Run curated regression and database-backed stratified evaluation.
- [ ] Tune only documented score constants when evaluation evidence supports the change.
- [ ] Run full Python and Node suites.
- [ ] Restart services and verify APIs/UI with the browser and zero console errors.

