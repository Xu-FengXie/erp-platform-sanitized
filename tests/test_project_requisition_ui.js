const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("share requisition keeps project codes internal and displays project names in requisition fields", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const requisition = read("app/static/material_requisition.js");

  assert.match(html, /id="shareProjectDetailsBtn"/);
  assert.match(html, /id="shareProjectDetailsDialog"/);
  assert.match(script, /\/api\/projects\?selectable_only=true/);
  assert.match(script, /生产备料/);
  assert.match(script, /已结项/);
  assert.match(script, /name="project_code"/);
  assert.match(script, /return \[name, status/);
  assert.doesNotMatch(script, /return \[code, name, status/);
  assert.match(requisition, /请选择进行中或已结项的项目/);
});

test("merged requisition results show project names without re-entering project master data", () => {
  const html = read("app/static/demand_approval.html");
  const script = read("app/static/demand_purchase_results.js");

  assert.match(html, /审批后请购结果/);
  assert.match(script, /row\.project_name \|\| row\.purpose/);
  assert.doesNotMatch(html, /id="purchaseProjectSelect"/);
  assert.doesNotMatch(html, /id="purchaseProjectList"/);
});

test("material requisition page manages project details and purpose options", () => {
  const html = read("app/static/demand_approval.html");
  const script = read("app/static/demand_approval.js");
  const styles = read("app/static/styles.css");
  const toolbar = html.match(/<section class="demand-approval-toolbar">([\s\S]*?)<\/section>/)?.[1] || "";

  assert.match(html, /id="projectManagementBtn"/);
  assert.match(html, /class="demand-approval-toolbar"[\s\S]*id="projectManagementBtn"/);
  assert.ok(toolbar.indexOf("demandApprovalQueryBtn") < toolbar.indexOf("demandConvertSelectedBtn"));
  assert.ok(toolbar.indexOf("demandConvertSelectedBtn") < toolbar.indexOf("projectManagementBtn"));
  assert.match(styles, /#demandApprovalSearch\s*\{[\s\S]*?max-width:\s*480px;/);
  assert.match(styles, /#demandConvertSelectedBtn\s*\{[\s\S]*?width:\s*auto;/);
  assert.match(html, /id="projectManagementDialog"/);
  assert.match(html, /id="projectManagementForm"/);
  assert.match(html, /name="is_selectable"/);
  assert.match(script, /\/api\/projects/);
  assert.match(script, /projectManagementState\.editingCode\s*\?\s*"PUT"\s*:\s*"POST"/);
});

test("file transfer UI labels project data and purchase template modules", () => {
  const html = read("app/static/codex_transfer.html");
  const script = read("app/static/codex_transfer.js");

  assert.match(html, /value="project_master"/);
  assert.match(html, /value="purchase_requisition"/);
  assert.match(script, /project_master:\s*"项目清单"/);
  assert.match(script, /purchase_requisition:\s*"物料请购"/);
});
