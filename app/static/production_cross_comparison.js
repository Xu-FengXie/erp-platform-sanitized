const productionCross = {
  ids: [], candidates: [], columns: [], groups: [], page: 1, pages: 1, request: 0, timer: null,
  tools: { filters: new Map(), sort: { index: -1, direction: "" } },
};
const crossEndpoint = productionEndpoint("/api/production-orders/bom-cross-comparison");

window.updateProductionCrossButton = () => {
  const rows = productionState.rows.filter((row) => productionState.selected.has(row.id));
  const eligible = rows.length === 0 || rows.some((row) => ["下达", "已下达", "开工中"].includes(row.document_status));
  $p("#productionCrossCompareBtn").disabled = !eligible;
  $p("#productionCrossCompareBtn").title = eligible ? "对比同一BOM的已下达未结案工单" : "请勾选已下达未结案的工单";
};

function productionCrossParams() {
  return window.TableTools.remoteParams(new URLSearchParams({ order_ids: productionCross.ids.join(","),
    mode: $p("#productionCrossMode").value, query: $p("#productionCrossQuery").value.trim(),
    only_differences: String($p("#productionCrossDifferences").checked), page: productionCross.page, page_size: 100,
  }), productionCross.columns.map(([key]) => key), productionCross.tools.filters, productionCross.tools.sort);
}

function resetProductionCrossFilters() {
  productionCross.page = 1;
  productionCross.tools.filters = new Map();
  productionCross.tools.sort = { index: -1, direction: "" };
}

function productionCrossNotice(message, warning = false) {
  $p("#productionCrossNotice").textContent = message;
  $p("#productionCrossNotice").classList.toggle("is-warning", warning);
}

async function openProductionCrossComparison(orderId = null) {
  const ids = Number.isInteger(orderId) ? [orderId] : Array.from(productionState.selected);
  const dialog = $p("#productionCrossDialog");
  resetProductionCrossFilters();
  productionCross.ids = [];
  productionCross.columns = [];
  productionCross.groups = [];
  $p("#productionCrossMode").value = "direct";
  $p("#productionCrossDifferences").checked = true;
  $p("#productionCrossQuery").value = "";
  $p("#productionCrossTitle").textContent = "同BOM工单横向对比";
  $p("#productionCrossTitle").classList.remove("production-product-title");
  $p("#productionCrossContext").textContent = "正在读取同BOM的已下达未结案工单";
  $p("#productionCrossGroup").innerHTML = "";
  $p("#productionCrossGroup").disabled = true;
  $p("#productionCrossOrders").innerHTML = "";
  $p("#productionCrossSummary").textContent = "";
  $p("#productionCrossTable").innerHTML = "";
  $p("#productionCrossExport").disabled = true;
  $p("#productionCrossChanges").disabled = true;
  productionCrossNotice("");
  dialog.showModal();
  const request = ++productionCross.request;
  try {
    const { body } = await productionApi(`${crossEndpoint}/groups`);
    if (request !== productionCross.request || !dialog.open) return;
    productionCross.groups = body.groups;
    if (!body.groups.length) throw new Error("没有已关联BOM的已下达未结案工单");
    const selectedId = ids[ids.length - 1];
    const group = body.groups.find((item) => item.order_ids.includes(selectedId))
      || body.groups.find((item) => ids.some((id) => item.order_ids.includes(id))) || body.groups[0];
    $p("#productionCrossGroup").innerHTML = body.groups.map((item) => `<option value="${item.seed_order_id}">${productionEscape([
      item.product.material_code, item.product.material_name, item.product.spec,
      `BOM ${item.reference.kingdee_bom_code || item.reference.structure_code}`, `${item.order_ids.length}张工单`,
    ].filter(Boolean).join(" · "))}</option>`).join("");
    $p("#productionCrossGroup").value = String(group.seed_order_id);
    $p("#productionCrossGroup").disabled = false;
    await loadProductionCrossGroup(group.seed_order_id, ids);
  } catch (error) {
    if (request === productionCross.request && dialog.open) productionCrossNotice(error.message, true);
  }
}

async function loadProductionCrossGroup(seedId, preferredIds = []) {
  const request = ++productionCross.request;
  resetProductionCrossFilters();
  productionCross.columns = [];
  productionCross.ids = [];
  $p("#productionCrossOrders").innerHTML = "";
  $p("#productionCrossTable").innerHTML = '<div class="result-box">正在读取工单...</div>';
  $p("#productionCrossSummary").textContent = "";
  $p("#productionCrossChanges").disabled = true;
  $p("#productionCrossExport").disabled = true;
  const group = productionCross.groups.find((item) => item.seed_order_id === seedId);
  productionDetailHeading("#productionCrossTitle", "#productionCrossContext", group?.product,
    { bom_code: [group?.reference.kingdee_bom_code || group?.reference.structure_code].filter(Boolean) }, "同BOM工单横向对比");
  try {
    const { body } = await productionApi(`${crossEndpoint}/candidates?order_id=${seedId}`);
    if (request !== productionCross.request || !$p("#productionCrossDialog").open) return;
    productionCross.candidates = body.orders;
    const matchingIds = preferredIds.filter((id) => body.orders.some((row) => row.id === id));
    productionCross.ids = matchingIds.length >= 2 ? matchingIds : body.orders.map((row) => row.id);
    const header = { work_order_no: body.orders.filter((row) => productionCross.ids.includes(row.id)).map((row) => row.work_order_no),
      bom_code: [...new Set(body.orders.filter((row) => productionCross.ids.includes(row.id)).map((row) => row.bom_code).filter(Boolean))],
      project_name: [...new Set(body.orders.filter((row) => productionCross.ids.includes(row.id)).map((row) => row.project_name).filter(Boolean))] };
    productionDetailHeading("#productionCrossTitle", "#productionCrossContext", body.product, header,
      "同BOM工单横向对比", [`BOM版本 ${body.reference.version || "-"}`]);
    $p("#productionCrossOrders").innerHTML = body.orders.map((row) => `<label title="${productionEscape(row.project_name)}"><input type="checkbox" data-cross-order="${row.id}" ${productionCross.ids.includes(row.id) ? "checked" : ""}>${productionEscape(row.work_order_no)} <small>生产 ${productionEscape(row.planned_quantity)}</small></label>`).join("");
    $p("#productionCrossOrders").querySelectorAll("[data-cross-order]").forEach((box) => {
      box.addEventListener("change", () => {
        productionCross.ids = Array.from($p("#productionCrossOrders").querySelectorAll("input:checked"), (node) => Number(node.dataset.crossOrder));
        resetProductionCrossFilters();
        loadProductionCrossComparison();
      });
    });
    await loadProductionCrossComparison();
  } catch (error) {
    if (request === productionCross.request && $p("#productionCrossDialog").open) {
      productionCrossNotice(error.message, true);
      $p("#productionCrossTable").innerHTML = "";
    }
  }
}

async function loadProductionCrossComparison() {
  const request = ++productionCross.request;
  $p("#productionCrossExport").disabled = true;
  $p("#productionCrossChanges").disabled = true;
  $p("#productionCrossSummary").textContent = "";
  $p("#productionCrossPage").textContent = "";
  $p("#productionCrossTable").innerHTML = '<div class="result-box">正在核对...</div>';
  if (productionCross.ids.length < 2) {
    const selected = productionCross.candidates.filter((row) => productionCross.ids.includes(row.id));
    const product = productionCross.groups.find((item) => String(item.seed_order_id) === $p("#productionCrossGroup").value)?.product;
    productionDetailHeading("#productionCrossTitle", "#productionCrossContext", product,
      { work_order_no: selected.map((row) => row.work_order_no), bom_code: [...new Set(selected.map((row) => row.bom_code).filter(Boolean))],
        project_name: [...new Set(selected.map((row) => row.project_name).filter(Boolean))] }, "同BOM工单横向对比");
    productionCrossNotice("同一BOM下至少需要两张已下达未结案工单才能横向对比", true);
    $p("#productionCrossTable").innerHTML = "";
    return;
  }
  try {
    const { body } = await productionApi(`${crossEndpoint}?${productionCrossParams()}`);
    if (request !== productionCross.request || !$p("#productionCrossDialog").open) return;
    productionCross.columns = body.columns;
    productionCross.page = body.page;
    productionCross.pages = body.pages;
    productionDetailHeading("#productionCrossTitle", "#productionCrossContext", body.product, body.header,
      "同BOM工单横向对比", [`BOM版本 ${body.reference.version || "-"}`]);
    $p("#productionCrossSummary").textContent = `${body.orders.length} 张工单 · ` + Object.entries(body.change_summary).map(([key, count]) => `${key} ${count}`).join(" · ");
    productionCrossNotice(body.warnings.length ? body.warnings.join("；") : body.blocked_count
      ? `${body.blocked_count} 项待核对，统一工单有效投料后重新核对`
      : body.change_count ? `工单有效投料已一致，可导出 ${body.change_count} 项工程变更建议` : "工单有效投料与BOM一致，无需变更", Boolean(body.blocked_count || body.warnings.length));
    $p("#productionCrossExport").disabled = false;
    $p("#productionCrossChanges").disabled = !body.can_export_changes;
    $p("#productionCrossPage").textContent = `${body.page} / ${body.pages} · ${body.total} 项`;
    $p("#productionCrossPrev").disabled = body.page <= 1;
    $p("#productionCrossNext").disabled = body.page >= body.pages;
    renderProductionCrossComparison(body);
  } catch (error) {
    if (request !== productionCross.request) return;
    productionCrossNotice(error.message, true);
    $p("#productionCrossTable").innerHTML = "";
  }
}

function renderProductionCrossComparison(body) {
  const widths = body.columns.map(([key]) => key === "material_code" ? 180 : key === "material_name" || key === "spec" ? 150
    : key.endsWith("unit") || key === "bom_units" ? 100 : key === "reason" ? 260 : key === "change_type" ? 100
    : key.startsWith("order_") ? 150 : key === "bom_quantity" ? 115 : 150);
  const columns = body.columns;
  $p("#productionCrossTable").innerHTML = `<table class="admin-table production-issue-table" data-table-tools-disabled-columns="none" data-table-key="production-cross-${body.mode}-${body.orders.map((row) => row.id).join("-")}-v1" data-initial-column-widths="${widths.join(",")}">
    <thead><tr>${columns.map(([key, label]) => {
      const match = key.match(/^order_(\d+)_quantity$/);
      const order = match && body.orders.find((row) => row.id === Number(match[1]));
      const title = order ? `生产数量 ${order.planned_quantity}；${order.project_name || ""}` : label;
      return `<th title="${productionEscape(title)}">${productionEscape(label)}</th>`;
    }).join("")}</tr></thead>
    <tbody>${body.rows.map((row) => `<tr>${columns.map(([key]) => {
      const value = row[key] ?? "";
      const style = row.change_type === "待核对" && (key === "status" || key.startsWith("order_")) ? "cross-unresolved"
        : key === "change_type" && row.change_type !== "无需变更" ? "cross-change" : "";
      const unitKey = key.startsWith("order_") && key.endsWith("_quantity") ? key.replace(/_quantity$/, "_unit") : null;
      const unit = unitKey ? row[unitKey] || "" : "";
      return `<td class="${style}" title="${productionEscape(`${value} ${unit}`.trim())}">${key === "spec" ? window.MaterialExternalLinks.renderSpec(row) : productionEscape(value)}${unit ? ` <small class="production-cross-unit">${productionEscape(unit)}</small>` : ""}</td>`;
    }).join("")}</tr>`).join("") || `<tr data-table-group-row><td colspan="${columns.length}">没有符合条件的明细</td></tr>`}</tbody></table>`;
  const table = $p("#productionCrossTable table");
  window.TableTools.attachRemote(table, { columns: columns.map(([key]) => key), state: productionCross.tools,
    endpoint: () => crossEndpoint, params: productionCrossParams,
    reload: async () => { productionCross.page = 1; await loadProductionCrossComparison(); },
  });
  window.enhanceDataTables?.($p("#productionCrossTable"));
}

async function exportProductionCross(changesOnly) {
  const button = $p(changesOnly ? "#productionCrossChanges" : "#productionCrossExport");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const params = productionCrossParams();
    params.set("changes_only", changesOnly);
    const { body, response } = await productionApi(`${crossEndpoint}/export?${params}`);
    const url = URL.createObjectURL(body);
    const link = document.createElement("a");
    link.href = url;
    link.download = filenameFromDisposition(response, changesOnly ? "BOM工程变更建议.xlsx" : "工单横向对比.xlsx");
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    productionCrossNotice(error.message, true);
  } finally {
    await loadProductionCrossComparison();
  }
}

$p("#productionCrossCompareBtn").addEventListener("click", () => openProductionCrossComparison());
$p("#productionCrossGroup").addEventListener("change", () => {
  $p("#productionCrossQuery").value = "";
  loadProductionCrossGroup(Number($p("#productionCrossGroup").value));
});
$p("#productionCrossClose").addEventListener("click", () => $p("#productionCrossDialog").close());
$p("#productionCrossDialog").addEventListener("close", () => { ++productionCross.request; window.clearTimeout(productionCross.timer); });
$p("#productionCrossReload").addEventListener("click", loadProductionCrossComparison);
$p("#productionCrossExport").addEventListener("click", () => exportProductionCross(false));
$p("#productionCrossChanges").addEventListener("click", () => exportProductionCross(true));
$p("#productionCrossQuery").addEventListener("input", () => {
  window.clearTimeout(productionCross.timer);
  productionCross.timer = window.setTimeout(() => { productionCross.page = 1; loadProductionCrossComparison(); }, 250);
});
for (const selector of ["#productionCrossMode", "#productionCrossDifferences"]) {
  $p(selector).addEventListener("change", () => { resetProductionCrossFilters(); loadProductionCrossComparison(); });
}
$p("#productionCrossPrev").addEventListener("click", () => { if (productionCross.page > 1) { --productionCross.page; loadProductionCrossComparison(); } });
$p("#productionCrossNext").addEventListener("click", () => { if (productionCross.page < productionCross.pages) { ++productionCross.page; loadProductionCrossComparison(); } });
window.updateProductionCrossButton();
