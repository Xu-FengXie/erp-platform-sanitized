const $ = (selector) => document.querySelector(selector);
let moduleRequest = 0;

async function api(path) {
  const response = await fetch(path);
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body.detail || body || JSON.stringify(body));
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

function renderModules(modules, pending = false) {
  $("#platformStatus").textContent = pending ? "统计更新中..." : `已接入 ${modules.length} 个系统`;
  const cards = new Map([...$("#moduleGrid").querySelectorAll(".module-card")].map(card => [card.dataset.path, card]));
  if (cards.size && modules.every(module => cards.has(module.path))) {
    for (const module of modules) {
      const card = cards.get(module.path);
      card.querySelector("h3").textContent = module.title;
      card.querySelector(".tag").textContent = module.status || "已接入";
      card.querySelector(".module-description").textContent = module.description || "";
      card.querySelector(".module-metrics").innerHTML = moduleMetrics(module);
      card.querySelector(".module-latest").textContent = module.latest_import
        ? `最近导入：${module.latest_import.source_file || "未命名文件"}，${module.latest_import.created_at}` : "";
    }
    return;
  }
  $("#moduleGrid").innerHTML = modules.length ? modules.map((module) => `
    <article class="module-card" data-path="${escapeHtml(module.path)}">
      <div class="module-title-row">
        <div>
          <h3>${escapeHtml(module.title)}</h3>
          <span class="tag">${escapeHtml(module.status || "已接入")}</span>
        </div>
        <a class="primary-btn link-btn" href="${escapeHtml(module.path)}">进入系统</a>
      </div>
      <p class="module-description">${escapeHtml(module.description || "")}</p>
      <div class="module-metrics">
        ${moduleMetrics(module)}
      </div>
      <p class="muted-text module-latest">${module.latest_import ? `最近导入：${escapeHtml(module.latest_import.source_file || "未命名文件")}，${escapeHtml(module.latest_import.created_at)}` : ""}</p>
    </article>
  `).join("") : `<div class="result-box">暂无可用模块</div>`;
}

function moduleMetrics(module) {
  return (module.metrics || []).map(metric => `<div><strong>${escapeHtml(metric.value)}</strong><span>${escapeHtml(metric.label)}</span></div>`).join("");
}

async function loadModules() {
  const request = ++moduleRequest;
  $("#platformStatus").textContent = "统计更新中...";
  try {
    const modules = await api("/api/platform/modules");
    if (request === moduleRequest) renderModules(modules);
  } catch (error) {
    if (request === moduleRequest) {
      $("#platformStatus").textContent = `统计更新失败：${error.message}`;
    }
  }
}

$("#refreshModulesBtn").addEventListener("click", loadModules);

// Navigation is available before database statistics finish, and remains usable on failure.
renderModules([...document.querySelectorAll(".top-actions a[href]")]
  .filter(link => link.getAttribute("href") !== "/admin")
  .map(link => ({ path: link.getAttribute("href"), title: link.textContent.trim(), metrics: [] }))
  .sort((left, right) => Number(right.path === "/codex-transfer") - Number(left.path === "/codex-transfer")), true);
loadModules();
