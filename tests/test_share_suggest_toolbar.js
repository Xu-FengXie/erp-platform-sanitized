const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("share suggestion workspace has one generate action and one unified clear action", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const generateButtons = html.match(/<button[^>]*>生成建议<\/button>/g) || [];

  assert.equal(generateButtons.length, 1);
  assert.doesNotMatch(html, /id="shareParsePasteBtn"/);
  assert.doesNotMatch(html, /id="shareClearPasteBtn"/);
  assert.match(script, /async function runShareSuggestions\(\)/);
  assert.match(script, /function clearSuggestionWorkspace\(\)/);
  assert.match(script, /shareRunSuggestBtn[\s\S]*runShareSuggestions/);
  assert.match(script, /shareClearRowsBtn[\s\S]*clearSuggestionWorkspace/);
});

test("share material search is visually prominent and remains responsive", () => {
  const html = read("app/static/material_share.html");
  const styles = read("app/static/styles.css");
  const rule = styles.match(/#shareMaterialSearch\s*\{([^}]*)\}/s)?.[1] || "";

  assert.match(html, /id="shareMaterialSearch"[^>]*placeholder="输入物料代码、名称、型号、产品描述、Product name、Product description、商品品牌或Brand查询"/);
  assert.match(rule, /min-height:\s*42px/);
  assert.match(rule, /max-width:\s*620px/);
  assert.match(rule, /border:\s*2px solid/);
  assert.match(styles, /@media \(max-width:\s*680px\)[\s\S]*#shareMaterialSearch\s*\{[^}]*width:\s*100%/s);
});

test("main and share material searches use the same input contract", () => {
  const mainHtml = read("app/static/index.html");
  const shareHtml = read("app/static/material_share.html");
  const mainScript = read("app/static/app.js");
  const shareScript = read("app/static/material_share.js");
  const placeholder = "输入物料代码、名称、型号、产品描述、Product name、Product description、商品品牌或Brand查询";

  assert.match(mainHtml, new RegExp(`id="materialSearch" class="material-search-input"[^>]*placeholder="${placeholder}"`));
  assert.match(shareHtml, new RegExp(`id="shareMaterialSearch" class="material-search-input"[^>]*placeholder="${placeholder}"`));
  assert.match(mainScript, /setTimeout\(searchMaterials, 350\)/);
  assert.match(shareScript, /setTimeout\(\(\) => \{[\s\S]*void loadMaterials\(keyword\);[\s\S]*\}, 350\)/);
});

test("share material search keeps a compact height on mobile", () => {
  const styles = read("app/static/styles.css");
  const mobile = styles.match(/@media \(max-width:\s*680px\)\s*\{[\s\S]*?\.share-material-search-actions #shareMaterialSearch,?[\s\S]*?\}/g)?.at(-1) || "";

  assert.match(mobile, /flex:\s*0 0 auto/);
  assert.match(mobile, /min-height:\s*42px/);
});

test("purchase request template download uses the requested label and green emphasis", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const rule = styles.match(/\.purchase-template-download\s*\{([^}]*)\}/s)?.[1] || "";

  assert.match(html, /id="sharePurchaseTemplateLink"[^>]*class="[^"]*purchase-template-download[^"]*"[^>]*>下载采购申请单申请表模板<\/a>/);
  assert.match(rule, /background:\s*#1f7a4d/);
  assert.match(rule, /color:\s*#fff/);
  assert.match(script, /function updatePurchaseTemplateLink\(/);
  assert.match(script, /purchase-request-template-info/);
  assert.match(script, /purchase-request-template\?v=/);
});

test("purchase detail controls stay compact directly above the detail table", () => {
  const html = read("app/static/material_share.html");
  const styles = read("app/static/styles.css");
  const commandIndex = html.indexOf('class="panel-head requisition-command-bar"');
  const applicantIndex = html.indexOf('class="demand-applicant-bar"');
  const pasteIndex = html.indexOf('class="paste-import-box"');
  const tableIndex = html.indexOf('class="table-wrap batch-suggest-wrap"');
  const stepsIndex = html.indexOf('class="share-usage-steps"');

  assert.ok(commandIndex >= 0);
  assert.ok(commandIndex < applicantIndex);
  assert.ok(applicantIndex < pasteIndex);
  assert.ok(pasteIndex < tableIndex);
  assert.ok(tableIndex < stepsIndex);
  assert.match(html, /id="sharePasteSuggestText" rows="2"/);
  assert.match(styles, /\.share-requisition-panel \.demand-applicant-bar label\s*\{[^}]*display:\s*flex/s);
  assert.match(styles, /\.share-requisition-panel \.paste-import-box textarea\s*\{[^}]*height:\s*42px/s);
  assert.match(styles, /\.share-requisition-panel \.requisition-command-bar \.muted-text\s*\{[^}]*display:\s*none/s);
});

test("share category cascade opens inside the requisition table boundary", () => {
  const styles = read("app/static/styles.css");
  const rules = [...styles.matchAll(/\.batch-suggest-table\.share-batch-table[^{]*\.category-dropdown-popover\s*\{([^}]*)\}/gs)];
  const finalRule = rules.at(-1)?.[1] || "";

  assert.match(finalRule, /right:\s*auto/);
  assert.match(finalRule, /left:\s*0/);
  assert.match(finalRule, /z-index:\s*120/);
  assert.match(styles, /tbody tr:has\(\.category-dropdown\.is-open\)\s*\{[^}]*z-index:\s*80/s);
});
