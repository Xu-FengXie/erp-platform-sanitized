const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

test("only the Codex transfer station exposes local file inputs", () => {
  const staticDir = path.join(__dirname, "..", "app/static");
  const htmlFiles = fs.readdirSync(staticDir).filter((name) => name.endsWith(".html"));
  const offenders = [];

  for (const name of htmlFiles) {
    const html = fs.readFileSync(path.join(staticDir, name), "utf8");
    if (name !== "codex_transfer.html" && /<input[^>]+type="file"/i.test(html)) offenders.push(name);
  }

  assert.deepEqual(offenders, []);
  const management = fs.readFileSync(path.join(staticDir, "material_management.html"), "utf8");
  const material = fs.readFileSync(path.join(staticDir, "index.html"), "utf8");
  assert.match(management, /id="managementTransferSelect"/);
  assert.doesNotMatch(management, /id="managementImportFile"/);
  assert.match(material, /id="newMaterialSummaryTransferSelect"/);
  assert.doesNotMatch(material, /id="newMaterialSummaryImportFile"/);
});
