const test = require("node:test");
const assert = require("node:assert/strict");

const tools = require("../app/static/new_material_summary_table_tools.js");

function entry(id, overrides = {}) {
  return {
    row: {
      id,
      suggested_code: `1.ELC.7.3.05.${String(id).padStart(3, "0")}`,
      material_name: id === 1 ? "机械硬盘" : "固态硬盘",
      spec: id === 1 ? "EX2000HD000B" : "EX-SSD02NBW",
      product_desc: id === 1 ? "2TB SATA" : "2TB M.2 SSD",
      unit: "个",
      brand: id === 1 ? "希捷" : "三星",
      approval_status: id === 1 ? "待审批" : "已批准",
      classification: {
        final_category_prefix: id === 1 ? "1.ELC.7.3.05" : "1.ELC.7.3.04",
        confidence_percent: id === 1 ? 88 : 93,
        confidence_level: "高",
      },
      ...overrides.row,
    },
    source: {
      material_code: "",
      quantity: id === 1 ? "3" : "2",
      applicant: id === 1 ? "李四" : "张三",
      ...overrides.source,
    },
  };
}

const groups = [
  { key: "demand:MR-001", applicationNo: "MR-001", rows: [entry(1), entry(2)] },
  { key: "demand:MR-002", applicationNo: "MR-002", rows: [entry(3, { row: { material_name: "工业相机" } })] },
];

test("merged code column filters include suggestions while brand has its own column", () => {
  assert.match(tools.entryValue(groups[0].rows[0], 1), /1\.ELC\.7\.3\.05\.001/);
  assert.match(tools.entryValue(groups[0].rows[0], 1), /88%/);
  assert.equal(tools.entryValue(groups[0].rows[0], 2), "机械硬盘");
  assert.deepEqual(tools.columnValues(groups, 5), ["三星", "希捷"]);
});

test("summary filtering keeps only matching items and their order group", () => {
  const filters = new Map([[2, { values: ["工业相机"] }]]);
  const result = tools.apply(groups, { filters, sort: { index: -1, direction: "" } });

  assert.equal(result.length, 1);
  assert.equal(result[0].applicationNo, "MR-002");
  assert.equal(result[0].rows.length, 1);
});

test("summary sorting changes item order without flattening application groups", () => {
  const result = tools.apply(groups, {
    filters: new Map(),
    sort: { index: 10, direction: "desc" },
  });

  assert.deepEqual(result.map((group) => group.applicationNo), ["MR-001", "MR-002"]);
  assert.deepEqual(result[0].rows.map((item) => item.row.id), [2, 1]);
});

test("status column follows unit after removing applicant", () => {
  assert.equal(tools.entryValue(groups[0].rows[0], 10), "待审批");
  assert.equal(tools.entryValue(groups[0].rows[0], 11), "");
  const result = tools.apply(groups, { filters: new Map([[10, { values: ["已批准"] }]]) });
  assert.deepEqual(result.map(group => group.rows.map(item => item.row.id)), [[2], [3]]);
});

test("archive pages bound rendered items and retain the order header on continued pages", () => {
  const large = [{ key: "large", applicationNo: "MR-003", rows: Array.from({ length: 125 }, (_, i) => entry(i + 1)) }, ...groups];
  const first = tools.pageGroups(large, 1, 100);
  const second = tools.pageGroups(large, 2, 100);
  assert.equal(first.total, 128);
  assert.equal(first.pages, 2);
  assert.equal(first.groups[0].rows.length, 100);
  assert.equal(second.groups[0].key, "large");
  assert.equal(second.groups[0].rows[0].row.id, 101);
  assert.equal(second.groups[0].rows.length, 25);
  assert.deepEqual(second.groups.slice(1).map((group) => group.key), groups.map((group) => group.key));
  assert.equal(large[0].rows.length, 125);
  assert.equal(tools.pageGroups(large, 99, 100).page, 2);
  assert.deepEqual(tools.pageGroups([], 3, 100).groups, []);
});
