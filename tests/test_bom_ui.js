const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

test("BOM page removes the old detail-query panel and keeps a selected-BOM result area", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.doesNotMatch(html, /BOM明细查询/);
  assert.doesNotMatch(html, /id="bomQuery"/);
  assert.doesNotMatch(html, /id="bomCodeFilter"/);
  assert.match(html, /id="bomResultPanel"/);
  assert.match(html, /id="bomTable"/);
  assert.match(styles, /\.bom-tree-workspace\[data-view="direct"\] \.bom-result-panel\s*\{[^}]*display:\s*none/);
});

test("BOM comprehensive action renders into the selected-BOM result area", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /showTerminalBomDemand/);
  assert.match(script, /综合BOM/);
  assert.match(html, /id="bomTreeWorkspace"[\s\S]*id="bomTreeView"[\s\S]*id="bomResultPanel"/);
  assert.match(script, /workspace\.dataset\.view = view/);
  assert.doesNotMatch(html, /综合BOM末级需求/);
  assert.doesNotMatch(script, /综合BOM末级需求/);
  assert.doesNotMatch(script, /\$\("#bomQuery"\)/);
  assert.doesNotMatch(script, /\$\("#bomCodeFilter"\)/);
});

test("BOM summary metrics drill into the shared result table", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="exportCurrentBomViewBtn"/);
  assert.match(script, /data-summary-metric/);
  assert.match(script, /loadDashboardMetric/);
  assert.match(script, /\/api\/bom\/dashboard-detail/);
  assert.match(script, /规则异常/);
});

test("BOM export follows the active direct terminal or dashboard view", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /exportCurrentBomView/);
  assert.match(script, /\/api\/bom\/dashboard-export/);
  assert.match(script, /\/api\/bom\/terminal-summary\/export/);
  assert.match(script, /\/api\/bom\/export\?\$\{params\.toString\(\)\}/);
});

test("terminal BOM keeps the specification column compact", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(script, /terminal-spec-cell/);
  assert.match(styles, /\.terminal-spec-cell[\s\S]*width:\s*190px/);
});

test("BOM page exposes only multilevel tree and comprehensive views", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="showDirectBomBtn"[^>]*>多级BOM</);
  assert.doesNotMatch(html, /id="showMultilevelBomBtn"/);
  assert.match(html, /id="showTerminalBomBtn"[^>]*>综合BOM</);
  assert.doesNotMatch(script, /showMultilevelBomBtn/);
});

test("BOM views use the comprehensive material-master field order", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /Product name/);
  assert.match(script, /Product description/);
  assert.match(script, /供应商/);
  assert.match(script, /Brand/);
  assert.match(script, /<th>模块类型<\/th>/);
  assert.doesNotMatch(script, /<th>所属模块<\/th>/);
  assert.doesNotMatch(script, /<th>出现次数<\/th>/);
  assert.doesNotMatch(script, /<th>来源路径<\/th>/);
  assert.match(script, /计量单位[\s\S]*主数据核对/);
});

test("shared BOM query uses the same material columns as the main BOM views", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.js"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(script, /share-bom-multilevel-table/);
  assert.match(script, /share-bom-comprehensive-table/);
  assert.match(script, /<th>序号<\/th>[\s\S]*<th>物料代码<\/th>[\s\S]*<th>模块属性<\/th>[\s\S]*<th>物料名称<\/th>[\s\S]*<th>规格型号<\/th>[\s\S]*<th>描述<\/th>[\s\S]*<th>Product name<\/th>[\s\S]*<th>Product description<\/th>[\s\S]*<th>供应商<\/th>[\s\S]*<th>Brand<\/th>/);
  assert.match(script, /data-table-column-key="share-bom-/);
  assert.match(styles, /\.share-bom-detail-table[\s\S]*table-layout:\s*fixed/);
  assert.match(styles, /\.share-bom-detail-table thead th[\s\S]*position:\s*sticky/);
  assert.match(styles, /\.share-bom-multilevel-table[\s\S]*\.share-bom-code-col/);
  assert.match(styles, /\.share-bom-comprehensive-table[\s\S]*\.share-bom-code-col/);
});

test("BOM structure list is narrow enough to prioritize the detail area", () => {
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(styles, /\.bom-tree-grid\s*\{[^}]*grid-template-columns:\s*minmax\(240px,\s*280px\)\s+minmax\(0,\s*1fr\)/s);
});

test("BOM structure list keeps long cards inside the left column", () => {
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(styles, /\.bom-tree-list\s*\{[^}]*min-width:\s*0;[^}]*overflow-x:\s*hidden;[^}]*overflow-y:\s*auto/s);
  assert.match(styles, /\.bom-tree-list\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column;/s);
  assert.match(styles, /\.bom-node-card\s*\{[^}]*min-width:\s*0;/s);
  assert.match(styles, /\.bom-node-card\s*\{[^}]*flex:\s*0 0 auto;[^}]*min-height:\s*72px;/s);
  assert.match(styles, /\.bom-card-topline\s*\{[^}]*min-width:\s*0;/s);
  assert.match(styles, /\.bom-card-topline strong\s*\{[^}]*min-width:\s*0;/s);
  assert.match(styles, /\.bom-node-card \.bom-card-bom-code\s*\{[^}]*overflow:\s*hidden;[^}]*text-overflow:\s*ellipsis;/s);
});

test("BOM structure cards use product code, BOM code, name and specification only", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /bom-card-topline[\s\S]*item\.root_code[\s\S]*bom-card-bom-code[\s\S]*item\.kingdee_bom_code/);
  assert.match(script, /bom-card-name[\s\S]*item\.root_name/);
  assert.match(script, /bom-card-spec[\s\S]*item\.root_spec/);
  assert.doesNotMatch(script, /<em>\$\{item\.is_root \? "成品BOM" : "模块BOM"\}<\/em>/);
  assert.doesNotMatch(script, /<span class="bom-type-badge/);
  assert.doesNotMatch(script, /个直接子项 · 待核对/);
});

test("multilevel and comprehensive BOM tables share compact columns and height", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  const commonOrder = /序号[\s\S]*物料代码[\s\S]*名称[\s\S]*规格型号[\s\S]*描述[\s\S]*Product name[\s\S]*Product description[\s\S]*供应商[\s\S]*Brand[\s\S]*用量[\s\S]*计量单位[\s\S]*模块类型[\s\S]*修改[\s\S]*备注[\s\S]*主数据核对/;
  const treeRender = script.match(/function renderBomTree\(data\)[\s\S]*?function modifiedCellClass/)?.[0] || "";
  const terminalRender = script.match(/function renderTerminalBom\(data\)[\s\S]*?async function importBom/)?.[0] || "";
  assert.match(script, commonOrder);
  assert.doesNotMatch(treeRender, /<span>状态<\/span>/);
  assert.doesNotMatch(terminalRender, /<th>状态<\/th>/);
  assert.match(styles, /\.bom-tree-view[\s\S]*height:\s*570px/);
  assert.match(styles, /\.bom-tree-workspace\[data-view="terminal"\] #bomTable[\s\S]*height:\s*570px/);
  assert.match(styles, /\.bom-tree-workspace\[data-view="terminal"\] \.bom-result-head\s*\{[^}]*display:\s*none/s);
  assert.match(styles, /\.terminal-supplier-col\s*\{\s*width:\s*110px/);
  assert.match(styles, /\.terminal-brand-col\s*\{\s*width:\s*95px/);
  assert.match(styles, /\.terminal-unit-col\s*\{\s*width:\s*80px/);
  assert.match(styles, /\.terminal-module-type-col\s*\{\s*width:\s*120px/);
  assert.match(terminalRender, /inline-qty/);
  assert.doesNotMatch(terminalRender, /class="terminal-qty"/);
});

test("top BOM information row supports typed or selected product and BOM codes", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /id="bomProductCodeInput"/);
  assert.match(script, /id="bomKingdeeCodeInput"/);
  assert.match(script, /id="bomProductCodeOptions"/);
  assert.match(script, /id="bomKingdeeCodeOptions"/);
  assert.match(script, /id="bomCurrentProductName"/);
  assert.match(script, /id="bomCurrentProductSpec"/);
  assert.match(script, /id="bomCurrentStatus"/);
  assert.match(script, /bindBomIdentityInputs/);
  assert.match(script, /selectBomTree\(summary\.bom_code\)/);
});

test("BOM page renders clickable upstream and downstream BOM relationships", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="bomRelationshipBar"/);
  assert.match(script, /\/api\/bom\/relationships/);
  assert.match(script, /parent_boms/);
  assert.match(script, /child_boms/);
  assert.match(script, /data-related-bom/);
  assert.match(script, /selectBomTree\(button\.dataset\.relatedBom\)/);
});

test("BOM page supports BOM-code search and pending-first approval export", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(html, /id="bomTreeSearch"/);
  assert.match(html, /id="bomApprovalPending"/);
  assert.match(html, /id="bomApprovalHistory"/);
  assert.match(html, /id="exportApprovedBomBtn"[^>]*>导出金蝶BOM表格/);
  assert.match(html, /id="kingdeeCreateBomBtn"[^>]*disabled[^>]*>金蝶新增BOM/);
  assert.match(script, /\/api\/bom\/approvals/);
  assert.match(script, /jump_layer/);
  assert.match(script, /模块属性/);
  assert.match(script, /data-bom-module-terminal/);
  assert.match(script, /module_as_terminal/);
  assert.match(script, /\/api\/bom\/kingdee-export/);
  assert.match(script, /data-bom-kingdee-code/);
  assert.match(script, /selectedKingdeeBomCode/);
  assert.match(styles, /\.bom-approval-code-input[\s\S]*width:\s*100%/);
});

test("BOM page exposes existing BOM header editing", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="editCurrentBomBtn"/);
  assert.match(html, /id="bomHeaderEditDialog"/);
  assert.match(html, /id="bomHeaderEditForm"/);
  assert.match(html, /name="structure_code"/);
  assert.match(html, /name="bom_name"/);
  assert.match(html, /name="parent_spec"/);
  assert.match(script, /\/api\/bom\/headers\/\$\{encodeURIComponent\(state\.selectedBomHeaderId\)\}/);
  assert.match(script, /method: "PUT"/);
});

test("BOM page refreshes the client script when terminal-module behavior changes", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");

  assert.match(html, /\/static\/styles\.css\?v=[^"']+["']/);
  assert.match(html, /\/static\/bom\.js\?v=[^"']+["']/);
  assert.doesNotMatch(html, /\/static\/bom\.js\?v=20260914-bom-delete-feedback-1/);
});

test("BOM detail editor only changes child code, quantity, remark and status", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.doesNotMatch(html, /手动新增BOM明细/);
  assert.doesNotMatch(html, /id="bomItemForm"/);
  assert.match(html, /id="addBomChildBtn"/);
  assert.match(html, /id="bomEditDialog"/);
  assert.match(html, /id="bomEditForm"/);
  const editForm = html.match(/<form id="bomEditForm"[\s\S]*?<\/form>/)?.[0] || "";
  assert.match(editForm, /name="child_code"/);
  assert.match(editForm, /name="child_type"/);
  assert.match(editForm, /value="material">末端物料/);
  assert.match(editForm, /value="bom">模块BOM/);
  assert.match(editForm, /name="quantity"/);
  assert.match(editForm, /name="remark"/);
  assert.match(editForm, /name="status"/);
  assert.doesNotMatch(editForm, /name="child_name"/);
  assert.doesNotMatch(editForm, /name="child_spec"/);
  assert.doesNotMatch(editForm, /name="unit"/);
  assert.doesNotMatch(editForm, /name="version"/);
  assert.doesNotMatch(editForm, /name="position"/);
  assert.match(html, /id="deleteBomItemBtn"/);
  assert.match(script, /\/api\/bom\/lookup\?child_code=/);
  assert.match(script, /form\.elements\.child_type/);
  assert.match(script, /method:\s*"PUT"/);
  assert.match(script, /method:\s*"POST"/);
  assert.match(script, /data-edit-tree-bom/);
  assert.match(script, /startBomEdit\(button\.dataset\.editTreeBom\)/);
  assert.match(script, /async function startBomEdit\(id\)/);
  assert.match(script, /if \(!row\) \{[\s\S]*?\/api\/bom\/items\/\$\{encodeURIComponent\(id\)\}/);
  assert.match(script, /async function selectBomTree[\s\S]*?Promise\.all\(\[loadBomRelationships\(\), loadBomTree\(state\.selectedBomCode\), loadBomItems\(\)\]\)/);
  assert.match(script, /async function loadAll[\s\S]*?Promise\.all\(\[loadBomItems\(\), loadSummary\(\)/);
  assert.match(script, /tree-edit-cell[\s\S]*data-edit-tree-bom/);
  assert.match(script, /bom-cell-modified/);
});

test("BOM structure tree selects child rows and batch deletes only selected details", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="deleteSelectedBomItemsBtn"[^>]*disabled[^>]*>删除选中子级/);
  assert.match(script, /key:\s*"select"[\s\S]*key:\s*"serial"[\s\S]*key:\s*"code"/);
  assert.match(script, /data-bom-tree-check-all/);
  assert.match(script, /data-bom-tree-check=/);
  assert.match(script, /selectedBomItemIds/);
  assert.match(script, /\/api\/bom\/items\/batch-delete/);
  assert.match(script, /仅删除所选BOM子项关系/);
});

test("comprehensive BOM rows expose a safe source-aware edit column", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="bomSourceDialog"/);
  assert.match(html, /id="bomSourceList"/);
  assert.match(script, /terminal-edit-col/);
  assert.match(script, /data-edit-terminal-bom/);
  assert.match(script, /data-select-terminal-source/);
  assert.match(script, /source_items/);
  assert.match(script, /openTerminalSourceDialog/);
});

test("BOM import only accepts files selected from the transfer station", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="bomTransferSelect"/);
  assert.doesNotMatch(html, /id="bomImportFile"/);
  assert.doesNotMatch(html, /备用直传/);
  assert.doesNotMatch(script, /new FormData\(\)/);
  assert.doesNotMatch(script, /\/api\/bom\/import\?mode=/);
});

test("BOM page exposes a clear multilevel BOM builder for modules and terminal materials", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="addBomBtn"[^>]*>构建多级BOM/);
  assert.match(html, /id="addBomChildBtn"[^>]*>新增子模块\/物料/);
  assert.match(html, /id="deleteCurrentBomBtn"[^>]*disabled[^>]*>删除当前BOM/);
  assert.match(html, /id="bomCreateDialog"/);
  assert.match(html, /id="bomCreateChildren"/);
  assert.match(html, /<h2>构建多级BOM<\/h2>/);
  assert.match(html, /可组合模块BOM与末端物料/);
  assert.match(script, /value="material">末端物料/);
  assert.match(script, /value="bom">模块BOM/);
  assert.match(script, /value="new">待补充物料/);
  assert.match(script, /POST\s*:\s*"\/api\/bom\/headers"|"\/api\/bom\/headers"/);
  assert.match(script, /\/api\/bom\/headers\/\$\{encodeURIComponent\(state\.selectedBomHeaderId\)\}/);
  assert.match(script, /信息不全可保存，待维护/);
  assert.match(script, /当前BOM批量新增子模块\/物料/);
});

test("BOM delete failure clearly tells the user why the record was kept", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /function showBomDeleteError\(message\)/);
  assert.match(script, /window\.alert\(`删除BOM失败：\$\{message\}`\)/);
  assert.match(script, /showBomDeleteError\(error\.message\)/);
});

test("existing BOM child editor supports adding multiple child rows in one submission", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="addBomEditChildBtn"/);
  assert.match(html, /id="bomEditChildren"/);
  assert.match(script, /bomEditChildren/);
  assert.match(script, /\/api\/bom\/items\/batch/);
  assert.match(script, /children/);
  assert.match(script, /黄色标记/);
  assert.match(script, /modified_reason/);
});

test("BOM tree and editor distinguish a module from a terminal material", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(script, /key:\s*"module_property"/);
  assert.match(script, /bom-module-property/);
  assert.match(script, /模块（末端）/);
  assert.doesNotMatch(script, /模块 · 继续展开/);
  assert.match(script, /function resolveBomChildType/);
  assert.match(script, /child_is_bom/);
  assert.match(html, /id="bomEditModuleHint"/);
});

test("BOM module rows are not highlighted as unmatched and support child search", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.match(html, /id="bomChildSearch"/);
  assert.match(html, /placeholder="查询子项代码、名称、规格或描述"/);
  assert.match(script, /childSearch/);
  assert.match(script, /child_code[\s\S]*child_name[\s\S]*child_spec[\s\S]*child_description/);
  assert.match(script, /function filterBomTreeByChildSearch/);
  assert.match(script, /isBomModule/);
  assert.match(script, /!isBomModule\(row\)/);
  assert.match(script, /function isNewBomModule/);
  assert.match(script, /if \(isNewBomModule\(node\)\) return \"\"/);
});

test("BOM tree column minimums are independent from initial widths", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");
  const styles = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.match(script, /minWidth:/);
  assert.match(script, /data-min-column-widths=\"\$\{BOM_TREE_COLUMNS\.map\(\(column\) => column\.minWidth/);
  assert.match(styles, /\.bom-multilevel-tree-table\s*\{[\s\S]*width:\s*max-content;/);
  assert.doesNotMatch(styles, /\.bom-multilevel-tree-table\s*\{[^}]*min-width:\s*2007px/);
});

test("Share BOM detail exposes a local child search field and filters loaded rows", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.js"), "utf8");

  assert.match(html, /id="shareBomChildSearch"/);
  assert.match(script, /shareBomChildSearch/);
  assert.match(script, /function filterPublicBomRows/);
  assert.match(script, /child_code[\s\S]*child_name[\s\S]*child_spec[\s\S]*child_description/);
});

test("shared multilevel BOM supports path-based expand and collapse with continuous serials", () => {
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/material_share.js"), "utf8");

  assert.match(script, /publicBomCollapsedPaths:\s*new Set\(\)/);
  assert.match(script, /function publicBomRowIsCollapsed\(row, collapsedPaths\)/);
  assert.match(script, /function publicBomRowHasChildren\(row, sourceRows\)/);
  assert.match(script, /data-share-bom-row-path/);
  assert.match(script, /data-select-public-tree-bom/);
  assert.match(script, /visibleRows/);
  assert.match(script, /visibleRows\.map\(\(row, index\)/);
  assert.match(script, /index \+ 1/);
  assert.match(script, /module_as_terminal/);
});

test("BOM page removes the unbound desktop-draft refresh action", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/bom.js"), "utf8");

  assert.doesNotMatch(html, /id="refreshDesktopDraftBomBtn"/);
  assert.doesNotMatch(script, /refreshDesktopDraftBoms/);
  assert.doesNotMatch(script, /\/api\/bom\/refresh-desktop-drafts/);
});
