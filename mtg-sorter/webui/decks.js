// The Decks page: your saved decks on a shelf, and the open deck in tabs (its cards, the
// tokens they make, the checks, upgrades, a practice table, and the list as text). Paste a decklist to see what you
// own, what's missing and what it costs. A saved deck keeps its earlier versions, and can
// be shown to someone without an account through a link.
(() => {
  const $ = id => document.getElementById(id);
  window.SortRRoom?.($("savedDecks"));
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => v == null ? "–" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  // (The owner in a member's account, manage.js, has a separate draft for it.)
  const MANAGED = window.SortRManage?.who?.username;
  const DRAFT_KEY = MANAGED ? "managed-deck-draft:" + MANAGED : "mtg-deck-draft", VIEW_KEY = "mtg-deck-view";
  const VIEWS = ["pics", "list", "type"];
  let decks = [], currentId = null, result = null, show = "all", toastT, view = "pics", tab = "list";
  let stale = false, checkSeq = 0, checkT = null, builderOn = false, commanderDeck = false, vaultReady = false, heroArt = "";
  let site = "", metaHtml = null, openedBy = null;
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
    out.lead = p.commander || (p.list[0] && p.list[0][0]) || "";
    out.count = p.list.reduce((s, x) => s + x[1], 0) + v.cmds(p).length;
    // Around 100 cards is a Commander deck too when its list doesn't say who leads it (as builder.js counts it).
    out.commander = !!p.commander || p.list.reduce((s, x) => s + x[1], 0) >= 90;
    if (v.S.cards && out.count) {
      let ci = v.cmdCI(p);
      if (!ci) { ci = new Set(); for (const [n] of p.list) { const c = v.lookup(n); if (c) for (const x of c.ci) ci.add(x); } }
      out.pips = v.pips([..."WUBRG"].filter(c => ci.has(c)).join(""));
      // A 60-card deck says the first format every card is legal in (Standard, Pioneer, Modern…).
      if (!out.commander && out.count >= 40) out.format = v.constructedChecks(p).legal[0] || "";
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
    return `<button class="deck-tile" data-id="${esc(d.id)}" aria-current="${d.id === currentId}" title="${esc(d.name)} · saved ${esc(d.updated)}${d.share ? " · shared by link" : ""}"${f.lead ? ` style="--art: url('${esc(art(f.lead))}')"` : ""}>
      <span class="tile-art" aria-hidden="true"></span>
      <span class="tile-body">
        <span class="tile-top">${f.pips}${d.share ? '<svg class="tile-shared" aria-label="Shared by link"><use href="#i-share" /></svg>' : ""}${kindOf(f) ? `<span class="badge">${kindOf(f)}</span>` : ""}</span>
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
    wantNew = true; clearDeck(); toDeck(); $("deckText").focus({ preventScroll: true });
  };
  // One save at a time, each sending the list as it is when its turn comes, so an older
  // save can never land after a newer one (the builder saves after every change).
  let saving = Promise.resolve();
  function inTurn(job) {
    const run = saving.then(job);
    saving = run.catch(() => { });
    return run;
  }
  const queueSave = (extra = {}) => inTurn(() => api("/api/decks/save", { id: currentId, name: $("deckName").value, text: $("deckText").value, ...extra }));
  // What the server answers after any change: every saved deck (each says how many earlier
  // versions it has), and the address people reach this site at, for share links.
  function took(js) { decks = js.decks; if (js.site) site = js.site; return js; }
  async function saveDeck() {
    if (!$("deckText").value.trim()) return toast("Paste a decklist first");
    try {
      const js = await queueSave();
      took(js); currentId = js.deck.id; $("deckName").value = js.deck.name; renderDecks(); countLines();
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
    try { took(await api("/api/decks/delete", { id: d.id })); wantNew = false; clearDeck(); toast(`Deleted ${d.name}`); }
    catch (e) { toast(e.message); }
  };

  // ---------- the open deck: its top, and the tabs ----------
  // With decks on the shelf and none open, the page is the shelf: the empty box to paste a
  // list into waits for New deck. The very first deck starts with the box in view.
  let wantNew = false;
  const showOpen = () => { $("deckOpen").hidden = !(currentId || wantNew || !decks.length || $("deckText").value.trim()); };
  function renderHero() {
    showOpen();
    const d = decks.find(x => x.id === currentId), f = facts($("deckText").value, d && d.proxied), kind = kindOf(f);
    const lead = f.lead ? art(f.lead) : "";
    if (lead !== heroArt) { heroArt = lead; $("deckHero").style.setProperty("--art", lead ? `url('${lead}')` : "none"); $("deckHero").classList.toggle("has-art", !!lead); }
    const bits = [];
    if (kind) bits.push(`<span class="badge">${kind}</span>`);
    if (f.pips) bits.push(`<span class="hero-pips">${f.pips}</span>`);
    if (f.count) bits.push(`<span>${f.count} card${f.count === 1 ? "" : "s"}</span>`);
    if (f.count) bits.push(`<span>${d ? (unsaved() ? "Changes not saved yet" : `Saved ${esc(d.updated)}`) : "Not saved yet"}</span>`);
    if (d && d.proxied) bits.push("<span>Complete with proxies</span>");
    if (d && d.versions) bits.push(`<button class="meta-btn" id="verOpen" aria-haspopup="dialog" title="See what changed, and bring an earlier list back"><svg><use href="#i-back" /></svg>${d.versions} earlier version${d.versions === 1 ? "" : "s"}</button>`);
    if (d && d.share) bits.push('<button class="meta-btn shared" id="sharedOpen" aria-haspopup="dialog" title="Anyone with the link can see this deck"><svg><use href="#i-share" /></svg>Shared by link</button>');
    const html = bits.join("") || "<span>Paste a decklist below, or pick one of your decks.</span>";
    if (html !== metaHtml) $("deckMeta").innerHTML = metaHtml = html;    // (left alone when nothing changed, so a button in it keeps the focus)
    const dirty = hasCards() && unsaved();
    $("heroSave").hidden = !dirty; $("heroSave").textContent = d ? "Save changes" : "Save deck";
    $("shareDeck").hidden = !d;
  }
  function allowed() {
    if (!hasCards()) return ["list"];
    return ["cards", "tokens", ...(builderOn ? ["checks"] : []), ...(builderOn && commanderDeck ? ["upgrades"] : []), ...(builderOn ? ["test"] : []), "list"];
  }
  // Show what fits this deck: the builder's tabs need 40 cards or a commander, upgrades a Commander deck (upgrades.js asks which card leads it when the list doesn't say).
  function syncTabs() {
    const can = allowed();
    if (!can.includes(tab)) tab = can[0];
    $("deckTabs").hidden = can.length < 2;
    for (const b of $("deckTabs").children) { b.hidden = !can.includes(b.dataset.tab); b.setAttribute("aria-pressed", b.dataset.tab === tab); }
    for (const pane of document.querySelectorAll(".deck-pane")) pane.hidden = pane.dataset.pane !== tab;
    $("viewSeg").querySelector('[data-v="type"]').hidden = !builderOn;
    $("bShop").hidden = !builderOn; $("deckAdd").hidden = tab !== "cards" && tab !== "list";
    showView();
  }
  function setTab(t) {
    tab = t; syncTabs();
    if ((tab === "cards" || tab === "test") && (stale || !result)) checkDeck();   // practice shows the cards' pictures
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
  // builder's groups, where cards are removed).
  function showView() {
    const v = view === "type" && !builderOn ? "pics" : view;
    for (const b of $("viewSeg").children) b.setAttribute("aria-pressed", b.dataset.v === v);
    $("rPics").hidden = v !== "pics"; $("rTable").hidden = v !== "list"; $("bGroups").hidden = v !== "type";
    $("showSeg").hidden = v === "type";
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
      const where = x.where.map(w => `<span class="pill bin-${w.bin}" title="${esc(w.sorted_into || "")}">${esc(w.set)} #${esc(w.number)}${w.foil ? " foil" : ""}${w.proxy ? " proxy" : ""} ×${w.qty}${w.place ? ` · in ${esc(w.place)}` : ""}</span>`).join("");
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

  // ---------- two small dialogs: earlier versions, and the share link ----------
  const current = () => decks.find(x => x.id === currentId) || null;
  const dialogs = [$("versions"), $("share")];
  function openDialog(el) {
    openedBy = document.activeElement;
    el.hidden = false; document.body.classList.add("modal-open");
    el.querySelector("[data-close]").focus({ preventScroll: true });
  }
  function closeDialog(el) {
    el.hidden = true; document.body.classList.remove("modal-open");
    // Back to the button that opened it (drawn again by then, if the deck's top changed).
    const back = openedBy && (openedBy.isConnected ? openedBy : openedBy.id && document.getElementById(openedBy.id));
    if (back && !back.hidden) back.focus({ preventScroll: true });
    openedBy = null;
  }
  for (const el of dialogs) el.addEventListener("click", e => { if (e.target === el || e.target.closest("[data-close]")) closeDialog(el); });
  document.addEventListener("keydown", e => {
    const el = dialogs.find(x => !x.hidden); if (!el) return;
    if (e.key === "Escape") return closeDialog(el);
    if (e.key !== "Tab") return;     // Tab stays inside the open dialog
    const stops = [...el.querySelectorAll("button, input, a[href]")].filter(x => !x.disabled && x.offsetParent);
    const first = stops[0], last = stops[stops.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  $("deckMeta").onclick = e => {
    if (e.target.closest("#verOpen")) openVersions();
    else if (e.target.closest("#sharedOpen")) openShare();
  };

  // Earlier versions: each list the deck had before a change, newest first, with what
  // bringing it back would do to the deck as it is now.
  const cardsWord = n => `${n} card${n === 1 ? "" : "s"}`;
  function when(at) {
    const d = new Date(at * 1000), year = d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" };
    return d.toLocaleString(undefined, { month: "short", day: "numeric", ...year, hour: "numeric", minute: "2-digit" });
  }
  function diffLine(kind, list) {
    if (!list.length) return "";
    const all = list.map(c => `${c.qty > 1 ? c.qty + " " : ""}${c.name}${c.in ? ` (${c.in})` : ""}`), SHOW = 6;
    const names = all.length <= SHOW + 1 ? esc(all.join(", "))
      : `<span data-all="${esc(all.join(", "))}">${esc(all.slice(0, SHOW).join(", "))}</span> <button class="link-btn" data-more>and ${all.length - SHOW} more</button>`;
    return `<p class="ver-diff ${kind}"><b>${kind === "add" ? "+" : "−"}${list.reduce((n, c) => n + c.qty, 0)}</b><span>${names}</span></p>`;
  }
  function drawVersions(h) {
    $("verIntro").textContent = `Each time this deck's cards change, the list from before is kept here (changes within ${h.fold_minutes} minutes of each other count as one, and the last ${h.kept} are kept). Bring one back any time: the list it replaces is kept too.`;
    const rows = h.versions.map(v => `<div class="ver">
        <div class="ver-top"><span class="ver-when"><b>${esc(when(v.at))}</b><span class="sub">${cardsWord(v.cards)}</span></span>
          ${v.add.length || v.cut.length ? `<button class="btn ghost small-btn" data-back="${v.at}" data-needs="edit"><svg><use href="#i-back" /></svg>Bring back</button>` : ""}</div>
        ${diffLine("add", v.add)}${diffLine("cut", v.cut) || (v.add.length ? "" : '<p class="sub">The same cards as the deck now.</p>')}
      </div>`);
    $("verList").innerHTML = `<div class="ver now"><div class="ver-top"><span class="ver-when"><b>Now</b><span class="sub">${cardsWord(h.cards)} · since ${esc(when(h.since))}</span></span></div></div>`
      + (rows.length ? `<p class="ver-key"><b class="add">+</b> comes back and <b class="cut">−</b> goes, if you bring that version back.</p>` + rows.join("")
        : '<p class="sub">No earlier versions yet. The first one shows up when this deck\'s cards change.</p>');
  }
  async function openVersions() {
    const d = current(); if (!d) return;
    $("verTitle").textContent = `Earlier versions of ${d.name}`;
    $("verIntro").textContent = ""; $("verList").innerHTML = '<p class="sub">Loading…</p>';
    openDialog($("versions"));
    try { drawVersions(await inTurn(() => api("/api/decks/history?id=" + encodeURIComponent(d.id)))); }
    catch (e) { $("verList").innerHTML = `<p class="sub">${esc(e.message)}</p>`; }
  }
  $("verList").onclick = async e => {
    const more = e.target.closest("[data-more]");
    if (more) { const names = more.previousElementSibling; names.textContent = names.dataset.all; more.remove(); return; }
    const b = e.target.closest("[data-back]"), d = current(); if (!b || !d) return;
    if (unsaved() && !confirm("Bring that version back? The changes you haven't saved yet will be lost.")) return;
    const at = Number(b.dataset.back);
    b.disabled = true;
    try {
      const js = took(await inTurn(() => api("/api/decks/restore", { id: d.id, at })));
      $("deckName").value = js.deck.name; $("deckText").value = js.deck.text; result = null; stale = true;
      renderDecks(); countLines();
      document.dispatchEvent(new CustomEvent("deck-opened"));
      setTab(tab);
      closeDialog($("versions"));
      toast(`Brought back the list from ${when(at)}. The one it replaced is kept`);
    } catch (err) { b.disabled = false; toast(err.message); }
  };

  // The share link: off until it's switched on here, for this one deck.
  const shareUrl = d => `${site || location.origin}/shared/${d.share}`;
  function drawShare() {
    const d = current(); if (!d) return;
    $("shareTitle").textContent = `Share ${d.name}`;
    $("shareOn").checked = !!d.share;
    $("shareRow").hidden = !d.share;
    $("shareLink").value = d.share ? shareUrl(d) : "";
    $("shareSee").href = d.share ? `/shared/${d.share}` : "#";
    $("shareSend").hidden = !(d.share && navigator.share);
  }
  function openShare() { if (!current()) return; drawShare(); openDialog($("share")); }
  $("shareDeck").onclick = openShare;
  $("shareOn").onchange = async () => {
    const d = current(), on = $("shareOn").checked; if (!d) return;
    if (!on && !confirm("Turn this link off? It stops working for everyone who has it, and turning sharing on again makes a new link.")) { $("shareOn").checked = true; return; }
    $("shareOn").disabled = true;
    try {
      took(await inTurn(() => api("/api/decks/share", { id: d.id, on })));
      renderDecks(); renderHero(); drawShare();    // the switch and the link's row say it: no toast over them
    } catch (e) { $("shareOn").checked = !on; toast(e.message); }
    finally { $("shareOn").disabled = false; }
  };
  $("shareLink").onfocus = () => $("shareLink").select();
  $("shareCopy").onclick = () => copy($("shareLink").value).then(() => toast("Link copied"), () => toast("Couldn't copy. Press and hold the link to copy it"));
  $("shareSend").onclick = () => { const d = current(); if (d && d.share) navigator.share({ title: d.name, url: shareUrl(d) }).catch(() => { }); };

  // For the deck builder (builder.js): the saved deck being edited, and a quiet save.
  window.DECKS = {
    current,
    async save(extra = {}) {
      if (!currentId) return null;
      const js = await queueSave(extra);
      took(js); renderDecks(); renderHero(); return js.deck;
    },
    // The builder changed the list (a card added, removed or swapped): count and check again.
    changed() { stale = true; countLines(); clearTimeout(checkT); checkT = setTimeout(checkDeck, 350); },
    unsaved,
    // A new saved deck (from Build a deck), opened like one you picked.
    async create(name, text) {
      const js = await api("/api/decks/save", { name, text });
      took(js); currentId = js.deck.id; $("deckName").value = js.deck.name; $("deckText").value = js.deck.text;
      result = null; stale = true;
      renderDecks(); countLines();
      document.dispatchEvent(new CustomEvent("deck-opened"));
      setTab("cards");
      return js.deck;
    },
    // A card's picture, from the last check of this deck (for practice).
    picture(name) {
      const k = String(name).toLowerCase();
      const x = (result?.lines || []).find(l => [l.name, l.asked, l.name.split(" // ")[0]].some(n => String(n).toLowerCase() === k));
      return x ? x.image : "";
    },
    // The builder says whether its tools fit this list (40 cards or more, or a commander).
    builder(on, commander) { builderOn = !!on; commanderDeck = !!commander; syncTabs(); },
    // Your cards, the prices or the card list arrived: the shelf and the top can say more.
    refresh() { vaultReady = true; renderDecks(); renderHero(); },
    toDeck, discardOk,
    // The shelf again, after a deck was saved somewhere else (getdeck.js), with that one open.
    async open(id) {
      took(await api("/api/decks"));
      const d = decks.find(x => x.id === id); if (!d) return renderDecks();
      currentId = d.id; $("deckName").value = d.name; $("deckText").value = d.text; result = null; stale = true;
      renderDecks(); countLines(); document.dispatchEvent(new CustomEvent("deck-opened")); setTab("cards"); toDeck();
    },
    // A list from somewhere else, in the box to look at: nothing is saved yet.
    look(name, text) {
      currentId = null; $("deckName").value = name; $("deckText").value = text; result = null; stale = true;
      renderDecks(); countLines(); document.dispatchEvent(new CustomEvent("deck-opened")); setTab("cards"); toDeck();
    },
  };

  async function start() {
    try { took(await api("/api/decks")); } catch (e) { decks = []; }
    if (document.readyState === "loading") await new Promise(r => document.addEventListener("DOMContentLoaded", r, { once: true }));
    let open = false;
    try {
      const d = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null");
      if (d && d.text) { currentId = decks.some(x => x.id === d.id) ? d.id : null; $("deckName").value = d.name || ""; $("deckText").value = d.text; open = true; }
    } catch (e) {}
    // The Scanner page's "Make a deck" opens the deck it just made (?open=its id).
    const asked = decks.find(x => x.id === new URLSearchParams(location.search).get("open"));
    if (asked && (asked.id === currentId || discardOk())) {
      currentId = asked.id; $("deckName").value = asked.name; $("deckText").value = asked.text; open = true;
    }
    if (asked) history.replaceState(null, "", location.pathname);   // a reload keeps what's open by then
    renderDecks(); countLines();
    if (open) { stale = true; document.dispatchEvent(new CustomEvent("deck-opened")); }
    setTab(open && currentId ? "cards" : "list");
  }
  start();
})();
