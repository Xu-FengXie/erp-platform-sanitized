const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const context = {window: {}, AbortController, DOMException, setTimeout, clearTimeout, Date};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/share_query.js'), 'utf8'), context);
const createClient = context.window.ShareQuery.createClient;

test('transient GET failures retry twice, recording only request metadata', async () => {
  let calls = 0; const failures = [];
  const query = createClient({request: async () => {if (++calls < 3) throw new TypeError('Failed to fetch'); return ['ok'];}, delays: [1, 1], recordFailure: item => failures.push(item)});
  assert.deepEqual(await query('/api/materials?query=private'), ['ok']);
  assert.equal(calls, 3); assert.equal(failures.length, 2);
  assert.ok(failures.every(item => item.path === '/api/materials' && item.elapsed_ms >= 0 && item.at));
});

test('persistent network failures stop after three attempts', async () => {
  let calls = 0;
  const query = createClient({request: async () => {calls++; throw new TypeError('Failed to fetch');}, delays: [1, 1]});
  await assert.rejects(query('/api/materials'), /Failed to fetch/);
  assert.equal(calls, 3);
});

test('material queries can wait out a longer connection interruption without extending gateway retries', async () => {
  for (const isNetwork of [true, false]) {
    let calls = 0;
    const query = createClient({delays: [1, 1], request: async () => {
      if (++calls === 4) return ['recovered'];
      if (isNetwork) throw new TypeError('Failed to fetch');
      const error = new Error('temporarily unavailable');
      error.status = 503;
      throw error;
    }});
    const pending = query('/api/materials', {networkDelays: [1, 1, 1]});
    if (isNetwork) assert.deepEqual(await pending, ['recovered']);
    else await assert.rejects(pending, /temporarily unavailable/);
    assert.equal(calls, isNetwork ? 4 : 3);
  }
});
test('validation failures and POST operations never retry', async () => {
  for (const options of [{}, {method: 'POST', body: 'private'}]) {
    let calls = 0;
    const query = createClient({request: async () => {calls++; const error = new Error('invalid'); error.status = 400; throw error;}, delays: [1, 1]});
    await assert.rejects(query('/api/materials', options), /invalid/);
    assert.equal(calls, 1);
  }
});

test('POST network failure is sent once and gateway errors retry for GET only', async () => {
  let calls = 0;
  const query = createClient({request: async () => {calls++; throw new TypeError('Failed to fetch');}, delays: [1, 1]});
  await assert.rejects(query('/api/demand-requests', {method: 'POST'}), /Failed to fetch/);
  assert.equal(calls, 1);
  let gateways = 0;
  const gateway = createClient({request: async () => {if (++gateways < 3) {const error = new Error('gateway'); error.status = 503; throw error;} return [];}, delays: [1, 1]});
  assert.deepEqual(await gateway('/api/materials'), []);
  assert.equal(gateways, 3);
});

test('timeout aborts the actual request and is bounded', async () => {
  let calls = 0, aborted = 0;
  const query = createClient({timeoutMs: 5, delays: [1, 1], request: (_, {signal}) => {
    calls++;
    return new Promise((_, reject) => signal.addEventListener('abort', () => {aborted++; reject(new DOMException('aborted', 'AbortError'));}, {once: true}));
  }});
  await assert.rejects(query('/api/materials'), /查询超时/);
  assert.equal(calls, 3); assert.equal(aborted, 3);
});

test('superseding a query cancels retry backoff immediately', async () => {
  const controller = new AbortController(); let calls = 0;
  const query = createClient({delays: [1000, 1000], request: async () => {calls++; throw new TypeError('Failed to fetch');}});
  const pending = query('/api/materials', {signal: controller.signal, onRetry: () => controller.abort()});
  await assert.rejects(pending, error => error.name === 'AbortError');
  assert.equal(calls, 1);
});
