(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.BomTreeTools = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  function text(value) {
    return String(value ?? "").replace(/\s+/g, " ").trim();
  }

  function numeric(value) {
    const normalized = text(value).replace(/,/g, "");
    if (!/^-?\d+(\.\d+)?$/.test(normalized)) return null;
    const result = Number(normalized);
    return Number.isFinite(result) ? result : null;
  }

  function valueFor(node, key) {
    const aliases = {
      description: "description",
      product_name: "product_name",
      product_description: "product_description",
      supplier: "supplier",
      brand_en: "brand_en",
      quantity: "quantity",
      unit: "unit",
      remark: "remark",
      match_status: "match_status",
    };
    return text(node?.[aliases[key] || key]);
  }

  function compareNodes(left, right, key, direction) {
    const leftText = valueFor(left, key);
    const rightText = valueFor(right, key);
    const leftNumber = numeric(leftText);
    const rightNumber = numeric(rightText);
    let result = 0;
    if (leftNumber !== null && rightNumber !== null) result = leftNumber - rightNumber;
    else result = leftText.localeCompare(rightText, "zh-Hans-CN", { numeric: true, sensitivity: "base" });
    return direction === "desc" ? -result : result;
  }

  function normalizedFilters(filters) {
    if (!filters) return [];
    const entries = filters instanceof Map ? [...filters.entries()] : Object.entries(filters);
    return entries
      .map(([key, values]) => [key, new Set(Array.isArray(values) ? values.map(text) : [...(values || [])].map(text))]);
  }

  function filterAndSortTree(tree, options = {}) {
    const filters = normalizedFilters(options.filters);
    const sort = options.sort || {};
    const visit = (nodes) => {
      let result = (nodes || []).map((node) => {
        const children = visit(node.children || []);
        const ownMatch = filters.every(([key, values]) => values.has(valueFor(node, key)));
        if (filters.length && !ownMatch && !children.length) return null;
        return { ...node, children };
      }).filter(Boolean);
      if (sort.key && sort.direction) {
        result = result.sort((left, right) => compareNodes(left, right, sort.key, sort.direction));
      }
      return result;
    };
    return visit(tree || []);
  }

  function flattenTree(tree) {
    const rows = [];
    const visit = (nodes) => {
      (nodes || []).forEach((node) => {
        rows.push(node);
        visit(node.children || []);
      });
    };
    visit(tree || []);
    return rows;
  }

  function columnValues(tree, key) {
    return [...new Set(flattenTree(tree).map((node) => valueFor(node, key)))]
      .sort((left, right) => left.localeCompare(right, "zh-Hans-CN", { numeric: true, sensitivity: "base" }));
  }

  return { columnValues, filterAndSortTree, flattenTree, valueFor };
});
