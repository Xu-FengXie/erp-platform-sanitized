const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.join(__dirname, "..");
let browser;
test.before(async () => { browser = await chromium.launch({ headless: true }); });
test.after(async () => { await browser?.close(); });

async function fixture(t, pathname = "/main", { explicitWidths = true } = {}) {
  const context = await browser.newContext({ permissions: ["clipboard-read", "clipboard-write"] });
  t.after(() => context.close());
  const page = await context.newPage();
  const origin = pathname === "/insecure" ? "http://table-tools.test" : "https://table-tools.test";
  await page.route(`${origin}/**`, (route) => {
    const name = new URL(route.request().url()).pathname;
    if (name === "/styles.css" || name === "/table_tools.js") {
      return route.fulfill({ body: fs.readFileSync(path.join(root, "app/static", name.slice(1))),
        contentType: name.endsWith("css") ? "text/css" : "application/javascript" });
    }
    return route.fulfill({ contentType: "text/html", body: `<!doctype html><html><head>
      <link rel="stylesheet" href="/styles.css"><script src="/table_tools.js"></script>
      </head><body><p id="outside">Outside native text</p>
      <table id="fixture" class="admin-table approval-workbench-table" data-table-key="behavior"
        ${explicitWidths ? 'data-initial-column-widths="36,210,190,180"' : ""}
        data-min-column-widths="36,210,190,180" data-table-tools-disabled-columns="0">
        <thead><tr><th data-table-tools-preserve="1" data-table-column-label="Select"><input type="checkbox"></th>
        <th>Suggestion</th><th>Input</th><th>Notes</th></tr></thead>
        <tbody><tr><td><input type="checkbox"></td><td class="suggest-warning-cell"><span>Alpha Beta Gamma</span><div>Delta</div></td>
          <td><input class="table-inline-input" value="Input partial value"></td><td><textarea>Textarea partial value</textarea></td></tr>
        <tr><td><input type="checkbox"></td><td>Second row</td><td>Third value</td><td contenteditable="true">Editable partial value</td></tr>
        <tr hidden><td></td><td>Hidden row</td><td></td><td></td></tr>
        <tr data-table-group-row><td colspan="4">Group row</td></tr></tbody></table>
      <table id="other" data-initial-column-widths="120,160"><thead><tr><th>Code</th><th>Name</th></tr></thead>
        <tbody><tr><td>Other code</td><td>Other name</td></tr></tbody></table></body></html>` });
  });
  await page.goto(`${origin}${pathname}`);
  await page.waitForFunction(() => document.querySelector("#fixture col")?.style.width);
  await page.evaluate(() => new Promise(requestAnimationFrame));
  return page;
}

async function copy(page) {
  await page.keyboard.press("Control+c");
  return page.evaluate(() => navigator.clipboard.readText());
}

test("legacy composite requisition panels select and copy individual fields instead of outer cells", async (t) => {
  const page = await fixture(t);
  await page.locator("#other").evaluate((table) => {
    table.classList.add("batch-suggest-table", "share-batch-table");
    table.style.width = "900px";
    table.querySelector("colgroup")?.remove();
    table.dataset.excelInteraction = "fields";
    table.querySelector("tbody").innerHTML = `<tr><td class="requisition-detail-block requisition-left-block">
      <div class="requisition-field" data-label="Code"><input value="DEMO-MECH-001"></div>
      <div class="requisition-field" data-label="Quantity"><input type="number" value="5"></div>
      <div class="requisition-field" data-label="Project"><select><option>Project Alpha</option></select><input type="hidden" value="PRIVATE"></div>
      </td><td class="requisition-detail-block requisition-right-block"><div class="requisition-field" data-label="Name"><input readonly value="Sample name"></div>
      <div class="requisition-field" data-label="Suggestion"><span>Suggested code</span><span> confidence 95%</span></div></td></tr>`;
  });
  const fields = page.locator("#other .requisition-field");
  for (const [index, expected] of ["DEMO-MECH-001", "5", "Project Alpha", "Sample name", "Suggested code confidence 95%"].entries()) {
    await fields.nth(index).click({ position: { x: 2, y: 2 } });
    assert.equal(await page.locator("#other td.excel-cell-selected").count(), 0);
    assert.equal(await page.locator("#other .excel-field-selected").count(), 1);
    assert.equal(await copy(page), expected);
    const contextCopy = await fields.nth(index).evaluate((field) => {
      const clipboardData = new DataTransfer();
      const event = new ClipboardEvent("copy", { bubbles: true, cancelable: true, clipboardData });
      field.dispatchEvent(event);
      return clipboardData.getData("text/plain");
    });
    assert.equal(contextCopy, expected);
  }
  await selectText(page, "#other [readonly]", 7, 11);
  assert.equal(await copy(page), "name");
  await fields.last().click({ position: { x: 2, y: 2 } });
  await selectText(page, "#other .requisition-right-block .requisition-field:last-child span:first-child", 0, 9);
  assert.equal(await copy(page), "Suggested");
  await page.locator("#fixture tbody tr:first-child td").nth(1).click();
  assert.equal(await page.locator(".excel-field-selected").count(), 0);
  assert.equal(await copy(page), "Alpha Beta GammaDelta");
});

async function selectText(page, selector, start, end) {
  await page.locator(selector).evaluate((element, { start, end }) => {
    element.focus();
    if (element.setSelectionRange) element.setSelectionRange(start, end);
    else {
      const range = document.createRange();
      range.setStart(element.firstChild, start);
      range.setEnd(element.firstChild, end);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }
  }, { start, end });
}

test("plain HTTP cell copy keeps its focus and can be pasted into a native input", async (t) => {
  const page = await fixture(t, "/insecure");
  assert.equal(await page.evaluate(() => window.isSecureContext), false);
  const cell = page.locator("#other td").first();
  await cell.click();
  await page.keyboard.press("Control+c");
  assert.equal(await cell.evaluate(el => document.activeElement === el), true);
  const input = page.locator("#fixture .table-inline-input");
  await input.fill("");
  await input.press("Control+v");
  assert.equal(await input.inputValue(), "Other code");
});

for (const pathname of ["/main", "/share/materials"]) {
  test(`${pathname}: resize respects initial widths but permits compact columns and persists on release`, async (t) => {
    const page = await fixture(t, pathname);
    const widths = () => page.locator("#fixture").evaluate((el) => el.__tableToolsState.columnWidths);
    assert.deepEqual(await widths(), [36, 210, 190, 180]);
    const handle = page.locator("#fixture th").nth(1).locator(".table-resize-handle");
    const box = await handle.boundingBox();
    const originalWidth = (await page.locator("#fixture").boundingBox()).width;
    await page.mouse.move(box.x + 1, box.y + 8);
    await page.mouse.down();
    await page.mouse.move(box.x - 300, box.y + 8, { steps: 6 });
    assert.equal((await widths())[1], 210, "dragging must only update the preview");
    assert.equal((await page.locator("#fixture").boundingBox()).width, originalWidth);
    assert.match(await handle.getAttribute("style"), /translate3d/);
    await page.mouse.up();
    assert.equal((await widths())[1], 32, "design widths must not act as resize floors");
    assert.ok((await page.locator("#fixture th").nth(1).boundingBox()).width < 35);
    await page.reload();
    await page.waitForFunction(() => document.querySelector("#fixture")?.__tableToolsState);
    assert.equal((await widths())[1], 32);
    assert.equal((await widths())[0], 36, "checkbox column keeps its usable width");
  });
}

test("compact input columns contain controls without clipping adjacent cells", async (t) => {
  const page = await fixture(t);
  for (const index of [2, 3]) {
    const box = await page.locator("#fixture th").nth(index).locator(".table-resize-handle").boundingBox();
    await page.mouse.move(box.x + 1, box.y + 8);
    await page.mouse.down();
    await page.mouse.move(box.x - 300, box.y + 8);
    await page.mouse.up();
  }
  const sizes = await page.locator("#fixture tbody tr:first-child").evaluate((row) =>
    [2, 3].map((index) => {
      const cell = row.cells[index];
      const control = cell.firstElementChild;
      const style = getComputedStyle(cell);
      return { width: cell.getBoundingClientRect().width, control: control.getBoundingClientRect().width,
        content: cell.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) };
    }));
  for (const size of sizes) {
    assert.ok(size.width < 35, JSON.stringify(size));
    assert.ok(size.control <= size.content + 1, JSON.stringify(size));
  }
});

test("legacy design hints and unconfigured tables can both shrink below their initial widths", async (t) => {
  const page = await fixture(t, "/legacy", { explicitWidths: false });
  const initial = await page.locator("#fixture").evaluate((el) => el.__tableToolsState.columnWidths);
  assert.ok(initial[1] >= 210);
  await page.locator("#other").evaluate((table) => {
    table.removeAttribute("data-initial-column-widths");
  });
  for (const [selector, index] of [["#fixture", 1], ["#other", 0]]) {
    const box = await page.locator(`${selector} th`).nth(index).locator(".table-resize-handle").boundingBox();
    await page.mouse.move(box.x + 1, box.y + 8);
    await page.mouse.down();
    await page.mouse.move(box.x - 2000, box.y + 8, { steps: 6 });
    await page.mouse.up();
    assert.equal(await page.locator(selector).evaluate((table, index) => table.__tableToolsState.columnWidths[index], index), 32);
  }
});

test("checkbox resizing preserves the checkbox and a canceled selection drag cleans up", async (t) => {
  const page = await fixture(t);
  const box = await page.locator("#fixture th").first().locator(".table-resize-handle").boundingBox();
  await page.mouse.move(box.x + 1, box.y + 8);
  await page.mouse.down();
  await page.mouse.move(box.x - 200, box.y + 8);
  await page.mouse.up();
  assert.equal(await page.locator("#fixture").evaluate((el) => el.__tableToolsState.columnWidths[0]), 36);
  await page.locator("#fixture thead input").check();
  assert.equal(await page.locator("#fixture thead input").isChecked(), true);
  const a = await page.locator("#fixture tbody tr:first-child td").nth(1).boundingBox();
  const b = await page.locator("#fixture tbody tr:nth-child(2) td").nth(2).boundingBox();
  await page.mouse.move(a.x + 12, a.y + 12);
  await page.mouse.down();
  await page.mouse.move(b.x + 12, b.y + 12);
  await page.evaluate(() => document.dispatchEvent(new PointerEvent("pointercancel")));
  assert.equal(await page.locator(".excel-range-dragging").count(), 0);
  await page.mouse.up();
});

test("generic handlers leave custom editor selection and copying to its owner", async (t) => {
  const page = await fixture(t);
  await page.locator("#other td").first().click();
  await page.locator("#fixture").evaluate((table) => {
    table.dataset.excelInteraction = "custom";
  });
  await page.locator("#fixture [contenteditable]").click();
  await selectText(page, "#fixture [contenteditable]", 9, 16);
  assert.equal(await copy(page), "partial");
  assert.equal(await page.locator(".excel-cell-selected").count(), 0);
});

test("public native interaction helpers distinguish controls, native text and ordinary cells", async (t) => {
  const page = await fixture(t);
  const helpers = await page.evaluate(() => {
    const cell = document.querySelector("#other td");
    const input = document.querySelector("#fixture input.table-inline-input");
    const editor = document.querySelector("#fixture [contenteditable]");
    getSelection().removeAllRanges();
    const plain = { copy: TableTools.nativeCopyActive({ target: cell }),
      pointer: TableTools.nativePointerActive({ target: cell }) };
    const controls = [input, editor, document.querySelector("#fixture textarea")].map((target) => ({
      copy: TableTools.nativeCopyActive({ target }), pointer: TableTools.nativePointerActive({ target }),
    }));
    input.focus();
    const focusedEditorCopy = TableTools.nativeCopyActive({ target: document });
    input.blur();
    const range = document.createRange();
    range.selectNodeContents(cell);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    return { plain, controls, focusedEditorCopy, selectedText: TableTools.nativeCopyActive({ target: document }) };
  });
  assert.deepEqual(helpers, { plain: { copy: false, pointer: false },
    controls: Array(3).fill({ copy: true, pointer: true }), focusedEditorCopy: true, selectedText: true });
});

test("header native text copy is not replaced by a stale body range", async (t) => {
  const page = await fixture(t);
  await page.locator("#other td").first().click();
  await selectText(page, "#fixture th:nth-child(2) .table-filter-title", 0, 7);
  assert.equal(await copy(page), "Suggest");
  const intercepted = await page.locator("#fixture th:nth-child(2)").evaluate((header) => {
    const event = new KeyboardEvent("keydown", { key: "c", ctrlKey: true, bubbles: true, cancelable: true });
    header.dispatchEvent(event);
    return event.defaultPrevented;
  });
  assert.equal(intercepted, false);
});

test("mouse drag within a multi-value suggestion copies only the selected substring", async (t) => {
  const page = await fixture(t);
  const points = await page.locator(".suggest-warning-cell span").evaluate((span) => {
    const bounds = (offset) => {
      const range = document.createRange();
      range.setStart(span.firstChild, offset);
      range.collapse(true);
      const rect = range.getBoundingClientRect();
      return { x: rect.x, y: rect.y + rect.height / 2 };
    };
    return [bounds(6), bounds(10)];
  });
  await page.mouse.move(points[0].x, points[0].y);
  await page.mouse.down();
  await page.mouse.move(points[1].x, points[1].y, { steps: 8 });
  await page.mouse.up();
  assert.equal(await page.evaluate(() => getSelection().toString()), "Beta");
  assert.equal(await copy(page), "Beta");
});

test("stale table selection cannot override input, textarea, editable or outside native text", async (t) => {
  const page = await fixture(t);
  for (const [selector, start, end, expected] of [
    ["#fixture input.table-inline-input", 6, 13, "partial"],
    ["#fixture textarea", 9, 16, "partial"],
    ["#fixture [contenteditable]", 9, 16, "partial"],
    ["#outside", 8, 14, "native"],
    [".suggest-warning-cell span", 6, 10, "Beta"],
  ]) {
    await page.locator("#other td").first().click();
    await selectText(page, selector, start, end);
    assert.equal(await copy(page), expected, selector);
    const intercepted = await page.locator(selector).evaluate((element) => {
      const event = new ClipboardEvent("copy", { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
      element.dispatchEvent(event);
      return event.defaultPrevented;
    });
    assert.equal(intercepted, false, "native context-menu copy must also be left alone");
  }
});

test("click copies whole cell, cross-cell drag copies TSV and clicking outside clears stale range", async (t) => {
  const page = await fixture(t);
  const first = page.locator("#fixture tbody tr").nth(0).locator("td").nth(1);
  await first.click();
  assert.equal(await copy(page), "Alpha Beta GammaDelta");
  const a = await first.boundingBox();
  const b = await page.locator("#fixture tbody tr").nth(1).locator("td").nth(2).boundingBox();
  await page.mouse.move(a.x + 12, a.y + 12);
  await page.mouse.down();
  await page.mouse.move(b.x + 12, b.y + 12, { steps: 8 });
  await page.mouse.up();
  assert.equal(await page.locator("#fixture .excel-cell-selected").count(), 4);
  assert.equal(await copy(page), "Alpha Beta GammaDelta\tInput partial value\r\nSecond row\tThird value");
  await page.locator("#outside").click();
  assert.equal(await page.locator("#fixture .excel-cell-selected").count(), 0);
});

async function mergedCodeCell(page) {
  await page.locator("#other tbody tr").evaluate((row) => {
    row.cells[0].innerHTML = '<input class="summary-code-input" value="VISIBLE-CODE">'
      + '<input type="hidden" class="summary-category-input" value="TECHNICAL-CATEGORY">'
      + '<span class="advice">Advice confidence 91%</span>';
    row.cells[1].innerHTML = '<input type="hidden" value="HIDDEN-ONLY"><span>Visible label</span>';
  });
}

test("merged code cells exclude hidden controls from complete-cell and TSV copying", async (t) => {
  const page = await fixture(t);
  await mergedCodeCell(page);
  const cells = page.locator("#other td");
  await cells.first().click({ position: { x: 3, y: 3 } });
  assert.equal(await copy(page), "VISIBLE-CODE");
  const a = await cells.first().boundingBox();
  const b = await cells.nth(1).boundingBox();
  await page.mouse.move(a.x + 3, a.y + 3);
  await page.mouse.down();
  await page.mouse.move(b.x + 3, b.y + 3, { steps: 6 });
  await page.mouse.up();
  assert.equal(await copy(page), "VISIBLE-CODE\tVisible label");
  await selectText(page, "#other .advice", 0, 6);
  assert.equal(await copy(page), "Advice", "native substring takes priority over the old TSV range");
  await selectText(page, "#other .summary-code-input", 0, 7);
  assert.equal(await copy(page), "VISIBLE");
});

test("generic filter values ignore hidden technical controls but retain visible advice and code", async (t) => {
  const page = await fixture(t);
  await mergedCodeCell(page);
  await page.locator("#other th .table-filter-btn").first().click();
  const values = await page.locator(".table-filter-values .table-filter-check span").allTextContents();
  assert.deepEqual(values, ["Advice confidence 91% VISIBLE-CODE"]);
});
