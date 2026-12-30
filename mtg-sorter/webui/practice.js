// The Practice tab of the open deck (Decks page): play the deck by yourself. Draw a hand
// (with the odds and mulligans), then play it out: lands, spells, tapping, counters, tokens,
// the graveyard, exile, the commander and its tax, turn after turn, with an undo for everything.
(() => {
  const { $, esc, toast, api } = MTG, V = VAULT, { norm } = V;
  const ZONES = { hand: "Hand", bf: "Battlefield", gy: "Graveyard", ex: "Exile", cmd: "Command zone", lib: "Library" };
  let g = null, past = [], sel = null, look = null, deckKey = "", tokens = null, tokenKey = "", nextId = 1;

  const shuffle = a => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const comb = (n, k) => { if (k < 0 || k > n) return 0; let r = 1; for (let i = 1; i <= k; i++) r = r * (n - k + i) / i; return r; };
  const deck = () => V.parseDeck($("deckText").value);
  const library = d => d.list.flatMap(([n, q]) => Array(q).fill(n));
  const front = c => c ? c.t.split(" // ")[0] : "";
  const isLand = n => { const c = V.lookup(n); return c ? /Land/.test(front(c)) : V.BASICS.has(norm(n)); };
  const goesAway = n => /Instant|Sorcery/.test(front(V.lookup(n)));
  const named = n => `https://api.scryfall.com/cards/named?exact=${encodeURIComponent(n.split(" // ")[0]).replace(/'/g, "%27")}&format=image&version=grid`;
  const pic = c => c.token ? c.pic : window.DECKS?.picture?.(c.n) || named(c.n);
  const card = (n, more = {}) => ({ id: nextId++, n, tap: false, c: 0, ...more });

  // ---------- the game ----------
  // Commander is played with more than two, where the first mulligan is free.
  const owe = () => Math.max(0, g.mulls - (g.free ? 1 : 0));
  function start(mulls = 0) {
    const d = deck(), lib = shuffle(library(d)).map(n => card(n)), leads = V.cmds(d);
    if (!lib.length) return toast("Add some cards to the deck first");
    g = { lib, hand: lib.splice(0, 7), bf: [], gy: [], ex: [], cmd: leads.map(n => card(n, { lead: true, cast: 0 })), mulls, free: leads.length > 0, keep: false, bottom: [], turn: 0, land: 0, life: leads.length ? 40 : 20, foe: leads.length ? 40 : 20 };
    past = []; sel = look = null; draw();
  }
  // Every change goes through here, so Undo always has the board as it was.
  function step(change) {
    past.push(JSON.stringify(g)); if (past.length > 80) past.shift();
    change(); draw();
  }
  function undo() { const was = past.pop(); if (!was) return; g = JSON.parse(was); sel = null; if (look && !g[look].length) look = null; draw(); }
  const where = id => Object.keys(ZONES).find(z => g[z].some(c => c.id === id));
  const find = id => { const z = where(id); return z && g[z].find(c => c.id === id); };
  function move(id, to, bottom) {
    const from = where(id); if (!from) return;
    const c = g[from].splice(g[from].findIndex(x => x.id === id), 1)[0];
    if (from === "bf" && to !== "bf") { c.tap = false; c.c = 0; if (c.token) return; }        // a token that leaves is gone
    if (to === "lib") bottom ? g.lib.push(c) : g.lib.unshift(c); else g[to].push(c);
  }
  function play(id) {
    const c = find(id), from = where(id); if (!c) return;
    step(() => {
      if (from === "cmd") c.cast++;
      if (from === "hand" && isLand(c.n)) g.land++;
      move(id, goesAway(c.n) ? "gy" : "bf");
    });
    if (from === "hand" && isLand(c.n) && g.land === 2) toast("That’s your second land this turn");
  }
  const drawCard = () => { if (g.lib.length) g.hand.push(g.lib.shift()); };
  function nextTurn() {
    step(() => {
      g.turn++; g.land = 0;
      for (const c of g.bf) c.tap = false;
      if (g.turn > 1 || g.free) drawCard();        // in Commander everyone draws on turn one
    });
  }
  function keep() {
    if (g.bottom.length < owe()) return toast(`Pick ${owe() - g.bottom.length} more to put on the bottom`);
    step(() => { for (const id of g.bottom) move(id, "lib", true); g.bottom = []; g.keep = true; });
    nextTurn(); past.pop();
  }

  // ---------- drawing it ----------
  function face(c, more = "") {
    const src = pic(c), k = V.lookup(c.n), on = sel === c.id || g.bottom.includes(c.id);
    const words = `<span class="pg-words"><b>${esc(c.n)}</b><small>${esc(c.pt || (k ? front(k) : ""))}</small></span>`;
    return `<button type="button" class="pg-card${c.tap ? " tapped" : ""}" data-card="${c.id}" aria-pressed="${on}" title="${esc(c.n)}">${src ? `<img src="${esc(src.replace("version=grid", "version=thumb"))}" srcset="${esc(src.replace("version=grid", "version=thumb"))} 146w, ${esc(src)} 488w" sizes="120px" alt="${esc(c.n)}">` : words}${c.c ? `<i class="pg-n">${c.c > 0 ? "+" : ""}${c.c}</i>` : ""}${c.token ? '<i class="pg-t">Token</i>' : ""}${more}</button>`;
  }
  const act = (label, name, id, cls = "ghost") => `<button type="button" class="btn ${cls}" data-act="${name}"${id != null ? ` data-id="${id}"` : ""}>${label}</button>`;
  function actions(c) {
    const z = where(c.id), id = c.id, out = [];
    if (z === "bf") out.push(act(c.tap ? "Untap" : "Tap", "tap", id, "primary"), act("+1 counter", "plus", id), act("−1 counter", "minus", id));
    if (z !== "bf") out.push(act(z === "cmd" ? `Cast${c.cast ? ` (costs {${c.cast * 2}} more)` : ""}` : isLand(c.n) ? "Play" : goesAway(c.n) ? "Cast" : "Put on the battlefield", "play", id, "primary"));
    if (c.lead && z !== "cmd") out.push(act("Command zone", "cmd", id));
    if (z !== "gy") out.push(act(z === "hand" ? "Discard" : c.token ? "Remove" : "Graveyard", "gy", id));
    if (z !== "ex" && !c.token) out.push(act("Exile", "ex", id));
    if (z !== "hand" && !c.token) out.push(act("Hand", "hand", id));
    if (!c.token) out.push(act("Library top", "top", id), act("Library bottom", "bottom", id));
    if (z === "bf") out.push(act("Copy it", "copy", id));
    return out.join("");
  }
  const pile = z => { const top = g[z][z === "lib" ? 0 : g[z].length - 1], src = z !== "lib" && top && pic(top); return `<button type="button" class="pg-pile" data-look="${z}" aria-expanded="${look === z}"><span class="pg-back${src ? " has" : ""}">${src ? `<img src="${esc(src.replace("version=grid", "version=thumb"))}" alt="">` : ""}</span><b>${g[z].length}</b><small>${ZONES[z]}</small></button>`; };
  const score = (key, label) => `<span class="pg-score"><small>${label}</small><button type="button" class="btn ghost" data-act="${key}-" aria-label="${label}: one less">−</button><b>${g[key]}</b><button type="button" class="btn ghost" data-act="${key}+" aria-label="${label}: one more">+</button></span>`;

  function draw() {
    const d = deck(), lib = library(d), N = lib.length, L = lib.filter(isLand).length; let p = 0;
    for (const k of [2, 3, 4, 5]) p += comb(L, k) * comb(N - L, 7 - k) / comb(N, 7);
    $("ptOdds").textContent = N >= 7 ? `${L} lands in ${N} cards. A 7-card opener has 2 to 5 lands ${Math.round(p * 100)}% of the time.` : "";
    $("pgStart").hidden = !!g; $("pgBoard").hidden = !g;
    if (!g) return;
    const handLands = g.hand.filter(c => isLand(c.n)).length, c = sel && find(sel);
    if (!c) sel = null;
    $("pgBar").innerHTML = g.keep
      ? `<b class="pg-turn">Turn ${g.turn}</b>${score("life", "You")}${score("foe", "Opponent")}${act("Next turn", "next", null, "primary")}<span class="pg-more">${act("Draw", "draw")}${act("Token", "tokens")}${act("Undo", "undo")}${act("New game", "new")}</span>`
      : `<b class="pg-turn">${g.hand.length} cards, ${handLands} land${handLands === 1 ? "" : "s"}</b>${act("Keep", "keep", null, "primary")}${act("Mulligan", "mull")}<span class="sub">${owe() ? `Tap ${owe()} card${owe() === 1 ? "" : "s"} to put on the bottom, then Keep` : g.mulls ? "The first mulligan is free" : ""}</span>`;
    const lands = g.bf.filter(x => isLand(x.n) && !x.token), rest = g.bf.filter(x => !lands.includes(x)), up = lands.filter(x => !x.tap).length;
    $("pgField").hidden = !g.keep;
    $("pgField").innerHTML = `<div class="pg-row">${rest.map(x => face(x)).join("") || '<p class="sub">Tap a card in your hand to play it.</p>'}</div>
      <div class="pg-row lands">${lands.map(x => face(x)).join("")}</div>${lands.length ? `<p class="sub pg-mana">${up} of ${lands.length} land${lands.length === 1 ? "" : "s"} untapped <button type="button" class="link-btn" data-act="${up ? "tapall" : "untapall"}">${up ? "Tap them all" : "Untap them"}</button></p>` : ""}`;
    $("pgSide").hidden = !g.keep;
    $("pgSide").innerHTML = (g.cmd.length || V.cmds(d).length ? pile("cmd") : "") + pile("lib") + pile("gy") + pile("ex");
    $("pgHand").innerHTML = g.hand.map(x => face(x)).join("") || '<p class="sub">Your hand is empty.</p>';
    $("pgAct").hidden = !c || !g.keep;
    if (c) { const k = V.lookup(c.n); $("pgAct").innerHTML = `<div class="pg-what"><b>${esc(c.n)}</b>${k ? ` ${V.mana(k.m)}` : ""}<p>${k ? V.mana(k.o) : esc(c.text || "")}</p></div><div class="pg-do">${actions(c)}</div>`; KEYWORDS.light($("pgAct").querySelector("p")); }
    const box = $("pgLook"); box.hidden = !look;
    if (look) box.innerHTML = `<div class="panel-head"><h4>${look === "tokens" ? "Make a token" : ZONES[look]}</h4><button type="button" class="btn ghost small-btn" data-act="shut">Close</button></div>`
      + (look === "tokens" ? tokenList() : (look === "lib" ? `<div class="pg-do">${act("Shuffle", "shuffle")}${act("Top card to the graveyard", "mill")}${act("Look at the top 3", "scry")}${act(g.seeAll ? "Hide the cards" : "Search the whole library", "search")}</div>` : "")
        + `<div class="pg-row">${(look === "lib" ? g.seeAll ? [...g.lib].sort((a, b) => a.n.localeCompare(b.n)) : g.lib.slice(0, g.see || 0) : [...g[look]].reverse()).map(x => face(x)).join("") || (look === "lib" ? "" : '<p class="sub">Nothing here.</p>')}</div>`);
  }
  function tokenList() {
    const own = tokens ? tokens.map((t, i) => `<button type="button" class="pg-tok" data-token="${i}"><img src="https://api.scryfall.com/cards/${encodeURIComponent(t.id)}?format=image&version=thumb" alt="" loading="lazy"><small>${esc(t.name)} ${esc(t.pt)}</small></button>`).join("") : '<p class="sub">Looking for the tokens this deck makes…</p>';
    return `<div class="pg-row">${own}</div><form class="pg-new"><input class="field" name="n" maxlength="40" placeholder="Another one, like Beast" aria-label="Token name"><input class="field" name="pt" maxlength="7" placeholder="3/3" aria-label="Power and toughness"><button class="btn ghost">Make it</button></form>`;
  }
  function getTokens() {
    const text = $("deckText").value; if (tokenKey === text && tokens) return;
    tokenKey = text; tokens = null;
    api("/api/decks/tokens", { text }).then(js => { tokens = js.tokens.filter(t => !t.marker); }).catch(() => { tokens = []; }).then(draw);
  }

  // ---------- taps ----------
  const DO = {
    new: () => start(0), undo, next: nextTurn, keep,
    mull: () => { if (g.mulls >= 6) return toast("That’s as low as it goes"); start(g.mulls + 1); },
    draw: () => step(drawCard),
    tap: id => step(() => { const c = find(id); c.tap = !c.tap; }),
    plus: id => step(() => { find(id).c++; }), minus: id => step(() => { find(id).c--; }),
    play, copy: id => step(() => { const c = find(id); g.bf.push({ ...c, id: nextId++, token: true, lead: false, c: 0, tap: false, pic: pic(c) }); }),
    gy: id => step(() => move(id, "gy")), ex: id => step(() => move(id, "ex")), hand: id => step(() => move(id, "hand")), cmd: id => step(() => move(id, "cmd")),
    top: id => step(() => move(id, "lib")), bottom: id => step(() => move(id, "lib", true)),
    tapall: () => step(() => g.bf.forEach(c => { if (isLand(c.n)) c.tap = true; })), untapall: () => step(() => g.bf.forEach(c => { if (isLand(c.n)) c.tap = false; })),
    "life-": () => step(() => g.life--), "life+": () => step(() => g.life++), "foe-": () => step(() => g.foe--), "foe+": () => step(() => g.foe++),
    shuffle: () => { step(() => { shuffle(g.lib); g.see = 0; g.seeAll = false; }); toast("Shuffled"); },
    mill: () => step(() => { if (g.lib.length) g.gy.push(g.lib.shift()); }),
    scry: () => { g.see = 3; g.seeAll = false; draw(); }, search: () => { g.seeAll = !g.seeAll; g.see = 0; draw(); },
    tokens: () => { look = look === "tokens" ? null : "tokens"; if (look) getTokens(); draw(); },
    shut: () => { look = null; g.see = 0; g.seeAll = false; draw(); },
  };
  const KEEPS = ["tap", "plus", "minus"];            // the card stays picked after these
  let lastTap = { id: 0, at: 0 };
  $("pgBoard").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b || !g) return;
    if (b.dataset.act) {
      const id = b.dataset.id ? +b.dataset.id : null;
      DO[b.dataset.act]?.(id);
      if (id != null && !KEEPS.includes(b.dataset.act)) { sel = null; draw(); }
    } else if (b.dataset.look) { const z = b.dataset.look; look = look === z ? null : z; g.see = 0; g.seeAll = false; sel = null; draw(); if (look) $("pgLook").scrollIntoView({ behavior: "smooth", block: "nearest" }); }
    else if (b.dataset.token) { const t = tokens[+b.dataset.token]; step(() => g.bf.push(card(t.name, { token: true, pt: t.pt, text: t.text, pic: `https://api.scryfall.com/cards/${encodeURIComponent(t.id)}?format=image&version=grid` }))); }
    else if (b.dataset.card) {
      const id = +b.dataset.card;
      if (!g.keep) {                                   // choosing what goes on the bottom after a mulligan
        if (!owe()) return;
        if (g.bottom.includes(id)) g.bottom = g.bottom.filter(x => x !== id); else if (g.bottom.length < owe()) g.bottom.push(id);
        return draw();
      }
      // The first tap picks a card and shows what it can do; a second one right after taps it, or plays it.
      const twice = lastTap.id === id && Date.now() - lastTap.at < 450, z = where(id);
      lastTap = { id: twice ? 0 : id, at: Date.now() };
      if (twice) { sel = null; if (z === "bf") DO.tap(id); else if (z === "hand" || z === "cmd") play(id); else draw(); return; }
      sel = sel === id ? null : id; draw();
    }
  });
  $("pgLook").addEventListener("submit", e => {
    e.preventDefault(); const f = e.target, n = f.n.value.trim(); if (!n) return;
    step(() => g.bf.push(card(n, { token: true, pt: f.pt.value.trim(), text: "" })));
  });
  // A picture that can't be fetched leaves the card's name.
  $("pgBoard").addEventListener("error", e => {
    if (e.target.tagName !== "IMG" || !e.target.alt) return;
    const words = document.createElement("span"); words.className = "pg-words"; words.innerHTML = `<b>${esc(e.target.alt)}</b>`;
    e.target.replaceWith(words);
  }, true);
  $("pgNew").onclick = () => start(0);

  // ---------- with the rest of the page ----------
  window.PRACTICE = { render() { const k = $("deckText").value; if (k !== deckKey) { deckKey = k; g = null; sel = look = null; } draw(); } };
  document.addEventListener("deck-checked", () => { if (g) draw(); });   // the pictures arrived
})();
