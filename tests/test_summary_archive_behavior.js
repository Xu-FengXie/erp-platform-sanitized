const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

test("archive stays bounded while filtering material names; only pending rows export", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage();
  const rows = Array.from({ length: 220 }, (_, i) => ({
    id: i + 1, approval_status: "已新增", material_name: `Material ${i + 1}`,
    spec: `SPEC-${i + 1}`, suggested_code: `1.MEC.1.01.${String(i + 1).padStart(3, "0")}`,
    updated_at: i < 130 ? "2026-11-17T10:00:00" : "2026-11-16T10:00:00",
    classification: {}, sources: [{ source_type: "template", application_no: `REQ-${Math.floor(i / 130)}`, applicant: i === 219 ? "Later applicant" : "Early applicant" }],
  }));
  rows.push({ id: 221, approval_status: "待新增", material_name: "Pending", suggested_code: "1.MEC.1.01.221", category_prefix: "1.MEC.1.01", sources: [{ source_type: "demand", application_no: "REQ-NEW", applicant: "New applicant" }] });
  const exports = [];
  const configWrites = [];
  await page.route("https://summary.test/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/material" || url.pathname.startsWith("/static/")) {
      const file = url.pathname === "/material" ? "index.html" : path.basename(url.pathname);
      return route.fulfill({ body: fs.readFileSync(path.join(__dirname, "../app/static", file)),
        contentType: file.endsWith("js") ? "application/javascript" : file.endsWith("css") ? "text/css" : "text/html" });
    }
    let body = [];
    if (url.pathname === "/api/new-material-summary") body = rows;
    if (url.pathname === "/api/new-material-summary/config") {
      if (route.request().method() !== "GET") configWrites.push(route.request().method());
      body = { output_folder: "TEST", template_path: "TEST", password_saved: true };
    }
    if (url.pathname === "/api/new-material-summary/kingdee-export") {
      exports.push(route.request().postDataJSON());
      body = { rows: 1, file: "TEST/物料.XLS" };
    }
    if (url.pathname === "/api/summary") body = { material_count: 0, category_count: 0 };
    if (url.pathname === "/api/materials") body = { rows: [] };
    return route.fulfill({ json: body });
  });
  await page.goto("https://summary.test/material#new-material-summary");
  await page.waitForFunction(() => state.newMaterialSummaryRows.length === 221);
  await page.locator("#newMaterialSummaryArchive > summary").click();
  const rendered = page.locator("#newMaterialSummaryArchiveRows tr[data-summary-row-id]");
  await rendered.first().waitFor();
  assert.equal(await rendered.count(), 100);
  assert.equal(await rendered.locator('input[type="checkbox"]').count(), 0);
  await page.locator("#newMaterialSummaryArchivePager [data-next]").click();
  assert.equal(await rendered.count(), 100);
  assert.equal(await page.locator("#newMaterialSummaryArchiveRows .new-material-summary-order-row").count(), 2);
  await page.locator("#newMaterialSummaryArchivePager [data-prev]").click();
  await page.locator('#newMaterialSummaryRows tr[data-summary-row-id="221"] input[type="checkbox"]').check();
  await page.locator("#exportNewMaterialSummaryBtn").click();
  await page.waitForFunction(() => document.querySelector("#newMaterialSummaryInfo").textContent.includes("已导出 1 项"));
  assert.deepEqual(exports[0].summary_ids, [221]);
  assert.deepEqual(configWrites, []);
  await page.getByLabel("已新增每页行数").selectOption("50");
  assert.equal(await rendered.count(), 50);
  await page.getByLabel("已新增每页行数").selectOption("100");
  assert.equal(await rendered.first().locator("td").count(), 11);
  const nameHeader = page.locator("#newMaterialSummaryArchive th").nth(2);
  await nameHeader.locator(".table-filter-btn").click();
  await page.locator(".table-filter-search").fill("Material 220");
  await page.locator(".table-filter-search").press("Enter");
  assert.equal(await rendered.count(), 1);
  assert.equal(await rendered.first().getAttribute("data-summary-row-id"), "220");
  assert.match(await page.locator("#newMaterialSummaryArchiveRows .new-material-summary-order-row").innerText(), /REQ-1/);
  await nameHeader.locator(".table-filter-btn").click();
  await page.locator(".table-filter-menu [data-clear]").click();
  assert.equal(await rendered.count(), 100);
  await nameHeader.locator(".table-filter-btn").click();
  await page.locator(".table-filter-search").fill("no-match-xyz");
  await page.locator(".table-filter-search").press("Enter");
  assert.equal(await rendered.count(), 0);
  assert.match(await page.locator("#newMaterialSummaryArchiveRows").innerText(), /无匹配/);
});
