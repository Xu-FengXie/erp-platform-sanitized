# 物料智能分类准确性提升 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立可信经验隔离、逐级分类决策、保守自动采用门槛和人工审核闭环。

**Architecture:** 保留 `app.main` 现有分类入口，把可独立测试的审核与决策逻辑放入分类学习/策略模块。SQLite 保存审核记录和可维护规则，新的审核页面只调用结构化 API，不在前端重复计算分类结果。

**Tech Stack:** FastAPI、SQLAlchemy、SQLite、原生 JavaScript/CSS、Python unittest、Node.js DOM 文本回归测试、Playwright。

## Global Constraints

- 不自动改写现有物料代码或物料分类。
- 低可信反馈必须先审核，不能直接参与智能分类。
- 自动采用必须满足高证据、足够分差、完整末级路径且无冲突。
- 中英文同义字段不得重复计分。
- 数据库结构变更前必须备份 `data/materials.db`。

---

### Task 1: 可信经验审核状态

**Files:**
- Modify: `app/models.py`
- Modify: `app/database.py`
- Modify: `app/classification_learning.py`
- Test: `tests/test_classification_checks.py`

**Interfaces:**
- `classification_experience_is_trusted(row) -> bool`
- `upsert_classification_experience(...)` 根据来源设置 `review_status`
- `matching_classification_experiences(...)` 只返回已确认经验

- [ ] 写低可信分享反馈不参与匹配、后台确认参与匹配的失败测试。
- [ ] 运行定向测试并确认因缺少审核隔离而失败。
- [ ] 增加经验审核字段、迁移定义和可信过滤。
- [ ] 再次运行定向测试并确认通过。

### Task 2: 逐级决策与自动采用策略

**Files:**
- Create: `app/classification_policy.py`
- Modify: `app/main.py`
- Test: `tests/test_classification_checks.py`

**Interfaces:**
- `build_hierarchy_decision(candidates, categories) -> dict`
- `classification_action(confidence, hierarchy, conflicts) -> dict`

- [ ] 写候选分差不足时停止自动采用、完整高置信度路径才自动采用的失败测试。
- [ ] 运行定向测试并确认失败原因正确。
- [ ] 实现父子路径、逐级候选分差和三档动作。
- [ ] 将分类接口和编码推断切换到统一动作，不再自动套用中置信度结果。
- [ ] 运行分类测试并修复兼容回归。

### Task 3: 分类知识规则与冲突排除

**Files:**
- Modify: `app/models.py`
- Create: `app/classification_rules.py`
- Modify: `app/main.py`
- Test: `tests/test_classification_checks.py`

**Interfaces:**
- `category_rule_score(payload, category, rule) -> (score, conflicts, reasons)`
- `ensure_default_classification_rules(session) -> None`

- [ ] 写正向词增强候选、排除词阻止错误候选的失败测试。
- [ ] 实现分类规则表和硬盘/内存等默认规则。
- [ ] 候选排序接入规则分，明确冲突候选直接排除。
- [ ] 运行定向测试确认规则不会让中英文重复加分。

### Task 4: 分类审核记录与 API

**Files:**
- Modify: `app/models.py`
- Create: `app/classification_review.py`
- Modify: `app/main.py`
- Test: `tests/test_classification_review.py`

**Interfaces:**
- `capture_classification_review(session, payload, result, source) -> MaterialClassificationReview`
- `GET /api/classification-reviews`
- `GET /api/classification-reviews/summary`
- `POST /api/classification-reviews/{id}/decision`
- `GET/PUT /api/classification-rules/{category_prefix}`

- [ ] 写审核记录按指纹去重、批准后生成可信经验、纠正后保存最终分类的失败测试。
- [ ] 实现审核表、序列化、统计及审核 API。
- [ ] 分类接口保存审核记录，测试中保留可关闭的捕获开关。
- [ ] 运行审核与分类测试。

### Task 5: 分类审核中心界面

**Files:**
- Create: `app/static/classification_review.html`
- Create: `app/static/classification_review.js`
- Modify: `app/static/styles.css`
- Modify: `app/static/platform.html`
- Modify: `app/main.py`
- Test: `tests/test_classification_review_ui.js`

**Interfaces:**
- 页面 `/classification-review`
- 列表、状态筛选、候选证据、确认/纠正/驳回、规则维护。

- [ ] 写页面路由、关键控件和 API 调用的失败测试。
- [ ] 实现紧凑审核页面和平台入口。
- [ ] 运行 Node UI 回归测试。

### Task 6: 备份、迁移与完整验证

**Files:**
- Create: `data/backups/classification-accuracy-<timestamp>/materials.db`
- Modify: `docs/物料请购智能判定执行标准.md`

- [ ] 复制正式数据库并核对备份文件大小。
- [ ] 启动应用触发结构迁移，核对两条低可信历史经验均为待审核。
- [ ] 运行完整 Python 测试。
- [ ] 运行全部 Node.js 测试。
- [ ] 用真实数据库验证硬盘不进入内存卡、低置信度不自动套类。
- [ ] 启动服务并用 Playwright 检查审核中心、物料请购页和分享页。
