const $ = (selector) => document.querySelector(selector);
const state = {
  rows: [], groups: [], selected: '', detail: null,
  collapsed: new Set(['机械', '光学', '电气', '待归类', '机械/机加', '机械/钣金', '机械/测试', '机械/其它']),
  loads: { list: { request: 0, loaded: false }, groups: { request: 0, loaded: false } },
  detailRequest: 0, detailController: null, checked: new Set(), downloading: false,
};
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'}[char]));
const validDrawing = row => row && typeof row.drawing_no === 'string' && row.drawing_no.length > 0 &&
  (row.group_ids == null || (Array.isArray(row.group_ids) && row.group_ids.every(id => typeof id === 'string'))) &&
  (row.group_path == null || Array.isArray(row.group_path));

const queryApi = window.ShareQuery.createClient({ request: async (path, options) => {
  const response = await fetch(path, { cache: 'no-store', ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(typeof body.detail === 'string' ? body.detail : `读取失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return response.json();
} });

// Summaries remain navigable while the separate group configuration is unavailable.
function availableGroups() {
  const groups = new Map(state.groups.map(group => [group.id, group]));
  for (const row of state.rows) {
    const ids = row.group_ids || [];
    ids.forEach((id, index) => {
      if (!groups.has(id)) groups.set(id, {
        id, parent_id: ids[index - 1] || '', name: row.group_path?.[index] || id,
      });
    });
  }
  return [...groups.values()];
}

function updateGroups() {
  const groups = availableGroups();
  DrawingGroups.rememberGroups(state, groups);
  DrawingGroups.updateOptions($('#drawingCategory'), groups, '全部分类');
}

function visibleRows() {
  const query = $('#drawingSearch').value;
  const category = $('#drawingCategory').value;
  return state.rows.filter(row => (!category || row.group_ids?.includes(category)) &&
    window.DrawingMaterialInfo.matchesQuery(row, query));
}

function renderList() {
  const rows = visibleRows();
  $('#drawingCount').textContent = `${rows.length} 条`;
  updateSelection();
  const rowHtml = row => `<div class="drawing-list-row"><input class="drawing-select" type="checkbox" data-select-drawing="${escapeHtml(row.drawing_no)}" aria-label="选择 ${escapeHtml(row.drawing_no)}" ${state.checked.has(row.drawing_no) ? 'checked' : ''}><button type="button" class="drawing-list-item ${state.selected === row.drawing_no ? 'is-active' : ''}" data-drawing-no="${escapeHtml(row.drawing_no)}"><strong>${escapeHtml(row.drawing_no)}</strong></button></div>`;
  $('#drawingList').innerHTML = DrawingGroups.renderTree(rows, availableGroups(), state.collapsed, rowHtml);
}

function renderDetail() {
  const row = state.detail;
  if (!row) {
    $('#drawingDetail').innerHTML = '<div class="empty-state">选择图纸查看详情。</div>';
    $('#drawingPreview').innerHTML = '';
    return;
  }
  $('#drawingDetail').className = '';
  $('#drawingDetail').innerHTML = `<div class="drawing-detail-head"><div><div class="drawing-detail-title"><h2>${escapeHtml(row.drawing_no)}</h2><span class="drawing-status-badge">已生效</span></div>${row.name_cn ? `<p>${escapeHtml(row.name_cn)}</p>` : ''}</div></div>
    <div class="drawing-meta-grid">${[['分类', (row.group_path || [row.group, row.subgroup].filter(Boolean)).join(' / ')], ['当前版本', row.current_revision], ...window.DrawingMaterialInfo.metadataRows(row)].map(([label, value]) => `<div><span>${label}</span><strong title="${escapeHtml(value || '')}">${escapeHtml(value || '—')}</strong></div>`).join('')}</div>
    <div class="drawing-files-head"><h3>图纸文件</h3></div><div class="table-wrap drawing-files-wrap"><table class="admin-table drawing-files-table"><thead><tr><th>格式</th><th>版本</th><th>文件名</th><th>大小</th><th>状态</th><th>操作</th></tr></thead><tbody>${row.files.map(file => `<tr><td>${escapeHtml(file.file_type.toUpperCase())}</td><td>${escapeHtml(file.revision)}</td><td title="${escapeHtml(file.original_filename)}">${escapeHtml(file.original_filename)}</td><td>${(file.file_size / 1024).toFixed(1)} KB</td><td>${file.is_current ? '当前' : '历史'}</td><td>${file.preview_url ? `<button type="button" class="icon-btn" data-preview-id="${file.id}">预览</button>` : ''}<a class="icon-btn link-btn" href="${escapeHtml(file.download_url)}">下载</a></td></tr>`).join('') || '<tr><td colspan="6">暂无文件</td></tr>'}</tbody></table></div>`;
  const pdfs = row.files.filter(file => file.preview_url);
  const pdf = pdfs.find(file => file.is_current && file.revision === row.current_revision) || pdfs.find(file => file.is_current) || pdfs.at(-1);
  $('#drawingPreview').innerHTML = `<div class="drawing-preview-head"><strong>PDF 图纸预览</strong><a id="openPdf" target="_blank" rel="noopener" ${pdf ? `href="${escapeHtml(pdf.preview_url)}"` : 'hidden'}>新窗口</a></div>${pdf ? `<select id="previewVersion" aria-label="预览文件">${pdfs.map(file => `<option value="${file.id}" ${file.id === pdf.id ? 'selected' : ''}>${escapeHtml(file.revision)} · ${escapeHtml(file.original_filename)}</option>`).join('')}</select><iframe title="PDF 图纸预览" src="${escapeHtml(pdf.preview_url)}#toolbar=1&navpanes=0&view=FitH"></iframe>` : '<div class="empty-state">该图纸没有 PDF 文件，可下载其它格式</div>'}`;
  $('#previewVersion')?.addEventListener('change', event => showPdf(Number(event.target.value)));
}

function showPdf(id) {
  const row = state.detail;
  const file = row?.files.find(file => file.id === id && file.preview_url);
  if (!file) return;
  $('#drawingPreview iframe').src = `${file.preview_url}#toolbar=1&navpanes=0&view=FitH`;
  $('#openPdf').href = file.preview_url;
  $('#previewVersion').value = String(id);
}

function refreshView() {
  const rows = visibleRows();
  const available = new Set(rows.map(row => row.drawing_no));
  state.checked = new Set([...state.checked].filter(number => available.has(number)));
  renderList();
}

function resourceStatus(key, text, failed = false) {
  $(key === 'list' ? '#drawingStatusText' : '#drawingGroupStatusText').textContent = text;
  if (key === 'groups') $('#retryDrawingGroups').hidden = !failed;
}

async function loadResource(key) {
  const resource = state.loads[key];
  const request = ++resource.request;
  resource.controller?.abort();
  const controller = resource.controller = new AbortController();
  const label = key === 'list' ? '列表' : '分类';
  resourceStatus(key, `正在读取${label}…${resource.loaded ? '（保留上次数据）' : ''}`);
  try {
    const data = await queryApi(key === 'list' ? '/api/public/drawings?compact=1' : '/api/public/drawings/groups', {
      signal: controller.signal,
      onRetry: attempt => {
        if (request === resource.request) resourceStatus(key, `${label}连接异常，正在重试（${attempt}/2）…`);
      },
    });
    if (request !== resource.request) return;
    const valid = key === 'list'
      ? Array.isArray(data) && data.every(validDrawing)
      : Array.isArray(data?.groups) && data.groups.every(group => group && typeof group.id === 'string' && typeof group.name === 'string');
    if (!valid) throw new Error('返回的数据格式不正确');
    if (key === 'list') state.rows = data;
    else state.groups = data.groups;
    resource.loaded = true;
    updateGroups();
    refreshView();
    resourceStatus(key, key === 'list' ? `已生效 ${state.rows.length} 条` : '分类已更新');
  } catch (error) {
    if (request !== resource.request || controller.signal.aborted) return;
    resourceStatus(key, `${label}读取失败：${error.message}；${resource.loaded ? '已保留上次数据，' : ''}${key === 'list' ? '请点击刷新重试' : '可重试分类，列表仍可使用'}`, true);
  } finally {
    if (request === resource.request) resource.controller = null;
  }
}

function loadDrawings() {
  return Promise.allSettled([loadResource('list'), loadResource('groups')]);
}

function detailStatus(text, failed = false) {
  $('#drawingDetailStatusText').textContent = text;
  $('#retryDrawingDetail').hidden = !failed;
}

async function loadDetail(number) {
  const request = ++state.detailRequest;
  state.detailController?.abort();
  const controller = state.detailController = new AbortController();
  state.selected = number;
  renderList();
  const retained = state.detail ? `；仍显示 ${state.detail.drawing_no}` : '';
  detailStatus(`正在读取 ${number} 的详情…${retained}`);
  $('#drawingDetailPanel').setAttribute('aria-busy', 'true');
  try {
    const row = await queryApi(`/api/public/drawings/${encodeURIComponent(number)}`, {
      signal: controller.signal,
      onRetry: attempt => {
        if (request === state.detailRequest) detailStatus(`${number} 详情连接异常，正在重试（${attempt}/2）…${retained}`);
      },
    });
    if (request !== state.detailRequest) return;
    if (!validDrawing(row) || row.drawing_no !== number || !Array.isArray(row.files) ||
      !row.files.every(file => file && typeof file.file_type === 'string')) throw new Error('返回的图纸详情格式不正确');
    state.detail = row;
    renderDetail();
    detailStatus(`当前显示 ${number}`);
  } catch (error) {
    if (request !== state.detailRequest || controller.signal.aborted) return;
    detailStatus(`${number} 详情读取失败：${error.message}${retained}；可点击重试`, true);
  } finally {
    if (request === state.detailRequest) {
      state.detailController = null;
      $('#drawingDetailPanel').setAttribute('aria-busy', 'false');
    }
  }
}

$('#drawingList').addEventListener('click', event => {
  const checkbox = event.target.closest('[data-select-drawing]');
  if (checkbox) {
    if (checkbox.checked) state.checked.add(checkbox.dataset.selectDrawing); else state.checked.delete(checkbox.dataset.selectDrawing);
    updateSelection();
    return;
  }
  const group = event.target.closest('[data-group]');
  if (group) {
    const key = group.dataset.group;
    if (state.collapsed.has(key)) state.collapsed.delete(key); else state.collapsed.add(key);
    renderList();
    return;
  }
  const button = event.target.closest('[data-drawing-no]');
  if (!button) return;
  loadDetail(button.dataset.drawingNo);
});
$('#drawingDetail').addEventListener('click', event => {
  const button = event.target.closest('[data-preview-id]');
  if (button) showPdf(Number(button.dataset.previewId));
});
let searchTimer;
$('#drawingSearch').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(refreshView, 150); });
$('#drawingCategory').addEventListener('change', refreshView);
$('#refreshDrawings').addEventListener('click', loadDrawings);
$('#retryDrawingGroups').addEventListener('click', () => loadResource('groups'));
$('#retryDrawingDetail').addEventListener('click', () => { if (state.selected) loadDetail(state.selected); });

function updateSelection() {
  const rows = visibleRows();
  const count = rows.filter(row => state.checked.has(row.drawing_no)).length;
  $('#drawingSelectAll').checked = rows.length > 0 && count === rows.length;
  $('#drawingSelectAll').indeterminate = count > 0 && count < rows.length;
  $('#batchDownloadDrawings').disabled = state.downloading || !state.checked.size;
  $('#batchDownloadDrawings').textContent = state.downloading ? '正在打包…' : `批量下载${state.checked.size ? `（${state.checked.size}）` : ''}`;
}

$('#drawingSelectAll').addEventListener('change', event => {
  for (const row of visibleRows()) {
    if (event.target.checked) state.checked.add(row.drawing_no); else state.checked.delete(row.drawing_no);
  }
  renderList();
});

$('#batchDownloadDrawings').addEventListener('click', async () => {
  if (!state.checked.size || state.downloading) return;
  state.downloading = true;
  updateSelection();
  try {
    const response = await fetch('/api/public/drawings/download', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({drawing_nos: [...state.checked]}),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === 'string' ? body.detail : `下载失败（${response.status}）`);
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = '已生效图纸.zip';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    $('#drawingDownloadStatusText').textContent = '打包完成，已开始下载';
  } catch (error) {
    $('#drawingDownloadStatusText').textContent = error.message;
  } finally {
    state.downloading = false;
    updateSelection();
  }
});
loadDrawings();
