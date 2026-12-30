// Small helpers shared by the newer pages (History, Wishlist, Settings, lock screen).
window.MTG = (() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => v == null ? "No price" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v).toFixed(2);
  let toastT;
  // What the toasts say, read out by screen readers (never shown). It is in the page from
  // the start: a live region added at the same time as its words is often not read.
  let live = $("toastLive");
  if (!live && document.body) {
    live = document.createElement("div");
    live.id = "toastLive"; live.className = "sr-only";
    live.setAttribute("role", "status"); live.setAttribute("aria-live", "polite");
    document.body.appendChild(live);
  }
  function toast(msg) {
    const t = $("toast"); if (!t) return;
    $("toastText").textContent = msg;
    t.hidden = true; void t.offsetWidth; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 2600);
    if (live) { live.textContent = ""; requestAnimationFrame(() => { live.textContent = msg; }); }
  }
  // A locked app answers 401: go to the PIN screen, then come back here.
  function toLock() { location.href = "/lock?next=" + encodeURIComponent(location.pathname + location.search); }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .catch(e => { throw new Error(navigator.onLine === false ? "No signal: this needs the internet" : "SortR can't be reached just now"); });
    const js = await r.json().catch(() => ({}));
    if (r.status === 401 && js.locked) { toLock(); throw new Error("Locked"); }
    if (!r.ok) throw new Error(js.error || `Error ${r.status}`);
    return js;
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const t = document.createElement("textarea"); t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
    document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
    return Promise.resolve();
  }
  async function download(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error("Download failed");
    const name = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "cards.csv";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob()); a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    return name;
  }
  return { $, esc, money, toast, api, copy, download, toLock };
})();
