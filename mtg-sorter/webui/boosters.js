// The Boosters page: collector booster packs ranked by the cards worth the most in them,
// with each card's odds, what a pack's cards are worth on average and, in Canada, the
// store's price of the pack. The server does the fetching and the maths (mtgscanner/boosters.py).
(() => {
  const { $, esc, api, toast, money } = window.MTG;
  const SORT = "mtg-boosters-sort", STOCK = "mtg-boosters-stock", CARDS = "mtg-boosters-cards";
  const saved = k => { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } };
  const save = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  let data = null, sort = saved(SORT) || "top", stock = saved(STOCK) || "stock", timer = 0, loading = false;
  const open = new Set(), full = {};      // packs showing all their cards, and those cards
  // The page is a short list: one row a pack, opened by a tap. "Show cards" opens them all.
  let showCards = saved(CARDS) === "all";
  // A phone short of memory closes a page that asks for too much, opens it again and then gives
  // up on it. So opening every pack leaves a mark that goes once the page has held for a while:
  // a mark still there means it didn't, and the page starts folded.
  const OPENING = "boosters-opening";
  let heldT = 0;
  const held = () => { clearTimeout(heldT); try { localStorage.removeItem(OPENING); } catch (e) {} };
  const opening = () => { save(OPENING, "1"); clearTimeout(heldT); heldT = setTimeout(held, 10000); };
  if (showCards && saved(OPENING)) { showCards = false; save(CARDS, ""); held(); }
  if (showCards) opening();
  addEventListener("pagehide", held);
  document.addEventListener("visibilitychange", () => { if (document.hidden) held(); });
  const flipped = new Set();              // packs opened (or, with every pack open, folded) by hand
  const unfolded = p => p.ready && showCards !== flipped.has(p.key);
  let drawn = "";                         // the packs as last drawn
  let showing = "all";                    // "stock": only packs the store has, "all": every pack

  // ---------- words and numbers ----------
  // Big prices without cents: $33,810 reads better than $33,810.00. Written the way prefs.js writes money.
  const cur = window.sortrCurrency || "CAD", dollars = cur === "CAD" || cur === "USD";
  let whole = null;
  if (!dollars) try { whole = new Intl.NumberFormat(undefined, { style: "currency", currency: cur, currencyDisplay: "narrowSymbol", maximumFractionDigits: 0 }); } catch (e) {}
  const cash = v => v == null ? "No price" : v < 1000 ? money(v) : dollars ? "$" + Math.round(v).toLocaleString() : whole ? whole.format(v) : money(v);
  const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
  function ago(ts) {
    const s = Date.now() / 1000 - ts;
    if (s < 90) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 36 * 3600) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  }
  const day = iso => /^\d{4}-\d\d-\d\d$/.test(iso || "") ? new Date(iso + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
  const month = iso => /^\d{4}-\d\d/.test(iso || "") ? new Date(iso.slice(0, 7) + "-15T12:00:00").toLocaleDateString(undefined, { month: "short", year: "numeric" }) : "";
  // "1 in 1,700 packs": how many packs it takes, on average, to find one copy.
  function odds(n) {
    if (n == null) return "";
    if (n <= 1.05) return 1 / n >= 1.5 ? `${Math.round(1 / n)} in every pack` : "In every pack";
    const r = n >= 100 ? Number(n.toPrecision(2)) : n >= 10 ? Math.round(n) : Math.round(n * 10) / 10;
    return `1 in ${r.toLocaleString()} packs`;
  }
  // How many packs hold cards worth more, together, than the pack costs.
  function beat(c) {
    if (c >= 0.995) return ["Every pack", "is worth more than its price"];
    if (c >= 0.01) return [`${Math.round(c * 100)} in 100 packs`, "are worth more than their price"];
    if (c > 0) return [`1 in ${Number((1 / c).toPrecision(2)).toLocaleString()} packs`, "is worth more than its price"];
    return ["No pack", "is worth more than its price"];
  }
  const picture = (id, size) => /^[0-9a-f-]{36}$/.test(id || "") ? `https://cards.scryfall.io/${size}/front/${id[0]}/${id[1]}/${id}.webp` : "";
  const cardUrl = h => `https://scryfall.com/card/${encodeURIComponent(h.set.toLowerCase())}/${encodeURIComponent(h.number)}`;
  const symbol = window.SETSYM.style;      // each set's symbol at Scryfall (setsym.js)
  const ext = '<svg aria-hidden="true"><use href="#i-ext" /></svg>';

  // ---------- load ----------
  async function load(refresh) {
    if (loading) return;
    loading = true;
    $("refreshBtn").classList.add("spin"); $("refreshBtn").disabled = true;
    try {
      data = await api("/api/boosters" + (refresh ? "?refresh=1" : ""));
      render();
      if (refresh && !data.building) toast(data.online ? "Everything is up to date" : "The sorter is running offline");
      // Packs that were open keep their full list in step with the new numbers.
      for (const key of open) fetchFull(key, true);
    } catch (e) {
      $("updated").textContent = "Couldn't load the packs: " + e.message;
    } finally {
      loading = false;
      $("refreshBtn").classList.remove("spin"); $("refreshBtn").disabled = false;
    }
    // The server works in the background: look again while it does.
    clearTimeout(timer);
    if (data && data.building) timer = setTimeout(() => { if (document.hidden) timer = setTimeout(() => load(), 4000); else load(); }, 2500);
  }
  $("refreshBtn").onclick = () => load(true);

  const STEPS = {
    start: () => "Getting started", catalogue: () => "Getting the list of packs",
    store: (b, d) => `Asking ${d.store ? d.store.name : "the store"} for pack prices`,
    packs: () => "Reading what's in each pack", prices: () => "Getting today's card prices", numbers: () => "Working out the numbers",
  };

  function render() {
    const d = data, ready = d.packs.filter(p => p.ready).length;
    // the line under the title
    const parts = [];
    if (d.packs.length) parts.push(plural(d.packs.length, "collector booster"));
    if (d.prices.date) parts.push(`${d.prices.from} card prices of ${day(d.prices.date)}`);
    if (d.store && d.store.updated) parts.push(`${d.store.name} pack prices, checked ${ago(d.store.updated)}`);
    if (!d.online) parts.push("offline, so these are the last numbers saved");
    const bad = Object.keys(d.errors || {});
    if (bad.length && !d.building) parts.push(`couldn't update: ${bad.join(", ")}`);
    $("updated").textContent = parts.length ? parts.join(" · ") : d.building ? "Getting the packs for the first time" : "No packs yet";

    // what the server is busy with
    const b = d.building;
    $("workBox").hidden = !b;
    if (b) {
      $("workTitle").textContent = (STEPS[b.step] || STEPS.start)(b, d) + (b.total ? ` (${Math.min(b.done + 1, b.total)} of ${b.total})` : "");
      $("workSub").textContent = ready < d.packs.length || !d.packs.length ? "The first time takes a few minutes. The newest packs show up first, and you can leave this page." : "This only takes a moment.";
      $("workFill").style.width = b.total ? `${Math.round(100 * b.done / b.total)}%` : "";
      $("workFill").classList.toggle("unknown", !b.total);
    }

    // the honest part
    const note = [];
    if (ready) {
      // The first sentence is only said when every number on the page says so.
      const known = d.packs.filter(p => p.beat != null);
      if (known.length && known.every(p => p.beat < 0.5)) note.push("Most packs are worth less than they cost.");
      note.push("The big cards are rare: each one shows its odds. After one card? Buying it on its own costs less than chasing it in packs.");
    } else if (!d.online && !d.packs.length) {
      note.push("This page needs the internet the first time, to read what's in each pack. The sorter is running offline.");
    }
    $("noteBox").hidden = !note.length;
    $("noteText").innerHTML = note.join(" ");

    // the tools
    $("tools").hidden = !d.packs.length;
    const anyStock = !!d.store && d.packs.some(p => p.store && p.store.available);
    $("stockSeg").hidden = !anyStock;
    showing = anyStock ? stock : "all";      // nothing in stock anywhere (or no store): every pack
    $("stockSeg").querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x.dataset.v === showing)));
    $("sortBy").querySelectorAll("option[data-store]").forEach(o => { o.hidden = o.disabled = !d.store; });
    if (!ORDER[sort] || (!d.store && ["value", "beat", "price"].includes(sort))) sort = "top";
    $("sortBy").value = sort;
    syncCards();

    // While the server works this runs every few seconds: only redraw the packs that changed.
    const now = JSON.stringify([d.packs, d.store && d.store.name, !!b, showing]);
    if (now !== drawn) { drawn = now; renderPacks(); }
    $("foot").hidden = !ready;
    const other = d.prices.from === "TCGplayer" ? "Cardmarket" : "TCGplayer";
    $("foot").innerHTML = `<b>The odds</b> and what's in each pack come from <a href="https://mtgjson.com" target="_blank" rel="noopener noreferrer">MTGJSON</a>, worked out from what Wizards publishes about its packs. They are estimates.
      <b>Card prices</b> are ${esc(d.prices.from)}'s ${d.prices.from === "TCGplayer" ? "market" : "trend"} prices of each exact printing and finish${d.prices.estimate ? ", in Canadian dollars at today's rate" : ""}.
      <b>A typical pack</b> is the middle one: half of all packs hold less. It holds less than the average pack because a few big cards pull the average up.
      A price marked <i class="mark rough">rough</i> is one TCGplayer and Cardmarket are far apart on, which happens when few copies are sold.
      A price marked <i class="mark">${other}</i> is ${other}'s, because ${esc(d.prices.from)} has none for that card.
      <b>Numbered cards</b> (1 of 500 and the like) are left out of the average and the ranking: too few are sold for their prices to mean much.`;
  }

  // ---------- the packs ----------
  const top = p => p.ready && p.hits.length ? p.hits[0].price : -1;
  const price = p => p.store && p.store.price ? p.store.price : null;
  const ORDER = {
    top: (a, b) => top(b) - top(a),
    average: (a, b) => (b.average ?? -1) - (a.average ?? -1),
    typical: (a, b) => (b.typical ?? -1) - (a.typical ?? -1),
    value: (a, b) => (price(b) && b.ready ? b.average / price(b) : -1) - (price(a) && a.ready ? a.average / price(a) : -1),
    beat: (a, b) => (b.beat ?? -1) - (a.beat ?? -1),
    price: (a, b) => (price(a) ?? Infinity) - (price(b) ?? Infinity),
    new: (a, b) => (b.released || "").localeCompare(a.released || ""),
  };

  function hitTile(h) {
    const pic = picture(h.id, "grid");
    return `<a class="hit" href="${cardUrl(h)}" target="_blank" rel="noopener noreferrer" title="${esc(h.name)} (${esc(h.set)} ${esc(h.number)}) on Scryfall">
      <span class="art">${pic ? `<img src="${pic}" alt="" loading="lazy">` : ""}${h.more ? `<i class="versions" title="This pack holds ${plural(h.more, "more version")} of this card. They are in the full list.">+${plural(h.more, "version")}</i>` : ""}</span>
      <b>${esc(h.name)}</b>
      <small>${esc(h.label)}</small>
      <span class="hit-price">${cash(h.price)}${marks(h)}</span>
      <span class="hit-odds">${odds(h.odds)}</span></a>`;
  }
  // A price that needs a word: a rough one, or one from the other market.
  function marks(h) {
    let out = "";
    if (h.rough) out += ` <i class="mark rough" title="TCGplayer and Cardmarket are far apart on this card. Few are sold, so take the price as a rough guide.">rough</i>`;
    if (h.from) out += ` <i class="mark" title="${esc(h.from)}'s price: ${data.prices.from} has none for this card.">${esc(h.from)}</i>`;
    return out;
  }

  function packHtml(p, n) {
    const s = p.store, link = Object.entries(p.links || {})[0];
    let buy = "";
    if (s && s.price) {
      buy = `<div class="pack-buy"><b class="pack-price">${cash(s.price)}</b><small class="${s.available ? "in" : "out"}">${s.available ? "In stock" : "Sold out"}</small>
        <a class="btn ghost" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(data.store.name)}${ext}</a></div>`;
    } else if (s && s.absent) {
      buy = `<div class="pack-buy"><small class="out">Not at ${esc(data.store.name)}</small></div>`;
    } else if (!data.store && link) {
      buy = `<div class="pack-buy"><a class="btn ghost" href="${esc(link[1])}" target="_blank" rel="noopener noreferrer">The pack on ${esc(link[0])}${ext}</a></div>`;
    }
    const fold = `<button class="icon-btn pack-fold" data-pack="${esc(p.key)}" aria-expanded="true" aria-label="Hide the cards of ${esc(p.name)}" title="Hide its cards"><svg aria-hidden="true"><use href="#i-down" /></svg></button>`;
    const head = `<header class="pack-head"><span class="rank">${n}</span><i class="set-sym" style="${symbol(p.set)}" aria-hidden="true"></i>
      <div class="pack-name"><h3>${esc(p.name)}</h3><small>${p.edition ? esc(p.edition) + " " : ""}Collector Booster${p.released ? " · " + month(p.released) : ""}</small></div>${buy}${fold}</header>`;
    const chips = [`<span class="chip-stat" title="What the cards of one pack are worth together, averaged over many packs."><b>${cash(p.average)}</b> a pack on average${s && s.price ? ` <em>${Math.round(100 * p.average / s.price)}% of its price</em>` : ""}</span>`];
    if (p.typical != null) chips.push(`<span class="chip-stat" title="The middle pack: half of all packs hold less than this, half hold more. A few big cards pull the average up."><b>${cash(p.typical)}</b> in a typical pack <em>half hold less</em></span>`);
    if (p.beat != null) {
      const [big, rest] = beat(p.beat);
      chips.push(`<span class="chip-stat" title="How many packs hold cards worth more, together, than the pack costs."><b>${big}</b> ${rest}</span>`);
    }
    if (p.numbered_count) chips.push(`<span class="chip-stat" title="Numbered cards (1 of 500 and the like) are not counted in the average or the ranking."><b>${plural(p.numbered_count, "numbered card")}</b> too</span>`);
    if (p.priced < 0.95) chips.push(`<span class="chip-stat warn"><b>${Math.round(p.priced * 100)}%</b> of the pack has a price</span>`);
    const isOpen = open.has(p.key);
    return `<article class="panel pack" data-key="${esc(p.key)}" data-n="${n}">${head}
      <div class="hit-row">${p.hits.map(hitTile).join("")}</div>
      <div class="pack-foot"><div class="chip-stats">${chips.join("")}</div>
        <button class="btn ghost more-btn" data-more="${esc(p.key)}" aria-expanded="${isOpen}">${isOpen ? "Fewer cards" : "All its top cards"}<svg aria-hidden="true"><use href="#i-down" /></svg></button></div>
      <div class="pack-more" id="more-${esc(p.key)}"${isOpen ? "" : " hidden"}>${isOpen ? fullHtml(p.key) : ""}</div></article>`;
  }

  // The number a folded pack shows first: the one the list is sorted by.
  function headline(p) {
    const cost = price(p);
    if (sort === "average") return ["average", cash(p.average), "average pack"];
    if (sort === "typical" && p.typical != null) return ["typical", cash(p.typical), "typical pack"];
    if (sort === "value" && cost) return ["value", `${Math.round(100 * p.average / cost)}%`, "of its price"];
    if (sort === "beat" && p.beat != null) return ["beat", p.beat >= 0.995 ? "Every pack" : p.beat >= 0.01 ? `${Math.round(p.beat * 100)} in 100` : p.beat > 0 ? "Under 1 in 100" : "No pack", p.beat >= 0.995 ? "beats its price" : "beat the price"];
    return ["top", p.hits.length ? cash(p.hits[0].price) : "", "biggest hit"];
  }
  const words = p => `${p.name} ${p.set} ${p.edition || ""}`.toLowerCase();
  const mini = h => { const pic = picture(h.id, "thumb"); return `<i>${pic ? `<img src="${pic}" alt="" loading="lazy">` : ""}</i>`; };
  // A folded pack: its rank, its best cards in small, its name and price, and its numbers
  // (on a phone only the one the list is sorted by).
  function rowHtml(p, n) {
    const s = p.store, q = $("packQ").value.trim().toLowerCase();
    const buy = s && s.price ? `${cash(s.price)} · <i class="${s.available ? "in" : "out"}">${s.available ? "In stock" : "Sold out"}</i>` : s && s.absent ? `Not at ${esc(data.store.name)}` : "";
    let when = [p.edition, month(p.released)].filter(Boolean).map(esc).join(" · "), peek = "", also = "", found = null;
    let big = `<small>${data.building ? "Being read…" : "No prices yet"}</small>`;
    if (p.ready) {
      // Looking for a card: the row shows that card, its price and its odds in this pack.
      found = q && !words(p).includes(q) ? p.hits.find(h => h.name.toLowerCase().includes(q)) : null;
      const [key, num, word] = found ? ["card", cash(found.price), odds(found.odds)] : headline(p);
      if (found) when = esc(found.name);
      else also = [["top", p.hits.length ? cash(p.hits[0].price) : "", "biggest hit"], ["average", cash(p.average), "average pack"], ["typical", p.typical != null ? cash(p.typical) : "", "typical pack"]]
        .filter(x => x[0] !== key && x[1]).slice(0, 2).map(x => `<span><b>${x[1]}</b><small>${x[2]}</small></span>`).join("");
      peek = (found ? [found, ...p.hits.filter(h => h !== found)] : p.hits).slice(0, 5).map(mini).join("");
      if (num) big = `<b>${num}</b><small>${word}</small>`;
    }
    return `<article class="panel pack folded${p.ready ? "" : " waiting"}" data-key="${esc(p.key)}" data-n="${n}">
      <button class="pack-row${buy ? "" : " no-buy"}${found ? " found" : ""}" data-pack="${esc(p.key)}" aria-expanded="false"${p.ready ? "" : " disabled"}>
        <span class="rank">${n}</span><i class="set-sym" style="${symbol(p.set)}" aria-hidden="true"></i>
        <span class="pack-name"><b>${esc(p.name)}</b><small>${when ? `<span class="when">${when}</span>` : ""}${buy ? `<span class="buy">${buy}</span>` : ""}</small></span>
        <span class="pack-also">${also}</span>
        <span class="peek" aria-hidden="true">${peek}</span>
        <span class="pack-big">${big}</span>
        <svg class="row-arrow" aria-hidden="true">${p.ready ? '<use href="#i-down" />' : ""}</svg>
      </button></article>`;
  }
  const drawPack = (p, n) => unfolded(p) ? packHtml(p, n) : rowHtml(p, n);
  function syncCards() {
    const b = $("cardsBtn");
    b.setAttribute("aria-pressed", String(showCards));
    b.firstChild.textContent = showCards ? "Hide cards" : "Show cards";
    b.title = showCards ? "Fold every pack to one row" : "Show every pack's cards, odds and numbers";
  }

  function renderPacks() {
    const q = $("packQ").value.trim().toLowerCase();
    let list = data.packs.filter(p => showing === "all" || (p.store && p.store.available));
    if (q) list = list.filter(p => words(p).includes(q) || (p.hits || []).some(h => h.name.toLowerCase().includes(q)));
    list = list.slice().sort((a, b) => ORDER[sort](a, b) || ORDER.top(a, b) || a.name.localeCompare(b.name));
    $("packs").innerHTML = list.length ? list.map((p, i) => drawPack(p, i + 1)).join("")
      : data.packs.length ? `<p class="empty-state">${q ? "No pack matches that." : "No pack is in stock right now. Look at <b>All packs</b>."}</p>` : "";
  }

  // ---------- one pack's whole list ----------
  function row(h) {
    const pic = picture(h.id, "thumb");
    return `<a class="hit-line" href="${cardUrl(h)}" target="_blank" rel="noopener noreferrer">
      <span class="thumb">${pic ? `<img src="${pic}" alt="" loading="lazy">` : ""}</span>
      <span class="who"><b>${esc(h.name)}</b><small>${esc(h.set)} ${esc(h.number)} · ${esc(h.label)}</small></span>
      <span class="nums"><b>${h.price == null ? '<i class="none">No price</i>' : cash(h.price)}${marks(h)}</b><small>${odds(h.odds)}</small></span></a>`;
  }
  function fullHtml(key) {
    const f = full[key];
    if (!f) return '<p class="sub pack-wait">Loading…</p>';
    if (f.error) return `<p class="sub pack-wait">Couldn't load the cards: ${esc(f.error)}</p>`;
    let out = `<h4>The ${f.hits.length} cards worth the most</h4><div class="hit-lines">${f.hits.map(row).join("")}</div>`;
    if (f.numbered.length) {
      const hidden = f.numbered_count - f.numbered.length;
      out += `<h4>Numbered cards</h4><p class="sub">Each copy has its own number (1 of 500 and the like). So few are sold that a price, when there is one, is only a rough guide.${hidden > 0 ? ` ${plural(hidden, "more numbered card")} in this pack ${hidden === 1 ? "isn't" : "aren't"} listed.` : ""}</p>
        <div class="hit-lines">${f.numbered.map(row).join("")}</div>`;
    }
    return out;
  }
  async function fetchFull(key, quiet) {
    try { full[key] = await api("/api/boosters/" + encodeURIComponent(key)); }
    catch (e) { if (quiet) return; full[key] = { error: e.message }; }
    const box = document.getElementById("more-" + key);
    if (box && open.has(key)) box.innerHTML = fullHtml(key);
  }

  $("packs").onclick = e => {
    const fold = e.target.closest("[data-pack]");
    if (fold) {
      const key = fold.dataset.pack, el = fold.closest(".pack"), p = data.packs.find(x => x.key === key);
      if (!p || !el) return;
      if (flipped.has(key)) flipped.delete(key); else flipped.add(key);
      const box = document.createElement("div");
      box.innerHTML = drawPack(p, el.dataset.n);
      const made = box.firstElementChild;
      el.replaceWith(made);                           // only this pack is redrawn: the page stays where it is
      const again = made.querySelector("[data-pack]"); if (again) again.focus({ preventScroll: true });
      if (unfolded(p) && open.has(key) && (!full[key] || full[key].error)) fetchFull(key);
      return;
    }
    const btn = e.target.closest("[data-more]");
    if (!btn) return;
    const key = btn.dataset.more, box = document.getElementById("more-" + key);
    if (open.has(key)) open.delete(key); else open.add(key);
    const isOpen = open.has(key);
    btn.setAttribute("aria-expanded", String(isOpen));
    btn.firstChild.textContent = isOpen ? "Fewer cards" : "All its top cards";
    box.hidden = !isOpen;
    if (isOpen) { box.innerHTML = fullHtml(key); if (!full[key] || full[key].error) fetchFull(key); }
  };
  $("stockSeg").onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    stock = showing = b.dataset.v; save(STOCK, stock);
    $("stockSeg").querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
    drawn = "";
    renderPacks();
  };
  $("sortBy").onchange = () => { sort = $("sortBy").value; save(SORT, sort); renderPacks(); };
  $("cardsBtn").onclick = () => { showCards = !showCards; flipped.clear(); save(CARDS, showCards ? "all" : ""); showCards ? opening() : held(); syncCards(); renderPacks(); };
  $("packQ").oninput = () => renderPacks();
  // A picture that doesn't load leaves its grey card shape, not a broken-picture sign.
  $("packs").addEventListener("error", e => { if (e.target.tagName === "IMG") e.target.remove(); }, true);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && data && data.building) load(); });

  load();
})();
