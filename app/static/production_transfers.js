(() => {
  "use strict";
  const state = { data: null, request: null, sequence: 0, tab: "transfers", busy: false, dirty: false, timer: null };
  const el = (id) => document.getElementById(id);
  const esc = productionEscape;
  const dialog = el("productionTransferDialog");

  function setBusy(busy) {
    state.busy = busy;
    el("recalculateProductionTransfersBtn").disabled = busy;
    el("applyProductionTransferPrioritiesBtn").disabled = busy;
    el("exportProductionTransfersBtn").disabled = busy || state.dirty || !state.data?.can_export;
    el("exportProductionTransfersBtn").title = busy ? "正在计算调仓数量"
      : state.dirty ? "分配设置已修改，等待重新计算"
      : state.data?.summary.priority_conflicts ? "请先确认库存争用工单的优先级"
      : state.data?.blocking[0] || (state.data?.can_export ? "导出当前筛选的调仓申请" : "当前没有可导出的调仓明细");
    dialog.querySelectorAll(".production-transfer-settings input, .production-transfer-settings select").forEach((input) => { input.disabled = busy; });
  }

  function cancelScheduledCalculation() {
    clearTimeout(state.timer);
    state.timer = null;
  }

  function priorityProblem(request) {
    const orders = new Set(state.data.conflicts.flatMap((row) => row.work_order_nos));
    const missing = [...orders].filter((order) => !request.priorities[order]);
    if (missing.length) return `待填写 ${missing.length} 张库存争用工单的优先级。`;
    const tied = state.data.conflicts.filter((row) => {
      const ranks = row.work_order_nos.map((order) => request.priorities[order]);
      return new Set(ranks).size !== ranks.length;
    });
    return tied.length ? `优先级重复：${tied.map((row) => row.material_code).join("、")}，请调整争用同项物料的工单顺序。` : "";
  }

  function dirty() {
    if (state.busy || !state.data || !dialog.open) return;
    cancelScheduledCalculation();
    state.dirty = true;
    setBusy(false);
    el("productionTransferNotice").className = "production-transfer-notice";
    try {
      const request = readSettings(false);
      const problem = priorityProblem(request);
      if (problem) {
        el("productionTransferNotice").textContent = problem;
        el("productionTransferNotice").className = "production-transfer-notice is-warning";
        return;
      }
      el("productionTransferNotice").textContent = "分配设置已就绪，正在重新计算…";
      // Wait for a pause in editing; incomplete or tied ranks never allocate stock.
      state.timer = setTimeout(() => {
        if (dialog.open && !state.busy) calculate(request);
      }, 600);
    } catch (error) {
      el("productionTransferNotice").textContent = error.message;
      el("productionTransferNotice").className = "production-transfer-notice is-warning";
    }
  }

  function readSettings(reportValidity = true) {
    const priorities = {};
    for (const input of dialog.querySelectorAll("[data-transfer-priority]")) {
      if (!(reportValidity ? input.reportValidity() : input.checkValidity())) throw new Error("优先级须为 1 至 100000 的整数。");
      if (input.value) priorities[input.dataset.transferPriority] = Number(input.value);
    }
    const targets = {};
    dialog.querySelectorAll("[data-transfer-target]").forEach((input) => {
      if (input.value) targets[input.dataset.transferTarget] = input.value;
    });
    return { order_ids: state.request?.order_ids || [], priorities, targets };
  }

  async function calculate(request) {
    cancelScheduledCalculation();
    const focusedPriority = document.activeElement?.dataset.transferPriority;
    const focusedTarget = document.activeElement?.dataset.transferTarget;
    const sequence = ++state.sequence;
    setBusy(true);
    el("productionTransferNotice").textContent = "正在核对全部工单需求与项目仓库存…";
    el("productionTransferNotice").className = "production-transfer-notice";
    try {
      const { body } = await productionApi("/api/production-transfers/preview", { method: "POST", body: JSON.stringify(request) });
      if (sequence !== state.sequence || !dialog.open) return;
      state.data = body;
      state.request = request;
      state.dirty = false;
      renderSettings();
      renderNotice();
      renderTable();
    } catch (error) {
      if (sequence !== state.sequence) return;
      state.dirty = true;
      el("productionTransferNotice").textContent = error.message || String(error);
      el("productionTransferNotice").className = "production-transfer-notice is-warning";
    } finally {
      if (sequence === state.sequence) {
        setBusy(false);
        if (dialog.open) {
          const input = Array.from(dialog.querySelectorAll("[data-transfer-priority], [data-transfer-target]"))
            .find((node) => (focusedPriority !== undefined && node.dataset.transferPriority === focusedPriority)
              || (focusedTarget !== undefined && node.dataset.transferTarget === focusedTarget));
          input?.focus({ preventScroll: true });
        }
      }
    }
  }

  function renderNotice() {
    const data = state.data;
    const conflicts = data.conflicts.filter((row) => row.unresolved);
    const messages = [...data.blocking];
    if (conflicts.length) messages.unshift(`${conflicts.length} 项物料库存不足以满足多张工单，请在左侧指定优先级。`);
    if (!messages.length && !data.transfers.length) messages.push("暂无可调仓明细，可在“欠料核对”中查看本项目仓满足情况和仍缺数量。");
    if (!messages.length && data.transfers.length && data.warnings.length) messages.push("已重新计算，可导出调仓申请。");
    messages.push(...data.warnings);
    const notice = el("productionTransferNotice");
    notice.className = `production-transfer-notice${conflicts.length || data.blocking.length ? " is-warning" : ""}`;
    notice.replaceChildren();
    if (messages.length) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = messages[0] + (messages.length > 1 ? `（共 ${messages.length} 项提示）` : "");
      details.append(summary);
      for (const message of messages.slice(1)) {
        const p = document.createElement("p"); p.textContent = message; details.append(p);
      }
      notice.append(details);
    } else { notice.textContent = "分配已计算，可核对调仓申请后导出。"; }
    el("productionTransferContext").textContent = `${state.request.order_ids.length ? "选中" : "全部未结案"}工单 · ${data.summary.order_count} 张 · ${data.summary.material_count} 种可调仓物料`;
    el("productionTransferSummary").textContent = `调仓明细 ${data.summary.transfer_lines} 行 · 仍未满足 ${data.summary.unmet_lines} 行`;
  }

  function renderSettings() {
    const data = state.data;
    const competing = new Set(data.conflicts.flatMap((row) => row.work_order_nos));
    const conflicts = data.conflicts.filter((row) => row.unresolved);
    el("productionTransferConflictCount").textContent = conflicts.length ? `待确认 ${conflicts.length}` : "";
    el("productionTransferPriorityDetails").hidden = !data.conflicts.length;
    el("productionTransferPriorityDetails").open = data.conflicts.length > 0;
    const priorityRows = data.orders.filter((row) => competing.has(row.work_order_no));
    el("productionTransferPriorities").innerHTML = priorityRows.length ? priorityRows.map((row) => `
      <label class="production-transfer-order"><span><strong>${esc(row.work_order_no)}</strong><small>${esc(row.project_name)}${row.in_scope ? "" : "（其它工单）"}</small></span>
        <input type="number" min="1" max="100000" step="1" inputmode="numeric" data-transfer-priority="${esc(row.work_order_no)}" value="${row.priority || ""}" aria-label="${esc(row.work_order_no)} 优先级"></label>`).join("") : '<p class="muted-text">当前没有库存争用。</p>';
    if (data.conflicts.length) {
      const list = document.createElement("details");
      list.innerHTML = `<summary>争用物料 ${data.conflicts.length} 项</summary>${data.conflicts.map((row) => `<p title="${esc(row.work_order_nos.join("、"))}">${esc(row.material_code)}<br>库存 ${esc(row.stock_quantity)} / 未领 ${esc(row.demand_quantity)} ${esc(row.unit)}<br>${esc(row.work_order_nos.join("、"))}</p>`).join("")}`;
      el("productionTransferPriorities").append(list);
    }
    el("productionTransferTargets").innerHTML = data.projects.map((row) => `<label class="production-transfer-project"><span>${esc(row.project_name || "未填写项目")}</span>
      <select data-transfer-target="${esc(row.project_name)}" aria-label="${esc(row.project_name || "未填写项目")} 调入仓库"><option value="">请选择项目仓</option>${data.warehouses.map((warehouse) => `<option value="${esc(warehouse.value)}"${row.target === warehouse.value ? " selected" : ""}>${esc(warehouse.label)}</option>`).join("")}</select></label>`).join("");
    el("productionTransferTargetDetails").open = data.projects.some((row) => !row.target);
  }

  function renderTable() {
    if (!state.data) return;
    const moves = state.tab === "transfers";
    el("productionTransferMovesTab").setAttribute("aria-selected", String(moves));
    el("productionTransferDemandsTab").setAttribute("aria-selected", String(!moves));
    const columns = moves
      ? [["material_code", "物料代码", 172], ["material_name", "名称", 140], ["spec", "规格型号", 175], ["unit", "单位", 80],
         ["quantity", "调仓数量", 92], ["source_warehouse", "调出仓位", 150], ["target_warehouse", "调入仓位", 150], ["work_order_no", "工单", 180], ["source_location", "来源库位", 100]]
      : [["work_order_no", "工单", 140], ["project_name", "项目", 155], ["material_code", "物料代码", 172], ["material_name", "名称", 140], ["spec", "规格型号", 175], ["unit", "单位", 80],
         ["demand_quantity", "未领数量", 90], ["local_quantity", "项目仓可领", 100], ["transfer_quantity", "建议调入", 90], ["remaining_quantity", "仍缺数量", 90], ["target_warehouse", "项目仓", 150], ["status", "核对结果", 120]];
    const query = el("productionTransferQuery").value.trim().toLocaleLowerCase();
    const allRows = state.data[state.tab];
    const rows = allRows.filter((row) => !query || Object.values(row).join(" ").toLocaleLowerCase().includes(query));
    el("productionTransferTable").innerHTML = `<table class="admin-table production-issue-table" data-table-key="production-transfers-${state.tab}-v1" data-table-tools-disabled-columns="none" data-initial-column-widths="${columns.map(([, , width]) => width).join(",")}">
      <thead><tr>${columns.map(([, name]) => `<th>${name}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr data-transfer-index="${allRows.indexOf(row)}">${columns.map(([key]) => `<td class="${key === "remaining_quantity" && Number(row[key]) > 0 ? "issue-outstanding" : ""}" title="${esc(row[key])}">${esc(row[key])}</td>`).join("")}</tr>`).join("") || `<tr data-table-group-row><td colspan="${columns.length}">${moves ? "没有符合条件的调仓明细" : "没有符合条件的欠料明细"}</td></tr>`}</tbody></table>`;
    window.enhanceDataTables?.(el("productionTransferTable"));
  }

  function exportSelection() {
    const visible = Array.from(dialog.querySelectorAll("[data-transfer-index]"))
      .filter((row) => !row.hidden).map((row) => state.data[state.tab][Number(row.dataset.transferIndex)]);
    if (state.tab === "transfers") return Object.fromEntries(visible.map((row) => [row.key, row.work_order_nos]));
    const selection = {};
    for (const line of state.data.transfers) {
      const orders = line.work_order_nos.filter((order) => visible.some((row) => row.work_order_no === order
        && row.material_code === line.material_code && row.unit === line.unit && row.target_key === line.target_warehouse_code));
      if (orders.length) selection[line.key] = orders;
    }
    return selection;
  }

  el("productionTransfersBtn").addEventListener("click", () => {
    state.data = null; state.dirty = true; state.tab = "transfers";
    state.request = { order_ids: Array.from(productionState.selected), priorities: {}, targets: {} };
    el("productionTransferQuery").value = "";
    el("productionTransferPriorities").replaceChildren();
    el("productionTransferTargets").replaceChildren();
    el("productionTransferTable").replaceChildren();
    el("productionTransferSummary").textContent = "";
    dialog.showModal();
    calculate(state.request);
  });
  el("closeProductionTransfersBtn").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { cancelScheduledCalculation(); state.sequence++; state.busy = false; });
  dialog.querySelector(".production-transfer-settings").addEventListener("input", dirty);
  dialog.querySelector(".production-transfer-settings").addEventListener("change", dirty);
  el("productionTransferQuery").addEventListener("input", renderTable);
  el("productionTransferMovesTab").addEventListener("click", () => { state.tab = "transfers"; renderTable(); });
  el("productionTransferDemandsTab").addEventListener("click", () => { state.tab = "demands"; renderTable(); });
  function calculateSettings() {
    cancelScheduledCalculation();
    try {
      const request = readSettings();
      const problem = priorityProblem(request);
      if (problem) throw new Error(problem);
      calculate(request);
    } catch (error) {
      el("productionTransferNotice").textContent = error.message;
      el("productionTransferNotice").className = "production-transfer-notice is-warning";
    }
  }
  el("recalculateProductionTransfersBtn").addEventListener("click", calculateSettings);
  el("applyProductionTransferPrioritiesBtn").addEventListener("click", calculateSettings);
  el("exportProductionTransfersBtn").addEventListener("click", async () => {
    if (state.busy || state.dirty || !state.data?.can_export) return;
    const selection = exportSelection();
    if (!Object.keys(selection).length) {
      el("productionTransferNotice").textContent = "当前筛选结果没有可导出的调仓明细。";
      return;
    }
    setBusy(true);
    try {
      const { body, response } = await productionApi("/api/production-transfers/export", { method: "POST", body: JSON.stringify({ ...state.request, snapshot: state.data.snapshot, export_selection: selection }) });
      const url = URL.createObjectURL(body);
      const link = document.createElement("a"); link.href = url;
      link.download = filenameFromDisposition(response, "调仓申请.xlsx"); link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      state.dirty = true;
      el("productionTransferNotice").textContent = error.message || String(error);
      el("productionTransferNotice").className = "production-transfer-notice is-warning";
    } finally { setBusy(false); }
  });
})();
