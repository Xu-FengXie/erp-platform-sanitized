const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const read = (file) => fs.readFileSync(path.join(root, file), "utf8");

test("production issue details keep shared links and move repeated context into the header", () => {
  const html = read("app/static/production_orders.html");
  const js = read("app/static/production_orders.js");
  const css = read("app/static/production_issues.css");
  assert.match(html, /material_external_links\.js/);
  assert.match(js, /productionIssueHeaderText/);
  assert.match(js, /投料单号：/);
  assert.match(js, /项目：/);
  assert.match(js, /审核：/);
  assert.match(js, /drawing_preview_url/);
  assert.match(js, /material_condition\?\.requested_qty/);
  assert.match(js, /material_condition\?\.warehouse_stock_text/);
  const detailRenderer = js.slice(js.indexOf("async function loadProductionIssues("), js.indexOf("function openProductionReport("));
  assert.doesNotMatch(detailRenderer, /<th>投料单号<\/th>/);
  assert.match(js, /<th>领料情况<\/th><th>投料单号<\/th>/);
  assert.doesNotMatch(js, /<th>批次<\/th>/);
  assert.doesNotMatch(js, /<th>审核<\/th>/);
  assert.match(css, /production-issue-context-separator/);
});

test("detail heading puts copyable BOM numbers immediately after issue numbers", () => {
  const js = read("app/static/production_orders.js");
  const functionBody = js.slice(js.indexOf("function productionDetailHeading("), js.indexOf("async function copyProductionContext("));
  const nodes = { title: { classList: { toggle() {} } }, context: {} };
  const escape = (value) => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
  const context = vm.createContext({ $p: (id) => nodes[id], productionEscape: escape,
    productionCopyValue: (value) => `<span data-production-copy="${escape(value)}">${escape(value)}</span>` });
  vm.runInContext(functionBody, context);
  context.productionDetailHeading("title", "context", null,
    { work_order_no: ["WO1"], issue_no: ["PB1"], bom_code: ["BOM<1>", "BOM2"], project_name: ["Project A"] }, "领料与欠料明细");
  const header = nodes.context.innerHTML;
  assert.ok(header.indexOf("投料单号：") < header.indexOf("BOM编号："));
  assert.ok(header.indexOf("BOM编号：") < header.indexOf("项目："));
  assert.ok(header.includes('data-production-copy="BOM&lt;1>"'));
  assert.ok(header.includes('data-production-copy="BOM2"'));
  context.productionDetailHeading("title", "context", null, {}, "领料与欠料明细");
  assert.match(nodes.context.innerHTML, /BOM编号：<\/span>-<\/span>/);
});
