(() => {
const $ = (selector, root = document) => root.querySelector(selector);

const reviewState = {
  rules: [],
  categories: [],
  knowledgeRequestId: 0,
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      message = body.detail || message;
    } catch (_error) {
      // Keep the status message when the server does not return JSON.
    }
    throw new Error(message);
  }
  return response.json();
}

function knowledgeList(values) {
  const rows = Array.isArray(values) ? values.filter(Boolean) : [];
  return rows.length ? rows.slice(0, 12).join("、") : "暂无";
}

function renderKnowledgeCard(card) {
  const panel = $("#classificationKnowledgeCard");
  if (!panel) return;
  if (!card) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  $("#classificationKnowledgeEssential").textContent = knowledgeList(card.essential_attributes);
  $("#classificationKnowledgeDomain").textContent = card.technical_domain || "暂无";
  $("#classificationKnowledgeStandard").textContent = card.standard_classification || "暂无";
  $("#classificationKnowledgeUses").textContent = knowledgeList(card.typical_uses);
  $("#classificationKnowledgeSource").textContent = [
    card.source || "离线生成",
    `本地物料 ${card.material_sample_count || 0}`,
    `确认经验 ${card.experience_sample_count || 0}`,
    `联网证据 ${card.online_evidence_count || 0}`,
    `可信度 ${card.confidence_score || 0}%`,
    `版本 ${card.version || 1}`,
  ].join("；");
}

async function loadKnowledgeStats() {
  const stats = await api("/api/classification-knowledge/stats");
  const coverage = Math.round(Number(stats.terminal_coverage || 0) * 100);
  $("#classificationKnowledgeStats").textContent = [
    `知识卡 ${stats.total || 0}`,
    `末级覆盖 ${stats.terminal || 0}/${stats.terminal_categories || 0}（${coverage}%）`,
    `联网补强 ${stats.online_enriched || 0}`,
    `空末级 ${stats.empty_terminal || 0}`,
    `数据冲突 ${stats.conflict_cards || 0}`,
  ].join(" · ");
  return stats;
}

async function loadSelectedKnowledgeCard(prefix) {
  const requestId = ++reviewState.knowledgeRequestId;
  if (!prefix) {
    renderKnowledgeCard(null);
    return;
  }
  try {
    const card = await api(`/api/classification-knowledge/${encodeURIComponent(prefix)}`);
    if (requestId === reviewState.knowledgeRequestId) renderKnowledgeCard(card);
  } catch (error) {
    if (requestId !== reviewState.knowledgeRequestId) return;
    renderKnowledgeCard(null);
    $("#classificationRuleStatus").textContent = `当前分类尚无知识卡：${error.message}`;
  }
}

function renderCategoryOptions() {
  const list = $("#classificationCategoryOptions");
  if (!list) return;
  list.innerHTML = reviewState.categories.map((item) => (
    `<option value="${escapeHtml(item.prefix)}">${escapeHtml(item.full_name || item.name || "")}</option>`
  )).join("");
}

function renderRuleOptions(query = "") {
  const key = query.trim().toLocaleLowerCase();
  const rows = reviewState.rules.filter((item) => (
    !key || `${item.category_prefix} ${item.category_name} ${item.category_full_name}`.toLocaleLowerCase().includes(key)
  ));
  $("#classificationRuleSelect").innerHTML = rows.map((item) => (
    `<option value="${escapeHtml(item.category_prefix)}">${escapeHtml(item.category_prefix)} ${escapeHtml(item.category_name || "")}</option>`
  )).join("");
  showSelectedRule();
}

function showSelectedRule() {
  const prefix = $("#classificationRuleSelect").value;
  const rule = reviewState.rules.find((item) => item.category_prefix === prefix);
  $("#classificationRuleAliases").value = rule?.aliases || "";
  $("#classificationRulePositive").value = rule?.positive_keywords || "";
  $("#classificationRuleNegative").value = rule?.negative_keywords || "";
  $("#classificationRuleSpec").value = rule?.spec_keywords || "";
  $("#classificationRuleActive").checked = rule?.active !== false;
  $("#classificationRuleStatus").textContent = rule ? `${rule.source}，版本 ${rule.version}` : "请选择分类规则";
  void loadSelectedKnowledgeCard(prefix);
}

async function loadRules() {
  const data = await api("/api/classification-rules");
  reviewState.rules = data.items || [];
  renderRuleOptions($("#classificationRuleQuery").value);
}

async function saveRule() {
  const prefix = $("#classificationRuleSelect").value;
  if (!prefix) return;
  const button = $("#classificationRuleSave");
  button.disabled = true;
  try {
    await api(`/api/classification-rules/${encodeURIComponent(prefix)}`, {
      method: "PUT",
      body: JSON.stringify({
        aliases: $("#classificationRuleAliases").value,
        positive_keywords: $("#classificationRulePositive").value,
        negative_keywords: $("#classificationRuleNegative").value,
        spec_keywords: $("#classificationRuleSpec").value,
        active: $("#classificationRuleActive").checked,
      }),
    });
    await loadRules();
    await loadKnowledgeStats();
    $("#classificationRuleStatus").textContent = "规则已保存并立即用于后续分类";
  } catch (error) {
    $("#classificationRuleStatus").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function rebuildKnowledge() {
  const button = $("#classificationKnowledgeRebuild");
  button.disabled = true;
  $("#classificationRuleStatus").textContent = "正在重建分类知识库...";
  try {
    const result = await api("/api/classification-knowledge/rebuild", {
      method: "POST",
      body: JSON.stringify({ prefixes: [] }),
    });
    await loadKnowledgeStats();
    await loadSelectedKnowledgeCard($("#classificationRuleSelect").value);
    $("#classificationRuleStatus").textContent = `知识库已重建：${result.total || 0} 个分类`;
  } catch (error) {
    $("#classificationRuleStatus").textContent = `知识库重建失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

async function enrichSelectedKnowledge() {
  const prefix = $("#classificationRuleSelect").value;
  if (!prefix) return;
  const button = $("#classificationKnowledgeEnrich");
  button.disabled = true;
  $("#classificationRuleStatus").textContent = "正在通过品牌平台和轻量搜索补强当前分类...";
  try {
    const result = await api(`/api/classification-knowledge/${encodeURIComponent(prefix)}/enrich`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    renderKnowledgeCard(result.card);
    await loadKnowledgeStats();
    $("#classificationRuleStatus").textContent = `${result.status}，新增证据 ${result.evidence_count || 0} 条`;
  } catch (error) {
    $("#classificationRuleStatus").textContent = `联网补强失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

$("#classificationRuleSelect")?.addEventListener("change", showSelectedRule);
$("#classificationRuleQuery")?.addEventListener("input", (event) => renderRuleOptions(event.target.value));
$("#classificationRuleSave")?.addEventListener("click", saveRule);
$("#classificationKnowledgeRebuild")?.addEventListener("click", rebuildKnowledge);
$("#classificationKnowledgeEnrich")?.addEventListener("click", enrichSelectedKnowledge);

Promise.all([
  api("/api/category-options?limit=5000").then((rows) => {
    reviewState.categories = rows || [];
    renderCategoryOptions();
  }),
  loadRules(),
  loadKnowledgeStats(),
]).catch((error) => {
  const status = $("#classificationRuleStatus");
  if (status) status.textContent = `分类知识加载失败：${error.message}`;
});
})();
