const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

function loadRequisitionRules() {
  const context = { window: {} };
  vm.runInNewContext(read("app/static/material_requisition.js"), context);
  return context.window.MaterialRequisition;
}

test("unit inputs may stay blank and explain that the internal default is 个", () => {
  const html = read("app/static/index.html");
  const app = read("app/static/app.js");
  const share = read("app/static/material_share.js");

  assert.match(html, /<input name="unit" placeholder="可留空，默认个"/);
  assert.doesNotMatch(html, /<input name="unit"[^>]*value="个"/);
  assert.match(app, /\["unit", "可留空，默认个"/);
  assert.match(share, /\["unit", "可留空，默认个"/);
  assert.doesNotMatch(app, /field === "unit" \? DEFAULT_MATERIAL_UNIT/);
  assert.doesNotMatch(share, /field === "unit" \? String\(payload\[field\]/);
  assert.match(app, /const DEFAULT_MATERIAL_UNIT = "个"/);
  assert.match(share, /const DEFAULT_MATERIAL_UNIT = "个"/);
  assert.match(app, /payload\.unit\s*=\s*String\(payload\.unit/);
  assert.equal(loadRequisitionRules().normalizeLine({ unit: "" }).unit, "个");
});

test("default unit alone does not turn a blank batch row into an active row", () => {
  const app = read("app/static/app.js");
  const start = app.indexOf("function rowHasAnyValue");
  const end = app.indexOf("\n}", start);
  assert.match(app.slice(start, end + 2), /unit/);
  assert.equal(loadRequisitionRules().hasLineContent({ unit: "个", material_attr: "外购" }), false);
});
