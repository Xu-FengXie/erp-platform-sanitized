const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadRequisitionRules() {
  const context = { window: {} };
  const file = path.join(__dirname, "..", "app", "static", "material_requisition.js");
  assert.ok(fs.existsSync(file), "material_requisition.js must exist");
  const source = fs.readFileSync(file, "utf8");
  vm.runInNewContext(source, context);
  return context.window.MaterialRequisition;
}

test("inactive masters stay identifiable but cannot become a requisition or a new-code request", () => {
  const rules = loadRequisitionRules();
  for (const status of ["未使用", "已禁用"]) {
    const [row] = rules.reconcileMaterialMasters(
      [{ material_code: "1.MEC.1.001", quantity: "1", project_code: "P-1" }],
      [{ code: "1.MEC.1.001", name: "支架", spec: "PP-01", material_status: status }],
    );
    assert.equal(row.new_code_flag, "否");
    assert.equal(row._master_backed, true);
    assert.equal(row.material_status, status);
    assert.equal(rules.materialIsSelectable(row), false);
    const result = rules.toExportItem(row, null, { allowIncomplete: true });
    assert.equal(result.item, null);
    assert.ok(result.error.includes(status));
  }
});

test("batch duplicate new models retain row positions and normalize width, case and whitespace", () => {
  const rules = loadRequisitionRules();
  const groups = rules.findDuplicateNewSpecs([
    { new_code_flag: "否", spec: "DEMO-MECH-001" },
    { new_code_flag: "是", spec: " ＤＥＭＯ-ＭＥＣＨ-001\u200b " },
    { new_code_flag: "是", spec: "demo-mech-001\r\n", brand: "另一品牌" },
  ]);
  assert.deepEqual(Array.from(groups[0].rows), [2, 3]);
  assert.match(groups[0].message, /第 2、3 行.*规格型号重复/);
});

test("existing repeats, empty placeholders and different punctuation are allowed", () => {
  const rules = loadRequisitionRules();
  const values = ["", "无", " 无 ", "N/A", "n/a", "A-1", "A1", "A/1", "A.1", "1.0", "1"];
  assert.equal(rules.findDuplicateNewSpecs(values.map((spec) => ({ spec, new_code_flag: "是" }))).length, 0);
  assert.equal(rules.findDuplicateNewSpecs([
    { spec: "A-1", new_code_flag: "否" }, { spec: "A-1", new_code_flag: "否" },
  ]).length, 0);
});

test("fixing or removing duplicate rows clears the conflict without cached results", () => {
  const rules = loadRequisitionRules();
  const rows = [{ spec: "A-1", new_code_flag: "是" }, { spec: "a-1", new_code_flag: "是" }];
  assert.equal(rules.findDuplicateNewSpecs(rows).length, 1);
  rows[1].spec = "A-2";
  assert.equal(rules.findDuplicateNewSpecs(rows).length, 0);
  rows[1].spec = "A-1";
  rows.pop();
  assert.equal(rules.findDuplicateNewSpecs(rows).length, 0);
});

test("requisition defaults use no new code, no proxy purchase, one unit, no brand and remark none", () => {
  const rules = loadRequisitionRules();
  const line = rules.normalizeLine({ name: "接头" });

  assert.equal(line.new_code_flag, "否");
  assert.equal(line.proxy_purchase_flag, "否");
  assert.equal(line.quantity, "1");
  assert.equal(line.unit, "个");
  assert.equal(line.material_attr, "外购");
  assert.equal(line.brand, "无");
  assert.equal(line.brand_en, "无");
  assert.equal(line.remark, "无");
});

test("boundary whitespace cleanup is available for the explicit suggestion step", () => {
  const rules = loadRequisitionRules();

  assert.equal(rules.trimBoundaryText("\ufeff  Long description  \u3000"), "Long description");
  assert.equal(rules.trimBoundaryText("\n\tExample Optics\r"), "Example Optics");
  assert.equal(rules.trimBoundaryText("Brand  Name"), "Brand  Name");
});

test("default no-brand values do not turn an empty row into a requisition line", () => {
  const rules = loadRequisitionRules();

  assert.equal(rules.hasLineContent({}), false);
  assert.equal(rules.hasLineContent({ brand: "无", brand_en: "无" }), false);
  assert.equal(rules.hasLineContent({ product_desc: "无", product_desc_en: "无" }), false);
  assert.equal(rules.hasLineContent({ brand: "示例光学" }), true);
});

test("only rows marked new require code suggestions", () => {
  const rules = loadRequisitionRules();
  const rows = [
    { material_code: "1.MEC.1.001", name: "已有物料", new_code_flag: "否" },
    { category_prefix: "1.MEC.1", name: "新增物料", new_code_flag: "是" },
    { name: "空白默认行" },
  ];

  assert.deepEqual(Array.from(rules.suggestionIndexes(rows)), [1]);
});

test("manual unified material input becomes the category prefix for new-code suggestions", () => {
  const rules = loadRequisitionRules();

  assert.equal(rules.suggestionCategoryPrefix({
    material_code: "1.ELC.7.3.05",
    category_prefix: "",
    new_code_flag: "是",
  }), "1.ELC.7.3.05");
  assert.equal(rules.suggestionCategoryPrefix({
    material_code: "1.ELC.7.3.05.012",
    category_prefix: "",
    new_code_flag: "是",
  }), "1.ELC.7.3.05");
  assert.equal(rules.suggestionCategoryPrefix({
    material_code: "1.ELC.7.3.05.012",
    category_prefix: "1.ELC.7.3.05",
    new_code_flag: "否",
  }), "1.ELC.7.3.05");
});

test("export uses master code for existing rows and suggestion code for new rows", () => {
  const rules = loadRequisitionRules();
  const existing = rules.toExportItem({
    material_code: "1.MEC.1.001",
    name: "已有物料",
    quantity: "2",
    project_code: "PRJ92",
    new_code_flag: "否",
  });
  const pending = rules.toExportItem({
    category_prefix: "1.MEC.1",
    name: "新增物料",
    quantity: "3",
    project_code: "PRJ92",
    new_code_flag: "是",
  });
  const suggested = rules.toExportItem({
    category_prefix: "1.MEC.1",
    name: "新增物料",
    quantity: "3",
    project_code: "PRJ92",
    new_code_flag: "是",
  }, { suggested_code: "1.MEC.1.002" });

  assert.equal(existing.item.code, "1.MEC.1.001");
  assert.equal(existing.error, "");
  assert.equal(pending.item, null);
  assert.match(pending.error, /生成编码建议/);
  assert.equal(suggested.item.code, "1.MEC.1.002");
});

test("requisition export rejects zero or invalid quantity", () => {
  const rules = loadRequisitionRules();

  assert.match(rules.toExportItem({ material_code: "1.MEC.1.001", quantity: "0" }).error, /请购数量/);
  assert.match(rules.toExportItem({ material_code: "1.MEC.1.001", quantity: "abc" }).error, /请购数量/);
});

test("requisition export uses the current manual code ahead of any saved suggestion", () => {
  const rules = loadRequisitionRules();
  const row = {
    material_code: " 1.MEC.1.01.009 ",
    name: "Updated name",
    spec: "UPDATED-09",
    quantity: "2",
    remark: "Updated remark",
    project_code: "PRJ92",
    new_code_flag: "是",
  };
  for (const suggestion of [null, { suggested_code: "1.MEC.1.01.001" }, { suggested_code: "已用完" }]) {
    const result = rules.toExportItem(row, suggestion);
    assert.equal(result.item?.code, "1.MEC.1.01.009");
    assert.equal(result.item.spec, "UPDATED-09");
    assert.equal(result.item.quantity, "2");
    assert.equal(result.item.remark, "Updated remark");
    assert.doesNotMatch(Array.from(result.warnings).join("；"), /编码建议/);
  }
});

test("direct export preserves the selected category without treating it as a complete code", () => {
  const rules = loadRequisitionRules();
  const row = { material_code: "1.MEC.1.01", name: "Pending part", new_code_flag: "是" };
  for (const suggestion of [null, { suggested_code: "已用完" }]) {
    const result = rules.toExportItem(row, suggestion, { allowIncomplete: true });
    assert.equal(result.item.code, "1.MEC.1.01");
    assert.equal(result.item.new_code_flag, "是");
    assert.match(Array.from(result.warnings).join("；"), /正式物料代码待确认/);
  }
  assert.equal(rules.toExportItem(row, null).item, null);
  assert.equal(rules.toExportItem(row, { suggested_code: "1.MEC.1.01.003" }, { allowIncomplete: true }).item.code, "1.MEC.1.01.003");
});

test("incomplete requisition can export after confirmation while invalid quantity stays blocked", () => {
  const rules = loadRequisitionRules();
  const incompleteNew = rules.toExportItem({
    category_prefix: "1.MEC.1",
    name: "待补充物料",
    quantity: "1",
    new_code_flag: "是",
  }, null, { allowIncomplete: true });
  const unresolvedExisting = rules.toExportItem({
    material_code: "1.MEC.1.999",
    name: "未确认已有物料",
    quantity: "2",
    new_code_flag: "否",
    _master_backed: false,
  }, null, { allowIncomplete: true });
  const invalidQuantity = rules.toExportItem({
    name: "数量错误",
    quantity: "0",
    new_code_flag: "是",
  }, null, { allowIncomplete: true });

  assert.ok(incompleteNew.item);
  assert.equal(incompleteNew.item.code, "1.MEC.1");
  assert.match(Array.from(incompleteNew.warnings).join("；"), /正式物料代码待确认/);
  assert.match(Array.from(incompleteNew.warnings).join("；"), /项目/);
  const noSelection = rules.toExportItem({ name: "Pending part", new_code_flag: "是" }, null, { allowIncomplete: true });
  assert.equal(noSelection.item.code, "");
  assert.match(Array.from(noSelection.warnings).join("；"), /编码建议/);
  assert.ok(unresolvedExisting.item);
  assert.equal(unresolvedExisting.item.code, "1.MEC.1.999");
  assert.match(Array.from(unresolvedExisting.warnings).join("；"), /后台物料数据库/);
  assert.equal(invalidQuantity.item, null);
  assert.match(invalidQuantity.error, /请购数量/);
});

test("existing material code must be confirmed by the master database before export", () => {
  const rules = loadRequisitionRules();
  const unresolved = rules.toExportItem({
    material_code: "1.MEC.1.999",
    name: "未知物料",
    quantity: "1",
    project_code: "PRJ92",
    new_code_flag: "否",
    _master_backed: false,
  });
  const resolved = rules.toExportItem({
    material_code: "1.MEC.1.001",
    name: "已有物料",
    quantity: "1",
    project_code: "PRJ92",
    new_code_flag: "否",
    _master_backed: true,
  });

  assert.equal(unresolved.item, null);
  assert.match(unresolved.error, /后台物料数据库/);
  assert.equal(resolved.error, "");
  assert.equal(resolved.item.code, "1.MEC.1.001");
});

test("request-only fields do not invalidate an existing code suggestion", () => {
  const rules = loadRequisitionRules();

  for (const field of ["quantity", "required_date", "purpose", "project_code", "remark", "proxy_purchase_flag"]) {
    assert.equal(rules.affectsSuggestion(field), false);
  }
  for (const field of ["category_prefix", "name", "spec", "brand", "new_code_flag"]) {
    assert.equal(rules.affectsSuggestion(field), true);
  }
});

test("blank request fields inherit the first requisition defaults without replacing explicit values", () => {
  const rules = loadRequisitionRules();
  const defaults = {
    required_date: "2026-08-15",
    project_code: "PRJ92",
    project_name: "DEMO-PRJ-B",
    purpose: "DEMO1000001",
  };

  const inherited = rules.applyRequestDefaults({ name: "继承默认值" }, defaults);
  const explicit = rules.applyRequestDefaults({
    name: "保留单独值",
    required_date: "2026-08-20",
    purpose: "售后备件",
  }, defaults);

  assert.equal(inherited.required_date, "2026-08-15");
  assert.equal(inherited.project_code, "PRJ92");
  assert.equal(inherited.project_name, "DEMO-PRJ-B");
  assert.equal(inherited.purpose, "DEMO1000001");
  assert.equal(explicit.required_date, "2026-08-20");
  assert.equal(explicit.purpose, "售后备件");
});

test("database matches override code-shape guesses and preserve requisition fields", () => {
  const rules = loadRequisitionRules();
  const rows = rules.reconcileMaterialMasters([
    {
      category_prefix: "１．ＯＰＴ．９．８．０７．００１",
      name: "粘贴名称",
      spec: "粘贴型号",
      quantity: "12",
      required_date: "2026-08-01",
      purpose: "DEMO1000001",
      remark: "现场安装",
      new_code_flag: "是",
      proxy_purchase_flag: "是",
    },
    {
      category_prefix: "1.OPT.9.8.07",
      name: "待新增滤光片",
      new_code_flag: "是",
    },
  ], [
    {
      code: "1.OPT.9.8.07.001",
      category_prefix: "1.OPT.9.8.07",
      name: "长波通滤光片",
      spec: "DEMO-LPF-01",
      brand: "示例光学",
      product_desc: "主数据中文描述",
      product_name: "Longpass filter",
      brand_en: "Example Optics",
      product_desc_en: "Master description",
      material_attr: "外购",
      unit: "个",
    },
  ]);

  assert.equal(rows[0].material_code, "1.OPT.9.8.07.001");
  assert.equal(rows[0].category_prefix, "");
  assert.equal(rows[0].new_code_flag, "否");
  assert.equal(rows[0].name, "长波通滤光片");
  assert.equal(rows[0].spec, "DEMO-LPF-01");
  assert.equal(rows[0].quantity, "12");
  assert.equal(rows[0].required_date, "2026-08-01");
  assert.equal(rows[0].purpose, "DEMO1000001");
  assert.equal(rows[0].remark, "现场安装");
  assert.equal(rows[0].proxy_purchase_flag, "是");
  assert.equal(rows[0]._master_backed, true);
  assert.equal(rows[1].material_code, "");
  assert.equal(rows[1].category_prefix, "1.OPT.9.8.07");
  assert.equal(rows[1].new_code_flag, "是");
  assert.equal(rows[1]._master_backed, false);
});

test("material codes missing from the master database become new-code requests", () => {
  const rules = loadRequisitionRules();
  const [line] = rules.reconcileMaterialMasters([
    {
      material_code: "1.ELC.5.3.03.009",
      name: "反射型光纤单元",
      spec: "DEMO-FU-11X",
      quantity: "2",
      new_code_flag: "否",
    },
  ], []);

  assert.equal(line.material_code, "1.ELC.5.3.03.009");
  assert.equal(line.category_prefix, "1.ELC.5.3.03");
  assert.equal(line.new_code_flag, "是");
  assert.equal(line.name, "反射型光纤单元");
  assert.equal(line.spec, "DEMO-FU-11X");
  assert.equal(line.quantity, "2");
  assert.equal(line._lookup_candidate, "1.ELC.5.3.03.009");
  assert.equal(line._master_backed, false);
});

test("suggested codes are compared with the retained input material code", () => {
  const rules = loadRequisitionRules();

  const matching = rules.compareSuggestedCode("１．ＥＬＣ．５．３．０３．００９", "1.ELC.5.3.03.009");
  const different = rules.compareSuggestedCode("1.ELC.5.3.03.009", "1.ELC.5.3.03.010");
  const missing = rules.compareSuggestedCode("", "1.ELC.5.3.03.010");

  assert.equal(matching.state, "match");
  assert.equal(matching.matches, true);
  assert.match(matching.message, /一致/);
  assert.equal(different.state, "mismatch");
  assert.equal(different.matches, false);
  assert.equal(different.input_code, "1.ELC.5.3.03.009");
  assert.match(different.message, /不一致/);
  assert.equal(missing.state, "none");
  assert.equal(missing.matches, null);
});

test("category prefixes and pending-code placeholders are not treated as original material codes", () => {
  const rules = loadRequisitionRules();

  const categoryPrefix = rules.compareSuggestedCode("1.ELC.7.3.05", "1.ELC.7.3.05.002");
  const pendingPrefix = rules.compareSuggestedCode("1.ELC.7.3.05（待编码）", "1.ELC.7.3.05.002");

  assert.equal(categoryPrefix.state, "none");
  assert.equal(categoryPrefix.matches, null);
  assert.equal(categoryPrefix.message, "");
  assert.equal(pendingPrefix.state, "none");
  assert.equal(pendingPrefix.matches, null);
  assert.equal(pendingPrefix.message, "");
});
