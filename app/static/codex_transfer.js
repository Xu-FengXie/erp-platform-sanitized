const $ = (selector) => document.querySelector(selector);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body && !(options.body instanceof FormData) ? { "Content-Type": "application/json" } : {},
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = typeof body === "string" ? body : body.detail || JSON.stringify(body);
    throw new Error(`HTTP ${response.status}: ${detail}`);
  }
  return body;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[char]);
}

const moduleLabels = {
  material_source: "物料基础数据",
  material_brand: "物料品牌主数据",
  material_suggest: "物料编码建议",
  material_batch: "物料批量新增",
  bom: "BOM管理",
  material_management: "物料管理",
  project_master: "项目清单",
  purchase_requisition: "物料请购",
  production_order: "生产工单",
  production_issue: "生产投料／领料",
};

function moduleText(modules = []) {
  return modules.length ? modules.map((item) => moduleLabels[item] || item).join("、") : "待识别";
}

async function loadTransfers() {
  const module = $("#transferModuleFilter").value;
  const items = await api(`/api/codex-transfers${module ? `?module=${encodeURIComponent(module)}` : ""}`);
  $("#transferInfo").textContent = `已生成 ${items.length} 个中转文件`;
  $("#transferTable").innerHTML = items.length ? `
    <table data-table-column-key="codex-transfer-library-v3" data-min-column-widths="220,260,170,150,80,210">
      <thead>
          <tr>
          <th>中转文件</th><th>操作</th><th>来源方式</th><th>适用模块</th><th>行数</th><th>生成/刷新时间</th>
        </tr>
      </thead>
      <tbody>
        ${items.map((item) => {
          const bindingLabels = item.source_binding_labels || [];
          const deleteTitle = bindingLabels.length
            ? `正在作为平台数据源使用：${bindingLabels.join("、")}；请先改绑后删除`
            : "仅删除中转副本，不删除原始文件";
          return `
          <tr>
            <td>
              <strong>${escapeHtml(item.name)}</strong>
              <div class="muted-text">${escapeHtml((item.sheets || []).map((sheet) => sheet.name).join("、"))}</div>
            </td>
            <td class="transfer-actions">
              <a class="icon-btn link-btn" href="/api/codex-transfers/${encodeURIComponent(item.id)}/download">下载</a>
              <button class="icon-btn" data-refresh-transfer="${escapeHtml(item.id)}">刷新</button>
              <label class="icon-btn transfer-replace-label">更新文件
                <input class="visually-hidden" data-replace-transfer="${escapeHtml(item.id)}" type="file" accept=".xlsx,.xlsm,.xls,.et,.csv">
              </label>
              <button class="danger-btn" data-delete-transfer="${escapeHtml(item.id)}" title="${escapeHtml(deleteTitle)}" ${bindingLabels.length ? "disabled" : ""}>删除</button>
            </td>
            <td class="transfer-source-cell">
              <span class="source-badge source-template">手动选择</span>
              <div class="muted-text">平台上传副本</div>
            </td>
            <td>${escapeHtml(moduleText(item.modules || []))}</td>
            <td>${escapeHtml(item.row_count || 0)}</td>
            <td>
              <div>${escapeHtml(item.refreshed_at || item.created_at || "")}</div>
              ${item.refreshed_at ? `<div class="muted-text">生成：${escapeHtml(item.created_at || "")}</div>` : ""}
            </td>
          </tr>
        `;
        }).join("")}
      </tbody>
    </table>
  ` : `<div class="result-box">暂无中转文件</div>`;
  document.querySelectorAll("[data-delete-transfer]").forEach((button) => {
    button.addEventListener("click", () => deleteTransfer(button.dataset.deleteTransfer).catch((error) => {
      $("#transferResult").innerHTML = `<span class="error">删除失败：${escapeHtml(error.message)}</span>`;
    }));
  });
  document.querySelectorAll("[data-refresh-transfer]").forEach((button) => {
    button.addEventListener("click", () => refreshTransfer(button.dataset.refreshTransfer));
  });
  document.querySelectorAll("[data-replace-transfer]").forEach((input) => {
    input.addEventListener("change", () => replaceTransfer(input.dataset.replaceTransfer, input).catch((error) => {
      $("#transferResult").innerHTML = `<span class="error">更新失败：${escapeHtml(error.message)}</span>`;
      input.value = "";
    }));
  });
}

async function createTransfer() {
  const input = $("#transferSourceFiles");
  const files = Array.from(input.files || []);
  if (!files.length) {
    $("#transferResult").innerHTML = `<span class="warning">请先选择需要中转的表格文件</span>`;
    return;
  }
  $("#transferResult").textContent = "正在生成中转文件...";
  const body = new FormData();
  files.forEach((file) => body.append("files", file));
  const result = await api("/api/codex-transfers/upload", {
    method: "POST",
    body,
  });
  const failedText = result.failed?.length ? `，失败 ${result.failed.length} 个` : "";
  $("#transferResult").innerHTML = `<span class="ok">已生成 ${result.created.length} 个中转文件${failedText}</span>`;
  input.value = "";
  await loadTransfers();
}

async function deleteTransfer(id) {
  if (!confirm("确认删除这个中转文件？只会删除中转副本和中转记录，不会删除原始文件。")) return;
  $("#transferResult").textContent = "正在删除中转文件...";
  const result = await api(`/api/codex-transfers/${encodeURIComponent(id)}`, { method: "DELETE" });
  $("#transferResult").innerHTML = `<span class="ok">已删除中转文件：${escapeHtml(result.name || id)}；电脑中的原始文件未受影响。</span>`;
  await loadTransfers();
  await window.PlatformDataSources?.mount("#sourceBindingPanel");
}

async function refreshTransfer(id) {
  if (!confirm("确认重新读取原始来源文件，并刷新这个中转文件？")) return;
  $("#transferResult").textContent = "正在刷新中转文件...";
  const item = await api(`/api/codex-transfers/${encodeURIComponent(id)}/refresh`, { method: "POST" });
  const sync = item.database_sync || {};
  const syncText = sync.failed_count ? `，数据库同步失败 ${sync.failed_count} 项` : `，数据库已同步 ${sync.success || 0} 项`;
  $("#transferResult").innerHTML = `<span class="${sync.failed_count ? "warning" : "ok"}">已刷新：${escapeHtml(item.name)}，适用模块：${escapeHtml(moduleText(item.modules || []))}${escapeHtml(syncText)}</span>`;
  await loadTransfers();
  await window.PlatformDataSources?.mount("#sourceBindingPanel");
}

async function replaceTransfer(id, input) {
  const file = input.files?.[0];
  if (!file) return;
  if (!confirm(`确认用“${file.name}”更新这个中转文件，并同步已绑定的后台数据？`)) {
    input.value = "";
    return;
  }
  $("#transferResult").textContent = "正在更新中转文件并同步数据库...";
  const body = new FormData();
  body.append("file", file);
  const item = await api(`/api/codex-transfers/${encodeURIComponent(id)}/replace`, {
    method: "POST",
    body,
  });
  const sync = item.database_sync || {};
  $("#transferResult").innerHTML = `<span class="${sync.failed_count ? "warning" : "ok"}">已更新：${escapeHtml(item.name)}；数据库同步成功 ${escapeHtml(sync.success || 0)} 项，失败 ${escapeHtml(sync.failed_count || 0)} 项。</span>`;
  input.value = "";
  await loadTransfers();
  await window.PlatformDataSources?.mount("#sourceBindingPanel");
}

async function refreshAllTransfers() {
  if (!confirm("确认一键刷新全部中转文件？系统会逐个重新读取原始来源文件。")) return;
  const button = $("#refreshAllTransfersBtn");
  if (button) button.disabled = true;
  $("#transferResult").textContent = "正在一键刷新全部中转文件，请稍候...";
  try {
    const result = await api("/api/codex-transfers/refresh-all", { method: "POST" });
    const failedList = (result.failed || []).slice(0, 8).map((item) => `
      <li>${escapeHtml(item.name || item.id || item.source_path)}：${escapeHtml(item.error || "")}</li>
    `).join("");
    $("#transferResult").innerHTML = `
      <span class="${result.failed_count ? "warning" : "ok"}">一键刷新完成：成功 ${escapeHtml(result.success || 0)} 个，失败 ${escapeHtml(result.failed_count || 0)} 个。</span>
      <div class="muted-text">数据库同步：成功 ${escapeHtml(result.database_sync?.success || 0)} 项，失败 ${escapeHtml(result.database_sync?.failed_count || 0)} 项。</div>
      ${failedList ? `<ul class="compact-list">${failedList}</ul>` : ""}
    `;
    await loadTransfers();
    await window.PlatformDataSources?.mount("#sourceBindingPanel");
  } finally {
    if (button) button.disabled = false;
  }
}

async function refreshSystemDataSources() {
  const button = $("#refreshSystemDataSourcesBtn");
  const resultBox = $("#systemDataSourcesRefreshResult");
  if (button) {
    button.disabled = true;
    button.textContent = "正在刷新";
  }
  if (resultBox) {
    resultBox.className = "muted-text";
    resultBox.textContent = "正在同步全部已绑定数据源，请稍候...";
  }
  try {
    const result = await api("/api/data-sources/sync", {
      method: "POST",
      body: JSON.stringify({ source_keys: [] }),
    });
    const failures = (result.failed || []).slice(0, 5)
      .map((item) => `${item.source_key || "数据源"}：${item.error || "刷新失败"}`)
      .join("；");
    if (resultBox) {
      resultBox.className = result.failed_count ? "warning" : "ok";
      resultBox.textContent = result.failed_count
        ? `刷新完成：成功 ${result.success || 0} 项，失败 ${result.failed_count} 项。${failures}`
        : `刷新完成：已同步 ${result.success || 0} 项数据源。`;
    }
    await window.PlatformDataSources?.mount("#sourceBindingPanel");
    window.dispatchEvent(new CustomEvent("data-source-synced", {
      detail: { sourceKey: "all", result },
    }));
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = "一键刷新系统数据源";
    }
  }
}

const kingdeeExportTerminalStatuses = new Set(["completed", "partial_failed", "failed"]);

function renderKingdeeExportProgress(job) {
  const progress = $("#kingdeeExportProgress");
  if (!progress) return;
  const items = Object.values(job.items || {});
  const statusLabels = {
    pending: "等待",
    opening: "打开中",
    exporting: "引出中",
    refreshing_transfer: "刷新中转",
    syncing_database: "同步数据库",
    success: "完成",
    verification_required: "需核验",
    failed: "失败",
  };
  const itemHtml = items.map((item) => `
    <div class="kingdee-export-progress-item status-${escapeHtml(item.status || "pending")}">
      <strong>${escapeHtml(item.label || item.key)}</strong>
      <span>${escapeHtml(statusLabels[item.status] || item.status || "等待")}</span>
      <small>${escapeHtml(item.note || "")}</small>
    </div>
  `).join("");
  const overallClass = job.status === "completed" ? "ok" : (job.status === "failed" ? "error" : "warning");
  progress.innerHTML = `
    <div class="${overallClass}">${escapeHtml(job.note || "正在处理")}</div>
    <div class="kingdee-export-progress-grid">${itemHtml}</div>
  `;
}

async function waitForKingdeeDataExport(jobId) {
  while (true) {
    const job = await api(`/api/codex-transfers/kingdee-import/${encodeURIComponent(jobId)}`);
    renderKingdeeExportProgress(job);
    if (kingdeeExportTerminalStatuses.has(job.status)) return job;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

async function importKingdeeData() {
  const selected = Array.from(document.querySelectorAll(".kingdee-export-option:checked"))
    .map((input) => input.value);
  if (!selected.length) {
    $("#kingdeeExportProgress").innerHTML = '<span class="warning">请至少勾选一项需要引出的金蝶数据</span>';
    return;
  }
  const labels = Array.from(document.querySelectorAll(".kingdee-export-option:checked"))
    .map((input) => input.parentElement?.textContent?.trim() || input.value);
  if (!confirm(`确认从金蝶串行引出：${labels.join("、")}？引出成功后将自动更新中转文件和后台数据库。`)) return;
  const button = $("#importKingdeeDataBtn");
  const passwordInput = $("#kingdeeExportPassword");
  button.disabled = true;
  button.textContent = "正在引出";
  $("#kingdeeExportProgress").textContent = "正在启动金蝶数据引出任务...";
  try {
    const started = await api("/api/codex-transfers/kingdee-import", {
      method: "POST",
      body: JSON.stringify({
        selected,
        login_password: passwordInput?.value || null,
      }),
    });
    if (passwordInput) passwordInput.value = "";
    renderKingdeeExportProgress(started);
    const result = await waitForKingdeeDataExport(started.job_id);
    if (result.status === "failed" || result.status === "partial_failed") {
      const failedItems = Object.values(result.items || {})
        .filter((item) => item.status === "failed")
        .map((item) => `${item.label || item.key}：${item.note || "引出失败"}`);
      throw new Error(failedItems.join("；") || result.note || "金蝶数据引出失败");
    }
    const refreshWarnings = [];
    try {
      await loadTransfers();
    } catch (error) {
      refreshWarnings.push(`中转文件列表刷新失败：${error.message}`);
    }
    try {
      await window.PlatformDataSources?.mount("#sourceBindingPanel");
      window.dispatchEvent(new CustomEvent("data-source-synced", {
        detail: { sourceKey: "kingdee-export", result },
      }));
    } catch (error) {
      refreshWarnings.push(`数据源面板刷新失败：${error.message}`);
    }
    if (refreshWarnings.length) {
      const progress = $("#kingdeeExportProgress");
      if (progress) {
        progress.insertAdjacentHTML("beforeend", `<div class="warning">${refreshWarnings.map(escapeHtml).join("<br>")}</div>`);
      }
    }
  } finally {
    button.disabled = false;
    button.textContent = "引入金蝶数据";
  }
}

$("#createTransferBtn").addEventListener("click", () => {
  createTransfer().catch((error) => {
    $("#transferResult").innerHTML = `<span class="error">生成失败：${escapeHtml(error.message)}</span>`;
  });
});
$("#refreshAllTransfersBtn").addEventListener("click", () => {
  refreshAllTransfers().catch((error) => {
    $("#transferResult").innerHTML = `<span class="error">一键刷新失败：${escapeHtml(error.message)}</span>`;
    const button = $("#refreshAllTransfersBtn");
    if (button) button.disabled = false;
  });
});
$("#refreshSystemDataSourcesBtn").addEventListener("click", () => {
  refreshSystemDataSources().catch((error) => {
    const resultBox = $("#systemDataSourcesRefreshResult");
    if (resultBox) {
      resultBox.className = "error";
      resultBox.textContent = `一键刷新失败：${error.message}`;
    }
  });
});
$("#importKingdeeDataBtn").addEventListener("click", () => {
  importKingdeeData().catch((error) => {
    $("#kingdeeExportProgress").innerHTML = `<span class="error">金蝶数据引出失败：${escapeHtml(error.message)}</span>`;
    const button = $("#importKingdeeDataBtn");
    if (button) {
      button.disabled = false;
      button.textContent = "引入金蝶数据";
    }
  });
});
$("#refreshTransfersBtn").addEventListener("click", loadTransfers);
$("#transferModuleFilter").addEventListener("change", loadTransfers);
window.addEventListener("data-source-synced", () => loadTransfers());

loadTransfers().catch((error) => {
  $("#transferInfo").textContent = "加载失败";
  $("#transferTable").innerHTML = `<div class="result-box error">${escapeHtml(error.message)}</div>`;
});
