# 安全同步草稿模块 BOM Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重新读取桌面草稿 BOM，只更新单级模块 BOM，不删除或破坏已组合的多级 BOM 及父子关系。

**Architecture:** 复用现有 BOM Excel 解析、去重和物料主数据同步逻辑，新增独立安全同步脚本。脚本按结构代码或来源文件/工作表匹配已有模块，替换模块自身明细；父级 BOM 的引用明细不触碰。重复定义的数量/代码差异中止，只有备注差异允许合并并写入报告。

**Tech Stack:** Python 3, SQLAlchemy 2, SQLite, openpyxl, unittest/pytest。

**Spec:** 当前对话中的草稿 BOM 安全更新要求。

## Global Constraints

- 不运行会清空全表的 `scripts/import_draft_boms.py`。
- 不执行 `BomHeader` 或 `BomItem` 全表删除。
- 更新前必须备份 `data/materials.db` 到 `data/backups`。
- 不删除父级 BOM 到模块 BOM 的引用；物料名称、规格、单位等从物料主数据同步。

---

### Task 1: 安全同步规则与测试

**Files:**
- Create: `tests/test_safe_draft_module_bom_sync.py`
- Create: `scripts/sync_draft_module_boms_preserve_multilevel.py`

- [x] **Step 1: Write tests for matching, preserving references, duplicate merge, and rollback.**
- [x] **Step 2: Run the focused tests and verify they fail because the safe sync module is missing.**
- [x] **Step 3: Implement pure matching/merge helpers and transactional sync.**
- [x] **Step 4: Run the focused tests and verify they pass.**

### Task 2: Execute the real database synchronization

**Files:**
- Modify: `scripts/sync_draft_module_boms_preserve_multilevel.py`
- Create: `data/backups/materials_before_safe_draft_bom_*.db`
- Create: `output/draft_module_bom_sync_*.json`

- [x] **Step 1: Parse the four current `.xlsx` files and consolidate duplicate modules.**
- [x] **Step 2: Back up the live database before opening the write transaction.**
- [x] **Step 3: Update only matching single-level module headers/items and add absent modules.**
- [x] **Step 4: Commit, write a report, and verify counts and parent references.**

### Task 3: Regression verification

**Files:**
- Modify: none

- [x] **Step 1: Run BOM unit tests and Python syntax checks.**
- [x] **Step 2: Query the live database for preserved multi-level headers, references, and unmatched rows.**
- [x] **Step 3: Report the backup, sync report, updated counts, and any skipped conflicts.**
