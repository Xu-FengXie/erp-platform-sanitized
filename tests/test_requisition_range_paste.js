const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const test = require("node:test");
const { chromium } = require("playwright");

const origin = "https://requisition-paste.test";
const staticDir = path.join(__dirname, "../app/static");
let browser;
test.before(async () => { browser = await chromium.launch(); });
test.after(async () => { await browser?.close(); });

async function openPage(t, entry) {
  const context = await browser.newContext({ permissions: ["clipboard-read", "clipboard-write"] });
  t.after(() => context.close());
  const page = await context.newPage({ viewport: { width: 1440, height: 900 } });
  const edits = [];
  const rows = [1, 2, 3].map(id => ({ id, demand_id: 1, entry_source: "manual", grid_pending: true,
    grid_editable: true, requested_qty: "1", remark: "", status: "待提单" }));
  await page.route(`${origin}/**`, async route => {
    const url = new URL(route.request().url());
    const file = url.pathname === entry ? (entry === "/material-share" ? "material_share.html" : "demand_approval.html")
      : url.pathname.startsWith("/static/") ? path.basename(url.pathname) : "";
    if (file) {
      const contentType = { ".js": "application/javascript", ".css": "text/css", ".html": "text/html" }[path.extname(file)];
      return route.fulfill({ body: await fs.readFile(path.join(staticDir, file)), contentType });
    }
    if (url.pathname === "/api/demand-requests/grid" && route.request().method() === "PATCH") {
      const { edits: batch } = route.request().postDataJSON();
      edits.push(...batch);
      const updated = batch.map(edit => ({ id: edit.item_id, [edit.field]: edit.value }));
      return route.fulfill({ json: { changed: updated.length, rows: updated } });
    }
    const fixtures = { "/api/demand-requests": { rows: [] },
      "/api/demand-requests/pending-items": { rows }, "/api/projects": [], "/api/materials": { rows: [] },
      "/api/categories": [], "/api/translate/material-fields": { results: [] } };
    return route.fulfill({ json: fixtures[url.pathname] || {} });
  });
  await page.goto(origin + entry);
  const notice = page.locator("dialog[open]").getByRole("button", { name: "知道了" });
  if (await notice.isVisible()) await notice.click();
  return { page, edits };
}

async function selectAndPaste(page, cell, text, directions = ["Down", "Down"]) {
  await cell.evaluate(td => { window.TableTools.selectCell(td); td.tabIndex = -1; td.focus(); });
  for (const direction of directions) await page.keyboard.press(`Shift+Arrow${direction}`);
  assert.equal(await page.locator("td.excel-cell-selected").count(), directions.length + 1);
  await page.evaluate(value => navigator.clipboard.writeText(value), text);
  await page.keyboard.press("Control+v");
}

test("saved demand fills every selected cell and rejects an incompatible selection", async t => {
  const { page, edits } = await openPage(t, "/material-requisition");
  const cell = page.locator('[data-demand-item-row="3"] [data-demand-grid-field="requested_qty"]');
  await selectAndPaste(page, cell, "7", ["Up", "Up"]);
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("已保存 3 个单元格"), null, { timeout: 2500 });
  assert.deepEqual(edits.map(e => [e.item_id, e.previous, e.value]), [[1, "1", "7"], [2, "1", "7"], [3, "1", "7"]]);
  await selectAndPaste(page, cell, "8\r\n9", ["Up", "Up"]);
  await page.waitForFunction(() => document.querySelector("#demandApprovalInfo").textContent.includes("尺寸不匹配"), null, { timeout: 2500 });
  assert.equal(edits.length, 3);
});

test("manual demand repeats a compatible block across the selection only", async t => {
  const { page } = await openPage(t, "/material-requisition");
  const inputs = page.locator("[data-demand-draft-field=remark]");
  await selectAndPaste(page, inputs.first().locator(".."), "first\r\nsecond", ["Down", "Down", "Down"]);
  assert.deepEqual(await inputs.evaluateAll(els => els.slice(0, 5).map(el => el.value)), ["first", "second", "first", "second", ""]);
});

test("share requisition fills a selected column without changing the next row", async t => {
  const { page } = await openPage(t, "/material-share");
  const cells = page.locator('#shareBatchRows td[data-share-grid-field="remark"]');
  const inputs = cells.locator('input[name="remark"]');
  const outside = await inputs.nth(3).inputValue();
  await selectAndPaste(page, cells.first(), "shared note");
  await page.waitForFunction(() => document.querySelectorAll('#shareBatchRows [name="remark"]')[2]?.value === "shared note", null, { timeout: 2500 });
  assert.deepEqual(await inputs.evaluateAll(els => els.slice(0, 4).map(el => el.value)),
    ["shared note", "shared note", "shared note", outside]);
});
