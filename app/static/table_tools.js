(function () {
  const TABLE_SELECTOR = "table";
  const MAX_FILTER_VALUES = 500;
  const MIN_COLUMN_WIDTH = 32;
  const MAX_AUTOFIT_WIDTH = 520;
  const MAX_REORDER_CELLS = 1320;
  const STORAGE_PREFIX = "table-column-widths-v2:";
  const LEGACY_STORAGE_PREFIX = "table-column-widths:";
  let filterMenuRequest = 0;

  // All data tables share the same Excel-like selection and copy behavior.
  // Tables with their own business editor can opt
  // out of the generic handlers while keeping the same visual contract.
  const excelSelection = {
    table: null,
    anchor: null,
    focus: null,
    dragging: false,
    field: null,
  };
  let paintedExcelCells = [];

  function isCustomExcelTable(table) {
    return table?.dataset?.excelInteraction === "custom";
  }

  function excelDataRows(table) {
    return Array.from(table?.tBodies || []).flatMap(body => Array.from(body.rows))
      .filter(row => !row.hidden && !row.hasAttribute("data-table-group-row") &&
        !(row.cells.length === 1 && row.cells[0].colSpan > 1));
  }

  function excelCellPosition(cell) {
    const table = cell?.closest?.("table.excel-selectable-table");
    if (!table || cell.colSpan > 1 || cell.hasAttribute("data-excel-skip-cell") || isCustomExcelTable(table)) return null;
    const rows = excelDataRows(table);
    const row = cell.parentElement;
    const rowIndex = rows.indexOf(row);
    const columnIndex = Array.from(row?.cells || []).indexOf(cell);
    if (rowIndex < 0 || columnIndex < 0) return null;
    return { table, cell, rowIndex, columnIndex };
  }

  function excelSelectionCells(table, anchor, focus) {
    const rows = excelDataRows(table);
    const minRow = Math.min(anchor.rowIndex, focus.rowIndex);
    const maxRow = Math.max(anchor.rowIndex, focus.rowIndex);
    const minColumn = Math.min(anchor.columnIndex, focus.columnIndex);
    const maxColumn = Math.max(anchor.columnIndex, focus.columnIndex);
    const cells = [];
    for (let rowIndex = minRow; rowIndex <= maxRow; rowIndex += 1) {
      const rowCells = Array.from(rows[rowIndex]?.cells || []);
      for (let columnIndex = minColumn; columnIndex <= maxColumn; columnIndex += 1) {
        const cell = rowCells[columnIndex];
        if (cell && cell.colSpan === 1 && !cell.hasAttribute("data-excel-skip-cell")) cells.push(cell);
      }
    }
    return cells;
  }

  function paintExcelSelection() {
    const previous = new Set(paintedExcelCells);
    const { table, anchor, focus, field } = excelSelection;
    paintedExcelCells = [];
    if (field?.isConnected) {
      paintedExcelCells = [field];
      field.classList.add("excel-field-selected");
    } else if (table && anchor && focus) {
      paintedExcelCells = excelSelectionCells(table, anchor, focus);
      paintedExcelCells.forEach(cell => { if (!previous.has(cell)) cell.classList.add("excel-cell-selected"); });
    }
    paintedExcelCells.forEach(cell => previous.delete(cell));
    previous.forEach(cell => cell.classList.remove("excel-cell-selected", "excel-field-selected"));
  }

  function setExcelSelection(cell, { dragging = false } = {}) {
    const position = excelCellPosition(cell);
    if (!position) return false;
    excelSelection.field = null;
    if (!dragging || excelSelection.table !== position.table || !excelSelection.anchor) {
      excelSelection.table = position.table;
      excelSelection.anchor = position;
    }
    excelSelection.focus = position;
    excelSelection.dragging = dragging;
    paintExcelSelection();
    return true;
  }

  function clearExcelSelection() {
    if (!excelSelection.table) return;
    excelSelection.table = null;
    excelSelection.anchor = null;
    excelSelection.focus = null;
    excelSelection.dragging = false;
    excelSelection.field = null;
    paintExcelSelection();
  }

  function isTextEditor(node) {
    return Boolean(node?.closest?.("input, textarea, select") || node?.isContentEditable);
  }

  function focusExcelCell(cell) {
    if (!cell.hasAttribute("tabindex")) cell.tabIndex = -1;
    cell.focus({ preventScroll: true });
  }

  function currentExcelRange() {
    const { table, anchor, focus } = excelSelection;
    if (!table?.isConnected || !anchor?.cell.isConnected || !focus?.cell.isConnected) return null;
    const start = excelCellPosition(anchor.cell);
    const end = excelCellPosition(focus.cell);
    return start?.table === table && end?.table === table ? { table, start, end } : null;
  }

  function excelPasteRange(event) {
    const cell = event.target.closest?.("td");
    const range = event.target === cell && currentExcelRange();
    return range && cell === range.end.cell ? range : null;
  }

  function excelPasteCell(event) {
    const range = excelPasteRange(event);
    if (!range) return event.target.closest?.("td");
    const { table, start, end } = range;
    return excelDataRows(table)[Math.min(start.rowIndex, end.rowIndex)].cells[Math.min(start.columnIndex, end.columnIndex)];
  }

  function expandExcelPaste(event, matrix) {
    const range = excelPasteRange(event);
    if (!range || !matrix.length) return matrix;
    const height = Math.abs(range.start.rowIndex - range.end.rowIndex) + 1;
    const width = Math.abs(range.start.columnIndex - range.end.columnIndex) + 1;
    if (height === 1 && width === 1) return matrix;
    const columns = matrix[0].length;
    if (!columns || height % matrix.length || width % columns || matrix.some(row => row.length !== columns)) {
      throw new Error("复制内容与所选区域的尺寸不匹配，未粘贴");
    }
    return Array.from({ length: height }, (_, row) =>
      Array.from({ length: width }, (_, column) => matrix[row % matrix.length][column % columns]));
  }

  function nativePointerActive(event) {
    return isTextEditor(event.target)
      || Boolean(event.target?.closest?.("button, input, select, textarea, a, label"));
  }

  function nativeCopyActive(event) {
    if (isTextEditor(event.target) || isTextEditor(document.activeElement)) return true;
    const selection = window.getSelection();
    return Boolean(selection && !selection.isCollapsed && selection.toString().length);
  }

  function tableCopyActive(event) {
    const table = excelSelection.table;
    if (event.target !== document && event.target !== document.body && !table.contains(event.target)) return false;
    if (!nativeCopyActive(event)) return true;
    const input = document.activeElement;
    const cell = input?.closest?.("td");
    if (!cell || cell !== excelSelection.focus?.cell || !input.matches("input, textarea, select")) return false;
    const selection = window.getSelection();
    return !(input.selectionEnd > input.selectionStart) && !(selection && !selection.isCollapsed);
  }

  function excelCellText(cell) {
    const explicitValue = cell.dataset.excelCellValue;
    if (explicitValue !== undefined) return String(explicitValue).replace(/\r\n?/g, "\n").trim();
    if (cell.hasAttribute("data-excel-skip-cell")) return "";
    const controls = Array.from(cell.querySelectorAll("input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([data-share-delivery-calendar]):not([hidden]), select, textarea"));
    if (controls.length) {
      return controls.map((control) => control.tagName === "SELECT"
        ? (control.selectedOptions?.[0]?.textContent || control.value || "")
        : (control.value || "")).join(" ").trim();
    }
    return String(cell.textContent || "").replace(/\r\n?/g, "\n").replace(/[ \t]+/g, " ").trim();
  }

  const quoteSpreadsheetField = value => /[\t\r\n"]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;

  function excelSelectionText() {
    if (excelSelection.field?.isConnected) return excelCellText(excelSelection.field);
    const range = currentExcelRange();
    if (!range) return "";
    const { table, start: anchor, end: focus } = range;
    if (anchor.cell === focus.cell) return quoteSpreadsheetField(excelCellText(anchor.cell));
    const rows = excelDataRows(table);
    const minRow = Math.min(anchor.rowIndex, focus.rowIndex);
    const maxRow = Math.max(anchor.rowIndex, focus.rowIndex);
    const minColumn = Math.min(anchor.columnIndex, focus.columnIndex);
    const maxColumn = Math.max(anchor.columnIndex, focus.columnIndex);
    return rows.slice(minRow, maxRow + 1).map((row) =>
      Array.from(row.cells).slice(minColumn, maxColumn + 1).map(cell => quoteSpreadsheetField(excelCellText(cell))).join("\t")
    ).join("\r\n");
  }

  function copyExcelSelection(text) {
    const previous = document.activeElement;
    // Use a synchronous copy inside the key event, including on the HTTP share page.
    if (!document.execCommand("copy")) {
      const helper = document.createElement("textarea");
      helper.value = text;
      helper.setAttribute("readonly", "");
      helper.style.position = "fixed";
      helper.style.opacity = "0";
      document.body.appendChild(helper);
      try {
        helper.select();
        document.execCommand("copy");
      } finally {
        helper.remove();
        previous?.focus({ preventScroll: true });
      }
    }
  }

  function handleExcelPointerDown(event) {
    if (event.button !== 0) return;
    if (event.target.closest?.("[data-excel-keep-selection]")) return;
    const fieldTable = event.target.closest?.('table[data-excel-interaction="fields"]');
    if (fieldTable) {
      clearExcelSelection();
      const field = event.target.closest(".requisition-field");
      if (field && field.closest("table") === fieldTable && !nativePointerActive(event)) {
        // Composite form panels contain independent fields, not a TSV cell range.
        excelSelection.table = fieldTable;
        excelSelection.field = field;
        if (isTextEditor(document.activeElement)) document.activeElement.blur();
        paintExcelSelection();
      }
      return;
    }
    const cell = event.target.closest?.("table.excel-selectable-table tbody td");
    const draftInput = cell && event.target.closest?.(
      "input:not([type=checkbox],[type=radio],[type=file],[type=hidden],[type=button],[type=submit],[data-share-delivery-calendar]), textarea, select");
    if (!cell || cell.hasAttribute("data-excel-skip-cell") || isCustomExcelTable(cell.closest("table")) ||
        (nativePointerActive(event) && !draftInput)) {
      clearExcelSelection();
      return;
    }
    if (event.shiftKey && cell.closest("table") === excelSelection.table && currentExcelRange()) {
      event.preventDefault();
      focusExcelCell(cell);
      window.getSelection()?.removeAllRanges();
      setExcelSelection(cell, { dragging: true });
      excelSelection.dragging = false;
      return;
    }
    if (cell.closest("[data-share-grid], [data-demand-grid]") && draftInput?.matches("select")) {
      if (event.clientX >= draftInput.getBoundingClientRect().right - 20) {
        clearExcelSelection();
        return;
      }
      event.preventDefault();
      cell.focus({ preventScroll: true });
    }
    if (!setExcelSelection(cell)) {
      clearExcelSelection();
      return;
    }
    if (!draftInput) focusExcelCell(cell);
    const table = excelSelection.table;
    let rangeDragging = false;
    let lastTarget = cell;
    const move = (moveEvent) => {
      const target = document.elementFromPoint(moveEvent.clientX, moveEvent.clientY)
        ?.closest?.("table.excel-selectable-table tbody td");
      if (target && target !== lastTarget && !target.hasAttribute("data-excel-skip-cell") && target.closest("table") === table) {
        // Same-cell drags select text; crossing a cell boundary starts a TSV range.
        rangeDragging = true;
        lastTarget = target;
        table.classList.add("excel-range-dragging");
        window.getSelection()?.removeAllRanges();
        moveEvent.preventDefault();
        setExcelSelection(target, { dragging: true });
      }
    };
    const up = () => {
      excelSelection.dragging = false;
      if (rangeDragging) {
        window.getSelection()?.removeAllRanges();
        if (excelSelection.focus?.cell.isConnected) focusExcelCell(excelSelection.focus.cell);
      }
      table.classList.remove("excel-range-dragging");
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", up);
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", up, { once: true });
    document.addEventListener("pointercancel", up, { once: true });
  }

  function handleExcelKeydown(event) {
    if (event.defaultPrevented || event.isComposing || event.altKey) return;
    const table = excelSelection.table;
    if (!table?.isConnected || isCustomExcelTable(table)) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "c" && tableCopyActive(event)) {
      const text = excelSelectionText();
      if (text) {
        event.preventDefault();
        copyExcelSelection(text);
      }
      return;
    }
    if (event.ctrlKey || event.metaKey) return;
    const range = currentExcelRange();
    if (!range || (!table.contains(event.target) && event.target !== document.body)) return;
    if (isTextEditor(event.target)) {
      if (event.key === "Escape" && event.target.closest("td") === range.end.cell &&
          (event.target.hasAttribute("data-demand-draft-field") || table.hasAttribute("data-share-grid"))) {
        focusExcelCell(range.end.cell);
        event.preventDefault();
      }
      return;
    }
    if (event.key === "Delete" && !event.repeat && table.hasAttribute("data-excel-clear")) {
      event.preventDefault();
      table.dispatchEvent(new CustomEvent("table-grid-clear", { bubbles: true,
        detail: excelSelectionCells(table, range.start, range.end) }));
    } else if (event.key === "Escape") {
      clearExcelSelection();
    } else if (/^Arrow(?:Up|Down|Left|Right)$/.test(event.key)) {
      const dr = event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0;
      const dc = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
      const rows = excelDataRows(table);
      let row = range.end.rowIndex + dr, col = range.end.columnIndex + dc;
      while (rows[row]?.cells[col]) {
        const cell = rows[row].cells[col];
        if (setExcelSelection(cell, { dragging: event.shiftKey })) {
          excelSelection.dragging = false;
          event.preventDefault();
          focusExcelCell(cell);
          cell.scrollIntoView({ block: "nearest", inline: "nearest" });
          break;
        }
        row += dr;
        col += dc;
      }
    } else if (event.key === "F2" || event.key === "Enter") {
      const input = range.end.cell.querySelector("[data-demand-draft-field]:not([readonly])");
      if (input) {
        event.preventDefault();
        input.focus();
      }
    }
  }

  function handleExcelCopy(event) {
    if (!excelSelection.table?.isConnected || isCustomExcelTable(excelSelection.table) || !tableCopyActive(event)) return;
    const text = excelSelectionText();
    if (!text) return;
    event.preventDefault();
    event.clipboardData?.setData("text/plain", text);
  }

  function controlValueText(node) {
    const controls = Array.from(node?.querySelectorAll?.("input:not([type='hidden']), select, textarea") || []);
    return controls.map((control) => {
      if (control.tagName === "SELECT") {
        return control.selectedOptions?.[0]?.textContent || control.value || "";
      }
      if (control.type === "checkbox" || control.type === "radio") {
        return control.checked ? (control.value && control.value !== "on" ? control.value : "是") : "否";
      }
      return control.value || "";
    }).filter(Boolean).join(" ");
  }

  function textOf(node) {
    const plainText = String(node?.textContent || "").replace(/\s+/g, " ").trim();
    const controlText = controlValueText(node);
    return [plainText, controlText].filter(Boolean).join(" ").trim();
  }

  function numericValue(text) {
    const normalized = String(text || "").replace(/,/g, "").trim();
    if (!normalized) return null;
    if (!/^-?\d+(\.\d+)?%?$/.test(normalized)) return null;
    const value = Number(normalized.replace("%", ""));
    return Number.isFinite(value) ? value : null;
  }

  function compareValues(a, b, direction) {
    const aText = textOf(a);
    const bText = textOf(b);
    const aNum = numericValue(aText);
    const bNum = numericValue(bText);
    const emptyCompare = Number(!aText) - Number(!bText);
    if (emptyCompare) return emptyCompare;
    let result = 0;
    if (aNum !== null && bNum !== null) {
      result = aNum - bNum;
    } else {
      result = aText.localeCompare(bText, "zh-Hans-CN", { numeric: true, sensitivity: "base" });
    }
    return direction === "desc" ? -result : result;
  }

  function enhanceTables(root = document) {
    root.querySelectorAll?.(TABLE_SELECTOR).forEach(enhanceTable);
  }

  function enhanceTable(table) {
    if (table.dataset.tableTools === "off") return;
    if (table.dataset.tableToolsReady === "1") return;
    table.classList.add("excel-selectable-table");
    table.dataset.excelTable = "1";
    const thead = table.tHead;
    const tbody = table.tBodies?.[0];
    if (!thead || !tbody) return;
    const headerRow = thead.rows[thead.rows.length - 1];
    const headers = Array.from(headerRow?.cells || []);
    if (!headers.length) return;
    table.dataset.tableToolsReady = "1";
    table.classList.add("filterable-table", "resizable-table");
    const minimums = columnMinimums(table, headers.length);
    const preferredWidths = String(table.dataset.minColumnWidths || "").split(",").map(Number);
    const configuredWidths = initialColumnWidths(table, headers.length, minimums);
    const initialWidths = configuredWidths || headers.map((th, index) => measuredColumnWidth(th,
      Math.max(configuredColumnMinimum(minimums, index), preferredWidths[index] || 0)));
    const remote = table.__tableToolsRemote || null;
    const state = {
      rows: Array.from(tbody.rows),
      filters: remote?.filters instanceof Map ? remote.filters : new Map(),
      sort: remote?.sort || { index: -1, direction: "" },
      remote,
      disabledColumns: configuredDisabledColumns(table),
      columnWidths: initialWidths,
      storageKey: tableStorageKey(table, headers),
      legacyStorageKey: legacyTableStorageKey(table, headers),
      saveTimer: null,
    };
    table.__tableToolsState = state;
    headers.forEach((th, index) => setupHeader(table, th, index));
    if (table.hasAttribute("data-table-reorder-columns")) setupTableReorder(table, headerRow, headers, state);
    initializeColumnWidths(table);
    window.requestAnimationFrame(() => initializeColumnWidths(table));
    applyState(table);
  }

  function columnPosition(table, index) {
    return table.__tableToolsState?.columnPositions?.[index] ?? index;
  }

  function setupTableReorder(table, header, headers, state) {
    if (table.tHead.rows.length !== 1 || table.tBodies.length !== 1 || table.tFoot ||
        table.tBodies[0].rows.length * headers.length > MAX_REORDER_CELLS ||
        headers.some(th => th.colSpan !== 1 || th.rowSpan !== 1)) return;
    const fixed = new Set(table.hasAttribute("data-table-reorder-fixed-columns")
      ? table.dataset.tableReorderFixedColumns.split(",").filter(value => value.trim()).map(Number)
      : [...state.disabledColumns, ...(state.remote?.disabledColumns || [])]);
    const identity = headers.map((_, index) => index);
    const key = `table-column-order-v1:${state.storageKey}`;
    const body = table.tBodies[0];
    const order = () => Array.from(header.cells, th => Number(th.dataset.columnIndex));
    const matchingCols = () => {
      const cols = table.querySelector(":scope > colgroup[data-table-tools-colgroup]");
      return cols?.children.length === headers.length ? cols : null;
    };
    const isFullWidth = row => row.cells.length === 1 && row.cells[0].colSpan === headers.length && row.cells[0].rowSpan === 1;
    if (Array.from(body.rows).some(row => !isFullWidth(row) && (row.cells.length !== headers.length ||
        Array.from(row.cells).some(cell => cell.colSpan !== 1 || cell.rowSpan !== 1)))) return;
    const rowsWithCells = () => [header, ...Array.from(body.rows).filter(row => !isFullWidth(row))];
    const position = () => Array.from(header.cells).forEach((th, index) => {
      state.columnPositions[Number(th.dataset.columnIndex)] = index;
    });
    state.columnPositions = identity.slice();
    // New rows arrive in the default field order even when the headers have moved.
    state.restoreRowColumnOrder = row => {
      const indices = order();
      if (row.parentElement !== body || row.cells.length !== indices.length ||
          indices.every((value, index) => value === index)) return;
      const cells = Array.from(row.cells);
      row.append(...indices.map(index => cells[index]));
    };
    try {
      const saved = JSON.parse(localStorage.getItem(key) || "null");
      if (Array.isArray(saved) && saved.length === identity.length && new Set(saved).size === identity.length &&
          saved.every((value, index) => identity.includes(value) && (!fixed.has(index) || value === index)) &&
          saved.some((value, index) => value !== index)) {
        const rows = rowsWithCells();
        const cols = matchingCols();
        for (const row of rows) {
          const cells = Array.from(row.cells);
          row.append(...saved.map(index => cells[index]));
        }
        if (cols) {
          const nodes = Array.from(cols.children);
          cols.append(...saved.map(index => nodes[index]));
        }
        position();
      }
    } catch {
      // Keep the default order if storage is unavailable.
    }
    let source = null;
    let marker = null;
    const clearMarker = () => {
      marker?.removeAttribute("data-table-drop-edge");
      marker = null;
    };
    const movable = th => th?.parentElement === header && !fixed.has(Number(th.dataset.columnIndex));
    const legalMove = (from, to) => {
      if (!state.columnDragEnabled || !movable(from) || !movable(to) || from === to) return false;
      if (!fixed.size) return true;
      const low = Math.min(from.cellIndex, to.cellIndex);
      const high = Math.max(from.cellIndex, to.cellIndex);
      return !Array.from(fixed).some(index => state.columnPositions[index] >= low && state.columnPositions[index] <= high);
    };
    const move = (from, to) => {
      if (!legalMove(from, to)) return false;
      const rows = rowsWithCells();
      const fromIndex = from.cellIndex;
      const toIndex = to.cellIndex;
      clearExcelSelection();
      closeFilterMenu();
      const before = toIndex + Number(fromIndex < toIndex);
      for (const row of rows) row.insertBefore(row.cells[fromIndex], row.cells[before] || null);
      const cols = matchingCols();
      if (cols) cols.insertBefore(cols.children[fromIndex], cols.children[before] || null);
      position();
      try { localStorage.setItem(key, JSON.stringify(order())); } catch { /* Optional preference. */ }
      return true;
    };
    const handles = [];
    for (const th of headers.filter(movable)) {
      const handle = th.querySelector(".table-filter-title");
      if (!handle) continue;
      handles.push({ handle, title: handle.title });
      handle.addEventListener("keydown", event => {
        if (!event.altKey || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
        event.preventDefault();
        move(th, header.cells[th.cellIndex + (event.key === "ArrowLeft" ? -1 : 1)]);
        handle.focus({ preventScroll: true });
      });
    }
    state.refreshColumnDrag = () => {
      const enabled = body.rows.length * headers.length <= MAX_REORDER_CELLS;
      if (state.columnDragEnabled === enabled) return;
      state.columnDragEnabled = enabled;
      for (const { handle, title } of handles) {
        handle.draggable = enabled;
        handle.tabIndex = enabled ? 0 : -1;
        handle.title = enabled ? `${title} · 拖动移动列` : `${title} · 行数过多，暂不可移动列`;
      }
    };
    state.refreshColumnDrag();
    header.addEventListener("dragstart", event => {
      const th = event.target.closest(".table-filter-title[draggable=true]")?.closest("th");
      if (!state.columnDragEnabled || !movable(th) || !event.dataTransfer) return;
      source = th;
      event.dataTransfer.setData("text/plain", "");
      event.dataTransfer.effectAllowed = "move";
    });
    header.addEventListener("dragover", event => {
      const target = event.target.closest("th");
      if (marker && marker === target) {
        event.preventDefault();
        return;
      }
      if (!legalMove(source, target)) {
        clearMarker();
        return;
      }
      event.preventDefault();
      clearMarker();
      marker = target;
      marker.dataset.tableDropEdge = source.cellIndex < target.cellIndex ? "right" : "left";
    });
    header.addEventListener("dragleave", event => {
      if (!header.contains(event.relatedTarget)) clearMarker();
    });
    header.addEventListener("drop", event => {
      const target = event.target.closest("th");
      if (move(source, target)) event.preventDefault();
      clearMarker();
      source = null;
    });
    header.addEventListener("dragend", () => {
      clearMarker();
      source = null;
    });
  }

  function bindRowReorder(root, { rows, handles, canMove, canDrop = () => true, move }) {
    let source = null;
    let marker = null;
    const mark = target => {
      if (marker === target) return;
      marker?.removeAttribute("data-table-drop-edge");
      marker = target;
      if (marker) marker.dataset.tableDropEdge = source.sectionRowIndex < marker.sectionRowIndex ? "bottom" : "top";
    };
    const legal = (from, target) => from?.isConnected && target && target !== from &&
      target.parentElement === from.parentElement && canMove(from) && canDrop(from, target);
    const reset = () => { mark(null); source = null; };
    root.addEventListener("dragstart", event => {
      const row = event.target.closest(handles)?.closest(rows);
      if (!row || !canMove(row) || !event.dataTransfer) return;
      source = row;
      event.dataTransfer.setData("text/plain", "");
      event.dataTransfer.effectAllowed = "move";
    });
    root.addEventListener("dragover", event => {
      if (!source) return;
      const target = event.target.closest(rows);
      if (!legal(source, target)) return mark(null);
      event.preventDefault();
      mark(target);
    });
    root.addEventListener("dragleave", event => {
      if (!root.contains(event.relatedTarget)) mark(null);
    });
    root.addEventListener("drop", event => {
      const target = event.target.closest(rows);
      if (legal(source, target)) {
        event.preventDefault();
        move(source, target);
      }
      reset();
    });
    root.addEventListener("dragend", reset);
    root.addEventListener("keydown", event => {
      const handle = event.target.closest(handles);
      if (!handle || !event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
      const row = handle.closest(rows);
      const target = event.key === "ArrowUp" ? row?.previousElementSibling : row?.nextElementSibling;
      if (!target?.matches(rows) || !legal(row, target)) return;
      event.preventDefault();
      move(row, target);
      handle.focus({ preventScroll: true });
    });
  }

  function setupHeader(table, th, index) {
    const preserveContent = th.dataset.tableToolsPreserve === "1";
    const preservedNodes = preserveContent ? Array.from((th.querySelector(".table-filter-title") || th).childNodes) : [];
    const title = th.dataset.tableColumnLabel || textOf(th);
    const disabled = table.__tableToolsState?.remote?.disabledColumns?.includes(index)
      || table.__tableToolsState?.disabledColumns?.includes(index);
    th.dataset.columnIndex = String(index);
    th.innerHTML = `
      <span class="table-filter-title" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
      <button type="button" class="table-filter-btn" title="筛选和排序" aria-label="${escapeHtml(title)} 筛选和排序">▾</button>
      <span class="table-resize-handle" title="拖动调整列宽，双击自动适配" aria-hidden="true"></span>
    `;
    if (preserveContent) {
      const titleSlot = th.querySelector(".table-filter-title");
      titleSlot.textContent = "";
      titleSlot.classList.add("table-filter-title-preserved");
      preservedNodes.forEach((node) => titleSlot.appendChild(node));
    }
    if (disabled) {
      th.querySelector(".table-filter-btn")?.remove();
    } else {
      th.querySelector(".table-filter-title").addEventListener("click", () => toggleSort(table, index));
      th.querySelector(".table-filter-btn").addEventListener("click", (event) => {
        event.stopPropagation();
        openFilterMenu(table, th, index);
      });
    }
    const handle = th.querySelector(".table-resize-handle");
    handle.addEventListener("pointerdown", (event) => startColumnResize(event, table, index));
    handle.addEventListener("dblclick", (event) => {
      event.preventDefault();
      event.stopPropagation();
      autoFitColumn(table, index);
    });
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

  function toggleSort(table, index) {
    const state = table.__tableToolsState;
    if (!state) return;
    syncStateRows(table);
    const nextDirection = state.sort.index === index && state.sort.direction === "asc" ? "desc" : "asc";
    state.sort = { index, direction: nextDirection };
    commitState(table);
  }

  function filterValuesForApply(values, selected, keyword, selectionChanged) {
    const normalizedKeyword = String(keyword || "").trim().toLowerCase();
    if (normalizedKeyword && !selectionChanged) {
      return values.filter((value) => String(value).toLowerCase().includes(normalizedKeyword));
    }
    return Array.from(selected);
  }

  function remoteParams(params, columns, filters = new Map(), sort = {}, excludeIndex = -1) {
    const result = new URLSearchParams(params);
    const values = {};
    filters.forEach((filter, index) => {
      if (Number(index) !== excludeIndex && columns[index] && Array.isArray(filter?.values)) {
        values[columns[index]] = filter.values;
      }
    });
    result.delete("column_filters");
    result.delete("sort_field");
    result.delete("sort_direction");
    if (Object.keys(values).length) result.set("column_filters", JSON.stringify(values));
    if (columns[sort.index] && sort.direction) {
      result.set("sort_field", columns[sort.index]);
      result.set("sort_direction", sort.direction);
    }
    return result;
  }

  function attachRemote(table, { columns, state, endpoint, params, reload, disabledColumns = [], fetchJson }) {
    if (!table) return;
    state.filters ||= new Map();
    state.sort ||= { index: -1, direction: "" };
    table.__tableToolsRemote = {
      filters: state.filters, sort: state.sort,
      disabledColumns: [...disabledColumns, ...columns.flatMap((column, index) => column ? [] : [index])],
      async getValues(index) {
        const query = remoteParams(params(), columns, state.filters, state.sort, index);
        query.delete("page");
        query.delete("page_size");
        query.set("option_column", columns[index]);
        const url = `${typeof endpoint === "function" ? endpoint() : endpoint}?${query}`;
        const data = fetchJson ? await fetchJson(url) : await fetch(url).then(async (response) => {
          const body = await response.json();
          if (!response.ok) throw new Error(body.detail || "筛选项加载失败");
          return body;
        });
        return data.values || [];
      },
      async apply({ filters, sort }) {
        state.filters = new Map(filters);
        state.sort = { ...sort };
        await reload();
      },
    };
    if (table.__tableToolsState) {
      const current = table.__tableToolsState;
      current.remote = table.__tableToolsRemote;
      current.filters = state.filters;
      current.sort = state.sort;
      const headers = Array.from(table.tHead.rows[table.tHead.rows.length - 1].cells);
      headers.forEach((th, index) => setupHeader(table, th, index));
      applyState(table);
    } else {
      enhanceTable(table);
    }
  }

  function renderPager(container, data, onPage) {
    container.querySelector(".table-remote-pagination")?.remove();
    if (!data || data.page === undefined) return;
    const pager = document.createElement("div");
    pager.className = "table-remote-pagination pagination-bar";
    pager.innerHTML = `<span>共 ${Number(data.total) || 0} 条 · ${data.page} / ${data.pages} 页</span>
      <button class="icon-btn" type="button" data-prev ${data.page <= 1 ? "disabled" : ""}>上一页</button>
      <button class="icon-btn" type="button" data-next ${data.page >= data.pages ? "disabled" : ""}>下一页</button>`;
    pager.querySelector("[data-prev]").onclick = () => onPage(data.page - 1);
    pager.querySelector("[data-next]").onclick = () => onPage(data.page + 1);
    container.appendChild(pager);
  }

  async function openFilterMenu(table, th, index) {
    closeFilterMenu();
    const request = filterMenuRequest;
    const state = table.__tableToolsState;
    syncStateRows(table);
    let values;
    try {
      values = state.remote?.getValues
        ? await state.remote.getValues(index)
        : uniqueColumnValues(state.rows, columnPosition(table, index));
    } catch (error) {
      if (request !== filterMenuRequest) return;
      window.alert("筛选项加载失败：" + (error.message || error));
      return;
    }
    if (request !== filterMenuRequest || !table.isConnected) return;
    values = values.map((value) => String(value ?? ""));
    const active = state.filters.get(index);
    const selected = active ? new Set(active.values) : new Set(values);
    let selectionChanged = false;
    const menu = document.createElement("div");
    menu.className = "table-filter-menu";
    menu.innerHTML = `
      <div class="table-filter-menu-title">${escapeHtml(textOf(th.querySelector(".table-filter-title")))}</div>
      <div class="table-filter-sort-row">
        <button type="button" data-sort="asc">升序</button>
        <button type="button" data-sort="desc">降序</button>
      </div>
      <input class="table-filter-search" type="search" placeholder="输入关键词后按回车或确定">
      <label class="table-filter-check table-filter-select-all">
        <input type="checkbox" data-select-all checked>
        <span>全选</span>
      </label>
      <div class="table-filter-values"></div>
      ${values.length > MAX_FILTER_VALUES ? `<div class="table-filter-note">仅显示前 ${MAX_FILTER_VALUES} 个筛选值，可先搜索缩小范围</div>` : ""}
      <div class="table-filter-actions">
        <button type="button" data-clear>清除</button>
        <button type="button" data-apply class="primary-btn">确定</button>
      </div>
    `;
    // Modal dialogs occupy the top layer; body menus would be inert behind them.
    const dialog = table.closest("dialog[open]");
    (dialog || document.body).appendChild(menu);
    const rect = th.getBoundingClientRect();
    if (dialog) {
      menu.style.position = "fixed";
      menu.style.left = `${Math.max(10, Math.min(rect.left, window.innerWidth - 330))}px`;
      menu.style.top = `${rect.bottom + 6}px`;
    } else {
      menu.style.left = `${Math.min(rect.left + window.scrollX, window.scrollX + window.innerWidth - 330)}px`;
      menu.style.top = `${rect.bottom + window.scrollY + 6}px`;
    }
    const renderValues = () => {
      const keyword = menu.querySelector(".table-filter-search").value.trim().toLowerCase();
      const matchingValues = values.filter((value) => value.toLowerCase().includes(keyword));
      const filtered = matchingValues.slice(0, MAX_FILTER_VALUES);
      menu.querySelector(".table-filter-values").innerHTML = filtered.map((value) => `
        <label class="table-filter-check">
          <input type="checkbox" value="${escapeHtml(value)}" ${selected.has(value) ? "checked" : ""}>
          <span>${escapeHtml(value || "（空白）")}</span>
        </label>
      `).join("") || `<div class="table-filter-empty">无匹配项</div>`;
      const selectAll = menu.querySelector("[data-select-all]");
      const selectedCount = matchingValues.filter((value) => selected.has(value)).length;
      selectAll.checked = matchingValues.length > 0 && selectedCount === matchingValues.length;
      selectAll.indeterminate = selectedCount > 0 && selectedCount < matchingValues.length;
    };
    renderValues();
    const searchInput = menu.querySelector(".table-filter-search");
    searchInput.addEventListener("input", renderValues);
    searchInput.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      menu.querySelector("[data-apply]").click();
    });
    menu.querySelector(".table-filter-values").addEventListener("change", (event) => {
      const box = event.target.closest("input[type='checkbox']");
      if (!box) return;
      selectionChanged = true;
      if (box.checked) selected.add(box.value);
      else selected.delete(box.value);
      renderValues();
    });
    menu.querySelector("[data-select-all]").addEventListener("change", (event) => {
      selectionChanged = true;
      const keyword = menu.querySelector(".table-filter-search").value.trim().toLowerCase();
      values.filter((value) => value.toLowerCase().includes(keyword)).forEach((value) => {
        if (event.target.checked) selected.add(value);
        else selected.delete(value);
      });
      renderValues();
    });
    menu.querySelectorAll("[data-sort]").forEach((button) => {
      button.addEventListener("click", () => {
        state.sort = { index, direction: button.dataset.sort };
        commitState(table);
        closeFilterMenu();
      });
    });
    menu.querySelector("[data-clear]").addEventListener("click", () => {
      state.filters.delete(index);
      commitState(table);
      closeFilterMenu();
    });
    menu.querySelector("[data-apply]").addEventListener("click", () => {
      const keyword = searchInput.value.trim();
      const checked = filterValuesForApply(values, selected, keyword, selectionChanged);
      if ((!keyword || selectionChanged) && checked.length === values.length && checked.length > 0) {
        state.filters.delete(index);
      } else {
        state.filters.set(index, { values: checked });
      }
      commitState(table);
      closeFilterMenu();
    });
    window.setTimeout(() => {
      document.addEventListener("click", closeOnOutside, { once: true });
    }, 0);
  }

  function closeOnOutside(event) {
    if (!event.target.closest(".table-filter-menu") && !event.target.closest(".table-filter-btn")) {
      closeFilterMenu();
    } else {
      document.addEventListener("click", closeOnOutside, { once: true });
    }
  }

  function closeFilterMenu() {
    filterMenuRequest += 1;
    document.querySelector(".table-filter-menu")?.remove();
  }

  function measuredColumnWidth(th, minimum = MIN_COLUMN_WIDTH) {
    const rectWidth = Math.round(th.getBoundingClientRect().width || th.offsetWidth || 0);
    if (rectWidth) return Math.max(minimum, rectWidth);
    const textWidth = Math.min(MAX_AUTOFIT_WIDTH, Math.max(minimum, textOf(th).length * 14 + 42));
    return textWidth;
  }

  function initialColumnWidths(table, count, minimums = []) {
    const raw = table.dataset.initialColumnWidths || "";
    if (!raw) return null;
    const values = raw.split(",").map((value, index) => Math.max(
      configuredColumnMinimum(minimums, index),
      Math.round(Number(value.trim())) || 0,
    ));
    return values.length === count && values.every((value) => value > 0) ? values : null;
  }

  function tableOwner(table) {
    const wrapper = table.closest("[id]");
    return wrapper?.id || table.id || table.className || "table";
  }

  function stableTableRole(table) {
    const explicitKey = table.dataset.tableColumnKey || table.dataset.tableKey || table.getAttribute("aria-label");
    if (explicitKey) return explicitKey;
    const classNames = String(table.className || "")
      .split(/\s+/)
      .filter((name) => name && !["filterable-table", "resizable-table"].includes(name));
    return classNames.join(".") || "table";
  }

  function tableStorageKey(table, headers) {
    return `${STORAGE_PREFIX}${location.pathname}:${tableOwner(table)}:${stableTableRole(table)}:${headers.length}`;
  }

  function legacyTableStorageKey(table, headers) {
    const owner = tableOwner(table);
    const titles = headers.map((header) => textOf(header)).join("|").slice(0, 220);
    return `${LEGACY_STORAGE_PREFIX}${location.pathname}:${owner}:${titles}`;
  }

  function savedColumnWidths(key, count, minimums = []) {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      if (Array.isArray(parsed) && parsed.length === count && parsed.every((value) => Number(value) > 0)) {
        return parsed.map((value, index) => Math.max(configuredColumnMinimum(minimums, index), Math.round(Number(value))));
      }
    } catch {
      return null;
    }
    return null;
  }

  function saveColumnWidths(table) {
    const state = table.__tableToolsState;
    if (!state?.storageKey) return;
    try {
      localStorage.setItem(state.storageKey, JSON.stringify(state.columnWidths));
      if (state.legacyStorageKey && !table.dataset.initialColumnWidths) {
        localStorage.setItem(state.legacyStorageKey, JSON.stringify(state.columnWidths));
      }
    } catch {
      // Column resizing still works even if storage is unavailable.
    }
  }

  function scheduleSaveColumnWidths(table) {
    const state = table.__tableToolsState;
    if (!state?.storageKey) return;
    window.clearTimeout(state.saveTimer);
    state.saveTimer = window.setTimeout(() => saveColumnWidths(table), 120);
  }

  function initializeColumnWidths(table) {
    const state = table.__tableToolsState;
    const visualHeaders = Array.from(table.tHead?.rows[table.tHead.rows.length - 1]?.cells || []);
    const headers = state?.columnPositions?.map(index => visualHeaders[index]) || visualHeaders;
    if (!state || !headers.length) return;
    const minimums = columnMinimums(table, headers.length);
    const legacySaved = table.dataset.initialColumnWidths
      ? null
      : savedColumnWidths(state.legacyStorageKey, headers.length, minimums);
    const saved = savedColumnWidths(state.storageKey, headers.length, minimums) || legacySaved;
    if (saved) {
      state.columnWidths = saved;
      saveColumnWidths(table);
    } else if (table.dataset.initialColumnWidths) {
      state.columnWidths = initialColumnWidths(table, headers.length, minimums) || state.columnWidths;
    } else {
      state.columnWidths = headers.map((th, index) => {
        const existing = state.columnWidths[index] || 0;
        return Math.max(existing, measuredColumnWidth(th, configuredColumnMinimum(minimums, index)));
      });
    }
    ensureColGroup(table, state.columnWidths.length);
    applyColumnWidths(table);
  }

  function ensureColGroup(table, count) {
    let colGroup = table.querySelector(":scope > colgroup[data-table-tools-colgroup]");
    if (!colGroup) {
      colGroup = document.createElement("colgroup");
      colGroup.dataset.tableToolsColgroup = "1";
      table.insertBefore(colGroup, table.firstChild);
    }
    while (colGroup.children.length < count) {
      colGroup.appendChild(document.createElement("col"));
    }
    while (colGroup.children.length > count) {
      colGroup.lastElementChild.remove();
    }
    return colGroup;
  }

  function applyColumnWidths(table) {
    const state = table.__tableToolsState;
    if (!state?.columnWidths?.length) return;
    const colGroup = ensureColGroup(table, state.columnWidths.length);
    const headers = Array.from(table.tHead?.rows[table.tHead.rows.length - 1]?.cells || []);
    const minimums = columnMinimums(table, state.columnWidths.length);
    let totalWidth = 0;
    state.columnWidths.forEach((width, index) => {
      const normalized = Math.max(configuredColumnMinimum(minimums, index), Math.round(width));
      state.columnWidths[index] = normalized;
      totalWidth += normalized;
      const position = columnPosition(table, index);
      const col = colGroup.children[position];
      if (col) col.style.width = `${normalized}px`;
      if (headers[position]) headers[position].style.width = `${normalized}px`;
    });
    table.style.tableLayout = "fixed";
    table.style.width = `${totalWidth}px`;
    table.style.minWidth = `${totalWidth}px`;
  }

  function setColumnWidth(table, index, width, persist = false) {
    const state = table.__tableToolsState;
    if (!state?.columnWidths?.length) return;
    const minimums = columnMinimums(table, state.columnWidths.length);
    state.columnWidths[index] = Math.max(configuredColumnMinimum(minimums, index), Math.round(width));
    applyColumnWidths(table);
    if (persist) saveColumnWidths(table);
  }

  function startColumnResize(event, table, index) {
    const state = table.__tableToolsState;
    if (!state) return;
    event.preventDefault();
    event.stopPropagation();
    closeFilterMenu();
    const startX = event.clientX;
    const minimums = columnMinimums(table, state.columnWidths.length);
    const startWidth = state.columnWidths[index]
      || measuredColumnWidth(event.currentTarget.closest("th"), configuredColumnMinimum(minimums, index));
    const handle = event.currentTarget;
    let finalWidth = startWidth;
    document.body.classList.add("resizing-table-column");
    event.currentTarget.setPointerCapture?.(event.pointerId);
    const move = (moveEvent) => {
      finalWidth = Math.max(
        configuredColumnMinimum(minimums, index),
        Math.round(startWidth + moveEvent.clientX - startX),
      );
      // 只移动预览线，避免拖动过程中反复重排整张大表格。
      handle.style.transform = `translate3d(${finalWidth - startWidth}px, 0, 0)`;
      handle.classList.add("is-previewing");
    };
    const stop = () => {
      document.body.classList.remove("resizing-table-column");
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", stop);
      handle.style.transform = "";
      handle.classList.remove("is-previewing");
      setColumnWidth(table, index, finalWidth, true);
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", stop, { once: true });
  }

  function autoFitColumn(table, index) {
    syncStateRows(table);
    const position = columnPosition(table, index);
    const cells = [
      ...Array.from(table.tHead?.rows[table.tHead.rows.length - 1]?.cells || []).slice(position, position + 1),
      ...Array.from(table.tBodies?.[0]?.rows || [])
        .filter((row) => !row.hasAttribute("data-table-group-row"))
        .slice(0, 120)
        .map((row) => row.cells[position])
        .filter(Boolean),
    ];
    const minimums = columnMinimums(table, table.__tableToolsState?.columnWidths?.length || 0);
    const width = Math.min(
      MAX_AUTOFIT_WIDTH,
      Math.max(configuredColumnMinimum(minimums, index), ...cells.map((cell) => Math.ceil(cell.scrollWidth) + 20))
    );
    setColumnWidth(table, index, width, true);
  }

  function columnMinimums(table, count) {
    const preferred = String(table.dataset.minColumnWidths || "").split(",").map(Number);
    const headers = table.tHead?.rows[table.tHead.rows.length - 1]?.cells;
    return Array.from({ length: count }, (_, index) => {
      // Legacy min-column-widths describe the initial layout, not resize floors.
      // Checkbox headers retain their compact control space (usually 32-42px).
      const checkbox = headers?.[columnPosition(table, index)]?.querySelector("input[type='checkbox'], input[type='radio']");
      return checkbox ? Math.max(MIN_COLUMN_WIDTH, Math.min(54, preferred[index] || 36)) : MIN_COLUMN_WIDTH;
    });
  }

  function configuredColumnMinimum(minimums, index) {
    const configured = Math.round(Number(minimums?.[index])) || 0;
    return configured > 0 ? configured : MIN_COLUMN_WIDTH;
  }

  function configuredDisabledColumns(table) {
    return String(table.dataset.tableToolsDisabledColumns || "")
      .split(",")
      .filter((value) => value.trim() !== "")
      .map((value) => Number(value.trim()))
      .filter((value) => Number.isInteger(value) && value >= 0);
  }

  function uniqueColumnValues(rows, index) {
    return Array.from(new Set(rows
      .filter((row) => !row.hasAttribute("data-table-group-row") && row.cells[index])
      .map((row) => textOf(row.cells[index]))))
      .sort((a, b) => a.localeCompare(b, "zh-Hans-CN", { numeric: true }));
  }

  function syncStateRows(table) {
    const state = table.__tableToolsState;
    const tbody = table.tBodies?.[0];
    if (!state || state.remote || !tbody) return;
    state.rows = Array.from(tbody.rows);
  }

  function commitState(table) {
    const state = table.__tableToolsState;
    if (!state) return;
    if (state.remote?.apply) {
      updateHeaderState(table);
      Promise.resolve(state.remote.apply({
        filters: new Map(state.filters),
        sort: { ...state.sort },
      })).catch((error) => {
        window.alert("筛选失败：" + (error.message || error));
      });
      return;
    }
    applyState(table);
  }

  function applyState(table) {
    const state = table.__tableToolsState;
    const tbody = table.tBodies?.[0];
    if (!state || !tbody) return;
    if (excelSelection.table === table) clearExcelSelection();
    if (state.remote) {
      updateHeaderState(table);
      return;
    }
    if (table.dataset.tableGrouped === "1") {
      applyGroupedState(table, state, tbody);
      updateHeaderState(table);
      return;
    }
    let rows = [...state.rows];
    if (state.sort.index >= 0 && state.sort.direction) {
      const position = columnPosition(table, state.sort.index);
      rows.sort((a, b) => compareValues(a.cells[position], b.cells[position], state.sort.direction));
    }
    rows.forEach((row) => tbody.appendChild(row));
    rows.forEach((row) => {
      row.hidden = !rowPassesFilters(row, state.filters, table);
    });
    updateHeaderState(table);
  }

  function groupedRowSections(rows) {
    const sections = [];
    let section = { header: null, rows: [] };
    rows.forEach((row) => {
      if (row.hasAttribute("data-table-group-row")) {
        if (section.header || section.rows.length) sections.push(section);
        section = { header: row, rows: [] };
      } else {
        section.rows.push(row);
      }
    });
    if (section.header || section.rows.length) sections.push(section);
    return sections;
  }

  function applyGroupedState(table, state, tbody) {
    groupedRowSections(state.rows).forEach((section) => {
      const rows = [...section.rows];
      if (state.sort.index >= 0 && state.sort.direction) {
        const position = columnPosition(table, state.sort.index);
        rows.sort((a, b) => compareValues(a.cells[position], b.cells[position], state.sort.direction));
      }
      if (section.header) tbody.appendChild(section.header);
      rows.forEach((row) => tbody.appendChild(row));
      let visibleCount = 0;
      rows.forEach((row) => {
        row.hidden = !rowPassesFilters(row, state.filters, table);
        if (!row.hidden) visibleCount += 1;
      });
      if (section.header) section.header.hidden = visibleCount === 0;
    });
  }

  function rowPassesFilters(row, filters, table) {
    for (const [index, filter] of filters.entries()) {
      if (!filter.values.includes(textOf(row.cells[columnPosition(table, index)]))) return false;
    }
    return true;
  }

  function updateHeaderState(table) {
    const state = table.__tableToolsState;
    const headers = Array.from(table.tHead?.rows[table.tHead.rows.length - 1]?.cells || []);
    headers.forEach((th, position) => {
      const index = state.columnPositions ? Number(th.dataset.columnIndex) : position;
      th.classList.toggle("filtered", state.filters.has(index));
      th.classList.toggle("sorted", state.sort.index === index);
      const button = th.querySelector(".table-filter-btn");
      if (button) {
        button.textContent = state.sort.index === index ? (state.sort.direction === "asc" ? "↑" : "↓") : "▾";
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    enhanceTables(document);
    document.addEventListener("pointerdown", handleExcelPointerDown);
    document.addEventListener("keydown", handleExcelKeydown);
    document.addEventListener("copy", handleExcelCopy);
    const observer = new MutationObserver((mutations) => {
      mutations.forEach((mutation) => {
        mutation.addedNodes.forEach((node) => {
          if (node.nodeType !== 1) return;
          if (node.matches?.(TABLE_SELECTOR)) enhanceTable(node);
          enhanceTables(node);
        });
      });
    });
    observer.observe(document.body, { childList: true, subtree: true });
  });

  window.enhanceDataTables = enhanceTables;
  window.TableTools = { remoteParams, attachRemote, renderPager, nativeCopyActive, nativePointerActive,
    selectCell: setExcelSelection, clearSelection: clearExcelSelection, pasteCell: excelPasteCell,
    expandPaste: expandExcelPaste, bindRowReorder,
    restoreRowColumnOrder: row => row.closest("table")?.__tableToolsState?.restoreRowColumnOrder?.(row),
    refreshColumnDrag: table => table?.__tableToolsState?.refreshColumnDrag?.() };
})();
