(function () {
  const FIELD_ORDER = [
    "category_prefix",
    "name",
    "spec",
    "product_desc",
    "product_name",
    "product_desc_en",
    "brand",
    "brand_en",
    "unit",
  ];

  const OPTIONAL_FIELD_ORDER = [
    "material_attr",
  ];

  const FIELD_ALIASES = {
    category_prefix: ["分类前缀", "所属分类", "分类代码", "物料分类", "物料代码", "物料编码", "物料号", "物料长代码", "物料长号", "编码", "代码", "Material code", "Material No.", "category_prefix"],
    name: ["物料名称", "名称", "品名(中文)", "品名（中文）", "中文品名", "name"],
    spec: ["规格型号", "型号规格", "型号、主要规格", "型号及主要规格", "型号主要规格", "型号", "规格", "spec"],
    product_desc: ["产品描述", "长描述(中文)", "长描述（中文）", "中文长描述", "全名(中文)", "全名（中文）", "描述", "product_desc"],
    product_name: ["Product name", "品名(英文)", "品名（英文）", "英文品名", "名称(英文)", "名称（英文）", "英文名称", "product_name"],
    product_desc_en: ["Product description", "长描述(英文)", "长描述（英文）", "英文长描述", "全名(英文)", "全名（英文）", "英文描述", "product_desc_en"],
    brand: ["商品品牌", "品牌", "brand"],
    brand_en: ["Brand", "商品品牌(英文)", "商品品牌（英文）", "英文品牌", "brand_en"],
    brand_bilingual: ["品牌(中英文)", "品牌（中英文）", "品牌(中/英文)", "品牌（中/英文）", "中英文品牌"],
    unit: ["计量单位", "单位", "unit"],
    material_attr: ["物料属性", "属性", "material_attr"],
    purchase_request_flag: [
      "是否需要新增物料代码/物料分类（默认或空白为否）",
      "是否需要新增物料代码/物料分类(默认或空白为否)",
      "是否需要新增物料代码/物料分类",
    ],
  };

  const PURCHASE_FIELD_ALIASES = {
    requester: ["请购人", "申请人", "requester"],
    material_code: ["物料代码", "物料编码", "物料号", "编码", "Material code", "Material No.", "material_code"],
    category_prefix: ["分类前缀", "所属分类", "分类代码", "物料分类", "category_prefix"],
    name: FIELD_ALIASES.name,
    spec: FIELD_ALIASES.spec,
    product_desc: FIELD_ALIASES.product_desc,
    product_name: FIELD_ALIASES.product_name,
    product_desc_en: FIELD_ALIASES.product_desc_en,
    brand: FIELD_ALIASES.brand,
    brand_en: FIELD_ALIASES.brand_en,
    brand_bilingual: FIELD_ALIASES.brand_bilingual,
    unit: FIELD_ALIASES.unit,
    material_attr: FIELD_ALIASES.material_attr,
    quantity: ["请购数量", "数量", "需求数量", "quantity"],
    required_date: ["需求时间", "需求日期", "需求到货时间", "要求到货日期", "required_date"],
    project_code: ["项目", "项目代码", "项目编号", "项目号", "project_code", "project_no"],
    project_name: ["项目名称", "项目全名", "Project name", "project_name"],
    purpose: ["用途（项目）", "用途(项目)", "用途/申请原因", "用途", "申请原因", "purpose"],
    remark: ["备注", "说明", "remark"],
    new_code_flag: [
      "新增编码",
      "是否新增编码",
      "是否新增物料代码（默认或空白为否）",
      "是否新增物料代码(默认或空白为否)",
      "是否新增物料代码",
      "是否需要新增物料代码/物料分类（默认或空白为否）",
      "是否需要新增物料代码/物料分类(默认或空白为否)",
      "是否需要新增物料代码/物料分类",
    ],
    proxy_purchase_flag: [
      "代购",
      "是否代购",
      "是否代购物料（默认或空白为否）",
      "是否代购物料(默认或空白为否)",
      "是否代购物料",
    ],
  };

  const PURCHASE_FALLBACK_ORDER = [
    "sequence", "requester", "material_code", "name", "spec", "product_desc", "product_name",
    "product_desc_en", "brand", "brand_en", "unit", "quantity", "required_date", "purpose", "remark",
    "new_code_flag", "proxy_purchase_flag", "project_code", "project_name",
  ];

  const PURCHASE_COMPACT_FALLBACK_ORDER = [
    "material_code", "name", "spec", "product_desc", "product_name", "product_desc_en",
    "brand", "brand_en", "unit", "quantity", "required_date", "purpose", "remark",
    "new_code_flag", "proxy_purchase_flag", "project_code", "project_name",
  ];

  const PURCHASE_MATERIAL_ONLY_FALLBACK_ORDER = [
    "name", "spec", "product_desc", "product_name", "product_desc_en",
    "brand", "brand_en", "unit", "quantity", "required_date", "purpose", "remark",
    "new_code_flag", "proxy_purchase_flag", "project_code", "project_name",
  ];

  function normalizeHeader(value) {
    return String(value || "")
      .replace(/^\uFEFF/, "")
      .replace(/\s+/g, "")
      .replace(/[：:]/g, "")
      .toLowerCase();
  }

  function exactHeader(value) {
    return String(value || "")
      .replace(/^\uFEFF/, "")
      .replace(/\s+/g, "")
      .replace(/[：:]/g, "");
  }

  function normalizeClipboardText(text) {
    return String(text || "")
      .replace(/\uFEFF/g, "")
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n");
  }

  function detectDelimiter(text) {
    const first = normalizeClipboardText(text)
      .split("\n")
      .find((line) => line.includes("\t") || line.includes(",")) || "";
    return first.includes("\t") ? "\t" : ",";
  }

  function parseDelimitedText(text, delimiter, preserveEmpty = false) {
    const rows = [];
    let row = [];
    let current = "";
    let quoted = false;
    let atFieldStart = true;
    const source = normalizeClipboardText(text);

    function pushCell() {
      row.push(current);
      current = "";
      atFieldStart = true;
    }

    function pushRow() {
      pushCell();
      if (preserveEmpty || row.some((cell) => cleanPastedCell(cell))) {
        rows.push(row);
      }
      row = [];
    }

    for (let index = 0; index < source.length; index += 1) {
      const char = source[index];
      const next = source[index + 1];
      if (char === '"') {
        if (quoted && next === '"') {
          current += '"';
          index += 1;
          atFieldStart = false;
        } else if (quoted) {
          quoted = false;
          atFieldStart = false;
        } else if (atFieldStart) {
          quoted = true;
        } else {
          current += char;
          atFieldStart = false;
        }
      } else if (char === delimiter && !quoted) {
        pushCell();
      } else if (char === "\n" && !quoted) {
        pushRow();
      } else {
        current += char;
        atFieldStart = false;
      }
    }
    if (quoted && preserveEmpty) throw new Error("粘贴内容的引号未闭合");
    if (current || row.length) {
      pushRow();
    }
    return rows;
  }

  function parseGrid(text) {
    return parseDelimitedText(text, "\t", true);
  }

  const isPurchaseHeader = candidate => ["material_code", "category_prefix", "name", "spec"]
    .some(field => candidate[field] !== undefined);

  function hasPurchaseHeader(text) {
    return findHeaderCandidate(parseDelimitedText(text, detectDelimiter(text)), purchaseHeaderMap, isPurchaseHeader).index >= 0;
  }

  function headerField(cell) {
    const exact = exactHeader(cell);
    for (const [field, aliases] of Object.entries(FIELD_ALIASES)) {
      if (aliases.some((alias) => exactHeader(alias) === exact)) {
        return field;
      }
    }
    const normalized = normalizeHeader(cell);
    for (const [field, aliases] of Object.entries(FIELD_ALIASES)) {
      if (aliases.some((alias) => normalizeHeader(alias) === normalized)) {
        return field;
      }
    }
    return "";
  }

  function headerMap(cells) {
    const map = {};
    cells.forEach((cell, index) => {
      const field = headerField(cell);
      if (field && map[field] === undefined) {
        map[field] = index;
      }
    });
    return map;
  }

  function purchaseHeaderField(cell) {
    const exact = exactHeader(cell);
    for (const [field, aliases] of Object.entries(PURCHASE_FIELD_ALIASES)) {
      if (aliases.some((alias) => exactHeader(alias) === exact)) return field;
    }
    const normalized = normalizeHeader(cell);
    if (normalized.startsWith("用途/申请原因")) return "purpose";
    if (normalized.startsWith("是否需要新增物料代码") || normalized.startsWith("是否新增物料代码")) {
      return "new_code_flag";
    }
    if (normalized.startsWith("是否代购物料")) return "proxy_purchase_flag";
    if (normalized === "料号" || /^(?:物料|材料).*(?:代码|编码|编号|料号)/.test(normalized)) {
      return "material_code";
    }
    if (/(?:请购|申购|申请|采购|需求).*(?:数量|数目)|需求量|请购量/.test(normalized)) {
      return "quantity";
    }
    if (/交期|(?:需求|要求|期望|到货).*(?:时间|日期)|(?:时间|日期).*(?:需求|到货)/.test(normalized)) {
      return "required_date";
    }
    if (normalized.startsWith("项目代码") || normalized.startsWith("项目编号") || normalized === "项目号") return "project_code";
    if (normalized.startsWith("项目名称")) return "project_name";
    if (normalized.startsWith("用途") || normalized.includes("项目用途")) return "purpose";
    return "";
  }

  function purchaseHeaderMap(cells) {
    const map = {};
    cells.forEach((cell, index) => {
      const field = purchaseHeaderField(cell);
      if (field && map[field] === undefined) map[field] = index;
    });
    return map;
  }

  function hasUsableHeader(map) {
    return ["category_prefix", "name", "spec"].some((field) => map[field] !== undefined);
  }

  function findHeaderCandidate(rows, mapFactory, isUsable) {
    let best = { index: -1, map: {}, score: 0 };
    rows.slice(0, 12).forEach((cells, index) => {
      const map = mapFactory(cells);
      const score = Object.keys(map).length;
      if (score >= 2 && isUsable(map) && score > best.score) {
        best = { index, map, score };
      }
    });
    return best;
  }

  function payloadFromCells(cells, map) {
    const payload = {};
    [...FIELD_ORDER, ...OPTIONAL_FIELD_ORDER].forEach((field) => {
      const index = map[field];
      const value = index === undefined ? "" : cleanPastedCell(cells[index]);
      payload[field] = field === "category_prefix" ? cleanCategoryPrefixCell(value) : value;
    });
    const bilingualBrand = map.brand_bilingual === undefined ? "" : cleanPastedCell(cells[map.brand_bilingual]);
    const splitBrand = splitBilingualBrand(bilingualBrand);
    payload.brand = payload.brand || splitBrand.brand;
    payload.brand_en = payload.brand_en || splitBrand.brand_en;
    return payload;
  }

  function isPositivePurchaseFlag(value) {
    const flag = cleanPastedCell(value).toLowerCase();
    return ["是", "yes", "y", "1", "true", "需要", "新增"].includes(flag) || flag.startsWith("是");
  }

  function cleanPastedCell(value) {
    let cleaned = String(value ?? "")
      .replace(/[\u0000]/g, "")
      .replace(/\r\n|\r|\n/g, " ")
      .replace(/\s{2,}/g, " ")
      .trim();
    cleaned = cleaned.replace(/^[\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff]+|[\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff]+$/g, "").trim();
    return /^(?:""|''|“”|‘’)$/.test(cleaned) ? "" : cleaned;
  }

  function normalizeFullWidthCharacters(value) {
    return String(value || "")
      .replace(/[０-９]/g, (digit) => String.fromCharCode(digit.charCodeAt(0) - 0xFEE0))
      .replace(/[。．]/g, ".")
      .replace(/[，]/g, ",")
      .replace(/[／]/g, "/")
      .replace(/[－—–]/g, "-");
  }

  function normalizeMaterialCodeCell(value) {
    return normalizeFullWidthCharacters(cleanPastedCell(value))
      .replace(/\s*\.\s*/g, ".")
      .replace(/\.+$/g, "")
      .trim();
  }

  function normalizePurchaseQuantity(value) {
    let cleaned = normalizeFullWidthCharacters(cleanPastedCell(value));
    while (/(\d)[,](\d)/.test(cleaned)) cleaned = cleaned.replace(/(\d),(\d)/g, "$1$2");
    const match = cleaned.match(/^([+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:个|件|套|台|条|米|m|pcs?|ea|kg|箱|包|卷|张|块|瓶|支|根)?\s*$/i);
    return match ? match[1].replace(/^\+/, "") : cleaned;
  }

  function normalizedDateParts(year, month, day) {
    const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
    if (date.getUTCFullYear() !== Number(year)
      || date.getUTCMonth() !== Number(month) - 1
      || date.getUTCDate() !== Number(day)) return "";
    return [year, String(month).padStart(2, "0"), String(day).padStart(2, "0")].join("-");
  }

  function normalizePurchaseDate(value) {
    const cleaned = normalizeFullWidthCharacters(cleanPastedCell(value));
    if (window.MaterialRequisition?.parseDeliveryDate) {
      return window.MaterialRequisition.parseDeliveryDate(cleaned) ?? cleaned;
    }
    if (/^\d{5}(?:\.\d+)?$/.test(cleaned)) {
      const serial = Number(cleaned);
      if (serial >= 20000 && serial <= 80000) {
        const date = new Date(Date.UTC(1899, 11, 30) + Math.floor(serial) * 86400000);
        return [date.getUTCFullYear(), String(date.getUTCMonth() + 1).padStart(2, "0"), String(date.getUTCDate()).padStart(2, "0")].join("-");
      }
    }
    const match = cleaned.match(/^(\d{4})\s*(?:[-/.]|年)\s*(\d{1,2})\s*(?:[-/.]|月)\s*(\d{1,2})(?:\s*日)?(?:\s+.*)?$/);
    return match ? (normalizedDateParts(match[1], match[2], match[3]) || cleaned) : cleaned;
  }

  function normalizePurchaseField(field, value) {
    if (field === "material_code" || field === "category_prefix") return normalizeMaterialCodeCell(value);
    if (field === "quantity") return normalizePurchaseQuantity(value);
    if (field === "required_date") return normalizePurchaseDate(value);
    return cleanPastedCell(value);
  }

  function cleanCategoryPrefixCell(value) {
    return cleanPastedCell(value)
      .replace(/[（(]\s*待\s*编\s*码\s*[）)]/g, "")
      .replace(/[（(]\s*待编码\s*[）)]/g, "")
      .replace(/(?:待编码)$/g, "")
      .replace(/[.\s]+$/g, "")
      .trim();
  }

  function splitBilingualBrand(value) {
    const cleaned = cleanPastedCell(value);
    if (!cleaned) return { brand: "", brand_en: "" };
    const parts = cleaned.split(/\s*[&＆|｜/]\s*/).filter(Boolean);
    if (parts.length === 1) return { brand: cleaned, brand_en: cleaned };

    const chinese = parts.find((part) => /[\u3400-\u9fff]/.test(part));
    const english = parts.find((part) => /[a-z]/i.test(part) && !/[\u3400-\u9fff]/.test(part));
    return {
      brand: chinese || parts[0],
      brand_en: english || parts.find((part) => part !== chinese) || parts[0],
    };
  }

  function hasPendingCodeMarker(value) {
    return /[（(]?\s*待\s*编\s*码\s*[）)]?/.test(cleanPastedCell(value));
  }

  function isStructuredCategoryPrefix(value) {
    const parts = cleanCategoryPrefixCell(value).split(".").filter(Boolean);
    return parts.length >= 3 && !/^\d{3}$/.test(parts[parts.length - 1] || "");
  }

  function looksLikeMaterialSelector(value) {
    const parts = cleanCategoryPrefixCell(normalizeMaterialCodeCell(value))
      .toUpperCase()
      .split(".")
      .filter(Boolean);
    return parts.length >= 3 && parts.every((part) => /^[A-Z0-9]+$/.test(part));
  }

  function usesCompactPurchaseOrder(rows) {
    const candidates = rows
      .filter((cells) => cells.filter((cell) => cleanPastedCell(cell)).length >= 2)
      .slice(0, 12);
    if (!candidates.length) return false;
    const matches = candidates.filter((cells) => (
      looksLikeMaterialSelector(cells[0]) && Boolean(cleanPastedCell(cells[1]))
    )).length;
    return matches >= Math.ceil(candidates.length * 0.6);
  }

  function usesMaterialOnlyPurchaseOrder(rows) {
    const candidates = rows
      .filter((cells) => cells.filter((cell) => cleanPastedCell(cell)).length >= 2)
      .slice(0, 12);
    if (!candidates.length) return false;
    const matches = candidates.filter((cells) => {
      const first = cleanPastedCell(cells[0]);
      if (!first || /^\d+$/.test(first)) return false;
      return !cells.slice(0, 3).some((cell) => looksLikeMaterialSelector(cell));
    }).length;
    return matches >= Math.ceil(candidates.length * 0.6);
  }

  function parse(text, options = {}) {
    const source = normalizeClipboardText(text);
    if (!source.split(/\t|,|\n/).some((cell) => cleanPastedCell(cell))) {
      return { filename: "粘贴内容", total: 0, items: [], warnings: ["未读取到可用的粘贴内容"] };
    }

    const delimiter = detectDelimiter(source);
    const rows = parseDelimitedText(source, delimiter);
    const header = findHeaderCandidate(rows, headerMap, hasUsableHeader);
    const detectedMap = header.map;
    const withHeader = header.index >= 0;
    const map = withHeader
      ? detectedMap
      : Object.fromEntries(FIELD_ORDER.map((field, index) => [field, index]));
    const dataRows = withHeader ? rows.slice(header.index + 1) : rows;
    const isPurchaseRequest = map.purchase_request_flag !== undefined;
    const defaultMaterialAttr = String(options.defaultMaterialAttr || "").trim();
    const defaultUnit = String(options.defaultUnit || "个").trim() || "个";
    const items = [];

    dataRows.forEach((cells) => {
      if (isPurchaseRequest && !isPositivePurchaseFlag(cells[map.purchase_request_flag])) {
        return;
      }
      const payload = payloadFromCells(cells, map);
      if (defaultMaterialAttr && !String(payload.material_attr || "").trim()) {
        payload.material_attr = defaultMaterialAttr;
      }
      const hasValue = Object.entries(payload).some(([key, value]) => !["material_attr", "unit"].includes(key) && String(value || "").trim());
      if (hasValue) {
        payload.unit = String(payload.unit || "").trim() || defaultUnit;
        items.push(payload);
      }
    });

    const warnings = [];
    if (!withHeader) {
      warnings.push("未识别到表头，已按模板列顺序解析");
    } else if (header.index > 0) {
      warnings.push(`已自动跳过表头前 ${header.index} 行说明信息`);
    }
    if (!items.length) {
      warnings.push("粘贴内容中没有可生成建议的物料行");
    }

    return {
      filename: options.filename || "粘贴内容",
      total: items.length,
      items,
      warnings,
    };
  }

  function parsePurchase(text, options = {}) {
    const source = normalizeClipboardText(text);
    if (!source.split(/\t|,|\n/).some((cell) => cleanPastedCell(cell))) {
      return { filename: "粘贴内容", total: 0, items: [], warnings: ["未读取到可用的粘贴内容"] };
    }

    const delimiter = detectDelimiter(source);
    const rows = parseDelimitedText(source, delimiter);
    const header = findHeaderCandidate(rows, purchaseHeaderMap, isPurchaseHeader);
    const detectedMap = header.map;
    const withHeader = header.index >= 0;
    const compactFallback = !withHeader && usesCompactPurchaseOrder(rows);
    const materialOnlyFallback = !withHeader && !compactFallback && usesMaterialOnlyPurchaseOrder(rows);
    const fallbackOrder = compactFallback
      ? PURCHASE_COMPACT_FALLBACK_ORDER
      : materialOnlyFallback ? PURCHASE_MATERIAL_ONLY_FALLBACK_ORDER : PURCHASE_FALLBACK_ORDER;
    const fallbackColumnCount = rows.reduce((maximum, cells) => Math.max(maximum, cells.length), 0);
    const map = withHeader
      ? detectedMap
      : Object.fromEntries(fallbackOrder.slice(0, fallbackColumnCount).map((field, index) => [field, index]));
    const dataRows = withHeader ? rows.slice(header.index + 1) : rows;
    const defaultMaterialAttr = cleanPastedCell(options.defaultMaterialAttr || "外购") || "外购";
    const defaultUnit = cleanPastedCell(options.defaultUnit || "个") || "个";
    const items = [];

    dataRows.forEach((cells) => {
      const value = (field) => map[field] === undefined ? "" : normalizePurchaseField(field, cells[map[field]]);
      const rawCode = value("material_code");
      const explicitPrefix = value("category_prefix");
      const rawNewCodeFlag = value("new_code_flag");
      const hasExplicitDecision = map.new_code_flag !== undefined && Boolean(rawNewCodeFlag);
      const inferredNewCode = hasPendingCodeMarker(rawCode)
        || (map.new_code_flag === undefined && (Boolean(explicitPrefix) || !rawCode || isStructuredCategoryPrefix(rawCode)));
      const newCodeFlag = (hasExplicitDecision ? isPositivePurchaseFlag(rawNewCodeFlag) : inferredNewCode) ? "是" : "否";
      const splitBrand = splitBilingualBrand(value("brand_bilingual"));
      const payload = {
        requester: value("requester"),
        material_code: newCodeFlag === "是" ? "" : rawCode,
        category_prefix: explicitPrefix || (newCodeFlag === "是" ? cleanCategoryPrefixCell(rawCode) : ""),
        name: value("name"),
        spec: value("spec"),
        product_desc: value("product_desc"),
        product_name: value("product_name"),
        product_desc_en: value("product_desc_en"),
        brand: value("brand") || splitBrand.brand,
        brand_en: value("brand_en") || splitBrand.brand_en,
        unit: value("unit") || defaultUnit,
        material_attr: value("material_attr") || defaultMaterialAttr,
        quantity: value("quantity") || "1",
        required_date: value("required_date"),
        purpose: value("purpose"),
        remark: value("remark") || "无",
        new_code_flag: newCodeFlag,
        proxy_purchase_flag: isPositivePurchaseFlag(value("proxy_purchase_flag")) ? "是" : "否",
      };
      const projectCode = value("project_code");
      const projectName = value("project_name");
      if (projectCode) payload.project_code = projectCode;
      if (projectName) payload.project_name = projectName;
      const hasValue = [payload.material_code, payload.category_prefix, payload.name, payload.spec].some(Boolean);
      if (hasValue) items.push(payload);
    });

    const warnings = [];
    if (compactFallback) warnings.push("未识别到表头，已智能识别为分类前缀/物料代码、物料名称、规格型号的紧凑排列");
    else if (materialOnlyFallback) warnings.push("未提供物料分类，已从物料名称开始按物料属性顺序智能解析");
    else if (!withHeader) warnings.push("未识别到表头，已按采购申请模板列顺序解析");
    else if (header.index > 0) warnings.push(`已自动跳过表头前 ${header.index} 行说明信息`);
    if (!items.length) warnings.push("粘贴内容中没有可用的请购物料行");
    return {
      filename: options.filename || "粘贴内容",
      total: items.length,
      items,
      warnings,
    };
  }

  window.MaterialSuggestPaste = {
    parse,
    parsePurchase,
    parseGrid,
    hasPurchaseHeader,
    normalizePurchaseField,
    fieldOrder: FIELD_ORDER,
  };
})();
