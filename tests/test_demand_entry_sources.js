const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

function workspace() {
  const nodes = new Map();
  const context = vm.createContext({
    document: { addEventListener() {}, querySelector(selector) {
      if (!nodes.has(selector)) nodes.set(selector, { value: "" });
      return nodes.get(selector);
    } },
    setTimeout() {},
    clearTimeout() {},
  });
  context.window = context;
  for (const file of ["material_requisition", "material_translation", "demand_approval", "demand_grid_drafts"]) {
    vm.runInContext(fs.readFileSync(`app/static/${file}.js`, "utf8"), context);
  }
  return code => JSON.parse(JSON.stringify(vm.runInContext(code, context)));
}

test("pending status and its single metric cover both procurement entry sources", () => {
  const run = workspace();
  const result = run(`
    renderMetrics({ pending_count: 3, waiting_purchase_count: 9 });
    approvalState.allItems = [
      { id: 1, entry_source: "share", grid_pending: true, pr_no: "PR-1" },
      { id: 2, entry_source: "manual", grid_pending: true },
      { id: 3, entry_source: "share", grid_pending: true, is_new_material: "是" },
      { id: 4, entry_source: "manual", grid_pending: false, procurement_progress: "未下单" },
    ];
    setDemandGridScope("all");
    $("#demandApprovalStatus").value = "待提单";
    const pending = filteredDemandRows().map(row => [row.id, demandProgress(row)]);
    $("#demandApprovalStatus").value = "待新增物料编码";
    ({ pending, waitingCode: filteredDemandRows().map(row => row.id), metrics: $("#demandApprovalMetrics").innerHTML });
  `);
  assert.deepEqual(result.pending, [[1, "待提单"], [2, "待提单"], [3, "待提单"]]);
  assert.deepEqual(result.waitingCode, [3]);
  assert.match(result.metrics, /<strong>3<\/strong><span>待提单<\/span>/);
  assert.doesNotMatch(result.metrics, /待交接明细/);
});

test("grid actions share the existing top toolbar", () => {
  const page = fs.readFileSync("app/static/demand_approval.html", "utf8");
  const script = fs.readFileSync("app/static/demand_approval.js", "utf8");
  assert.match(page, /class="demand-approval-toolbar">[\s\S]*?id="demandGridActions"[^>]*><\/div>\s*<\/section>/);
  assert.match(script, /\$\("#demandGridActions"\)\.innerHTML/);
  assert.match(script, /\$\("#demandGridActions"\)\.addEventListener\("click"/);
});

test("demand views use the requested defaults, including requester and spec", () => {
  const run = workspace();
  const result = run(`
    const headers = () => workbenchColumns().map(column => column[1]);
    const defaults = ["editable", "share", "all"].map(scope => {
      setDemandGridScope(scope);
      return headers();
    });
    const values = demandCellValues({requested_qty: "2", material_condition: {
      requested_qty: "13", in_transit_qty: "7", pending_inbound_qty: "4", stock_qty: "0",
    }});
    ({defaults, quantities: [values.qty, values.supplyRequested, values.supplyInTransit, values.supplyPending, values.supplyStock]});
  `);
  const expected = [
    "序号", "进展", "需求人", "物料代码", "名称", "规格型号", "描述", "Product name", "Product description", "品牌", "Brand", "单位",
    "数量", "期望时间", "项目", "备注", "OA流程号", "PR单号", "定制", "代购", "需求类型", "交期",
    "交付预警", "PO单号", "合同编号", "供应商", "请购", "在途", "待入库", "库存",
  ];
  assert.deepEqual(result.defaults, [expected, expected, expected]);
  assert.deepEqual(result.quantities, ["2", "13", "7", "4", "0"]);
});

test("overdue reasons use line-level dates, seven full days, delivery and manual flags", () => {
  const run = workspace();
  const cases = run(`
    const reasons = (row) => demandOverdueReasons(row, Date.UTC(2026, 11, 3) / 86400000);
    const base = {status: "采购跟踪", procurement_progress: "未下单", requested_qty: "2", received_qty: "0"};
    [
      reasons({...base, procurement_agreed_date: "2026/12/2", required_date: "2026-12-01", demand_submitted_date: "2026-11-25", overdue_manual: true}),
      reasons({...base, required_date: "2026-12-03", procurement_agreed_date: "2026-12-03", demand_submitted_date: "2026-11-26"}),
      reasons({...base, demand_submitted_date: "2026-11-25"}),
      reasons({...base, status: "待提单", procurement_progress: "", demand_submitted_date: "2026-11-25"}),
      reasons({...base, demand_submitted_date: "2026-11-25", procurement_contract: "CT001"}),
      reasons({...base, demand_submitted_date: "2026-11-25", procurement_progress: "待核对"}),
      reasons({...base, required_date: "2026-12-02", required_date_override: "", demand_required_date: "2026-12-01"}),
      reasons({...base, procurement_progress: "已到货", overdue_manual: true, required_date: "2026-12-02"}),
      reasons({...base, demand_status: "已取消", overdue_manual: true, required_date: "2026-12-02"}),
      reasons({...base, received_qty: "2", required_date: "2026-12-02"}),
      reasons({...base, received_qty: "1", required_date: "2026-12-02"}),
      reasons({...base, required_date: "2026-11-31"}),
      reasons({...base, remark: "逾期"}),
      reasons({...base, required_date: "2026-12-02", remark: "逾期", overdue_dismissed: true}),
    ];
  `);
  assert.deepEqual(cases, [
    ["超过采购交期", "申请超过7天未下单", "超过期望时间", "手动标记"],
    [], ["申请超过7天未下单"], ["申请超过7天未下单"], [], [], [], [], [], [],
    ["超过期望时间"], [], ["备注标记"], [],
  ]);
});

test("overdue view includes only overdue lines from the full loaded result", () => {
  const run = workspace();
  assert.deepEqual(run(`
    approvalState.allItems = Array.from({length: 205}, (_, i) => ({
      id: i + 1, status: "采购跟踪", grid_pending: false, entry_source: "share",
      overdue_manual: i === 204,
    }));
    setDemandGridScope("overdue");
    filteredDemandRows().map(row => row.id);
  `), [205]);
});

test("manual rows stay flat, share rows keep original groups across filtering and sorting", () => {
  const run = workspace();
  const result = run(`
    approvalState.allItems = [
      { id: 1, demand_id: 10, entry_source: "share", grid_pending: true },
      { id: 2, demand_id: 20, entry_source: "manual", grid_pending: true },
      { id: 3, demand_id: 11, entry_source: "share", grid_pending: true },
      { id: 4, demand_id: 10, entry_source: "share", grid_pending: true },
      { id: 5, demand_id: 21, entry_source: "manual", grid_pending: false },
    ];
    const ids = () => filteredDemandRows().map(row => row.id);
    const initial = ids();
    setDemandGridScope("share");
    const share = ids();
    setDemandGridScope("all");
    ({ initial, share, all: ids() });
  `);
  assert.deepEqual(result, { initial: [2], share: [1, 4, 3], all: [1, 2, 3, 4, 5] });
});

test("blank slots are available immediately and replenished without clearing existing input", () => {
  const run = workspace();
  const result = run(`
    ensureDemandDraftSlots();
    const initial = activeDemandDrafts().length;
    const [first, second] = activeDemandDrafts();
    first.values.remark = "keep";
    removeDemandDraftRows([second.id]);
    ensureDemandDraftSlots();
    ({
      initial,
      blank: activeDemandDrafts().filter(row => !hasDemandDraftValues(row)).length,
      filled: activeDemandDrafts().filter(hasDemandDraftValues).map(row => row.values.remark),
    });
  `);
  assert.deepEqual(result, { initial: 10, blank: 10, filled: ["keep"] });
});
