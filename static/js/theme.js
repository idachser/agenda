(() => {
  const button = document.getElementById("theme-toggle");
  if (!button) return;
  const root = document.documentElement;
  const modes = ["auto", "light", "dark"];
  const current = () => root.dataset.theme || "auto";
  const label = () => {
    const mode = current();
    button.textContent = `Theme: ${mode[0].toUpperCase()}${mode.slice(1)}`;
  };

  const apply = (mode) => {
    if (mode === "light" || mode === "dark") root.dataset.theme = mode;
    else delete root.dataset.theme;
  };

  button.addEventListener("click", () => {
    const next = modes[(modes.indexOf(current()) + 1) % modes.length];
    apply(next);
    try {
      if (next === "auto") localStorage.removeItem("theme");
      else localStorage.setItem("theme", next);
    } catch (e) {
      // Private mode can refuse storage; the choice then lasts until the page reloads.
    }
    label();
  });
  // Other open tabs follow a change made in this one.
  window.addEventListener("storage", (event) => {
    if (event.key !== "theme" && event.key !== null) return;
    apply(event.newValue);
    label();
  });
  label();
})();
