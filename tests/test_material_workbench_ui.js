const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("material coding page has one unified new material approval list and classification rules", () => {
  const html = read("app/static/index.html");

  assert.match(html, /<title>新增物料编码<\/title>/);
  assert.match(html, /id="newMaterialSummaryRows"/);
  assert.doesNotMatch(html, /id="classificationReviewSummary"/);
  assert.doesNotMatch(html, /id="classificationReviewRows"/);
  assert.match(html, /id="classificationRuleEditor"/);
  assert.match(html, /src="\/static\/classification_review\.js/);
  assert.doesNotMatch(html, /<iframe/);
});

test("material requisition page functionally includes approval and downstream requisition results", () => {
  const html = read("app/static/demand_approval.html");

  assert.match(html, /<title>物料需求请购<\/title>/);
  assert.match(html, /id="demandApprovalMetrics"/);
  assert.match(html, /id="downstreamPurchaseSummary"/);
  assert.match(html, /id="downstreamPurchaseRows"/);
  assert.match(html, /src="\/static\/demand_purchase_results\.js/);
  assert.doesNotMatch(html, /id="purchaseEditor"/);
  assert.doesNotMatch(html, /id="purchaseImportFile"/);
});

test("workflow routes expose only two canonical pages and retain compatibility redirects", () => {
  const main = read("app/main.py");

  assert.match(main, /@app\.get\("\/material"\)[\s\S]*return no_cache_html\("index\.html"\)/);
  assert.match(main, /@app\.get\("\/material-requisition"\)[\s\S]*return no_cache_html\("demand_approval\.html"\)/);
  assert.match(main, /@app\.get\("\/classification-review"\)[\s\S]*RedirectResponse\(url="\/material#classification-review"/);
  assert.match(main, /@app\.get\("\/purchase-requisition"\)[\s\S]*RedirectResponse\(url="\/material-requisition#downstream-purchase"/);
  assert.match(main, /@app\.get\("\/demand-approval"\)[\s\S]*RedirectResponse\(url="\/material-requisition"/);
  assert.doesNotMatch(main, /def workflow_page_response\(/);
});

test("platform presents separate coding and requisition entries instead of four overlapping entries", () => {
  const main = read("app/main.py");
  const platform = read("app/static/platform.html");

  assert.match(main, /"id": "new-material-coding"/);
  assert.match(main, /"path": "\/material"/);
  assert.match(main, /"id": "material-requisition"/);
  assert.match(main, /"path": "\/material-requisition"/);
  assert.match(platform, /href="\/material"/);
  assert.match(platform, /href="\/material-requisition"/);
  assert.doesNotMatch(platform, /href="\/material-workbench"/);
  assert.doesNotMatch(platform, /href="\/purchase-requisition"/);
  assert.doesNotMatch(platform, /href="\/classification-review"/);
});

test("obsolete iframe workbench and standalone duplicate pages are removed", () => {
  for (const relativePath of [
    "app/static/material_workbench.html",
    "app/static/material_workbench.js",
    "app/static/classification_review.html",
    "app/static/purchase_requisition.html",
    "app/static/purchase_requisition.js",
  ]) {
    assert.equal(fs.existsSync(path.join(__dirname, "..", relativePath)), false, relativePath);
  }
});
