(function () {
  "use strict";

  function attach(panel) {
    const layout = panel.parentElement;
    const key = panel.dataset.sidebarKey;
    if (!layout || !key || panel.closest(".sidebar-shell")) return;
    const label = panel.dataset.sidebarLabel || "侧栏";
    const shell = document.createElement("div");
    shell.className = "sidebar-shell";
    const toolbar = document.createElement("div");
    toolbar.className = "sidebar-toggle-bar";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sidebar-toggle-button";
    button.innerHTML = '<span class="sidebar-toggle-chevron" aria-hidden="true"></span>';
    if (!panel.id) panel.id = `sidebar-content-${key}`;
    button.setAttribute("aria-controls", panel.id);
    toolbar.append(button);
    layout.insertBefore(shell, panel);
    shell.append(toolbar, panel);

    const storageKey = `pmc-sidebar-collapsed:${key}`;
    let collapsed = false;
    try { collapsed = localStorage.getItem(storageKey) === "1"; } catch (_) {}
    function render() {
      layout.classList.toggle("sidebar-is-collapsed", collapsed);
      shell.classList.toggle("is-collapsed", collapsed);
      button.setAttribute("aria-expanded", String(!collapsed));
      button.setAttribute("aria-label", `${collapsed ? "展开" : "收起"}${label}`);
      button.title = button.getAttribute("aria-label");
    }
    button.addEventListener("click", () => {
      collapsed = !collapsed;
      render();
      try { localStorage.setItem(storageKey, collapsed ? "1" : "0"); } catch (_) {}
    });
    render();
  }

  document.querySelectorAll("[data-sidebar-key]").forEach(attach);
})();
