const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const target = new URL(process.argv[2]);
assert.equal(target.hostname, "127.0.0.1");
assert.ok(Number(target.port) >= 49152, "Use the isolated demand test server, not production");
const fixture = new URL("/__qa/table-reorder", target).href;

function fixtureHtml(rows, columns) {
  const cells = (n, tag, value) => Array.from({ length: n }, (_, i) => `<${tag}>${value(i)}</${tag}>`).join("");
  return `<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/static/styles.css">
    <table data-table-reorder-columns data-table-column-key="qa-table-${rows}"
      data-table-tools-disabled-columns="0" data-table-grouped="1"
      data-initial-column-widths="${Array(columns).fill(62).join(",")}">
      <thead><tr>${cells(columns, "th", j => `Field ${j}`)}</tr></thead><tbody>
      <tr data-table-group-row><td colspan="${columns}">Group</td></tr>
      ${Array.from({ length: rows }, (_, i) => `<tr>${cells(columns, "td", j => `${i}:${j}`)}</tr>`).join("")}
      </tbody></table><script src="/static/table_tools.js"></script>`;
}

async function bench(browser, count, throttle = 1) {
  const page = await browser.newPage({ viewport: { width: 1600, height: 850 } });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: throttle });
  let networkCalls = 0;
  page.on("request", () => { networkCalls += 1; });
  await page.route(fixture, route => route.fulfill({ contentType: "text/html", body: fixtureHtml(count, 24) }));
  await page.goto(fixture);
  await page.locator('table[data-table-tools-ready="1"]').waitFor();
  if ((count + 1) * 24 > 1320) {
    assert.equal(await page.locator("th [draggable=true]").count(), 0);
    assert.equal(await page.locator("th .table-filter-btn").count(), 23);
    await page.close();
    return { rows: count, columns: 24, reorder: "disabled above limit", filters: "enabled" };
  }
  const startRequests = networkCalls;
  const stats = await page.evaluate(async () => {
    const table = document.querySelector("table");
    const header = table.tHead.rows[0];
    const times = [];
    let previews = 0;
    for (let i = 0; i < 65; i += 1) {
      const from = header.cells[i % 21 + 1];
      const to = header.cells[i % 2 ? 1 : 23];
      if (from === to) continue;
      const expected = from.dataset.columnIndex;
      const index = to.cellIndex;
      const dataTransfer = new DataTransfer();
      const event = type => new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer });
      from.querySelector(".table-filter-title").dispatchEvent(event("dragstart"));
      for (let j = 0; j < 10; j += 1) {
        to.dispatchEvent(event("dragover"));
        previews += 1;
      }
      if (header.cells[index] !== to) throw new Error("Drag preview moved columns");
      const start = performance.now();
      to.dispatchEvent(event("drop"));
      table.getBoundingClientRect();
      const elapsed = performance.now() - start;
      if (header.cells[index].dataset.columnIndex !== expected) throw new Error("Drop did not move column");
      if (table.tBodies[0].rows[1].cells[index].textContent !== "0:" + expected) throw new Error("Cells drifted from headers");
      if (table.tBodies[0].rows[0].cells[0].colSpan !== 24) throw new Error("Group header changed");
      if (i >= 5) times.push(elapsed);
      await new Promise(requestAnimationFrame);
    }
    times.sort((a, b) => a - b);
    return { drags: times.length, previews, p95: times[Math.ceil(times.length * 0.95) - 1], max: times.at(-1) };
  });
  assert.equal(networkCalls - startRequests, 0);
  const original = await page.locator("thead th").evaluateAll(nodes => nodes.map(node => node.dataset.columnIndex));
  await page.reload();
  assert.deepEqual(await page.locator("thead th").evaluateAll(nodes => nodes.map(node => node.dataset.columnIndex)), original);
  assert.ok(stats.p95 <= (throttle === 1 ? 25 : 60) && stats.max < 150, JSON.stringify(stats));
  await page.close();
  return { rows: count, columns: 24, cpu: throttle, ...stats, networkCalls: 0 };
}

async function demand(browser) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 820 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(new URL("/material-requisition", target).href);
  await page.getByRole("button", { name: "保存新增行", exact: true }).waitFor();
  const y = await page.locator(".demand-approval-toolbar button").evaluateAll(nodes => nodes.map(el => Math.round(el.getBoundingClientRect().top)));
  assert.equal(new Set(y).size, 1, JSON.stringify(y));
  const drafts = page.locator("[data-demand-draft-row]");
  assert.equal(await drafts.count(), 10);
  const gridLook = await drafts.first().locator("td").nth(4).evaluate(cell => {
    const border = getComputedStyle(cell);
    const input = getComputedStyle(cell.querySelector("input"));
    return [border.borderRightWidth, border.borderBottomWidth, input.borderRadius, input.height];
  });
  assert.deepEqual(gridLook, ["1px", "1px", "0px", "31px"]);
  const textAreaLook = await drafts.first().locator("textarea").first().evaluate(editor => {
    const style = getComputedStyle(editor);
    return [style.borderRadius, style.borderTopColor, style.height];
  });
  assert.deepEqual(textAreaLook, ["0px", "rgba(0, 0, 0, 0)", "31px"]);
  await drafts.first().getByRole("textbox", { name: /需求人/ }).fill("QA1");
  await drafts.nth(1).getByRole("textbox", { name: /需求人/ }).fill("QA2");
  await drafts.first().locator("[data-demand-draft-drag]").dragTo(drafts.nth(1).locator("td").nth(2));
  assert.equal(await drafts.first().getByRole("textbox", { name: /需求人/ }).inputValue(), "QA2");
  const code = page.locator("th .table-filter-title").getByText("物料代码", { exact: true });
  await code.dragTo(page.locator("th .table-filter-title").getByText("需求人", { exact: true }));
  assert.equal(await drafts.first().locator("[data-demand-draft-field=material_code]").evaluate(el => el.closest("td").cellIndex), 3);
  const keepSelection = page.getByRole("button", { name: "清空单元格", exact: true });
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  const requester = index => drafts.nth(index).getByRole("textbox", { name: /需求人/ });
  const start = await requester(1).boundingBox();
  const end = await requester(0).boundingBox();
  await page.mouse.move(start.x + 10, start.y + 12);
  await page.mouse.down();
  await page.mouse.move(end.x + 10, end.y + 12, { steps: 8 });
  await page.mouse.up();
  assert.equal(await page.locator("td.excel-cell-selected").count(), 2);
  await page.keyboard.press("Control+c");
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), "QA2\r\nQA1");
  await page.keyboard.press("Delete");
  assert.deepEqual([await requester(0).inputValue(), await requester(1).inputValue()], ["", ""]);
  await page.keyboard.press("Control+v");
  assert.deepEqual([await requester(0).inputValue(), await requester(1).inputValue()], ["QA2", "QA1"]);
  await drafts.first().getByRole("textbox", { name: /需求人/ }).click();
  await keepSelection.click();
  assert.equal(await drafts.first().getByRole("textbox", { name: /需求人/ }).inputValue(), "");
  await page.locator("#demandDraftCount").fill("90");
  await page.getByRole("button", { name: "新增行", exact: true }).click();
  assert.equal(await drafts.count(), 100);
  const rowTimes = await page.evaluate(async () => {
    const times = [];
    const body = document.querySelector("[data-demand-grid] tbody");
    for (let i = 0; i < 50; i += 1) {
      const source = body.rows[0];
      const target = body.rows[99];
      const drag = source.querySelector("[data-demand-draft-drag]");
      const dataTransfer = new DataTransfer();
      drag.dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer }));
      const start = performance.now();
      target.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
      body.getBoundingClientRect();
      times.push(performance.now() - start);
      if (body.rows[99] !== source) throw new Error("Draft row not moved");
      await new Promise(requestAnimationFrame);
    }
    return times.sort((a, b) => a - b);
  });
  assert.ok(rowTimes[47] < 50, JSON.stringify({ draftP95: rowTimes[47] }));
  console.log(JSON.stringify({ draftRows: 100, drags: 50, p95: rowTimes[47], max: rowTimes.at(-1) }));
  await page.locator("#demandDraftCount").fill("100");
  await page.getByRole("button", { name: "新增行", exact: true }).click();
  assert.equal(await drafts.count(), 200);
  assert.equal(await page.locator("th [draggable=true]").count(), 0);
  assert.equal(await page.locator("[data-demand-draft-drag]").count(), 200);
  const largeDraftMove = await page.evaluate(() => {
    const body = document.querySelector("[data-demand-grid] tbody");
    const from = body.rows[0];
    const to = body.rows[199];
    const dataTransfer = new DataTransfer();
    from.querySelector("[data-demand-draft-drag]").dispatchEvent(new DragEvent("dragstart", { bubbles: true, dataTransfer }));
    const start = performance.now();
    to.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
    body.getBoundingClientRect();
    if (body.rows[199] !== from) throw new Error("Draft row did not move at the 200-row limit");
    return performance.now() - start;
  });
  console.log(JSON.stringify({ draftRows: 200, dropMs: largeDraftMove }));
  assert.ok(largeDraftMove < 150, JSON.stringify({ largeDraftMove }));
  await page.getByRole("button", { name: "分享页需求", exact: true }).click();
  assert.equal(await page.locator("[data-table-group-row]").count(), 1);
  let requestCount = 0;
  page.on("request", request => { if (new URL(request.url()).pathname.startsWith("/api/")) requestCount++; });
  const items = page.locator("[data-demand-item-row]");
  const savedOrder = () => items.evaluateAll(rows => rows.map(row => row.dataset.demandItemRow));
  const initialOrder = await savedOrder();
  assert.ok(initialOrder.length >= 2);
  const beforeDrag = requestCount;
  await items.first().locator("[data-demand-item-drag]").dragTo(items.nth(1).locator("td").nth(2));
  assert.deepEqual(await savedOrder(), [initialOrder[1], initialOrder[0], ...initialOrder.slice(2)]);
  assert.equal(requestCount, beforeDrag);
  await page.reload();
  await page.getByRole("button", { name: "分享页需求", exact: true }).click();
  await items.first().waitFor();
  assert.deepEqual(await savedOrder(), [initialOrder[1], initialOrder[0], ...initialOrder.slice(2)]);
  await page.getByRole("button", { name: "物料代码 筛选和排序", exact: true }).click();
  await page.locator(".table-filter-search").fill("GRID-2");
  await page.locator("[data-apply]").click();
  assert.equal(await page.locator("[data-demand-item-row]").count(), 1);
  assert.equal(await page.getByText("GRID-2", { exact: true }).count(), 1);
  const saved = page.locator("[data-demand-item-row]").first();
  const kind = saved.locator('[data-demand-grid-field="demand_kind"]');
  assert.equal((await kind.textContent()).trim(), "生产");
  for (const value of ["售后", ""]) {
    await kind.press("F2");
    await Promise.all([
      page.waitForResponse(response => response.request().method() === "PATCH" &&
        new URL(response.url()).pathname === "/api/demand-requests/grid" && response.ok()),
      kind.locator("select").selectOption(value),
    ]);
    await page.getByText("已保存 1 个单元格", { exact: true }).waitFor();
    assert.equal((await kind.textContent()).trim(), value || "生产");
  }
  await page.getByRole("button", { name: "手工录入", exact: true }).click();
  const draft = drafts.first();
  await draft.locator('[data-demand-draft-field="project"]').fill("P-QA");
  await draft.locator('[data-demand-draft-field="spec"]').fill("DEMO-MECH-91-1042B");
  const defaultOption = (row, field) => row.locator(`[data-demand-draft-field="${field}"] option[value=""]`);
  await page.waitForFunction(() => document.querySelector('[data-demand-draft-field="is_custom"] option[value=""]').textContent === "是");
  assert.equal(await defaultOption(draft, "demand_kind").textContent(), "生产");
  assert.equal(await defaultOption(draft, "is_custom").textContent(), "是");
  const headers = await page.locator("[data-demand-grid] .table-filter-title").allTextContents();
  for (const label of ["Product name", "Product description", "Brand"]) assert.ok(headers.includes(label));
  assert.deepEqual(errors, []);
  await page.close();
}

async function share(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 860 } });
  const requests = [];
  await page.route(/\/api\/materials\?/, route => {
    const query = new URL(route.request().url()).searchParams;
    requests.push(query);
    const code = query.get("page") === "2" ? "QA-SECOND" : "QA-FIRST";
    return route.fulfill({ json: query.has("option_column") ? { values: ["QA-FIRST", "QA-SECOND"] } : {
      rows: [{ code, name: "QA Material", spec: "QA-SPEC", material_status: "使用中", unit: "个" }],
      page: Number(query.get("page") || 1), page_size: 50, pages: 2, total: 51,
    } });
  });
  await page.goto(new URL("/material-share", target).href);
  const table = page.locator(".share-material-workbench-table");
  await table.waitFor();
  const notice = page.locator("#shareUpdateNotice[open]");
  if (await notice.isVisible()) await notice.getByRole("button", { name: "知道了" }).click();
  const names = table.locator("thead th .table-filter-title");
  const before = await names.allTextContents();
  const from = names.nth(2);
  const to = names.nth(1);
  const count = requests.length;
  await from.dragTo(to);
  const after = await names.allTextContents();
  assert.equal(after[1], before[2]);
  assert.equal(after[2], before[1]);
  assert.equal(requests.length, count);
  assert.ok(await table.locator("tbody td").nth(2).textContent().then(text => text.includes("QA-FIRST")));
  await page.getByRole("button", { name: "下一页", exact: true }).click();
  await table.getByText("QA-SECOND", { exact: true }).waitFor();
  assert.deepEqual(await names.allTextContents(), after);
  await table.getByRole("button", { name: before[1] + " 筛选和排序", exact: true }).click();
  await page.locator(".table-filter-search").waitFor();
  assert.equal(requests.at(-1).get("option_column"), "code");
  await page.locator(".table-filter-search").fill("QA-SECOND");
  await Promise.all([
    page.waitForResponse(response => new URL(response.url()).searchParams.has("column_filters")),
    page.locator("[data-apply]").click(),
  ]);
  assert.deepEqual(JSON.parse(requests.at(-1).get("column_filters")), { code: ["QA-SECOND"] });
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ channel: "msedge" });
  try {
    await demand(browser);
    console.log("Demand UI: one-row layout at 1280px, actual row and column drags, clearing, grouped remote filter passed");
    await share(browser);
    console.log("Share UI: actual column drag, no drag API request, persisted across pagination, filter uses original field");
    for (const [count, cpu] of [[54, 1], [54, 4], [300, 1]]) console.log(JSON.stringify(await bench(browser, count, cpu)));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
