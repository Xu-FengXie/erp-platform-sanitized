// Browser plugin not available; use installed Playwright for the editable same-BOM defaults flow.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

test("same BOM label values follow the first edit while preserving later manual overrides", { timeout: 90000 }, async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1520, height: 960 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.route("**/api/production-labels/preview", async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      assert.ok(data.rows.length >= 2, "The production order page must expose two orders for this interaction test");
      data.rows[0].bom_key = "UI-SAME-BOM";
      data.rows[1].bom_key = "UI-SAME-BOM";
      for (const row of data.rows.slice(0, 2)) {
        row.template_kind = "module";
        row.bom_type_label = "模块BOM";
        row.values = { ...row.values, product: "Initial Shared Product", model: "Shared Model" };
      }
      await route.fulfill({ response, json: data });
    });
    await page.goto("http://127.0.0.1:8765/production-orders", { waitUntil: "domcontentloaded" });
    await page.locator("input[data-production-select]").nth(0).check();
    await page.locator("input[data-production-select]").nth(1).check();
    await page.locator("#exportProductionLabelsBtn").click();
    const dialog = page.locator("#productionLabelsDialog");
    await dialog.waitFor({ state: "visible" });
    const product = () => dialog.getByLabel("Product", { exact: true });
    await product().fill("First Label");
    await page.locator('[data-label-order="1"]').click();
    assert.equal(await product().inputValue(), "First Label");
    await product().fill("Second Label");
    await page.locator('[data-label-order="0"]').click();
    await product().fill("First Updated");
    await page.locator('[data-label-order="1"]').click();
    assert.equal(await product().inputValue(), "Second Label");
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
