const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const modulePath = path.join(__dirname, "..", "app/static/category_cascade.js");

class FakeClassList {
  constructor(node) {
    this.node = node;
  }

  values() {
    return new Set(String(this.node.className || "").split(/\s+/).filter(Boolean));
  }

  write(values) {
    this.node.className = [...values].join(" ");
  }

  add(...names) {
    const values = this.values();
    names.forEach((name) => values.add(name));
    this.write(values);
  }

  toggle(name, enabled) {
    const values = this.values();
    if (enabled) values.add(name);
    else values.delete(name);
    this.write(values);
  }
}

class FakeElement {
  constructor(tagName) {
    this.tagName = String(tagName || "div").toUpperCase();
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.listeners = {};
    this.className = "";
    this.classList = new FakeClassList(this);
    this.value = "";
    this.textContent = "";
    this.title = "";
    this.type = "";
    this.name = "";
    this.hidden = false;
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes) {
    this.children = [...nodes];
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  addEventListener(type, handler) {
    this.listeners[type] = handler;
  }

  removeEventListener(type, handler) {
    if (this.listeners[type] === handler) delete this.listeners[type];
  }

  dispatch(type) {
    this.listeners[type]?.({ target: this, stopPropagation() {} });
  }

  contains(node) {
    if (node === this) return true;
    return this.children.some((child) => child.contains?.(node));
  }

  focus() {
    this.focused = true;
  }
}

function findByClass(root, className) {
  const matches = [];
  const visit = (node) => {
    if (String(node.className || "").split(/\s+/).includes(className)) matches.push(node);
    (node.children || []).forEach(visit);
  };
  visit(root);
  return matches;
}

async function flushPromises() {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
}

test("category path candidates preserve every code level and remove pending marker", () => {
  const { prefixCandidates } = require(modulePath);

  assert.deepEqual(prefixCandidates("1.MEC.2.7.07.（待编码）"), [
    "1",
    "1.MEC",
    "1.MEC.2",
    "1.MEC.2.7",
    "1.MEC.2.7.07",
  ]);
  assert.deepEqual(prefixCandidates("1.MEC.6.1.01.0457"), [
    "1",
    "1.MEC",
    "1.MEC.6",
    "1.MEC.6.1",
    "1.MEC.6.1.01",
    "1.MEC.6.1.01.0457",
  ]);
});

test("category level labels show the local code segment and category name", () => {
  const { levelOptionLabel } = require(modulePath);

  assert.equal(levelOptionLabel({ prefix: "1.ELC.0.0.01", name: "配电机柜" }), "01 配电机柜");
  assert.equal(levelOptionLabel({ prefix: "1.ELC", name: "电气类" }), "ELC 电气类");
});

test("category source caches roots and each direct-child request", async () => {
  const { createSource } = require(modulePath);
  let rootCalls = 0;
  let childCalls = 0;
  const source = createSource({
    loadRoots: async () => {
      rootCalls += 1;
      return [{ prefix: "1", name: "原材料", has_children: true }];
    },
    loadChildren: async (prefix) => {
      childCalls += 1;
      return [{ prefix: `${prefix}.ELC`, name: "电气类", has_children: true }];
    },
  });

  const [rootsA, rootsB] = await Promise.all([source.roots(), source.roots()]);
  const [childrenA, childrenB] = await Promise.all([source.children("1"), source.children("1")]);

  assert.equal(rootCalls, 1);
  assert.equal(childCalls, 1);
  assert.deepEqual(rootsA, rootsB);
  assert.deepEqual(childrenA, childrenB);

  source.reset([{ prefix: "9", name: "成品", has_children: true }]);
  assert.deepEqual(await source.roots(), [{ prefix: "9", name: "成品", has_children: true }]);
  assert.equal(rootCalls, 1);
  await source.children("9");
  assert.equal(childCalls, 2);
});

test("category cascade drills through direct children inside one dropdown", async () => {
  const previousDocument = global.document;
  const documentListeners = {};
  global.document = {
    createElement: (tagName) => new FakeElement(tagName),
    addEventListener: (type, handler) => { documentListeners[type] = handler; },
    removeEventListener: (type, handler) => {
      if (documentListeners[type] === handler) delete documentListeners[type];
    },
  };
  try {
    const { attach, createSource } = require(modulePath);
    const requestedParents = [];
    const source = createSource({
      loadRoots: async () => [
        { prefix: "1", name: "原材料", has_children: true },
        { prefix: "2", name: "半成品", has_children: true },
      ],
      loadChildren: async (prefix) => {
        requestedParents.push(prefix);
        return {
          "1": [{ prefix: "1.MEC", name: "机械类", has_children: true }],
          "1.MEC": [{ prefix: "1.MEC.5", name: "连接件", has_children: false }],
          "2": [{ prefix: "2.ASM", name: "装配件", has_children: false }],
        }[prefix] || [];
      },
    });
    const host = new FakeElement("div");
    const controller = attach(host, { source });
    await controller.ready;

    const triggers = findByClass(host, "category-dropdown-trigger");
    assert.equal(triggers.length, 1);
    assert.equal(findByClass(host, "category-dropdown-popover").length, 1);
    assert.equal(findByClass(host, "category-dropdown-option").length, 2);

    triggers[0].dispatch("click");
    assert.equal(findByClass(host, "category-dropdown-popover")[0].hidden, false);
    findByClass(host, "category-dropdown-option")[0].dispatch("click");
    await flushPromises();
    let options = findByClass(host, "category-dropdown-option");
    assert.equal(options.length, 1);
    assert.equal(options[0].dataset.categoryPrefix, "1.MEC");
    assert.equal(findByClass(host, "category-dropdown-back").length, 1);

    findByClass(host, "category-dropdown-back")[0].dispatch("click");
    assert.equal(controller.getValue(), "");
    options = findByClass(host, "category-dropdown-option");
    assert.equal(options.length, 2);

    options[0].dispatch("click");
    await flushPromises();
    findByClass(host, "category-dropdown-option")[0].dispatch("click");
    await flushPromises();
    options = findByClass(host, "category-dropdown-option");
    assert.equal(options[0].dataset.categoryPrefix, "1.MEC.5");
    options[0].dispatch("click");
    await flushPromises();
    assert.equal(controller.getValue(), "1.MEC.5");
    assert.equal(controller.getSelectedPath().length, 3);
    assert.equal(findByClass(host, "category-dropdown-popover")[0].hidden, true);
    assert.match(triggers[0].textContent, /1\.MEC\.5/);
    assert.deepEqual(requestedParents, ["1", "1.MEC"]);
  } finally {
    global.document = previousDocument;
  }
});

test("editable category cascade accepts manual code in the same selector", async () => {
  const previousDocument = global.document;
  global.document = {
    createElement: (tagName) => new FakeElement(tagName),
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const { attach, createSource } = require(modulePath);
    const changes = [];
    const source = createSource({
      loadRoots: async () => [{ prefix: "1", name: "原材料", has_children: true }],
      loadChildren: async () => [],
    });
    const host = new FakeElement("div");
    const controller = attach(host, {
      source,
      editable: true,
      value: "1.OPT.9.8.07",
      onChange: (value) => changes.push(value),
    });
    await controller.ready;

    const editors = findByClass(host, "category-dropdown-input");
    const toggles = findByClass(host, "category-dropdown-toggle");
    assert.equal(editors.length, 1);
    assert.equal(toggles.length, 1);
    assert.equal(editors[0].type, "text");
    assert.equal(editors[0].value, "1.OPT.9.8.07");
    assert.equal(toggles[0].attributes["aria-label"], "展开逐级分类");

    toggles[0].dispatch("click");
    assert.equal(findByClass(host, "category-dropdown-popover")[0].hidden, false);

    editors[0].value = "１．ＭＥＣ．５．６．０１";
    editors[0].dispatch("input");

    assert.equal(controller.getValue(), "1.MEC.5.6.01");
    assert.equal(changes.at(-1), "1.MEC.5.6.01");
  } finally {
    global.document = previousDocument;
  }
});

for (const relativePath of ["app/static/app.js", "app/static/material_share.js"]) {
  test(`${relativePath} uses the shared cascade for batch category selection`, () => {
    const source = fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
    const start = source.indexOf("function batchSuggestRowTemplate");
    const end = source.indexOf("function ensureBatch", start);
    const templateBlock = source.slice(start, end);

    assert.match(source, /CategoryCascade\.attach\(/);
    assert.match(templateBlock, /data-category-cascade/);
    assert.doesNotMatch(templateBlock, /list="(?:share)?CategoryOptions"/);
  });
}

test("both pages load the shared category cascade before their page script", () => {
  for (const relativePath of ["app/static/index.html", "app/static/material_share.html"]) {
    const source = fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
    const cascadeIndex = source.indexOf("/static/category_cascade.js");
    const pageScriptIndex = Math.max(source.indexOf("/static/app.js"), source.indexOf("/static/material_share.js"));

    assert.ok(cascadeIndex > 0);
    assert.ok(pageScriptIndex > cascadeIndex);
  }
});

test("main single-material form uses the same multi-level category cascade", () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "app/static/index.html"), "utf8");
  const script = fs.readFileSync(path.join(__dirname, "..", "app/static/app.js"), "utf8");

  assert.match(html, /id="materialCategoryCascade"/);
  assert.doesNotMatch(html, /name="category_prefix"\s+list="categoryOptions"/);
  assert.match(script, /function initMaterialCategoryCascade/);
  assert.match(script, /materialCategoryCascade\?\.setValue/);
});

test("cascade styles expose one compact drill-down dropdown", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");
  const baseBatchRowRule = source.match(/\.batch-suggest-table tbody tr\s*\{[^}]*\}/s)?.[0] || "";

  assert.match(source, /\.batch-category-cascade\s*\{[^}]*display:\s*grid/s);
  assert.match(source, /\.category-dropdown-trigger\s*\{[^}]*width:\s*100%/s);
  assert.match(source, /\.category-dropdown-popover\s*\{[^}]*position:\s*absolute/s);
  assert.match(source, /\.category-dropdown-options\s*\{[^}]*overflow-y:\s*auto/s);
  assert.match(source, /\.category-dropdown-option\s*\{[^}]*display:\s*grid/s);
  assert.match(source, /\.category-dropdown-toggle\s*\{[^}]*position:\s*absolute/s);
  assert.match(source, /\.category-dropdown-input\s*\{[^}]*padding-right:/s);
  assert.doesNotMatch(source, /\.batch-category-levels\s*\{/s);
  assert.match(source, /\.batch-category-note\s*\{[^}]*overflow-wrap:\s*anywhere/s);
  assert.match(baseBatchRowRule, /grid-template-columns:\s*repeat\(5,/s);
  assert.match(source, /@media \(max-width:\s*680px\)[\s\S]*\.batch-suggest-table tbody td\.batch-category-cell\s*\{[^}]*grid-column:\s*1\s*\/\s*3/s);
});
