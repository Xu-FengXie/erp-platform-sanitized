(function exposeMaterialExternalLinks(global) {
  const PLACEHOLDER_VALUES = new Set([
    "",
    "*",
    "-",
    "/",
    "na",
    "n/a",
    "none",
    "null",
    "--",
    "无",
    "未填写",
    "未指定",
  ]);

  const BRAND_DEFINITIONS = [
    {
      key: "misumi",
      name: "米思米",
      aliases: ["米思米", "米思米中国", "misumi", "misumi-vona"],
      homepage: "https://cn.misumi-ec.com/",
      search: "https://cn.misumi-ec.com/vona2/result/?Keyword=",
    },
    {
      key: "omron",
      name: "欧姆龙",
      aliases: ["欧姆龙", "omron"],
      homepage: "https://www.fa.omron.com.cn/",
      search: "https://www.fa.omron.com.cn/sitesearch/?q=",
    },
    {
      key: "phoenix-contact",
      name: "菲尼克斯",
      aliases: ["菲尼克斯", "菲尼克斯电气", "phoenix", "phoenix contact", "phoenixcontact"],
      homepage: "https://www.phoenixcontact.com/zh-cn/",
      search: "https://www.phoenixcontact.com/zh-cn/search?q=",
    },
    {
      key: "siemens",
      name: "西门子",
      aliases: ["西门子", "siemens"],
      homepage: "https://www.siemens.com/cn/zh.html",
      search: "https://mall.industry.siemens.com/mall/zh/cn/Catalog/Search?searchTerm=",
    },
    {
      key: "schneider",
      name: "施耐德",
      aliases: ["施耐德", "施耐德电气", "schneider", "schneider electric"],
      homepage: "https://www.se.com/cn/zh/",
      search: "https://www.se.com/cn/zh/search/?q=",
    },
    {
      key: "zkh",
      name: "震坤行",
      aliases: ["震坤行", "zkh", "zkh工业超市"],
      homepage: "https://www.zkh.com/",
    },
    {
      key: "smc",
      name: "SMC",
      aliases: ["smc", "smc中国"],
      homepage: "https://www.smcworld.com/webcatalog/zh-cn/",
      search: "https://www.smcworld.com/webcatalog/zh-cn/search3S/?kw=",
    },
    {
      key: "thk",
      name: "THK",
      aliases: ["thk"],
      homepage: "https://www.thk.com/?q=cn",
    },
    {
      key: "harmonic-drive",
      name: "哈默纳科",
      aliases: ["哈默纳科", "harmonic drive", "harmonicdrive"],
      homepage: "https://www.harmonicdrive.net/",
    },
    {
      key: "thorlabs",
      name: "Thorlabs",
      aliases: ["thorlabs", "索雷博"],
      homepage: "https://www.thorlabs.com/",
      search: "https://www.thorlabschina.cn/zh/search?q=",
    },
    {
      key: "edmund-optics",
      name: "Edmund Optics",
      aliases: ["edmund optics", "edmund", "艾德蒙特", "艾特蒙特", "爱特蒙特"],
      homepage: "https://www.edmundoptics.com/",
      search: "https://www.edmundoptics.eu/search/?criteria=",
    },
    {
      key: "newport",
      name: "Newport",
      aliases: ["newport", "纽波特"],
      homepage: "https://www.newport.com/",
    },
    {
      key: "optosigma",
      name: "OptoSigma",
      aliases: ["optosigma", "opto sigma"],
      homepage: "https://www.optosigma.com/",
      search: "https://www.optosigma.com/us_en/catalogsearch/result/?q=",
    },
    {
      key: "lbtek",
      name: "LBTEK",
      aliases: ["lbtek", "lbtek光电", "麓邦"],
      homepage: "https://www.lbtek.com/",
      search: "https://www.lbtek.com/search/product?search=",
    },
    {
      key: "weipu",
      name: "威浦",
      aliases: ["威浦", "weipu", "weipu electric"],
      homepage: "https://www.weipu.cn/",
    },
  ];

  const normalize = (value) => String(value ?? "")
    .normalize("NFKC")
    .trim()
    .replace(/\s+/g, " ")
    .toLowerCase();

  const meaningful = (value) => {
    const normalized = normalize(value);
    return !PLACEHOLDER_VALUES.has(normalized);
  };

  const BRAND_INDEX = new Map();
  BRAND_DEFINITIONS.forEach((definition) => {
    definition.aliases.forEach((alias) => BRAND_INDEX.set(normalize(alias), definition));
  });

  function resolveBrand(row, field) {
    const values = field === "brand" || field === "brand_en"
      ? [row?.[field]]
      : [row?.brand, row?.brand_en];
    let resolved = null;
    for (const value of values) {
      if (!meaningful(value)) continue;
      const definition = BRAND_INDEX.get(normalize(value));
      if (!definition) continue;
      if (resolved && resolved.key !== definition.key) return null;
      resolved = definition;
    }
    return resolved;
  }

  const MARKETPLACES = {
    jd: { name: "京东", homepage: "https://www.jd.com/", search: "https://search.jd.com/Search?keyword=" },
    taobao: { name: "淘宝", homepage: "https://www.taobao.com/", search: "https://s.taobao.com/search?q=" },
    tmall: { name: "天猫", homepage: "https://www.tmall.com/", search: "https://s.taobao.com/search?q=" },
  };

  function marketplaceKeys(value) {
    const text = normalize(value);
    return [
      [/京东(?!方)|\bjd\b/, "jd"],
      [/天猫|\btmall\b/, "tmall"],
      [/淘宝|\btaobao\b/, "taobao"],
    ].filter(([pattern]) => pattern.test(text)).map(([, key]) => key);
  }

  function marketplaceOf(value) {
    const keys = marketplaceKeys(value);
    return keys.length === 1 ? keys[0] : null;
  }

  function itemLink(platform, id) {
    const url = platform === "jd" ? `https://item.jd.com/${id}.html`
      : platform === "tmall" ? `https://detail.tmall.com/item.htm?id=${id}`
        : `https://item.taobao.com/item.htm?id=${id}`;
    return { url, kind: "marketplace-item", title: `打开${MARKETPLACES[platform].name}商品详情` };
  }

  function marketplaceEvidence(row, texts) {
    const platforms = new Set();
    const items = new Map();
    // JD is a source prefix, not part of the numeric product ID.
    for (const text of texts) {
      for (const match of text.matchAll(/(?:^|[^A-Za-z0-9])JD\s*[-_:：#=]?\s*(\d{6,20})(?![\dA-Za-z])/gi)) {
        platforms.add("jd");
        items.set(`jd:${match[1]}`, itemLink("jd", match[1]));
      }
    }
    // Only accept exact product hosts; never forward arbitrary URLs from master data.
    for (const text of texts) {
      for (const match of text.matchAll(/https?:\/\/[^\s<>"'，。；）]+/gi)) {
        try {
          const url = new URL(match[0]);
          let platform = null;
          let id = null;
          if (url.hostname === "item.jd.com") {
            platform = "jd";
            id = /^\/(\d{6,20})\.html$/.exec(url.pathname)?.[1];
          } else if (["item.taobao.com", "detail.tmall.com"].includes(url.hostname)
            && url.pathname === "/item.htm") {
            platform = url.hostname === "detail.tmall.com" ? "tmall" : "taobao";
            id = url.searchParams.get("id");
          }
          if (platform && /^\d{6,20}$/.test(id || "")) {
            platforms.add(platform);
            items.set(`${platform}:${id}`, itemLink(platform, id));
          }
        } catch (_) { /* Malformed URLs remain ordinary material text. */ }
      }
    }
    for (const value of [row.brand, row.brand_en, row.supplier, ...texts]) {
      marketplaceKeys(value).forEach(platform => platforms.add(platform));
    }
    const platform = platforms.size === 1 ? [...platforms][0] : null;
    const ids = new Set();
    for (const text of texts) {
      if (/^\d{6,20}$/.test(text)) ids.add(text);
      for (const match of text.matchAll(/(?:商品\s*(?:编号|编码|ID)|货物编码|货号|SKU|item\s*id)\s*[:：#=]?\s*(\d{6,20})(?![\dA-Za-z])/gi)) {
        ids.add(match[1]);
      }
    }
    if (platform) {
      for (const id of ids) items.set(`${platform}:${id}`, itemLink(platform, id));
    }
    return { platforms, items };
  }

  function resolveMarketplace(row) {
    const texts = [row.spec, row.product_desc, row.product_desc_en].map(value =>
      String(value ?? "").normalize("NFKC").trim());
    const original = marketplaceEvidence(row, texts.slice(0, 2));
    // Translated descriptions can alter numeric IDs; prefer the original fields.
    const { platforms, items } = original.items.size ? original : marketplaceEvidence(row, texts);
    if (platforms.size !== 1) return null;
    const platform = [...platforms][0];
    if (items.size > 1) return null;
    if (items.size === 1) return [...items.values()][0];
    const publicModel = String(row.public_catalog_model ?? "").trim();
    return meaningful(publicModel) && !/https?:\/\//i.test(publicModel)
      ? { url: `${MARKETPLACES[platform].search}${encodeURIComponent(publicModel)}`,
        kind: "marketplace-search", title: `在${MARKETPLACES[platform].name}搜索公开型号` }
      : null;
  }

  function resolve(row = {}, field = "") {
    const brand = resolveBrand(row, field);
    const publicModel = String(row.public_catalog_model ?? "").trim();
    const marketplace = MARKETPLACES[marketplaceOf(row[field])];
    return {
      brand: brand
        ? { key: brand.key, name: brand.name, url: brand.homepage }
        : marketplace ? { name: marketplace.name, url: marketplace.homepage } : null,
      // Expose model search links only from an explicitly designated public catalog model field.
      product: (field === "brand" || field === "brand_en") ? null : resolveMarketplace(row) || (brand?.search && meaningful(publicModel)
        ? { url: `${brand.search}${encodeURIComponent(publicModel)}`, kind: "official-search" }
        : null),
    };
  }

  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[character]);

  function renderSpec(row = {}, field = "spec") {
    const value = String(row[field] ?? "");
    if (!value) return "";
    const preview = String(row.drawing_preview_url || "").trim();
    const material = { ...row.spec_link_context, ...row, spec: value };
    const product = preview ? null : resolve(material, "spec").product;
    const url = preview || product?.url;
    if (!url) return escapeHtml(value);
    const title = preview ? "在线预览 PDF 图纸" : product.title || "打开品牌官网型号搜索";
    return `<a class="${preview ? "drawing-preview-link" : "external-material-link"}" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(title)}">${escapeHtml(value)}</a>`;
  }

  global.MaterialExternalLinks = Object.freeze({ resolve, renderSpec });
})(window);
