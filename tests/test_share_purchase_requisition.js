const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("applicant form removes department and supplies requester to purchase export", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const collectBlock = script.slice(
    script.indexOf("function collectPurchaseRequest("),
    script.indexOf("function suggestionExportItems("),
  );

  assert.match(html, /id="shareApplicantName"/);
  assert.match(html, /id="shareApplicantRemark"/);
  assert.doesNotMatch(html, /id="shareApplicantDepartment"/);
  assert.match(collectBlock, /shareApplicantName/);
  assert.match(collectBlock, /requester:\s*applicantName\s*\|\|\s*result\.item\.requester/);
  assert.doesNotMatch(script, /shareApplicantDepartment/);
});

test("each requisition line keeps inputs above a compact 3-3-4 result row", () => {
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const left = script.slice(script.indexOf('class="requisition-detail-block requisition-left-block"'), script.indexOf('class="requisition-detail-block requisition-right-block"'));
  const right = script.slice(script.indexOf('class="requisition-detail-block requisition-right-block"'), script.indexOf('class="requisition-results-block"'));
  const results = script.slice(script.indexOf('class="requisition-results-block"'), script.indexOf("function initBatchCategoryCascade"));

  assert.match(left, /field\("quantity"\)[\s\S]*?field\("required_date"\)[\s\S]*?field\("project_code"\)[\s\S]*?field\("remark"\)[\s\S]*?field\("new_code_flag"\)[\s\S]*?field\("proxy_purchase_flag"\)/s);
  assert.match(right, /field\("name"\)[\s\S]*?field\("spec"\)[\s\S]*?field\("product_desc"\)[\s\S]*?field\("brand"\)[\s\S]*?field\("material_attr"\)[\s\S]*?field\("unit"\)[\s\S]*?field\("product_name"\)[\s\S]*?field\("product_desc_en"\)[\s\S]*?field\("brand_en"\)/s);
  assert.doesNotMatch(left + right, /suggest-code-cell|suggest-status-cell|requisition-hint-field|smart-classification-field/);
  assert.match(results, /requisition-code-status-result[\s\S]*?suggest-code-cell[\s\S]*?suggest-status-cell[\s\S]*?requisition-hint-field[\s\S]*?smart-classification-field/s);
  assert.match(styles, /\.requisition-results-block\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0,\s*3fr\)\s+minmax\(0,\s*3fr\)\s+minmax\(0,\s*4fr\)/s);
  assert.match(styles, /\.requisition-results-block::before\s*\{[\s\S]*?display:\s*none/s);
  assert.match(styles, /\.requisition-code-status-result\s*\{[\s\S]*?display:\s*grid/s);
  assert.match(script, /querySelector\("\.classification-result-cell"\)/);
  const renderSuggestion = script.slice(script.indexOf("function renderBatchSuggestion("), script.indexOf("async function runBatchSuggest("));
  assert.match(renderSuggestion, /classification-result-cell[\s\S]*?classificationEvidenceHtml\(row\.materialClassification\)/s);
});

test("suggested material code stays fully visible on one line", () => {
  const styles = read("app/static/styles.css");
  const latestLayout = styles.slice(styles.lastIndexOf(".batch-suggest-table.share-batch-table .requisition-code-status-result {"));
  const latestCodeRule = styles.slice(styles.lastIndexOf(".batch-suggest-table.share-batch-table .suggest-code-cell.compact-result-field {"));

  assert.match(latestLayout, /grid-template-columns:\s*minmax\(180px,/);
  assert.match(latestCodeRule, /overflow:\s*visible/);
  assert.match(latestCodeRule, /text-overflow:\s*clip/);
  assert.doesNotMatch(latestCodeRule.split("}", 1)[0], /text-overflow:\s*ellipsis/);
});

test("share page is a requisition workspace without Excel suggestion import", () => {
  const html = read("app/static/material_share.html");

  assert.match(html, /shareBatchRows/);
  assert.match(html, /shareBatchRows/);
  assert.doesNotMatch(html, /id="shareBatchImportFile"/);
  assert.doesNotMatch(html, /id="shareImportSuggestBtn"/);
  assert.doesNotMatch(html, /瀵煎叆Excel鐢熸垚寤鸿/);
});

test("material search toggles each material into the requisition with one plus button", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");

  assert.doesNotMatch(html, /id="shareAddSelectedBtn"/);
  assert.match(script, /data-material-toggle/);
  assert.match(script, /function toggleMaterialInRequisition\(/);
  assert.match(script, /button\.textContent\s*=\s*added\s*\?\s*"−"\s*:\s*"\+"/);
  assert.doesNotMatch(script, /data-material-select-all|type="checkbox" data-material-select/);
  assert.match(script, /new_code_flag:\s*"否"/);
});

test("share material queries use compact responses and ignore stale search responses", () => {
  const script = read("app/static/material_share.js");

  assert.match(script, /new URLSearchParams\(\{ limit: "50", compact: "1" \}\)/);
  assert.match(script, /const requestId = invalidateMaterialQuery\(\)/);
  assert.match(script, /if \(requestId !== shareState\.materialRequestId\) return/);
  assert.match(script, /queryApi\("\/api\/suggest\/materials\/purchase-request-template-info"\)/);
  assert.match(script, /Promise\.allSettled\(\[/);
});

test("new material boundary whitespace is written back only when generating suggestions", () => {
  const script = read("app/static/material_share.js");
  const block = script.slice(
    script.indexOf("const NEW_MATERIAL_INPUT_FIELDS"),
    script.indexOf("function classificationHintForRow("),
  );

  assert.match(block, /new_code_flag/);
  assert.match(block, /trimBoundaryText\(input\.value\)/);
  assert.match(script, /trimNewMaterialInputFields\(rows\)/);
});


test("share material search table uses the shared material query columns", () => {
  const script = read("app/static/material_share.js");

  assert.match(script, /const MATERIAL_COLUMNS = window\.MaterialQueryColumns;/);
});

test("share material search hint includes product description Product name and Brand", () => {
  const html = read("app/static/material_share.html");

  assert.match(html, /产品描述/);
  assert.match(html, /Product name/);
  assert.match(html, /Product description/);
  assert.match(html, /Brand/);
});

test("matched existing materials hide generated suggestion diagnostics", () => {
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const modeBlock = script.slice(
    script.indexOf("function applyRequisitionRowMode("),
    script.indexOf("function deleteRequisitionRow("),
  );

  assert.match(modeBlock, /hide-generated-results/);
  assert.match(modeBlock, /!isNew\s*&&\s*row\.dataset\.masterBacked\s*===\s*"1"/);
  assert.match(styles, /tr\.hide-generated-results\s+td\.requisition-results-block\s*\{[^}]*display:\s*none/s);
});

test("demand applicant form no longer asks for a phone or contact value", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");

  assert.doesNotMatch(html, /shareApplicantContact|联系方式/);
  assert.doesNotMatch(script, /shareApplicantContact/);
});

test("requisition lines expose request fields, batch delete and direct export without preview", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");

  for (const field of ["quantity", "required_date", "project_code", "remark", "new_code_flag", "proxy_purchase_flag"]) {
    assert.ok(script.includes(`"${field}"`));
  }
  assert.doesNotMatch(html + script, /suggestion_flag|need_suggestion/);
  assert.match(html, /id="shareDeleteRowsBtn"/);
  assert.match(html, /shareBatchRows/);
  assert.match(html, /id="shareExportSuggestBtn"/);
  assert.doesNotMatch(html + script, /sharePreviewBtn|previewPurchaseRequest/);
});

test("material code and category cascade stay visible for every requisition row", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");

  assert.match(script, /material_selector:\s*"物料代码 \/ 逐级分类"/);
  assert.doesNotMatch(html, /<th>鐗╂枡浠ｇ爜<\/th>\s*<th>閫愮骇鍒嗙被<\/th>/);
  assert.match(script, /class="requisition-field batch-material-selector-cell"/);
  assert.match(script, /class="batch-unified-material-selector"/);
  assert.doesNotMatch(script, /class="batch-existing-code-control"|class="batch-new-category-shell"/);
  assert.match(script, /class="batch-new-category-control"[^>]*data-category-cascade/);
  assert.match(script, /editable:\s*true/);
  assert.match(script, /controller\.editor\.hidden\s*=\s*true/);
  assert.match(script, /materialCodeInput\.value\s*=\s*prefix/);
  assert.match(script, /\/api\/materials\/lookup/);
  assert.match(script, /输入物料代码或点击右侧箭头逐级选择/);
  const modeBlock = script.slice(
    script.indexOf("function applyRequisitionRowMode("),
    script.indexOf("function deleteRequisitionRow("),
  );
  assert.doesNotMatch(modeBlock, /existingCodeControl\.hidden\s*=/);
  assert.doesNotMatch(modeBlock, /newCategoryControl\.hidden\s*=/);
  assert.doesNotMatch(modeBlock, /newCategoryShell\.hidden\s*=/);
  assert.doesNotMatch(modeBlock, /categoryTrigger\.disabled\s*=\s*!isNew/);
  assert.doesNotMatch(modeBlock, /categoryToggle\.disabled\s*=\s*!isNew/);
  assert.match(styles, /\.batch-unified-material-selector\s*\{[^}]*position:\s*relative/s);
  assert.match(styles, /\.batch-unified-material-selector \.category-dropdown-toggle[\s\S]*?position:\s*absolute/s);
});

test("manual category input feeds suggestions and existing materials never show a suggested code", () => {
  const script = read("app/static/material_share.js");
  const payloadBlock = script.slice(
    script.indexOf("function batchRowPayload("),
    script.indexOf("function classificationHintForRow("),
  );
  const inputBlock = script.slice(
    script.indexOf("function bindBatchInputs("),
    script.indexOf("function invalidateRowSuggestion("),
  );
  const existingBlock = script.slice(
    script.indexOf("function renderExistingMaterialResult("),
    script.indexOf("function setBatchStatus("),
  );

  assert.match(payloadBlock, /suggestionCategoryPrefix/);
  assert.match(inputBlock, /syncManualCategoryInput/);
  assert.match(existingBlock, /querySelector\("\.suggest-code-cell"\)\.textContent\s*=\s*""/);
  assert.doesNotMatch(existingBlock, /existing-material-code/);
});

test("new code suggestions show retained input comparison in the status area", () => {
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const renderBlock = script.slice(
    script.indexOf("function renderBatchSuggestion("),
    script.indexOf("function previewPurchaseRequest("),
  );

  assert.match(script, /MaterialRequisition\.compareSuggestedCode/);
  assert.doesNotMatch(renderBlock.match(/suggest-code-cell[\s\S]*?;/)?.[0] || "", /code-comparison/);
  assert.match(renderBlock.match(/suggest-status-cell[\s\S]*?`;/)?.[0] || "", /code-comparison/);
  assert.match(styles, /\.suggest-status-cell \.code-comparison[\s\S]*?display:\s*inline/s);
  assert.match(styles, /\.suggest-status-cell \.code-comparison[\s\S]*?margin-left:\s*4px/s);
  assert.match(styles, /\.code-comparison\.is-match/);
  assert.match(styles, /\.code-comparison\.is-mismatch/);
});

test("new material rows render local classification first and then actively verify online", () => {
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");

  assert.doesNotMatch(script, /data-smart-classify/);
  assert.match(script, /function runMaterialClassification\(/);
  assert.match(script, /\/api\/materials\/classify/);
  assert.match(script, /function classifyRowsBeforeSuggest\(/);
  assert.match(script, /await classifyRowsBeforeSuggest\(suggestionRows/);
  assert.match(script, /runMaterialClassification\(current\.row,\s*\{[\s\S]*?online:\s*false/);
  assert.match(script, /function refreshRowsClassificationOnline\(/);
  assert.match(script, /runMaterialClassification\(current\.row,\s*\{[\s\S]*?online:\s*true/);
  assert.match(script, /channel_summary/);
  assert.match(script, /confidence\.percent/);
  assert.match(script, /%/);
  assert.match(script, /suppressClassificationCategoryChange/);
  assert.match(script, /row\.batchCategoryCascade\?\.setValue\(result\.recommended_category\.prefix\)/);
  assert.match(script, /classification-evidence/);
  const classifyRowsBlock = script.slice(
    script.indexOf("async function classifyRowsBeforeSuggest("),
    script.indexOf("function renderExistingMaterialResult("),
  );
  assert.match(classifyRowsBlock, /!item\.row\.materialClassification/);
  assert.match(classifyRowsBlock, /apply:\s*categoryNeedsClassification\(current\.row\)/);
  assert.match(classifyRowsBlock, /refreshRowsClassificationOnline\(pending\)/);
  assert.doesNotMatch(styles, /\.smart-classify-btn/);
  assert.match(styles, /\.classification-evidence/);
});

test("online classification changes refresh suggestions without restarting the offline classification loop", () => {
  const script = read("app/static/material_share.js");
  const refreshBlock = script.slice(
    script.indexOf("async function refreshRowsClassificationOnline("),
    script.indexOf("async function classifyRowsBeforeSuggest("),
  );

  assert.match(refreshBlock, /if \(result && nextPrefix !== previousPrefix\) \{\s*scheduleBatchSuggest\(\);/s);
  assert.doesNotMatch(refreshBlock, /invalidateRowSuggestion\(/);
});

test("pasted and manually selected categories remain persistent user choices", () => {
  const script = read("app/static/material_share.js");
  const templateBlock = script.slice(
    script.indexOf("function batchSuggestRowTemplate("),
    script.indexOf("function setCategoryUserLock("),
  );
  const cascadeBlock = script.slice(
    script.indexOf("function initBatchCategoryCascade("),
    script.indexOf("async function refreshBatchCategoryCascades("),
  );
  const addBlock = script.slice(
    script.indexOf("function addBatchRow("),
    script.indexOf("async function lookupMaterialMasterLines("),
  );
  const manualBlock = script.slice(
    script.indexOf("function syncManualCategoryInput("),
    script.indexOf("function bindBatchInputs("),
  );

  assert.match(script, /function setCategoryUserLock\(/);
  assert.match(script, /function categoryIsUserLocked\(/);
  assert.match(templateBlock, /field === "material_code"[\s\S]*?line\.new_code_flag === "是"[\s\S]*?!line\.material_code[\s\S]*?line\.category_prefix/);
  assert.match(cascadeBlock, /setCategoryUserLock\(row,\s*Boolean\(prefix\)\)/);
  assert.match(addBlock, /setCategoryUserLock\(row,\s*normalized\.new_code_flag === "是"\s*&&\s*Boolean\(normalized\.category_prefix\)\)/);
  assert.match(manualBlock, /setCategoryUserLock\(row,\s*Boolean\(prefix\)\)/);
});

test("unlocked smart categories above 60 percent appear in the unified selector", () => {
  const script = read("app/static/material_share.js");
  const classifyBlock = script.slice(
    script.indexOf("async function runMaterialClassification("),
    script.indexOf("async function refreshRowsClassificationOnline("),
  );

  assert.match(classifyBlock, /const confidencePercent = Number\(result\.confidence\?\.percent \|\| 0\)/);
  assert.match(classifyBlock, /const shouldDisplaySuggestedCategory = !manualCategoryLocked[\s\S]*?confidencePercent > 60[\s\S]*?result\.recommended_category\?\.prefix/);
  assert.match(classifyBlock, /if \(shouldDisplaySuggestedCategory\)[\s\S]*?materialCodeInput\.value = result\.recommended_category\.prefix/);
  assert.match(classifyBlock, /row\.dataset\.classificationDisplayedCategory = result\.recommended_category\.prefix/);
});

test("default no-brand values are not sent as smart-classification evidence", () => {
  const script = read("app/static/material_share.js");
  const payloadBlock = script.slice(
    script.indexOf("function materialClassificationPayload("),
    script.indexOf("function hasClassificationEvidence("),
  );

  assert.match(script, /function classificationEvidenceValue\(/);
  assert.match(payloadBlock, /brand:\s*classificationEvidenceValue\(payload\.brand\)/);
  assert.match(payloadBlock, /brand_en:\s*classificationEvidenceValue\(payload\.brand_en\)/);
});

test("smart classification advises but cannot overwrite a user-locked category", () => {
  const script = read("app/static/material_share.js");
  const hintBlock = script.slice(
    script.indexOf("function classificationHintForRow("),
    script.indexOf("function batchSuggestionPayload("),
  );
  const classifyBlock = script.slice(
    script.indexOf("function categoryNeedsClassification("),
    script.indexOf("async function refreshRowsClassificationOnline("),
  );
  const renderBlock = script.slice(
    script.indexOf("function renderBatchSuggestion("),
    script.indexOf("async function runBatchSuggest("),
  );

  assert.match(classifyBlock, /if \(categoryIsUserLocked\(row\)\) return false/);
  assert.match(classifyBlock, /const manualCategoryLocked = categoryIsUserLocked\(row\)/);
  assert.match(classifyBlock, /!manualCategoryLocked\s*&&\s*apply/);
  assert.match(classifyBlock, /保留人工分类/);
  assert.match(hintBlock, /auto_apply:\s*!categoryIsUserLocked\(row\)\s*&&/);
  assert.match(renderBlock, /!categoryIsUserLocked\(row\)\s*&&\s*inference\.applied/);
});

test("smart classification only applies categories explicitly approved by the backend policy", () => {
  const script = read("app/static/material_share.js");
  const classifyBlock = script.slice(
    script.indexOf("async function runMaterialClassification("),
    script.indexOf("async function classifyRowsBeforeSuggest("),
  );
  const evidenceBlock = script.slice(
    script.indexOf("function classificationEvidenceHtml("),
    script.indexOf("function renderMaterialClassification("),
  );

  assert.match(classifyBlock, /result\.decision\?\.auto_apply\s*===\s*true/);
  assert.match(evidenceBlock, /decision\.action/);
  assert.match(evidenceBlock, /decision\.reason/);
});

test("low-confidence classification shows the closest existing category instead of a dead-end message", () => {
  const script = read("app/static/material_share.js");
  const evidenceBlock = script.slice(
    script.indexOf("function classificationEvidenceHtml("),
    script.indexOf("function renderMaterialClassification("),
  );

  assert.match(evidenceBlock, /result\.candidates/);
  assert.match(evidenceBlock, /最接近/);
});

test("batch suggestions reuse the completed smart classification instead of requesting another scan", () => {
  const script = read("app/static/material_share.js");

  assert.match(script, /function classificationHintForRow\(/);
  assert.match(script, /classification_hint:\s*classificationHintForRow\(row\)/);
  assert.match(script, /batchSuggestionPayload\(item\.row\)/);
});

test("applied smart category no longer shows a stale refine-category action", () => {
  const script = read("app/static/material_share.js");
  const classifyBlock = script.slice(
    script.indexOf("async function runMaterialClassification("),
    script.indexOf("async function classifyRowsBeforeSuggest("),
  );

  assert.match(classifyBlock, /result\.selection_check\s*=\s*shouldAutoApply/);
  assert.match(classifyBlock, /status:\s*"一致"/);
});

test("translation finishes before intelligent classification and suggestion", () => {
  const script = read("app/static/material_share.js");
  const start = script.indexOf("async function runBatchSuggest");
  const end = script.indexOf("function previewPurchaseRequest", start);
  const block = script.slice(start, end);
  const translation = block.indexOf("MaterialTranslation.translateScopes");
  const classification = block.indexOf("classifyRowsBeforeSuggest");
  const suggestion = block.indexOf('/api/suggest/materials/batch');

  assert.ok(translation >= 0);
  assert.ok(classification > translation);
  assert.ok(suggestion > classification);
});

test("classification failures remain visible instead of being silently discarded", () => {
  const script = read("app/static/material_share.js");
  assert.match(script, /row\.classificationError\s*=/);
  assert.match(script, /智能分类失败/);
});

test("share hint does not repeat category guidance already shown by smart classification", () => {
  const script = read("app/static/material_share.js");
  const renderBlock = script.slice(
    script.indexOf("function renderBatchSuggestion("),
    script.indexOf("async function runBatchSuggest("),
  );

  assert.match(
    renderBlock,
    /buildBatchSuggestionMessages\(result,\s*\{\s*includeCategoryGuidance:\s*!row\.materialClassification\s*\}\)/s,
  );
  assert.match(renderBlock, /classificationEvidenceHtml\(row\.materialClassification\)/);
});

test("one requisition row does not launch overlapping classification requests", () => {
  const script = read("app/static/material_share.js");
  const classifyBlock = script.slice(
    script.indexOf("async function runMaterialClassification("),
    script.indexOf("async function classifyRowsBeforeSuggest("),
  );

  assert.match(classifyBlock, /classificationInFlight/);
  assert.match(classifyBlock, /delete row\.dataset\.classificationInFlight/);
  assert.doesNotMatch(classifyBlock, /data-smart-classify|smartClassifyButton|button\.textContent/);
});

test("confirmed or corrected categories are sent to the persistent learning store", () => {
  const script = read("app/static/material_share.js");

  assert.match(script, /\/api\/materials\/classification-feedback/);
  assert.match(script, /function recordClassificationFeedback\(/);
  assert.match(script, /categoryUserSelected/);
  assert.match(script, /recordRowsClassificationFeedback\(purchase\.rows/);
  assert.match(script, /分类经验/);
});

test("classification feedback ignores category-only rows without material evidence", () => {
  const script = read("app/static/material_share.js");
  const helperUses = script.match(/hasClassificationEvidence\(/g) || [];

  assert.match(script, /function hasClassificationEvidence\(payload\)/);
  assert.ok(helperUses.length >= 3);
  assert.match(script, /if \(!hasClassificationEvidence\(payload\)\) return null/);
});

test("purchase preview-specific controls and edit path are removed", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");

  assert.doesNotMatch(html + script, /sharePreview|sharePurchasePreview|PREVIEW_EDITABLE_FIELDS|savePurchasePreviewEdits/);
});

test("purchase export download is independent from classification feedback and cached scripts", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const exportBlock = script.slice(
    script.indexOf("async function exportSuggestedPurchaseRequest("),
    script.indexOf("async function renderBatchImport("),
  );

  assert.match(exportBlock, /setTimeout\(\(\)\s*=>\s*URL\.revokeObjectURL\(url\),\s*1000\)/);
  assert.doesNotMatch(exportBlock, /await\s+recordRowsClassificationFeedback/);
  assert.match(exportBlock, /recordRowsClassificationFeedback\([\s\S]*?\.catch\(/s);
  assert.match(html, /material_requisition\.js\?v=[^"]+/);
  assert.match(html, /material_query_columns\.js\?v=[^"]+/);
  assert.match(html, /material_share\.js\?v=[^"]+/);
});

test("purchase export confirms incomplete rows and only blocks invalid rows", () => {
  const script = read("app/static/material_share.js");
  const styles = read("app/static/styles.css");
  const collectBlock = script.slice(
    script.indexOf("function collectPurchaseRequest("),
    script.indexOf("function suggestionExportItems("),
  );
  const buttonBlock = script.slice(
    script.indexOf("function updateShareExportButton("),
    script.indexOf("function updatePurchaseTemplateLink("),
  );
  const exportBlock = script.slice(
    script.indexOf("async function exportSuggestedPurchaseRequest("),
    script.indexOf("async function renderBatchImport("),
  );

  assert.match(collectBlock, /allowIncomplete:\s*true/);
  assert.match(collectBlock, /warningRows\.push/);
  assert.match(buttonBlock, new RegExp("\\u9700\\u786e\\u8ba4"));
  assert.match(buttonBlock, new RegExp("\\u53ef\\u5bfc\\u51fa"));
  assert.match(exportBlock, /window\.confirm\(/);
  assert.match(exportBlock, /allow_incomplete:\s*purchase\.warnings\.length\s*>\s*0/);
  assert.match(exportBlock, /classList\.add\("has-export-error"\)/);
  assert.match(exportBlock, /scrollIntoView\(/);
  assert.match(exportBlock, /batchStatusLockUntil\s*=\s*Date\.now\(\)\s*\+\s*5000/);
  assert.match(styles, /tr\.has-export-error/);
});

test("suggestion requests are filtered by whether a new material code is required", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");

  assert.match(html, /shareBatchRows/);
  assert.match(script, /MaterialRequisition\.suggestionIndexes/);
  assert.match(script, /无需新增编码建议/);
});

test("non-new material attributes are locked until the master database resolves them", () => {
  const script = read("app/static/material_share.js");
  const modeBlock = script.slice(
    script.indexOf("function applyRequisitionRowMode("),
    script.indexOf("function deleteRequisitionRow("),
  );

  assert.match(modeBlock, /input\.readOnly\s*=\s*!isNew/);
});

test("unresolved requisition rows can identify material master by specification", () => {
  const script = read("app/static/material_share.js");
  const modeBlock = script.slice(
    script.indexOf("function applyRequisitionRowMode("),
    script.indexOf("function deleteRequisitionRow("),
  );
  const inputBlock = script.slice(
    script.indexOf("function bindBatchInputs("),
    script.indexOf("function invalidateRowSuggestion("),
  );

  assert.match(script, /function resolveMaterialRowBySpec\(/);
  assert.match(script, /\/api\/materials\/lookup-by-spec/);
  assert.match(modeBlock, /field === "spec"[\s\S]*?row\.dataset\.masterBacked === "1"/);
  assert.match(inputBlock, /input\.name === "spec"[\s\S]*?resolveMaterialRowBySpec/);
  assert.match(inputBlock, /resolveMaterialRowBySpec\(row,\s*\{\s*silent:\s*true,\s*allowAutoNew:\s*false\s*\}/);
});

test("clearing pasted text preserves requisition attributes and later pastes append", () => {
  const html = read("app/static/material_share.html");
  const script = read("app/static/material_share.js");
  const clearWorkspace = script.match(/function clearSuggestionWorkspace\(\)\s*\{[\s\S]*?\n\}/)?.[0] || "";

  assert.match(html, /shareBatchRows/);
  assert.match(clearWorkspace, /paste\.value\s*=\s*""/);
  assert.doesNotMatch(clearWorkspace, /clearBatchRows\(/);
  assert.match(clearWorkspace, /请购明细及物料属性已保留/);
  assert.match(script, /lastImportedPasteText/);
  assert.match(script, /existingActiveCount/);
  assert.doesNotMatch(script, /async function renderBatchImport\(data\)\s*\{\s*const body = \$\("#shareBatchRows"\);\s*body\.innerHTML = "";/s);
  assert.doesNotMatch(script, /hasPastedText\s*&&\s*!hasTableValues/);
  assert.match(script, /if \(hasPastedText\)\s*\{\s*await importPastedSuggestions\(\);/s);
});

test("first requisition date and active project become overridable defaults for later rows", () => {
  const script = read("app/static/material_share.js");

  assert.match(script, /const REQUEST_DEFAULT_FIELDS\s*=\s*\["required_date",\s*"project_code"\]/);
  assert.match(script, /function propagateFirstRowRequestDefault\(/);
  assert.match(script, /requestDefaultInherited/);
  assert.match(script, /MaterialRequisition\.applyRequestDefaults/);
  assert.match(script, /promoteFirstRequestDefaultRow\(\)/);
  assert.match(script, /input\.name === "required_date" \|\| input\.name === "project_code"/);
});

test("demand submission visibly reports missing fields and focuses the affected row", () => {
  const script = read("app/static/material_share.js");
  const validationBlock = script.slice(
    script.indexOf("function showDemandValidationErrors("),
    script.indexOf("async function submitDemandRequest("),
  );
  const submitBlock = script.slice(
    script.indexOf("async function submitDemandRequest("),
    script.indexOf("function demandStatusBadge("),
  );

  assert.match(validationBlock, /window\.alert\(/);
  assert.match(validationBlock, /scrollIntoView\(/);
  assert.match(validationBlock, /focus\(/);
  assert.match(validationBlock, /aria-invalid/);
  assert.match(submitBlock, /showDemandValidationErrors\(built, activeRows\)/);
});

test("appending pasted rows keeps earlier suggestions visible during recalculation", () => {
  const script = read("app/static/material_share.js");
  const scheduleBlock = script.slice(
    script.indexOf("function scheduleBatchSuggest("),
    script.indexOf("function renderBatchSuggestion("),
  );
  const runBlock = script.slice(
    script.indexOf("async function runBatchSuggest("),
    script.indexOf("function previewPurchaseRequest("),
  );

  assert.doesNotMatch(scheduleBlock, /invalidateSuggestionExport\(\)/);
  assert.doesNotMatch(runBlock, /if \(suggestionIndexes\.has\(index\)\) clearBatchResultCells\(row\)/);
  assert.match(runBlock, /if \(!row\.batchSuggestion\) clearBatchResultCells\(row\)/);
  assert.match(script, /onChange:\s*\([^)]*\)\s*=>\s*\{[\s\S]*?invalidateRowSuggestion\(row\);[\s\S]*?markBatchSuggestionPending\(row\)/);
});

test("manual field edits mark suggestions stale without regenerating the entire batch", () => {
  const shareScript = read("app/static/material_share.js");
  const shareBindBlock = shareScript.slice(
    shareScript.indexOf("function bindBatchInputs("),
    shareScript.indexOf("function deleteRequisitionRow("),
  );
  assert.match(shareBindBlock, /markBatchSuggestionPending\(row\)/);
  assert.doesNotMatch(shareBindBlock, /scheduleBatchSuggest\(\)/);

  const platformScript = read("app/static/app.js");
  const platformBindBlock = platformScript.slice(
    platformScript.indexOf("function bindBatchSuggestInputs("),
    platformScript.indexOf("function setBatchRowValues("),
  );
  assert.match(platformBindBlock, /markBatchSuggestPending\(row\)/);
  assert.doesNotMatch(platformBindBlock, /addEventListener\("input", scheduleBatchSuggest\)/);
  assert.doesNotMatch(platformBindBlock, /addEventListener\("change", scheduleBatchSuggest\)/);
});
