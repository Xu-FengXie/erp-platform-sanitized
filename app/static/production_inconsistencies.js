const productionInconsistencies = {
  page: 1, pages: 1, columns: [], request: 0, timer: null,
  tools: { filters: new Map(), sort: { index: -1, direction: "" } },
};
const inconsistenciesEndpoint = `${crossEndpoint}/inconsistencies`;

function productionInconsistenciesParams() {
  return window.TableTools.remoteParams(new URLSearchParams({
    query: $p("#productionInconsistenciesQuery").value.trim(),
    page: productionInconsistencies.page, page_size: 100,
  }), ["", ...productionInconsistencies.columns.map(([key]) => key)],
  productionInconsistencies.tools.filters, productionInconsistencies.tools.sort);
}

async function loadProductionInconsistencies() {
  const state = productionInconsistencies;
  const request = ++state.request;
  const container = $p("#productionInconsistenciesTable");
  container.innerHTML = '<div class="result-box">正在核对全部同BOM工单...</div>';
  $p("#productionInconsistenciesPrev").disabled = true;
  $p("#productionInconsistenciesNext").disabled = true;
  $p("#productionInconsistenciesNotice").textContent = "";
  try {
    const { body } = await productionApi(`${inconsistenciesEndpoint}?${productionInconsistenciesParams()}`);
    if (request !== state.request || !$p("#productionInconsistenciesDialog").open) return;
    state.columns = body.columns;
    state.page = body.page;
    state.pages = body.pages;
    $p("#productionInconsistenciesSummary").textContent = `已核对 ${body.checked_groups} 组 · ${body.inconsistent_groups} 组工单不一致 · 当前筛选 ${body.total} 项`;
    const notice = $p("#productionInconsistenciesNotice");
    notice.classList.toggle("is-warning", Boolean(body.warnings.length));
    notice.innerHTML = body.warnings.length ? `<details><summary>${body.warnings.length} 项数据待核对，点击查看</summary>${body.warnings.map((text) => `<p>${productionEscape(text)}</p>`).join("")}</details>` : "";
    const widths = body.columns.map(([key]) => key === "order_quantities" ? 480 : key === "reason" ? 260 : 160);
    container.innerHTML = `<table class="admin-table production-issue-table" data-table-tools-disabled-columns="none" data-table-key="production-inconsistencies-v1" data-initial-column-widths="${[72, ...widths].join(",")}">
      <thead><tr><th>操作</th>${body.columns.map(([, title]) => `<th>${productionEscape(title)}</th>`).join("")}</tr></thead>
      <tbody>${body.rows.map((row) => `<tr><td><button class="icon-btn" type="button" data-inconsistency-order="${row.seed_order_id}">对比</button></td>${body.columns.map(([key]) => `<td title="${productionEscape(row[key] ?? "")}">${productionEscape(row[key] ?? "")}</td>`).join("")}</tr>`).join("") || `<tr data-table-group-row><td colspan="${body.columns.length + 1}">没有符合条件的不一致明细</td></tr>`}</tbody></table>`;
    window.TableTools.attachRemote(container.querySelector("table"), {
      columns: ["", ...body.columns.map(([key]) => key)], state: state.tools,
      endpoint: () => inconsistenciesEndpoint,
      params: productionInconsistenciesParams,
      reload: async () => { state.page = 1; await loadProductionInconsistencies(); },
    });
    window.enhanceDataTables?.(container);
    container.querySelectorAll("[data-inconsistency-order]").forEach((button) => {
      button.addEventListener("click", () => {
        $p("#productionInconsistenciesDialog").close();
        openProductionCrossComparison(Number(button.dataset.inconsistencyOrder));
      });
    });
    $p("#productionInconsistenciesPage").textContent = `${body.page} / ${body.pages} · ${body.total} 项`;
    $p("#productionInconsistenciesPrev").disabled = body.page <= 1;
    $p("#productionInconsistenciesNext").disabled = body.page >= body.pages;
  } catch (error) {
    if (request === state.request && $p("#productionInconsistenciesDialog").open) {
      container.innerHTML = `<div class="result-box error">${productionEscape(error.message)}</div>`;
    }
  }
}

$p("#productionInconsistenciesBtn").addEventListener("click", () => {
  productionInconsistencies.page = 1;
  productionInconsistencies.columns = [];
  productionInconsistencies.tools.filters = new Map();
  productionInconsistencies.tools.sort = { index: -1, direction: "" };
  $p("#productionInconsistenciesQuery").value = "";
  $p("#productionInconsistenciesDialog").showModal();
  loadProductionInconsistencies();
});
$p("#productionInconsistenciesClose").addEventListener("click", () => $p("#productionInconsistenciesDialog").close());
$p("#productionInconsistenciesDialog").addEventListener("close", () => {
  ++productionInconsistencies.request;
  window.clearTimeout(productionInconsistencies.timer);
});
$p("#productionInconsistenciesQuery").addEventListener("input", () => {
  window.clearTimeout(productionInconsistencies.timer);
  productionInconsistencies.timer = window.setTimeout(() => {
    productionInconsistencies.page = 1;
    loadProductionInconsistencies();
  }, 250);
});
$p("#productionInconsistenciesReload").addEventListener("click", loadProductionInconsistencies);
$p("#productionInconsistenciesPrev").addEventListener("click", () => {
  if (productionInconsistencies.page > 1) { --productionInconsistencies.page; loadProductionInconsistencies(); }
});
$p("#productionInconsistenciesNext").addEventListener("click", () => {
  if (productionInconsistencies.page < productionInconsistencies.pages) { ++productionInconsistencies.page; loadProductionInconsistencies(); }
});
