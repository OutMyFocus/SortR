// The Games page: who wins, with which deck, from which seat, how long turns take, and
// every game in the log. Games come from a shared table by themselves (/table), from the
// life counter's Save button, or typed in here.
(() => {
  const { $, esc, toast, api } = MTG;
  let games = [], draft = null, days = 0, open = new Set();
  const mins = m => m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
  const clock = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const pct = (a, b) => Math.round(a / b * 100);

  // ---------- typing one in ----------
  function blank() { return { players: [{ name: "", deck: "" }, { name: "", deck: "" }], winner: 0 }; }
  function renderForm() {
    if (!draft) draft = blank();
    if (!$("gDate").value) $("gDate").value = new Date().toLocaleDateString("en-CA");
    $("gPlayers").innerHTML = draft.players.map((p, i) => `<div class="prow">
      <label class="sub" title="Winner"><input type="radio" name="gWin" value="${i}" ${draft.winner === i ? "checked" : ""}> Won</label>
      <input type="text" class="field" data-gn="${i}" placeholder="Player ${i + 1}" value="${esc(p.name)}" list="gNames" aria-label="Player ${i + 1}">
      <input type="text" class="field grow" data-gd="${i}" placeholder="Deck or commander" value="${esc(p.deck)}" list="gDecks" aria-label="Deck">
      ${draft.players.length > 2 ? `<button class="link-btn" data-grm="${i}" title="Remove player">×</button>` : "<span></span>"}</div>`).join("")
      + `<datalist id="gNames">${[...new Set(games.flatMap(g => g.players.map(p => p.name)))].map(n => `<option value="${esc(n)}">`).join("")}</datalist>`;
  }
  $("gPlayers").oninput = e => {
    const t = e.target;
    if (t.name === "gWin") draft.winner = +t.value;
    if (t.dataset.gn != null) draft.players[+t.dataset.gn].name = t.value;
    if (t.dataset.gd != null) draft.players[+t.dataset.gd].deck = t.value;
  };
  $("gPlayers").onclick = e => { const b = e.target.closest("[data-grm]"); if (!b) return; draft.players.splice(+b.dataset.grm, 1); if (draft.winner >= draft.players.length) draft.winner = 0; renderForm(); };
  $("gAddP").onclick = () => { if (draft.players.length < 8) { draft.players.push({ name: "", deck: "" }); renderForm(); } };
  $("gSave").onclick = async () => {
    const players = draft.players.map((p, i) => ({ ...p, name: p.name.trim() || `Player ${i + 1}`, deck: p.deck.trim() }));
    try {
      await api("/api/games/add", { date: $("gDate").value, turns: $("gTurns").value, notes: $("gNotes").value, winner: draft.winner, players, seated: $("gSeated").checked, minutes: draft.minutes });
      toast("Game saved"); draft = null; $("gTurns").value = ""; $("gNotes").value = ""; await load(); renderForm();
    } catch (e) { toast(e.message); }
  };

  // ---------- the numbers ----------
  // The thin line on a bar is what luck alone would give: 25% in a game of four.
  const bar = (r, more = "") => `<div class="r"><span>${more || esc(r.label)}</span><span class="tr"><i style="width:${pct(r.wins, r.games)}%"></i><u style="left:${Math.round(r.fair * 100)}%"></u></span><span class="v">${r.wins}/${r.games} · ${pct(r.wins, r.games)}%</span></div>`;
  const none = words => `<p class="sub">${words}</p>`;
  function show(js) {
    games = js.games || [];
    const s = js.stats, n = games.length;
    $("gCount").textContent = n ? `${n} game${n === 1 ? "" : "s"}` : "";
    const best = s.players.filter(p => p.games >= 3)[0] || s.players[0], quick = s.players.filter(p => p.turn_secs != null).sort((a, b) => a.turn_secs - b.turn_secs)[0];
    const rounds = games.filter(g => g.turns), avg = rounds.length ? Math.round(rounds.reduce((a, g) => a + g.turns, 0) / rounds.length) : null;
    const tile = (label, v, sub) => `<div><small>${label}</small><b>${v}</b><span>${sub}</span></div>`;
    $("gTiles").innerHTML = !n ? `<p class="results-empty">${days ? "No games in this time." : 'No games yet. Start a <a href="/play">shared table</a> and your next game lands here by itself.'}</p>` : [
      best && tile("On top", esc(best.label), `${pct(best.wins, best.games)}% of ${best.games} game${best.games === 1 ? "" : "s"}`),
      s.decks[0] && tile("Best deck", esc((s.decks.filter(d => d.games >= 3)[0] || s.decks[0]).label), `${pct((s.decks.filter(d => d.games >= 3)[0] || s.decks[0]).wins, (s.decks.filter(d => d.games >= 3)[0] || s.decks[0]).games)}% won`),
      s.minutes && tile("A game takes", mins(s.minutes), avg ? `${avg} rounds` : `${s.timed} timed`),
      quick && tile("Quickest player", esc(quick.label), `${clock(quick.turn_secs)} a turn`),
    ].filter(Boolean).join("");
    $("gStats").hidden = !n;
    $("gByPlayer").innerHTML = s.players.slice(0, 12).map(p => bar(p, (p.decks || []).length ? `<button class="link-btn" data-who="${esc(p.label)}" aria-expanded="${open.has(p.label)}">${esc(p.label)}</button>` : esc(p.label))
      + (open.has(p.label) ? `<div class="gs-decks">${p.decks.map(d => `<span>${esc(d.label)}</span><span>${d.wins}/${d.games}</span>`).join("")}</div>` : "")).join("") || none("No games yet.");
    $("gByDeck").innerHTML = s.decks.slice(0, 12).map(d => bar(d)).join("") || none("Say which deck each player brings to see this.");
    $("gBySeat").innerHTML = s.seats.map(d => bar(d)).join("") || none("Shows up once a game knows who went first.");
    const timed = s.players.filter(p => p.turn_secs != null).sort((a, b) => a.turn_secs - b.turn_secs), most = Math.max(1, ...timed.map(p => p.turn_secs));
    $("gByTime").innerHTML = timed.slice(0, 12).map(p => `<div class="r"><span>${esc(p.label)}</span><span class="tr"><i style="width:${pct(p.turn_secs, most)}%"></i></span><span class="v">${clock(p.turn_secs)}</span></div>`).join("") || none("Shows up once a game was played with the turn timer.");
    $("gList").innerHTML = n ? games.map(g => `<div class="game">
        <div>${g.players.map((p, i) => `<span class="${g.winner === i ? "win" : ""}">${esc(p.name)}${p.deck ? ` <span class="sub">(${esc(p.deck)})</span>` : ""}${g.winner === i ? " 🏆" : ""}</span>`).join(" · ")}</div>
        <div class="meta"><span>${esc(g.date)}</span>${g.turns ? `<span>${g.turns} rounds</span>` : ""}${g.minutes ? `<span>${mins(g.minutes)}</span>` : ""}${g.notes ? `<span>${esc(g.notes)}</span>` : ""}<button class="link-btn" data-gdel="${esc(g.id)}">Delete</button></div></div>`).join("")
      : none(days ? "No games in this time." : "No games yet.");
    show.last = js;
  }
  $("gByPlayer").onclick = e => { const b = e.target.closest("[data-who]"); if (!b) return; open.has(b.dataset.who) ? open.delete(b.dataset.who) : open.add(b.dataset.who); show(show.last); };
  $("gWhen").onclick = e => {
    const b = e.target.closest("[data-days]"); if (!b) return;
    days = +b.dataset.days; for (const x of $("gWhen").children) x.setAttribute("aria-pressed", x === b);
    load();
  };
  $("gList").onclick = async e => {
    const b = e.target.closest("[data-gdel]"); if (!b) return;
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Delete for good?"; return; }
    try { await api("/api/games/delete", { id: b.dataset.gdel }); toast("Game deleted"); await load(); } catch (err) { toast(err.message); }
  };
  const load = () => api("/api/games" + (days ? `?days=${days}` : "")).then(js => { show(js); }).catch(e => toast(e.message));

  // Straight from the life counter ("Log this game"): its players are filled in.
  try {
    const d = JSON.parse(sessionStorage.getItem("game-draft") || "null"); sessionStorage.removeItem("game-draft");
    if (d && Array.isArray(d.players) && d.players.length > 1) { draft = d; if (d.turns) $("gTurns").value = d.turns; $("gSeated").checked = !!d.seated; }
  } catch (e) { }
  renderForm();
  load().then(() => { renderForm(); if (location.hash === "#log") { window.SortRFold?.open($("gPlayers")); $("log").scrollIntoView({ block: "start" }); } });
  api("/api/decks").then(js => { $("gDecks").innerHTML = (js.decks || []).map(d => `<option value="${esc(d.name)}">`).join(""); }).catch(() => { });
})();
