const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const context = { window: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../app/static/drawing_material_info.js"), "utf8"), context);
const info = context.window.DrawingMaterialInfo;

test("drawing search covers linked material data and normalizes fullwidth and separators", () => {
  const row = {
    drawing_no: "DEMO-LEGACY-810002", material_code: "1.DEMO.M.1.001", material_name: "定位支架",
    material_description: "精密定位", material_supplier: "供应商甲、供应商乙",
    material_product_name: "Precision bracket", material_description_en: "Positioning assembly",
    material_brand: "测试品牌", material_brand_en: "Test Brand", material_unit: "个",
    material: "removed-material", surface_treatment: "removed-surface", remark: "removed-remark",
  };
  for (const query of ["１．ｍｅｃ．１．００１", "jg_000002", "定位支架", "精密定位", "供应商乙", "PRECISION", "positioning", "测试品牌", "test brand", ""]) {
    assert.equal(info.matchesQuery(row, query), true, query);
  }
  for (const query of ["unknown", "removed-material", "removed-surface", "removed-remark"]) {
    assert.equal(info.matchesQuery(row, query), false, query);
  }
  assert.equal(info.matchesQuery({}, "missing"), false);
});

test("shared drawing metadata excludes retired fields and handles unbound drawings", () => {
  const rows = info.metadataRows({ material_name: "支架", material_description: "精密定位", material_supplier: "供应商甲" });
  const values = new Map(rows);
  assert.equal(values.get("物料代码"), "未绑定");
  assert.equal(values.get("物料名称"), "支架");
  assert.equal(values.get("描述"), "精密定位");
  for (const label of ["材质", "表面处理", "备注", "供应商", "Product name", "Product description", "计量单位"]) assert.equal(values.has(label), false);
});
