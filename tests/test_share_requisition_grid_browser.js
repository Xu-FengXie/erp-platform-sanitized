const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const origin = new URL(process.argv[2]);
assert.equal(origin.hostname, "127.0.0.1");
assert.ok(Number(origin.port) >= 49152, "Use the isolated demand fixture server");

(async () => {
  const browser = await chromium.launch({ channel: "msedge" });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    const suggestions = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      const pathname = new URL(request.url()).pathname;
      if (/classif|suggest\/materials\/batch/.test(pathname)) suggestions.push(pathname);
    });
    page.on("response", async response => {
      if (!response.ok() && response.url().includes("/export-purchase-template")) {
        console.error("Export response:", response.status(), await response.text());
      }
    });
    const shareUrl = new URL("/material-share", origin).href;
    await page.goto(shareUrl);
    const updateNotice = page.getByRole("dialog", { name: "更新公告" });
    assert.ok(await updateNotice.isVisible(), "first visit shows the current update");
    assert.match(await updateNotice.textContent(), /请购单预览.*取消/);
    await updateNotice.getByRole("button", { name: "知道了" }).click();
    await updateNotice.waitFor({ state: "hidden" });
    await page.reload();
    assert.equal(await updateNotice.isVisible(), false, "same release is not shown again");
    await page.getByRole("button", { name: "更新公告", exact: true }).click();
    await updateNotice.waitFor();
    await page.keyboard.press("Escape");
    await updateNotice.waitFor({ state: "hidden" });
    assert.equal(await page.locator("#sharePreviewBtn, #sharePurchasePreviewDialog").count(), 0);
    const [guide] = await Promise.all([
      page.waitForEvent("popup"),
      page.getByRole("link", { name: "使用手册", exact: true }).click(),
    ]);
    await guide.getByRole("heading", { name: "物料请购流程" }).waitFor();
    assert.ok(await guide.getByText("导出不会提交需求", { exact: false }).isVisible());
    assert.equal(await guide.getByRole("link", { name: "返回物料请购" }).getAttribute("href"), "/material-share");
    await guide.close();
    const phone = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await phone.goto(shareUrl);
    const phoneNotice = phone.getByRole("dialog", { name: "更新公告" });
    await phoneNotice.waitFor();
    const noticeBox = await phoneNotice.boundingBox();
    assert.ok(noticeBox.x >= 0 && noticeBox.x + noticeBox.width <= 390);
    await phoneNotice.getByRole("button", { name: "知道了" }).click();
    await phoneNotice.waitFor({ state: "hidden" });
    await phone.close();
    const rows = page.locator("#shareBatchRows > tr");
    await rows.first().waitFor();
    assert.equal(await rows.count(), 10);
    const headers = await page.locator("[data-share-grid] thead th").allTextContents();
    assert.deepEqual(headers.slice(1).map(text => text.trim()), [
      "序号", "物料代码", "物料名称", "规格型号", "描述", "品牌", "单位", "数量",
      "期望交期", "项目", "备注", "新增编码", "代购", "Product name",
      "Product description", "Brand", "物料属性",
    ]);
    assert.deepEqual(await rows.locator("[data-share-row-number]").allTextContents(), Array.from({ length: 10 }, (_, i) => String(i + 1)));
    const search = page.locator("#shareMaterialSearch");
    await search.fill("1.QA.001");
    const result = page.locator("#shareMaterialTable").getByText("QA known material", { exact: true });
    await result.waitFor();
    const fold = page.getByRole("button", { name: "收起物料查询" });
    const panel = page.locator(".share-material-query-panel");
    const expandedHeight = (await panel.boundingBox()).height;
    await fold.click();
    assert.equal(await search.isVisible(), false);
    assert.equal(await result.isVisible(), false);
    assert.ok((await panel.boundingBox()).height < expandedHeight);
    assert.ok(await rows.first().isVisible());
    await page.getByRole("button", { name: "展开物料查询" }).click();
    assert.equal(await search.inputValue(), "1.QA.001");
    assert.ok(await result.isVisible());
    assert.equal(await page.locator("#shareBatchRows input[placeholder]").count(), 0);
    assert.equal(await rows.first().locator('input[name="project_code"]').inputValue(), "");
    const category = rows.first().locator(".category-dropdown-toggle");
    assert.equal(await rows.first().locator(".category-dropdown-input").isVisible(), false);
    await page.locator("#shareApplicantName").hover();
    assert.equal(await category.evaluate(element => getComputedStyle(element).opacity), "0");
    const codeCell = rows.first().locator('input[name="material_code"]');
    const width = await codeCell.evaluate(element => element.getBoundingClientRect().width);
    await codeCell.hover();
    assert.equal(await category.evaluate(element => getComputedStyle(element).opacity), "1");
    assert.equal(await codeCell.evaluate(element => element.getBoundingClientRect().width), width);
    await category.click();
    await rows.first().locator(".category-dropdown-popover").waitFor();
    await page.locator("#shareApplicantName").click();
    assert.equal(await rows.first().locator(".category-dropdown-popover").isVisible(), false);
    const removeRows = page.getByRole("button", { name: "删除选中行", exact: true });
    await rows.last().getByRole("checkbox", { name: "选择此行" }).check();
    await removeRows.click();
    assert.equal(await rows.count(), 9);
    assert.equal(await page.locator("#sharePasteSuggestText, #shareCheckSpecsBtn").count(), 0);
    assert.equal(await page.getByRole("button", { name: "申请查询", exact: true }).count(), 0);
    const first = rows.first();
    assert.equal(await first.locator("td").count(), 18);
    const fields = locator => name => locator.locator(`[name="${name}"]:not([type=hidden])`);
    const field = fields(first);
    await field("material_code").evaluate(input => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", "物料名称\t规格型号\t英文描述\r\nQA Part\tSPEC-QA\tManual English");
      input.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
    });
    await page.getByText(/规格型号已存在：1\.QA\.001/).waitFor();
    assert.equal(await rows.count(), 10, "Deleted reserve slot must not be replenished by paste");
    assert.equal(await field("spec").getAttribute("aria-invalid"), "true");
    await page.waitForFunction(() => document.querySelector('#shareBatchRows [name="product_name"]').value === "QA Part");
    assert.equal(await field("product_desc_en").inputValue(), "Manual English");

    await page.getByRole("spinbutton", { name: "新增行数" }).fill("3");
    await page.getByRole("button", { name: "新增行", exact: true }).click();
    assert.equal(await rows.count(), 13);
    const second = fields(rows.nth(1));
    await second("new_code_flag").selectOption("是");
    await second("name").fill("QA Second");
    await second("spec").fill(" spec-qa ");
    await page.getByText(/第 1、2 行新增物料规格型号重复/).waitFor();
    assert.equal(await second("spec").getAttribute("aria-invalid"), "true");
    await rows.nth(1).getByRole("checkbox", { name: "选择此行" }).check();
    await removeRows.click();
    assert.equal(await rows.nth(1).locator("[data-share-row-number]").textContent(), "2");
    await field("spec").fill("QA-NEW-STAR-001");
    await page.waitForFunction(() => !document.querySelector('#shareBatchRows [name="spec"]').hasAttribute("aria-invalid"));
    await page.locator("#shareApplicantName").fill("QA Requester");
    await page.getByRole("checkbox", { name: "是否加急" }).check();
    const project = page.locator('#shareProjectOptions option[value="Grid QA"]');
    await project.waitFor({ state: "attached" });
    await field("project_code").fill("P-QA");
    await field("project_code").press("Tab");
    assert.equal(await field("project_code").inputValue(), "Grid QA");
    await field("quantity").fill("3");
    page.on("dialog", dialog => dialog.accept());
    const deliveryDate = field("required_date");
    await deliveryDate.fill("2026/2/30");
    await page.getByRole("button", { name: "提交需求单", exact: true }).click();
    assert.equal(await deliveryDate.getAttribute("aria-invalid"), "true");
    assert.match(await page.locator("#shareBatchStatus").textContent(), /期望交期/);
    assert.equal(await deliveryDate.inputValue(), "2026/2/30");
    await deliveryDate.fill("2026/12/9");
    await deliveryDate.press("Tab");
    assert.equal(await deliveryDate.inputValue(), "2026-12-09");
    assert.equal(await second("required_date").inputValue(), "2026-12-09");
    const calendar = first.locator("[data-share-delivery-calendar]");
    await calendar.fill("2026-12-10");
    assert.equal(await deliveryDate.inputValue(), "2026-12-10");
    await deliveryDate.fill("2026/12/11");
    const [download, exportRequest] = await Promise.all([
      page.waitForEvent("download", { timeout: 8000 }),
      page.waitForRequest(request => request.url().includes("/export-purchase-template")),
      page.locator("#shareExportSuggestBtn").click(),
    ]);
    assert.match(download.suggestedFilename(), /^请购单-QA Requester-\d{8}-\d{4}\.xlsx$/);
    assert.match(exportRequest.postDataJSON().items[0].remark, /加急/);
    assert.equal(exportRequest.postDataJSON().items[0].required_date, "2026-12-11");
    const [submission] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === "/api/public/demand-requests" &&
        response.request().method() === "POST"),
      page.getByRole("button", { name: "提交需求单", exact: true }).click(),
    ]);
    assert.equal(submission.status(), 200, await submission.text());
    assert.equal((await submission.json()).new_material_summary, "已同步");
    assert.equal(submission.request().postDataJSON().items.length, 1);
    const payload = submission.request().postDataJSON();
    assert.equal(payload.items[0].suggested_code, "");
    assert.equal(payload.items[0].required_date, "2026-12-11");
    assert.match(payload.remark, /加急/);
    assert.match(payload.items[0].remark, /加急/);
    assert.deepEqual(errors, []);
    assert.deepEqual(suggestions, []);
    await page.reload();
    await rows.first().waitFor();
    await field("material_code").evaluate(input => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", Array.from({ length: 12 }, () =>
        ["1.QA.001", "", "", "", "", "", "2", "2026-12-10", "P-QA"].join("\t")).join("\n"));
      input.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
    });
    await page.getByText("已粘贴 12 行请购明细。").waitFor();
    assert.equal(await rows.count(), 22);
    assert.equal(await rows.nth(11).locator('[name="name"]').inputValue(), "QA known material");
    assert.equal(await rows.nth(11).locator('[name="quantity"]').inputValue(), "2");
    assert.equal(await rows.nth(11).locator('[name="project_code"]').inputValue(), "Grid QA");
    assert.equal(await rows.nth(11).locator('[name="required_date"]').inputValue(), "2026-12-10");
    assert.equal(await rows.nth(12).locator('[name="material_code"]').inputValue(), "");
    const startInput = first.locator('[name="name"]');
    const endInput = rows.nth(1).locator('[name="spec"]');
    await startInput.scrollIntoViewIfNeeded();
    await endInput.scrollIntoViewIfNeeded();
    const start = await startInput.boundingBox();
    const end = await endInput.boundingBox();
    await page.mouse.move(start.x + 20, start.y + 12);
    await page.mouse.down();
    await page.mouse.move(end.x + 20, end.y + 12, { steps: 8 });
    await page.mouse.up();
    const range = page.locator("#shareBatchRows .excel-cell-selected");
    assert.equal(await range.count(), 4);
    await rows.nth(2).locator('[name="spec"]').click({ modifiers: ["Shift"] });
    assert.equal(await range.count(), 6);
    const border = await range.first().evaluate(cell => {
      const style = getComputedStyle(cell);
      return [style.borderRightWidth, style.borderBottomWidth];
    });
    assert.deepEqual(border, ["1px", "1px"]);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await first.evaluate(row => getComputedStyle(row).display), "table-row");
    await page.reload();
    await rows.first().waitFor();
    await page.getByRole("button", { name: "收起物料查询" }).click();
    const [heading, toggle] = await Promise.all([
      page.locator("#shareMaterialTitle").boundingBox(),
      page.getByRole("button", { name: "展开物料查询" }).boundingBox(),
    ]);
    assert.ok(toggle.x >= heading.x + heading.width && toggle.x + toggle.width <= 390);
    await page.getByRole("checkbox", { name: "全选明细" }).check();
    await removeRows.click();
    assert.equal(await rows.count(), 0);
    await page.getByRole("button", { name: "新增行", exact: true }).click();
    assert.equal(await rows.count(), 1);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    const qty = rows.first().locator('[name="quantity"]');
    const date = rows.first().locator('[name="required_date"]');
    await qty.fill("25");
    await date.fill("2026-12-10");
    await qty.click();
    await page.keyboard.press("Control+c");
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), "25");
    await date.click({ modifiers: ["Shift"] });
    await page.keyboard.press("Control+c");
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), "25\t2026-12-10");
    await page.keyboard.press("Delete");
    assert.deepEqual([await qty.inputValue(), await date.inputValue()], ["", ""]);
    assert.ok(await rows.count(), "Delete must not remove a row");
    await page.keyboard.press("Control+v");
    await page.waitForFunction(() => document.querySelector('#shareBatchRows [name="quantity"]').value === "25");
    assert.equal(await date.inputValue(), "2026-12-10");
    await page.getByRole("button", { name: "新增行", exact: true }).click();
    assert.equal(await second("required_date").inputValue(), "2026-12-10");
    const [from, to] = await Promise.all([qty.boundingBox(), date.boundingBox()]);
    await page.mouse.move(from.x + 10, from.y + 12);
    await page.mouse.down();
    await page.mouse.move(to.x + 10, to.y + 12, { steps: 8 });
    await page.mouse.up();
    await page.keyboard.press("Delete");
    assert.deepEqual([await qty.inputValue(), await date.inputValue()], ["", ""]);
    assert.equal(await second("required_date").inputValue(), "2026-12-10", "Delete does not change unselected rows");
    await field("material_code").fill("1.QA.001");
    await field("material_code").press("Tab");
    await page.waitForFunction(() => document.querySelector("#shareBatchRows tr").dataset.masterBacked === "1");
    await field("name").click();
    await field("name").press("Escape");
    await page.keyboard.press("Delete");
    assert.equal(await field("name").inputValue(), "QA known material", "Master fields remain read-only");
    await field("material_code").click();
    await field("material_code").press("Escape");
    await page.keyboard.press("Delete");
    assert.deepEqual([await field("material_code").inputValue(), await field("name").inputValue()], ["", ""]);

    await page.reload();
    await rows.first().waitFor();
    const grid = page.locator("[data-share-grid]");
    const caption = label => grid.getByText(label, { exact: true }).and(grid.locator(".table-filter-title"));
    const qtyHead = caption("数量");
    const dateHead = caption("期望交期");
    assert.equal(await qtyHead.getAttribute("draggable"), "true");
    await qtyHead.dragTo(dateHead);
    const columnOf = (row, name) => row.locator(`[name="${name}"]`).evaluate(input => input.closest("td").cellIndex);
    assert.equal(await columnOf(rows.first(), "quantity"), await columnOf(rows.first(), "required_date") + 1);
    await field("required_date").evaluate(input => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", "2026-12-10\t23");
      input.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
    });
    await page.waitForFunction(() => document.querySelector('#shareBatchRows [name="quantity"]').value === "23");
    assert.equal(await field("required_date").inputValue(), "2026-12-10");
    await field("remark").fill("QA row one");
    await second("remark").fill("QA row two");
    const dragRow = index => rows.nth(index).locator("[data-share-row-drag]");
    await dragRow(0).dragTo(dragRow(1));
    assert.deepEqual([await field("remark").inputValue(), await second("remark").inputValue()], ["QA row two", "QA row one"]);
    assert.deepEqual([await dragRow(0).textContent(), await dragRow(1).textContent()], ["1", "2"]);
    assert.equal(await second("quantity").inputValue(), "23");
    await second("quantity").click();
    await second("quantity").press("Escape");
    await page.keyboard.press("Delete");
    assert.equal(await second("quantity").inputValue(), "");
    assert.equal(await second("required_date").inputValue(), "2026-12-10");
    await page.getByRole("button", { name: "新增行", exact: true }).click();
    assert.equal(await columnOf(rows.last(), "quantity"), await columnOf(rows.first(), "quantity"));
    for (const row of [field, second]) {
      await row("material_code").fill("1.QA.001");
      await row("material_code").press("Tab");
      await row("spec").waitFor();
      await row("project_code").fill("P-QA");
      await row("project_code").press("Tab");
      await row("required_date").fill("2026-12-10");
    }
    await second("quantity").fill("23");
    await page.locator("#shareApplicantName").fill("QA Reorder");
    const [movedSubmission] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === "/api/public/demand-requests" &&
        response.request().method() === "POST"),
      page.getByRole("button", { name: "提交需求单", exact: true }).click(),
    ]);
    assert.equal(movedSubmission.status(), 200, await movedSubmission.text());
    const movedItems = movedSubmission.request().postDataJSON().items;
    assert.deepEqual(movedItems.map(item => item.remark), ["QA row two", "QA row one"]);
    await page.reload();
    await rows.first().waitFor();
    assert.equal(await columnOf(rows.first(), "quantity"), await columnOf(rows.first(), "required_date") + 1);
    assert.equal(await caption("序号").getAttribute("draggable"), null);
    await page.getByRole("spinbutton", { name: "新增行数" }).fill("100");
    await page.getByRole("button", { name: "新增行", exact: true }).click();
    assert.equal(await qtyHead.getAttribute("draggable"), "false");
    assert.equal(await dragRow(0).getAttribute("draggable"), "true");
    await page.route(shareUrl, async route => {
      const response = await route.fetch();
      const html = (await response.text()).replace(/(id="shareUpdateNotice"[^>]+data-version=")[^"]+/, "$1qa-next-release");
      await route.fulfill({ response, body: html });
    }, { times: 1 });
    await page.reload();
    assert.ok(await updateNotice.isVisible(), "new release is shown even after viewing the old one");
    await page.close();
    console.log("Share requisition: update notice, flat table, master and batch conflicts, XLSX, submission and summary sync passed.");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
