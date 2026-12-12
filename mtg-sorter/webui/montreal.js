// Montreal store prices for one exact printing (set, collector number, foil): Face to Face
// Games first, then Card Brawlers and L'Univers de la Carte (see mtgscanner/montreal.py).
// A store that only has other printings of the card shows nothing. Used by the scanner's card panel
// and the Collection's card details:  Montreal.show(element, card)
window.Montreal = (() => {
  // Where the account is (mtgscanner/region.py). The Canadian stores are only asked for
  // accounts in Canada; anyone else gets links to the market their prices come from.
  const place = window.SORTR_PLACE || { country: "CA", market: "ca", montreal: true };
  const canada = place.market === "ca";
  const title = place.montreal ? "Montreal stores" : "Canadian stores";
  const MARKETS = {
    tcgplayer: { name: "TCGplayer", url: n => "https://www.tcgplayer.com/search/magic/product?q=" + encodeURIComponent(n) },
    cardmarket: { name: "Cardmarket", url: n => "https://www.cardmarket.com/en/Magic/Products/Search?searchString=" + encodeURIComponent(n) },
  };
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => window.sortrMoney ? window.sortrMoney(window.sortrFromCad(v)) : "$" + Number(v).toFixed(2);   // store prices are Canadian
  const answers = new Map();   // the same card again (rescans, reopening details) answers at once

  const style = document.createElement("style");
  style.textContent = `
    .mtl { margin-top: 12px; padding: 10px 12px; border: 1px solid var(--line); border-radius: calc(var(--radius, 12px) * .7); background: var(--raised); font-size: .9rem; }
    .mtl-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; margin-bottom: 6px; font-weight: 650; }
    .mtl-head small, .mtl .note { color: var(--muted); font-weight: 400; font-size: .8rem; }
    .mtl ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
    .mtl li { display: grid; grid-template-columns: minmax(0, 1fr) auto; column-gap: 10px; align-items: baseline; }
    .mtl li > a, .mtl li > span:first-child { grid-column: 1; grid-row: 1; }
    .mtl li a { color: inherit; text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .mtl li a:hover { text-decoration: underline; }
    .mtl li .tag { grid-column: 1; grid-row: 2; color: var(--muted); font-size: .76rem; }
    .mtl li .tag.exact { color: var(--accent); }
    .mtl li b { grid-column: 2; grid-row: 1; font-variant-numeric: tabular-nums; }
    .mtl li.out b { color: var(--muted); font-weight: 500; }
    .mtl li.first a { font-weight: 600; }
    .mtl-links { margin-top: 8px; color: var(--muted); font-size: .8rem; }
    .mtl-links a { color: var(--accent); }
    td .mtl-store { display: block; color: var(--muted); font-size: .72rem; }`;
  document.head.appendChild(style);

  function params(c) {
    return new URLSearchParams({ name: c.name || "", set: c.set || "", set_name: c.set_name || "", number: c.number || "", foil: c.foil ? "1" : "0" });
  }

  function render(el, d) {
    const when = d.checked === "today" ? "today" : d.date ? `price check of ${d.date}` : "";
    const rows = (d.stores || []).map((s, i) => `<li class="${i === 0 ? "first" : ""} ${s.in_stock === false ? "out" : ""}">
        ${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title || s.store)}">${esc(s.store)}</a>` : `<span>${esc(s.store)}</span>`}
        <span class="tag exact">${["this printing", s.checked === "weekly" && d.checked === "today" ? "weekly price" : ""].filter(Boolean).join(" · ")}${s.in_stock === false ? " · out of stock" : ""}</span>
        <b>${money(s.price)}</b></li>`).join("");
    const links = (d.links || []).map(l => `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.store)}</a>`).join(" · ");
    el.innerHTML = `<div class="mtl-head">${title} <small>${esc(when)}${d.foil ? " · foil" : ""} · Near Mint</small></div>
      ${rows ? `<ul>${rows}</ul>` : `<div class="note">No ${place.montreal ? "Montreal" : "Canadian"} store lists this exact printing${d.foil ? " in foil" : ""} right now.</div>`}
      ${links ? `<div class="mtl-links">Also check: ${links}</div>` : ""}`;
  }

  // Outside Canada: where this account's prices come from, and where to look the card up.
  function elsewhere(el, c) {
    const first = place.market === "cardmarket" ? ["cardmarket", "tcgplayer"] : ["tcgplayer", "cardmarket"];
    const links = first.map(k => `<a href="${esc(MARKETS[k].url(c.name))}" target="_blank" rel="noopener">${MARKETS[k].name}</a>`).join(" · ");
    el.innerHTML = `<div class="mtl-head">Prices for ${esc(place.label || "you")} <small>${esc(place.source || "")}</small></div>
      <div class="mtl-links">Look it up: ${links}</div>`;
  }

  async function show(el, c) {
    if (!el) return;
    if (!c || !c.name) { el.hidden = true; el.dataset.key = ""; return; }
    if (!canada) { el.hidden = false; el.dataset.key = ""; return elsewhere(el, c); }
    const key = params(c).toString();
    if (el.dataset.key === key) return;   // already showing (or fetching) this card
    el.dataset.key = key; el.hidden = false;
    if (answers.has(key)) return render(el, answers.get(key));
    el.innerHTML = `<div class="mtl-head">${title} <small>checking Face to Face Games and others…</small></div>`;
    try {
      const r = await fetch("/api/montreal?" + key);
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || r.statusText);
      answers.set(key, d);
      if (el.dataset.key === key) render(el, d);
    } catch (e) {
      if (el.dataset.key === key) { el.innerHTML = `<div class="mtl-head">${title} <small>couldn't reach the stores</small></div>`; el.dataset.key = ""; }
    }
  }

  // The Collection table's Montreal cell: Face to Face Games' price for this exact printing,
  // or the next Montreal store's (named under the price) when it doesn't list it.
  function cell(c) {
    if (!c.mtl || !canada) return "";
    const notes = [c.mtl.store === "Face to Face Games" ? "" : c.mtl.store, c.mtl.in_stock === false ? "sold out" : ""];
    const note = notes.filter(Boolean).join(" · ");
    return `${money(c.mtl.price)}${note ? `<small class="mtl-store">${esc(note)}</small>` : ""}`;
  }

  // Outside Canada the Collection's Montreal column and its sort aren't shown.
  if (!canada) {
    const hide = document.createElement("style");
    hide.textContent = ".mtl-cell, th.mtl-col { display: none; }";
    document.head.appendChild(hide);
    const drop = () => document.querySelectorAll('option[value="mtl"]').forEach(o => o.remove());
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", drop); else drop();
  }

  return { show, cell, canada, title };
})();
