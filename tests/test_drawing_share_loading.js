const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

// Run the real page in an isolated browser; only its external HTTP boundary is replaced.
const staticRoot = path.join(__dirname, '../app/static');
const A = 'A/01 #图';
const B = 'B-02';
const aPath = '/api/public/drawings/A%2F01%20%23%E5%9B%BE';
const bPath = '/api/public/drawings/B-02';
const groups = [{ id: 'g1', name: '机械', parent_id: '' }, { id: 'g2', name: '光学', parent_id: '' }];
const rows = [
  { drawing_no: A, group_id: 'g1', group_ids: ['g1'], group_path: ['机械'], current_revision: 'A', material_code: '1.01', material_name: '支架', material_supplier: '供应商甲', file_count: 2, has_pdf: true },
  { drawing_no: B, group_id: 'g2', group_ids: ['g2'], group_path: ['光学'], current_revision: 'B', material_code: '1.02', material_name: '镜片', material_supplier: '供应商乙', file_count: 1, has_pdf: true },
];
function detail(row, revision = row.current_revision) {
  return { ...row, current_revision: revision, files: [
    { id: row.drawing_no === A ? 11 : 21, file_type: 'pdf', revision, original_filename: `${row.material_name}.pdf`, file_size: 1024, is_current: true, preview_url: `/pdf/${row.drawing_no === A ? 'a' : 'b'}-current`, download_url: '/download/current' },
    { id: row.drawing_no === A ? 12 : 22, file_type: 'pdf', revision: 'old', original_filename: '历史.pdf', file_size: 512, is_current: false, preview_url: `/pdf/${row.drawing_no === A ? 'a' : 'b'}-old`, download_url: '/download/old' },
  ] };
}
const gate = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };
let browser;
test.before(async () => { browser = await chromium.launch({ headless: true }); });
test.after(async () => { await browser?.close(); });

async function setup(t, handler = () => null, { ignoreAbort = false } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(1800);
  const calls = [], errors = [];
  page.on('pageerror', error => errors.push(error.message));
  t.after(() => assert.deepEqual(errors, [], 'page must not throw runtime errors'));
  await page.addInitScript(({ ignoreAbort }) => {
    const nativeTimeout = window.setTimeout;
    window.setTimeout = (callback, ms, ...args) => nativeTimeout(callback, ms === 8000 ? 200 : ms >= 250 && ms <= 750 ? 10 : ms, ...args);
    const nativeFetch = window.fetch;
    window.fetch = (url, options = {}) => {
      if (ignoreAbort && String(url).startsWith('/api/public/drawings')) {
        const { signal, ...rest } = options;
        return nativeFetch(url, rest);
      }
      return nativeFetch(url, options);
    };
  }, { ignoreAbort });
  await page.route('http://drawing.test/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/')) {
      const call = { path: url.pathname, query: url.search, method: request.method(), body: request.postData() };
      calls.push(call);
      const custom = await handler(call, calls);
      if (custom?.abort) return route.abort('failed');
      let body = custom?.body;
      if (body === undefined) {
        if (url.pathname === '/api/public/drawings') body = url.searchParams.get('compact') === '1' ? rows : rows.map(row => detail(row));
        else if (url.pathname === '/api/public/drawings/groups') body = { groups };
        else if (url.pathname === aPath) body = detail(rows[0]);
        else if (url.pathname === bPath) body = detail(rows[1]);
        else body = { detail: 'not found' };
      }
      return route.fulfill({ status: custom?.status || 200, contentType: 'application/json', body: JSON.stringify(body) });
    }
    if (url.pathname === '/drawing-share') {
      return route.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(staticRoot, 'drawing_share.html'), 'utf8') });
    }
    if (url.pathname.startsWith('/static/')) {
      const filename = path.basename(url.pathname);
      const filePath = path.join(staticRoot, filename);
      if (fs.existsSync(filePath)) return route.fulfill({ contentType: filename.endsWith('.css') ? 'text/css' : 'application/javascript', body: fs.readFileSync(filePath) });
    }
    return route.fulfill({ contentType: 'text/html', body: '<p>PDF test response</p>' });
  });
  await page.goto('http://drawing.test/drawing-share');
  return { page, calls, count: pathname => calls.filter(call => call.path === pathname).length };
}
async function ready(page) {
  await page.waitForFunction(() => document.querySelector('#drawingCount').textContent === '2 条');
}
async function choose(page, number) {
  const group = page.locator(`[data-group="${number === A ? 'g1' : 'g2'}"]`);
  if (await group.getAttribute('aria-expanded') === 'false') await group.click();
  await page.locator(`[data-drawing-no="${number}"]`).click();
}
async function displayed(page, number) {
  await page.waitForFunction(number => document.querySelector('#drawingDetail h2')?.textContent === number, number);
}
async function hasText(page, selector, text) {
  await page.waitForFunction(({ selector, text }) => document.querySelector(selector)?.textContent.includes(text), { selector, text });
}

test('first paint requests compact summaries and no drawing detail or PDF', async t => {
  const { page, calls } = await setup(t);
  await ready(page);
  assert.equal(await page.title(), '图纸查询');
  assert.deepEqual(calls.map(({ path, query, method }) => ({ path, query, method })).sort((a, b) => a.path.localeCompare(b.path)), [
    { path: '/api/public/drawings', query: '?compact=1', method: 'GET' },
    { path: '/api/public/drawings/groups', query: '', method: 'GET' },
  ]);
  assert.equal(await page.locator('#drawingPreview iframe').count(), 0);
  assert.equal(await page.locator('#drawingDetail h2').count(), 0);
});

test('click encodes a drawing number, loads detail once and retains PDF switching and download links', async t => {
  const { page, count } = await setup(t);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  assert.equal(count(aPath), 1);
  assert.equal(count(bPath), 0);
  assert.equal(await page.locator('#drawingPreview iframe').getAttribute('src'), '/pdf/a-current#toolbar=1&navpanes=0&view=FitH');
  await page.locator('#previewVersion').selectOption('12');
  assert.equal(await page.locator('#openPdf').getAttribute('href'), '/pdf/a-old');
  assert.equal(await page.locator('#drawingPreview iframe').getAttribute('src'), '/pdf/a-old#toolbar=1&navpanes=0&view=FitH');
  await page.locator('[data-preview-id="11"]').click();
  assert.equal(await page.locator('#previewVersion').inputValue(), '11');
  assert.equal(await page.locator('#drawingDetail a[href="/download/current"]').count(), 1);
});

test('slow categories do not delay the list or its usable drawing rows', async t => {
  const held = gate();
  t.after(() => held.resolve());
  const { page } = await setup(t, async call => {
    if (call.path.endsWith('/groups')) await held.promise;
  });
  await ready(page);
  assert.equal(await page.locator('[data-drawing-no]').count(), 2);
  held.resolve();
});

test('failed categories leave grouped summaries accessible and have an independent retry', async t => {
  let fail = true;
  const { page, count } = await setup(t, call => call.path.endsWith('/groups') && fail ? { status: 503 } : null);
  await ready(page);
  await hasText(page, '#drawingGroupStatusText', '失败');
  await choose(page, A);
  await displayed(page, A);
  fail = false;
  await page.locator('#retryDrawingGroups').click();
  await page.waitForFunction(() => document.querySelector('#retryDrawingGroups').hidden);
  assert.equal(count('/api/public/drawings'), 1);
  assert.equal(await page.locator('[data-group="g1"]').getAttribute('aria-expanded'), 'true');
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
});

test('initial list failure still loads categories and refresh recovers the list', async t => {
  let fail = true;
  const { page } = await setup(t, call => call.path === '/api/public/drawings' && fail ? { status: 503 } : null);
  await hasText(page, '#drawingStatusText', '失败');
  assert.equal(await page.locator('#drawingCategory option[value="g2"]').textContent(), '光学');
  fail = false;
  await page.locator('#refreshDrawings').click();
  await ready(page);
  assert.equal(await page.locator('#drawingDetail h2').count(), 0);
});

test('failed list refresh preserves loaded rows, checked drawings, detail and chosen PDF', async t => {
  let fail = false;
  const { page } = await setup(t, call => fail && call.path === '/api/public/drawings' ? { status: 503 } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await page.locator('#previewVersion').selectOption('12');
  await page.locator(`[data-select-drawing="${A}"]`).check();
  fail = true;
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingStatusText', '失败');
  assert.equal(await page.locator('[data-drawing-no]').count(), 2);
  assert.equal(await page.locator(`[data-select-drawing="${A}"]`).isChecked(), true);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
  assert.equal(await page.locator('#drawingPreview iframe').getAttribute('src'), '/pdf/a-old#toolbar=1&navpanes=0&view=FitH');
});

test('detail failure preserves the previous drawing and PDF and retries the failed target', async t => {
  let fail = true;
  const { page, count } = await setup(t, call => call.path === bPath && fail ? { status: 503 } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await choose(page, B);
  await hasText(page, '#drawingDetailStatusText', '失败');
  assert.equal(count(bPath), 3);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
  assert.match(await page.locator('#drawingDetailStatusText').textContent(), /B-02/);
  assert.match(await page.locator('#drawingDetailStatusText').textContent(), /A\/01 #图/);
  assert.match(await page.locator('#drawingPreview iframe').getAttribute('src'), /a-current/);
  fail = false;
  await page.locator('#retryDrawingDetail').click();
  await displayed(page, B);
  assert.equal(count(bPath), 4);
  assert.match(await page.locator('#drawingPreview iframe').getAttribute('src'), /b-current/);
});

for (const staleFailure of [false, true]) {
  test(`rapid switching ignores an obsolete ${staleFailure ? 'failure' : 'success'} even if transport ignores cancellation`, async t => {
    const held = gate();
    t.after(() => held.resolve());
    const { page, count } = await setup(t, async call => {
      if (call.path === aPath) { await held.promise; return staleFailure ? { status: 403 } : null; }
    }, { ignoreAbort: true });
    await ready(page);
    await choose(page, A);
    await page.waitForFunction(() => document.querySelector(`[data-drawing-no="B-02"]`) !== null);
    assert.equal(count(aPath), 1);
    await choose(page, B);
    await displayed(page, B);
    held.resolve();
    await page.waitForLoadState('networkidle');
    assert.equal(await page.locator('#drawingDetail h2').textContent(), B);
    assert.match(await page.locator('#drawingPreview iframe').getAttribute('src'), /b-current/);
    assert.equal(await page.locator('#retryDrawingDetail').isVisible(), false);
  });
}

test('superseded list and category responses cannot replace a newer refresh', async t => {
  const held = gate();
  t.after(() => held.resolve());
  const seen = new Map();
  const { page } = await setup(t, async call => {
    if (![ '/api/public/drawings', '/api/public/drawings/groups' ].includes(call.path)) return null;
    const attempt = (seen.get(call.path) || 0) + 1;
    seen.set(call.path, attempt);
    if (attempt === 1) await held.promise;
    if (attempt > 1) return { body: call.path.endsWith('/groups') ? { groups: [...groups, { id: 'new', name: '新增', parent_id: '' }] } : [rows[1]] };
  }, { ignoreAbort: true });
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingCount', '1 条');
  await page.waitForFunction(() => document.querySelector('#drawingCategory option[value="new"]'));
  held.resolve();
  await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('[data-drawing-no]').count(), 1);
  assert.equal(await page.locator('#drawingCategory option[value="new"]').count(), 1);
});

test('list, categories and detail reuse transient GET retries with a bounded three-attempt limit', async t => {
  const seen = new Map();
  const { page, count } = await setup(t, call => {
    const attempt = (seen.get(call.path) || 0) + 1;
    seen.set(call.path, attempt);
    if (attempt === 1) return { status: 502 };
    if (attempt === 2) return { abort: true };
  });
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  assert.equal(count('/api/public/drawings'), 3);
  assert.equal(count('/api/public/drawings/groups'), 3);
  assert.equal(count(aPath), 3);
});

test('detail timeouts abort each request, stop retrying, and keep the last detail', async t => {
  const { page } = await setup(t);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await page.evaluate(() => {
    const fetch = window.fetch;
    window.timeoutCalls = 0;
    window.timeoutAborts = 0;
    window.fetch = (url, options) => {
      if (url !== '/api/public/drawings/B-02') return fetch(url, options);
      window.timeoutCalls++;
      return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => {
        window.timeoutAborts++;
        reject(new DOMException('aborted', 'AbortError'));
      }, { once: true }));
    };
  });
  await choose(page, B);
  await hasText(page, '#drawingDetailStatusText', '超时');
  assert.deepEqual(await page.evaluate(() => [window.timeoutCalls, window.timeoutAborts]), [3, 3]);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
});

test('group collapse, full-scope selection, material search and category filtering work without fetching details', async t => {
  const { page, calls } = await setup(t);
  await ready(page);
  assert.equal(await page.locator('[data-group="g1"]').getAttribute('aria-expanded'), 'false');
  await page.locator('#drawingSelectAll').check();
  assert.equal(await page.locator('[data-select-drawing]:checked').count(), 2);
  await page.locator('#drawingSearch').fill('供应商乙');
  await hasText(page, '#drawingCount', '1 条');
  assert.equal(await page.locator('[data-select-drawing]:checked').count(), 1);
  await page.locator('#drawingSearch').fill('');
  await hasText(page, '#drawingCount', '2 条');
  await page.locator('#drawingCategory').selectOption('g1');
  await hasText(page, '#drawingCount', '1 条');
  assert.equal(await page.locator('[data-drawing-no]').getAttribute('data-drawing-no'), A);
  await page.locator('#drawingSearch').fill('no-matches');
  await hasText(page, '#drawingCount', '0 条');
  assert.equal(await page.locator('#batchDownloadDrawings').isDisabled(), true);
  assert.equal(calls.some(call => call.path === aPath || call.path === bPath), false);
});

for (const failure of ['network', 503, 403]) {
  test(`batch download ${failure} failure sends POST once and preserves the download permission response`, async t => {
    const { page, calls } = await setup(t, call => call.path.endsWith('/download') ?
      failure === 'network' ? { abort: true } : { status: failure, body: { detail: failure === 403 ? '没有下载权限' : '下载暂不可用' } } : null);
    await ready(page);
    await page.locator('#drawingSelectAll').check();
    await page.locator('#batchDownloadDrawings').click();
    await page.waitForFunction(() => !document.querySelector('#batchDownloadDrawings').disabled);
    const posts = calls.filter(call => call.path.endsWith('/download'));
    assert.equal(posts.length, 1);
    assert.equal(posts[0].method, 'POST');
    assert.deepEqual(JSON.parse(posts[0].body), { drawing_nos: [A, B] });
    if (failure === 403) await hasText(page, '#drawingDownloadStatusText', '没有下载权限');
    assert.equal(await page.locator('[data-select-drawing]:checked').count(), 2);
  });
}

test('403 detail response does not retry or expose another PDF and can be retried manually', async t => {
  let forbidden = true;
  const { page, count } = await setup(t, call => call.path === bPath && forbidden ? { status: 403, body: { detail: '无权查看图纸' } } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await choose(page, B);
  await hasText(page, '#drawingDetailStatusText', '无权查看图纸');
  assert.equal(count(bPath), 1);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
  forbidden = false;
  await page.locator('#retryDrawingDetail').click();
  await displayed(page, B);
});

test('malformed detail and list responses preserve the last usable data', async t => {
  let malformed = false;
  const { page } = await setup(t, call => malformed && (call.path === bPath || call.path === '/api/public/drawings') ? { body: {} } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  malformed = true;
  await choose(page, B);
  await hasText(page, '#drawingDetailStatusText', '失败');
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingStatusText', '失败');
  assert.equal(await page.locator('[data-drawing-no]').count(), 2);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
});

test('invalid summary elements cannot corrupt the retained list or its filters', async t => {
  let malformed = false;
  const { page } = await setup(t, call => malformed && call.path === '/api/public/drawings' ? { body: [null] } : null);
  await ready(page);
  malformed = true;
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingStatusText', '失败');
  await page.locator('#drawingCategory').selectOption('g2');
  await hasText(page, '#drawingCount', '1 条');
  assert.equal(await page.locator('[data-drawing-no]').getAttribute('data-drawing-no'), B);
});

test('invalid category elements cannot corrupt the retained tree or its click handlers', async t => {
  let malformed = false;
  const { page } = await setup(t, call => malformed && call.path.endsWith('/groups') ? { body: { groups: [null] } } : null);
  await ready(page);
  malformed = true;
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingGroupStatusText', '失败');
  await choose(page, A);
  await displayed(page, A);
});

test('invalid file elements do not replace the working detail or break its PDF controls', async t => {
  const { page } = await setup(t, call => call.path === bPath ? { body: { ...detail(rows[1]), files: [null] } } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await choose(page, B);
  await hasText(page, '#drawingDetailStatusText', '失败');
  await page.locator('#previewVersion').selectOption('12');
  assert.equal(await page.locator('#openPdf').getAttribute('href'), '/pdf/a-old');
});

test('failed category refresh preserves the configured tree, selection and loaded detail', async t => {
  let fail = false;
  const { page } = await setup(t, call => fail && call.path.endsWith('/groups') ? { status: 503 } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await page.locator(`[data-select-drawing="${A}"]`).check();
  fail = true;
  await page.locator('#refreshDrawings').click();
  await hasText(page, '#drawingGroupStatusText', '失败');
  assert.equal(await page.locator('[data-group="g1"]').getAttribute('aria-expanded'), 'true');
  assert.equal(await page.locator(`[data-select-drawing="${A}"]`).isChecked(), true);
  assert.equal(await page.locator('#drawingDetail h2').textContent(), A);
});

test('switching away aborts a pending detail and cancels its remaining retries', async t => {
  const { page } = await setup(t);
  await ready(page);
  await page.evaluate(() => {
    const fetch = window.fetch;
    window.cancelledCalls = 0;
    window.cancelledAborts = 0;
    window.fetch = (url, options) => {
      if (!String(url).startsWith('/api/public/drawings/A%2F')) return fetch(url, options);
      window.cancelledCalls++;
      return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => {
        window.cancelledAborts++;
        reject(new DOMException('aborted', 'AbortError'));
      }, { once: true }));
    };
  });
  await choose(page, A);
  await choose(page, B);
  await displayed(page, B);
  assert.deepEqual(await page.evaluate(() => [window.cancelledCalls, window.cancelledAborts]), [1, 1]);
});

test('a valid detail without PDF replaces the previous preview with the no-PDF state', async t => {
  const { page } = await setup(t, call => call.path === bPath ? { body: { ...detail(rows[1]), files: [] } } : null);
  await ready(page);
  await choose(page, A);
  await displayed(page, A);
  await choose(page, B);
  await displayed(page, B);
  assert.equal(await page.locator('#drawingPreview iframe').count(), 0);
  await hasText(page, '#drawingPreview', '没有 PDF');
  assert.equal(await page.locator('#openPdf').isVisible(), false);
});

test('successful batch download uses one POST, starts the ZIP download and releases its busy state', async t => {
  const { page, count } = await setup(t, call => call.path.endsWith('/download') ? { body: { fixture: 'download bytes' } } : null);
  await ready(page);
  await page.locator('#drawingSelectAll').check();
  const downloadPromise = page.waitForEvent('download');
  await page.locator('#batchDownloadDrawings').click();
  const download = await downloadPromise;
  assert.equal(download.suggestedFilename(), '已生效图纸.zip');
  await hasText(page, '#drawingDownloadStatusText', '打包完成');
  assert.equal(await page.locator('#batchDownloadDrawings').isDisabled(), false);
  assert.equal(count('/api/public/drawings/download'), 1);
});
