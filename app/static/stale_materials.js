const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

const state = {
  page: 1,
  pageSize: 50,
  total: 0,
};
const agingTools = { filters: new Map(), sort: { index: -1, direction: "" } };
const agingColumns = ["code", "name", "spec", "brand", "unit", "stock_qty", "inventory_value", "stale_qty", "stale_value", "stale_age_label", "stale_warehouse", "aging_0_180_qty", "aging_0_180_value", "aging_181_360_qty", "aging_181_360_value", "aging_361_540_qty", "aging_361_540_value", "aging_540_plus_qty", "aging_540_plus_value", "aging_action_plan", null];

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : {},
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

function qty(value) {
  return value && value !== "0" ? escapeHtml(value) : "";
}

function agingParams({ includePagination = true } = {}) {
  const params = new URLSearchParams();
  if (includePagination) {
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));
  }
  const query = $("#agingQuery").value.trim();
  const status = $("#agingStatusFilter").value.trim();
  if (query) params.set("query", query);
  if (status) params.set("status", status);
  return window.TableTools.remoteParams(params, agingColumns, agingTools.filters, agingTools.sort);
}

function renderMetrics(data) {
  const items = [
    ["库龄物料", data.total || 0],
    ["呆滞物料", data.stale_count || 0],
    ["货值", data.total_inventory_value || 0],
    [">360天货值", data.total_stale_value || 0],
  ];
  $("#staleMetrics").innerHTML = items.map(([label, value]) => `
    <div class="metric">
      <strong>${escapeHtml(value)}</strong>
      <span>${escapeHtml(label)}</span>
    </div>
  `).join("");
}

function renderTable(data) {
  state.page = Number(data.page || state.page || 1);
  state.pageSize = Number(data.page_size || state.pageSize || 50);
  state.total = Number(data.total || 0);
  $("#agingTableHint").textContent = `第 ${state.page} 页，显示 ${data.rows.length} 条 / 共 ${state.total} 条`;
  renderPagination();
  $("#agingTable").innerHTML = `
    <table>
      <thead>
        <tr>
          <th>物料代码</th><th>名称</th><th>规格型号</th><th>品牌</th><th>单位</th>
          <th>库存</th><th>货值</th><th>>360天数量</th><th>>360天货值</th><th>库龄段</th><th>仓库</th>
          <th>0-180天数量</th><th>0-180天金额</th><th>181-360天数量</th><th>181-360天金额</th>
          <th>361-540天数量</th><th>361-540天金额</th><th>540天以上数量</th><th>540天以上金额</th>
          <th>处理方案</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        ${data.rows.map((row) => `
          <tr class="${row.is_stale_material ? "status-stale" : ""}">
            <td>${escapeHtml(row.code)}</td>
            <td>${escapeHtml(row.name)}</td>
            <td>${window.MaterialExternalLinks.renderSpec(row)}</td>
            <td>${escapeHtml(row.brand)}</td>
            <td>${escapeHtml(row.unit)}</td>
            <td>${qty(row.stock_qty)}</td>
            <td>${qty(row.inventory_value)}</td>
            <td>${qty(row.stale_qty)}</td>
            <td>${qty(row.stale_value)}</td>
            <td>${escapeHtml(row.stale_age_label || "")}</td>
            <td>${escapeHtml(row.stale_warehouse || "")}</td>
            <td>${qty(row.aging_0_180_qty)}</td>
            <td>${qty(row.aging_0_180_value)}</td>
            <td>${qty(row.aging_181_360_qty)}</td>
            <td>${qty(row.aging_181_360_value)}</td>
            <td>${qty(row.aging_361_540_qty)}</td>
            <td>${qty(row.aging_361_540_value)}</td>
            <td>${qty(row.aging_540_plus_qty)}</td>
            <td>${qty(row.aging_540_plus_value)}</td>
            <td><input class="compact-input aging-plan-input" data-plan-code="${escapeHtml(row.code)}" value="${escapeHtml(row.aging_action_plan || "")}" placeholder="填写处理方案"></td>
            <td class="aging-action-cell">
              <button class="primary-btn" data-save-plan="${escapeHtml(row.code)}">保存</button>
              <button class="icon-btn" data-complete-plan="${escapeHtml(row.code)}">处理完成</button>
            </td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  window.TableTools.attachRemote($("#agingTable table"), {
    columns: agingColumns, state: agingTools, endpoint: "/api/aging-analysis", params: agingParams,
    reload: () => loadAgingAnalysis({ resetPage: true }),
  });
  bindPlanActions();
}

function renderPagination() {
  window.PlatformPagination?.create({
    container: "#agingPagination",
    page: state.page,
    pageSize: state.pageSize,
    total: state.total,
    onChange: ({ page, pageSize }) => {
      state.page = page;
      state.pageSize = pageSize;
      loadAgingAnalysis();
    },
  });
}

function bindPlanActions() {
  $$("[data-save-plan]").forEach((button) => {
    button.addEventListener("click", async () => {
      const code = button.dataset.savePlan;
      const input = document.querySelector(`[data-plan-code="${CSS.escape(code)}"]`);
      await saveActionPlan(code, input?.value || "", button);
    });
  });
  $$("[data-complete-plan]").forEach((button) => {
    button.addEventListener("click", async () => {
      const code = button.dataset.completePlan;
      const input = document.querySelector(`[data-plan-code="${CSS.escape(code)}"]`);
      if (input) input.value = "处理完成";
      await saveActionPlan(code, "处理完成", button, true);
    });
  });
}

async function saveActionPlan(code, value, button, reloadAfter = false) {
  const originalText = button.textContent;
  button.textContent = "保存中";
  try {
    await api(`/api/aging-analysis/plan/${encodeURIComponent(code)}`, {
      method: "PUT",
      body: JSON.stringify({ action_plan: value }),
    });
    button.textContent = "已保存";
    if (reloadAfter || value.includes("处理完成") || value.includes("已处理") || value.includes("已完成")) {
      await loadAgingAnalysis();
      return;
    }
    setTimeout(() => { button.textContent = originalText; }, 1200);
  } catch (error) {
    button.textContent = "失败";
    alert(`保存失败：${error.message}`);
    setTimeout(() => { button.textContent = originalText; }, 1200);
  }
}

async function loadAgingAnalysis({ resetPage = false } = {}) {
  if (resetPage) state.page = 1;
  const data = await api(`/api/aging-analysis?${agingParams().toString()}`);
  renderMetrics(data);
  renderTable(data);
  $("#staleInfo").textContent = `库龄物料 ${data.total} 条，货值 ${data.total_inventory_value || 0}，>360天货值 ${data.total_stale_value || 0}`;
  $("#exportAgingBtn").href = `/api/aging-analysis/export?${agingParams({ includePagination: false }).toString()}`;
}

async function refreshSourceData() {
  $("#staleInfo").textContent = "正在读取最新中转物料表并刷新库龄数据...";
  await api("/api/material-management/refresh", { method: "POST", body: "{}" });
  await loadAgingAnalysis({ resetPage: true });
}

function clearFilters() {
  agingTools.filters = new Map();
  agingTools.sort = { index: -1, direction: "" };
  $("#agingQuery").value = "";
  $("#agingStatusFilter").value = "";
  loadAgingAnalysis({ resetPage: true });
}

document.addEventListener("DOMContentLoaded", () => {
  $("#reloadAgingBtn").addEventListener("click", loadAgingAnalysis);
  $("#refreshAgingBtn").addEventListener("click", refreshSourceData);
  $("#queryAgingBtn").addEventListener("click", () => loadAgingAnalysis({ resetPage: true }));
  $("#clearAgingBtn").addEventListener("click", clearFilters);
  $("#agingStatusFilter").addEventListener("change", () => loadAgingAnalysis({ resetPage: true }));
  $("#agingQuery").addEventListener("input", () => {
    clearTimeout(window.agingSearchTimer);
    window.agingSearchTimer = setTimeout(() => loadAgingAnalysis({ resetPage: true }), 250);
  });
  loadAgingAnalysis({ resetPage: true }).catch((error) => {
    $("#staleInfo").textContent = `加载失败：${error.message}`;
    $("#agingTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
  });
});

window.addEventListener("data-source-synced", (event) => {
  if (event.detail?.sourceKey === "management_aging") {
    loadAgingAnalysis({ resetPage: true }).catch(() => {});
  }
});
