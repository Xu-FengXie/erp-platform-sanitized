(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.LazyCategoryTree = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  function createState(roots = []) {
    return {
      roots: Array.isArray(roots) ? roots.slice() : [],
      childrenCache: new Map(),
      expanded: new Set(),
    };
  }

  function setRoots(state, roots = []) {
    state.roots = Array.isArray(roots) ? roots.slice() : [];
    state.childrenCache.clear();
    state.expanded.clear();
    return state;
  }

  function setChildren(state, prefix, children = []) {
    state.childrenCache.set(String(prefix || ""), Array.isArray(children) ? children.slice() : []);
    return state;
  }

  function hasLoadedChildren(state, prefix) {
    return state.childrenCache.has(String(prefix || ""));
  }

  function expand(state, prefix) {
    state.expanded.add(String(prefix || ""));
    return state;
  }

  function collapse(state, prefix) {
    state.expanded.delete(String(prefix || ""));
    return state;
  }

  function isExpanded(state, prefix) {
    return state.expanded.has(String(prefix || ""));
  }

  function visibleNodes(state) {
    const visible = [];
    const append = (nodes, depth) => {
      nodes.forEach((node) => {
        const prefix = String(node?.prefix || "");
        const expanded = isExpanded(state, prefix);
        visible.push({
          node,
          depth,
          expanded,
          childrenLoaded: hasLoadedChildren(state, prefix),
        });
        if (expanded) append(state.childrenCache.get(prefix) || [], depth + 1);
      });
    };
    append(state.roots, 0);
    return visible;
  }

  function nodeHasChildren(state, prefix) {
    const target = String(prefix || "");
    const item = visibleNodes(state).find(({ node }) => String(node?.prefix || "") === target);
    return Boolean(item?.node?.has_children);
  }

  return {
    createState,
    setRoots,
    setChildren,
    hasLoadedChildren,
    expand,
    collapse,
    isExpanded,
    visibleNodes,
    nodeHasChildren,
  };
});
