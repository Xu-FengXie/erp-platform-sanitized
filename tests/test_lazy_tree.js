const test = require("node:test");
const assert = require("node:assert/strict");

const LazyTree = require("../app/static/lazy_tree.js");

const roots = [
  { prefix: "1", name: "原材料", has_children: true },
  { prefix: "2", name: "组件类", has_children: false },
];

test("initial visible nodes contain roots only", () => {
  const state = LazyTree.createState(roots);

  assert.deepEqual(LazyTree.visibleNodes(state).map((item) => [item.node.prefix, item.depth]), [
    ["1", 0],
    ["2", 0],
  ]);
});

test("expanded branch reveals cached direct children", () => {
  const state = LazyTree.createState(roots);
  LazyTree.setChildren(state, "1", [
    { prefix: "1.MEC", name: "机械类", has_children: true },
    { prefix: "1.ELC", name: "电气类", has_children: false },
  ]);
  LazyTree.expand(state, "1");

  assert.deepEqual(LazyTree.visibleNodes(state).map((item) => [item.node.prefix, item.depth]), [
    ["1", 0],
    ["1.MEC", 1],
    ["1.ELC", 1],
    ["2", 0],
  ]);
  assert.equal(LazyTree.hasLoadedChildren(state, "1"), true);
});

test("collapsing a branch hides descendants without clearing cache", () => {
  const state = LazyTree.createState(roots);
  LazyTree.setChildren(state, "1", [{ prefix: "1.MEC", name: "机械类", has_children: false }]);
  LazyTree.expand(state, "1");
  LazyTree.collapse(state, "1");

  assert.deepEqual(LazyTree.visibleNodes(state).map((item) => item.node.prefix), ["1", "2"]);
  assert.equal(LazyTree.hasLoadedChildren(state, "1"), true);
});

test("reports whether a visible category can be expanded from its row", () => {
  const state = LazyTree.createState(roots);

  assert.equal(LazyTree.nodeHasChildren(state, "1"), true);
  assert.equal(LazyTree.nodeHasChildren(state, "2"), false);
  assert.equal(LazyTree.nodeHasChildren(state, "missing"), false);
});
