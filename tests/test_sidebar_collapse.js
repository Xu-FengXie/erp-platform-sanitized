const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

const cases = [
  ["demand_approval.html", ".demand-request-list-panel", ".demand-detail-panel"],
  ["bom.html", "#bomTreeList", "#bomTreeWorkspace"],
  ["drawings.html", ".drawings-list-panel", ".drawing-content-split"],
  ["drawing_share.html", ".drawings-list-panel", ".drawing-content-split"],
  ["material_share.html", ".tree-panel", ".workbench"],
  ["material_share.html", "#shareBomQueryList", ".share-bom-detail-panel"],
];

test("all owning pages collapse sidebars, expand the detail and retain list state", async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  for (const [file, panelSelector, detailSelector] of cases) {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1000 } });
    try {
      await page.route("https://sidebar.test/**", async route => {
        const name = path.basename(new URL(route.request().url()).pathname);
        if (name.endsWith(".js") && name !== "sidebar_collapse.js") return route.fulfill({ body: "", contentType: "text/javascript" });
        const type = name.endsWith(".css") ? "text/css" : name.endsWith(".js") ? "text/javascript" : "text/html";
        return route.fulfill({ body: await fs.readFile(path.join(__dirname, "../app/static", name)), contentType: type });
      });
      await page.goto(`https://sidebar.test/${file}`);
      if (panelSelector === "#shareBomQueryList") await page.locator("#shareBomQueryDialog").evaluate(el => el.hidden = false);
      const panel = page.locator(panelSelector);
      const button = panel.locator("..").locator(".sidebar-toggle-button");
      await button.waitFor({ timeout: 3000 });
      const detail = page.locator(detailSelector);
      const initial = (await detail.boundingBox()).width;
      await panel.evaluate(el => { const input = document.createElement("input"); input.value = "state preserved"; input.id = "sidebar-test-input"; el.append(input); });
      await button.click();
      assert.equal(await button.getAttribute("aria-expanded"), "false", file);
      assert.equal(await panel.isVisible(), false, file);
      assert.ok((await detail.boundingBox()).width > initial + 100, file);
      await button.click();
      assert.equal(await button.getAttribute("aria-expanded"), "true", file);
      assert.equal(await panel.isVisible(), true, file);
      assert.equal(await page.locator("#sidebar-test-input").inputValue(), "state preserved", file);
    } finally { await page.close(); }
  }
});
