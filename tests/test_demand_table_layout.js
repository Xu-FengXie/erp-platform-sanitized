const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

test("direct demand tables match procurement columns and export without approval", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const calls = [];
  const errors = [];
  const writes = [];
  const oaRequests = [];
  const reviewEdits = [];
  const overdueEdits = [];
  let procurement = null;
  let requisitionPr = "";
  let otherReviewRows = [];
  const condition = { requested_qty: "7", in_transit_qty: "2", pending_inbound_qty: "1", stock_qty: "0" };
  const item = { id: 1, demand_id: 1, flow_no: "MR-TEST", applicant_name: "测试", material_code: "1.TEST.001", material_name: "Test material", spec: "ABC", unit: "个", requested_qty: "3", status: "待提单", brand: "Test brand", oa_no: "OA1", entry_source: "share", grid_pending: true, material_condition: condition };
  const demand = { id: 1, flow_no: "MR-TEST", status: "待提单", applicant_name: "测试", line_count: 1, entry_source: "share" };
  page.on("pageerror", error => errors.push(error.message));
  await page.route("https://demand-layout.test/**", async route => {
    const url = new URL(route.request().url());
    const key = url.pathname;
    if (key === "/material-requisition" || key.startsWith("/static/")) {
      const file = key === "/material-requisition" ? "demand_approval.html" : path.basename(key);
      return route.fulfill({ body: await fs.readFile(path.join(__dirname, "../app/static", file)), contentType: file.endsWith(".css") ? "text/css" : file.endsWith(".js") ? "text/javascript" : "text/html" });
    }
    calls.push(key);
    if (key.endsWith("/procurement-handoff/progress")) {
      return route.fulfill({ json: procurement ? { status: "ok", revision: 1, matched: 1, eligible: 1,
        last_success: "2026-12-03T10:00:00+08:00" } : { status: "unconfigured", revision: 0 } });
    }
    if (key === "/api/materials/lookup") {
      assert.equal(route.request().postDataJSON().include_condition, true);
      return route.fulfill({ json: { items: [{ code: item.material_code, name: item.material_name, spec: item.spec, material_condition: condition }] } });
    }
    if (key.endsWith("/kingdee-purchase-export")) { writes.push(route.request().postDataJSON()); return route.fulfill({ json: { count: 1, document_no: "TEST-PR", file_path: "TEST.xls" } }); }
    if (key.endsWith("/kingdee-purchase-import/execute")) {
      requisitionPr = "PR-DEMO-0101";
      return route.fulfill({ json: { status: "completed", pr_no: requisitionPr, item_count: 1 } });
    }
    if (key === "/api/demand-requests/oa-draft/launch") {
      oaRequests.push(route.request().postDataJSON());
      return route.fulfill({ json: { count: 1, trace: "MR-TEST-L001", filled: 17, manual: [] } });
    }
    if (/^\/api\/demand-requests\/1\/items\/[12]\/overdue$/.test(key) && route.request().method() === "PATCH") {
      const id = Number(key.split("/").at(-2));
      const change = route.request().postDataJSON();
      const row = id === 1 ? procurement : otherReviewRows.find(row => row.id === id);
      overdueEdits.push({ id, ...change });
      const fields = {
        overdue_manual: change.marked ?? (change.dismissed ? false : Boolean(row.overdue_manual)),
        overdue_dismissed: change.dismissed ?? (change.marked ? false : Boolean(row.overdue_dismissed)),
        overdue_reason: change.reason ?? row.overdue_reason ?? "",
      };
      Object.assign(row, fields);
      return route.fulfill({ json: fields });
    }
    if (key === "/api/demand-requests/grid" && route.request().method() === "PATCH") {
      const edits = route.request().postDataJSON().edits;
      reviewEdits.push(...edits);
      const rows = edits.map(edit => {
        const target = edit.item_id === 1 ? procurement : otherReviewRows.find(row => row.id === edit.item_id);
        target.procurement_progress_override = edit.value;
        return { id: edit.item_id, procurement_progress_override: edit.value };
      });
      return route.fulfill({ json: { changed: rows.length, rows } });
    }
    const current = { ...item, pr_no: requisitionPr, ...procurement };
    const responses = { "/api/demand-requests/summary": { request_count: 1, pending_count: 1 }, "/api/demand-requests": { rows: [demand] }, "/api/demand-requests/pending-items": { rows: [current, ...otherReviewRows], request_count: 1 }, "/api/demand-requests/1": { ...demand, items: [current] } };
    return route.fulfill({ json: responses[key] || {} });
  });
  await page.goto("https://demand-layout.test/material-requisition");
  const grid = page.locator("[data-demand-grid]");
  const headers = ["序号","进展","需求人","物料代码","名称","规格型号","描述","Product name","Product description","品牌","Brand","单位","数量","期望时间","项目","备注","OA流程号","PR单号","定制","代购","需求类型","交期","交付预警","PO单号","合同编号","供应商","请购","在途","待入库","库存"];
  const checkHeaders = async () => {
    assert.equal(await grid.locator("th").count(), 31);
    assert.deepEqual(await grid.locator("th:not(.demand-select-column) .table-filter-title").allTextContents(), headers);
  };
  const draft = page.locator("[data-demand-draft-row]").first();
  await draft.waitFor();
  assert.equal(await draft.locator("[data-demand-draft-field=unit]").inputValue(), "个");
  await checkHeaders();
  assert.deepEqual(await draft.locator("[data-demand-draft-supply]").allTextContents(), ["", "", "", ""]);
  await draft.locator("[data-demand-draft-field=material_code]").fill(item.material_code);
  await page.waitForFunction(() => document.querySelector("[data-demand-draft-supply=stock_qty]").textContent === "0");
  assert.deepEqual(await draft.locator("[data-demand-draft-supply]").allTextContents(), ["7", "2", "1", "0"]);
  await page.getByRole("button", { name: "分享页需求", exact: true }).click();
  await page.locator("[data-demand-item-row]").first().waitFor();
  await checkHeaders();
  assert.equal(await page.locator("[data-demand-item-row] td").count(), 31);
  assert.equal(await page.locator(".demand-pending-group td[colspan]").getAttribute("colspan"), "31");
  assert.equal(await page.locator("#downstream-purchase, #downstreamPurchaseDialog, .demand-approval-table [data-demand-item-controls]").count(), 0);
  assert.ok(!calls.some(key => key.startsWith("/api/purchase-requisitions")));
  await page.getByRole("button", { name: "OA提单", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("请先选择"));
  assert.equal(oaRequests.length, 0);
  page.on("dialog", dialog => dialog.accept());
  await page.evaluate(() => { approvalState.currentId = 1; });
  await page.locator("#demandKingdeeExportBtn").click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("请先选择"));
  assert.equal(writes.length, 0);
  await page.locator("[data-demand-item-select]").check();
  await page.getByRole("button", { name: "OA提单", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("已填写 17 项"));
  assert.deepEqual(oaRequests, [{ demand_ids: [], item_ids: [1] }]);
  assert.equal(await page.locator("[data-approve-selected-pending], [data-batch-demand-action='批准'], #demandLineDecisionDialog").count(), 0);
  await page.locator("#demandKingdeeExportBtn").click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("TEST-PR"));
  assert.deepEqual(writes[0].item_ids, [1]);
  assert.equal(await page.locator('[data-procurement-column="qty"]').innerText(), "3");
  assert.equal(await page.locator('[data-procurement-column="supplyRequested"]').innerText(), "7");
  assert.equal(await page.locator('[data-procurement-column="supplyStock"]').innerText(), "0");
  assert.equal(await page.locator('[data-procurement-column="po"]').innerText(), "");
  await page.locator("#demandKingdeeImportBtn").click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("已回填 1 条"));
  await page.waitForFunction(() => document.querySelector('[data-procurement-column="pr"]')?.textContent.includes("PR-DEMO-0101"));
  await page.getByRole("button", { name: "全部明细", exact: true }).click();
  procurement = { grid_pending: false, procurement_progress: "生产备货中", procurement_agreed_date: "2026-12-10",
    procurement_warning: "还有7天到期", procurement_po_no: "PO-1", procurement_contract: "C-1",
    procurement_supplier: "Supplier" };
  await page.evaluate(() => pollProcurementProgress());
  for (const [field, value] of Object.entries({ status: "生产备货中", agreedDate: "2026-12-10",
    warning: "还有7天到期", po: "PO-1", contract: "C-1", supplier: "Supplier" })) {
    assert.equal(await page.locator(`[data-procurement-column="${field}"]`).innerText(), value);
  }
  assert.match(await page.locator("#demandProcurementSync").textContent(), /10:00:00/);
  procurement = { procurement_progress: "待核对", grid_progress_editable: true, grid_pending: false,
    status: "采购跟踪", pr_no: "REQ-1", procurement_progress_override: "" };
  await page.reload();
  await page.locator("#demandApprovalStatus").selectOption("待核对");
  const reviewCell = page.locator('[data-demand-item-row="1"] [data-demand-grid-field="procurement_progress_override"]');
  await reviewCell.waitFor();
  await page.locator("#demandApprovalStatus").selectOption("");
  await reviewCell.dblclick();
  await reviewCell.getByRole("combobox").selectOption("未下单");
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("已保存"));
  assert.equal(await reviewCell.innerText(), "未下单");
  await reviewCell.press("F2");
  await reviewCell.getByRole("combobox").selectOption("");
  await page.waitForFunction(() => document.querySelector('[data-demand-grid-field="procurement_progress_override"]').textContent === "待核对");
  assert.deepEqual(reviewEdits, [
    { item_id: 1, field: "procurement_progress_override", previous: "", value: "未下单" },
    { item_id: 1, field: "procurement_progress_override", previous: "未下单", value: "" },
  ]);

  otherReviewRows = [
    { ...item, ...procurement, id: 2, material_code: "1.TEST.002" },
    { ...item, ...procurement, id: 3, material_code: "1.TEST.003", grid_progress_editable: false,
      procurement_progress: "生产备货中" },
  ];
  reviewEdits.length = 0;
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.reload();
  await page.getByRole("button", { name: "全部明细", exact: true }).click();
  const cell = id => page.locator(`[data-demand-item-row="${id}"] [data-procurement-column="status"]`);
  const paste = async (text) => {
    await page.evaluate(value => navigator.clipboard.writeText(value), text);
    await page.keyboard.press("Control+v");
  };
  await cell(1).click();
  await page.keyboard.press("Shift+ArrowDown");
  await paste("未下单");
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("已保存 2 个单元格"));
  assert.deepEqual(reviewEdits.map(edit => [edit.item_id, edit.value]), [[1, "未下单"], [2, "未下单"]]);
  await cell(1).click();
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.press("Control+c");
  assert.equal((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n"), "未下单\n未下单");

  await cell(1).click();
  await paste("已到货\r\n恢复自动");
  await page.waitForFunction(() => document.querySelector('[data-demand-item-row="1"] [data-procurement-column="status"]').textContent === "已到货");
  assert.equal(await cell(2).innerText(), "待核对");
  assert.deepEqual(reviewEdits.slice(2).map(edit => [edit.item_id, edit.previous, edit.value]), [
    [1, "未下单", "已到货"], [2, "未下单", ""],
  ]);
  await cell(2).click();
  await paste("未下单\r\n已到货");
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("只读"));
  assert.equal(await cell(2).innerText(), "待核对");
  assert.equal(await cell(3).innerText(), "生产备货中");
  await cell(2).click();
  await paste("不是状态");
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("无效"));
  assert.equal(reviewEdits.length, 4);

  procurement = { ...procurement, procurement_progress_override: "", overdue_manual: false };
  otherReviewRows = [
    { ...item, id: 2, grid_pending: false, status: "采购跟踪", procurement_progress: "生产备货中",
      required_date: "2020-01-02", procurement_agreed_date: "2020-01-03" },
    { ...item, id: 3, grid_pending: false, status: "采购跟踪", procurement_progress: "已到货",
      required_date: "2020-01-02", overdue_manual: true },
  ];
  await page.reload();
  await page.getByRole("button", { name: "全部明细", exact: true }).click();
  const first = page.locator('[data-demand-item-row="1"]');
  await first.getByRole("checkbox", { name: "手动标记逾期" }).check();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent === "已标记逾期");
  await page.getByRole("button", { name: "逾期清单", exact: true }).click();
  const overdueRows = page.locator("[data-demand-item-row]");
  assert.equal(await overdueRows.count(), 2);
  assert.equal(await first.locator('[data-procurement-column="overdueReason"]').textContent(), "手动标记");
  const automatic = page.locator('[data-demand-item-row="2"]');
  const reason = automatic.locator('[data-procurement-column="overdueReason"]');
  assert.equal(await reason.textContent(), "超过采购交期；超过期望时间");
  await reason.dblclick();
  const editor = reason.getByRole("textbox", { name: "逾期原因" });
  await editor.fill("供应商换料");
  await editor.press("Enter");
  await page.waitForFunction(() => document.querySelector('[data-demand-item-row="2"] [data-procurement-column="overdueReason"]')?.textContent === "供应商换料");
  await first.getByRole("button", { name: "取消逾期" }).click();
  await first.waitFor({ state: "detached" });
  assert.equal(await overdueRows.count(), 1);
  await automatic.getByRole("button", { name: "取消逾期" }).click();
  await automatic.waitFor({ state: "detached" });
  await page.reload();
  await page.getByRole("button", { name: "逾期清单", exact: true }).click();
  assert.equal(await overdueRows.count(), 0);
  await page.getByRole("button", { name: "全部明细", exact: true }).click();
  await automatic.getByRole("button", { name: "恢复自动" }).click();
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent === "已恢复自动判定");
  await page.getByRole("button", { name: "逾期清单", exact: true }).click();
  assert.equal(await reason.textContent(), "供应商换料");
  assert.deepEqual(overdueEdits, [
    { id: 1, marked: true }, { id: 2, reason: "供应商换料", previous: "" },
    { id: 1, dismissed: true }, { id: 2, dismissed: true }, { id: 2, dismissed: false },
  ]);
  assert.deepEqual(errors, []);
});
