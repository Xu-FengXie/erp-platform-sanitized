# Material Brand Master Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将桌面“商品品牌.XLS”接入文件中转站和后台数据库，并让金蝶物料导出严格使用品牌名称、代码和备注。

**Architecture:** 新增独立 `MaterialBrand` 主数据表及 `material_brands.py` 解析/匹配模块。品牌中转文件绑定为独立数据源，一键刷新时覆盖同步品牌库；导出时按中文名称或英文备注匹配，缺失或不完整时明确阻止导出。旧 `.XLS` 出现乱码时仅对该文件使用 Excel COM 兼容读取。

**Tech Stack:** FastAPI, SQLAlchemy, SQLite, openpyxl, xlrd, Excel COM, unittest/pytest.

---

### Task 1: 品牌主数据模型与同步

**Files:**
- Create: `app/material_brands.py`
- Modify: `app/models.py`
- Test: `tests/test_material_brands.py`

- [x] 先写测试，覆盖“代码/名称/备注”导入、中文名称和英文备注匹配、重复数据拒绝。
- [x] 运行测试并确认因功能不存在而失败。
- [x] 实现品牌表覆盖同步和标准化匹配。
- [x] 运行测试并确认通过。

### Task 2: 中转识别与持续刷新

**Files:**
- Modify: `app/source_bindings.py`
- Modify: `app/main.py`
- Modify: `app/static/codex_transfer.js`
- Test: `tests/test_data_source_sync.py`
- Test: `tests/test_material_brands.py`

- [x] 先写测试，覆盖品牌模块识别和品牌数据源刷新。
- [x] 运行测试并确认失败。
- [x] 增加 `material_brand` 数据源、模块识别和同步分组。
- [x] 为乱码旧 `.XLS` 增加 Excel COM 兼容转换。
- [x] 运行相关测试并确认通过。

### Task 3: 金蝶导出品牌映射

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_new_material_summary.py`

- [x] 先写测试，验证 `商品品牌_FName=名称`、`商品品牌_FNumber=代码`、`Brand=备注`。
- [x] 增加品牌缺失或备注为空时的导出阻断。
- [x] 运行测试并确认失败。
- [x] 修改导出行生成和模板校验规则。
- [x] 运行测试并确认通过。

### Task 4: 实际接入与验证

**Files:**
- Update generated state: `data/codex_transfers/registry.json`
- Update database: `data/materials.db`

- [x] 从桌面源文件建立可持续刷新的品牌中转记录。
- [x] 自动绑定“物料品牌主数据”并同步数据库。
- [x] 核对品牌数量、抽样名称/代码/备注及绑定状态。
- [x] 运行完整相关测试并重启服务，验证接口可访问。
