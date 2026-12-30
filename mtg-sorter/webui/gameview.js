// How a game looks, on the Play page (one phone for the table) and at a shared table
// (/table/<code>, everyone's own phone): the full-screen table view, a player's counters,
// the turn bar and the planes. It draws the game it's given and hands every tap to `act`.
//   SortRGameView({ game: () => {...}, act: op => {...}, now: () => ms, over: () => null,
//                   save: seatId => {...}, changed: () => draw everything again })
window.SortRGameView = opts => {
  "use strict";
  const G = window.SortRGame, { esc } = MTG;
  const HUES = [262, 18, 160, 205, 330, 45];
  const TABLE_KEY = "mtg-life-table";
  // Which way each tile faces, by number of players: 0 = the bottom edge, 180 = the top,
  // 90 / 270 = the left / right edge. A tile spanning both columns is marked "w".
  const FACING = {
    1: ["0"], 2: ["180", "0"], 3: ["180w", "0", "0"], 4: ["180", "180", "0", "0"],
    5: ["180w", "90", "270", "0", "0"], 6: ["180", "180", "90", "270", "0", "0"],
  };
  // Around the table, clockwise: the order tiles are filled in, so "next player" is the one
  // sitting next to you and not the one across.
  const AROUND = { 4: [0, 1, 3, 2], 5: [0, 2, 4, 3, 1], 6: [0, 1, 3, 5, 4, 2] };
  const vib = () => { try { navigator.vibrate && navigator.vibrate(8); } catch (e) { } };
  const op = o => `data-op="${esc(JSON.stringify(o))}"`;
  const seatOf = id => opts.game().seats.find(s => s.id === id);
  const hue = s => HUES[Math.max(0, opts.game().seats.indexOf(s)) % HUES.length];
  const ICON = {
    crown: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18h16l1.2-10-5.2 4-4-7-4 7-5.2-4L4 18Z" fill="currentColor"/></svg>',
    flag: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 8v8l8 5 8-5V8l-8-5Zm0 5 4 2.5v4L12 17l-4-2.5v-4L12 8Z" fill="currentColor"/></svg>',
    x: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
    pause: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13M16 5.5v13" stroke="currentColor" stroke-width="3" stroke-linecap="round"/></svg>',
    play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7L8 5Z" fill="currentColor"/></svg>',
  };

  // ---------- a player's counters ----------
  const NAMES = { poison: "Poison", energy: "Energy", exp: "Experience", rad: "Rad" };
  const SHORT = { poison: "poison", energy: "energy", exp: "exp", rad: "rad" };
  const row = (label, o, v) => `<div class="gv-row"><span>${label}</span><button type="button" class="btn ghost" ${op({ ...o, by: -1 })} aria-label="${label}: one less">−</button><b>${v}</b><button type="button" class="btn ghost" ${op({ ...o, by: 1 })} aria-label="${label}: one more">+</button></div>`;
  const toggle = (label, on, o) => `<button type="button" class="btn ghost gv-toggle" aria-pressed="${!!on}" ${op(o)}>${label}</button>`;
  // The two everyone needs: poison, and damage from each commander.
  function mainRows(s) {
    const g = opts.game();
    return row("Poison", { do: "count", seat: s.id, what: "poison" }, s.poison)
      + g.seats.filter(o => o !== s).map(o => {
        const hit = s.cmd[o.id] || [0, 0];
        return row(`From ${esc(o.name)}`, { do: "cmd", seat: s.id, from: o.id, which: 0 }, hit[0])
          + (o.partner || hit[1] ? row(`From ${esc(o.name)}’s partner`, { do: "cmd", seat: s.id, from: o.id, which: 1 }, hit[1]) : "");
      }).join("");
  }
  function moreRows(s) {
    const g = opts.game(), out = G.isOut(s);
    return ["energy", "exp", "rad"].map(k => row(NAMES[k], { do: "count", seat: s.id, what: k }, s[k])).join("")
      + `<div class="gv-toggles">
        ${toggle("Monarch", g.monarch === s.id, { do: "mark", what: "monarch", seat: g.monarch === s.id ? null : s.id })}
        ${toggle("Initiative", g.initiative === s.id, { do: "mark", what: "initiative", seat: g.initiative === s.id ? null : s.id })}
        ${toggle("Two commanders", s.partner, { do: "partner", seat: s.id, on: !s.partner })}
        ${toggle(out ? "Back in the game" : "Out of the game", false, { do: "out", seat: s.id, to: !out })}
      </div>`;
  }
  // What to show at a glance: only what isn't zero.
  function badges(s) {
    const g = opts.game(), out = [];
    if (g.monarch === s.id) out.push(`<i class="gv-badge gold">${ICON.crown}Monarch</i>`);
    if (g.initiative === s.id) out.push(`<i class="gv-badge">${ICON.flag}Initiative</i>`);
    for (const k of G.COUNTERS) if (s[k]) out.push(`<i class="gv-badge${k === "poison" && s[k] >= 7 ? " hot" : ""}">${s[k]} ${SHORT[k]}</i>`);
    const cmd = Math.max(0, ...Object.values(s.cmd).flat());
    if (cmd) out.push(`<i class="gv-badge${cmd >= 15 ? " hot" : ""}">${cmd} cmdr</i>`);
    return out.join("");
  }

  // ---------- whose turn, and for how long ----------
  const clock = ms => { const t = Math.floor(ms / 1000); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
  function tick() {
    const t = opts.game()?.turn; if (!t) return;
    const words = clock(G.spent(t, opts.now()));
    document.querySelectorAll("[data-clock]").forEach(el => { if (el.textContent !== words) el.textContent = words; });
  }
  setInterval(tick, 500);
  function turnBar() {
    const g = opts.game(), t = g.turn, s = t && seatOf(t.seat);
    if (!s) return `<button type="button" class="btn ghost" ${op({ do: "roll", what: "first" })}${g.seats.length < 2 ? " disabled" : ""}>Who goes first?</button><span class="sub">Picks someone and starts the turn timer</span>`;
    return `<span class="gv-turn" style="--h:${hue(s)}"><span><b>${esc(s.name)}</b><small>Round ${t.round}</small></span><b class="gv-clock${t.paused ? " paused" : ""}" data-clock>${clock(G.spent(t, opts.now()))}</b></span>
      <button type="button" class="btn ghost gv-ico" ${op({ do: "pause", on: !t.paused })} aria-label="${t.paused ? "Start the timer again" : "Pause the timer"}">${t.paused ? ICON.play : ICON.pause}</button>
      <button type="button" class="btn primary" ${op({ do: "next", k: t.k })}>Next player</button>`;
  }

  // ---------- the dice, said in words ----------
  function said() {
    const g = opts.game(), d = g.said; if (!d) return "";
    if (d.what === "first") { const s = seatOf(d.seat); return s ? `${s.name} goes first` : ""; }
    if (d.what === "coin") return d.n === 1 ? "Heads" : "Tails";
    if (d.what === "plane") return d.n === 1 ? "Planeswalk!" : d.n === 6 ? "Chaos ensues!" : "Blank";
    return `${d.what}: ${d.n}`;
  }

  // ---------- Planechase ----------
  let deck = null, asked = false;
  const planePic = (c, size) => `https://cards.scryfall.io/${size}/front/${c.id[0]}/${c.id[1]}/${c.id}.webp`;
  function plane() {
    const p = opts.game().planes; if (!p) return null;
    if (!deck) {
      if (!asked) { asked = true; fetch("/static/planes.json").then(r => r.json()).then(js => { deck = js; opts.changed(); }).catch(() => { asked = false; }); }
      return null;
    }
    if (plane.seed !== p.seed) { plane.seed = p.seed; plane.order = G.shuffled(deck, p.seed); }
    return plane.order[p.at % plane.order.length];
  }
  function planeHTML() {
    const p = opts.game().planes; if (!p) return "";
    const c = plane();
    return `<div class="gv-plane">${c ? `<div class="gv-plane-pic"><img src="${esc(planePic(c, "display"))}" alt="" loading="lazy"></div>
        <div class="gv-plane-words"><b>${esc(c.n)}</b><small>${esc(c.t)}</small><p>${esc(c.o)}</p></div>` : '<p class="sub">Shuffling the planes…</p>'}
      <div class="gv-plane-do">
        <button type="button" class="btn primary" ${op({ do: "roll", what: "plane" })}>Roll the planar die${p.rolls ? ` <small>costs {${p.rolls}}</small>` : " <small>free</small>"}</button>
        <button type="button" class="btn ghost" ${op({ do: "walk" })}>Next plane</button>
        <button type="button" class="btn ghost" ${op({ do: "planes", on: false })}>Stop Planechase</button>
      </div></div>`;
  }

  // ---------- the end of the game ----------
  let keepOn = null;       // "Keep playing" was pressed for this winner
  function winHTML() {
    const over = opts.over(), g = opts.game(), id = over ? over.winner : G.lastOne(g), s = id && seatOf(id);
    if (!over && (!s || keepOn === id)) { if (!s) keepOn = null; return ""; }
    return `<div class="gv-win" style="--h:${s ? hue(s) : 262}"><b>${esc(s ? s.name : "Someone")} ${over ? "won" : "wins!"}</b>
      ${over ? `<span>${over.words || (over.logs ? "Saved in the games log" : "The game is over")}</span><button type="button" class="btn primary" ${op({ do: "new" })}>Play again</button>`
        : `<button type="button" class="btn primary" data-gvsave="${esc(id)}">Save the game</button><button type="button" class="btn ghost" data-gvkeep="${esc(id)}">Keep playing</button>`}</div>`;
  }

  // ---------- table view: the phone lies in the middle of the table ----------
  // Every player gets a big tile facing their side of the table: tap the left half to lose
  // a life, the right half to gain one, hold to keep counting. The change shows next to the
  // total for a moment (−3), and everything else sits behind each tile's More button. The
  // round button in the middle has the dice, the timer, a new game and the way out.
  let tm = null, sheet = null, planesOpen = false, pend = {}, pendT = {}, lives = {}, drawn = "";
  function tileHTML(s, face) {
    const g = opts.game(), deg = parseInt(face, 10), out = G.isOut(s), turn = g.turn && g.turn.seat === s.id;
    return `<div class="tm-tile${face.endsWith("w") ? " wide" : ""}${out ? " out" : ""}${turn ? " turn" : ""}" data-t="${esc(s.id)}" style="--h:${hue(s)}">
      <div class="tm-in r${deg}">
        <button type="button" class="tm-half minus" data-tm="${esc(s.id)}" data-d="-1" aria-label="${esc(s.name)}: lose 1 life"><span>−</span></button>
        <button type="button" class="tm-half plus" data-tm="${esc(s.id)}" data-d="1" aria-label="${esc(s.name)}: gain 1 life"><span>+</span></button>
        <div class="tm-name">${esc(s.name)}</div>
        <div class="tm-life"><b>${s.life}</b><i class="tm-delta"></i></div>
        <div class="tm-foot"><div class="tm-badges">${badges(s)}</div>
          <button type="button" class="tm-extra" data-tmx="${esc(s.id)}" aria-label="Counters and commander damage for ${esc(s.name)}">More</button>
          ${turn ? `<button type="button" class="tm-extra go" ${op({ do: "next", k: g.turn.k })}>Pass turn <small data-clock>${clock(G.spent(g.turn, opts.now()))}</small></button>` : ""}</div>
        ${out ? '<div class="tm-out">Out</div>' : ""}
      </div></div>`;
  }
  const sheetHTML = s => `<div class="tm-xhead"><b>${esc(s.name)}</b><button type="button" class="btn ghost" data-tmclose>Done</button></div>${mainRows(s)}${moreRows(s)}`;
  // Remember each life total, so a change (from any phone) shows as −3 for a moment.
  function deltas() {
    for (const s of opts.game().seats) {
      const was = lives[s.id]; lives[s.id] = s.life;
      if (was === undefined || was === s.life) continue;
      pend[s.id] = (pend[s.id] || 0) + s.life - was;
      clearTimeout(pendT[s.id]); pendT[s.id] = setTimeout(() => { pend[s.id] = 0; showDelta(s.id); }, 1800);
    }
  }
  function showDelta(id) {
    document.querySelectorAll(`[data-t="${CSS.escape(id)}"] .tm-delta`).forEach(d => {
      const v = pend[id] || 0;
      if (v) d.textContent = v > 0 ? "+" + v : "−" + -v;
      d.classList.toggle("show", !!v); d.classList.toggle("up", v > 0);
    });
  }
  // Tiles are only drawn anew when more than a life total changed, so a held finger keeps
  // counting on the button it started on.
  function tiles(box, list, facing) {
    const g = opts.game();
    const key = JSON.stringify([list.map(s => [s.id, s.name, G.isOut(s), badges(s)]), facing, g.turn && [g.turn.seat, g.turn.k]]);
    if (box.dataset.drawn !== key) { box.innerHTML = list.map((s, i) => tileHTML(s, facing[i] || "0")).join(""); box.dataset.drawn = key; }
    else for (const s of list) box.querySelector(`[data-t="${CSS.escape(s.id)}"] .tm-life b`).textContent = s.life;
    for (const s of list) showDelta(s.id);
  }
  function tableRender() {
    if (!tm || tm.hidden) return;
    const g = opts.game(), n = g.seats.length, face = FACING[n] || FACING[4], order = AROUND[n];
    const grid = tm.querySelector(".tm-grid");
    grid.classList.toggle("n1", n === 1);
    for (const k of [2, 3, 4, 5, 6]) grid.classList.toggle("n" + k, n === k);
    const list = order ? order.map((_, i) => g.seats[order.indexOf(i)]) : g.seats;
    tiles(grid, list, face);
    const over = tm.querySelector(".tm-sheet"), s = sheet && seatOf(sheet);
    if (!s) { over.hidden = true; sheet = null; }
    else {
      const top = over.querySelector(".tm-x")?.scrollTop || 0, i = list.indexOf(s);
      over.hidden = false; over.style.setProperty("--h", hue(s));
      over.innerHTML = `<div class="tm-in r${parseInt(face[i] || "0", 10)}"><div class="tm-x">${sheetHTML(s)}</div></div>`;
      over.querySelector(".tm-x").scrollTop = top;
    }
    tm.querySelector(".tm-win").innerHTML = winHTML();
    const menu = tm.querySelector(".tm-menu");
    if (!menu.hidden) menuDraw();
    const pl = tm.querySelector(".tm-planes");
    pl.hidden = !(planesOpen && g.planes);
    if (!pl.hidden) pl.innerHTML = `<button type="button" class="tm-menu-x" data-tmplanes aria-label="Close the planes">${ICON.x}</button>${rollSaid("plane")}${planeHTML()}`;
  }
  const rollSaid = only => { const d = opts.game().said; return d && (!only || d.what === only) && opts.now() - d.at < 15000 ? `<b class="tm-roll">${esc(said())}</b>` : ""; };
  let saidAt = null;
  function menuDraw() {
    const g = opts.game(), t = g.turn, roll = tm.querySelector(".tm-menu .tm-roll");
    const fresh = g.said && opts.now() - g.said.at < 15000;
    roll.textContent = fresh ? said() : "Pick one";
    if (fresh && saidAt !== null && saidAt !== g.said.at) { roll.classList.remove("pop"); void roll.offsetWidth; roll.classList.add("pop"); }
    saidAt = g.said ? g.said.at : 0;
    tm.querySelector(".tm-game").innerHTML =
      `<button type="button" class="btn ghost" ${t ? op({ do: "pause", on: !t.paused }) : op({ do: "roll", what: "first" })}>${t ? (t.paused ? "Start the timer again" : "Pause the timer") : "Start the turn timer"}</button>
       <button type="button" class="btn ghost" ${op({ do: "day", to: g.day === "day" ? "night" : g.day === "night" ? null : "day" })}>${g.day === "day" ? "It’s day" : g.day === "night" ? "It’s night" : "Day and night"}</button>
       ${g.planes ? '<button type="button" class="btn ghost" data-tmplanes>Show the plane</button>' : `<button type="button" class="btn ghost" ${op({ do: "planes", on: true })} data-tmplanes>Planechase</button>`}`;
  }
  function menuShow(on) {
    const menu = tm.querySelector(".tm-menu"), fresh = tm.querySelector("[data-tmnew]");
    menu.hidden = !on; tm.querySelector(".tm-hub").setAttribute("aria-expanded", on);
    if (on) { fresh.dataset.sure = ""; fresh.innerHTML = "New game <small>(press twice)</small>"; tableRender(); }
  }
  function open(push = true) {
    if (!tm) build();
    if (push) history.pushState({ table: 1 }, "");
    tm.hidden = false; document.documentElement.classList.add("tm-on");
    tableRender();
    try { localStorage.setItem(TABLE_KEY, "1"); } catch (e) { }
    const fs = document.documentElement.requestFullscreen;
    if (fs && matchMedia("(pointer: coarse)").matches) fs.call(document.documentElement, { navigationUI: "hide" }).catch(() => { });
    SortRScreenPill.start();
  }
  function close() {
    tm.hidden = true; document.documentElement.classList.remove("tm-on"); sheet = null;
    planesOpen = false; menuShow(false);
    try { localStorage.removeItem(TABLE_KEY); } catch (e) { }
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => { });
    opts.changed();
  }
  function build() {
    tm = document.createElement("div");
    tm.className = "table-mode"; tm.hidden = true;
    tm.setAttribute("role", "dialog"); tm.setAttribute("aria-label", "Life counter, table view");
    tm.innerHTML = `<div class="tm-grid"></div>
      <button type="button" class="tm-hub" aria-label="Menu: dice, timer, new game, leave table view" aria-expanded="false"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9" cy="9" r="1.5" fill="currentColor"/><circle cx="15" cy="15" r="1.5" fill="currentColor"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/></svg></button>
      <div class="tm-sheet" hidden></div><div class="tm-win"></div><div class="tm-planes" hidden></div>
      <div class="tm-menu" hidden>
        <button type="button" class="tm-menu-x" data-tmshut aria-label="Close the menu">${ICON.x}</button>
        <b class="tm-roll" aria-live="polite">Pick one</b>
        <div class="tm-menu-grid">
          <button type="button" class="btn ghost" ${op({ do: "roll", what: "first" })}>Who goes first?</button>
          <button type="button" class="btn ghost" ${op({ do: "roll", what: "coin" })}>Flip a coin</button>
          <button type="button" class="btn ghost" ${op({ do: "roll", what: "d6" })}>Roll d6</button>
          <button type="button" class="btn ghost" ${op({ do: "roll", what: "d20" })}>Roll d20</button>
        </div>
        <div class="tm-menu-grid tm-game"></div>
        <button type="button" class="awake-pill tm-awake" aria-pressed="true"><i></i><span>Screen stays on</span></button>
        <div class="tm-menu-grid">
          <button type="button" class="btn ghost" data-tmnew>New game <small>(press twice)</small></button>
          <button type="button" class="btn primary" data-tmexit>Leave table view</button>
        </div>
      </div>`;
    document.body.append(tm);
    SortRScreenPill(tm.querySelector(".tm-awake"));
    const menu = tm.querySelector(".tm-menu"), planes = tm.querySelector(".tm-planes");
    tm.querySelector(".tm-hub").onclick = () => menuShow(menu.hidden);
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
    document.addEventListener("keydown", e => {
      if (e.key !== "Escape" || tm.hidden) return;
      if (!planes.hidden) { planesOpen = false; tableRender(); } else if (!menu.hidden) menuShow(false);
    });
    tm.addEventListener("click", e => {
      const b = e.target.closest("button"); if (!b) return;
      if (b.dataset.tmx) { sheet = b.dataset.tmx; tableRender(); }
      else if (b.hasAttribute("data-tmclose")) { sheet = null; tableRender(); }
      else if (b.hasAttribute("data-tmshut")) menuShow(false);
      else if (b.hasAttribute("data-tmplanes")) { planesOpen = planes.hidden; menuShow(false); tableRender(); }
      else if (b.hasAttribute("data-tmexit")) { if (history.state && history.state.table) history.back(); else close(); }
      else if (b.hasAttribute("data-tmnew")) {
        if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Start over for sure?"; return; }
        opts.act({ do: "new" }); menuShow(false);
      }
    });
    listen(tm);
    // The back button (or swipe) leaves table view instead of the page.
    window.addEventListener("popstate", () => { if (!tm.hidden) close(); });
  }

  // ---------- taps, wherever the game is drawn ----------
  // Tap to count one; hold to keep counting (slowly at first, then faster).
  let hold = null;
  const stopHold = () => { if (hold) { clearTimeout(hold.t); hold.b.classList.remove("down"); hold = null; } };
  for (const ev of ["pointerup", "pointercancel", "blur"]) window.addEventListener(ev, stopHold);
  function listen(el) {
    el.addEventListener("pointerdown", e => {
      const b = e.target.closest("[data-tm]"); if (!b || e.button) return;
      e.preventDefault(); stopHold();
      const count = () => { opts.act({ do: "life", seat: b.dataset.tm, by: +b.dataset.d }); vib(); };
      count();
      let n = 0;
      const again = () => { count(); n++; if (hold) hold.t = setTimeout(again, n > 10 ? 70 : 160); };
      hold = { b, t: setTimeout(again, 480) }; b.classList.add("down");
      b.addEventListener("pointerleave", stopHold, { once: true });
    });
    el.addEventListener("contextmenu", e => { if (e.target.closest("[data-tm]")) e.preventDefault(); });
    el.addEventListener("click", e => {
      const b = e.target.closest("button"); if (!b) return;
      // A tile's half tapped with the keyboard or a screen reader: no finger went down.
      if (b.dataset.tm && e.detail === 0) opts.act({ do: "life", seat: b.dataset.tm, by: +b.dataset.d });
      if (b.dataset.op) { opts.act(JSON.parse(b.dataset.op)); vib(); }
      if (b.dataset.gvsave) opts.save(b.dataset.gvsave);
      if (b.dataset.gvkeep) { keepOn = b.dataset.gvkeep; opts.changed(); }
    });
  }
  // Called after every change, before the page draws its own parts.
  function render() { deltas(); tableRender(); }
  const wasOpen = () => { try { return !!localStorage.getItem(TABLE_KEY); } catch (e) { return false; } };
  return { render, listen, open, wasOpen, tiles, mainRows, moreRows, badges, turnBar, said, planeHTML, winHTML, hue, op, ICON, close: () => tm && !tm.hidden && close(), get tableOpen() { return !!tm && !tm.hidden; } };
};
