(function () {
  const $ = selector => document.querySelector(selector);
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);
  let draft, selected = "", busy = false;
  const current = () => draft.groups.find(group => group.id === selected);
  const message = text => { $("#groupEditorStatus").textContent = text; };

  function render() {
    $("#groupEditorList").innerHTML = draft.groups.map(group =>
      `<option value="${escape(group.id)}">${escape(DrawingGroups.path(draft.groups, group.id).map(node => node.name).join(" / "))}</option>`
    ).join("");
    $("#groupEditorList").value = selected;
    const group = current();
    $("#groupEditorFields").hidden = !group;
    if (!group) return;
    $("#groupName").value = group.name;
    const descendants = new Set(draft.groups.filter(node => DrawingGroups.path(draft.groups, node.id).some(parent => parent.id === selected)).map(node => node.id));
    $("#groupParent").innerHTML = DrawingGroups.options(draft.groups.filter(node => !descendants.has(node.id)), "顶级分类");
    $("#groupParent").value = group.parent_id;
    renderRules();
  }

  function renderRules() {
    const rows = current().rules.map((rule, index) => `<tr data-rule="${index}">
      <td><input data-rule-field="material_prefix" aria-label="物料代码前缀" value="${escape(rule.material_prefix)}" placeholder="1.DEMO.M"></td>
      <td><input data-rule-field="drawing_prefix" aria-label="图号前缀" value="${escape(rule.drawing_prefix)}" placeholder="DEMO-PKG-"></td>
      <td><input data-rule-field="keywords" aria-label="图号关键词" value="${escape(rule.keywords.join(", "))}" placeholder="MECH, SHEET"></td>
      <td><input data-rule-field="priority" aria-label="优先级" type="number" min="-1000" max="1000" value="${rule.priority}"></td>
      <td><input data-rule-field="enabled" aria-label="启用规则" type="checkbox" ${rule.enabled ? "checked" : ""}></td>
      <td><button type="button" class="icon-btn" data-delete-rule="${index}" title="删除规则" aria-label="删除规则">×</button></td>
      </tr>`).join("");
    $("#groupRuleTableContainer").innerHTML = `<table class="admin-table drawing-group-rules" data-table-column-key="drawing-group-rules" data-initial-column-widths="160,160,160,90,72,72" data-table-tools-disabled-columns="5"><thead><tr>
      <th title="同一条规则中的已填写条件需同时满足">物料代码前缀</th><th>图号前缀</th><th title="按图号分段匹配；多个关键词逗号分隔，任一命中即可">图号关键词</th><th title="数值越大优先级越高；相同时优先归入更深层分类">优先级</th><th>启用</th><th>操作</th>
      </tr></thead><tbody id="groupRuleRows">${rows}</tbody></table>`;
  }

  $("#manageDrawingGroupsBtn").addEventListener("click", async () => {
    try {
      draft = await api("/api/drawing-groups");
      selected = draft.groups[0]?.id || "";
      render(); message("");
      $("#drawingGroupEditor").showModal();
    } catch (error) { alert(error.message); }
  });
  $("#closeGroupEditor").addEventListener("click", () => { if (!busy) $("#drawingGroupEditor").close(); });
  $("#drawingGroupEditor").addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  $("#groupEditorList").addEventListener("change", event => { selected = event.target.value; render(); });
  $("#groupName").addEventListener("input", event => { current().name = event.target.value; });
  $("#groupName").addEventListener("change", render);
  $("#groupParent").addEventListener("change", event => { current().parent_id = event.target.value; render(); });
  $("#addDrawingGroup").addEventListener("click", () => {
    const id = `group-${crypto.randomUUID()}`;
    draft.groups.push({ id, name: "新分类", parent_id: selected, rules: [] });
    selected = id; render(); $("#groupName").focus(); $("#groupName").select();
  });
  $("#deleteDrawingGroup").addEventListener("click", () => {
    if (draft.groups.some(group => group.parent_id === selected)) { message("请先移动或删除下级分类"); return; }
    if (draft.groups.length === 1) { message("至少保留一个分类"); return; }
    draft.groups = draft.groups.filter(group => group.id !== selected);
    selected = draft.groups[0]?.id || ""; render(); message("");
  });
  $("#addDrawingGroupRule").addEventListener("click", () => {
    current().rules.push({ material_prefix: "", drawing_prefix: "", keywords: [], priority: 10, enabled: true }); renderRules();
  });
  $("#groupRuleTableContainer").addEventListener("input", event => {
    const field = event.target.dataset.ruleField;
    if (!field) return;
    const rule = current().rules[Number(event.target.closest("[data-rule]").dataset.rule)];
    rule[field] = field === "keywords" ? event.target.value.split(/[,，、;；]+/).map(word => word.trim()).filter(Boolean)
      : field === "priority" ? Number(event.target.value) : field === "enabled" ? event.target.checked : event.target.value.trim();
  });
  $("#groupRuleTableContainer").addEventListener("click", event => {
    const button = event.target.closest("[data-delete-rule]");
    if (button) { current().rules.splice(Number(button.dataset.deleteRule), 1); renderRules(); }
  });
  $("#saveDrawingGroups").addEventListener("click", async () => {
    if (busy) return;
    busy = true; $("#saveDrawingGroups").disabled = true;
    $("#groupEditorBody").disabled = true;
    try {
      await api("/api/drawing-groups", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft) });
      $("#drawingGroupEditor").close();
      await loadDrawings();
    } catch (error) { message(error.message); }
    finally { busy = false; $("#saveDrawingGroups").disabled = false; $("#groupEditorBody").disabled = false; }
  });

  let targets = [];
  $("#assignDrawingGroupBtn").addEventListener("click", () => {
    targets = state.checked.size ? [...state.checked] : state.selected ? [state.selected] : [];
    if (!targets.length) { alert("请先选择图纸"); return; }
    $("#assignDrawingGroupCount").textContent = `已选择 ${targets.length} 份图纸`;
    $("#assignDrawingGroupSelect").innerHTML = DrawingGroups.options(state.groups, "自动按规则归类");
    $("#assignDrawingGroupSelect").value = targets.length === 1 ? currentRow()?.group_override || "" : "";
    $("#assignDrawingGroupStatus").textContent = "";
    $("#drawingGroupAssignDialog").showModal();
  });
  $("#closeDrawingGroupAssign").addEventListener("click", () => $("#drawingGroupAssignDialog").close());
  $("#confirmDrawingGroupAssign").addEventListener("click", async event => {
    event.target.disabled = true;
    try {
      await api("/api/drawing-groups/assign", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ drawing_nos: targets, group_id: $("#assignDrawingGroupSelect").value }) });
      $("#drawingGroupAssignDialog").close();
      await loadDrawings();
    } catch (error) { $("#assignDrawingGroupStatus").textContent = error.message; }
    finally { event.target.disabled = false; }
  });
})();
