// The Decks page: your saved decks on a shelf, and the open deck in tabs (its cards, the
// checks, upgrades, a test hand, and the list as text). Paste a decklist to see what you
// own, what's missing and what it costs.
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => v == null ? "–" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  const DRAFT_KEY = "mtg-deck-draft", VIEW_KEY = "mtg-deck-view";
  const VIEWS = ["pics", "list", "type"];
  let decks = [], currentId = null, result = null, show = "all", toastT, view = "pics", tab = "list";
  let stale = false, checkSeq = 0, checkT = null, builderOn = false, hasCommander = false, vaultReady = false, heroArt = "";
  try { const v = localStorage.getItem(VIEW_KEY); if (VIEWS.includes(v)) view = v; } catch (e) {}

  function toast(msg) {
    const t = $("toast"); $("toastText").textContent = msg;
    t.hidden = true; void t.offsetWidth; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 2400);
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const js = await r.json().catch(() => ({}));
    if (r.status === 401 && js.locked) { location.href = "/lock?next=" + encodeURIComponent(location.pathname); throw new Error("Locked"); }
    if (!r.ok) throw new Error(js.error || `Error ${r.status}`);
    return js;
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const t = document.createElement("textarea"); t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
    document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
    return Promise.resolve();
  }

  // ---------- what a decklist holds (vault.js reads it, once it has loaded) ----------
  const V = () => window.VAULT;
  // The art of a deck's leading card: its commander, or the first card of the list.
  const art = n => `https://api.scryfall.com/cards/named?exact=${encodeURIComponent(String(n).split(" // ")[0]).replace(/'/g, "%27")}&format=image&version=art`;
  const hasCards = () => $("deckText").value.split("\n").some(l => l.trim() && !/^(\/\/|#)/.test(l.trim()));
  function facts(text, proxied) {
    const v = V(), out = { lead: "", count: 0, pips: "", commander: false, format: "", own: null, need: 0 };
    if (!v) return out;
    const p = v.parseDeck(text);
    out.commander = !!p.commander;
    out.lead = p.commander || (p.list[0] && p.list[0][0]) || "";
    out.count = p.list.reduce((s, x) => s + x[1], 0) + v.cmds(p).length;
    if (v.S.cards && out.count) {
      let ci = v.cmdCI(p);
      if (!ci) { ci = new Set(); for (const [n] of p.list) { const c = v.lookup(n); if (c) for (const x of c.ci) ci.add(x); } }
      out.pips = v.pips([..."WUBRG"].filter(c => ci.has(c)).join(""));
      // A 60-card deck says the first format every card is legal in (Standard, Pioneer, Modern…).
      if (!p.commander && out.count >= 40) out.format = v.constructedChecks(p).legal[0] || "";
    }
    if (vaultReady && out.count) { const st = v.deckStats({ ...p, proxied: !!proxied }); out.own = st.own; out.need = st.need.length; }
    return out;
  }
  const kindOf = f => f.commander ? "Commander" : f.format;

  // ---------- the shelf of saved decks ----------
  function tile(d) {
    const f = facts(d.text, d.proxied), pct = f.own == null || !f.count ? null : Math.round(100 * f.own / f.count);
    const cards = `${f.count} card${f.count === 1 ? "" : "s"}`;
    const line = !f.count ? "No cards yet" : pct == null ? cards
      : pct >= 100 ? `All ${cards}${d.proxied ? ", with proxies" : ""}`
        : `${f.own} of ${cards} · ${f.need} to get`;
    return `<button class="deck-tile" data-id="${esc(d.id)}" aria-current="${d.id === currentId}" title="${esc(d.name)} · saved ${esc(d.updated)}"${f.lead ? ` style="--art: url('${esc(art(f.lead))}')"` : ""}>
      <span class="tile-art" aria-hidden="true"></span>
      <span class="tile-body">
        <span class="tile-top">${f.pips}${kindOf(f) ? `<span class="badge">${kindOf(f)}</span>` : ""}</span>
        <b>${esc(d.name)}</b>
        <span class="idea-meter${pct != null && pct >= 100 ? " full" : ""}" aria-hidden="true"><span style="width:${pct ?? 0}%"></span></span>
        <small>${esc(line)}</small>
      </span></button>`;
  }
  function renderDecks() {
    $("savedDecks").innerHTML = decks.length ? decks.slice().reverse().map(tile).join("")
      : '<p class="none">No decks yet. Paste a list below, or let SortR build one from your cards.</p>';
    $("deleteDeck").hidden = !currentId;
  }
  // True when the list in the box has changes that aren't saved (a saved deck that was
  // edited, or a new list typed or pasted in).
  function unsaved() {
    const d = decks.find(x => x.id === currentId), t = $("deckText").value;
    if (!d) return !!t.trim();
    const name = ($("deckName").value.trim() || "Untitled deck").slice(0, 80);   // as the Pi saves it
    return t !== d.text || name !== d.name;
  }
  const discardOk = () => !unsaved() || confirm("Discard your unsaved changes to this list?");
  const toDeck = () => $("deckOpen").scrollIntoView({ behavior: "smooth", block: "start" });
  $("savedDecks").onclick = e => {
    const b = e.target.closest(".deck-tile"); if (!b) return;
    const d = decks.find(x => x.id === b.dataset.id); if (!d) return;
    if (d.id !== currentId && !discardOk()) return;
    currentId = d.id; $("deckName").value = d.name; $("deckText").value = d.text;
    result = null; stale = true;
    renderDecks(); countLines();
    document.dispatchEvent(new CustomEvent("deck-opened"));
    setTab("cards"); toDeck();
  };
  // An empty page, ready for a new list.
  function clearDeck() {
    currentId = null; $("deckName").value = ""; $("deckText").value = ""; result = null; stale = false; clearTimeout(checkT); checkSeq++;
    renderDecks(); countLines(); renderResult();
    document.dispatchEvent(new CustomEvent("deck-opened"));
    setTab("list");
  }
  $("newDeck").onclick = () => {
    if (!discardOk()) return;
    clearDeck(); toDeck(); $("deckText").focus({ preventScroll: true });
  };
  // One save at a time, each sending the list as it is when its turn comes, so an older
  // save can never land after a newer one (the builder saves after every change).
  let saving = Promise.resolve();
  function queueSave(extra = {}) {
    const run = saving.then(() => api("/api/decks/save", { id: currentId, name: $("deckName").value, text: $("deckText").value, ...extra }));
    saving = run.catch(() => { });
    return run;
  }
  async function saveDeck() {
    if (!$("deckText").value.trim()) return toast("Paste a decklist first");
    try {
      const js = await queueSave();
      decks = js.decks; currentId = js.deck.id; $("deckName").value = js.deck.name; renderDecks(); countLines();
      toast(`Saved ${js.deck.name}`);
    } catch (e) { toast(e.message); }
  }
  $("saveDeck").onclick = saveDeck;
  $("heroSave").onclick = saveDeck;
  // The sorter pulls this deck's cards into the Bins page's wanted bin while it sorts.
  $("pullDeck").onclick = async () => {
    if (!$("deckText").value.trim()) return toast("Paste a decklist first");
    const name = $("deckName").value.trim() || "a pasted deck";
    try {
      const js = await api("/api/bins/wanted", { on: true, text: $("deckText").value, source: name });
      const w = js.rules.wanted;
      toast(`The sorter now pulls ${w.cards.length} card${w.cards.length === 1 ? "" : "s"} into bin ${w.bin} · Bins page to change it`);
    } catch (e) { toast(e.message); }
  };
  $("deleteDeck").onclick = async () => {
    const d = decks.find(x => x.id === currentId);
    if (!d || !confirm(`Delete the saved deck "${d.name}"? Your cards aren't touched.`)) return;
    try { decks = (await api("/api/decks/delete", { id: d.id })).decks; clearDeck(); toast(`Deleted ${d.name}`); }
    catch (e) { toast(e.message); }
  };

  // ---------- the open deck: its top, and the tabs ----------
  function renderHero() {
    const d = decks.find(x => x.id === currentId), f = facts($("deckText").value, d && d.proxied), kind = kindOf(f);
    const lead = f.lead ? art(f.lead) : "";
    if (lead !== heroArt) { heroArt = lead; $("deckHero").style.setProperty("--art", lead ? `url('${lead}')` : "none"); $("deckHero").classList.toggle("has-art", !!lead); }
    const bits = [];
    if (kind) bits.push(`<span class="badge">${kind}</span>`);
    if (f.pips) bits.push(`<span class="hero-pips">${f.pips}</span>`);
    if (f.count) bits.push(`<span>${f.count} card${f.count === 1 ? "" : "s"}</span>`);
    if (f.count) bits.push(`<span>${d ? (unsaved() ? "Changes not saved yet" : `Saved ${esc(d.updated)}`) : "Not saved yet"}</span>`);
    if (d && d.proxied) bits.push("<span>Complete with proxies</span>");
    $("deckMeta").innerHTML = bits.join("") || "<span>Paste a decklist below, or pick one of your decks.</span>";
    const dirty = hasCards() && unsaved();
    $("heroSave").hidden = !dirty; $("heroSave").textContent = d ? "Save changes" : "Save deck";
  }
  function allowed() {
    if (!hasCards()) return ["list"];
    return ["cards", ...(builderOn ? ["checks"] : []), ...(builderOn && hasCommander ? ["upgrades"] : []), ...(builderOn ? ["test"] : []), "list"];
  }
  // Show what fits this deck: the builder's tabs need 40 cards or a commander, upgrades a commander.
  function syncTabs() {
    const can = allowed();
    if (!can.includes(tab)) tab = can[0];
    $("deckTabs").hidden = can.length < 2;
    for (const b of $("deckTabs").children) { b.hidden = !can.includes(b.dataset.tab); b.setAttribute("aria-pressed", b.dataset.tab === tab); }
    for (const pane of document.querySelectorAll(".deck-pane")) pane.hidden = pane.dataset.pane !== tab;
    $("viewSeg").querySelector('[data-v="type"]').hidden = !builderOn;
    $("bShop").hidden = !builderOn;
    showView();
  }
  function setTab(t) {
    tab = t; syncTabs();
    if ((tab === "cards" || tab === "test") && (stale || !result)) checkDeck();   // the test hand shows the cards' pictures
  }
  // A tab picked from far down a long one starts at its top, right under the tabs, instead
  // of wherever the page was (which can be past the end of a shorter tab).
  $("deckTabs").onclick = e => {
    const b = e.target.closest("[data-tab]"); if (!b) return;
    setTab(b.dataset.tab);
    const bar = $("deckTabs"), pane = document.querySelector(`.deck-pane[data-pane="${tab}"]`); if (!pane) return;
    const top = pane.getBoundingClientRect().top + scrollY - (parseFloat(getComputedStyle(bar).top) || 0) - bar.offsetHeight - 12;
    if (scrollY > top) scrollTo(0, Math.max(0, top));
  };

  // ---------- the decklist ----------
  function countLines() {
    const n = $("deckText").value.split("\n").filter(l => l.trim() && !/^(\/\/|#)/.test(l.trim())).length;
    $("lineCount").textContent = n ? `${n} line${n === 1 ? "" : "s"}` : "";
    try { localStorage.setItem(DRAFT_KEY, JSON.stringify({ id: currentId, name: $("deckName").value, text: $("deckText").value })); } catch (e) {}
    renderHero(); syncTabs();
  }
  // Typing changes the list: what the last check said is out of date until the next one.
  $("deckText").oninput = () => { stale = true; $("heroStats").classList.add("stale"); countLines(); };
  $("deckName").oninput = countLines;
  $("deckText").onkeydown = e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("checkDeck").click(); } };

  async function checkDeck() {
    clearTimeout(checkT);
    if (!hasCards()) { result = null; stale = false; renderResult(); return; }
    const mine = ++checkSeq, btn = $("checkDeck"); btn.disabled = true; btn.firstChild.textContent = "Checking… ";
    try {
      const r = await api("/api/decks/check", { text: $("deckText").value });
      if (mine !== checkSeq) return;
      result = r; stale = false; renderResult();
      document.dispatchEvent(new CustomEvent("deck-checked"));
    } catch (e) { if (mine === checkSeq) toast(e.message); }
    finally { if (mine === checkSeq) { btn.disabled = false; btn.firstChild.textContent = "Check my collection "; } }
  }
  $("checkDeck").onclick = () => {
    if (!hasCards()) return toast("Paste a decklist first: one card per line, like 4 Lightning Bolt");
    stale = true; setTab("cards");
  };

  // Which of the three ways to see the cards is up: pictures, the list, or by type (the
  // builder's groups, where cards are added and removed).
  function showView() {
    const v = view === "type" && !builderOn ? "pics" : view;
    for (const b of $("viewSeg").children) b.setAttribute("aria-pressed", b.dataset.v === v);
    $("rPics").hidden = v !== "pics"; $("rTable").hidden = v !== "list"; $("bGroups").hidden = v !== "type";
    $("showSeg").hidden = v === "type"; $("deckAdd").hidden = v !== "type";   // cards are added and removed by type
    $("missActs").hidden = !(result && result.missing);
    return v;
  }
  function renderResult() {
    const r = result;
    $("heroStats").hidden = !r; $("heroStats").classList.toggle("stale", stale);
    $("rUnknown").hidden = !r || !r.unknown.length;
    if (!r) { $("rRows").innerHTML = ""; $("rPics").innerHTML = ""; showView(); return; }
    $("rPercent").textContent = r.percent + "%";
    $("rBar").style.width = r.percent + "%";
    $("rHave").textContent = `${r.have} of ${r.need}`;
    $("rHaveSub").textContent = r.proxies ? `${r.proxies} prox${r.proxies === 1 ? "y" : "ies"} among them` : r.missing ? "" : "You own every card!";
    $("rMissing").textContent = r.missing;
    $("rMissingSub").textContent = r.missing ? `${r.lines.filter(x => x.missing).length} different cards` : "";
    $("rCost").textContent = money(r.cost);
    $("rCostSub").textContent = r.unpriced ? `${r.unpriced} cards have no price` : r.missing ? "At today's prices" : "";
    $("rUnknown").textContent = r.unknown.length ? `Couldn't find ${r.unknown.length === 1 ? "this card" : "these cards"}: ${r.unknown.join(", ")}. Check the spelling.` : "";
    for (const b of $("showSeg").children) b.setAttribute("aria-pressed", b.dataset.v === show);
    const rows = r.lines.filter(x => show === "all" || (show === "missing" ? x.missing : x.have));
    const v = showView();
    if (v === "pics") return renderPics(rows);
    if (v !== "list") return;
    $("rRows").innerHTML = rows.length ? rows.map(x => {
      const cls = x.extra ? "" : !x.found ? "unknown" : x.missing ? "short" : "ok";
      const where = x.where.map(w => `<span class="pill bin-${w.bin}" title="${esc(w.sorted_into || "")}">${esc(w.set)} #${esc(w.number)}${w.foil ? " foil" : ""}${w.proxy ? " proxy" : ""} ×${w.qty}</span>`).join("");
      const img = x.image ? `<img class="thumb" src="${esc(x.image.replace("version=grid", "version=thumb"))}" alt="" loading="lazy">` : '<span class="thumb"></span>';
      return `<tr class="${cls}"><td class="card-cell">${img}<span><a class="nm cardlink" href="/cards?card=${encodeURIComponent(x.name)}">${esc(x.name)}</a><span class="sec">${esc(x.section)}${x.extra ? " · not counted" : x.basic ? " · basic land" : ""}</span></span></td>
        <td class="num">${x.need}</td><td class="num">${x.have}<span class="of">/${x.need}</span></td>
        <td class="hide-sm"><span class="where">${where || '<span class="sub">Not in your collection</span>'}</span></td>
        <td class="num hide-sm">${x.missing ? money(x.price) : ""}</td>
        <td class="num miss">${x.missing ? `${x.missing}${x.cost != null ? " · " + money(x.cost) : ""}` : ""}</td></tr>`;
    }).join("") : `<tr class="empty-row"><td colspan="6">${show === "missing" ? "Nothing missing" : "Nothing here"}</td></tr>`;
  }
  // Pictures: the deck as card pictures, a section at a time. Cards you're short of are
  // dimmed, with how many to get on the corner.
  function renderPics(rows) {
    if (!rows.length) { $("rPics").innerHTML = `<p class="none">${show === "missing" ? "Nothing missing" : "Nothing here"}</p>`; return; }
    const sections = [];
    for (const x of rows) { let g = sections.find(s => s.name === x.section); if (!g) sections.push(g = { name: x.section, items: [] }); g.items.push(x); }
    $("rPics").innerHTML = sections.map(g => `<section><h4>${esc(g.name)} <span class="sub">${g.items.reduce((n, x) => n + x.need, 0)}</span></h4><div class="pic-grid">${g.items.map(x => {
      const small = x.image ? x.image.replace("version=grid", "version=thumb") : "";
      const state = x.extra ? "extra" : !x.found ? "unknown" : x.missing ? "short" : "ok";
      const tag = x.extra ? "" : x.missing ? `<span class="pic-tag short">Need ${x.missing}${x.cost != null ? " · " + money(x.cost) : ""}</span>` : `<span class="pic-tag ok">✓ ${x.have}</span>`;
      return `<a class="pic ${state}" href="/cards?card=${encodeURIComponent(x.name)}" title="${esc(x.name)}: need ${x.need}, have ${x.have}">
        ${small ? `<img src="${esc(small)}" srcset="${esc(small)} 146w, ${esc(x.image)} 488w" sizes="(max-width: 600px) 30vw, 150px" alt="${esc(x.name)}" loading="lazy">` : `<span class="pic-blank">${esc(x.name)}</span>`}
        ${x.need > 1 ? `<span class="pic-qty">${x.need}×</span>` : ""}${tag}</a>`;
    }).join("")}</div></section>`).join("");
  }
  $("viewSeg").onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    view = b.dataset.v; try { localStorage.setItem(VIEW_KEY, view); } catch (err) {}
    renderResult();
  };
  $("showSeg").onclick = e => { const b = e.target.closest("button"); if (b && result) { show = b.dataset.v; renderResult(); } };

  function missingList() {
    const rows = (result?.lines || []).filter(x => x.missing && x.found && !x.extra);
    return rows.map(x => `${x.missing} ${x.name}`).join("\n") + (rows.length ? "\n" : "");
  }
  $("copyMissing").onclick = () => {
    const t = missingList(); if (!t) return toast("Nothing missing");
    copy(t).then(() => toast("Copied. Paste it into a shop's mass entry box"), () => toast("Couldn't copy"));
  };

  $("wishMissing").onclick = async () => {
    const cards = (result?.lines || []).filter(x => x.missing && x.found && !x.extra).map(x => ({ name: x.name }));
    if (!cards.length) return toast("Nothing missing");
    try { await api("/api/wishlist/add", { cards }); toast(`Added ${cards.length} cards to your wishlist`); }
    catch (e) { toast(e.message); }
  };

  // For the deck builder (builder.js): the saved deck being edited, and a quiet save.
  window.DECKS = {
    current: () => decks.find(x => x.id === currentId) || null,
    async save(extra = {}) {
      if (!currentId) return null;
      const js = await queueSave(extra);
      decks = js.decks; renderDecks(); renderHero(); return js.deck;
    },
    // The builder changed the list (a card added, removed or swapped): count and check again.
    changed() { stale = true; countLines(); clearTimeout(checkT); checkT = setTimeout(checkDeck, 350); },
    unsaved,
    // A new saved deck (from Build a deck), opened like one you picked.
    async create(name, text) {
      const js = await api("/api/decks/save", { name, text });
      decks = js.decks; currentId = js.deck.id; $("deckName").value = js.deck.name; $("deckText").value = js.deck.text;
      result = null; stale = true;
      renderDecks(); countLines();
      document.dispatchEvent(new CustomEvent("deck-opened"));
      setTab("cards");
      return js.deck;
    },
    // A card's picture, from the last check of this deck (for the test hand).
    picture(name) {
      const k = String(name).toLowerCase();
      const x = (result?.lines || []).find(l => [l.name, l.asked, l.name.split(" // ")[0]].some(n => String(n).toLowerCase() === k));
      return x ? x.image : "";
    },
    // The builder says whether its tools fit this list (40 cards or more, or a commander).
    builder(on, commander) { builderOn = !!on; hasCommander = !!commander; syncTabs(); },
    // Your cards, the prices or the card list arrived: the shelf and the top can say more.
    refresh() { vaultReady = true; renderDecks(); renderHero(); },
    toDeck,
  };

  async function start() {
    try { decks = (await api("/api/decks")).decks; } catch (e) { decks = []; }
    if (document.readyState === "loading") await new Promise(r => document.addEventListener("DOMContentLoaded", r, { once: true }));
    let open = false;
    try {
      const d = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null");
      if (d && d.text) { currentId = decks.some(x => x.id === d.id) ? d.id : null; $("deckName").value = d.name || ""; $("deckText").value = d.text; open = true; }
    } catch (e) {}
    renderDecks(); countLines();
    if (open) { stale = true; document.dispatchEvent(new CustomEvent("deck-opened")); }
    setTab(open && currentId ? "cards" : "list");
  }
  start();
})();
