const shareState = {
  treeState: null,
  treeSearchResults: null,
  treeSearchTimer: null,
  treeSearchRequestId: 0,
  selectedPrefix: "",
  materialSearchTimer: null,
  materialRequestId: 0,
  materialController: null,
  materialQuery: null,
  materialHasResult: false,
  materialResultTitle: "",
  loadRequestId: 0,
  resourceLoads: {},
  visibleMaterials: new Map(),
  specCheckTimer: null,
  specCheckKey: "",
  specCheckVersion: 0,
  translationTimer: null,
  translationFlight: null,
  translationRows: new Set(),
  pasteInFlight: false,
  nextDraftId: 1,
  removedDraftSlots: 0,
  lastSelectedRow: null,
  projects: [],
  activeProjects: [],
  batchStatusLockUntil: 0,
  demandIdempotencyKey: "",
  demandSubmissionFingerprint: "",
  lastDemandReceipt: null,
  selectedBomCode: "",
  publicBomRows: [],
  publicBomDetail: null,
  publicBomDetailRows: [],
  publicBomSearchKind: "product",
  publicBomView: "multilevel",
  publicBomCollapsedPaths: new Set(),
};

const BATCH_SUGGEST_LABELS = {
  material_code: "物料代码",
  name: "物料名称",
  spec: "规格型号",
  quantity: "请购数量",
  required_date: "期望交期",
  project_code: "项目",
  remark: "备注",
  new_code_flag: "新增编码",
  proxy_purchase_flag: "代购",
  product_desc: "描述",
  product_name: "Product name",
  product_desc_en: "Product description",
  brand: "品牌",
  brand_en: "Brand",
  material_attr: "物料属性",
  unit: "计量单位",
};

const DEFAULT_MATERIAL_UNIT = "个";
const REQUEST_DEFAULT_FIELDS = ["required_date", "project_code"];
const INVALID_DELIVERY_DATE = "期望交期不是有效日期，请核对月份和日期";
const SHARE_DRAFT_RESERVE = 10;
const SHARE_DRAFT_LIMIT = 200;
const SHARE_GRID_FIELDS = [null, null, "material_code", "name", "spec", "product_desc", "brand",
  "unit", "quantity", "required_date", "project_code", "remark", "new_code_flag", "proxy_purchase_flag",
  "product_name", "product_desc_en", "brand_en", "material_attr"];

const MATERIAL_COLUMNS = window.MaterialQueryColumns;
const SHARE_MATERIAL_COLUMNS = [
  ...MATERIAL_COLUMNS.slice(0, 3),
  { key: "material_condition", label: "物料情况" },
  ...MATERIAL_COLUMNS.slice(3),
];
const shareMaterialTools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1, query: "" };
function shareMaterialParams() {
  return window.TableTools.remoteParams(new URLSearchParams({ compact: "1", query: shareMaterialTools.query,
    page: shareMaterialTools.page, page_size: 50,
  }), [null, ...SHARE_MATERIAL_COLUMNS.map(({ key }) => key)], shareMaterialTools.filters, shareMaterialTools.sort);
}

async function reloadShareMaterialPage() {
  const requestId = invalidateMaterialQuery();
  const data = await queryApi(`/api/materials?${shareMaterialParams()}`);
  if (requestId !== shareState.materialRequestId) return;
  renderMaterials(data.rows, shareState.materialResultTitle, data);
}

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

async function api(path, options = {}) {
  const isForm = options.body instanceof FormData;
  const response = await fetch(path, {
    headers: isForm ? {} : { "Content-Type": "application/json" },
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const error = new Error(apiErrorMessage(body));
    error.status = response.status;
    throw error;
  }
  return body;
}

function recordQueryFailure(record) {
  try {
    const previous = JSON.parse(sessionStorage.getItem("share-query-failures") || "[]");
    sessionStorage.setItem("share-query-failures", JSON.stringify([...previous, record].slice(-30)));
  } catch (_) { /* Storage may be unavailable in private browsing. */ }
  console.warn("分享页查询连接异常", record);
}

const queryApi = window.ShareQuery.createClient({ request: api, recordFailure: recordQueryFailure });

function apiErrorMessage(body) {
  if (typeof body === "string") return body;
  if (body?.detail?.message) {
    const missing = Array.isArray(body.detail.missing_fields) && body.detail.missing_fields.length
      ? `：${body.detail.missing_fields.join("、")}`
      : "";
    return `${body.detail.message}${missing}`;
  }
  if (typeof body?.detail === "string") return body.detail;
  if (body?.message) return body.message;
  return JSON.stringify(body);
}

const batchCategorySource = window.CategoryCascade.createSource({
  loadRoots: () => queryApi("/api/category-children"),
  loadChildren: (prefix) => queryApi(`/api/category-children?parent_prefix=${encodeURIComponent(prefix)}`),
});

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[char]);
}

function projectOptionLabel(project) {
  return String(project?.project_name || project?.full_name || project?.project_code || project?.source_code || "").trim();
}

const normalizedDeliveryDate = window.MaterialRequisition.parseDeliveryDate;

function findActiveProject(value) {
  return window.MaterialRequisition.matchProject(shareState.projects, value).project;
}

function projectInputReference(input) {
  return input?.value === input?.dataset.projectLabel ? input?.dataset.projectCode || "" : input?.value || "";
}

function projectInputMatch(input) {
  return window.MaterialRequisition.matchProject(shareState.projects, projectInputReference(input));
}

function normalizeProjectPayload(payload = {}) {
  const project = findActiveProject(payload.project_code || payload.project_no || payload.project_name || payload.purpose);
  if (!project) return payload;
  return {
    ...payload,
    project_code: project.project_code || project.source_code || "",
    project_name: project.project_name || project.full_name || "",
    purpose: project.project_name || project.full_name || "",
  };
}

function remarkWithoutAutoStockTag(value) {
  const text = String(value || "").trim();
  if (["备料", "生产备料"].includes(text)) return "";
  return text.replace(/\s*[；;]\s*(?:生产)?备料\s*$/, "").trim();
}

function syncProjectRemark(row, project, { fromUser = false } = {}) {
  const input = row?.querySelector('[name="remark"]');
  if (!input) return;
  const isClosed = project?.status === "已结项";
  const wasAutomatic = input.dataset.projectAutoRemark === "1";
  if (!isClosed) {
    if (wasAutomatic) {
      input.value = input.dataset.projectRemarkBase || "无";
      delete input.dataset.projectAutoRemark;
      delete input.dataset.projectRemarkBase;
    }
    return;
  }
  const current = String(input.value || "").trim();
  if (!fromUser && wasAutomatic) return;
  if (!fromUser && current.includes("生产备料")) return;
  const base = remarkWithoutAutoStockTag(current === "无" ? "" : current);
  input.dataset.projectAutoRemark = "1";
  input.dataset.projectRemarkBase = base || "无";
  input.value = base ? `${base}；生产备料` : "生产备料";
}

function rememberProjectRemarkBase(row, project) {
  const input = row?.querySelector('[name="remark"]');
  if (!input || project?.status !== "已结项" || input.dataset.projectAutoRemark !== "1") return;
  input.dataset.projectRemarkBase = remarkWithoutAutoStockTag(input.value) || "无";
}

function syncProjectInputs(row) {
  const input = row?.querySelector('[name="project_code"]');
  if (!input) return "";
  const { project, error } = projectInputMatch(input);
  const projectName = project?.project_name || project?.full_name || "";
  input.dataset.projectCode = project?.project_code || "";
  input.dataset.projectLabel = project ? projectOptionLabel(project) : "";
  if (project) input.value = input.dataset.projectLabel;
  if (error && shareState.resourceLoads.projects?.status === "ready") {
    input.title = error;
    input.setAttribute("aria-invalid", "true");
  } else {
    input.removeAttribute("title");
    clearDemandValidationField(input);
  }
  const nameInput = row.querySelector('[name="project_name"]');
  const purposeInput = row.querySelector('[name="purpose"]');
  if (nameInput) nameInput.value = projectName;
  if (purposeInput) purposeInput.value = projectName;
  syncProjectRemark(row, project);
  return error;
}

function refreshRowProjectOptions() {
  $("#shareProjectOptions").replaceChildren(...[...new Set(shareState.activeProjects.map(projectOptionLabel))]
    .filter(Boolean).map(name => new Option(name, name)));
  $$("#shareBatchRows tr").forEach(syncProjectInputs);
  updateShareExportButton();
}

function filteredProjects() {
  const keyword = String($("#shareProjectSearch")?.value || "").trim().toLowerCase();
  const status = String($("#shareProjectStatusFilter")?.value || "").trim();
  return shareState.projects.filter((project) => {
    if (status && project.status !== status) return false;
    if (!keyword) return true;
    return [project.project_code, project.source_code, project.project_name, project.full_name]
      .some((value) => String(value || "").toLowerCase().includes(keyword));
  });
}

function renderProjectDetails() {
  const rows = filteredProjects();
  const table = $("#shareProjectDetailsTable");
  if (!table) return;
  const projectLoad = shareState.resourceLoads.projects;
  if (projectLoad && projectLoad.status !== "ready") {
    $("#shareProjectDetailsSummary").textContent = projectLoad.status === "error"
      ? "项目数据加载失败，请重试；已填写的请购内容已保留。"
      : "正在读取项目数据...";
    table.innerHTML = resourceLoadMessage("projects");
    return;
  }
  const activeCount = shareState.projects.filter((project) => project.status === "进行中").length;
  const notStartedCount = shareState.projects.filter((project) => project.status === "未开始").length;
  const closedCount = shareState.projects.filter((project) => project.status === "已结项").length;
  $("#shareProjectDetailsSummary").textContent = `共 ${shareState.projects.length} 个项目，其中 ${notStartedCount} 个未开始、${activeCount} 个进行中、${closedCount} 个已结项；上述项目均可请购，已结项项目自动备注“生产备料”。`;
  table.innerHTML = rows.length ? `
    <table class="admin-table project-details-grid">
      <thead><tr><th>项目代码</th><th>项目名称</th><th>立项时间</th><th>结项时间</th><th>状态</th><th>审核人</th></tr></thead>
      <tbody>${rows.map((project) => `
        <tr>
          <td>${escapeHtml(project.project_code || project.source_code || "")}</td>
          <td>${escapeHtml(project.project_name || project.full_name || "")}</td>
          <td>${escapeHtml(project.start_date || "")}</td>
          <td>${escapeHtml(project.completion_date || "")}</td>
          <td><span class="project-status-badge project-status-${escapeHtml(project.status || "")}">${escapeHtml(project.status || "")}</span></td>
          <td>${escapeHtml(project.auditor || "")}</td>
        </tr>
      `).join("")}</tbody>
    </table>
  ` : '<div class="empty-state">没有符合条件的项目。</div>';
}

function openProjectDetails() {
  renderProjectDetails();
  const dialog = $("#shareProjectDetailsDialog");
  if (dialog?.showModal && !dialog.open) dialog.showModal();
  else if (dialog && !dialog.open) dialog.setAttribute("open", "");
}

function closeProjectDetails() {
  const dialog = $("#shareProjectDetailsDialog");
  if (dialog?.close) dialog.close();
  else dialog?.removeAttribute("open");
}

function openShareQueryDialog(selector) {
  const page = $(selector);
  if (!page) return;
  page.hidden = false;
  document.body.classList.add("share-workspace-open");
  page.querySelector("input:not([type='hidden'])")?.focus();
}

function closeShareQueryDialog(selector) {
  const page = $(selector);
  if (!page) return;
  page.hidden = true;
  if (!$(".share-full-page:not([hidden])")) document.body.classList.remove("share-workspace-open");
}

function matchingPublicBomSummary(value, kind = "product") {
  const target = String(value || "").trim().toLocaleLowerCase();
  if (!target) return null;
  return shareState.publicBomRows.find((row) => {
    const values = kind === "bom"
      ? [row.kingdee_bom_code, row.bom_code]
      : [row.root_code, row.bom_code];
    return values.some((candidate) => String(candidate || "").trim().toLocaleLowerCase() === target);
  }) || null;
}

function renderPublicBomOptions() {
  const productOptions = $("#shareBomProductCodeOptions");
  const bomOptions = $("#shareBomCodeOptions");
  if (productOptions) {
    productOptions.innerHTML = shareState.publicBomRows.map((row) => `
      <option value="${escapeHtml(row.root_code || row.bom_code || "")}">${escapeHtml(row.root_name || row.bom_name || "")}</option>
    `).join("");
  }
  if (bomOptions) {
    bomOptions.innerHTML = shareState.publicBomRows.map((row) => `
      <option value="${escapeHtml(row.kingdee_bom_code || row.bom_code || "")}">${escapeHtml(row.root_code || row.bom_code || "")} ${escapeHtml(row.root_name || row.bom_name || "")}</option>
    `).join("");
  }
}

function renderPublicBomIdentity(row = {}) {
  const productCode = row.root_code || row.bom_code || "";
  const bomCode = row.kingdee_bom_code || row.bom_code || "";
  const name = row.root_name || row.bom_name || "-";
  const spec = row.root_spec || "-";
  const status = row.status_display || "无明细";
  const productInput = $("#shareBomProductCodeInput");
  const bomInput = $("#shareBomCodeInput");
  if (productInput) productInput.value = productCode;
  if (bomInput) bomInput.value = bomCode;
  const nameNode = $("#shareBomProductName");
  const specNode = $("#shareBomProductSpec");
  const statusNode = $("#shareBomStatus");
  if (nameNode) {
    nameNode.textContent = name;
    nameNode.title = name;
  }
  if (specNode) {
    specNode.textContent = spec;
    specNode.title = spec;
  }
  if (statusNode) statusNode.textContent = status;
}

function selectPublicBomFromIdentity(input, kind) {
  const summary = matchingPublicBomSummary(input?.value, kind);
  if (!summary) {
    setPublicBomSummary(`未找到对应${kind === "bom" ? "BOM代码" : "产品代码"}，可继续输入或从候选项选择。`);
    return false;
  }
  renderPublicBomIdentity(summary);
  loadPublicBomDetail(summary.bom_code);
  return true;
}

function setPublicBomSummary(text) {
  const summary = $("#shareBomQuerySummary");
  if (summary) summary.textContent = text;
}

function publicBomQueryKeyword() {
  const preferred = shareState.publicBomSearchKind === "bom"
    ? $("#shareBomCodeInput")
    : $("#shareBomProductCodeInput");
  return preferred?.value.trim() || "";
}

function renderBomQueryList(data) {
  const rows = (data?.rows || []).filter((row) => !shareState.bomCategory || row.bom_category === shareState.bomCategory);
  shareState.publicBomRows = rows;
  renderPublicBomOptions();
  const list = $("#shareBomQueryList");
  setPublicBomSummary(`查询到 ${rows.length} 个${shareState.bomCategory === "finished" ? "成品" : shareState.bomCategory === "module" ? "模块" : ""}BOM`);
  list.classList.toggle("empty-state", !rows.length);
  list.innerHTML = rows.length ? rows.map((row) => `
    <button type="button" class="share-bom-result ${row.bom_code === shareState.selectedBomCode ? "active" : ""}" data-public-bom-code="${escapeHtml(row.bom_code)}">
      <span><strong>${escapeHtml(row.root_code || row.bom_code)}</strong><small>${escapeHtml(row.kingdee_bom_code || row.bom_code)}</small></span>
      <b>${escapeHtml(row.root_name || row.bom_name || "未命名BOM")}</b>
      <small>${escapeHtml(row.root_spec || "无规格型号")} · ${escapeHtml(row.row_count || 0)}项 · ${escapeHtml(row.status_display || "")}</small>
    </button>
  `).join("") : "没有匹配的BOM。";
  const selected = rows.find((row) => row.bom_code === shareState.selectedBomCode);
  if (selected) renderPublicBomIdentity(selected);
  syncPublicBomViewControls();
}

function syncPublicBomViewControls() {
  [
    ["#shareBomViewMultilevelBtn", "multilevel"],
    ["#shareBomViewComprehensiveBtn", "terminal"],
  ].forEach(([selector, view]) => {
    const button = $(selector);
    if (button) button.classList.toggle("is-active", shareState.publicBomView === view);
  });
  const exportButton = $("#shareBomExportBtn");
  if (exportButton) exportButton.disabled = !shareState.selectedBomCode;
}

async function setPublicBomView(view) {
  shareState.publicBomView = view === "terminal" ? "terminal" : "multilevel";
  syncPublicBomViewControls();
  if (shareState.selectedBomCode) await loadPublicBomDetail(shareState.selectedBomCode);
}

function exportPublicBom() {
  if (!shareState.selectedBomCode) {
    setPublicBomSummary("请先选择左侧BOM，再导出当前视图。");
    return;
  }
  const params = new URLSearchParams({ view: shareState.publicBomView });
  window.location.href = `/api/public/boms/${encodeURIComponent(shareState.selectedBomCode)}/export?${params.toString()}`;
}

async function loadPublicBoms(event) {
  event?.preventDefault();
  const identityInput = shareState.publicBomSearchKind === "bom"
    ? $("#shareBomCodeInput")
    : $("#shareBomProductCodeInput");
  if (event && matchingPublicBomSummary(identityInput?.value, shareState.publicBomSearchKind)) {
    selectPublicBomFromIdentity(identityInput, shareState.publicBomSearchKind);
    return;
  }
  const keyword = publicBomQueryKeyword();
  $("#shareBomQueryList").className = "share-query-list empty-state";
  $("#shareBomQueryList").textContent = "正在查询BOM...";
  try {
    const data = await api(`/api/public/boms?query=${encodeURIComponent(keyword)}&limit=200`);
    renderBomQueryList(data);
    if (!shareState.publicBomRows.some((row) => row.bom_code === shareState.selectedBomCode)) {
      shareState.selectedBomCode = "";
      $("#shareBomQueryDetail").textContent = "选择左侧BOM查看明细。";
      syncPublicBomViewControls();
    }
  } catch (error) {
    renderError("#shareBomQueryList", error);
  }
}

function filterPublicBomRows(rows = shareState.publicBomDetailRows, keepParents = false) {
  const keyword = String($("#shareBomChildSearch")?.value || "").trim().toLocaleLowerCase();
  if (!keyword) return rows || [];
  const matchingRows = (rows || []).filter((row) => [
    row.child_code,
    row.child_name,
    row.child_spec,
    row.child_description,
    row.child_product_name,
    row.child_product_description,
    row.unit,
    row.node_type,
    row.remark,
  ].some((value) => String(value || "").toLocaleLowerCase().includes(keyword)));
  if (!keepParents) return matchingRows;
  const paths = new Set();
  for (const row of matchingRows) {
    const parts = String(row.path || "").split(" > ");
    while (parts.length) {
      paths.add(parts.join(" > "));
      parts.pop();
    }
  }
  return (rows || []).filter((row) => paths.has(String(row.path || "")));
}

function publicBomModulePropertyMarkup(row) {
  const isModule = Boolean(row?.has_bom || row?.node_type === "模块BOM");
  const isTerminalModule = isModule && Boolean(row?.module_as_terminal);
  const label = isModule ? (isTerminalModule ? "模块（末端）" : "模块") : "末级物料";
  const kind = isModule ? (isTerminalModule ? "terminal" : "expand") : "material";
  return `<span class="bom-module-property ${kind}">${escapeHtml(label)}</span>`;
}

function publicBomRowIsCollapsed(row, collapsedPaths) {
  const parts = String(row?.path || "").split(" > ").filter(Boolean);
  let prefix = "";
  for (let index = 0; index < parts.length - 1; index += 1) {
    prefix = prefix ? `${prefix} > ${parts[index]}` : parts[index];
    if (collapsedPaths.has(prefix)) return true;
  }
  return false;
}

function publicBomRowHasChildren(row, sourceRows) {
  const path = String(row?.path || "");
  return Boolean(path) && Boolean(row?.has_bom) && !row?.module_as_terminal
    && sourceRows.some((candidate) => String(candidate?.path || "").startsWith(`${path} > `));
}

function publicBomCodeMarkup(row) {
  return row.has_bom
    ? `<button type="button" class="tree-bom-link share-bom-code-text" data-select-public-tree-bom="${escapeHtml(row.child_code || "")}">${escapeHtml(row.child_code || "")}</button>`
    : `<span class="share-bom-code-text">${escapeHtml(row.child_code || "")}</span>`;
}

function togglePublicBomPath(path) {
  if (shareState.publicBomCollapsedPaths.has(path)) {
    shareState.publicBomCollapsedPaths.delete(path);
  } else {
    shareState.publicBomCollapsedPaths.add(path);
  }
  renderPublicBomDetail();
}

function publicBomTableCell(value, className = "") {
  const text = String(value ?? "");
  return `<td class="${className}" title="${escapeHtml(text)}">${escapeHtml(text)}</td>`;
}

function publicBomSpecCell(row) {
  return `<td class="share-bom-spec-cell" title="${escapeHtml(row.child_spec || "")}">${window.MaterialExternalLinks.renderSpec(row, "child_spec")}</td>`;
}

const publicBomTools = { filters: new Map(), sort: { index: -1, direction: "" } };
function renderPublicBomDetail(data = shareState.publicBomDetail) {
  if (data && data !== shareState.publicBomDetail) {
    shareState.publicBomDetail = data;
    shareState.publicBomDetailRows = data.rows || [];
    shareState.publicBomCollapsedPaths = new Set(shareState.publicBomDetailRows
      .filter((row) => row.has_bom && !row.module_as_terminal).map((row) => String(row.path || "")));
  }
  const sourceRows = shareState.publicBomDetailRows || [];
  const detail = $("#shareBomQueryDetail");
  const isComprehensive = (data || shareState.publicBomDetail)?.view === "terminal";
  const columns = isComprehensive
    ? [null, "child_code", "child_name", "child_spec", "child_description", "child_product_name", "child_product_description", "child_supplier", "child_brand_en", "quantity_effective", "unit", "module_type", "remark", "match_effective"]
    : [null, "child_code", "module_property", "child_name", "child_spec", "child_description", "child_product_name", "child_product_description", "child_supplier", "child_brand_en", "quantity", "cumulative_quantity", "unit", "remark", "match_effective"];
  const byPath = new Map();
  const tree = [];
  const prepared = sourceRows.map((row) => ({ ...row, children: [],
    module_property: row.has_bom || row.node_type === "模块BOM" ? (row.module_as_terminal ? "模块（末端）" : "模块") : "末级物料",
    quantity_effective: row.quantity_total || row.quantity_display || "",
    match_effective: (isComprehensive ? row.match_status : row.child_match_status) || "未核对",
  }));
  prepared.forEach((row) => { if (row.path) byPath.set(row.path, row); });
  prepared.forEach((row) => {
    const parts = String(row.path || "").split(" > ");
    parts.pop();
    const parent = !isComprehensive && byPath.get(parts.join(" > "));
    if (parent) parent.children.push(row);
    else tree.push(row);
  });
  const filters = new Map([...publicBomTools.filters].map(([index, filter]) => [columns[index], filter.values]));
  const filteredTree = window.BomTreeTools.filterAndSortTree(tree, { filters,
    sort: { key: columns[publicBomTools.sort.index], direction: publicBomTools.sort.direction } });
  const matchingRows = filterPublicBomRows(window.BomTreeTools.flattenTree(filteredTree), !isComprehensive);
  const searching = Boolean(String($("#shareBomChildSearch")?.value || "").trim());
  const visibleRows = isComprehensive
    ? matchingRows
    : matchingRows.filter((row) => searching || publicBomTools.filters.size || !publicBomRowIsCollapsed(row, shareState.publicBomCollapsedPaths));
  detail.classList.toggle("empty-state", !visibleRows.length);
  detail.innerHTML = visibleRows.length || publicBomTools.filters.size ? `
    <div class="share-query-detail-head">
      <div><strong>${escapeHtml(data.root_code || data.parent_code || data.bom_code || "")}</strong><span>${escapeHtml(data.root_name || data.parent_name || data.bom_name || "")}</span></div>
      <span>${isComprehensive ? "综合BOM" : `版本 ${escapeHtml(data?.version || "-")} · ${escapeHtml(data?.structure_level_count || 0)}层`} · ${escapeHtml(visibleRows.length)} / ${escapeHtml(data?.total || sourceRows.length)}项</span>
    </div>
    <table class="admin-table share-bom-detail-table ${isComprehensive ? "share-bom-comprehensive-table" : "share-bom-multilevel-table"}" data-table-column-key="share-bom-${isComprehensive ? "comprehensive" : "multilevel"}-v2" data-initial-column-widths="${isComprehensive ? "55,180,160,190,230,170,245,110,95,90,80,120,160,120" : "55,180,132,160,190,230,170,245,110,95,90,90,80,160,120"}" data-min-column-widths="${isComprehensive ? "38,95,75,90,90,90,105,65,55,55,55,70,70,75" : "38,95,70,75,90,90,90,105,65,55,55,55,55,70,75"}">
      <colgroup data-table-tools-colgroup>${isComprehensive
        ? '<col class="share-bom-seq-col"><col class="share-bom-code-col"><col class="share-bom-name-col"><col class="share-bom-spec-col"><col class="share-bom-desc-col"><col class="share-bom-name-en-col"><col class="share-bom-desc-en-col"><col class="share-bom-supplier-col"><col class="share-bom-brand-col"><col class="share-bom-qty-col"><col class="share-bom-unit-col"><col class="share-bom-module-type-col"><col class="share-bom-remark-col"><col class="share-bom-match-col">'
        : '<col class="share-bom-seq-col"><col class="share-bom-code-col"><col class="share-bom-module-property-col"><col class="share-bom-name-col"><col class="share-bom-spec-col"><col class="share-bom-desc-col"><col class="share-bom-name-en-col"><col class="share-bom-desc-en-col"><col class="share-bom-supplier-col"><col class="share-bom-brand-col"><col class="share-bom-qty-col"><col class="share-bom-cumulative-col"><col class="share-bom-unit-col"><col class="share-bom-remark-col"><col class="share-bom-match-col">'}</colgroup>
      <thead><tr>${isComprehensive
        ? "<th>序号</th><th>物料代码</th><th>物料名称</th><th>规格型号</th><th>描述</th><th>Product name</th><th>Product description</th><th>供应商</th><th>Brand</th><th>综合用量</th><th>计量单位</th><th>模块类型</th><th>备注</th><th>主数据核对</th>"
        : "<th>序号</th><th>物料代码</th><th>模块属性</th><th>物料名称</th><th>规格型号</th><th>描述</th><th>Product name</th><th>Product description</th><th>供应商</th><th>Brand</th><th>单层用量</th><th>累计用量</th><th>计量单位</th><th>备注</th><th>主数据核对</th>"}</tr></thead>
      <tbody>${visibleRows.map((row, index) => isComprehensive ? `
        <tr class="${row.match_status && row.match_status !== "已匹配" ? "bom-unmatched-row" : ""}">
          ${publicBomTableCell(index + 1, "share-bom-seq-cell")}
          ${publicBomTableCell(row.child_code || "", "share-bom-code-cell")}
          ${publicBomTableCell(row.child_name || "")}
          ${publicBomSpecCell(row)}
          ${publicBomTableCell(row.child_description || "", "share-bom-desc-cell")}
          ${publicBomTableCell(row.child_product_name || "", "share-bom-name-en-cell")}
          ${publicBomTableCell(row.child_product_description || "", "share-bom-desc-en-cell")}
          ${publicBomTableCell(row.child_supplier || "", "share-bom-supplier-cell")}
          ${publicBomTableCell(row.child_brand_en || "", "share-bom-brand-cell")}
          ${publicBomTableCell(row.quantity_total || row.quantity_display || "", "share-bom-qty-cell quantity-cell")}
          ${publicBomTableCell(row.unit || "", "share-bom-unit-cell")}
          ${publicBomTableCell(row.module_type || "", "share-bom-module-type-cell")}
          ${publicBomTableCell(row.remark || "", "share-bom-remark-cell")}
          <td><span class="bom-match-badge">${escapeHtml(row.match_status || "未核对")}</span></td>
        </tr>
      ` : `
        <tr class="bom-tree-row ${publicBomRowHasChildren(row, sourceRows) ? "has-children" : ""} ${row.match_status && row.match_status !== "已匹配" ? "bom-unmatched-row" : ""}" data-share-bom-row-path="${escapeHtml(row.path || "")}" aria-expanded="${publicBomRowHasChildren(row, sourceRows) && !shareState.publicBomCollapsedPaths.has(String(row.path || ""))}">
          ${publicBomTableCell(index + 1, "share-bom-seq-cell")}
          <td class="share-bom-code-cell" style="--share-bom-depth:${Math.max(0, Number(row.level || 1) - 1)}" title="${escapeHtml(row.child_code || "")}">${publicBomCodeMarkup(row)}</td>
          <td class="share-bom-module-property-cell">${publicBomModulePropertyMarkup(row)}</td>
          ${publicBomTableCell(row.child_name || "")}
          ${publicBomSpecCell(row)}
          ${publicBomTableCell(row.child_description || "", "share-bom-desc-cell")}
          ${publicBomTableCell(row.child_product_name || "", "share-bom-name-en-cell")}
          ${publicBomTableCell(row.child_product_description || "", "share-bom-desc-en-cell")}
          ${publicBomTableCell(row.child_supplier || "", "share-bom-supplier-cell")}
          ${publicBomTableCell(row.child_brand_en || "", "share-bom-brand-cell")}
          ${publicBomTableCell(row.quantity || "", "share-bom-qty-cell")}
          ${publicBomTableCell(row.cumulative_quantity || "", "share-bom-cumulative-cell quantity-cell")}
          ${publicBomTableCell(row.unit || "", "share-bom-unit-cell")}
          ${publicBomTableCell(row.remark || "", "share-bom-remark-cell")}
          <td><span class="bom-match-badge">${escapeHtml(row.child_match_status || "未核对")}</span></td>
        </tr>
      `).join("")}</tbody>
    </table>
  ` : "该BOM没有可显示的明细。";
  const table = detail.querySelector("table");
  if (table) table.__tableToolsRemote = {
    filters: publicBomTools.filters, sort: publicBomTools.sort, disabledColumns: [0],
    getValues: async (index) => window.BomTreeTools.columnValues(tree, columns[index]),
    apply: async ({ filters, sort }) => {
      publicBomTools.filters = new Map(filters);
      publicBomTools.sort = { ...sort };
      renderPublicBomDetail();
    },
  };
  window.enhanceDataTables?.(detail);
}

async function loadPublicBomDetail(code) {
  publicBomTools.filters = new Map();
  publicBomTools.sort = { index: -1, direction: "" };
  shareState.selectedBomCode = code;
  shareState.publicBomCollapsedPaths.clear();
  const summary = shareState.publicBomRows.find((row) => row.bom_code === code);
  if (summary) renderPublicBomIdentity(summary);
  $("#shareBomQueryList")?.querySelectorAll("[data-public-bom-code]").forEach((button) => {
    button.classList.toggle("active", button.dataset.publicBomCode === code);
  });
  const detail = $("#shareBomQueryDetail");
  shareState.publicBomDetail = null;
  shareState.publicBomDetailRows = [];
  detail.className = "table-wrap share-query-detail empty-state";
  detail.textContent = shareState.publicBomView === "terminal" ? "正在加载综合BOM..." : "正在加载多级BOM...";
  try {
    const params = new URLSearchParams({ view: shareState.publicBomView });
    renderPublicBomDetail(await api(`/api/public/boms/${encodeURIComponent(code)}?${params.toString()}`));
    syncPublicBomViewControls();
  } catch (error) {
    renderError("#shareBomQueryDetail", error);
  }
}

function statusClass(status) {
  if (status === "可用" || status === "符合" || status === "使用中" || status === "无" || status === "低风险") return "ok";
  if (status === "错误" || status === "重复" || status === "高风险" || status === "已用完" || status === "已有物料" || status === "已禁用" || status === "未使用") return "error";
  return "warning";
}

function materialRowClass(row) {
  const classes = [];
  if (!window.MaterialRequisition.materialIsSelectable(row)) classes.push("status-disabled");
  if (row.review_status === "已标记") classes.push("status-marked");
  if (row.review_status === "待维护") classes.push("status-pending");
  return classes.join(" ");
}

function statusBadge(status) {
  return status ? `<span class="${statusClass(status)}">${escapeHtml(status)}</span>` : "";
}

function categoryLabel(node) {
  const prefix = node.prefix || "";
  const name = node.name || node.full_name || "";
  const ownCount = Number(node.material_count || 0);
  const totalCount = Number(node.subtree_material_count ?? ownCount);
  const countText = node.has_children ? `本级 ${ownCount} / 合计 ${totalCount}` : `${ownCount} 项`;
  return `
    <span class="share-tree-prefix">${escapeHtml(prefix)}</span>
    <span class="share-tree-name">${escapeHtml(name)}</span>
    <span class="share-tree-count">${escapeHtml(countText)}</span>
  `;
}

function ensureTreeState() {
  if (!shareState.treeState) {
    shareState.treeState = window.LazyCategoryTree.createState([]);
  }
  return shareState.treeState;
}

function renderTree() {
  const container = $("#shareCategoryTree");
  if (!container) return;
  if (Array.isArray(shareState.treeSearchResults)) {
    renderTreeSearchResults(shareState.treeSearchResults);
    return;
  }
  const visible = window.LazyCategoryTree.visibleNodes(ensureTreeState());
  if (!visible.length) {
    container.innerHTML = `<div class="empty-state">暂无分类数据</div>`;
    return;
  }
  container.innerHTML = `<div class="share-tree-rows">${visible.map(renderTreeRow).join("")}</div>`;
}

function renderTreeRow({ node, depth, expanded }) {
  const prefix = node.prefix || "";
  const selected = shareState.selectedPrefix === node.prefix ? " is-selected" : "";
  const title = node.full_name || node.name || prefix;
  const expandedState = node.has_children
    ? ` aria-expanded="${expanded ? "true" : "false"}"`
    : "";
  return `
    <div class="share-tree-row" style="--tree-depth:${Math.max(0, Number(depth) || 0)}">
      <button type="button" class="share-tree-select${selected}" data-tree-select="${escapeHtml(prefix)}" title="${escapeHtml(title)}"${expandedState}>
        ${categoryLabel(node)}
      </button>
    </div>
  `;
}

function renderTreeSearchResults(rows) {
  const container = $("#shareCategoryTree");
  if (!rows.length) {
    container.innerHTML = `<div class="empty-state">未找到匹配分类</div>`;
    return;
  }
  container.innerHTML = `<div class="share-tree-search-results">${rows.map((node) => `
    <button type="button" class="share-tree-search-result${shareState.selectedPrefix === node.prefix ? " is-selected" : ""}" data-tree-select="${escapeHtml(node.prefix)}" title="${escapeHtml(node.full_name || node.name || node.prefix)}">
      <span class="share-tree-prefix">${escapeHtml(node.prefix)}</span>
      <span class="share-tree-name">${escapeHtml(node.name || node.full_name || "")}</span>
      <span class="share-tree-full-name">${escapeHtml(node.full_name || "")}</span>
    </button>
  `).join("")}</div>`;
}

async function toggleTreeNode(prefix) {
  const tree = ensureTreeState();
  if (window.LazyCategoryTree.isExpanded(tree, prefix)) {
    window.LazyCategoryTree.collapse(tree, prefix);
    renderTree();
    return;
  }
  if (!window.LazyCategoryTree.hasLoadedChildren(tree, prefix)) {
    const children = await queryApi(`/api/category-children?parent_prefix=${encodeURIComponent(prefix)}`);
    window.LazyCategoryTree.setChildren(tree, prefix, children || []);
  }
  window.LazyCategoryTree.expand(tree, prefix);
  renderTree();
}

async function filterTree() {
  const requestId = ++shareState.treeSearchRequestId;
  const keyword = String($("#shareTreeSearch")?.value || "").trim().toLowerCase();
  $("#shareTreeQueryStatus").hidden = true;
  if (!keyword) {
    shareState.treeSearchResults = null;
    renderTree();
    return;
  }
  try {
    const rows = await queryApi(`/api/category-options?query=${encodeURIComponent(keyword)}&limit=80`);
    if (requestId !== shareState.treeSearchRequestId) return;
    shareState.treeSearchResults = rows || [];
    renderTree();
  } catch (error) {
    if (requestId !== shareState.treeSearchRequestId) return;
    const node = $("#shareTreeQueryStatus");
    node.hidden = false;
    node.innerHTML = '分类搜索未更新，保留上次分类。<button type="button" class="icon-btn" data-tree-query-retry>重试</button>';
  }
}

function markSelectedCategory() {
  $$("#shareCategoryTree [data-tree-select]").forEach((node) => {
    node.classList.toggle("is-selected", node.dataset.treeSelect === shareState.selectedPrefix);
  });
}

function tableCell(row, key) {
  if (key === "material_status" || key === "review_status") return statusBadge(row[key]);
  if (key === "product_desc" || key === "product_desc_en") {
    const description = row[key] || "";
    return `<div class="share-material-description-cell" title="${escapeHtml(description)}">${escapeHtml(description)}</div>`;
  }
  if (key === "material_condition") {
    const condition = row.material_condition || {};
    const quantity = (field) => String(condition[field] ?? row[field] ?? "").trim() || "0";
    const isPositive = (value) => Number(value.replace(/,/g, "")) > 0;
    const stockTone = (value) => isPositive(value) ? "has-stock" : "";
    const quantityMarkup = (value, tone) =>
      `<strong class="material-condition-quantity${tone ? ` ${tone}` : ""}">${escapeHtml(value)}</strong>`;
    const stock = quantity("stock_qty");
    const location = condition.location_text;
    const warehouse = condition.warehouse_stock_text;
    let stockDetail = location && location !== "无库位明细"
      ? location
      : (warehouse && warehouse !== "无库存" ? warehouse : "");
    let stockDetailMarkup = escapeHtml(stockDetail);
    if (location && location !== "无库位明细") {
      // The compact API formats each location as warehouse/location(quantity).
      const parts = location.split(/\((-?\d+(?:\.\d+)?)\)(?:、|$)/);
      if (parts.length > 2 && parts[parts.length - 1] === "") {
        const labels = [];
        const entries = [];
        for (let index = 0; index < parts.length - 1; index += 2) {
          const name = parts[index].replace(/\/原材料$/, "");
          const value = parts[index + 1];
          labels.push(`${name} ${value}`);
          entries.push(`${escapeHtml(name)} ${quantityMarkup(value, stockTone(value))}`);
        }
        stockDetail = labels.join("、");
        stockDetailMarkup = entries.join("、");
      }
    }
    const line = (label, value, tone, detail = "", detailMarkup = "") => {
      const locationText = detail ? ` <span class="material-condition-location">${detailMarkup}</span>` : "";
      return `<span class="material-condition-line${detail ? " has-location" : ""}" title="${escapeHtml(detail || value)}"><b>${label}</b> ${quantityMarkup(value, tone)}${locationText}</span>`;
    };
    const supply = (label, field) => {
      const value = quantity(field);
      return isPositive(value) ? line(label, value, "is-incoming") : "";
    };
    return `
      <div class="material-condition-cell">
        ${line("库存", stock, stockTone(stock), stockDetail, stockDetailMarkup)}
        ${supply("在途", "in_transit_qty")}
        ${supply("待入库", "pending_inbound_qty")}
      </div>
    `;
  }
  return escapeHtml(row[key] || "");
}

function requisitionRowForMaterial(code) {
  const target = String(code || "");
  return $$("#shareBatchRows tr").find((row) => row.dataset.sourceMaterialCode === target) || null;
}

function updateMaterialToggleButtons(code = "") {
  const target = String(code || "");
  $$("#shareMaterialTable [data-material-toggle]").forEach((button) => {
    if (target && button.dataset.materialToggle !== target) return;
    const added = Boolean(requisitionRowForMaterial(button.dataset.materialToggle));
    button.textContent = added ? "−" : "+";
    button.classList.toggle("is-added", added);
    button.setAttribute("aria-pressed", added ? "true" : "false");
    button.setAttribute("aria-label", added ? "取消加入请购单" : "加入请购单");
    const material = shareState.visibleMaterials.get(button.dataset.materialToggle);
    const inactive = material && !window.MaterialRequisition.materialIsSelectable(material);
    button.disabled = Boolean(inactive && !added);
    button.title = added ? "取消加入请购单" : inactive ? `${material.material_status}物料不可加入请购` : "加入请购单";
  });
}

function renderMaterials(rows, title = "物料查询", pageData = null) {
  const table = $("#shareMaterialTable");
  shareState.materialHasResult = true;
  shareState.materialResultTitle = title;
  $("#shareMaterialTitle").textContent = title;
  if (!table) return;
  shareState.visibleMaterials = new Map(rows.map((row) => [String(row.code || ""), row]));
  if (!rows.length && shareState.materialQuery?.kind === "category") {
    table.innerHTML = `<div class="empty-state">未查询到匹配的物料数据</div>`;
    return;
  }
  table.innerHTML = `
    <table class="admin-table share-material-table material-query-table share-material-workbench-table"
      data-table-key="share-material-query-workbench-v1"
      data-table-reorder-columns data-table-tools-disabled-columns="0"
      data-initial-column-widths="42,138,132,150,136,150,125,150,82,82,58,68,68">
      <thead>
        <tr>
          <th class="share-material-toggle-column">请购</th>
          ${SHARE_MATERIAL_COLUMNS.map(({ key, label }) => `<th class="share-material-col-${escapeHtml(key)}">${escapeHtml(label)}</th>`).join("")}
        </tr>
      </thead>
      <tbody>
        ${rows.map((row) => {
          const disabled = !window.MaterialRequisition.materialIsSelectable(row);
          return `
          <tr class="${materialRowClass(row)}">
            <td class="share-material-toggle-column">
              <button type="button" class="share-material-toggle" data-material-toggle="${escapeHtml(row.code || "")}" aria-pressed="false" aria-label="加入请购单" title="${disabled ? escapeHtml(row.material_status) + "物料不可加入请购" : "加入请购单"}" ${disabled ? "disabled" : ""}>+</button>
            </td>
            ${SHARE_MATERIAL_COLUMNS.map(({ key }) => `<td class="share-material-col-${escapeHtml(key)}" title="${escapeHtml(key === "material_condition" ? "" : row[key] || "")}">${shareMaterialTableCell(row, key)}</td>`).join("")}
          </tr>
        `;
        }).join("")}
      </tbody>
    </table>
  `;
  updateMaterialToggleButtons();
  if (!rows.length) table.insertAdjacentHTML("beforeend", '<div class="empty-state">未查询到匹配的物料数据</div>');
  if (shareState.materialQuery?.kind !== "category") {
    window.TableTools.attachRemote(table.querySelector("table"), {
      columns: [null, ...SHARE_MATERIAL_COLUMNS.map(({ key }) => key)], state: shareMaterialTools,
      endpoint: "/api/materials", params: shareMaterialParams, fetchJson: queryApi,
      reload: async () => { shareMaterialTools.page = 1; await reloadShareMaterialPage(); },
    });
    window.TableTools.renderPager(table, pageData,
      (page) => { shareMaterialTools.page = page; reloadShareMaterialPage(); });
  }
}

function shareMaterialTableCell(row, key) {
  if (key === "spec" && String(row.drawing_preview_url || "").trim()) {
    return `<a class="drawing-preview-link" href="${escapeHtml(row.drawing_preview_url)}" target="_blank" rel="noopener noreferrer" title="在线预览 PDF 图纸">${escapeHtml(row.spec || "")}</a>`;
  }
  if (key === "spec" || key === "brand" || key === "brand_en"
    || (key === "product_desc" && !String(row.spec || "").trim())) {
    const links = window.MaterialExternalLinks?.resolve(row, key);
    const isProduct = key === "spec" || key === "product_desc";
    const link = isProduct ? links?.product : links?.brand;
    const value = String(row[key] || "");
    if (link && value) {
      const title = isProduct ? (link.title || "打开品牌官网型号搜索") : "打开品牌官网";
      return `<a class="external-material-link" href="${escapeHtml(link.url)}" target="_blank" rel="noopener noreferrer" title="${title}">${escapeHtml(value)}</a>`;
    }
  }
  return tableCell(row, key);
}

function toggleMaterialInRequisition(code) {
  const normalizedCode = String(code || "");
  const existingRow = requisitionRowForMaterial(normalizedCode);
  if (existingRow) {
    existingRow.remove();
    ensureBatchRows();
    promoteFirstRequestDefaultRow();
    syncShareRowSelection();
    updateMaterialToggleButtons(normalizedCode);
    updateShareExportButton();
    setBatchStatus(`已取消加入物料 ${normalizedCode}。`, "info");
    return;
  }
  const material = shareState.visibleMaterials.get(normalizedCode);
  if (!material || !window.MaterialRequisition.materialIsSelectable(material)) return;
  const addedRow = addBatchRow({
    material_code: material.code || "",
    category_prefix: material.category_prefix || "",
    name: material.name || "",
    spec: material.spec || "",
    product_desc: material.product_desc || "",
    product_name: material.product_name || "",
    product_desc_en: material.product_desc_en || "",
    brand: material.brand || "",
    brand_en: material.brand_en || "",
    material_attr: material.material_attr || "外购",
    unit: material.unit || DEFAULT_MATERIAL_UNIT,
    quantity: "1",
    remark: "无",
    new_code_flag: "否",
    proxy_purchase_flag: "否",
  }, { masterBacked: true, sourceMaterialCode: normalizedCode });
  ensureBatchRows();
  syncShareRowSelection();
  updateMaterialToggleButtons(normalizedCode);
  updateShareExportButton();
  setBatchStatus(`已将物料 ${normalizedCode} 加入请购明细，请填写数量、需求时间和用途。`, "ok");
  addedRow?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function handleMaterialToggle(event) {
  const button = event.target.closest("[data-material-toggle]");
  if (!button || button.disabled) return;
  toggleMaterialInRequisition(button.dataset.materialToggle);
}

function renderError(selector, error) {
  const node = $(selector);
  if (node) node.innerHTML = `<div class="empty-state error">加载失败：${escapeHtml(error.message)}</div>`;
}

function markMaterialQueryLoaded() {
  const state = shareState.resourceLoads.materials;
  if (!state) return;
  state.loaded = true;
  state.status = "ready";
  renderShareLoadStatus();
}

function invalidateMaterialQuery() {
  clearTimeout(shareState.materialSearchTimer);
  shareState.materialController?.abort();
  shareState.materialController = null;
  return ++shareState.materialRequestId;
}

function setMaterialQueryStatus(message = "", retry = false) {
  const node = $("#shareMaterialQueryStatus");
  node.hidden = !message;
  node.innerHTML = `${escapeHtml(message)}${retry ? ' <button id="shareMaterialRetryBtn" type="button" class="icon-btn">重试查询</button>' : ""}`;
}

function materialModelWithoutNote(keyword) {
  const match = keyword?.match(/^([A-Za-z0-9][A-Za-z0-9._/+\-]{5,})\s*(?:\([^\r\n]+\)|（[^\r\n]+）)$/);
  return match && /\d/.test(match[1]) && /[\-_/+.]/.test(match[1]) ? match[1] : "";
}

async function runMaterialQuery(query) {
  const requestId = invalidateMaterialQuery();
  const controller = new AbortController();
  shareState.materialController = controller;
  shareState.materialQuery = query;
  shareState.resourceLoads.materials = { status: "loading", loaded: shareState.materialHasResult };
  const previous = shareState.materialHasResult ? `；暂保留${shareState.materialResultTitle}的结果` : "";
  setMaterialQueryStatus(`正在查询${previous}`);
  if (!shareState.materialHasResult) $("#shareMaterialTable").innerHTML = '<div class="empty-state">正在读取物料...</div>';
  renderShareLoadStatus();
  let rendering = false;
  try {
    const requestOptions = {
      signal: controller.signal, cache: "no-store", networkDelays: [250, 750, 2000],
      onRetry: (attempt) => {
        if (requestId === shareState.materialRequestId) setMaterialQueryStatus(`查询暂未完成，正在第${attempt}次重试${previous}`);
      },
    };
    const read = async (path) => {
      const data = await queryApi(path, requestOptions);
      if (!Array.isArray(query.kind === "category" ? data?.materials : data?.rows)) {
        throw new Error("物料查询返回格式异常");
      }
      return data;
    };
    let data = await read(query.path);
    let model = "";
    if (query.kind === "search" && !data.rows.length) {
      const candidate = materialModelWithoutNote(query.keyword);
      if (candidate) {
        const url = new URL(query.path, window.location.href);
        url.searchParams.set("query", candidate);
        const fallback = await read(url.pathname + url.search);
        if (fallback.rows.length) {
          data = fallback;
          model = candidate;
        }
      }
    }
    if (requestId !== shareState.materialRequestId) return;
    const category = query.kind === "category" ? data.category || {} : null;
    const title = category ? `${query.prefix} ${category.name || category.full_name || query.prefix}` : model ? `物料查询：${model}` : query.title;
    if (model) shareMaterialTools.query = model;
    rendering = true;
    renderMaterials(category ? data.materials : data.rows, title, category ? null : data);
    setMaterialQueryStatus(model ? "完整关键词无匹配，已按主体型号查询。" : "");
    markMaterialQueryLoaded();
  } catch (error) {
    if (requestId !== shareState.materialRequestId || controller.signal.aborted) return;
    const reason = rendering ? "物料结果显示异常" : error.name === "TypeError" ? "连接暂不可用"
      : error.name === "SyntaxError" ? "物料查询返回格式异常"
      : [502, 503, 504].includes(error.status) ? "物料查询服务暂未响应" : error.message;
    const state = shareState.resourceLoads.materials;
    state.status = "error";
    state.error = reason;
    setMaterialQueryStatus(`当前搜索未更新：${reason}${previous}。`, true);
    if (!shareState.materialHasResult) $("#shareMaterialTable").innerHTML = '<div class="empty-state">暂未取得物料数据，请重试查询。</div>';
  } finally {
    if (requestId === shareState.materialRequestId) {
      shareState.materialController = null;
      renderShareLoadStatus();
    }
  }
}

async function loadMaterials(query = "") {
  const keyword = query.trim();
  shareMaterialTools.query = keyword;
  shareMaterialTools.page = 1;
  shareMaterialTools.filters = new Map();
  shareMaterialTools.sort = { index: -1, direction: "" };
  const params = new URLSearchParams({ page: "1", page_size: "50", compact: "1" });
  if (keyword) params.set("query", keyword);
  return runMaterialQuery({ kind: "search", keyword, path: `/api/materials?${params}`, title: keyword ? `物料查询：${keyword}` : "物料查询" });
}

async function loadCategoryMaterials(prefix) {
  shareState.selectedPrefix = prefix;
  markSelectedCategory();
  $("#shareMaterialSearch").value = "";
  return runMaterialQuery({ kind: "category", prefix, path: `/api/categories/${encodeURIComponent(prefix)}/materials?compact=1` });
}

function batchSuggestRowTemplate(payload = {}) {
  const line = window.MaterialRequisition.normalizeLine(payload);
  const optionalTextFields = new Set(["product_desc", "brand", "product_desc_en", "brand_en"]);
  const control = (field) => {
    const label = escapeHtml(BATCH_SUGGEST_LABELS[field]);
    const value = optionalTextFields.has(field) && line[field] === "无"
      ? ""
      : field === "material_code"
      && line.new_code_flag === "是"
      && !line.material_code
      ? line.category_prefix || ""
      : line[field] || "";
    if (field === "new_code_flag" || field === "proxy_purchase_flag") {
      return `<select name="${field}" aria-label="${label}">
        <option value="否" ${value !== "是" ? "selected" : ""}>否</option>
        <option value="是" ${value === "是" ? "selected" : ""}>是</option>
      </select>`;
    }
    if (field === "quantity") {
      return `<input name="quantity" aria-label="${label}" type="number" min="0.000001" step="any" value="${escapeHtml(value)}">`;
    }
    if (field === "required_date") {
      return `<div class="share-delivery-date"><input name="required_date" aria-label="${label}" type="text" value="${escapeHtml(value)}">
        <input data-share-delivery-calendar aria-label="选择期望交期" title="选择期望交期" type="date"></div>`;
    }
    if (field === "project_code") {
      const project = findActiveProject(value || line.project_name || line.purpose);
      const code = project?.project_code || project?.source_code || value || "";
      const name = project?.project_name || project?.full_name || line.project_name || line.purpose || "";
      return `<input name="project_code" aria-label="${label}" list="shareProjectOptions" autocomplete="off" value="${escapeHtml(code)}">
        <input name="project_name" type="hidden" value="${escapeHtml(name)}">
        <input name="purpose" type="hidden" value="${escapeHtml(name)}">`;
    }
    return `<input name="${escapeHtml(field)}" aria-label="${label}" value="${escapeHtml(value)}">`;
  };
  return `<tr>
    <td class="share-requisition-action" data-excel-skip-cell><input type="checkbox" data-share-select-row aria-label="选择此行"></td>
    <td class="share-requisition-sequence" data-share-row-number data-excel-skip-cell><button type="button" class="requisition-row-handle" draggable="true" data-share-row-drag title="拖动明细行"></button></td>
    <td tabindex="-1" data-share-grid-field="material_code"><div class="batch-unified-material-selector">
      ${control("material_code")}
      <div class="batch-new-category-control" data-category-cascade></div>
    </div></td>
    ${SHARE_GRID_FIELDS.slice(3).map(field => `<td tabindex="-1" data-share-grid-field="${field}">${control(field)}</td>`).join("")}
  </tr>`;
}

function initBatchCategoryCascade(row, value = "") {
  const host = row.querySelector("[data-category-cascade]");
  if (!host) return null;
  const materialCodeInput = row.querySelector('[name="material_code"]');
  const controller = window.CategoryCascade.attach(host, {
    source: batchCategorySource,
    value,
    editable: true,
    onChange: (prefix, selectedPath = []) => {
      if (row.dataset.syncingCategory === "1") return;
      if (prefix && selectedPath.length && materialCodeInput) {
        materialCodeInput.value = prefix;
        row.dataset.masterBacked = "0";
        row.dataset.sourceMaterialCode = "";
        const newCodeFlag = row.querySelector('[name="new_code_flag"]');
        if (newCodeFlag) newCodeFlag.value = "是";
        applyRequisitionRowMode(row);
        ensureBatchRows();
        queueShareRowReview(row);
      }
      updateShareExportButton();
    },
    onError: (error) => setBatchStatus(`分类选项加载失败：${error.message}`, "error"),
  });
  host.classList.add("is-unified-selector");
  if (controller.editor) {
    controller.editor.removeAttribute("placeholder");
    controller.editor.hidden = true;
    controller.editor.tabIndex = -1;
    controller.editor.setAttribute("aria-hidden", "true");
  }
  row.batchCategoryCascade = controller;
  return controller;
}

async function refreshBatchCategoryCascades() {
  const rows = $$("#shareBatchRows tr");
  await Promise.all(rows.map((row) => {
    const value = row.querySelector('input[name="category_prefix"]')?.value || "";
    const controller = row.batchCategoryCascade || initBatchCategoryCascade(row, value);
    return controller?.setValue(value) || Promise.resolve();
  }));
}

function trailingShareDraftRows() {
  const body = $("#shareBatchRows");
  let trailing = 0;
  for (let row = body.lastElementChild; row && !shareDraftHasContent(row); row = row.previousElementSibling) trailing += 1;
  return trailing;
}

function ensureBatchRows() {
  const body = $("#shareBatchRows");
  const reserve = SHARE_DRAFT_RESERVE - shareState.removedDraftSlots;
  const missing = Math.min(reserve - trailingShareDraftRows(), SHARE_DRAFT_LIMIT + SHARE_DRAFT_RESERVE - body.rows.length);
  for (let i = 0; i < missing; i += 1) addBatchRow({}, { append: true, quiet: true });
  if (missing > 0) syncShareRowSelection();
}

function shareDraftHasContent(row) {
  const line = batchRowPayload(row);
  for (const field of REQUEST_DEFAULT_FIELDS) {
    if (row.querySelector(`[name="${field}"]`)?.dataset.requestDefaultInherited !== "1") continue;
    line[field] = "";
    if (field === "project_code") line.project_name = line.purpose = "";
  }
  const remark = row.querySelector('[name="remark"]');
  const writtenRemark = remark?.dataset.projectAutoRemark === "1" ? remark.dataset.projectRemarkBase : line.remark;
  return rowHasAnyValue(line) || line.quantity !== "1" || Boolean(writtenRemark && writtenRemark !== "无") ||
    line.new_code_flag === "是" || line.proxy_purchase_flag === "是";
}

function firstRequestDefaultValues() {
  const firstRow = $("#shareBatchRows tr");
  if (!firstRow) return {};
  return Object.fromEntries(REQUEST_DEFAULT_FIELDS.map((field) => [
    field,
    field === "project_code" ? projectInputMatch(firstRow.querySelector('[name="project_code"]')).project?.project_code || ""
      : normalizedDeliveryDate(firstRow.querySelector('[name="required_date"]')?.value) || "",
  ]));
}

function markRequestDefaultInheritance(row, payload, defaults, hadFirstRow) {
  REQUEST_DEFAULT_FIELDS.forEach((field) => {
    const input = row.querySelector(`[name="${field}"]`);
    if (!input) return;
    const explicitValue = String(payload?.[field] ?? "").trim();
    const inheritedValue = String(defaults?.[field] ?? "").trim();
    input.dataset.requestDefaultInherited = hadFirstRow && !explicitValue && Boolean(inheritedValue) ? "1" : "0";
  });
}

function propagateFirstRowRequestDefault(field) {
  if (!REQUEST_DEFAULT_FIELDS.includes(field)) return;
  const rows = $$("#shareBatchRows tr");
  const firstInput = rows[0]?.querySelector(`[name="${field}"]`);
  if (!firstInput) return;
  const defaultValue = field === "project_code" ? projectInputMatch(firstInput).project?.project_code || "" : firstInput.value;
  rows.slice(1).forEach((row) => {
    const input = row.querySelector(`[name="${field}"]`);
    if (!input) return;
    if (!input.value.trim() || input.dataset.requestDefaultInherited === "1") {
      input.value = defaultValue;
      input.dataset.requestDefaultInherited = "1";
      if (field === "project_code") syncProjectInputs(row);
    }
  });
  updateShareExportButton();
}

function handleRequestDefaultEdit(row, input) {
  const firstRow = $("#shareBatchRows tr");
  if (row === firstRow) {
    input.dataset.requestDefaultInherited = "0";
    propagateFirstRowRequestDefault(input.name);
    return;
  }
  input.dataset.requestDefaultInherited = "0";
}

function promoteFirstRequestDefaultRow() {
  const firstRow = $("#shareBatchRows tr");
  REQUEST_DEFAULT_FIELDS.forEach((field) => {
    const input = firstRow?.querySelector(`[name="${field}"]`);
    if (input) input.dataset.requestDefaultInherited = "0";
  });
}

function addBatchRow(payload = {}, options = {}) {
  const body = $("#shareBatchRows");
  const hadFirstRow = Boolean(body.querySelector("tr"));
  const defaults = hadFirstRow ? firstRequestDefaultValues() : {};
  const withDefaults = window.MaterialRequisition.applyRequestDefaults(normalizeProjectPayload(payload), defaults);
  const normalized = window.MaterialRequisition.normalizeLine(withDefaults);
  const vacant = !options.append && [...body.rows].find(row => !shareDraftHasContent(row));
  if (vacant) {
    vacant.insertAdjacentHTML("beforebegin", batchSuggestRowTemplate(normalized));
  } else body.insertAdjacentHTML("beforeend", batchSuggestRowTemplate(normalized));
  const row = vacant ? vacant.previousElementSibling : body.lastElementChild;
  if (vacant) vacant.remove();
  window.TableTools.restoreRowColumnOrder(row);
  row.shareDraftId = shareState.nextDraftId++;
  const masterBacked = options.masterBacked ?? normalized._master_backed === true;
  row.dataset.masterBacked = masterBacked ? "1" : "0";
  row.dataset.materialStatus = masterBacked ? normalized.material_status || "" : "";
  row.dataset.sourceMaterialCode = options.sourceMaterialCode || (masterBacked ? normalized.material_code : "");
  initBatchCategoryCascade(row, normalized.category_prefix || "");
  bindBatchInputs(row);
  window.MaterialTranslation.bindScope(row, { auto: false });
  syncProjectInputs(row);
  markRequestDefaultInheritance(row, payload, defaults, hadFirstRow);
  applyRequisitionRowMode(row);
  if (!options.quiet) updateShareExportButton();
  return row;
}

async function lookupMaterialMasterLines(items = []) {
  const candidates = [...new Set(
    items.map((item) => window.MaterialRequisition.materialLookupCandidate(item)).filter(Boolean),
  )];
  if (!candidates.length) return items.map((item) => ({ ...item, _master_backed: false }));
  const result = await api("/api/materials/lookup", {
    method: "POST",
    body: JSON.stringify({ codes: candidates }),
  });
  return window.MaterialRequisition.reconcileMaterialMasters(items, result.items || []);
}

function writeResolvedMaterialRow(row, payload, { quiet = false } = {}) {
  const line = window.MaterialRequisition.normalizeLine(payload);
  [
    "material_code", "category_prefix", "name", "spec", "product_desc", "product_name",
    "product_desc_en", "brand", "brand_en", "material_attr", "unit", "new_code_flag",
  ].forEach((field) => {
    const input = row.querySelector(`[name="${field}"]`);
    if (input) input.value = ["product_desc", "product_desc_en", "brand", "brand_en"].includes(field) && line[field] === "无"
      ? "" : line[field] || "";
  });
  row.dataset.masterBacked = payload._master_backed ? "1" : "0";
  row.dataset.materialStatus = payload._master_backed ? line.material_status || "" : "";
  row.dataset.sourceMaterialCode = payload._master_backed ? line.material_code : "";
  row.batchCategoryCascade?.setValue(line.category_prefix || "").catch(() => {});
  applyRequisitionRowMode(row);
  if (!quiet) {
    updateMaterialToggleButtons();
    updateShareExportButton();
  }
}

async function resolveExistingMaterialRow(row, { silent = false } = {}) {
  if (!row || row.querySelector('[name="new_code_flag"]')?.value === "是") return false;
  const codeInput = row.querySelector('[name="material_code"]');
  const code = window.MaterialRequisition.normalizeMaterialCode(codeInput?.value || "");
  if (codeInput) codeInput.value = code;
  if (!code) {
    row.dataset.masterBacked = "0";
    row.dataset.sourceMaterialCode = "";
    applyRequisitionRowMode(row);
    return false;
  }
  const token = String(Number(row.dataset.materialLookupToken || 0) + 1);
  row.dataset.materialLookupToken = token;
  const [resolved] = await lookupMaterialMasterLines([{ ...batchRowPayload(row), material_code: code }]);
  if (!row.isConnected || row.dataset.materialLookupToken !== token ||
      window.MaterialRequisition.normalizeMaterialCode(codeInput.value) !== code ||
      row.querySelector('[name="new_code_flag"]').value === "是") return false;
  if (resolved?._master_backed) {
    writeResolvedMaterialRow(row, resolved);
    if (!window.MaterialRequisition.materialIsSelectable(resolved)) {
      if (!silent) setBatchStatus(`物料 ${resolved.material_code} 状态为${resolved.material_status}，不可用于请购。`, "error");
      return false;
    }
    if (!silent) setBatchStatus(`已从后台物料数据库识别 ${resolved.material_code}，名称、型号等已自动带出。`, "ok");
    return true;
  }
  if (resolved?._auto_new_code) {
    writeResolvedMaterialRow(row, resolved);
    queueShareRowReview(row);
    if (!silent) setBatchStatus(`后台物料数据库未找到 ${code}，已转为新增物料。`, "warning");
    return false;
  }
  row.dataset.masterBacked = "0";
  row.dataset.sourceMaterialCode = "";
  applyRequisitionRowMode(row);
  if (!silent) setBatchStatus(`后台物料数据库未找到 ${code}；如需新编码，请把“新增编码”改为“是”并选择或输入分类。`, "warning");
  return false;
}

async function resolveMaterialRowBySpec(row, { silent = false, allowAutoNew = true } = {}) {
  if (!row || row.querySelector('[name="new_code_flag"]')?.value === "是" || row.dataset.masterBacked === "1") {
    return false;
  }
  const spec = String(row.querySelector('[name="spec"]')?.value || "").trim();
  if (!spec) return false;
  const token = String(Number(row.dataset.specLookupToken || 0) + 1);
  row.dataset.specLookupToken = token;
  const result = await api("/api/materials/lookup-by-spec", {
    method: "POST",
    body: JSON.stringify({ spec }),
  });
  if (!row.isConnected || row.dataset.specLookupToken !== token ||
      row.querySelector('[name="spec"]').value.trim() !== spec ||
      row.querySelector('[name="new_code_flag"]').value === "是" || row.dataset.masterBacked === "1") return false;
  const matches = result.items || [];
  if (matches.length === 1) {
    const material = matches[0];
    writeResolvedMaterialRow(row, {
      ...batchRowPayload(row),
      ...material,
      material_code: material.code,
      new_code_flag: "否",
      _master_backed: true,
    });
    if (!silent) setBatchStatus(`规格型号 ${spec} 已匹配现有物料 ${material.code}，基础信息已从数据库带出。`, "ok");
    return true;
  }
  if (matches.length > 1) {
    if (!silent) setBatchStatus(`规格型号 ${spec} 匹配到 ${matches.length} 条现有物料，请进一步确认物料代码。`, "warning");
    return false;
  }
  if (!allowAutoNew) return false;
  const newFlag = row.querySelector('[name="new_code_flag"]');
  if (newFlag) newFlag.value = "是";
  row.dataset.masterBacked = "0";
  row.dataset.sourceMaterialCode = "";
  applyRequisitionRowMode(row);
  queueShareRowReview(row);
  updateShareExportButton();
  if (!silent) setBatchStatus(`规格型号 ${spec} 未匹配，已转为新增物料。`, "warning");
  return false;
}

function syncManualCategoryInput(row, { syncCascade = false } = {}) {
  if (!row || row.querySelector('[name="new_code_flag"]')?.value !== "是") return "";
  const materialCodeInput = row.querySelector('[name="material_code"]');
  const categoryInput = row.querySelector('input[name="category_prefix"]');
  const manualValue = materialCodeInput?.value.trim() || "";
  const prefix = manualValue
    ? window.MaterialRequisition.suggestionCategoryPrefix({
        material_code: manualValue,
        category_prefix: categoryInput?.value || "",
        new_code_flag: "是",
      })
    : "";
  if (categoryInput) categoryInput.value = prefix;
  if (syncCascade && prefix) {
    row.dataset.syncingCategory = "1";
    Promise.resolve(row.batchCategoryCascade?.setValue(prefix))
      .catch(() => {})
      .finally(() => delete row.dataset.syncingCategory);
  }
  return prefix;
}

function bindBatchInputs(scope = document) {
  scope.querySelectorAll('input[name]:not([type="hidden"]), select[name]').forEach((input) => {
    if (input.dataset.boundSuggest) return;
    input.dataset.boundSuggest = "1";
    const handleChange = (event) => {
      clearDemandValidationField(input);
      const row = input.closest("tr");
      if (!row) return;
      if (input.name === "required_date") {
        input.removeAttribute("title");
        input.dataset.requestDefaultInherited = "0";
        if (event.type !== "change") return;
        const normalized = normalizedDeliveryDate(input.value);
        if (normalized === null) {
          input.setAttribute("aria-invalid", "true");
          input.title = INVALID_DELIVERY_DATE;
          return;
        }
        input.value = normalized;
      }
      if (input.name === "project_code") {
        if (event.type !== "change") return;
        input.dataset.requestDefaultInherited = "0";
        const error = syncProjectInputs(row);
        if (error) {
          setBatchStatus(error, "error", { force: true, source: "project" });
          updateShareExportButton();
          return;
        }
        if ($("#shareBatchStatus").dataset.kind === "project") setBatchStatus("", "info", { force: true });
      }
      if (input.name === "remark") {
        const { project } = projectInputMatch(row.querySelector('[name="project_code"]'));
        if (event.type === "input") rememberProjectRemarkBase(row, project);
        if (event.type === "change") syncProjectRemark(row, project, { fromUser: true });
      }
      if (input.name === "required_date" || input.name === "project_code") {
        handleRequestDefaultEdit(row, input);
      }
      if (input.name === "new_code_flag") {
        applyRequisitionRowMode(row);
        if (input.value === "是") syncManualCategoryInput(row, { syncCascade: true });
      }
      if (event.type === "change") ensureBatchRows();
      if (input.name === "material_code" && row.querySelector('[name="new_code_flag"]')?.value === "是") {
        syncManualCategoryInput(row, { syncCascade: event.type === "change" });
      }
      if (input.name === "material_code" && row.querySelector('[name="new_code_flag"]')?.value !== "是") {
        clearTimeout(row.materialLookupTimer);
        row.dataset.masterBacked = "0";
        row.dataset.sourceMaterialCode = "";
        applyRequisitionRowMode(row);
        if (event.type === "input") {
          row.materialLookupTimer = setTimeout(() => {
            resolveExistingMaterialRow(row, { silent: true }).catch((error) => {
              setBatchStatus(`物料代码核对失败：${error.message}`, "error");
            });
          }, 350);
        } else {
          resolveExistingMaterialRow(row).catch((error) => {
            setBatchStatus(`物料代码核对失败：${error.message}`, "error");
          });
        }
        updateShareExportButton();
        return;
      }
      if (input.name === "spec" && row.querySelector('[name="new_code_flag"]')?.value !== "是" && row.dataset.masterBacked !== "1") {
        clearTimeout(row.specLookupTimer);
        if (event.type === "input") {
          row.specLookupTimer = setTimeout(() => {
            resolveMaterialRowBySpec(row, { silent: true, allowAutoNew: false }).catch((error) => {
              setBatchStatus(`规格型号核对失败：${error.message}`, "error");
            });
          }, 350);
        } else {
          resolveMaterialRowBySpec(row).catch((error) => {
            setBatchStatus(`规格型号核对失败：${error.message}`, "error");
          });
        }
        updateShareExportButton();
        return;
      }
      if (!event.isComposing && ["new_code_flag", "spec", "name", "product_desc", "brand",
        "product_name", "product_desc_en", "brand_en"].includes(input.name)) queueShareRowReview(row);
      updateShareExportButton();
    };
    input.addEventListener("input", handleChange);
    input.addEventListener("change", handleChange);
  });
}

function applyRequisitionRowMode(row) {
  const isNew = row.querySelector('[name="new_code_flag"]')?.value === "是";
  row.classList.toggle("is-new-material", isNew);
  row.classList.toggle("is-existing-material", !isNew);
  const inactive = !isNew && row.dataset.masterBacked === "1"
    && !window.MaterialRequisition.materialIsSelectable({ material_status: row.dataset.materialStatus });
  const codeInput = row.querySelector('[name="material_code"]');
  if (codeInput) {
    codeInput.readOnly = false;
    codeInput.setAttribute("aria-invalid", inactive ? "true" : "false");
    codeInput.title = inactive ? `该物料状态为${row.dataset.materialStatus}，不可用于请购` : "";
  }
  if (inactive) {
    setBatchStatus(`物料 ${codeInput?.value || ""} 状态为${row.dataset.materialStatus}，不可用于请购。`, "error");
  }
  ["name", "spec", "product_desc", "product_name", "product_desc_en", "brand", "brand_en", "material_attr", "unit"].forEach((field) => {
    const input = row.querySelector(`[name="${field}"]`);
    if (input) {
      input.readOnly = !isNew;
      if (field === "spec") input.readOnly = !isNew && row.dataset.masterBacked === "1";
    }
  });
}

function syncShareRowNumbers(rows, start = 0, end = rows.length - 1) {
  for (let index = start; index <= end; index += 1) {
    const handle = rows[index].querySelector("[data-share-row-drag]");
    const number = String(index + 1);
    if (handle.textContent !== number) {
      handle.textContent = number;
      handle.setAttribute("aria-label", `移动明细第 ${number} 行`);
    }
  }
}

function syncShareRowSelection() {
  const boxes = $$("#shareBatchRows [data-share-select-row]");
  syncShareRowNumbers($("#shareBatchRows").rows);
  window.TableTools.refreshColumnDrag($("[data-share-grid]"));
  const selected = boxes.filter(box => box.checked).length;
  const all = $("#shareSelectAllRows");
  all.checked = boxes.length > 0 && selected === boxes.length;
  all.indeterminate = selected > 0 && selected < boxes.length;
  all.disabled = !boxes.length;
  $("#shareDeleteRowsBtn").disabled = selected === 0;
}

function moveShareDraft(from, to) {
  const body = from.parentElement;
  if (!to || to === from || to.parentElement !== body) return;
  const start = from.sectionRowIndex;
  const end = to.sectionRowIndex;
  window.TableTools.clearSelection();
  shareState.lastSelectedRow = null;
  body.insertBefore(from, start < end ? to.nextElementSibling : to);
  syncShareRowNumbers(body.rows, Math.min(start, end), Math.max(start, end));
  scheduleShareSpecCheck();
}

function clearShareGridCells(event) {
  if (shareState.pasteInFlight || $("#shareSubmitDemandBtn").dataset.submitting === "1") {
    setBatchStatus("正在处理请购明细，请稍后再清空。", "info", { force: true });
    return;
  }
  const changed = new Map();
  let count = 0;
  for (const cell of event.detail) {
    const field = cell.dataset.shareGridField;
    const control = field && cell.querySelector(`[name="${field}"]`);
    if (!control || control.readOnly || control.disabled) continue;
    const empty = ["new_code_flag", "proxy_purchase_flag"].includes(field) ? "否" : "";
    if (control.value === empty) continue;
    control.value = empty;
    clearDemandValidationField(control);
    control.removeAttribute("title");
    if (REQUEST_DEFAULT_FIELDS.includes(field)) control.dataset.requestDefaultInherited = "0";
    const row = cell.parentElement;
    if (!changed.has(row)) changed.set(row, new Set());
    changed.get(row).add(field);
    count += 1;
  }
  if (!count) return;

  for (const [row, fields] of changed) {
    if (fields.has("material_code")) {
      clearTimeout(row.materialLookupTimer);
      clearTimeout(row.specLookupTimer);
      const wasMatched = row.dataset.masterBacked === "1";
      if (wasMatched) {
        const flag = row.querySelector('[name="new_code_flag"]').value;
        writeResolvedMaterialRow(row, { new_code_flag: flag }, { quiet: true });
      } else {
        row.querySelector('[name="category_prefix"]').value = "";
        row.batchCategoryCascade?.setValue("").catch(() => {});
      }
    }
    if (fields.has("spec")) clearTimeout(row.specLookupTimer);
    if (fields.has("remark")) rememberProjectRemarkBase(row, projectInputMatch(row.querySelector('[name="project_code"]')).project);
    if (fields.has("project_code") || fields.has("remark")) syncProjectInputs(row);
    if (fields.has("material_code") || fields.has("new_code_flag")) applyRequisitionRowMode(row);
    for (const { target } of window.MaterialTranslation.FIELD_PAIRS) {
      if (fields.has(target)) {
        const input = row.querySelector(`[name="${target}"]`);
        delete input.dataset.translationMode;
        delete input.dataset.translationSource;
        input.classList.remove("auto-translated");
      }
    }
  }
  ensureBatchRows();
  updateMaterialToggleButtons();
  updateShareExportButton();
  scheduleShareSpecCheck();
  setBatchStatus(`已清空 ${count} 个单元格。`, "ok", { force: true });
}

function deleteSelectedShareRows() {
  if (shareState.pasteInFlight) return;
  const body = $("#shareBatchRows");
  const rows = [...body.querySelectorAll("[data-share-select-row]:checked")].map(box => box.closest("tr"));
  if (!rows.length) return;
  const trailing = trailingShareDraftRows();
  const firstTrailing = body.rows.length - trailing;
  const removed = rows.filter(row => row.sectionRowIndex >= firstTrailing).length;
  if (removed) shareState.removedDraftSlots = Math.max(shareState.removedDraftSlots, SHARE_DRAFT_RESERVE - trailing + removed);
  window.TableTools?.clearSelection();
  shareState.lastSelectedRow = null;
  rows.forEach(row => row.remove());
  ensureBatchRows();
  promoteFirstRequestDefaultRow();
  syncShareRowSelection();
  updateMaterialToggleButtons();
  updateShareExportButton();
  scheduleShareSpecCheck();
  setBatchStatus(`已删除 ${rows.length} 行。`, "info");
}

function batchRowPayload(row) {
  const payload = {};
  row.querySelectorAll("input[name], select[name], textarea[name]").forEach((input) => {
    payload[input.name] = input.value;
  });
  if (payload.required_date) payload.required_date = normalizedDeliveryDate(payload.required_date) ?? payload.required_date;
  const { project } = projectInputMatch(row.querySelector('[name="project_code"]'));
  if (project) payload.project_code = project.project_code;
  const normalized = window.MaterialRequisition.normalizeLine(payload);
  ["product_desc", "brand", "product_desc_en", "brand_en"].forEach((field) => {
    if (normalized[field] === "无") normalized[field] = "";
  });
  return {
    ...normalized,
    category_prefix: window.MaterialRequisition.suggestionCategoryPrefix(normalized),
    material_status: row.dataset.masterBacked === "1" ? row.dataset.materialStatus || "使用中" : "使用中",
    _master_backed: row.dataset.masterBacked === "1",
  };
}

const NEW_MATERIAL_INPUT_FIELDS = [
  "material_code", "category_prefix", "name", "spec", "product_desc", "product_name",
  "product_desc_en", "brand", "brand_en", "material_attr", "unit",
];

function trimNewMaterialInputFields(rows = $$("#shareBatchRows tr")) {
  rows.forEach((row) => {
    if (row.querySelector('[name="new_code_flag"]')?.value !== "是") return;
    NEW_MATERIAL_INPUT_FIELDS.forEach((field) => {
      const input = row.querySelector(`[name="${field}"]`);
      if (!input) return;
      const cleaned = window.MaterialRequisition.trimBoundaryText(input.value);
      if (input.value !== cleaned) input.value = cleaned;
    });
  });
}

function rowHasAnyValue(payload) {
  return window.MaterialRequisition.hasLineContent(payload);
}

function setBatchStatus(message, kind = "info", options = {}) {
  if (!options.force && shareState.batchStatusLockUntil > Date.now() && kind !== "error") return;
  const className = kind === "error" ? "error" : kind === "ok" ? "ok" : kind === "warning" ? "warning" : "muted-text";
  $("#shareBatchStatus").hidden = !message;
  $("#shareBatchStatus").dataset.kind = options.source || "";
  $("#shareBatchStatus").innerHTML = `<span class="${className}">${escapeHtml(message)}</span>`;
}

function refreshBatchSpecConflicts() {
  const rows = $$("#shareBatchRows tr");
  const payloads = rows.map(batchRowPayload);
  const groups = window.MaterialRequisition.findDuplicateNewSpecs(payloads);
  const byRow = new Map();
  groups.forEach(group => group.rows.forEach(number => byRow.set(rows[number - 1], group.message)));
  rows.forEach((row, index) => {
    const payload = payloads[index];
    if (row.masterSpecConflict?.spec !== payload.spec || payload.new_code_flag !== "是") delete row.masterSpecConflict;
    if (row.masterSpecConflict) {
      const prior = byRow.get(row);
      byRow.set(row, [prior, row.masterSpecConflict.message].filter(Boolean).join("；"));
    }
    const message = byRow.get(row) || "";
    const control = row.querySelector('[name="spec"]');
    if (message) {
      row.dataset.batchSpecConflict = message;
      control.setAttribute("aria-invalid", "true");
      control.title = message;
    } else if (row.dataset.batchSpecConflict) {
      delete row.dataset.batchSpecConflict;
      clearDemandValidationField(control);
      control.removeAttribute("title");
    }
  });
  return { groups, byRow };
}

function scheduleShareSpecCheck() {
  clearTimeout(shareState.specCheckTimer);
  shareState.specCheckTimer = setTimeout(checkShareNewSpecs, 450);
}

async function checkShareNewSpecs() {
  const entries = $$("#shareBatchRows tr").flatMap((row, index) => {
    const line = batchRowPayload(row);
    return line.new_code_flag === "是" && line.spec ? [{ row, index, spec: line.spec }] : [];
  });
  const local = refreshBatchSpecConflicts();
  const key = JSON.stringify(entries.map(({ row, index, spec }) => [row.shareDraftId, index, spec]));
  if (key === shareState.specCheckKey) return;
  shareState.specCheckKey = key;
  const version = ++shareState.specCheckVersion;
  if (!entries.length) {
    if ($("#shareBatchStatus").dataset.kind === "spec") setBatchStatus("");
    return;
  }
  try {
    const result = await api("/api/public/demand-spec-check", {
      method: "POST", body: JSON.stringify({ specs: entries.map(entry => entry.spec) }),
    });
    if (version !== shareState.specCheckVersion) return;
    const currentRows = $$("#shareBatchRows tr");
    if (entries.some(({ row, index, spec }) => currentRows[index] !== row ||
        batchRowPayload(row).spec !== spec || batchRowPayload(row).new_code_flag !== "是")) {
      return;
    }
    for (const { row } of entries) delete row.masterSpecConflict;
    for (const conflict of result.existing) {
      const entry = entries[conflict.row - 1];
      entry.row.masterSpecConflict = { spec: entry.spec,
        message: `第 ${entry.index + 1} 行规格型号已存在：${conflict.codes.join("、")}` };
    }
    const { byRow } = refreshBatchSpecConflicts();
    updateShareExportButton();
    if (byRow.size) {
      setBatchStatus([...new Set(byRow.values())].join("；"), "error", { force: true, source: "spec" });
    } else if ($("#shareBatchStatus").dataset.kind === "spec") setBatchStatus("", "info", { force: true });
  } catch (error) {
    if (version !== shareState.specCheckVersion) return;
    shareState.specCheckKey = "";
    setBatchStatus([...local.groups.map(group => group.message), `物料库查重失败：${error.message}`].join("；"),
      "error", { force: true, source: "spec" });
  }
}

function queueShareRowReview(row) {
  scheduleShareSpecCheck();
  if (row.querySelector('[name="new_code_flag"]').value !== "是") return;
  shareState.translationRows.add(row);
  clearTimeout(shareState.translationTimer);
  shareState.translationTimer = setTimeout(flushShareTranslations, 500);
}

async function flushShareTranslations() {
  clearTimeout(shareState.translationTimer);
  if (shareState.translationFlight) await shareState.translationFlight;
  const rows = [...shareState.translationRows].filter(row =>
    row.isConnected && row.querySelector('[name="new_code_flag"]').value === "是");
  shareState.translationRows.clear();
  if (!rows.length) return;
  let unavailable = false;
  const flight = window.MaterialTranslation.translateScopes(rows, {
    api,
    shouldApply: row => row.isConnected && row.querySelector('[name="new_code_flag"]').value === "是",
    onTranslated: (_row, _result, fields) => { unavailable ||= fields.length > 0; },
  }).catch(() => { unavailable = true; });
  shareState.translationFlight = flight;
  await flight;
  if (shareState.translationFlight === flight) shareState.translationFlight = null;
  if (unavailable && $("#shareBatchStatus").dataset.kind !== "spec") {
    setBatchStatus("部分英文未能自动翻译，可手动填写。", "warning");
  }
  updateShareExportButton();
}

function collectPurchaseRequest() {
  const rows = $$("#shareBatchRows tr").filter(shareDraftHasContent);
  const { byRow } = refreshBatchSpecConflicts();
  const applicantName = String($("#shareApplicantName")?.value || "").trim();
  const items = [];
  const errors = [];
  const errorRows = [];
  const warnings = [];
  const warningRows = [];
  rows.forEach((row, index) => {
    const payload = batchRowPayload(row);
    const issue = shareRequestCellIssue(row);
    const conflict = byRow.get(row) || issue?.message;
    if (conflict) {
      errors.push(conflict);
      errorRows.push({ row, index, error: conflict });
      return;
    }
    const result = window.MaterialRequisition.toExportItem(
      payload,
      null,
      { allowIncomplete: true, manualNewCode: true },
    );
    if (result.item) {
      items.push({
        ...result.item,
        requester: applicantName || result.item.requester || "",
        remark: shareUrgentRemark(result.item.remark),
      });
      const rowWarnings = Array.isArray(result.warnings) ? result.warnings : [];
      if (rowWarnings.length) {
        warnings.push(...rowWarnings.map((warning) => `第 ${index + 1} 行：${warning}`));
        warningRows.push({ row, index, warnings: rowWarnings });
      }
    } else {
      errors.push(`第 ${index + 1} 行：${result.error}`);
      errorRows.push({ row, index, error: result.error });
    }
  });
  return { rows, items, errors, errorRows, warnings, warningRows };
}

function updateShareExportButton() {
  const button = $("#shareExportSuggestBtn");
  if (!button) return;
  const purchase = collectPurchaseRequest();
  const activeCount = purchase.rows.length;
  const count = purchase.items.length;
  const errorRowSet = new Set(purchase.errorRows.map(({ row }) => row));
  const warningRowSet = new Set(purchase.warningRows.map(({ row }) => row));
  purchase.rows.forEach((row) => {
    row.classList.toggle("has-export-warning", warningRowSet.has(row) && !errorRowSet.has(row));
    if (warningRowSet.has(row) && !errorRowSet.has(row)) {
      const warning = purchase.warningRows.find((item) => item.row === row);
      row.title = `导出前需确认：${warning?.warnings.join("；") || "信息不完整"}`;
    } else if (!errorRowSet.has(row)) {
      row.classList.remove("has-export-error");
      delete row.dataset.exportError;
      row.removeAttribute("title");
    }
  });
  button.disabled = button.dataset.exporting === "1";
  button.classList.toggle("has-validation-errors", purchase.errors.length > 0);
  button.classList.toggle("has-validation-warnings", !purchase.errors.length && purchase.warnings.length > 0);
  button.textContent = !activeCount
    ? "导出请购单"
    : purchase.errors.length
      ? `导出请购单（无法导出 ${purchase.errorRows.length}）`
      : purchase.warnings.length
        ? `导出请购单（需确认 ${purchase.warningRows.length}）`
        : `导出请购单（可导出 ${count}）`;
  button.title = purchase.errors.length
    ? purchase.errors.join("；")
    : purchase.warnings.length
      ? purchase.warnings.join("；")
      : count ? `按采购申请模板导出当前 ${count} 条请购明细` : "请先填写请购明细";
}

function updatePurchaseTemplateLink(info = {}) {
  const link = $("#sharePurchaseTemplateLink");
  if (!link) return;
  const endpoint = "/api/suggest/materials/purchase-request-template";
  const version = String(info.version || "").trim();
  link.href = version
    ? `/api/suggest/materials/purchase-request-template?v=${encodeURIComponent(version)}`
    : endpoint;
  link.dataset.sourceFilename = info.filename || "";
  link.classList.toggle("is-unavailable", !info.available);
  link.title = info.available
    ? `当前文件：${info.filename}；更新时间：${info.modified_at || "未知"}`
    : `未找到桌面数据库文件夹中的物料采购申请模板：${info.filename || ""}`;
}

async function exportSuggestedPurchaseRequest() {
  if (shareState.pasteInFlight) {
    setBatchStatus("正在匹配粘贴物料，请稍后导出。", "info");
    return;
  }
  trimNewMaterialInputFields();
  const purchase = collectPurchaseRequest();
  const items = purchase.items;
  if (!purchase.rows.length) {
    setBatchStatus("请先填写至少一条请购明细。", "warning");
    return;
  }
  if (purchase.errors.length) {
    purchase.errorRows.forEach(({ row, index, error }) => {
      row.classList.add("has-export-error");
      row.dataset.exportError = error;
      row.title = `第 ${index + 1} 行无法导出：${error}`;
    });
    shareState.batchStatusLockUntil = Date.now() + 5000;
    setBatchStatus(`无法导出，请先处理：${purchase.errors.join("；")}`, "error", { force: true });
    purchase.errorRows[0]?.row.scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  if (purchase.warnings.length) {
    const visibleWarnings = purchase.warnings.slice(0, 12);
    const moreText = purchase.warnings.length > visibleWarnings.length
      ? `\n另有 ${purchase.warnings.length - visibleWarnings.length} 项未完整信息。`
      : "";
    const confirmed = window.confirm(
      `以下信息不完整：\n${visibleWarnings.join("\n")}${moreText}\n\n确认仍然导出请购单？`,
    );
    if (!confirmed) {
      setBatchStatus("已取消导出，请补充信息后重试，或再次点击导出并确认。", "warning");
      return;
    }
  }
  shareState.batchStatusLockUntil = 0;
  purchase.rows.forEach((row) => {
    row.classList.remove("has-export-error");
    delete row.dataset.exportError;
    row.removeAttribute("title");
  });
  const button = $("#shareExportSuggestBtn");
  button.dataset.exporting = "1";
  button.disabled = true;
  button.textContent = "正在生成请购单...";
  try {
    const response = await fetch("/api/suggest/materials/export-purchase-template", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items, allow_incomplete: purchase.warnings.length > 0 }),
    });
    if (!response.ok) {
      const contentType = response.headers.get("content-type") || "";
      const body = contentType.includes("application/json") ? await response.json() : await response.text();
      throw new Error(apiErrorMessage(body));
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    const disposition = response.headers.get("content-disposition") || "";
    const encodedFilename = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1] || "";
    let downloadFilename = "请购单.xlsx";
    if (encodedFilename) {
      try {
        downloadFilename = decodeURIComponent(encodedFilename);
      } catch {
        downloadFilename = "请购单.xlsx";
      }
    }
    link.download = downloadFilename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    const confirmationText = purchase.warnings.length ? "（已确认信息不完整）" : "";
    setBatchStatus(`已按采购申请模板导出 ${items.length} 条请购明细${confirmationText}。`, "ok");
  } catch (error) {
    setBatchStatus(`请购单导出失败：${error.message}`, "error");
  } finally {
    delete button.dataset.exporting;
    updateShareExportButton();
  }
}

async function pasteShareGrid(event) {
  const cell = window.TableTools?.pasteCell(event) || event.target.closest("td");
  const text = event.clipboardData?.getData("text/plain");
  if (!cell?.dataset.shareGridField || !text) return;
  event.preventDefault();
  if (shareState.pasteInFlight) return;
  shareState.pasteInFlight = true;
  try {
    if (text.length > 2000000) throw new Error("粘贴内容过长");
    const parser = window.MaterialSuggestPaste;
    const rows = [...$("#shareBatchRows").rows];
    const start = rows.indexOf(cell.parentElement);
    const fields = Array.from(cell.parentElement.cells).slice(cell.cellIndex).map(cell => cell.dataset.shareGridField);
    const withHeader = parser.hasPurchaseHeader(text);
    const sourceMatrix = withHeader ? null : parser.parseGrid(text);
    const matrix = sourceMatrix && (window.TableTools?.expandPaste?.(event, sourceMatrix) ?? sourceMatrix);
    const isRange = matrix !== sourceMatrix;
    const data = withHeader ? parser.parsePurchase(text).items : matrix.map(cells => {
      if (cells.slice(fields.length).some(value => value.trim())) throw new Error("粘贴超出表格列数");
      return Object.fromEntries(cells.slice(0, fields.length).map((value, index) => {
        const field = fields[index];
        return [field, parser.normalizePurchaseField(field, value)];
      }));
    });
    if (!data.length) throw new Error("没有可粘贴的明细");
    if (start + data.length > SHARE_DRAFT_LIMIT) throw new Error("每单最多录入 200 行物料");

    const changes = data.flatMap((input, offset) => {
      if (!Object.values(input).some(value => value.trim())) return [];
      const row = rows[start + offset];
      const original = row ? batchRowPayload(row) : {};
      const source = normalizeProjectPayload(input);
      const changesCode = Object.hasOwn(source, "material_code");
      const effectiveCode = source.material_code ?? original.material_code;
      const isNew = Object.hasOwn(source, "new_code_flag")
        ? window.MaterialRequisition.normalizeFlag(source.new_code_flag) === "是"
        : original.new_code_flag === "是" || (!effectiveCode && Boolean(source.name || source.spec));
      const sameMaster = row?.dataset.masterBacked === "1" && !isNew && effectiveCode === original.material_code;
      const merged = { ...original, ...source, new_code_flag: isNew ? "是" : "否" };
      if (sameMaster) {
        if (isRange && NEW_MATERIAL_INPUT_FIELDS.some(field => Object.hasOwn(source, field))) {
          throw new Error("选区包含只读的物料基础信息，未粘贴");
        }
        for (const field of NEW_MATERIAL_INPUT_FIELDS) merged[field] = original[field];
      }
      const projectError = window.MaterialRequisition.matchProject(shareState.projects, source.project_code).error;
      if (projectError) throw new Error(`第 ${start + offset + 1} 行：${projectError}`);
      return [{ row, offset, source, merged, lookup: !isNew && Boolean(effectiveCode) &&
        (!sameMaster || changesCode) }];
    });
    if (!changes.length) return;
    const lookup = changes.filter(change => change.lookup);
    const resolved = lookup.length ? await lookupMaterialMasterLines(lookup.map(change => change.merged)) : [];
    if (changes.some(({row, offset}) => row && $("#shareBatchRows").rows[start + offset] !== row)) {
      throw new Error("明细位置已变化，请重新粘贴");
    }
    lookup.forEach((change, index) => { change.merged = resolved[index]; });
    const body = $("#shareBatchRows");
    while (body.rows.length < start + data.length) addBatchRow({}, { append: true, quiet: true });
    for (const { offset, source, merged } of changes) {
      const row = body.rows[start + offset];
      clearTimeout(row.materialLookupTimer);
      clearTimeout(row.specLookupTimer);
      row.dataset.materialLookupToken = String(Number(row.dataset.materialLookupToken || 0) + 1);
      row.dataset.specLookupToken = String(Number(row.dataset.specLookupToken || 0) + 1);
      writeResolvedMaterialRow(row, merged, { quiet: true });
      for (const field of ["quantity", "required_date", "remark", "proxy_purchase_flag", "project_code"]) {
        const control = row.querySelector(`[name="${field}"]`);
        if (!Object.hasOwn(source, field) && !(field === "project_code" && merged.project_code)) continue;
        control.value = field === "proxy_purchase_flag"
          ? window.MaterialRequisition.normalizeFlag(merged[field]) : merged[field] || "";
        if (REQUEST_DEFAULT_FIELDS.includes(field)) control.dataset.requestDefaultInherited = "0";
        if (field === "required_date") {
          clearDemandValidationField(control);
          control.removeAttribute("title");
          if (normalizedDeliveryDate(control.value) === null) {
            control.setAttribute("aria-invalid", "true");
            control.title = INVALID_DELIVERY_DATE;
          }
        }
      }
      syncProjectInputs(row);
      if (Object.hasOwn(source, "remark")) rememberProjectRemarkBase(row, findActiveProject(merged.project_code));
      for (const { target } of window.MaterialTranslation.FIELD_PAIRS) {
        if (Object.hasOwn(source, target)) row.querySelector(`[name="${target}"]`).dispatchEvent(new Event("input"));
      }
      queueShareRowReview(row);
    }
    for (const field of REQUEST_DEFAULT_FIELDS) {
      if (!isRange && start === 0 && changes.some(({offset, source}) => offset === 0 && Object.hasOwn(source, field))) {
        propagateFirstRowRequestDefault(field);
      }
    }
    if (withHeader && !$("#shareApplicantName").value.trim()) {
      const requesters = new Set(data.map(line => line.requester).filter(Boolean));
      if (requesters.size === 1) $("#shareApplicantName").value = [...requesters][0];
    }
    ensureBatchRows();
    syncShareRowSelection();
    updateMaterialToggleButtons();
    updateShareExportButton();
    const conflicts = refreshBatchSpecConflicts();
    if (conflicts.byRow.size) setBatchStatus([...new Set(conflicts.byRow.values())].join("；"), "error", { force: true, source: "spec" });
    else setBatchStatus(`已粘贴 ${changes.length} 行请购明细。`, "ok", { force: true });
  } catch (error) {
    setBatchStatus(`粘贴失败：${error.message}`, "error", { force: true });
  } finally {
    shareState.pasteInFlight = false;
  }
}

async function handleTreeClick(event) {
  const item = event.target.closest("[data-tree-select]");
  const prefix = item?.dataset.treeSelect || "";
  if (prefix && !item.disabled) {
    const selectionRequestId = invalidateMaterialQuery();
    item.disabled = true;
    item.setAttribute("aria-busy", "true");
    try {
      const hasChildren = window.LazyCategoryTree.nodeHasChildren(ensureTreeState(), prefix);
      if (hasChildren) {
        try {
          await toggleTreeNode(prefix);
        } catch (error) {
          const node = $("#shareTreeQueryStatus");
          node.hidden = false;
          node.textContent = "下级分类暂未更新，请再次点击分类重试。";
        }
      }
      if (selectionRequestId === shareState.materialRequestId) await loadCategoryMaterials(prefix);
    } catch (error) {
      setMaterialQueryStatus(`当前搜索未更新：${error.message}`, true);
    } finally {
      item.disabled = false;
      item.removeAttribute("aria-busy");
    }
  }
}

const DEMAND_APPLICANT_STORAGE_KEY = "material-demand-applicant-v1";

function openShareDialog(selector) {
  const dialog = $(selector);
  if (dialog?.showModal && !dialog.open) dialog.showModal();
  else if (dialog && !dialog.open) dialog.setAttribute("open", "");
}

function closeShareDialog(selector) {
  const dialog = $(selector);
  if (dialog?.close) dialog.close();
  else dialog?.removeAttribute("open");
}

function demandApplicantValues() {
  return {
    applicant_name: $("#shareApplicantName")?.value || "",
    remark: $("#shareApplicantRemark")?.value || "无",
  };
}

function shareUrgentRemark(value) {
  const remark = String(value || "").trim();
  if (!$("#shareApplicantUrgent").checked || remark.includes("【加急】")) return remark;
  return remark && remark !== "无" ? `【加急】${remark}` : "【加急】";
}

function saveDemandApplicant() {
  try {
    localStorage.setItem(DEMAND_APPLICANT_STORAGE_KEY, JSON.stringify(demandApplicantValues()));
  } catch (_error) {
    // Browser storage can be disabled; submission still works without persistence.
  }
}

function restoreDemandApplicant() {
  try {
    const stored = JSON.parse(localStorage.getItem(DEMAND_APPLICANT_STORAGE_KEY) || "{}");
    const fields = {
      shareApplicantName: stored.applicant_name,
      shareApplicantRemark: stored.remark,
    };
    Object.entries(fields).forEach(([id, value]) => {
      const input = document.getElementById(id);
      if (input && value) input.value = value;
    });
  } catch (_error) {
    // Ignore invalid local values and keep the form blank.
  }
}

function demandSourceLines() {
  return $$("#shareBatchRows tr")
    .filter(shareDraftHasContent)
    .map(row => {
      const line = batchRowPayload(row);
      return { ...line, remark: shareUrgentRemark(line.remark) };
    });
}

function shareRequestCellIssue(row) {
  const rowNumber = row.sectionRowIndex + 1;
  const { error } = projectInputMatch(row.querySelector('[name="project_code"]'));
  if (error) return { field: "project_code", message: `第 ${rowNumber} 行：${error}` };
  if (normalizedDeliveryDate(row.querySelector('[name="required_date"]').value) === null) {
    return { field: "required_date", message: `第 ${rowNumber} 行：${INVALID_DELIVERY_DATE}` };
  }
  if (!row.querySelector('[name="quantity"]').value) {
    return { field: "quantity", message: `第 ${rowNumber} 行：请填写请购数量` };
  }
  return null;
}

function clearDemandValidationField(control) {
  if (!control) return;
  control.removeAttribute("aria-invalid");
  delete control.dataset.demandSubmitError;
  const row = control.closest?.("tr");
  if (row && !row.querySelector('[data-demand-submit-error="1"]')) {
    row.classList.remove("has-submit-error");
  }
}

function clearDemandValidationErrors() {
  $$('[data-demand-submit-error="1"]').forEach(clearDemandValidationField);
  $$("#shareBatchRows tr.has-submit-error").forEach((row) => row.classList.remove("has-submit-error"));
}

function showDemandValidationErrors(built, activeRows) {
  clearDemandValidationErrors();
  const issues = Array.isArray(built.issues) && built.issues.length
    ? built.issues
    : (built.errors || []).map((message) => ({ message, field: "", lineIndex: null }));
  let firstControl = null;
  issues.forEach((issue) => {
    let control = null;
    if (issue.field === "applicant_name") {
      control = $("#shareApplicantName");
    } else if (issue.field === "items") {
      control = $("#shareAddRowBtn");
    } else {
      const row = Number.isInteger(issue.lineIndex) ? activeRows[issue.lineIndex] : activeRows[0];
      if (row) {
        row.classList.add("has-submit-error");
        control = issue.field ? row.querySelector(`[name="${issue.field}"]`) : row;
      }
    }
    if (!control) return;
    control.setAttribute("aria-invalid", "true");
    control.dataset.demandSubmitError = "1";
    if (!firstControl) firstControl = control;
  });

  const uniqueMessages = [...new Set((built.errors || []).filter(Boolean))];
  const visibleMessages = uniqueMessages.slice(0, 8);
  const remainder = uniqueMessages.length - visibleMessages.length;
  const statusMessage = `需求单未提交，请补全：${uniqueMessages.join("；")}`;
  setBatchStatus(statusMessage, "error", { force: true });
  window.alert([
    "需求单未提交，请补全以下信息：",
    ...visibleMessages.map((message, index) => `${index + 1}. ${message}`),
    ...(remainder > 0 ? [`另有 ${remainder} 项，请按标红位置补全。`] : []),
  ].join("\n"));
  if (firstControl) {
    firstControl.scrollIntoView({ behavior: "smooth", block: "center" });
    firstControl.focus({ preventScroll: true });
  }
}

function demandReceiptText(receipt = shareState.lastDemandReceipt) {
  if (!receipt) return "";
  return [
    `物料需求流程号：${receipt.flow_no || ""}`,
    `当前状态：${receipt.status === "待审批" ? "待提单" : receipt.status || "待提单"}`,
  ].join("\n");
}

function renderDemandReceipt(receipt) {
  shareState.lastDemandReceipt = receipt;
  $("#shareDemandReceipt").innerHTML = `
    <div class="demand-receipt-item"><span>流程号</span><strong>${escapeHtml(receipt.flow_no || "")}</strong></div>
    <div class="demand-receipt-item"><span>当前状态</span><strong>${escapeHtml(receipt.status === "待审批" ? "待提单" : receipt.status || "待提单")}</strong></div>
  `;
  openShareDialog("#shareDemandReceiptDialog");
}

async function copyDemandReceipt() {
  const value = demandReceiptText();
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
  } catch (_error) {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand("copy");
    textarea.remove();
  }
  setBatchStatus("需求单回执已复制。", "ok", { force: true });
}

async function submitDemandRequest() {
  const button = $("#shareSubmitDemandBtn");
  if (button?.dataset.submitting === "1") return;
  trimNewMaterialInputFields();
  if (shareState.resourceLoads.projects?.status !== "ready") {
    setBatchStatus("项目数据尚未加载完成，请在页面上方重试项目加载后再提交；已填写内容已保留。", "error", { force: true });
    return;
  }
  if (shareState.pasteInFlight) {
    setBatchStatus("正在匹配粘贴物料，请稍后提交。", "info", { force: true });
    return;
  }
  const activeRows = $$("#shareBatchRows tr").filter(shareDraftHasContent);
  const invalidCells = activeRows.flatMap((row, lineIndex) => {
    const issue = shareRequestCellIssue(row);
    return issue ? [{ ...issue, lineIndex }] : [];
  });
  if (invalidCells.length) {
    showDemandValidationErrors({ errors: invalidCells.map(issue => issue.message), issues: invalidCells }, activeRows);
    return;
  }
  const { byRow } = refreshBatchSpecConflicts();
  if (byRow.size) {
    showDemandValidationErrors({
      errors: [...new Set(byRow.values())],
      issues: activeRows.flatMap((row, index) => byRow.has(row)
        ? [{ message: byRow.get(row), field: "spec", lineIndex: index }] : []),
    }, activeRows);
    return;
  }
  const applicant = demandApplicantValues();
  applicant.remark = shareUrgentRemark(applicant.remark);
  const initialBuilt = window.DemandSubmission.buildPayload(applicant, demandSourceLines(), {
    idempotency_key: shareState.demandIdempotencyKey || "validation-only",
  });
  if (initialBuilt.errors.length) {
    showDemandValidationErrors(initialBuilt, activeRows);
    return;
  }
  const lines = demandSourceLines();
  const fingerprint = JSON.stringify({ applicant, lines });
  if (shareState.demandSubmissionFingerprint !== fingerprint || !shareState.demandIdempotencyKey) {
    shareState.demandSubmissionFingerprint = fingerprint;
    shareState.demandIdempotencyKey = window.DemandSubmission.makeIdempotencyKey();
  }
  const built = window.DemandSubmission.buildPayload(applicant, lines, {
    idempotency_key: shareState.demandIdempotencyKey,
  });
  if (built.errors.length) {
    showDemandValidationErrors(built, activeRows);
    return;
  }
  saveDemandApplicant();
  if (button) {
    button.dataset.submitting = "1";
    button.disabled = true;
    button.textContent = "正在提交...";
  }
  try {
    const receipt = await api("/api/public/demand-requests", {
      method: "POST",
      body: JSON.stringify(built.payload),
    });
    renderDemandReceipt(receipt);
    setBatchStatus(`需求单 ${receipt.flow_no} 已提交，当前状态：${receipt.status}。`, "ok", { force: true });
    ensureBatchRows();
  } catch (error) {
    setBatchStatus(`需求单提交失败：${error.message}`, "error", { force: true });
  } finally {
    if (button) {
      delete button.dataset.submitting;
      button.disabled = false;
      button.textContent = "提交需求单";
    }
  }
}

function bindEvents() {
  $("#shareMaterialQueryToggle").addEventListener("click", event => {
    const toggle = event.currentTarget;
    const collapsed = toggle.getAttribute("aria-expanded") === "true";
    const label = collapsed ? "展开物料查询" : "收起物料查询";
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    $("#shareMaterialSearch").hidden = collapsed;
    $("#shareMaterialQueryBody").hidden = collapsed;
    toggle.closest(".share-material-query-panel").classList.toggle("is-collapsed", collapsed);
  });
  document.addEventListener("click", (event) => {
    const retry = event.target.closest("[data-share-load-retry]");
    if (retry) void loadShareResource(retry.dataset.shareLoadRetry);
    if (event.target.closest("#shareMaterialRetryBtn")) void loadShareResource("materials");
    if (event.target.closest("[data-tree-query-retry]")) void filterTree();
  });
  $("#shareRefreshBtn")?.addEventListener("click", () => loadAll().catch((error) => {
    setBatchStatus(`刷新失败：${error.message}`, "error");
  }));
  $("#shareProjectDetailsBtn")?.addEventListener("click", openProjectDetails);
  $("#shareBomQueryBtn")?.addEventListener("click", () => {
    openShareQueryDialog("#shareBomQueryDialog");
    loadPublicBoms();
  });
  $("#shareCloseBomQueryBtn")?.addEventListener("click", () => closeShareQueryDialog("#shareBomQueryDialog"));
  $("#shareBomQueryForm")?.addEventListener("submit", loadPublicBoms);
  document.querySelectorAll("[data-share-bom-category]").forEach((button) => {
    button.addEventListener("click", () => {
      shareState.bomCategory = button.dataset.shareBomCategory;
      $("#shareBomProductCodeInput").value = "";
      $("#shareBomCodeInput").value = "";
      document.querySelectorAll("[data-share-bom-category]").forEach((tab) => {
        const active = tab.dataset.shareBomCategory === shareState.bomCategory;
        tab.classList.toggle("active", active);
        tab.setAttribute("aria-pressed", String(active));
      });
      loadPublicBoms();
    });
  });
  $("#shareBomViewMultilevelBtn")?.addEventListener("click", () => setPublicBomView("multilevel"));
  $("#shareBomViewComprehensiveBtn")?.addEventListener("click", () => setPublicBomView("terminal"));
  $("#shareBomExportBtn")?.addEventListener("click", exportPublicBom);
  [
    ["#shareBomProductCodeInput", "product"],
    ["#shareBomCodeInput", "bom"],
  ].forEach(([selector, kind]) => {
    const input = $(selector);
    input?.addEventListener("input", () => {
      shareState.publicBomSearchKind = kind;
      if (matchingPublicBomSummary(input.value, kind)) selectPublicBomFromIdentity(input, kind);
    });
    input?.addEventListener("change", () => {
      shareState.publicBomSearchKind = kind;
      selectPublicBomFromIdentity(input, kind);
    });
  });
  $("#shareBomQueryList")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-public-bom-code]");
    if (button) loadPublicBomDetail(button.dataset.publicBomCode);
  });
  $("#shareBomQueryDetail")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-select-public-tree-bom]");
    if (button) {
      event.preventDefault();
      event.stopPropagation();
      loadPublicBomDetail(button.dataset.selectPublicTreeBom);
      return;
    }
    if (event.target.closest("button, input, select, a")) return;
    const row = event.target.closest("tr.has-children[data-share-bom-row-path]");
    const path = String(row?.dataset.shareBomRowPath || "");
    if (!path) return;
    togglePublicBomPath(path);
  });
  $("#shareBomChildSearch")?.addEventListener("input", () => {
    if (shareState.publicBomDetail) renderPublicBomDetail();
  });
  $("#shareCloseProjectDetailsBtn")?.addEventListener("click", closeProjectDetails);
  $("#shareProjectSearch")?.addEventListener("input", renderProjectDetails);
  $("#shareProjectStatusFilter")?.addEventListener("change", renderProjectDetails);
  $("#shareProjectDetailsDialog")?.addEventListener("click", (event) => {
    if (event.target === event.currentTarget) closeProjectDetails();
  });
  $("#shareCategoryTree")?.addEventListener("click", handleTreeClick);
  $("#shareMaterialTable")?.addEventListener("click", handleMaterialToggle);
  $("#shareTreeSearch")?.addEventListener("input", () => {
    clearTimeout(shareState.treeSearchTimer);
    ++shareState.treeSearchRequestId;
    shareState.treeSearchTimer = setTimeout(() => {
      void filterTree();
    }, 250);
  });
  $("#shareMaterialSearch")?.addEventListener("input", () => {
    invalidateMaterialQuery();
    shareState.selectedPrefix = "";
    shareState.materialSearchTimer = setTimeout(() => {
      const keyword = $("#shareMaterialSearch").value || "";
      shareState.selectedPrefix = "";
      renderTree();
      void loadMaterials(keyword);
    }, 350);
  });
  $("#shareBatchRows").addEventListener("paste", pasteShareGrid);
  window.TableTools.bindRowReorder($("#shareBatchRows"), {
    rows: "tr",
    handles: "[data-share-row-drag]",
    canMove: () => !shareState.pasteInFlight && $("#shareSubmitDemandBtn").dataset.submitting !== "1",
    move: moveShareDraft,
  });
  $("[data-share-grid]").addEventListener("table-grid-clear", clearShareGridCells);
  const syncDeliveryCalendar = ({ target }) => {
    if (!target.matches("[data-share-delivery-calendar]")) return;
    target.value = normalizedDeliveryDate(target.previousElementSibling.value) ?? "";
  };
  $("#shareBatchRows").addEventListener("focusin", syncDeliveryCalendar);
  $("#shareBatchRows").addEventListener("pointerdown", syncDeliveryCalendar);
  $("#shareBatchRows").addEventListener("change", ({ target }) => {
    if (!target.matches("[data-share-delivery-calendar]")) return;
    const input = target.previousElementSibling;
    input.value = target.value;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  $("#shareBatchRows").addEventListener("dblclick", event => {
    const picker = event.target.closest("td")?.querySelector('select, input[name="required_date"], input[name="project_code"]');
    picker?.focus();
  });
  $("#shareBatchRows").addEventListener("keydown", event => {
    if (!event.target.matches("td") || !["F2", "Enter"].includes(event.key)) return;
    event.preventDefault();
    event.target.querySelector("input, select")?.focus();
  });
  $("#shareAddRowBtn")?.addEventListener("click", () => {
    const count = $("#shareAddRowCount").valueAsNumber;
    const available = SHARE_DRAFT_LIMIT + SHARE_DRAFT_RESERVE - $("#shareBatchRows").rows.length;
    if (!Number.isInteger(count) || count < 1 || count > Math.min(available, SHARE_DRAFT_LIMIT)) {
      setBatchStatus("请输入有效行数，最多录入 200 行物料。", "warning", { force: true });
      return;
    }
    const first = addBatchRow({}, { append: true, quiet: true });
    for (let index = 1; index < count; index += 1) addBatchRow({}, { append: true, quiet: true });
    syncShareRowSelection();
    first.querySelector('[name="material_code"]').focus();
  });
  $("#shareAddRowCount").addEventListener("keydown", event => {
    if (event.key === "Enter") $("#shareAddRowBtn").click();
  });
  $("#shareSelectAllRows").addEventListener("change", event => {
    $$("#shareBatchRows [data-share-select-row]").forEach(box => { box.checked = event.target.checked; });
    shareState.lastSelectedRow = null;
    syncShareRowSelection();
  });
  $("#shareBatchRows").addEventListener("click", event => {
    const box = event.target.closest("[data-share-select-row]");
    if (!box) return;
    const previous = shareState.lastSelectedRow;
    if (event.shiftKey && previous?.isConnected) {
      const start = previous.closest("tr").sectionRowIndex;
      const end = box.closest("tr").sectionRowIndex;
      const rows = [...$("#shareBatchRows").rows].slice(Math.min(start, end), Math.max(start, end) + 1);
      rows.forEach(row => { row.querySelector("[data-share-select-row]").checked = box.checked; });
    }
    shareState.lastSelectedRow = box;
    syncShareRowSelection();
  });
  $("#shareDeleteRowsBtn").addEventListener("click", deleteSelectedShareRows);
  $("#shareExportSuggestBtn")?.addEventListener("click", () => exportSuggestedPurchaseRequest().catch((error) => {
    setBatchStatus(`导出请购单失败：${error.message}`, "error");
    updateShareExportButton();
  }));
  ["#shareApplicantName", "#shareApplicantRemark"].forEach((selector) => {
    const input = $(selector);
    input?.addEventListener("input", () => clearDemandValidationField(input));
    input?.addEventListener("change", saveDemandApplicant);
  });
  $("#shareSubmitDemandBtn")?.addEventListener("click", () => submitDemandRequest().catch((error) => {
    setBatchStatus(`需求单提交失败：${error.message}`, "error", { force: true });
  }));
  $("#shareCloseDemandReceiptBtn")?.addEventListener("click", () => closeShareDialog("#shareDemandReceiptDialog"));
  $("#shareCopyDemandReceiptBtn")?.addEventListener("click", () => copyDemandReceipt().catch(() => {}));
}

const SHARE_LOAD_RESOURCES = {
  tree: { label: "分类", path: "/api/tree?max_depth=0", selector: "#shareCategoryTree" },
  materials: { label: "物料", path: "/api/materials?limit=50&compact=1", selector: "#shareMaterialTable" },
  projects: { label: "项目", path: "/api/projects?limit=1000" },
};

function resourceLoadMessage(key) {
  const state = shareState.resourceLoads[key];
  const label = SHARE_LOAD_RESOURCES[key].label;
  if (state?.status !== "error") return `<span>正在加载${label}...</span>`;
  return `<span>${label}加载失败：${escapeHtml(state.error)}</span>
    <button type="button" class="icon-btn" data-share-load-retry="${key}">重试${label}</button>`;
}

function renderShareLoadStatus() {
  const node = $("#shareLoadStatus");
  if (!node) return;
  const keys = Object.keys(SHARE_LOAD_RESOURCES).filter((key) => {
    if (key === "materials") return false;
    const state = shareState.resourceLoads[key];
    return state?.status === "error" || (key === "projects" && state?.status === "loading");
  });
  node.hidden = !keys.length;
  node.innerHTML = keys.map(resourceLoadMessage).join(" · ");
}

async function loadShareResource(key) {
  if (key === "materials") {
    return shareState.selectedPrefix ? loadCategoryMaterials(shareState.selectedPrefix) : loadMaterials($("#shareMaterialSearch").value || "");
  }
  const resource = SHARE_LOAD_RESOURCES[key];
  if (!resource) return;
  const previous = shareState.resourceLoads[key];
  const state = { status: "loading", loaded: Boolean(previous?.loaded) };
  shareState.resourceLoads[key] = state;
  const treeSearchRequestId = shareState.treeSearchRequestId;
  if (resource.selector && !state.loaded) {
    $(resource.selector).innerHTML = `<div class="empty-state">正在加载${resource.label}...</div>`;
  }
  renderShareLoadStatus();
  if (key === "projects") renderProjectDetails();
  try {
    const data = await queryApi(resource.path);
    if (shareState.resourceLoads[key] !== state) return;
    if (key === "tree") {
      window.LazyCategoryTree.setRoots(ensureTreeState(), data || []);
      batchCategorySource.reset(data || []);
      if (treeSearchRequestId === shareState.treeSearchRequestId) shareState.treeSearchResults = null;
      renderTree();
      refreshBatchCategoryCascades().catch(() => {});
    } else {
      shareState.projects = data?.rows || [];
      shareState.activeProjects = shareState.projects.filter((project) => project.status !== "已禁用");
      state.status = "ready";
      refreshRowProjectOptions();
    }
    state.status = "ready";
    state.loaded = true;
  } catch (error) {
    if (shareState.resourceLoads[key] !== state) return;
    state.status = "error";
    state.error = error.name === "TypeError" ? "连接暂不可用，请重试" : error.message;
    if (resource.selector && !state.loaded) {
      $(resource.selector).innerHTML = `<div class="empty-state error">${resourceLoadMessage(key)}</div>`;
    }
  } finally {
    if (shareState.resourceLoads[key] === state) {
      renderShareLoadStatus();
      if (key === "projects") renderProjectDetails();
    }
  }
}

async function loadAll() {
  const loadRequestId = ++shareState.loadRequestId;
  ensureBatchRows();
  syncShareRowSelection();
  const loads = Object.keys(SHARE_LOAD_RESOURCES).map(loadShareResource);
  $("#shareInfo").textContent = "物料需求申请版：正在读取数据统计...";
  // 统计和模板版本不阻塞首屏；后台返回后只更新它们各自的展示位。
  Promise.allSettled([
    queryApi("/api/summary"),
    queryApi("/api/suggest/materials/purchase-request-template-info"),
  ]).then(([summaryResult, templateResult]) => {
    if (loadRequestId !== shareState.loadRequestId) return;
    if (summaryResult.status === "fulfilled") {
      const summary = summaryResult.value || {};
      const latest = summary.latest_import?.created_at ? `，数据更新时间：${summary.latest_import.created_at}` : "";
      $("#shareInfo").textContent = `物料需求申请版：共 ${summary.material_count || 0} 个物料、${summary.category_count || 0} 个分类${latest}`;
    } else {
      $("#shareInfo").textContent = "数据统计暂不可用，各区域加载情况请见页面提示";
    }
    if (templateResult.status === "fulfilled") updatePurchaseTemplateLink(templateResult.value);
  });
  await Promise.allSettled(loads);
}

function bindShareUpdateNotice() {
  const dialog = $("#shareUpdateNotice");
  const version = dialog.dataset.version;
  const key = "material-share-read-update";
  const open = () => { if (!dialog.open) dialog.showModal(); };
  const storage = (method, ...args) => {
    try { return window.localStorage[method](key, ...args); }
    catch {
      try { return window.sessionStorage[method](key, ...args); }
      catch { return null; }
    }
  };
  $("#shareUpdateNoticeBtn").addEventListener("click", open);
  dialog.addEventListener("close", () => storage("setItem", version));
  if (storage("getItem") !== version) open();
}

document.addEventListener("DOMContentLoaded", () => {
  restoreDemandApplicant();
  bindEvents();
  bindShareUpdateNotice();
  loadAll().catch((error) => {
    setBatchStatus(`页面加载失败：${error.message}`, "error");
  });
});
