(function () {
  const storageKey = "material-platform-theme";

  function readTheme() {
    try {
      return localStorage.getItem(storageKey) === "dark" ? "dark" : "light";
    } catch (_error) {
      return "light";
    }
  }

  function updateButton(theme) {
    const button = document.getElementById("themeToggle");
    if (!button) return;
    const dark = theme === "dark";
    button.textContent = dark ? "浅色模式" : "深色模式";
    button.title = dark ? "切换为浅色模式" : "切换为深色模式";
    button.setAttribute("aria-pressed", String(dark));
  }

  function applyTheme(theme, persist) {
    const normalized = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = normalized;
    document.documentElement.style.colorScheme = normalized;
    updateButton(normalized);
    if (persist) {
      try {
        localStorage.setItem(storageKey, normalized);
      } catch (_error) {
        // Theme persistence is optional when storage is unavailable.
      }
    }
  }

  applyTheme(readTheme(), false);

  function mountToggle() {
    const topbar = document.querySelector(".topbar");
    if (!topbar || document.getElementById("themeToggle")) return;
    const button = document.createElement("button");
    button.id = "themeToggle";
    button.className = "theme-toggle";
    button.type = "button";
    button.setAttribute("aria-label", "切换深色或浅色模式");
    button.addEventListener("click", function () {
      applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
    });
    topbar.insertBefore(button, topbar.firstChild);
    updateButton(document.documentElement.dataset.theme || "light");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountToggle, { once: true });
  } else {
    mountToggle();
  }

  window.MaterialPlatformTheme = { apply: applyTheme };
})();
