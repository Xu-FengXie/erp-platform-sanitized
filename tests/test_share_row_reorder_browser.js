const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const origin = new URL(process.argv[2]);
assert.equal(origin.hostname, "127.0.0.1");
assert.ok(Number(origin.port) >= 49152, "Use the isolated demand fixture server");

(async () => {
  const browser = await chromium.launch({ channel: "msedge" });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("dialog", dialog => dialog.accept());
    page.on("response", async response => {
      if (!response.ok() && response.url().includes("/export-purchase-template")) {
        console.error(`Export HTTP ${response.status()}: ${await response.text()}`);
      }
    });
    await page.goto(new URL("/material-share", origin).href);
    const notice = page.locator("#shareUpdateNotice[open]");
    if (await notice.isVisible()) await notice.locator("button[type=submit]").click();
    const rows = page.locator("#shareBatchRows > tr");
    await rows.first().waitFor();
    const field = (row, name) => rows.nth(row).locator(`[name="${name}"]`);
    await page.locator("#shareApplicantName").fill("QA Row Order");
    for (const [index, quantity, remark] of [[0, "4", "First item"], [1, "7", "Second item"]]) {
      await field(index, "material_code").fill("1.QA.001");
      await field(index, "material_code").press("Tab");
      await page.waitForFunction(row => document.querySelector("#shareBatchRows").rows[row].dataset.masterBacked === "1", index);
      await page.locator('#shareProjectOptions option[value="Grid QA"]').waitFor({ state: "attached" });
      await field(index, "project_code").fill(index ? "Grid QA" : " ｐ－ｑａ ");
      await field(index, "project_code").press("Tab");
      assert.equal(await field(index, "project_code").inputValue(), "Grid QA");
      await field(index, "quantity").fill(quantity);
      const dateValue = index ? "12.9" : "12/9";
      await field(index, "required_date").fill(dateValue);
      await field(index, "required_date").press("Tab");
      assert.match(await field(index, "required_date").inputValue(), /^\d{4}-12-09$/);
      await field(index, "remark").fill(remark);
    }
    await page.locator("#shareAddRowCount").fill(String(210 - await rows.count()));
    await page.locator("#shareAddRowBtn").click();
    assert.equal(await rows.count(), 210);
    assert.equal(await page.locator('[data-share-row-drag][draggable="true"]').count(), 210);
    const handle = row => rows.nth(row).locator("[data-share-row-drag]");
    assert.notEqual(await handle(0).evaluate(button => getComputedStyle(button, "::before").content), "none");
    await rows.first().locator("[data-share-select-row]").check();
    await handle(0).dragTo(handle(1));
    assert.equal(await field(0, "remark").inputValue(), "Second item");
    assert.equal(await field(1, "remark").inputValue(), "First item");
    assert.equal(await rows.nth(1).locator("[data-share-select-row]").isChecked(), true);

    const largeMoveMs = await page.evaluate(() => {
      const body = document.querySelector("#shareBatchRows");
      const source = body.rows[1];
      const target = body.rows[209];
      const dataTransfer = new DataTransfer();
      source.querySelector("[data-share-row-drag]").dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer }));
      const start = performance.now();
      target.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
      body.getBoundingClientRect();
      if (body.rows[209] !== source) throw new Error("Draft move failed at row limit");
      return performance.now() - start;
    });
    assert.equal(await field(209, "remark").inputValue(), "First item");
    assert.equal(await rows.last().locator("[data-share-select-row]").isChecked(), true);
    assert.deepEqual([await handle(0).textContent(), await handle(209).textContent()], ["1", "210"]);
    assert.ok(largeMoveMs < 150, `Share 210-row drop took ${largeMoveMs.toFixed(1)} ms`);

    const [download, exported] = await Promise.all([
      page.waitForEvent("download", { timeout: 10000 }),
      page.waitForRequest(request => request.url().includes("/export-purchase-template")),
      page.locator("#shareExportSuggestBtn").click(),
    ]).catch(async error => {
      throw new Error(`Export did not complete: ${await page.locator("#shareBatchStatus").textContent()}`, { cause: error });
    });
    assert.equal(await download.failure(), null);
    const expectedOrder = ["Second item", "First item"];
    assert.deepEqual(exported.postDataJSON().items.map(item => item.remark), expectedOrder);
    assert.ok(exported.postDataJSON().items.every(item => item.project_code === "P-QA"));
    const [submitted] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === "/api/public/demand-requests" &&
        response.request().method() === "POST"),
      page.locator("#shareSubmitDemandBtn").click(),
    ]);
    assert.equal(submitted.status(), 200, await submitted.text());
    assert.deepEqual(submitted.request().postDataJSON().items.map(item => item.remark), expectedOrder);
    assert.ok(submitted.request().postDataJSON().items.every(item => item.project_code === "P-QA" && /^\d{4}-12-09$/.test(item.required_date)));
    assert.deepEqual(errors, []);
    console.log(`Share row drag: 210 rows, full-range drop ${largeMoveMs.toFixed(1)} ms, export and submission order verified`);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
