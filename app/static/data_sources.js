(function () {
  async function request(path, options = {}) {
    const response = await fetch(path, {
      headers: options.body ? { "Content-Type": "application/json" } : {},
      ...options,
    });
    const contentType = response.headers.get("content-type") || "";
    const body = contentType.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) throw new Error(typeof body === "string" ? body : body.detail || JSON.stringify(body));
    return body;
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
    })[char]);
  }

  function optionLabel(item) {
    const refreshed = item.refreshed_at || item.created_at || "未刷新";
    return `${item.name || item.source_name || item.id} · ${item.row_count || 0}行 · ${refreshed}`;
  }

  function syncSummary(result) {
    if (!result) return "仅修改绑定，尚未同步";
    if (result.failed_count) return `同步失败 ${result.failed_count} 项`;
    return `已同步 ${result.success || 0} 项`;
  }

  function sourceRow(source, transfers) {
    const eligible = transfers.filter((item) => (item.modules || []).includes(source.module));
    const options = eligible.map((item) => `
      <option value="${escapeHtml(item.id)}" ${item.id === source.transfer_id ? "selected" : ""}>
        ${escapeHtml(optionLabel(item))}
      </option>
    `).join("");
    const statusClass = source.last_sync_status === "成功" ? "ok" : source.last_sync_status === "失败" ? "error" : "warning";
    return `
      <div class="source-binding-row" data-source-row="${escapeHtml(source.source_key)}">
        <div class="source-binding-name">
          <strong>${escapeHtml(source.label)}</strong>
          <span class="${statusClass}">${escapeHtml(source.last_sync_status || "待同步")}</span>
        </div>
        <select data-source-select="${escapeHtml(source.source_key)}">
          <option value="">请选择中转文件</option>
          ${options}
        </select>
        <button class="primary-btn" type="button" data-source-save="${escapeHtml(source.source_key)}">应用并同步</button>
        <div class="source-binding-meta" title="${escapeHtml(source.last_sync_message || "")}">
          ${escapeHtml(source.source_name || "未绑定")} ${source.last_synced_at ? `· ${escapeHtml(source.last_synced_at)}` : ""}
        </div>
      </div>
    `;
  }

  async function saveBinding(container, sourceKey) {
    const select = container.querySelector(`[data-source-select="${CSS.escape(sourceKey)}"]`);
    const button = container.querySelector(`[data-source-save="${CSS.escape(sourceKey)}"]`);
    const transferId = select?.value || "";
    if (!transferId) throw new Error("请先选择中转文件");
    if (button) {
      button.disabled = true;
      button.textContent = "同步中";
    }
    try {
      const result = await request(`/api/data-sources/${encodeURIComponent(sourceKey)}`, {
        method: "PUT",
        body: JSON.stringify({ transfer_id: transferId, sync_now: true }),
      });
      container.dataset.sourceMessage = syncSummary(result.database_sync);
      window.dispatchEvent(new CustomEvent("data-source-synced", {
        detail: { sourceKey, result },
      }));
      await mount(container);
    } finally {
      if (button?.isConnected) {
        button.disabled = false;
        button.textContent = "应用并同步";
      }
    }
  }

  async function mount(target) {
    const container = typeof target === "string" ? document.querySelector(target) : target;
    if (!container) return;
    const keys = container.dataset.sourceKeys || "all";
    const query = keys === "all" ? "" : `?keys=${encodeURIComponent(keys)}`;
    container.setAttribute("aria-busy", "true");
    try {
      const data = await request(`/api/data-sources${query}`);
      container.innerHTML = data.sources?.length
        ? `<div class="source-binding-grid">${data.sources.map((source) => sourceRow(source, data.transfers || [])).join("")}</div>`
        : `<div class="result-box warning">没有可配置的数据源</div>`;
      container.querySelectorAll("[data-source-save]").forEach((button) => {
        button.addEventListener("click", () => {
          saveBinding(container, button.dataset.sourceSave).catch((error) => {
            container.dataset.sourceMessage = `同步失败：${error.message}`;
            const meta = container.querySelector(`[data-source-row="${CSS.escape(button.dataset.sourceSave)}"] .source-binding-meta`);
            if (meta) meta.innerHTML = `<span class="error">${escapeHtml(error.message)}</span>`;
          });
        });
      });
    } catch (error) {
      container.innerHTML = `<div class="result-box error">数据源加载失败：${escapeHtml(error.message)}</div>`;
    } finally {
      container.removeAttribute("aria-busy");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-source-keys]").forEach((container) => mount(container));
  });

  window.PlatformDataSources = { mount, saveBinding };
})();
