const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

function read(path) {
  return fs.readFileSync(path, "utf8");
}

test("main material page delegates individual and batch suggestions to the share workspace", () => {
  const html = read("app/static/index.html");
  const script = read("app/static/app.js");
  assert.doesNotMatch(html, /data-panel-id="material-suggest"/);
  assert.doesNotMatch(html, /data-panel-id="batch-material-suggest"/);
  assert.doesNotMatch(html, /data-panel-id="category-suggest"/);
  assert.doesNotMatch(html, /data-panel-id="batch-add"/);
  assert.match(html, /id="materialEditDialog"/);
  assert.match(html, /id="materialForm"/);
  assert.match(script, /materialEditDialog[\s\S]*?showModal\(\)/s);
  assert.match(script, /materialEditDialog[\s\S]*?close\(\)/s);
  for (const removedId of [
    "addBatchSuggestRowBtn",
    "runBatchSuggestBtn",
    "clearBatchSuggestBtn",
    "importBatchSuggestBtn",
    "loadBatchSuggestTransferBtn",
    "parseBatchSuggestPasteBtn",
    "clearBatchSuggestPasteBtn",
  ]) {
    assert.doesNotMatch(script, new RegExp(`\\$\\(\"#${removedId}\"\\)\\.addEventListener`));
  }
});

test("material code page visibly includes the new material summary approval workspace", () => {
  const html = read("app/static/index.html");
  const script = read("app/static/app.js");

  assert.match(html, /data-panel-id="new-material-summary"/);
  assert.match(html, /id="newMaterialSummaryRows"/);
  assert.match(html, /id="syncNewMaterialSummaryBtn"/);
  assert.match(html, /id="exportNewMaterialSummaryBtn"/);
  assert.match(html, /id="approveSelectedNewMaterialSummaryBtn"[\s\S]*id="loadNewMaterialSummaryBtn"/);
  assert.doesNotMatch(html, /id="newMaterialSummarySourceFolder"/);
  assert.doesNotMatch(html, /id="newMaterialSummaryImportFile"/);
  assert.match(html, /id="newMaterialSummaryTransferSelect"/);
  assert.match(html, /id="kingdeeCreateMaterialsBtn"/);
  assert.match(html, /id="newMaterialSummarySelectAll"[\s\S]*<th>物料代码<\/th>[\s\S]*<th>名称<\/th>[\s\S]*<th>规格型号<\/th>[\s\S]*<th>描述<\/th>[\s\S]*<th>商品品牌<\/th>[\s\S]*<th>单位<\/th>[\s\S]*<th>数量<\/th>[\s\S]*<th>审核<\/th>/);
  assert.doesNotMatch(html, /<th>申请单号<\/th>/);
  assert.match(script, /function loadNewMaterialSummary\(/);
  assert.match(script, /function syncNewMaterialSummary\(/);
  assert.doesNotMatch(script, /正在读取指定文件夹并汇总新增物料/);
  assert.match(script, /sourcePriority[\s\S]*demand:\s*0/);
  assert.match(script, /summary-row-checkbox/);
  assert.match(script, /summary-group-checkbox/);
  assert.match(script, /function isCompleteSummaryMaterialCode\(/);
  assert.match(html, /new_material_summary_policy\.js[\s\S]*app\.js/);
  assert.doesNotMatch(html, /<th>智能建议<\/th>/);
  assert.match(script, /NewMaterialSummaryPolicy\.evaluateClassification/);
  assert.match(script, /NewMaterialSummaryPolicy\.validateApproval/);
  assert.doesNotMatch(
    script,
    /classification\.final_category_prefix\s*\|\|\s*classification\.suggested_category_prefix\s*\|\|\s*row\.category_prefix/,
  );
  assert.match(script, /function approveSelectedNewMaterialSummary\(/);
  assert.match(script, /\/api\/new-material-summary\/bulk-decision/);
  const rowRenderer = script.match(/function newMaterialSummaryRow\([\s\S]*?\n\}/)?.[0] || "";
  assert.doesNotMatch(rowRenderer, /newMaterialApplicationLink\(group\)/);
  assert.doesNotMatch(script, /function importNewMaterialSummaryWorkbook\(/);
  assert.doesNotMatch(script, /function importBatchSuggestWorkbook\(/);
  assert.doesNotMatch(script, /function importBatchWorkbook\(/);
  assert.match(script, /new-material-summary-order-row/);
  assert.match(script, /\/material-requisition\?query=/);
  assert.match(script, /function decideNewMaterialSummary\(/);
  assert.match(script, /\/api\/new-material-summary/);
  assert.match(script, /function refreshSummaryCodeForCategory\(/);
  assert.match(script, /\/code-suggestion\?category_prefix=/);
  assert.match(script, /categoryInput[\s\S]*refreshSummaryCodeForCategory\(rowElement, categoryInput\)/);
});
