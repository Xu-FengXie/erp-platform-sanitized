const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("transfer station exposes selectable Kingdee data import toolbar", () => {
  const html = read("app/static/codex_transfer.html");
  const script = read("app/static/codex_transfer.js");

  assert.match(html, /id="importKingdeeDataBtn"/);
  assert.match(html, /id="kingdeeExportPassword"/);
  for (const key of ["material", "material_brand", "requested", "in_transit", "pending_inbound", "stock"]) {
    assert.match(html, new RegExp(`value="${key}"`));
  }
  assert.match(html, /id="kingdeeExportProgress"/);
  assert.match(script, /\/api\/codex-transfers\/kingdee-import/);
  assert.match(script, /kingdee-export-option/);
  assert.match(script, /partial_failed/);
  assert.match(script, /await loadTransfers\(\)/);
  assert.match(script, /PlatformDataSources\?\.mount/);
});

test("Kingdee data import requires at least one selected option", () => {
  const script = read("app/static/codex_transfer.js");

  assert.match(script, /请至少勾选一项需要引出的金蝶数据/);
  assert.match(script, /button\.disabled\s*=\s*true/);
});
