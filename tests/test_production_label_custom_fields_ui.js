// Browser plugin not available. Use installed Playwright; intercept exports to avoid business writes.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");
const labelDownload = require("./production_label_download_fixture");

test("equipment label fields can be edited with live preview and downloaded as Word files", { timeout: 90000 }, async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1520, height: 960 }, acceptDownloads: true });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    const output = process.env.LABEL_QA_DIR || "C:/erp-demo/outputs/20261118_equipment_label_fields";
    fs.mkdirSync(output, { recursive: true });
    let exported;
    let previewRequest;
    await page.route("**/api/production-labels/preview", async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      for (const row of data.rows) {
        row.template_kind = "equipment";
        row.equipment_fields = data.templates.find((item) => item.kind === "equipment").fields;
        row.values = { serial_no: "DEMO-CAB-71-000003", manufacture_date: "2026-11-02", product: "Electrical Cabinet", model: "DEMO-CAB-71",
          phases_wires: "3", rated_voltage: "220 V", frequency: "50 Hz", ocpd_rating: "10 A", full_load_current: "20 A",
          largest_load_current: "10 A", short_circuit_rating: "10 kA", mass: "100 kg", electrical_diagram: "100" };
      }
      await route.fulfill({ response, json: data });
    });
    await page.route("**/api/production-labels/pdf-preview", async (route) => {
      previewRequest = route.request().postDataJSON();
      await route.continue();
    });
    await page.route("**/api/production-labels/export", async (route) => {
      exported = route.request().postDataJSON();
      await route.fulfill(labelDownload(exported.items));
    });
    await page.goto("http://127.0.0.1:8765/production-orders", { waitUntil: "domcontentloaded" });
    assert.equal(await page.title(), "生产工单");
    const selections = page.locator("input[data-production-select]");
    await selections.first().check();
    await selections.nth(1).check();
    await page.locator("#exportProductionLabelsBtn").click();
    const dialog = page.locator("#productionLabelsDialog");
    await dialog.waitFor({ state: "visible" });
    const ready = page.locator('#productionLabelPreview[data-preview-status="ready"] img');
    await ready.waitFor();
    assert.match(await page.locator("#productionLabelPreviewHeading").textContent(), /Word/);
    assert.equal(await dialog.locator("[data-label-name]").count(), 13);
    await dialog.locator('[data-label-name="rated_voltage"]').fill("Input Voltage");
    await ready.waitFor();
    assert.equal(previewRequest.equipment_fields.find((field) => field.key === "rated_voltage").label, "Input Voltage");
    await dialog.locator('[data-label-name="frequency"]').locator("../..").getByTitle("删除科目", { exact: true }).click();
    assert.equal(await dialog.locator("[data-label-name]").count(), 12);
    await page.locator("#addProductionLabelFieldBtn").click();
    const added = dialog.locator(".production-label-edit-row").last();
    await added.locator("[data-label-name]").fill("Power Supply");
    await added.locator("[data-label-field]").fill("240 VAC");
    const customKey = await added.locator("[data-label-name]").getAttribute("data-label-name");
    await added.getByTitle("上移科目", { exact: true }).click();
    await ready.waitFor();
    await page.waitForFunction(() => document.querySelector("#productionLabelPreview img")?.naturalWidth > 0);
    assert.equal(previewRequest.equipment_fields.at(-2).key, customKey);
    assert.equal(previewRequest.values[customKey], "240 VAC");
    assert.equal(previewRequest.equipment_fields.some((field) => field.key === "frequency"), false);
    await page.locator('[data-label-order="1"]').click();
    assert.equal(await dialog.locator("[data-label-name]").count(), 13);
    assert.equal(await dialog.locator('[data-label-name="rated_voltage"]').inputValue(), "Rated Voltage");
    await page.locator('[data-label-order="0"]').click();
    assert.equal(await dialog.locator('[data-label-name="rated_voltage"]').inputValue(), "Input Voltage");
    assert.equal(await dialog.locator(`[data-label-field="${customKey}"]`).inputValue(), "240 VAC");
    await ready.waitFor();
    await page.locator("#productionLabelsForm").evaluate((form) => { form.scrollTop = 0; });
    await page.screenshot({ path: path.join(output, "equipment-custom-desktop.png") });
    const download = page.waitForEvent("download");
    await page.locator("#downloadProductionLabelsBtn").click();
    assert.equal((await download).suggestedFilename(), "Label-UI-Test.zip");
    assert.equal(exported.items[0].equipment_fields.at(-2).key, customKey);
    assert.equal(exported.items[0].values[customKey], "240 VAC");
    await page.locator("#productionLabelKind").selectOption("module");
    assert.match(await page.locator("#productionLabelPreviewHeading").textContent(), /PDF/);
    assert.equal(await page.locator("#productionLabelFieldActions").isVisible(), false);
    assert.equal(await dialog.locator("[data-label-field]").count(), 4);
    await ready.waitFor();
    await page.locator("#productionLabelKind").selectOption("equipment");
    assert.equal(await dialog.locator('[data-label-name="rated_voltage"]').inputValue(), "Input Voltage");
    await page.setViewportSize({ width: 1000, height: 800 });
    await ready.waitFor();
    assert.equal(await page.locator(".production-label-preview").isVisible(), true);
    await page.screenshot({ path: path.join(output, "equipment-custom-tablet.png") });
    await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
    await page.screenshot({ path: path.join(output, "equipment-custom-dark.png") });
    await page.setViewportSize({ width: 390, height: 844 });
    const dimensions = await dialog.evaluate((element) => ({ width: element.clientWidth, scroll: element.scrollWidth }));
    assert.ok(dimensions.scroll <= dimensions.width + 2, JSON.stringify(dimensions));
    await page.locator(".production-label-preview").scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, "equipment-custom-mobile.png") });
    await page.locator("#resetProductionLabelFieldsBtn").click();
    assert.equal(await dialog.locator("[data-label-name]").count(), 13);
    assert.equal(await dialog.locator('[data-label-name="frequency"]').count(), 1);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
