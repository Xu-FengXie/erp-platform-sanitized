const state = {
  rows: [],
  summary: null,
  editingBomItemId: null,
  activeView: "direct",
  activeMetric: "",
  activeDetailLabel: "当前多级BOM",
  selectedBomCode: new URLSearchParams(window.location.search).get("bom_code") || "",
  selectedBomHeaderId: null,
  selectedParentCode: "",
  relationships: null,
  childBomCodes: new Set(),
  bomColorMap: {},
  treeSearch: "",
  bomCategory: "",
  childSearch: "",
  pendingApprovals: [],
  approvalHistory: [],
  bomSummaries: [],
  terminalRows: [],
  treeData: [],
  treeFilters: new Map(),
  treeSort: { index: -1, direction: "" },
  expandedTreePaths: new Set(),
  selectedBomItemIds: new Set(),
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
const bomItemTools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1 };
const bomItemColumns = ["child_code", "module_property_label", "child_name", "child_spec", "child_description", "child_product_name", "child_product_description", "child_supplier", "child_brand_en", "quantity", "unit", "remark", "child_match_status", null];

const BOM_TREE_COLUMNS = Object.freeze([
  { key: "select", label: "选择", width: 42, minWidth: 30, tools: false },
  { key: "serial", label: "序号", width: 55, minWidth: 38, tools: false },
  { key: "code", label: "物料代码", width: 180, minWidth: 95 },
  { key: "module_property", label: "模块属性", width: 132, minWidth: 70 },
  { key: "name", label: "名称", width: 160, minWidth: 75 },
  { key: "spec", label: "规格型号", width: 190, minWidth: 90 },
  { key: "description", label: "描述", width: 230, minWidth: 90 },
  { key: "product_name", label: "Product name", width: 170, minWidth: 90 },
  { key: "product_description", label: "Product description", width: 245, minWidth: 105 },
  { key: "supplier", label: "供应商", width: 110, minWidth: 65 },
  { key: "brand_en", label: "Brand", width: 95, minWidth: 55 },
  { key: "quantity", label: "用量", width: 90, minWidth: 55 },
  { key: "unit", label: "计量单位", width: 80, minWidth: 55 },
  { key: "edit", label: "修改", width: 70, minWidth: 48, tools: false },
  { key: "remark", label: "备注", width: 160, minWidth: 70 },
  { key: "match_status", label: "主数据核对", width: 120, minWidth: 75 },
]);

async function api(path, options = {}) {
  const isForm = options.body instanceof FormData;
  const response = await fetch(path, {
    headers: isForm ? undefined : { "Content-Type": "application/json" },
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body.detail || JSON.stringify(body));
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

function updateBomHeaderActions() {
  const hasSelection = Boolean(state.selectedBomHeaderId);
  const deleteButton = $("#deleteCurrentBomBtn");
  const editButton = $("#editCurrentBomBtn");
  if (deleteButton) deleteButton.disabled = !hasSelection;
  if (editButton) editButton.disabled = !hasSelection;
}

function showBomDeleteError(message) {
  const hint = $("#bomTreeHint");
  if (hint) hint.textContent = `删除BOM失败：${message}`;
  window.alert(`删除BOM失败：${message}`);
}

async function loadBomTransferOptions() {
  const select = $("#bomTransferSelect");
  if (!select) return;
  const items = await api("/api/codex-transfers?module=bom");
  select.innerHTML = `<option value="">选择BOM中转文件</option>${items.map((item) => `
    <option value="${escapeHtml(item.id)}">${escapeHtml(item.name || item.source_name || item.id)} · ${escapeHtml(item.row_count || 0)}行</option>
  `).join("")}`;
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function setFormValues(form, values) {
  Object.entries(values).forEach(([name, value]) => {
    const field = form.elements[name];
    if (field) field.value = value ?? "";
  });
}

function isBomModule(row) {
  const property = String(row?.module_property_label || row?.module_type || "");
  return Boolean(
    row?.child_is_bom
    || row?.has_bom
    || row?.child_type === "bom"
    || row?.node_type === "模块"
    || property.startsWith("模块"),
  );
}

function isNewBomModule(row) {
  return isBomModule(row) && Boolean(
    row?.is_new_module
    || String(row?.modified_reason || "").includes("新增"),
  );
}

function rowClass(row) {
  const classes = [];
  if (row.status === "已禁用") classes.push("status-disabled");
  if (row.status === "待维护") classes.push("status-pending");
  if (!isBomModule(row) && row.child_match_status && row.child_match_status !== "已匹配") classes.push("bom-unmatched-row");
  classes.push(bomColorClass(row.bom_code));
  return classes.join(" ");
}

function bomColorClass(bomCode) {
  const code = String(bomCode || "");
  if (!code) return "";
  if (!(code in state.bomColorMap)) {
    state.bomColorMap[code] = Object.keys(state.bomColorMap).length % 6;
  }
  return `bom-color-${state.bomColorMap[code]}`;
}

function setActiveBomView(view) {
  state.activeView = view;
  const workspace = $("#bomTreeWorkspace");
  if (workspace) workspace.dataset.view = view;
  const deleteSelectedButton = $("#deleteSelectedBomItemsBtn");
  if (deleteSelectedButton) deleteSelectedButton.hidden = view !== "direct";
  const mapping = {
    direct: "showDirectBomBtn",
    terminal: "showTerminalBomBtn",
  };
  Object.entries(mapping).forEach(([name, id]) => {
    const button = $(`#${id}`);
    if (!button) return;
    const active = name === view;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function bindRelatedBomButtons(scope = document) {
  Array.from(scope.querySelectorAll("[data-related-bom]")).forEach((button) => {
    button.addEventListener("click", () => {
      selectBomTree(button.dataset.relatedBom).catch((error) => {
        $("#bomTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
      });
    });
  });
}

function renderSummary(summary) {
  state.summary = summary;
  $("#bomInfo").textContent = summary.latest_import
    ? `最近导入：${summary.latest_import.source_file || "未命名文件"}，导入 ${summary.latest_import.imported_rows} 行`
    : "暂无BOM导入记录";
  const statusText = (summary.status_counts || []).map((item) => `${item.status} ${item.count}`).join("；") || "暂无状态数据";
  const cards = [
    ["rows", summary.total_rows, "BOM明细行", ""],
    ["boms", summary.bom_count, "BOM数量", ""],
    ["finished", summary.finished_bom_count || 0, "成品BOM", ""],
    ["module", summary.module_bom_count || 0, "模块BOM", ""],
    ["assemblies", summary.parent_count, "独立装配体", ""],
    ["components", summary.child_count, "子项物料", ""],
    ["unmatched", summary.unmatched_count || 0, "待核对行", ""],
    ["status", "状态", statusText, "wide-summary"],
    ["rules", summary.rule_issue_count || 0, "规则异常", ""],
  ];
  $("#bomSummary").innerHTML = cards.map(([metric, value, label, extraClass]) => `
    <button type="button" class="summary-card clickable-summary ${extraClass} ${state.activeMetric === metric ? "active" : ""}" data-summary-metric="${metric}">
      <strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span>
    </button>
  `).join("");
  $$('[data-summary-metric]').forEach((button) => {
    button.addEventListener("click", () => {
      loadDashboardMetric(button.dataset.summaryMetric).catch((error) => {
        $("#bomTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
      });
    });
  });
}

function dashboardRowClass(row) {
  if (row.risk_level === "高") return "bom-rule-high";
  if (row.risk_level === "中") return "bom-rule-medium";
  if (!isBomModule(row) && ((row.child_match_status && row.child_match_status !== "已匹配") || (row.match_status && row.match_status !== "已匹配"))) {
    return "bom-unmatched-row";
  }
  return bomColorClass(row.bom_code);
}

function renderDashboardCell(key, value, row) {
  if (key === "child_spec" || key === "spec") return window.MaterialExternalLinks.renderSpec(row, key);
  const display = Array.isArray(value) ? value.join("；") : value;
  if (key === "risk_level") {
    const riskClass = display === "高" ? "high" : display === "中" ? "medium" : "low";
    return `<span class="bom-risk-badge ${riskClass}">${escapeHtml(display || "-")}</span>`;
  }
  if (key === "child_match_status" || key === "match_status") {
    return `<span class="bom-match-badge">${escapeHtml(display || "未核对")}</span>`;
  }
  return escapeHtml(display ?? "");
}

function renderDashboardDetail(data) {
  state.rows = data.rows || [];
  setActiveBomView("dashboard");
  state.activeMetric = data.metric || state.activeMetric;
  $("#bomResultTitle").textContent = data.title || "BOM指标明细";
  $("#bomTableHint").textContent = `${data.hint || ""}；共 ${data.total || 0} 条`;
  $("#bomTable").classList.remove("bom-table-focused");
  if (!state.rows.length) {
    $("#bomTable").innerHTML = `<div class="result-box">当前指标暂无数据</div>`;
  } else {
    const columns = data.columns || [];
    $("#bomTable").innerHTML = `
      <table class="admin-table bom-dashboard-table">
        <thead><tr>${columns.map((column) => `<th>${escapeHtml(column.label)}</th>`).join("")}</tr></thead>
        <tbody>${state.rows.map((row) => `
          <tr class="${dashboardRowClass(row)}">
            ${columns.map((column) => `<td class="${column.key === "message" ? "bom-rule-message" : ""}">${renderDashboardCell(column.key, row[column.key], row)}</td>`).join("")}
          </tr>
        `).join("")}</tbody>
      </table>
    `;
  }
  if (state.summary) renderSummary(state.summary);
  $("#bomResultPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

function bomSearchValues(row) {
  return [
    row?.child_code, row?.code, row?.child_name, row?.name,
    row?.child_spec, row?.spec, row?.child_description, row?.description,
    row?.child_product_name, row?.product_name,
    row?.child_product_description, row?.product_description,
    row?.child_supplier, row?.supplier, row?.child_brand_en, row?.brand_en,
    row?.remark,
  ].map((value) => String(value || "").toLocaleLowerCase());
}

function matchesBomChildSearch(row, keyword = state.childSearch) {
  const normalized = String(keyword || "").trim().toLocaleLowerCase();
  return !normalized || bomSearchValues(row).some((value) => value.includes(normalized));
}

function filterBomTreeByChildSearch(nodes, keyword = state.childSearch) {
  const normalized = String(keyword || "").trim().toLocaleLowerCase();
  if (!normalized) return nodes || [];
  return (nodes || []).flatMap((node) => {
    const children = filterBomTreeByChildSearch(node.children || [], normalized);
    if (!matchesBomChildSearch(node, normalized) && !children.length) return [];
    return [{ ...node, children }];
  });
}

function filterBomRows(rows) {
  return (rows || []).filter((row) => matchesBomChildSearch(row));
}

function renderTable(data) {
  state.rows = data.rows || [];
  setActiveBomView("direct");
  state.activeMetric = "";
  state.rows.forEach((row) => bomColorClass(row.bom_code));
  $("#bomResultTitle").textContent = "当前BOM组成";
  $("#bomTable").classList.remove("bom-table-focused");
  const visibleRows = filterBomRows(state.rows);
  $("#bomTableHint").textContent = `${state.selectedBomCode || "当前BOM"}：${visibleRows.length} 个直接子项${state.childSearch ? `（共 ${state.rows.length} 个）` : ""}${modifiedHint(state.rows)}`;
  if (state.summary) renderSummary(state.summary);
  if (!visibleRows.length && !bomItemTools.filters.size) {
    $("#bomTable").innerHTML = `<div class="result-box">${state.rows.length ? "没有匹配的BOM子项" : "该BOM暂无直接子项"}</div>`;
    return;
  }
  const headers = [
    ["child_code", "物料代码"],
    ["module_property_label", "模块属性"],
    ["child_name", "名称"],
    ["child_spec", "规格型号"],
    ["child_description", "描述"],
    ["child_product_name", "Product name"],
    ["child_product_description", "Product description"],
    ["child_supplier", "供应商"],
    ["child_brand_en", "Brand"],
    ["quantity", "单层用量"],
    ["unit", "计量单位"],
    ["remark", "备注"],
    ["child_match_status", "主数据核对"],
  ];
  $("#bomTable").innerHTML = `
    <table class="admin-table">
      <thead>
        <tr>${headers.map(([, label]) => `<th>${escapeHtml(label)}</th>`).join("")}<th>操作</th></tr>
      </thead>
      <tbody>
        ${visibleRows.map((row) => `
          <tr class="${rowClass(row)}">
            ${headers.map(([key]) => {
              if (key === "child_match_status") {
                return `<td><span class="bom-match-badge">${escapeHtml(row[key] || "未核对")}</span></td>`;
              }
              if (key === "module_property_label") {
                return `<td>${bomModulePropertyMarkup(row)}</td>`;
              }
              if (key === "child_code" && state.childBomCodes.has(row.child_code)) {
                return `<td class="${modifiedCellClass(row, key).trim()}" title="${escapeHtml(modifiedCellTitle(row, key))}"><button type="button" class="parent-code-link" data-related-bom="${escapeHtml(row.child_code)}">${escapeHtml(row.child_code)}</button></td>`;
              }
              return `<td class="${modifiedCellClass(row, key).trim()}" title="${escapeHtml(modifiedCellTitle(row, key) || row[key] || "")}">${escapeHtml(row[key])}</td>`;
            }).join("")}
            <td>
              <button class="icon-btn" data-edit-bom="${escapeHtml(row.id)}">编辑</button>
              <button class="icon-btn" data-delete-bom="${escapeHtml(row.id)}">删除</button>
            </td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  $$("[data-edit-bom]").forEach((button) => {
    button.addEventListener("click", () => startBomEdit(button.dataset.editBom));
  });
  $$("[data-delete-bom]").forEach((button) => {
    button.addEventListener("click", () => deleteBomItem(button.dataset.deleteBom));
  });
  bindRelatedBomButtons($("#bomTable"));
  window.TableTools.attachRemote($("#bomTable table"), {
    columns: bomItemColumns, state: bomItemTools, endpoint: "/api/bom/items", params: filterParams,
    reload: async () => { bomItemTools.page = 1; await loadBomItems(); },
  });
  window.TableTools.renderPager($("#bomTable"), data, (page) => { bomItemTools.page = page; loadBomItems(); });
}

function renderParentList(data) {
  const parents = data.parents || [];
  if (data.bom_code && !state.selectedBomCode) state.selectedBomCode = data.bom_code;
  $("#bomTable").classList.remove("bom-table-focused");
  $("#bomTable").closest(".panel")?.classList.remove("bom-focus-panel");
  $("#bomTableHint").textContent = `${data.bom_code || state.selectedBomCode || "当前BOM"} 父级代码清单：${parents.length} 个父级`;
  if (!parents.length) {
    $("#bomTable").innerHTML = `<div class="result-box">暂无父级BOM</div>`;
    return;
  }
  $("#bomTable").innerHTML = `
    <table class="admin-table parent-code-table">
      <thead>
        <tr><th>父级代码</th><th>父级名称</th><th>层级</th><th>直接子项</th><th>末端子项</th><th>规格/来源</th><th>操作</th></tr>
      </thead>
      <tbody>
        ${parents.map((row) => `
          <tr>
            <td><button class="parent-code-link" data-parent-code="${escapeHtml(row.parent_code)}">${escapeHtml(row.parent_code)}</button></td>
            <td>${escapeHtml(row.parent_name || "")}</td>
            <td>${escapeHtml(row.level || "")}</td>
            <td>${escapeHtml(row.direct_child_count)}</td>
            <td>${escapeHtml(row.terminal_child_count)}</td>
            <td>${escapeHtml(row.parent_spec || "")}</td>
            <td><button class="icon-btn" data-parent-code="${escapeHtml(row.parent_code)}">查看子级BOM</button></td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
  $$("[data-parent-code]").forEach((button) => {
    button.addEventListener("click", () => selectParentBom(button.dataset.parentCode));
  });
}

function relationshipButton(item, direction) {
  const quantity = item.quantity ? `${item.quantity}${item.unit || ""}` : "";
  const name = item.root_name || item.name || item.bom_name || "";
  return `
    <button type="button" class="bom-relation-link ${direction}" data-related-bom="${escapeHtml(item.bom_code)}">
      <strong>${escapeHtml(item.bom_code)}</strong>
      <span>${escapeHtml(name)}</span>
      ${quantity ? `<small>引用用量 ${escapeHtml(quantity)}</small>` : ""}
    </button>
  `;
}

function matchingBomSummary(value, kind) {
  const target = String(value || "").trim().toLocaleLowerCase();
  if (!target) return null;
  return state.bomSummaries.find((item) => {
    const values = kind === "product"
      ? [item.root_code, item.bom_code]
      : [item.kingdee_bom_code, item.bom_code];
    return values.some((candidate) => String(candidate || "").trim().toLocaleLowerCase() === target);
  }) || null;
}

function selectBomFromIdentity(input, kind) {
  const summary = matchingBomSummary(input.value, kind);
  if (!summary) {
    $("#bomTreeHint").textContent = `未找到对应${kind === "product" ? "产品代码" : "BOM代码"}，可从输入框候选项中选择`;
    return;
  }
  if (summary.bom_code === state.selectedBomCode) return;
  selectBomTree(summary.bom_code).catch((error) => {
    $("#bomTreeHint").textContent = `无法切换BOM：${error.message}`;
  });
}

function bindBomIdentityInputs(scope) {
  [
    ["#bomProductCodeInput", "product"],
    ["#bomKingdeeCodeInput", "bom"],
  ].forEach(([selector, kind]) => {
    const input = scope.querySelector(selector);
    if (!input) return;
    input.addEventListener("input", () => {
      if (matchingBomSummary(input.value, kind)) selectBomFromIdentity(input, kind);
    });
    input.addEventListener("change", () => selectBomFromIdentity(input, kind));
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      selectBomFromIdentity(input, kind);
    });
  });
}

function renderBomRelationships(data) {
  state.relationships = data;
  const current = data.current || {};
  const parents = data.parent_boms || [];
  const children = data.child_boms || [];
  const summary = state.bomSummaries.find((item) => item.bom_code === (current.bom_code || state.selectedBomCode)) || current;
  state.childBomCodes = new Set(children.map((item) => item.bom_code));
  const currentName = summary.root_name || current.root_name || current.bom_name || "";
  const currentSpec = summary.root_spec || current.root_spec || "";
  const productCode = summary.root_code || current.root_code || current.bom_code || state.selectedBomCode;
  const kingdeeBomCode = summary.kingdee_bom_code || current.kingdee_bom_code || current.bom_code || state.selectedBomCode;
  const statusDisplay = current.status_display || summary.status_display || "无明细";
  const productOptions = state.bomSummaries
    .map((item) => `<option value="${escapeHtml(item.root_code || item.bom_code)}">${escapeHtml(item.root_name || item.bom_name || "")}</option>`)
    .join("");
  const bomOptions = state.bomSummaries
    .map((item) => `<option value="${escapeHtml(item.kingdee_bom_code || item.bom_code)}">${escapeHtml(item.root_code || item.bom_code)} ${escapeHtml(item.root_name || item.bom_name || "")}</option>`)
    .join("");
  $("#bomRelationshipBar").innerHTML = `
    <label class="bom-master-field"><span>产品代码</span><input id="bomProductCodeInput" list="bomProductCodeOptions" value="${escapeHtml(productCode)}" autocomplete="off"><datalist id="bomProductCodeOptions">${productOptions}</datalist></label>
    <div class="bom-master-value"><span>名称</span><strong id="bomCurrentProductName" title="${escapeHtml(currentName)}">${escapeHtml(currentName || "-")}</strong></div>
    <div class="bom-master-value"><span>规格型号</span><strong id="bomCurrentProductSpec" title="${escapeHtml(currentSpec)}">${escapeHtml(currentSpec || "-")}</strong></div>
    <label class="bom-master-field"><span>BOM代码</span><input id="bomKingdeeCodeInput" list="bomKingdeeCodeOptions" value="${escapeHtml(kingdeeBomCode)}" autocomplete="off"><datalist id="bomKingdeeCodeOptions">${bomOptions}</datalist></label>
    <div class="bom-master-value bom-master-status"><span>状态</span><strong id="bomCurrentStatus">${escapeHtml(statusDisplay)}</strong></div>
    <div class="bom-master-relations">
      <div><b>上级BOM</b><div>${parents.length ? parents.map((item) => relationshipButton(item, "upstream")).join("") : `<span class="bom-relation-empty">无</span>`}</div></div>
      <div><b>下级模块</b><div>${children.length ? children.map((item) => relationshipButton(item, "downstream")).join("") : `<span class="bom-relation-empty">无</span>`}</div></div>
    </div>
  `;
  bindBomIdentityInputs($("#bomRelationshipBar"));
  bindRelatedBomButtons($("#bomRelationshipBar"));
}

function renderBomTree(data) {
  const allSummaries = data.summaries || [];
  state.bomSummaries = allSummaries;
  const categorySummaries = allSummaries.filter((item) => !state.bomCategory || item.bom_category === state.bomCategory);
  const keyword = String(state.treeSearch || "").trim().toLocaleLowerCase();
  const summaries = keyword
    ? categorySummaries.filter((item) => [item.kingdee_bom_code, item.bom_code, item.root_code, item.root_name, item.bom_name]
      .some((value) => String(value || "").toLocaleLowerCase().includes(keyword)))
    : categorySummaries;
  summaries.forEach((item) => {
    state.bomColorMap[item.bom_code] = item.color_index ?? (Object.keys(state.bomColorMap).length % 6);
  });
  if (!state.selectedBomCode && data.selected_bom_code) state.selectedBomCode = data.selected_bom_code;
  const selectedSummary = allSummaries.find((item) => item.bom_code === state.selectedBomCode);
  state.selectedBomHeaderId = selectedSummary?.header_id || null;
  updateBomHeaderActions();
  $("#bomTreeHint").textContent = state.selectedBomCode
    ? `当前结构：${state.selectedBomCode}`
    : "暂无BOM结构";
  $("#bomTreeList").innerHTML = summaries.length ? summaries.map((item) => `
    <button class="bom-node-card ${bomColorClass(item.bom_code)} ${item.bom_code === state.selectedBomCode ? "active" : ""}" data-tree-bom="${escapeHtml(item.bom_code)}">
      <span class="bom-card-topline">
        <strong title="产品代码">${escapeHtml(item.root_code || item.bom_code)}</strong>
        <span class="bom-card-bom-code" title="BOM代码">${escapeHtml(item.kingdee_bom_code || "未分配BOM")}</span>
      </span>
      <span class="bom-card-name">${escapeHtml(item.root_name || item.bom_name || "")}</span>
      <span class="bom-card-spec" title="${escapeHtml(item.root_spec || "无规格型号")}">${escapeHtml(item.root_spec || "无规格型号")}</span>
    </button>
  `).join("") : `<div class="result-box">${keyword ? "未找到匹配BOM" : "暂无BOM"}</div>`;
  $$("[data-tree-bom]").forEach((button) => {
    button.addEventListener("click", () => selectBomTree(button.dataset.treeBom));
  });
  state.treeData = data.tree || [];
  reconcileBomTreeSelection();
  state.expandedTreePaths.clear();
  state.treeData.forEach((node, index) => state.expandedTreePaths.add(bomTreeNodePath("", node, index)));
  const widths = BOM_TREE_COLUMNS.map((column) => `<col style="width:${column.width}px">`).join("");
  $("#bomTreeView").innerHTML = state.treeData.length
    ? `<table id="bomMultilevelTable" class="admin-table bom-multilevel-tree-table" data-table-column-key="bom-multilevel-tree-v1" data-min-column-widths="${BOM_TREE_COLUMNS.map((column) => column.minWidth || column.width).join(",")}">
        <colgroup data-table-tools-colgroup>${widths}</colgroup>
        <thead><tr>${BOM_TREE_COLUMNS.map(renderBomTreeHeaderCell).join("")}</tr></thead>
        <tbody></tbody>
      </table>`
    : `<div class="result-box">请选择BOM</div>`;
  const table = $("#bomMultilevelTable");
  if (!table) {
    updateBomTreeSelectionUi();
    return;
  }
  table.__tableToolsRemote = {
    filters: state.treeFilters,
    sort: state.treeSort,
    disabledColumns: BOM_TREE_COLUMNS.map((column, index) => column.tools === false ? index : -1).filter((index) => index >= 0),
    getValues: async (index) => window.BomTreeTools.columnValues(state.treeData, BOM_TREE_COLUMNS[index]?.key || ""),
    apply: async ({ filters, sort }) => {
      state.treeFilters = new Map(filters);
      state.treeSort = { ...sort };
      renderBomTreeRows();
    },
  };
  table.querySelector("[data-bom-tree-check-all]")?.addEventListener("change", (event) => {
    table.querySelectorAll("[data-bom-tree-check]").forEach((checkbox) => {
      const itemId = Number(checkbox.dataset.bomTreeCheck);
      if (event.currentTarget.checked) state.selectedBomItemIds.add(itemId);
      else state.selectedBomItemIds.delete(itemId);
    });
    updateBomTreeSelectionUi();
  });
  renderBomTreeRows();
  window.enhanceDataTables?.($("#bomTreeView"));
}

function renderBomTreeHeaderCell(column) {
  if (column.key === "select") {
    return `<th class="bom-tree-select-cell" data-table-tools-preserve="1" data-table-column-label="选择"><input type="checkbox" data-bom-tree-check-all aria-label="选择当前显示的全部BOM子项" title="全选当前显示的子项"></th>`;
  }
  return `<th>${escapeHtml(column.label)}</th>`;
}

function bomTreeItemIds(nodes = state.treeData, result = new Set()) {
  (nodes || []).forEach((node) => {
    if (node.row_id) result.add(Number(node.row_id));
    if (node.children?.length) bomTreeItemIds(node.children, result);
  });
  return result;
}

function reconcileBomTreeSelection() {
  const availableIds = bomTreeItemIds();
  state.selectedBomItemIds.forEach((itemId) => {
    if (!availableIds.has(itemId)) state.selectedBomItemIds.delete(itemId);
  });
}

function updateBomTreeSelectionUi() {
  const table = $("#bomMultilevelTable");
  const checkboxes = Array.from(table?.querySelectorAll("[data-bom-tree-check]") || []);
  checkboxes.forEach((checkbox) => {
    const selected = state.selectedBomItemIds.has(Number(checkbox.dataset.bomTreeCheck));
    checkbox.checked = selected;
    checkbox.closest("tr")?.classList.toggle("is-selected", selected);
  });
  const visibleIds = new Set(checkboxes.map((checkbox) => Number(checkbox.dataset.bomTreeCheck)));
  const selectedVisible = Array.from(visibleIds).filter((itemId) => state.selectedBomItemIds.has(itemId)).length;
  const checkAll = table?.querySelector("[data-bom-tree-check-all]");
  if (checkAll) {
    checkAll.checked = visibleIds.size > 0 && selectedVisible === visibleIds.size;
    checkAll.indeterminate = selectedVisible > 0 && selectedVisible < visibleIds.size;
  }
  const deleteButton = $("#deleteSelectedBomItemsBtn");
  if (deleteButton) {
    const count = state.selectedBomItemIds.size;
    deleteButton.disabled = count === 0;
    deleteButton.textContent = count ? `删除选中子级（${count}）` : "删除选中子级";
  }
}

function modifiedCellClass(node, field) {
  if (isNewBomModule(node)) return "";
  return (node.modified_fields || []).includes(field) ? " bom-cell-modified" : "";
}

function modifiedCellTitle(node, field) {
  if (!(node.modified_fields || []).includes(field)) return "";
  const labels = { child_code: "子项代码", quantity: "用量", remark: "备注", status: "状态" };
  return `黄色标记：${node.modified_reason || "该字段由人工调整，需复核"}；字段：${labels[field] || field}`;
}

function modifiedHint(rows) {
  const reasons = [...new Set(rows.map((row) => row.modified_reason).filter(Boolean))];
  return reasons.length ? `；黄色标记说明：${reasons.join("；")}` : "";
}

function bomModulePropertyMarkup(row) {
  const isModule = Boolean(row?.child_is_bom || row?.has_bom);
  const terminal = Boolean(row?.child_module_as_terminal || row?.module_as_terminal);
  const property = isModule
    ? (terminal ? "模块（末端）" : "模块")
    : (row?.module_property_label || "末级物料");
  const kind = isModule ? (terminal ? "terminal" : "expand") : "material";
  return `<span class="bom-module-property ${kind}">${escapeHtml(property)}</span>`;
}

function bomTreeNodePath(parentPath, node, index) {
  const identity = node?.row_id ? `row-${node.row_id}` : `code-${String(node?.code || index)}`;
  return parentPath ? `${parentPath}/${identity}` : identity;
}

function bomTreeToolOptions() {
  const filters = {};
  state.treeFilters.forEach((filter, index) => {
    const key = BOM_TREE_COLUMNS[Number(index)]?.key;
    if (key && Array.isArray(filter?.values)) filters[key] = filter.values;
  });
  const sortColumn = BOM_TREE_COLUMNS[state.treeSort.index];
  return {
    filters,
    sort: sortColumn && state.treeSort.direction
      ? { key: sortColumn.key, direction: state.treeSort.direction }
      : {},
  };
}

function visibleBomTreeRows() {
  const options = bomTreeToolOptions();
  const searchedTree = filterBomTreeByChildSearch(state.treeData);
  const tree = window.BomTreeTools.filterAndSortTree(searchedTree, options);
  const filtering = Object.keys(options.filters).length > 0 || Boolean(String(state.childSearch || "").trim());
  const rows = [];
  let serial = 0;
  const visit = (nodes, depth = 0, parentPath = "") => {
    nodes.forEach((node, index) => {
      const path = bomTreeNodePath(parentPath, node, index);
      rows.push({ node, depth, path, serial: ++serial });
      if ((filtering || state.expandedTreePaths.has(path)) && node.children?.length) {
        visit(node.children, depth + 1, path);
      }
    });
  };
  visit(tree);
  return rows;
}

function renderBomTreeRows() {
  const table = $("#bomMultilevelTable");
  const body = table?.tBodies?.[0];
  if (!body) return;
  const rows = visibleBomTreeRows();
  body.innerHTML = rows.length ? rows.map(({ node, depth, path, serial }) => {
    const children = node.children || [];
    const expanded = children.length && state.expandedTreePaths.has(path);
    const itemId = Number(node.row_id || 0);
    const selected = itemId > 0 && state.selectedBomItemIds.has(itemId);
    return `<tr class="bom-tree-row ${children.length ? "has-children" : ""} ${selected ? "is-selected" : ""}" data-tree-toggle="${escapeHtml(path)}" aria-expanded="${children.length ? String(expanded) : "false"}">
      <td class="bom-tree-select-cell">${itemId > 0
        ? `<input type="checkbox" data-bom-tree-check="${escapeHtml(itemId)}" value="${escapeHtml(itemId)}" ${selected ? "checked" : ""} aria-label="选择子项 ${escapeHtml(node.code)}">`
        : `<input type="checkbox" disabled aria-label="BOM根节点不可删除" title="BOM根节点不可删除">`}</td>
      <td class="bom-seq-cell">${escapeHtml(serial)}</td>
      <td class="tree-code-cell${modifiedCellClass(node, "child_code")}" title="${escapeHtml(modifiedCellTitle(node, "child_code"))}" style="--bom-tree-depth:${depth}">
        ${node.has_bom
          ? `<button type="button" class="tree-bom-link" data-select-tree-bom="${escapeHtml(node.code)}">${escapeHtml(node.code)}</button>`
          : `<span class="tree-code">${escapeHtml(node.code)}</span>`}
      </td>
      <td>${bomModulePropertyMarkup(node)}</td>
      <td title="${escapeHtml(node.name || "")}">${escapeHtml(node.name || "")}</td>
      <td title="${escapeHtml(node.spec || "")}">${window.MaterialExternalLinks.renderSpec(node)}</td>
      <td title="${escapeHtml(node.description || "")}">${escapeHtml(node.description || "")}</td>
      <td title="${escapeHtml(node.product_name || "")}">${escapeHtml(node.product_name || "")}</td>
      <td title="${escapeHtml(node.product_description || "")}">${escapeHtml(node.product_description || "")}</td>
      <td title="${escapeHtml(node.supplier || "")}">${escapeHtml(node.supplier || "")}</td>
      <td title="${escapeHtml(node.brand_en || "")}">${escapeHtml(node.brand_en || "")}</td>
      <td class="${modifiedCellClass(node, "quantity").trim()}" title="${escapeHtml(modifiedCellTitle(node, "quantity"))}"><strong class="inline-qty">${escapeHtml(node.quantity || "-")}</strong></td>
      <td class="tree-unit-cell">${escapeHtml(node.unit || "")}</td>
      <td class="tree-edit-cell">${node.row_id ? `<button type="button" class="tree-edit-action" data-edit-tree-bom="${escapeHtml(node.row_id)}" title="编辑BOM明细">编辑</button>` : ""}</td>
      <td class="${modifiedCellClass(node, "remark").trim()}" title="${escapeHtml(modifiedCellTitle(node, "remark") || node.remark || "")}">${escapeHtml(node.remark || "")}</td>
      <td><span class="bom-match-badge">${escapeHtml(node.match_status || "未核对")}</span></td>
    </tr>`;
  }).join("") : `<tr><td colspan="${BOM_TREE_COLUMNS.length}" class="empty-state">没有符合筛选条件的BOM明细</td></tr>`;
  body.querySelectorAll('[data-select-tree-bom]').forEach((button) => {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      selectBomTree(button.dataset.selectTreeBom);
    });
  });
  body.querySelectorAll('[data-edit-tree-bom]').forEach((button) => {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      startBomEdit(button.dataset.editTreeBom).catch((error) => {
        $("#bomTreeHint").textContent = `无法打开编辑：${error.message}`;
      });
    });
  });
  body.querySelectorAll("[data-bom-tree-check]").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      const itemId = Number(checkbox.dataset.bomTreeCheck);
      if (checkbox.checked) state.selectedBomItemIds.add(itemId);
      else state.selectedBomItemIds.delete(itemId);
      updateBomTreeSelectionUi();
    });
  });
  body.querySelectorAll("tr.has-children[data-tree-toggle]").forEach((row) => {
    row.addEventListener("click", (event) => {
      if (event.target.closest("button, input, select, a")) return;
      const path = row.dataset.treeToggle;
      if (state.expandedTreePaths.has(path)) state.expandedTreePaths.delete(path);
      else state.expandedTreePaths.add(path);
      renderBomTreeRows();
    });
  });
  updateBomTreeSelectionUi();
}

async function selectBomTree(bomCode) {
  if (bomCode !== state.selectedBomCode) {
    bomItemTools.filters = new Map();
    bomItemTools.sort = { index: -1, direction: "" };
    bomItemTools.page = 1;
  }
  const nextBomCode = bomCode || "";
  if (nextBomCode !== state.selectedBomCode) {
    state.selectedBomItemIds.clear();
    updateBomTreeSelectionUi();
  }
  state.selectedBomCode = nextBomCode;
  state.selectedParentCode = "";
  setActiveBomView("direct");
  state.activeMetric = "";
  state.activeDetailLabel = `${state.selectedBomCode} 多级BOM`;
  await Promise.all([loadBomRelationships(), loadBomTree(state.selectedBomCode), loadBomItems()]);
}

async function selectParentBom(parentCode) {
  await selectBomTree(parentCode);
}

async function clearParentSelection() {
  state.selectedParentCode = "";
  setActiveBomView("direct");
  state.activeMetric = "";
}

function renderBomMasterPreview(material = null) {
  const value = material || {};
  $("#bomMasterName").textContent = value.name || value.child_name || "-";
  $("#bomMasterSpec").textContent = value.spec || value.child_spec || "-";
  $("#bomMasterUnit").textContent = value.unit || "-";
  $("#bomMasterSource").textContent = value.source || (material ? "物料数据库" : "等待识别");
}

function findBomTreeNode(itemId, nodes = state.treeData) {
  for (const node of nodes || []) {
    if (String(node.row_id || "") === String(itemId || "")) return node;
    const nested = findBomTreeNode(itemId, node.children || []);
    if (nested) return nested;
  }
  return null;
}

function resolveBomChildType(row) {
  const treeNode = findBomTreeNode(row?.id);
  return row?.child_is_bom || row?.has_bom || treeNode?.has_bom ? "bom" : "material";
}

function renderBomEditModuleHint(row) {
  const target = $("#bomEditModuleHint");
  if (!target) return;
  const treeNode = findBomTreeNode(row?.id);
  const isModule = resolveBomChildType(row) === "bom";
  const terminal = Boolean(row?.child_module_as_terminal ?? treeNode?.module_as_terminal);
  target.innerHTML = isModule
    ? `当前子项为 <strong>模块BOM</strong>；综合BOM汇总：${bomModulePropertyMarkup({ has_bom: true, module_as_terminal: terminal })}。模块属性在BOM审批中修改。`
    : `当前子项为 <strong>末级物料</strong>，不参与模块展开判断。`;
}

async function lookupBomEditChild() {
  const code = $("#bomEditForm").elements.child_code.value.trim();
  const type = $("#bomEditForm").elements.child_type.value;
  if (!code) {
    renderBomMasterPreview();
    return;
  }
  const result = await api(`/api/bom/lookup?child_code=${encodeURIComponent(code)}`);
  if (!result.child || (type === "material" && !result.child.matched_in_materials) || (type === "bom" && !result.child.matched_in_bom)) {
    renderBomMasterPreview();
    $("#bomEditResult").innerHTML = `<span class="error">${type === "bom" ? "模块BOM" : "末端物料"}未找到：${escapeHtml(code)}</span>`;
    return;
  }
  renderBomMasterPreview(result.child);
  $("#bomEditResult").innerHTML = `<span class="ok">基础信息已从 ${escapeHtml(result.child.source || "数据库")} 识别</span>`;
}

function openBomItemDialog(row = null) {
  const form = $("#bomEditForm");
  form.reset();
  state.editingBomItemId = row?.id ?? null;
  const isAdding = !row;
  $("#bomEditSingleFields").hidden = isAdding;
  $("#bomEditChildren").hidden = !isAdding;
  $("#addBomEditChildBtn").hidden = !isAdding;
  $("#deleteBomItemBtn").hidden = isAdding;
  form.elements.child_code.required = !isAdding;
  form.elements.quantity.required = !isAdding;
  $("#bomEditChildren").innerHTML = "";
  const values = row || {
    bom_code: state.selectedBomCode,
    child_code: "",
    quantity: "1",
    status: "使用中",
    remark: "",
  };
  setFormValues(form, values);
  form.elements.child_type.value = resolveBomChildType(row);
  $("#bomEditTitle").textContent = row ? "修改BOM子项" : "当前BOM批量新增子模块/物料";
  $("#bomEditContextCode").textContent = values.bom_code || state.selectedBomCode || "-";
  $("#saveBomItemBtn").textContent = row ? "保存修改" : "批量确认新增";
  $("#bomEditResult").textContent = row ? "修改内容会记录到BOM变更记录" : "可新增多行，统一提交并记录到BOM变更记录";
  if (isAdding) $("#bomEditChildren").append(createBomEditChildRow());
  renderBomMasterPreview(row);
  renderBomEditModuleHint(row);
  $("#bomEditDialog").showModal();
}

async function startBomEdit(id) {
  let row = state.rows.find((item) => String(item.id) === String(id));
  if (!row) {
    row = await api(`/api/bom/items/${encodeURIComponent(id)}`);
  }
  if (!row) throw new Error("未找到对应BOM明细，请刷新后重试");
  openBomItemDialog(row);
}

function startBomAdd() {
  if (!state.selectedBomCode) {
    $("#bomTreeHint").textContent = "请先在左侧选择需要新增子项的BOM";
    return;
  }
  openBomItemDialog();
}

function createBomEditChildRow(values = {}) {
  const row = document.createElement("div");
  row.className = "bom-edit-child-row";
  row.dataset.bomEditRow = "";
  row.innerHTML = `
    <label>子级类型<select data-bom-edit-field="child_type">
      <option value="material">末端物料</option>
      <option value="bom">模块BOM</option>
    </select></label>
    <label>子项代码<input data-bom-edit-field="child_code" autocomplete="off" placeholder="物料代码/BOM代码"></label>
    <label>用量<input data-bom-edit-field="quantity" inputmode="decimal"></label>
    <label>状态<select data-bom-edit-field="status"><option>使用中</option><option>已禁用</option><option>待维护</option></select></label>
    <label class="bom-edit-child-remark">备注<input data-bom-edit-field="remark" autocomplete="off"></label>
    <span class="bom-edit-child-state" data-bom-edit-state>等待识别</span>
    <button class="icon-btn remove-bom-edit-child" type="button" title="删除此行" aria-label="删除此行">×</button>
  `;
  Object.entries({ child_type: "material", quantity: "1", status: "使用中", ...values }).forEach(([key, value]) => {
    const field = row.querySelector(`[data-bom-edit-field="${key}"]`);
    if (field) field.value = value ?? "";
  });
  const lookup = () => lookupBomEditChildRow(row).catch((error) => {
    row.querySelector("[data-bom-edit-state]").textContent = error.message;
  });
  row.querySelector('[data-bom-edit-field="child_code"]').addEventListener("change", lookup);
  row.querySelector('[data-bom-edit-field="child_type"]').addEventListener("change", lookup);
  row.querySelector(".remove-bom-edit-child").addEventListener("click", () => row.remove());
  bindBomChildPaste(
    row.querySelector('[data-bom-edit-field="child_code"]'),
    "bom-edit",
    (target, pasted) => {
      target.querySelector('[data-bom-edit-field="child_code"]').value = pasted.child_code;
      target.querySelector('[data-bom-edit-field="quantity"]').value = pasted.quantity;
      lookupBomEditChildRow(target).catch((error) => { target.querySelector("[data-bom-edit-state]").textContent = error.message; });
    },
    (anchor, pasted) => {
      const next = createBomEditChildRow(pasted);
      anchor.after(next);
      lookupBomEditChildRow(next).catch((error) => { next.querySelector("[data-bom-edit-state]").textContent = error.message; });
      return next;
    },
  );
  return row;
}

async function lookupBomEditChildRow(row) {
  const code = row.querySelector('[data-bom-edit-field="child_code"]').value.trim();
  const type = row.querySelector('[data-bom-edit-field="child_type"]').value;
  const state = row.querySelector("[data-bom-edit-state]");
  if (!code) {
    state.textContent = "请填写代码";
    return;
  }
  const result = await api(`/api/bom/lookup?child_code=${encodeURIComponent(code)}`);
  const typeField = row.querySelector('[data-bom-edit-field="child_type"]');
  if (result.child && type === "material" && !result.child.matched_in_materials && result.child.matched_in_bom) typeField.value = "bom";
  if (result.child && type === "bom" && !result.child.matched_in_bom && result.child.matched_in_materials) typeField.value = "material";
  const resolvedType = typeField.value;
  const matched = result.child && (resolvedType === "material" ? result.child.matched_in_materials : result.child.matched_in_bom);
  state.textContent = matched ? "已匹配基础数据" : `${resolvedType === "bom" ? "模块BOM" : "末端物料"}未找到`;
}

function cancelBomEdit() {
  state.editingBomItemId = null;
  $("#bomEditForm").reset();
  $("#bomEditChildren").innerHTML = "";
  renderBomMasterPreview();
  $("#bomEditDialog").close();
}

// Rows copied from Excel or a BOM table arrive as tab/newline separated text.
// First cell is the code; the first purely numeric cell after it is the quantity.
function parseBomChildPaste(text) {
  const value = String(text || "").replace(/\r\n?/g, "\n");
  if (!/[\n\t]/.test(value.trim())) return null;
  const rows = value.split("\n").filter((line) => line.trim()).map((line) => {
    const cells = line.split("\t").map((cell) => cell.trim());
    const quantity = cells.slice(1).find((cell) => /^\d+(?:\.\d+)?$/.test(cell.replace(/,/g, "")));
    return { child_code: cells[0] || "", quantity: quantity ? quantity.replace(/,/g, "") : "1" };
  }).filter((row) => row.child_code);
  return rows.length ? rows : null;
}

function bindBomChildPaste(input, field, fillRow, appendRowAfter) {
  input.addEventListener("paste", (event) => {
    const rows = parseBomChildPaste(event.clipboardData?.getData("text/plain"));
    if (!rows) return;
    event.preventDefault();
    let anchor = input.closest(`[data-${field}-row]`);
    fillRow(anchor, rows[0]);
    rows.slice(1).forEach((values) => { anchor = appendRowAfter(anchor, values); });
  });
}

function createBomChildRow(values = {}) {
  const row = document.createElement("div");
  row.dataset.bomCreateRow = "";
  row.className = "bom-create-child-row";
  row.innerHTML = `
    <label>子级类型<select data-bom-create-field="child_type">
      <option value="material">末端物料</option>
      <option value="bom">模块BOM</option>
      <option value="new">待补充物料</option>
    </select></label>
    <label>代码<input data-bom-create-field="child_code" autocomplete="off" placeholder="物料代码/BOM代码"></label>
    <label>名称<input data-bom-create-field="child_name" autocomplete="off"></label>
    <label>规格型号<input data-bom-create-field="child_spec" autocomplete="off"></label>
    <label>单位<input data-bom-create-field="unit" value="个"></label>
    <label>用量<input data-bom-create-field="quantity" value="1"></label>
    <label>状态<select data-bom-create-field="status"><option>使用中</option><option>待维护</option><option>已禁用</option></select></label>
    <label>备注<input data-bom-create-field="remark" autocomplete="off"></label>
    <button class="icon-btn remove-bom-create-child" type="button" title="删除此行" aria-label="删除此行">×</button>
    <div class="bom-child-state" data-bom-create-state>必须匹配物料库</div>
  `;
  Object.entries({ child_type: "material", unit: "个", quantity: "1", status: "使用中", ...values }).forEach(([key, value]) => {
    const field = row.querySelector(`[data-bom-create-field="${key}"]`);
    if (field) field.value = value ?? "";
  });
  row.querySelector(".remove-bom-create-child").addEventListener("click", () => {
    const rows = $$("#bomCreateChildren .bom-create-child-row");
    if (rows.length <= 1) {
      row.querySelectorAll("input").forEach((input) => { input.value = ""; });
      row.querySelector('[data-bom-create-field="unit"]').value = "个";
      row.querySelector('[data-bom-create-field="quantity"]').value = "1";
      return;
    }
    row.remove();
  });
  row.querySelector('[data-bom-create-field="child_type"]').addEventListener("change", () => {
    updateBomCreateChildRow(row);
    lookupBomCreateChild(row).catch((error) => showBomCreateResult(error.message, true));
  });
  row.querySelector('[data-bom-create-field="child_code"]').addEventListener("change", () => {
    lookupBomCreateChild(row).catch((error) => showBomCreateResult(error.message, true));
  });
  bindBomChildPaste(
    row.querySelector('[data-bom-create-field="child_code"]'),
    "bom-create",
    (target, pasted) => {
      target.querySelector('[data-bom-create-field="child_code"]').value = pasted.child_code;
      target.querySelector('[data-bom-create-field="quantity"]').value = pasted.quantity;
      lookupBomCreateChild(target).catch((error) => showBomCreateResult(error.message, true));
    },
    (anchor, pasted) => {
      const next = createBomChildRow(pasted);
      anchor.after(next);
      lookupBomCreateChild(next).catch((error) => showBomCreateResult(error.message, true));
      return next;
    },
  );
  updateBomCreateChildRow(row);
  $("#bomCreateChildren").append(row);
  return row;
}

function showBomCreateResult(message, error = false) {
  const target = $("#bomCreateResult");
  if (!target) return;
  target.innerHTML = `<span class="${error ? "error" : "ok"}">${escapeHtml(message)}</span>`;
}

function updateBomCreateChildRow(row) {
  const type = row.querySelector('[data-bom-create-field="child_type"]').value;
  const stateText = type === "material" ? "必须匹配物料库" : type === "bom" ? "必须匹配已有BOM" : "信息不全可保存，待维护";
  row.querySelector("[data-bom-create-state]").textContent = stateText;
  const status = row.querySelector('[data-bom-create-field="status"]');
  if (type === "new" && status.value === "使用中") status.value = "待维护";
  if (type !== "new" && status.value === "待维护") status.value = "使用中";
  ["child_name", "child_spec", "unit"].forEach((key) => {
    const field = row.querySelector(`[data-bom-create-field="${key}"]`);
    if (field) field.readOnly = type !== "new";
  });
}

async function lookupBomCreateChild(row) {
  const code = row.querySelector('[data-bom-create-field="child_code"]').value.trim();
  const type = row.querySelector('[data-bom-create-field="child_type"]').value;
  if (!code || type === "new") return;
  const result = await api(`/api/bom/lookup?child_code=${encodeURIComponent(code)}`);
  const typeField = row.querySelector('[data-bom-create-field="child_type"]');
  // A code that only exists as a BOM (or only as a material) fixes a wrong type choice.
  if (result.child && type === "material" && !result.child.matched_in_materials && result.child.matched_in_bom) {
    typeField.value = "bom";
    updateBomCreateChildRow(row);
  } else if (result.child && type === "bom" && !result.child.matched_in_bom && result.child.matched_in_materials) {
    typeField.value = "material";
    updateBomCreateChildRow(row);
  }
  const resolvedType = typeField.value;
  if (!result.child || (resolvedType === "material" && !result.child.matched_in_materials) || (resolvedType === "bom" && !result.child.matched_in_bom)) {
    showBomCreateResult(`未找到可用的${resolvedType === "material" ? "物料" : "BOM"}：${code}`, true);
    return;
  }
  const child = result.child;
  [
    ["child_name", child.name],
    ["child_spec", child.spec],
    ["unit", child.unit || "个"],
  ].forEach(([key, value]) => {
    const field = row.querySelector(`[data-bom-create-field="${key}"]`);
    if (field && value) field.value = value;
  });
  showBomCreateResult(`${code} 已从${resolvedType === "material" ? "物料数据库" : "已有BOM"}识别基础信息`);
}

async function lookupBomCreateParent() {
  const form = $("#bomCreateForm");
  const code = form.elements.structure_code.value.trim();
  if (!code) return;
  const result = await api(`/api/bom/lookup?parent_code=${encodeURIComponent(code)}`);
  const parent = result.parent;
  if (!parent) return;
  if (parent.name) form.elements.parent_name.value = parent.name;
  if (parent.spec) form.elements.parent_spec.value = parent.spec;
  if (parent.unit) form.elements.unit.value = parent.unit;
}

function openBomCreateDialog() {
  const form = $("#bomCreateForm");
  form.reset();
  form.elements.unit.value = "个";
  form.elements.version.value = "001";
  $("#bomCreateChildren").innerHTML = "";
  createBomChildRow();
  $("#bomCreateResult").textContent = "请填写父项和至少一项子级";
  $("#bomCreateDialog").showModal();
}

function openBomHeaderEditDialog() {
  if (!state.selectedBomHeaderId) {
    $("#bomTreeHint").textContent = "请先在左侧选择需要编辑的BOM";
    return;
  }
  const summary = state.bomSummaries.find((item) => item.bom_code === state.selectedBomCode);
  if (!summary) {
    $("#bomTreeHint").textContent = "当前BOM信息未加载，请刷新后重试";
    return;
  }
  const form = $("#bomHeaderEditForm");
  setFormValues(form, {
    structure_code: summary.root_code || summary.bom_code || "",
    kingdee_bom_code: summary.kingdee_bom_code || "",
    bom_name: summary.bom_name || "",
    parent_name: summary.root_name || "",
    parent_spec: summary.root_spec || "",
    unit: summary.unit || "个",
    version: summary.version || "001",
    bom_note: summary.bom_note || "",
    bom_category: summary.bom_category || "module",
    change_reason: "",
  });
  $("#bomHeaderEditResult").textContent = "修改后会记录到BOM变更记录";
  $("#bomHeaderEditDialog").showModal();
}

async function saveBomHeader(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = $("#saveBomHeaderBtn");
  button.disabled = true;
  button.textContent = "保存中...";
  try {
    const result = await api(`/api/bom/headers/${encodeURIComponent(state.selectedBomHeaderId)}`, {
      method: "PUT",
      body: JSON.stringify(formData(form)),
    });
    state.selectedBomCode = result.structure_code;
    state.selectedBomHeaderId = result.id;
    state.bomCategory = form.elements.bom_category.value;
    syncBomCategoryButtons();
    $("#bomHeaderEditDialog").close();
    await loadAll();
    $("#bomTreeHint").textContent = `已修改BOM：${result.structure_code}`;
  } catch (error) {
    $("#bomHeaderEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  } finally {
    button.disabled = false;
    button.textContent = "保存BOM信息";
  }
}

async function saveBomCreate(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const children = $$("#bomCreateChildren .bom-create-child-row").map((row) => Object.fromEntries(
    ["child_type", "child_code", "child_name", "child_spec", "unit", "quantity", "status", "remark"]
      .map((key) => [key, row.querySelector(`[data-bom-create-field="${key}"]`).value]),
  ));
  if (!children.some((item) => item.child_code || item.child_name || item.child_spec || item.child_brand)) {
    showBomCreateResult("请至少填写一项子级信息", true);
    return;
  }
  const button = $("#saveBomCreateBtn");
  button.disabled = true;
  button.textContent = "保存中...";
  try {
    const result = await api("/api/bom/headers", {
      method: "POST",
      body: JSON.stringify({
        structure_code: form.elements.structure_code.value,
        parent_name: form.elements.parent_name.value,
        parent_spec: form.elements.parent_spec.value,
        unit: form.elements.unit.value,
        version: form.elements.version.value,
        bom_note: form.elements.bom_note.value,
        children,
      }),
    });
    $("#bomCreateDialog").close();
    state.selectedBomCode = result.structure_code;
    state.selectedBomHeaderId = result.id;
    await loadAll();
    $("#bomTreeHint").textContent = `已新增BOM：${result.structure_code}，等待审批`;
  } catch (error) {
    showBomCreateResult(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = "保存BOM";
  }
}

async function deleteCurrentBom() {
  if (!state.selectedBomHeaderId) {
    $("#bomTreeHint").textContent = "当前BOM没有可删除的数据库记录";
    return;
  }
  if (!window.confirm("确认删除当前BOM？\n删除后将停用该BOM，保留历史记录，不删除物料主数据。")) return;
  const button = $("#deleteCurrentBomBtn");
  button.disabled = true;
  try {
    const result = await api(`/api/bom/headers/${encodeURIComponent(state.selectedBomHeaderId)}`, { method: "DELETE" });
    state.selectedBomCode = "";
    state.selectedBomHeaderId = null;
    await loadAll();
    $("#bomTreeHint").textContent = `已删除BOM：${result.structure_code}，历史记录已保留`;
  } finally {
    updateBomHeaderActions();
  }
}

function filterParams() {
  return window.TableTools.remoteParams(new URLSearchParams({
    bom_code: state.selectedBomCode,
    view: "all",
    page: String(bomItemTools.page),
    page_size: "300",
  }), bomItemColumns, bomItemTools.filters, bomItemTools.sort);
}

async function loadSummary() {
  renderSummary(await api("/api/bom/summary"));
}

async function loadDashboardMetric(metric) {
  if (["finished", "module"].includes(metric)) return selectBomCategory(metric);
  state.bomCategory = "";
  syncBomCategoryButtons();
  await loadBomTree();
  state.activeMetric = metric;
  setActiveBomView("dashboard");
  if (state.summary) renderSummary(state.summary);
  $("#bomTable").innerHTML = `<div class="result-box">指标明细加载中...</div>`;
  const data = await api(`/api/bom/dashboard-detail?metric=${encodeURIComponent(metric)}`);
  renderDashboardDetail(data);
}

function syncBomCategoryButtons() {
  $$("[data-bom-category]").forEach((button) => {
    const active = button.dataset.bomCategory === state.bomCategory;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function selectBomCategory(category) {
  state.bomCategory = category;
  syncBomCategoryButtons();
  await loadBomTree();
  if (!state.bomSummaries.some((item) => item.bom_code === state.selectedBomCode && item.bom_category === category)) {
    state.selectedBomCode = state.bomSummaries.find((item) => item.bom_category === category)?.bom_code || "";
    await Promise.all([loadBomTree(), loadBomRelationships()]);
  }
  const data = await api(`/api/bom/dashboard-detail?metric=${encodeURIComponent(category)}`);
  renderDashboardDetail(data);
}

$$("[data-bom-category]").forEach((button) => button.addEventListener("click", () => {
  selectBomCategory(button.dataset.bomCategory).catch((error) => {
    $("#bomTreeHint").textContent = `分类加载失败：${error.message}`;
  });
}));

async function loadBomTree(bomCode = state.selectedBomCode) {
  const query = bomCode ? `?bom_code=${encodeURIComponent(bomCode)}` : "";
  const data = await api(`/api/bom/tree${query}`);
  renderBomTree(data);
}

async function loadBomRelationships() {
  if (!state.selectedBomCode) {
    $("#bomRelationshipBar").innerHTML = `<span class="muted-text">请选择左侧BOM</span>`;
    return;
  }
  const data = await api(`/api/bom/relationships?bom_code=${encodeURIComponent(state.selectedBomCode)}`);
  renderBomRelationships(data);
}

async function loadBomItems() {
  $("#bomTable").innerHTML = `<div class="result-box">BOM数据加载中...</div>`;
  if (!state.selectedBomCode) {
    $("#bomTable").innerHTML = `<div class="result-box">请选择左侧BOM</div>`;
    return;
  }
  const data = await api(`/api/bom/items?${filterParams().toString()}`);
  renderTable(data);
}

function approvalStatusClass(status) {
  if (status === "待审批") return "pending";
  if (status === "已批准") return "approved";
  if (status === "已导出") return "exported";
  if (status === "已驳回") return "rejected";
  return "history";
}

function renderBomApprovalRows(target, rows, scope) {
  const container = $(target);
  if (!container) return;
  if (!rows.length) {
    container.innerHTML = `<div class="result-box compact-result">${scope === "pending" ? "暂无待审批BOM" : "暂无已处理BOM"}</div>`;
    return;
  }
  container.innerHTML = `
    <div class="table-wrap bom-approval-table-wrap">
      <table class="admin-table bom-approval-table">
        <thead><tr><th class="select-col"><input type="checkbox" data-bom-approval-check-all="${scope}" aria-label="全选"></th><th>金蝶BOM代码</th><th>父项物料代码</th><th>父项名称 / 规格</th><th>明细</th><th>来源</th><th>模块属性</th><th>跳层</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>${rows.map((row) => {
          const selectable = scope === "pending" || ["已批准", "已导出"].includes(row.approval_status);
          const jumpControl = row.has_child_bom
            ? `<select data-bom-jump-layer="${escapeHtml(row.id)}" aria-label="是否跳层"><option value="">请选择</option><option value="否" ${row.jump_layer === "否" ? "selected" : ""}>否</option><option value="是" ${row.jump_layer === "是" ? "selected" : ""}>是</option></select>`
            : `<span class="muted-text">不适用</span>`;
          const moduleTerminalControl = `<select data-bom-module-terminal="${escapeHtml(row.id)}" aria-label="模块属性"><option value="否" ${row.module_as_terminal ? "" : "selected"}>继续展开</option><option value="是" ${row.module_as_terminal ? "selected" : ""}>末端物料</option></select>`;
          return `
            <tr data-bom-approval-row="${escapeHtml(row.id)}">
              <td class="select-col"><input type="checkbox" data-bom-approval-check="${scope}" value="${escapeHtml(row.id)}" ${selectable ? "" : "disabled"} aria-label="选择 ${escapeHtml(row.structure_code)}"></td>
              <td class="bom-approval-code-cell">${scope === "pending"
                ? `<input class="bom-approval-code-input" type="text" data-bom-kingdee-code="${escapeHtml(row.id)}" value="${escapeHtml(row.kingdee_bom_code || "")}" placeholder="自动生成" maxlength="40" aria-label="金蝶BOM代码">`
                : `<strong>${escapeHtml(row.kingdee_bom_code || "待分配")}</strong>`}</td>
              <td>${escapeHtml(row.structure_code)}</td>
              <td><strong>${escapeHtml(row.parent_name || "-")}</strong><small>${escapeHtml(row.parent_spec || "-")}</small></td>
              <td>${escapeHtml(row.item_count)} 项${row.has_child_bom ? `<span class="bom-multilevel-tag">多级</span>` : ""}</td>
              <td><span>${escapeHtml(row.source_type || "-")}</span><small>${escapeHtml(row.source_file || "")}</small></td>
              <td>${moduleTerminalControl}</td>
              <td>${jumpControl}</td>
              <td><span class="bom-approval-status ${approvalStatusClass(row.approval_status)}">${escapeHtml(row.approval_status)}</span></td>
              <td>${scope === "pending" ? `<button class="primary-btn compact-btn" type="button" data-decide-bom="${escapeHtml(row.id)}" data-decision="批准">批准</button><button class="danger-btn compact-btn" type="button" data-decide-bom="${escapeHtml(row.id)}" data-decision="驳回">驳回</button>` : `<span class="muted-text">${escapeHtml(row.approved_by || "-")}</span>`}</td>
            </tr>`;
        }).join("")}</tbody>
      </table>
    </div>`;
  container.querySelectorAll("[data-bom-approval-check-all]").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      container.querySelectorAll(`[data-bom-approval-check="${scope}"]:not(:disabled)`).forEach((item) => {
        item.checked = checkbox.checked;
      });
    });
  });
  container.querySelectorAll("[data-decide-bom]").forEach((button) => {
    button.addEventListener("click", () => {
      decideBomApproval(button.dataset.decideBom, button.dataset.decision).catch(showBomApprovalError);
    });
  });
}

async function loadBomApprovals() {
  const [pending, history] = await Promise.all([
    api("/api/bom/approvals?scope=pending"),
    api("/api/bom/approvals?scope=history"),
  ]);
  state.pendingApprovals = pending.rows || [];
  state.approvalHistory = history.rows || [];
  renderBomApprovalRows("#bomApprovalPending", state.pendingApprovals, "pending");
  renderBomApprovalRows("#bomApprovalHistory", state.approvalHistory, "history");
}

function selectedBomApprovalIds(scope) {
  return $$(`[data-bom-approval-check="${scope}"]:checked`).map((checkbox) => Number(checkbox.value));
}

function selectedJumpLayer(headerId) {
  return $(`[data-bom-jump-layer="${headerId}"]`)?.value || "";
}

function selectedModuleAsTerminal(headerId) {
  return $(`[data-bom-module-terminal="${headerId}"]`)?.value === "是";
}

function selectedKingdeeBomCode(headerId) {
  return $(`[data-bom-kingdee-code="${headerId}"]`)?.value.trim() || "";
}

function showBomApprovalError(error) {
  $("#bomApprovalResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
}

async function refreshBomApprovalViews() {
  await Promise.all([loadBomApprovals(), loadBomTree(state.selectedBomCode), loadSummary()]);
}

async function decideBomApproval(headerId, action) {
  $("#bomApprovalResult").textContent = `${action}处理中...`;
  const result = await api(`/api/bom/approvals/${encodeURIComponent(headerId)}/decision`, {
    method: "POST",
    body: JSON.stringify({ action, operator: "PMC", jump_layer: selectedJumpLayer(headerId), module_as_terminal: selectedModuleAsTerminal(headerId), kingdee_bom_code: selectedKingdeeBomCode(headerId) }),
  });
  $("#bomApprovalResult").innerHTML = `<span class="ok">${escapeHtml(result.structure_code)} 已${escapeHtml(action)}${result.kingdee_bom_code ? `，金蝶BOM代码 ${escapeHtml(result.kingdee_bom_code)}` : ""}</span>`;
  await refreshBomApprovalViews();
}

async function decideSelectedBoms(action) {
  const headerIds = selectedBomApprovalIds("pending");
  if (!headerIds.length) throw new Error("请先选择待审批BOM");
  $("#bomApprovalResult").textContent = `正在${action} ${headerIds.length} 个BOM...`;
  for (const headerId of headerIds) {
    await api(`/api/bom/approvals/${encodeURIComponent(headerId)}/decision`, {
      method: "POST",
      body: JSON.stringify({ action, operator: "PMC", jump_layer: selectedJumpLayer(headerId), module_as_terminal: selectedModuleAsTerminal(headerId), kingdee_bom_code: selectedKingdeeBomCode(headerId) }),
    });
  }
  $("#bomApprovalResult").innerHTML = `<span class="ok">已${escapeHtml(action)} ${headerIds.length} 个BOM</span>`;
  await refreshBomApprovalViews();
}

async function exportSelectedApprovedBoms() {
  const headerIds = selectedBomApprovalIds("history");
  if (!headerIds.length) throw new Error("请在已处理BOM中选择已批准或已导出的BOM");
  $("#bomApprovalResult").textContent = `正在生成金蝶BOM文件...`;
  const result = await api("/api/bom/kingdee-export", {
    method: "POST",
    body: JSON.stringify({ header_ids: headerIds }),
  });
  $("#bomApprovalResult").innerHTML = `<span class="ok">已导出 ${escapeHtml(result.boms)} 个BOM、${escapeHtml(result.rows)} 行明细：${escapeHtml(result.output_path)}</span>`;
  await loadBomApprovals();
}

async function applyBomSearch() {
  await loadBomItems();
}

async function loadAll() {
  await loadBomTree();
  await loadBomRelationships();
  await Promise.all([loadBomItems(), loadSummary(), loadBomRecords(), loadBomTransferOptions(), loadBomApprovals()]);
}

async function showTerminalBomDemand() {
  const bomCode = state.selectedBomCode;
  if (!bomCode) return;
  state.selectedParentCode = "";
  setActiveBomView("terminal");
  state.activeMetric = "";
  state.activeDetailLabel = `${bomCode || "当前BOM"} 综合BOM`;
  $("#bomTable").innerHTML = `<div class="result-box">综合BOM汇总中...</div>`;
  const params = new URLSearchParams({
    bom_code: bomCode,
    limit: "20000",
  });
  const data = await api(`/api/bom/terminal-summary?${params.toString()}`);
  renderTerminalBom(data);
  renderSummary(state.summary);
}

function closeBomSourceDialog() {
  const dialog = $("#bomSourceDialog");
  if (dialog?.open) dialog.close();
}

function openTerminalSourceDialog(serialNumber) {
  const row = state.terminalRows.find((item) => String(item.serial_number) === String(serialNumber));
  const sources = row?.source_items || [];
  if (!sources.length) {
    $("#bomTreeHint").textContent = "该综合物料没有可编辑的来源明细，请刷新BOM数据";
    return;
  }
  if (sources.length === 1) {
    startBomEdit(sources[0].row_id).catch((error) => {
      $("#bomTreeHint").textContent = `无法打开编辑：${error.message}`;
    });
    return;
  }
  $("#bomSourceList").innerHTML = sources.map((source) => `
    <button type="button" class="bom-source-option" data-edit-terminal-source="${escapeHtml(source.row_id)}">
      <span><strong>${escapeHtml(source.bom_code || "-")}</strong><small>父项 ${escapeHtml(source.parent_code || "-")}</small></span>
      <span title="${escapeHtml(source.path || "")}">${escapeHtml(source.path || source.child_code || "-")}</span>
      <span>用量 ${escapeHtml(source.quantity || "-")} ${escapeHtml(source.unit || "")}</span>
      <span>${escapeHtml(source.status || "使用中")}${source.remark ? ` · ${escapeHtml(source.remark)}` : ""}</span>
    </button>
  `).join("");
  $$('[data-edit-terminal-source]').forEach((button) => {
    button.addEventListener("click", () => {
      closeBomSourceDialog();
      startBomEdit(button.dataset.editTerminalSource).catch((error) => {
        $("#bomTreeHint").textContent = `无法打开编辑：${error.message}`;
      });
    });
  });
  $("#bomSourceDialog").showModal();
}

function renderTerminalBom(data) {
  const rows = data.rows || [];
  state.terminalRows = rows;
  $("#bomResultTitle").textContent = "";
  $("#bomTableHint").textContent = "";
  $("#bomTable").classList.add("bom-table-focused");
  if (!rows.length) {
    $("#bomTable").innerHTML = `<div class="result-box">暂无末端子物料</div>`;
    return;
  }
  $("#bomTable").innerHTML = `
    <table class="admin-table terminal-bom-table">
      <colgroup>
        <col class="terminal-seq-col"><col class="terminal-code-col"><col class="terminal-name-col"><col class="terminal-spec-col">
        <col class="terminal-desc-col"><col class="terminal-name-en-col"><col class="terminal-desc-en-col"><col class="terminal-supplier-col">
        <col class="terminal-brand-col"><col class="terminal-qty-col"><col class="terminal-unit-col"><col class="terminal-module-type-col"><col class="terminal-edit-col"><col class="terminal-remark-col"><col class="terminal-match-col">
      </colgroup>
      <thead>
        <tr><th>序号</th><th>物料代码</th><th>名称</th><th class="terminal-spec-cell">规格型号</th><th>描述</th><th>Product name</th><th>Product description</th><th>供应商</th><th>Brand</th><th>综合用量</th><th>计量单位</th><th>模块类型</th><th>修改</th><th>备注</th><th>主数据核对</th></tr>
      </thead>
      <tbody>
        ${rows.map((row) => {
          const sources = row.source_items || [];
          const editControl = sources.length === 1
            ? `<button type="button" class="tree-edit-action" data-edit-terminal-bom="${escapeHtml(sources[0].row_id)}">编辑</button>`
            : `<button type="button" class="tree-edit-action" data-select-terminal-source="${escapeHtml(row.serial_number)}">选择(${escapeHtml(sources.length)})</button>`;
          return `
          <tr class="${row.match_status && row.match_status !== "已匹配" ? "bom-unmatched-row" : ""}">
            <td>${escapeHtml(row.serial_number || "")}</td>
            <td class="${modifiedCellClass(row, "child_code").trim()}">${escapeHtml(row.child_code || "")}</td>
            <td>${escapeHtml(row.child_name || "")}</td>
            <td class="terminal-spec-cell">${window.MaterialExternalLinks.renderSpec(row, "child_spec")}</td>
            <td>${escapeHtml(row.child_description || "")}</td>
            <td>${escapeHtml(row.child_product_name || "")}</td>
            <td>${escapeHtml(row.child_product_description || "")}</td>
            <td>${escapeHtml(row.child_supplier || row.child_brand || "")}</td>
            <td>${escapeHtml(row.child_brand_en || "")}</td>
            <td class="${modifiedCellClass(row, "quantity").trim()}"><strong class="inline-qty">${escapeHtml(row.quantity_total || row.quantity_display || "")}</strong></td>
            <td>${escapeHtml(row.unit || "")}</td>
            <td>${escapeHtml(row.module_type || "")}</td>
            <td class="terminal-edit-cell">${editControl}</td>
            <td class="${modifiedCellClass(row, "remark").trim()}">${escapeHtml(row.remark || "")}</td>
            <td><span class="bom-match-badge">${escapeHtml(row.match_status || "未核对")}</span></td>
          </tr>`;
        }).join("")}
      </tbody>
    </table>
  `;
  $$('[data-edit-terminal-bom]').forEach((button) => {
    button.addEventListener("click", () => {
      startBomEdit(button.dataset.editTerminalBom).catch((error) => {
        $("#bomTreeHint").textContent = `无法打开编辑：${error.message}`;
      });
    });
  });
  $$('[data-select-terminal-source]').forEach((button) => {
    button.addEventListener("click", () => openTerminalSourceDialog(button.dataset.selectTerminalSource));
  });
}

async function importBom() {
  const transferId = $("#bomTransferSelect")?.value || "";
  const mode = $("#bomImportMode").value;
  if (!transferId) {
    $("#bomImportResult").innerHTML = `<span class="warning">请先选择文件中转站中的BOM文件</span>`;
    return;
  }
  $("#bomImportResult").textContent = "正在导入中转BOM文件...";
  const result = await api(`/api/bom/import-transfer/${encodeURIComponent(transferId)}?mode=${encodeURIComponent(mode)}`, {
    method: "POST",
  });
  $("#bomImportResult").innerHTML = `
    <span class="ok">导入完成：${escapeHtml(result.imported_rows)} 行；已匹配 ${escapeHtml(result.match_counts?.["已匹配"] || 0)} 行，待核对 ${escapeHtml(result.imported_rows - (result.match_counts?.["已匹配"] || 0))} 行；方式：${escapeHtml(result.mode)}</span>
  `;
  await loadAll();
}

async function saveBomItem(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const isEditing = state.editingBomItemId !== null;
  const button = $("#saveBomItemBtn");
  button.disabled = true;
  try {
    if (isEditing) {
      const payload = formData(form);
      const row = await api(`/api/bom/items/${encodeURIComponent(state.editingBomItemId)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      $("#bomEditResult").innerHTML = `<span class="ok">已修改：${escapeHtml(row.bom_code || row.parent_code)} / ${escapeHtml(row.child_code || row.child_name)}</span>`;
    } else {
      const children = $$("#bomEditChildren .bom-edit-child-row").map((row) => Object.fromEntries(
        ["child_type", "child_code", "quantity", "status", "remark"].map((key) => [
          key,
          row.querySelector(`[data-bom-edit-field="${key}"]`).value.trim(),
        ]),
      ));
      if (!children.length || children.some((child) => !child.child_code || !child.quantity)) {
        throw new Error("请完整填写每行的子项代码和用量");
      }
      const result = await api("/api/bom/items/batch", {
        method: "POST",
        body: JSON.stringify({ bom_code: state.selectedBomCode, children }),
      });
      $("#bomEditResult").innerHTML = `<span class="ok">已新增 ${escapeHtml(result.created_count)} 个子项</span>`;
    }
    state.editingBomItemId = null;
    form.reset();
    $("#bomEditChildren").innerHTML = "";
    $("#bomEditDialog").close();
    await loadAll();
  } finally {
    button.disabled = false;
  }
}

async function deleteBomItem(id) {
  if (!window.confirm("确认删除这条BOM明细？")) return;
  await api(`/api/bom/items/${encodeURIComponent(id)}`, { method: "DELETE" });
  await loadAll();
}

async function deleteSelectedBomItems() {
  const itemIds = Array.from(state.selectedBomItemIds).sort((left, right) => left - right);
  if (!itemIds.length) return;
  const confirmed = window.confirm(
    `确认删除选中的 ${itemIds.length} 条BOM子物料？\n仅删除所选BOM子项关系，不删除物料主数据或子BOM定义。`,
  );
  if (!confirmed) return;
  const button = $("#deleteSelectedBomItemsBtn");
  if (button) {
    button.disabled = true;
    button.textContent = "正在删除...";
  }
  try {
    const result = await api("/api/bom/items/batch-delete", {
      method: "DELETE",
      body: JSON.stringify({ item_ids: itemIds }),
    });
    state.selectedBomItemIds.clear();
    if ((result.empty_bom_codes || []).includes(state.selectedBomCode)) state.selectedBomCode = "";
    await loadAll();
    $("#bomTreeHint").textContent = `已删除 ${result.deleted_count} 条BOM子项；当前结构：${state.selectedBomCode || "暂无"}`;
  } finally {
    updateBomTreeSelectionUi();
  }
}

async function deleteEditingBomItem() {
  if (state.editingBomItemId === null) return;
  const itemId = state.editingBomItemId;
  if (!window.confirm("确认删除这条BOM子项？删除后会记录到BOM变更记录。")) return;
  await api(`/api/bom/items/${encodeURIComponent(itemId)}`, { method: "DELETE" });
  cancelBomEdit();
  await loadAll();
}

function exportCurrentBomView() {
  if (state.activeView === "dashboard" && state.activeMetric) {
    window.location.href = `/api/bom/dashboard-export?metric=${encodeURIComponent(state.activeMetric)}`;
    return;
  }
  if (state.activeView === "terminal") {
    const params = new URLSearchParams({ bom_code: state.selectedBomCode });
    if (state.selectedParentCode) params.set("parent_code", state.selectedParentCode);
    window.location.href = `/api/bom/terminal-summary/export?${params.toString()}`;
    return;
  }
  const params = new URLSearchParams({ bom_code: state.selectedBomCode, view: "all" });
  window.location.href = `/api/bom/export?${params.toString()}`;
}

function parseBomCompareInput() {
  return $("#bomCompareInput").value
    .split(/[\n,，;；\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

async function compareBom() {
  const parentCodes = parseBomCompareInput();
  if (parentCodes.length < 2) {
    $("#bomCompareResult").innerHTML = `<span class="warning">请至少输入两个父级物料代码</span>`;
    return;
  }
  $("#bomCompareResult").textContent = "对比中...";
  const data = await api("/api/bom/compare", {
    method: "POST",
    body: JSON.stringify({ parent_codes: parentCodes }),
  });
  renderBomCompare(data);
}

function renderBomCompare(data) {
  const labels = data.labels || {};
  const labelFor = (code) => labels[code] || code;
  const pairRows = (data.pairwise || []).map((row) => `
    <tr>
      <td>${escapeHtml(row.left_label || labelFor(row.left))}</td>
      <td>${escapeHtml(row.right_label || labelFor(row.right))}</td>
      <td>${escapeHtml(row.common_count)}</td>
      <td>${escapeHtml(row.union_count)}</td>
      <td>${escapeHtml(row.similarity_rate)}%</td>
      <td>${escapeHtml(row.quantity_difference_count)}</td>
      <td>${escapeHtml(row.quantity_match_rate)}%</td>
    </tr>
  `).join("");
  const onlyBlocks = (data.only_in || []).map((group) => `
    <div class="compare-block">
      <strong>${escapeHtml(group.label || group.group_code || group.bom_code)} 独有 ${escapeHtml(group.count)} 项</strong>
      <ul class="mini-list">
        ${(group.items || []).map((item) => `
          <li>
            <span>${escapeHtml(item.child_code || item.child_name)} ${escapeHtml(item.child_name || "")}</span>
            ${(item.quantity_display || item.quantity) ? `<span class="inline-qty">${escapeHtml(item.quantity_display || `${item.quantity}${item.unit || ""}`)}</span>` : ""}
          </li>
        `).join("")}
      </ul>
    </div>
  `).join("");
  const qtyRows = (data.quantity_differences || []).map((row) => `
    <tr>
      <td>${escapeHtml(row.item.child_code || row.item.child_name)}</td>
      <td>${escapeHtml(row.item.child_name || "")}</td>
      <td>${Object.entries(row.values || {}).map(([parentCode, value]) => {
        const quantityText = value.quantity_display || `${value.quantity || ""}${value.unit || ""}`;
        return `<div class="qty-diff-line"><span>${escapeHtml(labelFor(parentCode))}</span><strong>${escapeHtml(quantityText || "-")}</strong></div>`;
      }).join("")}</td>
    </tr>
  `).join("");
  $("#bomCompareResult").innerHTML = `
    <div class="compare-summary">
      <div><strong>${escapeHtml(data.similarity_rate)}%</strong><span>整体相似率</span></div>
      <div><strong>${escapeHtml(data.common_count)}</strong><span>共同子项</span></div>
      <div><strong>${escapeHtml(data.union_count)}</strong><span>合并子项</span></div>
      <div><strong>${escapeHtml(data.quantity_match_rate)}%</strong><span>用量一致率</span></div>
    </div>
    <table>
      <thead><tr><th>父项 A</th><th>父项 B</th><th>共同子项</th><th>合并子项</th><th>子项相似率</th><th>用量差异</th><th>用量一致率</th></tr></thead>
      <tbody>${pairRows}</tbody>
    </table>
    <div class="compare-blocks">${onlyBlocks}</div>
    ${qtyRows ? `
      <h3 class="compact-heading">共同子项用量差异</h3>
      <table><thead><tr><th>子物料代码</th><th>名称</th><th>各父项用量</th></tr></thead><tbody>${qtyRows}</tbody></table>
    ` : `<div class="result-box compact-result">共同子项用量无差异</div>`}
  `;
}

const bomRecordTools = { filters: new Map(), sort: { index: -1, direction: "" }, page: 1 };
const bomRecordColumns = ["created_at", "action_type", "bom_code", "parent_label", "child_label", "quantity_label", "source_method", "note"];
function bomRecordParams() {
  return window.TableTools.remoteParams(new URLSearchParams({ page: bomRecordTools.page, page_size: 100 }),
    bomRecordColumns, bomRecordTools.filters, bomRecordTools.sort);
}
async function loadBomRecords() {
  const data = await api(`/api/bom/change-records?${bomRecordParams()}`);
  renderBomRecords(data.rows);
  $("#bomRecordHint").textContent = `共 ${data.total} 条记录`;
  window.TableTools.attachRemote($("#bomRecords table"), { columns: bomRecordColumns, state: bomRecordTools,
    endpoint: "/api/bom/change-records", params: bomRecordParams,
    reload: async () => { bomRecordTools.page = 1; await loadBomRecords(); } });
  window.TableTools.renderPager($("#bomRecords"), data, (page) => { bomRecordTools.page = page; loadBomRecords(); });
}

function renderBomRecords(rows) {
  $("#bomRecordHint").textContent = `显示最近 ${rows.length} 条记录`;
  if (!rows.length && !bomRecordTools.filters.size) {
    $("#bomRecords").innerHTML = `<div class="result-box">暂无BOM变更记录</div>`;
    return;
  }
  $("#bomRecords").innerHTML = `
    <table>
      <thead><tr><th>时间</th><th>操作</th><th>BOM编码</th><th>父项</th><th>子项</th><th>用量</th><th>来源</th><th>备注</th></tr></thead>
      <tbody>
        ${rows.map((row) => `
          <tr class="${bomColorClass(row.bom_code)}">
            <td>${escapeHtml(row.created_at)}</td>
            <td>${escapeHtml(row.action_type)}</td>
            <td>${escapeHtml(row.bom_code)}</td>
            <td>${escapeHtml(row.parent_code)} ${escapeHtml(row.parent_name)}</td>
            <td>${escapeHtml(row.child_code)} ${escapeHtml(row.child_name)}</td>
            <td>${escapeHtml(row.quantity)}${escapeHtml(row.unit || "")}</td>
            <td>${escapeHtml(row.source_method)}</td>
            <td>${escapeHtml(row.note)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
}

$("#refreshBomBtn").addEventListener("click", loadAll);
window.addEventListener("data-source-synced", (event) => {
  if (event.detail?.sourceKey === "bom_master") loadAll().catch(() => {});
});
$("#showDirectBomBtn").addEventListener("click", () => {
  state.activeMetric = "";
  setActiveBomView("direct");
});
$("#addBomBtn").addEventListener("click", openBomCreateDialog);
$("#editCurrentBomBtn").addEventListener("click", openBomHeaderEditDialog);
$("#deleteCurrentBomBtn").addEventListener("click", () => {
  deleteCurrentBom().catch((error) => {
    showBomDeleteError(error.message);
    updateBomHeaderActions();
  });
});
$("#addBomCreateChildBtn").addEventListener("click", () => createBomChildRow());
$("#bomCreateForm").addEventListener("submit", (event) => {
  saveBomCreate(event).catch((error) => showBomCreateResult(error.message, true));
});
$("#bomCreateForm").elements.structure_code.addEventListener("change", () => {
  lookupBomCreateParent().catch((error) => showBomCreateResult(error.message, true));
});
$("#closeBomCreateBtn").addEventListener("click", () => $("#bomCreateDialog").close());
$("#cancelBomCreateBtn").addEventListener("click", () => $("#bomCreateDialog").close());
$("#bomHeaderEditForm").addEventListener("submit", (event) => {
  saveBomHeader(event).catch((error) => {
    $("#bomHeaderEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#closeBomHeaderEditBtn").addEventListener("click", () => $("#bomHeaderEditDialog").close());
$("#cancelBomHeaderEditBtn").addEventListener("click", () => $("#bomHeaderEditDialog").close());
$("#addBomChildBtn").addEventListener("click", startBomAdd);
$("#deleteSelectedBomItemsBtn").addEventListener("click", () => {
  deleteSelectedBomItems().catch((error) => {
    $("#bomTreeHint").textContent = `删除失败：${error.message}`;
    updateBomTreeSelectionUi();
  });
});
$("#exportBomBtn").addEventListener("click", exportCurrentBomView);
$("#exportCurrentBomViewBtn").addEventListener("click", exportCurrentBomView);
$("#cancelBomEditBtn").addEventListener("click", cancelBomEdit);
$("#showTerminalBomBtn").addEventListener("click", () => {
  showTerminalBomDemand().catch((error) => {
    $("#bomTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
  });
});
$("#reloadBomTreeBtn").addEventListener("click", () => loadBomTree(state.selectedBomCode));
$("#compareBomBtn").addEventListener("click", () => {
  compareBom().catch((error) => {
    $("#bomCompareResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#loadBomRecordsBtn").addEventListener("click", loadBomRecords);
$("#bomTreeSearch")?.addEventListener("input", (event) => {
  state.treeSearch = event.currentTarget.value;
  window.clearTimeout(state.treeSearchTimer);
  state.treeSearchTimer = window.setTimeout(() => {
    loadBomTree(state.selectedBomCode).catch((error) => {
      $("#bomTreeList").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
    });
  }, 180);
});
$("#bomChildSearch")?.addEventListener("input", (event) => {
  state.childSearch = event.currentTarget.value;
  renderBomTreeRows();
});
$("#approveSelectedBomBtn")?.addEventListener("click", () => {
  decideSelectedBoms("批准").catch(showBomApprovalError);
});
$("#rejectSelectedBomBtn")?.addEventListener("click", () => {
  decideSelectedBoms("驳回").catch(showBomApprovalError);
});
$("#exportApprovedBomBtn")?.addEventListener("click", () => {
  exportSelectedApprovedBoms().catch(showBomApprovalError);
});
$("#importBomBtn").addEventListener("click", () => {
  importBom().catch((error) => {
    $("#bomImportResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#bomEditForm").addEventListener("submit", (event) => {
  saveBomItem(event).catch((error) => {
    $("#bomEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#bomEditForm").elements.child_code.addEventListener("change", () => {
  lookupBomEditChild().catch((error) => {
    $("#bomEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#bomEditForm").elements.child_type.addEventListener("change", () => {
  lookupBomEditChild().catch((error) => {
    $("#bomEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#deleteBomItemBtn").addEventListener("click", () => {
  deleteEditingBomItem().catch((error) => {
    $("#bomEditResult").innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
  });
});
$("#addBomEditChildBtn").addEventListener("click", () => {
  $("#bomEditChildren").append(createBomEditChildRow());
});
$("#closeBomEditBtn").addEventListener("click", cancelBomEdit);
$("#closeBomSourceBtn")?.addEventListener("click", closeBomSourceDialog);
$("#cancelBomSourceBtn")?.addEventListener("click", closeBomSourceDialog);
loadAll().catch((error) => {
  $("#bomTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
});
