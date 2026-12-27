// A set as a binder: its cards in pockets, page after page, in the order of their numbers.
// Nothing here touches the page, so the tests can run it: the Sets page draws what this works out.
(() => {
  const GAP_MOST = 12;      // up to this many numbers in a row that the card list lacks keep their pockets
  const GRIDS = { 4: [2, 2], 9: [3, 3], 12: [4, 3], 16: [4, 4] };      // pockets a page: across, down
  const ROWS = { 2: ["top", "bottom"], 3: ["top", "middle", "bottom"], 4: ["top", "second", "third", "bottom"] };
  const COLS = { 2: ["left", "right"], 3: ["left", "middle", "right"], 4: ["left", "2nd from the left", "3rd from the left", "right"] };

  const part = c => c.part || "main";
  // main: the set as numbered. extras: with the new cards numbered after it. all: every version.
  const inScope = (c, scope) => scope === "all" || part(c) === "main" || (scope === "extras" && part(c) === "extra");
  const pick = (cards, scope) => cards.filter(c => inScope(c, scope));
  const sameCard = c => String(c.name || "").split(" // ")[0].trim().toLowerCase();

  // The views worth offering for this set, each with its size and how much of it you have.
  function scopes(cards) {
    const has = p => cards.some(c => part(c) === p);
    const ids = !has("special") && !has("extra") ? ["all"] : has("extra") ? ["main", "extras", "all"] : ["main", "all"];
    return ids.map(id => { const mine = pick(cards, id); return { id, cards: mine.length, owned: mine.filter(c => c.qty).length }; });
  }

  // The view a set opens in: the one asked for, or the nearest the set has.
  function view(cards, wanted) {
    const ids = scopes(cards).map(s => s.id);
    return ids.includes(wanted) ? wanted : ids.includes("main") && wanted !== "all" ? "main" : "all";
  }

  // The number printed on the card as a whole number: 12 for "12" and "12a", none for "P7".
  const whole = number => { const m = /^(\d+)/.exec(String(number)); return m ? +m[1] : null; };

  // The pockets, in order: one per card of the view. A number the whole card list lacks keeps
  // an empty pocket (the card exists, it just isn't in the list yet), so the cards after it are
  // already where they will stay. A number that is another version's gets none.
  function slots(cards, scope) {
    const known = new Set(cards.map(c => whole(c.number)).filter(n => n !== null));
    const out = [];
    let last = 0;
    for (const c of pick(cards, scope)) {
      const n = whole(c.number);
      if (n !== null && last !== null && n > last + 1) {
        const lacking = [];
        for (let k = last + 1; k < n && lacking.length <= GAP_MOST; k++) if (!known.has(k)) lacking.push(k);
        if (lacking.length <= GAP_MOST) for (const k of lacking) out.push({ gap: String(k) });
      }
      out.push({ card: c });
      last = n;
    }
    return out;
  }

  function grid(per) {
    const n = GRIDS[per] ? +per : 9;
    return { per: n, cols: GRIDS[n][0], rows: GRIDS[n][1] };
  }

  // Where the pocket at this place (0 is the first) is: its page, its pocket on the page
  // (counted like reading: left to right, top to bottom), and that in words.
  function spot(index, per) {
    const g = grid(per), pocket = index % g.per;
    const row = Math.floor(pocket / g.cols), col = pocket % g.cols;
    return { page: Math.floor(index / g.per) + 1, pocket: pocket + 1, row: row + 1, col: col + 1,
             where: `${ROWS[g.rows][row]} row, ${COLS[g.cols][col]}` };
  }

  function pages(all, per) {
    const g = grid(per), out = [];
    const name = s => s.card ? s.card.number : s.gap;
    for (let i = 0; i < all.length; i += g.per) {
      const mine = all.slice(i, i + g.per), cards = mine.filter(s => s.card);
      out.push({ page: i / g.per + 1, slots: mine, start: i, from: name(mine[0]), to: name(mine[mine.length - 1]),
                 cards: cards.length, owned: cards.filter(s => s.card.qty).length });
    }
    return out;
  }

  // For a card you don't have: the other versions of it that you do have (any could fill its pocket).
  function others(cards) {
    const by = new Map();
    for (const c of cards) if (c.qty) by.set(sameCard(c), [...(by.get(sameCard(c)) || []), c]);
    return c => (c.qty ? [] : (by.get(sameCard(c)) || []).filter(o => o !== c));
  }

  // "37", "#037" or part of a name: the cards meant, each with the place of its pocket
  // (index into the pockets, -1 when this view has no pocket for it). A version without a
  // pocket of its own points at its main card's (twin).
  function find(cards, all, text) {
    const q = String(text || "").trim().toLowerCase().replace(/^#\s*/, "");
    if (!q) return [];
    const place = new Map(all.map((s, i) => [s.card, i]).filter(([c]) => c));
    const number = q.replace(/^0+(?=\d)/, "");
    let found = cards.filter(c => String(c.number).toLowerCase() === number);
    if (!found.length) {
      const named = cards.filter(c => String(c.name || "").toLowerCase().includes(q));
      found = named.filter(c => place.has(c));
      if (!found.length) found = named;
    }
    const out = [], seen = new Set();
    for (const c of found) {
      if (place.has(c)) { out.push({ card: c, index: place.get(c) }); continue; }
      const twin = cards.find(o => place.has(o) && sameCard(o) === sameCard(c));
      if (twin && seen.has(twin)) continue;
      seen.add(twin);
      out.push(twin ? { card: c, index: place.get(twin), twin } : { card: c, index: -1 });
    }
    return out.slice(0, 8);
  }

  // Where the card with this number goes, in the view and page size of `look`: its spot (with
  // `twin` when the pocket is its main card's), { page: 0 } when that view has no pocket for
  // it, or null when the set has no such number.
  function place(cards, number, look) {
    const card = cards.find(c => String(c.number) === String(number));
    if (!card) return null;
    const all = slots(cards, view(cards, look.scope));
    const at = c => all.findIndex(s => s.card === c);
    let index = at(card), twin = null;
    if (index < 0) {
      twin = cards.find(c => c !== card && sameCard(c) === sameCard(card) && at(c) >= 0);
      if (!twin) return { page: 0 };
      index = at(twin);
    }
    return twin ? { ...spot(index, look.per), twin: twin.number } : spot(index, look.per);
  }

  window.BINDER = { PER: [9, 12, 4, 16], scopes, view, pick, slots, grid, spot, pages, others, find, place };
})();
