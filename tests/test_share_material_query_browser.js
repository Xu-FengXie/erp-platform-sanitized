const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

test("share material search recovers from a short outage and distinguishes empty and invalid responses", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  const calls = new Map();
  const model = "DEMO12/P2I-1-3PVC-10A";
  const query = model + "  (3C)";
  const origin = "https://material-search.test";
  page.on("pageerror", error => errors.push(error.message));
  await page.route(origin + "/**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname === "/material-share" || url.pathname.startsWith("/static/")) {
      const file = url.pathname === "/material-share" ? "material_share.html" : path.basename(url.pathname);
      const types = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html" };
      return route.fulfill({ contentType: types[path.extname(file)],
        body: await fs.readFile(path.join(__dirname, "../app/static", file)) });
    }
    if (url.pathname === "/api/materials") {
      const term = url.searchParams.get("query");
      calls.set(term, (calls.get(term) || 0) + 1);
      if (term === query && calls.get(term) <= 3) return route.abort("connectionfailed");
      if (term === "INVALID-PAGE") return route.fulfill({ contentType: "text/html", body: "<h1>Proxy page</h1>" });
      const rows = term === model ? [{ code: "1.TEST.001", name: "Matching material", spec: model }] : [];
      return route.fulfill({ json: { rows, total: rows.length, page: 1, page_size: 50, pages: 1 } });
    }
    return route.fulfill({ json: url.pathname === "/api/category-children" ? [] : {} });
  });
  await page.goto(origin + "/material-share");
  await page.getByRole("button", { name: "知道了" }).click();
  const input = page.locator("#shareMaterialSearch");
  const status = page.locator("#shareMaterialQueryStatus");
  const table = page.locator("#shareMaterialTable");
  await table.locator("table").waitFor();
  await input.fill(query);
  await table.getByText("Matching material", { exact: true }).waitFor({ timeout: 8000 });
  assert.equal(await input.inputValue(), query);
  assert.match(await status.textContent(), /已按主体型号查询/);
  assert.equal(calls.get(query), 4);
  assert.equal(calls.get(model), 1);

  await input.fill("INVALID-PAGE");
  await status.getByRole("button", { name: "重试查询" }).waitFor();
  assert.match(await status.textContent(), /返回格式异常/);
  assert.ok(await table.getByText("Matching material", { exact: true }).isVisible());
  assert.equal(calls.get("INVALID-PAGE"), 1);

  await input.fill("NO-MATCH");
  await table.getByText("未查询到匹配的物料数据").waitFor();
  assert.equal(await status.getByRole("button", { name: "重试查询" }).count(), 0);
  assert.deepEqual(errors, []);
});
