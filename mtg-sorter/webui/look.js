// Applies the look picked in the scanner's Customize panel (theme, accent, bin colors,
// font, corners, spacing) to the other pages. Saved by app.js, and it follows your account
// to every device (prefs.js).
(() => {
  const FONTS = {
    sans: '"Inter Var", "Inter", "Segoe UI Variable Text", "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, "Helvetica Neue", Arial, sans-serif',
    rounded: 'ui-rounded, "SF Pro Rounded", "Nunito", "Quicksand", "Varela Round", "Segoe UI Variable Text", "Segoe UI", sans-serif',
    serif: '"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, "Times New Roman", serif',
    mono: 'ui-monospace, "Cascadia Code", "SF Mono", Menlo, Consolas, monospace',
  };
  function onColor(hex) {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
    const L = .2126 * r + .7152 * g + .0722 * b;   // whichever ink reads better on it (WCAG contrast)
    return 1.05 / (L + .05) >= (L + .05) / (.0069 + .05) ? "#ffffff" : "#121417";
  }
  function applyLook() {
  let look = {};
  try { look = JSON.parse(localStorage.getItem("mtg-scanner-look") || "{}") || {}; } catch (e) {}
  // SortR (look version 2) has a new default accent and corners. A look saved before that with
  // the old defaults (Ember orange, 16 px) gets the new ones; colors picked on purpose stay.
  if (!look.v) {
    if ((look.accent || "").toLowerCase() === "#e8772e") delete look.accent;
    if (look.radius === 16) delete look.radius;
    look.v = 2;
    try { localStorage.setItem("mtg-scanner-look", JSON.stringify(look)); } catch (e) {}
  }
  const root = document.documentElement, css = root.style;
  if (look.theme) root.dataset.theme = look.theme;
  if (look.density) root.dataset.density = look.density;
  if (/^#[0-9a-f]{6}$/i.test(look.accent || "")) { css.setProperty("--accent", look.accent); css.setProperty("--on-accent", onColor(look.accent)); }
  (look.bins || []).forEach((c, i) => { if (/^#[0-9a-f]{6}$/i.test(c)) { css.setProperty(`--bin${i}`, c); css.setProperty(`--on-bin${i}`, onColor(c)); } });
  if (FONTS[look.font]) css.setProperty("--font", FONTS[look.font]);
  if (look.radius != null) css.setProperty("--radius", look.radius + "px");
  if (look.size) css.fontSize = look.size + "px";
  for (const k of ["glow", "motion", "keys"]) root.classList.toggle("no-" + k, look[k] === false);
  }
  applyLook();
  // Changed on another device while this page sat open (prefs.js): show it straight away.
  addEventListener("sortr-prefs", e => { if (e.detail && "mtg-scanner-look" in e.detail) applyLook(); });
})();
