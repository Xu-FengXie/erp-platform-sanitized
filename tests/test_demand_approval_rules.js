const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadRules() {
  const context = { window: {} };
  const file = path.join(__dirname, "..", "app", "static", "demand_approval_rules.js");
  assert.ok(fs.existsSync(file), "demand_approval_rules.js must exist");
  vm.runInNewContext(fs.readFileSync(file, "utf8"), context);
  return context.window.DemandApprovalRules;
}

test("supply allocation uses available stock then pipeline then purchase", () => {
  const rules = loadRules();
  const result = rules.previewAllocation({
    requested_qty: "10",
    snapshots: [{ snapshot_type: "提交", available_stock_qty: "3", pipeline_qty: "4" }],
  }, "10");

  assert.deepEqual({ ...result }, { approved: 10, stock: 3, pipeline: 4, purchase: 3 });
});

test("new material waits for code and sends approved quantity to purchase", () => {
  const rules = loadRules();
  const result = rules.previewAllocation({
    requested_qty: "5",
    is_new_material: "是",
    snapshots: [{ available_stock_qty: "99", pipeline_qty: "99" }],
  }, "4");

  assert.equal(result.stock, 0);
  assert.equal(result.pipeline, 0);
  assert.equal(result.purchase, 4);
  assert.equal(rules.itemActionHint({ is_new_material: "是", final_material_code: "" }), "批准后待确认物料代码");
});

test("only approved purchase gaps are eligible for conversion", () => {
  const rules = loadRules();
  const ids = rules.convertibleDemandIds([
    { id: 1, items: [{ status: "待请购", purchase_qty: "2", converted_qty: "0" }] },
    { id: 2, items: [{ status: "库存满足", purchase_qty: "0", converted_qty: "0" }] },
    { id: 3, items: [{ status: "待建码", purchase_qty: "3", converted_qty: "0" }] },
    { id: 4, items: [{ status: "待请购", purchase_qty: "3", converted_qty: "3" }] },
  ]);

  assert.deepEqual(Array.from(ids), [1]);
});
