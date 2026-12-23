// The Play page: a life counter for the table, and the games log with win rates.
(() => {
  const { $, esc, toast, api } = MTG;
  const KEY = "mtg-life";
  let LC = null, games = [], draft = null, decks = [], tm = null;
  const rnd = n => 1 + Math.floor(Math.random() * n);

  // ---------- life counter (this device only) ----------
  function save() { try { localStorage.setItem(KEY, JSON.stringify(LC)); } catch (e) { } }
  function load() { try { LC = JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { LC = null; } if (!LC || !Array.isArray(LC.players)) fresh(4, 40); }
  function fresh(n, start) {
    const old = LC && LC.players || [];
    LC = { start, players: Array.from({ length: n }, (_, i) => ({ name: old[i] ? old[i].name : "Player " + (i + 1), life: start, poison: 0, cmd: Array(n).fill(0) })) };
    save();
  }
  const isOut = p => p.life <= 0 || p.poison >= 10 || p.cmd.some(x => x >= 21);
  function renderLife() {
    $("lcN").value = LC.players.length; $("lcStart").value = LC.start;
    $("lcGrid").innerHTML = LC.players.map((p, i) => `<div class="panel life${isOut(p) ? " out" : ""}">
      <input class="nm" data-lcn="${i}" value="${esc(p.name)}" aria-label="Player name">
      <div class="big"><button data-lc="${i}" data-d="-1" aria-label="Lose 1 life">−</button><div class="total" aria-live="polite">${p.life}</div><button data-lc="${i}" data-d="1" aria-label="Gain 1 life">+</button></div>
      <div class="row5"><button class="btn ghost" data-lc="${i}" data-d="-5">−5</button><button class="btn ghost" data-lc="${i}" data-d="-10">−10</button><button class="btn ghost" data-lc="${i}" data-d="5">+5</button><button class="btn ghost" data-lc="${i}" data-d="10">+10</button></div>
      <details class="cd-more" data-lcm="${i}"${extrasOpen(i) ? " open" : ""}><summary>${extrasLabel(p)}</summary>
      <div class="cd"><span>Poison</span><button class="btn ghost" data-lp="${i}" data-d="-1">−</button><b>${p.poison}</b><button class="btn ghost" data-lp="${i}" data-d="1">+</button></div>
      ${LC.players.map((q, j) => j === i ? "" : `<div class="cd"><span>From ${esc(q.name)}</span><button class="btn ghost" data-lcd="${i}" data-from="${j}" data-d="-1">−</button><b>${p.cmd[j] || 0}</b><button class="btn ghost" data-lcd="${i}" data-from="${j}" data-d="1">+</button></div>`).join("")}
      </details>
      ${isOut(p) ? '<span class="badge bad">Out</span>' : ""}</div>`).join("");
  }
  // Poison and commander damage fold away on a phone so four players fit on the screen.
  // Each one stays open or shut as you left it, and opens by itself once it has damage on it.
  const shut = new Set(), opened = new Set();
  const phone = () => matchMedia("(max-width: 700px)").matches;
  const extrasOpen = i => {
    const p = LC.players[i];
    if (opened.has(i)) return true;
    if (shut.has(i)) return false;
    return !phone() || p.poison > 0 || p.cmd.some(x => x > 0);
  };
  function extrasLabel(p) {
    const cmd = Math.max(0, ...p.cmd), bits = [];
    if (p.poison) bits.push(`${p.poison} poison`);
    if (cmd) bits.push(`${cmd} commander`);
    return bits.length ? bits.join(" · ") : "Poison · commander";
  }
  $("lcGrid").addEventListener("toggle", e => {
    const d = e.target.closest("[data-lcm]"); if (!d) return; const i = +d.dataset.lcm;
    if (d.open) { opened.add(i); shut.delete(i); } else { shut.add(i); opened.delete(i); }
  }, true);
  $("lcGrid").onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = +b.dataset.d || 0;
    if (b.dataset.lc != null) LC.players[+b.dataset.lc].life += d;
    else if (b.dataset.lp != null) { const p = LC.players[+b.dataset.lp]; p.poison = Math.max(0, p.poison + d); }
    else if (b.dataset.lcd != null) { const p = LC.players[+b.dataset.lcd], j = +b.dataset.from, was = p.cmd[j] || 0, now = Math.max(0, was + d); p.life -= now - was; p.cmd[j] = now; }
    else return;
    save(); renderLife();
  };
  $("lcGrid").onchange = e => { const t = e.target.closest("[data-lcn]"); if (!t) return; LC.players[+t.dataset.lcn].name = t.value.trim() || "Player"; save(); renderLife(); };
  $("lcReset").onclick = () => { fresh(+$("lcN").value, +$("lcStart").value); shut.clear(); opened.clear(); renderLife(); $("lcRoll").textContent = ""; };
  $("lcN").onchange = $("lcStart").onchange = $("lcReset").onclick;
  $("lcFirst").onclick = () => $("lcRoll").textContent = `${LC.players[rnd(LC.players.length) - 1].name} goes first`;
  $("lcD6").onclick = () => $("lcRoll").textContent = `d6: ${rnd(6)}`;
  $("lcD20").onclick = () => $("lcRoll").textContent = `d20: ${rnd(20)}`;
  $("lcCoin").onclick = () => $("lcRoll").textContent = rnd(2) === 1 ? "Heads" : "Tails";
  // Start the log form with the players at the table, and whoever is still in as the winner.
  $("lcLog").onclick = () => {
    const alive = LC.players.findIndex(p => !isOut(p));
    draft = { players: LC.players.map(p => ({ name: p.name, deck: "" })), winner: Math.max(0, alive) };
    renderForm(); window.SortRFold?.open($("gPlayers")); $("gPlayers").scrollIntoView({ behavior: "smooth", block: "center" });
  };

  // ---------- keep the screen on ----------
  // On by default while this page is open; the pill turns it off (remembered on this device).
  const WAKE_KEY = "mtg-play-awake";
  let wakeWanted = true;
  try { wakeWanted = localStorage.getItem(WAKE_KEY) !== "off"; } catch (e) { }
  function wakeShow() {
    const on = window.MTGWake && MTGWake.on, pill = $("lcAwake");
    const words = !wakeWanted ? "Screen can sleep" : on ? "Screen stays on" : "Tap to keep the screen on";
    for (const el of [pill, tm && tm.querySelector(".tm-awake")]) {
      if (!el) continue;
      el.setAttribute("aria-pressed", wakeWanted);
      el.classList.toggle("on", wakeWanted && on); el.classList.toggle("wait", wakeWanted && !on);
      el.querySelector("span").textContent = words;
    }
  }
  function wakeToggle() {
    // While it says "Tap to keep the screen on", a tap on it starts it instead of turning it off.
    if (wakeWanted && window.MTGWake && !MTGWake.on) { MTGWake.start(); return; }
    wakeWanted = !wakeWanted;
    try { localStorage.setItem(WAKE_KEY, wakeWanted ? "on" : "off"); } catch (e) { }
    if (window.MTGWake) wakeWanted ? MTGWake.start() : MTGWake.stop();
    wakeShow();
  }
  if (window.MTGWake) { MTGWake.onchange = wakeShow; if (wakeWanted) MTGWake.start(); }
  $("lcAwake").onclick = wakeToggle;
  wakeShow();

  // ---------- table view: the phone lies in the middle of the table ----------
  // Every player gets a big tile facing their side of the table: tap the left half to lose
  // a life, the right half to gain one, hold to keep counting. The change shows next to the
  // total for a moment (−3), poison and commander damage sit behind each tile's ☠ button,
  // and the round button in the middle has the dice, a new game and the way out.
  const TABLE_KEY = "mtg-life-table";
  const HUES = [262, 18, 160, 205, 330, 45];
  let pend = {}, pendT = {};
  // Which way each tile faces, by number of players: 0 = the bottom edge, 180 = the top,
  // 90 / 270 = the left / right edge. A tile spanning both columns is marked "w".
  const FACING = {
    2: ["180", "0"], 3: ["180w", "0", "0"], 4: ["180", "180", "0", "0"],
    5: ["180w", "90", "270", "0", "0"], 6: ["180", "180", "90", "270", "0", "0"],
  };
  const vib = () => { try { navigator.vibrate && navigator.vibrate(8); } catch (e) { } };
  function tileHTML(p, i, face) {
    const deg = parseInt(face, 10), cmd = Math.max(0, ...p.cmd);
    return `<div class="tm-tile${face.endsWith("w") ? " wide" : ""}${isOut(p) ? " out" : ""}" data-t="${i}" style="--h:${HUES[i % HUES.length]}">
      <div class="tm-in r${deg}">
        <button class="tm-half minus" data-tm="${i}" data-d="-1" aria-label="${esc(p.name)}: lose 1 life"><span>−</span></button>
        <button class="tm-half plus" data-tm="${i}" data-d="1" aria-label="${esc(p.name)}: gain 1 life"><span>+</span></button>
        <div class="tm-name">${esc(p.name)}</div>
        <div class="tm-life"><b>${p.life}</b><i class="tm-delta"></i></div>
        <button class="tm-extra" data-tmx="${i}" aria-label="Poison and commander damage for ${esc(p.name)}">☠${p.poison || cmd ? `<small>${[p.poison ? p.poison + "p" : "", cmd ? cmd + "c" : ""].filter(Boolean).join(" ")}</small>` : ""}</button>
        <div class="tm-x" hidden></div>
        ${isOut(p) ? '<div class="tm-out">Out</div>' : ""}
      </div></div>`;
  }
  function extrasHTML(i) {
    const p = LC.players[i];
    const row = (label, attrs, v) => `<div class="tm-row"><span>${label}</span><button class="btn ghost" ${attrs} data-d="-1" aria-label="Less">−</button><b>${v}</b><button class="btn ghost" ${attrs} data-d="1" aria-label="More">+</button></div>`;
    return `<div class="tm-xhead"><b>${esc(p.name)}</b><button class="btn ghost" data-tmclose>Done</button></div>
      ${row("Poison", `data-lp="${i}"`, p.poison)}
      ${LC.players.map((q, j) => j === i ? "" : row(`From ${esc(q.name)}`, `data-lcd="${i}" data-from="${j}"`, p.cmd[j] || 0)).join("")}`;
  }
  function tableRender() {
    if (!tm) return;
    const n = LC.players.length, face = FACING[n] || FACING[4];
    const grid = tm.querySelector(".tm-grid");
    grid.className = `tm-grid n${n}`;
    grid.innerHTML = LC.players.map((p, i) => tileHTML(p, i, face[i] || "0")).join("");
    wakeShow();
  }
  // Only the one tile changes while a finger is on it, so holding keeps working.
  function tileUpdate(i) {
    const t = tm && tm.querySelector(`[data-t="${i}"]`); if (!t) return;
    const p = LC.players[i];
    t.querySelector(".tm-life b").textContent = p.life;
    t.classList.toggle("out", isOut(p));
    const d = t.querySelector(".tm-delta"), v = pend[i] || 0;
    d.textContent = v ? (v > 0 ? "+" + v : "−" + -v) : "";
    d.classList.toggle("show", !!v); d.classList.toggle("up", v > 0);
  }
  function bump(i, by) {
    LC.players[i].life += by; save(); vib();
    pend[i] = (pend[i] || 0) + by;
    clearTimeout(pendT[i]); pendT[i] = setTimeout(() => { pend[i] = 0; tileUpdate(i); }, 1800);
    tileUpdate(i);
  }
  function tableOpen() {
    if (!tm) tableBuild();
    tm.hidden = false; document.documentElement.classList.add("tm-on");
    tableRender();
    try { localStorage.setItem(TABLE_KEY, "1"); } catch (e) { }
    const fs = document.documentElement.requestFullscreen;
    if (fs && matchMedia("(pointer: coarse)").matches) fs.call(document.documentElement, { navigationUI: "hide" }).catch(() => { });
    if (wakeWanted && window.MTGWake) MTGWake.start();
  }
  function tableClose() {
    tm.hidden = true; document.documentElement.classList.remove("tm-on");
    tm.querySelector(".tm-menu").hidden = true; tm.querySelector(".tm-hub").setAttribute("aria-expanded", "false");
    try { localStorage.removeItem(TABLE_KEY); } catch (e) { }
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => { });
    renderLife();
  }
  function tableBuild() {
    tm = document.createElement("div");
    tm.className = "table-mode"; tm.hidden = true;
    tm.setAttribute("role", "dialog"); tm.setAttribute("aria-label", "Life counter, table view");
    tm.innerHTML = `<div class="tm-grid"></div>
      <button class="tm-hub" aria-label="Menu: dice, new game, leave table view" aria-expanded="false"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9" cy="9" r="1.5" fill="currentColor"/><circle cx="15" cy="15" r="1.5" fill="currentColor"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/></svg></button>
      <div class="tm-menu" hidden>
        <button class="tm-menu-x" data-tmshut aria-label="Close the menu"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg></button>
        <b class="tm-roll" aria-live="polite">Pick one</b>
        <div class="tm-menu-grid">
          <button class="btn ghost" data-roll="first">Who goes first?</button>
          <button class="btn ghost" data-roll="coin">Flip a coin</button>
          <button class="btn ghost" data-roll="6">Roll d6</button>
          <button class="btn ghost" data-roll="20">Roll d20</button>
        </div>
        <button class="awake-pill tm-awake" aria-pressed="true"><i></i><span>Screen stays on</span></button>
        <div class="tm-menu-grid">
          <button class="btn ghost" data-tmnew>New game <small>(press twice)</small></button>
          <button class="btn primary" data-tmexit>Leave table view</button>
        </div>
      </div>`;
    document.body.append(tm);
    const menu = tm.querySelector(".tm-menu"), hub = tm.querySelector(".tm-hub"), roll = tm.querySelector(".tm-roll");
    const menuShow = on => { menu.hidden = !on; hub.setAttribute("aria-expanded", on); if (on) { roll.textContent = "Pick one"; tm.querySelector("[data-tmnew]").dataset.sure = ""; tm.querySelector("[data-tmnew]").innerHTML = "New game <small>(press twice)</small>"; } };
    hub.onclick = () => menuShow(menu.hidden);
    // The open menu covers the hub, so it closes with its X, Escape, or a tap anywhere around it.
    // That tap only closes the menu: it doesn't also count a life point on the tile underneath.
    let swallow = 0;
    tm.addEventListener("pointerdown", e => {
      if (menu.hidden || e.target.closest(".tm-menu, .tm-hub")) return;
      e.preventDefault(); e.stopPropagation(); menuShow(false); swallow = Date.now();
    }, true);
    tm.addEventListener("click", e => {
      if (swallow && Date.now() - swallow < 800) { e.preventDefault(); e.stopPropagation(); }
      swallow = 0;
    }, true);
    document.addEventListener("keydown", e => { if (e.key === "Escape" && !tm.hidden && !menu.hidden) menuShow(false); });
    menu.onclick = e => {
      const b = e.target.closest("button"); if (!b) return;
      if (b.hasAttribute("data-tmshut")) { menuShow(false); return; }
      if (b.dataset.roll) {
        const r = b.dataset.roll;
        roll.textContent = r === "first" ? `${LC.players[rnd(LC.players.length) - 1].name} goes first`
          : r === "coin" ? (rnd(2) === 1 ? "Heads" : "Tails") : `d${r}: ${rnd(+r)}`;
        roll.classList.remove("pop"); void roll.offsetWidth; roll.classList.add("pop"); vib();
      } else if (b.classList.contains("tm-awake")) wakeToggle();
      else if (b.hasAttribute("data-tmexit")) { if (history.state && history.state.table) history.back(); else tableClose(); }
      else if (b.hasAttribute("data-tmnew")) {
        if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Start over for sure?"; return; }
        fresh(LC.players.length, LC.start); shut.clear(); opened.clear(); pend = {}; menuShow(false); tableRender();
      }
    };
    const grid = tm.querySelector(".tm-grid");
    // Tap to count one; hold to keep counting (slowly at first, then faster).
    let hold = null;
    const stopHold = () => { if (hold) { clearTimeout(hold.t); hold = null; } };
    grid.addEventListener("pointerdown", e => {
      const b = e.target.closest("[data-tm]"); if (!b) return;
      e.preventDefault(); stopHold();
      const i = +b.dataset.tm, d = +b.dataset.d;
      bump(i, d);
      let n = 0;
      const again = () => { bump(i, d); n++; hold.t = setTimeout(again, n > 10 ? 70 : 160); };
      hold = { t: setTimeout(again, 480) };
      b.classList.add("down");
      const up = () => { stopHold(); b.classList.remove("down"); };
      b.addEventListener("pointerup", up, { once: true });
      b.addEventListener("pointerleave", up, { once: true });
      b.addEventListener("pointercancel", up, { once: true });
    });
    grid.addEventListener("contextmenu", e => e.preventDefault());
    grid.addEventListener("click", e => {
      const x = e.target.closest("[data-tmx]");
      if (x) {
        const panel = x.parentElement.querySelector(".tm-x");
        panel.innerHTML = extrasHTML(+x.dataset.tmx); panel.hidden = false; return;
      }
      if (e.target.closest("[data-tmclose]")) { tableRender(); return; }
      const b = e.target.closest("button"); if (!b || b.dataset.tm != null) return;
      const d = +b.dataset.d || 0;
      if (b.dataset.lp != null) { const p = LC.players[+b.dataset.lp]; p.poison = Math.max(0, p.poison + d); }
      else if (b.dataset.lcd != null) { const p = LC.players[+b.dataset.lcd], j = +b.dataset.from, was = p.cmd[j] || 0, now = Math.max(0, was + d); p.life -= now - was; p.cmd[j] = now; }
      else return;
      save(); vib();
      const panel = b.closest(".tm-x"), i = +(b.dataset.lp ?? b.dataset.lcd);
      panel.innerHTML = extrasHTML(i);
      tileUpdate(i);
    });
    // The back button (or swipe) leaves table view instead of the page.
    window.addEventListener("popstate", () => { if (!tm.hidden) tableClose(); });
  }
  $("lcTable").onclick = () => { history.pushState({ table: 1 }, ""); tableOpen(); };

  // ---------- games log ----------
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
    const players = draft.players.map((p, i) => ({ name: p.name.trim() || `Player ${i + 1}`, deck: p.deck.trim() }));
    try {
      show(await api("/api/games/add", { date: $("gDate").value, turns: $("gTurns").value, notes: $("gNotes").value, winner: draft.winner, players }));
      toast("Game saved"); draft = null; $("gTurns").value = ""; $("gNotes").value = ""; renderForm();
    } catch (e) { toast(e.message); }
  };
  const bars = rows => rows.length ? rows.slice(0, 12).map(r => `<div class="r"><span>${esc(r.label)}</span><span class="tr"><i style="width:${Math.round(r.wins / r.games * 100)}%"></i></span><span class="v">${r.wins}/${r.games} · ${Math.round(r.wins / r.games * 100)}%</span></div>`).join("") : '<p class="sub">No games yet.</p>';
  function show(js) {
    games = js.games || [];
    $("gCount").textContent = games.length ? `${games.length} game${games.length === 1 ? "" : "s"}` : "";
    $("gByPlayer").innerHTML = bars(js.stats.players); $("gByDeck").innerHTML = bars(js.stats.decks);
    $("gList").innerHTML = games.length ? games.map(g => `<div class="game">
        <div>${g.players.map((p, i) => `<span class="${g.winner === i ? "win" : ""}">${esc(p.name)}${p.deck ? ` <span class="sub">(${esc(p.deck)})</span>` : ""}${g.winner === i ? " 🏆" : ""}</span>`).join(" · ")}</div>
        <div class="meta"><span>${esc(g.date)}</span>${g.turns ? `<span>${g.turns} turns</span>` : ""}${g.notes ? `<span>${esc(g.notes)}</span>` : ""}<button class="link-btn" data-gdel="${esc(g.id)}">Delete</button></div></div>`).join("")
      : '<p class="results-empty">No games logged yet. Log one after your next pod.</p>';
  }
  $("gList").onclick = async e => {
    const b = e.target.closest("[data-gdel]"); if (!b) return;
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Delete for good?"; return; }
    try { show(await api("/api/games/delete", { id: b.dataset.gdel })); toast("Game deleted"); } catch (err) { toast(err.message); }
  };

  load(); renderLife(); renderForm();
  try { if (localStorage.getItem(TABLE_KEY)) { history.pushState({ table: 1 }, ""); tableOpen(); } } catch (e) { }
  api("/api/games").then(js => { show(js); renderForm(); }).catch(e => toast(e.message));
  api("/api/decks").then(js => { decks = js.decks || []; $("gDecks").innerHTML = decks.map(d => `<option value="${esc(d.name)}">`).join(""); }).catch(() => { });
})();
