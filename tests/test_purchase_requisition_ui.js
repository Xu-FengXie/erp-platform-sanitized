const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("merged material requisition page keeps approval, conversion, tracking and export", () => {
  const html = read("app/static/demand_approval.html");
  const approval = read("app/static/demand_approval.js");
  const downstream = read("app/static/demand_purchase_results.js");

  assert.match(html, /物料需求请购/);
  assert.match(html, /id="demandRequestList"/);
  assert.match(html, /id="demandConvertSelectedBtn"/);
  assert.match(html, /id="downstreamPurchaseSummary"/);
  assert.match(html, /id="downstreamPurchaseRows"/);
  assert.match(approval, /\/api\/demand-requests\/convert/);
  assert.match(downstream, /\/api\/purchase-requisitions\/summary/);
  assert.match(downstream, /\/api\/purchase-requisitions\?/);
  assert.match(downstream, /\/api\/purchase-requisitions\/\$\{.*\}\/export/);
  assert.match(downstream, /\/api\/purchase-requisitions\/\$\{.*\}/);
});

test("duplicate formal requisition creation, import, editing and status approval UI is absent", () => {
  const html = read("app/static/demand_approval.html");
  const downstream = read("app/static/demand_purchase_results.js");

  for (const id of ["newPurchaseBtn", "purchaseEditor", "purchaseImportFile", "purchaseTransferSelect", "purchaseStatusActions"]) {
    assert.doesNotMatch(html, new RegExp(`id="${id}"`));
  }
  assert.doesNotMatch(downstream, /method:\s*"POST"/);
  assert.doesNotMatch(downstream, /method:\s*"PUT"/);
  assert.doesNotMatch(downstream, /\/status/);
  assert.doesNotMatch(downstream, /material-lookup/);
});

test("demand approval aggregates all pending rows with the unified approval columns", () => {
  const approval = read("app/static/demand_approval.js");

  assert.match(approval, /\/api\/demand-requests\/pending-items/);
  assert.match(approval, /id="demandApprovalSelectAll"[\s\S]*物料代码[\s\S]*提交时供应情况[\s\S]*名称[\s\S]*规格型号[\s\S]*描述[\s\S]*单位[\s\S]*数量[\s\S]*审核/);
  assert.match(approval, /可用库存/);
  assert.match(approval, /在途\/待入库可用/);
  assert.match(approval, /data-demand-group/);
  assert.match(approval, /data-demand-item-select/);
});
