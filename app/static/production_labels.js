(() => {
  "use strict";
  if (productionPublic) return;
  const el = (id) => document.getElementById(id);
  const esc = productionEscape;
  const dialog = el("productionLabelsDialog");
  const state = { rows: [], templates: [], index: 0, busy: false, loading: false };
  const preview = { timer: null, controller: null, sequence: 0 };
  const liveFields = new Set(["serial_no", "manufacture_date"]);
  let customFieldSequence = 0;
  const chineseLabels = {
    serial_no: "SN码", manufacture_date: "生产日期", product: "产品英文名称", model: "规格型号",
    phases_wires: "相数 / 接线方式", rated_voltage: "额定电压", frequency: "频率",
    ocpd_rating: "OCPD额定电流", full_load_current: "满载电流", largest_load_current: "最大电机或负载电流",
    short_circuit_rating: "短路电流额定值", mass: "重量", electrical_diagram: "电气图号",
  };
  const current = () => state.rows[state.index];
  const template = (row) => state.templates.find((item) => item.kind === row.template_kind);
  const fields = (row) => row.template_kind === "equipment" ? row.equipment_fields : template(row).fields;
  const bomKey = (row) => String(row?.bom_key || row?.bom_code || row?.material_code || "");

  function syncBomGroupFromCurrent(source) {
    const key = bomKey(source);
    if (!key) return;
    state.rows.filter((row) => row !== source && bomKey(row) === key).forEach((row) => {
      row._manualFields ??= new Set();
      Object.entries(source.values || {}).forEach(([field, value]) => {
        if (!liveFields.has(field) && !row._manualFields.has(field)) row.values[field] = value;
      });
      if (!row._manualKind) row.template_kind = source.template_kind;
      if (source.template_kind === "equipment" && !row._manualLayout) {
        row.equipment_fields = (source.equipment_fields || []).map((field) => ({ ...field }));
      }
    });
  }

  window.updateProductionLabelsButton = () => {
    const button = el("exportProductionLabelsBtn");
    const count = productionState.selected.size;
    button.disabled = !count || state.loading;
    button.textContent = count ? `导出设备标签 (${count})` : "导出设备标签";
  };

  function readForm() {
    if (!current()) return;
    const row = current();
    row._manualFields ??= new Set();
    const previousValues = { ...(row.values || {}) };
    dialog.querySelectorAll("[data-label-field]").forEach((input) => {
      const key = input.dataset.labelField;
      const value = input.value.trim();
      row.values[key] = value;
      if (!liveFields.has(key) && previousValues[key] !== value) row._manualFields.add(key);
    });
    const previousLayout = JSON.stringify(row.equipment_fields || []);
    dialog.querySelectorAll("[data-label-name]").forEach((input) => {
      const field = row.equipment_fields.find((item) => item.key === input.dataset.labelName);
      if (field) field.label = input.value.trim();
    });
    if (previousLayout !== JSON.stringify(row.equipment_fields || [])) row._manualLayout = true;
    syncBomGroupFromCurrent(row);
  }

  function renderOrders() {
    el("productionLabelsOrders").innerHTML = state.rows.map((row, index) => `
      <button type="button" data-label-order="${index}" class="${index === state.index ? "is-active" : ""}" aria-current="${index === state.index}">
        <strong>${esc(row.work_order_no)}</strong><span>${esc(row.material_name)}</span><small>${esc(row.bom_type_label || "")}</small>
      </button>`).join("");
    el("productionLabelsCount").textContent = `共 ${state.rows.length} 张标签`;
  }

  function renderForm() {
    const row = current();
    if (!row) return;
    el("productionLabelsContext").textContent = `${row.work_order_no} · ${row.material_code} · ${row.material_name} · ${row.bom_type_label || "未匹配BOM"}`;
    el("productionLabelKind").value = row.template_kind;
    el("productionLabelsWarnings").textContent = row.warnings.join("；");
    const equipment = row.template_kind === "equipment";
    el("productionLabelFieldActions").hidden = !equipment;
    el("productionLabelsFields").classList.toggle("is-customizable", equipment);
    el("productionLabelsFields").innerHTML = fields(row).map(({ key, label }, index) => equipment ? `
      <div class="production-label-edit-row">
        <label><span>${esc(chineseLabels[key] || "自定义科目")}</span>
          <input data-label-name="${key}" value="${esc(label)}" maxlength="80" aria-label="科目名称 ${index + 1}" placeholder="Field name (English)"></label>
        <label><span>内容</span><input data-label-field="${key}" type="${key === "manufacture_date" ? "date" : "text"}" value="${esc(row.values[key] || "")}" maxlength="110" aria-label="${esc(label)}"></label>
        <div class="production-label-row-actions">
          <button class="icon-btn" type="button" data-label-move="${index}" data-direction="-1" title="上移科目" aria-label="上移科目 ${index + 1}" ${index === 0 ? "disabled" : ""}>&#8593;</button>
          <button class="icon-btn" type="button" data-label-move="${index}" data-direction="1" title="下移科目" aria-label="下移科目 ${index + 1}" ${index === fields(row).length - 1 ? "disabled" : ""}>&#8595;</button>
          <button class="icon-btn" type="button" data-label-remove="${index}" title="删除科目" aria-label="删除科目 ${index + 1}">&times;</button>
        </div>
      </div>` : `
      <label class="${key === "product" ? "label-wide" : ""}"><span>${esc(chineseLabels[key] || label)} <small>${esc(label)}</small></span>
        <input data-label-field="${key}" type="${key === "manufacture_date" ? "date" : "text"}" value="${esc(row.values[key] || "")}" maxlength="110" required aria-label="${esc(label)}">
      </label>`).join("");
    renderPreview();
  }

  function renderPreview() {
    const row = current();
    if (!row) return;
    cancelPreview();
    const target = el("productionLabelPreview");
    const size = row.template_kind === "module" ? "50 × 30 mm" : "100 × 60 mm";
    const format = row.template_kind === "equipment" ? "Word" : "PDF";
    el("productionLabelPreviewHeading").textContent = `标签预览 · ${size} · ${format}`;
    if (!target.querySelector("img")) target.innerHTML = '<div class="production-label-paper"><span class="muted-text">正在生成预览...</span></div>';
    target.dataset.previewStatus = "loading";
    const missing = fields(row).find(({ key, label }) => /[\u3400-\u9fff\[\]]/.test(row.values[key] || "") ||
      (row.template_kind === "equipment" ? !label.trim() || /[\u3400-\u9fff\[\]]/.test(label) : !row.values[key]?.trim()));
    if (missing) {
      target.innerHTML = `<div class="production-label-paper"><span class="muted-text">请补全英文信息：${esc(missing.label)}</span></div>`;
      target.dataset.previewStatus = "invalid";
      return;
    }
    const sequence = preview.sequence;
    const request = { template_kind: row.template_kind, values: { ...row.values } };
    if (row.template_kind === "equipment") request.equipment_fields = row.equipment_fields.map((field) => ({ ...field }));
    preview.timer = setTimeout(async () => {
      const controller = new AbortController();
      preview.controller = controller;
      try {
        const { body } = await productionApi("/api/production-labels/pdf-preview", {
          method: "POST", body: JSON.stringify(request), signal: controller.signal,
        });
        if (sequence !== preview.sequence) return;
        // Match the existing img-src policy, which allows data images.
        const imageUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(body);
        });
        if (sequence !== preview.sequence) return;
        target.innerHTML = `<div class="production-label-paper"><img src="${imageUrl}" alt="${esc(size)} 英文表格标签预览"></div>`;
        target.dataset.previewStatus = "ready";
      } catch (error) {
        if (sequence !== preview.sequence || error.name === "AbortError") return;
        target.innerHTML = `<div class="production-label-paper"><span class="error">${esc(error.message)}</span></div>`;
        target.dataset.previewStatus = "error";
      }
    }, 300);
  }

  function cancelPreview() {
    clearTimeout(preview.timer);
    preview.controller?.abort();
    preview.controller = null;
    ++preview.sequence;
  }

  async function openLabels() {
    state.loading = true;
    window.updateProductionLabelsButton();
    el("productionOrderResult").textContent = "正在匹配工单与英文物料信息...";
    try {
      const { body } = await productionApi("/api/production-labels/preview", {
        method: "POST", body: JSON.stringify({ order_ids: Array.from(productionState.selected) }),
      });
      state.rows = body.rows;
      state.templates = body.templates;
      state.rows.forEach((row) => {
        row.equipment_fields ??= state.templates.find((item) => item.kind === "equipment").fields.map((field) => ({ ...field }));
        row._manualFields = new Set();
        row._manualLayout = false;
        row._manualKind = false;
      });
      state.index = 0;
      el("productionLabelsBulkKind").value = "";
      el("productionLabelsResult").textContent = "请核对标签内容后导出。";
      renderOrders();
      renderForm();
      setBusy(false);
      dialog.showModal();
      el("productionOrderResult").textContent = `已匹配 ${state.rows.length} 张工单，等待核对并导出`;
    } finally {
      state.loading = false;
      window.updateProductionLabelsButton();
    }
  }

  function validateAll() {
    for (let index = 0; index < state.rows.length; index++) {
      const row = state.rows[index];
      if (!fields(row).length) throw new Error(`${row.work_order_no}：请至少保留一个科目`);
      const bad = fields(row).find(({ key, label }) => !label.trim() || /[\u3400-\u9fff\[\]]/.test(label) ||
        !row.values[key]?.trim() || /[\u3400-\u9fff\[\]]/.test(row.values[key]));
      if (bad) {
        state.index = index;
        renderOrders();
        renderForm();
        dialog.querySelector(`[data-label-field="${bad.key}"]`).focus();
        throw new Error(`${row.work_order_no}：请补全 ${bad.label}，并使用英文内容`);
      }
    }
  }

  function setBusy(busy) {
    state.busy = busy;
    dialog.querySelectorAll("input, select, button").forEach((input) => {
      if (busy) {
        input.dataset.wasDisabled = String(input.disabled);
        input.disabled = true;
      } else if ("wasDisabled" in input.dataset) {
        input.disabled = input.dataset.wasDisabled === "true";
        delete input.dataset.wasDisabled;
      }
    });
    el("downloadProductionLabelsBtn").textContent = busy ? "正在生成..." : `导出 (${state.rows.length})`;
  }

  async function downloadLabels() {
    if (state.busy) return;
    readForm();
    validateAll();
    setBusy(true);
    el("productionLabelsResult").textContent = "正在按新版模板生成标签...";
    try {
      const { body, response } = await productionApi("/api/production-labels/export", {
        method: "POST", body: JSON.stringify({ items: state.rows.map(({ order_id, template_kind, values, equipment_fields }) => ({ order_id, template_kind, values, equipment_fields })) }),
      });
      const url = URL.createObjectURL(body);
      const link = document.createElement("a");
      link.href = url;
      const equipmentCount = state.rows.filter((row) => row.template_kind === "equipment").length;
      const extension = equipmentCount ? (state.rows.length > 1 ? "zip" : "docx") : "pdf";
      link.download = filenameFromDisposition(response, `Equipment-Labels.${extension}`);
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      el("productionLabelsResult").textContent = `已导出 ${state.rows.length} 张英文设备标签`;
      el("productionOrderResult").textContent = el("productionLabelsResult").textContent;
    } finally {
      setBusy(false);
    }
  }

  function showError(error) { el("productionLabelsResult").textContent = error.message || String(error); }
  function changeFields(action) {
    if (state.busy || current()?.template_kind !== "equipment") return;
    readForm();
    if (action(current()) === false) return;
    renderForm();
    el("productionLabelsResult").textContent = "科目已修改，请核对后导出。";
  }
  el("addProductionLabelFieldBtn").addEventListener("click", () => changeFields((row) => {
    if (row.equipment_fields.length >= 20) {
      el("productionLabelsResult").textContent = "100×60mm标签最多保留20个科目。";
      return false;
    }
    const key = `custom_${Date.now().toString(36)}_${++customFieldSequence}`;
    row.equipment_fields.push({ key, label: "New Field" });
    row.values[key] = "";
  }));
  el("resetProductionLabelFieldsBtn").addEventListener("click", () => changeFields((row) => {
    row.equipment_fields = state.templates.find((item) => item.kind === "equipment").fields.map((field) => ({ ...field }));
  }));
  el("productionLabelsFields").addEventListener("click", (event) => {
    const remove = event.target.closest("[data-label-remove]");
    const move = event.target.closest("[data-label-move]");
    if (remove) changeFields((row) => { row.equipment_fields.splice(Number(remove.dataset.labelRemove), 1); });
    if (move) changeFields((row) => {
      const index = Number(move.dataset.labelMove);
      const next = index + Number(move.dataset.direction);
      if (next >= 0 && next < row.equipment_fields.length) [row.equipment_fields[index], row.equipment_fields[next]] = [row.equipment_fields[next], row.equipment_fields[index]];
    });
  });
  el("exportProductionLabelsBtn").addEventListener("click", () => openLabels().catch(showProductionError));
  el("closeProductionLabelsBtn").addEventListener("click", () => dialog.close());
  el("productionLabelsOrders").addEventListener("click", (event) => {
    const button = event.target.closest("[data-label-order]");
    if (!button || state.busy) return;
    readForm();
    state.index = Number(button.dataset.labelOrder);
    renderOrders();
    renderForm();
  });
  el("productionLabelKind").addEventListener("change", (event) => {
    readForm();
    current().template_kind = event.target.value;
    current()._manualKind = true;
    syncBomGroupFromCurrent(current());
    renderForm();
    el("productionLabelsResult").textContent = "标签类型已更新，请核对信息后导出。";
  });
  el("productionLabelsBulkKind").addEventListener("change", (event) => {
    if (!event.target.value) return;
    readForm();
    state.rows.forEach((row) => { row.template_kind = event.target.value; row._manualKind = true; });
    renderForm();
    el("productionLabelsResult").textContent = "已统一标签类型，请逐张核对信息后导出。";
  });
  el("productionLabelsForm").addEventListener("submit", (event) => event.preventDefault());
  el("productionLabelsFields").addEventListener("input", () => {
    readForm();
    renderPreview();
    el("productionLabelsResult").textContent = "信息已修改，请核对后导出。";
  });
  el("downloadProductionLabelsBtn").addEventListener("click", () => downloadLabels().catch(showError));
  dialog.addEventListener("cancel", (event) => { if (state.busy) event.preventDefault(); });
  dialog.addEventListener("close", cancelPreview);
  window.updateProductionLabelsButton();
})();
