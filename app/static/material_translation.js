(function initMaterialTranslation(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.MaterialTranslation = api;
})(typeof window !== "undefined" ? window : globalThis, function materialTranslationFactory() {
  const FIELD_PAIRS = [
    { source: "name", target: "product_name" },
    { source: "product_desc", target: "product_desc_en" },
    { source: "brand", target: "brand_en" },
  ];
  const requestVersions = new WeakMap();

  function field(scope, name) {
    return scope?.querySelector?.(`[name="${name}"]`) || null;
  }

  function clean(value) {
    return String(value || "").trim();
  }

  function modeOf(input) {
    return input?.dataset?.translationMode || "";
  }

  function markManual(input) {
    if (!input?.dataset) return;
    if (clean(input.value)) input.dataset.translationMode = "manual";
    else delete input.dataset.translationMode;
    delete input.dataset.translationSource;
    input.classList?.remove("auto-translated");
    input.title = clean(input.value) ? "人工填写，自动翻译不会覆盖" : "";
  }

  function markProvided(scope) {
    FIELD_PAIRS.forEach(({ target }) => markManual(field(scope, target)));
  }

  function resetModes(scope) {
    FIELD_PAIRS.forEach(({ target }) => {
      const input = field(scope, target);
      if (!input?.dataset) return;
      delete input.dataset.translationMode;
      delete input.dataset.translationSource;
      input.classList?.remove("auto-translated", "is-translating");
      input.title = "";
      input.removeAttribute?.("aria-busy");
    });
  }

  function readItem(scope) {
    const item = {};
    FIELD_PAIRS.forEach(({ source, target }) => {
      const sourceInput = field(scope, source);
      const targetInput = field(scope, target);
      item[source] = sourceInput?.value || "";
      item[target] = modeOf(targetInput) === "auto" ? "" : targetInput?.value || "";
    });
    return item;
  }

  function pairNeedsTranslation(scope, pair) {
    const sourceInput = field(scope, pair.source);
    const targetInput = field(scope, pair.target);
    const sourceValue = clean(sourceInput?.value);
    if (!sourceValue || !targetInput) return false;
    if (!clean(targetInput.value)) return true;
    return modeOf(targetInput) === "auto" && targetInput.dataset.translationSource !== sourceValue;
  }

  function needsTranslation(scope) {
    return FIELD_PAIRS.some((pair) => pairNeedsTranslation(scope, pair));
  }

  function sourceTitle(source) {
    return {
      history: "自动翻译：采用后台物料数据库的历史术语",
      offline: "自动翻译：本地离线模型生成，请核对",
      original: "原内容已是英文或型号，按原样填写",
      unavailable: "本地翻译暂不可用，请手动填写",
    }[source] || "自动翻译，可手动修改";
  }

  function applyResult(scope, result = {}, requestedItem) {
    const unavailableFields = [];
    FIELD_PAIRS.forEach(({ source, target }) => {
      const sourceInput = field(scope, source);
      const targetInput = field(scope, target);
      if (!targetInput) return;
      const sourceValue = clean(sourceInput?.value);
      if (requestedItem && sourceValue !== clean(requestedItem[source])) return;
      const mode = modeOf(targetInput);
      if (clean(targetInput.value) && mode !== "auto") return;
      const translated = clean(result[target]);
      if (!translated) {
        if (sourceValue && result.sources?.[target] === "unavailable"
          && (!clean(targetInput.value) || targetInput.dataset.translationSource !== sourceValue)) {
          targetInput.value = "";
          markManual(targetInput);
          targetInput.title = sourceTitle("unavailable");
          unavailableFields.push(target);
        }
        return;
      }
      targetInput.value = translated;
      targetInput.dataset.translationMode = "auto";
      targetInput.dataset.translationSource = sourceValue;
      targetInput.classList?.add("auto-translated");
      targetInput.title = sourceTitle(result.sources?.[target]);
    });
    return unavailableFields;
  }

  function bumpVersion(scope) {
    const next = (requestVersions.get(scope) || 0) + 1;
    requestVersions.set(scope, next);
    return next;
  }

  function setBusy(scope, busy) {
    FIELD_PAIRS.forEach(({ target }) => {
      const input = field(scope, target);
      if (!input) return;
      input.classList?.toggle?.("is-translating", busy);
      if (busy) input.setAttribute?.("aria-busy", "true");
      else input.removeAttribute?.("aria-busy");
    });
  }

  async function translateScopes(scopes, options = {}) {
    const api = options.api;
    if (typeof api !== "function") throw new Error("翻译接口未配置");
    const pending = Array.from(scopes || [])
      .filter((scope) => scope && needsTranslation(scope))
      .map((scope) => ({ scope, item: readItem(scope), version: bumpVersion(scope) }));
    if (!pending.length) return 0;

    pending.forEach(({ scope }) => setBusy(scope, true));
    try {
      const response = await api("/api/translate/material-fields", {
        method: "POST",
        body: JSON.stringify({ items: pending.map(({ item }) => item) }),
      });
      (response.results || []).forEach((result, index) => {
        const current = pending[index];
        if (!current || requestVersions.get(current.scope) !== current.version ||
          (options.shouldApply && !options.shouldApply(current.scope))) return;
        const unavailableFields = applyResult(current.scope, result, current.item);
        options.onTranslated?.(current.scope, result, unavailableFields);
      });
      return pending.length;
    } catch (error) {
      pending.forEach(({ scope }) => options.onError?.(error, scope));
      throw error;
    } finally {
      pending.forEach(({ scope }) => setBusy(scope, false));
    }
  }

  function bindScope(scope, options = {}) {
    if (!scope || scope.dataset?.translationBound === "1") return;
    if (scope.dataset) scope.dataset.translationBound = "1";
    let timer = null;
    const run = () => translateScopes([scope], options).catch(() => {});
    const schedule = () => {
      bumpVersion(scope);
      clearTimeout(timer);
      timer = setTimeout(run, options.debounce ?? 550);
    };
    FIELD_PAIRS.forEach(({ source, target }) => {
      const sourceInput = field(scope, source);
      const targetInput = field(scope, target);
      if (targetInput && clean(targetInput.value) && !modeOf(targetInput)) {
        targetInput.dataset.translationMode = "manual";
      }
      targetInput?.addEventListener?.("input", () => markManual(targetInput));
      if (!sourceInput || options.auto === false) return;
      sourceInput.addEventListener?.("input", schedule);
      sourceInput.addEventListener?.("change", schedule);
      sourceInput.addEventListener?.("blur", () => {
        clearTimeout(timer);
        run();
      });
    });
  }

  return {
    FIELD_PAIRS,
    applyResult,
    bindScope,
    markProvided,
    needsTranslation,
    readItem,
    resetModes,
    translateScopes,
  };
});
