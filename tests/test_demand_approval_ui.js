const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("unsaved line approvals are retained as independent drafts across refreshes", () => {
  const script = read("app/static/demand_approval.js");

  assert.match(script, /itemDrafts:\s*new Map\(\)/);
  assert.match(script, /function captureDecisionDrafts\(/);
  assert.match(script, /approvalState\.itemDrafts\.get\(Number\(item\.id\)\)/);
  assert.match(script, /approvalState\.itemDrafts\.delete\(Number\(itemId\)\)/);
});

test("processed demand requests are collected in a collapsed archive", () => {
  const script = read("app/static/demand_approval.js");

  assert.match(script, /demand-request-archive/);
  assert.match(script, /已处理\/退回/);
  assert.match(script, /<details/);
});

test("approval detail keeps approval and soft deletion while removing unused return/reject actions", () => {
  const script = read("app/static/demand_approval.js");

  for (const action of ["整单批准", "删除需求单"]) {
    assert.match(script, new RegExp(action));
  }
  assert.doesNotMatch(script, /整单退回|整单驳回|退回补充|驳回终止/);
  assert.match(script, /data-demand-whole-action/);
  assert.match(script, /"删除"/);
});

test("material code is prominent and the unified approval cell cannot overlap adjacent columns", () => {
  const script = read("app/static/demand_approval.js");
  const styles = read("app/static/styles.css");

  assert.match(script, /class="demand-material-code"/);
  assert.match(styles, /\.demand-material-code\s*\{[^}]*font-size:\s*14px/s);
  assert.doesNotMatch(script, /function finalCodeControls\(/);
  assert.match(styles, /\.demand-approval-cell\s*\{[^}]*min-width:\s*0/s);
  assert.match(styles, /\.table-wrap table\.demand-approval-table td\s*\{[^}]*white-space:\s*normal/s);
  assert.match(styles, /\.demand-current-result[^}]*overflow-wrap:\s*anywhere/s);
});

test("approval header omits applicant contact details", () => {
  const html = read("app/static/demand_approval.html");
  const script = read("app/static/demand_approval.js");

  assert.doesNotMatch(script, /data\.contact|未填写联系方式/);
  assert.doesNotMatch(script, /data\.department|row\.department|未填写部门/);
  assert.doesNotMatch(html, /流程号、申请人、部门或项目/);
});

test("Kingdee purchase import executes the latest exported file without requiring a selected demand", () => {
  const html = read("app/static/demand_approval.html");
  const script = read("app/static/demand_approval.js");

  const start = script.indexOf("async function startKingdeePurchaseRequestImport()")
  const end = script.indexOf("\nasync function", start + 1)
  const block = script.slice(start, end > start ? end : undefined)
  assert.match(block, /kingdee-purchase-import\/execute/)
  assert.doesNotMatch(block, /selectedKingdeeSelection/)
  assert.match(block, /button\.disabled\s*=\s*true/)
  assert.match(block, /正在导入金蝶/)
  assert.match(html, /demand_approval\.js\?v=20260929-kingdee-purchase-import-stability-1/)
});

test("Kingdee purchase export reports validation failures directly and restores its button", () => {
  const script = read("app/static/demand_approval.js");
  const start = script.indexOf("async function exportKingdeePurchaseRequest()");
  const end = script.indexOf("\nasync function", start + 1);
  const block = script.slice(start, end > start ? end : undefined);

  assert.match(block, /const button = \$\("#demandKingdeeExportBtn"\)/);
  assert.match(block, /button\.disabled\s*=\s*true/);
  assert.match(block, /try\s*\{/);
  assert.match(block, /catch\s*\(error\)\s*\{/);
  assert.match(block, /window\.alert\(`导出金蝶请购单失败：\$\{error\.message\}`\)/);
  assert.match(block, /finally\s*\{[\s\S]*button\.disabled\s*=\s*false/);
});

test("single-demand Kingdee export submits the OA number entered in the approval toolbar", () => {
  const script = read("app/static/demand_approval.js");
  const start = script.indexOf("function selectedKingdeeSelection()");
  const end = script.indexOf("\nasync function", start + 1);
  const block = script.slice(start, end > start ? end : undefined);

  assert.match(block, /oa_no:\s*approvalOaValue\(\)/);
});

test("OA workflow number is visibly labeled immediately before the Kingdee export action", () => {
  const html = read("app/static/demand_approval.html");
  const toolbar = html.match(/<section class="demand-approval-toolbar">([\s\S]*?)<\/section>/)?.[1] || "";

  assert.match(toolbar, /class="demand-approval-oa-field"[\s\S]*>\s*<span>OA流程编号<\/span>[\s\S]*id="demandApprovalOaNo"/);
  assert.ok(toolbar.indexOf("demandApprovalOaNo") < toolbar.indexOf("demandKingdeeExportBtn"));
  assert.match(html, /demandApprovalOaNo[^>]*aria-label="OA流程编号"/);
});

test("pending approval table is compact and keeps supply after quantity", () => {
  const html = read("app/static/demand_approval.html");
  const script = read("app/static/demand_approval.js");
  const styles = read("app/static/styles.css");

  assert.match(
    script,
    /<th>物料代码<\/th><th>名称<\/th><th>规格型号<\/th><th>描述<\/th><th>单位<\/th><th>数量<\/th><th>提交时供应情况<\/th><th>审核<\/th>/,
  );
  assert.doesNotMatch(script, /<small>第 \$\{escapeHtml\(item\.line_no\)\} 行<\/small>/);
  assert.doesNotMatch(script, /<small>\$\{escapeHtml\(item\.trace_no\)\}<\/small>/);
  assert.match(script, /class="demand-quantity-cell"[\s\S]*预计需请购/);
  assert.match(script, /Number\(item\.approved_qty\)\s*>\s*0/);
  assert.match(script, /class="demand-current-result" title=/);
  assert.doesNotMatch(script, /demand-current-result">\$\{statusBadge\(item\.status\)\}<small>/);
  assert.match(styles, /\.demand-approval-table tbody tr:not\(\.demand-pending-group\) td\s*\{[^}]*padding-top:\s*5px[^}]*padding-bottom:\s*5px/s);
  assert.match(styles, /\.demand-decision-controls input,[\s\S]*?\.demand-decision-controls select\s*\{[^}]*height:\s*28px/s);
  assert.match(styles, /\.demand-approval-cell\s*\{[^}]*display:\s*grid[^}]*grid-template-columns:/s);
  assert.match(styles, /\.demand-pending-group\s*\{[^}]*background:\s*#e8f1f4/s);
  assert.match(styles, /\.demand-pending-group td,[\s\S]*?\.approval-workbench-table \.demand-pending-group td\s*\{[^}]*background:\s*#e8f1f4\s*!important/s);
  assert.match(html, /styles\.css\?v=20260819-global-tables-1&rev=20260902-oa-visible-1/);
  assert.match(styles, /tr\.demand-pending-group > td\[colspan\][\s\S]*display:\s*table-cell\s*!important/s);
  assert.match(html, /demand_approval\.js\?v=20260929-kingdee-purchase-import-stability-1/);
});
