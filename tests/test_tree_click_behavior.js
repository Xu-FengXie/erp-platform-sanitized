const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const cases = [
  ["app/static/material_share.js", "toggleTreeNode"],
];

test("new material workbench no longer has its own category tree", () => {
  const html = fs.readFileSync(path.join(__dirname, "../app/static/index.html"), "utf8");
  const source = fs.readFileSync(path.join(__dirname, "../app/static/app.js"), "utf8");
  assert.doesNotMatch(html, /id="(?:categoryTree|treeSearch)"/);
  assert.doesNotMatch(source, /toggleMainTreeNode\(/);
});

for (const [relativePath, toggleFunction] of cases) {
  test(`${relativePath} expands a parent when its category row is clicked`, () => {
    const source = fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");

    assert.match(source, /LazyCategoryTree\.nodeHasChildren\(/);
    assert.match(source, new RegExp(`if \\(hasChildren\\) await ${toggleFunction}\\(prefix\\)`));
  });

  test(`${relativePath} does not render a separate arrow control`, () => {
    const source = fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");

    assert.doesNotMatch(source, /data-(?:category|tree)-toggle/);
    assert.ok(source.includes('` aria-expanded="${expanded ? "true" : "false"}"`'));
  });
}

test("tree styles do not reserve a column for arrow controls", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");

  assert.doesNotMatch(source, /\.category-tree-toggle/);
  assert.doesNotMatch(source, /\.share-tree-toggle/);
});

test("category tree stays fixed while its node list scrolls independently", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");
  const panelRule = source.match(/\.tree-panel\s*\{([^}]*)\}/s)?.[1] || "";
  const scrollRule = source.match(/#categoryTree,\s*#shareCategoryTree\s*\{([^}]*)\}/s)?.[1] || "";

  assert.match(panelRule, /position:\s*sticky/);
  assert.match(panelRule, /top:\s*0/);
  assert.match(panelRule, /overflow:\s*hidden/);
  assert.match(scrollRule, /overflow-y:\s*scroll/);
  assert.match(scrollRule, /min-height:\s*0/);
  assert.match(source, /\.workbench\s+\.draggable-panel\s*\{\s*position:\s*relative/);
  assert.doesNotMatch(source, /(?:^|\n)\.draggable-panel\s*\{\s*position:\s*relative/);
  assert.doesNotMatch(source, /\.share-layout\s+\.tree-panel\s*\{[^}]*min-height:/s);
});

test("category tree typography clearly separates code name and metadata", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");
  const codeRule = source.match(/\.category-tree-select \.code,\s*\.share-tree-prefix\s*\{([^}]*)\}/s)?.[1] || "";
  const nameRule = source.match(/\.category-tree-name,\s*\.share-tree-name\s*\{([^}]*)\}/s)?.[1] || "";
  const metaRule = source.match(/\.category-tree-select \.meta,\s*\.share-tree-count,\s*\.share-tree-full-name\s*\{([^}]*)\}/s)?.[1] || "";
  const spacingRule = source.match(/\.category-tree-rows,\s*\.category-tree-search-results,\s*\.share-tree-rows,\s*\.share-tree-search-results\s*\{([^}]*)\}/s)?.[1] || "";

  assert.match(codeRule, /font-variant-numeric:\s*tabular-nums/);
  assert.match(codeRule, /font-weight:\s*700/);
  assert.match(nameRule, /font-weight:\s*600/);
  assert.match(nameRule, /line-height:\s*1\.45/);
  assert.match(metaRule, /line-height:\s*1\.4/);
  assert.match(spacingRule, /gap:\s*5px/);
  assert.match(`${codeRule}${nameRule}${metaRule}`, /letter-spacing:\s*0/);
});

test("category tree keeps codes close to names", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "app/static/styles.css"), "utf8");
  const mainRule = source.match(/\.category-tree-select\s*\{([^}]*)\}/s)?.[1] || "";
  const shareRule = source.match(/\.share-tree-select,\s*\.share-tree-search-result\s*\{([^}]*)\}/s)?.[1] || "";

  assert.match(mainRule, /grid-template-columns:\s*max-content\s+minmax\(0,\s*1fr\)/);
  assert.match(shareRule, /grid-template-columns:\s*max-content\s+minmax\(0,\s*1fr\)/);
  assert.match(mainRule, /gap:\s*3px\s+5px/);
  assert.match(shareRule, /gap:\s*3px\s+5px/);
  assert.doesNotMatch(`${mainRule}${shareRule}`, /minmax\((?:64|86)px,\s*max-content\)/);
});
