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
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(new URL("/material-requisition", origin).href);
    const drafts = page.locator("[data-demand-draft-row]");
    const field = (name, index = 0) => drafts.nth(index).locator(`[data-demand-draft-field="${name}"]`);
    let releaseTranslation;
    const heldTranslation = new Promise(resolve => { releaseTranslation = resolve; });
    await page.route("**/api/translate/material-fields", async route => {
      const { items } = route.request().postDataJSON();
      if (items.some(item => item.name === "QA Fixture")) await heldTranslation;
      await route.fulfill({ json: { results: items.map(item => ({
        product_name: item.product_name || item.name,
        product_desc_en: item.product_desc_en || item.product_desc,
        brand_en: item.brand_en || item.brand,
      })) } });
    });
    const translation = page.waitForRequest("**/api/translate/material-fields");
    await field("material_name").fill("QA Fixture");
    await field("product_desc").fill("QA Description");
    await field("brand").fill("QA Brand");
    await translation;
    await field("product_desc_en").fill("Manual English");
    releaseTranslation();
    await page.waitForFunction(() => document.querySelector('[data-demand-draft-field="brand_en"]').value === "QA Brand");
    assert.equal(await field("product_name").inputValue(), "QA Fixture");
    assert.equal(await field("product_desc_en").inputValue(), "Manual English");
    await field("material_name").fill("QA Holder");
    await page.waitForFunction(() => document.querySelector('[data-demand-draft-field="product_name"]').value === "QA Holder");
    await field("material_name").fill("");
    assert.equal(await field("product_name").inputValue(), "");

    await field("spec").fill("SPEC-QA");
    await page.getByText(/规格型号已存在.*1\.QA\.001/).waitFor();
    assert.equal(await field("spec").getAttribute("aria-invalid"), "true");
    await field("spec").fill("NEW-X");
    await field("spec", 1).evaluate(input => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", "ｎｅｗ-x\tQA Pasted Description");
      input.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
    });
    await page.getByText(/第 1、2 行新增物料规格型号重复/).waitFor();
    assert.equal(await field("spec", 1).getAttribute("aria-invalid"), "true");
    await field("spec", 1).fill("NEW-Y");
    await page.waitForFunction(() => !document.querySelector('[data-demand-draft-field="spec"]').hasAttribute("aria-invalid"));
    const pickCategory = async row => {
      await row.locator('[data-demand-draft-field="material_code"]').hover();
      await row.getByRole("button", { name: "展开逐级分类" }).click();
      for (const name of ["QA Root", "QA Components", "QA Fixtures"]) {
        await row.getByRole("option", { name: new RegExp(name) }).click();
      }
      await row.locator(".category-dropdown-popover").waitFor({ state: "hidden" });
      assert.equal(await row.locator('[data-demand-draft-field="material_code"]').inputValue(), "1.QA.07");
      assert.equal(await row.locator("[data-demand-draft-status]").textContent(), "新物料");
    };
    await pickCategory(drafts.first());
    await field("material_code").fill("1.QA.001");
    await page.waitForFunction(() => document.querySelector('[data-demand-draft-field="spec"]').readOnly);
    assert.equal(await field("spec").inputValue(), "SPEC-QA");
    assert.equal(await field("spec").getAttribute("aria-invalid"), null);
    assert.deepEqual(errors, []);

    const savePage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    await savePage.goto(new URL("/material-requisition", origin).href);
    const saveRow = savePage.locator("[data-demand-draft-row]").first();
    await pickCategory(saveRow);
    for (const [name, value] of Object.entries({
      project: "P-QA", applicant_name: "QA Buyer", quantity: "1", unit: "个",
      spec: "QA-TRANSLATION-ON-SAVE", material_name: "QA Bracket", required_date: "12-9",
    })) await saveRow.locator(`[data-demand-draft-field="${name}"]`).fill(value);
    const [saved] = await Promise.all([
      savePage.waitForResponse(response => new URL(response.url()).pathname === "/api/demand-requests/grid" &&
        response.request().method() === "POST"),
      savePage.getByRole("button", { name: "保存新增行", exact: true }).click(),
    ]);
    assert.equal(saved.status(), 200, await saved.text());
    assert.equal(saved.request().postDataJSON().rows[0].product_name, "QA Bracket");
    assert.equal(saved.request().postDataJSON().rows[0].category_prefix, "1.QA.07");
    assert.equal(saved.request().postDataJSON().rows[0].material_code, "");
    assert.match(saved.request().postDataJSON().rows[0].required_date, /^\d{4}-12-09$/);
    await savePage.getByText("已保存 1 条需求明细", { exact: true }).waitFor();
    await savePage.getByText("1.QA.07（待编码）", { exact: true }).waitFor();
    console.log("Demand drafts: category selection and save, translation, manual override, paste, master and batch duplicate checks passed");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
