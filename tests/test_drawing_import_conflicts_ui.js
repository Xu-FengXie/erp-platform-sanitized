const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

// Browser plugin not available; exercise the real page with isolated API fixtures.
const root = path.join(__dirname, "..");
const number = "DEMO-SHEET-92-1386A";
const items = ["pdf", "pdf", "step", "step"].map((type, index) => ({
  row_id: String(index), filename: `图纸.7z!${index % 2 ? "新版" : "旧版"}/${number}.${type}`,
  drawing_no: number, file_type: type, revision: "001", status: "冲突",
  note: "同一图号同一格式有不同内容，请选择保留的文件，其余跳过；也可全部跳过该格式",
  requires_decision: true, decision_mode: "batch_conflict", conflict_group: `${number}:${type}`,
  import_status: "新增",
  uploaded_formats: ["pdf", "step"], missing_formats: ["dwg"],
}));

async function openPreview(run, { rejectFirst = false, previewItems = items } = {}) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    const submissions = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("http://drawing-qa.test/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === "/drawings") {
        return route.fulfill({ contentType: "text/html", body: fs.readFileSync(path.join(root, "app/static/drawings.html"), "utf8") });
      }
      if (url.pathname.startsWith("/static/")) {
        const file = path.join(root, "app/static", path.basename(url.pathname));
        return route.fulfill({ contentType: file.endsWith(".css") ? "text/css" : "application/javascript", body: fs.readFileSync(file) });
      }
      if (url.pathname === "/api/drawings/import/preview") {
        return route.fulfill({ json: { token: "a".repeat(32), items: previewItems, scanned_files: previewItems.length } });
      }
      if (url.pathname === "/api/drawings/import/confirm") {
        submissions.push(route.request().postDataJSON());
        if (rejectFirst && submissions.length === 1) {
          return route.fulfill({ status: 400, json: { detail: "请核对文件后重试" } });
        }
        const results = previewItems.map((item) => ({ ...item,
          status: { keep: item.import_status, new: "新增", upgrade: "升版", skip: "跳过" }[submissions.at(-1).decisions[item.row_id]] }));
        return route.fulfill({ json: { items: results,
          imported_files: results.filter((item) => item.status === "新增").length,
          skipped_files: results.filter((item) => item.status === "跳过").length,
          duplicate_files: 0, failed_files: 0 } });
      }
      if (url.pathname === "/api/drawings") return route.fulfill({ json: [] });
      if (url.pathname === "/api/drawing-groups") return route.fulfill({ json: { groups: [] } });
      return route.fulfill({ status: 404, json: { detail: "Unexpected QA request" } });
    });
    await page.goto("http://drawing-qa.test/drawings");
    await page.waitForFunction(() => document.querySelector("#drawingStatusText").textContent.includes("已加载"));
    await page.locator("#drawingImportInput").setInputFiles({ name: "图纸.7z", mimeType: "application/x-7z-compressed", buffer: Buffer.from("isolated fixture") });
    await page.waitForFunction(() => document.querySelector("#drawingImportDialog").open);
    assert.equal(await page.title(), "物料图纸管控系统");
    await run(page, submissions);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

test("each manual choice stays independent and confirmation uses the final selection", async () => {
  await openPreview(async (page, submissions) => {
    const choice = (id) => page.locator(`select[data-import-row="${id}"]`);
    assert.equal(await page.locator("select[data-conflict-group]").count(), 4);
    await choice(0).selectOption("keep");
    assert.equal(await choice(1).inputValue(), "");
    assert.equal(await choice(2).inputValue(), "");
    await choice(1).selectOption("keep");
    assert.equal(await choice(0).inputValue(), "keep");
    await choice(2).selectOption("skip");
    await choice(3).selectOption("keep");
    assert.equal(await choice(2).inputValue(), "skip");
    await page.locator("#drawingImportConfirm").click();
    assert.equal(submissions.length, 0);
    assert.match(await page.locator("#drawingImportResult").innerText(), /只能保留一份/);
    await choice(0).selectOption("skip");
    const tableWidth = await page.locator(".drawing-import-preview table").evaluate((table) => table.getBoundingClientRect().width);
    assert.ok(tableWidth >= 1000, `Review table unexpectedly collapsed to ${tableWidth}px`);
    if (process.env.DRAWING_QA_SCREENSHOT_DIR) {
      fs.mkdirSync(process.env.DRAWING_QA_SCREENSHOT_DIR, { recursive: true });
      await page.screenshot({ path: path.join(process.env.DRAWING_QA_SCREENSHOT_DIR, "conflict-choices-desktop.png") });
    }
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => !document.querySelector("#drawingImportDialog").open);
    assert.deepEqual(submissions[0].decisions, { 0: "skip", 1: "keep", 2: "skip", 3: "keep" });
    assert.match(await page.locator("#drawingStatusText").innerText(), /新增\/升版 2 个.*手动跳过 2 个.*失败\/冲突 0 个/);
  });
});

test("new upgrade and duplicate suggestions are editable and retain automatic defaults", async () => {
  const previewItems = [
    { ...items[0], row_id: "0", status: "新增", import_status: "新增", requires_decision: false, decision_mode: "" },
    { ...items[2], row_id: "1", status: "升版", import_status: "升版", requires_decision: false, decision_mode: "" },
    { ...items[0], row_id: "2", status: "重复", import_status: "新增", requires_decision: false, decision_mode: "", batch_duplicate: true },
  ];
  await openPreview(async (page, submissions) => {
    assert.equal(await page.locator("select[data-import-row]").count(), 3);
    const first = page.locator('select[data-import-row="0"]');
    const second = page.locator('select[data-import-row="1"]');
    const duplicate = page.locator('select[data-import-row="2"]');
    assert.equal(await first.inputValue(), "keep");
    assert.equal(await second.inputValue(), "keep");
    assert.equal(await duplicate.inputValue(), "skip");
    await first.selectOption("skip");
    await second.selectOption("skip");
    await duplicate.selectOption("keep");
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => !document.querySelector("#drawingImportDialog").open);
    assert.deepEqual(submissions[0].decisions, { 0: "skip", 1: "skip", 2: "keep" });
  }, { previewItems });
});

async function pasteActions(page, row, text) {
  await page.locator(`select[data-import-row="${row}"]`).evaluate((select, value) => {
    select.focus();
    const data = new DataTransfer();
    data.setData("text/plain", value);
    select.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  }, text);
}

test("all importable rows allow new or upgrade regardless of automatic suggestion", async () => {
  const previewItems = [
    { ...items[0], row_id: "0", status: "新增", import_status: "新增", requires_decision: false },
    { ...items[2], row_id: "1", status: "升版", import_status: "升版", requires_decision: false },
  ];
  await openPreview(async (page, submissions) => {
    for (const id of [0, 1]) {
      assert.deepEqual(await page.locator(`select[data-import-row="${id}"] option`).evaluateAll(nodes => nodes.map(node => node.value)), ["keep", "new", "upgrade", "skip"]);
    }
    await pasteActions(page, "0", "升版\r\n新增\r\n");
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "upgrade");
    assert.equal(await page.locator('select[data-import-row="1"]').inputValue(), "new");
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => !document.querySelector("#drawingImportDialog").open);
    assert.deepEqual(submissions[0].decisions, { 0: "upgrade", 1: "new" });
  }, { previewItems });
});

test("automatic choice labels can be pasted back and batch new upgrade are supported", async () => {
  await openPreview(async (page) => {
    await pasteActions(page, "0", "按识别结果（新增）\n按识别结果");
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "keep");
    assert.equal(await page.locator('select[data-import-row="1"]').inputValue(), "keep");
    await page.locator('select[data-import-row="0"]').focus();
    await page.locator("#drawingImportBulkAction").selectOption("upgrade");
    await page.locator("#drawingImportApply").click();
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "upgrade");
    await page.locator("#drawingImportBulkAction").selectOption("new");
    await page.locator("#drawingImportApply").click();
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "new");
  });
});

test("failed suggestions do not hide manual options", async () => {
  await openPreview(async (page) => {
    const choice = page.locator('select[data-import-row="0"]');
    assert.deepEqual(await choice.locator('option').evaluateAll(nodes => nodes.map(node => node.value)), ["keep", "new", "upgrade", "skip"]);
    await pasteActions(page, "0", "升版");
    assert.equal(await choice.inputValue(), "upgrade");
  }, { previewItems: [{ ...items[0], row_id: "0", status: "导入失败", import_status: undefined, requires_decision: false }] });
});

test("pasting an action column fills down without clearing the row after the pasted range", async () => {
  await openPreview(async (page, submissions) => {
    await page.locator('select[data-import-row="3"]').selectOption("keep");
    await pasteActions(page, "0", "新增\r\n跳过\r\n");
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "new");
    assert.equal(await page.locator('select[data-import-row="1"]').inputValue(), "skip");
    assert.equal(await page.locator('select[data-import-row="2"]').inputValue(), "");
    assert.equal(await page.locator('select[data-import-row="3"]').inputValue(), "keep");
    await pasteActions(page, "2", "跳过\r\n保留此文件");
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => !document.querySelector("#drawingImportDialog").open);
    assert.deepEqual(submissions[0].decisions, { 0: "new", 1: "skip", 2: "skip", 3: "keep" });
  });
});

test("invalid or oversized pasted ranges are rejected without applying partial changes", async () => {
  await openPreview(async (page) => {
    await pasteActions(page, "0", "跳过\n拼写错误");
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "");
    assert.match(await page.locator("#drawingImportResult").innerText(), /无法识别/);
    await pasteActions(page, "3", "跳过\n跳过");
    assert.equal(await page.locator('select[data-import-row="3"]').inputValue(), "");
    assert.match(await page.locator("#drawingImportResult").innerText(), /超出/);
  });
});

test("copied full review list can be edited in Excel and pasted back even when reordered", async () => {
  await openPreview(async (page) => {
    await page.evaluate(() => {
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (text) => { window.qaCopied = text; } } });
    });
    await page.locator("#drawingImportCopy").click();
    await page.waitForFunction(() => typeof window.qaCopied === "string");
    const rows = (await page.evaluate(() => window.qaCopied)).split("\r\n").map((line) => line.split("\t"));
    assert.equal(rows.length, 5);
    assert.equal(rows[0][4], "处理方式");
    assert.equal(rows[1][4], "");
    for (let i = 1; i < rows.length; i++) rows[i][4] = i % 2 ? "跳过" : "新增";
    const reordered = [rows[0], ...rows.slice(1).reverse()].map((row) => row.join("\t")).join("\r\n");
    await pasteActions(page, "0", reordered);
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "skip");
    assert.equal(await page.locator('select[data-import-row="1"]').inputValue(), "new");
    assert.equal(await page.locator('select[data-import-row="2"]').inputValue(), "skip");
    assert.equal(await page.locator('select[data-import-row="3"]').inputValue(), "new");
  });
});

test("drag-selected rows can receive a bulk action without changing other rows", async () => {
  await openPreview(async (page) => {
    const first = await page.locator('#drawingImportRows tr[data-import-row-id="0"] td').first().boundingBox();
    const second = await page.locator('#drawingImportRows tr[data-import-row-id="1"] td').first().boundingBox();
    await page.mouse.move(first.x + 10, first.y + first.height / 2);
    await page.mouse.down();
    await page.mouse.move(second.x + 10, second.y + second.height / 2, { steps: 5 });
    await page.mouse.up();
    assert.match(await page.locator("#drawingImportSelection").innerText(), /已选 2 行/);
    await page.locator("#drawingImportBulkAction").selectOption("skip");
    await page.locator("#drawingImportApply").click();
    assert.equal(await page.locator('select[data-import-row="0"]').inputValue(), "skip");
    assert.equal(await page.locator('select[data-import-row="1"]').inputValue(), "skip");
    assert.equal(await page.locator('select[data-import-row="2"]').inputValue(), "");
    assert.equal(await page.locator('select[data-import-row="3"]').inputValue(), "");
  });
});

test("undecided files block confirmation; all-skip and server rejection can be corrected without reuploading", async () => {
  await openPreview(async (page, submissions) => {
    await page.locator("#drawingImportConfirm").click();
    assert.match(await page.locator("#drawingImportResult").innerText(), /请先选择/);
    assert.equal(submissions.length, 0);
    for (const id of [0, 1, 2, 3]) await page.locator(`select[data-import-row="${id}"]`).selectOption("skip");
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => document.querySelector("#drawingImportResult").textContent.includes("请核对文件后重试"));
    assert.equal(await page.locator("#drawingImportDialog").isVisible(), true);
    assert.equal(await page.locator("#drawingImportConfirm").isEnabled(), true);
    await page.locator("#drawingImportConfirm").click();
    await page.waitForFunction(() => !document.querySelector("#drawingImportDialog").open);
    assert.equal(submissions.length, 2);
    assert.match(await page.locator("#drawingStatusText").innerText(), /新增\/升版 0 个.*手动跳过 4 个/);
  }, { rejectFirst: true });
});

test("cancelling conflict review never submits an import", async () => {
  await openPreview(async (page, submissions) => {
    await page.locator('select[data-import-row="0"]').selectOption("keep");
    await page.locator("#drawingImportCancel").click();
    assert.equal(await page.locator("#drawingImportDialog").isVisible(), false);
    assert.equal(submissions.length, 0);
    assert.match(await page.locator("#drawingStatusText").innerText(), /图纸库未修改/);
  });
});
