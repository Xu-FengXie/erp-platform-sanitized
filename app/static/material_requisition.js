(function () {
  const YES_VALUES = new Set(["是", "yes", "y", "1", "true", "需要", "新增"]);
  const SUGGESTION_FIELDS = new Set([
    "material_code", "category_prefix", "name", "spec", "product_desc", "product_name",
    "product_desc_en", "brand", "brand_en", "material_attr", "unit", "new_code_flag",
  ]);
  const MASTER_FIELDS = [
    "name", "spec", "product_desc", "product_name", "product_desc_en",
    "brand", "brand_en", "material_attr", "unit",
  ];
  const REQUEST_DEFAULT_FIELDS = ["required_date", "project_code", "project_name", "purpose"];
  const DEFAULT_NO_VALUE = "无";
  const SPEC_PLACEHOLDERS = new Set(["", '""', "''", "“”", "‘’", "无", "/", "-", "--", "n/a", "na", "none", "null", "待定", "暂无", "不适用", "待补充", "未填写"]);

  function clean(value) {
    const cleaned = String(value ?? "")
      .replace(/[\u0000]/g, "")
      .replace(/^[\s\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff]+|[\s\u00a0\u1680\u180e\u2000-\u200f\u2028\u2029\u202f\u205f\u2060\u3000\ufeff]+$/g, "");
    return /^(?:""|''|“”|‘’)$/.test(cleaned) ? "" : cleaned;
  }

  function normalizeFlag(value) {
    const normalized = clean(value).toLowerCase();
    return YES_VALUES.has(normalized) || normalized.startsWith("是") ? "是" : "否";
  }

  const projectKey = value => clean(value).normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();

  function matchProject(projects, value) {
    const key = projectKey(value);
    if (!key) return { project: null, error: "" };
    const exact = projects.filter(project => projectKey(project.project_code) === key);
    const matches = exact.length ? exact : projects.filter(project =>
      [project.project_name, project.full_name, project.source_code].some(candidate => projectKey(candidate) === key));
    if (matches.length === 1 && matches[0].status !== "已禁用") return { project: matches[0], error: "" };
    const reason = matches.length > 1 ? "有重名，请填写准确项目代码"
      : matches.length ? "已禁用" : "未匹配，请核对名称或代码";
    return { project: null, error: `项目「${clean(value)}」${reason}` };
  }

  function parseDeliveryDate(value, currentYear) {
    const text = clean(value).normalize("NFKC").replace(/[。]/g, ".").replace(/[—–−]/g, "-");
    if (!text) return "";
    if (/^\d{5}(?:\.\d+)?$/.test(text)) {
      const serial = Number(text);
      return serial >= 20000 && serial <= 80000
        ? new Date(Date.UTC(1899, 11, 30) + Math.floor(serial) * 86400000).toISOString().slice(0, 10) : null;
    }
    const dateText = text.replace(/(?:\s+|T)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?$/, "");
    const full = dateText.match(/^(\d{4}|\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$/)
      || dateText.match(/^(\d{4})(\d{2})(\d{2})$/);
    const short = !full && dateText.match(/^(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$/);
    if (!full && !short) return null;
    const year = full ? Number(full[1]) + (full[1].length === 2 ? 2000 : 0)
      : currentYear ?? new Date(Date.now() + 8 * 3600000).getUTCFullYear();
    const month = Number(full ? full[2] : short[1]);
    const day = Number(full ? full[3] : short[2]);
    if (year < 1900 || year > 9999) return null;
    const date = new Date(Date.UTC(year, month - 1, day));
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
      ? date.toISOString().slice(0, 10) : null;
  }

  function normalizeMaterialCode(value) {
    return clean(value)
      .normalize("NFKC")
      .replace(/。/g, ".")
      .replace(/[（(]\s*待编码\s*[）)]/gi, "")
      .replace(/\s+/g, "")
      .replace(/\.+$/, "")
      .toUpperCase();
  }

  function materialLookupCandidate(payload = {}) {
    return normalizeMaterialCode(payload.material_code || payload.code || payload.category_prefix);
  }

  function categoryPrefixFromMaterialCode(value) {
    const parts = normalizeMaterialCode(value).split(".").filter(Boolean);
    return parts.length > 1 ? parts.slice(0, -1).join(".") : "";
  }

  function isCompleteMaterialCode(value) {
    const parts = normalizeMaterialCode(value).split(".").filter(Boolean);
    return parts.length > 1 && /^\d{3,}$/.test(parts.at(-1) || "");
  }

  function materialIsSelectable(material = {}) {
    return !["已禁用", "禁用", "停用", "未使用", "未启用"].includes(clean(material.material_status));
  }

  function reconcileMaterialMasters(rows = [], masterItems = []) {
    const masterByCode = new Map(
      masterItems.map((item) => [normalizeMaterialCode(item.code), item]),
    );
    return rows.map((payload) => {
      const line = normalizeLine(payload);
      const candidate = materialLookupCandidate(line);
      const master = masterByCode.get(candidate);
      if (!master) {
        if (candidate && line.new_code_flag !== "是") {
          const sourceCode = normalizeMaterialCode(line.material_code || line.code);
          return {
            ...line,
            material_code: sourceCode || candidate,
            category_prefix: clean(line.category_prefix) || categoryPrefixFromMaterialCode(sourceCode || candidate),
            new_code_flag: "是",
            _lookup_candidate: candidate,
            _master_backed: false,
            _auto_new_code: true,
          };
        }
        return { ...line, _lookup_candidate: candidate, _master_backed: false };
      }
      const resolved = {
        ...line,
        material_code: clean(master.code),
        category_prefix: "",
        new_code_flag: "否",
        _lookup_candidate: candidate,
        _master_category_prefix: clean(master.category_prefix),
        _master_backed: true,
        material_status: clean(master.material_status),
      };
      MASTER_FIELDS.forEach((field) => {
        resolved[field] = clean(master[field]);
      });
      return resolved;
    });
  }

  function normalizeLine(payload = {}) {
    return {
      ...payload,
      material_code: clean(payload.material_code || payload.code),
      category_prefix: clean(payload.category_prefix),
      name: clean(payload.name),
      spec: clean(payload.spec),
      product_desc: clean(payload.product_desc) || DEFAULT_NO_VALUE,
      product_name: clean(payload.product_name),
      product_desc_en: clean(payload.product_desc_en) || DEFAULT_NO_VALUE,
      brand: clean(payload.brand) || DEFAULT_NO_VALUE,
      brand_en: clean(payload.brand_en) || DEFAULT_NO_VALUE,
      material_attr: clean(payload.material_attr) || "外购",
      unit: clean(payload.unit) || "个",
      quantity: clean(payload.quantity) || "1",
      required_date: clean(payload.required_date),
      project_code: clean(payload.project_code || payload.project_no),
      project_name: clean(payload.project_name),
      purpose: clean(payload.purpose || payload.project_name),
      remark: clean(payload.remark) || "无",
      new_code_flag: normalizeFlag(payload.new_code_flag),
      proxy_purchase_flag: normalizeFlag(payload.proxy_purchase_flag),
      requester: clean(payload.requester),
    };
  }

  // 仅在明确的业务提交节点由页面写回输入框；日常编辑时保留用户原始输入。
  function trimBoundaryText(value) {
    return clean(value);
  }

  function applyRequestDefaults(payload = {}, defaults = {}) {
    const result = { ...payload };
    REQUEST_DEFAULT_FIELDS.forEach((field) => {
      if (!clean(result[field])) result[field] = clean(defaults[field]);
    });
    return result;
  }

  function hasLineContent(payload = {}) {
    const line = normalizeLine(payload);
    return Boolean(
      line.material_code
      || line.category_prefix
      || line.name
      || line.spec
      || (line.product_desc && line.product_desc !== DEFAULT_NO_VALUE)
      || line.product_name
      || (line.product_desc_en && line.product_desc_en !== DEFAULT_NO_VALUE)
      || (line.brand && line.brand !== DEFAULT_NO_VALUE)
      || (line.brand_en && line.brand_en !== DEFAULT_NO_VALUE)
      || line.required_date
      || line.project_code
      || line.purpose,
    );
  }

  function needsSuggestion(payload = {}) {
    const line = normalizeLine(payload);
    return hasLineContent(line) && line.new_code_flag === "是";
  }

  function suggestionCategoryPrefix(payload = {}) {
    const line = normalizeLine(payload);
    if (line.new_code_flag !== "是") return line.category_prefix;
    const manualValue = normalizeMaterialCode(line.material_code);
    if (!manualValue) return line.category_prefix;
    return isCompleteMaterialCode(manualValue)
      ? categoryPrefixFromMaterialCode(manualValue)
      : manualValue;
  }

  function suggestionIndexes(rows = []) {
    return rows.flatMap((row, index) => needsSuggestion(row) ? [index] : []);
  }

  function batchSpecKey(value) {
    const key = String(value ?? "").normalize("NFKC")
      .replace(/[\s\u0000-\u001f\u007f\u00ad\u200b-\u200f\u2060\ufeff]/g, "").toLowerCase();
    return SPEC_PLACEHOLDERS.has(key) ? "" : key;
  }

  function findDuplicateNewSpecs(rows = []) {
    const groups = new Map();
    rows.forEach((row, index) => {
      if (normalizeFlag(row.new_code_flag ?? row.is_new_material) !== "是") return;
      const key = batchSpecKey(row.spec);
      if (!key) return;
      if (!groups.has(key)) groups.set(key, { spec: clean(row.spec), rows: [] });
      groups.get(key).rows.push(index + 1);
    });
    return [...groups.values()].filter((group) => group.rows.length > 1).map((group) => ({
      ...group,
      message: `第 ${group.rows.join("、")} 行新增物料规格型号重复（${group.spec}），请核对并修改错误型号；同一物料请合并新增申请，已有物料请选择已有编码`,
    }));
  }

  function affectsSuggestion(field) {
    return SUGGESTION_FIELDS.has(clean(field));
  }

  function validQuantity(value) {
    const quantity = Number(clean(value).replace(/,/g, ""));
    return Number.isFinite(quantity) && quantity > 0;
  }

  function compareSuggestedCode(inputCode, suggestedCode) {
    const input = normalizeMaterialCode(inputCode);
    const suggested = normalizeMaterialCode(suggestedCode);
    if (!input || !suggested || suggested === "已用完" || !isCompleteMaterialCode(input)) {
      return {
        state: "none",
        matches: null,
        input_code: input,
        suggested_code: suggested,
        message: "",
      };
    }
    const matches = input === suggested;
    return {
      state: matches ? "match" : "mismatch",
      matches,
      input_code: input,
      suggested_code: suggested,
      message: matches
        ? "与原编码一致"
        : `与原编码不一致（原编码：${input}）`,
    };
  }

  function toExportItem(payload = {}, suggestion = null, options = {}) {
    const line = normalizeLine(payload);
    const allowIncomplete = options.allowIncomplete === true;
    if (!hasLineContent(line)) return { item: null, error: "空白行" };
    if (!materialIsSelectable(line)) {
      return { item: null, error: `物料 ${line.material_code} 状态为${line.material_status}，不可用于请购` };
    }
    if (!validQuantity(line.quantity)) {
      return { item: null, error: "请购数量必须大于 0" };
    }
    let code = line.new_code_flag === "是"
      ? (isCompleteMaterialCode(line.material_code) ? line.material_code : clean(suggestion?.suggested_code))
      : line.material_code;
    const warnings = [];
    if (line.new_code_flag === "是" && (!code || code === "已用完")) {
      if (!allowIncomplete) return { item: null, error: "新增物料请先生成编码建议" };
      const selectedCode = line.material_code || line.category_prefix;
      code = selectedCode === "已用完" ? "" : selectedCode;
      warnings.push(code ? "保留所选分类，正式物料代码待确认" :
        options.manualNewCode ? "物料编码待主系统新增" : "新增物料尚未生成编码建议");
    }
    if (line.new_code_flag === "否" && !code) {
      if (!allowIncomplete) return { item: null, error: "已有物料请先从物料查询中选择" };
      warnings.push("已有物料尚未填写物料代码");
    }
    if (line.new_code_flag === "否" && line._master_backed === false) {
      if (!allowIncomplete) return { item: null, error: "物料代码未在后台物料数据库中确认" };
      warnings.push("物料代码未在后台物料数据库中确认");
    }
    if (!line.project_code) {
      if (!allowIncomplete) return { item: null, error: "请选择项目" };
      warnings.push("未选择用途（项目）");
    }
    if (!line.required_date) warnings.push("未填写需求时间");
    const missingFields = [
      ["物料名称", line.name],
      ["规格型号", line.spec],
      ["产品描述", line.product_desc],
      ["Product name", line.product_name],
      ["Product description", line.product_desc_en],
      ["商品品牌", line.brand],
      ["Brand", line.brand_en],
      ["物料属性", line.material_attr],
      ["计量单位", line.unit],
    ].filter(([, value]) => !clean(value)).map(([label]) => label);
    if (missingFields.length) warnings.push(`资料缺少：${missingFields.join("、")}`);
    return {
      item: { ...line, code },
      error: "",
      warnings,
    };
  }

  window.MaterialRequisition = {
    matchProject,
    parseDeliveryDate,
    normalizeFlag,
    normalizeMaterialCode,
    materialLookupCandidate,
    categoryPrefixFromMaterialCode,
    isCompleteMaterialCode,
    materialIsSelectable,
    reconcileMaterialMasters,
    trimBoundaryText,
    normalizeLine,
    applyRequestDefaults,
    hasLineContent,
    needsSuggestion,
    suggestionCategoryPrefix,
    suggestionIndexes,
    batchSpecKey,
    findDuplicateNewSpecs,
    affectsSuggestion,
    compareSuggestedCode,
    toExportItem,
  };
})();
