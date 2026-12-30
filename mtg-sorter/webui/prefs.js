// Your settings follow your account to every device (mtgscanner/prefs.py).
//
// The server puts your saved settings at the top of every page (window.SORTR_PREFS), and
// this script copies them into the browser before any page script reads them. After that,
// every setting a page saves in the browser is also sent to your account, so the next
// phone, tablet or computer you open SortR on looks and behaves the same.
// Money in the account's own currency (mtgscanner/region.py puts window.SORTR_PLACE on every
// page): sortrMoney(12.5) is "$12.50" in Canada and the US, "€12.50" or "12,50 €" in Europe,
// "£12.50" in the UK. sortrFromCad() turns a Canadian store price into that currency.
(function () {
  "use strict";
  const place = window.SORTR_PLACE || {};
  const cur = place.currency || "CAD";
  const dollars = cur === "CAD" || cur === "USD";
  let fmt = null, symbol = "$";
  if (!dollars) {
    try {
      fmt = new Intl.NumberFormat(undefined, { style: "currency", currency: cur, currencyDisplay: "narrowSymbol" });
      symbol = (fmt.formatToParts(0).find(p => p.type === "currency") || {}).value || cur;
    } catch (e) { fmt = null; symbol = cur + " "; }
  }
  window.sortrCurrency = cur;
  window.sortrSymbol = symbol;
  window.sortrMoney = v => {
    const n = Number(v || 0);
    if (fmt) return fmt.format(n);
    return (dollars ? "$" : symbol) + n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  window.sortrFromCad = v => v == null || isNaN(v) ? v : cur === "CAD" ? Number(v) : Math.round(Number(v) * (place.per_cad || 1) * 100) / 100;
  // "$" printed in a page (price boxes, filters) becomes this currency's sign.
  const signs = () => { if (!dollars) document.querySelectorAll(".cur-sym").forEach(el => { el.textContent = symbol; }); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", signs); else signs();
})();

// What this account can't use stays out of its way. The server says which permissions it
// lacks, and style.css leaves out anything marked for one of them: data-needs="machine"
// on the sorter's buttons, data-needs="scan" on the scanning ones, and so on.
(function () {
  "use strict";
  for (const p of (window.SORTR_PREFS || {}).lacks || []) document.documentElement.classList.add("lacks-" + p);
  // Logged in to an account: the pages needn't ask who is scanning.
  if ((window.SORTR_PREFS || {}).user) document.documentElement.classList.add("signed-in");
})();

(function () {
  "use strict";
  const boot = window.SORTR_PREFS;
  let ls;
  try { ls = window.localStorage; } catch (e) { return; }
  if (!boot || !ls || window.__sortrPrefs) return;
  window.__sortrPrefs = true;

  // Kept on this device only: which camera and its view, whose cards this device scans into,
  // the name typed on this scanner, the Play page's full-screen table, the Boosters page with
  // every pack open (fine on a computer, 20 screens long on a phone), the card database copy.
  const DEVICE_ONLY = /^(mtg-cam-|mtg-scanner-who$|mtg-scan-for$|mtg-life-table$|mtg-boosters-cards$|sortr-prefs-|sortr-kept-)/;
  const synced = k => typeof k === "string" && /^(mtg-|sortr-)/.test(k) && !DEVICE_ONLY.test(k);
  const USER_KEY = "sortr-prefs-user";

  const proto = Object.getPrototypeOf(ls);
  const rawSet = proto.setItem, rawRemove = proto.removeItem;
  const localKeys = () => { const out = []; for (let i = 0; i < ls.length; i++) { const k = ls.key(i); if (synced(k)) out.push(k); } return out; };

  // 1. Bring this device in line with the account.
  function apply(values) {
    let changed = false;
    try {
      for (const k of localKeys()) if (!(k in values)) { rawRemove.call(ls, k); changed = true; }
      for (const [k, v] of Object.entries(values)) if (synced(k) && ls.getItem(k) !== v) { rawSet.call(ls, k, v); changed = true; }
    } catch (e) { }
    return changed;
  }
  const pending = {};
  let lastUser = null;
  try { lastUser = ls.getItem(USER_KEY); } catch (e) { }
  if (boot.saved) {
    apply(boot.values || {});
  } else if (lastUser === null || lastUser === boot.user) {
    // The account never saved any: this device's settings become the account's.
    try { for (const k of localKeys()) pending[k] = ls.getItem(k); } catch (e) { }
  } else {
    apply({});   // someone else used this device last: start from the plain settings
  }
  try { rawSet.call(ls, USER_KEY, boot.user || ""); } catch (e) { }

  // 2. Send every change to the account (a moment later, so a burst of taps is one request).
  let timer = null;
  function send(beacon) {
    clearTimeout(timer); timer = null;
    const keys = Object.keys(pending);
    if (!keys.length) return;
    const set = {}; for (const k of keys) { set[k] = pending[k]; delete pending[k]; }
    const body = JSON.stringify({ set });
    if (beacon && navigator.sendBeacon && navigator.sendBeacon("/api/prefs", new Blob([body], { type: "application/json" }))) return;
    fetch("/api/prefs", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: body.length < 60000, credentials: "same-origin" })
      .then(r => { if (!r.ok && r.status >= 500) throw new Error(); })
      .catch(() => { for (const k of keys) if (!(k in pending)) pending[k] = set[k]; later(5000); });
  }
  function later(ms) { if (!timer) timer = setTimeout(() => send(false), ms || 600); }
  proto.setItem = function (k, v) {
    rawSet.call(this, k, v);
    if (this === ls && synced(k)) { pending[k] = String(v); later(); }
  };
  proto.removeItem = function (k) {
    rawRemove.call(this, k);
    if (this === ls && synced(k)) { pending[k] = null; later(); }
  };
  if (Object.keys(pending).length) later(50);
  addEventListener("pagehide", () => send(true));

  // 3. Back on a page left open: pick up what another device changed meanwhile.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { send(true); return; }
    if (Object.keys(pending).length) return;
    fetch("/api/prefs", { credentials: "same-origin" }).then(r => r.ok ? r.json() : null).then(d => {
      if (!d || !d.saved || d.user !== (boot.user || "") || Object.keys(pending).length) return;
      if (apply(d.values || {})) window.dispatchEvent(new CustomEvent("sortr-prefs", { detail: d.values }));
    }).catch(() => { });
  });
})();
