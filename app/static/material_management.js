const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

const state = {
  summary: null,
  activeStatus: "",
  rowsByCode: new Map(),
  page: 1,
  pageSize: 50,
  total: 0,
  itemsRequestId: 0,
  headerFilters: new Map(),
  tableSort: { index: -1, direction: "" },
};

const MANAGEMENT_EDIT_FIELDS = [
  ["requested_qty", "已请购"],
  ["in_transit_qty", "在途"],
  ["pending_inbound_qty", "待入库"],
  ["stock_qty", "库存"],
  ["allocated_qty", "已分配"],
  ["moq_qty", "MOQ"],
  ["safety_stock_qty", "安全库存"],
];

const MATERIAL_MANAGEMENT_TABLE_COLUMNS = [
  "code",
  "name",
  "spec",
  "brand",
  "unit",
  "management_status_text",
  "requested_qty",
  "in_transit_qty",
  "pending_inbound_qty",
  "stock_qty",
  "inventory_unit_price",
  "allocated_qty",
  "moq_qty",
  "safety_stock_qty",
  "stale_qty",
  "management_remark",
  null,
];

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body instanceof FormData ? {} : { "Content-Type": "application/json" },
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(typeof body === "string" ? body : JSON.stringify(body));
  return body;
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

async function loadManagementTransferOptions() {
  const select = $("#managementTransferSelect");
  if (!select) return;
  const items = await api("/api/codex-transfers?module=material_management");
  select.innerHTML = `<option value="">选择物料管理中转文件</option>${items.map((item) => `
    <option value="${escapeHtml(item.id)}">${escapeHtml(item.name || item.source_name || item.id)} · ${escapeHtml(item.row_count || 0)}行</option>
  `).join("")}`;
}

function statusBadge(label) {
  const cls = label === "呆滞物料" ? "stale" : label === "低于安全库存" ? "danger" : ["库存", "已标记"].includes(label) ? "marked" : label === "待入库" ? "pending" : "";
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}

function qty(value) {
  return value && value !== "0" ? escapeHtml(value) : "";
}

function editableNote(row) {
  return row.management_note || "";
}

function rowClass(row) {
  if (row.is_stale_material) return "status-stale";
  if (row.below_safety_stock) return "status-low-stock";
  if (row.management_mark) return "status-marked";
  if (row.is_auxiliary === "是") return "status-pending";
  if (row.material_status === "已禁用") return "status-disabled";
  return "";
}

function managementStatuses(row) {
  const statuses = [...(row.management_statuses || [])];
  if (row.is_stale_material && !statuses.includes("呆滞物料")) statuses.unshift("呆滞物料");
  if (row.below_safety_stock) statuses.unshift("低于安全库存");
  const mark = String(row.management_mark || "").trim();
  if (mark && !statuses.includes(mark)) statuses.unshift(mark);
  return statuses;
}

function renderSummary(summary) {
  state.summary = summary;
  const status = summary.status_counts || {};
  const items = [
    ["物料总数", summary.total_materials, ""],
    ["管理涉及物料", summary.active_materials, ""],
    ["已请购", status["已请购"] || 0, "已请购"],
    ["在途", status["在途"] || 0, "在途"],
    ["待入库", status["待入库"] || 0, "待入库"],
    ["库存", status["库存"] || 0, "库存"],
    ["总货值", summary.inventory_value_total || 0, ""],
    ["已分配", status["已分配"] || 0, "已分配"],
    ["呆滞物料", summary.stale_count || 0, "呆滞物料"],
    ["低于安全库存", summary.below_safety_count || 0, "低于安全库存"],
    ["辅料标签", summary.auxiliary_count || 0, "辅料"],
    ["已标记", summary.marked_count || 0, "已标记"],
  ];
  $("#manageMetrics").innerHTML = items.map(([label, value, filter]) => `
    <button class="metric clickable ${state.activeStatus === filter ? "active" : ""}" data-filter="${escapeHtml(filter)}">
      <strong>${escapeHtml(value)}</strong>
      <span>${escapeHtml(label)}</span>
    </button>
  `).join("");
  $$("#manageMetrics [data-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      const filter = button.dataset.filter || "";
      applyMetricFilter(filter);
    });
  });
}

function applyMetricFilter(filter) {
  state.activeStatus = filter;
  $("#statusFilter").value = "";
  $("#auxiliaryFilter").value = "";
  $("#markedFilter").value = "";
  if (["已请购", "在途", "待入库", "库存", "已分配", "低于安全库存", "呆滞物料"].includes(filter)) {
    $("#statusFilter").value = filter;
  } else if (filter === "辅料") {
    $("#auxiliaryFilter").value = "是";
  } else if (filter === "已标记") {
    $("#markedFilter").value = "是";
  }
  loadItems({ resetPage: true });
  renderSummary(state.summary);
}

function appendHeaderTableParams(params, excludeColumnIndex = -1) {
  const filters = {};
  state.headerFilters.forEach((filter, index) => {
    if (index === excludeColumnIndex) return;
    const field = MATERIAL_MANAGEMENT_TABLE_COLUMNS[index];
    const values = Array.isArray(filter?.values) ? filter.values : [];
    if (field && Array.isArray(filter?.values)) filters[field] = values;
  });
  if (Object.keys(filters).length) params.set("column_filters", JSON.stringify(filters));
  const sortField = MATERIAL_MANAGEMENT_TABLE_COLUMNS[state.tableSort.index];
  if (sortField && state.tableSort.direction) {
    params.set("sort_field", sortField);
    params.set("sort_direction", state.tableSort.direction);
  }
  return params;
}

function filterParams(includePagination = true, excludeColumnIndex = -1) {
  const params = new URLSearchParams();
  if (includePagination) {
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));
  }
  const query = $("#managementQuery").value.trim();
  const status = $("#statusFilter").value.trim();
  const auxiliary = $("#auxiliaryFilter").value.trim();
  const marked = $("#markedFilter").value.trim();
  if (query) params.set("query", query);
  if (status) params.set("status", status);
  if (auxiliary) params.set("auxiliary", auxiliary);
  if (marked) params.set("marked", marked);
  return appendHeaderTableParams(params, excludeColumnIndex);
}

function createMaterialManagementTableAdapter() {
  return {
    filters: state.headerFilters,
    sort: state.tableSort,
    disabledColumns: [16],
    async getValues(index) {
      const column = MATERIAL_MANAGEMENT_TABLE_COLUMNS[index];
      if (!column) return [];
      const params = filterParams(false, index);
      params.set("column", column);
      const result = await api("/api/material-management/filter-options?" + params.toString());
      return result.values || [];
    },
    async apply({ filters, sort }) {
      state.headerFilters = new Map(filters);
      state.tableSort = { ...sort };
      await loadItems({ resetPage: true });
    },
  };
}

function renderTable(data) {
  state.page = Number(data.page || state.page || 1);
  state.pageSize = Number(data.page_size || state.pageSize || 50);
  state.total = Number(data.total || 0);
  $("#tableHint").textContent = `第 ${state.page} 页，显示 ${data.rows.length} 条 / 共 ${state.total} 条`;
  state.rowsByCode = new Map(data.rows.map((row) => [row.code, row]));
  renderPagination();
  $("#materialManageTable").innerHTML = `
    <table data-table-column-key="material-management-main">
      <thead>
        <tr>
          <th>物料代码</th><th>名称</th><th>规格型号</th><th>品牌</th><th>单位</th>
          <th>状态</th><th>已请购</th><th>在途</th><th>待入库</th><th>库存</th><th>单价</th><th>已分配</th><th>MOQ</th><th>安全库存</th>
          <th>呆滞数量</th>
          <th>备注</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        ${data.rows.map((row) => `
          <tr class="${rowClass(row)}">
            <td>${escapeHtml(row.code)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${window.MaterialExternalLinks.renderSpec(row)}</td>
            <td>${escapeHtml(row.brand)}</td>
            <td>${escapeHtml(row.unit)}</td>
            <td>${managementStatuses(row).map(statusBadge).join("")}</td>
            <td>${qty(row.requested_qty)}</td>
            <td>${qty(row.in_transit_qty)}</td>
            <td>${qty(row.pending_inbound_qty)}</td>
            <td>${qty(row.stock_qty)}</td>
            <td>${qty(row.inventory_unit_price)}</td>
            <td>${qty(row.allocated_qty)}</td>
            <td>${qty(row.moq_qty)}</td>
            <td>${qty(row.safety_stock_qty)}</td>
            <td>${qty(row.stale_qty)}</td>
            <td class="note-cell">${escapeHtml(row.management_remark)}</td>
            <td>
              <button class="primary-btn" data-edit="${escapeHtml(row.code)}">修改</button>
              <button class="icon-btn" data-mark="${escapeHtml(row.code)}">标记</button>
              ${row.management_mark ? `<button class="danger-btn" data-clear="${escapeHtml(row.code)}">取消</button>` : ""}
            </td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  const table = $("#materialManageTable table");
  table.__tableToolsRemote = createMaterialManagementTableAdapter();
  window.enhanceDataTables?.($("#materialManageTable"));
  bindRowActions();
}

function renderPagination() {
  window.PlatformPagination?.create({
    container: "#materialManagePagination",
    page: state.page,
    pageSize: state.pageSize,
    total: state.total,
    onChange: ({ page, pageSize }) => {
      state.page = page;
      state.pageSize = pageSize;
      loadItems();
    },
  });
}

function bindRowActions() {
  $$("[data-edit]").forEach((button) => {
    button.addEventListener("click", () => openEditDialog(button.dataset.edit));
  });
  $$("[data-mark]").forEach((button) => {
    button.addEventListener("click", async () => {
      const row = state.rowsByCode.get(button.dataset.mark);
      const currentLabel = row?.is_auxiliary === "是" ? "辅料" : (row?.management_mark || "已标记");
      const label = prompt("请输入状态标签（填写“辅料”将转为正式辅料）", currentLabel);
      if (label === null) return;
      const note = prompt("请输入备注", row ? editableNote(row) : "");
      if (note === null) return;
      await api(`/api/material-management/mark/${encodeURIComponent(button.dataset.mark)}`, {
        method: "POST",
        body: JSON.stringify({ mark: label, note }),
      });
      await refreshCurrentView();
    });
  });
  $$("[data-clear]").forEach((button) => {
    button.addEventListener("click", async () => {
      await api(`/api/material-management/mark/${encodeURIComponent(button.dataset.clear)}`, { method: "DELETE" });
      await refreshCurrentView();
    });
  });
}

function openEditDialog(code) {
  const row = state.rowsByCode.get(code);
  if (!row) return;
  const overlay = document.createElement("div");
  overlay.className = "modal-backdrop";
  overlay.innerHTML = `
    <div class="edit-modal">
      <div class="panel-head">
        <div>
          <h2>修改物料管理数据</h2>
          <div class="muted-text">${escapeHtml(row.code)} ｜ ${escapeHtml(row.name)}</div>
        </div>
        <button class="icon-btn" data-close>关闭</button>
      </div>
      <form id="managementEditForm" class="form-grid">
        ${MANAGEMENT_EDIT_FIELDS.map(([field, label]) => `
          <label>${escapeHtml(label)}
            <input name="${escapeHtml(field)}" inputmode="decimal" value="${escapeHtml(row[field] || "0")}">
          </label>
        `).join("")}
        <label>状态标签
          <input name="management_mark" maxlength="40" value="${escapeHtml(row.management_mark || "")}" placeholder="可直接填写，留空清除">
        </label>
        <label>辅料标签
          <select name="is_auxiliary">
            <option value="否" ${row.is_auxiliary === "是" ? "" : "selected"}>否</option>
            <option value="是" ${row.is_auxiliary === "是" ? "selected" : ""}>是</option>
          </select>
        </label>
        <label class="form-span">备注
          <textarea name="management_note" rows="3">${escapeHtml(editableNote(row))}</textarea>
        </label>
      </form>
      <div class="modal-actions">
        <div class="muted-text">库存低于安全库存时，清单会自动颜色标记。</div>
        <div>
          <button class="primary-btn" data-save>保存</button>
          <button class="icon-btn" data-close>取消</button>
        </div>
      </div>
      <div class="result-box compact-result" data-edit-result></div>
    </div>
  `;
  document.body.appendChild(overlay);
  const close = () => overlay.remove();
  overlay.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", close));
  overlay.addEventListener("click", (event) => {
    if (event.target === overlay) close();
  });
  overlay.querySelector("[data-save]").addEventListener("click", async () => {
    const resultBox = overlay.querySelector("[data-edit-result]");
    const payload = {};
    new FormData(overlay.querySelector("#managementEditForm")).forEach((value, field) => {
      payload[field] = String(value).trim();
    });
    resultBox.textContent = "正在保存...";
    try {
      await api(`/api/material-management/items/${encodeURIComponent(code)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      close();
      await refreshCurrentView();
    } catch (error) {
      resultBox.innerHTML = `<span class="error">保存失败：${escapeHtml(error.message)}</span>`;
    }
  });
}

async function loadSummary() {
  const summary = await api("/api/material-management/summary");
  renderSummary(summary);
  $("#materialManageInfo").textContent = `物料 ${summary.total_materials} 条，管理涉及 ${summary.active_materials} 条`;
}

async function loadItems({ resetPage = false } = {}) {
  if (resetPage) state.page = 1;
  const requestId = ++state.itemsRequestId;
  updateExportLink();
  $("#materialManageTable").setAttribute("aria-busy", "true");
  $("#tableHint").textContent = "正在读取物料数据...";
  const data = await api(`/api/material-management/items?${filterParams().toString()}`);
  if (requestId !== state.itemsRequestId) return;
  renderTable(data);
  $("#materialManageTable").removeAttribute("aria-busy");
}

async function refreshCurrentView({ resetPage = false } = {}) {
  await Promise.all([loadSummary(), loadItems({ resetPage })]);
}

async function loadAll({ reloadTransfers = true, resetPage = false } = {}) {
  const jobs = [loadSummary(), loadItems({ resetPage })];
  if (reloadTransfers) jobs.push(loadManagementTransferOptions());
  await Promise.all(jobs);
}

async function refreshSourceData() {
  $("#materialManageInfo").textContent = "正在读取最新中转物料表并刷新来源数据...";
  const result = await api("/api/material-management/refresh", { method: "POST", body: "{}" });
  await loadAll({ reloadTransfers: true, resetPage: true });
  const master = result.material_master || {};
  $("#materialManageInfo").textContent = `来源数据已刷新，新增物料 ${master.added_materials || 0} 条，更新物料 ${master.updated_materials || 0} 条，移除源表已不存在的物料 ${master.removed_materials || 0} 条`;
}

function clearFilters() {
  state.activeStatus = "";
  state.headerFilters = new Map();
  state.tableSort = { index: -1, direction: "" };
  $("#managementQuery").value = "";
  $("#statusFilter").value = "";
  $("#auxiliaryFilter").value = "";
  $("#markedFilter").value = "";
  loadAll({ reloadTransfers: false, resetPage: true });
}

function updateExportLink() {
  const button = $("#exportManagementBtn");
  if (button) button.href = `/api/material-management/export?${filterParams(false).toString()}`;
}

async function importManagementData() {
  const transferId = $("#managementTransferSelect")?.value || "";
  if (!transferId) {
    $("#materialManageInfo").textContent = "请先选择文件中转站中的物料管理文件";
    return;
  }
  $("#materialManageInfo").textContent = "正在导入物料管理中转文件...";
  const result = await api(`/api/material-management/import-transfer/${encodeURIComponent(transferId)}`, { method: "POST" });
  const failedText = result.failed_count ? `，失败 ${result.failed_count} 行` : "";
  $("#materialManageInfo").textContent = `导入完成：更新 ${result.updated} 行，未变化 ${result.unchanged} 行${failedText}`;
  await loadAll({ reloadTransfers: true, resetPage: true });
}

document.addEventListener("DOMContentLoaded", () => {
  $("#reloadBtn").addEventListener("click", loadAll);
  $("#refreshSourceBtn").addEventListener("click", refreshSourceData);
  $("#importManagementBtn").addEventListener("click", () => {
    importManagementData().catch((error) => {
      $("#materialManageInfo").textContent = `导入失败：${error.message}`;
    });
  });
  $("#queryBtn").addEventListener("click", () => loadItems({ resetPage: true }));
  $("#clearFilterBtn").addEventListener("click", clearFilters);
  $("#managementQuery").addEventListener("input", () => {
    clearTimeout(window.materialManagementSearchTimer);
    window.materialManagementSearchTimer = setTimeout(() => loadItems({ resetPage: true }), 250);
  });
  $("#statusFilter").addEventListener("change", () => {
    state.activeStatus = $("#statusFilter").value;
    loadItems({ resetPage: true });
    renderSummary(state.summary);
  });
  $("#auxiliaryFilter").addEventListener("change", () => {
    state.activeStatus = $("#auxiliaryFilter").value === "是" ? "辅料" : "";
    loadItems({ resetPage: true });
    renderSummary(state.summary);
  });
  $("#markedFilter").addEventListener("change", () => {
    state.activeStatus = $("#markedFilter").value === "是" ? "已标记" : "";
    loadItems({ resetPage: true });
    renderSummary(state.summary);
  });
  loadAll().catch((error) => {
    $("#materialManageInfo").textContent = `加载失败：${error.message}`;
    $("#materialManageTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
  });
});

window.addEventListener("data-source-synced", (event) => {
  if (String(event.detail?.sourceKey || "").startsWith("management_")) {
    loadAll({ reloadTransfers: true, resetPage: true }).catch(() => {});
  }
});
