const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const path = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const test = require("node:test");
const { chromium } = require("playwright");

const origin = "http://demo-workbench.test";
const assets = path.join(__dirname, "../app/static");
const material = { code: "TEST-001", name: "Test material", spec: "SDK-01", category_prefix: "1.TEST" };
const category = { prefix: "1.TEST", name: "Test category", material_count: 1, has_children: true };
const paged = (rows, page = 1) => ({ rows, page, page_size: 50, total: 120, pages: 3 });
const demandNo = "DEMAND/001";

async function workbench(t, respond, { hash = "", viewport = { width: 1440, height: 900 } } = {}) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport });
  const calls = [];
  const pageErrors = [];
  const unexpected = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().method() !== "GET") {
      unexpected.push(route.request().url());
      return route.abort();
    }
    const key = url.pathname;
    if (key === "/material-requisition") return route.fulfill({ contentType: "text/html", body: "<title>Demand fixture</title>" });
    if (key === "/material" || /^\/static\/[a-z0-9_.-]+$/i.test(key)) {
      const asset = key === "/material" ? "index.html" : path.posix.basename(key);
      const types = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html" };
      return route.fulfill({ contentType: `${types[path.extname(asset)]}; charset=utf-8`,
        headers: { "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'" },
        body: await readFile(path.join(assets, asset)) });
    }
    if (key === "/favicon.ico") return route.fulfill({ status: 204 });
    calls.push(key);
    const result = respond(url);
    if (!result) {
      unexpected.push(key);
      return route.fulfill({ status: 404, json: { detail: "Missing fixture" } });
    }
    if (result.ms) await delay(result.ms);
    await route.fulfill({ json: result.body, status: result.status || 200 });
  });
  await page.goto(`${origin}/material${hash}`);
  return { page, calls, pageErrors, unexpected };
}

function fixture(url) {
  const responses = {
    "/api/summary": { material_count: 120, category_count: 1, latest_import: true },
    "/api/tree": [category],
    "/api/category-options": [category],
    "/api/category-children": [{ prefix: "1.TEST.01", name: "Test child", material_count: 1 }],
    "/api/new-material-summary": [{ id: 1, material_name: "Pending material", suggested_code: "1.TEST.001",
      approval_status: "待新增", sources: [{ source_type: "demand", application_no: demandNo, applicant: "测试申请人" }] }],
    "/api/new-material-summary/config": { output_folder: "test-folder" },
    "/api/codex-transfers": [],
    "/api/classification-rules": { items: [] },
    "/api/classification-knowledge/stats": { total: 1 },
    "/api/data-sources": { sources: [] },
    "/api/metric-details/materials": { ...paged([material]), title: "Test metric" },
    "/api/rules": { recommendations: ["Test rule"], details: [], patterns: [], rules: [] },
  };
  return Object.hasOwn(responses, url.pathname) ? { body: responses[url.pathname] } : undefined;
}

test("new-material summary opens by default without loading the removed material query", async (t) => {
  const { page, calls, pageErrors, unexpected } = await workbench(t, (url) => ({
    ...fixture(url),
    ms: { "/api/summary": 1000, "/api/tree": 1200, "/api/category-options": 1400 }[url.pathname],
  }));
  const summary = page.locator('[role=tab][aria-controls="new-material-summary"]');
  await page.getByRole("link", { name: demandNo }).waitFor();
  assert.equal(await summary.getAttribute("aria-selected"), "true");
  assert.equal(await page.locator("#materialSearch, #materialResults, #material-detail-tab").count(), 0);
  assert.equal(await page.locator("#metrics [data-metric-type]").count(), 0, "statistics should still be pending");
  assert.equal(await page.locator("#categoryTree, #treeSearch, #newMaterialSummaryOutputFolder, #newMaterialSummaryTemplatePath, #newMaterialSummaryTransferSelect").count(), 0);
  assert.equal(await page.locator("#newMaterialSummaryRows tr[data-summary-row-id] td").count(), 11);
  assert.equal(await page.locator("#newMaterialSummaryPendingWrap th, #newMaterialSummaryArchive th").filter({ hasText: "申请人" }).count(), 0);
  assert.match(await page.locator("#newMaterialSummaryRows .new-material-summary-order-row").innerText(), /测试申请人/);
  const toolbar = await page.locator(".new-material-summary-actions > *").evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().top));
  assert.ok(Math.max(...toolbar) - Math.min(...toolbar) < 3, "desktop toolbar fits in one row");
  assert.equal(await summary.getAttribute("aria-selected"), "true");
  assert.ok(calls.includes("/api/new-material-summary"));
  assert.ok(!calls.includes("/api/tree") && !calls.includes("/api/category-children"));
  assert.ok(!calls.includes("/api/codex-transfers") && !calls.includes("/api/new-material-summary/config"));
  assert.ok(!calls.includes("/api/materials") && !calls.some(key => /^\/api\/categories\/.+\/materials$/.test(key)));
  assert.ok(!calls.includes("/api/classification-rules"));
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(unexpected, []);
});

test("remaining panels, material maintenance and refresh stay usable", async (t) => {
  let summaryAttempts = 0;
  let categoryAttempts = 0;
  const { page, calls, pageErrors, unexpected } = await workbench(t, (url) => {
    const key = url.pathname;
    if (key === "/api/summary" && ++summaryAttempts === 1) return { status: 503, body: { detail: "Statistics unavailable" } };
    if (key === "/api/category-options" && ++categoryAttempts === 1) {
      return { status: 503, body: { detail: "Category options unavailable" } };
    }
    if (key === "/api/new-material-summary/config") return { ms: 450, status: 503, body: { detail: "Config unavailable" } };
    return fixture(url);
  }, { hash: "#material-detail" });
  const tab = (id) => page.locator(`[role=tab][aria-controls="${id}"]`);
  await page.getByRole("link", { name: demandNo }).waitFor();
  assert.equal(await tab("new-material-summary").getAttribute("aria-selected"), "true");
  await page.getByText("Statistics unavailable").waitFor();
  await page.getByText("Category options unavailable").waitFor();
  assert.ok(await page.getByRole("link", { name: demandNo }).isVisible());
  await tab("classification-review").click();
  await page.locator("#classificationKnowledgeStats", { hasText: /1/ }).waitFor();
  assert.ok(calls.includes("/api/classification-rules"));
  await tab("new-material-summary").click();
  const refreshed = page.waitForResponse(response => new URL(response.url()).pathname === "/api/new-material-summary");
  await page.locator("#refreshBtn").click();
  await refreshed;
  await page.locator('#metrics [data-metric-type="materials"]').click();
  await page.getByText("Test metric", { exact: true }).waitFor();
  assert.equal(await tab("details-maintenance").getAttribute("aria-selected"), "true");
  await page.locator("#duplicateDetails button[data-edit-material]").click();
  await page.locator("#materialEditDialog[open]").waitFor();
  await page.locator("#cancelMaterialEditBtn").click();
  await page.locator("#loadDetailViewBtn").click();
  await page.getByText("Test rule", { exact: true }).waitFor();
  const sourceResponse = page.waitForResponse(response => response.url().includes("/api/data-sources"));
  await page.locator(".source-config-strip summary").click();
  await sourceResponse;
  await tab("new-material-summary").click();
  await page.getByRole("link", { name: demandNo }).click();
  await page.waitForURL(/\/material-requisition\?query=/);
  assert.equal(new URL(page.url()).searchParams.get("query"), demandNo);
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(unexpected, []);
});

test("classification deep link opens its panel directly on a narrow viewport", async (t) => {
  const { page, calls, pageErrors, unexpected } = await workbench(t, fixture, {
    hash: "#classification-review", viewport: { width: 390, height: 844 },
  });
  assert.equal(new URL(page.url()).hash, "#classification-review");
  assert.equal(await page.locator('[role=tab][aria-controls="classification-review"]').getAttribute("aria-selected"), "true",
    JSON.stringify({ calls, pageErrors, unexpected }));
  await page.locator("#classificationKnowledgeStats", { hasText: /1/ }).waitFor({ timeout: 5000 });
  assert.equal(await page.locator("#materialResults").count(), 0);
  assert.ok(!calls.includes("/api/new-material-summary") && !calls.includes("/api/materials"));
  assert.equal(await page.locator("[role=tablist]").evaluate((node) => node.scrollWidth <= node.clientWidth), true);
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(unexpected, []);
});
