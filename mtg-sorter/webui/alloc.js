// The Decks page's "Cards your decks share": which decks want the same card, whether you
// own enough copies for all of them, and what is still to buy for real (missing cards and
// cards a proxy stands in for).
(() => {
  const { $, esc, money, toast, api, copy } = MTG;
  const FIRST = 12;
  let data = null, tab = "shared", all = false;
  // one little card per copy the decks need: filled = a real copy, striped = a proxy, empty = none
  const pips = c => {
    const n = Math.min(c.need, 8), real = Math.min(c.real, n), prox = Math.min(c.proxy + (c.proxied - Math.min(c.proxy, c.proxied)), n - real);
    return `<span class="alloc-pips" role="img" aria-label="${c.real} real, ${c.proxied} proxied, ${c.missing} missing of ${c.need}">${"<i class=\"real\"></i>".repeat(real)}${"<i class=\"prox\"></i>".repeat(Math.max(0, Math.min(prox, c.proxied)))}${"<i></i>".repeat(Math.max(0, n - real - Math.max(0, Math.min(prox, c.proxied))))}</span>`;
  };
  const decksOf = c => `<span class="alloc-decks">${c.decks.map(d => `<span>${esc(d.name)}${d.qty > 1 ? ` ×${d.qty}` : ""}</span>`).join("")}</span>`;
  function card(c) {
    const have = c.real + c.proxy, short = have < c.need && c.missing > 0;
    const state = short ? "short" : c.to_buy ? "" : "ok";
    const note = tab === "buy"
      ? `${c.missing ? `${c.missing} missing` : ""}${c.missing && c.proxied ? ", " : ""}${c.proxied ? `${c.proxied} proxied` : ""} · ${c.price == null ? "no price" : money(c.price) + (c.to_buy > 1 ? ` each, ${money(c.cost)}` : "")}`
      : short ? `${c.missing} deck slot${c.missing === 1 ? "" : "s"} can't be filled: move the card between decks, or get ${c.missing} more`
        : c.to_buy ? `Enough to play: ${c.proxied} of them ${c.proxied === 1 ? "is a proxy" : "are proxies"}` : `Every deck has its own copy${c.free ? `, ${c.free} spare` : ""}`;
    return `<div class="alloc-card ${state}"><div class="alloc-top"><b>${esc(c.name)}</b><span class="has">${c.real} of ${c.need}</span></div>${pips(c)}${decksOf(c)}<span class="sub">${esc(note)}</span></div>`;
  }
  function render() {
    const t = data.totals, list = tab === "shared" ? data.shared : data.buy;
    $("alloc").hidden = data.decks.length < 2 || !t.cards;   // one deck shares with nothing
    $("allocSub").textContent = `${data.decks.length} deck${data.decks.length === 1 ? "" : "s"}, ${t.cards.toLocaleString()} different cards between them`;
    $("allocTiles").innerHTML = `
      <div class="alloc-tile"><b>${t.shared}</b><span>cards in two or more decks</span></div>
      <div class="alloc-tile${t.short ? " bad" : ""}"><b>${t.short}</b><span>of those you're short of</span></div>
      <div class="alloc-tile"><b>${t.to_buy}</b><span>to buy for real (${t.missing} missing, ${t.proxied} proxied)</span></div>
      <div class="alloc-tile"><b>${money(t.cost)}</b><span>to own every card</span></div>`;
    for (const b of $("allocSeg").children) b.setAttribute("aria-pressed", b.dataset.a === tab);
    const shown = all ? list : list.slice(0, FIRST);
    $("allocList").innerHTML = shown.map(card).join("") || `<p class="alloc-none">${tab === "shared" ? "No card is in more than one deck." : "Nothing to buy: you own a real copy for every slot."}</p>`;
    $("allocMore").hidden = all || list.length <= FIRST;
    $("allocMore").textContent = `Show all ${list.length}`;
    $("allocCopy").hidden = tab !== "buy" || !data.buy.length;
  }
  const load = () => api("/api/decks/allocation").then(js => { data = js; render(); }).catch(() => {});
  $("allocSeg").onclick = e => { const b = e.target.closest("[data-a]"); if (b) { tab = b.dataset.a; all = false; render(); } };
  $("allocMore").onclick = () => { all = true; render(); };
  $("allocCopy").onclick = () => copy(data.buy.map(c => `${c.to_buy} ${c.name}`).join("\n")).then(() => toast(`Copied ${data.buy.length} cards to buy`));
  // Saving or deleting a deck changes the answer: ask again a moment after those buttons.
  for (const id of ["saveDeck", "heroSave", "deleteDeck"]) $(id)?.addEventListener("click", () => setTimeout(load, 900));
  load();
})();
