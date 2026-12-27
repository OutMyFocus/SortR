// The Sets page: how complete each set is, and the spare copies you could trade.
(() => {
  const { $, esc, money, api, toast, copy } = window.MTG;
  const small = url => url ? url.replace("version=grid", "version=thumb") : "";
  const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? "" : "s"}`;
  const RARITIES = ["mythic", "rare", "uncommon", "common", "special", "bonus", "unknown"];
  let sets = [], detail = null, show = "missing", spareData = null;

  // ---------- which view ----------
  function setView(v) {
    for (const b of $("viewSeg").children) b.setAttribute("aria-pressed", b.dataset.v === v);
    $("viewSets").hidden = v !== "sets"; $("viewSpares").hidden = v !== "spares";
    $("barNote").hidden = v !== "sets";
    if (v === "spares" && !spareData) loadSpares();
    updateHash();
  }
  $("viewSeg").onclick = e => { const b = e.target.closest("button"); if (b) setView(b.dataset.v); };
  function updateHash() {
    const h = !$("viewSpares").hidden ? "#spares" : detail ? "#" + detail.set : "";
    history.replaceState(null, "", location.pathname + h);
  }

  // ---------- all sets ----------
  const ring = (pct, size = 54) => {
    const r = size / 2 - 5, c = 2 * Math.PI * r;
    return `<svg viewBox="0 0 ${size} ${size}" style="width:${size}px;height:${size}px" aria-hidden="true"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" class="ring-bg"/>
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" class="ring-fg" stroke-dasharray="${(c * pct / 100).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 ${size / 2} ${size / 2})"/>
      <text x="50%" y="50%" text-anchor="middle" dominant-baseline="central">${Math.floor(pct)}%</text></svg>`;
  };
  // Each set's symbol (Scryfall's picture of it), drawn in the text color so it suits light
  // and dark. A set Scryfall has no symbol for just shows none (setsym.js knows which is whose).
  const symbol = window.SETSYM.style;
  function renderSets() {
    const q = $("setQ").value.trim().toLowerCase(), started = $("startedOnly").checked;
    const list = sets.filter(s => (!started || s.owned) && (!q || `${s.name} ${s.set}`.toLowerCase().includes(q)));
    const begun = sets.filter(s => s.owned).length;
    $("barNote").textContent = sets.length ? `${plural(begun, "set")} started of ${sets.length.toLocaleString()} in the card database` : "";
    // A set that comes with special versions is counted by its main cards (what a binder of
    // it holds); the other versions you have are named after.
    $("setGrid").innerHTML = list.length ? list.map(s => {
      const m = s.main || s, more = s.owned - m.owned;
      return `<button class="panel set-card${m.percent >= 100 ? " done" : ""}" data-set="${esc(s.set)}" style="${symbol(s.set)}">
        ${ring(m.percent)}<span class="info"><b><i class="set-sym" aria-hidden="true"></i>${esc(s.name)}</b><small>${esc(s.set)} · ${m.owned} of ${m.total}${s.main ? " main cards" : ""}${more > 0 ? ` · ${more} more in other versions` : ""}${s.copies > s.owned ? ` · ${s.copies} copies` : ""}</small>
        <span class="bar"><i style="width:${m.percent}%"></i></span></span></button>`;
    }).join("")
      : `<p class="results-empty">${sets.length ? (started && !q ? "No set started yet. Scan some cards, or turn off <b>Only sets I've started</b>." : "No set matches that.") : "The card database is empty."}</p>`;
  }
  $("setQ").oninput = renderSets;
  $("startedOnly").onchange = renderSets;
  $("setGrid").onclick = e => { const b = e.target.closest("[data-set]"); if (b) openSet(b.dataset.set); };

  // ---------- one set ----------
  const B = window.BINDER;
  // How the set is looked at, remembered (and it follows the account to your other devices):
  // as a list or a binder, which of its cards, and how many pockets your binder's pages have.
  let look = { view: "list", scope: "main", per: 9 };
  try { look = { ...look, ...JSON.parse(localStorage.getItem("mtg-sets-look") || "{}") }; } catch (e) {}
  const saveLook = () => { try { localStorage.setItem("mtg-sets-look", JSON.stringify(look)); } catch (e) {} };
  let scopes = [], scope = "all", mine = [], slots = [], leaf = 0, picked = -1;

  async function openSet(code) {
    try { detail = await api("/api/sets/" + encodeURIComponent(code)); }
    catch (e) { toast(e.message); return; }
    scopes = B.scopes(detail.cards);
    const wanted = scopes.find(s => s.id === look.scope);
    setScope(wanted ? wanted.id : look.scope !== "all" && scopes.some(s => s.id === "main") ? "main" : "all");
    $("bFind").value = ""; $("bFound").innerHTML = "";
    $("setGrid").hidden = true; document.querySelector(".sets-tools").hidden = true; $("setDetail").hidden = false;
    renderDetail(); updateHash(); scrollTo({ top: 0 });
  }
  function setScope(id) {
    scope = id; mine = B.pick(detail.cards, scope); slots = B.slots(detail.cards, scope);
    leaf = 0; picked = -1;
  }
  function closeSet() {
    detail = null; $("setDetail").hidden = true; $("setGrid").hidden = false; document.querySelector(".sets-tools").hidden = false;
    updateHash();
  }
  $("backBtn").onclick = closeSet;
  const SCOPE_NAMES = { main: "Main set", extras: "With extras", all: "Every version" };
  function renderDetail() {
    const d = detail, owned = mine.filter(c => c.qty).length, missing = mine.length - owned;
    const pct = mine.length ? 100 * owned / mine.length : 0;
    const cost = mine.reduce((sum, c) => sum + (c.qty ? 0 : c.price || 0), 0);
    const have = scopes.length < 2 ? `${owned} of ${mine.length}` : scope === "main" ? `${owned} of the ${mine.length} main cards`
      : scope === "extras" ? `${owned} of the ${mine.length} main cards and extras` : `${owned} of all ${mine.length} versions`;
    $("dName").innerHTML = `<i class="set-sym" aria-hidden="true" style="${symbol(d.set)}"></i>${esc(d.name)}`;
    $("dSub").textContent = `${d.set} · you have ${have}` + (missing ? `. The ${plural(missing, "missing card")} cost about ${money(cost)} today.` : ". Complete!");
    $("dRing").innerHTML = ring(pct, 76);
    $("scopeSeg").hidden = scopes.length < 2;
    $("scopeSeg").innerHTML = scopes.map(s => `<button data-v="${s.id}" aria-pressed="${s.id === scope}">${SCOPE_NAMES[s.id]} <small>${s.cards.toLocaleString()}</small></button>`).join("");
    const by = {};
    for (const c of mine) { const r = by[c.rarity || "unknown"] || (by[c.rarity || "unknown"] = { total: 0, owned: 0 }); r.total++; if (c.qty) r.owned++; }
    $("dRarity").innerHTML = RARITIES.filter(r => by[r]).map(r => `<span class="rar r-${r}"><b>${r[0].toUpperCase() + r.slice(1)}</b> ${by[r].owned}/${by[r].total}</span>`).join("");
    const binder = look.view === "binder";
    for (const b of $("lookSeg").children) b.setAttribute("aria-pressed", (b.dataset.v === "binder") === binder);
    for (const b of $("showSeg").children) b.setAttribute("aria-pressed", b.dataset.v === show);
    $("showSeg").hidden = binder; $("dCards").hidden = binder; $("dBinder").hidden = !binder;
    $("setDetail").classList.toggle("as-binder", binder);
    $("wishBtn").disabled = $("copyBtn").disabled = !missing;
    if (binder) { $("dCards").innerHTML = ""; $("bPer").value = B.grid(look.per).per; renderBinder(); return; }
    const cards = mine.filter(c => show === "all" || (show === "owned" ? c.qty : !c.qty));
    $("dCards").innerHTML = cards.length ? cards.map(c => `<a class="tile${c.qty ? "" : " missing"}" href="https://scryfall.com/card/${esc(d.set.toLowerCase())}/${esc(c.number)}" target="_blank" rel="noopener" title="${esc(c.name)} on Scryfall">
        <div class="art"><img src="${esc(small(c.image))}" alt="" loading="lazy">${c.qty ? `<span class="qty">×${c.qty}</span>` : ""}${c.foil ? '<span class="foil-badge">FOIL</span>' : ""}</div>
        <b>${esc(c.name)}</b><span>#${esc(c.number)} · ${esc(c.rarity)}<em>${money(c.price)}</em></span></a>`).join("")
      : `<p class="results-empty">${show === "missing" ? "Nothing missing. This set is complete!" : "You don't have any of this set yet."}</p>`;
  }
  $("showSeg").onclick = e => { const b = e.target.closest("button"); if (b) { show = b.dataset.v; renderDetail(); } };
  $("lookSeg").onclick = e => { const b = e.target.closest("button"); if (b) { look.view = b.dataset.v; saveLook(); renderDetail(); } };
  $("scopeSeg").onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    look.scope = b.dataset.v; saveLook(); setScope(b.dataset.v); renderDetail(); renderFound();
  };
  const missingCards = () => mine.filter(c => !c.qty);
  $("copyBtn").onclick = async () => {
    const lines = missingCards().map(c => `1 ${c.name} (${detail.set}) ${c.number}`);
    await copy(lines.join("\n")); toast(`Copied ${plural(lines.length, "card")}`);
  };
  const wish = async names => {
    try { await api("/api/wishlist/add", { cards: names.map(name => ({ name })) }); toast(`Added ${plural(names.length, "card")} to your wishlist`); }
    catch (e) { toast(e.message); }
  };
  $("wishBtn").onclick = () => {
    const names = [...new Set(missingCards().map(c => c.name))];
    if (names.length > 40 && !confirm(`Add ${names.length} cards to your wishlist?`)) return;
    wish(names);
  };

  // ---------- one set as a binder: pages of pockets, in the order of the cards' numbers ----------
  const wide = () => matchMedia("(min-width: 900px)").matches ? 2 : 1;     // pages side by side
  const pageCount = () => Math.max(1, Math.ceil(slots.length / B.grid(look.per).per));
  const spotWords = i => { const s = B.spot(i, look.per); return `page ${s.page}, pocket ${s.pocket} (${s.where})`; };
  function renderBinder(turn = "") {
    const g = B.grid(look.per), pages = B.pages(slots, g.per), pps = wide(), other = B.others(detail.cards);
    leaf = Math.max(0, Math.min(Math.floor(leaf / pps) * pps, Math.floor((pageCount() - 1) / pps) * pps));
    const pocket = (s, i) => {
      if (!s.card) return `<span class="pocket empty gap" title="Number ${esc(s.gap)} isn't in the card list yet: its pocket is kept for it"><span class="num">${esc(s.gap)}</span></span>`;
      const c = s.card, spare = c.qty ? [] : other(c);
      return `<button class="pocket${c.qty ? "" : " missing"}${c.qty && c.foil >= c.qty ? " foil" : ""}${i === picked ? " picked" : ""}" data-i="${i}" aria-pressed="${i === picked}" title="#${esc(c.number)} ${esc(c.name)}${c.qty ? "" : " (missing)"}">
        ${c.image ? `<img src="${esc(small(c.image))}" srcset="${esc(small(c.image))} 146w, ${esc(c.image)} 488w" sizes="(max-width: 900px) ${Math.round(90 / g.cols)}vw, ${Math.round(480 / g.cols)}px" alt="" loading="lazy" decoding="async">` : `<span class="noimg">${esc(c.name)}</span>`}
        ${c.qty > 1 ? `<span class="qty">×${c.qty}</span>` : ""}${c.foil ? '<span class="foil-badge">FOIL</span>' : ""}${spare.length ? `<span class="alt-badge">you have #${esc(spare[0].number)}</span>` : ""}<span class="num">${esc(c.number)}</span></button>`;
    };
    const sheet = p => {
      const pg = pages[p];
      if (!pg) return `<div class="binder-page blank" style="--cols:${g.cols}" aria-hidden="true">${'<span class="pocket empty"></span>'.repeat(g.per)}</div>`;
      return `<div class="binder-page${pg.cards && pg.owned === pg.cards ? " full" : ""}" style="--cols:${g.cols}" aria-label="Page ${p + 1}">${pg.slots.map((s, k) => pocket(s, pg.start + k)).join("")}${'<span class="pocket empty" aria-hidden="true"></span>'.repeat(g.per - pg.slots.length)}
        <small class="page-no">Page ${p + 1} · ${pg.owned} of ${pg.cards}</small></div>`;
    };
    const shown = pages.slice(leaf, leaf + pps), last = leaf + shown.length;
    const cards = shown.reduce((n, p) => n + p.cards, 0), owned = shown.reduce((n, p) => n + p.owned, 0);
    const full = pages.filter(p => p.cards && p.owned === p.cards).length;
    $("bSum").textContent = slots.length ? `${plural(pages.length, "page")} of ${g.per} pockets · ${full} complete` : "";
    $("bStrip").innerHTML = pages.map((p, k) => `<button class="${p.cards && p.owned === p.cards ? "full" : p.owned ? "some" : ""}${k >= leaf && k < last ? " on" : ""}" data-page="${k}" style="--fill:${p.cards ? Math.round(100 * p.owned / p.cards) : 0}%"
        title="Page ${k + 1}: number ${esc(p.from)} to ${esc(p.to)}, ${p.owned} of ${p.cards}" aria-label="Page ${k + 1}, ${p.owned} of ${p.cards}">${k + 1}</button>`).join("");
    $("bBook").innerHTML = slots.length ? `<div class="binder-wrap" style="--cols:${g.cols}">
        <button class="binder-turn" data-turn="-1" aria-label="Page before" ${leaf ? "" : "disabled"}><svg><use href="#i-left"/></svg></button>
        <div class="binder${turn ? " turn-" + turn : ""}" style="--pps:${pps}">${Array.from({ length: pps }, (_, k) => sheet(leaf + k)).join("")}</div>
        <button class="binder-turn" data-turn="1" aria-label="Next page" ${last < pages.length ? "" : "disabled"}><svg><use href="#i-right"/></svg></button>
      </div>
      <div class="binder-foot"><span><b>${shown.length > 1 ? `Pages ${leaf + 1} and ${last}` : `Page ${leaf + 1}`} of ${pages.length}</b> · number ${esc(shown[0].from)} to ${esc(shown[shown.length - 1].to)} · you have ${owned} of ${cards}</span></div>`
      : `<p class="results-empty">This set has no cards to put in a binder.</p>`;
    renderInfo();
  }
  // The pocket that was tapped (or found): the card that goes in it, and where it is.
  function renderInfo() {
    const c = slots[picked]?.card;
    if (!c) { $("bInfo").innerHTML = `<span class="sub">Tap a pocket to see its card. Grey pockets are cards you don't have yet.</span>`; return; }
    const spare = c.qty ? [] : B.others(detail.cards)(c);
    $("bInfo").innerHTML = `<span><b>#${esc(c.number)} ${esc(c.name)}</b> <span class="sub">${esc(c.rarity)}${c.price != null ? " · " + money(c.price) : ""}</span></span>
      <span class="sub where">${esc(spotWords(picked).replace(/^p/, "P"))}</span>
      <span class="${c.qty ? "have" : "lack"}">${c.qty ? `You have ${c.qty}${c.foil ? ` (${c.foil} foil)` : ""}` : "Missing"}${spare.length ? ` · you have ${spare.map(o => `#${esc(o.number)}`).join(", ")}, ${spare.length > 1 ? "other versions" : "another version"} of it` : ""}</span>
      <span class="acts">${c.qty ? "" : `<button class="btn ghost" data-wish="${esc(c.name)}">Add to my wishlist</button>`}<a class="btn ghost" href="https://scryfall.com/card/${esc(detail.set.toLowerCase())}/${esc(c.number)}" target="_blank" rel="noopener">See it on Scryfall</a></span>`;
  }
  // Open the binder at a pocket and mark it.
  function showPocket(i, scroll = false) {
    picked = i; leaf = B.spot(i, look.per).page - 1; renderBinder();
    if (scroll) $("bBook").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function turnBinder(d) {
    const pps = wide(), to = leaf + d * pps;
    if (to < 0 || to >= pageCount()) return;
    leaf = to; renderBinder(d > 0 ? "next" : "prev");
  }
  $("bBook").onclick = e => {
    const t = e.target.closest("[data-turn]"), p = e.target.closest("[data-i]");
    if (t) turnBinder(+t.dataset.turn);
    else if (p) { picked = +p.dataset.i === picked ? -1 : +p.dataset.i; renderBinder(); }
  };
  $("bStrip").onclick = e => { const b = e.target.closest("[data-page]"); if (b) { leaf = +b.dataset.page; renderBinder(); } };
  $("bInfo").onclick = e => { const b = e.target.closest("[data-wish]"); if (b) wish([b.dataset.wish]); };
  $("bPer").onchange = () => {
    const first = leaf * B.grid(look.per).per;        // stay at the cards that were open
    look.per = +$("bPer").value; saveLook();
    leaf = Math.floor(first / B.grid(look.per).per); renderBinder(); renderFound();
  };
  // Which pocket does a card go in? By the number printed on it, or part of its name.
  function renderFound() {
    const q = $("bFind").value.trim();
    if (!q || !detail) { $("bFound").innerHTML = ""; return; }
    const found = B.find(detail.cards, slots, q);
    const outside = c => `Not in this view of the binder. Pick <b>${c.part === "extra" ? SCOPE_NAMES.extras : SCOPE_NAMES.all}</b> above to give it a pocket.`;
    $("bFound").innerHTML = found.length ? found.map(f => {
      const c = f.card, state = (f.twin || c).qty ? `<em class="have">you have it</em>` : `<em class="lack">missing</em>`;
      if (f.index < 0) return `<div class="found none"><b>#${esc(c.number)} ${esc(c.name)}</b><span>${outside(c)}</span></div>`;
      return `<button class="found" data-i="${f.index}"><b>#${esc(c.number)} ${esc(c.name)}</b>
        <span>${f.twin ? `A special version of card ${esc(f.twin.number)}, which goes on ${esc(spotWords(f.index))}` : esc(spotWords(f.index).replace(/^p/, "P"))}</span>${state}</button>`;
    }).join("") : `<div class="found none"><span>No card of this set has that number or name.</span></div>`;
  }
  $("bFind").oninput = renderFound;
  $("bFind").onkeydown = e => { if (e.key === "Enter") $("bFound").querySelector("[data-i]")?.click(); };
  $("bFound").onclick = e => { const b = e.target.closest("[data-i]"); if (b) showPocket(+b.dataset.i, true); };
  const binderOpen = () => detail && look.view === "binder" && !$("viewSets").hidden;
  addEventListener("keydown", e => {
    if (!binderOpen() || e.target.closest("input, select, textarea") || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); turnBinder(e.key === "ArrowLeft" ? -1 : 1); }
  });
  // A swipe turns the page on a phone.
  let swipeX = null, swipeY = 0;
  $("bBook").addEventListener("touchstart", e => { if (e.touches.length === 1) { swipeX = e.touches[0].clientX; swipeY = e.touches[0].clientY; } }, { passive: true });
  $("bBook").addEventListener("touchend", e => {
    if (swipeX == null) return;
    const dx = e.changedTouches[0].clientX - swipeX, dy = e.changedTouches[0].clientY - swipeY; swipeX = null;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5 && e.target.closest(".binder")) turnBinder(dx < 0 ? 1 : -1);
  }, { passive: true });
  let wideWas = wide();
  addEventListener("resize", () => { if (binderOpen() && wide() !== wideWas) { wideWas = wide(); renderBinder(); } });

  // ---------- spare copies ----------
  let keep = 4;
  try { keep = +(localStorage.getItem("mtg-sets-keep") ?? 4); } catch (e) {}
  $("keepN").value = keep;
  async function loadSpares() {
    try { spareData = await api(`/api/spares?keep=${keep}&lands=${$("lands").checked ? 1 : 0}`); }
    catch (e) { toast(e.message); return; }
    renderSpares();
  }
  function renderSpares() {
    const s = spareData;
    for (const b of document.querySelectorAll("[data-keep]")) b.setAttribute("aria-pressed", +b.dataset.keep === keep);
    $("sCards").textContent = s.cards.toLocaleString();
    $("sCardsSub").textContent = s.spares.length ? `of ${plural(s.spares.length, "different card")}` : "";
    $("sValue").textContent = money(s.value);
    $("copySpares").disabled = !s.spares.length;
    $("spareList").innerHTML = s.spares.length ? s.spares.map(x => `<div class="spare">
        <span class="thumb">${x.printings[0]?.image ? `<img src="${esc(small(x.printings[0].image))}" alt="" loading="lazy">` : ""}</span>
        <span class="info"><b>${esc(x.name)}</b><small>You have ${x.have}. Spare: ${x.printings.map(p => `${p.spare}× ${esc(p.set)} #${esc(p.number)}${p.foil ? " foil" : ""}`).join(", ")}</small></span>
        <span class="n">${x.spare}</span><b class="amt">${money(x.value)}</b></div>`).join("")
      : `<p class="results-empty">No spares: you have ${keep ? `${keep} or fewer` : "none"} of every card${$("lands").checked ? "" : " (basic lands aside)"}.</p>`;
  }
  function setKeep(n) {
    keep = Math.max(0, Math.min(99, n | 0)); $("keepN").value = keep;
    try { localStorage.setItem("mtg-sets-keep", keep); } catch (e) {}
    loadSpares();
  }
  document.querySelectorAll("[data-keep]").forEach(b => b.onclick = () => setKeep(+b.dataset.keep));
  $("keepN").onchange = () => setKeep(+$("keepN").value);
  $("lands").onchange = loadSpares;
  $("copySpares").onclick = async () => {
    const lines = spareData.spares.flatMap(x => x.printings.map(p => `${p.spare} ${x.name} (${p.set}) ${p.number}${p.foil ? " *F*" : ""}`));
    await copy(lines.join("\n")); toast(`Copied ${plural(lines.length, "line")}`);
  };

  // ---------- start ----------
  (async () => {
    try { sets = (await api("/api/sets")).sets; } catch (e) { if (e.message !== "Locked") toast(e.message); return; }
    if (!sets.some(s => s.owned)) $("startedOnly").checked = false;
    renderSets();
    fromHash();
    addEventListener("hashchange", fromHash);
  })();
  // /sets#spares opens the spares, /sets#DMU opens that set.
  function fromHash() {
    const h = location.hash.slice(1);
    if (h === "spares") return setView("spares");
    setView("sets");
    if (h && sets.some(s => s.set === h.toUpperCase())) { if (detail?.set !== h.toUpperCase()) openSet(h); }
    else if (detail) closeSet();
  }
})();
