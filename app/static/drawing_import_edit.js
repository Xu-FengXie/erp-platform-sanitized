(() => {
  "use strict";
  const body = document.getElementById("drawingImportRows");
  const dialog = document.getElementById("drawingImportDialog");
  const notice = document.getElementById("drawingImportResult");
  let token = "";
  let selected = [];

  function visibleRows() {
    return [...body.querySelectorAll("tr[data-import-row-id]")].filter((row) => !row.hidden);
  }

  function remember(rows) {
    token = state.importPreview?.token || "";
    selected = [...new Set(rows.map((row) => row.dataset.importRowId))];
    document.getElementById("drawingImportSelection").textContent = `已选 ${selected.length} 行`;
  }

  body.addEventListener("focusin", (event) => {
    const row = event.target.closest("tr[data-import-row-id]");
    if (row) remember([row]);
  });
  document.addEventListener("pointerup", (event) => {
    if (!dialog.open || !body.contains(event.target)) return;
    const rows = visibleRows().filter((row) => row.querySelector(".excel-cell-selected"));
    const clicked = event.target.closest("tr[data-import-row-id]");
    remember(rows.length ? rows : clicked ? [clicked] : []);
  });

  function decision(value, row) {
    const text = value.trim().replace(/^"|"$/g, "");
    if (!text) return null;
    if (["跳过", "重复", "重复跳过", "skip"].includes(text)) return "skip";
    if (!["新增", "升版", "新增/升版", "保留", "保留此文件", "导入", "随本批升版", "确认为升版", "keep", "upgrade", "new"].includes(text)
      && !/^按识别结果(?:（(?:新增|升版|跳过)）)?$/.test(text)) {
      throw new Error(`无法识别处理方式“${text}”，请填写新增、升版、按识别结果或跳过。`);
    }
    if (["新增", "new"].includes(text)) return "new";
    if (["升版", "upgrade", "随本批升版", "确认为升版"].includes(text)) return "upgrade";
    if (text.startsWith("按识别结果")) return "keep";
    return "keep";
  }

  function apply(changes) {
    // Validate the entire range before touching any selection.
    const updates = changes.map(([row, text]) => [row.querySelector("select[data-import-row]"), decision(text, row)])
      .filter(([, value]) => value !== null);
    for (const [select, value] of updates) select.value = value;
    notice.textContent = `已修改 ${updates.length} 行处理方式，最终按页面中的选择确认导入。`;
  }

  body.addEventListener("change", (event) => {
    if (event.target.matches("select[data-import-row]")) {
      notice.textContent = "处理方式已修改，确认时按最终选择导入。";
    }
  });

  document.getElementById("drawingImportApply").addEventListener("click", () => {
    if (state.importBusy || !state.importPreview) return;
    try {
      const rows = visibleRows().filter((row) => token === state.importPreview.token && selected.includes(row.dataset.importRowId));
      if (!rows.length) throw new Error("请先在表格中选中一行或拖动框选多行。");
      const action = document.getElementById("drawingImportBulkAction").value;
      const label = { keep: "按识别结果", new: "新增", upgrade: "升版", skip: "跳过" }[action];
      apply(rows.map((row) => [row, label]));
    } catch (error) { notice.textContent = error.message; }
  });

  document.addEventListener("paste", (event) => {
    if (!dialog.open || state.importBusy || !state.importPreview) return;
    const inTable = body.contains(event.target);
    if (!inTable && !(event.target === document.body && body.querySelector(".excel-cell-selected"))) return;
    const text = event.clipboardData?.getData("text/plain");
    if (!text) return;
    event.preventDefault();
    try {
      const lines = text.replace(/\r\n?/g, "\n").split("\n");
      while (lines.length && !lines.at(-1).trim()) lines.pop();
      const matrix = lines.map((line) => line.split("\t"));
      if (["处理", "处理方式"].includes((matrix[0]?.[4] ?? matrix[0]?.[0] ?? "").trim())) matrix.shift();
      const rows = visibleRows();
      const row = event.target.closest?.("tr[data-import-row-id]");
      const start = row ? rows.indexOf(row) : rows.findIndex((row) => token === state.importPreview.token && selected.includes(row.dataset.importRowId));
      if (start < 0) throw new Error("请先选中粘贴起始行。");
      const fullTable = matrix.some((values) => values.length >= 5);
      const changes = matrix.map((values, offset) => {
        if (values.every((value) => !value.trim())) return null;
        if (fullTable) {
          if (values.length < 5) throw new Error("清单列数不足，请复制完整清单或仅粘贴一列处理方式。");
          const matches = rows.filter((candidate) => {
            const item = state.importPreview.items.find((item) => item.row_id === candidate.dataset.importRowId);
            return item.filename === values[0].trim() && item.drawing_no === values[1].trim() && item.file_type.toLowerCase() === values[2].trim().toLowerCase();
          });
          if (matches.length !== 1) throw new Error(`文件“${values[0]}”未匹配到唯一行，请仅粘贴处理方式列。`);
          return [matches[0], values[4]];
        }
        if (values.length !== 1) throw new Error("请粘贴一列处理方式或本页面复制的完整清单。");
        if (!rows[start + offset]) throw new Error("粘贴范围超出当前可见行，未应用修改。");
        return [rows[start + offset], values[0]];
      }).filter(Boolean);
      if (new Set(changes.map(([row]) => row)).size !== changes.length) throw new Error("粘贴清单中同一文件出现多次，请核对后重试。");
      apply(changes);
    } catch (error) { notice.textContent = error.message; }
  });

  document.getElementById("drawingImportCopy").addEventListener("click", async () => {
    if (state.importBusy || !state.importPreview) return;
    const clean = (value) => String(value || "").replace(/[\t\r\n]+/g, " ");
    const text = [["文件", "图号", "格式", "版本", "处理方式", "识别结果"], ...visibleRows().map((row) => {
      const select = row.querySelector("select[data-import-row]");
      const item = state.importPreview.items.find((item) => item.row_id === row.dataset.importRowId);
      return [item.filename, item.drawing_no, item.file_type.toUpperCase(), item.revision, select.value ? select.selectedOptions[0]?.textContent : "", item.status];
    })].map((row) => row.map(clean).join("\t")).join("\r\n");
    try {
      if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
      await navigator.clipboard.writeText(text);
    } catch {
      const helper = document.createElement("textarea");
      helper.value = text;
      dialog.append(helper);
      helper.select();
      const copied = document.execCommand("copy");
      helper.remove();
      if (!copied) { notice.textContent = "复制未成功，请框选表格后按 Ctrl+C。"; return; }
    }
    notice.textContent = `已复制 ${visibleRows().length} 行清单。`;
  });
  dialog.addEventListener("close", () => {
    token = "";
    selected = [];
    document.getElementById("drawingImportSelection").textContent = "";
  });
})();
