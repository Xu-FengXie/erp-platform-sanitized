# Day And Night Theme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 统一平台日夜间配色，并清除分享页夜间模式的白色动态组件。

**Architecture:** 在现有 `styles.css` 末尾增加最终主题令牌和分享页专项覆盖，利用更靠后的样式层统一压过历史组件颜色。保持 HTML、JavaScript 和业务交互不变。

**Tech Stack:** HTML、CSS、原生 JavaScript、浏览器计算样式检查

---

### Task 1: 统一主题令牌

**Files:**
- Modify: `app/static/styles.css`

- [ ] 在样式表末尾定义最终日间与夜间背景、面板、控件、边框及文字变量。
- [ ] 将基础页面、面板、表格、输入框和弹窗接入最终变量。
- [ ] 在浏览器检查主平台两种主题的计算样式。

### Task 2: 分享页夜间专项覆盖

**Files:**
- Modify: `app/static/styles.css`

- [ ] 覆盖申请栏、流程、粘贴区和请购明细动态组件。
- [ ] 将警告、错误、成功和新物料状态转换为深色语义背景。
- [ ] 扫描分享页所有可见元素，确认无高亮白色背景。

### Task 3: 缓存与回归验证

**Files:**
- Modify: `app/static/*.html`

- [ ] 更新共享样式版本参数，确保浏览器立即获取新配色。
- [ ] 检查主平台和分享服务接口。
- [ ] 对分享页日间、夜间分别截图并检查文字、边框、输入框和状态行。

