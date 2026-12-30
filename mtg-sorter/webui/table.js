// A shared table (/table/<code>): one game on everyone's own phone. It works without an
// account, so it asks the server for this one game only. A tap shows at once (game.js knows
// the rules) and goes to the server right behind it; if the signal drops, taps wait and are
// sent when it's back.
(() => {
  const $ = id => document.getElementById(id), G = SortRGame, { esc, toast } = MTG;
  const code = decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  const store = { get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { } } };
  let key = store.get("table:" + code) || "", got = null, game = null, offset = 0, pending = [], sending = false, joining = false, watching = false, gone = false, inviting = false;
  const now = () => Date.now() + offset;
  const url = (what = "") => `/api/table/${code}${what}`;

  // ---------- talking to the server ----------
  async function ask(what, body, signal) {
    const r = await fetch(url(what), body === undefined ? { headers: { "X-Table-Key": key }, signal }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, key }) });
    const js = await r.json().catch(e => { if (r.ok) throw e; return {}; });
    if (!r.ok) { const e = new Error(js.error || `Error ${r.status}`); e.status = r.status; throw e; }
    return js;
  }
  function take(js) {
    if (got && js.rev < got.rev) return;
    offset = js.now - Date.now();
    got = { you: got && got.you, link: got && got.link, ...js };
    pending = pending.filter(p => !(js.done || []).includes(p.i));
    replay(); draw();
  }
  // What the server has, plus the taps it hasn't seen yet.
  function replay() {
    game = JSON.parse(JSON.stringify(got.game));
    for (const p of pending) if (!p.wait) try { G.apply(game, p.op, p.at); } catch (e) { }
  }
  const online = on => { $("tOffline").hidden = on; };
  let poll = null, slow = 0;
  async function listen() {
    while (!gone) {
      if (document.hidden) await new Promise(done => document.addEventListener("visibilitychange", done, { once: true }));
      try {
        poll = new AbortController();
        const quick = setTimeout(() => poll.abort(), 30000);
        try { take(await ask(got ? `?rev=${got.rev}` : "", undefined, poll.signal)); } finally { clearTimeout(quick); }
        online(true); slow = 0;
      } catch (e) {
        if (e.status === 404) { ended(e.message); return; }
        if (e.status === 429) { ended(e.message); return; }
        if (!got && !e.status && e.name !== "AbortError") $("tWait").textContent = "No signal. Trying again…";
        if (e.name !== "AbortError") { online(false); slow = Math.min(8, slow + 1); await new Promise(r => setTimeout(r, 700 * slow)); }
      }
    }
  }
  async function send() {
    if (sending || !pending.length) return;
    sending = true;
    while (pending.length && !gone) {
      const batch = pending.slice(0, 40);
      try {
        const js = await ask("/do", { ops: batch.map(p => ({ ...p.op, i: p.i })) });
        pending = pending.filter(p => !batch.includes(p));
        online(true); take(js);
      } catch (e) {
        if (e.status === 404) { ended(e.message); break; }
        if (e.status) { pending = pending.filter(p => !batch.includes(p)); toast(e.message); replay(); draw(); }
        else { online(false); await new Promise(r => setTimeout(r, 1500)); }
      }
    }
    sending = false;
  }
  let nth = 0; const run = Math.random().toString(36).slice(2, 10);
  function act(op) {
    if (!got.me) { toast("Sit down first to change the game"); return; }
    // The server throws the dice, and says who sits where: those wait for its answer.
    const wait = !!G.RANDOM[op.do] || op.do === "add" || op.do === "new";
    pending.push({ op, i: `${run}-${++nth}`, at: now(), wait });
    if (!wait) { try { G.apply(game, op, now()); } catch (e) { toast(e.message); pending.pop(); return; } draw(); }
    clearTimeout(act.t); act.t = setTimeout(send, wait ? 0 : 60);
  }
  async function finish(winner) {
    try { await send(); take(await ask("/finish", { winner })); toast(got.over && got.over.logs ? "Saved in the games log" : "Game over"); } catch (e) { toast(e.message); }
  }
  const overWords = () => {
    const o = got.over; if (!o) return null;
    return { ...o, words: o.logs > 1 ? `Saved in ${o.logs} games logs` : o.logs ? "Saved in the games log" : "The game is over" };
  };
  const view = SortRGameView({ game: () => game, act, now, save: finish, changed: () => draw(), over: () => got ? overWords() : null });

  // ---------- what's on the screen ----------
  const mine = () => got && got.me && game.seats.find(s => s.id === got.me.seat);
  let shown = null;
  function ended(why) {
    gone = true; view.close();
    show("tGone"); $("tGoneWhy").textContent = why;
  }
  function show(id) {
    for (const k of ["tWait", "tGone", "tJoin", "tGame", "tCode"]) $(k).hidden = k !== id;
    shown = id;
  }
  function draw() {
    if (gone || !game) return;
    const me = mine();
    if (!me && !watching) { drawJoin(); return; }
    show("tGame"); joining = false;
    const g = game, others = me ? around(me) : g.seats;
    $("tMe").hidden = !me;
    if (me) { view.tiles($("tMe"), [me], ["0"]); }
    $("tMore").hidden = !me;
    if (me) {
      $("tMain").innerHTML = view.mainRows(me); $("tExtra").innerHTML = view.moreRows(me);
      if (document.activeElement !== $("tDeck")) $("tDeck").value = me.deck;
      if (document.activeElement !== $("tMyName")) $("tMyName").value = me.name;
    }
    $("tOthers").innerHTML = others.map(s => `<details class="gt-other${G.isOut(s) ? " out" : ""}${g.turn && g.turn.seat === s.id ? " turn" : ""}" data-o="${esc(s.id)}" style="--h:${view.hue(s)}"${openRows.has(s.id) ? " open" : ""}>
      <summary><span class="nm">${esc(s.name)}${s.deck ? `<small>${esc(s.deck)}</small>` : ""}</span><span class="gv-badges">${view.badges(s)}${G.isOut(s) ? '<i class="gv-badge">Out</i>' : ""}</span><b class="n">${s.life}</b></summary>
      <div class="gt-in">${got.me ? `<div class="row5">${[-5, -1, 1, 5].map(d => `<button type="button" class="btn ghost" ${view.op({ do: "life", seat: s.id, by: d })}>${d < 0 ? "−" : "+"}${Math.abs(d)}</button>`).join("")}</div>
        ${view.mainRows(s)}${view.moreRows(s)}
        <div class="gv-toggles"><button type="button" class="btn ghost" ${view.op({ do: "move", seat: s.id, by: -1 })}>Seat earlier</button><button type="button" class="btn ghost" ${view.op({ do: "move", seat: s.id, by: 1 })}>Seat later</button>
        <button type="button" class="btn ghost" data-drop="${esc(s.id)}">Leaves the table</button></div>` : ""}</div></details>`).join("");
    $("tTurn").innerHTML = view.turnBar();
    $("tRoll").textContent = g.said && now() - g.said.at < 60000 ? view.said() : "";
    $("tWin").innerHTML = view.winHTML();
    $("tPlane").innerHTML = view.planeHTML(); $("tPlanes").hidden = !!g.planes;
    $("tDay").textContent = g.day === "day" ? "It’s day" : g.day === "night" ? "It’s night" : "Day and night";
    $("tDay").dataset.op = JSON.stringify({ do: "day", to: g.day === "day" ? "night" : g.day === "night" ? null : "day" });
    $("tClose").hidden = !(got.me && got.me.host);
    $("tSit").hidden = !watching; $("tDo").hidden = !got.me; $("tTurn").hidden = !got.me && !g.turn;
    const few = g.seats.length < 2;
    $("tInvite").hidden = !(few || inviting); $("tInviteBtn").hidden = few;
    $("tInviteBtn").setAttribute("aria-expanded", inviting);
    if (!$("tInvite").hidden) invite();
    view.render();
  }
  // The others in turn order, starting with whoever sits after you.
  function around(me) { const i = game.seats.indexOf(me); return [...game.seats.slice(i + 1), ...game.seats.slice(0, i)]; }
  const openRows = new Set();
  $("tOthers").addEventListener("toggle", e => { const id = e.target.dataset.o; if (id) e.target.open ? openRows.add(id) : openRows.delete(id); }, true);
  $("tOthers").addEventListener("click", e => {
    const b = e.target.closest("[data-drop]"); if (!b) return;
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Take them out?"; return; }
    act({ do: "remove", seat: b.dataset.drop });
  });

  function invite() {
    if ($("tQr").dataset.code === code) return;
    $("tQr").dataset.code = code;
    $("tQr").innerHTML = `<img src="${url("/qr.svg")}" alt="QR code that opens this table" width="220" height="220">`;
    $("tBig").textContent = code;
    $("tLink").textContent = got.link.replace(/^https?:\/\//, "");
  }
  $("tShare").onclick = async () => {
    const words = { title: "Join our Magic game", text: `Join our Magic game with the code ${code}`, url: got.link };
    try { if (navigator.share) { await navigator.share(words); return; } } catch (e) { if (e.name === "AbortError") return; }
    MTG.copy(got.link).then(() => toast("Link copied"));
  };
  $("tInviteBtn").onclick = () => { inviting = !inviting; draw(); if (inviting) $("tInvite").scrollIntoView({ behavior: "smooth", block: "nearest" }); };

  // ---------- sitting down ----------
  let seat = null;
  function drawJoin() {
    if (shown !== "tJoin") {
      show("tJoin");
      if (!joining) { joining = true; $("jName").value = got.you || store.get("table-name") || ""; if (got.you) myDecks(); }
      $("jCode").textContent = code;
    }
    const free = game.seats.filter(s => !got.taken.includes(s.id)), sat = game.seats.filter(s => got.taken.includes(s.id));
    if (seat && !free.some(s => s.id === seat)) seat = null;
    $("jSeats").hidden = !free.length;
    $("jSeats").querySelector("div").innerHTML = free.map(s => `<button type="button" class="btn ghost" data-seat="${esc(s.id)}" aria-pressed="${s.id === seat}">${esc(s.name)}</button>`).join("");
    $("jWho").textContent = sat.length ? `At the table: ${sat.map(s => s.name).join(", ")}` : "You’re the first one here";
  }
  $("jSeats").onclick = e => {
    const b = e.target.closest("[data-seat]"); if (!b) return;
    seat = seat === b.dataset.seat ? null : b.dataset.seat;
    if (seat) $("jName").value = b.textContent;
    drawJoin();
  };
  $("jForm").onsubmit = async e => {
    e.preventDefault();
    const name = $("jName").value.trim(); if (!name) { $("jName").focus(); toast("Type your name"); return; }
    $("jGo").disabled = true;
    try {
      const js = await ask("/join", { name, deck: $("jDeck").value, seat });
      key = js.key; store.set("table:" + code, key); if (!got.you) store.set("table-name", name);
      take(js); if (poll) poll.abort();
    } catch (err) { toast(err.message); }
    $("jGo").disabled = false;
  };
  $("jWatch").onclick = () => { watching = true; draw(); };
  $("tSit").onclick = () => { watching = false; draw(); };
  const myDecks = () => fetch("/api/decks").then(r => r.ok ? r.json() : { decks: [] }).then(js => {
    const names = [...new Set((js.decks || []).map(d => d.name))];
    $("deckNames").innerHTML = names.map(n => `<option value="${esc(n)}">`).join("");
    $("jDecks").innerHTML = names.slice(0, 12).map(n => `<button type="button" class="btn ghost" data-deck="${esc(n)}">${esc(n)}</button>`).join("");
  }).catch(() => { });
  $("jDecks").onclick = e => { const b = e.target.closest("[data-deck]"); if (b) $("jDeck").value = b.dataset.deck; };

  // ---------- the buttons ----------
  for (const id of ["tMe", "tMore", "tOthers", "tTurn", "tDo", "tPlane", "tWin"]) view.listen($(id));
  $("tMe").addEventListener("click", e => { if (e.target.closest("[data-tmx]")) { $("tMore").open = true; $("tMore").scrollIntoView({ behavior: "smooth", block: "start" }); } });
  $("tDeck").onchange = () => act({ do: "name", seat: got.me.seat, deck: $("tDeck").value });
  $("tMyName").onchange = () => act({ do: "name", seat: got.me.seat, name: $("tMyName").value });
  $("tTable").onclick = () => view.open();
  $("tAdd").onclick = () => act({ do: "add", name: `Player ${game.seats.length + 1}` });
  $("tWon").onclick = () => {
    const box = $("tWinner"); box.hidden = !box.hidden;
    box.innerHTML = game.seats.map(s => `<button type="button" class="btn ghost" data-gvsave="${esc(s.id)}">${esc(s.name)} won</button>`).join("");
  };
  view.listen($("tWinner")); $("tWinner").addEventListener("click", () => { $("tWinner").hidden = true; });
  const twice = (b, words, go) => { b.onclick = () => { if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.dataset.was = b.textContent; b.textContent = words; setTimeout(() => { b.dataset.sure = ""; b.textContent = b.dataset.was; }, 4000); return; } go(); }; };
  twice($("tNew"), "Start over for sure?", () => act({ do: "new" }));
  twice($("tClose"), "Close it for everyone?", async () => { try { await ask("/close", {}); ended("You closed the table."); } catch (e) { toast(e.message); } });

  // ---------- off we go ----------
  $("cForm").onsubmit = e => {
    e.preventDefault();
    const c = $("cCode").value.toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (c.length !== 6) { toast("The code has six letters and numbers"); return; }
    location.href = "/table/" + c;
  };
  if (!code) { show("tCode"); $("cCode").focus(); return; }
  SortRScreenPill($("tAwake"));
  document.title = `Table ${code} · SortR`;
  window.addEventListener("pagehide", () => { if (poll) poll.abort(); });
  listen();
})();
