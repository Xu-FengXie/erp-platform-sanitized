const test = require("node:test");
const assert = require("node:assert/strict");

const treeTools = require("../app/static/bom_tree_tools.js");

test("empty BOM filter selection produces zero rows", () => {
  assert.deepEqual(treeTools.filterAndSortTree([{ code: "M", children: [] }], { filters: { code: [] } }), []);
});

const tree = [
  {
    code: "ROOT",
    name: "整机",
    children: [
      {
        code: "MODULE-B",
        name: "存储模块",
        children: [
          { code: "SSD-001", name: "固态硬盘", spec: "2TB", children: [] },
          { code: "HDD-001", name: "机械硬盘", spec: "20TB", children: [] },
        ],
      },
      { code: "MODULE-A", name: "控制模块", children: [] },
    ],
  },
];

test("BOM tree filtering keeps the matching row and its complete parent path", () => {
  const filtered = treeTools.filterAndSortTree(tree, {
    filters: { name: ["固态硬盘"] },
  });

  assert.deepEqual(filtered.map((row) => row.code), ["ROOT"]);
  assert.deepEqual(filtered[0].children.map((row) => row.code), ["MODULE-B"]);
  assert.deepEqual(filtered[0].children[0].children.map((row) => row.code), ["SSD-001"]);
});

test("BOM tree sorting changes sibling order without flattening the hierarchy", () => {
  const sorted = treeTools.filterAndSortTree(tree, {
    sort: { key: "code", direction: "asc" },
  });

  assert.deepEqual(sorted[0].children.map((row) => row.code), ["MODULE-A", "MODULE-B"]);
  assert.deepEqual(sorted[0].children[1].children.map((row) => row.code), ["HDD-001", "SSD-001"]);
});

test("BOM tree filter values include all hierarchy levels once", () => {
  assert.deepEqual(
    treeTools.columnValues(tree, "name").sort(),
    ["固态硬盘", "机械硬盘", "控制模块", "整机", "存储模块"].sort(),
  );
});
