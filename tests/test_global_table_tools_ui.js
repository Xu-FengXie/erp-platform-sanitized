const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), "utf8");

test("every system table keeps filtering and column resizing enabled", () => {
  const staticDir = path.join(root, "app", "static");
  const sources = fs.readdirSync(staticDir)
    .filter((name) => name.endsWith(".html") || name.endsWith(".js"))
    .map((name) => read(path.join("app", "static", name)))
    .join("\n");

  assert.doesNotMatch(sources, /data-table-tools=["']off["']/);
});

test("demand approval loads the shared table tools before rendering tables", () => {
  const html = read("app/static/demand_approval.html");
  assert.match(html, /table_tools\.js/);
  assert.ok(html.indexOf("table_tools.js") < html.indexOf("demand_approval.js"));
});

test("grouped demand tables declare protected group rows", () => {
  const demand = read("app/static/demand_approval.js");

  assert.match(demand, /data-table-grouped="1"/);
  assert.match(demand, /data-table-group-row/);
  assert.match(demand, /data-table-tools-preserve="1"/);
  assert.match(demand, /data-table-column-label="选择"/);
});

test("shared table tools filter input values and preserve grouped row structure", () => {
  const tools = read("app/static/table_tools.js");
  const styles = read("app/static/styles.css");

  assert.match(tools, /function controlValueText\(/);
  assert.match(tools, /function groupedRowSections\(/);
  assert.match(tools, /function applyGroupedState\(/);
  assert.match(tools, /function syncStateRows\(/);
  assert.match(tools, /translate3d\(\$\{finalWidth - startWidth\}px/);
  assert.match(tools, /classList\.add\("is-previewing"\)/);
  assert.match(tools, /setColumnWidth\(table, index, finalWidth, true\)/);
  assert.match(tools, /syncStateRows\(table\);/);
  assert.match(tools, /row\.hasAttribute\("data-table-group-row"\)/);
  assert.match(tools, /table\.dataset\.tableGrouped === "1"/);
  assert.match(styles, /\.table-filter-menu\s*\{[^}]*z-index:\s*1600;/s);
});

test("shared table tools provide Excel-like selection and copy for every data table", () => {
  const tools = read("app/static/table_tools.js");
  const html = read("app/static/bom.html");
  const styles = read("app/static/styles.css");

  assert.match(tools, /table\.classList\.add\("excel-selectable-table"\)/);
  assert.match(tools, /function excelSelectionText\(/);
  assert.match(tools, /function handleExcelPointerDown\(/);
  assert.match(tools, /function handleExcelCopy\(/);
  assert.match(tools, /document\.addEventListener\("pointerdown", handleExcelPointerDown\)/);
  assert.match(tools, /document\.addEventListener\("copy", handleExcelCopy\)/);
  assert.match(styles, /\.excel-selectable-table tbody td\.excel-cell-selected/);
  assert.match(html, /table_tools\.js\?v=20261028-global-filter-1/);
});
