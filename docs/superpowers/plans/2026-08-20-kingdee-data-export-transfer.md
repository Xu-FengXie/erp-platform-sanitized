# 金蝶数据一键引出 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在文件中转页按用户选择串行引出六类金蝶数据，并自动更新中转文件和后台数据库。

**Architecture:** 使用独立任务编排模块管理六类数据定义、后台执行、互斥、文件校验和同步。BOS 基础资料导出与 KIS 业务单据引出分别封装，页面通过启动接口和状态接口轮询，不在请求线程中执行桌面自动化。

**Tech Stack:** FastAPI、SQLAlchemy、Python threading、pywin32/uiautomation、原生 JavaScript、unittest/Node test。

---

### Task 1: 任务定义与串行执行器

**Files:**
- Create: `app/kingdee_data_export.py`
- Create: `tests/test_kingdee_data_export.py`

- [ ] 编写失败测试，验证六类任务定义、固定顺序、空选择拒绝、任务互斥和单项失败后继续。
- [ ] 运行 `python tests/test_kingdee_data_export.py`，确认因实现缺失失败。
- [ ] 实现 `KingdeeDataExportJobs`、任务状态结构和串行执行逻辑。
- [ ] 重跑测试并确认通过。

### Task 2: BOS 命名导出任务

**Files:**
- Modify: `app/kingdee_bos.py`
- Modify: `tests/test_kingdee_bos.py`

- [ ] 编写失败测试，验证可指定分类“物料”和任务名“物料导出/商品品牌导出”。
- [ ] 运行对应测试并确认失败。
- [ ] 将固定物料导入选择泛化为命名交换任务，同时保留原物料导入接口兼容性。
- [ ] 重跑 BOS 全部测试。

### Task 3: KIS 业务数据引出执行器

**Files:**
- Create: `app/kingdee_business_export.py`
- Create: `tests/test_kingdee_business_export.py`

- [ ] 编写失败测试，验证四类菜单路径、维护方案确认、文件/数据引出、文件选择和确认序列。
- [ ] 实现基于控件文本的导航和旧版窗口兜底，导出完成后验证文件变化。
- [ ] 运行执行器测试并确认通过。

### Task 4: 中转与数据库同步接口

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_kingdee_data_export.py`
- Modify: `tests/test_data_source_sync.py`

- [ ] 编写失败测试，验证启动/查询接口、目标路径解析、中转记录更新、数据源绑定和同步调用。
- [ ] 实现 `POST /api/codex-transfers/kingdee-import` 与 `GET /api/codex-transfers/kingdee-import/{job_id}`。
- [ ] 将成功文件交给现有中转转换、绑定和 `sync_bound_data_sources`。
- [ ] 运行相关后端测试。

### Task 5: 文件中转页交互

**Files:**
- Modify: `app/static/codex_transfer.html`
- Modify: `app/static/codex_transfer.js`
- Modify: `app/static/styles.css`
- Create: `tests/test_kingdee_data_export_ui.js`

- [ ] 编写失败 UI 测试，验证按钮、六个复选框、默认选择、进度区和轮询接口。
- [ ] 增加紧凑工具行及逐项状态展示。
- [ ] 实现启动、禁用、轮询、完成后刷新中转库和数据源面板。
- [ ] 运行 Node UI 测试和 JavaScript 语法检查。

### Task 6: 回归与服务验证

**Files:**
- Verify only

- [ ] 运行 Kingdee、文件中转、数据源同步相关 Python 测试。
- [ ] 运行文件中转和全局文件输入约束相关 Node 测试。
- [ ] 检查主平台与文件中转页面 HTTP 200。
- [ ] 不触发真实金蝶引出；真实验收留在用户明确开始实际执行时完成。
