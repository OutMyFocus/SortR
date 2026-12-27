// "Binder: page 17, pocket 6" for a card the Scan page shows: where it goes in a binder of its
// set, laid out the way the Sets page is set to show one (its view and pockets a page).
(() => {
  const B = window.BINDER, RETRY = 60000;      // a set that couldn't be loaded is asked for again after this long
  const sets = new Map();                      // set code -> { cards } or { failed: when } or {} while it loads

  function look() {
    try { return JSON.parse(localStorage.getItem("mtg-sets-look") || "{}") || {}; } catch (e) { return {}; }
  }

  // The set's cards, or null until they are here (then POCKET.changed is called, to draw again).
  function cardsOf(set) {
    const kept = sets.get(set);
    if (kept && (!kept.failed || Date.now() - kept.failed < RETRY)) return kept.cards || null;
    sets.set(set, {});
    fetch("/api/sets/" + encodeURIComponent(set))
      .then(r => { if (!r.ok) throw new Error("no such set"); return r.json(); })
      .then(js => { sets.set(set, { cards: js.cards }); window.POCKET.changed(); })
      .catch(() => { if (!sets.get(set)?.cards) sets.set(set, { failed: Date.now() }); });
    return null;
  }

  function place(card) {
    if (!card?.set || card.number == null) return null;
    const cards = cardsOf(String(card.set).toUpperCase());
    return cards && B.place(cards, card.number, look());
  }
  const spot = p => `page ${p.page}, pocket ${p.pocket}`;

  function line(card) {
    const p = place(card);
    if (!p) return "";
    if (!p.page) return look().scope === "extras" ? "Binder: no pocket, it isn't one of the main cards or extras" : "Binder: no pocket, it isn't one of the main cards";
    return `Binder: ${p.twin ? `a version of #${p.twin}, ` : ""}${spot(p)} (${p.where})`;
  }
  function short(card) { const p = place(card); return p?.page ? spot(p) : ""; }

  window.POCKET = { line, short, changed: () => {} };
})();
