const state = {
  tables: [],
  currentTable: "",
  currentColumns: [],
  currentColumnLabels: {},
  page: 1,
  pageSize: 50,
  total: 0,
  tableRequestId: 0,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
const adminTools = { filters: new Map(), sort: { index: -1, direction: "" } };

function adminParams() {
  return window.TableTools.remoteParams(new URLSearchParams({ page: state.page, page_size: state.pageSize,
    query: $("#tableFilter").value.trim(), column: $("#columnFilter").value,
  }), state.currentColumns, adminTools.filters, adminTools.sort);
}

async function api(path) {
  const response = await fetch(path);
  const body = await response.json();
  if (!response.ok) throw new Error(JSON.stringify(body));
  return body;
}

async function apiJson(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json();
  if (!response.ok) throw new Error(JSON.stringify(body));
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

async function loadTables() {
  const rows = await api("/api/admin/tables");
  state.tables = rows;
  $("#tableList").innerHTML = rows.map((row) => `
    <button data-table="${escapeHtml(row.name)}">${escapeHtml(row.label || row.name)} (${row.rows})</button>
  `).join("");
  $$("[data-table]").forEach((button) => {
    button.addEventListener("click", () => loadTable(button.dataset.table, true, true));
  });
  if (!state.currentTable && rows.length) {
    await loadTable(rows[0].name, true, true);
  } else if (state.currentTable) {
    await loadTable(state.currentTable, false, false);
  }
}

async function loadTable(name, resetFilter = false, resetPage = false) {
  state.currentTable = name;
  if (resetFilter) {
    adminTools.filters = new Map();
    adminTools.sort = { index: -1, direction: "" };
    $("#tableFilter").value = "";
    $("#columnFilter").value = "";
  }
  if (resetPage) state.page = 1;
  highlightActiveTable(name);
  const requestId = ++state.tableRequestId;
  const params = adminParams();
  $("#tableData").setAttribute("aria-busy", "true");
  $("#tableHint").textContent = "正在读取数据...";
  const data = await api(`/api/admin/table/${encodeURIComponent(name)}?${params.toString()}`);
  if (requestId !== state.tableRequestId) return;
  state.currentColumns = data.columns || [];
  state.currentColumnLabels = data.column_labels || {};
  state.page = Number(data.page || state.page || 1);
  state.pageSize = Number(data.page_size || state.pageSize || 50);
  state.total = Number(data.total || 0);
  renderColumnOptions(state.currentColumns);
  renderTable(data);
  $("#tableData").removeAttribute("aria-busy");
}

function renderColumnOptions(columns) {
  const selected = $("#columnFilter").value;
  $("#columnFilter").innerHTML = `
    <option value="">全部字段</option>
    ${columns.map((column) => `<option value="${escapeHtml(column)}">${escapeHtml(columnLabel(column))}</option>`).join("")}
  `;
  if (columns.includes(selected)) $("#columnFilter").value = selected;
}

function tableLabel(name) {
  return state.tables.find((item) => item.name === name)?.label || name;
}

function columnLabel(column) {
  return state.currentColumnLabels[column] || column;
}

function renderTable(data) {
  const filterText = $("#tableFilter").value.trim();
  const title = data.label || tableLabel(data.name);
  $("#tableTitle").textContent = filterText
    ? `${title} - 筛选到 ${state.total} 行`
    : `${title} - 共 ${state.total} 行`;
  $("#tableHint").textContent = data.columns?.length
    ? `第 ${state.page} 页，显示 ${data.rows.length} 行，字段 ${data.columns.length} 个`
    : "选择数据表后可按字段筛选";
  renderPagination();
  const headers = data.columns?.length ? data.columns : Object.keys(data.rows[0]);
  const actionHeader = data.name === "materials" ? "<th>操作</th>" : "";
  $("#tableData").innerHTML = `
    <table class="admin-table">
      <thead><tr>${headers.map((header) => `<th title="${escapeHtml(header)}">${escapeHtml(columnLabel(header))}</th>`).join("")}${actionHeader}</tr></thead>
      <tbody>
        ${data.rows.map((row) => `
          <tr class="${rowClass(row)}">
            ${headers.map((header) => `<td>${escapeHtml(row[header])}</td>`).join("")}
            ${data.name === "materials" ? `<td>${materialAction(row)}</td>` : ""}
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  window.TableTools.attachRemote($("#tableData table"), {
    columns: [...headers, ...(data.name === "materials" ? [null] : [])], state: adminTools,
    endpoint: () => `/api/admin/table/${encodeURIComponent(state.currentTable)}`, params: adminParams,
    reload: () => loadTable(state.currentTable, false, true),
  });
  document.querySelectorAll("[data-mark-code]").forEach((button) => {
    button.addEventListener("click", () => markMaterial(button.dataset.markCode));
  });
  document.querySelectorAll("[data-clear-code]").forEach((button) => {
    button.addEventListener("click", () => clearMaterialMark(button.dataset.clearCode));
  });
}

function renderPagination() {
  window.PlatformPagination?.create({
    container: "#adminPagination",
    page: state.page,
    pageSize: state.pageSize,
    total: state.total,
    onChange: ({ page, pageSize }) => {
      state.page = page;
      state.pageSize = pageSize;
      loadTable(state.currentTable, false, false);
    },
  });
}

function rowClass(row) {
  if (row.material_status === "已禁用") return "status-disabled";
  if (row.review_status === "已标记") return "status-marked";
  if (row.review_status === "待维护") return "status-pending";
  return "";
}

function materialAction(row) {
  if (!row.code) return "";
  if (row.review_status === "已标记") {
    return `<button class="icon-btn" data-clear-code="${escapeHtml(row.code)}">取消标记</button>`;
  }
  return `<button class="icon-btn" data-mark-code="${escapeHtml(row.code)}">标记</button>`;
}

async function markMaterial(code) {
  await apiJson("/api/materials/review", {
    method: "POST",
    body: JSON.stringify({ code, status: "已标记", note: "后台数据库标记" }),
  });
  await loadTable(state.currentTable, false, false);
}

async function clearMaterialMark(code) {
  await fetch(`/api/materials/review/${encodeURIComponent(code)}`, { method: "DELETE" });
  await loadTable(state.currentTable, false, false);
}

function highlightActiveTable(name) {
  $$("[data-table]").forEach((button) => {
    button.classList.toggle("active", button.dataset.table === name);
  });
}

function applyFilter() {
  if (state.currentTable) loadTable(state.currentTable, false, true);
}

function clearFilter() {
  adminTools.filters = new Map();
  adminTools.sort = { index: -1, direction: "" };
  $("#tableFilter").value = "";
  $("#columnFilter").value = "";
  applyFilter();
}

function exportCurrentTable() {
  if (!state.currentTable) return;
  const params = adminParams();
  window.location.href = `/api/admin/table/${encodeURIComponent(state.currentTable)}/export?${params.toString()}`;
}

$("#reloadTablesBtn").addEventListener("click", loadTables);
$("#exportTableBtn").addEventListener("click", exportCurrentTable);
$("#applyFilterBtn").addEventListener("click", applyFilter);
$("#clearFilterBtn").addEventListener("click", clearFilter);
$("#columnFilter").addEventListener("change", applyFilter);
$("#tableFilter").addEventListener("keydown", (event) => {
  if (event.key === "Enter") applyFilter();
});

loadTables().catch((error) => {
  $("#tableData").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
});
