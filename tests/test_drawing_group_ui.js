const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = { window: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/drawing_group_ui.js'), 'utf8'), context);
const ui = context.window.DrawingGroups;
const groups = [
  { id: 'mechanical', name: '机械', parent_id: '' },
  { id: 'packaging', name: '包材', parent_id: 'mechanical' },
  { id: 'box', name: '包装箱', parent_id: 'packaging' },
  { id: 'electrical', name: '电气', parent_id: '' },
];

test('dynamic tree supports arbitrary depth, root-owned items and safe text', () => {
  const rows = [
    { drawing_no: 'root', group_id: 'mechanical', group_ids: ['mechanical'] },
    { drawing_no: 'box', group_id: 'box', group_ids: ['mechanical', 'packaging', 'box'] },
    { drawing_no: 'unknown', group_id: '', group_ids: [] },
  ];
  const tree = ui.renderTree(rows, groups, new Set(['mechanical']), row => `<i>${row.drawing_no}</i>`);
  assert.match(tree, /data-group="mechanical" aria-expanded="false"/);
  for (const row of rows) assert.equal(tree.split(`<i>${row.drawing_no}</i>`).length - 1, 1);
  assert.match(tree, /包装箱/);
  assert.match(tree, /待归类/);
  assert.match(tree, /电气/);
  assert.match(ui.options([{ id: 'safe', name: '<img>', parent_id: '' }]), /&lt;img&gt;/);
  assert.doesNotMatch(ui.options([{ id: 'safe', name: '<img>', parent_id: '' }]), /<img>/);
});

test('new groups default to collapsed and refresh preserves expanded groups', () => {
  const state = { collapsed: new Set() };
  ui.rememberGroups(state, groups);
  assert.equal(state.collapsed.size, 5);
  state.collapsed.delete('mechanical');
  ui.rememberGroups(state, [...groups, { id: 'optical', parent_id: '' }]);
  assert.equal(state.collapsed.has('mechanical'), false);
  assert.equal(state.collapsed.has('optical'), true);
  assert.match(ui.options(groups), /机械 \/ 包材 \/ 包装箱/);
});
