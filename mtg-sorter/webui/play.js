// The Play page: a life counter on one phone for the whole table, or a shared table where
// everyone uses their own (webui/table.js).
(() => {
  const { $, esc, toast, api } = MTG, G = SortRGame;
  const KEY = "mtg-game", OLD_KEY = "mtg-life";
  let game = null, saved = null;        // saved: the winner, once this game is in the log
  const LETTERS = "abcdefgh";

  // ---------- the game on this phone ----------
  function fresh(n, start) {
    const old = game ? game.seats : [];
    game = G.newGame(start, Array.from({ length: n }, (_, i) => {
      const o = old[i], s = G.newSeat(o ? o.id : LETTERS[i], o ? o.name : "Player " + (i + 1), start, o ? o.deck : "");
      s.partner = !!(o && o.partner); return s;
    }));
    // Ids stay unique when a player was taken away and another added.
    const seen = new Set();
    for (const s of game.seats) { while (seen.has(s.id)) s.id = [...LETTERS].find(c => !seen.has(c) && !game.seats.some(o => o.id === c)); seen.add(s.id); }
    saved = null; save();
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify({ game, saved })); } catch (e) { } }
  function load() {
    try {
      const js = JSON.parse(localStorage.getItem(KEY) || "null");
      if (js && Array.isArray(js.game.seats) && js.game.seats.length) { game = js.game; saved = js.saved || null; return; }
    } catch (e) { }
    // A game from before the counter had energy, turns and the rest.
    try {
      const old = JSON.parse(localStorage.getItem(OLD_KEY) || "null");
      if (old && Array.isArray(old.players) && old.players.length) {
        const n = Math.min(6, old.players.length);
        game = G.newGame(old.start || 40, old.players.slice(0, n).map((p, i) => {
          const s = G.newSeat(LETTERS[i], p.name, old.start || 40);
          s.life = Number.isInteger(p.life) ? p.life : s.life; s.poison = Number.isInteger(p.poison) ? Math.max(0, p.poison) : 0;
          (p.cmd || []).slice(0, n).forEach((v, j) => { if (Number.isInteger(v) && v > 0 && j !== i) s.cmd[LETTERS[j]] = [v, 0]; });
          return s;
        }));
        return;
      }
    } catch (e) { }
    fresh(4, 40);
  }

  function act(op) {
    if (G.RANDOM[op.do]) op = { ...op, r: G.chance() };
    try { G.apply(game, op, Date.now()); } catch (e) { toast(e.message); return; }
    if (op.do === "new") { saved = null; shut.clear(); opened.clear(); }
    save(); draw();
  }
  async function log(winner) {
    try {
      await api("/api/games/add", { ...G.asLog(game, winner, Date.now()), date: new Date().toLocaleDateString("en-CA") });
      saved = winner; save(); draw(); toast("Saved in the games log");
    } catch (e) { toast(e.message); }
  }
  const view = SortRGameView({ game: () => game, act, now: () => Date.now(), save: log, changed: () => draw(),
    over: () => saved ? { winner: saved, logs: 1 } : null });

  // ---------- drawing it ----------
  // Poison and commander damage fold away on a phone so four players fit on the screen.
  // Each one stays open or shut as you left it, and opens by itself once it has damage on it.
  const shut = new Set(), opened = new Set();
  const phone = () => matchMedia("(max-width: 700px)").matches;
  const extrasOpen = s => opened.has(s.id) || !shut.has(s.id) && (!phone() || s.poison > 0 || Object.values(s.cmd).flat().some(n => n > 0));
  const moreOpen = new Set();
  function draw() {
    $("lcN").value = game.seats.length;
    if (![...$("lcStart").options].some(o => +o.value === game.start)) $("lcStart").add(new Option(`${game.start} life`, game.start));
    $("lcStart").value = game.start;
    $("lcTurn").innerHTML = view.turnBar();
    $("lcRoll").textContent = view.said();
    $("lcWin").innerHTML = view.winHTML();
    $("lcPlane").innerHTML = view.planeHTML(); $("lcPlanes").hidden = !!game.planes;
    $("lcGrid").innerHTML = game.seats.map(s => `<div class="panel life${G.isOut(s) ? " out" : ""}${game.turn && game.turn.seat === s.id ? " turn" : ""}">
      <input class="nm" data-name="${esc(s.id)}" value="${esc(s.name)}" maxlength="24" aria-label="Player name">
      <input class="dk" data-deck="${esc(s.id)}" value="${esc(s.deck)}" maxlength="80" placeholder="Deck" list="lcDecks" aria-label="${esc(s.name)}: deck">
      <div class="big"><button data-tm="${esc(s.id)}" data-d="-1" aria-label="${esc(s.name)}: lose 1 life">−</button><div class="total" aria-live="polite">${s.life}</div><button data-tm="${esc(s.id)}" data-d="1" aria-label="${esc(s.name)}: gain 1 life">+</button></div>
      <div class="row5">${[-5, -10, 5, 10].map(d => `<button class="btn ghost" ${view.op({ do: "life", seat: s.id, by: d })}>${d < 0 ? "−" : "+"}${Math.abs(d)}</button>`).join("")}</div>
      <div class="gv-badges">${view.badges(s)}</div>
      <details class="cd-more" data-lcm="${esc(s.id)}"${extrasOpen(s) ? " open" : ""}><summary>Poison · commander</summary>${view.mainRows(s)}</details>
      <details class="cd-more" data-lcx="${esc(s.id)}"${moreOpen.has(s.id) ? " open" : ""}><summary>Energy, monarch and more</summary>${view.moreRows(s)}</details>
      ${G.isOut(s) ? '<span class="badge bad">Out</span>' : ""}</div>`).join("");
    view.render();
  }
  $("lcGrid").addEventListener("toggle", e => {
    const d = e.target, id = d.dataset.lcm || d.dataset.lcx; if (!id) return;
    if (d.dataset.lcx) { d.open ? moreOpen.add(id) : moreOpen.delete(id); }
    else if (d.open) { opened.add(id); shut.delete(id); } else { shut.add(id); opened.delete(id); }
  }, true);
  for (const id of ["lcGrid", "lcTurn", "lcDice", "lcPlane", "lcWin"]) view.listen($(id));
  $("lcGrid").addEventListener("change", e => {
    const t = e.target;
    if (t.dataset.name) act({ do: "name", seat: t.dataset.name, name: t.value });
    if (t.dataset.deck) act({ do: "name", seat: t.dataset.deck, deck: t.value });
  });
  $("lcReset").onclick = $("lcN").onchange = $("lcStart").onchange = () => { shut.clear(); opened.clear(); moreOpen.clear(); fresh(+$("lcN").value, +$("lcStart").value); draw(); };
  $("lcTable").onclick = () => view.open();
  // The log's form (the Games page), filled in with who is at the table.
  $("lcLog").onclick = () => {
    const winner = G.lastOne(game) || (G.standing(game)[0] || game.seats[0]).id;
    try { sessionStorage.setItem("game-draft", JSON.stringify(G.asLog(game, winner, Date.now()))); } catch (e) { }
    location.href = "/games#log";
  };

  // ---------- everyone on their own phone ----------
  $("ptOpen").onclick = async () => {
    const b = $("ptOpen"); b.disabled = true;
    try {
      const names = game.seats.map(s => s.name).filter(n => !/^Player \d$/.test(n));
      const js = await api("/api/tables/open", { start: game.start, names });
      try { localStorage.setItem("table:" + js.code, js.key); } catch (e) { }
      location.href = "/table/" + js.code;
    } catch (e) { toast(e.message); b.disabled = false; }
  };
  $("ptJoin").onsubmit = e => {
    e.preventDefault();
    const code = $("ptCode").value.toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (code.length !== 6) { toast("The code has six letters and numbers"); return; }
    location.href = "/table/" + code;
  };
  api("/api/tables").then(js => {
    $("ptMine").innerHTML = js.tables.map(t => `<a class="btn ghost" href="/table/${esc(t.code)}">Back to ${esc(t.code)}<small>${esc(t.names.join(", ") || "nobody yet")}</small></a>`).join("");
  }).catch(() => { });

  SortRScreenPill($("lcAwake"));
  load(); draw();
  if (view.wasOpen()) view.open();
  api("/api/decks").then(js => { $("lcDecks").innerHTML = (js.decks || []).map(d => `<option value="${esc(d.name)}">`).join(""); }).catch(() => { });
})();
