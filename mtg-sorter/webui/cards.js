// Card lookup: every card, with Canadian prices, what you own and which decks it fits.
(() => {
  const { $, esc, toast, api } = MTG;
  const V = VAULT, { S, norm, cad } = V;
  const PAGE = 60;                                  // cards shown at a time; more come as you scroll
  const k = { colors: new Set(), gc: false, noGc: false, noBan: true, cmd: false, role: "", limit: PAGE, sel: null, list: false };
  const notCmd = c => c.x ? ` <span class="badge">${c.new ? `Out ${esc(c.new)}` : "Not for Commander"}</span>` : "";
  let last = [], numberHits = null, numberQ = "";

  // ---------- search ----------
  function parseQuery(raw) {
    const terms = [], words = []; const re = /(-?)(\w+)(:|<=|>=|<|>|=)("[^"]*"|\S+)|("[^"]*")|(\S+)/g; let m;
    while ((m = re.exec(raw))) {
      if (m[2]) terms.push({ neg: m[1] === "-", key: m[2].toLowerCase(), op: m[3], val: m[4].replace(/^"|"$/g, "").toLowerCase() });
      else words.push((m[5] || m[6]).replace(/^"|"$/g, ""));
    }
    return { terms, name: norm(words.join(" ")) };
  }
  const numberQuery = window.SortRFind.number;      // "FRA 419": a printing search, answered by Scryfall
  // Names are matched by find.js (typos forgiven, words in any order), over every card, most played first.
  let names = null;
  function byName(q) {
    names ||= window.SortRFind.index([...S.cards].sort((a, b) => (a.e || 1e6) - (b.e || 1e6)).concat(S.others || []), c => c.n);
    return new Map(window.SortRFind.search(names, q).map(h => [h.it, h]));
  }
  const RAR = { c: "c", common: "c", u: "u", uncommon: "u", r: "r", rare: "r", m: "m", mythic: "m" };
  const cmp = (a, op, b) => op === "<" ? a < b : op === "<=" ? a <= b : op === ">" ? a > b : op === ">=" ? a >= b : a === b;
  function termOk(c, t) {
    const v = t.val; let ok;
    switch (t.key) {
      case "t": case "type": ok = norm(c.t).includes(v); break;
      case "o": case "oracle": case "text": ok = norm(c.o).includes(v); break;
      case "c": case "id": case "ci": case "color": { const allow = new Set(v.toUpperCase().replace(/[^WUBRGC]/g, "")); ok = allow.has("C") && allow.size === 1 ? c.ci === "" : [...c.ci].every(x => allow.has(x)); break; }
      case "mv": case "cmc": ok = cmp(c.v, t.op === ":" ? "=" : t.op, +v); break;
      case "pow": case "power": { const n = parseInt((c.pt || "").split("/")[0], 10); ok = !isNaN(n) && cmp(n, t.op === ":" ? "=" : t.op, +v); break; }
      case "tou": case "toughness": { const n = parseInt((c.pt || "").split("/")[1], 10); ok = !isNaN(n) && cmp(n, t.op === ":" ? "=" : t.op, +v); break; }
      case "r": case "rarity": ok = c.r === RAR[v]; break;
      case "price": case "p": { const p = V.priceOf(c.n); ok = p != null && cmp(p, t.op === ":" ? "<=" : t.op, +v); break; }
      case "is": ok = v === "commander" ? V.isCommander(c) : v === "gc" ? !!c.gc : v === "banned" ? !!c.b : V.ROLEF[v] ? V.ROLEF[v](c) : true; break;
      case "own": ok = (V.ownedQty(c.n) > 0) === ["yes", "y", "true"].includes(v); break;
      default: ok = c._k.includes(norm(t.key + t.op + t.val));
    }
    return t.neg ? !ok : ok;
  }
  const num = id => $(id).value === "" ? null : +$(id).value;
  function matches() {
    if (!S.cards) return [];
    const pq = parseQuery($("kQ").value), q = pq.name;
    const tx = norm($("kText").value), ty = norm($("kType").value), mv = num("kMv"), mvMin = num("kMvMin"), pmax = num("kPmax"), pow = num("kPow");
    const own = $("kOwn").value, kind = $("kKind").value, rar = $("kRar").value, stock = $("kStock").value;
    let allow = null; const fd = $("kFor").value;
    if (fd) { const d = S.decks.find(x => x.id === fd); const ci = d && V.cmdCI(d); if (ci) allow = ci; }
    else if (k.colors.size) allow = new Set([...k.colors].filter(x => x !== "C"));
    const role = k.role && V.ROLEF[k.role]; const out = [];
    const hits = q ? byName(q) : null; k.typo = !!q && hits.size > 0 && ![...hits.values()].some(h => !h.close);
    for (const c of [...S.cards, ...(S.others || [])]) {
      const hit = hits && hits.get(c);
      if (hits && !hit) continue;
      if (c.x && (k.onlyCmd || k.cmd || allow)) continue;
      if (pq.terms.length && !pq.terms.every(t => termOk(c, t))) continue;
      if (role && !role(c)) continue;
      if (tx && !norm(c.o).includes(tx)) continue;
      if (ty && !norm(c.t).includes(ty)) continue;
      if (mv != null && c.v > mv) continue;
      if (mvMin != null && c.v < mvMin) continue;
      if (allow && ![...c.ci].every(x => allow.has(x))) continue;
      if (k.gc && !c.gc) continue;
      if (k.noGc && c.gc) continue;
      if (k.noBan && c.b && !(hit && hit.good)) continue;      // (a banned card asked for by name still shows)
      if (kind && !c.t.split(" // ")[0].includes(kind)) continue;
      if (rar && c.r !== rar) continue;
      if (pow != null) { const pw = parseInt((c.pt || "").split("/")[0], 10); if (isNaN(pw) || pw < pow) continue; }
      if (k.cmd && !V.isCommander(c)) continue;
      if (pmax != null || stock) { const pi = V.priceInfo(c.n); if (pmax != null && (!pi || pi.p > pmax)) continue; if (stock && !(pi && pi.inStock)) continue; }
      if (own) { const h = V.ownedQty(c.n) > 0; if (own === "y" && !h) continue; if (own === "n" && h) continue; }
      out.push(c);
    }
    const s = $("kSort").value, rank = c => c.e || 1e6;
    if (q && s === "pop") out.sort((a, b) => hits.get(b).s - hits.get(a).s);
    else if (s === "pop") out.sort((a, b) => rank(a) - rank(b));
    else if (s === "name") out.sort((a, b) => a.n.localeCompare(b.n));
    else if (s === "price") out.sort((a, b) => (V.priceOf(a.n) ?? 1e9) - (V.priceOf(b.n) ?? 1e9));
    else if (s === "priced") out.sort((a, b) => (V.priceOf(b.n) ?? -1) - (V.priceOf(a.n) ?? -1));
    else out.sort((a, b) => a.v - b.v || a.n.localeCompare(b.n));
    return out;
  }
  function filterCount() {
    let n = ["kText", "kType", "kRar", "kMvMin", "kMv", "kPmax", "kPow", "kStock", "kFor"].filter(id => $(id).value).length + (k.role ? 1 : 0);
    for (const key of ["cmd", "gc", "noGc", "onlyCmd"]) if (k[key]) n++;
    return n + (k.noBan ? 0 : 1);
  }

  // ---------- results ----------
  // A card in the list: its picture with the price and how many you have, or one line of the plain list.
  function row(c, print) {
    const h = V.ownedQty(c.n), img = print?.image || V.pic(c), price = print ? print.price : V.priceInfo(c.n) ? V.money(V.priceInfo(c.n)) : "";
    const marks = `${c.gc ? '<span class="badge warn">Game Changer</span>' : ""}${c.b ? '<span class="badge bad">Banned</span>' : ""}${notCmd(c)}`, on = k.sel === c.n;
    if (k.list) return `<button class="result" data-card="${esc(c.n)}" aria-current="${on}"><img src="${esc(print?.thumb || V.pic(c, "thumb"))}" alt="" loading="lazy">
      <span class="nm"><b data-raw>${esc(c.n)}</b> ${marks}${h ? ` <span class="badge good">Own ${h}</span>` : ""}</span><span class="pr">${V.mana(c.m)}</span>
      <span class="tl">${print ? print.text : `${esc(c.t)}${c.pt ? " · " + esc(c.pt) : ""}`}</span><span class="cost">${price}</span></button>`;
    return `<button class="tile" data-card="${esc(c.n)}" aria-current="${on}" title="${esc(c.n)}"><span class="art"><span class="noimg">${esc(c.n)}</span><img src="${esc(img)}" alt="" loading="lazy"></span>
      ${print ? print.mine ? '<span class="have">You own this one</span>' : "" : h ? `<span class="have">Own ${h}</span>` : ""}<b data-raw>${esc(c.n)}</b>${print ? `<span>${print.text}</span>` : ""}${price ? `<span><em>${price}</em></span>` : ""}${marks ? `<span class="marks">${marks}</span>` : ""}</button>`;
  }
  // A picture that doesn't come leaves the card's name in its place.
  $("kResults").addEventListener("error", e => { if (e.target.matches("img")) e.target.remove(); }, true);
  $("kDetail").addEventListener("error", e => { if (e.target.matches("img")) e.target.style.visibility = "hidden"; }, true);
  async function render() {
    if (!$("kRoles").innerHTML) $("kRoles").innerHTML = '<span class="sub">Find by job:</span>' + V.ROLES.map(([key, label]) => `<button class="chip" data-role="${key}" aria-pressed="false">${label}</button>`).join("");
    for (const b of document.querySelectorAll("[data-role]")) b.setAttribute("aria-pressed", k.role === b.dataset.role);
    $("kReset").hidden = !$("kQ").value.trim() && !filterCount() && !k.colors.size && !$("kKind").value && !$("kOwn").value;
    const fc = filterCount(); $("kMoreCount").textContent = fc ? `(${fc} on)` : "";
    renderRecent();
    $("kResults").classList.toggle("list", k.list);
    for (const b of $("kView").children) b.setAttribute("aria-pressed", (b.dataset.v === "list") === k.list);
    if (!S.cards) return;
    const nq = numberQuery($("kQ").value);
    if (nq) return renderNumber(nq);
    const list = matches(); last = list;
    const shown = Math.min(list.length, k.limit), browsing = !$("kQ").value.trim() && !filterCount() && !k.colors.size && !$("kKind").value && !$("kOwn").value && $("kSort").value === "pop";
    $("kSummary").innerHTML = k.typo && list.length ? "No card has that name. Did you mean:" : browsing ? "The most played cards. Type a name to find any other." : `<b>${list.length.toLocaleString()}</b> ${list.length === 1 ? "card matches" : "cards match"}`;
    $("kResults").innerHTML = list.length ? list.slice(0, shown).map(c => row(c)).join("") : '<p class="results-empty">No cards match. Loosen a filter, or press Clear filters.</p>';
    $("kMoreRes").hidden = list.length <= shown;
  }
  async function renderNumber(nq) {
    const key = `${nq.set}|${nq.cn}`;
    if (numberQ !== key) {
      numberQ = key; numberHits = null;
      $("kSummary").textContent = "Looking up that number…";
      try { numberHits = await api(`/api/cards/number?set=${encodeURIComponent(nq.set)}&cn=${encodeURIComponent(nq.cn)}`); }
      catch (e) { numberHits = { cards: [], error: e.message }; }
      if (numberQ !== key) return;
    }
    if (!numberHits) return;
    const hits = numberHits.cards || [];
    last = hits.map(h => V.lookup(h.name)).filter(Boolean);
    $("kSummary").innerHTML = numberHits.error ? esc(numberHits.error) : `<b>${hits.length}</b> ${hits.length === 1 ? "printing matches" : "printings match"} ${esc((nq.set || "").toUpperCase())} ${nq.cn ? "#" + esc(nq.cn) : ""}`;
    $("kResults").innerHTML = hits.length ? hits.slice(0, 200).map(h => {
      const c = V.lookup(h.name) || { n: h.name, m: "", t: "", o: "", ci: "" };
      // This printing's own store price only: never the price of another printing of the card.
      const reg = S.caPr && S.caPr.get(`${h.name}|${h.set}|${h.number}|0`), foil = S.caPr && S.caPr.get(`${h.name}|${h.set}|${h.number}|1`);
      const exact = reg || foil, foilNote = !reg && foil ? " foil" : "", at = size => V.pic({ i: h.id, n: h.name }, size);
      return row(c, { image: at("grid"), thumb: at("thumb"), text: `${esc(h.set)} #${esc(h.number)} · ${esc(h.set_name)}`,
        mine: V.copiesOf(h.name).some(x => x.set === h.set && String(x.number) === String(h.number)),
        price: exact ? cad(exact[0]) + foilNote + " at " + esc(exact[2]) : '<span class="muted" title="The weekly price check has no store price for this printing">no store price for this printing</span>' });
    }).join("") : '<p class="results-empty">No printing has that number. Try the set code too, like FRA 419.</p>';
    $("kMoreRes").hidden = true;
  }
  function recent() { try { return JSON.parse(localStorage.getItem("mtg-cards-recent") || "[]"); } catch (e) { return []; } }
  function renderRecent() { const r = $("kQ").value.trim() ? [] : recent(); $("kRecent").innerHTML = r.length ? '<span class="sub">Recently viewed</span>' + r.map(n => `<button class="mini" data-card="${esc(n)}">${esc(n)}</button>`).join("") : ""; }
  function pushRecent(n) { try { localStorage.setItem("mtg-cards-recent", JSON.stringify([n, ...recent().filter(x => x !== n)].slice(0, 8))); } catch (e) { } }

  // ---------- one card ----------
  function similar(c) {
    const roles = V.ROLES.filter(([, , f]) => f(c)).map(r => r[2]), kind = V.typeOf(c);
    const sub = (c.t.split(" — ")[1] || "").split(" // ")[0].split(" ").filter(Boolean); const out = [];
    for (const x of S.cards) {
      if (x === c || x.b || V.typeOf(x) !== kind) continue;
      if (c.ci && ![...x.ci].every(y => c.ci.includes(y))) continue;
      if (!roles.some(f => f(x)) && !(sub.length && sub.some(w => x.t.includes(w)))) continue;
      if (Math.abs(x.v - c.v) > 2) continue;
      out.push(x);
    }
    return out.sort((a, b) => (a.e || 1e6) - (b.e || 1e6)).slice(0, 8);
  }
  function fits(c) {
    return S.decks.filter(d => { const ci = V.cmdCI(d); return ci && [...c.ci].every(x => ci.has(x)) && !d.list.some(x => norm(x[0]) === c._k) && !V.cmds(d).some(n => norm(n) === c._k); });
  }
  // The card opens beside the list, or over the whole screen on a phone. Going back closes it.
  const address = () => { const u = new URLSearchParams(), q = $("kQ").value.trim(); if (q) u.set("q", q); if (k.sel) u.set("card", k.sel); return "/cards" + (String(u) ? "?" + u : ""); };
  const small = () => matchMedia("(max-width: 1000px)").matches;
  function hide() {
    k.sel = null; $("kDetail").hidden = true; $("kDetail").innerHTML = ""; $("kLookup").classList.remove("open"); document.documentElement.classList.remove("card-open");
    for (const b of document.querySelectorAll("#kResults [data-card]")) b.setAttribute("aria-current", false);
  }
  function close() { if (!k.sel) return; if (history.state?.card) history.back(); else { hide(); history.replaceState(null, "", address()); } }
  addEventListener("popstate", () => { const n = new URLSearchParams(location.search).get("card"); if (n) show(n, true); else { hide(); history.replaceState(null, "", address()); } });
  function show(name, there) {
    const c = V.lookup(name); const el = $("kDetail"), was = k.sel;
    if (!c) { toast(`${name} isn't in the card database. It may be a token, or too new.`); return; }
    k.sel = c.n; pushRecent(c.n); renderRecent();
    if (!there) { if (was) history.replaceState(history.state, "", address()); else history.pushState({ card: true }, "", address()); }
    el.hidden = false; $("kLookup").classList.add("open"); document.documentElement.classList.add("card-open");
    const h = V.ownedQty(c.n), ds = V.deckIndex().get(c._k), copies = V.copiesOf(c.n), fit = fits(c);
    el.innerHTML = `<div class="detail-bar"><button class="btn ghost" id="kClose">${small() ? "Back to the cards" : "Close"}</button>${c.f ? '<button class="btn ghost" id="kTurn">Turn it over</button>' : ""}</div>
      <img class="card-img" id="kPic" src="${esc(V.pic(c, "display"))}" alt="${esc(c.n)}">
      <h2 data-raw>${esc(c.n)}</h2>
      <p class="type">${V.mana(c.m)} ${esc(c.t)}${c.pt ? " · " + esc(c.pt) : ""}${c.l ? " · Loyalty " + esc(c.l) : ""}</p>
      <div class="badges">${c.gc ? '<span class="badge warn">Game Changer</span>' : ""}${c.b ? '<span class="badge bad">Banned in Commander</span>' : ""}${notCmd(c)}<span class="badge">Colors ${V.pips(c.ci)}</span>${c.e ? `<span class="badge">EDHREC rank ${c.e.toLocaleString()}</span>` : ""}</div>
      <p class="oracle">${V.mana(c.o)}</p>
      <div class="add-row">
        ${S.decks.length ? `<span class="pair"><select id="kAddDeck" aria-label="Deck">${S.decks.map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("")}</select><button class="btn ghost" id="kAddBtn">Add to deck</button></span>` : ""}
        <span class="pair"><label class="price-range">Up to <span class="cur-sym">$</span><input id="kWishMax" type="number" step="0.5" min="0" placeholder="any"></label><button class="btn ghost" id="kWishBtn">Add to wishlist</button></span>
      </div>
      ${V.storeTable(c.n)}
      <p class="facts-line">${h ? `<b>You own ${h}</b>` : "You don't own this"}${V.trend(c.n) ? " · this week " + V.trend(c.n) : ""}${ds ? ` · In ${[...ds].map(x => `<span class="badge">${esc(x)}</span>`).join(" ")}` : ""}</p>
      ${copies.length ? `<h4>Your copies</h4><div class="minis">${copies.map(x => `<span class="mini">${x.qty}x ${esc(x.set)} ${esc(x.number)}${x.foil ? " foil" : ""} · ${cad(x.price)}${x.bin != null && x.sorted_into ? " · bin " + esc(x.sorted_into) : ""}</span>`).join("")}<a class="mini" href="/collection?q=${encodeURIComponent(c.n)}">See in your collection</a></div>` : ""}
      <h4>Printings</h4><div class="minis" id="kPrints"><button class="mini" id="kPrintsBtn">Show every printing</button></div>
      <h4>Rulings</h4><div id="kRules"><button class="mini" id="kRulesBtn">Show the official rulings</button></div>
      ${fit.length ? `<h4>Fits these decks</h4><div class="minis">${fit.map(d => `<button class="mini" data-addto="${esc(d.id)}">+ Add to ${esc(d.name)}</button>`).join("")}</div>` : ""}
      <h4>Jobs</h4><div class="minis">${V.ROLES.filter(([, , f]) => f(c)).map(([key, label]) => `<button class="mini" data-role-go="${key}">${label}</button>`).join("") || '<span class="sub">No common job found in its text.</span>'}</div>
      <h4>Similar cards</h4><div class="prints">${similar(c).map(x => `<button class="tile" data-card="${esc(x.n)}" title="${esc(x.n)}"><span class="art"><img src="${esc(V.pic(x))}" alt="" loading="lazy"></span><b data-raw>${esc(x.n)}</b><span><em>${V.money(V.priceInfo(x.n))}</em></span></button>`).join("") || '<span class="sub">None close enough.</span>'}</div>
      <p class="sub"><a href="https://scryfall.com/search?q=${encodeURIComponent('!"' + c.n + '"')}" target="_blank" rel="noopener">See it on Scryfall</a> · <a href="https://edhrec.com/cards/${encodeURIComponent(c.n.split(" // ")[0].toLowerCase().replace(/[^a-z0-9 -]/g, "").replace(/\s+/g, "-"))}" target="_blank" rel="noopener">EDHREC</a></p>`;
    el.scrollTop = 0;
    for (const b of document.querySelectorAll("#kResults [data-card]")) { b.setAttribute("aria-current", b.dataset.card === c.n); if (!was && !small() && b.dataset.card === c.n) b.scrollIntoView({ block: "nearest" }); }
    $("kClose").onclick = close;
    if (small()) $("kClose").focus({ preventScroll: true });
    if (c.f) $("kTurn").onclick = () => { k.back = !k.back; $("kPic").style.visibility = ""; $("kPic").src = V.pic(c, "display", k.back ? "back" : "front"); };
    k.back = false;
    KEYWORDS.light(el.querySelector(".oracle"));
    if ($("kAddBtn")) $("kAddBtn").onclick = () => addToDeck($("kAddDeck").value, c.n);
    $("kWishBtn").onclick = () => api("/api/wishlist/add", { name: c.n, target: $("kWishMax").value }).then(() => toast(`Added ${c.n} to your wishlist`), e => toast(e.message));
    $("kRulesBtn").onclick = async () => {
      $("kRules").innerHTML = '<span class="sub">Asking Scryfall…</span>';
      const out = await api("/api/cards/rulings?name=" + encodeURIComponent(c.n)).catch(e => ({ error: e.message || "Couldn't reach Scryfall" }));
      if (k.sel !== c.n || !$("kRules")) return;   // another card was opened meanwhile
      const day = d => { const t = new Date(d + "T12:00:00"); return isNaN(t) ? esc(d) : t.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }); };
      $("kRules").innerHTML = out.error ? `<span class="sub">${esc(out.error)}</span>`
        : out.rulings.length ? `<ul class="rulings">${out.rulings.map(r => `<li><p>${V.mana(r.text)}</p><small>${day(r.date)} · ${esc(r.by)}</small></li>`).join("")}</ul>`
          : '<span class="sub">No rulings for this card: it works the way it reads.</span>';
    };
    $("kPrintsBtn").onclick = async () => {
      $("kPrints").innerHTML = '<span class="sub">Asking Scryfall…</span>';
      const list = await api("/api/printings?name=" + encodeURIComponent(c.n)).catch(() => []);
      const mine = new Set(copies.map(x => `${x.set}|${x.number}`));
      $("kPrints").innerHTML = list.length ? `<div class="prints">${list.slice(0, 80).map(p => `<button class="tile${mine.has(`${p.set}|${p.number}`) ? " on" : ""}" data-print="${esc(p.id)}" title="${esc(p.set_name)}"><span class="art"><img src="${esc(V.pic({ i: p.id, n: c.n }))}" alt="" loading="lazy"></span><b>${esc(p.set)} #${esc(p.number)}</b><span><em>${cad(p.price)}</em></span></button>`).join("")}</div>` + (list.length > 80 ? `<span class="sub">and ${list.length - 80} more</span>` : "") + '<span class="sub">Highlighted: ones you own. Prices are Canadian when the store check has them.</span>'
        : '<span class="sub">Couldn\'t reach Scryfall.</span>';
    };
  }
  // Adds one line to the deck's latest saved list (fetched again, so edits made since this
  // page opened aren't lost), and leaves the rest of the list as it was.
  async function addToDeck(id, name) {
    try {
      await V.loadDecks();
      const d = S.decks.find(x => x.id === id); if (!d) return toast("That deck isn't saved any more");
      const c = V.lookup(name), nm = c ? c.n : name;
      const ex = d.list.find(x => norm(x[0]) === norm(nm));
      if ((ex || V.cmds(d).some(n => norm(n) === norm(nm))) && !V.BASICS.has(norm(nm)) && !(c && /any number of cards named/i.test(c.o))) return toast(`${nm} is already in ${d.name}`);
      await api("/api/decks/save", { id: d.id, name: d.name, text: V.editDeckText(d.text, [{ add: ex ? ex[0] : nm }]) });
      await V.loadDecks().catch(() => null);
      toast(`Added ${nm} to ${d.name}`); if (k.sel) show(k.sel);
    } catch (e) { toast(e.message); }
  }

  // ---------- events ----------
  document.addEventListener("click", e => {
    const card = e.target.closest("[data-card]"); if (card) { if (card.dataset.card === k.sel && card.closest("#kResults")) close(); else show(card.dataset.card); return; }
    const pr = e.target.closest("[data-print]"); if (pr) { $("kPic").style.visibility = ""; $("kPic").src = V.pic({ i: pr.dataset.print, n: k.sel }, "display"); $("kDetail").scrollTo({ top: 0, behavior: "smooth" }); return; }
    const ro = e.target.closest("[data-role]"); if (ro) { k.role = k.role === ro.dataset.role ? "" : ro.dataset.role; k.limit = PAGE; render(); return; }
    const rg = e.target.closest("[data-role-go]"); if (rg) { k.role = rg.dataset.roleGo; k.limit = PAGE; $("kMore").open = true; if (small()) close(); render(); $("kResults").scrollIntoView({ block: "start" }); return; }
    const at = e.target.closest("[data-addto]"); if (at && k.sel) { addToDeck(at.dataset.addto, k.sel); return; }
  });
  let t; for (const id of ["kQ", "kText", "kType", "kMv", "kMvMin", "kOwn", "kSort", "kFor", "kKind", "kRar", "kPmax", "kPow", "kStock"]) $(id).addEventListener("input", () => { clearTimeout(t); k.limit = PAGE; t = setTimeout(render, 150); });
  for (const [id, key] of [["kCmd", "cmd"], ["kGc", "gc"], ["kNoGc", "noGc"], ["kNoBan", "noBan"], ["kOnlyCmd", "onlyCmd"]]) $(id).onclick = () => { k[key] = !k[key]; $(id).setAttribute("aria-pressed", k[key]); render(); };
  $("kColors").innerHTML = ["W", "U", "B", "R", "G", "C"].map(c => `<button class="chip" data-c="${c}" aria-pressed="false" title="${{ W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", C: "Colorless" }[c]}"><span class="pip ${c}">${c}</span></button>`).join("");
  $("kColors").onclick = e => { const b = e.target.closest("[data-c]"); if (!b) return; const c = b.dataset.c; k.colors.has(c) ? k.colors.delete(c) : k.colors.add(c); b.setAttribute("aria-pressed", k.colors.has(c)); render(); };
  // The next cards, added below the ones already there; they come by themselves on the way down.
  function more() {
    if ($("kMoreRes").hidden) return;
    $("kResults").insertAdjacentHTML("beforeend", last.slice(k.limit, k.limit + PAGE).map(c => row(c)).join(""));
    k.limit += PAGE; $("kMoreRes").hidden = last.length <= k.limit;
  }
  $("kMoreRes").onclick = more;
  new IntersectionObserver(x => { if (x[0].isIntersecting) more(); }, { rootMargin: "900px" }).observe($("kMoreRes"));
  $("kView").onclick = e => { const b = e.target.closest("[data-v]"); if (!b) return; k.list = b.dataset.v === "list"; try { localStorage.setItem("mtg-cards-list", k.list ? "1" : ""); } catch (err) { } render(); };
  try { k.list = !!localStorage.getItem("mtg-cards-list"); } catch (e) { }
  document.addEventListener("keydown", e => { if (e.key === "Escape" && k.sel && !e.defaultPrevented) close(); });
  $("kHelpBtn").onclick = () => { $("kHelp").hidden = !$("kHelp").hidden; $("kHelpBtn").setAttribute("aria-expanded", !$("kHelp").hidden); };
  $("kRandom").onclick = () => { const pool = last.length ? last : S.cards || []; const c = pool[Math.floor(Math.random() * pool.length)]; if (c) show(c.n); };
  $("kQ").onkeydown = e => { if (e.key === "Enter" && last[0]) show(last[0].n); };
  $("kReset").onclick = () => {
    k.role = ""; k.limit = PAGE; k.colors.clear();
    for (const id of ["kQ", "kText", "kType", "kMv", "kMvMin", "kPmax", "kPow", "kOwn", "kKind", "kRar", "kStock", "kFor"]) $(id).value = "";
    for (const b of $("kColors").children) b.setAttribute("aria-pressed", "false");
    for (const [id, key, v] of [["kGc", "gc", false], ["kCmd", "cmd", false], ["kNoGc", "noGc", false], ["kNoBan", "noBan", true], ["kOnlyCmd", "onlyCmd", false]]) { k[key] = v; $(id).setAttribute("aria-pressed", v); }
    render();
  };

  // ---------- start ----------
  (async () => {
    const params = new URLSearchParams(location.search);
    if (params.get("q")) $("kQ").value = params.get("q");
    await Promise.all([V.loadPrices(), V.loadOwned().catch(() => []), V.loadDecks().catch(() => [])]);
    $("kFor").innerHTML = '<option value="">Fits any deck</option>' + S.decks.filter(d => d.commander).map(d => `<option value="${esc(d.id)}">Fits ${esc(d.name)}</option>`).join("");
    await V.loadCards((text, pct) => { $("kSummary").textContent = pct != null ? `${text}, ${pct}%` : text; });
    $("kStatus").textContent = S.cards ? `${(S.cards.length + (S.others || []).length).toLocaleString()} cards${S.caDate ? ` · Canadian Near Mint prices from ${S.caDate} (Face to Face Games first, then 401 Games, The Mythic Store, Hobbiesville, and the Montreal stores Card Brawlers and L'Univers de la Carte)${window.sortrCurrency && window.sortrCurrency !== "CAD" ? `, shown in ${window.sortrCurrency}` : ""}` : ""}` : "";
    if (params.get("card") && !params.get("q")) $("kQ").value = params.get("card");
    render();
    if (params.get("card")) show(params.get("card"), true);
  })().catch(e => toast(e.message));
})();
