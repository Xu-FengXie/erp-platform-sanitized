(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.NewMaterialSummaryTableTools = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const collator = new Intl.Collator("zh-Hans-CN", { numeric: true, sensitivity: "base" });
  function text(value) {
    return String(value ?? "").replace(/\s+/g, " ").trim();
  }

  function materialCode(entry) {
    const row = entry?.row || {};
    const source = entry?.source || {};
    return text(row.suggested_code || source.material_code || String(row.source_material_codes || "").split("、")[0]);
  }

  function intelligentSuggestion(entry) {
    const row = entry?.row || {};
    const classification = row.classification || {};
    const category = classification.suggested_category_prefix
      || row.category_prefix
      || "待确认";
    const confidence = classification.confidence_percent
      ? `${classification.confidence_percent}% ${classification.confidence_level || ""}`
      : "";
    const advice = classification.advice || classification.message || "";
    return text([category, confidence, advice].filter(Boolean).join(" "));
  }

  function entryValue(entry, index) {
    const row = entry?.row || {};
    const values = [
      "",
      [materialCode(entry), intelligentSuggestion(entry)].filter(Boolean).join(" "),
      row.material_name,
      row.spec,
      row.product_desc,
      row.brand,
      row.product_name,
      row.product_desc_en,
      row.brand_en,
      row.unit || "个",
      [row.approval_status, row.approval_note, row.kingdee_export_note].filter(Boolean).join(" "),
    ];
    return text(values[index]);
  }

  function numericValue(value) {
    const normalized = text(value).replace(/,/g, "");
    if (!/^-?\d+(\.\d+)?%?$/.test(normalized)) return null;
    const number = Number(normalized.replace("%", ""));
    return Number.isFinite(number) ? number : null;
  }

  function compareEntries(left, right, index, direction) {
    const leftText = entryValue(left, index);
    const rightText = entryValue(right, index);
    const leftNumber = numericValue(leftText);
    const rightNumber = numericValue(rightText);
    let result;
    if (leftNumber !== null && rightNumber !== null) {
      result = leftNumber - rightNumber;
    } else {
      result = collator.compare(leftText, rightText);
    }
    return direction === "desc" ? -result : result;
  }

  function matchesFilters(entry, filters) {
    for (const [index, filter] of filters || []) {
      if (!Array.isArray(filter?.values) || !filter.values.includes(entryValue(entry, Number(index)))) return false;
    }
    return true;
  }

  function apply(groups, { filters = new Map(), sort = { index: -1, direction: "" } } = {}) {
    return (groups || []).map((group) => {
      const rows = (group.rows || []).filter((entry) => matchesFilters(entry, filters));
      if (sort.index >= 0 && sort.direction) {
        rows.sort((left, right) => compareEntries(left, right, sort.index, sort.direction));
      }
      return { ...group, rows };
    }).filter((group) => group.rows.length > 0);
  }

  function columnValues(groups, index) {
    const values = (groups || []).flatMap((group) => group.rows || []).map((entry) => entryValue(entry, index));
    return Array.from(new Set(values)).sort(collator.compare);
  }

  function pageGroups(groups, requestedPage = 1, pageSize = 100) {
    const size = Math.max(1, Number(pageSize) || 100);
    const total = groups.reduce((count, group) => count + group.rows.length, 0);
    const pages = Math.max(1, Math.ceil(total / size));
    const page = Math.max(1, Math.min(pages, Number(requestedPage) || 1));
    const start = (page - 1) * size;
    const end = start + size;
    let offset = 0;
    const visible = [];
    for (const group of groups) {
      const groupEnd = offset + group.rows.length;
      if (groupEnd > start && offset < end) {
        visible.push({ ...group, rows: group.rows.slice(Math.max(0, start - offset), end - offset) });
      }
      offset = groupEnd;
      if (offset >= end) break;
    }
    return { groups: visible, page, pages, total };
  }

  return { apply, columnValues, entryValue, pageGroups };
});
