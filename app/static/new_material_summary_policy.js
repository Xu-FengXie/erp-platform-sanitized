(function initNewMaterialSummaryPolicy(root, factory) {
  const policy = factory();
  if (typeof module === "object" && module.exports) module.exports = policy;
  if (root) root.NewMaterialSummaryPolicy = policy;
}(typeof globalThis !== "undefined" ? globalThis : this, function createPolicy() {
  function normalizeMaterialCode(value) {
    return String(value || "")
      .trim()
      .normalize("NFKC")
      .replace(/。/g, ".")
      .replace(/[（(]\s*待编码\s*[）)]/gi, "")
      .replace(/\s+/g, "")
      .replace(/\.+$/, "");
  }

  function normalizeCategory(value) {
    return normalizeMaterialCode(value);
  }

  function isCompleteMaterialCode(value) {
    const parts = normalizeMaterialCode(value).split(".").filter(Boolean);
    return parts.length > 1 && /^\d{3,}$/.test(parts.at(-1) || "");
  }

  function categoryFromMaterialCode(value) {
    if (!isCompleteMaterialCode(value)) return "";
    const parts = normalizeMaterialCode(value).split(".").filter(Boolean);
    parts.pop();
    return parts.join(".");
  }

  function evaluateClassification(input = {}) {
    const codeCategory = categoryFromMaterialCode(input.materialCode);
    const explicitFinal = normalizeCategory(input.finalCategory);
    const confirmedCategory = normalizeCategory(input.confirmedCategory);
    const rowCategory = normalizeCategory(input.rowCategory);
    const smartCategory = normalizeCategory(input.smartCategory);
    const finalCategory = explicitFinal
      || codeCategory
      || confirmedCategory
      || rowCategory
      || smartCategory;
    const confidencePercent = Math.max(0, Math.min(100, Number(input.confidencePercent) || 0));
    const confidenceLevel = String(input.confidenceLevel || "").trim();
    const smartMatchesFinal = Boolean(smartCategory && finalCategory && smartCategory === finalCategory);
    const canAutoConfirm = smartMatchesFinal && confidencePercent >= 90;
    let advisoryState = "none";
    let advisoryLabel = "暂无智能建议";
    if (smartCategory && !smartMatchesFinal) {
      advisoryState = "mismatch";
      advisoryLabel = "建议不同，仅供参考";
    } else if (canAutoConfirm) {
      advisoryState = "auto";
      advisoryLabel = "高置信一致，可确认";
    } else if (smartMatchesFinal) {
      advisoryState = "manual";
      advisoryLabel = "分类一致，需人工确认";
    }
    return {
      codeCategory,
      finalCategory,
      smartCategory,
      confidencePercent,
      confidenceLevel,
      smartMatchesFinal,
      canAutoConfirm,
      advisoryState,
      advisoryLabel,
    };
  }

  function validateApproval(input = {}) {
    const materialCode = normalizeMaterialCode(input.materialCode);
    if (!isCompleteMaterialCode(materialCode)) {
      return { valid: false, reason: "incomplete_code", materialCode, codeCategory: "", finalCategory: normalizeCategory(input.finalCategory) };
    }
    const codeCategory = categoryFromMaterialCode(materialCode);
    const finalCategory = normalizeCategory(input.finalCategory) || codeCategory;
    if (!finalCategory) {
      return { valid: false, reason: "missing_category", materialCode, codeCategory, finalCategory };
    }
    if (finalCategory !== codeCategory) {
      return { valid: false, reason: "category_mismatch", materialCode, codeCategory, finalCategory };
    }
    return { valid: true, reason: "", materialCode, codeCategory, finalCategory };
  }

  function partitionApprovalRows(rows = []) {
    return (Array.isArray(rows) ? rows : []).reduce((result, row) => {
      if (row?.approval_status === "待新增") result.pending.push(row);
      else result.archived.push(row);
      return result;
    }, { pending: [], archived: [] });
  }

  function isExportableApprovalStatus(status) {
    return String(status || "").trim() === "待新增";
  }

  return {
    normalizeMaterialCode,
    isCompleteMaterialCode,
    categoryFromMaterialCode,
    evaluateClassification,
    validateApproval,
    partitionApprovalRows,
    isExportableApprovalStatus,
  };
}));
