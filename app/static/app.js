const state = {
  workbenchRefreshId: 0,
  latestMaterialSuggestion: null,
  latestCategorySuggestion: null,
  layoutEditing: false,
  editingMaterialCode: "",
  editingCategoryPrefix: "",
  latestBatchMaterialCodes: [],
  materialCategoryCascade: null,
  newMaterialSummaryRows: [],
  newMaterialSummaryArchiveDirty: true,
  newMaterialSummaryArchivePage: 1,
  newMaterialSummaryArchivePageSize: 100,
  newMaterialSummaryArchiveGroups: [],
  newMaterialSummaryArchiveSelected: new Set(),
  newMaterialSummaryConfig: null,
  newMaterialSummarySaves: new Map(),
  newMaterialSummarySaveErrors: new Map(),
  newMaterialSummaryTableTools: {
    pending: { filters: new Map(), sort: { index: -1, direction: "" } },
    archive: { filters: new Map(), sort: { index: -1, direction: "" } },
  },
};

const PANEL_LAYOUT_KEY = "material-code-system-panel-layout-v3";
const LATEST_BATCH_MATERIAL_CODES_KEY = "material-code-system-latest-batch-material-codes-v1";
const PANEL_GAP = 14;
const PANEL_SIZE_LIMITS = {
  metrics: { full: true, minW: 520, minH: 120, maxH: 210 },
  rules: { minW: 420, maxW: 680, minH: 300, maxH: 620 },
  "details-maintenance": { full: true, minW: 560, minH: 300, maxH: 620 },
  "batch-material-suggest": { full: true, minW: 760, minH: 320, maxH: 660 },
  "new-material-summary": { full: true, minW: 820, minH: 360, maxH: 720 },
  "batch-add": { full: true, minW: 680, minH: 330, maxH: 680 },
  "material-suggest": { minW: 500, maxW: 760, minH: 360, maxH: 760 },
  "category-suggest": { minW: 360, maxW: 560, minH: 300, maxH: 560 },
};

const BATCH_SUGGEST_FIELDS = [
  ["category_prefix", "例如 1.ELC.0.0.01", true],
  ["name", "物料名称", true],
  ["spec", "规格型号", true],
  ["product_desc", "产品描述", true],
  ["product_name", "Product name", true],
  ["product_desc_en", "Product description", true],
  ["brand", "商品品牌", true],
  ["brand_en", "Brand", true],
  ["material_attr", "可留空，默认外购", true],
  ["unit", "可留空，默认个", true],
];

const BATCH_SUGGEST_LABELS = {
  category_prefix: "逐级分类",
  name: "物料名称",
  spec: "规格型号",
  product_desc: "产品描述",
  product_name: "Product name",
  product_desc_en: "Product description",
  brand: "商品品牌",
  brand_en: "Brand",
  material_attr: "物料属性",
  unit: "计量单位",
};

const DEFAULT_MATERIAL_UNIT = "个";

const MATERIAL_SCOPE_ATTR = String((typeof window !== "undefined" && window.__MATERIAL_SCOPE_ATTR) || "").trim();
const MODULE_NAME_SUFFIX = String((typeof window !== "undefined" && window.__MODULE_NAME) || "").trim();

function shouldScopeApiPath(path) {
  return (
    path.startsWith("/api/summary") ||
    path.startsWith("/api/tree") ||
    path.startsWith("/api/category-") ||
    path.startsWith("/api/categories") ||
    path.startsWith("/api/materials") ||
    path.startsWith("/api/duplicates") ||
    path.startsWith("/api/metric-details") ||
    path.startsWith("/api/rules") ||
    path.startsWith("/api/addition-records") ||
    path.startsWith("/api/modification-records")
  );
}

function scopedApiPath(path) {
  if (!MATERIAL_SCOPE_ATTR || typeof path !== "string") {
    return path;
  }
  if (!path.startsWith("/api/") || !shouldScopeApiPath(path)) {
    return path;
  }
  if (path.includes("material_attr=")) {
    return path;
  }
  return `${path}${path.includes("?") ? "&" : "?"}material_attr=${encodeURIComponent(MATERIAL_SCOPE_ATTR)}`;
}

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

async function api(path, options = {}) {
  const { unscoped = false, ...fetchOptions } = options;
  const method = String(options.method || "GET").toUpperCase();
  const isForm = fetchOptions.body instanceof FormData;
  const requestPath = method === "GET" && !unscoped ? scopedApiPath(path) : path;
  const response = await fetch(requestPath, {
    headers: isForm ? {} : { "Content-Type": "application/json" },
    ...fetchOptions,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    throw new Error(apiErrorMessage(body));
  }
  return body;
}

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
  loadRoots: () => api("/api/category-children"),
  loadChildren: (prefix) => api(`/api/category-children?parent_prefix=${encodeURIComponent(prefix)}`),
});

function initMaterialCategoryCascade() {
  const host = $("#materialCategoryCascade");
  if (!host) return null;
  if (state.materialCategoryCascade) return state.materialCategoryCascade;
  state.materialCategoryCascade = window.CategoryCascade.attach(host, {
    source: batchCategorySource,
    value: "",
    onChange: () => {
      state.latestMaterialSuggestion = null;
    },
    onError: (error) => {
      $("#materialSuggestion").innerHTML = `<div class="error">分类选项加载失败：${escapeHtml(error.message)}</div>`;
    },
  });
  return state.materialCategoryCascade;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[char]);
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function materialSuggestPayload(form) {
  const payload = formData(form);
  payload.material_attr = MATERIAL_SCOPE_ATTR || String(payload.material_attr || "").trim() || "外购";
  payload.unit = String(payload.unit || "").trim() || DEFAULT_MATERIAL_UNIT;
  payload.material_status = "使用中";
  return payload;
}


async function loadAll() {
  const refreshId = ++state.workbenchRefreshId;
  const load = async (request, render, onError) => {
    try {
      const data = await request;
      if (refreshId === state.workbenchRefreshId) render(data);
    } catch (error) {
      if (refreshId === state.workbenchRefreshId) onError(error);
    }
  };
  await Promise.all([
    load(api("/api/summary"), (summary) => {
      renderSummary(summary);
      $("#importInfo").textContent = summary.latest_import
        ? `已导入物料 ${summary.material_count} 条，分类 ${summary.category_count} 个`
        : "尚未导入数据";
    }, (error) => { $("#importInfo").textContent = `统计加载失败：${error.message}`; }),
  ]);
  if (refreshId !== state.workbenchRefreshId) return;
  batchCategorySource.reset();
  if ($("#materialEditDialog").open) state.materialCategoryCascade?.refresh().catch(() => {});
}

function renderSummary(data) {
  const items = [
    ["物料总数", data.material_count, "materials"],
    ["分类总数", data.category_count, "categories"],
    ["名称重复组", data.duplicate_name_groups, "name", true],
    ["型号重复组", data.duplicate_spec_groups, "spec", true],
    ["组合重复组", data.duplicate_identity_groups, "identity", true],
    ["已用完分类段", data.used_up_category_slots, "used_up"],
    ["已禁用物料", data.disabled_materials, "disabled"],
    ["待维护物料", data.pending_materials, "pending"],
    ["已标记物料", data.marked_materials, "marked"],
  ];
  $("#metrics").innerHTML = items.map(([label, value, type, duplicate]) => `
    <button class="metric clickable" ${duplicate ? `data-duplicate-type="${type}"` : `data-metric-type="${type}"`}>
      <strong>${escapeHtml(value)}</strong>
      <span>${escapeHtml(label)}</span>
    </button>
  `).join("");
  $$("#metrics [data-duplicate-type]").forEach((item) => {
    item.addEventListener("click", () => {
      const selector = $("#detailViewSelect");
      if (selector) selector.value = item.dataset.duplicateType;
      openDetails(() => loadDuplicates(item.dataset.duplicateType));
    });
  });
  $$("#metrics [data-metric-type]").forEach((item) => {
    item.addEventListener("click", () => openDetails(() => loadMetricDetails(item.dataset.metricType)));
  });
}


function renderCategoryOptions(categories, target = "#categoryOptions") {
  $(target).innerHTML = categories.map((item) => `
    <option value="${escapeHtml(item.prefix)}">${escapeHtml(item.full_name || item.name)}</option>
  `).join("");
}

function materialRowClass(row) {
  if (["已禁用", "未使用", "未启用", "禁用", "停用"].includes(row.material_status)) return "status-disabled";
  if (row.review_status === "已标记") return "status-marked";
  if (row.review_status === "待维护") return "status-pending";
  return "";
}

function statusBadge(value) {
  const className = ["已禁用", "未使用", "未启用", "禁用", "停用"].includes(value) ? "badge disabled" : value === "已标记" ? "badge marked" : value === "待维护" ? "badge pending" : "badge";
  return `<span class="${className}">${escapeHtml(value || "正常")}</span>`;
}

function mainMaterialCell(row, key) {
  if (key === "material_status") return statusBadge(row[key]);
  if (key === "spec") return window.MaterialExternalLinks.renderSpec(row);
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
  return escapeHtml(row[key] || "");
}

function renderCategories(rows, title = "分类明细") {
  clearRuleSummary();
  $("#detailPanelTitle").textContent = title;
  $("#duplicateDetails").innerHTML = `
    <table>
      <thead><tr><th>分类前缀</th><th>名称</th><th>全名</th><th>物料数</th><th>禁用</th><th>待维护</th><th>已标记</th><th>下级建议</th><th>物料建议</th></tr></thead>
      <tbody>
        ${rows.map((row) => `
          <tr class="${row.disabled_material_count ? "status-disabled" : row.marked_material_count ? "status-marked" : row.pending_material_count ? "status-pending" : ""}">
            <td>${escapeHtml(row.prefix)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${escapeHtml(row.full_name)}</td>
            <td>${escapeHtml(row.material_count)}</td>
            <td>${escapeHtml(row.disabled_material_count)}</td>
            <td>${escapeHtml(row.pending_material_count)}</td>
            <td>${escapeHtml(row.marked_material_count)}</td>
            <td>${escapeHtml(row.next_category_code)}</td>
            <td>${escapeHtml(row.next_material_code)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
}

function clearRuleSummary() {
  const node = $("#ruleSummary");
  if (node) node.innerHTML = "";
}

function clearDetailRows() {
  const node = $("#duplicateDetails");
  if (node) node.innerHTML = "";
}

function setFormValues(form, values) {
  Object.entries(values).forEach(([name, value]) => {
    const field = form.elements[name];
    if (field) field.value = value ?? "";
  });
}

function bindMaterialEditButtons(rows, container) {
  const byCode = new Map(rows.map((row) => [row.code, row]));
  container.querySelectorAll("[data-edit-material]").forEach((button) => {
    button.addEventListener("click", () => {
      const row = byCode.get(button.dataset.editMaterial);
      if (row) startMaterialEdit(row);
    });
  });
}

function bindCategoryEditButtons(rows) {
  const byPrefix = new Map(rows.map((row) => [row.prefix, row]));
  $$("[data-edit-category]").forEach((button) => {
    button.addEventListener("click", () => {
      const row = byPrefix.get(button.dataset.editCategory);
      if (row) startCategoryEdit(row);
    });
  });
}

function startMaterialEdit(row) {
  initMaterialCategoryCascade();
  state.editingMaterialCode = row.code;
  state.latestMaterialSuggestion = null;
  setFormValues($("#materialForm"), {
    new_code: row.code,
    category_prefix: row.category_prefix,
    name: row.name,
    spec: row.spec,
    brand: row.brand,
    product_desc: row.product_desc,
    product_name: row.product_name,
    brand_en: row.brand_en,
    product_desc_en: row.product_desc_en,
    material_attr: row.material_attr,
    unit: row.unit,
  });
  state.materialCategoryCascade?.setValue(row.category_prefix).catch(() => {});
  window.MaterialTranslation.markProvided($("#materialForm"));
  $("#confirmMaterialBtn").textContent = "保存修改";
  $("#materialSuggestion").innerHTML = `<div class="warning">正在修改：${escapeHtml(row.code)} ${escapeHtml(row.name)}</div>`;
  const materialEditDialog = $("#materialEditDialog");
  if (materialEditDialog && !materialEditDialog.open) materialEditDialog.showModal();
}

function cancelMaterialEdit() {
  state.editingMaterialCode = "";
  $("#materialForm").reset();
  state.materialCategoryCascade?.setValue("").catch(() => {});
  window.MaterialTranslation.resetModes($("#materialForm"));
  $("#confirmMaterialBtn").textContent = "保存修改";
  $("#materialSuggestion").innerHTML = "";
  const materialEditDialog = $("#materialEditDialog");
  if (materialEditDialog?.open) materialEditDialog.close();
}

function startCategoryEdit(row) {
  state.editingCategoryPrefix = row.prefix;
  state.latestCategorySuggestion = null;
  setFormValues($("#categoryForm"), {
    parent_prefix: row.parent_prefix || "",
    name: row.name,
    full_name: row.full_name,
    code_segment: row.prefix,
  });
  $("#categoryForm").elements.parent_prefix.disabled = true;
  $("#categoryForm").elements.code_segment.disabled = true;
  $("#confirmCategoryBtn").textContent = "确认修改";
  $("#cancelCategoryEditBtn").hidden = false;
  $("#categorySuggestion").innerHTML = `<div class="warning">正在修改：${escapeHtml(row.prefix)} ${escapeHtml(row.name)}</div>`;
  $("#categoryForm").scrollIntoView({ behavior: "smooth", block: "center" });
}

function cancelCategoryEdit() {
  state.editingCategoryPrefix = "";
  $("#categoryForm").elements.parent_prefix.disabled = false;
  $("#categoryForm").elements.code_segment.disabled = false;
  $("#categoryForm").reset();
  $("#confirmCategoryBtn").textContent = "确认新增";
  $("#cancelCategoryEditBtn").hidden = true;
  $("#categorySuggestion").innerHTML = "";
}

function renderRuleIntro() {
  $("#ruleSummary").innerHTML = `
    <div class="rule-cards">
      <div><strong>1. 找分类</strong><span>先选末级分类前缀</span></div>
      <div><strong>2. 看位数</strong><span>类型编号跟随同级位数</span></div>
      <div><strong>3. 加流水</strong><span>物料代码追加 001 起的流水号</span></div>
    </div>
  `;
}

async function loadRules() {
  const data = await api("/api/rules");
  $("#detailPanelTitle").textContent = "编码规则";
  const selector = $("#detailViewSelect");
  if (selector) selector.value = "rules";
  clearDetailRows();
  $("#ruleSummary").innerHTML = `
    <div>
      <strong>简单规则</strong>
      <ul class="rule-list">${data.recommendations.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>
    </div>
    <div>
      <strong>详细编码规则</strong>
      <table>
        <thead><tr><th>规则</th><th>说明</th></tr></thead>
        <tbody>${data.details.map((item) => `<tr><td>${escapeHtml(item.rule)}</td><td>${escapeHtml(item.explain)}</td></tr>`).join("")}</tbody>
      </table>
    </div>
    <div>
      <strong>主要编码形态</strong>
      <div>${data.patterns.map((item) => `<span class="tag">${escapeHtml(item.pattern)}：${item.count}</span>`).join("")}</div>
    </div>
    <table>
      <thead><tr><th>分类前缀</th><th>名称</th><th>物料数</th><th>下级建议</th><th>物料建议</th><th>说明</th></tr></thead>
      <tbody>
        ${data.rules.map((row) => `
          <tr>
            <td>${escapeHtml(row.prefix)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${escapeHtml(row.material_count)}</td>
            <td>${escapeHtml(row.next_category_code)}</td>
            <td>${escapeHtml(row.next_material_code)}</td>
            <td>${escapeHtml(row.rule_note)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
}

async function loadMetricDetails(type, keep = false) {
  if (keep !== true) resetHistoryTools();
  const categories = ["categories", "used_up"].includes(type);
  const columns = categories
    ? ["prefix", "name", "full_name", "material_count", "disabled_material_count", "pending_material_count", "marked_material_count", "next_category_code", "next_material_code"]
    : ["code", "name", "spec", "brand", "material_status", "review_status", "category_full_name", "review_note", null];
  const endpoint = `/api/metric-details/${encodeURIComponent(type)}`;
  const data = await api(`${endpoint}?${historyParams(columns)}`);
  if (data.type === "categories") {
    renderCategories(data.rows, data.title);
    attachHistoryTable(endpoint, columns, data, (keep) => loadMetricDetails(type, keep));
    return;
  }
  clearRuleSummary();
  $("#detailPanelTitle").textContent = data.title;
  $("#duplicateDetails").innerHTML = `
    <table>
      <thead><tr><th>物料代码</th><th>名称</th><th>规格型号</th><th>品牌</th><th>状态</th><th>维护</th><th>分类</th><th>备注</th><th>操作</th></tr></thead>
      <tbody>
        ${data.rows.map((row) => `
          <tr class="${materialRowClass(row)}">
            <td>${escapeHtml(row.code)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${mainMaterialCell(row, "spec")}</td>
            <td>${mainMaterialCell(row, "brand")}</td>
            <td>${statusBadge(row.material_status)}</td>
            <td>${statusBadge(row.review_status)}</td>
            <td>${escapeHtml(row.category_full_name)}</td>
            <td>${escapeHtml(row.review_note)}</td>
            <td><button class="icon-btn" data-edit-material="${escapeHtml(row.code)}">修改</button></td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  bindMaterialEditButtons(data.rows, $("#duplicateDetails"));
  attachHistoryTable(endpoint, columns, data, (keep) => loadMetricDetails(type, keep));
}

const historyTools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1 };
function historyParams(columns) {
  return window.TableTools.remoteParams(new URLSearchParams({ page: historyTools.page, page_size: 100 }), columns, historyTools.filters, historyTools.sort);
}
function resetHistoryTools() {
  historyTools.filters = new Map();
  historyTools.sort = { index: -1, direction: "" };
  historyTools.page = 1;
}
function attachHistoryTable(endpoint, columns, data, reload, extras = {}) {
  window.TableTools.attachRemote($("#duplicateDetails table"), { columns, state: historyTools, endpoint,
    params: () => { const params = historyParams(columns); Object.entries(extras).forEach(([key, value]) => params.set(key, value)); return params; },
    reload: async () => { historyTools.page = 1; await reload(true); } });
  window.TableTools.renderPager($("#duplicateDetails"), data, (page) => { historyTools.page = page; reload(true); });
}

async function loadAdditionRecords(keep = false) {
  if (keep !== true) resetHistoryTools();
  const columns = ["created_at", "item_type", "code", "name", "spec", "brand", "material_attr", "unit", "source_method", "category_label", "note"];
  const data = await api(`/api/addition-records?${historyParams(columns)}`);
  const rows = data.rows;
  clearRuleSummary();
  $("#detailPanelTitle").textContent = "新增记录";
  $("#duplicateDetails").innerHTML = `
    <table>
      <thead><tr><th>时间</th><th>类型</th><th>编码</th><th>名称</th><th>规格型号</th><th>品牌</th><th>物料属性</th><th>单位</th><th>来源</th><th>上级/分类</th><th>备注</th></tr></thead>
      <tbody>
        ${rows.map((row) => `
          <tr>
            <td>${escapeHtml(row.created_at)}</td>
            <td>${escapeHtml(row.item_type)}</td>
            <td>${escapeHtml(row.code)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${escapeHtml(row.spec)}</td>
            <td>${escapeHtml(row.brand)}</td>
            <td>${escapeHtml(row.material_attr)}</td>
            <td>${escapeHtml(row.unit)}</td>
            <td>${escapeHtml(row.source_method)}</td>
            <td>${escapeHtml(row.parent_prefix || row.category_prefix)}</td>
            <td>${escapeHtml(row.note)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  attachHistoryTable("/api/addition-records", columns, data, loadAdditionRecords);
}

async function loadModificationRecords(keep = false) {
  if (keep !== true) resetHistoryTools();
  const columns = ["created_at", "item_type", "original_code", "code", "name", "spec", "brand", "changed_fields", "source_method", "note"];
  const data = await api(`/api/modification-records?${historyParams(columns)}`);
  const rows = data.rows;
  clearRuleSummary();
  $("#detailPanelTitle").textContent = "修改记录";
  $("#duplicateDetails").innerHTML = `
    <table>
      <thead><tr><th>时间</th><th>类型</th><th>原编码</th><th>现编码</th><th>名称</th><th>规格型号</th><th>品牌</th><th>修改字段</th><th>来源</th><th>备注</th></tr></thead>
      <tbody>
        ${rows.map((row) => `
          <tr>
            <td>${escapeHtml(row.created_at)}</td>
            <td>${escapeHtml(row.item_type)}</td>
            <td>${escapeHtml(row.original_code)}</td>
            <td>${escapeHtml(row.code)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${escapeHtml(row.spec)}</td>
            <td>${escapeHtml(row.brand)}</td>
            <td>${escapeHtml(row.changed_fields)}</td>
            <td>${escapeHtml(row.source_method)}</td>
            <td>${escapeHtml(row.note)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  attachHistoryTable("/api/modification-records", columns, data, loadModificationRecords);
}

async function loadDuplicates(groupType = "name", keep = false) {
  if (keep !== true) resetHistoryTools();
  clearRuleSummary();
  const selector = $("#detailViewSelect");
  if (selector) selector.value = groupType;
  const columns = ["label", "count", "status", "materials_text", "note", null];
  const params = historyParams(columns);
  params.set("group_type", groupType);
  const data = await api(`/api/duplicates?${params}`);
  const rows = data.rows;
  $("#detailPanelTitle").textContent = duplicateTitle(groupType);
  $("#duplicateDetails").innerHTML = `
    <div class="result-box compact-result">修改状态或维护备注后，点击“确认维护”。选择“无需处理”“已修正”或“已合并”后，该重复项将从重复列表中隐藏。</div>
    <table>
      <thead><tr><th>重复项</th><th>数量</th><th>状态</th><th>明细</th><th>维护备注</th><th>操作</th></tr></thead>
      <tbody>
        ${rows.map((row, index) => `
          <tr>
            <td>${escapeHtml(row.label)}</td>
            <td>${escapeHtml(row.count)}</td>
            <td>
              <select data-dup-status="${index}">
                ${["待维护", "已确认重复", "无需处理", "已合并", "已修正"].map((status) => `<option ${row.status === status ? "selected" : ""}>${status}</option>`).join("")}
              </select>
            </td>
            <td>
              <ul class="mini-list">
                ${row.materials.slice(0, 8).map((item) => `<li class="${materialRowClass(item)}">${escapeHtml(item.code)} ${escapeHtml(item.name)} ${escapeHtml(item.spec)} ${statusBadge(item.material_status)} ${statusBadge(item.review_status)}</li>`).join("")}
              </ul>
            </td>
            <td><input data-dup-note="${index}" value="${escapeHtml(row.note)}" placeholder="维护说明"></td>
            <td><button class="icon-btn" data-dup-save="${index}">确认维护</button></td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  attachHistoryTable("/api/duplicates", columns, data, (keep) => loadDuplicates(groupType, keep), { group_type: groupType });
  rows.forEach((row, index) => {
    const button = $(`[data-dup-save="${index}"]`);
    if (button) {
      button.addEventListener("click", async () => {
        await api("/api/duplicates/review", {
          method: "POST",
          body: JSON.stringify({
            group_type: row.group_type,
            group_key: row.group_key,
            status: $(`[data-dup-status="${index}"]`).value,
            note: $(`[data-dup-note="${index}"]`).value,
          }),
        });
        await loadDuplicates(groupType);
      });
    }
  });
}

function showDetailIdleState() {
  clearRuleSummary();
  $("#detailPanelTitle").textContent = "数据查看";
  $("#duplicateDetails").innerHTML = `
    <div class="empty-state detail-idle-state">
      请选择上方的编码规则或重复数据类型，再点击“查看”。
    </div>
  `;
}

function duplicateTitle(type) {
  return { name: "重复名称明细", spec: "重复型号明细", identity: "名称+型号+品牌重复明细" }[type] || "重复明细";
}

async function loadSelectedDetailView() {
  const value = $("#detailViewSelect").value;
  if (value === "rules") {
    await loadRules();
    return;
  }
  await loadDuplicates(value);
}

function renderSuggestionMessages(messages) {
  return messages.map((message) => {
    const className = String(message).startsWith("高风险：") ? "error" : "warning";
    return `<div class="${className}">${escapeHtml(message)}</div>`;
  }).join("");
}

function renderSuggestion(target, data) {
  const warnings = window.SuggestionMessages.filterStructuredWarnings(data);
  const duplicateRiskMessages = window.SuggestionMessages.buildDuplicateRiskMessages(data);
  const riskSummary = window.SuggestionMessages.buildRiskAssessmentSummary(data);
  const missing = data.missing_fields || [];
  const emptyWarnings = data.empty_char_warnings || [];
  const naming = data.naming_rule || null;
  const categoryValidation = data.category_validation || null;
  $(target).innerHTML = `
    <div class="${statusClass(data.status)}">状态：${escapeHtml(data.status)}</div>
    ${riskSummary ? `<div class="${statusClass(data.risk_assessment?.level)}">${escapeHtml(riskSummary)}</div>` : ""}
    <div class="suggestion-code">${escapeHtml(data.suggested_code || data.suggested_prefix || "无可用建议")}</div>
    ${data.full_name ? `<div>分类全名：${escapeHtml(data.full_name)}</div>` : ""}
    ${data.note ? `<div>${escapeHtml(data.note)}</div>` : ""}
    ${emptyWarnings.length ? `<div class="warning">空字符：${emptyWarnings.map(escapeHtml).join("；")}</div>` : ""}
    ${naming ? `
      <div class="${statusClass(naming.status)}">命名规律：${escapeHtml(naming.status || "未检查")}</div>
      ${naming.message ? `<div>${escapeHtml(naming.message)}</div>` : ""}
      ${naming.examples?.length ? `<div class="muted-text">同类参考：${naming.examples.slice(0, 5).map(escapeHtml).join("、")}</div>` : ""}
    ` : ""}
    ${categoryValidation ? `
      <div class="${statusClass(categoryValidation.status)}">归类判断：${escapeHtml(categoryValidation.status || "未检查")}</div>
      ${categoryValidation.message ? `<div>${escapeHtml(categoryValidation.message)}</div>` : ""}
      ${categoryValidation.best_category ? `<div class="muted-text">系统参考分类：${escapeHtml(categoryValidation.best_category.prefix)} ${escapeHtml(categoryValidation.best_category.name || "")}</div>` : ""}
    ` : ""}
    ${renderSuggestionMessages(duplicateRiskMessages)}
    ${warnings.length ? `<div class="warning">提示：${warnings.map(escapeHtml).join("；")}</div>` : ""}
    ${missing.length ? `<div class="error">缺失：${missing.map(escapeHtml).join("、")}</div>` : ""}
    ${renderDuplicateBlocks(data.duplicates)}
  `;
}

function renderDuplicateBlocks(duplicates) {
  if (!duplicates) return "";
  if (Array.isArray(duplicates)) {
    return duplicates.length ? `
      <div><strong>分类重复/相似 ${duplicates.length} 条</strong>
        <ul class="rule-list">${duplicates.slice(0, 8).map((row) => `
          <li>${escapeHtml(row.prefix)} ${escapeHtml(row.name)} ${row.duplicate_reason ? `｜${escapeHtml(row.duplicate_reason)}` : ""}</li>
        `).join("")}</ul>
      </div>
    ` : "";
  }
  return Object.entries(duplicates).map(([key, rows]) => rows.length ? `
    <div><strong>${duplicateLabel(key)} ${rows.length} 条</strong>
      <ul class="rule-list">${rows.slice(0, 5).map((row) => `<li>${escapeHtml(row.code || row.prefix)} ${escapeHtml(row.name)} ${escapeHtml(row.spec || row.duplicate_reason || "")}</li>`).join("")}</ul>
    </div>
  ` : "").join("");
}

function duplicateLabel(key) {
  return {
    name: "名称重复",
    spec: "型号重复",
    identity: "名称+型号+品牌重复",
  }[key] || "重复项";
}

function statusClass(status) {
  if (["可用", "符合", "无", "使用中", "低风险", "已批准", "已导出", "已新增"].includes(status)) return "ok";
  if (["错误", "重复", "高风险", "已用完", "已有物料", "已禁用", "已驳回", "已退回", "已删除", "已失效"].includes(status)) return "error";
  return "warning";
}

function newMaterialSummaryGroups(rows) {
  const sourcePriority = { demand: 0, template: 1, requisition: 2, legacy: 3 };
  const groups = new Map();
  rows.forEach((row) => {
    const sources = Array.isArray(row.sources) && row.sources.length
      ? row.sources
      : [{ source_type: "legacy", source_label: "历史汇总", application_no: row.request_numbers || "未关联申请单", applicant: "" }];
    const rowGroups = new Set();
    sources.forEach((source) => {
      const applicationNo = String(source.application_no || "未关联申请单").trim();
      const sourceType = String(source.source_type || "legacy").trim();
      const key = `${sourceType}:${applicationNo}`;
      if (!groups.has(key)) {
        groups.set(key, {
          key,
          sourceType,
          sourceLabel: source.source_label || "其他来源",
          applicationNo,
          applicant: source.applicant || "",
          latestUpdatedAt: row.updated_at || "",
          sourceKeys: new Set(),
          summaryIds: new Set(),
          rows: [],
        });
      }
      const group = groups.get(key);
      if (source.source_key) group.sourceKeys.add(String(source.source_key));
      if (row.id) group.summaryIds.add(Number(row.id));
      if (rowGroups.has(key)) return;
      rowGroups.add(key);
      if (!group.applicant && source.applicant) group.applicant = source.applicant;
      if (String(row.updated_at || "") > group.latestUpdatedAt) group.latestUpdatedAt = row.updated_at;
      group.rows.push({ row, source });
    });
  });
  return [...groups.values()].sort((left, right) => {
    const sourceOrder = (sourcePriority[left.sourceType] ?? 9) - (sourcePriority[right.sourceType] ?? 9);
    if (sourceOrder) return sourceOrder;
    const updatedOrder = String(right.latestUpdatedAt).localeCompare(String(left.latestUpdatedAt));
    return updatedOrder || right.applicationNo.localeCompare(left.applicationNo, "zh-CN");
  });
}

function initializeNewMaterialSummaryTableTools() {
  const availableWidth = $("#newMaterialSummaryPendingWrap")?.clientWidth || 0;
  const sections = [
    { selector: "#newMaterialSummaryPendingWrap table", key: "pending", archived: false },
    { selector: "#newMaterialSummaryArchive .new-material-summary-table", key: "archive", archived: true },
  ];
  sections.forEach(({ selector, key, archived }) => {
    const table = $(selector);
    const toolState = state.newMaterialSummaryTableTools[key];
    if (!table || !toolState || !window.NewMaterialSummaryTableTools) return;
    const widths = table.dataset.initialColumnWidths.split(",").map(Number);
    const extra = Math.max(0, availableWidth - widths.reduce((sum, width) => sum + width, 0) - 2);
    const flexibleColumns = [2, 3, 4, 6, 7];
    flexibleColumns.forEach((index, offset) => {
      widths[index] += Math.floor(extra / flexibleColumns.length) + (offset < extra % flexibleColumns.length ? 1 : 0);
    });
    table.dataset.initialColumnWidths = widths.join(",");
    table.__tableToolsRemote = {
      filters: toolState.filters,
      sort: toolState.sort,
      disabledColumns: [0],
      getValues: async (index) => {
        const partition = window.NewMaterialSummaryPolicy.partitionApprovalRows(state.newMaterialSummaryRows);
        const rows = archived ? partition.archived : partition.pending;
        return window.NewMaterialSummaryTableTools.columnValues(newMaterialSummaryGroups(rows), index);
      },
      apply: async ({ filters, sort }) => {
        toolState.filters = new Map(filters);
        toolState.sort = { ...sort };
        state.newMaterialSummaryArchivePage = 1;
        renderNewMaterialSummary(state.newMaterialSummaryRows, $("#newMaterialSummaryStatus")?.value || "");
      },
    };
    window.enhanceDataTables?.(table.parentElement);
  });
}

function newMaterialApplicationLink(group) {
  if (group.sourceType !== "demand" || !group.applicationNo || group.applicationNo === "未关联申请单") {
    return `<strong>${escapeHtml(group.applicationNo)}</strong>`;
  }
  const href = `/material-requisition?query=${encodeURIComponent(group.applicationNo)}`;
  return `<a href="${escapeHtml(href)}" title="查看对应物料需求单">${escapeHtml(group.applicationNo)}</a>`;
}

function newMaterialClassificationCell(row, materialCode, { readOnly = false } = {}) {
  const classification = row.classification || {};
  const evaluated = window.NewMaterialSummaryPolicy.evaluateClassification({
    materialCode,
    confirmedCategory: classification.final_category_prefix,
    rowCategory: row.category_prefix,
    smartCategory: classification.suggested_category_prefix,
    confidencePercent: classification.confidence_percent,
    confidenceLevel: classification.confidence_level,
  });
  const confidenceLabel = evaluated.confidencePercent
    ? `${evaluated.confidencePercent}% ${evaluated.confidenceLevel}`.trim()
    : "待确认";
  const adviceClass = evaluated.advisoryState === "auto"
    ? "ok"
    : evaluated.advisoryState === "mismatch" ? "error" : "warning";
  const smartLabel = evaluated.smartCategory ? `智能建议 ${evaluated.smartCategory}` : "暂无智能建议";
  const reason = `${classification.decision_reason || "尚无分类判定说明"}；最终分类以物料代码父级为准`;
  return `<div class="summary-classification" title="${escapeHtml(reason)}">
    <input type="hidden" class="summary-category-input" value="${escapeHtml(evaluated.finalCategory)}" data-auto-category="${escapeHtml(evaluated.finalCategory)}" data-smart-category="${escapeHtml(evaluated.smartCategory)}" data-confidence-percent="${evaluated.confidencePercent}" data-confidence-level="${escapeHtml(evaluated.confidenceLevel)}" data-manual="false">
    <small class="summary-smart-advice ${adviceClass}" title="${escapeHtml(evaluated.advisoryLabel)}">${escapeHtml(smartLabel)}</small>
    <span class="summary-confidence ${adviceClass}">${escapeHtml(confidenceLabel)}</span>
  </div>`;
}

function newMaterialSummaryActions(row) {
  const status = `<span class="summary-status-badge ${statusClass(row.approval_status)}">${escapeHtml(row.approval_status)}</span>`;
  const note = row.approval_note ? `<small title="${escapeHtml(row.approval_note)}">${escapeHtml(row.approval_note)}</small>` : "";
  if (row.approval_status === "待新增") {
    const exported = row.export_file ? '<small>已导出，待主数据同步</small>' : "";
    return `<div class="summary-approval">${status}${exported}<button type="button" class="danger-btn compact-btn" data-summary-action="驳回" data-summary-id="${row.id}">取消</button>${note}</div>`;
  }
  if (row.approval_status === "已驳回") {
    return `<div class="summary-approval">${status}<button type="button" class="icon-btn compact-btn" data-summary-action="恢复待审批" data-summary-id="${row.id}">恢复</button>${note}</div>`;
  }
  return `<div class="summary-approval">${status}${note}</div>`;
}

function summaryRowCheckboxes() {
  return $$("#newMaterialSummaryRows .summary-row-checkbox").filter((checkbox) => !checkbox.disabled);
}

function summaryGroupRowCheckboxes(groupKey) {
  return summaryRowCheckboxes().filter((checkbox) => checkbox.dataset.summaryGroupKey === groupKey);
}

function summaryExportRowCheckboxes() {
  return $$("#newMaterialSummaryArchiveRows .summary-export-row-checkbox").filter((checkbox) => !checkbox.disabled);
}

function summaryExportGroupRowCheckboxes(groupKey) {
  return summaryExportRowCheckboxes().filter((checkbox) => checkbox.dataset.summaryGroupKey === groupKey);
}

function syncNewMaterialSummarySelectionState() {
  const pendingByGroup = new Map();
  const checkboxes = summaryRowCheckboxes();
  checkboxes.forEach((checkbox) => {
    const key = checkbox.dataset.summaryGroupKey;
    if (!pendingByGroup.has(key)) pendingByGroup.set(key, []);
    pendingByGroup.get(key).push(checkbox);
  });
  $$("#newMaterialSummaryRows .summary-group-checkbox").forEach((groupCheckbox) => {
    const checkboxes = pendingByGroup.get(groupCheckbox.dataset.summaryGroupKey) || [];
    const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
    groupCheckbox.disabled = !checkboxes.length;
    groupCheckbox.checked = Boolean(checkboxes.length) && checkedCount === checkboxes.length;
    groupCheckbox.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;
  });
  const selectAll = $("#newMaterialSummarySelectAll");
  if (!selectAll) return;
  const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
  selectAll.disabled = !checkboxes.length;
  selectAll.checked = Boolean(checkboxes.length) && checkedCount === checkboxes.length;
  selectAll.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;

  const archiveIdsByGroup = new Map();
  const exportIds = new Set();
  state.newMaterialSummaryArchiveGroups.forEach((group) => {
    const ids = new Set(group.rows.filter(({ row }) => window.NewMaterialSummaryPolicy.isExportableApprovalStatus(row.approval_status))
      .map(({ row }) => Number(row.id)));
    archiveIdsByGroup.set(group.key, ids);
    ids.forEach((id) => exportIds.add(id));
  });
  const selected = state.newMaterialSummaryArchiveSelected;
  summaryExportRowCheckboxes().forEach((checkbox) => {
    checkbox.checked = selected.has(Number(checkbox.dataset.summaryId));
  });
  $$("#newMaterialSummaryArchiveRows .summary-export-group-checkbox").forEach((groupCheckbox) => {
    const ids = archiveIdsByGroup.get(groupCheckbox.dataset.summaryGroupKey) || new Set();
    const checked = [...ids].filter((id) => selected.has(id)).length;
    groupCheckbox.disabled = !ids.size;
    groupCheckbox.checked = Boolean(ids.size) && checked === ids.size;
    groupCheckbox.indeterminate = checked > 0 && checked < ids.size;
  });
  const archiveSelectAll = $("#newMaterialSummaryArchiveSelectAll");
  if (!archiveSelectAll) return;
  const exportCheckedCount = [...exportIds].filter((id) => selected.has(id)).length;
  archiveSelectAll.disabled = !exportIds.size;
  archiveSelectAll.checked = Boolean(exportIds.size) && exportCheckedCount === exportIds.size;
  archiveSelectAll.indeterminate = exportCheckedCount > 0 && exportCheckedCount < exportIds.size;
  const selectionCount = $("#newMaterialSummaryArchivePager [data-selection-count]");
  if (selectionCount) selectionCount.textContent = `已选 ${selected.size} 项`;
}

function summaryApprovalEntry(rowElement) {
  if (!rowElement) return null;
  const summaryId = Number(rowElement.dataset.summaryRowId || 0);
  const summary = state.newMaterialSummaryRows.find((item) => Number(item.id) === summaryId);
  const codeInput = rowElement.querySelector(".summary-code-input");
  const categoryInput = rowElement.querySelector(".summary-category-input");
  return {
    summary_id: summaryId,
    material_name: summary?.material_name || `记录 ${summaryId}`,
    final_material_code: codeInput?.value.trim() || "",
    final_category_prefix: categoryInput?.value.trim() || "",
    codeInput,
    categoryInput,
  };
}

function isCompleteSummaryMaterialCode(value) {
  return window.NewMaterialSummaryPolicy.isCompleteMaterialCode(value);
}

function updateSummaryClassificationState(rowElement, followMaterialCode = false) {
  if (!rowElement) return;
  const codeInput = rowElement.querySelector(".summary-code-input");
  const categoryInput = rowElement.querySelector(".summary-category-input");
  const advice = rowElement.querySelector(".summary-smart-advice");
  const confidenceBadge = rowElement.querySelector(".summary-confidence");
  if (!codeInput || !categoryInput || !advice) return;
  const codeCategory = window.NewMaterialSummaryPolicy.categoryFromMaterialCode(codeInput.value);
  if (followMaterialCode && codeCategory && categoryInput.dataset.manual !== "true") {
    categoryInput.value = codeCategory;
    categoryInput.dataset.autoCategory = codeCategory;
  }
  const evaluated = window.NewMaterialSummaryPolicy.evaluateClassification({
    materialCode: codeInput.value,
    finalCategory: categoryInput.value,
    smartCategory: categoryInput.dataset.smartCategory,
    confidencePercent: categoryInput.dataset.confidencePercent,
    confidenceLevel: categoryInput.dataset.confidenceLevel,
  });
  const adviceClass = evaluated.advisoryState === "auto"
    ? "ok"
    : evaluated.advisoryState === "mismatch" ? "error" : "warning";
  const text = evaluated.smartCategory ? `智能建议 ${evaluated.smartCategory}` : "暂无智能建议";
  advice.className = `summary-smart-advice ${adviceClass}`;
  advice.textContent = text;
  advice.title = evaluated.advisoryLabel;
  if (confidenceBadge) confidenceBadge.className = `summary-confidence ${adviceClass}`;
  const validation = window.NewMaterialSummaryPolicy.validateApproval({
    materialCode: codeInput.value,
    finalCategory: categoryInput.value,
  });
  if (validation.reason === "category_mismatch") categoryInput.setAttribute("aria-invalid", "true");
  else categoryInput.removeAttribute("aria-invalid");
}

async function refreshSummaryCodeForCategory(rowElement, categoryInput) {
  const summaryId = Number(rowElement?.dataset.summaryRowId || 0);
  const categoryPrefix = categoryInput?.value.trim() || "";
  const codeInput = rowElement?.querySelector(".summary-code-input");
  if (!summaryId || !categoryPrefix || !codeInput) return null;

  const requestToken = `${Date.now()}-${Math.random()}`;
  categoryInput.dataset.codeSuggestionRequest = requestToken;
  codeInput.dataset.suggesting = "true";
  codeInput.setAttribute("aria-busy", "true");
  try {
    const result = await api(
      `/api/new-material-summary/${encodeURIComponent(summaryId)}/code-suggestion?category_prefix=${encodeURIComponent(categoryPrefix)}`,
    );
    if (
      categoryInput.dataset.codeSuggestionRequest !== requestToken
      || categoryInput.value.trim() !== categoryPrefix
    ) return null;

    const summary = state.newMaterialSummaryRows.find((item) => Number(item.id) === summaryId);
    if (summary) {
      summary.category_prefix = result.category_prefix;
      summary.suggested_code = result.suggested_code;
    }
    $$(`[data-summary-row-id="${summaryId}"]`).forEach((matchingRow) => {
      const matchingCodeInput = matchingRow.querySelector(".summary-code-input");
      const matchingCategoryInput = matchingRow.querySelector(".summary-category-input");
      if (matchingCodeInput) matchingCodeInput.value = result.suggested_code;
      if (matchingCategoryInput) {
        matchingCategoryInput.value = result.category_prefix;
        matchingCategoryInput.dataset.manual = "true";
      }
      updateSummaryClassificationState(matchingRow);
    });
    $("#newMaterialSummaryInfo").innerHTML = `<span class="ok">已按分类 ${escapeHtml(result.category_prefix)} 自动生成物料代码 ${escapeHtml(result.suggested_code)}</span>`;
    return result;
  } finally {
    if (categoryInput.dataset.codeSuggestionRequest === requestToken) {
      $$(`[data-summary-row-id="${summaryId}"] .summary-code-input`).forEach((input) => {
        input.dataset.suggesting = "false";
        input.removeAttribute("aria-busy");
      });
    }
  }
}


function newMaterialSummaryRow(row, group, source, { archived = false } = {}) {
  const sourceCode = (source?.material_code || row.source_material_codes || "").split("、")[0];
  const code = row.suggested_code || sourceCode || "";
  const approvalSelectable = !archived && row.approval_status === "待新增";
  const exportSelectable = archived && window.NewMaterialSummaryPolicy.isExportableApprovalStatus(row.approval_status);
  let selectionCell = '<td class="summary-select-cell" aria-hidden="true"></td>';
  if (approvalSelectable) {
    selectionCell = `<td class="summary-select-cell"><input type="checkbox" class="summary-selection-checkbox summary-row-checkbox" data-summary-id="${row.id}" data-summary-group-key="${escapeHtml(group.key)}" aria-label="选择导出 ${escapeHtml(row.material_name || row.suggested_code || "新增物料")}"></td>`;
  } else if (exportSelectable) {
    selectionCell = `<td class="summary-select-cell"><input type="checkbox" class="summary-selection-checkbox summary-export-row-checkbox" data-summary-id="${row.id}" data-summary-group-key="${escapeHtml(group.key)}" aria-label="选择导出 ${escapeHtml(row.material_name || row.suggested_code || "新增物料")}"></td>`;
  }
  return `<tr class="summary-status-${escapeHtml(row.approval_status)}" data-summary-row-id="${row.id}" data-summary-group-key="${escapeHtml(group.key)}">
    ${selectionCell}
    <td class="summary-code-cell"><input class="summary-code-input" list="classificationCategoryOptions" value="${escapeHtml(code)}" placeholder="确认物料代码" title="来源填写：${escapeHtml(sourceCode || "无")}；可输入完整编码或选择分类自动生成编码" ${archived ? "readonly" : ""}>${newMaterialClassificationCell(row, code, { readOnly: archived })}</td>
    ${summaryInformationCell(row, "material_name", "名称", approvalSelectable)}
    ${summaryInformationCell(row, "spec", "规格型号", approvalSelectable)}
    ${summaryInformationCell(row, "product_desc", "描述", approvalSelectable)}
    ${summaryInformationCell(row, "brand", "商品品牌", approvalSelectable)}
    ${summaryInformationCell(row, "product_name", "英文名称", approvalSelectable)}
    ${summaryInformationCell(row, "product_desc_en", "英文描述", approvalSelectable)}
    ${summaryInformationCell(row, "brand_en", "英文品牌", approvalSelectable)}
    ${summaryInformationCell(row, "unit", "单位", approvalSelectable)}
    <td>${newMaterialSummaryActions(row)}</td>
  </tr>`;
}

function summaryInformationCell(row, field, label, editable) {
  const value = String(row[field] ?? "");
  const risk = field === "spec" ? summarySpecRisk(row.spec_risk) : "";
  if (!editable) return `<td title="${escapeHtml(value)}">${escapeHtml(value)}${risk}</td>`;
  const error = state.newMaterialSummarySaveErrors.get(`${row.id}:${field}`);
  return `<td><input class="summary-field-input" data-summary-field="${field}" data-saved-value="${escapeHtml(value)}" aria-label="${label}" title="${escapeHtml(error || value)}" value="${escapeHtml(value)}" ${error ? 'aria-invalid="true"' : ""}>${risk}</td>`;
}

function summarySpecRisk(risk) {
  return risk?.codes?.length
    ? `<small class="summary-smart-advice error" data-summary-spec-risk title="${escapeHtml(risk.message)}">高风险：规格型号重复</small>`
    : "";
}

async function saveSummaryInformation(input) {
  const rowElement = input.closest("[data-summary-row-id]");
  const id = Number(rowElement?.dataset.summaryRowId || 0);
  const field = input.dataset.summaryField;
  const summary = state.newMaterialSummaryRows.find((item) => Number(item.id) === id);
  if (!summary || !field || summary.approval_status !== "待新增") return;
  const value = input.value;
  if (value === input.dataset.savedValue && !state.newMaterialSummarySaveErrors.has(`${id}:${field}`)) return;
  summary[field] = value;
  const previous = state.newMaterialSummarySaves.get(id) || Promise.resolve();
  const save = previous.catch(() => {}).then(async () => {
    const result = await api(`/api/new-material-summary/${id}`, {
      method: "PATCH", body: JSON.stringify({ values: { [field]: value } }),
    });
    if (summary[field] === value) summary[field] = result[field];
    $$(`[data-summary-row-id="${id}"] [data-summary-field="${field}"]`).forEach((matching) => {
      if (matching.value === value || matching !== document.activeElement) matching.value = summary[field];
      matching.dataset.savedValue = result[field];
      matching.title = matching.value;
      matching.removeAttribute("aria-invalid");
    });
    state.newMaterialSummarySaveErrors.delete(`${id}:${field}`);
    if (summary.material_name === result.material_name && summary.spec === result.spec) {
      summary.classification = result.classification;
      $$(`[data-summary-row-id="${id}"] .summary-classification`).forEach((cell) => {
        cell.outerHTML = newMaterialClassificationCell(summary, summary.suggested_code);
      });
    }
    if (summary.spec === result.spec) {
      summary.spec_risk = result.spec_risk;
      $$(`[data-summary-row-id="${id}"] [data-summary-field="spec"]`).forEach((input) => {
        input.parentElement.querySelector("[data-summary-spec-risk]")?.remove();
        const risk = summarySpecRisk(summary.spec_risk);
        if (risk) input.insertAdjacentHTML("afterend", risk);
      });
    }
    $("#newMaterialSummaryInfo").innerHTML = '<span class="ok">物料信息已保存</span>';
    if (["material_name", "product_desc", "brand"].includes(field)) queueSummaryTranslation(summary);
  });
  state.newMaterialSummarySaves.set(id, save);
  input.setAttribute("aria-busy", "true");
  try {
    await save;
  } catch (error) {
    state.newMaterialSummarySaveErrors.set(`${id}:${field}`, error.message);
    $$(`[data-summary-row-id="${id}"] [data-summary-field="${field}"]`).forEach((matching) => {
      matching.setAttribute("aria-invalid", "true");
      matching.title = error.message;
    });
    $("#newMaterialSummaryInfo").innerHTML = `<span class="error">物料信息未保存：${escapeHtml(error.message)}</span>`;
  } finally {
    input.removeAttribute("aria-busy");
    if (state.newMaterialSummarySaves.get(id) === save) state.newMaterialSummarySaves.delete(id);
  }
}

const summaryTranslationQueue = new Set();
const summaryTranslationKeys = new WeakMap();
let summaryTranslationTimer, summaryTranslationBusy = false, summaryTranslationObserver;

function queueSummaryTranslation(row) {
  if (row?.approval_status !== "待新增") return;
  summaryTranslationQueue.add(row);
  if (!summaryTranslationBusy) {
    clearTimeout(summaryTranslationTimer);
    summaryTranslationTimer = setTimeout(translatePendingSummaryRows, 350);
  }
}

function observeSummaryTranslation(body) {
  summaryTranslationObserver?.disconnect();
  summaryTranslationObserver = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      summaryTranslationObserver.unobserve(target);
      queueSummaryTranslation(state.newMaterialSummaryRows.find(row => Number(row.id) === Number(target.dataset.summaryRowId)));
    }
  });
  body.querySelectorAll("[data-summary-row-id]").forEach(row => summaryTranslationObserver.observe(row));
}

async function translatePendingSummaryRows() {
  if (summaryTranslationBusy) return;
  const pairs = window.MaterialTranslation.FIELD_PAIRS;
  const take = [...summaryTranslationQueue].slice(0, 8);
  const pending = take.flatMap(row => {
    summaryTranslationQueue.delete(row);
    if (!state.newMaterialSummaryRows.includes(row) || row.approval_status !== "待新增") return [];
    const fields = pairs.map(({source, target}) => ({
      source, target, field: source === "name" ? "material_name" : source,
    })).filter(({field, target}) => row[field]?.trim() && !row[target]?.trim());
    const item = Object.fromEntries(fields.map(({source, field}) => [source, row[field].trim()]));
    const key = JSON.stringify(item);
    if (!fields.length || summaryTranslationKeys.get(row) === key) return [];
    summaryTranslationKeys.set(row, key);
    return [{row, fields, item}];
  });
  if (!pending.length) {
    if (summaryTranslationQueue.size) summaryTranslationTimer = setTimeout(translatePendingSummaryRows, 0);
    return;
  }
  summaryTranslationBusy = true;
  try {
    const { results } = await api("/api/translate/material-fields", {
      method: "POST", body: JSON.stringify({ items: pending.map(entry => entry.item) }),
      signal: AbortSignal.timeout(45000),
    });
    for (const [index, {row, fields, item}] of pending.entries()) {
      const save = (state.newMaterialSummarySaves.get(row.id) || Promise.resolve()).catch(() => {}).then(async () => {
        if (!state.newMaterialSummaryRows.includes(row) || row.approval_status !== "待新增") return;
        const controls = field => $$(`[data-summary-row-id="${row.id}"] [data-summary-field="${field}"]`);
        const values = {}, expected = {};
        for (const {source, field, target} of fields) {
          const translated = results[index]?.[target]?.trim();
          if (!translated || row[field]?.trim() !== item[source] || row[target]?.trim() ||
              controls(field).some(input => input.value.trim() !== item[source]) ||
              controls(target).some(input => input.value.trim())) continue;
          values[target] = translated;
          expected[field] = row[field];
          expected[target] = "";
        }
        if (!Object.keys(values).length) return;
        const saved = await api(`/api/new-material-summary/${row.id}`, {
          method: "PATCH", body: JSON.stringify({ values, expected }),
        });
        for (const target of Object.keys(values)) {
          if (row[target]?.trim()) continue;
          row[target] = saved[target];
          for (const input of controls(target)) {
            if (!input.value.trim()) input.value = saved[target];
            input.dataset.savedValue = saved[target];
          }
        }
      });
      state.newMaterialSummarySaves.set(row.id, save);
      try { await save; }
      catch { summaryTranslationKeys.delete(row); }
      finally { if (state.newMaterialSummarySaves.get(row.id) === save) state.newMaterialSummarySaves.delete(row.id); }
    }
  } catch {
    pending.forEach(({ row }) => summaryTranslationKeys.delete(row));
    $("#newMaterialSummaryInfo").innerHTML = '<span class="error">部分英文未能自动翻译，原有内容已保留</span>';
  } finally {
    summaryTranslationBusy = false;
    if (summaryTranslationQueue.size) summaryTranslationTimer = setTimeout(translatePendingSummaryRows, 100);
  }
}

async function waitForSummaryEdits() {
  if (document.activeElement?.matches?.(".summary-field-input")) document.activeElement.blur();
  await Promise.allSettled([...state.newMaterialSummarySaves.values()]);
  if (!state.newMaterialSummarySaveErrors.size) return true;
  const message = "存在未保存的物料修改，请修正标红内容后重试";
  $("#newMaterialSummaryInfo").innerHTML = `<span class="error">${message}</span>`;
  alert(message);
  return false;
}

function newMaterialSummaryTableRows(rows, { archived = false, toolState = null, pageGroups = null } = {}) {
  const allGroups = newMaterialSummaryGroups(rows);
  const groups = pageGroups || (toolState && window.NewMaterialSummaryTableTools
    ? window.NewMaterialSummaryTableTools.apply(allGroups, toolState)
    : allGroups);
  return groups.length ? groups.map((group) => {
    const archiveExportable = archived && group.rows.some(({ row }) => (
      window.NewMaterialSummaryPolicy.isExportableApprovalStatus(row.approval_status)
    ));
    const groupSelection = archived
      ? (archiveExportable ? `<label class="summary-group-select">
          <input type="checkbox" class="summary-selection-checkbox summary-export-group-checkbox" data-summary-group-key="${escapeHtml(group.key)}" aria-label="选择申请单 ${escapeHtml(group.applicationNo)} 的全部可导出物料">
        </label>` : "")
      : `<label class="summary-group-select">
          <input type="checkbox" class="summary-selection-checkbox summary-group-checkbox" data-summary-group-key="${escapeHtml(group.key)}" aria-label="选择申请单 ${escapeHtml(group.applicationNo)} 的全部待新增物料">
        </label>`;
    const groupReject = !archived && group.sourceKeys.size
      ? `<button type="button" class="danger-btn compact-btn summary-group-reject-btn" data-summary-group-action="驳回" data-summary-source-keys="${escapeHtml(encodeURIComponent(JSON.stringify([...group.sourceKeys])))}" data-summary-ids="${escapeHtml(encodeURIComponent(JSON.stringify([...group.summaryIds])))}">整单驳回</button>`
      : "";
    return `
    <tr class="new-material-summary-order-row">
      <td colspan="11">
        ${groupSelection}
        <span class="source-badge source-${escapeHtml(group.sourceType)}">${escapeHtml(group.sourceLabel)}</span>
        ${newMaterialApplicationLink(group)}
        <span>申请人：${escapeHtml(group.applicant || "未填写")}</span>
        <span>${escapeHtml(group.rows.length)} 项新增物料</span>
        ${groupReject}
      </td>
    </tr>
    ${group.rows.map(({ row, source }) => newMaterialSummaryRow(row, group, source, { archived })).join("")}
  `;
  }).join("") : `<tr><td colspan="11" class="empty-state">${toolState?.filters?.size ? "当前筛选无匹配项" : archived ? "暂无记录" : "暂无待新增物料"}</td></tr>`;
}

function renderNewMaterialSummary(rows, status = "") {
  const body = $("#newMaterialSummaryRows");
  const archiveBody = $("#newMaterialSummaryArchiveRows");
  const pendingWrap = $("#newMaterialSummaryPendingWrap");
  const archive = $("#newMaterialSummaryArchive");
  if (!body || !archiveBody || !pendingWrap || !archive) return;
  const partition = window.NewMaterialSummaryPolicy.partitionApprovalRows(rows);
  body.innerHTML = newMaterialSummaryTableRows(partition.pending, {
    toolState: state.newMaterialSummaryTableTools.pending,
  });
  observeSummaryTranslation(body);
  $("#newMaterialSummaryPendingCount").textContent = `${partition.pending.length} 项`;
  $("#newMaterialSummaryArchiveCount").textContent = `${partition.archived.length} 项`;
  pendingWrap.hidden = Boolean(status && status !== "待新增");
  $("#newMaterialSummaryArchiveTitle").textContent = status && !["待新增", "已新增"].includes(status) ? "异常记录" : "已新增记录";
  archive.hidden = status === "待新增";
  if (archive.hidden) {
    archive.open = false;
  } else if (archive.dataset.status !== status) {
    archive.open = Boolean(status && status !== "待新增");
  }
  archive.dataset.status = status;
  state.newMaterialSummaryArchiveDirty = true;
  if (archive.open) renderNewMaterialSummaryArchive();
  else archiveBody.replaceChildren();
  syncNewMaterialSummarySelectionState();
}

function renderNewMaterialSummaryArchive() {
  if (!state.newMaterialSummaryArchiveDirty) return;
  const partition = window.NewMaterialSummaryPolicy.partitionApprovalRows(state.newMaterialSummaryRows);
  state.newMaterialSummaryArchiveGroups = window.NewMaterialSummaryTableTools.apply(
    newMaterialSummaryGroups(partition.archived), state.newMaterialSummaryTableTools.archive,
  );
  const result = window.NewMaterialSummaryTableTools.pageGroups(state.newMaterialSummaryArchiveGroups,
    state.newMaterialSummaryArchivePage, state.newMaterialSummaryArchivePageSize);
  state.newMaterialSummaryArchivePage = result.page;
  $("#newMaterialSummaryArchiveRows").innerHTML = newMaterialSummaryTableRows([], {
    archived: true, toolState: state.newMaterialSummaryTableTools.archive, pageGroups: result.groups,
  });
  const pager = $("#newMaterialSummaryArchivePager");
  pager.innerHTML = `<span>共 ${result.total} 行 · ${result.page} / ${result.pages} 页</span>
    <label class="pagination-size-label">每页 <select class="pagination-size" aria-label="已新增每页行数">${[50, 100, 200].map((size) => `<option value="${size}"${size === state.newMaterialSummaryArchivePageSize ? " selected" : ""}>${size}</option>`).join("")}</select> 行</label>
    <button class="icon-btn" type="button" data-prev ${result.page <= 1 ? "disabled" : ""}>上一页</button>
    <button class="icon-btn" type="button" data-next ${result.page >= result.pages ? "disabled" : ""}>下一页</button>
    <span data-selection-count></span><button class="icon-btn" type="button" data-clear-selection>清空勾选</button>`;
  state.newMaterialSummaryArchiveDirty = false;
  syncNewMaterialSummarySelectionState();
}

async function loadNewMaterialSummary() {
  if (!await waitForSummaryEdits()) return;
  const body = $("#newMaterialSummaryRows");
  if (!body) return;
  const status = $("#newMaterialSummaryStatus")?.value || "";
  const query = $("#newMaterialSummarySearch")?.value.trim() || "";
  const params = new URLSearchParams({ compact: "true" });
  if (status) params.set("status", status);
  if (query) params.set("query", query);
  const received = await api(`/api/new-material-summary${params.size ? `?${params}` : ""}`);
  const rows = status ? received : received.filter((row) => ["待新增", "已新增"].includes(row.approval_status));
  state.newMaterialSummaryRows = rows;
  state.newMaterialSummaryArchivePage = 1;
  state.newMaterialSummaryArchiveGroups = [];
  state.newMaterialSummaryArchiveSelected.clear();
  renderNewMaterialSummary(rows, status);
  const partition = window.NewMaterialSummaryPolicy.partitionApprovalRows(rows);
  const applicationCount = newMaterialSummaryGroups(rows).length;
  $("#newMaterialSummaryInfo").innerHTML = `共 <strong>${rows.length}</strong> 项、关联 <strong>${applicationCount}</strong> 个申请单，待新增 <strong>${partition.pending.length}</strong> 项，${status && !["待新增", "已新增"].includes(status) ? "异常记录" : "已新增"} <strong>${partition.archived.length}</strong> 项`;
  return rows;
}

async function loadNewMaterialSummaryConfig() {
  const config = await api("/api/new-material-summary/config");
  state.newMaterialSummaryConfig = config;
  return config;
}


async function syncNewMaterialSummary() {
  if (!await waitForSummaryEdits()) return;
  $("#newMaterialSummaryInfo").innerHTML = '<span class="warning">正在从需求单、手动记录和已导入模板刷新新增物料...</span>';
  const result = await api("/api/new-material-summary/sync", { method: "POST" });
  await loadNewMaterialSummary();
  $("#newMaterialSummaryInfo").innerHTML = `<span class="ok">刷新完成：同步数据库来源 ${escapeHtml(result.source_lines)} 行，合并为 ${escapeHtml(result.summary_count)} 项；新增 ${escapeHtml(result.created)} 项，更新 ${escapeHtml(result.updated)} 项。主动导入的模板记录继续保留。</span>`;
}


async function exportPendingNewMaterials() {
  if (!await waitForSummaryEdits()) return;
  const entries = [...new Map(summaryRowCheckboxes().filter((checkbox) => checkbox.checked)
    .map((checkbox) => summaryApprovalEntry(checkbox.closest("[data-summary-row-id]")))
    .filter(Boolean).map((entry) => [entry.summary_id, entry])).values()];
  if (!entries.length) throw new Error("请先勾选待新增物料");
  if (entries.some((entry) => entry.codeInput?.dataset.suggesting === "true")) throw new Error("物料代码正在生成，请稍后导出");
  for (const entry of entries) {
    const validation = window.NewMaterialSummaryPolicy.validateApproval({materialCode: entry.final_material_code, finalCategory: entry.final_category_prefix});
    if (!validation.valid) {
      entry.codeInput?.setAttribute("aria-invalid", "true");
      entry.codeInput?.focus();
      throw new Error(`${entry.material_name}：请核对完整物料代码和所属分类`);
    }
  }
  const selectedIds = entries.map((entry) => entry.summary_id);
  $("#newMaterialSummaryInfo").innerHTML = `<span class="warning">正在导出选中的 ${selectedIds.length} 项物料并逐列校验...</span>`;
  const result = await api("/api/new-material-summary/kingdee-export", {
    method: "POST",
    body: JSON.stringify({ summary_ids: selectedIds, items: entries.map(({summary_id, final_material_code, final_category_prefix}) => ({summary_id, final_material_code, final_category_prefix})) }),
  });
  await loadNewMaterialSummary();
  $("#newMaterialSummaryInfo").innerHTML = `<span class="ok">已导出 ${escapeHtml(result.rows)} 项至 ${escapeHtml(result.file)}；仍为待新增，金蝶物料主数据同步后自动归档。</span>`;
}

async function waitForKingdeeImportJob(jobId) {
  const resultBox = $("#newMaterialSummaryInfo");
  for (let attempt = 0; attempt < 150; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const job = await api(`/api/new-material-summary/kingdee-import/${encodeURIComponent(jobId)}`);
    if (job.status === "task_executed") {
      resultBox.innerHTML = `<span class="ok">${escapeHtml(job.note)}</span> 本次 ${escapeHtml(job.rows)} 项；BOS任务已触发，仍需在金蝶物料列表刷新核对。`;
      return job;
    }
    if (job.status === "task_sent_unverified") {
      resultBox.innerHTML = `<span class="warning">${escapeHtml(job.note)}</span> 本次 ${escapeHtml(job.rows)} 项；请以BOS任务结果和金蝶物料列表为准。`;
      return job;
    }
    if (job.status === "failed") {
      throw new Error(job.note || "金蝶BOS物料导入任务失败");
    }
    resultBox.innerHTML = `<span class="warning">${escapeHtml(job.note || "金蝶BOS物料导入任务处理中...")}</span>`;
  }
  throw new Error("等待金蝶BOS登录或任务执行超时，请检查金蝶窗口后重试");
}

async function runKingdeeNewMaterialImport() {
  await loadNewMaterialSummaryConfig();
  if (!confirm("将调用金蝶BOS现有“物料导入”任务并写入金蝶。请确认物料.XLS已核对，是否继续？")) return;
  let loginPassword = "";
  if (!state.newMaterialSummaryConfig?.password_saved) {
    loginPassword = prompt("请输入金蝶BOS登录密码", "");
    if (loginPassword === null) return;
    if (!loginPassword) throw new Error("请输入金蝶BOS登录密码");
  }
  const button = $("#kingdeeCreateMaterialsBtn");
  if (button?.dataset.running === "1") return;
  if (button) {
    button.dataset.running = "1";
    button.disabled = true;
  }
  try {
    $("#newMaterialSummaryInfo").innerHTML = '<span class="warning">正在校验物料.XLS并启动金蝶KIS客户端工具包...</span>';
    const result = await api("/api/new-material-summary/kingdee-import", {
      method: "POST",
      body: JSON.stringify({
        launch_importer: true,
        login_password: loginPassword,
      }),
    });
    state.newMaterialSummaryConfig = {
      ...(state.newMaterialSummaryConfig || {}),
      password_saved: true,
    };
    if (!result.job_id) throw new Error("金蝶BOS导入任务未成功创建");
    $("#newMaterialSummaryInfo").innerHTML = `<span class="warning">已校验 ${escapeHtml(result.rows)} 项。正在登录金蝶BOS，并依次选择“基础资料”→“物料导入”→“执行交换任务”。</span>`;
    await waitForKingdeeImportJob(result.job_id);
  } finally {
    if (button) {
      button.dataset.running = "0";
      button.disabled = false;
    }
  }
}

async function decideNewMaterialSummary(button) {
  if (!await waitForSummaryEdits()) return;
  const summaryId = button.dataset.summaryId;
  const action = button.dataset.summaryAction;
  const row = button.closest("[data-summary-row-id]");
  const note = prompt(action === "驳回" ? "请输入驳回原因" : "审批备注（可留空）", "");
  if (note === null) return;
  const result = await api(`/api/new-material-summary/${encodeURIComponent(summaryId)}/decision`, {
    method: "POST",
    body: JSON.stringify({
      action,
      operator: "物料管理员",
      note,
      final_material_code: row?.querySelector(".summary-code-input")?.value.trim() || "",
      final_category_prefix: row?.querySelector(".summary-category-input")?.value.trim() || "",
    }),
  });
  await loadNewMaterialSummary();
  if (result.cleaned_notice) {
    $("#newMaterialSummaryInfo").innerHTML = `<span class="ok">${escapeHtml(result.cleaned_notice)}</span>`;
  }
}

function newMaterialSummaryGroupValues(value) {
  try {
    const parsed = JSON.parse(decodeURIComponent(value || ""));
    return Array.isArray(parsed) ? parsed : [];
  } catch (_error) {
    return [];
  }
}

async function rejectNewMaterialSummaryGroup(button) {
  const sourceKeys = newMaterialSummaryGroupValues(button.dataset.summarySourceKeys)
    .map((value) => String(value || "").trim())
    .filter(Boolean);
  const summaryIds = newMaterialSummaryGroupValues(button.dataset.summaryIds)
    .map((value) => Number(value || 0))
    .filter(Boolean);
  if (!sourceKeys.length || !summaryIds.length) throw new Error("未找到该申请单的待新增物料");
  const note = prompt("请输入整单驳回原因", "");
  if (note === null) return;
  if (!note.trim()) throw new Error("整单驳回必须填写原因");
  if (!confirm(`确认驳回该申请单的 ${summaryIds.length} 项新增物料任务？`)) return;
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "驳回中...";
  try {
    const result = await api("/api/new-material-summary/group-decision", {
      method: "POST",
      body: JSON.stringify({
        action: "驳回",
        operator: "物料管理员",
        note: note.trim(),
        source_keys: sourceKeys,
        summary_ids: summaryIds,
      }),
    });
    await loadNewMaterialSummary();
    const shared = result.retained_shared_count
      ? `；其中 ${result.retained_shared_count} 项仍有其他有效申请，继续保留待新增`
      : "";
    $("#newMaterialSummaryInfo").innerHTML = `<span class="ok">申请单 ${escapeHtml(result.application_no || "")} 已整单驳回 ${escapeHtml(result.rejected_source_count)} 项${escapeHtml(shared)}</span>`;
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

function suggestionCanConfirm(data) {
  return data && data.status === "可用";
}

function batchSuggestRowTemplate() {
  return `
    <tr>
      ${BATCH_SUGGEST_FIELDS.map(([field, placeholder]) => field === "category_prefix"
        ? `<td class="batch-category-cell" data-label="${escapeHtml(BATCH_SUGGEST_LABELS[field])}"><div data-category-cascade></div></td>`
        : `<td data-label="${escapeHtml(BATCH_SUGGEST_LABELS[field] || field)}"><input name="${escapeHtml(field)}" placeholder="${escapeHtml(placeholder)}"></td>`
      ).join("")}
      <td class="suggest-code-cell" data-label="建议编码"></td>
      <td class="suggest-status-cell" data-label="状态"></td>
      <td class="empty-char-cell" data-label="空字符"></td>
      <td class="naming-rule-cell" data-label="命名规律"></td>
      <td class="suggest-warning-cell" data-label="提示"></td>
    </tr>
  `;
}

function initBatchCategoryCascade(row, value = "") {
  const host = row.querySelector("[data-category-cascade]");
  if (!host) return null;
  const controller = window.CategoryCascade.attach(host, {
    source: batchCategorySource,
    value,
    onChange: () => markBatchSuggestPending(row),
    onError: (error) => setBatchSuggestStatus(`分类选项加载失败：${error.message}`, "error"),
  });
  row.batchCategoryCascade = controller;
  return controller;
}

async function refreshBatchCategoryCascades() {
  const rows = $$("#batchSuggestRows tr");
  await Promise.all(rows.map((row) => {
    const value = row.querySelector('input[name="category_prefix"]')?.value || "";
    const controller = row.batchCategoryCascade || initBatchCategoryCascade(row, value);
    return controller?.setValue(value) || Promise.resolve();
  }));
}

function ensureBatchSuggestRows(count = 5) {
  const body = $("#batchSuggestRows");
  if (!body) return;
  while (body.children.length < count) {
    appendBatchSuggestRow();
  }
  bindBatchSuggestInputs();
}

function appendBatchSuggestRow(payload = {}) {
  const body = $("#batchSuggestRows");
  body.insertAdjacentHTML("beforeend", batchSuggestRowTemplate());
  const row = body.lastElementChild;
  setBatchRowValues(row, payload);
  initBatchCategoryCascade(row, payload.category_prefix || "");
  bindBatchSuggestInputs();
  return row;
}

function addBatchSuggestRow() {
  appendBatchSuggestRow();
}

function bindBatchSuggestInputs() {
  $$('#batchSuggestRows input[name]:not([type="hidden"]), #batchSuggestRows select[name]').forEach((input) => {
    if (input.dataset.boundSuggest) return;
    input.dataset.boundSuggest = "1";
    const markPending = () => {
      const row = input.closest("tr");
      if (row) markBatchSuggestPending(row);
    };
    input.addEventListener("input", markPending);
    input.addEventListener("change", markPending);
  });
  $$("#batchSuggestRows tr").forEach((row) => {
    window.MaterialTranslation.bindScope(row, { api, auto: false });
  });
}

function setBatchRowValues(row, payload = {}) {
  row.querySelectorAll("input[name], select[name]").forEach((input) => {
    if (Object.hasOwn(payload, input.name)) {
      input.value = payload[input.name] ?? "";
    }
  });
}

function clearBatchSuggestRows() {
  $("#batchSuggestRows").innerHTML = "";
  ensureBatchSuggestRows();
}

function batchRowPayload(row) {
  const payload = {};
  row.querySelectorAll("input[name], select[name]").forEach((input) => {
    payload[input.name] = input.value;
  });
  if (MATERIAL_SCOPE_ATTR) {
    payload.material_attr = MATERIAL_SCOPE_ATTR;
  } else if (!String(payload.material_attr || "").trim()) {
    payload.material_attr = "外购";
  }
  payload.unit = String(payload.unit || "").trim() || DEFAULT_MATERIAL_UNIT;
  return payload;
}

function rowHasAnyValue(payload) {
  return Object.entries(payload).some(([key, value]) => !["material_attr", "unit"].includes(key) && String(value || "").trim());
}

function clearBatchResultCells(row) {
  row.querySelector(".suggest-code-cell").textContent = "";
  row.querySelector(".suggest-status-cell").textContent = "";
  row.querySelector(".empty-char-cell").textContent = "";
  row.querySelector(".naming-rule-cell").textContent = "";
  row.querySelector(".suggest-warning-cell").textContent = "";
}

function markBatchSuggestPending(row) {
  clearTimeout(window.batchMaterialSuggestTimer);
  clearBatchResultCells(row);
  if (!rowHasAnyValue(batchRowPayload(row))) return;
  row.querySelector(".suggest-status-cell").innerHTML = '<span class="warning">待生成</span>';
  row.querySelector(".suggest-warning-cell").innerHTML = '<span class="muted-text">信息已修改，请点击“生成建议”统一处理</span>';
}

function setBatchSuggestStatus(message, kind = "info") {
  const node = $("#batchSuggestStatus");
  if (!node) return;
  const className = kind === "error" ? "error" : kind === "ok" ? "ok" : kind === "warning" ? "warning" : "muted-text";
  node.innerHTML = `<span class="${className}">${escapeHtml(message)}</span>`;
}

function scheduleBatchSuggest() {
  clearTimeout(window.batchMaterialSuggestTimer);
  window.batchMaterialSuggestTimer = setTimeout(() => {
    runBatchSuggest({ silent: true }).catch((error) => {
      $("#importInfo").textContent = `批量建议失败：${error.message}`;
      setBatchSuggestStatus(`批量建议失败：${error.message}`, "error");
    });
  }, 450);
}

function renderBatchSuggestion(row, result) {
  const emptyWarnings = result.empty_char_warnings || [];
  const naming = result.naming_rule || {};
  const inference = result.category_inference || {};
  const categoryInput = row.querySelector('input[name="category_prefix"]');
  if (inference.applied && result.category?.prefix && categoryInput) {
    const title = inference.message || `已匹配到细分分类：${result.category.prefix}`;
    categoryInput.value = result.category.prefix;
    categoryInput.title = title;
    row.batchCategoryCascade?.setValue(result.category.prefix).catch(() => {});
  }
  row.querySelector(".suggest-code-cell").innerHTML = result.suggested_code
    ? `<span class="suggestion-code compact-code">${escapeHtml(result.suggested_code)}</span>`
    : "";
  const riskSummary = window.SuggestionMessages.buildRiskAssessmentSummary(result);
  row.querySelector(".suggest-status-cell").innerHTML = `
    <span class="${statusClass(result.status)}">${escapeHtml(result.status)}</span>
    ${riskSummary ? `<div class="${statusClass(result.risk_assessment?.level)}">${escapeHtml(riskSummary)}</div>` : ""}
  `;
  row.querySelector(".empty-char-cell").innerHTML = emptyWarnings.length
    ? `<span class="warning">${emptyWarnings.map(escapeHtml).join("；")}</span>`
    : `<span class="ok">无</span>`;
  row.querySelector(".naming-rule-cell").innerHTML = `
    <span class="${statusClass(naming.status)}">${escapeHtml(naming.status || "未检查")}</span>
    ${naming.message ? `<div class="muted-text">${escapeHtml(naming.message)}</div>` : ""}
    ${naming.examples?.length ? `<div class="muted-text">参考：${naming.examples.slice(0, 3).map(escapeHtml).join("、")}</div>` : ""}
  `;
  const messages = window.SuggestionMessages.buildBatchSuggestionMessages(result);
  row.querySelector(".suggest-warning-cell").innerHTML = messages.length
    ? renderSuggestionMessages(messages)
    : `<span class="ok">可继续</span>`;
}

async function runBatchSuggest({ silent = false } = {}) {
  const rows = $$("#batchSuggestRows tr");
  const activeRows = [];
  rows.forEach((row) => {
    const payload = batchRowPayload(row);
    if (!rowHasAnyValue(payload)) {
      clearBatchResultCells(row);
      return;
    }
    activeRows.push({ row, payload });
  });
  if (!activeRows.length) {
    if (!silent) setBatchSuggestStatus("请先手动填写至少一行物料信息，或先导入 Excel 后再生成建议。", "warning");
    return;
  }
  if (!silent) setBatchSuggestStatus(`正在翻译并生成 ${activeRows.length} 行编码建议...`, "info");
  await window.MaterialTranslation.translateScopes(activeRows.map((item) => item.row), { api });
  activeRows.forEach((item) => {
    item.payload = batchRowPayload(item.row);
  });
  const result = await api("/api/suggest/materials/batch", {
    method: "POST",
    body: JSON.stringify({ items: activeRows.map((item) => item.payload) }),
  });
  result.results.forEach((item, index) => {
    const row = activeRows[index]?.row;
    if (row) renderBatchSuggestion(row, item);
  });
  if (!silent) setBatchSuggestStatus(`已生成 ${result.total || activeRows.length} 行编码建议。`, "ok");
}

async function renderBatchSuggestImport(data) {
  const body = $("#batchSuggestRows");
  body.innerHTML = "";
  const rows = (data.items || []).map((item) => appendBatchSuggestRow(item));
  if (!rows.length) {
    ensureBatchSuggestRows();
    setBatchSuggestStatus("导入表未读取到可生成建议的数据", "warning");
    $("#importInfo").textContent = "导入表未读取到可生成建议的数据";
    return;
  }
  setBatchSuggestStatus(`已读取 ${rows.length} 行，正在翻译并生成编码建议...`, "info");
  await runBatchSuggest({ silent: true });
  const message = `已从 ${data.filename || "Excel"} 导入 ${data.total || rows.length} 行，并生成编码建议`;
  setBatchSuggestStatus(message, "ok");
  $("#importInfo").textContent = message;
}

async function loadCodexBatchSuggestStaging() {
  setBatchSuggestStatus("正在读取Codex中转数据并生成编码建议...", "info");
  $("#importInfo").textContent = "正在读取Codex中转数据";
  const path = MATERIAL_SCOPE_ATTR
    ? `/api/suggest/materials/codex-staging?material_attr=${encodeURIComponent(MATERIAL_SCOPE_ATTR)}`
    : "/api/suggest/materials/codex-staging";
  const data = await api(path, { method: "POST" });
  await renderBatchSuggestImport(data);
}

async function loadBatchSuggestTransfer() {
  const transferId = $("#batchSuggestTransferSelect")?.value || "";
  if (!transferId) {
    setBatchSuggestStatus("请先选择文件中转模块生成的编码建议文件。", "warning");
    return;
  }
  setBatchSuggestStatus("正在读取中转文件并生成编码建议...", "info");
  const path = MATERIAL_SCOPE_ATTR
    ? `/api/suggest/materials/from-transfer/${encodeURIComponent(transferId)}?material_attr=${encodeURIComponent(MATERIAL_SCOPE_ATTR)}`
    : `/api/suggest/materials/from-transfer/${encodeURIComponent(transferId)}`;
  const data = await api(path, { method: "POST" });
  await renderBatchSuggestImport(data);
}

async function importBatchSuggestPaste() {
  const node = $("#batchSuggestPasteText");
  const text = node?.value || "";
  if (!text.trim()) {
    setBatchSuggestStatus("请先从 Excel/WPS 复制表格内容并粘贴到文本框。", "warning");
    return;
  }
  if (!window.MaterialSuggestPaste?.parse) {
    setBatchSuggestStatus("粘贴解析模块未加载，请刷新页面后重试。", "error");
    return;
  }
  const data = window.MaterialSuggestPaste.parse(text, {
    filename: "粘贴内容",
    defaultMaterialAttr: MATERIAL_SCOPE_ATTR || "外购",
  });
  if (!data.items.length) {
    setBatchSuggestStatus(data.warnings?.join("；") || "未解析到可用物料行。", "warning");
    return;
  }
  await renderBatchSuggestImport(data);
  const warningText = data.warnings?.length ? `（${data.warnings.join("；")}）` : "";
  setBatchSuggestStatus(`已从粘贴内容导入 ${data.items.length} 行，并生成编码建议${warningText}`, data.warnings?.length ? "warning" : "ok");
  $("#importInfo").textContent = `粘贴导入编码建议：${data.items.length} 行`;
}

function clearBatchSuggestPaste() {
  const node = $("#batchSuggestPasteText");
  if (node) node.value = "";
  setBatchSuggestStatus("粘贴区已清空，可继续手动填写、导入 Excel 或重新粘贴。", "info");
}

async function suggestMaterial(event) {
  event.preventDefault();
  const form = event.currentTarget;
  await window.MaterialTranslation.translateScopes([form], { api });
  const payload = materialSuggestPayload(form);
  const data = await api("/api/suggest/material", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if (data.category_inference?.applied && data.category?.prefix) {
    await state.materialCategoryCascade?.setValue(data.category.prefix);
  }
  state.latestMaterialSuggestion = { payload, data };
  renderSuggestion("#materialSuggestion", data);
}

async function suggestCategory(event) {
  event.preventDefault();
  const payload = formData(event.currentTarget);
  const data = await api("/api/suggest/category", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  state.latestCategorySuggestion = { payload, data };
  renderSuggestion("#categorySuggestion", data);
}

async function confirmMaterial() {
  const form = $("#materialForm");
  await window.MaterialTranslation.translateScopes([form], { api });
  const payload = materialSuggestPayload(form);
  if (state.editingMaterialCode) {
    if (!confirm(`确认修改物料 ${state.editingMaterialCode} 并保存修改记录？`)) return;
    const item = await api(`/api/materials/${encodeURIComponent(state.editingMaterialCode)}`, {
      method: "PUT",
      body: JSON.stringify({ ...payload, force: true, source_method: "手动修改" }),
    });
    cancelMaterialEdit();
    $("#materialSuggestion").innerHTML = `<div class="ok">已修改：${escapeHtml(item.code)} ${escapeHtml(item.name)}</div>`;
    await loadAll();
    return;
  }
  const suggested = state.latestMaterialSuggestion?.data?.suggested_code || "";
  if (!suggested || suggested === "已用完") {
    alert("请先生成可用的新物料编码建议。");
    return;
  }
  if (!suggestionCanConfirm(state.latestMaterialSuggestion?.data)) {
    alert("当前建议结果不是“可用”，请先处理重复、缺失、空字符或归类需确认的问题后再新增。");
    return;
  }
  if (!confirm(`确认新增物料编码 ${suggested} 并写入后台数据库？`)) return;
  try {
    const item = await api("/api/materials", {
      method: "POST",
      body: JSON.stringify({ ...payload, code: suggested, force: false }),
    });
    $("#materialSuggestion").innerHTML = `<div class="ok">已入库：${escapeHtml(item.code)} ${escapeHtml(item.name)}</div>`;
    await loadAll();
  } catch (error) {
    $("#materialSuggestion").innerHTML = `<div class="error">新增失败：${escapeHtml(error.message)}</div>`;
  }
}

async function confirmCategory() {
  const payload = formData($("#categoryForm"));
  if (state.editingCategoryPrefix) {
    if (!confirm(`确认修改分类 ${state.editingCategoryPrefix} 并保存修改记录？`)) return;
    const item = await api(`/api/categories/${encodeURIComponent(state.editingCategoryPrefix)}`, {
      method: "PUT",
      body: JSON.stringify({ ...payload, source_method: "手动修改" }),
    });
    cancelCategoryEdit();
    $("#categorySuggestion").innerHTML = `<div class="ok">已修改：${escapeHtml(item.prefix)} ${escapeHtml(item.name)}</div>`;
    await loadAll();
    return;
  }
  const suggested = state.latestCategorySuggestion?.data?.suggested_prefix || "";
  if (!suggested || suggested === "已用完") {
    alert("请先生成可用的新分类编码建议。");
    return;
  }
  if (!suggestionCanConfirm(state.latestCategorySuggestion?.data)) {
    alert("当前分类建议结果不是“可用”，请先处理重复或需确认的分类后再新增。");
    return;
  }
  if (!confirm(`确认新增分类 ${suggested} 并写入后台数据库？`)) return;
  try {
    const item = await api("/api/categories", {
      method: "POST",
      body: JSON.stringify({ ...payload, force: false }),
    });
    $("#categorySuggestion").innerHTML = `<div class="ok">已入库：${escapeHtml(item.prefix)} ${escapeHtml(item.name)}</div>`;
    await loadAll();
  } catch (error) {
    $("#categorySuggestion").innerHTML = `<div class="error">新增失败：${escapeHtml(error.message)}</div>`;
  }
}

function parseLines(text) {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

function splitLine(line) {
  return line.includes("\t") ? line.split("\t") : line.split(",");
}

function parseCategoryBatch() {
  return parseLines($("#batchCategoryText").value)
    .filter((line) => !line.includes("上级分类前缀"))
    .map((line) => {
      const [parent_prefix = "", name = "", code_segment = ""] = splitLine(line).map((item) => item.trim());
      return { parent_prefix, name, code_segment, force: true };
    });
}

function parseMaterialBatch() {
  return parseLines($("#batchMaterialText").value)
    .filter((line) => !line.includes("分类前缀"))
    .map((line) => {
      const parts = splitLine(line).map((item) => item.trim());
      return {
        category_prefix: parts[0] || "",
        name: parts[1] || "",
        spec: parts[2] || "",
        brand: parts[3] || "",
        product_desc: parts[4] || "",
        product_name: parts[5] || "",
        brand_en: parts[6] || "",
        product_desc_en: parts[7] || "",
        material_attr: parts[8] || MATERIAL_SCOPE_ATTR || "",
        unit: parts[9] || "",
        material_status: parts[10] || "使用中",
        code: parts[11] || "",
        force: true,
      };
    });
}

async function batchCreateCategories() {
  const items = parseCategoryBatch();
  if (!items.length) return renderBatchResult({ total: 0, success: 0, failed: 0, results: [] });
  const result = await api("/api/batch/categories", {
    method: "POST",
    body: JSON.stringify({ items, force: true }),
  });
  renderBatchResult(result);
  await loadAll();
}

async function batchCreateMaterials() {
  const items = parseMaterialBatch();
  if (!items.length) return renderBatchResult({ total: 0, success: 0, failed: 0, results: [] });
  const result = await api("/api/batch/materials", {
    method: "POST",
    body: JSON.stringify({ items, force: true }),
  });
  rememberLatestBatchMaterialCodes(result);
  renderBatchResult(result);
  await loadAll();
}

async function importBatchTransferWorkbook() {
  const transferId = $("#batchImportTransferSelect")?.value || "";
  if (!transferId) {
    $("#batchResult").innerHTML = `<span class="warning">请先选择文件中转模块生成的批量新增文件</span>`;
    return;
  }
  $("#batchResult").textContent = "正在导入中转文件...";
  const result = await api(`/api/batch/import-transfer/${encodeURIComponent(transferId)}?force=true`, {
    method: "POST",
  });
  rememberLatestBatchMaterialCodes(result.materials);
  renderBatchResult({
    total: (result.categories.total || 0) + (result.materials.total || 0),
    success: (result.categories.success || 0) + (result.materials.success || 0),
    failed: (result.categories.failed || 0) + (result.materials.failed || 0),
    results: [
      ...result.categories.results.map((row) => ({ ...row, row: `类型-${row.row}` })),
      ...result.materials.results.map((row) => ({ ...row, row: `物料-${row.row}` })),
    ],
  });
  await loadAll();
}

function renderBatchResult(result) {
  $("#batchResult").innerHTML = `
    <div><strong>合计 ${escapeHtml(result.total)} 条，成功 ${escapeHtml(result.success)} 条，失败 ${escapeHtml(result.failed)} 条</strong></div>
    ${result.results?.length ? `
      <ul class="mini-list">
        ${result.results.map((row) => `
          <li class="${row.ok ? "ok" : "error"}">第 ${escapeHtml(row.row)} 行：${row.ok ? "成功" : escapeHtml(JSON.stringify(row.error))}</li>
        `).join("")}
      </ul>
    ` : ""}
  `;
}

function updateBatchPurchaseExportButton() {
  const button = $("#exportBatchPurchaseBtn");
  if (!button) return;
  const count = state.latestBatchMaterialCodes.length;
  button.disabled = count === 0;
  button.textContent = count ? `导出本批请购单（${count}）` : "导出本批请购单";
  button.title = count ? `按采购申请模板导出本批成功新增的 ${count} 个物料代码` : "完成批量新增后可导出";
}

function rememberLatestBatchMaterialCodes(result) {
  const codes = (result?.results || [])
    .filter((row) => row.ok && row.item?.code)
    .map((row) => String(row.item.code).trim())
    .filter(Boolean);
  state.latestBatchMaterialCodes = [...new Set(codes)];
  localStorage.setItem(LATEST_BATCH_MATERIAL_CODES_KEY, JSON.stringify(state.latestBatchMaterialCodes));
  updateBatchPurchaseExportButton();
}

function restoreLatestBatchMaterialCodes() {
  try {
    const values = JSON.parse(localStorage.getItem(LATEST_BATCH_MATERIAL_CODES_KEY) || "[]");
    state.latestBatchMaterialCodes = Array.isArray(values) ? values.map(String).filter(Boolean) : [];
  } catch {
    state.latestBatchMaterialCodes = [];
  }
  updateBatchPurchaseExportButton();
}

async function exportLatestBatchPurchaseTemplate() {
  const codes = state.latestBatchMaterialCodes;
  if (!codes.length) {
    alert("请先完成一批物料代码新增，再导出请购单。");
    return;
  }
  const button = $("#exportBatchPurchaseBtn");
  button.disabled = true;
  button.textContent = "正在生成请购单...";
  try {
    const response = await fetch("/api/batch/materials/export-purchase-template", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ codes }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      const detail = typeof error.detail === "string" ? error.detail : error.detail?.message;
      throw new Error(detail || `导出失败（${response.status}）`);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "本批新增物料请购单.xlsx";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } finally {
    updateBatchPurchaseExportButton();
  }
}

function readSavedLayout() {
  try {
    return JSON.parse(localStorage.getItem(PANEL_LAYOUT_KEY) || "{}");
  } catch {
    return {};
  }
}

function writeSavedLayout(layout) {
  localStorage.setItem(PANEL_LAYOUT_KEY, JSON.stringify(layout));
}

function layoutPanels() {
  return $$(".workbench .draggable-panel");
}

function panelContainer(panel) {
  return panel.closest(".workbench") || panel.closest(".layout") || document.body;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function panelSizeLimits(panel) {
  return PANEL_SIZE_LIMITS[panel.dataset.panelId] || { minW: 320, maxW: 720, minH: 220, maxH: 620 };
}

function preferredPanelSize(panel, forAutoArrange = false) {
  const container = panelContainer(panel);
  const limits = panelSizeLimits(panel);
  const containerWidth = Math.max(320, container.clientWidth - PANEL_GAP * 2);
  const rect = panel.getBoundingClientRect();
  const currentWidth = Number.parseFloat(panel.style.width || "") || rect.width || limits.minW;
  const currentHeight = Number.parseFloat(panel.style.height || "") || rect.height || limits.minH;
  const maxWidth = Math.min(limits.maxW || containerWidth, containerWidth);
  const targetWidth = limits.full && forAutoArrange
    ? containerWidth
    : clamp(currentWidth, limits.minW, maxWidth);
  const contentHeight = Math.min(panel.scrollHeight + 8, limits.maxH || 680);
  const targetHeight = clamp(Math.max(currentHeight, contentHeight), limits.minH, limits.maxH || 680);
  return { width: Math.round(targetWidth), height: Math.round(targetHeight) };
}

function panelRect(panel) {
  return {
    left: Number.parseFloat(panel.style.left || "0"),
    top: Number.parseFloat(panel.style.top || "0"),
    width: Number.parseFloat(panel.style.width || `${panel.offsetWidth}`),
    height: Number.parseFloat(panel.style.height || `${panel.offsetHeight}`),
  };
}

function setPanelRect(panel, rect) {
  panel.style.left = `${Math.max(0, Math.round(rect.left))}px`;
  panel.style.top = `${Math.max(0, Math.round(rect.top))}px`;
  panel.style.width = `${Math.round(rect.width)}px`;
  panel.style.height = `${Math.round(rect.height)}px`;
}

function rectsOverlap(a, b, gap = PANEL_GAP) {
  return !(
    a.left + a.width + gap <= b.left ||
    b.left + b.width + gap <= a.left ||
    a.top + a.height + gap <= b.top ||
    b.top + b.height + gap <= a.top
  );
}

function fitPanelSize(panel, forAutoArrange = false) {
  ensureAbsolutePanel(panel);
  const size = preferredPanelSize(panel, forAutoArrange);
  const rect = panelRect(panel);
  const container = panelContainer(panel);
  const maxLeft = Math.max(0, container.clientWidth - size.width - PANEL_GAP);
  setPanelRect(panel, {
    left: clamp(rect.left, 0, maxLeft),
    top: rect.top,
    width: size.width,
    height: size.height,
  });
}

function avoidPanelOverlap(panel) {
  const container = panelContainer(panel);
  const peers = layoutPanels().filter((item) => item !== panel && panelContainer(item) === container && item.style.position === "absolute");
  let current = panelRect(panel);
  let changed = true;
  let guard = 0;
  while (changed && guard < 80) {
    changed = false;
    guard += 1;
    for (const peer of peers) {
      const other = panelRect(peer);
      if (!rectsOverlap(current, other)) continue;
      current.top = other.top + other.height + PANEL_GAP;
      changed = true;
    }
  }
  setPanelRect(panel, current);
}

function syncPanelContainerHeight(container) {
  if (!container?.classList?.contains("workbench")) return;
  const defaultHeight = Math.max(520, window.innerHeight - 76);
  const bottoms = layoutPanels()
    .filter((panel) => panelContainer(panel) === container && panel.style.position === "absolute")
    .map((panel) => {
      const rect = panelRect(panel);
      return rect.top + rect.height + PANEL_GAP;
    });
  container.style.minHeight = `${Math.max(defaultHeight, ...bottoms)}px`;
}

function arrangePanelsInContainer(container) {
  if (!container?.classList?.contains("workbench")) return;
  container.style.minHeight = "";
  const panels = layoutPanels().filter((panel) => panelContainer(panel) === container);
  let x = PANEL_GAP;
  let y = PANEL_GAP;
  let rowHeight = 0;
  const containerWidth = Math.max(320, container.clientWidth - PANEL_GAP * 2);
  panels.forEach((panel) => {
    ensureAbsolutePanel(panel);
    const size = preferredPanelSize(panel, true);
    if (x > PANEL_GAP && x + size.width > containerWidth + PANEL_GAP) {
      x = PANEL_GAP;
      y += rowHeight + PANEL_GAP;
      rowHeight = 0;
    }
    setPanelRect(panel, { left: x, top: y, width: size.width, height: size.height });
    x += size.width + PANEL_GAP;
    rowHeight = Math.max(rowHeight, size.height);
    savePanelLayout(panel);
  });
  syncPanelContainerHeight(container);
}

function autoArrangeLayout() {
  arrangePanelsInContainer($(".workbench"));
}

function ensureAbsolutePanel(panel) {
  if (panel.style.position === "absolute") return;
  const container = panelContainer(panel);
  const rect = panel.getBoundingClientRect();
  const containerRect = container.getBoundingClientRect();
  panel.style.position = "absolute";
  panel.style.left = `${rect.left - containerRect.left + container.scrollLeft}px`;
  panel.style.top = `${rect.top - containerRect.top + container.scrollTop}px`;
  panel.style.width = `${rect.width}px`;
  panel.style.height = `${rect.height}px`;
  panel.style.zIndex = "10";
}

function savePanelLayout(panel) {
  if (!panel.dataset.panelId) return;
  const container = panelContainer(panel);
  if (!container.classList.contains("workbench")) return;
  const rect = panel.getBoundingClientRect();
  const containerRect = container.getBoundingClientRect();
  const layout = readSavedLayout();
  layout[panel.dataset.panelId] = {
    left: Math.round(rect.left - containerRect.left + container.scrollLeft),
    top: Math.round(rect.top - containerRect.top + container.scrollTop),
    width: Math.round(rect.width),
    height: Math.round(rect.height),
  };
  writeSavedLayout(layout);
  syncPanelContainerHeight(container);
}

function applySavedPanelLayout() {
  const layout = readSavedLayout();
  const activeIds = new Set(layoutPanels().map((panel) => panel.dataset.panelId));
  const cleanedLayout = Object.fromEntries(Object.entries(layout).filter(([id]) => activeIds.has(id)));
  if (Object.keys(cleanedLayout).length !== Object.keys(layout).length) {
    writeSavedLayout(cleanedLayout);
  }
  layoutPanels().forEach((panel) => {
    const saved = cleanedLayout[panel.dataset.panelId];
    if (!saved) return;
    panel.style.position = "absolute";
    panel.style.left = `${saved.left}px`;
    panel.style.top = `${saved.top}px`;
    panel.style.width = `${saved.width}px`;
    panel.style.height = `${saved.height}px`;
    panel.style.zIndex = "10";
  });
  syncPanelContainerHeight($(".workbench"));
}

function normalizePanelLayout() {
  const panels = layoutPanels().filter((panel) => panel.style.position === "absolute");
  panels.forEach((panel) => {
    fitPanelSize(panel);
    avoidPanelOverlap(panel);
    savePanelLayout(panel);
  });
}

function startPanelDrag(event, panel) {
  if (!state.layoutEditing) return;
  if (event.target.closest("button,input,select,textarea,a")) return;
  event.preventDefault();
  ensureAbsolutePanel(panel);
  panel.classList.add("is-dragging");
  const startX = event.clientX;
  const startY = event.clientY;
  const startLeft = Number.parseFloat(panel.style.left || "0");
  const startTop = Number.parseFloat(panel.style.top || "0");
  panel.setPointerCapture(event.pointerId);

  const move = (moveEvent) => {
    panel.style.left = `${Math.max(0, startLeft + moveEvent.clientX - startX)}px`;
    panel.style.top = `${Math.max(0, startTop + moveEvent.clientY - startY)}px`;
  };
  const stop = () => {
    panel.classList.remove("is-dragging");
    panel.removeEventListener("pointermove", move);
    panel.removeEventListener("pointerup", stop);
    savePanelLayout(panel);
  };

  panel.addEventListener("pointermove", move);
  panel.addEventListener("pointerup", stop);
}

function startPanelResize(event, panel) {
  if (!state.layoutEditing) return;
  event.preventDefault();
  event.stopPropagation();
  ensureAbsolutePanel(panel);
  const handle = event.currentTarget;
  const container = panelContainer(panel);
  const limits = panelSizeLimits(panel);
  const startX = event.clientX;
  const startY = event.clientY;
  const startRect = panelRect(panel);
  const maxWidth = Math.max(limits.minW, container.clientWidth - startRect.left - PANEL_GAP);
  const maxHeight = limits.maxH || 900;
  panel.classList.add("is-resizing");
  handle.setPointerCapture(event.pointerId);

  const move = (moveEvent) => {
    const width = clamp(startRect.width + moveEvent.clientX - startX, limits.minW, Math.min(limits.maxW || maxWidth, maxWidth));
    const height = clamp(startRect.height + moveEvent.clientY - startY, limits.minH, maxHeight);
    setPanelRect(panel, { ...startRect, width, height });
    syncPanelContainerHeight(container);
  };
  const stop = () => {
    panel.classList.remove("is-resizing");
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", stop);
    handle.removeEventListener("pointercancel", stop);
    savePanelLayout(panel);
  };

  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
}

function ensureResizeHandle(panel) {
  if (panel.querySelector(".panel-resize-handle")) return;
  const handle = document.createElement("span");
  handle.className = "panel-resize-handle";
  handle.title = "拖动调整大小";
  handle.addEventListener("pointerdown", (event) => startPanelResize(event, panel));
  panel.appendChild(handle);
}

function initPanelLayout() {
  localStorage.removeItem("material-code-system-panel-layout-v1");
  localStorage.removeItem("material-code-system-panel-layout-v2");
  applySavedPanelLayout();
  layoutPanels().forEach((panel) => {
    ensureResizeHandle(panel);
    const handle = panel.querySelector(".panel-head") || panel.querySelector(".module-handle") || panel;
    handle.addEventListener("pointerdown", (event) => startPanelDrag(event, panel));
    panel.addEventListener("mouseup", () => {
      if (!state.layoutEditing) return;
      ensureAbsolutePanel(panel);
      savePanelLayout(panel);
    });
  });
}

function toggleLayoutMode() {
  state.layoutEditing = !state.layoutEditing;
  document.body.classList.toggle("layout-editing", state.layoutEditing);
  $("#layoutModeBtn").textContent = state.layoutEditing ? "保存布局" : "布局调整";
  if (!state.layoutEditing) {
    layoutPanels().forEach(savePanelLayout);
  }
}

function resetPanelLayout() {
  if (!confirm("确定恢复默认布局？")) return;
  localStorage.removeItem(PANEL_LAYOUT_KEY);
  localStorage.removeItem("material-code-system-panel-layout-v1");
  localStorage.removeItem("material-code-system-panel-layout-v2");
  $$(".draggable-panel").forEach((panel) => {
    panel.removeAttribute("style");
  });
  $(".workbench").style.minHeight = "";
  state.layoutEditing = false;
  document.body.classList.remove("layout-editing");
  $("#layoutModeBtn").textContent = "布局调整";
}


async function rebuild() {
  if (!confirm("将重新读取物料表并重建平台数据库，原 Excel/WPS 文件不会被修改。确定继续？")) return;
  $("#importInfo").textContent = "正在重建数据";
  await api("/api/rebuild", { method: "POST" });
  await loadAll();
}

function clearSavedPanelLayout() {
  localStorage.removeItem(PANEL_LAYOUT_KEY);
  localStorage.removeItem("material-code-system-panel-layout-v1");
  localStorage.removeItem("material-code-system-panel-layout-v2");
  document.body.classList.remove("layout-editing");
  $$(".draggable-panel").forEach((panel) => panel.removeAttribute("style"));
}

const workbenchTabs = $$(".material-workbench-tabs [role=tab]");
const defaultWorkbenchPanel = "new-material-summary";
const summaryPanelLoads = new Map();
let classificationScript;

function loadSummaryPanelPart(key, load, onError) {
  if (summaryPanelLoads.has(key)) return;
  summaryPanelLoads.set(key, true);
  load().catch((error) => {
    summaryPanelLoads.delete(key);
    onError(error);
  });
}

function openSummaryPanel() {
  loadSummaryPanelPart("rows", async () => {
    $("#newMaterialSummaryInfo").textContent = "正在读取新增物料汇总...";
    await loadNewMaterialSummary();
  }, showSummaryReadError);
  const loadExtra = (selector, label, load) => loadSummaryPanelPart(selector, async () => {
    $(selector).textContent = "";
    await load();
  }, (error) => { $(selector).textContent = `${label}加载失败：${error.message}`; });
  loadExtra("#newMaterialSummaryCategoryStatus", "分类选项", async () => {
    if ($("#classificationCategoryOptions").childElementCount) return;
    const categories = await api("/api/category-options?limit=5000", { unscoped: true });
    renderCategoryOptions(categories, "#classificationCategoryOptions");
  });
}

function showSummaryReadError(error) {
  $("#newMaterialSummaryInfo").innerHTML = `<span class="error">读取失败：${escapeHtml(error.message)}</span>`;
}

function openClassificationPanel() {
  if (classificationScript) return;
  const status = $("#classificationRuleStatus");
  status.textContent = "";
  // Keep the fingerprinted script URL without executing the shared module on startup.
  const source = $("#classificationReviewScript").content.querySelector("script");
  classificationScript = document.createElement("script");
  classificationScript.src = source.getAttribute("src");
  classificationScript.onerror = () => {
    classificationScript.remove();
    classificationScript = null;
    status.textContent = "分类知识模块加载失败，请重新打开此页签。";
  };
  document.body.append(classificationScript);
}

function selectWorkbenchPanel(id, updateHash = false) {
  workbenchTabs.forEach((tab) => {
    const selected = tab.getAttribute("aria-controls") === id;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !selected;
  });
  if (updateHash) {
    const hash = id === defaultWorkbenchPanel ? "" : `#${id}`;
    if (window.location.hash !== hash) history.replaceState(null, "", `${location.pathname}${location.search}${hash}`);
  }
  if (id === "new-material-summary") openSummaryPanel();
  if (id === "classification-review") openClassificationPanel();
}

function selectPanelFromLocation() {
  const id = window.location.hash.slice(1);
  selectWorkbenchPanel(workbenchTabs.some((tab) => tab.getAttribute("aria-controls") === id) ? id : defaultWorkbenchPanel,
    false);
}

function openDetails(load) {
  selectWorkbenchPanel("details-maintenance", true);
  load().catch((error) => {
    $("#duplicateDetails").innerHTML = `<div class="result-box error">明细加载失败：${escapeHtml(error.message)}</div>`;
  });
}

workbenchTabs.forEach((tab, index) => {
  tab.addEventListener("click", () => selectWorkbenchPanel(tab.getAttribute("aria-controls"), true));
  tab.addEventListener("keydown", (event) => {
    const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: workbenchTabs.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = workbenchTabs[(next + workbenchTabs.length) % workbenchTabs.length];
    target.focus();
    target.click();
  });
});
window.addEventListener("hashchange", selectPanelFromLocation);
document.addEventListener("DOMContentLoaded", () => {
  const details = $("#materialSourceConfig");
  const mount = () => {
    if (!details.open) return;
    if (!details.querySelector("[data-source-keys]")) details.append($("#materialSourceConfigTemplate").content.cloneNode(true));
    window.PlatformDataSources.mount(details.querySelector("[data-source-keys]"));
  };
  details.addEventListener("toggle", mount);
  mount();
});

$("#refreshBtn").addEventListener("click", () => {
  loadAll();
  if (!$("#new-material-summary").hidden) loadNewMaterialSummary().catch(showSummaryReadError);
});
$("#rebuildBtn").addEventListener("click", () => rebuild().catch((error) => {
  $("#importInfo").textContent = `重建失败：${error.message}`;
}));
$("#loadDetailViewBtn").addEventListener("click", () => openDetails(loadSelectedDetailView));
$("#detailViewSelect").addEventListener("change", () => openDetails(loadSelectedDetailView));
window.MaterialTranslation.bindScope($("#materialForm"), {
  api,
  auto: true,
  onError: (error, scope) => {
    ["product_name", "product_desc_en", "brand_en"].forEach((name) => {
      const input = scope.querySelector(`[name="${name}"]`);
      if (input && !input.value) input.title = `自动翻译失败：${error.message}`;
    });
  },
});
$("#confirmMaterialBtn").addEventListener("click", confirmMaterial);
$("#cancelMaterialEditBtn").addEventListener("click", cancelMaterialEdit);
$("#closeMaterialEditDialogBtn").addEventListener("click", cancelMaterialEdit);
$("#loadNewMaterialSummaryBtn")?.addEventListener("click", () => loadNewMaterialSummary().catch(showSummaryReadError));
$("#syncNewMaterialSummaryBtn")?.addEventListener("click", () => syncNewMaterialSummary().catch((error) => {
  $("#newMaterialSummaryInfo").innerHTML = `<span class="error">同步失败：${escapeHtml(error.message)}</span>`;
}));
$("#exportNewMaterialSummaryBtn")?.addEventListener("click", () => exportPendingNewMaterials().catch((error) => {
  $("#newMaterialSummaryInfo").innerHTML = `<span class="error">导出待新增清单失败：${escapeHtml(error.message)}</span>`;
}));
$("#kingdeeCreateMaterialsBtn")?.addEventListener("click", () => runKingdeeNewMaterialImport().catch((error) => {
  $("#newMaterialSummaryInfo").innerHTML = `<span class="error">金蝶新增物料失败：${escapeHtml(error.message)}</span>`;
}));
$("#newMaterialSummaryStatus")?.addEventListener("change", () => loadNewMaterialSummary().catch(showSummaryReadError));
$("#newMaterialSummarySearch")?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") loadNewMaterialSummary().catch(showSummaryReadError);
});
$("#newMaterialSummarySelectAll")?.addEventListener("change", (event) => {
  summaryRowCheckboxes().forEach((checkbox) => {
    checkbox.checked = event.target.checked;
  });
  syncNewMaterialSummarySelectionState();
});
$("#newMaterialSummaryArchiveSelectAll")?.addEventListener("change", (event) => {
  state.newMaterialSummaryArchiveGroups.forEach((group) => {
    group.rows.forEach(({ row }) => {
      if (!window.NewMaterialSummaryPolicy.isExportableApprovalStatus(row.approval_status)) return;
      if (event.target.checked) state.newMaterialSummaryArchiveSelected.add(Number(row.id));
      else state.newMaterialSummaryArchiveSelected.delete(Number(row.id));
    });
  });
  syncNewMaterialSummarySelectionState();
});
$("#newMaterialSummaryArchivePager")?.addEventListener("click", (event) => {
  if (event.target.closest("[data-clear-selection]")) {
    state.newMaterialSummaryArchiveSelected.clear();
    syncNewMaterialSummarySelectionState();
    return;
  }
  const button = event.target.closest("[data-prev], [data-next]");
  if (!button || button.disabled) return;
  state.newMaterialSummaryArchivePage += button.hasAttribute("data-next") ? 1 : -1;
  state.newMaterialSummaryArchiveDirty = true;
  renderNewMaterialSummaryArchive();
  $("#newMaterialSummaryArchive .table-wrap").scrollTop = 0;
});
$("#newMaterialSummaryArchivePager")?.addEventListener("change", (event) => {
  if (!event.target.matches("select")) return;
  state.newMaterialSummaryArchivePageSize = Number(event.target.value);
  state.newMaterialSummaryArchivePage = 1;
  state.newMaterialSummaryArchiveDirty = true;
  renderNewMaterialSummaryArchive();
  $("#newMaterialSummaryArchive .table-wrap").scrollTop = 0;
});
$("#newMaterialSummaryArchive")?.addEventListener("toggle", (event) => {
  if (event.target.open) renderNewMaterialSummaryArchive();
});
$("#newMaterialSummaryRows")?.addEventListener("change", (event) => {
  if (event.target.matches(".summary-field-input")) {
    void saveSummaryInformation(event.target);
    return;
  }
  const groupCheckbox = event.target.closest(".summary-group-checkbox");
  if (groupCheckbox) {
    summaryGroupRowCheckboxes(groupCheckbox.dataset.summaryGroupKey || "").forEach((checkbox) => {
      checkbox.checked = groupCheckbox.checked;
    });
  }
  if (groupCheckbox || event.target.closest(".summary-row-checkbox")) {
    syncNewMaterialSummarySelectionState();
  }
  const rowElement = event.target.closest("[data-summary-row-id]");
  if (event.target.closest(".summary-code-input")) {
    const summary = state.newMaterialSummaryRows.find((item) => Number(item.id) === Number(rowElement?.dataset.summaryRowId));
    const code = event.target.value.trim();
    if (summary) summary.suggested_code = code;
    const selectedCategory = Array.from($("#classificationCategoryOptions")?.options || []).some((option) => option.value === code);
    if (selectedCategory) {
      const categoryInput = rowElement.querySelector(".summary-category-input");
      categoryInput.value = code;
      categoryInput.dataset.manual = "true";
      refreshSummaryCodeForCategory(rowElement, categoryInput).catch((error) => {
        $("#newMaterialSummaryInfo").innerHTML = `<span class="error">自动生成物料代码失败：${escapeHtml(error.message)}</span>`;
      });
      return;
    }
    rowElement.querySelector(".summary-category-input").dataset.manual = "false";
    updateSummaryClassificationState(rowElement, true);
  }
  const categoryInput = event.target.closest(".summary-category-input");
  if (categoryInput) {
    const summary = state.newMaterialSummaryRows.find((item) => Number(item.id) === Number(rowElement?.dataset.summaryRowId));
    if (summary) {
      summary.classification = {
        ...(summary.classification || {}),
        final_category_prefix: categoryInput.value.trim(),
      };
    }
    categoryInput.dataset.manual = String(categoryInput.value.trim() !== (categoryInput.dataset.autoCategory || ""));
    updateSummaryClassificationState(rowElement);
    refreshSummaryCodeForCategory(rowElement, categoryInput).catch((error) => {
      categoryInput.setAttribute("aria-invalid", "true");
      $("#newMaterialSummaryInfo").innerHTML = `<span class="error">自动生成物料代码失败：${escapeHtml(error.message)}</span>`;
    });
  }
});
$("#newMaterialSummaryRows")?.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && event.target.matches(".summary-field-input")) {
    const input = event.target;
    const id = Number(input.closest("[data-summary-row-id]")?.dataset.summaryRowId || 0);
    const summary = state.newMaterialSummaryRows.find((row) => Number(row.id) === id);
    if (summary) summary[input.dataset.summaryField] = input.dataset.savedValue;
    state.newMaterialSummarySaveErrors.delete(`${id}:${input.dataset.summaryField}`);
    input.value = input.dataset.savedValue;
    input.removeAttribute("aria-invalid");
    input.blur();
    if (!state.newMaterialSummarySaveErrors.size) $("#newMaterialSummaryInfo").textContent = "已撤销未保存的修改";
  }
  if (event.key === "Enter" && event.target.matches(".summary-field-input")) {
    event.preventDefault();
    event.target.blur();
  }
});
$("#newMaterialSummaryArchiveRows")?.addEventListener("change", (event) => {
  const groupCheckbox = event.target.closest(".summary-export-group-checkbox");
  if (groupCheckbox) {
    const group = state.newMaterialSummaryArchiveGroups.find((group) => group.key === groupCheckbox.dataset.summaryGroupKey);
    group?.rows.forEach(({ row }) => {
      if (!window.NewMaterialSummaryPolicy.isExportableApprovalStatus(row.approval_status)) return;
      if (groupCheckbox.checked) state.newMaterialSummaryArchiveSelected.add(Number(row.id));
      else state.newMaterialSummaryArchiveSelected.delete(Number(row.id));
    });
  }
  const checkbox = event.target.closest(".summary-export-row-checkbox");
  if (checkbox) {
    const id = Number(checkbox.dataset.summaryId);
    if (checkbox.checked) state.newMaterialSummaryArchiveSelected.add(id);
    else state.newMaterialSummaryArchiveSelected.delete(id);
  }
  if (groupCheckbox || event.target.closest(".summary-export-row-checkbox")) {
    syncNewMaterialSummarySelectionState();
  }
});
function handleNewMaterialSummaryAction(event) {
  const groupButton = event.target.closest("[data-summary-group-action]");
  if (groupButton) {
    rejectNewMaterialSummaryGroup(groupButton).catch((error) => {
      const message = `整单驳回失败：${error.message}`;
      $("#newMaterialSummaryInfo").innerHTML = `<span class="error">${escapeHtml(message)}</span>`;
      alert(message);
    });
    return;
  }
  const button = event.target.closest("[data-summary-action]");
  if (!button) return;
  decideNewMaterialSummary(button).catch((error) => {
    const message = `审批失败：${error.message}`;
    $("#newMaterialSummaryInfo").innerHTML = `<span class="error">${escapeHtml(message)}</span>`;
    alert(message);
  });
}
$("#newMaterialSummaryRows")?.addEventListener("click", handleNewMaterialSummaryAction);
$("#newMaterialSummaryArchiveRows")?.addEventListener("click", handleNewMaterialSummaryAction);
$$("[data-duplicate-type]").forEach((button) => {
  button.addEventListener("click", () => loadDuplicates(button.dataset.duplicateType));
});

clearSavedPanelLayout();
restoreLatestBatchMaterialCodes();
initializeNewMaterialSummaryTableTools();
showDetailIdleState();
selectPanelFromLocation();
window.addEventListener("data-source-synced", (event) => {
  if (event.detail?.sourceKey === "material_master") loadAll().catch(() => {});
});

loadAll();
