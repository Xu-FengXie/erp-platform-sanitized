const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const context = vm.createContext({ document: { addEventListener() {} } });
vm.runInContext(fs.readFileSync("app/static/demand_approval.js", "utf8"), context);
const parse = (value) => JSON.parse(JSON.stringify(context.parseDemandClipboard(value)));
assert.deepEqual(parse("OA\tPR\t\"备注\r\n续行\"\t2026/12/1\t2\r\n"),
  [["OA", "PR", "备注\r\n续行", "2026/12/1", "2"]]);
assert.deepEqual(parse("OA1\t\r\nOA2\tPR2\r\n"), [["OA1", ""], ["OA2", "PR2"]]);
assert.deepEqual(parse("\"一行\n二行\"\r\n"), [["一行\n二行"]]);
assert.deepEqual(parse("\"双\"\"引号\"\t12"), [["双\"引号", "12"]]);
assert.throws(() => parse('OA\t"未闭合'));
console.log("5 clipboard cases passed");
