const productionBomSummary = {
  page: 1, pages: 1, columns: [], request: 0, timer: null,
  tools: { filters: new Map(), sort: { index: -1, direction: "" } },
};
const productionBomSummaryEndpoint = "/api/production-orders/bom-comparison-summary";

function productionBomSummaryParams() {
  return window.TableTools.remoteParams(new URLSearchParams({
    query: $p("#productionBomSummaryQuery").value.trim(),
    mode: $p("#productionBomSummaryMode").value,
    page: productionBomSummary.page, page_size: 100,
  }), productionBomSummary.columns.map(([key]) => key),
  productionBomSummary.tools.filters, productionBomSummary.tools.sort);
}

async function loadProductionBomSummary() {
  const state = productionBomSummary;
  const request = ++state.request;
  const container = $p("#productionBomSummaryTable");
  container.innerHTML = '<div class="result-box">正在核对全部工单的投料与BOM...</div>';
  $p("#productionBomSummaryPrev").disabled = true;
  $p("#productionBomSummaryNext").disabled = true;
  $p("#productionBomSummaryNotice").textContent = "";
  try {
    const { body } = await productionApi(`${productionBomSummaryEndpoint}?${productionBomSummaryParams()}`);
    if (request !== state.request || !$p("#productionBomSummaryDialog").open) return;
    state.columns = body.columns;
    state.page = body.page;
    state.pages = body.pages;
    $p("#productionBomSummarySummary").textContent = `全部 ${body.total_orders} 张工单 · 已核对 ${body.checked_orders} 张 · ${body.different_orders} 张存在差异 · 当前筛选 ${body.total} 项`;
    const notice = $p("#productionBomSummaryNotice");
    notice.classList.toggle("is-warning", Boolean(body.warnings.length));
    notice.innerHTML = body.warnings.length ? `<details><summary>${body.warnings.length} 项数据待核对</summary>${body.warnings.map(text => `<p>${productionEscape(text)}</p>`).join("")}</details>` : "";
    const widths = body.columns.map(([key]) => key === "unit" || key.endsWith("_units") ? 65
      : key.includes("quantity") ? 90 : key === "change_type" || key === "document_status" ? 105
        : key === "spec" || key === "product_spec" ? 200 : 160);
    container.innerHTML = `<table class="admin-table production-issue-table" data-table-tools-disabled-columns="none" data-table-key="production-bom-summary-v1" data-initial-column-widths="${widths.join(",")}">
      <thead><tr>${body.columns.map(([, title]) => `<th>${productionEscape(title)}</th>`).join("")}</tr></thead>
      <tbody>${body.rows.map(row => `<tr>${body.columns.map(([key]) => {
        if (key === "work_order_no") return `<td><button class="production-issue-link" type="button" data-bom-summary-order="${row.order_id}">${productionEscape(row.work_order_no)}</button></td>`;
        if (key === "spec") return `<td>${productionMaterialSpecCell(row)}</td>`;
        const value = row[key] ?? "";
        const cellClass = key.includes("quantity") ? "production-qty" : key === "unit" || key.endsWith("_units") ? "production-unit" : "";
        return `<td class="${cellClass}" title="${productionEscape(value)}">${productionEscape(value)}</td>`;
      }).join("")}</tr>`).join("") || `<tr data-table-group-row><td colspan="${body.columns.length}">没有符合条件的差异明细</td></tr>`}</tbody></table>`;
    window.TableTools.attachRemote(container.querySelector("table"), {
      columns: body.columns.map(([key]) => key), state: state.tools,
      endpoint: () => productionEndpoint(productionBomSummaryEndpoint), params: productionBomSummaryParams,
      reload: async () => { state.page = 1; await loadProductionBomSummary(); },
    });
    window.enhanceDataTables?.(container);
    container.querySelectorAll("[data-bom-summary-order]").forEach(button => {
      button.addEventListener("click", () => {
        const mode = $p("#productionBomSummaryMode").value;
        $p("#productionBomSummaryDialog").close();
        openProductionReport("comparison", Number(button.dataset.bomSummaryOrder), mode);
      });
    });
    $p("#productionBomSummaryPage").textContent = `${body.page} / ${body.pages} 页 · ${body.total} 项`;
    $p("#productionBomSummaryPrev").disabled = body.page <= 1;
    $p("#productionBomSummaryNext").disabled = body.page >= body.pages;
  } catch (error) {
    if (request === state.request && $p("#productionBomSummaryDialog").open) {
      container.innerHTML = `<div class="result-box error">${productionEscape(error.message)}</div>`;
    }
  }
}

$p("#productionBomSummaryBtn").addEventListener("click", () => {
  const state = productionBomSummary;
  state.page = 1;
  state.columns = [];
  state.tools.filters = new Map();
  state.tools.sort = { index: -1, direction: "" };
  $p("#productionBomSummaryQuery").value = "";
  $p("#productionBomSummaryMode").value = "direct";
  $p("#productionBomSummaryDialog").showModal();
  loadProductionBomSummary();
});
$p("#productionBomSummaryClose").addEventListener("click", () => $p("#productionBomSummaryDialog").close());
$p("#productionBomSummaryDialog").addEventListener("close", () => {
  ++productionBomSummary.request;
  window.clearTimeout(productionBomSummary.timer);
});
function resetProductionBomSummaryPage() {
  productionBomSummary.page = 1;
  loadProductionBomSummary();
}
$p("#productionBomSummaryQuery").addEventListener("input", () => {
  window.clearTimeout(productionBomSummary.timer);
  productionBomSummary.timer = window.setTimeout(resetProductionBomSummaryPage, 250);
});
$p("#productionBomSummaryMode").addEventListener("change", resetProductionBomSummaryPage);
$p("#productionBomSummaryReload").addEventListener("click", () => {
  window.clearTimeout(productionBomSummary.timer);
  resetProductionBomSummaryPage();
});
$p("#productionBomSummaryPrev").addEventListener("click", () => {
  if (productionBomSummary.page > 1) { --productionBomSummary.page; loadProductionBomSummary(); }
});
$p("#productionBomSummaryNext").addEventListener("click", () => {
  if (productionBomSummary.page < productionBomSummary.pages) { ++productionBomSummary.page; loadProductionBomSummary(); }
});
