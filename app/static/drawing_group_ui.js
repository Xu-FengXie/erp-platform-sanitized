(function (global) {
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[char]);

  function path(groups, id) {
    const index = new Map(groups.map(group => [group.id, group]));
    const nodes = [];
    while (index.has(id) && nodes.length <= groups.length) {
      const group = index.get(id);
      nodes.unshift(group);
      id = group.parent_id;
    }
    return nodes;
  }

  function options(groups, firstLabel = "全部分类") {
    return `<option value="">${escape(firstLabel)}</option>` + groups.map(group =>
      `<option value="${escape(group.id)}">${escape(path(groups, group.id).map(node => node.name).join(" / "))}</option>`
    ).join("");
  }

  function updateOptions(select, groups, label) {
    const value = select.value;
    select.innerHTML = options(groups, label);
    select.value = groups.some(group => group.id === value) ? value : "";
  }

  function renderTree(rows, groups, collapsed, renderRow) {
    const branch = (id, label, count, content) => `<section class="drawing-tree-group"><button type="button" class="drawing-tree-toggle" data-group="${escape(id)}" aria-expanded="${!collapsed.has(id)}"><span title="${escape(label)}">${collapsed.has(id) ? "▸" : "▾"} ${escape(label)}</span><small>${count}</small></button><div ${collapsed.has(id) ? "hidden" : ""}>${content}</div></section>`;
    const render = group => {
      const items = rows.filter(row => row.group_ids?.includes(group.id));
      const children = groups.filter(child => child.parent_id === group.id).map(render).join("");
      const own = items.filter(row => row.group_id === group.id).map(renderRow).join("");
      return branch(group.id, group.name, items.length, children + own);
    };
    const unknown = rows.filter(row => !row.group_id);
    return groups.filter(group => !group.parent_id).map(render).join("")
      + (unknown.length ? branch("unclassified", "待归类", unknown.length, unknown.map(renderRow).join("")) : "");
  }

  function rememberGroups(state, groups) {
    state.knownGroups ||= new Set();
    for (const group of [...groups, { id: "unclassified" }]) {
      if (!state.knownGroups.has(group.id)) state.collapsed.add(group.id);
      state.knownGroups.add(group.id);
    }
  }

  global.DrawingGroups = { path, options, updateOptions, renderTree, rememberGroups };
})(window);
