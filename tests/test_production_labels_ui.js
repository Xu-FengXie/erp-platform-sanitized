// Browser plugin not available; exercise the actual page with installed Playwright.
// Export responses are intercepted so UI checks never change real order/profile data.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");
const labelDownload = require("./production_label_download_fixture");

test("production label matching, edit, type switch, download, and share isolation", { timeout: 90000 }, async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1520, height: 960 }, acceptDownloads: true });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    const report = process.env.LABEL_QA_DIR || "C:/erp-demo/outputs/20261109_device_labels/qa";
    fs.mkdirSync(report, { recursive: true });
    let exported;
    await page.route("**/api/production-labels/export", async (route) => {
      exported = route.request().postDataJSON();
      await route.fulfill(labelDownload(exported.items));
    });
    await page.goto("http://127.0.0.1:8765/production-orders", { waitUntil: "domcontentloaded" });
    assert.equal(await page.title(), "生产工单");
    await page.locator('[data-production-select="8"]').check();
    await page.locator("#exportProductionLabelsBtn").click();
    const dialog = page.locator("#productionLabelsDialog");
    await dialog.waitFor({ state: "visible" });
    const previewImage = page.locator('#productionLabelPreview[data-preview-status="ready"] img');
    await previewImage.waitFor();
    await page.waitForFunction(() => document.querySelector("#productionLabelPreview img")?.naturalWidth > 0);
    assert.match(await page.locator("#productionLabelPreviewHeading").textContent(), /50 × 30 mm/);
    assert.equal(await page.locator("#productionLabelPreview .table-filter-btn").count(), 0);
    assert.equal(await dialog.locator("[data-label-field]").count(), 4);
    assert.equal(await dialog.getByLabel("Product", { exact: true }).inputValue(), "Control Module A");
    await dialog.getByLabel("Product", { exact: true }).fill("Chinese 中文");
    await page.locator("#downloadProductionLabelsBtn").click();
    await page.locator("#productionLabelsResult").filter({ hasText: "英文内容" }).waitFor();
    assert.equal(exported, undefined);
    await dialog.getByLabel("Product", { exact: true }).fill("Control Module A");
    await page.locator("#productionLabelKind").selectOption("equipment");
    assert.equal(await dialog.locator("[data-label-field]").count(), 13);
    await page.locator("#downloadProductionLabelsBtn").click();
    await page.locator("#productionLabelsResult").filter({ hasText: "Number of Phases/Wires" }).waitFor();
    assert.equal(exported, undefined);
    await page.locator("#productionLabelKind").selectOption("module");
    await previewImage.waitFor();
    await page.waitForFunction(() => document.querySelector("#productionLabelPreview img")?.naturalWidth > 0);
    await page.screenshot({ path: path.join(report, "ui-module-desktop.png") });
    const download = page.waitForEvent("download");
    await page.locator("#downloadProductionLabelsBtn").click();
    assert.equal((await download).suggestedFilename(), "Label-UI-Test.pdf");
    assert.equal(exported.items[0].values.product, "Control Module A");
    assert.equal(exported.items[0].values.serial_no, "DEMO1000001-24-000001");
    await page.locator("#productionLabelKind").selectOption("equipment");
    const electrical = {
      phases_wires: "1 phase / 3 wires", rated_voltage: "220 V", frequency: "50 Hz",
      ocpd_rating: "16 A", full_load_current: "10 A", largest_load_current: "5 A",
      short_circuit_rating: "5 kA", mass: "100 kg", electrical_diagram: "SAMPLE-ONLY",
    };
    for (const [field, value] of Object.entries(electrical)) {
      await dialog.locator(`[data-label-field="${field}"]`).fill(value);
    }
    await previewImage.waitFor();
    await page.waitForFunction(() => document.querySelector("#productionLabelPreview img")?.naturalWidth > 0);
    assert.match(await page.locator("#productionLabelPreviewHeading").textContent(), /100 × 60 mm/);
    await page.screenshot({ path: path.join(report, "ui-equipment-desktop.png") });
    const equipmentDownload = page.waitForEvent("download");
    await page.locator("#downloadProductionLabelsBtn").click();
    assert.equal((await equipmentDownload).suggestedFilename(), "Label-UI-Test.docx");
    assert.match(await page.locator("#productionLabelPreviewHeading").textContent(), /Word/);
    assert.equal(exported.items[0].template_kind, "equipment");
    assert.equal(exported.items[0].values.rated_voltage, "220 V");
    await page.locator("#closeProductionLabelsBtn").click();
    await page.locator('[data-production-select="9"]').check();
    await page.locator("#exportProductionLabelsBtn").click();
    await dialog.waitFor({ state: "visible" });
    assert.equal(await page.locator("[data-label-order]").count(), 2);
    await dialog.getByLabel("Product", { exact: true }).fill("Edited Module");
    await page.locator('[data-label-order="1"]').click();
    assert.equal(await dialog.getByLabel("Product", { exact: true }).inputValue(), "Control Module B");
    await page.locator('[data-label-order="0"]').click();
    assert.equal(await dialog.getByLabel("Product", { exact: true }).inputValue(), "Edited Module");
    // Rapid edits and order switching must leave the last selected order's preview.
    await dialog.getByLabel("Product", { exact: true }).fill("Latest Module");
    await page.locator('[data-label-order="1"]').click();
    await previewImage.waitFor();
    await page.locator('[data-label-order="0"]').click();
    await previewImage.waitFor();
    assert.equal(await dialog.getByLabel("Product", { exact: true }).inputValue(), "Latest Module");
    await page.locator("#productionLabelsBulkKind").selectOption("equipment");
    await page.locator('[data-label-order="1"]').click();
    assert.equal(await page.locator("#productionLabelKind").inputValue(), "equipment");
    assert.equal(await dialog.getByLabel("Rated Voltage", { exact: true }).inputValue(), "");
    await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
    const colors = await dialog.getByLabel("Rated Voltage", { exact: true }).evaluate((input) => ({
      background: getComputedStyle(input).backgroundColor, dialog: getComputedStyle(input.closest("dialog")).backgroundColor,
    }));
    assert.notEqual(colors.background, "rgb(255, 255, 255)");
    await page.screenshot({ path: path.join(report, "ui-equipment-dark.png") });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(report, "ui-label-mobile.png") });
    const box = await dialog.boundingBox();
    assert.ok(box.x >= 0 && box.width <= 390);
    await page.locator("#closeProductionLabelsBtn").click();
    await page.goto("http://127.0.0.1:8766/production-share", { waitUntil: "domcontentloaded" });
    await page.locator('[data-production-select="8"]').waitFor();
    assert.equal(await page.locator("#exportProductionLabelsBtn").isVisible(), false);
    const denied = await page.request.post("http://127.0.0.1:8766/api/production-labels/preview", { data: { order_ids: [8] } });
    assert.equal(denied.status(), 403);
    const deniedPdf = await page.request.post("http://127.0.0.1:8766/api/production-labels/pdf-preview", { data: { template_kind: "module", values: {} } });
    assert.equal(deniedPdf.status(), 403);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});
