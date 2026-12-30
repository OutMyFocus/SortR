// The Trades page: offers between members (mtgscanner/offers.py). Pick another member's
// cards you want and some of yours to give, send it; they accept, decline or counter.
// /offers?with=sam&want=key1,key2 starts a trade (the Collection page's "Ask to trade"),
// /offers?counter=<offer id> answers one with a counter offer.
(() => {
  const { $, esc, money, toast, api } = window.MTG;
  const params = new URLSearchParams(location.search);
  const SHOW = 80;
  let state = null, mine = [], theirs = [], myBinder = new Set(), theirBinder = new Set();
  // What each side is after: {wishlist: Set of names, decks: {name: [deck names]}} (/api/offers/wants)
  const noWants = () => ({ wishlist: new Set(), decks: {} });
  let myWants = noWants(), theirWants = noWants();
  const nameKey = n => String(n || "").split(" // ")[0].split("/")[0].trim().toLowerCase();
  const wantsOf = js => ({ wishlist: new Set(js.wishlist || []), decks: js.decks || {} });
  let withUser = "", counterOf = "", tab = "open";
  const get = new Map(), give = new Map();   // key -> {card, qty}
  const small = url => url ? url.replace("version=grid", "version=thumb") : "";
  const finish = c => (c.foil ? " foil" : "") + (c.proxy ? " proxy" : "");
  const label = c => `${c.name} · ${c.set}${c.number ? " " + c.number : ""}${finish(c)}`;
  const binderId = c => `${c.id || c.card_id}#${c.foil ? 1 : 0}`;
  const total = m => [...m.values()].reduce((s, x) => s + (x.card.proxy ? 0 : (x.card.price || 0) * x.qty), 0);
  const count = m => [...m.values()].reduce((s, x) => s + x.qty, 0);
  const nameOf = u => (state.members.find(m => m.username === u) || {}).name || u;

  async function asMember(path, user) {
    const r = await fetch(path, { headers: { "X-View-Account": user } });
    const js = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(js.error || `Error ${r.status}`);
    return js;
  }

  // ---------- offers ----------
  function cardsLine(list) {
    if (!list.length) return '<span class="sub">Nothing</span>';
    return list.map(c => `<span class="off-card" title="${esc(label(c))}">${c.image ? `<img src="${esc(small(c.image))}" alt="" loading="lazy">` : ""}<span>${c.qty > 1 ? `<b>${c.qty}×</b> ` : ""}${esc(c.name)}<small>${esc(c.set)}${esc(finish(c))}</small></span></span>`).join("");
  }
  const STATUS = { open: "Waiting", accepted: "Traded", declined: "Declined", cancelled: "Cancelled", countered: "Countered" };
  function renderOffers() {
    const list = state.offers.filter(o => tab === "open" ? o.status === "open" : o.status !== "open");
    $("offersSub").textContent = state.waiting ? `${state.waiting} waiting for your answer` : "";
    if (!list.length) {
      $("offers").innerHTML = `<p class="sub empty">${tab === "open" ? "No offers waiting. Start one below." : "No finished trades yet."}</p>`;
      return;
    }
    $("offers").innerHTML = list.map(o => {
      const youGet = o.mine ? o.get : o.give, youGive = o.mine ? o.give : o.get;
      const vGet = o.mine ? o.get_value : o.give_value, vGive = o.mine ? o.give_value : o.get_value;
      const who = o.mine ? `You offered <b>${esc(o.to_name)}</b>` : `<b>${esc(o.from_name)}</b> offered you`;
      const when = new Date(o.updated * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
      const acts = o.status !== "open" ? "" : o.mine
        ? `<button class="btn ghost danger" data-act="cancel">Cancel offer</button>`
        : `<button class="btn primary" data-act="accept">Accept</button><button class="btn ghost" data-act="counter">Counter</button><button class="btn ghost danger" data-act="decline">Decline</button>`;
      return `<article class="offer" data-id="${esc(o.id)}" data-state="${esc(o.status)}">
        <div class="offer-head"><span>${who}</span><span class="pill st-${esc(o.status)}">${STATUS[o.status] || esc(o.status)}</span><small class="sub">${esc(when)}</small></div>
        <div class="offer-sides">
          <div><span class="label">You get · ${money(vGet)}</span><div class="off-cards">${cardsLine(youGet)}</div></div>
          <div><span class="label">You give · ${money(vGive)}</span><div class="off-cards">${cardsLine(youGive)}</div></div>
        </div>
        ${o.note ? `<p class="offer-note">“${esc(o.note)}”</p>` : ""}
        ${acts ? `<div class="offer-acts">${acts}</div>` : ""}
      </article>`;
    }).join("");
  }
  $("offerSeg").onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    tab = b.dataset.v;
    for (const x of $("offerSeg").children) x.setAttribute("aria-pressed", x === b);
    renderOffers();
  };
  $("offers").onclick = async e => {
    const b = e.target.closest("button[data-act]"); if (!b) return;
    const id = b.closest(".offer").dataset.id, act = b.dataset.act;
    if (act === "counter") return startCounter(state.offers.find(o => o.id === id));
    if (!b.dataset.sure) {   // a second tap does it, so a stray tap never trades cards away
      b.dataset.sure = "1";
      b.textContent = act === "accept" ? "Tap again to trade" : act === "decline" ? "Tap again to decline" : "Tap again to cancel";
      setTimeout(() => { if (b.isConnected) { delete b.dataset.sure; b.textContent = { accept: "Accept", decline: "Decline", cancel: "Cancel offer" }[act]; } }, 4000);
      return;
    }
    b.disabled = true;
    try {
      state = await api("/api/offers/answer", { id, action: act });
      renderOffers();
      toast(act === "accept" ? "Traded: the cards moved between your collections" : act === "decline" ? "Declined" : "Cancelled");
      if (act === "accept") loadSides();
    } catch (err) { toast(err.message); b.disabled = false; }
  };

  // ---------- making an offer ----------
  // show: "" all, "binder" the trade binder, "wish" on the other side's wishlist, "decks" missing
  // from their decks, "want" either. wants is what the one getting these cards is after.
  function pickList(el, cards, cart, q, show, binder, wants) {
    const wished = c => wants.wishlist.has(nameKey(c.name)), forDecks = c => wants.decks[nameKey(c.name)] || null;
    const keep = c => !show || (show === "binder" ? binder.has(binderId(c)) : show === "wish" ? wished(c)
      : show === "decks" ? !!forDecks(c) : wished(c) || !!forDecks(c));
    const F = window.SortRFind, kept = cards.filter(keep);
    let list = kept.filter(c => F.has(F.key(`${c.name} ${c.set} ${c.set_name} ${c.number}`), q));
    if (!list.length && q.trim()) list = F.search(F.index(kept, c => c.name), q).map(h => h.it);      // a typo
    const score = c => (wished(c) || forDecks(c) ? 2 : 0) + (binder.has(binderId(c)) ? 1 : 0);
    list.sort((a, b) => (score(b) - score(a)) || ((b.price || 0) - (a.price || 0)));
    const more = list.length - SHOW;
    list = list.slice(0, SHOW);
    el.innerHTML = list.length ? list.map(c => {
      const inCart = cart.get(c.key)?.qty || 0;
      return `<button class="pick-row${inCart ? " on" : ""}" data-key="${esc(c.key)}" title="${esc(label(c))}">
        ${c.image ? `<img src="${esc(small(c.image))}" alt="" loading="lazy">` : '<span class="noimg"></span>'}
        <span class="pr-name"><b>${esc(c.name)}</b><small>${esc(c.set)}${c.number ? " " + esc(c.number) : ""}${esc(finish(c))}${binder.has(binderId(c)) ? ' · <span class="for-trade">for trade</span>' : ""}${wished(c) ? ' · <span class="wanted">wishlist</span>' : ""}${forDecks(c) ? ` · <span class="wanted" title="${esc(forDecks(c).join(", "))}">for ${esc(forDecks(c).length === 1 ? forDecks(c)[0] : forDecks(c).length + " decks")}</span>` : ""}</small></span>
        <span class="pr-qty">${inCart ? `<b>${inCart}</b>/` : ""}${c.qty}</span>
        <span class="pr-price">${c.proxy ? "proxy" : money(c.price)}</span>
      </button>`;
    }).join("") + (more > 0 ? `<p class="sub center">${more} more: search to find them</p>` : "")
      : `<p class="sub empty">${!cards.length ? "No cards" : show === "wish" || show === "decks" || show === "want" ? "None of these are wanted" : "Nothing matches"}</p>`;
  }
  const renderTheirs = () => pickList($("theirCards"), theirs, get, $("theirQ").value, $("theirShow").value, theirBinder, myWants);
  const renderMine = () => pickList($("myCards"), mine, give, $("myQ").value, $("myShow").value, myBinder, theirWants);
  function renderCart() {
    const chips = m => m.size ? [...m.values()].map(x => `<button class="chip" data-key="${esc(x.card.key)}" title="Take one off">${x.qty > 1 ? `${x.qty}× ` : ""}${esc(x.card.name)}${esc(finish(x.card))} <span aria-hidden="true">×</span></button>`).join("") : '<span class="sub">Nothing yet</span>';
    $("cartGet").innerHTML = chips(get); $("cartGive").innerHTML = chips(give);
    $("cartGetV").textContent = get.size ? `${count(get)} card${count(get) === 1 ? "" : "s"} · ${money(total(get))}` : "";
    $("cartGiveV").textContent = give.size ? `${count(give)} card${count(give) === 1 ? "" : "s"} · ${money(total(give))}` : "";
    $("sendBtn").disabled = !withUser || (!get.size && !give.size);
    $("sendText").textContent = counterOf ? "Send counter offer" : "Send offer";
  }
  function bump(cart, cards, key, by) {
    const card = cards.find(c => c.key === key); if (!card) return;
    const n = Math.max(0, Math.min(card.qty, (cart.get(key)?.qty || 0) + by));
    if (n) cart.set(key, { card, qty: n }); else cart.delete(key);
    if (by > 0 && n === (cart.get(key)?.qty || 0) && n === card.qty && by > 0) { /* all of them picked */ }
    renderCart(); renderTheirs(); renderMine();
  }
  $("theirCards").onclick = e => { const b = e.target.closest(".pick-row"); if (b) bump(get, theirs, b.dataset.key, 1); };
  $("myCards").onclick = e => { const b = e.target.closest(".pick-row"); if (b) bump(give, mine, b.dataset.key, 1); };
  $("cartGet").onclick = e => { const b = e.target.closest(".chip"); if (b) bump(get, theirs, b.dataset.key, -1); };
  $("cartGive").onclick = e => { const b = e.target.closest(".chip"); if (b) bump(give, mine, b.dataset.key, -1); };
  $("theirQ").oninput = renderTheirs; $("theirShow").onchange = renderTheirs;
  $("myQ").oninput = renderMine; $("myShow").onchange = renderMine;
  $("clearBtn").onclick = () => { get.clear(); give.clear(); counterOf = ""; $("newTitle").textContent = "New trade"; $("note").value = ""; renderCart(); renderTheirs(); renderMine(); };

  async function loadTheirs() {
    theirs = []; theirBinder = new Set(); theirWants = noWants(); get.clear();
    $("theirTitle").textContent = withUser ? `${nameOf(withUser)}'s cards` : "Their cards";
    $("theirLink").href = withUser ? "/collection?member=" + encodeURIComponent(withUser) : "#";
    $("theirLink").hidden = !withUser;
    if (!withUser) { renderTheirs(); renderCart(); return; }
    $("theirCards").innerHTML = '<p class="sub empty">Loading…</p>';
    try {
      const [col, bin, wants] = await Promise.all([asMember("/api/collection", withUser), asMember("/api/trades", withUser).catch(() => ({ cards: [] })),
        asMember("/api/offers/wants", withUser).catch(() => ({}))]);
      theirs = col.cards || []; theirWants = wantsOf(wants);
      theirBinder = new Set((bin.cards || []).map(binderId));
    } catch (e) { toast(e.message); }
    renderTheirs(); renderMine(); renderCart();
  }
  async function loadSides() {
    try {
      const [col, bin, wants] = await Promise.all([api("/api/collection"), api("/api/trades").catch(() => ({ cards: [] })),
        api("/api/offers/wants").catch(() => ({}))]);
      mine = col.cards || []; myBinder = new Set((bin.cards || []).map(binderId)); myWants = wantsOf(wants);
    } catch (e) { toast(e.message); }
    for (const [k, x] of [...give]) { const c = mine.find(m => m.key === k); if (!c) give.delete(k); else give.set(k, { card: c, qty: Math.min(x.qty, c.qty) }); }
    renderMine(); renderCart();
    if (withUser) { const keep = new Map(get); await loadTheirs(); for (const [k, x] of keep) { const c = theirs.find(t => t.key === k); if (c) get.set(k, { card: c, qty: Math.min(x.qty, c.qty) }); } renderTheirs(); renderCart(); }
  }
  $("withPick").onchange = async () => {
    withUser = $("withPick").value; counterOf = ""; $("newTitle").textContent = "New trade";
    await loadTheirs();
  };

  async function startCounter(o) {
    if (!o) return;
    withUser = o.from; $("withPick").value = withUser;
    await loadTheirs();
    get.clear(); give.clear();
    for (const c of o.give) { const t = theirs.find(x => x.key === c.key); if (t) get.set(c.key, { card: t, qty: Math.min(c.qty, t.qty) }); }
    for (const c of o.get) { const m = mine.find(x => x.key === c.key); if (m) give.set(c.key, { card: m, qty: Math.min(c.qty, m.qty) }); }
    counterOf = o.id;
    $("newTitle").textContent = `Counter ${o.from_name}'s offer`;
    renderCart(); renderTheirs(); renderMine();
    $("newPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  $("sendBtn").onclick = async () => {
    $("sendBtn").disabled = true;
    const pack = m => Object.fromEntries([...m].map(([k, x]) => [k, x.qty]));
    try {
      state = await api("/api/offers/send", { to: withUser, get: pack(get), give: pack(give), note: $("note").value, counter_of: counterOf });
      toast(counterOf ? "Counter offer sent" : `Offer sent to ${nameOf(withUser)}`);
      get.clear(); give.clear(); counterOf = ""; $("note").value = ""; $("newTitle").textContent = "New trade";
      tab = "open"; for (const x of $("offerSeg").children) x.setAttribute("aria-pressed", x.dataset.v === "open");
      renderOffers(); renderCart(); renderTheirs(); renderMine();
    } catch (e) { toast(e.message); renderCart(); }
  };

  // Trades that would work: /api/offers/matches, one card per member.
  let found = [];
  const whyLine = c => (c.why || []).map(w => w === "wishlist" ? "wishlist" : w).join(", ");
  function matchCards(list, count) {
    if (!list.length) return '<span class="sub">Nothing yet</span>';
    return list.slice(0, 8).map(c => `<span class="off-card${c.for_trade ? " ft" : ""}" title="${esc(label(c))} · for ${esc(whyLine(c))}${c.for_trade ? " · in the trade binder" : ""}">${c.image ? `<img src="${esc(small(c.image))}" alt="" loading="lazy">` : ""}<span>${c.qty > 1 ? `<b>${c.qty}×</b> ` : ""}${esc(c.name)}<small>${c.set ? esc(c.set) + esc(finish(c)) + " · " : ""}${money(c.price)} · ${esc(whyLine(c))}</small></span></span>`).join("")
      + (count > 8 ? `<span class="sub more">and ${count - 8} more</span>` : "");
  }
  function renderMatches() {
    $("matchPanel").hidden = !found.length;
    $("matches").innerHTML = found.map(m => `<article class="offer trade-match" data-user="${esc(m.username)}">
        <div class="offer-head"><span>With <b>${esc(m.name)}</b>${m.where ? ` <small class="sub">${esc(m.where)}${m.near_words ? " · " + esc(m.near_words) : ""}</small>` : ""}</span>${m.get.length && m.give.length ? '<span class="pill st-accepted">Good for both</span>' : ""}</div>
        <div class="offer-sides">
          <div><span class="label">You could get · ${money(m.get_value)}</span><div class="off-cards">${matchCards(m.get, m.get_count)}</div></div>
          <div><span class="label">You could give · ${money(m.give_value)}</span><div class="off-cards">${matchCards(m.give, m.give_count)}</div></div>
        </div>
        <div class="offer-acts"><button class="btn primary" data-act="start">Start this trade</button></div>
      </article>`).join("");
  }
  async function loadMatches() {
    try { found = (await api("/api/offers/matches")).matches || []; } catch { found = []; }
    renderMatches();
  }
  $("matches").onclick = async e => {
    const art = e.target.closest(".trade-match"); if (!art || !e.target.closest("[data-act=start]")) return;
    const m = found.find(x => x.username === art.dataset.user); if (!m) return;
    withUser = m.username; $("withPick").value = withUser; counterOf = ""; $("newTitle").textContent = `Trade with ${m.name}`;
    await loadTheirs();
    get.clear(); give.clear();
    for (const c of m.get) { const t = theirs.find(x => x.key === c.key); if (t) get.set(c.key, { card: t, qty: Math.min(c.qty, t.qty) }); }
    for (const c of m.give) { const mc = mine.find(x => x.key === c.key); if (mc) give.set(c.key, { card: mc, qty: Math.min(c.qty, mc.qty) }); }
    renderCart(); renderTheirs(); renderMine();
    $("newPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  };

  async function start() {
    try { state = await api("/api/offers"); } catch (e) { toast(e.message); return; }
    if (!state.accounts) {
      $("noAccounts").hidden = false; $("offersPanel").hidden = true; $("newPanel").hidden = true;
      return;
    }
    if (state.guest) {
      $("noAccounts").textContent = "Trading here is between members who know each other. Ask whoever runs this SortR to let you in. Your own cards for trade are on the Collection page.";
      $("noAccounts").hidden = false; $("offersPanel").hidden = true; $("newPanel").hidden = true;
      return;
    }
    $("withPick").innerHTML = '<option value="">Pick a member</option>' +
      state.members.map(m => `<option value="${esc(m.username)}">${esc(m.name)}${m.name !== m.username ? ` (${esc(m.username)})` : ""}${m.where ? ` · ${esc(m.where)}` : ""}</option>`).join("");
    renderOffers();
    loadMatches();
    await loadSides();
    const counter = params.get("counter"), want = (params.get("with") || "").toLowerCase();
    if (["binder", "wish", "decks", "want"].includes(params.get("show"))) { $("theirShow").value = params.get("show"); renderTheirs(); }
    if (counter) return startCounter(state.offers.find(o => o.id === counter && o.status === "open" && !o.mine));
    if (want && state.members.some(m => m.username === want)) {
      withUser = want; $("withPick").value = want;
      await loadTheirs();
      for (const k of (params.get("want") || "").split(",").filter(Boolean)) bump(get, theirs, k, 1);
      if (get.size) $("newPanel").scrollIntoView({ block: "start" });
    }
  }
  start();
})();
