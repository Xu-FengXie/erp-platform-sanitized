(function attachMaterialNameMemory(root, factory) {
  const api = factory();
  if (root) root.MaterialNameMemory = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis, function materialNameMemoryFactory() {
  function cleanName(value) {
    return String(value ?? "").replace(/[\u0000-\u001f\u007f\ufeff]/g, "").trim();
  }

  function rank(rows = [], limit = 8) {
    const counts = new Map();
    (rows || []).forEach((row) => {
      const name = cleanName(row?.name ?? row);
      if (!name || name === "无") return;
      const count = Number(row?.count ?? 1);
      counts.set(name, (counts.get(name) || 0) + (Number.isFinite(count) && count > 0 ? count : 1));
    });
    return Array.from(counts, ([name, count]) => ({ name, count }))
      .sort((left, right) => right.count - left.count || left.name.localeCompare(right.name, "zh-CN"))
      .slice(0, Math.max(1, Number(limit) || 8));
  }

  return { cleanName, rank };
});
