const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scriptPath = path.join(__dirname, "..", "app", "static", "material_management.js");

test("material management edit dialog exposes the manual status label", () => {
  const source = fs.readFileSync(scriptPath, "utf8");
  const start = source.indexOf("function openEditDialog");
  const end = source.indexOf("async function loadSummary", start);
  const block = source.slice(start, end);

  assert.match(block, /状态标签/);
  assert.match(block, /name="management_mark"/);
  assert.match(block, /maxlength="40"/);
  assert.match(block, /row\.management_mark/);
  assert.match(block, /辅料标签/);
  assert.match(block, /name="is_auxiliary"/);
});

test("material management table delegates header filters to the full-data API", () => {
  const source = fs.readFileSync(scriptPath, "utf8");
  const tableTools = fs.readFileSync(path.join(__dirname, "..", "app", "static", "table_tools.js"), "utf8");

  assert.match(source, /MATERIAL_MANAGEMENT_TABLE_COLUMNS/);
  assert.match(source, /createMaterialManagementTableAdapter/);
  assert.match(source, /column_filters/);
  assert.match(source, /material-management\/filter-options/);
  assert.match(tableTools, /__tableToolsRemote/);
  assert.match(tableTools, /remote\.getValues/);
  assert.match(tableTools, /remote\.apply/);
  assert.match(tableTools, /selected\.add/);
  assert.match(tableTools, /selected\.delete/);
  assert.match(tableTools, /Array\.from\(selected\)/);
});

test("table header search text becomes the applied filter when checkboxes were not changed", () => {
  const tableTools = fs.readFileSync(path.join(__dirname, "..", "app", "static", "table_tools.js"), "utf8");
  const start = tableTools.indexOf("function filterValuesForApply");
  const end = tableTools.indexOf("\n\n", start);
  assert.notEqual(start, -1);

  const context = { result: null };
  vm.runInNewContext(
    `${tableTools.slice(start, end)}
     result = filterValuesForApply(
       ["库存", "辅料", "在途、辅料"],
       new Set(["库存", "辅料", "在途、辅料"]),
       "辅料",
       false
     );`,
    context
  );

  assert.deepEqual(Array.from(context.result), ["辅料", "在途、辅料"]);
});
