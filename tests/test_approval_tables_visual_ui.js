const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("demand approval and new-material summary use the shared workbench table UI", () => {
  const demandScript = read("app/static/demand_approval.js");
  const materialHtml = read("app/static/index.html");
  const styles = read("app/static/styles.css");

  assert.match(demandScript, /class="admin-table demand-approval-table approval-workbench-table"/);
  assert.equal(
    (materialHtml.match(/class="new-material-summary-table approval-workbench-table"/g) || []).length,
    2,
  );
  assert.match(
    styles,
    /\.approval-workbench-table thead th\s*\{[^}]*height:\s*38px;[^}]*background:\s*#e8f1f4;[^}]*border-bottom:\s*2px solid #8fb6bd;/s,
  );
  assert.match(styles, /\.approval-workbench-table tbody tr[^}]*:hover td\s*\{/s);
});

test("new-material code cells stay compact in both pending and approved tables", () => {
  const styles = read("app/static/styles.css");

  assert.match(styles, /\.new-material-summary-table th:nth-child\(1\)\s*\{\s*width:\s*32px;/);
  assert.match(styles, /\.new-material-summary-table th:nth-child\(2\)\s*\{\s*width:\s*230px;/);
  assert.match(
    styles,
    /\.new-material-summary-table \.summary-code-input\s*\{[^}]*width:\s*100%;[^}]*max-width:\s*100%;/s,
  );
});

test("approval-table checkboxes cannot stretch the compact header height", () => {
  const styles = read("app/static/styles.css");

  assert.match(
    styles,
    /\.new-material-summary-table input\.summary-selection-checkbox\s*\{[^}]*min-height:\s*15px;/s,
  );
  assert.match(styles, /\.demand-approval-checkbox\s*\{[^}]*min-height:\s*15px;/s);
});

test("new-material summary enables persistent column resizing and input-aware filtering", () => {
  const html = read("app/static/index.html");
  const script = read("app/static/app.js");
  const tableTools = read("app/static/table_tools.js");

  assert.equal((html.match(/data-table-column-key="new-material-summary-/g) || []).length, 2);
  assert.doesNotMatch(html, /new-material-summary-table[^>]*data-table-tools="off"/);
  assert.equal((html.match(/data-table-tools-preserve="1"/g) || []).length, 2);
  assert.ok(html.indexOf("new_material_summary_table_tools.js") < html.indexOf("app.js"));
  assert.match(script, /__tableToolsRemote/);
  assert.match(script, /NewMaterialSummaryTableTools\.columnValues/);
  assert.match(script, /NewMaterialSummaryTableTools\.apply/);
  assert.match(tableTools, /tableToolsPreserve/);
  assert.match(tableTools, /configuredColumnMinimum/);
});
