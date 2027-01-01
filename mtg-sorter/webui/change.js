// A change to a saved card, shown at once. The Collection page's buttons (foil, one more, one
// fewer, proxy, another printing, tags...) used to wait for the server to price and send the
// whole collection back: over a second a tap with 2,000 cards, and a second tap in that time
// hit a card that had just changed its key. Now the page makes the change itself, sends it, and
// puts the server's own numbers in when they come.
(() => {
  const KEY = /^(.*)#(foil|normal)(#proxy)?$/;
  const makeKey = (id, foil, proxy) => `${id}#${foil ? "foil" : "normal"}${proxy ? "#proxy" : ""}`;
  const round = v => Math.round(v * 100) / 100;

  // The card with these copies: what they're worth goes along with how many there are.
  function counted(c, qty) {
    return { ...c, qty, value: c.proxy ? 0 : c.price == null ? null : round(c.price * qty) };
  }

  // The copies under `key` become `next`, joining any that are there already.
  function put(cards, key, next) {
    const out = [];
    let there = cards.find(c => c.key === next.key && c.key !== key), placed = false;
    for (const c of cards) {
      if (c.key === key) { if (!there && !placed) { out.push(next); placed = true; } }
      else if (c === there) out.push(counted(c, c.qty + next.qty));
      else out.push(c);
    }
    return out;
  }

  const NAMES = (tags, t) => tags.filter(x => x.toLowerCase() !== t.toLowerCase());

  // What `change` does to these cards: { cards (a new list), keys: {old key: new key} }.
  // The same changes /api/collection/edit and /api/collection/details take. `print`: the
  // printing picked, as the page lists it. Prices of the new finish come with the answer.
  function apply(cards, change, print) {
    const keys = {};
    for (const key of change.keys || [change.key]) {
      const c = cards.find(x => x.key === key);
      if (!c) continue;
      const m = KEY.exec(key) || [key, c.id, c.foil ? "foil" : "normal"];
      let next = c;
      if (change.delete) next = null;
      else if (change.step) next = c.qty + change.step > 0 ? counted(c, c.qty + change.step) : null;
      else if (change.foil != null) next = { ...c, foil: change.foil, key: makeKey(m[1], change.foil, c.proxy) };
      else if (change.printing) {
        next = { ...c, id: change.printing, key: makeKey(change.printing, c.foil, c.proxy) };
        for (const k of ["set", "set_name", "number", "rarity", "image", "price"]) if (print && print[k] !== undefined) next[k] = print[k];
        next = counted(next, c.qty);
      } else {
        next = { ...c };
        if (change.proxy != null) { next.proxy = change.proxy; next.key = makeKey(m[1], c.foil, change.proxy); next = counted(next, c.qty); }
        if (change.condition) { next.condition = change.condition; next.mixed = false; }
        if (change.language) next.language = change.language;
        if (change.paid !== undefined) { next.paid = change.paid; next.paid_qty = change.paid == null ? 0 : c.qty;
          next.gain = change.paid == null || c.price == null || c.proxy ? null : round((c.price - change.paid) * c.qty); }
        if (change.add_tag) next.tags = [...NAMES(c.tags || [], change.add_tag), change.add_tag];
        if (change.remove_tag) next.tags = NAMES(c.tags || [], change.remove_tag);
        if (change.location != null) { next.places = change.location ? [{ place: change.location, qty: c.qty }] : [];
          next.place = change.location; next.loose = change.location ? 0 : c.qty; }
      }
      if (!next) { cards = cards.filter(x => x.key !== key); continue; }
      if (next.key !== key) keys[key] = next.key;
      cards = put(cards, key, next);
    }
    return { cards, keys };
  }

  const nameKey = n => String(n || "").split(" // ")[0].split("/")[0].trim().toLowerCase();

  // A short answer (js.changed: every printing of the cards named in js.names, as they are
  // now) put into the list. null when the list doesn't add up to the server's count after it:
  // cards came in from somewhere else meanwhile, so the whole list has to be read again.
  // `early`: more answers follow, only the last one's count is the list's.
  function merge(cards, js, early = false) {
    const names = new Set(js.names), out = [];
    let placed = false;
    for (const c of cards) {
      if (!names.has(nameKey(c.name))) out.push(c);
      else if (!placed) { out.push(...js.changed); placed = true; }
    }
    if (!placed) out.push(...js.changed);
    return early || out.reduce((n, c) => n + c.qty, 0) === js.summary.cards && out.length === js.summary.unique ? out : null;
  }

  window.SortRChange = { apply, merge };
})();
