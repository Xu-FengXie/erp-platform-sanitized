const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const test = require("node:test");
const { chromium } = require("playwright");

test("drawing rollback confirms both revisions, and updates the detail after success", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const origin = "http://drawing-rollback.test";
  const number = "DEMO-MECH-91-1797A";
  const rollback = { remove_revision: "002", remove_status: "已生效", restore_revision: "001" };
  const before = { drawing_no: number, name_cn: "测试件", status: "已生效", group: "机械", subgroup: "机加",
    current_revision: "002", effective_revision: "002", revision_rollback: rollback, files: [] };
  const after = { ...before, current_revision: "001", effective_revision: "001", revision_rollback: null };
  const changes = [];
  const errors = [];
  const dialogs = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("dialog", async dialog => {
    dialogs.push(dialog.message());
    if (dialogs.length === 1) await dialog.dismiss();
    else await dialog.accept();
  });
  await page.route(origin + "/**", async route => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === "/drawings" || pathname.startsWith("/static/")) {
      const name = pathname === "/drawings" ? "drawings.html" : path.basename(pathname);
      const type = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
      return route.fulfill({ contentType: type[path.extname(name)],
        body: await fs.readFile(path.join(__dirname, "../app/static", name)) });
    }
    if (pathname === "/api/drawings") return route.fulfill({ json: [before] });
    if (pathname === "/api/drawing-groups") return route.fulfill({ json: { groups: [] } });
    if (pathname === `/api/drawings/${number}/rollback-revision`) {
      changes.push(route.request().postDataJSON());
      return route.fulfill({ json: after });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto(origin + "/drawings");
  const button = page.getByRole("button", { name: "降版并删除新版" });
  await button.click();
  assert.match(dialogs[0], /002.*版本回收站.*重新生效 001/);
  assert.equal(changes.length, 0);
  await button.click();
  await page.waitForFunction(() => document.querySelector("#drawingStatusText").textContent.includes("当前版本 001"));
  assert.deepEqual(changes, [{ ...rollback, operator: "PMC" }]);
  assert.equal(await button.count(), 0);
  assert.deepEqual(errors, []);
});
