const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

test("main material page removes the old batch-add workspace and keeps approved material export", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/index.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");

  assert.doesNotMatch(html, /data-panel-id="batch-add"|id="exportBatchPurchaseBtn"/);
  assert.match(html, /id="exportNewMaterialSummaryBtn"/);
  assert.match(html, /id="kingdeeCreateMaterialsBtn"/);
  assert.match(html, /<button[^>]+id="exportNewMaterialSummaryBtn"/);
  assert.doesNotMatch(html, /id="exportNewMaterialSummaryBtn"[^>]+href=/);
  assert.match(script, /\/api\/new-material-summary\/kingdee-export/);
  assert.match(script, /\/api\/new-material-summary\/kingdee-import/);
  assert.match(script, /exportNewMaterialSummaryBtn.*addEventListener/s);
  assert.match(script, /launch_importer:\s*true/);
  assert.match(script, /kingdee-import\/\$\{encodeURIComponent\(jobId\)\}/);
  assert.match(script, /登录后自动执行/);
  assert.doesNotMatch(script, /等待你演示金蝶导入流程/);
  assert.doesNotMatch(script, /\$\("#exportBatchPurchaseBtn"\)\??\.addEventListener/);
});

test("new material request and row checkboxes share the same normalized style", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(script, /class="summary-group-select"/);
  assert.match(script, /summary-selection-checkbox summary-group-checkbox/);
  assert.match(css, /\.summary-group-select\s*\{/);
  assert.match(css, /appearance:\s*auto/);
});

test("each pending new-material application exposes a whole-order reject action", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");

  assert.match(script, /data-summary-group-action="驳回"/);
  assert.match(script, />整单驳回</);
  assert.match(script, /\/api\/new-material-summary\/group-decision/);
  assert.match(script, /请输入整单驳回原因/);
});

test("new material summary shows pending rows first and keeps processed rows in a collapsed archive", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/index.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");

  assert.match(html, /id="newMaterialSummaryPendingCount"/);
  assert.match(html, /<details\b[^>]*id="newMaterialSummaryArchive"[^>]*>/);
  assert.doesNotMatch(html.match(/<details\b[^>]*id="newMaterialSummaryArchive"[^>]*>/)?.[0] || "", /\sopen(?:\s|>|=)/);
  assert.match(html, /id="newMaterialSummaryArchiveRows"/);
  assert.match(script, /partitionApprovalRows\(rows\)/);
  assert.match(script, /archive\.open\s*=\s*Boolean\(status\s*&&\s*status\s*!==\s*"待审批"\)/);
  assert.doesNotMatch(script, /archiveWasOpen/);
});

test("approved archive rows can be selected and only selected ids are exported", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/index.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");

  assert.match(html, /id="newMaterialSummaryArchiveSelectAll"/);
  assert.match(script, /summary-export-row-checkbox/);
  assert.match(script, /summary-export-group-checkbox/);
  assert.match(script, /function summaryExportRowCheckboxes\(/);
  assert.match(script, /summary_ids:\s*selectedIds/);
  assert.match(script, /body:\s*JSON\.stringify\(\{\s*summary_ids:\s*selectedIds\s*\}\)/s);
});

test("share requisition panel exposes a read-only purchase-template export", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.js"), "utf8");

  assert.match(html, /id="shareExportSuggestBtn"/);
  assert.match(html, />导出请购单</);
  assert.doesNotMatch(html + script, /sharePreviewBtn|sharePurchasePreviewDialog|previewPurchaseRequest/);
  assert.match(script, /\/api\/suggest\/materials\/export-purchase-template/);
  assert.match(script, /shareExportSuggestBtn.*addEventListener/s);
  assert.match(script, /content-disposition/);
  assert.match(script, /decodeURIComponent\(encodedFilename\)/);
  assert.doesNotMatch(script, /link\.download\s*=\s*["']物料请购单\.xlsx/);
});

test("share export stays clickable so validation errors can be shown", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.js"), "utf8");
  const updateBlock = script.slice(
    script.indexOf("function updateShareExportButton("),
    script.indexOf("function updatePurchaseTemplateLink("),
  );
  assert.match(updateBlock, /button\.disabled\s*=\s*button\.dataset\.exporting\s*===\s*"1"/);
  assert.doesNotMatch(updateBlock, /count\s*===\s*0\s*\|\|\s*purchase\.errors\.length\s*>\s*0/);
});

test("share usage instructions are collapsed by default", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.html"), "utf8");
  const detailsTag = html.match(/<details\b[^>]*class="share-usage-steps"[^>]*>/)?.[0] || "";

  assert.ok(detailsTag);
  assert.doesNotMatch(detailsTag, /\sopen(?:\s|>|=)/);
});
