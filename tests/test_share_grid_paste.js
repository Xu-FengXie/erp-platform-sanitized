const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const context = vm.createContext({ window: {} });
vm.runInContext(fs.readFileSync("app/static/material_suggest_paste.js", "utf8"), context);
const parser = context.window.MaterialSuggestPaste;
const plain = value => JSON.parse(JSON.stringify(value));

test("positional paste preserves internal empty rows and blank cells", () => {
  assert.deepEqual(plain(parser.parseGrid('A\t"B\nC"\t\r\n\t\t\r\nD\t2\r\n')),
    [["A", "B\nC", ""], ["", "", ""], ["D", "2"]]);
  assert.deepEqual(plain(parser.parseGrid("1,234")), [["1,234"]]);
  assert.throws(() => parser.parseGrid('A\t"unfinished'));
});

test("table paste recognizes headers without using legacy fallback on positional data", () => {
  assert.equal(parser.hasPurchaseHeader("名称\t规格型号\t项目\r\n新料\tQA-1\tP1"), true);
  assert.equal(parser.hasPurchaseHeader("QA-1\t轴承\tAC100"), false);
});

test("delivery dates and project matching use shared input rules", () => {
  vm.runInContext(fs.readFileSync("app/static/material_requisition.js", "utf8"), context);
  const { parseDeliveryDate, matchProject } = context.window.MaterialRequisition;
  for (const input of ["12/9", "12-9", "12.9", "12月9日", "１２／９", "2026/12/9", "20261209", "2026-12-09 00:00:00"]) {
    assert.equal(parseDeliveryDate(input, 2026), "2026-12-09", input);
    assert.equal(parser.normalizePurchaseField("required_date", input), parseDeliveryDate(input));
  }
  assert.equal(parseDeliveryDate("2024/2/29", 2026), "2024-02-29");
  assert.equal(parseDeliveryDate("46365", 2026), "2026-12-09");
  for (const input of ["2/30", "13.1", "2025-2-29", "2026-12-09 text"]) {
    assert.equal(parseDeliveryDate(input, 2026), null, input);
  }
  const projects = [{ project_code: "P-01", source_code: "ERP-1", project_name: "Shared name" },
    { project_code: "P-02", project_name: "Shared name" },
    { project_code: "P-03", project_name: "Disabled", status: "已禁用" }];
  assert.equal(matchProject(projects, " ｐ－０１ ").project, projects[0]);
  assert.equal(matchProject(projects, "erp-1").project, projects[0]);
  assert.match(matchProject(projects, "Shared name").error, /重名/);
  assert.match(matchProject(projects, "P-03").error, /禁用/);
  assert.match(matchProject(projects, "Unknown").error, /未匹配/);
});
