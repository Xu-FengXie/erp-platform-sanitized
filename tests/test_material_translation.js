const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const modulePath = path.join(__dirname, "..", "app", "static", "material_translation.js");

function input(name, value = "", mode = "") {
  const listeners = new Map();
  return {
    name,
    value,
    dataset: mode ? { translationMode: mode } : {},
    title: "",
    classList: { add() {}, remove() {} },
    addEventListener(type, listener) {
      const group = listeners.get(type) || [];
      group.push(listener);
      listeners.set(type, group);
    },
    dispatch(type) {
      (listeners.get(type) || []).forEach((listener) => listener({ target: this }));
    },
  };
}

function scopeWith(values = {}, modes = {}) {
  const fields = new Map(Object.keys(values).map((name) => [name, input(name, values[name], modes[name])]));
  return {
    fields,
    querySelector(selector) {
      const match = selector.match(/\[name="([^"]+)"\]/);
      return match ? fields.get(match[1]) || null : null;
    },
  };
}

test("translation request omits an old automatic value but preserves manual English", () => {
  const Translation = require(modulePath);
  const scope = scopeWith({
    name: "新物料名称",
    product_name: "Old automatic name",
    product_desc: "新产品描述",
    product_desc_en: "Approved description",
    brand: "新品牌",
    brand_en: "",
  }, {
    product_name: "auto",
    product_desc_en: "manual",
  });

  assert.deepEqual(Translation.readItem(scope), {
    name: "新物料名称",
    product_name: "",
    product_desc: "新产品描述",
    product_desc_en: "Approved description",
    brand: "新品牌",
    brand_en: "",
  });
});

test("translation result fills blank and automatic fields without overwriting manual English", () => {
  const Translation = require(modulePath);
  const scope = scopeWith({
    name: "伺服电机",
    product_name: "Old automatic name",
    product_desc: "产品说明",
    product_desc_en: "Approved description",
    brand: "米思米",
    brand_en: "",
  }, {
    product_name: "auto",
    product_desc_en: "manual",
  });

  Translation.applyResult(scope, {
    product_name: "Servo motor",
    product_desc_en: "Translated description",
    brand_en: "MISUMI",
    sources: {
      product_name: "history",
      product_desc_en: "offline",
      brand_en: "history",
    },
  });

  assert.equal(scope.fields.get("product_name").value, "Servo motor");
  assert.equal(scope.fields.get("product_name").dataset.translationMode, "auto");
  assert.equal(scope.fields.get("product_desc_en").value, "Approved description");
  assert.equal(scope.fields.get("brand_en").value, "MISUMI");
  assert.match(scope.fields.get("brand_en").title, /历史术语/);
});

test("quick edits to three Chinese fields are translated in one request", async () => {
  const Translation = require(modulePath);
  const scope = scopeWith({
    name: "伺服电机",
    product_name: "",
    product_desc: "工业伺服电机",
    product_desc_en: "",
    brand: "米思米",
    brand_en: "",
  });
  const calls = [];
  Translation.bindScope(scope, {
    debounce: 5,
    api: async (_path, options) => {
      calls.push(JSON.parse(options.body));
      await new Promise((resolve) => setTimeout(resolve, 20));
      return { results: [{
        product_name: "Servo motor",
        product_desc_en: "Industrial servo motor",
        brand_en: "MISUMI",
        sources: {},
      }] };
    },
  });

  scope.fields.get("name").dispatch("input");
  scope.fields.get("product_desc").dispatch("input");
  scope.fields.get("brand").dispatch("input");
  await new Promise((resolve) => setTimeout(resolve, 80));

  assert.equal(calls.length, 1);
});

test("untranslated fields are identified without touching manual English or blank optional inputs", async () => {
  const Translation = require(modulePath);
  const scope = scopeWith({ name: "反光贴", product_name: "Old model name", brand: "品牌", brand_en: "Approved", product_desc: "", product_desc_en: "" }, {
    product_name: "auto", brand_en: "manual",
  });
  scope.fields.get("product_name").dataset.translationSource = "旧名称";
  let unavailable;
  await Translation.translateScopes([scope], {
    api: async () => ({ results: [{ sources: { product_name: "unavailable", brand_en: "provided", product_desc_en: "empty" } }] }),
    onTranslated: (_scope, _result, fields) => { unavailable = fields; },
  });
  assert.deepEqual(unavailable, ["product_name"]);
  assert.equal(scope.fields.get("product_name").value, "");
  assert.match(scope.fields.get("product_name").title, /暂不可用/);
  assert.equal(scope.fields.get("brand_en").value, "Approved");
  assert.equal(scope.fields.get("product_desc_en").title, "");
});

test("main and share pages load translation support before their page scripts", () => {
  for (const [htmlPath, pageScript] of [
    ["app/static/index.html", "/static/app.js"],
    ["app/static/material_share.html", "/static/material_share.js"],
  ]) {
    const source = fs.readFileSync(path.join(__dirname, "..", htmlPath), "utf8");
    const translationIndex = source.indexOf("/static/material_translation.js");
    const pageIndex = source.indexOf(pageScript);
    assert.ok(translationIndex > 0);
    assert.ok(pageIndex > translationIndex);
  }
});

test("main keeps suggestion translation and share batches translation without suggestions", () => {
  const read = file => fs.readFileSync(path.join(__dirname, "..", "app/static", file), "utf8");
  const main = read("app.js");
  const start = main.indexOf("async function runBatchSuggest");
  const block = main.slice(start, main.indexOf("function renderBatch", start));
  assert.match(block, /MaterialTranslation\.translateScopes/);
  assert.ok(block.indexOf("MaterialTranslation.translateScopes") < block.indexOf("/api/suggest/materials/batch"));
  const share = read("material_share.js");
  assert.match(share, /function flushShareTranslations[\s\S]*?MaterialTranslation\.translateScopes/);
  assert.doesNotMatch(share, /\/api\/suggest\/materials\/batch/);
});
