# 供应链计划与BOM管理优化实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有平台内实现可追踪的多级BOM、版本变更、按日期/项目MRP、异常中心和高性能查询。

**Architecture:** 复用现有SQLAlchemy模型和FastAPI接口，优先通过新增字段、关系索引和服务函数完善现有边界，不重写已有导入链。前端保持现有页面，通过统一分页参数、懒加载接口和缓存状态降低渲染与计算压力。

**Tech Stack:** Python 3、FastAPI、SQLAlchemy、SQLite、原生JavaScript、现有pytest/unittest和Node UI测试。

---

### Task 1: 数据边界和Schema准备

**Files:**
- Modify: `app/models.py`
- Modify: `app/database.py`
- Test: `tests/test_supply_chain_schema.py`

- [ ] **Step 1: Write failing tests**

覆盖BOM版本当前标志、有效日期、变更原因、MRP需求日期/项目和异常状态字段存在性；验证初始化不会删除现有数据。

- [ ] **Step 2: Run the focused test**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_supply_chain_schema -v`

Expected: FAIL，现有模型缺少新增字段或异常记录模型。

- [ ] **Step 3: Add minimal schema changes**

增加向后兼容字段：BOM头的 `is_current`、`effective_from`、`effective_to`、`change_reason`；BOM变更记录的 `bom_header_id`、`operator_time`、`change_reason`；MRP明细的 `required_date`、`project_no`、`project_name`、`shortage_qty`、`delay_days`、`result_status`；新增 `supply_chain_exceptions` 表，字段包含来源模块、来源ID、物料代码、项目、异常类型、等级、状态、消息、created_at、resolved_at。

- [ ] **Step 4: Add migration-safe column checks**

在 `ensure_schema_columns()` 中使用现有的检查式添加逻辑，只新增缺失字段，不执行删除、重建或清空。

- [ ] **Step 5: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_supply_chain_schema -v`

Expected: PASS。

### Task 2: 真正的多级BOM和版本服务

**Files:**
- Modify: `app/main.py`
- Modify: `app/models.py`
- Test: `tests/test_bom_versioned_multilevel.py`

- [ ] **Step 1: Write failing tests**

测试父BOM引用子BOM、递归路径和累计用量；测试循环引用拒绝；测试修改当前版本会复制新版本并保留旧版本；测试每次子项新增/修改/删除产生变更记录。

- [ ] **Step 2: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_bom_versioned_multilevel -v`

Expected: FAIL，现有接口没有版本复制和当前版本约束。

- [ ] **Step 3: Implement version and relationship helpers**

增加有效版本查询、版本复制、版本切换和BOM关系校验函数；递归展开只使用有效版本，保留 `path`、`level`、`cumulative_quantity` 和 `source_bom_code`。

- [ ] **Step 4: Connect existing BOM APIs**

让新增、修改、删除和导入接口调用版本校验与变更记录；已批准或已导出版本不可直接覆盖，返回需要新版本的提示。

- [ ] **Step 5: Run BOM regression tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_bom_multilevel tests.test_bom_versioned_multilevel -v`

Expected: PASS。

### Task 3: 按日期和项目的MRP

**Files:**
- Modify: `app/mrp.py`
- Modify: `app/main.py`
- Test: `tests/test_mrp_date_project.py`

- [ ] **Step 1: Write failing tests**

建立两个项目、两个需求日期和一个多级BOM，验证MRP按项目和日期分别汇总；验证待入库只取 `source_type='待入库'` 的明细；验证延期和建议请购数量输出。

- [ ] **Step 2: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_mrp_date_project -v`

Expected: FAIL，当前MRP只按物料汇总，明细没有日期/项目结果。

- [ ] **Step 3: Implement date/project planning**

将需求日期和项目传入末级展开、供应快照和MRP明细；按交期不晚于需求日期的供应计入可用供应；待入库只读取待入库明细；缺口不足时计算延期天数和建议请购数量。

- [ ] **Step 4: Add result states**

将MRP结果标记为 `充足`、`缺料`、`延期`、`待核对`，并把问题写入异常中心。

- [ ] **Step 5: Run MRP regression tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_mrp.py tests.test_mrp_api.py tests.test_mrp_date_project -v`

Expected: PASS。

### Task 4: 异常中心和顶部指标

**Files:**
- Modify: `app/main.py`
- Modify: `app/static/platform.html`
- Modify: `app/static/platform.js`
- Modify: `app/static/styles.css`
- Test: `tests/test_exception_center.py`, `tests/test_exception_center_ui.js`

- [ ] **Step 1: Write failing tests**

验证异常接口可以按模块、类型、等级、状态、物料代码和项目筛选；验证顶部指标点击会请求对应筛选条件。

- [ ] **Step 2: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_exception_center -v`; `node --test tests/test_exception_center_ui.js`

Expected: FAIL，当前没有统一异常接口和平台入口。

- [ ] **Step 3: Implement API and cards**

新增异常汇总、异常明细、状态更新接口；平台顶部增加可点击指标，跳转到异常中心并携带筛选参数。

- [ ] **Step 4: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_exception_center -v`; `node --test tests/test_exception_center_ui.js`

Expected: PASS。

### Task 5: 服务端分页、懒加载和分类缓存

**Files:**
- Modify: `app/main.py`
- Modify: `app/category_knowledge.py`
- Modify: `app/material_intelligence.py`
- Modify: `app/static/lazy_tree.js`
- Modify: `app/static/pagination.js`
- Modify: `app/static/bom.js`
- Modify: `app/static/mrp.js`
- Test: `tests/test_server_pagination.py`, `tests/test_classification_cache.py`, `tests/test_lazy_loading_ui.js`

- [ ] **Step 1: Write failing tests**

验证BOM、MRP和异常明细接口支持 `page`、`page_size`、`sort_by`、`sort_order`；重复分类指纹命中缓存；树节点只请求直接子级。

- [ ] **Step 2: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_server_pagination tests.test_classification_cache -v`; `node --test tests/test_lazy_loading_ui.js`

Expected: FAIL，现有接口存在固定上限或前端全量渲染。

- [ ] **Step 3: Implement pagination and lazy endpoints**

统一返回 `rows`、`total`、`page`、`page_size`、`pages`；BOM树增加按父级代码读取直接子级的接口；分类查询复用现有知识索引。

- [ ] **Step 4: Implement local cache and async search**

按名称、规格、描述、品牌、分类输入生成稳定指纹；本地候选结果缓存到数据库已有分类审核/经验表；联网搜索在后台线程执行，前端显示异步状态，不覆盖人工分类。

- [ ] **Step 5: Run focused tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_server_pagination tests.test_classification_cache -v`; `node --test tests/test_lazy_loading_ui.js`

Expected: PASS。

### Task 6: 集成验证

**Files:**
- Test: `tests/test_supply_chain_integration.py`
- Test: `tests/test_platform_supply_chain_ui.js`

- [ ] **Step 1: Test the end-to-end flow**

验证多级BOM版本 → 按日期/项目MRP → 缺料和延期异常 → 审批 → 建议请购单的完整链路。

- [ ] **Step 2: Run backend regression**

Run: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`

- [ ] **Step 3: Run frontend regression**

Run: `node --test tests/test_platform_supply_chain_ui.js tests/test_bom_ui.js tests/test_mrp_ui.js tests/test_lazy_tree.js`

- [ ] **Step 4: Verify live service**

访问 `http://127.0.0.1:8765/bom`、`http://127.0.0.1:8765/mrp` 和平台异常中心，确认页面非空、指标可点击、树按需加载、表格分页可用。
