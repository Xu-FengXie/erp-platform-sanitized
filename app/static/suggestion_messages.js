(function exposeSuggestionMessages(root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.SuggestionMessages = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function createSuggestionMessages() {
  function duplicateCountFor(result) {
    return Object.values(result.duplicates || {}).reduce(
      (sum, rows) => sum + (Array.isArray(rows) ? rows.length : 0),
      0,
    );
  }

  function codesFor(rows) {
    return [...new Set(
      rows.map((row) => String(row?.code || "").trim()).filter(Boolean),
    )].slice(0, 5);
  }

  function fallbackDuplicateRiskItems(result) {
    const duplicates = result.duplicates || {};
    const nameRows = Array.isArray(duplicates.name) ? duplicates.name : [];
    const specRows = Array.isArray(duplicates.spec) ? duplicates.spec : [];
    const specFormatRows = Array.isArray(duplicates.spec_format) ? duplicates.spec_format : [];
    const identityRows = Array.isArray(duplicates.identity) ? duplicates.identity : [];
    const specCodes = new Set(codesFor([...specRows, ...specFormatRows]));
    const nameOnlyRows = nameRows.filter(
      (row) => !specCodes.has(String(row?.code || "").trim()),
    );
    const items = [];

    if (specRows.length) {
      const codes = codesFor(specRows);
      let message = `规格型号重复 ${specRows.length} 条，可能为同一物料，请优先核对已有编码`;
      if (codes.length) message += `：${codes.join("、")}`;
      if (identityRows.length) {
        message += `；其中名称、型号和品牌完全一致 ${identityRows.length} 条，极可能为已有物料`;
      }
      items.push({ type: "spec", level: "高风险", message, codes });
    } else if (specFormatRows.length) {
      const codes = codesFor(specFormatRows);
      let message = `规格型号仅分隔符或书写格式不同，匹配到 ${specFormatRows.length} 条历史物料，需确认是否为同一型号`;
      if (codes.length) message += `：${codes.join("、")}`;
      items.push({ type: "spec_format", level: "中风险", message, codes });
    }

    if (nameOnlyRows.length) {
      const codes = codesFor(nameOnlyRows);
      let message = `物料名称重复 ${nameOnlyRows.length} 条，名称允许复用，但需确认规格型号、品牌和用途`;
      if (codes.length) message += `；参考编码：${codes.join("、")}`;
      items.push({ type: "name", level: "中低风险", message, codes });
    }
    return items;
  }

  function duplicateRiskItemsFor(result = {}) {
    const provided = result.duplicate_risk?.items;
    if (Array.isArray(provided)) {
      return provided.filter((item) => item && item.message);
    }
    return fallbackDuplicateRiskItems(result);
  }

  function buildDuplicateRiskMessages(result = {}) {
    return uniqueMessages(
      duplicateRiskItemsFor(result).map(
        (item) => `${item.level || "提醒"}：${item.message}`,
      ),
    );
  }

  function buildRiskAssessmentSummary(result = {}) {
    const assessment = result.risk_assessment || {};
    const level = String(assessment.level || "").trim();
    const action = String(assessment.action || "").trim();
    if (!level) return "";
    return `综合风险：${level}${action ? `｜${action}` : ""}`;
  }

  function buildSuggestionStatusSummary(result = {}) {
    const status = String(result.status || "").trim();
    const assessment = result.risk_assessment || {};
    const level = String(assessment.level || "").trim();
    const action = String(assessment.action || "").trim();
    const terminalStatuses = new Set(["已用完", "需维护", "已有物料", "需新增分类", "错误"]);
    if (terminalStatuses.has(status)) {
      return uniqueMessages([status, level, action]).join("｜");
    }
    if (level === "低风险") {
      return uniqueMessages([status || "可用", level]).join("｜");
    }
    return uniqueMessages([level || status, action]).join("｜");
  }

  function uniqueMessages(messages) {
    const seen = new Set();
    return messages.reduce((result, value) => {
      const message = String(value || "").trim();
      if (!message || seen.has(message)) return result;
      seen.add(message);
      result.push(message);
      return result;
    }, []);
  }

  const CATEGORY_GUIDANCE_PREFIXES = [
    "该分类存在下级类型",
    "分类前缀未到末级类型",
    "未找到可适用的现有分类",
  ];
  const CATEGORY_RESULT_RULES = new Set([
    "category_invalid",
    "category_not_terminal",
    "category_input_format",
    "category_validation",
    "category_inference",
  ]);
  const SEPARATE_RESULT_RULES = new Set([
    "naming_rule",
    "text_standardization",
  ]);

  function canonicalRiskMessages(result = {}, options = {}) {
    const items = result.risk_assessment?.items;
    if (!Array.isArray(items)) return null;
    const includeCategoryGuidance = options.includeCategoryGuidance !== false;
    return uniqueMessages(items
      .filter((item) => {
        const rule = String(item?.rule || "").trim();
        if (!item?.message || SEPARATE_RESULT_RULES.has(rule)) return false;
        return includeCategoryGuidance || !CATEGORY_RESULT_RULES.has(rule);
      })
      .map((item) => item.message));
  }

  function filterStructuredWarnings(result = {}, options = {}) {
    const includeCategoryGuidance = options.includeCategoryGuidance !== false;
    const warnings = Array.isArray(result.warnings) ? result.warnings : [];
    const emptyWarnings = Array.isArray(result.empty_char_warnings)
      ? result.empty_char_warnings
      : [];
    const naming = result.naming_rule || {};
    const categoryValidation = result.category_validation || {};
    const categoryInference = result.category_inference || {};
    const categoryRecommendation = result.category_recommendation || {};
    const suppressed = new Set(
      [
        ...emptyWarnings,
        naming.message,
        categoryValidation.message,
        categoryValidation.message
          ? `归类判断：${categoryValidation.message}`
          : "",
      ]
        .map((item) => String(item || "").trim())
        .filter(Boolean),
    );

    if (buildDuplicateRiskMessages(result).length || duplicateCountFor(result)) {
      suppressed.add("名称或规格型号存在相似/重复记录");
      suppressed.add("名称、规格型号、品牌组合已存在");
    }

    if (!includeCategoryGuidance) {
      [categoryInference.message, categoryRecommendation.message]
        .map((item) => String(item || "").trim())
        .filter(Boolean)
        .forEach((item) => suppressed.add(item));
    }

    return uniqueMessages(
      warnings.filter((item) => {
        const message = String(item || "").trim();
        if (suppressed.has(message)) return false;
        if (!includeCategoryGuidance && CATEGORY_GUIDANCE_PREFIXES.some((prefix) => message.startsWith(prefix))) {
          return false;
        }
        return true;
      }),
    );
  }

  function buildBatchSuggestionMessages(result = {}, options = {}) {
    const canonical = canonicalRiskMessages(result, options);
    if (canonical) return canonical;
    const missing = Array.isArray(result.missing_fields) ? result.missing_fields : [];
    const categoryValidation = result.category_validation || {};
    const includeCategoryGuidance = options.includeCategoryGuidance !== false;

    return uniqueMessages([
      missing.length ? `缺失：${missing.join("、")}` : "",
      ...duplicateRiskItemsFor(result).map((item) => item.message),
      includeCategoryGuidance &&
      categoryValidation.status &&
      categoryValidation.status !== "匹配" &&
      categoryValidation.message
        ? `归类判断：${categoryValidation.message}`
        : "",
      ...filterStructuredWarnings(result, { includeCategoryGuidance }),
    ]);
  }

  return {
    buildBatchSuggestionMessages,
    buildDuplicateRiskMessages,
    buildRiskAssessmentSummary,
    buildSuggestionStatusSummary,
    filterStructuredWarnings,
  };
});
