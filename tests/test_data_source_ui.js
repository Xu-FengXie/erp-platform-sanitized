const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("shared source controls call binding and synchronization APIs", () => {
  const source = read("app/static/data_sources.js");

  assert.match(source, /\/api\/data-sources/);
  assert.match(source, /method:\s*"PUT"/);
  assert.match(source, /data-source-synced/);
});

test("transfer source binding panel exposes one-click system data refresh", () => {
  const html = read("app/static/codex_transfer.html");
  const source = read("app/static/codex_transfer.js");

  assert.match(html, /id="refreshSystemDataSourcesBtn"/);
  assert.match(html, /id="systemDataSourcesRefreshResult"/);
  assert.match(source, /\/api\/data-sources\/sync/);
  assert.match(source, /source_keys:\s*\[\]/);
  assert.match(source, /refreshSystemDataSourcesBtn/);
});

test("core data modules expose editable source controls", () => {
  const material = read("app/static/index.html");
  const bom = read("app/static/bom.html");
  const management = read("app/static/material_management.html");
  const aging = read("app/static/stale_materials.html");

  assert.match(material, /data-source-keys="material_master"/);
  assert.match(bom, /data-source-keys="bom_master"/);
  assert.match(management, /management_requested,management_in_transit,management_pending_inbound,management_stock,management_allocated,management_auxiliary,management_aging/);
  assert.match(aging, /data-source-keys="management_aging"/);
  for (const html of [material, bom, management, aging]) {
    assert.match(html, /\/static\/data_sources\.js/);
  }
});

test("transfer station creates and replaces transfers through manual file selection", () => {
  const html = read("app/static/codex_transfer.html");
  const source = read("app/static/codex_transfer.js");

  assert.match(html, /data-source-keys="all"/);
  assert.match(html, /id="transferSourceFiles"[^>]*type="file"[^>]*multiple/);
  assert.doesNotMatch(html, /id="transferSourcePath"/);
  assert.doesNotMatch(html, /id="transferRecursive"/);
  assert.match(source, /new FormData\(\)/);
  assert.match(source, /\/api\/codex-transfers\/upload/);
  assert.match(source, /data-replace-transfer/);
  assert.match(source, /\/replace/);
  assert.doesNotMatch(source, /data-transfer-source-path/);
  assert.doesNotMatch(source, /method:\s*"PUT"/);
});

test("transfer station exposes safe deletion for old transfer files", () => {
  const html = read("app/static/codex_transfer.html");
  const source = read("app/static/codex_transfer.js");

  assert.match(html, /原文件更新后请点“更新文件”重新选择/);
  assert.match(source, /data-delete-transfer/);
  assert.match(source, /method:\s*"DELETE"/);
  assert.match(source, /已删除中转文件/);
  assert.match(source, /PlatformDataSources\?\.mount/);
  assert.match(source, /data-table-column-key="codex-transfer-library-v3"/);
  assert.match(source, /data-min-column-widths="220,260,170,150,80,210"/);
  assert.match(source, /source_binding_labels/);
  assert.match(source, /disabled/);
});
