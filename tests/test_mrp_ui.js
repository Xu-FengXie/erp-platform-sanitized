const assert = require("assert");
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "app/static/mrp.html"), "utf8");
const script = fs.readFileSync(path.join(root, "app/static/mrp.js"), "utf8");

assert.match(html, /产品BOM/);
assert.match(html, /批准净需求/);
assert.match(html, /生成物料请购单/);
assert.match(script, /gross_requirement_qty/);
assert.match(script, /system_net_requirement_qty/);
assert.match(script, /planned_purchase_qty/);
assert.match(script, /enhanceDataTables/);

console.log("MRP UI tests passed");
