(() => {
  const state = { rows: [] };
  const tools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1 };
  const columns = ["request_no", "project_label", "requester", "status", "line_count", "shortage_line_count", "risk_level", "updated_at", null];
  function filterParams() {
    return window.TableTools.remoteParams(new URLSearchParams({ page: tools.page, page_size: 100,
      query: $("#downstreamPurchaseQuery").value.trim(), status: $("#downstreamPurchaseStatus").value,
    }), columns, tools.filters, tools.sort);
  }
  const $ = (selector, root = document) => root.querySelector(selector);

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
    })[char]);
  }

  async function api(path) {
    const response = await fetch(path, { headers: { Accept: "application/json" } });
    const contentType = response.headers.get("content-type") || "";
    const body = contentType.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) throw new Error(body?.detail || body || "请求失败");
    return body;
  }

  function displayDate(value) {
    return String(value || "").replace("T", " ").slice(0, 19) || "-";
  }

  function statusClass(status) {
    if (["已批准", "已完成"].includes(status)) return "success";
    if (["已取消"].includes(status)) return "danger";
    if (["草稿"].includes(status)) return "warning";
    return "info";
  }

  function statusBadge(status) {
    return `<span class="demand-status-badge ${statusClass(status)}">${escapeHtml(status || "待处理")}</span>`;
  }

  function metric(label, value, status = "", detail = "") {
    return `<button class="downstream-purchase-metric" type="button" data-downstream-status="${escapeHtml(status)}">
      <strong>${escapeHtml(value || 0)}</strong><span>${escapeHtml(label)}</span>${detail ? `<small>${escapeHtml(detail)}</small>` : ""}
    </button>`;
  }

  function renderSummary(summary) {
    $("#downstreamPurchaseSummary").innerHTML = [
      metric("全部请购单", summary.request_count),
      metric("草稿", summary.draft_count, "草稿"),
      metric("已提交", summary.submitted_count, "已提交"),
      metric("已批准", summary.approved_count, "已批准"),
      metric("已完成", summary.completed_count, "已完成"),
      metric("存在采购缺口", summary.shortage_count, "", `${summary.line_count || 0} 条明细`),
    ].join("");
  }

  function renderRows(data) {
    state.rows = data.rows || [];
    $("#downstreamPurchaseInfo").textContent = `共 ${data.total || 0} 张请购单；审批后生成的结果会自动出现在这里。`;
    $("#downstreamPurchaseRows").innerHTML = state.rows.length ? state.rows.map((row) => `
      <tr>
        <td><strong>${escapeHtml(row.request_no || `内部单据 #${row.id}`)}</strong><small>${escapeHtml(row.source_method || "需求审批生成")}</small></td>
        <td>${escapeHtml(row.project_name || row.purpose || "-")}</td>
        <td>${escapeHtml(row.requester || "-")}</td>
        <td>${statusBadge(row.status)}</td>
        <td>${escapeHtml(row.line_count || 0)} 条</td>
        <td><strong class="${Number(row.shortage_line_count || 0) > 0 ? "warning" : "success-text"}">${escapeHtml(row.shortage_line_count || 0)} 条</strong></td>
        <td>${escapeHtml(row.risk_level || "-")}</td>
        <td>${escapeHtml(displayDate(row.updated_at || row.created_at))}</td>
        <td class="downstream-purchase-actions">
          <button class="icon-btn" type="button" data-downstream-open="${row.id}">查看</button>
          <a class="icon-btn link-btn" href="/api/purchase-requisitions/${row.id}/export">导出</a>
        </td>
      </tr>
    `).join("") : '<tr data-table-group-row><td colspan="9" class="empty-cell">没有符合条件的请购单</td></tr>';
    const table = $("#downstreamPurchaseRows").closest("table");
    window.TableTools.attachRemote(table, { columns, state: tools, endpoint: "/api/purchase-requisitions", params: filterParams,
      reload: async () => { tools.page = 1; await loadRows(); } });
    window.TableTools.renderPager(table.parentElement, data, (page) => { tools.page = page; loadRows(); });
  }

  async function loadSummary() {
    renderSummary(await api("/api/purchase-requisitions/summary"));
  }

  async function loadRows() {
    const params = filterParams();
    const query = $("#downstreamPurchaseQuery").value.trim();
    const status = $("#downstreamPurchaseStatus").value;
    if (query) params.set("query", query);
    if (status) params.set("status", status);
    renderRows(await api(`/api/purchase-requisitions?${params.toString()}`));
  }

  function itemTable(items) {
    return `<div class="table-wrap"><table class="admin-table downstream-purchase-detail-table">
      <thead><tr><th>行号</th><th>物料代码</th><th>名称 / 规格</th><th>数量</th><th>库存供应</th><th>采购缺口</th><th>风险提示</th></tr></thead>
      <tbody>${items.map((item) => `<tr>
        <td>${escapeHtml(item.line_no)}</td>
        <td><strong>${escapeHtml(item.material_code || "待编码")}</strong></td>
        <td><strong>${escapeHtml(item.material_name || "-")}</strong><small>${window.MaterialExternalLinks.renderSpec(item) || "-"}</small></td>
        <td>${escapeHtml(item.quantity || 0)} ${escapeHtml(item.unit || "")}</td>
        <td>库存 ${escapeHtml(item.stock_qty || 0)} / 在途 ${escapeHtml(item.in_transit_qty || 0)} / 待入库 ${escapeHtml(item.pending_inbound_qty || 0)}</td>
        <td>${escapeHtml(item.shortage_qty || 0)} ${escapeHtml(item.unit || "")}</td>
        <td>${escapeHtml(item.risk_message || "-")}</td>
      </tr>`).join("")}</tbody>
    </table></div>`;
  }

  async function openDetail(id) {
    const data = await api(`/api/purchase-requisitions/${id}`);
    $("#downstreamPurchaseDialogTitle").textContent = `${data.request_no || `内部单据 #${id}`} · ${data.project_name || data.purpose || "未填写项目"}`;
    $("#downstreamPurchaseDetail").innerHTML = `
      <div class="downstream-purchase-detail-head">
        <span>申请人 <strong>${escapeHtml(data.requester || "-")}</strong></span>
        <span>需求日期 <strong>${escapeHtml(data.required_date || "-")}</strong></span>
        <span>状态 ${statusBadge(data.status)}</span>
        <a class="primary-btn link-btn" href="/api/purchase-requisitions/${data.id}/export">导出请购单</a>
      </div>
      ${itemTable(data.items || [])}
    `;
    $("#downstreamPurchaseDialog").showModal();
  }

  async function refresh() {
    $("#downstreamPurchaseInfo").textContent = "正在刷新审批后请购结果...";
    await Promise.all([loadSummary(), loadRows()]);
  }

  function showError(error) {
    $("#downstreamPurchaseInfo").textContent = `请购结果加载失败：${error.message}`;
    $("#downstreamPurchaseInfo").classList.add("error");
  }

  function bindEvents() {
    $("#downstreamPurchaseRefresh").addEventListener("click", () => refresh().catch(showError));
    $("#downstreamPurchaseSearch").addEventListener("click", () => loadRows().catch(showError));
    $("#downstreamPurchaseStatus").addEventListener("change", () => loadRows().catch(showError));
    $("#downstreamPurchaseQuery").addEventListener("keydown", (event) => {
      if (event.key === "Enter") loadRows().catch(showError);
    });
    $("#downstreamPurchaseSummary").addEventListener("click", (event) => {
      const button = event.target.closest("[data-downstream-status]");
      if (!button) return;
      $("#downstreamPurchaseStatus").value = button.dataset.downstreamStatus || "";
      loadRows().catch(showError);
    });
    $("#downstreamPurchaseRows").addEventListener("click", (event) => {
      const button = event.target.closest("[data-downstream-open]");
      if (button) openDetail(Number(button.dataset.downstreamOpen)).catch(showError);
    });
    $("#downstreamPurchaseDialogClose").addEventListener("click", () => $("#downstreamPurchaseDialog").close());
  }

  window.DemandPurchaseResults = { refresh };
  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    refresh().then(() => {
      if (window.location.hash === "#downstream-purchase") $("#downstream-purchase").scrollIntoView({ block: "start" });
    }).catch(showError);
  });
})();
