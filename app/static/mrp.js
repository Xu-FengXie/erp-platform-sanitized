const mrpState = { runs: [], current: null, boms: [], timer: null, page: 1, pageSize: 50 };
const $m = (selector) => document.querySelector(selector);

function mrpEscape(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);
}

async function mrpApi(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : {}, ...options,
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.detail || JSON.stringify(body));
  return body;
}

function showMrpResult(message, error = false) {
  const box = $m("#mrpDetailResult");
  box.textContent = message;
  box.classList.toggle("error", error);
}

function renderMrpSummary(summary) {
  const statuses = summary.status_counts || {};
  $m("#mrpSummary").innerHTML = [
    ["", summary.total || 0, "全部运算"], ["待复核", statuses["待复核"] || 0, "待复核"],
    ["已批准", statuses["已批准"] || 0, "已批准"], ["已生成请购单", statuses["已生成请购单"] || 0, "已生成请购"],
  ].map(([status, count, label]) => `<button class="summary-card clickable-summary" data-mrp-status="${status}"><strong>${count}</strong><span>${label}</span></button>`).join("") +
    `<div class="summary-card"><strong>${summary.shortage_count || 0}</strong><span>缺料明细</span></div><div class="summary-card"><strong>${summary.delay_count || 0}</strong><span>延期明细</span></div>`;
  $m("#mrpSummary").querySelectorAll("[data-mrp-status]").forEach((button) => button.addEventListener("click", () => {
    $m("#mrpRunStatus").value = button.dataset.mrpStatus;
    loadMrpRuns();
  }));
}

function renderMrpRuns() {
  $m("#mrpRunList").innerHTML = mrpState.runs.length ? mrpState.runs.map((run) => `
    <div class="mrp-run-item ${mrpState.current?.id === run.id ? "is-active" : ""}" data-mrp-run="${run.id}" role="button" tabindex="0">
      <span><strong>${mrpEscape(run.run_no)}</strong><span class="mrp-run-item-actions"><em class="mrp-status status-${mrpEscape(run.status)}">${mrpEscape(run.status)}</em><button type="button" class="mrp-delete-run-btn" data-delete-mrp="${run.id}" title="删除运算记录" aria-label="删除 ${mrpEscape(run.run_no)}">×</button></span></span>
      <b>${mrpEscape(run.product_name || run.product_code)}</b>
      <small>${mrpEscape(run.bom_code)} · 需求 ${mrpEscape(run.demand_quantity)} · 净需求 ${mrpEscape(run.net_requirement_total)}</small>
      <small>${mrpEscape(run.project_name || "未填写项目")} · ${mrpEscape(run.created_at)}</small>
    </div>
  `).join("") : `<div class="result-box">暂无MRP运算记录</div>`;
  $m("#mrpRunList").querySelectorAll("[data-mrp-run]").forEach((item) => {
    item.addEventListener("click", () => loadMrpDetail(Number(item.dataset.mrpRun)));
    item.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); loadMrpDetail(Number(item.dataset.mrpRun)); } });
  });
  $m("#mrpRunList").querySelectorAll("[data-delete-mrp]").forEach((button) => button.addEventListener("click", async (event) => {
    event.stopPropagation();
    const run = mrpState.runs.find((row) => row.id === Number(button.dataset.deleteMrp));
    if (!run || !window.confirm(`确认删除 MRP 运算记录 ${run.run_no}？\n该记录的净需求明细和异常记录也会删除。`)) return;
    try {
      await mrpApi(`/api/mrp/runs/${run.id}`, { method: "DELETE" });
      if (mrpState.current?.id === run.id) { mrpState.current = null; $m("#mrpDetailTable").innerHTML = `<div class="result-box">请选择左侧运算记录查看</div>`; }
      await loadMrpRuns();
    } catch (error) { showMrpResult(error.message, true); }
  }));
}

async function loadMrpRuns(selectId = null) {
  const params = new URLSearchParams({ query: $m("#mrpRunQuery").value.trim(), status: $m("#mrpRunStatus").value, page: String(mrpState.page), page_size: String(mrpState.pageSize) });
  const data = await mrpApi(`/api/mrp/runs?${params}`);
  mrpState.runs = data.rows || [];
  renderMrpSummary(data.summary || {});
  renderMrpRuns();
  renderPager("#mrpRunPager", data, (page) => { mrpState.page = page; loadMrpRuns(); });
  const target = selectId || mrpState.current?.id;
  if (target && mrpState.runs.some((row) => row.id === target)) await loadMrpDetail(target);
}

function renderMrpDetail(run) {
  mrpState.current = run;
  renderMrpRuns();
  $m("#mrpDetailTitle").textContent = `${run.run_no} 净需求清单`;
  $m("#mrpDetailHint").textContent = `${run.product_code} ${run.product_name} ${run.product_spec}`.trim();
  $m("#mrpPolicyText").textContent = run.calculation_policy;
  $m("#mrpRunMeta").innerHTML = `
    <div><span>BOM</span><strong>${mrpEscape(run.bom_code)}</strong></div><div><span>成品需求</span><strong>${mrpEscape(run.demand_quantity)}</strong></div>
    <div><span>末级物料</span><strong>${mrpEscape(run.line_count)}</strong></div><div><span>需请购物料</span><strong>${mrpEscape(run.shortage_line_count)}</strong></div>
    <div><span>净需求合计</span><strong>${mrpEscape(run.net_requirement_total)}</strong></div><div><span>状态</span><strong>${mrpEscape(run.status)}</strong></div>
  `;
  $m("#approveMrpBtn").disabled = run.status !== "待复核";
  $m("#createMrpPurchaseBtn").disabled = run.status !== "已批准";
  $m("#createMrpPurchaseBtn").textContent = run.purchase_requisition_no ? `已生成 ${run.purchase_requisition_no}` : "生成物料请购单";
  showMrpResult(run.issue_summary ? `BOM异常：${run.issue_summary}` : `共 ${run.items.length} 项末级物料；黄色行为主数据缺失`, Boolean(run.issue_summary));
  $m("#mrpDetailTable").innerHTML = `
    <table class="admin-table mrp-detail-table" data-table-key="mrp-detail-v2" data-min-column-widths="54,145,170,190,62,78,78,72,72,84,78,70,78,86,90,72,72,72,210,78">
      <thead><tr><th>序号</th><th>物料代码</th><th>名称</th><th>规格型号</th><th>单位</th><th>BOM单耗</th><th>毛需求</th><th>库存</th><th>已分配</th><th>可用库存</th><th>已请购</th><th>在途</th><th>待入库</th><th>有效在途</th><th>系统净需求</th><th>缺料</th><th>延期天数</th><th>结果</th><th>计划请购量 / 调整原因</th><th>操作</th></tr></thead>
      <tbody>${run.items.map((item) => `
        <tr class="${item.master_match_status === "已匹配" ? "" : "mrp-master-missing"}">
          <td>${item.line_no}</td><td><strong>${mrpEscape(item.material_code)}</strong></td><td>${mrpEscape(item.material_name || "主数据缺失")}</td><td>${mrpEscape(item.spec)}</td><td>${mrpEscape(item.unit)}</td>
          <td>${mrpEscape(item.bom_unit_quantity)}</td><td class="mrp-number-important">${mrpEscape(item.gross_requirement_qty)}</td><td>${mrpEscape(item.stock_qty)}</td><td>${mrpEscape(item.allocated_qty)}</td>
          <td>${mrpEscape(item.available_stock_qty)}</td><td>${mrpEscape(item.requested_qty)}</td><td>${mrpEscape(item.in_transit_qty)}</td><td>${mrpEscape(item.pending_inbound_qty)}</td><td>${mrpEscape(item.effective_pipeline_qty)}</td>
          <td class="mrp-number-important">${mrpEscape(item.system_net_requirement_qty)}</td><td>${mrpEscape(item.shortage_qty)}</td><td>${mrpEscape(item.delay_days)}</td><td><span class="mrp-result-status">${mrpEscape(item.result_status)}</span></td>
          <td><div class="mrp-adjust-fields"><input data-mrp-qty="${item.id}" type="number" min="0" step="any" value="${mrpEscape(item.planned_purchase_qty)}" ${run.status !== "待复核" ? "disabled" : ""}><input data-mrp-note="${item.id}" value="${mrpEscape(item.adjustment_note)}" placeholder="改量时必填原因" ${run.status !== "待复核" ? "disabled" : ""}></div></td>
          <td>${run.status === "待复核" ? `<button class="icon-btn" data-save-mrp-item="${item.id}" type="button">保存</button>` : mrpEscape(item.master_match_status)}</td>
        </tr>`).join("")}</tbody>
    </table>`;
  window.enhanceDataTables?.($m("#mrpDetailTable"));
  $m("#mrpDetailTable").querySelectorAll("[data-save-mrp-item]").forEach((button) => button.addEventListener("click", () => saveMrpItem(Number(button.dataset.saveMrpItem))));
}

async function loadMrpDetail(id) {
  const run = await mrpApi(`/api/mrp/runs/${id}`);
  renderMrpDetail(run);
}

function renderPager(selector, data, onPage) {
  const node = $m(selector);
  if (!node) return;
  const pages = Number(data.pages || 0);
  if (pages <= 1) { node.innerHTML = data.total ? `共 ${data.total} 条` : ""; return; }
  node.innerHTML = `<button type="button" ${data.page <= 1 ? "disabled" : ""} data-page="${data.page - 1}">上一页</button><span>第 ${data.page} / ${pages} 页，共 ${data.total} 条</span><button type="button" ${data.page >= pages ? "disabled" : ""} data-page="${data.page + 1}">下一页</button>`;
  node.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => onPage(Number(button.dataset.page))));
}

async function saveMrpItem(id) {
  const qty = $m(`[data-mrp-qty="${id}"]`).value;
  const note = $m(`[data-mrp-note="${id}"]`).value;
  try {
    await mrpApi(`/api/mrp/items/${id}`, { method: "PUT", body: JSON.stringify({ planned_purchase_qty: qty, adjustment_note: note }) });
    await loadMrpRuns(mrpState.current.id);
    showMrpResult("该物料计划请购量已保存");
  } catch (error) { showMrpResult(error.message, true); }
}

async function loadMrpBoms() {
  const data = await mrpApi("/api/mrp/boms");
  mrpState.boms = data.rows || [];
  $m("#mrpBomOptions").innerHTML = mrpState.boms.map((row) => `<option value="${mrpEscape(row.structure_code)}">${mrpEscape(`${row.bom_code} ${row.product_name} ${row.product_spec}`)}</option>`).join("");
}

function addMrpDemandLine(values = {}) {
  const container = $m("#mrpDemandLines");
  if (!container) return;
  const row = document.createElement("div");
  row.className = "mrp-demand-line";
  row.innerHTML = `<input data-demand-bom placeholder="产品代码 / BOM代码" value="${mrpEscape(values.bom_code || "")}"><input data-demand-qty type="number" min="0.000001" step="any" placeholder="需求数量" value="${mrpEscape(values.demand_quantity || "1")}"><input data-demand-date type="date" value="${mrpEscape(values.required_date || "")}"><input data-demand-project placeholder="项目" value="${mrpEscape(values.project_name || "")}"><button type="button" class="icon-btn" data-remove-demand>删除</button>`;
  row.querySelector("[data-remove-demand]").addEventListener("click", () => row.remove());
  container.appendChild(row);
}

$m("#mrpMultiMode")?.addEventListener("change", (event) => {
  const panel = $m("#mrpMultiDemandPanel");
  if (!panel) return;
  panel.hidden = !event.target.checked;
  const singleBom = $m("#mrpBomCode");
  const singleQty = document.querySelector('#mrpCreateForm input[name="demand_quantity"]');
  [singleBom, singleQty].forEach((field) => {
    if (!field) return;
    field.required = !event.target.checked;
    field.disabled = event.target.checked;
  });
  if (event.target.checked && !$m("#mrpDemandLines").children.length) { addMrpDemandLine(); addMrpDemandLine(); }
});
$m("#addMrpDemandLineBtn")?.addEventListener("click", () => addMrpDemandLine());

$m("#mrpCreateForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const payload = Object.fromEntries(form.entries());
  if ($m("#mrpMultiMode")?.checked) {
    payload.demands = Array.from(document.querySelectorAll(".mrp-demand-line")).map((row) => ({
      bom_code: row.querySelector("[data-demand-bom]")?.value.trim() || "",
      demand_quantity: row.querySelector("[data-demand-qty]")?.value.trim() || "",
      required_date: row.querySelector("[data-demand-date]")?.value || "",
      project_name: row.querySelector("[data-demand-project]")?.value.trim() || "",
    }));
  }
  $m("#mrpCreateResult").textContent = "正在展开BOM并计算物料需求...";
  try {
    const run = await mrpApi("/api/mrp/runs", { method: "POST", body: JSON.stringify(payload) });
    $m("#mrpCreateResult").textContent = `运算完成：${run.run_no}，末级物料 ${run.line_count} 项，需请购 ${run.shortage_line_count} 项`;
    await loadMrpRuns(run.id);
  } catch (error) { $m("#mrpCreateResult").textContent = error.message; $m("#mrpCreateResult").classList.add("error"); }
});

$m("#approveMrpBtn").addEventListener("click", async () => {
  if (!mrpState.current || !confirm(`确认批准 ${mrpState.current.run_no} 的净需求清单？批准后不可改量。`)) return;
  try { await mrpApi(`/api/mrp/runs/${mrpState.current.id}/approve`, { method: "POST", body: JSON.stringify({ operator: "PMC" }) }); await loadMrpRuns(mrpState.current.id); }
  catch (error) { showMrpResult(error.message, true); }
});

$m("#createMrpPurchaseBtn").addEventListener("click", async () => {
  if (!mrpState.current) return;
  try {
    const result = await mrpApi(`/api/mrp/runs/${mrpState.current.id}/purchase-requisition`, { method: "POST", body: JSON.stringify({ operator: "PMC" }) });
    await loadMrpRuns(mrpState.current.id);
    showMrpResult(`已生成物料请购单 ${result.request_no}`);
  } catch (error) { showMrpResult(error.message, true); }
});

$m("#refreshMrpBtn").addEventListener("click", async () => { await Promise.all([loadMrpBoms(), loadMrpRuns()]); });
$m("#mrpRunStatus").addEventListener("change", () => loadMrpRuns());
$m("#mrpRunQuery").addEventListener("input", () => { clearTimeout(mrpState.timer); mrpState.timer = setTimeout(loadMrpRuns, 250); });

Promise.all([loadMrpBoms(), loadMrpRuns()]).catch((error) => showMrpResult(error.message, true));
