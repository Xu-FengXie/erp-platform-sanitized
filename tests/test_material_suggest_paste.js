const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadParser() {
  const context = { window: {} };
  const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "material_suggest_paste.js"),
    "utf8",
  );
  vm.runInNewContext(source, context);
  return context.window.MaterialSuggestPaste;
}

test("purchase request paste imports only rows marked for new material coding", () => {
  const parser = loadParser();
  const headers = [
    "序号", "请购人", "物料代码", "名称", "型号规格", "全名(中文)", "名称(英文)", "全名(英文)",
    "商品品牌", "商品品牌(英文)", "单位", "数量", "需求到货时间", "用途/申请原因", "备注",
    "是否需要新增物料代码/物料分类（默认或空白为否）", "是否代购物料（默认或空白为否）",
  ];
  const marked = [
    "1", "张三", "1.MEC.5.6.01（待编码）", "隔板接头", "EX2E06-00AJ", "面板安装接头",
    "Bulkhead fitting", "Panel mounted bulkhead fitting", "SMC", "SMC", "个", "2", "2026-07-20",
    "项目A", "", "是", "",
  ];
  const unmarked = [
    "2", "张三", "1.MEC.5.6.01.001", "隔板接头", "EX2E02-00A", "", "", "", "SMC", "SMC",
    "个", "1", "2026-07-20", "项目A", "", "", "",
  ];

  const result = parser.parse(
    [headers, marked, unmarked].map((row) => row.join("\t")).join("\n"),
    { defaultMaterialAttr: "外购" },
  );

  assert.equal(result.total, 1);
  assert.deepEqual(
    JSON.parse(JSON.stringify(result.items[0])),
    {
      category_prefix: "1.MEC.5.6.01",
      name: "隔板接头",
      spec: "EX2E06-00AJ",
      product_desc: "面板安装接头",
      product_name: "Bulkhead fitting",
      product_desc_en: "Panel mounted bulkhead fitting",
      brand: "SMC",
      brand_en: "SMC",
      unit: "个",
      material_attr: "外购",
    },
  );
});

test("blank pasted unit defaults to 个 without replacing an explicit unit", () => {
  const parser = loadParser();
  const text = [
    ["分类前缀", "物料名称", "规格型号", "计量单位"].join("\t"),
    ["1.MEC.5.6.01", "隔板接头", "EX2E06-00AJ", ""].join("\t"),
    ["1.MEC.5.6.01", "气管", "EXT0503", "米"].join("\t"),
  ].join("\n");

  const result = parser.parse(text);

  assert.equal(result.items[0].unit, "个");
  assert.equal(result.items[1].unit, "米");
});

test("separator-only cells and quoted empty values stay empty during paste parsing", () => {
  const parser = loadParser();
  const text = [
    ["物料编码", "物料名称", "规格型号", "产品描述", "商品品牌", "Brand"].join("\t"),
    ["1.MEC.5.6.01（待编码）", "\u00a0 新型安装座 \u200b", "''", "\"\"", "\ufeff 米思米 \u3000", "''"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 1);
  assert.equal(result.items[0].name, "新型安装座");
  assert.equal(result.items[0].spec, "");
  assert.equal(result.items[0].product_desc, "");
  assert.equal(result.items[0].brand, "米思米");
  assert.equal(result.items[0].brand_en, "");
});

test("purchase requisition paste keeps existing and new material rows with request fields", () => {
  const parser = loadParser();
  const headers = [
    "序号", "请购人", "物料代码", "名称", "型号规格", "产品描述", "Product name", "Product description",
    "商品品牌", "Brand", "单位", "数量", "需求到货时间", "用途（项目）", "备注",
    "是否新增物料代码（默认或空白为否）", "是否代购物料（默认或空白为否）",
  ];
  const existing = [
    "1", "张三", "1.MEC.5.6.01.003", "隔板接头", "EX2E06-00AJ", "面板安装接头",
    "Bulkhead fitting", "Panel mounted fitting", "SMC", "SMC", "个", "2", "2026-07-20",
    "DEMO1000001", "安装使用", "否", "是",
  ];
  const newMaterial = [
    "2", "李四", "1.MEC.5.6.01（待编码）", "新型隔板接头", "NEW-01", "新型接头",
    "New fitting", "New panel fitting", "新品牌", "New Brand", "", "3", "2026-07-25",
    "试制项目", "", "是", "",
  ];

  const result = parser.parsePurchase(
    [headers, existing, newMaterial].map((row) => row.join("\t")).join("\n"),
    { defaultMaterialAttr: "外购" },
  );

  assert.equal(result.total, 2);
  assert.deepEqual(
    JSON.parse(JSON.stringify(result.items[0])),
    {
      requester: "张三",
      material_code: "1.MEC.5.6.01.003",
      category_prefix: "",
      name: "隔板接头",
      spec: "EX2E06-00AJ",
      product_desc: "面板安装接头",
      product_name: "Bulkhead fitting",
      product_desc_en: "Panel mounted fitting",
      brand: "SMC",
      brand_en: "SMC",
      unit: "个",
      material_attr: "外购",
      quantity: "2",
      required_date: "2026-07-20",
      purpose: "DEMO1000001",
      remark: "安装使用",
      new_code_flag: "否",
      proxy_purchase_flag: "是",
    },
  );
  assert.equal(result.items[1].material_code, "");
  assert.equal(result.items[1].category_prefix, "1.MEC.5.6.01");
  assert.equal(result.items[1].unit, "个");
  assert.equal(result.items[1].remark, "无");
  assert.equal(result.items[1].new_code_flag, "是");
  assert.equal(result.items[1].proxy_purchase_flag, "否");
});

test("legacy bilingual requisition headers map every material field", () => {
  const parser = loadParser();
  const headers = [
    "物料编码", "品名(中文)", "型号、主要规格", "长描述(中文)",
    "品名(英文)", "长描述(英文)", "品牌(中英文)", "单位",
  ];
  const row = [
    "1.OPT.9.8.07", "长波通滤光片", "DEMO-LPF-01",
    "Ø10.0 mm,T: 600 - 700 nm,OD2: 400 - 500 nm",
    "Longpass filter", "Ø10.0 mm,T: 600 - 700 nm,OD2: 400 - 500 nm",
    "示例光学&Example Optics", "个",
  ];

  const result = parser.parsePurchase(
    [headers, row].map((cells) => cells.join("\t")).join("\n"),
  );

  assert.equal(result.total, 1);
  assert.deepEqual(
    JSON.parse(JSON.stringify(result.items[0])),
    {
      requester: "",
      material_code: "",
      category_prefix: "1.OPT.9.8.07",
      name: "长波通滤光片",
      spec: "DEMO-LPF-01",
      product_desc: "Ø10.0 mm,T: 600 - 700 nm,OD2: 400 - 500 nm",
      product_name: "Longpass filter",
      product_desc_en: "Ø10.0 mm,T: 600 - 700 nm,OD2: 400 - 500 nm",
      brand: "示例光学",
      brand_en: "Example Optics",
      unit: "个",
      material_attr: "外购",
      quantity: "1",
      required_date: "",
      purpose: "",
      remark: "无",
      new_code_flag: "是",
      proxy_purchase_flag: "否",
    },
  );
});

test("a full material code stays existing when no new-code flag column exists", () => {
  const parser = loadParser();
  const text = [
    ["物料编码", "品名(中文)", "型号、主要规格"].join("\t"),
    ["1.OPT.9.8.07.001", "长波通滤光片", "DEMO-LPF-01"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 1);
  assert.equal(result.items[0].new_code_flag, "否");
  assert.equal(result.items[0].material_code, "1.OPT.9.8.07.001");
  assert.equal(result.items[0].category_prefix, "");
});

test("variant standard-template headers intelligently recognize code quantity and date", () => {
  const parser = loadParser();
  const text = [
    ["物料编号", "中文品名", "型号、主要规格", "申请数量（必填）", "要求交期", "用途/项目"].join("\t"),
    ["1．OPT．9．8．07．001", "长波通滤光片", "62981", "1,200 个", "2026年7月20日", "DEMO1000001"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 1);
  assert.equal(result.items[0].material_code, "1.OPT.9.8.07.001");
  assert.equal(result.items[0].spec, "62981");
  assert.equal(result.items[0].quantity, "1200");
  assert.equal(result.items[0].required_date, "2026-07-20");
  assert.equal(result.items[0].purpose, "DEMO1000001");
  assert.equal(result.items[0].new_code_flag, "否");
});

test("Excel serial dates and quantities with units are normalized only in mapped fields", () => {
  const parser = loadParser();
  const text = [
    ["料号", "物料名称", "规格型号", "需求量", "到货日期"].join("\t"),
    ["1.OPT.9.8.07.002", "长波通滤光片", "46223", "2.5件", "46223"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 1);
  assert.equal(result.items[0].spec, "46223");
  assert.equal(result.items[0].quantity, "2.5");
  assert.equal(result.items[0].required_date, "2026-07-20");
});

test("standard-template title rows before the table header are skipped automatically", () => {
  const parser = loadParser();
  const text = [
    "物料采购申请单",
    ["申请部门", "PMC", "申请日期", "2026-07-14"].join("\t"),
    ["物料编码", "物料名称", "规格型号", "请购数量", "需求时间"].join("\t"),
    ["1.OPT.9.8.07.001", "长波通滤光片", "DEMO-LPF-01", "3", "2026/7/20"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 1);
  assert.equal(result.items[0].material_code, "1.OPT.9.8.07.001");
  assert.equal(result.items[0].quantity, "3");
  assert.equal(result.items[0].required_date, "2026-07-20");
});

test("headerless compact rows recognize category name and specification", () => {
  const parser = loadParser();
  const text = [
    ["1.MEC.6.1.01", "示例基座板", "DEMO-MECH-91-1688A"].join("\t"),
    ["1.MEC.6.1.01", "示例转换板2", "DEMO-MECH-91-1689A"].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 2);
  assert.equal(result.items[0].material_code, "");
  assert.equal(result.items[0].category_prefix, "1.MEC.6.1.01");
  assert.equal(result.items[0].name, "示例基座板");
  assert.equal(result.items[0].spec, "DEMO-MECH-91-1688A");
  assert.equal(result.items[0].new_code_flag, "是");
  assert.match(result.warnings.join("；"), /分类前缀.*物料名称.*规格型号/);
});

test("headerless rows without a category start at material name without shifting fields", () => {
  const parser = loadParser();
  const text = [
    [
      "数字光纤传感器", "DEMO-FS-11N", "NPN主单元", "Digital fibre-optic sensor",
      "NPN main module", "示例传感器", "Example Sensor", "个",
    ].join("\t"),
    [
      "电解电容缓冲模块", "DEMO-UF-01", "24VDC、4A电解电容缓冲模块",
      "Electrolytic Capacitor Buffer Module", "48VDC, 20A electrolytic capacitor buffer module",
      "示例电源", "Example Power",
    ].join("\t"),
  ].join("\n");

  const result = parser.parsePurchase(text);

  assert.equal(result.total, 2);
  assert.deepEqual(
    JSON.parse(JSON.stringify(result.items[0])),
    {
      requester: "",
      material_code: "",
      category_prefix: "",
      name: "数字光纤传感器",
      spec: "DEMO-FS-11N",
      product_desc: "NPN主单元",
      product_name: "Digital fibre-optic sensor",
      product_desc_en: "NPN main module",
      brand: "示例传感器",
      brand_en: "Example Sensor",
      unit: "个",
      material_attr: "外购",
      quantity: "1",
      required_date: "",
      purpose: "",
      remark: "无",
      new_code_flag: "是",
      proxy_purchase_flag: "否",
    },
  );
  assert.equal(result.items[1].name, "电解电容缓冲模块");
  assert.equal(result.items[1].spec, "DEMO-UF-01");
  assert.equal(result.items[1].brand, "示例电源");
  assert.equal(result.items[1].brand_en, "Example Power");
  assert.equal(result.items[1].unit, "个");
  assert.match(result.warnings.join("；"), /未提供物料分类.*物料名称/);
});
