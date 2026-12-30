// What each button on the life counter does to a game: the same rules as
// mtgscanner/table_rules.py, step for step (test_table.py plays both side by side). The Play
// page keeps its game with them on this phone, and at a shared table they show a tap at
// once, before the server has answered.
(function (root) {
  "use strict";
  const COUNTERS = ["poison", "energy", "exp", "rad"], MARKS = ["monarch", "initiative"];
  const MAX_SEATS = 6, MOST = 9999, LONGEST_TURN = 3600;
  const DICE = { coin: 2, d6: 6, d20: 20, plane: 6 };
  const no = why => { throw new Error(why); };
  const clamp = (n, low, high) => Math.max(low, Math.min(high, n));
  const whole = (v, low = -MOST, high = MOST) => Number.isInteger(v) ? clamp(v, low, high) : no("That has to be a whole number");
  const text = (v, length) => [...String(v ?? "").split(/\s+/).filter(Boolean).join(" ")].slice(0, length).join("").trim();

  const newSeat = (id, name, start, deck = "") => ({ id, name: text(name, 24) || "Player", deck: text(deck, 80), life: start, poison: 0, energy: 0, exp: 0, rad: 0, cmd: {}, partner: false, out: null });
  const newGame = (start = 40, seats = []) => ({ start, seats, monarch: null, initiative: null, day: null, first: null, turn: null, times: {}, began: null, planes: null, said: null });
  const find = (g, id) => g.seats.find(s => s.id === id) || no("That player isn't at the table any more");
  const isOut = s => s.out !== null ? s.out : s.life <= 0 || s.poison >= 10 || Object.values(s.cmd).some(h => h.some(n => n >= 21));
  const standing = g => g.seats.filter(s => !isOut(s));
  const lastOne = g => { const left = standing(g); return left.length === 1 && g.seats.length > 1 ? left[0].id : null; };
  const spent = (t, now) => clamp(t.ms + (t.paused ? 0 : Math.max(0, now - t.at)), 0, LONGEST_TURN * 1000);

  function begin(g, id, now, round = 1, k = 1) {
    g.turn = { seat: id, round, k, at: now, ms: 0, paused: false };
    if (g.planes) g.planes.rolls = 0;
  }
  function clockIn(g, now) {
    const t = g.turn; if (!t) return;
    const had = g.times[t.seat] || [0, 0];
    g.times[t.seat] = [had[0] + Math.floor(spent(t, now) / 1000), had[1] + 1];
  }
  function next(g, now) {
    const t = g.turn, ids = g.seats.map(s => s.id), at = ids.indexOf(t.seat), first = ids.indexOf(g.first);
    let round = t.round;
    for (let step = 1; step <= ids.length; step++) {
      const i = (at + step) % ids.length;
      if (i === first) round++;
      if (!isOut(g.seats[i])) { clockIn(g, now); begin(g, ids[i], now, round, t.k + 1); return; }
    }
  }
  function remove(g, id, now) {
    const ids = g.seats.map(s => s.id), t = g.turn, after = ids[(ids.indexOf(id) + 1) % ids.length];
    g.seats = g.seats.filter(s => s.id !== id);
    for (const s of g.seats) delete s.cmd[id];
    delete g.times[id];
    for (const m of MARKS) if (g[m] === id) g[m] = null;
    if (!g.seats.length) { g.turn = null; g.first = null; return; }
    if (g.first === id) g.first = after;
    if (t && t.seat === id) begin(g, after, now, t.round, t.k + 1);
  }

  // Do one step. `now` is the time in milliseconds; op.r is what the dice showed.
  function apply(g, op, now) {
    switch (op.do) {
      case "life": { const s = find(g, op.seat); s.life = clamp(s.life + whole(op.by), -MOST, MOST); break; }
      case "count": {
        const s = find(g, op.seat);
        if (!COUNTERS.includes(op.what)) no("There's no counter like that");
        s[op.what] = clamp(s[op.what] + whole(op.by), 0, MOST); break;
      }
      case "cmd": {
        const s = find(g, op.seat), o = find(g, op.from), w = op.which === 1 ? 1 : 0;
        const hits = s.cmd[o.id] || (s.cmd[o.id] = [0, 0]), was = hits[w];
        hits[w] = clamp(was + whole(op.by), 0, MOST);
        s.life = clamp(s.life - (hits[w] - was), -MOST, MOST); break;
      }
      case "partner": find(g, op.seat).partner = op.on === true; break;
      case "mark":
        if (!MARKS.includes(op.what)) no("There's nothing like that to hold");
        g[op.what] = op.seat != null ? find(g, op.seat).id : null; break;
      case "day": g.day = op.to === "day" || op.to === "night" ? op.to : null; break;
      case "name": {
        const s = find(g, op.seat);
        if ("name" in op) s.name = text(op.name, 24) || s.name;
        if ("deck" in op) s.deck = text(op.deck, 80);
        break;
      }
      case "out": find(g, op.seat).out = typeof op.to === "boolean" ? op.to : null; break;
      case "move": {
        const i = g.seats.indexOf(find(g, op.seat)), n = g.seats.length, j = (i + (whole(op.by) > 0 ? 1 : -1) + n) % n;
        [g.seats[i], g.seats[j]] = [g.seats[j], g.seats[i]]; break;
      }
      case "begin": { const s = find(g, op.seat); g.first = s.id; g.times = {}; g.began = now; begin(g, s.id, now); break; }
      case "next": if (g.turn && op.k === g.turn.k) next(g, now); break;
      case "turn": { const s = find(g, op.seat), t = g.turn; if (t) begin(g, s.id, now, t.round, t.k + 1); break; }
      case "pause": {
        const t = g.turn;
        if (t && t.paused !== (op.on === true)) { t.ms = spent(t, now); t.at = now; t.paused = !t.paused; }
        break;
      }
      case "clock_off": g.turn = null; g.first = null; g.times = {}; g.began = null; break;
      case "roll": {
        const r = whole(op.r, 1, MOST);
        if (op.what === "first") {
          const left = standing(g); if (!left.length) no("Nobody is left to go first");
          const s = left[(r - 1) % left.length];
          g.said = { what: "first", n: 0, seat: s.id, at: now };
          if (!g.turn) { g.first = s.id; g.times = {}; g.began = now; begin(g, s.id, now); }
        } else if (Object.hasOwn(DICE, op.what)) {
          const n = (r - 1) % DICE[op.what] + 1;
          g.said = { what: op.what, n, seat: null, at: now };
          if (op.what === "plane" && g.planes) { g.planes.rolls++; if (n === 1) g.planes.at++; }
        } else no("There's no dice like that");
        break;
      }
      case "planes": g.planes = op.on === true ? { seed: whole(op.r, 1, MOST), at: 0, rolls: 0 } : null; break;
      case "walk": if (g.planes) g.planes.at++; break;
      case "add": {
        if (g.seats.length >= MAX_SEATS) no(`Up to ${MAX_SEATS} players`);
        const id = text(op.id, 12);
        if (!id || g.seats.some(s => s.id === id)) no("That seat is taken");
        g.seats.push(newSeat(id, op.name, g.start, op.deck)); break;
      }
      case "remove": remove(g, find(g, op.seat).id, now); break;
      case "new": {
        const start = "start" in op ? whole(op.start, 1, 999) : g.start;
        Object.assign(g, newGame(start, g.seats.map(s => ({ ...newSeat(s.id, s.name, start, s.deck), partner: s.partner })))); break;
      }
      default: no("The table doesn't know that button");
    }
  }

  // The finished game as the games log keeps it: the players in turn order.
  function asLog(g, winner, now) {
    const ids = g.seats.map(s => s.id), t = g.turn;
    if (!ids.includes(winner)) no("Pick who won");
    const times = JSON.parse(JSON.stringify(g.times));
    if (t) { const had = times[t.seat] || [0, 0]; times[t.seat] = [had[0] + Math.floor(spent(t, now) / 1000), had[1] + 1]; }
    const first = Math.max(0, ids.indexOf(g.first)), order = [...g.seats.slice(first), ...g.seats.slice(0, first)];
    return {
      players: order.map(s => { const [secs, turns] = times[s.id] || [0, 0]; return { name: s.name, deck: s.deck, ...(turns ? { secs, turns } : {}) }; }),
      winner: order.findIndex(s => s.id === winner), turns: t ? t.round : null,
      minutes: g.began ? Math.max(1, Math.floor((now - g.began + 30000) / 60000)) : null, seated: g.first !== null,
    };
  }
  // The planar deck in the order this game shuffled it: the same on every phone.
  function shuffled(list, seed) {
    const out = [...list]; let x = seed * 2654435761 >>> 0 || 1;
    for (let i = out.length - 1; i > 0; i--) {
      x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
      const j = x % (i + 1); [out[i], out[j]] = [out[j], out[i]];
    }
    return out;
  }
  const RANDOM = { roll: true, planes: true };       // these need a throw of the dice (op.r)
  const chance = () => 1 + Math.floor(Math.random() * MOST);
  const api = { COUNTERS, MARKS, MAX_SEATS, RANDOM, newSeat, newGame, isOut, standing, lastOne, spent, apply, asLog, shuffled, chance };
  if (typeof module === "object" && module.exports) module.exports = api; else root.SortRGame = api;
})(typeof self === "undefined" ? this : self);
