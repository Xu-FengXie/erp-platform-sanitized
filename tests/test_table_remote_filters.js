const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function loadTools() {
  const context = { window: {}, document: { addEventListener() {} }, URLSearchParams, Map, Set, console };
  const source = fs.readFileSync(path.join(__dirname, "../app/static/table_tools.js"), "utf8")
    .replace("window.TableTools = {", "window.TableTools = { configuredDisabledColumns,");
  vm.runInNewContext(source, context);
  return context.window.TableTools;
}

test("remote query keeps business scope, maps columns and preserves empty selections", () => {
  const tools = loadTools();
  const filters = new Map([[0, { values: ["M249"] }], [1, { values: [] }]]);
  const query = tools.remoteParams(new URLSearchParams({ requester: "User", page: 4 }),
    ["code", "project_name"], filters, { index: 0, direction: "desc" });
  assert.equal(query.get("requester"), "User");
  assert.deepEqual(JSON.parse(query.get("column_filters")), { code: ["M249"], project_name: [] });
  assert.equal(query.get("sort_field"), "code");
  assert.equal(query.get("sort_direction"), "desc");
});

test("filter options exclude own filter and pagination, apply persists state", async () => {
  const tools = loadTools();
  const state = { filters: new Map([[0, { values: ["M1"] }], [1, { values: ["P2"] }]]) };
  const table = { dataset: {}, classList: { add() {} } };
  let requested;
  let reloads = 0;
  tools.attachRemote(table, { columns: ["code", "project_name", null], state, endpoint: "/api/test",
    params: () => new URLSearchParams({ page: 8, page_size: 10, query: "scope" }),
    reload: async () => { reloads += 1; },
    fetchJson: async (url) => { requested = new URL(url, "http://localhost"); return { values: ["M249"] }; },
  });
  assert.deepEqual(await table.__tableToolsRemote.getValues(0), ["M249"]);
  assert.equal(requested.searchParams.has("page"), false);
  assert.equal(requested.searchParams.has("page_size"), false);
  assert.equal(requested.searchParams.get("query"), "scope");
  assert.equal(requested.searchParams.get("option_column"), "code");
  assert.deepEqual(JSON.parse(requested.searchParams.get("column_filters")), { project_name: ["P2"] });
  await table.__tableToolsRemote.apply({ filters: new Map([[0, { values: [] }]]), sort: { index: 0, direction: "asc" } });
  assert.equal(reloads, 1);
  assert.deepEqual(state.filters.get(0).values, []);
  assert.equal(state.sort.direction, "asc");
});

test("an omitted disabled-columns setting does not silently disable first data column", () => {
  const tools = loadTools();
  assert.equal(tools.configuredDisabledColumns({ dataset: {} }).length, 0);
  assert.equal(Array.from(tools.configuredDisabledColumns({ dataset: { tableToolsDisabledColumns: "0, 8," } })).join(","), "0,8");
});
