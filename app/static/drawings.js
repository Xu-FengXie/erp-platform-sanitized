const $ = (selector) => document.querySelector(selector);
const state = { rows: [], selected: "", editing: "", checked: new Set(), status: "", filters: {}, filterDraft: new Set(), request: 0, collapsed: new Set(["机械", "光学", "电气", "待归类", "机械/机加", "机械/钣金", "机械/测试", "机械/其它"]) };

function visibleRows() {
  return state.rows.filter((row) => (!state.status || row.status === state.status || (state.status === "待生效" && row.pending_revision))
    && (!$("#drawingCategory").value || row.group_ids?.includes($("#drawingCategory").value))
    && Object.entries(state.filters).every(([field, values]) => values.has(String(row[field] || ""))));
}

function refreshVisibleRows() {
  const rows = visibleRows();
  const available = new Set(rows.map((row) => row.drawing_no));
  state.checked = new Set([...state.checked].filter((drawingNo) => available.has(drawingNo)));
  if (!available.has(state.selected)) state.selected = rows[0]?.drawing_no || "";
  renderList();
  renderDetail();
}

function renderFilterValues(reset = false) {
  const field = $("#drawingFilterField").value;
  const values = [...new Set(state.rows.map((row) => String(row[field] || "")))].sort((a, b) => a.localeCompare(b, "zh-CN"));
  if (reset) state.filterDraft = new Set(state.filters[field] || values);
  const query = $("#drawingFilterSearch").value.trim().toLocaleLowerCase();
  $("#drawingFilterValues").innerHTML = values.filter((value) => value.toLocaleLowerCase().includes(query)).map((value) =>
    `<label><input type="checkbox" data-filter-value="${escapeHtml(value)}" ${state.filterDraft.has(value) ? "checked" : ""}><span title="${escapeHtml(value)}">${escapeHtml(value || "（空白）")}</span></label>`
  ).join("") || '<span class="muted-text">没有匹配的值</span>';
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);
}

function formatFileTime(value) {
  if (!value) return "—";
  const [date, time] = value.split("T");
  return `<span class="drawing-file-date">${escapeHtml(date)}</span><span class="drawing-file-time">${escapeHtml(time || "")}</span>`;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body.detail || body || `请求失败（${response.status}）`);
  return body;
}

function statusClass(status) {
  return `drawing-status-${String(status || "").replace(/[^\w\u4e00-\u9fff]/g, "")}`;
}

function currentRow() {
  return state.rows.find((row) => row.drawing_no === state.selected) || null;
}

function renderList() {
  const rows = visibleRows();
  $("#drawingCount").textContent = `${rows.length} 条`;
  const filterCount = Object.keys(state.filters).length;
  $("#drawingFilterBtn").textContent = filterCount ? `筛选 (${filterCount})` : "筛选";
  document.querySelectorAll("[data-status]").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.status === state.status)));
  const selectAll = $("#drawingSelectAll");
  selectAll.checked = rows.length > 0 && rows.every((row) => state.checked.has(row.drawing_no));
  selectAll.indeterminate = rows.some((row) => state.checked.has(row.drawing_no)) && !selectAll.checked;
  const renderRow = (row) => `
    <div class="drawing-list-row">
      <input class="drawing-select" type="checkbox" data-select-drawing="${escapeHtml(row.drawing_no)}" ${state.checked.has(row.drawing_no) ? "checked" : ""} aria-label="选择 ${escapeHtml(row.drawing_no)}">
      <button class="drawing-list-item ${row.drawing_no === state.selected ? "is-active" : ""}" data-drawing-no="${escapeHtml(row.drawing_no)}" type="button">
      <strong>${escapeHtml(row.drawing_no)}</strong>
      </button>
    </div>
  `;
  $("#drawingList").innerHTML = DrawingGroups.renderTree(rows, state.groups || [], state.collapsed, renderRow);
}

function renderDetail() {
  const row = currentRow();
  const detail = $("#drawingDetail");
  const pdfs = row?.files.filter((file) => file.preview_url) || [];
  const pdf = pdfs.find((file) => file.revision === row.current_revision) || pdfs.find((file) => file.is_current) || pdfs.at(-1);
  $("#drawingPreview").innerHTML = `<div class="drawing-preview-head"><strong>PDF 图纸预览</strong>${pdf ? `<a href="${escapeHtml(pdf.preview_url)}" target="_blank" rel="noopener">新窗口</a>` : ""}</div>${pdf ? `<select id="drawingPreviewVersion" aria-label="预览版本">${pdfs.map((file) => `<option value="${escapeHtml(file.preview_url)}" ${file.id === pdf.id ? "selected" : ""}>${escapeHtml(file.revision)} · ${escapeHtml(file.original_filename)}</option>`).join("")}</select><iframe title="PDF 图纸预览" src="${escapeHtml(pdf.preview_url)}#toolbar=1&navpanes=0&view=FitH"></iframe>` : '<div class="empty-state">当前图纸没有 PDF 文件</div>'}`;
  $("#drawingPreviewVersion")?.addEventListener("change", (event) => { $("#drawingPreview iframe").src = `${event.target.value}#toolbar=1&navpanes=0&view=FitH`; });
  if (!row) {
    detail.className = "drawing-detail empty-state";
    detail.textContent = "选择左侧图号查看详情。";
    return;
  }
  detail.className = "drawing-detail";
  const canEffective = row.status === "待生效" || Boolean(row.pending_revision);
  const canVoid = row.status !== "已作废";
  const rollback = row.revision_rollback;
  detail.innerHTML = `
    <div class="drawing-detail-head">
      <div class="drawing-detail-heading-row">
        <div class="drawing-detail-title"><h2>${escapeHtml(row.drawing_no)}</h2><span class="drawing-status-badge ${statusClass(row.status)}">${escapeHtml(row.status)}</span></div>
        <div class="panel-actions">
        <button id="editDrawingBtn" class="icon-btn" type="button">编辑信息</button>
        <button id="uploadDrawingBtn" class="primary-btn" type="button">上传版本</button>
        ${canEffective ? '<button id="effectiveDrawingBtn" class="primary-btn" type="button">直接生效</button>' : ""}
        ${rollback ? `<button id="rollbackDrawingBtn" class="danger-btn" type="button">${rollback.remove_status === "已生效" ? "降版并删除新版" : "撤回新版"}</button>` : ""}
        ${canVoid ? '<button id="voidDrawingBtn" class="danger-btn" type="button">作废</button>' : ""}
        </div>
      </div>
      ${row.name_cn ? `<p class="muted-text">${escapeHtml(row.name_cn)}</p>` : ""}
    </div>
    <div class="drawing-meta-grid">
      ${[["分类", `${(row.group_path || [row.group, row.subgroup].filter(Boolean)).join(" / ")}（${row.grouping_mode || "自动规则"}）`], ["版本", `生效 ${row.effective_revision || "无"}${row.pending_revision ? ` / ${row.pending_revision}待生效` : ""}`], ...window.DrawingMaterialInfo.metadataRows(row)].map(([label, value]) => label === "物料代码"
        ? `<div class="drawing-material-code-field"><span>物料代码</span><div class="drawing-material-code-control"><input id="drawingMaterialCode" aria-label="绑定物料代码" placeholder="输入现有物料编码" value="${escapeHtml(row.material_code || "")}"><button id="bindDrawingMaterialBtn" class="icon-btn" type="button">保存绑定</button></div></div>`
        : `<div><span>${label}</span><strong title="${escapeHtml(value || "")}">${escapeHtml(value || "—")}</strong></div>`).join("")}
    </div>
    <div class="drawing-files-head"><h3>文件版本</h3><span class="muted-text">PDF 点击后在线预览，DWG/STEP 下载</span></div>
    <div class="table-wrap drawing-files-wrap"><table class="admin-table drawing-files-table"><thead><tr><th>格式</th><th>版本</th><th>文件名</th><th>大小</th><th>状态</th><th>导入时间</th><th>生效时间</th><th>作废时间</th><th>操作</th></tr></thead><tbody>${row.files.length ? row.files.map((file) => `<tr><td>${escapeHtml(file.file_type.toUpperCase())}</td><td>${escapeHtml(file.revision)}</td><td title="${escapeHtml(file.original_filename)}">${escapeHtml(file.original_filename)}</td><td>${formatBytes(file.file_size)}</td><td>${escapeHtml(file.status || (file.is_current ? "当前" : "历史"))}</td><td>${formatFileTime(file.uploaded_at)}</td><td>${formatFileTime(file.effective_at)}</td><td>${formatFileTime(file.voided_at)}</td><td>${file.preview_url ? `<a class="icon-btn link-btn" href="${escapeHtml(file.preview_url)}" target="_blank" rel="noopener">预览PDF</a>` : ""}<a class="icon-btn link-btn" href="${escapeHtml(file.download_url)}">下载</a></td></tr>`).join("") : '<tr><td colspan="9" class="empty-state">尚未上传文件。</td></tr>'}</tbody></table></div>
  `;
  $("#editDrawingBtn").addEventListener("click", () => openEditor(row));
  $("#uploadDrawingBtn").addEventListener("click", () => openFileDialog(row));
  $("#effectiveDrawingBtn")?.addEventListener("click", () => transitionDrawing(row, "effective"));
  $("#rollbackDrawingBtn")?.addEventListener("click", (event) => rollbackDrawingRevision(row, event.currentTarget));
  $("#voidDrawingBtn")?.addEventListener("click", () => transitionDrawing(row, "void"));
  $("#bindDrawingMaterialBtn").addEventListener("click", () => bindMaterial(row));
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

async function loadDrawings() {
  const request = ++state.request;
  const params = new URLSearchParams();
  if ($("#drawingSearch").value.trim()) params.set("query", $("#drawingSearch").value.trim());
  $("#drawingStatusText").textContent = "正在读取图纸数据...";
  const [rows, config] = await Promise.all([api(`/api/drawings?${params}`), api("/api/drawing-groups")]);
  if (request !== state.request) return;
  state.rows = rows;
  state.groups = config.groups;
  DrawingGroups.rememberGroups(state, state.groups);
  DrawingGroups.updateOptions($("#drawingCategory"), state.groups, "全部分类");
  refreshVisibleRows();
  if (!$("#drawingFilters").hidden) renderFilterValues(true);
  $("#drawingStatusText").textContent = `已加载 ${state.rows.length} 条图纸；主键按图号大小写不敏感管理。`;
}

async function importDrawingFiles(fileList, drawingNo = "") {
  const files = [...(fileList || [])];
  if (!files.length) return;
  if (state.importBusy || $("#drawingImportDialog").open) {
    $("#drawingStatusText").textContent = "请先完成或取消当前导入核对。";
    return;
  }
  state.importBusy = true;
  const data = new FormData();
  files.forEach((file) => data.append("files", file));
  data.append("operator", "PMC");
  if (drawingNo) data.append("drawing_no", drawingNo);
  $("#drawingStatusText").textContent = `正在解析 ${files.length} 个文件，请稍候...`;
  try {
    const result = await api("/api/drawings/import/preview", { method: "POST", body: data });
    state.importPreview = result;
    const counts = {};
    result.items.forEach((item) => { counts[item.status] = (counts[item.status] || 0) + 1; });
    $("#drawingImportSummary").textContent = Object.entries(counts).map(([label, count]) => `${label} ${count} 个`).join("，");
    $("#drawingImportRows").innerHTML = result.items.map((item) => {
      const conflict = item.decision_mode === "batch_conflict";
      const canImport = Boolean(item.import_status);
      const defaultAction = item.requires_decision ? "" : !canImport || item.status === "重复" ? "skip" : "keep";
      const group = `${item.drawing_no.toLocaleLowerCase()}:${item.file_type}`;
      const action = `<select data-import-row="${escapeHtml(item.row_id)}" data-import-group="${escapeHtml(group)}"${conflict ? ` data-conflict-group="${escapeHtml(item.conflict_group)}"` : ""} aria-label="${escapeHtml(item.filename)} 处理方式">${item.requires_decision ? '<option value="">请选择处理方式</option>' : ''}<option value="keep"${defaultAction === "keep" ? " selected" : ""}>按识别结果${item.import_status ? `（${escapeHtml(item.import_status)}）` : ''}</option><option value="new">新增</option><option value="upgrade">升版</option><option value="skip"${defaultAction === "skip" ? " selected" : ""}>${item.status === "重复" ? "重复跳过" : "跳过"}</option></select>`;
      return `<tr data-import-row-id="${escapeHtml(item.row_id)}" class="${["冲突", "导入失败"].includes(item.status) ? "drawing-import-conflict" : ""}">${[item.filename, item.drawing_no, item.file_type.toUpperCase(), item.revision].map((value) => `<td title="${escapeHtml(value)}">${escapeHtml(value)}</td>`).join("")}<td tabindex="0" data-import-action-cell>${action}</td><td class="drawing-comparison-note">${escapeHtml(item.status)}${item.comparison ? `<br>${escapeHtml(item.comparison.result)}<br>${escapeHtml(item.note)}` : `：${escapeHtml(item.note)}`}${item.uploaded_formats?.length ? `<br>本批上传：${escapeHtml(item.uploaded_formats.join(" / ").toUpperCase())}${item.missing_formats?.length ? `；未上传：${escapeHtml(item.missing_formats.join(" / ").toUpperCase())}` : ''}` : ''}</td></tr>`;
    }).join("");
    $("#drawingImportResult").textContent = "已自动识别并默认选择处理方式，可逐行修改，最终按确认时的选择执行。同图号同格式最多保留一份，各格式统一版本，不继承旧文件。";
    $("#drawingStatusText").textContent = "解析完成，请核对导入结果后确认。";
    $("#drawingImportDialog").showModal();
  } catch (error) {
    $("#drawingStatusText").textContent = `导入失败：${error.message}`;
  } finally {
    state.importBusy = false;
  }
}

$("#drawingImportCancel").addEventListener("click", () => {
  if (state.importBusy) return;
  state.importPreview = null;
  $("#drawingImportDialog").close();
  $("#drawingStatusText").textContent = "已取消导入，图纸库未修改。";
});
$("#drawingImportDialog").addEventListener("cancel", (event) => {
  if (state.importBusy) event.preventDefault();
  else state.importPreview = null;
});
$("#drawingImportConfirm").addEventListener("click", async () => {
  if (state.importBusy || !state.importPreview) return;
  const button = $("#drawingImportConfirm");
  state.importBusy = true;
  button.disabled = true;
  $("#drawingImportCancel").disabled = true;
  try {
    const decisions = {};
    const keptGroups = new Set();
    for (const select of $("#drawingImportRows").querySelectorAll("select[data-import-row]")) {
      if (!select.value) { select.focus(); throw new Error("请先选择每份待处理文件的处理方式：保留此文件、跳过或确认为升版。"); }
      if (["keep", "new", "upgrade"].includes(select.value)) {
        if (keptGroups.has(select.dataset.importGroup)) { select.focus(); throw new Error("同一图号同一格式只能保留一份，请将其它文件改为跳过。"); }
        keptGroups.add(select.dataset.importGroup);
      }
      decisions[select.dataset.importRow] = select.value;
    }
    const result = await api("/api/drawings/import/confirm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: state.importPreview.token, decisions }) });
    const imported = result.items.find((item) => ["新增", "升版"].includes(item.status));
    if (imported) state.selected = imported.drawing_no;
    state.importPreview = null;
    $("#drawingImportDialog").close();
    await loadDrawings();
    $("#drawingStatusText").textContent = `导入完成：新增/升版 ${result.imported_files} 个，重复跳过 ${result.duplicate_files} 个，手动跳过 ${result.skipped_files || 0} 个，失败/冲突 ${result.failed_files} 个。`;
  } catch (error) {
    $("#drawingImportResult").textContent = error.message;
  } finally {
    state.importBusy = false;
    button.disabled = false;
    $("#drawingImportCancel").disabled = false;
  }
});

function fillEditor(row = null) {
  const form = $("#drawingEditorForm");
  form.reset();
  form.elements.original_drawing_no.value = row?.drawing_no || "";
  form.elements.drawing_no.value = row?.drawing_no || "";
  form.elements.drawing_no.disabled = Boolean(row);
  form.elements.name_cn.value = row?.name_cn || "";
  form.elements.name_en.value = row?.name_en || "";
  form.elements.category.value = row?.category || "其他";
  form.elements.group_override.innerHTML = DrawingGroups.options(state.groups || [], "自动按规则归类");
  form.elements.group_override.value = row?.group_override || "";
}

function openEditor(row = null) {
  state.editing = row?.drawing_no || "";
  $("#drawingEditorTitle").textContent = row ? "编辑图号信息" : "新增图号";
  $("#drawingEditorResult").textContent = "";
  fillEditor(row);
  $("#drawingEditorDialog").showModal();
}

function openFileDialog(row) {
  $("#drawingFileForm").reset();
  $("#drawingFileTarget").textContent = `当前图号：${row.drawing_no}`;
  $("#drawingFileResult").textContent = "";
  $("#drawingFileDialog").showModal();
}

async function transitionDrawing(row, action) {
  try {
    if (action === "void" && !confirm(`确定作废图号 ${row.drawing_no} 吗？`)) return;
    const result = await api("/api/drawings/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ drawing_nos: [row.drawing_no], action, operator: "示例管理员" }) });
    if (result.failed?.length) throw new Error(result.failed[0].detail);
    await loadDrawings();
  } catch (error) { alert(error.message); }
}

async function rollbackDrawingRevision(row, button) {
  const rollback = row.revision_rollback;
  if (!rollback || button.disabled) return;
  const { remove_revision: removed, restore_revision: restored, remove_status: status } = rollback;
  const consequence = status === "已生效" ? `重新生效 ${restored} 版` : `保留 ${restored} 版`;
  if (!confirm(`图号 ${row.drawing_no}：将 ${removed} 版的全部文件移入版本回收站，${consequence}。确定继续？`)) return;
  button.disabled = true;
  try {
    const updated = await api(`/api/drawings/${encodeURIComponent(row.drawing_no)}/rollback-revision`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...rollback, operator: "PMC" }),
    });
    state.rows = state.rows.map((item) => item.drawing_no === updated.drawing_no ? updated : item);
    refreshVisibleRows();
    $("#drawingStatusText").textContent = `已移除 ${row.drawing_no} 的 ${removed} 版；当前版本 ${updated.current_revision}。`;
  } catch (error) {
    alert(error.message);
  } finally {
    button.disabled = false;
  }
}

async function bindMaterial(row) {
  const code = $("#drawingMaterialCode").value.trim();
  if (!code) return;
  try {
    await api(`/api/drawings/${encodeURIComponent(row.drawing_no)}/bind-material`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ material_code: code, operator: "PMC" }) });
    await loadDrawings();
  } catch (error) { alert(error.message); }
}

$("#drawingList").addEventListener("click", (event) => {
  const group = event.target.closest("[data-group]");
  if (group) {
    const key = group.dataset.group;
    if (state.collapsed.has(key)) state.collapsed.delete(key); else state.collapsed.add(key);
    renderList();
    return;
  }
  const checkbox = event.target.closest("[data-select-drawing]");
  if (checkbox) {
    const drawingNo = checkbox.dataset.selectDrawing;
    if (checkbox.checked) state.checked.add(drawingNo); else state.checked.delete(drawingNo);
    const rows = visibleRows();
    $("#drawingSelectAll").checked = rows.every((row) => state.checked.has(row.drawing_no));
    $("#drawingSelectAll").indeterminate = rows.some((row) => state.checked.has(row.drawing_no)) && !$("#drawingSelectAll").checked;
    return;
  }
  const button = event.target.closest("[data-drawing-no]");
  if (!button) return;
  state.selected = button.dataset.drawingNo;
  renderList();
  renderDetail();
});

$("#drawingSelectAll").addEventListener("change", (event) => {
  if (event.currentTarget.checked) visibleRows().forEach((row) => state.checked.add(row.drawing_no));
  else visibleRows().forEach((row) => state.checked.delete(row.drawing_no));
  renderList();
});

async function batchAction(action) {
  const drawingNos = [...state.checked];
  if (!drawingNos.length) { alert("请先勾选图纸"); return; }
  if ((action === "effective" || action === "void") && !confirm(`确定对选中的 ${drawingNos.length} 条图纸执行${action === "effective" ? "生效" : "作废"}吗？`)) return;
  try {
    const response = await fetch("/api/drawings/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ drawing_nos: drawingNos, action, operator: "示例管理员" }) });
    if (!response.ok) throw new Error(await response.text() || `请求失败（${response.status}）`);
    if (action === "download" || action === "package") {
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const disposition = response.headers.get("content-disposition") || "";
      const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = encoded ? decodeURIComponent(encoded) : "图纸.zip"; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } else {
      const result = await response.json();
      const failures = result.failed || [];
      state.checked = new Set(failures.map((item) => item.drawing_no));
      await loadDrawings();
      if (failures.length) {
        const details = failures.slice(0, 10).map((item) => `${item.drawing_no}：${item.detail}`).join("\n");
        const others = failures.length > 10 ? "\n其余未生效图纸仍保留勾选。" : "";
        alert(`已生效 ${result.count} 份，未生效 ${failures.length} 份。\n${details}${others}`);
      }
    }
  } catch (error) { alert(error.message); }
}

$("#drawingEditorForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form).entries());
  const editing = values.original_drawing_no;
  delete values.original_drawing_no;
  delete values.operator;
  try {
    const row = await api(editing ? `/api/drawings/${encodeURIComponent(editing)}` : "/api/drawings", { method: editing ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...values, operator: "PMC" }) });
    state.selected = row.drawing_no;
    $("#drawingEditorDialog").close();
    await loadDrawings();
  } catch (error) { $("#drawingEditorResult").textContent = error.message; }
});

$("#drawingFileForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const row = currentRow();
  if (!row) return;
  try {
    const files = [...form.elements.file.files];
    $("#drawingFileDialog").close();
    await importDrawingFiles(files, row.drawing_no);
  } catch (error) { $("#drawingFileResult").textContent = error.message; }
});

$("#newDrawingBtn").addEventListener("click", () => openEditor());
$("#batchEffectiveBtn").addEventListener("click", () => batchAction("effective"));
$("#batchVoidBtn").addEventListener("click", () => batchAction("void"));
$("#batchDownloadBtn").addEventListener("click", () => batchAction("download"));
$("#batchPackageBtn").addEventListener("click", () => batchAction("package"));
$("#drawingsRefreshBtn").addEventListener("click", () => loadDrawings().catch((error) => { $("#drawingStatusText").textContent = error.message; }));
$("#openDrawingFolderBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/drawings/open-folder", { method: "POST" });
    $("#drawingStatusText").textContent = `已打开图纸文件夹：${result.path}`;
  } catch (error) { $("#drawingStatusText").textContent = `打开文件夹失败：${error.message}`; }
});
$("#importDrawingBtn").addEventListener("click", () => $("#drawingImportInput").click());
$("#drawingImportInput").addEventListener("change", (event) => {
  importDrawingFiles(event.currentTarget.files);
  event.currentTarget.value = "";
});
const drawingDropzone = $("#drawingDropzone");
["dragenter", "dragover"].forEach((eventName) => drawingDropzone.addEventListener(eventName, (event) => {
  event.preventDefault();
  drawingDropzone.classList.add("is-dragging");
}));
["dragleave", "drop"].forEach((eventName) => drawingDropzone.addEventListener(eventName, (event) => {
  event.preventDefault();
  drawingDropzone.classList.remove("is-dragging");
}));
drawingDropzone.addEventListener("drop", (event) => importDrawingFiles(event.dataTransfer.files));
drawingDropzone.addEventListener("click", () => $("#drawingImportInput").click());
drawingDropzone.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") $("#drawingImportInput").click();
});
$("#drawingSearch").addEventListener("input", () => loadDrawings().catch(() => {}));
$("#drawingCategory").addEventListener("change", refreshVisibleRows);
$("#drawingStatusTabs").addEventListener("click", (event) => {
  const button = event.target.closest("[data-status]");
  if (!button) return;
  state.status = button.dataset.status;
  refreshVisibleRows();
});
$("#drawingFilterBtn").addEventListener("click", () => {
  const panel = $("#drawingFilters");
  panel.hidden = !panel.hidden;
  $("#drawingFilterBtn").setAttribute("aria-expanded", String(!panel.hidden));
  if (!panel.hidden) renderFilterValues(true);
});
$("#drawingFilterField").addEventListener("change", () => {
  $("#drawingFilterSearch").value = "";
  renderFilterValues(true);
});
$("#drawingFilterSearch").addEventListener("input", () => renderFilterValues());
$("#drawingFilterSelectAll").addEventListener("click", () => {
  document.querySelectorAll("[data-filter-value]").forEach((checkbox) => state.filterDraft.add(checkbox.dataset.filterValue));
  renderFilterValues();
});
$("#drawingFilterSelectNone").addEventListener("click", () => {
  document.querySelectorAll("[data-filter-value]").forEach((checkbox) => state.filterDraft.delete(checkbox.dataset.filterValue));
  renderFilterValues();
});
$("#drawingFilterValues").addEventListener("change", (event) => {
  const checkbox = event.target.closest("[data-filter-value]");
  if (!checkbox) return;
  if (checkbox.checked) state.filterDraft.add(checkbox.dataset.filterValue);
  else state.filterDraft.delete(checkbox.dataset.filterValue);
});
$("#drawingFilterApply").addEventListener("click", () => {
  const field = $("#drawingFilterField").value;
  const values = new Set(state.rows.map((row) => String(row[field] || "")));
  if ([...values].every((value) => state.filterDraft.has(value))) delete state.filters[field];
  else state.filters[field] = new Set(state.filterDraft);
  refreshVisibleRows();
});
$("#drawingFilterClear").addEventListener("click", () => {
  state.filters = {};
  $("#drawingFilterSearch").value = "";
  renderFilterValues(true);
  refreshVisibleRows();
});
$("#closeDrawingEditorBtn").addEventListener("click", () => $("#drawingEditorDialog").close());
$("#closeDrawingFileBtn").addEventListener("click", () => $("#drawingFileDialog").close());

loadDrawings().catch((error) => { $("#drawingStatusText").textContent = `加载失败：${error.message}`; });
