const demandDraftState = { rows: [], selected: new Set(), nextId: 1, projects: null, timer: null, saving: false, batch: "" };
const demandDraftFields = {
  project: "project", requester: "applicant_name", code: "material_code", name: "material_name",
  spec: "spec", description: "product_desc", unit: "unit", brand: "brand",
  productName: "product_name", descriptionEn: "product_desc_en", brandEn: "brand_en",
  proxy: "is_proxy_purchase",
  ...demandEditableFields, qty: "quantity",
};
const draftMasterFields = {
  material_name: "name", spec: "spec", product_desc: "product_desc", unit: "unit", brand: "brand",
  product_name: "product_name", product_desc_en: "product_desc_en", brand_en: "brand_en", material_attr: "material_attr",
};
const activeDemandDrafts = () => demandDraftState.rows;
const hasDemandDraftValues = row => Object.values(row.values).some(value => value.trim());
const draftCodeDisplay = row => row.values.material_code || row.values.category_prefix || "";
const draftFieldDisplay = (row, field) => field === "material_code" ? draftCodeDisplay(row)
  : row.values[field] ?? (field === "unit" ? "个" : "");
const DEMAND_DRAFT_RESERVE = 10;
const DEMAND_DRAFT_LIMIT = 200;
const classificationInputFields = ["project", "material_code", "spec"];
const draftTranslationPairs = window.MaterialTranslation.FIELD_PAIRS.map(({source, target}) =>
  ({ source, field: source === "name" ? "material_name" : source, target }));
let demandClassificationTimer;
let demandClassificationRequest = 0;
let demandDraftSpecTimer;
let demandDraftSpecVersion = 0;
let demandDraftSpecError = "";
let demandDraftTranslationTimer;
let demandDraftTranslationFlight;

function appendDemandDrafts(count) {
  for (let i = 0; i < count; i += 1) {
    demandDraftState.rows.push({ id: demandDraftState.nextId++, revision: 0, values: {}, match: "" });
  }
}

function ensureDemandDraftSlots() {
  const empty = activeDemandDrafts().filter(row => !hasDemandDraftValues(row)).length;
  appendDemandDrafts(Math.min(DEMAND_DRAFT_RESERVE - empty, DEMAND_DRAFT_LIMIT - activeDemandDrafts().length));
}

function demandDraftControls() {
  const saving = demandDraftState.saving ? "disabled" : "";
  return `<label class="demand-draft-count"><span>行数</span><input id="demandDraftCount" type="number" min="1" max="200" step="1" value="1"></label>
    <button class="icon-btn compact-btn" type="button" data-demand-draft-add ${saving}>新增行</button>
    ${demandDraftState.rows.length ? `<button class="primary-btn compact-btn" type="button" data-demand-draft-save ${saving}>保存新增行</button>` : ""}`;
}

function draftStatus(row) {
  if (row.match === "inactive") return "物料已停用";
  if (row.match === "matched") return "已匹配";
  if (row.match === "missing" || row.values.category_prefix || (!row.values.material_code && row.values.material_name)) return "新物料";
  if (row.match === "error") return "查询失败";
  return row.values.material_code ? "查询中" : "草稿";
}

function demandDraftRows(columns, allowReorder = false) {
  return demandDraftState.rows.map((row, index) => `<tr data-demand-draft-row="${row.id}">
    <td class="demand-select-column" data-excel-skip-cell><input class="demand-approval-checkbox" type="checkbox" data-demand-draft-select="${row.id}" aria-label="选择草稿第 ${index + 1} 行" ${demandDraftState.selected.has(row.id) ? "checked" : ""}></td>
    ${columns.map(([key, label]) => {
      if (key === "seq") {
        const sequence = index + 1;
        return allowReorder
          ? `<td><button class="requisition-row-handle" type="button" draggable="true" data-demand-draft-drag title="拖动草稿行" aria-label="移动草稿第 ${sequence} 行">${sequence}</button></td>`
          : `<td>${sequence}</td>`;
      }
      if (key === "status") return `<td data-demand-draft-status>${draftStatus(row)}</td>`;
      if (Object.hasOwn(demandSupplyFields, key)) {
        return `<td data-procurement-column="${key}" data-demand-draft-supply="${demandSupplyFields[key]}">${escapeHtml(row.materialCondition?.[demandSupplyFields[key]] ?? "")}</td>`;
      }
      const field = demandDraftFields[key];
      if (!field) return "<td></td>";
      const value = escapeHtml(draftFieldDisplay(row, field));
      const input = `class="demand-draft-input" aria-label="${label}，草稿第 ${index + 1} 行"
        data-demand-draft-field="${field}" ${field === "project" ? 'list="demandDraftProjects"' : ""}
        ${row.match === "matched" && Object.hasOwn(draftMasterFields, field) ? "readonly" : ""}`;
      const control = field === "is_proxy_purchase"
        ? `<select ${input}><option value=""></option><option value="是"${value === "是" ? " selected" : ""}>是</option><option value="否"${value === "否" ? " selected" : ""}>否</option></select>`
        : Object.hasOwn(demandClassificationOptions, field)
        ? `<select ${input}>${demandClassificationOptionsHtml(field, row.values[field], row.classification?.[field])}</select>`
        : ["product_desc", "product_desc_en", "remark"].includes(field)
        ? `<textarea ${input} rows="1">${value}</textarea>`
        : `<input ${input} type="text" value="${value}" ${field === "quantity" ? 'inputmode="decimal"' : ""}>`;
      const content = field === "material_code" ? `<div class="batch-unified-material-selector">
        ${control}<div class="demand-draft-category is-unified-selector" data-demand-draft-category>
          <button type="button" class="category-dropdown-toggle" data-open-draft-category title="逐级选择物料分类" aria-label="展开逐级分类" aria-haspopup="listbox">▾</button>
        </div></div>` : control;
      return `<td data-procurement-column="${key}">${content}</td>`;
    }).join("")}</tr>`).join("");
}

function paintDemandDraft(row) {
  const element = document.querySelector(`[data-demand-draft-row="${row.id}"]`);
  if (!element) return;
  element.querySelector("[data-demand-draft-status]").textContent = draftStatus(row);
  for (const cell of element.querySelectorAll("[data-demand-draft-supply]")) {
    const value = row.materialCondition?.[cell.dataset.demandDraftSupply] ?? "";
    if (cell.textContent !== value) cell.textContent = value;
  }
  for (const control of element.querySelectorAll("[data-demand-draft-field]")) {
    const field = control.dataset.demandDraftField;
    if (Object.hasOwn(demandClassificationOptions, field)) {
      const caption = row.classification?.[field] || "";
      if (control.options[0].textContent !== caption) control.options[0].textContent = caption;
    }
    control.readOnly = row.match === "matched" && Object.hasOwn(draftMasterFields, field);
    if (field === "project") {
      if (row.projectError) control.setAttribute("aria-invalid", "true");
      else control.removeAttribute("aria-invalid");
      control.title = row.projectError || "";
    }
    if (field === "required_date") {
      if (row.dateError) control.setAttribute("aria-invalid", "true");
      else control.removeAttribute("aria-invalid");
      control.title = row.dateError || "";
    }
    const value = draftFieldDisplay(row, field);
    if (control.value !== value) control.value = value;
  }
}

let demandDraftCategorySource;

async function openDemandDraftCategory(button) {
  const host = button.closest("[data-demand-draft-category]");
  const element = host.closest("[data-demand-draft-row]");
  const row = activeDemandDrafts().find(entry => entry.id === Number(element.dataset.demandDraftRow));
  if (!row || demandDraftState.saving) return;
  demandDraftCategorySource ||= window.CategoryCascade.createSource({
    loadRoots: () => api("/api/category-children"),
    loadChildren: prefix => api(`/api/category-children?parent_prefix=${encodeURIComponent(prefix)}`),
  });
  const controller = window.CategoryCascade.attach(host, {
    source: demandDraftCategorySource,
    value: row.values.category_prefix || "",
    editable: true,
    onChange: (prefix, path) => {
      if (demandDraftState.saving || !host.isConnected) return;
      setDemandDraftValue(row, "material_code", "", { fromCategory: true });
      if (prefix && path.length) row.values.category_prefix = prefix;
      paintDemandDraft(row);
    },
    onError: error => showError(error),
  });
  controller.editor.hidden = true;
  controller.editor.tabIndex = -1;
  controller.editor.setAttribute("aria-hidden", "true");
  controller.toggle.focus({ preventScroll: true });
  await controller.ready;
  if (host.isConnected && document.activeElement === controller.toggle && !demandDraftState.saving &&
      controller.toggle.getAttribute("aria-expanded") !== "true") controller.toggle.click();
}

function moveDemandDraft(from, to) {
  if (approvalState.gridSaving || demandDraftState.saving || !from || !to || from === to ||
      from.parentElement !== to.parentElement) return;
  const rows = activeDemandDrafts();
  const start = rows.findIndex(row => row.id === Number(from.dataset.demandDraftRow));
  const end = rows.findIndex(row => row.id === Number(to.dataset.demandDraftRow));
  if (start < 0 || end < 0) return;
  const [draft] = rows.splice(start, 1);
  rows.splice(end, 0, draft);
  window.TableTools?.clearSelection();
  approvalState.lastCheckedRow = null;
  to.parentElement.insertBefore(from, start < end ? to.nextElementSibling : to);
  for (let index = Math.min(start, end); index <= Math.max(start, end); index += 1) {
    const row = to.parentElement.rows[index];
    const handle = row.querySelector("[data-demand-draft-drag]");
    handle.textContent = index + 1;
    handle.setAttribute("aria-label", `移动草稿第 ${index + 1} 行`);
    for (const control of row.querySelectorAll("[data-demand-draft-field], [data-demand-draft-select]")) {
      control.setAttribute("aria-label", control.getAttribute("aria-label").replace(/第 \d+ 行$/, `第 ${index + 1} 行`));
    }
  }
  if (!$("#demandDraftReview")?.hidden) paintDemandDraftChecks();
}

function setDemandDraftValue(row, field, value, { fromCategory = false } = {}) {
  const replacedCategory = field === "material_code" && row.values.category_prefix;
  if (row.values[field] === value && !replacedCategory) return;
  if (field === "project") {
    row.projectCode = "";
    row.projectError = "";
  }
  if (field === "required_date") row.dateError = "";
  if (classificationInputFields.includes(field)) {
    row.classification = null;
    scheduleDemandClassification();
  }
  if (field === "material_code") {
    row.materialCondition = null;
    delete row.values.category_prefix;
    if (replacedCategory && !fromCategory) {
      document.querySelector(`[data-demand-draft-row="${row.id}"] [data-demand-draft-category]`)
        ?.categoryCascade?.setValue("").catch(showError);
    }
    if (row.match === "matched") {
      for (const key of Object.keys(draftMasterFields)) delete row.values[key];
      row.translatedFields = {};
      row.translationAttempt = "";
    }
    row.match = "";
    row.revision += 1;
  }
  row.values[field] = value;
  if (field === "spec" || field === "material_code") {
    delete row.masterSpecConflict;
    scheduleDemandDraftSpecCheck();
  }
  if (field === "material_code" || draftTranslationPairs.some(pair => pair.field === field || pair.target === field)) {
    for (const pair of draftTranslationPairs) {
      if (field === pair.field && row.translatedFields?.[pair.target]) {
        row.values[pair.target] = "";
        delete row.translatedFields[pair.target];
      }
      if (field === pair.target && row.translatedFields) delete row.translatedFields[pair.target];
    }
    row.translationAttempt = "";
    scheduleDemandDraftTranslation();
  }
}

function isNewDemandDraft(row) {
  return row.match === "missing" || (!row.match && !lookupDraftCode(row.values.material_code));
}

function paintDemandDraftChecks() {
  const report = $("#demandDraftReview");
  if (!report) return;
  const rows = activeDemandDrafts();
  const { findDuplicateNewSpecs } = window.MaterialRequisition;
  const batch = findDuplicateNewSpecs(rows.map(row => ({ spec: row.values.spec, is_new_material: isNewDemandDraft(row) ? "是" : "否" })));
  const byRow = new Map();
  const messages = batch.map(group => {
    for (const number of group.rows) byRow.set(number - 1, [group.message]);
    return group.message;
  });
  rows.forEach((row, index) => {
    if (!isNewDemandDraft(row) || !row.masterSpecConflict?.length) return;
    const message = `第 ${index + 1} 行规格型号已存在，请选择已有物料：${row.masterSpecConflict.join("、")}`;
    byRow.set(index, [...(byRow.get(index) || []), message]);
    messages.push(message);
  });
  const specs = $("#demandDetail").querySelectorAll('[data-demand-draft-field="spec"]');
  specs.forEach((input, index) => {
    const issues = byRow.get(index);
    if (issues) {
      input.setAttribute("aria-invalid", "true");
      input.title = issues.join("；");
    } else {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("title");
    }
  });
  if (demandDraftSpecError) messages.push(demandDraftSpecError);
  report.textContent = messages.slice(0, 3).join("；") + (messages.length > 3 ? `；另有 ${messages.length - 3} 项` : "");
  report.hidden = !messages.length;
}

function scheduleDemandDraftSpecCheck() {
  clearTimeout(demandDraftSpecTimer);
  const version = ++demandDraftSpecVersion;
  demandDraftSpecTimer = setTimeout(async () => {
    demandDraftSpecError = "";
    paintDemandDraftChecks();
    const { batchSpecKey } = window.MaterialRequisition;
    const entries = activeDemandDrafts().flatMap(row => isNewDemandDraft(row) && batchSpecKey(row.values.spec)
      ? [{ row, spec: row.values.spec }] : []);
    if (!entries.length) return;
    try {
      const result = await api("/api/public/demand-spec-check", {
        method: "POST", body: JSON.stringify({ specs: entries.map(entry => entry.spec) }),
      });
      if (version !== demandDraftSpecVersion) return;
      for (const { row } of entries) delete row.masterSpecConflict;
      for (const { row: index, codes } of result.existing) entries[index - 1].row.masterSpecConflict = codes;
    } catch (error) {
      if (version !== demandDraftSpecVersion) return;
      demandDraftSpecError = `物料库查重未完成：${error.message}`;
    }
    paintDemandDraftChecks();
  }, 350);
}

function scheduleDemandDraftTranslation() {
  clearTimeout(demandDraftTranslationTimer);
  demandDraftTranslationTimer = setTimeout(flushDemandDraftTranslations, 450);
}

async function flushDemandDraftTranslations() {
  if (demandDraftTranslationFlight) return demandDraftTranslationFlight.then(flushDemandDraftTranslations);
  const pending = activeDemandDrafts().flatMap(row => {
    if (!isNewDemandDraft(row)) return [];
    const pairs = draftTranslationPairs.filter(({field, target}) =>
      row.values[field]?.trim() && !row.values[target]?.trim());
    const item = Object.fromEntries(pairs.map(({ source, field }) => [source, row.values[field].trim()]));
    const key = JSON.stringify(item);
    if (!pairs.length || key === row.translationAttempt) return [];
    row.translationAttempt = key;
    return [{ row, pairs, item, key }];
  });
  if (!pending.length) return;
  const flight = api("/api/translate/material-fields", {
    method: "POST", body: JSON.stringify({ items: pending.map(entry => entry.item) }),
    signal: AbortSignal.timeout(45000),
  }).then(({ results }) => {
    pending.forEach(({ row, pairs, item }, index) => {
      if (!activeDemandDrafts().includes(row) || !isNewDemandDraft(row)) return;
      for (const { source, field, target } of pairs) {
        const translated = results[index]?.[target]?.trim();
        if (!translated || row.values[field]?.trim() !== item[source] || row.values[target]?.trim()) continue;
        row.values[target] = translated;
        (row.translatedFields ||= {})[target] = true;
      }
      paintDemandDraft(row);
    });
  }).catch(() => {
    for (const { row, key } of pending) if (row.translationAttempt === key) row.translationAttempt = "";
    showError(new Error("自动翻译暂未完成，已填写的内容仍保留"));
  }).finally(() => { demandDraftTranslationFlight = null; });
  demandDraftTranslationFlight = flight;
  return flight;
}

function scheduleDemandClassification() {
  clearTimeout(demandClassificationTimer);
  demandClassificationTimer = setTimeout(refreshDemandClassification, 300);
}

async function refreshDemandClassification() {
  const requestId = ++demandClassificationRequest;
  const payload = row => Object.fromEntries(classificationInputFields.map(field =>
    [field, (field === "project" && row.projectCode) || row.values[field]?.trim() || ""]));
  const pending = activeDemandDrafts().filter(row => !row.classification).map(row => ({row, input: payload(row)}))
    .filter(({input}) => Object.values(input).some(Boolean));
  if (!pending.length) return;
  try {
    const result = await api("/api/demand-requests/grid/classification", {
      method: "POST", body: JSON.stringify(pending.map(({input}) => input)),
    });
    if (requestId !== demandClassificationRequest) return;
    pending.forEach(({row, input}, index) => {
      if (!activeDemandDrafts().includes(row) || JSON.stringify(input) !== JSON.stringify(payload(row))) return;
      row.classification = result.rows[index];
      paintDemandDraft(row);
    });
  } catch {
    // This preview is optional; the persisted table always recomputes defaults.
  }
}

function removeDemandDraftRows(ids) {
  const removed = new Set(ids);
  demandDraftState.rows = demandDraftState.rows.filter(row => !removed.has(row.id));
  for (const id of ids) demandDraftState.selected.delete(id);
  if (!demandDraftState.rows.length) demandDraftState.batch = "";
  scheduleDemandDraftSpecCheck();
}

function collectDraftClearEdits(cells) {
  const rows = new Map(demandDraftState.rows.map(row => [row.id, row]));
  return cells.flatMap(cell => {
    const control = cell.querySelector("[data-demand-draft-field]:not([readonly])");
    const row = rows.get(Number(cell.parentElement.dataset.demandDraftRow));
    const field = control?.dataset.demandDraftField;
    return row && field && (field === "material_code" ? draftCodeDisplay(row) : row.values[field]) ? [{ row, field }] : [];
  });
}

function applyDraftClearEdits(edits) {
  for (const { row, field } of edits) setDemandDraftValue(row, field, "");
  for (const row of new Set(edits.map(edit => edit.row))) paintDemandDraft(row);
}

const lookupDraftCode = value => (value ?? "").normalize("NFKC").replace(/。/g, ".")
  .replace(/\(\s*待编码\s*\)/gi, "").replace(/\s+/g, "").replace(/\.+$/, "").toUpperCase();

async function lookupDemandDrafts() {
  const queued = demandDraftState.rows.filter(row => !row.match && lookupDraftCode(row.values.material_code))
    .map(row => ({ row, revision: row.revision, code: lookupDraftCode(row.values.material_code) }));
  if (!queued.length) return;
  for (const { row } of queued) row.match = "loading";
  try {
    const result = await api("/api/materials/lookup", {
      method: "POST", body: JSON.stringify({ codes: [...new Set(queued.map(entry => entry.code))], include_condition: true }),
    });
    const materials = new Map(result.items.map(item => [lookupDraftCode(item.code), item]));
    for (const { row, revision, code } of queued) {
      if (row.revision !== revision || !demandDraftState.rows.includes(row)) continue;
      const master = materials.get(code);
      const inactive = master && ["已禁用", "禁用", "停用", "未使用", "未启用"].includes(master.material_status);
      row.match = inactive ? "inactive" : master ? "matched" : "missing";
      if (master && !inactive) {
        row.values.material_code = master.code;
        row.materialCondition = master.material_condition;
        for (const [field, source] of Object.entries(draftMasterFields)) row.values[field] = master[source] || "";
        row.classification = null;
        scheduleDemandClassification();
      }
      paintDemandDraft(row);
    }
  } catch (error) {
    for (const { row, revision } of queued) {
      if (row.revision === revision) {
        row.match = "error";
        paintDemandDraft(row);
      }
    }
    showError(error);
  } finally {
    scheduleDemandDraftSpecCheck();
    scheduleDemandDraftTranslation();
  }
}

function scheduleDemandDraftLookup() {
  clearTimeout(demandDraftState.timer);
  demandDraftState.timer = setTimeout(lookupDemandDrafts, 250);
}

function addDemandDrafts() {
  const count = $("#demandDraftCount").valueAsNumber;
  if (!Number.isInteger(count) || count < 1 || count + demandDraftState.rows.length > DEMAND_DRAFT_LIMIT) {
    throw new Error("新增行数须为正整数，草稿最多 200 行");
  }
  const first = demandDraftState.nextId;
  appendDemandDrafts(count);
  applyDemandFilters();
  document.querySelector(`[data-demand-draft-row="${first}"] [data-demand-draft-field="material_code"]`)?.focus();
  loadDemandDraftProjects().catch(showError);
}

function loadDemandDraftProjects() {
  if (!demandDraftState.projects) {
    demandDraftState.projects = api("/api/projects?limit=5000").then(data => {
      const projects = data.rows;
      const options = document.createElement("datalist");
      options.id = "demandDraftProjects";
      for (const name of new Set(projects.filter(row => row.status !== "已禁用").map(row => row.project_name).filter(Boolean))) {
        const option = document.createElement("option");
        option.value = name;
        options.append(option);
      }
      document.body.append(options);
      return projects;
    }).catch(error => { demandDraftState.projects = null; throw error; });
  }
  return demandDraftState.projects;
}

async function resolveDraftProject(row, { report = false } = {}) {
  const entered = row.values.project || "";
  if (!entered.trim()) return;
  const projects = await loadDemandDraftProjects();
  if (row.values.project !== entered || !activeDemandDrafts().includes(row)) return;
  const { project, error } = window.MaterialRequisition.matchProject(projects, row.projectCode || entered);
  row.projectError = error;
  if (project) {
    row.projectCode = project.project_code;
    row.values.project = project.project_name || entered;
    row.classification = null;
    scheduleDemandClassification();
  }
  paintDemandDraft(row);
  if (report && row.projectError) showError(new Error(row.projectError));
}

function resolveDraftDeliveryDate(row) {
  const normalized = window.MaterialRequisition.parseDeliveryDate(row.values.required_date);
  row.dateError = normalized === null ? "期望交期不是有效日期，请核对月份和日期" : "";
  if (normalized) row.values.required_date = normalized;
}

async function saveDemandDrafts() {
  if (demandDraftState.saving) return;
  if (demandDraftState.rows.some(row => row.match === "loading")) throw new Error("物料查询中，请稍后保存");
  if (!demandDraftState.rows.some(hasDemandDraftValues)) {
    throw new Error("没有已填写的新增行");
  }
  demandDraftState.saving = true;
  const panel = $("#demandDetail");
  const actions = $("#demandGridActions");
  const formControls = [...panel.querySelectorAll("[data-demand-draft-field], [data-demand-draft-select], [data-demand-draft-category] button"),
    ...actions.querySelectorAll("button, input")];
  formControls.forEach(control => { control.disabled = true; });
  try {
    const entered = activeDemandDrafts().filter(hasDemandDraftValues);
    await Promise.all(entered.map(row => resolveDraftProject(row)));
    const unmatched = entered.find(row => row.projectError);
    if (unmatched) throw new Error(unmatched.projectError);
    for (const row of entered) {
      resolveDraftDeliveryDate(row);
      paintDemandDraft(row);
      if (row.dateError) throw new Error(row.dateError);
    }
    clearTimeout(demandDraftState.timer);
    await lookupDemandDrafts();
    clearTimeout(demandDraftTranslationTimer);
    await flushDemandDraftTranslations();
    demandDraftState.batch ||= crypto.randomUUID();
    const result = await api("/api/demand-requests/grid", {
      method: "POST",
      body: JSON.stringify({ batch_key: demandDraftState.batch, rows: demandDraftState.rows.map(row =>
        row.projectCode ? { ...row.values, project: row.projectCode } : row.values) }),
    });
    demandDraftState.rows = [];
    demandDraftState.selected.clear();
    demandDraftState.batch = "";
    scheduleDemandDraftSpecCheck();
    $("#demandApprovalSearch").value = "";
    $("#demandApprovalStatus").value = "";
    $("#demandApprovalColor").value = "";
    approvalState.itemStatus = "";
    setDemandGridScope("editable");
    approvalState.tableFilters = new Map();
    approvalState.tableSort = {};
    await refreshAll();
    $("#demandApprovalInfo").textContent = `已保存 ${result.count} 条需求明细`;
  } finally {
    demandDraftState.saving = false;
    formControls.forEach(control => { control.disabled = false; });
    actions.querySelectorAll("[data-demand-draft-add], [data-demand-draft-save]").forEach(button => { button.disabled = false; });
  }
}

function pasteDemandDraft(event) {
  const startCell = window.TableTools?.pasteCell(event) || event.target.closest("td");
  const control = startCell?.querySelector("[data-demand-draft-field]");
  if (!control || demandDraftState.saving) return;
  const text = event.clipboardData?.getData("text/plain");
  if (!text) return;
  if (event.target === control && !/[\r\n\t]/.test(text) && control.dataset.demandDraftField !== "material_code") return;
  event.preventDefault();
  try {
    if (text.length > 2000000) throw new Error("粘贴内容过长");
    const source = parseDemandClipboard(text);
    const matrix = window.TableTools?.expandPaste?.(event, source) ?? source;
    const startRow = demandDraftState.rows.findIndex(row => row.id === Number(control.closest("tr").dataset.demandDraftRow));
    const required = startRow + matrix.length;
    if (startRow < 0 || required > DEMAND_DRAFT_LIMIT) throw new Error("粘贴范围超出 200 行");
    const fields = Array.from(startCell.parentElement.cells, cell => cell.querySelector("[data-demand-draft-field]")?.dataset.demandDraftField);
    const startCol = startCell.cellIndex;
    const edits = matrix.flatMap((values, offset) => values.map((value, index) => {
      const field = fields[startCol + index];
      if (!field) throw new Error("粘贴范围超出表格或包含只读列");
      if (matrix !== source && (required > demandDraftState.rows.length ||
          (demandDraftState.rows[startRow + offset]?.match === "matched" && Object.hasOwn(draftMasterFields, field)))) {
        throw new Error("选区包含非手工录入行或只读单元格，未粘贴");
      }
      if (Object.hasOwn(demandClassificationOptions, field)) {
        value = value.trim();
        if (value && !demandClassificationOptions[field].includes(value)) throw new Error("分类选项无效，请核对后重试");
      }
      return { rowIndex: startRow + offset, field, value };
    }));
    const extra = required - demandDraftState.rows.length;
    appendDemandDrafts(extra);
    const changed = new Set();
    for (const { rowIndex, field, value } of edits) {
      const row = demandDraftState.rows[rowIndex];
      if (row.match !== "matched" || !Object.hasOwn(draftMasterFields, field)) setDemandDraftValue(row, field, value);
      if (field === "required_date") resolveDraftDeliveryDate(row);
      changed.add(row);
    }
    if (extra > 0) {
      const focus = `[data-demand-draft-row="${demandDraftState.rows[startRow].id}"] [data-demand-draft-field="${control.dataset.demandDraftField}"]`;
      applyDemandFilters();
      document.querySelector(focus)?.focus({ preventScroll: true });
    } else {
      for (const row of changed) paintDemandDraft(row);
    }
    scheduleDemandDraftLookup();
    if (edits.some(edit => edit.field === "project")) {
      for (const row of changed) resolveDraftProject(row, { report: true }).catch(showError);
    }
  } catch (error) { showError(error); }
}

document.addEventListener("DOMContentLoaded", () => {
  const panel = $("#demandDetail");
  window.TableTools.bindRowReorder(panel, {
    rows: "[data-demand-draft-row]",
    handles: "[data-demand-draft-drag]",
    canMove: () => !demandDraftState.saving && !approvalState.gridSaving,
    move: moveDemandDraft,
  });
  $("#demandGridActions").addEventListener("click", event => {
    if (demandDraftState.saving) return;
    if (event.target.closest("[data-demand-draft-add]")) {
      try { addDemandDrafts(); } catch (error) { showError(error); }
    }
    if (event.target.closest("[data-demand-draft-save]")) saveDemandDrafts().catch(showError);
  });
  panel.addEventListener("focusin", event => {
    if (event.target.dataset.demandDraftField === "project") loadDemandDraftProjects().catch(showError);
  });
  panel.addEventListener("click", event => {
    const button = event.target.closest("[data-open-draft-category]");
    if (button) openDemandDraftCategory(button).catch(showError);
  });
  panel.addEventListener("input", event => {
    const field = event.target.dataset.demandDraftField;
    if (!field || demandDraftState.saving) return;
    const row = demandDraftState.rows.find(entry => entry.id === Number(event.target.closest("tr").dataset.demandDraftRow));
    setDemandDraftValue(row, field, event.target.value);
    paintDemandDraft(row);
    if (field === "material_code" && !event.isComposing) scheduleDemandDraftLookup();
  });
  panel.addEventListener("change", event => {
    const field = event.target.dataset.demandDraftField;
    if (field === "material_code") scheduleDemandDraftLookup();
    if (field === "required_date" && !demandDraftState.saving) {
      const row = activeDemandDrafts().find(entry => entry.id === Number(event.target.closest("tr").dataset.demandDraftRow));
      if (row) {
        resolveDraftDeliveryDate(row);
        paintDemandDraft(row);
      }
    }
    if (field === "project" && !demandDraftState.saving) {
      const row = activeDemandDrafts().find(entry => entry.id === Number(event.target.closest("tr").dataset.demandDraftRow));
      if (row) resolveDraftProject(row, { report: true }).catch(showError);
    }
    if (demandDraftState.saving || !Object.hasOwn(demandClassificationOptions, field)) return;
    const row = activeDemandDrafts().find(entry => entry.id === Number(event.target.closest("tr").dataset.demandDraftRow));
    if (row) setDemandDraftValue(row, field, event.target.value);
  });
  panel.addEventListener("keydown", event => {
    if (!event.isComposing && event.key === "Enter" && event.target.dataset.demandDraftField === "material_code") {
      event.preventDefault();
      clearTimeout(demandDraftState.timer);
      lookupDemandDrafts();
    }
  });
  panel.addEventListener("paste", pasteDemandDraft);
  window.addEventListener("beforeunload", event => {
    if (demandDraftState.rows.some(hasDemandDraftValues)) event.preventDefault();
  });
});
