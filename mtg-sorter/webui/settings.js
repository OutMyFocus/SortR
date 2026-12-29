// The Settings page: prices and card data, bringing in Commander Vault, scanning alerts and the PIN lock.
(() => {
  const { $, toast, api } = MTG;
  let saveT;

  // ---------- prices and card data (the weekly jobs) ----------
  let pollT;
  const when = iso => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); };
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function ago(iso) {
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (isNaN(s)) return iso;
    if (s < 90) return "a minute ago";
    if (s < 3600) return Math.round(s / 60) + " minutes ago";
    if (s < 36 * 3600) return Math.round(s / 3600) === 1 ? "an hour ago" : Math.round(s / 3600) + " hours ago";
    return Math.round(s / 86400) + " days ago";
  }
  async function loadVault() {
    clearTimeout(pollT);
    let st; try { st = await api("/api/vault"); } catch (e) { $("vPrices").textContent = e.message; return; }
    const p = st.prices, c = st.carddb;
    const watched = st.watch && st.watch.on && st.watch.priced;
    $("vPrices").textContent = !p.cards ? "Not checked yet"
      : watched ? `${p.cards.toLocaleString()} card names for decklists and your wishlist, ${p.checked ? "checked " + when(p.checked) : "from Commander Vault, " + p.date}. The ${p.printings.toLocaleString()} printings you own are watched all day (above).`
      : `${p.cards.toLocaleString()} cards and ${p.printings} exact printings, ${p.checked ? "checked " + when(p.checked) : "from Commander Vault, " + p.date}`;
    $("vCards").textContent = c.cards ? `${c.cards.toLocaleString()} cards, updated ${when(c.built)}` : "Not downloaded yet";
    $("vAuto").innerHTML = (st.auto || []).map(a => `<li class="${esc(a.state)}"><i class="dot"></i><span><b>${esc(a.label)}</b>
      <small>${esc(a.every)}${a.last ? " · last " + esc(ago(a.last)) : a.state === "late" ? " · not yet" : ""}${a.note ? " · " + esc(a.note) : ""}</small></span></li>`).join("");
    showWatch(st.watch);
    $("vJob").textContent = st.job ? st.message : st.error || (st.offline ? "The app was started with --offline, so it can't reach the stores or Scryfall." : "");
    $("vRunPrices").disabled = $("vRunCards").disabled = !!st.job || st.offline;
    if (st.job) pollT = setTimeout(loadVault, 3000);
  }
  // The price watcher: how fresh every store price is, and what the stores changed last.
  let watchAll = false, watchT = 0;
  const cad = n => "$" + Number(n).toFixed(2);
  function minutes(seconds) {
    const m = Math.max(1, Math.round(seconds / 60));
    if (m >= 55 && m <= 62) return "hour";      // (every card is read once an hour: the usual answer)
    return m < 90 ? `${m} minute${m === 1 ? "" : "s"}` : `${Math.round(m / 60)} hours`;
  }
  function showWatch(w) {
    const box = $("vWatch");
    clearTimeout(watchT);
    if (!w || w.state === "off" || (w.state === "starting" && !w.cards)) { box.hidden = true; return; }
    box.hidden = false;
    const on = w.state === "watching", late = on && w.oldest && w.now - w.oldest > 3 * w.every.all;
    $("vWatchDot").className = "dot" + (!on ? " off" : late || w.slow.length ? " late" : "");
    $("vWatchTitle").textContent = on ? `Watching the store prices of ${w.priced.toLocaleString()} cards, all day` : "Price watcher: standing by";
    const parts = [];
    if (!on) parts.push(w.note || "It starts a few minutes after the app does.");
    else {
      if (w.waiting) parts.push(`${w.waiting.toLocaleString()} cards are being looked up now`);
      else if (w.oldest) parts.push(`Every price was read at its store in the last ${minutes(w.now - w.oldest + 60)}`);
      parts.push(`${w.changes_today.toLocaleString()} price or stock change${w.changes_today === 1 ? "" : "s"} picked up today`);
      if (w.slow.length) parts.push(`asking ${w.slow.join(" and ")} less often for now, as the store asked`);
    }
    $("vWatchLine").textContent = parts.join(". ") + ".";
    const rows = (w.recent || []).slice(0, watchAll ? 40 : 6);
    $("vWatchChanges").innerHTML = rows.map(r => {
      const [name, set, number, foil] = r.key.split("|");
      const gone = r.now == null, up = !gone && r.now > r.was, same = !gone && r.now === r.was;
      const what = gone ? `${cad(r.was)} → no store lists it now`
        : same ? `${cad(r.now)} · ${r.in_stock ? "back in stock" : "sold out now"}`
        : `${cad(r.was)} → <b>${cad(r.now)}</b>`;
      const t = new Date(r.at * 1000);
      return `<li class="${gone ? "gone" : same ? "stock" : up ? "rose" : "fell"}"><i>${gone ? "×" : same ? "•" : up ? "▲" : "▼"}</i>
        <span><b>${esc(name)}</b> <small>${esc(set)} #${esc(number)}${foil === "1" ? " foil" : ""}</small></span>
        <span class="chg">${what}</span><small>${esc(r.store || "")} · ${esc(t.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }))}</small></li>`;
    }).join("");
    $("vWatchMore").hidden = (w.recent || []).length <= 6;
    $("vWatchMore").textContent = watchAll ? "Show fewer" : "Show more";
    watchT = setTimeout(() => { if (!document.hidden) loadVault(); }, 60000);   // the line stays true while the page is open
  }
  $("vWatchMore").onclick = () => { watchAll = !watchAll; loadVault(); };
  async function run(job) {
    try { await api("/api/vault/run", { job }); toast(job === "prices" ? "Checking prices. It takes a while, and you can leave this page" : "Updating the card database"); }
    catch (e) { toast(e.message); }
    loadVault();
  }
  $("vRunPrices").onclick = () => run("prices");
  $("vRunCards").onclick = () => run("carddb");
  let vaultData = null;
  $("vFile").onchange = async () => {
    vaultData = null; $("vImport").disabled = true; const f = $("vFile").files[0]; if (!f) return;
    try {
      vaultData = JSON.parse(await f.text());
      const n = (vaultData.collection || []).reduce((s, b) => s + (b.cards || []).reduce((t, c) => t + (c.q || 1), 0), 0);
      $("vImported").textContent = `${(vaultData.collection || []).length} sources (${n} cards), ${(vaultData.decks || []).length} decks, ready to import.`;
      $("vImport").disabled = false;
    } catch (e) { $("vImported").textContent = "That file isn't a Commander Vault export."; }
  };
  $("vImport").onclick = async () => {
    if (!vaultData) return;
    $("vImport").disabled = true; $("vImported").textContent = "Importing, and looking each card up on Scryfall. This takes a few seconds…";
    try {
      const { imported: d } = await api("/api/vault/import", vaultData);
      const parts = [d.sources && `${d.sources} sources (${d.cards} cards)`, d.decks && `${d.decks} decks`, d.wishlist && `${d.wishlist} wishlist cards`,
        d.trade && `${d.trade} trade binder cards`, d.games && `${d.games} games`, d.prices && `prices for ${d.prices} cards`].filter(Boolean);
      $("vImported").innerHTML = parts.length ? `Brought in ${parts.join(", ")}. Have a look at your <a href="/collection">Collection</a> and <a href="/decks">Decks</a>.` : "Nothing new: everything in that file is already here.";
      if (d.prices_note) {     // a member's import: the shared store prices were left out
        const note = document.createElement("span");
        note.textContent = ` ${d.prices_note}.`;
        $("vImported").append(note);
      }
      loadVault();
    } catch (e) { $("vImported").textContent = e.message; $("vImport").disabled = false; }
  };
  loadVault();

  async function loadAlerts() {
    const a = await api("/api/alerts");
    $("aBig").value = a.big_card ?? ""; $("aWish").checked = a.wishlist; $("aSound").checked = a.sound;
  }
  function saveAlerts() {
    clearTimeout(saveT);
    saveT = setTimeout(async () => {
      try {
        await api("/api/alerts", { big_card: $("aBig").value, wishlist: $("aWish").checked, sound: $("aSound").checked });
        $("aSaved").textContent = "Saved";
      } catch (e) { $("aSaved").textContent = e.message; }
    }, 400);
  }
  for (const id of ["aBig", "aWish", "aSound"]) $(id).addEventListener("input", saveAlerts);
  $("aTest").onclick = () => {
    if ($("aSound").checked) window.mtgChime?.("big");
    toast($("aBig").value ? `Valuable card! This is how a card over $${$("aBig").value} is announced` : "Set a price first");
  };

  async function loadPin() {
    const s = await api("/api/lock");
    $("pinState").innerHTML = s.enabled ? "<b>The PIN lock is on.</b>" : "The PIN lock is off: anyone who can reach the Pi can use the app.";
    $("pinSet").textContent = s.enabled ? "Change PIN" : "Set PIN";
    $("pinOn").hidden = !s.enabled;
  }
  $("pinSet").onclick = async () => {
    const a = $("pin1").value.trim(), b = $("pin2").value.trim();
    if (!/^\d{4,8}$/.test(a)) return toast("The PIN has to be 4 to 8 digits");
    if (a !== b) return toast("The two PINs don't match");
    try { await api("/api/lock/set", { pin: a }); $("pin1").value = $("pin2").value = ""; toast("PIN set. Other devices will be asked for it"); loadPin(); }
    catch (e) { toast(e.message); }
  };
  $("pinRemove").onclick = async () => {
    if (!confirm("Turn the PIN off? Anyone on your network will be able to use the app.")) return;
    try { await api("/api/lock/remove", {}); toast("PIN turned off"); loadPin(); } catch (e) { toast(e.message); }
  };
  $("pinLock").onclick = async () => { await api("/api/lock/now", {}); location.href = "/lock"; };

  // ---------- the webhook told when the sorter comes on or starts a run (the owner's) ----------
  function showHook(h) {
    $("hookPanel").hidden = false;
    $("hookUrl").value = h.url || "";
    $("hookHeaders").value = h.headers || "";
    $("hookToken").value = "";
    $("hookToken").placeholder = h.token_set ? "saved (type a new one to replace it)" : "not set";
    const l = h.last;
    $("hookState").textContent = !h.url ? "Off" : !l ? "On. Nothing sent yet since the server started."
      : l.ok ? `Last message sent ${when(new Date(l.at * 1000).toISOString())}.` : `Last try failed: ${l.error}.`;
  }
  api("/api/machine/run_hook").then(showHook).catch(() => {});   // not the owner, or an older server: stays hidden
  $("hookSave").onclick = async () => {
    try {
      showHook(await api("/api/machine/run_hook", { url: $("hookUrl").value, token: $("hookToken").value, headers: $("hookHeaders").value }));
      toast("Saved");
    } catch (e) { toast(e.message); }
  };
  $("hookTest").onclick = async () => {
    try { showHook(await api("/api/machine/run_hook/test", {})); } catch (e) { toast(e.message); }
  };

  loadAlerts().catch(e => toast(e.message));
  loadPin().catch(e => toast(e.message));
})();
