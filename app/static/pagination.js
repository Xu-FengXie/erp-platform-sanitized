(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.PlatformPagination = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  const PAGE_SIZES = [50, 100, 200];

  function normalize({ page = 1, pageSize = 50, total = 0 } = {}) {
    const safeTotal = Math.max(0, Number(total) || 0);
    const requestedSize = Number(pageSize) || PAGE_SIZES[0];
    const safeSize = PAGE_SIZES.includes(requestedSize) ? requestedSize : PAGE_SIZES[0];
    const pages = Math.max(1, Math.ceil(safeTotal / safeSize));
    const safePage = Math.max(1, Math.min(Number(page) || 1, pages));
    return { page: safePage, pageSize: safeSize, total: safeTotal, pages };
  }

  function resolveContainer(container) {
    if (typeof container === "string") return document.querySelector(container);
    return container || null;
  }

  function create({ container, page = 1, pageSize = 50, total = 0, onChange = () => {} } = {}) {
    const target = resolveContainer(container);
    const state = normalize({ page, pageSize, total });
    if (!target) return state;

    target.innerHTML = `
      <div class="pagination-summary">共 <strong>${state.total}</strong> 条，第 ${state.page} / ${state.pages} 页</div>
      <div class="pagination-actions">
        <label class="pagination-size-label">
          每页
          <select class="pagination-size" aria-label="每页显示数量">
            ${PAGE_SIZES.map((size) => `<option value="${size}"${size === state.pageSize ? " selected" : ""}>${size} 条</option>`).join("")}
          </select>
        </label>
        <button type="button" class="icon-btn pagination-btn" data-page-action="previous"${state.page <= 1 ? " disabled" : ""}>上一页</button>
        <button type="button" class="icon-btn pagination-btn" data-page-action="next"${state.page >= state.pages ? " disabled" : ""}>下一页</button>
      </div>
    `;

    target.querySelector('[data-page-action="previous"]')?.addEventListener("click", () => {
      if (state.page > 1) onChange({ page: state.page - 1, pageSize: state.pageSize });
    });
    target.querySelector('[data-page-action="next"]')?.addEventListener("click", () => {
      if (state.page < state.pages) onChange({ page: state.page + 1, pageSize: state.pageSize });
    });
    target.querySelector(".pagination-size")?.addEventListener("change", (event) => {
      onChange({ page: 1, pageSize: Number(event.target.value) || PAGE_SIZES[0] });
    });
    return state;
  }

  return { PAGE_SIZES, normalize, create };
});
