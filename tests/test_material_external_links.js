const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const read = (file) => fs.readFileSync(path.join(root, file), "utf8");
const context = { window: {}, URL };
vm.runInNewContext(read("app/static/material_external_links.js"), context);
const links = context.window.MaterialExternalLinks;

test("known brands produce official homepage and model-search links", () => {
  const result = links.resolve({ brand: "米思米", brand_en: "MISUMI", spec: "SUS304-PL-10", public_catalog_model: "SUS304-PL-10" });
  assert.equal(result.brand.name, "米思米");
  assert.match(result.brand.url, /^https:\/\/cn\.misumi-ec\.com\//);
  assert.match(result.product.url, /^https:\/\/cn\.misumi-ec\.com\//);
  assert.match(decodeURIComponent(result.product.url), /SUS304-PL-10/);
  assert.equal(result.product.kind, "official-search");
});

test("Chinese and English aliases resolve to the same brand", () => {
  const chinese = links.resolve({ brand: "欧姆龙", spec: "E2E-X5ME1", public_catalog_model: "E2E-X5ME1" });
  const english = links.resolve({ brand_en: "OMRON", spec: "E2E-X5ME1", public_catalog_model: "E2E-X5ME1" });
  assert.equal(chinese.brand.key, "omron");
  assert.equal(english.brand.key, "omron");
  assert.equal(chinese.product.url, english.product.url);
});

test("placeholder and unknown brand values never become external links", () => {
  for (const value of ["", "*", "NA", "无", "-"]) {
    const result = links.resolve({ brand: value, brand_en: value, spec: "MODEL-1" });
    assert.equal(result.brand, null);
    assert.equal(result.product, null);
  }
  const unknown = links.resolve({ brand: "内部供应商", spec: "MODEL-1" });
  assert.equal(unknown.brand, null);
  assert.equal(unknown.product, null);
});

test("missing model only exposes the brand homepage", () => {
  const result = links.resolve({ brand: "菲尼克斯", spec: "NA" });
  assert.ok(result.brand?.url);
  assert.equal(result.product, null);
});

test("links are generated locally without a network request", () => {
  const script = read("app/static/material_external_links.js");
  assert.doesNotMatch(script, /fetch\(|XMLHttpRequest|navigator\.sendBeacon/);
});

test("spec cells prefer an effective PDF and preserve unknown models as escaped text", () => {
  const html = links.renderSpec({spec: 'JG-1', drawing_preview_url: '/api/public/drawings/JG-1/preview', brand: 'MISUMI'});
  assert.match(html, /class="drawing-preview-link"/);
  assert.match(html, /href="\/api\/public\/drawings\/JG-1\/preview"/);
  assert.doesNotMatch(html, /misumi-ec/);
  assert.equal(links.renderSpec({spec: '<unknown>"'}), '&lt;unknown&gt;&quot;');
  assert.equal(links.renderSpec({spec: ''}), '');
});

test("BOM models reuse master brand metadata without changing the displayed source model", () => {
  const html = links.renderSpec({child_spec: 'JD000000000111', spec_link_context: {brand: '京东'}}, 'child_spec');
  assert.match(html, /href="https:\/\/item.jd.com\/000000000111.html"/);
  assert.match(html, />JD000000000111<\/a>/);
  const official = links.renderSpec({spec: 'SM1', public_catalog_model: 'SM1', spec_link_context: {brand: '索雷博'}});
  assert.match(official, /thorlabschina.cn/);
});

test("main and share tables load the link helper before rendering", () => {
  const mainHtml = read("app/static/index.html");
  const shareHtml = read("app/static/material_share.html");
  const mainScript = read("app/static/app.js");
  const shareScript = read("app/static/material_share.js");
  assert.ok(mainHtml.indexOf("material_external_links.js") < mainHtml.indexOf("app.js"));
  assert.ok(shareHtml.indexOf("material_external_links.js") < shareHtml.indexOf("material_share.js"));
  assert.match(mainScript, /MaterialExternalLinks\??\.resolve/);
  assert.match(shareScript, /MaterialExternalLinks\??\.resolve/);
  assert.match(mainScript, /target="_blank" rel="noopener noreferrer"/);
  assert.match(shareScript, /target="_blank" rel="noopener noreferrer"/);
});

test("brand cells resolve their own value without making placeholders clickable", () => {
  const row = { brand: "无", brand_en: "MISUMI", spec: "MODEL-1" };
  assert.equal(links.resolve(row, "brand").brand, null);
  assert.equal(links.resolve(row, "brand_en").brand.key, "misumi");
  assert.equal(links.resolve(row, "spec").brand.key, "misumi");
});

test("conflicting brands do not guess the product manufacturer", () => {
  const row = { brand: "欧姆龙", brand_en: "MISUMI", spec: "MODEL-1" };
  assert.equal(links.resolve(row, "spec").product, null);
  assert.equal(links.resolve(row, "brand").brand.key, "omron");
  assert.equal(links.resolve(row, "brand_en").brand.key, "misumi");
});

test("official search uses the current manufacturer query parameter", () => {
  const cases = [
    ["欧姆龙", "https://www.fa.omron.com.cn/sitesearch/", "q"],
    ["菲尼克斯", "https://www.phoenixcontact.com/zh-cn/search", "q"],
    ["SMC", "https://www.smcworld.com/webcatalog/zh-cn/search3S/", "kw"],
  ];
  for (const [brand, base, parameter] of cases) {
    const result = links.resolve({ brand, spec: 'A/B +C&中文"', public_catalog_model: 'A/B +C&中文"' });
    const url = new URL(result.product.url);
    assert.equal(`${url.origin}${url.pathname}`, base);
    assert.equal(url.searchParams.get(parameter), 'A/B +C&中文"');
  }
});

test("unverified model search addresses are not shown as working product links", () => {
  for (const brand of ["THK", "震坤行", "哈默纳科", "Newport", "威浦"]) {
    const result = links.resolve({ brand, spec: "MODEL-1" });
    assert.ok(result.brand?.url);
    assert.equal(result.product, null);
  }
  assert.equal(new URL(links.resolve({ brand: "威浦" }).brand.url).hostname, "www.weipu.cn");
});

const opticalMaterials = [
  {
    row: { brand: "索雷博", brand_en: "Thorlabs", spec: "EXR01/M", public_catalog_model: "EXR01/M" },
    url: "https://www.thorlabschina.cn/zh/search?q=EXR01%2FM",
  },
  {
    row: { brand: "爱特蒙特", brand_en: "Edmund", spec: "00-901", public_catalog_model: "00-901" },
    url: "https://www.edmundoptics.eu/search/?criteria=00-901",
  },
  {
    row: { brand: "OptoSigma", brand_en: "OptoSigma", spec: "EXM1-01F", public_catalog_model: "EXM1-01F" },
    url: "https://www.optosigma.com/us_en/catalogsearch/result/?q=EXM1-01F",
  },
  {
    row: { brand: "麓邦", brand_en: "LBTEK", spec: "EXC-01BL", public_catalog_model: "EXC-01BL" },
    url: "https://www.lbtek.com/search/product?search=EXC-01BL",
  },
];

test("optical materials preserve their full model in the official search link", () => {
  for (const { row, url } of opticalMaterials) {
    const result = links.resolve(row, "spec");
    assert.equal(result.product?.url, url, `${row.brand} ${row.spec}`);
    assert.equal(result.product.kind, "official-search");
    assert.ok(result.brand?.url);
  }
  for (const brand of ["艾德蒙特", "艾特蒙特", "爱特蒙特", "Edmund Optics"]) {
    assert.equal(links.resolve({ brand, spec: "00-901", public_catalog_model: "00-901" }).product?.url, opticalMaterials[1].url);
  }
});

test("optical model links appear in both main and share table cells", () => {
  const renderers = [
    cellRenderer("app/static/app.js", "mainMaterialCell"),
    cellRenderer("app/static/material_share.js", "shareMaterialTableCell"),
  ];
  for (const render of renderers) {
    for (const { row, url } of opticalMaterials) {
      const html = render(row, "spec");
      assert.ok(html.includes(`href="${url}"`), `${row.brand} model must be clickable`);
      assert.match(html, /target="_blank" rel="noopener noreferrer"/);
      assert.ok(html.includes(`>${row.spec}</a>`));
    }
  }
});

function cellRenderer(file, name) {
  const source = read(file);
  const start = source.indexOf(`function ${name}(`);
  const end = source.indexOf("\n}\n", start) + 2;
  const sandbox = {
    window: { MaterialExternalLinks: links },
    escapeHtml: value => String(value ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
    })[c]),
    tableCell: (row, key) => sandbox.escapeHtml(row[key]),
  };
  vm.runInNewContext(source.slice(start, end), sandbox);
  return sandbox[name];
}

test("both renderers preserve empty brand cells and escape model text", () => {
  const renderers = [
    cellRenderer("app/static/app.js", "mainMaterialCell"),
    cellRenderer("app/static/material_share.js", "shareMaterialTableCell"),
  ];
  for (const render of renderers) {
    assert.equal(render({ brand: "无", brand_en: "MISUMI" }, "brand"), "无");
    const html = render({ brand: "米思米", spec: '<script>&"', public_catalog_model: '<script>&"' }, "spec");
    assert.match(html, /target="_blank" rel="noopener noreferrer"/);
    assert.doesNotMatch(html, /<script>/);
    assert.match(html, /&lt;script&gt;&amp;&quot;/);
  }
});

test("drawing preview stays ahead of external product search", () => {
  const render = cellRenderer("app/static/material_share.js", "shareMaterialTableCell");
  const html = render({ brand: "米思米", spec: "DRAW-1", drawing_preview_url: "/api/drawings/1/preview" }, "spec");
  assert.match(html, /class="drawing-preview-link"/);
  assert.match(html, /href="\/api\/drawings\/1\/preview"/);
  assert.doesNotMatch(html, /misumi/);
});

test("LBTEK uses the directly accessible product search and preserves space models", () => {
  const result = links.resolve({ brand: "麓邦", spec: "AMM3 1C", public_catalog_model: "AMM3 1C" }, "spec");
  const url = new URL(result.product.url);
  assert.equal(url.pathname, "/search/product");
  assert.equal(url.searchParams.get("search"), "AMM3 1C");
});

test("JD item codes in model or description link directly to the item", () => {
  for (const row of [
    { brand: "京东", brand_en: "JD", spec: "000000000112" },
    { brand: "京东", spec: "M7*0.3*L12.5mm", product_desc: "00000000000105" },
    { brand: "JD", spec: "US129", product_desc: "USB延长线，商品编号：2218521" },
    { spec: "DEMO-CABLE-01", product_desc: "京东商品编号：000000000113" },
  ]) {
    const result = links.resolve(row, "spec");
    assert.equal(result.product.kind, "marketplace-item");
    assert.match(result.product.url, /^https:\/\/item\.jd\.com\/\d+\.html$/);
    assert.equal(result.product.title, "打开京东商品详情");
  }
});

test("JD-prefixed goods codes use only the numeric ID, even with a manufacturer brand", () => {
  const cases = [
    [{ brand: "JD", spec: "JD00000000000103", product_desc: "JD00000000000103" }, "00000000000103"],
    [{ brand: "同为", brand_en: "towe", spec: "JD000000000101" }, "000000000101"],
    [{ brand: "绿联", spec: "HD104", product_desc: "2米，JD:1233214" }, "1233214"],
    [{ spec: "DEMO-CABLE-02", product_desc: "RJ45超六类线，8米，jd：000000000114" }, "000000000114"],
    [{ spec: "ＪＤ０００００００００１０１" }, "000000000101"],
    [{ spec: "JD-000000000101" }, "000000000101"],
  ];
  for (const [row, id] of cases) {
    const result = links.resolve(row, "spec");
    assert.equal(result.product?.url, `https://item.jd.com/${id}.html`);
    assert.equal(result.product.kind, "marketplace-item");
  }
  for (const spec of ["ABJD000000000101", "JD000000000101X"]) {
    assert.equal(links.resolve({ spec }).product, null);
  }
  assert.equal(links.resolve({ spec: "JD000000000101", product_desc: "JD00000000000103" }).product, null);
});

test("both material tables keep JD prefix in visible text but exclude it from the URL", () => {
  for (const render of [cellRenderer("app/static/app.js", "mainMaterialCell"),
    cellRenderer("app/static/material_share.js", "shareMaterialTableCell")]) {
    const html = render({ spec: "JD000000000101", brand: "同为" }, "spec");
    assert.match(html, /href="https:\/\/item\.jd\.com\/000000000101.html"/);
    assert.match(html, />JD000000000101<\/a>/);
  }
});

test("original JD goods codes take priority over a different translated goods code", () => {
  const row = { brand: "JD", brand_en: "JD",
    spec: "浅沙色适合5cm宽2.3cm厚度以内胶带，胶带另售",
    product_desc: "JD:00000000000102；TRUSCO胶带切割器",
    product_desc_en: "JD: 00000000000109; TRUSCO tape cutter" };
  assert.equal(links.resolve(row, "spec").product?.url, "https://item.jd.com/00000000000102.html");
  for (const render of [cellRenderer("app/static/app.js", "mainMaterialCell"),
    cellRenderer("app/static/material_share.js", "shareMaterialTableCell")]) {
    assert.match(render(row, "spec"), /href="https:\/\/item\.jd\.com\/00000000000102.html"/);
    assert.match(render(row, "spec"), /浅沙色适合5cm宽2.3cm厚度以内胶带，胶带另售<\/a>/);
  }
});

test("translated goods codes remain a fallback when the original fields have none", () => {
  const row = { brand: "JD", spec: "Tape cutter", product_desc: "胶带切割器",
    product_desc_en: "JD:00000000000102; imported tape cutter" };
  assert.equal(links.resolve(row, "spec").product?.url, "https://item.jd.com/00000000000102.html");
});

test("translated metadata cannot resolve conflicting original goods codes", () => {
  const row = { brand: "JD", spec: "JD00000000000102", product_desc: "JD000000000101",
    product_desc_en: "JD00000000000102" };
  assert.equal(links.resolve(row, "spec").product, null);
});

test("Taobao and Tmall preserve string item IDs including long numbers", () => {
  assert.equal(links.resolve({ brand: "淘宝", spec: "货号：900719925474099312" }).product.url,
    "https://item.taobao.com/item.htm?id=900719925474099312");
  assert.equal(links.resolve({ brand_en: "TMALL", spec: "MODEL-X", product_desc: "商品ID：123456789012" }).product.url,
    "https://detail.tmall.com/item.htm?id=123456789012");
});

test("explicit product URLs work without a platform brand and lose tracking parameters", () => {
  const cases = [
    ["https://item.jd.com/00000000000105.html?utm_source=test", "https://item.jd.com/00000000000105.html"],
    ["https://item.taobao.com/item.htm?id=123456789012&spm=test", "https://item.taobao.com/item.htm?id=123456789012"],
    ["https://detail.tmall.com/item.htm?id=123456789012", "https://detail.tmall.com/item.htm?id=123456789012"],
  ];
  for (const [source, expected] of cases) {
    assert.equal(links.resolve({ spec: "MODEL-X", product_desc: source }).product?.url, expected);
  }
});

test("ordinary long numbers, BOE and ambiguous platform or item codes are not guessed", () => {
  for (const row of [
    { spec: "00000000000105", brand: "内部供应商" },
    { brand: "京东方", brand_en: "BOE", spec: "000000000115" },
    { brand: "京东", brand_en: "淘宝", spec: "00000000000105" },
    { brand: "京东", spec: "00000000000105", product_desc: "淘宝、京东均可采购" },
    { brand: "京东", spec: "00000000000105", product_desc: "商品编号：00000000000104" },
    { brand: "淘宝", spec: "商品ID：123456789012；商品ID：123456789013" },
  ]) assert.equal(links.resolve(row).product, null);
});

test("unsafe product URLs never become external destinations", () => {
  for (const spec of [
    "javascript:alert(1)", "https://evil.test/item.htm?id=123456789012",
    "https://item.jd.com.evil.test/00000000000105.html",
    "https://item.jd.com@evil.test/00000000000105.html",
  ]) {
    assert.equal(links.resolve({ spec }).product, null);
  }
});

test("known marketplaces without an item code search the model instead of inventing an ID", () => {
  const result = links.resolve({ brand: "京东", spec: "M7*0.3*L12.5mm", public_catalog_model: "M7*0.3*L12.5mm" }, "spec");
  assert.equal(result.product.kind, "marketplace-search");
  assert.equal(new URL(result.product.url).searchParams.get("keyword"), "M7*0.3*L12.5mm");
});

test("both tables render marketplace links and retain PDF priority", () => {
  for (const render of [cellRenderer("app/static/app.js", "mainMaterialCell"),
    cellRenderer("app/static/material_share.js", "shareMaterialTableCell")]) {
    const row = { brand: "京东", spec: "M7*0.3*L12.5mm", product_desc: "00000000000105" };
    assert.match(render(row, "spec"), /href="https:\/\/item\.jd\.com\/00000000000105.html"/);
    assert.match(render(row, "spec"), /title="打开京东商品详情"/);
    assert.match(render({ ...row, spec: "" }, "product_desc"), /item\.jd\.com/);
  }
  const render = cellRenderer("app/static/material_share.js", "shareMaterialTableCell");
  assert.match(render({ brand: "京东", spec: "123456789012", drawing_preview_url: "/api/drawings/1/preview" }, "spec"),
    /class="drawing-preview-link"/);
});
