const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

// Browser plugin not available. Render the actual page/scripts with isolated rows.
const root = path.join(__dirname, '..');
const custom = { id: 1, material_code: 'CUSTOM', spec: 'DEMO-LEGACY-910001', drawing_preview_url: '/api/public/drawings/DEMO-LEGACY-910001/preview',
  material_name: 'Custom part', brand: '', quantity: '1', oa_no: 'OA-1', calculated_progress: '采购确认中' };
const standard = { id: 2, material_code: 'STD', spec: 'SM1', brand: '', spec_link_context: { brand: '索雷博' },
  material_name: 'Standard part', quantity: '1', oa_no: 'OA-1' };
const unknown = { id: 3, material_code: 'UNKNOWN', spec: '<MODEL-X>', brand: '', material_name: 'Unknown', quantity: '1', oa_no: 'OA-1' };

async function withPage(run) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [], requests = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.context().route('**/*', async route => {
      requests.push(route.request().url());
      await route.fulfill({ contentType: 'text/html', body: '<p>Link target</p>' });
    });
    const html = fs.readFileSync(path.join(root, 'app/static/material_share.html'), 'utf8')
      .replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '').replace(/<link\b[^>]*>/g, '');
    await page.setContent(html);
    await page.addStyleTag({ path: path.join(root, 'app/static/styles.css') });
    await page.evaluate(() => { window.MaterialQueryColumns = []; });
    for (const file of ['table_tools.js', 'bom_tree_tools.js', 'share_query.js', 'category_cascade.js', 'material_external_links.js', 'material_share.js']) {
      await page.addScriptTag({ path: path.join(root, 'app/static', file) });
    }
    await run(page, requests);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
}

test('both BOM views render drawing and product links, plain models, and preserve text copy', async () => {
  await withPage(async (page, requests) => {
    const rows = [custom, standard, unknown].map(({ brand, ...row }, index) => ({ ...row, child_code: row.material_code,
      child_spec: row.spec, child_name: row.material_name, path: `ROOT > ${index}`, level: 1, quantity: '1', quantity_total: '1' }));
    for (const view of ['multilevel', 'terminal']) {
      await page.evaluate(({ rows, view }) => {
        document.querySelector('#shareBomQueryDialog').hidden = false;
        renderPublicBomDetail({ rows, view });
      }, { rows, view });
      const cells = page.locator('#shareBomQueryDetail td.share-bom-spec-cell');
      assert.equal(await cells.nth(0).locator('a').getAttribute('href'), custom.drawing_preview_url);
      assert.match(await cells.nth(1).locator('a').getAttribute('href'), /thorlabschina.cn.*SM1/);
      assert.equal(await cells.nth(2).innerText(), '<MODEL-X>');
      assert.equal(await cells.nth(2).locator('a').count(), 0);
      assert.equal(await cells.nth(0).innerText(), custom.spec);
    }
    assert.deepEqual(requests, []);
    const anchor = page.locator('#shareBomQueryDetail a.drawing-preview-link');
    const popupEvent = page.waitForEvent('popup');
    // about:blank has no HTTP origin; set an observed test origin for relative previews.
    await page.evaluate(() => { const base = document.createElement('base'); base.href = 'http://share-qa.test'; document.head.append(base); });
    await anchor.click();
    const popup = await popupEvent;
    await popup.waitForLoadState();
    assert.equal(popup.url(), 'http://share-qa.test' + custom.drawing_preview_url);
    await popup.close();
  });
});

test('procurement link opens the configured site in a new tab without the legacy workspace', async () => {
  await withPage(async (page, requests) => {
    const target = 'https://procurement.example.invalid/index.html';
    const link = page.getByRole('link', { name: '采购系统', exact: true });
    assert.equal(await link.getAttribute('href'), target);
    assert.equal(await page.locator('#shareMaterialProgressDialog').count(), 0);
    assert.equal(await page.getByRole('button', { name: '申请查询', exact: true }).count(), 1);
    assert.deepEqual(requests, []);
    const [popup] = await Promise.all([page.waitForEvent('popup'), link.click()]);
    await popup.waitForLoadState();
    assert.equal(popup.url(), target);
    assert.deepEqual(requests, [target]);
    await popup.close();
  });
});
