const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.join(__dirname, "..");

async function openTransfers(run, { contested = true } = {}) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.evaluate((html) => {
      const doc = new DOMParser().parseFromString(html, "text/html");
      doc.querySelectorAll("script, link").forEach((node) => node.remove());
      document.documentElement.replaceWith(document.importNode(doc.documentElement, true));
    }, fs.readFileSync(path.join(root, "app/static/production_orders.html"), "utf8"));
    await page.evaluate(({ contested }) => {
      window.productionState = { selected: new Set() };
      window.productionEscape = (value) => String(value ?? "");
      window.filenameFromDisposition = () => "transfer.xlsx";
      window.transferRequests = [];
      window.transferExports = [];
      window.productionApi = async (url, options) => {
        const request = JSON.parse(options.body);
        if (url.endsWith("/export")) {
          window.transferExports.push(request);
          return { body: new Blob(["workbook"]), response: {} };
        }
        window.transferRequests.push(request);
        const ranks = [request.priorities.WO1, request.priorities.WO2];
        const unresolved = contested && (ranks.some((rank) => !rank) || ranks[0] === ranks[1]);
        const transfers = unresolved ? [] : [{ key: "line1", material_code: "M1", material_name: "物料",
          unit: "个", quantity: "3", source_warehouse: "B", target_warehouse: "A", work_order_no: "WO1",
          work_order_nos: ["WO1"], source_location: "", order_quantities: { WO1: "3" } }];
        return { body: {
          can_export: !unresolved, snapshot: "fixture-snapshot", demands: [], transfers,
          blocking: [], warnings: [], conflicts: contested ? [{ material_code: "M1", unit: "个",
            stock_quantity: "3", demand_quantity: "4", work_order_nos: ["WO1", "WO2"], unresolved }] : [],
          orders: ["WO1", "WO2", "WO3"].map((order) => ({ work_order_no: order, project_name: "A",
            priority: request.priorities[order], in_scope: true })),
          projects: [{ project_name: "A", target: "A" }], warehouses: [{ value: "A", label: "A" }],
          summary: { order_count: 2, material_count: transfers.length, transfer_lines: transfers.length,
            priority_conflicts: Number(unresolved), unmet_lines: 1 },
        } };
      };
    }, { contested });
    await page.addScriptTag({ path: path.join(root, "app/static/production_transfers.js") });
    await page.locator("#productionTransfersBtn").click();
    await page.waitForFunction(() => document.querySelector("#productionTransferTable table"));
    await run(page);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

test("only stock competition shows the priority section; sufficient stock can export directly", async () => {
  await openTransfers(async (page) => {
    assert.equal(await page.locator("#productionTransferPriorityDetails").isVisible(), false);
    assert.equal(await page.locator("[data-transfer-priority]").count(), 0);
    assert.equal(await page.locator("#exportProductionTransfersBtn").isDisabled(), false);
  }, { contested: false });
});

test("non-competing work orders are excluded from priority inputs", async () => {
  await openTransfers(async (page) => {
    assert.equal(await page.locator("[data-transfer-priority]").count(), 2);
    assert.equal(await page.locator('[data-transfer-priority="WO3"]').count(), 0);
  });
});

test("complete priorities automatically recalculate and unlock export using the new snapshot", async () => {
  await openTransfers(async (page) => {
    await page.locator('[data-transfer-priority="WO1"]').fill("1");
    await page.locator('[data-transfer-priority="WO2"]').fill("2");
    await page.waitForFunction(() => !document.getElementById("exportProductionTransfersBtn").disabled,
      {}, { timeout: 4000 });
    const requests = await page.evaluate(() => window.transferRequests);
    assert.equal(requests.length, 2);
    assert.deepEqual(requests[1].priorities, { WO1: 1, WO2: 2 });
    assert.equal(await page.locator('[data-transfer-priority="WO2"]').inputValue(), "2");
    await page.locator("#exportProductionTransfersBtn").click();
    await page.waitForFunction(() => window.transferExports.length === 1);
    const [exportRequest] = await page.evaluate(() => window.transferExports);
    assert.equal(exportRequest.snapshot, "fixture-snapshot");
    assert.deepEqual(exportRequest.priorities, { WO1: 1, WO2: 2 });
    assert.deepEqual(exportRequest.export_selection, { line1: ["WO1"] });
  });
});

test("incomplete and tied competing priorities explain the block instead of recalculating", async () => {
  await openTransfers(async (page) => {
    await page.locator('[data-transfer-priority="WO1"]').fill("1");
    assert.match(await page.locator("#productionTransferNotice").innerText(), /待填写.*1/);
    await page.locator('[data-transfer-priority="WO2"]').fill("1");
    assert.match(await page.locator("#productionTransferNotice").innerText(), /优先级重复/);
    assert.equal(await page.locator("#exportProductionTransfersBtn").isDisabled(), true);
    assert.equal(await page.evaluate(() => window.transferRequests.length), 1);
  });
});

test("priority panel provides an immediate calculation action without a duplicate auto request", async () => {
  await openTransfers(async (page) => {
    const apply = page.locator("#applyProductionTransferPrioritiesBtn");
    assert.equal(await apply.isVisible(), true);
    await page.locator('[data-transfer-priority="WO1"]').fill("1");
    await page.locator('[data-transfer-priority="WO2"]').fill("2");
    await apply.click();
    await page.waitForFunction(() => !document.getElementById("exportProductionTransfersBtn").disabled);
    // The queued calculation must be cancelled before the explicit request.
    await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 750)));
    assert.equal(await page.evaluate(() => window.transferRequests.length), 2);
  });
});

test("closing the dialog cancels queued calculations", async () => {
  await openTransfers(async (page) => {
    await page.locator('[data-transfer-priority="WO1"]').fill("1");
    await page.locator('[data-transfer-priority="WO2"]').fill("2");
    await page.locator("#closeProductionTransfersBtn").click();
    await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 750)));
    assert.equal(await page.evaluate(() => window.transferRequests.length), 1);
  });
});

test("editing calculated priorities blocks stale exports and recalculates after correcting a tie", async () => {
  await openTransfers(async (page) => {
    await page.locator('[data-transfer-priority="WO1"]').fill("1");
    await page.locator('[data-transfer-priority="WO2"]').fill("2");
    await page.waitForFunction(() => !document.getElementById("exportProductionTransfersBtn").disabled);
    await page.locator('[data-transfer-priority="WO2"]').fill("1");
    assert.equal(await page.locator("#exportProductionTransfersBtn").isDisabled(), true);
    assert.match(await page.locator("#productionTransferNotice").innerText(), /优先级重复/);
    await page.locator('[data-transfer-priority="WO2"]').fill("3");
    await page.waitForFunction(() => !document.getElementById("exportProductionTransfersBtn").disabled);
    const requests = await page.evaluate(() => window.transferRequests);
    assert.equal(requests.length, 3);
    assert.deepEqual(requests[2].priorities, { WO1: 1, WO2: 3 });
  });
});
