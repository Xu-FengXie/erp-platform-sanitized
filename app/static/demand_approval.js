const approvalState = {
  requests: [],
  pendingItems: [],
  allItems: [],
  tableFilters: new Map(),
  tableSort: {},
  manualRowOrders: new Map(),
  procurementRevision: 0,
  procurementDragging: false,
  overdueDay: null,
  page: 1,
  scope: "editable",
  gridSaving: false,
  lastCheckedRow: null,
  currentId: 0,
  currentDetail: null,
  selectedIds: new Set(),
  selectedPendingItemIds: new Set(),
  currentView: "pending",
  loading: false,
};
const DEMAND_PAGE_SIZE = 100;

const projectManagementState = {
  rows: [],
  editingCode: "",
};

const $ = (selector) => document.querySelector(selector);

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body?.detail || body?.message || body || "请求失败");
  return body;
}

function displayDate(value) {
  return String(value || "").replace("T", " ").slice(0, 19);
}

function statusClass(status) {
  if (["已提单", "已转请购", "已完成", "已到货"].includes(status)) return "success";
  if (["已退回", "已驳回", "待补充", "已删除"].includes(status)) return "danger";
  if (["待建码", "待提单", "待新增物料编码", "待核对"].includes(status)) return "warning";
  return "info";
}

function statusBadge(status) {
  return `<span class="demand-status-badge ${statusClass(status)}">${escapeHtml(status || "待处理")}</span>`;
}

function operatorValue() {
  return "PMC";
}

function isPendingDemandStatus(row) {
  return row.direct_pending ?? demandProgress(row) === "待提单";
}

function renderMetrics(summary) {
  const metrics = [
    ["全部需求", summary.request_count, ""],
    ["待提单", summary.pending_count, "待提单"],
    ["待新增物料编码", summary.waiting_code_count, "待新增物料编码"],
    ["已到货明细", summary.arrived_count, "已到货"],
    ["需求明细总数", summary.line_count, null],
  ];
  $("#demandApprovalMetrics").innerHTML = metrics.map(([label, value, status]) => `
    <button class="demand-metric ${status === null ? "is-static" : ""}" type="button" data-demand-status="${escapeHtml(status ?? "")}" ${status === null ? "disabled" : ""}>
      <strong>${escapeHtml(value || 0)}</strong><span>${escapeHtml(label)}</span>
    </button>
  `).join("");
}

function requestListItem(row) {
  return `
    <div class="demand-request-list-item ${row.id === approvalState.currentId ? "is-active" : ""}">
      <label class="demand-request-select" title="勾选后可汇总转正式请购单">
        <input type="checkbox" data-demand-select="${row.id}" ${approvalState.selectedIds.has(row.id) ? "checked" : ""}>
      </label>
      <button type="button" data-demand-open="${row.id}">
        <span class="demand-request-list-top"><strong>${escapeHtml(row.flow_no)}</strong>${statusBadge(demandProgress(row))}</span>
        <span>${escapeHtml(row.applicant_name || "未填写申请人")}</span>
        <span>${escapeHtml(row.project_name || row.purpose || "未选择项目")}</span>
        <span class="demand-request-list-meta">${escapeHtml(row.line_count || 0)} 条 · ${escapeHtml(displayDate(row.submitted_at || row.created_at))}</span>
      </button>
    </div>
  `;
}

function renderRequestList() {
  $("#demandRequestListCount").textContent = `当前 ${approvalState.requests.length} 张`;
  const active = approvalState.requests.filter(isPendingDemandStatus);
  const archived = approvalState.requests.filter(row => !isPendingDemandStatus(row));
  const archiveOpen = archived.some((row) => row.id === approvalState.currentId);
  const activeHtml = active.map(requestListItem).join("");
  const archivedHtml = archived.length ? `
    <details class="demand-request-archive" ${archiveOpen ? "open" : ""}>
      <summary>已处理/退回（${archived.length}）</summary>
      <div class="demand-request-archive-list">${archived.map(requestListItem).join("")}</div>
    </details>
  ` : "";
  $("#demandRequestList").innerHTML = activeHtml || archivedHtml
    ? `${activeHtml}${archivedHtml}`
    : '<div class="empty-state">没有分享页需求单</div>';
  syncRequestBatchSelection();
}

function syncRequestBatchSelection() {
  const visibleIds = approvalState.requests.map((row) => Number(row.id));
  approvalState.selectedIds.forEach((id) => { if (!visibleIds.includes(Number(id))) approvalState.selectedIds.delete(id); });
  const selectedCount = approvalState.selectedIds.size;
  const actionBar = $("#demandRequestBatchActions");
  if (actionBar) actionBar.hidden = selectedCount === 0;
  $("#demandRequestSelectedCount").textContent = `已选择 ${selectedCount} 张`;
  const selectAll = $("#demandRequestSelectAll");
  if (!selectAll) return;
  const ids = visibleIds;
  const selectedVisible = ids.filter((id) => approvalState.selectedIds.has(id)).length;
  selectAll.checked = Boolean(ids.length) && selectedVisible === ids.length;
  selectAll.indeterminate = selectedVisible > 0 && selectedVisible < ids.length;
}

async function loadSummary() {
  renderMetrics(await api("/api/demand-requests/summary"));
}

async function loadRequests({ keepCurrent = true } = {}) {
  const params = new URLSearchParams();
  const status = $("#demandApprovalStatus")?.value || "";
  const query = $("#demandApprovalSearch")?.value.trim() || "";
  params.set("limit", "2000");
  const data = await api(`/api/demand-requests?${params}`);
  approvalState.requests = (data.rows || []).filter(row => row.entry_source === "share");
  if (!keepCurrent || !approvalState.requests.some((row) => row.id === approvalState.currentId)) {
    const active = approvalState.requests.find(isPendingDemandStatus);
    const explicitlyFiltered = Boolean(status || query);
    approvalState.currentId = active?.id || (explicitlyFiltered ? approvalState.requests[0]?.id || 0 : 0);
  }
  renderRequestList();
  if (approvalState.currentView === "detail" && approvalState.currentId) {
    await loadDemandDetail(approvalState.currentId);
  } else {
    await loadPendingApprovalItems();
  }
}


const demandClassificationOptions = { is_custom: ["是", "否"], demand_kind: ["生产", "研发", "售后"] };
const demandReviewField = "procurement_progress_override";
const demandReviewOptions = ["待提单", "已提单", "未下单", "订单审批中", "生产备货中", "即将到货", "已到货", "已取消"];

function demandClassificationOptionsHtml(field, selected, automatic) {
  const choices = demandClassificationOptions[field]
    .map(value => `<option value="${value}"${value === selected ? " selected" : ""}>${value}</option>`).join("");
  return `<option value="">${escapeHtml(automatic || "")}</option><optgroup label="手动指定">${choices}</optgroup>`;
}

const procurementColumns = [
  ["seq", "序号", 64], ["status", "进展", 82], ["requester", "需求人", 74],
  ["code", "物料代码", 145], ["name", "名称", 115], ["spec", "规格型号", 150], ["description", "描述", 160],
  ["productName", "Product name", 148], ["descriptionEn", "Product description", 185],
  ["brand", "品牌", 90], ["brandEn", "Brand", 111], ["unit", "单位", 54], ["qty", "数量", 60],
  ["expectedDate", "期望时间", 106], ["project", "项目", 110], ["note", "备注", 150],
  ["oa", "OA流程号", 112], ["pr", "PR单号", 112], ["custom", "定制", 84],
  ["proxy", "代购", 70], ["kind", "需求类型", 88], ["agreedDate", "交期", 94], ["warning", "交付预警", 88],
  ["po", "PO单号", 112], ["contract", "合同编号", 112], ["supplier", "供应商", 100],
  ["supplyRequested", "请购", 66], ["supplyInTransit", "在途", 66], ["supplyPending", "待入库", 72], ["supplyStock", "库存", 66],
];

const demandEditableFields = {
  oa: "oa_no", pr: "pr_no", note: "remark", expectedDate: "required_date", qty: "requested_qty",
  custom: "is_custom", kind: "demand_kind",
};
const demandRequestFields = { project: "purpose", requester: "applicant_name", proxy: "is_proxy_purchase" };
const demandPendingMaterialFields = {
  code: "category_prefix", name: "material_name", spec: "spec", description: "product_desc",
  unit: "unit", brand: "brand", productName: "product_name", descriptionEn: "product_desc_en",
  brandEn: "brand_en",
};
const demandSupplyFields = {
  supplyRequested: "requested_qty", supplyInTransit: "in_transit_qty",
  supplyPending: "pending_inbound_qty", supplyStock: "stock_qty",
};
const workbenchColumns = () => approvalState.scope === "overdue"
  ? [...procurementColumns, ["overdueReason", "逾期原因", 250]]
  : procurementColumns;

function demandProgress(row) {
  if (row.grid_pending) return "待提单";
  if (row.grid_progress_editable && row[demandReviewField]) return row[demandReviewField];
  if (row.procurement_progress) return row.procurement_progress;
  if (["已删除", "已驳回", "已退回", "待补充", "已取消"].includes(row.status)) return row.status;
  if (row.is_new_material === "是" && !row.final_material_code && !row.pr_no) return "待新增物料编码";
  return row.handoff_state === "sent" || row.pr_no ? "待核对" : "待提单";
}

function matchesDemandProgress(row, status) {
  if (status === "待提单") return Boolean(row.grid_pending);
  if (status === "待新增物料编码") return row.grid_pending && row.is_new_material === "是" && !row.final_material_code;
  return !status || demandProgress(row) === status;
}

const demandDayMs = 86400000;
const demandCalendar = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});
const closedOverdueProgress = new Set(["已到货", "已入库", "已完成", "已结案", "已关闭", "已取消",
  "取消", "已删除", "已退回", "已驳回", "库存满足"]);
const unprocessedDemandProgress = new Set(["未下单", "待下单", "待提单", "已提单", "待新增物料编码", "待建码", "待处理"]);
const blankPurchaseRefs = new Set(["", "/", "-", "—", "无", "暂无", "未下单", "未设定"]);

function demandDay(value) {
  const parts = /^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})(?:日)?(?:$|[T\s])/.exec(String(value ?? "").trim());
  if (!parts) return null;
  const [, year, month, day] = parts.map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
    ? date.getTime() / demandDayMs : null;
}

const demandToday = () => demandDay(demandCalendar.format());

function isDemandOverdueOpen(item, progress = demandProgress(item)) {
  if ([item.status, item.demand_status, progress].some(status => closedOverdueProgress.has(status))) return false;
  const requested = Number(String(item.requested_qty ?? "").replace(/,/g, ""));
  const received = Number(String(item.received_qty ?? "").replace(/,/g, ""));
  return !(Number.isFinite(requested) && requested > 0 && Number.isFinite(received) && received >= requested);
}

function demandOverdueReasons(item, today = demandToday()) {
  const progress = demandProgress(item);
  if (item.overdue_dismissed || !isDemandOverdueOpen(item, progress)) return [];
  const agreed = demandDay(item.procurement_agreed_date);
  const submitted = demandDay(item.demand_submitted_date);
  const expected = demandDay(item.required_date_override ?? item.required_date ?? item.demand_required_date);
  const hasOrder = [item.procurement_po_no, item.po_no, item.procurement_contract]
    .some(ref => !blankPurchaseRefs.has(String(ref ?? "").trim()));
  return [
    agreed !== null && agreed < today && "超过采购交期",
    submitted !== null && today - submitted > 7 && !hasOrder && unprocessedDemandProgress.has(progress) && "申请超过7天未下单",
    expected !== null && expected < today && "超过期望时间",
    item.overdue_manual && "手动标记",
    String(item.remark ?? "").includes("逾期") && "备注标记",
  ].filter(Boolean);
}

function demandOverdueReasonText(item, overdue = demandOverdueReasons(item)) {
  return overdue.length ? item.overdue_reason || overdue.join("；") : "";
}

function demandWarningText(item, overdue = demandOverdueReasons(item)) {
  if (item.overdue_dismissed && isDemandOverdueOpen(item)) return "已取消逾期";
  return overdue.length ? "逾期" : item.procurement_warning ?? "";
}

function demandColors(item, overdue = demandOverdueReasons(item)) {
  const note = item.remark ?? "";
  return [
    note.includes("异常") && "red", note.includes("代购") && "blue",
    !item.overdue_dismissed && (overdue.length || note.includes("逾期")) && "yellow",
    demandProgress(item) === "已到货" && "green",
  ].filter(Boolean);
}

function demandCellValues(item) {
  return {
    seq: item.line_no, status: demandProgress(item),
    project: item.procurement_project || item.project_name || item.purpose,
    requester: item.applicant_name, code: item.final_material_code || item.material_code || item.suggested_code ||
      item.original_material_code || (item.category_prefix ? `${item.category_prefix}（待编码）` : "待编码"),
    name: item.material_name, spec: item.spec, description: item.product_desc, unit: item.unit,
    qty: item.requested_qty, brand: item.brand, expectedDate: item.required_date ?? item.demand_required_date,
    agreedDate: item.procurement_agreed_date, warning: item.procurement_warning, oa: item.oa_no, pr: item.pr_no,
    po: item.procurement_po_no ?? item.po_no, contract: item.procurement_contract,
    supplier: item.procurement_supplier, note: item.remark ?? "",
    custom: item.is_custom, kind: item.demand_kind,
    productName: item.product_name, descriptionEn: item.product_desc_en, brandEn: item.brand_en,
    proxy: item.is_proxy_purchase,
    ...Object.fromEntries(Object.entries(demandSupplyFields).map(([column, field]) =>
      [column, item.material_condition?.[field] ?? ""])),
  };
}

function demandSelectable(item) {
  return !["采购跟踪", "已取消", "已删除"].includes(item.status) && item.handoff_state !== "sent";
}

function setDemandGridScope(scope) {
  if (scope !== approvalState.scope) {
    approvalState.scope = scope;
    approvalState.tableFilters = new Map();
    approvalState.tableSort = {};
  }
  approvalState.currentView = "pending";
  approvalState.page = 1;
  approvalState.lastCheckedRow = null;
}

function demandColumnWidths(columns = procurementColumns) {
  return [34, ...columns.map(column => column[2])].join(",");
}

function demandApprovalHeader({ selectable = true, columns = procurementColumns } = {}) {
  const checkbox = selectable
    ? '<input id="demandApprovalSelectAll" class="demand-approval-checkbox" type="checkbox" aria-label="全选需求明细">'
    : '';
  return `<thead><tr><th class="demand-select-column" data-table-tools-preserve="1" data-table-column-label="选择">${checkbox}</th>${columns.map(column => `<th>${column[1]}</th>`).join("")}</tr></thead>`;
}

function demandWarningControl(item, overdue, value) {
  if (item.overdue_dismissed) {
    return '<button type="button" class="icon-btn compact-btn demand-overdue-action" data-demand-overdue-action="restore" title="已取消逾期，恢复自动判定">恢复自动</button>';
  }
  if (approvalState.scope === "overdue" && overdue.length) {
    return '<button type="button" class="icon-btn compact-btn demand-overdue-action" data-demand-overdue-action="dismiss" title="取消本行逾期标记">取消逾期</button>';
  }
  const warning = overdue.length ? '<span class="demand-status-badge warning">逾期</span>' : escapeHtml(value);
  return `<span class="demand-warning-cell"><span>${warning}</span><input type="checkbox" data-demand-overdue aria-label="手动标记逾期" title="手动标记逾期" ${item.overdue_manual ? "checked" : ""}></span>`;
}

function demandItemRows(items, { selectable = false, columns = procurementColumns, startAt = null, reorder = false } = {}) {
  const today = demandToday();
  return items.map((item, index) => {
    const values = demandCellValues(item);
    const overdue = demandOverdueReasons(item, today);
    values.overdueReason = demandOverdueReasonText(item, overdue);
    values.warning = demandWarningText(item, overdue);
    if (startAt !== null) values.seq = startAt + index;
    const materialCode = values.code;
    const checked = approvalState.selectedPendingItemIds.has(Number(item.id));
    const selection = selectable && demandSelectable(item)
      ? `<input class="demand-approval-checkbox" type="checkbox" data-demand-item-select="${item.id}" data-demand-id="${item.demand_id}" aria-label="选择 ${escapeHtml(materialCode)}" ${checked ? "checked" : ""}>`
      : "";
    const colors = demandColors(item, overdue);
    return `<tr data-demand-item-row="${item.id}" data-demand-id="${item.demand_id}" data-demand-color="${colors[0] || ""}" data-demand-arrived="${colors.includes("green")}">
      <td class="demand-select-column" data-excel-skip-cell>${selection}</td>
      ${columns.map(([key, label]) => {
        const value = values[key] ?? "";
        const content = key === "seq" && reorder
          ? `<button class="requisition-row-handle" type="button" draggable="true" data-demand-item-drag title="拖动明细行" aria-label="移动明细 ${escapeHtml(materialCode)}">${escapeHtml(value)}</button>`
          : key === "warning" && isDemandOverdueOpen(item, values.status)
          ? demandWarningControl(item, overdue, value)
          : key === "spec" && !item.grid_material_editable ? window.MaterialExternalLinks.renderSpec(item) : key === "status" ? statusBadge(value) : key === "code" ? `<strong class="demand-material-code">${escapeHtml(value)}</strong>` : escapeHtml(value);
        const check = key === "pr" ? item.pr_check : key === "po" && value === item.po_no ? item.po_check : "";
        const reviewEditable = key === "status" && !item.grid_pending && item.grid_progress_editable;
        const editable = reviewEditable ? demandReviewField : item.grid_editable && (demandEditableFields[key] ||
          demandRequestFields[key] || (item.grid_material_editable && demandPendingMaterialFields[key]));
        const tooltip = [value, check, key === "status" && item.procurement_match_note,
          key === "warning" && values.overdueReason,
          key === "overdueReason" && item.overdue_reason && overdue.join("；"),
          reviewEditable && (item[demandReviewField] ? "手动核对" : "可手动核对"),
          editable && Object.hasOwn(demandClassificationOptions, editable) && item[editable + "_override"] && "手动指定"]
          .filter(Boolean).join(" · ");
        return `<td data-procurement-column="${key}" title="${escapeHtml(tooltip)}"
          ${key === "status" || key === "warning" ? `data-excel-cell-value="${escapeHtml(value)}"` : ""}
          ${editable ? `data-demand-grid-field="${editable}" aria-label="${label}" tabindex="0"` : ""}
          ${!editable && key === "note" ? 'data-demand-edit-note tabindex="0" aria-label="编辑备注"' : ""}
          ${key === "overdueReason" ? 'data-demand-edit-overdue-reason tabindex="0" aria-label="编辑逾期原因"' : ""}
          ${check && !check.startsWith("不核对") ? `data-demand-check="${check.startsWith("一致") ? "ok" : "review"}"` : ""}>${content}</td>`;
      }).join("")}
    </tr>`;
  }).join("");
}

function sharedDemandGroups(items) {
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.demand_id)) groups.set(item.demand_id, []);
    groups.get(item.demand_id).push(item);
  }
  return [...groups.values()];
}

function sharedDemandRows(items, columns, reorder = false) {
  return sharedDemandGroups(items).map(group => {
    const first = group[0];
    return `<tr class="demand-pending-group" data-table-group-row>
      <td colspan="${columns.length + 1}">
        <strong>${escapeHtml(first.flow_no)}</strong>
        <span>${escapeHtml(first.applicant_name)}</span>
        <span>${escapeHtml(first.project_name)}</span>
      </td></tr>${demandItemRows(group, { selectable: true, columns, reorder: reorder && group.length > 1 })}`;
  }).join("");
}

function syncPendingSelectionState() {
  const selectable = approvalState.pendingItems.filter(demandSelectable);
  const selectAll = $("#demandApprovalSelectAll");
  if (!selectAll) return;
  const drafts = approvalState.scope === "editable" ? activeDemandDrafts() : [];
  const count = selectable.filter(item => approvalState.selectedPendingItemIds.has(Number(item.id))).length
    + drafts.filter(row => demandDraftState.selected.has(row.id)).length;
  const total = selectable.length + drafts.length;
  selectAll.checked = !!total && count === total;
  selectAll.indeterminate = count > 0 && count < total;
  selectAll.disabled = !total;
}

function renderPendingApproval(items) {
  approvalState.currentDetail = null;
  approvalState.overdueDay = demandToday();
  const pageSize = DEMAND_PAGE_SIZE;
  const pages = Math.max(1, Math.ceil(items.length / pageSize));
  approvalState.page = Math.min(approvalState.page, pages);
  const offset = (approvalState.page - 1) * pageSize;
  const pageItems = items.slice(offset, offset + pageSize);
  const columns = workbenchColumns();
  const manual = approvalState.scope === "editable";
  const shared = approvalState.scope === "share";
  const reorder = pageItems.length > 1 && !approvalState.tableSort.direction;
  if (manual) ensureDemandDraftSlots();
  const rows = shared ? sharedDemandRows(pageItems, columns, reorder)
    : demandItemRows(pageItems, { selectable: true, columns, reorder, startAt: manual ? offset + 1 : null });
  $("#demandGridActions").hidden = false;
  $("#demandGridActions").innerHTML = `
        ${[["editable", "手工录入"], ["share", "分享页需求"], ["all", "全部明细"], ["overdue", "逾期清单"]].map(([scope, label]) => `<button class="icon-btn compact-btn demand-scope-btn" type="button" data-demand-scope="${scope}" aria-pressed="${scope === approvalState.scope}">${label}</button>`).join("")}
        ${manual ? demandDraftControls() : ""}
        <button class="icon-btn compact-btn" type="button" data-clear-demand-cells data-excel-keep-selection>清空单元格</button>
        <button class="danger-btn compact-btn" type="button" data-delete-selected-pending data-excel-keep-selection>删除行</button>`;
  $("#demandDetail").innerHTML = `
    <section class="demand-detail-section demand-pending-summary">
      ${manual ? '<p id="demandDraftReview" class="demand-draft-review" role="status" hidden></p>' : ""}
      <div class="table-wrap demand-approval-table-wrap">
        <table class="admin-table demand-approval-table approval-workbench-table requisition-cell-grid" data-demand-grid data-excel-clear data-table-reorder-columns ${shared ? 'data-table-grouped="1"' : ""} data-table-column-key="demand-grid-${approvalState.scope}-v3" data-table-tools-disabled-columns="0" data-initial-column-widths="${demandColumnWidths(columns)}">
          ${demandApprovalHeader({ columns })}
          <tbody>${manual ? demandDraftRows(columns, true) : ""}
            ${rows || (manual ? "" : `<tr><td colspan="${columns.length + 1}" class="empty-state">没有符合筛选条件的需求明细</td></tr>`)}</tbody>
        </table>
      </div>
    </section>
  `;
  const table = $("#demandDetail table");
  table.__tableToolsRemote = {
    filters: approvalState.tableFilters, sort: approvalState.tableSort, disabledColumns: [0],
    getValues(index) {
      const column = columns[index - 1]?.[0];
      return [...new Set(filteredDemandRows(index).map(row => filterCellValue(row, column)))].sort(demandCollator.compare);
    },
    apply({ filters, sort }) {
      approvalState.tableFilters = new Map(filters);
      approvalState.tableSort = { ...sort };
      approvalState.page = 1;
      applyDemandFilters();
    },
  };
  window.enhanceDataTables?.($("#demandDetail"));
  if (manual) paintDemandDraftChecks();
  window.TableTools?.renderPager($(".demand-pending-summary"), {
    page: approvalState.page, pages, total: items.length,
  }, (page) => {
    approvalState.page = page;
    renderPendingApproval(items);
  });
  syncPendingSelectionState();
}

const demandCollator = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });
function filterCellValue(row, column) {
  if (column === "overdueReason") return demandOverdueReasonText(row);
  if (column === "warning") return demandWarningText(row);
  return String(demandCellValues(row)[column] ?? "").replace(/\s+/g, " ").trim();
}

function demandRowOrderKey() {
  return `demand-row-order-v1-${approvalState.scope}`;
}

function demandManualRowOrder() {
  const key = demandRowOrderKey();
  if (!approvalState.manualRowOrders.has(key)) {
    let ids = [];
    try {
      const stored = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(stored)) ids = [...new Set(stored.filter(Number.isSafeInteger))];
    } catch {}
    approvalState.manualRowOrders.set(key, ids);
  }
  return approvalState.manualRowOrders.get(key);
}

function demandRowsInManualOrder(rows) {
  const order = demandManualRowOrder();
  if (!order.length) return rows;
  const rank = new Map(order.map((id, index) => [id, index]));
  const sorted = rows.filter(row => rank.has(Number(row.id)))
    .sort((a, b) => rank.get(Number(a.id)) - rank.get(Number(b.id)));
  let index = 0;
  return rows.map(row => rank.has(Number(row.id)) ? sorted[index++] : row);
}

function moveDemandSavedRow(from, to) {
  const body = from.parentElement;
  const after = from.sectionRowIndex < to.sectionRowIndex;
  body.insertBefore(from, after ? to.nextElementSibling : to);
  const visible = [...body.rows].filter(row => row.hasAttribute("data-demand-item-row") &&
    (approvalState.scope !== "share" || row.dataset.demandId === from.dataset.demandId));
  const ids = visible.map(row => Number(row.dataset.demandItemRow));
  const visibleIds = new Set(ids);
  // Replace only the visible slots; filtered or off-page rows keep their relative order.
  const current = demandRowsInManualOrder(approvalState.allItems).map(row => Number(row.id));
  let index = 0;
  const moved = current.map(id => visibleIds.has(id) ? ids[index++] : id);
  const loaded = new Set(current);
  index = 0;
  const order = [...new Set([...demandManualRowOrder(), ...current])]
    .map(id => loaded.has(id) ? moved[index++] : id);
  const key = demandRowOrderKey();
  approvalState.manualRowOrders.set(key, order);
  try { localStorage.setItem(key, JSON.stringify(order)); } catch {}
  approvalState.pendingItems = filteredDemandRows();
  if (approvalState.scope === "editable") {
    const offset = (approvalState.page - 1) * DEMAND_PAGE_SIZE;
    visible.forEach((row, index) => {
      row.querySelector("[data-demand-item-drag]").textContent = offset + index + 1;
    });
  }
  approvalState.lastCheckedRow = null;
  window.TableTools?.clearSelection();
}

function filteredDemandRows(excludeIndex = -1) {
  const columns = workbenchColumns();
  const status = $("#demandApprovalStatus").value;
  const color = $("#demandApprovalColor").value;
  const today = demandToday();
  const overdueScope = approvalState.scope === "overdue";
  const filters = [...approvalState.tableFilters].filter(([index]) => index !== excludeIndex)
    .map(([index, filter]) => [columns[index - 1]?.[0], new Set(filter.values)]);
  let rows = approvalState.allItems.filter(row => {
    if (!overdueScope && approvalState.scope !== "all" && (!row.grid_pending ||
        (row.entry_source === "manual") !== (approvalState.scope === "editable"))) return false;
    if (!matchesDemandProgress(row, status)) return false;
    const overdue = overdueScope || color ? demandOverdueReasons(row, today) : [];
    if (overdueScope && !overdue.length) return false;
    if (color) {
      const colors = demandColors(row, overdue);
      if (color === "none" ? colors.length : !colors.includes(color)) return false;
    }
    return filters.every(([column, options]) => options.has(filterCellValue(row, column)));
  });
  const { index, direction } = approvalState.tableSort;
  const column = columns[index - 1]?.[0];
  if (column && direction) {
    rows.sort((a, b) => (direction === "desc" ? -1 : 1) *
      demandCollator.compare(filterCellValue(a, column), filterCellValue(b, column)));
  } else rows = demandRowsInManualOrder(rows);
  return approvalState.scope === "share" ? sharedDemandGroups(rows).flat() : rows;
}

function applyDemandFilters() {
  approvalState.pendingItems = filteredDemandRows();
  const eligible = new Set(approvalState.pendingItems.filter(demandSelectable).map(row => Number(row.id)));
  approvalState.selectedPendingItemIds.forEach(id => { if (!eligible.has(id)) approvalState.selectedPendingItemIds.delete(id); });
  renderPendingApproval(approvalState.pendingItems);
}

async function loadPendingApprovalItems() {
  const query = $("#demandApprovalSearch")?.value.trim() || "";
  const params = new URLSearchParams({ limit: "10000", all_items: "true" });
  if (query) params.set("query", query);
  const data = await api(`/api/demand-requests/pending-items?${params.toString()}`);
  approvalState.allItems = data.rows || [];
  applyDemandFilters();
}

async function showPendingDemandGroup(demandId) {
  setDemandGridScope("share");
  approvalState.currentId = Number(demandId);
  renderRequestList();
  applyDemandFilters();
  const index = approvalState.pendingItems.findIndex(item => Number(item.demand_id) === Number(demandId));
  if (index >= 0) {
    approvalState.page = Math.floor(index / DEMAND_PAGE_SIZE) + 1;
    applyDemandFilters();
  }
  const row = document.querySelector(`[data-demand-item-row][data-demand-id="${demandId}"]`);
  if (!row) {
    await loadDemandDetail(demandId);
    return;
  }
  const group = row.previousElementSibling?.hasAttribute("data-table-group-row") ? row.previousElementSibling : row;
  group.scrollIntoView({ block: "start", behavior: "smooth" });
  group.classList.add("is-focused");
  window.setTimeout(() => group.classList.remove("is-focused"), 1200);
}

function renderDemandDetail(data) {
  approvalState.overdueDay = demandToday();
  approvalState.currentDetail = data;
  const items = data.items || [];
  const activeItems = items.filter((item) => item.status !== "已删除");
  const deletedItems = items.filter((item) => item.status === "已删除");
  const links = data.links || [];
  const columns = workbenchColumns();
  const events = data.events || [];
  const wholeLocked = data.status === "已删除" || activeItems.some((item) => ["已转请购", "采购中", "部分到货", "已完成", "采购跟踪"].includes(item.status));
  $("#demandDetail").innerHTML = `
    <div class="demand-detail-head">
      <div>
        <div class="demand-detail-title"><h2>${escapeHtml(data.flow_no)}</h2>${statusBadge(demandProgress(data))}</div>
        <p>${escapeHtml(data.applicant_name || "未填写申请人")}</p>
      </div>
      <div class="demand-detail-project"><span>用途（项目）</span><strong>${escapeHtml(data.project_name || data.purpose || "")}</strong><small>需求日期 ${escapeHtml(data.required_date || "未填写")}</small></div>
    </div>
    <div class="demand-detail-note"><strong>申请说明：</strong>${escapeHtml(data.remark || "无")}</div>
    <div class="demand-request-actions">
      <input data-demand-whole-note="${data.id}" placeholder="删除需求单时填写原因" ${wholeLocked ? "disabled" : ""}>
      <button class="danger-btn" type="button" data-demand-whole-action="删除" data-demand-id="${data.id}" ${wholeLocked ? "disabled" : ""}>删除需求单</button>
    </div>
    <section class="demand-detail-section">
      <div class="demand-section-head"><h3>需求明细</h3></div>
      <div class="table-wrap demand-approval-table-wrap">
        <table class="admin-table demand-approval-table approval-workbench-table requisition-cell-grid" data-demand-grid data-excel-clear data-table-grouped="1" data-table-column-key="demand-procurement-detail-v3" data-table-tools-disabled-columns="0" data-initial-column-widths="${demandColumnWidths(columns)}">
          ${demandApprovalHeader({ selectable: false, columns })}
          <tbody>${activeItems.length ? demandItemRows(activeItems, { columns }) : `<tr><td colspan="${columns.length + 1}" class="empty-state">没有有效需求明细</td></tr>`}</tbody>
        </table>
      </div>
      ${deletedItems.length ? `
        <details class="demand-deleted-items">
          <summary>已删除明细（${deletedItems.length}）</summary>
          <div class="table-wrap"><table class="admin-table"><thead><tr><th>追踪号</th><th>物料代码</th><th>物料名称</th><th>删除原因</th></tr></thead><tbody>
            ${deletedItems.map((item) => `<tr><td>${escapeHtml(item.trace_no)}</td><td>${escapeHtml(item.final_material_code || item.material_code || item.original_material_code || "待编码")}</td><td>${escapeHtml(item.material_name)}</td><td>${escapeHtml(item.decision_note || "无")}</td></tr>`).join("")}
          </tbody></table></div>
        </details>
      ` : ""}
    </section>
    <section class="demand-detail-section">
      <div class="demand-section-head"><h3>下游单据</h3></div>
      ${links.length ? `<div class="table-wrap"><table class="admin-table"><thead><tr><th>来源追踪号</th><th>单据类型</th><th>单据号</th><th>数量</th><th>状态</th></tr></thead><tbody>${links.map((link) => `<tr><td>${escapeHtml(link.source_trace_no)}</td><td>${escapeHtml(link.target_type)}</td><td>${escapeHtml(link.external_document_no || `内部单据 #${link.target_requisition_id}`)}</td><td>${escapeHtml(link.quantity)}</td><td>${statusBadge(link.status)}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted-text">尚未转为正式请购单。</p>'}
    </section>
    <section class="demand-detail-section">
      <div class="demand-section-head"><h3>流程记录</h3></div>
      <div class="demand-timeline">${events.map((event) => `<div class="demand-timeline-item"><time>${escapeHtml(displayDate(event.created_at))}</time><strong>${escapeHtml(event.event_type)}</strong><span class="operator">${escapeHtml(event.operator || "系统")}</span><span>${escapeHtml(event.note || event.after_status || "")}</span></div>`).join("")}</div>
    </section>
  `;
}

async function loadDemandDetail(id) {
  approvalState.currentView = "detail";
  approvalState.currentId = Number(id);
  renderRequestList();
  $("#demandGridActions").hidden = true;
  $("#demandDetail").innerHTML = '<div class="empty-state demand-detail-empty">正在加载需求单...</div>';
  const data = await api(`/api/demand-requests/${id}`);
  renderDemandDetail(data);
}


async function runWholeDemandAction(action, demandId = 0) {
  const ownerDemandId = Number(demandId || approvalState.currentId);
  if (!ownerDemandId) throw new Error("请先选择需求单");
  const note = document.querySelector(`[data-demand-whole-note="${ownerDemandId}"]`)?.value.trim()
    || document.querySelector("[data-demand-whole-note]")?.value.trim()
    || "";
  if (["退回", "驳回", "删除"].includes(action) && !note) {
    throw new Error(`整单${action}必须填写原因`);
  }
  const label = action === "删除" ? "删除需求单" : `整单${action}`;
  if (!window.confirm(`确认执行“${label}”？流程记录会保留。`)) return;
  const currentItemIds = approvalState.pendingItems
    .filter((item) => Number(item.demand_id) === ownerDemandId)
    .map((item) => Number(item.id));
  if (!currentItemIds.length) {
    currentItemIds.push(...(approvalState.currentDetail?.items || []).map((item) => Number(item.id)));
  }
  const result = await api(`/api/demand-requests/${ownerDemandId}/action`, {
    method: "POST",
    body: JSON.stringify({ action, operator: operatorValue(), note }),
  });
  currentItemIds.forEach((itemId) => approvalState.selectedPendingItemIds.delete(itemId));
  if (action === "删除") {
    approvalState.selectedIds.delete(ownerDemandId);
    approvalState.currentId = 0;
  }
  approvalState.currentView = "pending";
  $("#demandApprovalInfo").textContent = `${result.flow_no} 已执行${label}，当前状态：${result.status}`;
  await Promise.all([loadSummary(), loadRequests({ keepCurrent: action !== "删除" })]);
}

function demandRangeCells() {
  return Array.from(document.querySelectorAll("#demandDetail [data-demand-grid] td.excel-cell-selected"));
}

function selectedDemandRows() {
  const saved = approvalState.pendingItems.map(item => Number(item.id))
    .filter(id => approvalState.selectedPendingItemIds.has(id));
  const drafts = approvalState.scope === "editable"
    ? activeDemandDrafts().map(row => row.id).filter(id => demandDraftState.selected.has(id)) : [];
  if (saved.length || drafts.length) return { saved, drafts };
  const rangeRows = new Set(demandRangeCells().map(cell => cell.parentElement));
  return {
    saved: [...rangeRows].filter(row => row.dataset.demandItemRow).map(row => Number(row.dataset.demandItemRow)),
    drafts: [...rangeRows].filter(row => row.dataset.demandDraftRow).map(row => Number(row.dataset.demandDraftRow)),
  };
}

async function deleteSelectedPendingItems() {
  if (approvalState.gridSaving || demandDraftState.saving) throw new Error("正在保存，请稍后重试");
  const { saved, drafts } = selectedDemandRows();
  const count = saved.length + drafts.length;
  if (!count) throw new Error("请先框选或勾选要删除的行");
  if (saved.length > 500) throw new Error("每次最多删除 500 条正式需求，请缩小范围");
  if (saved.length && !window.confirm(`删除 ${saved.length} 条正式需求${drafts.length ? `和 ${drafts.length} 条草稿` : ""}？正式需求会保留删除记录。`)) return;
  approvalState.gridSaving = true;
  try {
    if (saved.length) {
      await api("/api/demand-requests/grid/delete-rows", {
        method: "POST", body: JSON.stringify({ item_ids: saved }),
      });
      saved.forEach(id => approvalState.selectedPendingItemIds.delete(id));
    }
    removeDemandDraftRows(drafts);
    approvalState.lastCheckedRow = null;
    if (saved.length) await Promise.all([loadSummary(), loadRequests({ keepCurrent: false })]);
    else applyDemandFilters();
    $("#demandApprovalInfo").classList.remove("error");
    $("#demandApprovalInfo").textContent = `已删除 ${count} 行`;
  } finally {
    approvalState.gridSaving = false;
  }
}

async function clearDemandRange(cells = demandRangeCells()) {
  if (approvalState.gridSaving || demandDraftState.saving) throw new Error("正在保存，请稍后重试");
  const edits = cells.filter(cell => cell.dataset.demandGridField).map(cell => demandGridEdit(cell, ""))
    .filter(edit => edit.previous !== "");
  const draftEdits = collectDraftClearEdits(cells);
  if (!edits.length && !draftEdits.length) throw new Error("选区没有可清空的内容");
  const changed = edits.length ? await saveDemandGrid(edits) : 0;
  applyDraftClearEdits(draftEdits);
  $("#demandApprovalInfo").classList.remove("error");
  $("#demandApprovalInfo").textContent = `已清空 ${changed + draftEdits.length} 个单元格`;
}

function selectedKingdeeSelection() {
  if (approvalState.gridSaving || demandDraftState.saving) throw new Error("正在保存需求明细，请稍后重试");
  const itemIds = [...approvalState.selectedPendingItemIds].map(Number).filter(Boolean);
  const demandIds = [...approvalState.selectedIds].map(Number).filter(Boolean);
  if (!itemIds.length && !demandIds.length) throw new Error("请先选择需求单或需求明细");
  return {
    demand_ids: [...new Set(demandIds)],
    item_ids: [...new Set(itemIds)],
  };
}

async function openDemandOADraft() {
  const selection = selectedKingdeeSelection();
  const button = $("#demandOADraftBtn");
  const info = $("#demandApprovalInfo");
  button.disabled = true;
  info.classList.remove("error");
  info.textContent = "正在企业微信填写采购 OA…";
  try {
    const result = await api("/api/demand-requests/oa-draft/launch", {
      method: "POST", body: JSON.stringify(selection),
    });
    const scope = result.count > 1 ? `（${result.count} 条选中明细中的首条）` : "";
    const manual = result.manual.length ? ` 待人工核对：${result.manual.join("；")}` : "";
    info.classList.toggle("error", Boolean(manual));
    info.textContent = `${result.trace}${scope}：企业微信 OA 已填写 ${result.filled} 项，未提交。${manual}`;
  } finally {
    button.disabled = false;
  }
}

async function exportKingdeePurchaseRequest() {
  const button = $("#demandKingdeeExportBtn");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "正在导出...";
  $("#demandApprovalInfo").classList.remove("error");
  $("#demandApprovalInfo").textContent = "正在校验已选需求单的物料代码、项目和 OA 流程编号...";
  try {
    const result = await api("/api/demand-requests/kingdee-purchase-export", {
      method: "POST",
      body: JSON.stringify(selectedKingdeeSelection()),
    });
    $("#demandApprovalInfo").textContent = "已导出 " + result.document_no + "，" + result.count + " 行：" + result.file_path;
    window.alert("已导出金蝶采购申请 " + result.document_no + "\n文件：" + result.file_path);
  } catch (error) {
    $("#demandApprovalInfo").textContent = `导出金蝶请购单失败：${error.message}`;
    $("#demandApprovalInfo").classList.add("error");
    window.alert(`导出金蝶请购单失败：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

async function startKingdeePurchaseRequestImport() {
  const button = $("#demandKingdeeImportBtn");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "正在导入金蝶...";
  $("#demandApprovalInfo").classList.remove("error");
  $("#demandApprovalInfo").textContent = "正在打开金蝶，按指定文件路径直接引入采购申请，无需选择需求单...";
  try {
    const result = await api("/api/demand-requests/kingdee-purchase-import/execute", { method: "POST" });
    const info = $("#demandApprovalInfo");
    if (result.status === "needs_confirmation") {
      info.textContent = result.writeback_message;
      info.classList.add("error");
      window.alert(`批次：${result.document_no}\n${result.writeback_message}\n\n${result.message}`);
      return;
    }
    const message = `金蝶 PR ${result.pr_no} 已回填 ${result.item_count} 条物料需求`;
    info.textContent = message;
    try {
      await loadRequests();
    } catch {
      info.textContent = message + "。表格刷新失败，请手动刷新。";
    }
    window.alert(info.textContent);
  } catch (error) {
    $("#demandApprovalInfo").textContent = `金蝶新增请购单失败：${error.message}`;
    $("#demandApprovalInfo").classList.add("error");
    window.alert(`金蝶新增请购单失败：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

async function batchDemandAction(action) {
  const selectedIds = [...approvalState.selectedIds].map(Number);
  const rows = approvalState.requests.filter((row) => selectedIds.includes(Number(row.id)) && isPendingDemandStatus(row));
  if (!rows.length) throw new Error("请先选择待处理的需求单");
  let note = "";
  if (action === "删除") {
    note = window.prompt("请输入批量删除原因：", "")?.trim() || "";
    if (!note) return;
  }
  const actionLabel = "批量删除";
  if (!window.confirm(`确认对 ${rows.length} 张需求单执行“${actionLabel}”？`)) return;
  const result = await api("/api/demand-requests/batch-action", {
    method: "POST",
    body: JSON.stringify({ demand_ids: rows.map((row) => Number(row.id)), action, operator: operatorValue(), note }),
  });
  approvalState.selectedIds.clear();
  approvalState.currentId = 0;
  approvalState.currentView = "pending";
  $("#demandApprovalInfo").textContent = `${actionLabel}完成：${result.processed} 张需求单`;
  await Promise.all([loadSummary(), loadRequests({ keepCurrent: false })]);
}

function projectManagementSource(row) {
  if (row.manual_override) return "手动维护";
  return row.source_sheet || "项目清单";
}

function renderProjectManagement() {
  const body = $("#projectManagementRows");
  if (!body) return;
  const rows = projectManagementState.rows;
  const selectableCount = rows.filter((row) => row.is_selectable).length;
  $("#projectManagementSummary").textContent = `当前显示 ${rows.length} 个项目，其中 ${selectableCount} 个可作为新物料请购的用途选项。`;
  body.innerHTML = rows.length ? rows.map((row) => `
    <tr>
      <td><strong>${escapeHtml(row.project_code || "")}</strong></td>
      <td title="${escapeHtml(row.full_name || row.project_name || "")}">${escapeHtml(row.project_name || "")}</td>
      <td>${escapeHtml(row.start_date || "-")}</td>
      <td>${escapeHtml(row.completion_date || "-")}</td>
      <td>${statusBadge(row.status)}</td>
      <td><span class="project-purpose-option ${row.is_selectable ? "is-enabled" : "is-disabled"}">${row.is_selectable ? "可选" : "不显示"}</span></td>
      <td>${escapeHtml(row.auditor || "-")}</td>
      <td>${escapeHtml(projectManagementSource(row))}</td>
      <td><button class="icon-btn" type="button" data-project-edit="${escapeHtml(row.project_code)}">修改</button></td>
    </tr>
  `).join("") : '<tr><td colspan="9" class="empty-state">没有符合条件的项目</td></tr>';
}

async function loadManagedProjects() {
  const params = new URLSearchParams({ limit: "5000" });
  const query = $("#projectManagementSearch")?.value.trim() || "";
  const status = $("#projectManagementStatus")?.value || "";
  if (query) params.set("query", query);
  if (status) params.set("status", status);
  const result = await api(`/api/projects?${params.toString()}`);
  projectManagementState.rows = result.rows || [];
  renderProjectManagement();
}

function resetProjectManagementForm() {
  projectManagementState.editingCode = "";
  const form = $("#projectManagementForm");
  form.reset();
  form.hidden = true;
  form.elements.project_code.disabled = false;
  form.elements.is_selectable.checked = true;
}

function showProjectManagementForm(project = null) {
  const form = $("#projectManagementForm");
  form.hidden = false;
  projectManagementState.editingCode = project?.project_code || "";
  form.elements.editing_code.value = projectManagementState.editingCode;
  form.elements.project_code.value = project?.project_code || "";
  form.elements.project_code.disabled = Boolean(project);
  form.elements.project_name.value = project?.project_name || "";
  form.elements.full_name.value = project?.full_name || project?.project_name || "";
  form.elements.start_date.value = project?.start_date || "";
  form.elements.completion_date.value = project?.completion_date || "";
  form.elements.auditor.value = project?.auditor || "";
  form.elements.is_selectable.checked = project ? Boolean(project.is_selectable) : true;
  form.elements.project_name.focus();
}

async function saveManagedProject(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const projectCode = projectManagementState.editingCode || form.elements.project_code.value.trim();
  const payload = {
    project_name: form.elements.project_name.value.trim(),
    full_name: form.elements.full_name.value.trim(),
    start_date: form.elements.start_date.value,
    completion_date: form.elements.completion_date.value,
    auditor: form.elements.auditor.value.trim(),
    is_selectable: form.elements.is_selectable.checked,
    operator: operatorValue(),
  };
  if (!projectManagementState.editingCode) payload.project_code = projectCode;
  await api(
    projectManagementState.editingCode
      ? `/api/projects/${encodeURIComponent(projectCode)}`
      : "/api/projects",
    {
      method: projectManagementState.editingCode ? "PUT" : "POST",
      body: JSON.stringify(payload),
    },
  );
  resetProjectManagementForm();
  await loadManagedProjects();
  $("#demandApprovalInfo").classList.remove("error");
  $("#demandApprovalInfo").textContent = `项目 ${projectCode} 已保存，用途（项目）可选项已同步。`;
}

async function openProjectManagement() {
  const dialog = $("#projectManagementDialog");
  if (dialog.showModal && !dialog.open) dialog.showModal();
  else if (!dialog.open) dialog.setAttribute("open", "");
  await loadManagedProjects();
}

function closeProjectManagement() {
  resetProjectManagementForm();
  const dialog = $("#projectManagementDialog");
  if (dialog.close) dialog.close();
  else dialog.removeAttribute("open");
}

function bindEvents() {
  $("#demandApprovalRefreshBtn").addEventListener("click", () => refreshAll().catch(showError));
  $("#demandKingdeeCompareBtn").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api("/api/demand-requests/kingdee-compare", { method: "POST" });
      await loadRequests();
      $("#demandApprovalInfo").classList.remove("error");
      $("#demandApprovalInfo").textContent = `已核对 ${result.count} 项：PR 一致 ${result.pr_matched} 项，PO 一致 ${result.po_matched} 项`;
    } catch (error) { showError(error); }
    finally { button.disabled = false; }
  });
  $("#demandApprovalQueryBtn").addEventListener("click", () => {
    approvalState.currentView = "pending";
    approvalState.page = 1;
    loadRequests({ keepCurrent: false }).catch(showError);
  });
  $("#demandApprovalSearch").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      approvalState.currentView = "pending";
      approvalState.page = 1;
      loadRequests({ keepCurrent: false }).catch(showError);
    }
  });
  ["#demandApprovalStatus", "#demandApprovalColor"].forEach(selector => {
    $(selector).addEventListener("change", () => {
      if (selector === "#demandApprovalStatus") {
        if (approvalState.scope !== "overdue" &&
            ["待提单", "待新增物料编码", "未下单", "订单审批中", "生产备货中", "即将到货", "已到货", "已取消", "待核对"].includes($(selector).value)) {
          setDemandGridScope("all");
        }
      }
      approvalState.currentView = "pending";
      approvalState.page = 1;
      applyDemandFilters();
    });
  });
  $("#demandApprovalMetrics").addEventListener("click", (event) => {
    const button = event.target.closest("[data-demand-status]");
    if (!button || button.disabled) return;
    $("#demandApprovalStatus").value = button.dataset.demandStatus || "";
    setDemandGridScope("all");
    if (["待提单", "待新增物料编码"].includes(button.dataset.demandStatus)) {
      approvalState.tableFilters = new Map();
      $("#demandApprovalColor").value = "";
      const search = $("#demandApprovalSearch");
      if (search.value) {
        search.value = "";
        loadPendingApprovalItems().catch(showError);
        return;
      }
    }
    applyDemandFilters();
  });
  $("#demandRequestList").addEventListener("click", (event) => {
    const checkbox = event.target.closest("[data-demand-select]");
    if (checkbox) {
      const id = Number(checkbox.dataset.demandSelect);
      if (checkbox.checked) approvalState.selectedIds.add(id);
      else approvalState.selectedIds.delete(id);
      syncRequestBatchSelection();
      return;
    }
    const button = event.target.closest("[data-demand-open]");
    if (button) {
      const demandId = Number(button.dataset.demandOpen);
      const row = approvalState.requests.find((item) => Number(item.id) === demandId);
      if (row && isPendingDemandStatus(row)) {
        showPendingDemandGroup(demandId).catch(showError);
      } else {
        loadDemandDetail(demandId).catch(showError);
      }
    }
  });
  $("#demandRequestSelectAll").addEventListener("change", (event) => {
    approvalState.requests.forEach((row) => {
      if (event.target.checked) approvalState.selectedIds.add(Number(row.id));
      else approvalState.selectedIds.delete(Number(row.id));
    });
    renderRequestList();
  });
  $("#demandRequestBatchActions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-batch-demand-action]");
    if (button) batchDemandAction(button.dataset.batchDemandAction).catch(showError);
  });
  $("#demandDetail").addEventListener("click", (event) => {
    const overdueAction = event.target.closest("[data-demand-overdue-action]");
    if (overdueAction) {
      const dismissed = overdueAction.dataset.demandOverdueAction === "dismiss";
      saveDemandOverdue(overdueAction, { dismissed }, dismissed ? "已取消逾期" : "已恢复自动判定").catch(showError);
      return;
    }
    const checkbox = event.target.closest("[data-demand-item-select], [data-demand-draft-select]");
    if (checkbox) {
      const visible = [...checkbox.closest("tbody").querySelectorAll("[data-demand-item-select], [data-demand-draft-select]")];
      const previous = visible.indexOf(approvalState.lastCheckedRow);
      if (event.shiftKey && previous >= 0) {
        const current = visible.indexOf(checkbox);
        for (const control of visible.slice(Math.min(previous, current), Math.max(previous, current) + 1)) {
          control.checked = checkbox.checked;
          setDemandRowSelection(control);
        }
        syncPendingSelectionState();
      }
      approvalState.lastCheckedRow = checkbox;
    }
    const noteCell = event.target.closest("[data-demand-edit-note]");
    if (noteCell && !String(window.getSelection() || "")) editDemandRemark(noteCell);
    const wholeButton = event.target.closest("[data-demand-whole-action]");
    if (wholeButton) runWholeDemandAction("删除", Number(wholeButton.dataset.demandId)).catch(showError);
  });
  $("#demandGridActions").addEventListener("click", event => {
    const scope = event.target.closest("[data-demand-scope]");
    if (scope) {
      $("#demandApprovalStatus").value = "";
      if (scope.dataset.demandScope === "overdue") $("#demandApprovalColor").value = "";
      setDemandGridScope(scope.dataset.demandScope);
      applyDemandFilters();
      return;
    }
    if (event.target.closest("[data-delete-selected-pending]")) deleteSelectedPendingItems().catch(showError);
    if (event.target.closest("[data-clear-demand-cells]")) clearDemandRange().catch(showError);
  });
  $("#demandDetail").addEventListener("dblclick", event => {
    const reasonCell = event.target.closest("[data-demand-edit-overdue-reason]");
    if (reasonCell) {
      editDemandRemark(reasonCell);
      return;
    }
    const cell = event.target.closest("[data-demand-grid-field]");
    if (cell) editDemandGridCell(cell);
  });
  $("#demandDetail").addEventListener("paste", pasteDemandGrid);
  $("#demandDetail").addEventListener("table-grid-clear", event => clearDemandRange(event.detail).catch(showError));
  document.addEventListener("keydown", handleDemandGridRowShortcut);
  $("#demandDetail").addEventListener("keydown", event => {
    const cell = event.target;
    if (!event.isComposing && ["Enter", "F2"].includes(event.key) && cell.matches("[data-demand-edit-overdue-reason]")) {
      event.preventDefault();
      editDemandRemark(cell);
    }
    if (cell.matches("[data-demand-grid-field]") && !event.isComposing) {
      if (event.key === "Enter" || event.key === "F2") {
        event.preventDefault();
        editDemandGridCell(cell);
      }
    }
    if (event.key === "Enter" && cell.matches("[data-demand-edit-note]")) {
      event.preventDefault();
      editDemandRemark(cell);
    }
  });
  $("#demandDetail").addEventListener("change", (event) => {
    const overdue = event.target.closest("[data-demand-overdue]");
    if (overdue) {
      const marked = overdue.checked;
      saveDemandOverdue(overdue, { marked }, marked ? "已标记逾期" : "已取消手动逾期标记").catch(showError);
      return;
    }
    const itemCheckbox = event.target.closest("[data-demand-item-select], [data-demand-draft-select]");
    if (itemCheckbox) {
      setDemandRowSelection(itemCheckbox);
      syncPendingSelectionState();
      return;
    }
    if (event.target.id === "demandApprovalSelectAll") {
      approvalState.pendingItems.filter(demandSelectable).forEach((item) => {
        if (event.target.checked) approvalState.selectedPendingItemIds.add(Number(item.id));
        else approvalState.selectedPendingItemIds.delete(Number(item.id));
      });
      if (approvalState.scope === "editable") {
        for (const row of activeDemandDrafts()) {
          if (event.target.checked) demandDraftState.selected.add(row.id);
          else demandDraftState.selected.delete(row.id);
        }
      }
      $("#demandDetail").querySelectorAll("[data-demand-item-select], [data-demand-draft-select]").forEach((checkbox) => {
        checkbox.checked = event.target.checked;
      });
      syncPendingSelectionState();
    }
  });
  $("#demandKingdeeExportBtn").addEventListener("click", () => exportKingdeePurchaseRequest().catch(showError));
  $("#demandOADraftBtn").addEventListener("click", () => openDemandOADraft().catch(showError));
  $("#demandKingdeeImportBtn").addEventListener("click", () => startKingdeePurchaseRequestImport().catch(showError));
  $("#projectManagementBtn").addEventListener("click", () => openProjectManagement().catch(showError));
  $("#projectManagementCloseBtn").addEventListener("click", closeProjectManagement);
  $("#projectManagementAddBtn").addEventListener("click", () => showProjectManagementForm());
  $("#projectManagementCancelBtn").addEventListener("click", resetProjectManagementForm);
  $("#projectManagementQueryBtn").addEventListener("click", () => loadManagedProjects().catch(showError));
  $("#projectManagementSearch").addEventListener("keydown", (event) => {
    if (event.key === "Enter") loadManagedProjects().catch(showError);
  });
  $("#projectManagementStatus").addEventListener("change", () => loadManagedProjects().catch(showError));
  $("#projectManagementForm").addEventListener("submit", (event) => saveManagedProject(event).catch(showError));
  $("#projectManagementRows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-project-edit]");
    if (!button) return;
    const project = projectManagementState.rows.find((row) => row.project_code === button.dataset.projectEdit);
    if (project) showProjectManagementForm(project);
  });
}

function setDemandRowSelection(checkbox) {
  const id = Number(checkbox.dataset.demandItemSelect ?? checkbox.dataset.demandDraftSelect);
  const selection = checkbox.hasAttribute("data-demand-item-select")
    ? approvalState.selectedPendingItemIds : demandDraftState.selected;
  if (checkbox.checked) selection.add(id);
  else selection.delete(id);
}

function handleDemandGridRowShortcut(event) {
  if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey) return;
  const table = $("#demandDetail [data-demand-grid]");
  if (!table || !(table.contains(event.target) || event.target === document.body)) return;
  const checkbox = event.target.matches?.("input[type=checkbox]");
  if (!checkbox && event.target.closest?.("input, textarea, select, [contenteditable]")) return;
  const cells = demandRangeCells();
  const removeRows = ((event.ctrlKey || event.metaKey) && ["-", "Subtract"].includes(event.key))
    || (event.key === "Delete" && checkbox && event.target.checked);
  if (removeRows && (cells.length || checkbox)) {
    event.preventDefault();
    deleteSelectedPendingItems().catch(showError);
  }
}

function demandGridEdit(cell, value) {
  const id = Number(cell.closest("[data-demand-item-row]").dataset.demandItemRow);
  const field = cell.dataset.demandGridField;
  const row = demandGridRow(id);
  const storedField = Object.hasOwn(demandClassificationOptions, field) ? field + "_override" : field;
  return { item_id: id, field, previous: String(row[storedField] ?? ""), value };
}

function demandGridRow(id) {
  return (approvalState.currentDetail?.items || approvalState.allItems).find(item => Number(item.id) === id);
}

async function saveDemandGrid(edits) {
  if (approvalState.gridSaving) throw new Error("上一批还在保存，请稍后重试");
  if (edits.length > 500) throw new Error("每次最多粘贴 500 个单元格");
  approvalState.gridSaving = true;
  try {
    const result = await api("/api/demand-requests/grid", { method: "PATCH", body: JSON.stringify({ edits }) });
    const rows = new Map(result.rows.map(row => [Number(row.id), row]));
    for (const item of approvalState.allItems) Object.assign(item, rows.get(Number(item.id)));
    if (approvalState.currentView === "detail") {
      await loadDemandDetail(approvalState.currentId);
    } else if (approvalState.currentView === "pending") {
      const anchor = edits[0];
      const left = $(".demand-approval-table-wrap")?.scrollLeft || 0;
      const top = $(".demand-approval-table-wrap")?.scrollTop || 0;
      if (edits.some(edit => ["applicant_name", "demand_remark"].includes(edit.field))) await loadPendingApprovalItems();
      else applyDemandFilters();
      $(".demand-approval-table-wrap")?.scrollTo(left, top);
      const cell = document.querySelector(`[data-demand-item-row="${anchor.item_id}"] [data-demand-grid-field="${anchor.field}"]`);
      if (cell) {
        cell.focus({ preventScroll: true });
        window.TableTools?.selectCell(cell);
      }
    }
    if (edits.some(edit => edit.field === demandReviewField)) await loadSummary();
    $("#demandApprovalInfo").classList.remove("error");
    $("#demandApprovalInfo").textContent = `已保存 ${result.changed} 个单元格`;
    return result.changed;
  } finally {
    approvalState.gridSaving = false;
  }
}

function editDemandGridCell(cell) {
  if (approvalState.gridSaving || cell.querySelector("input, textarea, select")) return;
  const original = demandGridEdit(cell, "");
  if (original.field === demandReviewField) {
    const editor = document.createElement("select");
    editor.className = "demand-draft-input";
    editor.setAttribute("aria-label", "采购进展");
    editor.add(new Option("恢复自动", ""));
    for (const value of demandReviewOptions) editor.add(new Option(value, value));
    editor.value = original.previous;
    const content = [...cell.childNodes];
    const close = () => { if (cell.contains(editor)) cell.replaceChildren(...content); };
    editor.addEventListener("change", () => {
      const value = editor.value;
      close();
      if (value !== original.previous) saveDemandGrid([{ ...original, value }]).catch(showError);
    });
    editor.addEventListener("blur", close, { once: true });
    editor.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      close();
      cell.focus({ preventScroll: true });
    });
    cell.replaceChildren(editor);
    editor.focus();
    return;
  }
  if (Object.hasOwn(demandClassificationOptions, original.field) || original.field === "is_proxy_purchase") {
    const row = demandGridRow(original.item_id);
    const editor = document.createElement("select");
    editor.className = "demand-draft-input";
    editor.setAttribute("aria-label", cell.getAttribute("aria-label"));
    editor.innerHTML = original.field === "is_proxy_purchase"
      ? ["否", "是"].map(value => `<option${value === (original.previous || "否") ? " selected" : ""}>${value}</option>`).join("")
      : demandClassificationOptionsHtml(original.field, original.previous, row[original.field + "_default"]);
    const close = () => cell.replaceChildren(row[original.field] || "");
    editor.addEventListener("change", () => {
      const value = editor.value;
      close();
      if (value !== original.previous) saveDemandGrid([{ ...original, value }]).catch(showError);
    }, { once: true });
    editor.addEventListener("blur", close, { once: true });
    editor.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      close();
      cell.focus({ preventScroll: true });
    });
    cell.replaceChildren(editor);
    editor.focus();
    return;
  }
  const isProject = original.field === "purpose";
  const previousText = cell.textContent;
  const editor = document.createElement(isProject ? "input" : "textarea");
  editor.className = isProject ? "demand-draft-input" : "demand-grid-editor";
  if (isProject) {
    editor.setAttribute("list", "demandDraftProjects");
    loadDemandDraftProjects().catch(showError);
  } else editor.rows = 1;
  editor.maxLength = 4000;
  editor.setAttribute("aria-label", cell.getAttribute("aria-label"));
  editor.value = isProject ? previousText : original.previous;
  cell.replaceChildren(editor);
  editor.focus();
  editor.select();
  let finished = false;
  const finish = (save) => {
    if (finished) return;
    finished = true;
    const value = editor.value;
    cell.textContent = previousText;
    if (save && value !== (isProject ? previousText : original.previous)) saveDemandGrid([{ ...original, value }]).catch(showError);
  };
  editor.addEventListener("blur", () => finish(true));
  editor.addEventListener("keydown", event => {
    if (event.isComposing || event.shiftKey || !["Enter", "Escape"].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    finish(event.key === "Enter");
    cell.focus({ preventScroll: true });
  });
  editor.cancelEdit = () => finish(false);
}

function parseDemandClipboard(text) {
  const rows = [];
  const tabular = text.includes("\t") || /^"(?:[^"]|"")*"(?=[\r\n]|$)/.test(text);
  let row = [], value = "", quoted = false, atStart = true, ended = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    ended = false;
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { value += '"'; i += 1; }
      else if (ch === '"') quoted = false;
      else value += ch;
    } else if (ch === '"' && atStart && tabular) {
      quoted = true;
      atStart = false;
    } else if (ch === "\t" || ch === "\r" || ch === "\n") {
      row.push(value);
      value = "";
      atStart = true;
      if (ch !== "\t") {
        if (ch === "\r" && text[i + 1] === "\n") i += 1;
        rows.push(row);
        row = [];
        ended = true;
      }
    } else {
      value += ch;
      atStart = false;
    }
  }
  if (quoted) throw new Error("粘贴内容的引号未闭合");
  if (!ended) rows.push([...row, value]);
  return rows;
}

function demandReviewPasteEdit(cell, raw) {
  if (cell?.dataset.demandGridField !== demandReviewField) throw new Error("粘贴范围包含只读进展，未保存");
  const text = raw.trim();
  const value = ["待核对", "恢复自动"].includes(text) ? "" : text === "待下单" ? "未下单" : text;
  if (value && !demandReviewOptions.includes(value)) throw new Error(`采购进展「${text}」无效，未保存`);
  return demandGridEdit(cell, value);
}

function pasteDemandGrid(event) {
  const cell = window.TableTools?.pasteCell(event) || event.target.closest("td");
  const reviewColumn = cell?.dataset.procurementColumn === "status" && cell.parentElement.dataset.demandItemRow;
  if (!reviewColumn && !cell?.hasAttribute("data-demand-grid-field")) return;
  const text = event.clipboardData?.getData("text/plain");
  if (!text) return;
  const editor = cell.querySelector("input, textarea");
  if (editor && !/[\r\n\t]/.test(text)) return;
  event.preventDefault();
  try {
    if (text.length > 2000000) throw new Error("粘贴内容过长");
    const source = parseDemandClipboard(text);
    const next = window.TableTools?.expandPaste?.(event, source) ?? source;
    const rows = Array.from(cell.closest("tbody").rows)
      .filter(row => !row.hidden && !row.hasAttribute("data-table-group-row"));
    const start = rows.indexOf(cell.parentElement);
    const edits = next.flatMap((values, offset) => values.map((value, index) => {
      const target = rows[start + offset]?.cells[cell.cellIndex + index];
      if (next !== source && reviewColumn && source.length === 1 && source[0].length === 1 &&
          target?.dataset.procurementColumn !== "status") throw new Error("批量填充进展时请只选择进展列");
      if (target?.dataset.procurementColumn === "status") return demandReviewPasteEdit(target, value);
      if (!target?.hasAttribute("data-demand-grid-field")) throw new Error("粘贴范围超出当前页或包含不可编辑的单元格");
      return demandGridEdit(target, value);
    }));
    editor?.cancelEdit();
    saveDemandGrid(edits).catch(showError);
  } catch (error) { showError(error); }
}

async function saveDemandOverdue(control, change, message) {
  const id = Number(control.closest("[data-demand-item-row]").dataset.demandItemRow);
  const row = demandGridRow(id);
  const restoreCheckbox = () => {
    if (control.type === "checkbox") control.checked = Boolean(row?.overdue_manual);
  };
  if (!row || approvalState.gridSaving) {
    restoreCheckbox();
    throw new Error(row ? "正在保存，请稍后重试" : "明细已变化，请刷新后重试");
  }
  approvalState.gridSaving = true;
  control.disabled = true;
  try {
    const result = await api(`/api/demand-requests/${row.demand_id}/items/${id}/overdue`, {
      method: "PATCH", body: JSON.stringify(change),
    });
    Object.assign(row, result);
    const cached = approvalState.allItems.find(item => Number(item.id) === id);
    if (cached) Object.assign(cached, result);
    if (control.isConnected) {
      const left = $(".demand-approval-table-wrap")?.scrollLeft || 0;
      const top = $(".demand-approval-table-wrap")?.scrollTop || 0;
      if (approvalState.currentView === "detail" && approvalState.currentDetail) renderDemandDetail(approvalState.currentDetail);
      else applyDemandFilters();
      $(".demand-approval-table-wrap")?.scrollTo(left, top);
    }
    $("#demandApprovalInfo").classList.remove("error");
    $("#demandApprovalInfo").textContent = message;
  } catch (error) {
    restoreCheckbox();
    throw error;
  } finally {
    control.disabled = false;
    approvalState.gridSaving = false;
  }
}

function editDemandRemark(cell) {
  if (cell.querySelector("input")) return;
  const overdue = cell.hasAttribute("data-demand-edit-overdue-reason");
  const id = Number(cell.closest("[data-demand-item-row]").dataset.demandItemRow);
  const row = (approvalState.currentDetail?.items || approvalState.allItems).find(item => Number(item.id) === id);
  if (!row) return;
  const previous = (overdue ? row.overdue_reason : row.remark) ?? "";
  const previousDisplay = cell.textContent;
  const editor = document.createElement("input");
  editor.className = "demand-remark-editor";
  editor.setAttribute("aria-label", overdue ? "逾期原因" : "备注");
  editor.maxLength = 4000;
  editor.value = previous;
  cell.replaceChildren(editor);
  editor.focus();
  let finished = false;
  const repaint = () => {
    if (approvalState.currentView === "detail" && approvalState.currentDetail) renderDemandDetail(approvalState.currentDetail);
    else applyDemandFilters();
  };
  async function finish(save) {
    if (finished) return;
    finished = true;
    const remark = editor.value;
    if (!save || remark.trim() === previous) {
      cell.textContent = previousDisplay;
      return;
    }
    editor.disabled = true;
    try {
      if (overdue) {
        await saveDemandOverdue(editor, { reason: remark, previous }, "逾期原因已保存");
        return;
      }
      const result = await api(`/api/demand-requests/${row.demand_id}/items/${id}/remark`, {
        method: "PATCH", body: JSON.stringify({ remark, previous }),
      });
      row.remark = result.remark;
      const cached = approvalState.allItems.find(item => Number(item.id) === id);
      if (cached) cached.remark = result.remark;
      if (cell.isConnected) repaint();
      $("#demandApprovalInfo").classList.remove("error");
      $("#demandApprovalInfo").textContent = "备注已保存";
    } catch (error) {
      cell.textContent = previousDisplay;
      showError(error);
    }
  }
  editor.addEventListener("blur", () => finish(true));
  editor.addEventListener("keydown", event => {
    if (event.isComposing || !["Enter", "Escape"].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    finish(event.key === "Enter");
  });
}

function showError(error) {
  $("#demandApprovalInfo").textContent = `操作失败：${error.message}`;
  $("#demandApprovalInfo").classList.add("error");
}

async function refreshAll() {
  approvalState.currentView = "pending";
  $("#demandApprovalInfo").classList.remove("error");
  $("#demandApprovalInfo").textContent = "正在刷新需求数据...";
  await loadSummary();
  await loadRequests();
  $("#demandApprovalInfo").textContent = `已刷新，共 ${approvalState.requests.length} 张符合条件的需求单`;
}

function canRefreshProcurementTable() {
  return !approvalState.gridSaving && !demandDraftState.saving && !approvalState.procurementDragging &&
    !document.hidden && !document.querySelector("dialog[open], .table-filter-menu") &&
    !document.activeElement?.matches("#demandDetail input:not([type=checkbox]), #demandDetail textarea, #demandDetail select");
}

async function pollProcurementProgress() {
  if (document.hidden) return;
  const status = await api("/api/demand-requests/procurement-handoff/progress");
  const note = $("#demandProcurementSync");
  const syncedAt = status.last_success?.slice(11, 19);
  const message = status.status === "ok" ? `采购同步：${syncedAt} · 匹配 ${status.matched}/${status.eligible} 条`
    : status.status === "error" ? `采购同步失败${syncedAt ? ` · 上次成功 ${syncedAt}` : ""} · ${status.error}`
    : status.status === "unconfigured" ? "采购同步：待配置只读接口" : "";
  note.hidden = !message;
  if (note.textContent !== message) note.textContent = message;
  if (!canRefreshProcurementTable()) return;
  if (!(status.revision > approvalState.procurementRevision)) {
    if (approvalState.overdueDay !== null && approvalState.overdueDay !== demandToday()) {
      if (approvalState.currentView === "detail" && approvalState.currentDetail) renderDemandDetail(approvalState.currentDetail);
      else applyDemandFilters();
    }
    return;
  }
  const { currentId, currentView, scope } = approvalState;
  const search = $("#demandApprovalSearch").value.trim();
  const detail = currentView === "detail" && currentId;
  const params = new URLSearchParams({ limit: "10000", all_items: "true" });
  if (search) params.set("query", search);
  const data = await api(detail ? `/api/demand-requests/${currentId}` : `/api/demand-requests/pending-items?${params}`);
  if (!canRefreshProcurementTable() || currentId !== approvalState.currentId ||
      currentView !== approvalState.currentView || scope !== approvalState.scope ||
      search !== $("#demandApprovalSearch").value.trim()) return;
  const wrap = $(".demand-approval-table-wrap");
  const left = wrap?.scrollLeft || 0;
  const top = wrap?.scrollTop || 0;
  if (detail) renderDemandDetail(data);
  else {
    approvalState.allItems = data.rows || [];
    applyDemandFilters();
  }
  $(".demand-approval-table-wrap")?.scrollTo(left, top);
  approvalState.procurementRevision = status.revision;
  await loadSummary();
}

document.addEventListener("DOMContentLoaded", () => {
  window.TableTools?.bindRowReorder($("#demandDetail"), {
    rows: "[data-demand-item-row]",
    handles: "[data-demand-item-drag]",
    canMove: () => !approvalState.gridSaving && !demandDraftState.saving,
    canDrop: (from, to) => approvalState.scope !== "share" || from.dataset.demandId === to.dataset.demandId,
    move: moveDemandSavedRow,
  });
  const linkedQuery = new URLSearchParams(window.location.search).get("query") || "";
  if (linkedQuery) $("#demandApprovalSearch").value = linkedQuery;
  bindEvents();
  const scheduleProgressPoll = () => window.setTimeout(async () => {
    try { await pollProcurementProgress(); } catch {}
    scheduleProgressPoll();
  }, 20000);
  $("#demandDetail").addEventListener("dragstart", () => { approvalState.procurementDragging = true; });
  document.addEventListener("dragend", () => { approvalState.procurementDragging = false; });
  refreshAll().catch(showError).finally(() => {
    pollProcurementProgress().catch(() => {}).finally(scheduleProgressPoll);
  });
});
