const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), "utf8");

test("share material query retains the database column definition after removing the coding-page query", () => {
  const columnsScript = read("app/static/material_query_columns.js");
  const mainHtml = read("app/static/index.html");
  const shareHtml = read("app/static/material_share.html");
  const mainScript = read("app/static/app.js");
  const shareScript = read("app/static/material_share.js");

  const columns = Array.from(
    columnsScript.matchAll(/Object\.freeze\(\{\s*key:\s*"([^"]+)",\s*label:\s*"([^"]+)"\s*\}\)/g),
  ).map((match) => match[1]);
  assert.deepEqual(columns, [
    "code",
    "name",
    "spec",
    "product_desc",
    "product_name",
    "product_desc_en",
    "brand",
    "brand_en",
    "unit",
    "material_attr",
    "material_status",
  ]);

  assert.doesNotMatch(mainHtml, /material_query_columns\.js|id="material-detail-tab"|id="materialSearch"/);
  assert.ok(shareHtml.indexOf("/static/material_query_columns.js") < shareHtml.indexOf("/static/material_share.js"));
  assert.doesNotMatch(mainScript, /reloadMaterialQueryPage|loadCategoryMaterials/);
  assert.match(shareScript, /const MATERIAL_COLUMNS = window\.MaterialQueryColumns;/);
  assert.match(shareScript, /SHARE_MATERIAL_COLUMNS\.map\(\(\{ key, label \}\)/);
});

test("share material query renders Product description from the database response", () => {
  const columnsScript = read("app/static/material_query_columns.js");
  const shareScript = read("app/static/material_share.js");
  const backend = read("app/main.py");

  assert.match(columnsScript, /key:\s*"product_desc_en",\s*label:\s*"Product description"/);
  assert.match(shareScript, /tableCell\(row, key\)/);
  assert.match(backend, /Material\.product_desc_en\.like\(text\)/);
  assert.match(backend, /"product_desc_en": material\.product_desc_en/);
});

test("share material query adds live stock transit and location condition without changing main columns", () => {
  const shareScript = read("app/static/material_share.js");
  const backend = read("app/main.py");

  assert.match(shareScript, /key:\s*"material_condition",\s*label:\s*"物料情况"/);
  assert.match(shareScript, /warehouse_stock_text/);
  assert.match(shareScript, /pending_inbound_qty/);
  assert.match(shareScript, /在途/);
  assert.doesNotMatch(shareScript, /<b>库位<\/b>/);
  assert.match(backend, /def material_condition_index/);
});

test("material condition keeps a single stock label and styles quantities by supply type", () => {
  const script = read("app/static/material_share.js");
  const block = script.slice(script.indexOf("function tableCell("), script.indexOf("function requisitionRowForMaterial("));
  const tableCell = vm.runInNewContext(`${block}\ntableCell`, { escapeHtml: (text) => String(text).replaceAll("<", "&lt;") });
  const render = (material_condition) => tableCell({ material_condition }, "material_condition");
  const zero = render({ stock_qty: "0", warehouse_stock_text: "无库存", in_transit_qty: "0", pending_inbound_qty: "0" });
  assert.equal((zero.match(/库存/g) || []).length, 1);
  assert.match(zero, /库存<\/b> <strong class="material-condition-quantity">0<\/strong>/);
  assert.doesNotMatch(zero, /在途|待入库|has-stock|is-incoming/);
  assert.doesNotMatch(zero, /material-condition-location/);
  const populated = render({ stock_qty: "1,234.5", warehouse_stock_text: "项目仓1234.5", in_transit_qty: "9", pending_inbound_qty: "4" });
  assert.match(populated, /title="项目仓1234\.5"/);
  assert.match(populated, /<span class="material-condition-location">项目仓1234\.5<\/span>/);
  assert.match(populated, /has-stock">1,234\.5<\/strong>/);
  assert.match(populated, /在途<\/b> <strong class="material-condition-quantity is-incoming">9<\/strong>/);
  assert.match(populated, /待入库<\/b> <strong class="material-condition-quantity is-incoming">4<\/strong>/);
  assert.doesNotMatch(render({ stock_qty: "-2" }), /has-stock/);
  const withLocation = render({
    stock_qty: "9.5",
    location_text: "DEMO-SYS-1001/原材料(5)、项目仓/装配区(3)、公用原材料仓/暂存区(1.5)",
    in_transit_qty: "9",
  });
  assert.match(withLocation, /title="DEMO-SYS-1001 5、项目仓\/装配区 3、公用原材料仓\/暂存区 1\.5"/);
  assert.match(withLocation, /库存<\/b> <strong class="material-condition-quantity has-stock">9\.5<\/strong>/);
  assert.match(withLocation, /DEMO-SYS-1001 <strong class="material-condition-quantity has-stock">5<\/strong>、项目仓\/装配区 <strong class="material-condition-quantity has-stock">3<\/strong>、公用原材料仓\/暂存区 <strong class="material-condition-quantity has-stock">1\.5<\/strong>/);
  assert.doesNotMatch(withLocation, /\/原材料[ (<]|\(5\)|\(3\)|\(1\.5\)/);
  const negative = render({ stock_qty: "-2", location_text: "项目仓/装配区(-2)" });
  assert.match(negative, /项目仓\/装配区 <strong class="material-condition-quantity">-2<\/strong>/);
  assert.doesNotMatch(negative, /has-stock|\(-2\)/);
});

test("share material query uses compact dedicated column widths", () => {
  const shareScript = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const tableTools = read("app/static/table_tools.js");
  const materialRenderBlock = shareScript.slice(
    shareScript.indexOf("function renderMaterials("),
    shareScript.indexOf("function toggleMaterialInRequisition("),
  );

  assert.doesNotMatch(materialRenderBlock, /<colgroup>/);
  assert.match(shareScript, /class="admin-table share-material-table material-query-table share-material-workbench-table"/);
  assert.match(shareScript, /data-table-key="share-material-query-workbench-v1"/);
  assert.match(shareScript, /data-initial-column-widths="42,138,132,150,136,150,125,150,82,82,58,68,68"/);
  assert.match(styles, /\.share-material-table\.material-query-table\s*\{[^}]*min-width:\s*1380px[^}]*table-layout:\s*fixed/s);
  assert.match(styles, /\.share-material-col-code\s*\{[^}]*width:\s*138px/s);
  assert.match(styles, /\.share-material-col-product_desc\s*\{[^}]*width:\s*150px/s);
  assert.match(styles, /\.share-material-col-product_desc_en\s*\{[^}]*width:\s*150px/s);
  assert.match(styles, /\.share-material-col-unit\s*\{[^}]*width:\s*58px/s);
  assert.match(styles, /\.share-material-workbench-table tbody td\s*\{[^}]*padding:\s*6px 8px[^}]*white-space:\s*nowrap/s);
  assert.match(styles, /\.share-material-workbench-table tbody tr:nth-child\(even\) td\s*\{[^}]*background:/s);
  assert.match(styles, /\.share-material-workbench-table tbody tr:hover td\s*\{[^}]*background:/s);
  assert.match(styles, /th\.share-material-toggle-column \.table-filter-btn\s*\{[^}]*display:\s*none/s);
  assert.match(styles, /\.share-material-description-cell\s*\{[^}]*text-overflow:\s*ellipsis[^}]*white-space:\s*nowrap/s);
  assert.match(shareScript, /class="share-material-description-cell" title=/);
  assert.doesNotMatch(styles, /\.material-condition-cell\s*\{[^}]*min-width:\s*240px/s);
  assert.match(styles, /\.material-condition-cell\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)[^}]*gap:\s*1px/s);
  assert.match(styles, /\.material-condition-cell\s*\{[^}]*font-size:\s*14px[^}]*line-height:\s*1\.3/s);
  assert.match(styles, /\.material-condition-quantity\.has-stock\s*\{[^}]*color:\s*var\(--green\)/s);
  assert.match(styles, /\.material-condition-quantity\.is-incoming\s*\{[^}]*color:\s*var\(--blue\)/s);
  assert.match(tableTools, /const legacySaved = table\.dataset\.initialColumnWidths\s*\?\s*null/);
  assert.match(tableTools, /if \(state\.legacyStorageKey && !table\.dataset\.initialColumnWidths\)/);
});
