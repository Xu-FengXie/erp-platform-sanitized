const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadMemoryRules() {
  const context = { window: {} };
  const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "material_name_memory.js"),
    "utf8",
  );
  vm.runInNewContext(source, context);
  return context.window.MaterialNameMemory;
}

function loadSingleFlight() {
  const context = { window: {} };
  const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "share_suggest_pipeline.js"),
    "utf8",
  );
  vm.runInNewContext(source, context);
  return context.window.ShareSuggestPipeline;
}

function readShareScript() {
  return fs.readFileSync(path.join(__dirname, "..", "app", "static", "material_share.js"), "utf8");
}

test("name memory ranks unique names within the selected category", () => {
  const rules = loadMemoryRules();
  const result = rules.rank([
    { name: "  夹具  ", count: 2 },
    { name: "安装座", count: 8 },
    { name: "安装座", count: 3 },
    { name: "", count: 99 },
    { name: "无", count: 99 },
    { name: "夹具", count: 4 },
  ], 5);

  assert.deepEqual(JSON.parse(JSON.stringify(result)), [
    { name: "安装座", count: 11 },
    { name: "夹具", count: 6 },
  ]);
});

test("single-flight shares the same in-flight suggestion request", async () => {
  const pipeline = loadSingleFlight();
  const flight = pipeline.createSingleFlight();
  let calls = 0;
  let resolveTask;
  const task = () => {
    calls += 1;
    return new Promise((resolve) => { resolveTask = resolve; });
  };

  const first = flight.run(task);
  const second = flight.run(task);
  assert.strictEqual(first, second);
  await Promise.resolve();
  assert.equal(calls, 1);
  resolveTask("done");
  assert.equal(await second, "done");
  assert.equal(await flight.run(() => "next"), "next");
  assert.equal(calls, 1);
});

test("share page caches category name memory and guards overlapping generation", () => {
  const script = readShareScript();
  const html = fs.readFileSync(path.join(__dirname, "..", "app", "static", "material_share.html"), "utf8");

  assert.match(html, /material_name_memory\.js\?v=20261014-name-memory-1/);
  assert.match(html, /share_suggest_pipeline\.js\?v=20261014-suggest-flight-1/);
  assert.ok(script.includes("nameMemoryCache: new Map()"));
  assert.match(script, /\/api\/materials\/name-suggestions\?category_prefix=/);
  assert.ok(script.includes("if (shareState.suggestInFlight) return shareState.suggestInFlight;"));
});
