const productionPublic = document.documentElement.dataset.productionPublic === "true";
function productionEndpoint(path) {
  return productionPublic ? path.replace(/^\/api\/production-orders(?=\/|\?|$)/, "/api/public/production-orders") : path;
}
if (productionPublic) {
  document.querySelector("h1").textContent = "生产工单查询";
  document.querySelector("#productionHomeLink").textContent = "返回请购页";
  document.querySelector("#productionHomeLink").href = "/material-share";
}

const productionState = {
  rows: [],
  selected: new Set(),
  editingId: null,
  searchTimer: null,
  issueOrderId: null,
  issuePage: 1,
  issuePages: 1,
  issueTimer: null,
  issueRequest: 0,
  reportMode: "shortages",
  reportOrderId: null,
  reportPage: 1,
  reportPages: 1,
  reportRequest: 0,
  reportTimer: null,
};

const $p = (selector) => document.querySelector(selector);
const productionIssueColumns = [null, "material_code", "material_name", "spec", "unit", "required_quantity", "issued_quantity", "unissued_quantity", "status", "requested_qty", "in_transit_qty", "pending_inbound_qty", "stock_qty", "warehouse_stock_text"];
const productionShortageColumns = ["work_order_no", "project_name", "product_name", "issue_no", "material_code", "material_name", "spec", "unit", "required_quantity", "issued_quantity", "unissued_quantity", "requested_qty", "in_transit_qty", "pending_inbound_qty", "stock_qty", "warehouse_stock_text", "imported_at"];
const productionComparisonColumns = ["change_type", "material_code", "material_name", "spec", "unit", "expected_quantity", "required_quantity", "difference_quantity", "status", "bom_units", "issue_units", "issue_no"];
const productionIssueTools = { filters: new Map(), sort: { index: -1, direction: "" } };
const productionReportTools = { filters: new Map(), sort: { index: -1, direction: "" } };
const productionListTools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1 };
const productionListColumns = [null, "work_order_no", "document_status", "material_code", "material_name", "spec", "unit", "planned_quantity", "issue_status", "issue_no", "planned_start_date", "planned_finish_date", "bom_code", "project_name", "serial_no", "sales_order_no", null];
function productionListParams() {
  return window.TableTools.remoteParams(new URLSearchParams({ query: $p("#productionOrderQuery").value.trim(),
    status: $p("#productionOrderStatus").value, bom_match: $p("#productionOrderBomMatch").value,
    issue_status: $p("#productionOrderIssueStatus").value, page: productionListTools.page, page_size: 100,
  }), productionListColumns, productionListTools.filters, productionListTools.sort);
}

function productionIssueParams() {
  return window.TableTools.remoteParams(new URLSearchParams({
    query: $p("#productionIssueQuery").value.trim(),
    only_shortage: String($p("#productionIssueShortageOnly").checked),
    page: productionState.issuePage, page_size: 100,
  }), productionIssueColumns, productionIssueTools.filters, productionIssueTools.sort);
}

function productionReportParams() {
  const comparison = productionState.reportMode === "comparison";
  const params = new URLSearchParams({ query: $p("#productionReportQuery").value.trim(), page: productionState.reportPage, page_size: 100 });
  if (comparison) {
    params.set("mode", $p("#productionCompareMode").value);
    params.set("only_differences", $p("#productionDifferencesOnly").checked);
  }
  return window.TableTools.remoteParams(params, comparison ? productionComparisonColumns : productionShortageColumns,
    productionReportTools.filters, productionReportTools.sort);
}

async function productionApi(path, options = {}) {
  if (productionPublic && !["GET", "HEAD"].includes((options.method || "GET").toUpperCase())) {
    throw new Error("分享页仅支持查询和报表下载");
  }
  const response = await fetch(productionEndpoint(path), {
    headers: options.body ? { "Content-Type": "application/json" } : {},
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.blob();
  if (!response.ok) {
    if (body instanceof Blob) throw new Error(await body.text());
    throw new Error(body.detail || JSON.stringify(body));
  }
  return { body, response };
}

function productionEscape(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);
}

function productionRowClass(row) {
  if (["结案", "关闭"].includes(row.document_status)) return "production-order-closed";
  if (!row.bom_reference?.matched) return "production-order-bom-missing";
  return "";
}

function renderProductionSummary(data) {
  const cards = [
    ["", data.database_total, "全部工单"],
    ...data.status_counts.map((item) => [item.status, item.count, item.status]),
    ["bom-unmatched", data.unmatched_bom_count, "未匹配BOM"],
    ["issue-shortage", data.shortage_order_count || 0, "领料未齐工单"],
  ];
  $p("#productionOrderSummary").innerHTML = cards.map(([key, value, label]) => `
    <button type="button" class="summary-card clickable-summary" data-production-summary="${productionEscape(key)}">
      <strong>${productionEscape(value)}</strong><span>${productionEscape(label)}</span>
    </button>
  `).join("");
  $p("#productionOrderSummary").querySelectorAll("[data-production-summary]").forEach((button) => {
    button.addEventListener("click", () => {
      const key = button.dataset.productionSummary;
      $p("#productionOrderIssueStatus").value = "";
      if (key === "issue-shortage") {
        $p("#productionOrderStatus").value = "";
        $p("#productionOrderBomMatch").value = "";
        $p("#productionOrderIssueStatus").value = "未领齐";
      } else if (key === "bom-unmatched") {
        $p("#productionOrderStatus").value = "";
        $p("#productionOrderBomMatch").value = "unmatched";
      } else {
        $p("#productionOrderStatus").value = key;
        $p("#productionOrderBomMatch").value = "";
      }
      loadProductionOrders().catch(showProductionError);
    });
  });
}

function renderProductionStatusOptions(data) {
  const select = $p("#productionOrderStatus");
  const current = select.value;
  select.innerHTML = `<option value="">全部状态</option>${data.status_counts.map((item) => `
    <option value="${productionEscape(item.status)}">${productionEscape(item.status)} (${productionEscape(item.count)})</option>
  `).join("")}`;
  if (Array.from(select.options).some((option) => option.value === current)) select.value = current;
}

function renderProductionOrders(data) {
  productionState.rows = data.rows || [];
  const visibleIds = new Set(productionState.rows.map((row) => row.id));
  productionState.selected = new Set(Array.from(productionState.selected).filter((id) => visibleIds.has(id)));
  renderProductionSummary(data);
  renderProductionStatusOptions(data);
  $p("#productionOrderInfo").textContent = `${productionPublic ? "工单" : "后台工单"} ${data.database_total} 张，已匹配BOM ${data.matched_bom_count} 张`;
  $p("#productionOrderHint").textContent = `当前显示 ${data.total} 张；黄色行为未匹配BOM，灰色行为已结案`;
  $p("#productionOrderTable").innerHTML = `
    <table class="admin-table production-order-table" data-table-key="production-orders-issue-number-v3" data-min-column-widths="42,120,76,145,150,170,54,60,130,140,105,105,112,130,150,145,250">
      <thead><tr>
        <th data-table-tools-preserve="1"><input id="selectAllProductionOrders" type="checkbox" aria-label="全选当前工单"></th>
        <th>工单编号</th><th>状态</th><th>物料代码</th><th>物料名称</th><th>规格型号</th><th>单位</th><th>数量</th>
        <th>领料情况</th><th>投料单号</th>
        <th>计划开工</th><th>计划完工</th><th>BOM编号</th><th>项目</th><th>SN码</th><th>销售订单</th><th>操作</th>
      </tr></thead>
      <tbody>${productionState.rows.map((row) => `
        <tr class="${productionRowClass(row)}">
          <td><input type="checkbox" data-production-select="${row.id}" ${productionState.selected.has(row.id) ? "checked" : ""}></td>
          <td><strong>${productionEscape(row.work_order_no)}</strong></td>
          <td><span class="production-status">${productionEscape(row.document_status || "-")}</span></td>
          <td>${productionEscape(row.material_code)}</td>
          <td>${productionEscape(row.material_name)}</td>
          <td>${productionMaterialSpecCell(row)}</td>
          <td>${productionEscape(row.unit)}</td>
          <td class="production-qty">${productionEscape(row.planned_quantity)}</td>
          <td><button type="button" class="production-issue-link ${row.issue_summary?.shortage_lines ? "is-shortage" : ""}" data-production-issues="${row.id}">${productionEscape(row.issue_summary?.status || "无领料记录")}${row.issue_summary?.shortage_lines ? ` · ${row.issue_summary.shortage_lines}行` : ""}</button></td>
          <td title="${productionEscape(row.issue_summary?.issue_no_conflict ? `同一工单对应不同投料单号，请核查数据源：${row.issue_summary.issue_nos.join('、')}` : row.issue_no || '')}">${row.issue_summary?.issue_no_conflict ? '<span class="error">投料单号异常</span>' : row.issue_no ? productionCopyValue(row.issue_no) : '-'}</td>
          <td>${productionEscape(row.planned_start_date)}</td>
          <td>${productionEscape(row.planned_finish_date)}</td>
          <td>${row.bom_reference?.matched
            ? `<button type="button" class="parent-code-link" data-production-bom="${row.id}">${productionEscape(row.bom_code)}</button>`
            : `<span class="error" title="未在BOM管理中找到对应产品BOM">${productionEscape(row.bom_code || "未填写")}</span>`}</td>
          <td>${productionEscape(row.project_name || "-")}</td>
          <td>${productionEscape(row.serial_no || "-")}</td>
          <td>${productionEscape(row.sales_order_no || "-")}</td>
          <td>${productionPublic ? "" : `<button type="button" class="icon-btn" data-production-edit="${row.id}">补充信息</button> `}<button type="button" class="icon-btn" data-production-compare="${row.id}">投料/BOM对比</button>${["下达", "已下达", "开工中"].includes(row.document_status) && row.bom_reference?.matched ? ` <button type="button" class="icon-btn" data-production-cross="${row.id}">同BOM对比</button>` : ""}</td>
        </tr>
      `).join("")}</tbody>
    </table>
  `;
  const orderTable = $p("#productionOrderTable table");
  orderTable.dataset.initialColumnWidths = Array.from(orderTable.tHead.rows[0].cells,
    (cell, index) => index === 6 ? 64 : index === 7 ? 72 : Math.ceil(cell.getBoundingClientRect().width)).join(",");
  window.TableTools.attachRemote(orderTable, { columns: productionListColumns,
    state: productionListTools, endpoint: productionEndpoint("/api/production-orders"), params: productionListParams,
    reload: async () => { productionListTools.page = 1; await loadProductionOrders(); } });
  window.TableTools.renderPager($p("#productionOrderTable"), data,
    (page) => { productionListTools.page = page; loadProductionOrders(); });
  bindProductionTableActions();
  updateProductionExportButton();
}

function bindProductionTableActions() {
  $p("#selectAllProductionOrders")?.addEventListener("change", (event) => {
    productionState.rows.forEach((row) => {
      if (event.target.checked) productionState.selected.add(row.id);
      else productionState.selected.delete(row.id);
    });
    $p("#productionOrderTable").querySelectorAll("[data-production-select]").forEach((box) => {
      box.checked = event.target.checked;
    });
    updateProductionExportButton();
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-select]").forEach((box) => {
    box.addEventListener("change", () => {
      const id = Number(box.dataset.productionSelect);
      if (box.checked) productionState.selected.add(id);
      else productionState.selected.delete(id);
      updateProductionExportButton();
    });
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-edit]").forEach((button) => {
    button.addEventListener("click", () => openProductionEdit(Number(button.dataset.productionEdit)));
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-bom]").forEach((button) => {
    button.addEventListener("click", () => loadProductionBom(Number(button.dataset.productionBom)).catch(showProductionError));
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-issues]").forEach((button) => {
    button.addEventListener("click", () => openProductionIssues(Number(button.dataset.productionIssues)));
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-compare]").forEach((button) => {
    button.addEventListener("click", () => openProductionReport("comparison", Number(button.dataset.productionCompare)));
  });
  $p("#productionOrderTable").querySelectorAll("[data-production-cross]").forEach((button) => {
    button.addEventListener("click", () => openProductionCrossComparison(Number(button.dataset.productionCross)));
  });
}

function updateProductionExportButton() {
  const button = $p("#exportProductionOrdersBtn");
  button.disabled = productionState.selected.size === 0;
  button.textContent = productionState.selected.size
    ? `导出电子工单 (${productionState.selected.size})`
    : "导出电子工单";
  window.updateProductionCrossButton?.();
  window.updateProductionLabelsButton?.();
}

async function loadProductionOrders() {
  $p("#productionOrderResult").textContent = "正在加载生产工单...";
  const params = productionListParams();
  const { body } = await productionApi(`/api/production-orders?${params}`);
  renderProductionOrders(body);
  $p("#productionOrderResult").textContent = `加载完成：当前 ${body.total} 张工单`;
}

function formValues(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function showProductionIssueError(error) {
  $p("#productionIssueTable").innerHTML = `<div class="result-box error">${productionEscape(error.message || error)}</div>`;
}

function productionMaterialSpecCell(row) {
  const value = String(row.spec || "");
  if (!value) return "";
  if (String(row.drawing_preview_url || "").trim()) {
    return `<a class="drawing-preview-link" href="${productionEscape(row.drawing_preview_url)}" target="_blank" rel="noopener noreferrer" title="在线预览 PDF 图纸">${productionEscape(value)}</a>`;
  }
  const links = window.MaterialExternalLinks?.resolve({ ...row.spec_link_context, ...row }, "spec");
  if (links?.product?.url) {
    return `<a class="external-material-link" href="${productionEscape(links.product.url)}" target="_blank" rel="noopener noreferrer" title="${productionEscape(links.product.title || "打开产品型号链接")}">${productionEscape(value)}</a>`;
  }
  return productionEscape(value);
}

function productionIssueHeaderText(header, key) {
  const values = header?.[key] || [];
  return values.length ? values.join("、") : "-";
}


function productionCopyValue(value) {
  const text = String(value || "");
  return `<span class="production-copy-value" role="button" tabindex="0" data-production-copy="${productionEscape(text)}" title="点击复制">${productionEscape(text)}</span>`;
}

function productionDetailHeading(titleId, contextId, product, header, view, extra = []) {
  const title = $p(titleId);
  const values = [product?.material_code, product?.material_name, product?.spec].filter(Boolean);
  title.classList.toggle("production-product-title", values.length > 0);
  title.innerHTML = values.length
    ? `<span class="production-product-label">产品</span>${values.map(productionCopyValue).join(" ")}`
    : productionEscape(view);
  const fields = [["工单号：", header?.work_order_no], ["投料单号：", header?.issue_no],
    ["BOM编号：", header?.bom_code], ["项目：", header?.project_name]];
  $p(contextId).innerHTML = fields.map(([label, items]) =>
    `<span class="production-context-field"><span>${label}</span>${items?.length ? items.map(productionCopyValue).join("、") : "-"}</span>`
  ).concat([`<span>${productionEscape(view)}</span>`, ...extra.map((text) => `<span>${productionEscape(text)}</span>`)])
    .join('<span class="production-issue-context-separator"> | </span>');
}

async function copyProductionContext(target) {
  const value = target.dataset.productionCopy;
  try {
    if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
    await navigator.clipboard.writeText(value);
  } catch {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.style.cssText = "position:fixed;opacity:0";
    (target.closest("dialog[open]") || document.body).appendChild(textarea);
    textarea.select();
    const copied = document.execCommand("copy");
    textarea.remove();
    if (!copied) { target.title = "可选中文字后按 Ctrl+C 复制"; return; }
  }
  target.title = "已复制";
  target.classList.add("is-copied");
  window.setTimeout(() => { target.classList.remove("is-copied"); target.title = "点击复制"; }, 1200);
}

document.addEventListener("click", (event) => {
  const target = event.target.closest("[data-production-copy]");
  if (target) copyProductionContext(target);
});
document.addEventListener("keydown", (event) => {
  if (!["Enter", " "].includes(event.key)) return;
  const target = event.target.closest("[data-production-copy]");
  if (target) { event.preventDefault(); copyProductionContext(target); }
});

function openProductionIssues(orderId) {
  productionState.issueOrderId = orderId;
  productionState.issuePage = 1;
  productionIssueTools.filters = new Map();
  productionIssueTools.sort = { index: -1, direction: "" };
  $p("#productionIssueQuery").value = "";
  $p("#productionIssueShortageOnly").checked = false;
  $p("#productionIssueTitle").textContent = "投料与领料明细";
  $p("#productionIssueTitle").classList.remove("production-product-title");
  $p("#productionIssueContext").textContent = "";
  $p("#productionIssueSummary").textContent = "";
  $p("#productionIssueDialog").showModal();
  loadProductionIssues().catch(showProductionIssueError);
}

async function loadProductionIssues() {
  const orderId = productionState.issueOrderId;
  if (!orderId) return;
  const requestId = ++productionState.issueRequest;
  $p("#productionIssueTable").innerHTML = `<div class="result-box">正在读取领料明细...</div>`;
  const params = productionIssueParams();
  let body;
  try {
    ({ body } = await productionApi(`/api/production-orders/${orderId}/material-issues?${params}`));
  } catch (error) {
    if (requestId === productionState.issueRequest) showProductionIssueError(error);
    return;
  }
  if (requestId !== productionState.issueRequest) return;
  const summary = body.summary;
  productionState.issuePage = body.page;
  productionState.issuePages = body.pages;
  const header = body.header || {};
  productionDetailHeading("#productionIssueTitle", "#productionIssueContext", body.order,
    { ...header, work_order_no: [body.order.work_order_no] }, "领料与欠料明细",
    [`审核：${productionIssueHeaderText(header, "audit_flag")}`]);
  $p("#productionIssueSummary").textContent = `${summary.status} · 投料单 ${summary.document_count} 张 · 明细 ${summary.line_count} 行 · 欠料 ${summary.shortage_lines} 行`;
  $p("#productionIssueSource").textContent = summary.imported_at ? `领料数据同步：${summary.imported_at.replace("T", " ")}` : "领料表中未找到该工单的投料记录";
  $p("#productionIssuePage").textContent = `${body.page} / ${body.pages} 页 · ${body.total} 行`;
  $p("#productionIssuePrev").disabled = body.page <= 1;
  $p("#productionIssueNext").disabled = body.page >= body.pages;
  const rows = body.rows || [];
  $p("#productionIssueTable").innerHTML = `
    <table class="admin-table production-issue-table" data-table-key="production-material-issues-v2" data-initial-column-widths="48,165,190,220,64,88,88,88,85,88,88,88,120,155" data-min-column-widths="36,100,80,90,42,65,65,65,65,65,65,65,80,100">
      <thead><tr><th>序号</th><th>物料代码</th><th>物料名称</th><th>规格型号</th><th>单位</th><th>应发数量</th><th>已领数量</th><th>未领数量</th><th>领料状态</th><th>已请购</th><th>在途</th><th>待入库</th><th>库存</th><th>仓位</th></tr></thead>
      <tbody>${rows.map((row, index) => `<tr>
        <td>${(body.page - 1) * body.page_size + index + 1}</td>
        <td>${productionEscape(row.material_code)}</td><td>${productionEscape(row.material_name)}</td><td>${productionMaterialSpecCell(row)}</td><td>${productionEscape(row.unit)}</td>
        <td class="production-qty">${productionEscape(row.required_quantity)}</td><td class="production-qty">${productionEscape(row.issued_quantity)}</td>
        <td class="production-qty ${row.status === "欠料" ? "issue-outstanding" : ""}">${productionEscape(row.unissued_quantity)}</td>
        <td>${productionEscape(row.status)}</td>
        <td class="production-qty">${row.status === "欠料" ? productionEscape(row.material_condition?.requested_qty || "0") : ""}</td>
        <td class="production-qty">${row.status === "欠料" ? productionEscape(row.material_condition?.in_transit_qty || "0") : ""}</td>
        <td class="production-qty">${row.status === "欠料" ? productionEscape(row.material_condition?.pending_inbound_qty || "0") : ""}</td>
        <td class="production-qty">${row.status === "欠料" ? productionEscape(row.material_condition?.stock_qty || "0") : ""}</td>
        <td title="${row.status === "欠料" ? productionEscape(row.material_condition?.location_text || "") : ""}">${row.status === "欠料" ? productionEscape(row.material_condition?.warehouse_stock_text || "无库存") : ""}</td>
      </tr>`).join("") || '<tr data-table-group-row><td colspan="14">没有符合条件的领料明细</td></tr>'}</tbody>
    </table>`;
  const issueTable = $p("#productionIssueTable table");
  if (issueTable) {
    window.TableTools.attachRemote(issueTable, {
      columns: productionIssueColumns, state: productionIssueTools,
      endpoint: () => productionEndpoint(`/api/production-orders/${productionState.issueOrderId}/material-issues`), params: productionIssueParams,
      reload: async () => { productionState.issuePage = 1; await loadProductionIssues(); },
    });
  }
  window.enhanceDataTables?.($p("#productionIssueTable"));
}

async function refreshProductionIssues() {
  const button = $p("#refreshProductionIssuesBtn");
  button.disabled = true;
  button.textContent = "刷新中...";
  try {
    const { body } = await productionApi("/api/production-orders/refresh-material-issues", { method: "POST" });
    await loadProductionOrders();
    const result = body.groups.production_issue.result;
    $p("#productionOrderResult").textContent = `领料已刷新：${result.detail_rows} 行，关联 ${result.matched_orders} 张工单${result.unmatched_order_nos.length ? `；未匹配工单：${result.unmatched_order_nos.join("、")}` : ""}`;
    if ($p("#productionIssueDialog").open) await loadProductionIssues();
  } finally {
    button.disabled = false;
    button.textContent = "刷新领料";
  }
}

function openProductionReport(mode, orderId = null, comparisonMode = "direct") {
  productionState.reportMode = mode;
  productionState.reportOrderId = orderId;
  productionState.reportPage = 1;
  productionReportTools.filters = new Map();
  productionReportTools.sort = { index: -1, direction: "" };
  $p("#productionReportQuery").value = "";
  $p("#productionCompareMode").value = comparisonMode;
  $p("#productionDifferencesOnly").checked = true;
  $p("#productionCompareMode").hidden = mode !== "comparison";
  $p("#productionDifferenceLabel").hidden = mode !== "comparison";
  $p("#productionReportTitle").textContent = mode === "comparison" ? "投料与BOM差异对比" : "所有工单欠料汇总";
  $p("#productionReportTitle").classList.remove("production-product-title");
  $p("#productionReportContext").textContent = "";
  $p("#productionReportSummary").textContent = "";
  $p("#productionReportDialog").showModal();
  loadProductionReport();
}

async function loadProductionReport() {
  const request = ++productionState.reportRequest;
  const comparison = productionState.reportMode === "comparison";
  const params = productionReportParams();
  $p("#productionReportTable").innerHTML = '<div class="result-box">正在加载...</div>';
  try {
    const path = comparison ? `/api/production-orders/${productionState.reportOrderId}/bom-comparison` : "/api/production-orders/material-shortages";
    const { body } = await productionApi(`${path}?${params}`);
    if (request !== productionState.reportRequest) return;
    productionState.reportPage = body.page;
    productionState.reportPages = body.pages;
    const summary = body.summary || {};
    productionDetailHeading("#productionReportTitle", "#productionReportContext",
      comparison ? body.order : body.products?.length === 1 ? body.products[0] : null, body.header,
      comparison ? "投料与BOM差异对比" : `多产品欠料汇总（${body.products?.length || 0}种产品）`,
      comparison ? [`生产数量 ${body.order.planned_quantity}`, `BOM版本 ${body.reference.version || "-"}`]
        : [`涉及 ${summary.order_count} 张工单 · ${summary.material_count} 种物料`]);
    $p("#productionReportSummary").textContent = comparison
      ? Object.entries(body.change_summary || summary).map(([key, count]) => `${key} ${count}`).join(" · ") : `欠料物料 ${body.total} 种`;
    $p("#productionReportSource").textContent = comparison
      ? "理论应发 = 当前BOM用量 × 工单数量 ÷ BOM基准数量；差额 = 投料应发 − 理论应发"
      : "欠料以领料表未领数量为准；库存、在途等为物料总量，未扣减项目分配";
    $p("#productionReportPage").textContent = `${body.page} / ${body.pages} 页 · ${body.total} 行`;
    $p("#productionReportPrev").disabled = body.page <= 1;
    $p("#productionReportNext").disabled = body.page >= body.pages;
    renderProductionReport(body, comparison);
  } catch (error) {
    if (request === productionState.reportRequest) $p("#productionReportTable").innerHTML = `<div class="result-box error">${productionEscape(error.message || error)}</div>`;
  }
}

function renderProductionReport(body, comparison) {
  const rows = body.rows || [];
  if (body.warnings?.length) {
    $p("#productionReportTable").innerHTML = `<div class="result-box">${productionEscape(body.warnings?.join("；") || (comparison ? "没有符合条件的差异明细，可取消“仅看差异”查看全部" : "没有符合条件的欠料明细"))}</div>`;
    return;
  }
  const columns = comparison
    ? [["change_type", "工程变更类型"], ["material_code", "物料代码"], ["material_name", "物料名称"], ["spec", "规格型号"], ["unit", "单位"],
       ["expected_quantity", "理论应发"], ["required_quantity", "投料应发"], ["difference_quantity", "差额"],
       ["status", "对比结果"], ["bom_units", "BOM单位"], ["issue_units", "投料单位"], ["issue_no", "投料单"]]
    : [["work_order_no", "工单号"], ["project_name", "项目"], ["product_name", "工单产品"], ["issue_no", "投料单"],
       ["material_code", "物料代码"], ["material_name", "物料名称"], ["spec", "规格型号"], ["unit", "单位"],
       ["required_quantity", "应发数量"], ["issued_quantity", "已领数量"], ["unissued_quantity", "未领数量"],
       ["requested_qty", "已请购"], ["in_transit_qty", "在途"], ["pending_inbound_qty", "待入库"], ["stock_qty", "库存"], ["warehouse_stock_text", "仓位"], ["imported_at", "领料同步时间"]];
  const widths = columns.map(([key]) => key === "unit" ? 76 : key === "change_type" ? 135 : key.includes("quantity") || key.endsWith("_qty") ? 90 : key === "status" ? 105 : 170);
    $p("#productionReportTable").innerHTML = `<table class="admin-table production-issue-table" data-table-tools-disabled-columns="none" data-table-key="production-${comparison ? `compare-${body.mode}-ecn-v2` : "shortages-v1"}" data-initial-column-widths="${widths.join(",")}">
    <thead><tr>${columns.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((row) => `<tr>${columns.map(([key]) => {
      if (key === "spec") return `<td>${productionMaterialSpecCell(row)}</td>`;
      if (!comparison && key === "work_order_no" && row.order_refs?.length) {
        return `<td>${row.order_refs.map((ref) => ref.order_id
          ? `<button type="button" class="production-issue-link" data-report-order="${ref.order_id}">${productionEscape(ref.work_order_no)}</button>`
          : `<span>${productionEscape(ref.work_order_no)}</span>`).join("、")}</td>`;
      }
      const value = row[key] ?? row.material_condition?.[key] ?? "";
      return `<td class="${key === "unissued_quantity" || key === "status" && row.status !== "一致" ? "issue-outstanding" : ""}" title="${productionEscape(value)}">${productionEscape(value)}</td>`;
    }).join("")}</tr>`).join("") || `<tr data-table-group-row><td colspan="${columns.length}">没有符合条件的明细</td></tr>`}</tbody></table>`;
  const reportTable = $p("#productionReportTable table");
  if (reportTable) {
    window.TableTools.attachRemote(reportTable, {
      columns: columns.map(([key]) => key), state: productionReportTools,
      endpoint: () => productionEndpoint(comparison ? `/api/production-orders/${productionState.reportOrderId}/bom-comparison` : "/api/production-orders/material-shortages"),
      params: productionReportParams,
      reload: async () => { productionState.reportPage = 1; await loadProductionReport(); },
    });
  }
  window.enhanceDataTables?.($p("#productionReportTable"));
  $p("#productionReportTable").querySelectorAll("[data-report-order]").forEach((button) => {
    button.addEventListener("click", () => openProductionIssues(Number(button.dataset.reportOrder)));
  });
}

function openProductionEdit(orderId) {
  const row = productionState.rows.find((item) => item.id === orderId);
  if (!row) return;
  productionState.editingId = orderId;
  const form = $p("#productionOrderEditForm");
  [
    "project_name", "serial_no", "maker", "owner", "production_workshop", "production_type",
    "material_attr", "batch_no", "issued_date", "demand_review_no", "drawing_no", "sop_no",
    "over_receipt_ratio", "under_receipt_ratio", "work_order_remark", "attachments",
  ].forEach((field) => { form.elements[field].value = row[field] || ""; });
  $p("#productionOrderEditContext").textContent = `${row.work_order_no} · ${row.document_status || "未填写状态"}`;
  $p("#editMaterialCode").textContent = row.material_code || "-";
  $p("#editMaterialName").textContent = row.material_name || "-";
  $p("#editMaterialSpec").textContent = row.spec || "-";
  $p("#editBomCode").textContent = row.bom_code || "-";
  $p("#productionOrderEditResult").textContent = "金蝶来源字段不可在此修改";
  $p("#productionOrderEditDialog").showModal();
}

function closeProductionEdit() {
  productionState.editingId = null;
  $p("#productionOrderEditDialog").close();
}

async function saveProductionEdit(event) {
  event.preventDefault();
  if (!productionState.editingId) return;
  const result = $p("#productionOrderEditResult");
  result.textContent = "保存中...";
  const { body } = await productionApi(`/api/production-orders/${productionState.editingId}`, {
    method: "PUT",
    body: JSON.stringify(formValues(event.currentTarget)),
  });
  const index = productionState.rows.findIndex((row) => row.id === body.id);
  if (index >= 0) productionState.rows[index] = body;
  closeProductionEdit();
  await loadProductionOrders();
}

async function loadProductionBom(orderId) {
  const panel = $p("#productionBomPanel");
  panel.hidden = false;
  $p("#productionBomTable").innerHTML = `<div class="result-box">正在展开产品BOM...</div>`;
  const { body } = await productionApi(`/api/production-orders/${orderId}/bom`);
  const order = body.order;
  const reference = body.reference;
  $p("#productionBomTitle").textContent = `${order.work_order_no} · 产品BOM`;
  $p("#productionBomHint").textContent = `${order.material_code} ${order.material_name} ${order.spec}`;
  if (!reference.matched || !body.bom) {
    $p("#productionBomSummary").innerHTML = `<span class="error">${productionEscape(reference.message)}</span>`;
    $p("#productionBomTable").innerHTML = "";
    return;
  }
  $p("#openBomManagementBtn").href = reference.path;
  $p("#productionBomSummary").innerHTML = `
    <strong>${productionEscape(reference.kingdee_bom_code || reference.structure_code)}</strong>
    <span>结构层级 ${productionEscape(body.bom.structure_level_count)}</span>
    <span>模块BOM ${productionEscape(body.bom.module_bom_count)}</span>
    <span>末级物料 ${productionEscape(body.bom.terminal_count)}</span>
  `;
  const rows = body.bom.rows || [];
  $p("#productionBomTable").innerHTML = rows.length ? `
    <table class="admin-table production-bom-table" data-table-key="production-order-bom" data-min-column-widths="55,150,160,180,90,90,80,150">
      <thead><tr><th>层级</th><th>物料代码</th><th>名称</th><th>规格型号</th><th>单层用量</th><th>累计用量</th><th>单位</th><th>备注</th></tr></thead>
      <tbody>${rows.map((row) => `
        <tr><td>${productionEscape(row.level)}</td><td>${productionEscape(row.child_code)}</td><td>${productionEscape(row.child_name)}</td>
        <td>${window.MaterialExternalLinks.renderSpec(row, "child_spec")}</td><td class="production-qty">${productionEscape(row.quantity)}</td>
        <td class="production-qty">${productionEscape(row.cumulative_quantity)}</td><td>${productionEscape(row.unit)}</td><td>${productionEscape(row.remark)}</td></tr>
      `).join("")}</tbody>
    </table>
  ` : `<div class="result-box">该BOM没有可显示的子项</div>`;
  window.enhanceDataTables?.($p("#productionBomTable"));
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

function filenameFromDisposition(response, fallback) {
  const value = response.headers.get("content-disposition") || "";
  const encoded = value.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (encoded) return decodeURIComponent(encoded);
  return value.match(/filename="?([^";]+)"?/i)?.[1] || fallback;
}

async function exportProductionOrders() {
  const button = $p("#exportProductionOrdersBtn");
  button.disabled = true;
  button.textContent = "正在生成...";
  try {
    const { body, response } = await productionApi("/api/production-orders/export", {
      method: "POST",
      body: JSON.stringify({ order_ids: Array.from(productionState.selected) }),
    });
    const url = URL.createObjectURL(body);
    const link = document.createElement("a");
    link.href = url;
    link.download = filenameFromDisposition(response, productionState.selected.size === 1 ? "生产任务单.docx" : "生产任务单.zip");
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    $p("#productionOrderResult").textContent = `已生成 ${productionState.selected.size} 张电子工单`;
  } finally {
    updateProductionExportButton();
  }
}

function showProductionError(error) {
  $p("#productionOrderResult").innerHTML = `<span class="error">${productionEscape(error.message || error)}</span>`;
}

$p("#queryProductionOrdersBtn").addEventListener("click", () => loadProductionOrders().catch(showProductionError));
$p("#refreshProductionOrdersBtn").addEventListener("click", () => loadProductionOrders().catch(showProductionError));
$p("#refreshProductionIssuesBtn").addEventListener("click", () => refreshProductionIssues().catch(showProductionError));
$p("#productionOrderIssueStatus").addEventListener("change", () => loadProductionOrders().catch(showProductionError));
$p("#productionOrderStatus").addEventListener("change", () => loadProductionOrders().catch(showProductionError));
$p("#productionOrderBomMatch").addEventListener("change", () => loadProductionOrders().catch(showProductionError));
$p("#productionOrderQuery").addEventListener("input", () => {
  window.clearTimeout(productionState.searchTimer);
  productionState.searchTimer = window.setTimeout(() => loadProductionOrders().catch(showProductionError), 250);
});
$p("#exportProductionOrdersBtn").addEventListener("click", () => exportProductionOrders().catch(showProductionError));
$p("#productionOrderEditForm").addEventListener("submit", (event) => saveProductionEdit(event).catch((error) => {
  $p("#productionOrderEditResult").innerHTML = `<span class="error">${productionEscape(error.message)}</span>`;
}));
$p("#closeProductionOrderEditBtn").addEventListener("click", closeProductionEdit);
$p("#cancelProductionOrderEditBtn").addEventListener("click", closeProductionEdit);
$p("#closeProductionBomBtn").addEventListener("click", () => { $p("#productionBomPanel").hidden = true; });
window.addEventListener("data-source-synced", (event) => {
  if (["production_orders", "production_issues"].includes(event.detail?.sourceKey)) {
    loadProductionOrders().catch(showProductionError);
    if ($p("#productionIssueDialog").open) loadProductionIssues().catch(showProductionIssueError);
  }
});

$p("#closeProductionIssuesBtn").addEventListener("click", () => $p("#productionIssueDialog").close());
$p("#productionIssueDialog").addEventListener("close", () => {
  ++productionState.issueRequest;
  productionState.issueOrderId = null;
  window.clearTimeout(productionState.issueTimer);
  $p("#productionIssueDialog .table-filter-menu")?.remove();
});
$p("#productionIssueShortageOnly").addEventListener("change", () => { productionState.issuePage = 1; loadProductionIssues().catch(showProductionIssueError); });
$p("#productionIssueQuery").addEventListener("input", () => {
  window.clearTimeout(productionState.issueTimer);
  productionState.issueTimer = window.setTimeout(() => { productionState.issuePage = 1; loadProductionIssues().catch(showProductionIssueError); }, 250);
});
$p("#productionIssuePrev").addEventListener("click", () => {
  if (productionState.issuePage > 1) { --productionState.issuePage; loadProductionIssues().catch(showProductionIssueError); }
});
$p("#productionIssueNext").addEventListener("click", () => {
  if (productionState.issuePage < productionState.issuePages) { ++productionState.issuePage; loadProductionIssues().catch(showProductionIssueError); }
});

loadProductionOrders().catch(showProductionError);

$p("#productionShortagesBtn").addEventListener("click", () => openProductionReport("shortages"));
$p("#productionIssueCompareBtn").addEventListener("click", () => {
  if (productionState.issueOrderId) {
    const orderId = productionState.issueOrderId;
    $p("#productionIssueDialog").close();
    openProductionReport("comparison", orderId);
  }
});
$p("#closeProductionReportBtn").addEventListener("click", () => $p("#productionReportDialog").close());
$p("#productionReportDialog").addEventListener("close", () => {
  ++productionState.reportRequest;
  window.clearTimeout(productionState.reportTimer);
  $p("#productionReportDialog .table-filter-menu")?.remove();
});
$p("#productionReportQuery").addEventListener("input", () => {
  window.clearTimeout(productionState.reportTimer);
  productionState.reportTimer = window.setTimeout(() => { productionState.reportPage = 1; loadProductionReport(); }, 250);
});
for (const selector of ["#productionCompareMode", "#productionDifferencesOnly"]) {
  $p(selector).addEventListener("change", () => { productionState.reportPage = 1; loadProductionReport(); });
}
$p("#productionReportPrev").addEventListener("click", () => {
  if (productionState.reportPage > 1) { --productionState.reportPage; loadProductionReport(); }
});
$p("#productionReportNext").addEventListener("click", () => {
  if (productionState.reportPage < productionState.reportPages) { ++productionState.reportPage; loadProductionReport(); }
});
