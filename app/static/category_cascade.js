(function attachCategoryCascade(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.CategoryCascade = api;
})(typeof window !== "undefined" ? window : globalThis, function createCategoryCascadeApi() {
  const LEVEL_NAMES = ["一级分类", "二级分类", "三级分类", "四级分类", "五级分类", "六级分类"];

  function normalizeCodeValue(value) {
    return String(value ?? "")
      .normalize("NFKC")
      .trim()
      .replace(/[（(]\s*待编码\s*[）)]/gi, "")
      .replace(/[。]/g, ".")
      .replace(/\s+/g, "")
      .replace(/\.+$/, "")
      .toUpperCase();
  }

  function normalizeRows(rows) {
    return Array.isArray(rows) ? rows.filter((item) => item && String(item.prefix || "").trim()) : [];
  }

  function prefixCandidates(value) {
    const normalized = normalizeCodeValue(value);
    if (!normalized) return [];
    const parts = normalized.split(".").filter(Boolean);
    return parts.map((_, index) => parts.slice(0, index + 1).join("."));
  }

  function createSource({ loadRoots, loadChildren }) {
    if (typeof loadRoots !== "function" || typeof loadChildren !== "function") {
      throw new TypeError("loadRoots and loadChildren are required");
    }
    let rootRows = null;
    let rootPending = null;
    const childRows = new Map();
    const childPending = new Map();

    async function roots() {
      if (rootRows) return rootRows;
      if (rootPending) return rootPending;
      rootPending = Promise.resolve(loadRoots()).then((rows) => {
        rootRows = normalizeRows(rows);
        return rootRows;
      }).finally(() => {
        rootPending = null;
      });
      return rootPending;
    }

    async function children(prefix) {
      const key = String(prefix || "").trim();
      if (!key) return roots();
      if (childRows.has(key)) return childRows.get(key);
      if (childPending.has(key)) return childPending.get(key);
      const pending = Promise.resolve(loadChildren(key)).then((rows) => {
        const normalized = normalizeRows(rows);
        childRows.set(key, normalized);
        return normalized;
      }).finally(() => {
        childPending.delete(key);
      });
      childPending.set(key, pending);
      return pending;
    }

    function reset(rootsValue = null) {
      rootRows = Array.isArray(rootsValue) ? normalizeRows(rootsValue) : null;
      rootPending = null;
      childRows.clear();
      childPending.clear();
    }

    return { roots, children, reset };
  }

  function levelName(index) {
    return LEVEL_NAMES[index] || `第${index + 1}级分类`;
  }

  function itemName(item) {
    return String(item?.name || item?.full_name || "").trim();
  }

  function optionLabel(item) {
    return [String(item?.prefix || "").trim(), itemName(item)].filter(Boolean).join(" ");
  }

  function levelOptionLabel(item) {
    const prefix = String(item?.prefix || "").trim();
    const segment = prefix.split(".").filter(Boolean).pop() || prefix;
    return [segment, itemName(item)].filter(Boolean).join(" ");
  }

  function attach(host, { source, name = "category_prefix", value = "", editable = false, onChange, onError } = {}) {
    if (!host || typeof host.append !== "function") throw new TypeError("A category cascade host is required");
    if (!source || typeof source.roots !== "function" || typeof source.children !== "function") {
      throw new TypeError("A category cascade source is required");
    }

    host.replaceChildren();
    host.classList.add("batch-category-cascade");

    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;

    const dropdown = document.createElement("div");
    dropdown.className = "category-dropdown";

    const trigger = document.createElement(editable ? "input" : "button");
    trigger.type = editable ? "text" : "button";
    trigger.className = editable ? "category-dropdown-trigger category-dropdown-input" : "category-dropdown-trigger";
    if (editable) {
      trigger.placeholder = "输入分类代码或点击逐级选择";
      trigger.setAttribute("autocomplete", "off");
      trigger.setAttribute("role", "combobox");
    }
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");

    const toggle = editable ? document.createElement("button") : null;
    if (toggle) {
      toggle.type = "button";
      toggle.className = "category-dropdown-toggle";
      toggle.textContent = "▾";
      toggle.title = "逐级选择物料分类";
      toggle.setAttribute("aria-label", "展开逐级分类");
      toggle.setAttribute("aria-haspopup", "listbox");
      toggle.setAttribute("aria-expanded", "false");
    }

    const popover = document.createElement("div");
    popover.className = "category-dropdown-popover";
    popover.hidden = true;

    const header = document.createElement("div");
    header.className = "category-dropdown-header";

    const back = document.createElement("button");
    back.type = "button";
    back.className = "category-dropdown-back";
    back.textContent = "返回";
    back.title = "返回上一级分类";
    back.setAttribute("aria-label", "返回上一级分类");

    const path = document.createElement("div");
    path.className = "category-dropdown-path";

    const options = document.createElement("div");
    options.className = "category-dropdown-options";
    options.setAttribute("role", "listbox");

    header.append(back, path);
    popover.append(header, options);
    if (toggle) dropdown.append(trigger, toggle, popover);
    else dropdown.append(trigger, popover);

    const note = document.createElement("div");
    note.className = "batch-category-note";

    host.append(input, dropdown, note);

    let selected = [];
    let levelRows = [];
    let activeLevel = 0;
    let activeRows = [];
    let requestToken = 0;
    let isOpen = false;

    function notify() {
      if (typeof onChange === "function") onChange(input.value, selected.slice());
    }

    function setNote(message, kind = "") {
      note.textContent = message;
      note.classList.toggle("is-complete", kind === "complete");
      note.classList.toggle("is-warning", kind === "warning");
      note.classList.toggle("is-loading", kind === "loading");
    }

    function reportError(error) {
      setNote(`分类加载失败：${error?.message || error}`, "warning");
      if (typeof onError === "function") onError(error);
    }

    function updateNote(rawValue) {
      const raw = String(rawValue || "").trim();
      const last = selected[selected.length - 1];
      if (raw && (!last || raw !== last.prefix)) {
        const recognized = last ? `${last.prefix} ${itemName(last)}`.trim() : "未匹配到现有分类";
        setNote(`保留输入：${raw}；已识别：${recognized}`, "warning");
        return;
      }
      setNote("");
    }

    function renderTrigger(rawValue = input.value) {
      const raw = String(rawValue || "").trim();
      const last = selected[selected.length - 1];
      if (editable) {
        trigger.value = raw || last?.prefix || "";
      } else if (last && raw && raw !== last.prefix) {
        trigger.textContent = `${raw} · ${itemName(last)}`;
      } else {
        trigger.textContent = last ? optionLabel(last) : (raw || "请选择物料分类");
      }
      trigger.title = last?.full_name || optionLabel(last) || raw || "逐级选择物料分类";
    }

    function createOption(item, level) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "category-dropdown-option";
      if (item.has_children !== false) button.classList.add("has-children");
      if (selected[level]?.prefix === item.prefix) button.classList.add("is-selected");
      button.dataset.categoryPrefix = item.prefix;
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", selected[level]?.prefix === item.prefix ? "true" : "false");
      button.title = item.full_name || optionLabel(item);

      const code = document.createElement("span");
      code.className = "category-dropdown-code";
      code.textContent = String(item.prefix || "").split(".").filter(Boolean).pop() || item.prefix;

      const nameNode = document.createElement("span");
      nameNode.className = "category-dropdown-name";
      nameNode.textContent = itemName(item) || "未命名分类";

      button.append(code, nameNode);
      button.addEventListener("click", (event) => {
        event.stopPropagation?.();
        chooseItem(item, level).catch(reportError);
      });
      return button;
    }

    function renderMenu() {
      back.hidden = activeLevel <= 0;
      path.textContent = activeLevel > 0
        ? selected.slice(0, activeLevel).map(levelOptionLabel).join(" / ")
        : "选择一级分类";
      path.title = selected.slice(0, activeLevel).map(optionLabel).join(" / ");
      options.replaceChildren();
      activeRows.forEach((item) => options.append(createOption(item, activeLevel)));
      if (!activeRows.length) {
        const empty = document.createElement("div");
        empty.className = "category-dropdown-empty";
        empty.textContent = "当前分类没有下一级";
        options.append(empty);
      }
    }

    function removeDocumentListeners() {
      if (typeof document.removeEventListener !== "function") return;
      document.removeEventListener("click", handleOutsideClick);
      document.removeEventListener("keydown", handleKeydown);
    }

    function closeDropdown({ restoreFocus = false } = {}) {
      isOpen = false;
      popover.hidden = true;
      dropdown.classList.toggle("is-open", false);
      trigger.setAttribute("aria-expanded", "false");
      toggle?.setAttribute("aria-expanded", "false");
      removeDocumentListeners();
      if (restoreFocus) trigger.focus?.();
    }

    function handleOutsideClick(event) {
      if (!host.contains?.(event.target)) closeDropdown();
    }

    function handleKeydown(event) {
      if (event.key === "Escape") closeDropdown({ restoreFocus: true });
    }

    function openDropdown() {
      isOpen = true;
      renderMenu();
      popover.hidden = false;
      dropdown.classList.toggle("is-open", true);
      trigger.setAttribute("aria-expanded", "true");
      toggle?.setAttribute("aria-expanded", "true");
      if (typeof document.addEventListener === "function") {
        document.addEventListener("click", handleOutsideClick);
        document.addEventListener("keydown", handleKeydown);
      }
    }

    async function nextRowsFor(item) {
      if (!item) return source.roots();
      if (item.has_children === false) return [];
      return source.children(item.prefix);
    }

    async function chooseItem(item, level) {
      const token = ++requestToken;
      selected = selected.slice(0, level);
      selected.push(item);
      levelRows = levelRows.slice(0, level + 1);
      input.value = item.prefix;
      input.title = item.full_name || optionLabel(item);
      renderTrigger();
      setNote("正在读取下一级分类...", "loading");
      notify();
      const rows = await nextRowsFor(item);
      if (token !== requestToken) return;
      levelRows[level + 1] = rows;
      if (rows.length) {
        activeLevel = level + 1;
        activeRows = rows;
        renderMenu();
      } else {
        activeLevel = Math.max(0, level);
        activeRows = levelRows[activeLevel] || [];
        renderMenu();
        closeDropdown();
      }
      updateNote(input.value);
    }

    function goBack() {
      if (activeLevel <= 0) return;
      requestToken += 1;
      const previousLevel = activeLevel - 1;
      selected = selected.slice(0, previousLevel);
      const parent = selected[selected.length - 1];
      input.value = parent?.prefix || "";
      input.title = parent?.full_name || optionLabel(parent);
      activeLevel = previousLevel;
      activeRows = levelRows[activeLevel] || [];
      renderTrigger();
      renderMenu();
      updateNote(input.value);
      notify();
    }

    trigger.addEventListener("click", (event) => {
      event.stopPropagation?.();
      if (editable) {
        if (!isOpen) openDropdown();
      } else if (isOpen) closeDropdown();
      else openDropdown();
    });
    if (editable) {
      toggle.addEventListener("click", (event) => {
        event.stopPropagation?.();
        if (isOpen) closeDropdown({ restoreFocus: true });
        else openDropdown();
      });
      trigger.addEventListener("input", () => {
        requestToken += 1;
        const raw = normalizeCodeValue(trigger.value);
        trigger.value = raw;
        input.value = raw;
        input.title = raw;
        selected = [];
        activeLevel = 0;
        activeRows = levelRows[0] || activeRows;
        updateNote(raw);
        notify();
      });
      trigger.addEventListener("change", () => {
        setValue(trigger.value).catch(reportError);
      });
    }
    back.addEventListener("click", (event) => {
      event.stopPropagation?.();
      goBack();
    });

    async function setValue(nextValue, { notifyChange = false } = {}) {
      const token = ++requestToken;
      const raw = normalizeCodeValue(nextValue);
      input.value = raw;
      selected = [];
      levelRows = [];
      activeLevel = 0;
      activeRows = [];
      closeDropdown();
      renderTrigger(raw);
      setNote("正在读取分类...", "loading");

      let rows = await source.roots();
      levelRows[0] = rows;
      const candidates = prefixCandidates(raw);
      for (let level = 0; level < candidates.length && rows.length; level += 1) {
        const match = rows.find((item) => item.prefix === candidates[level]);
        if (!match) break;
        selected.push(match);
        rows = await nextRowsFor(match);
        levelRows[level + 1] = rows;
      }
      if (token !== requestToken) return input.value;

      const last = selected[selected.length - 1];
      input.title = last?.full_name || optionLabel(last) || raw;
      if (selected.length && !rows.length) {
        activeLevel = Math.max(0, selected.length - 1);
        activeRows = levelRows[activeLevel] || [];
      } else {
        activeLevel = selected.length;
        activeRows = rows;
      }
      renderTrigger(raw);
      renderMenu();
      updateNote(raw);
      if (notifyChange) notify();
      return input.value;
    }

    const controller = {
      input,
      getValue: () => input.value,
      getSelectedPath: () => selected.slice(),
      editor: editable ? trigger : null,
      toggle,
      setValue,
      refresh: () => setValue(input.value),
      ready: null,
    };
    host.categoryCascade = controller;
    controller.ready = setValue(value).catch((error) => {
      reportError(error);
      return input.value;
    });
    return controller;
  }

  return { attach, createSource, levelOptionLabel, prefixCandidates };
});
