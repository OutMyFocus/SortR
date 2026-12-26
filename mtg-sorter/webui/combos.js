// The Combos panel in the deck builder (Decks page). For a Commander deck it asks the
// server which known combos the deck holds and which are a single card short
// (/api/decks/combos, from Commander Spellbook). Missing cards you already own come
// first, because adding them is free; each can go into the deck with one press.
window.COMBOS = (() => {
  const { $, esc, toast, api } = MTG;
  const V = VAULT, { norm } = V;
  const answers = new Map();   // deck key -> the server's answer
  let deck = null, key = "", timer = null, asking = "", showAll = false;

  const names = d => [...new Set(d.list.map(x => x[0]).filter(n => n && !V.BASICS.has(norm(n))))];
  const keyOf = d => V.cmds(d).map(norm).sort().join("|") + "//" + names(d).map(norm).sort().join("|");
  const link = n => `<a class="cardlink" href="/cards?card=${encodeURIComponent(n)}">${esc(n)}</a>`;
  const lines = t => String(t || "").split(/\n+/).map(s => s.trim()).filter(Boolean);
  const text = t => V.mana(t);   // escapes, and draws {R} {2} as mana symbols

  function ask(d, k) {
    asking = k;
    api("/api/decks/combos", { commanders: V.cmds(d), cards: names(d) })
      .catch(e => ({ source: "none", included: [], almost: [], error: e.message || "Couldn't look for combos" }))
      .then(out => {
        if (out.source !== "none") answers.set(k, out);
        if (asking === k) asking = "";
        if (key === k) draw(out);
      });
  }

  const makes = c => c.makes.slice(0, 3).map(m => `<span class="badge">${esc(m)}</span>`).join("") + (c.makes.length > 3 ? `<span class="sub">+${c.makes.length - 3} more</span>` : "");
  function how(c, site) {
    const before = lines(c.before), steps = lines(c.steps);
    return `<div class="cmb-how">
      ${c.also.length ? `<p class="sub"><b>Also needs:</b> ${c.also.map(esc).join(", ")}</p>` : ""}
      ${c.mana ? `<p class="sub"><b>Mana:</b> ${text(c.mana)}</p>` : ""}
      ${before.length ? `<p class="sub"><b>Before you start</b></p><ul>${before.map(b => `<li>${text(b)}</li>`).join("")}</ul>` : ""}
      ${steps.length ? `<p class="sub"><b>Steps</b></p><ol>${steps.map(s => `<li>${text(s)}</li>`).join("")}</ol>` : ""}
      ${c.makes.length > 3 ? `<p class="sub"><b>You get:</b> ${c.makes.map(esc).join(", ")}</p>` : ""}
      ${c.id && site ? `<p class="sub"><a href="${esc(site.replace("{id}", encodeURIComponent(c.id)))}" target="_blank" rel="noopener">See it on Commander Spellbook</a></p>` : ""}
    </div>`;
  }
  const combo = (c, site, skip) => `<details class="cmb-item"><summary><span class="cmb-cards">${c.cards.filter(n => norm(n) !== skip).map(link).join('<span class="cmb-plus">+</span>')}</span><span class="cmb-makes">${makes(c)}</span></summary>${how(c, site)}</details>`;

  function draw(out) {
    const body = $("cmbBody");
    $("cmbSrc").textContent = out.source === "saved" ? "Saved copy (Commander Spellbook can't be reached)" : out.source === "spellbook" ? "From Commander Spellbook" : "";
    if (out.source === "none") { body.innerHTML = `<p class="sub">${esc(out.error || "Couldn't look for combos")}</p>`; return; }
    // One card away, grouped by the card to add: one card often finishes several combos.
    // Not the commander of another of your decks: that card is spoken for.
    const by = new Map(), leads = window.DECKS?.leaders() || new Set();
    for (const c of out.almost) { const n = c.missing[0], k = norm(V.lookup(n)?.n || n); if (leads.has(k)) continue; if (!by.has(k)) by.set(k, { n, list: [] }); by.get(k).list.push(c); }
    const adds = [...by.values()].map(g => ({ ...g, own: V.ownedQty(g.n), price: V.priceInfo(g.n), pop: Math.max(...g.list.map(c => c.pop)) }))
      .sort((a, b) => (!!b.own - !!a.own) || (b.list.length - a.list.length) || (b.pop - a.pop));
    const owned = adds.filter(a => a.own).length, shown = showAll ? adds : adds.slice(0, 6);
    body.innerHTML = `
      <div class="cmb-sec"><h4>In this deck <span class="sub">${out.included.length}</span></h4>
        ${out.included.length ? out.included.map(c => combo(c, out.site)).join("") : '<p class="sub">No known combos in this deck yet.</p>'}</div>
      <div class="cmb-sec"><h4>One card away <span class="sub">${adds.length}${owned ? ` · you own ${owned}` : ""}</span></h4>
        ${adds.length ? shown.map(a => `<details class="cmb-add"><summary>
            <span class="own ${a.own ? "y" : "n"}">${a.own ? "OWN" : "BUY"}</span>
            <span class="cmb-name"><b>${link(a.n)}</b><small>finishes ${a.list.length} combo${a.list.length > 1 ? "s" : ""}</small></span>
            <span class="cmb-price">${a.own || !a.price ? "" : V.money(a.price)}</span>
            <button class="btn ghost small-btn" data-cadd="${esc(a.n)}" title="Add ${esc(a.n)} to the deck">Add</button></summary>
            <div class="cmb-inner">${a.list.map(c => combo(c, out.site, norm(a.n))).join("")}</div></details>`).join("")
          + (adds.length > shown.length ? `<button class="btn ghost small-btn" data-call>Show all ${adds.length}</button>` : "")
          : '<p class="sub">Nothing a single card would finish.</p>'}</div>`;
  }

  function render(d) {
    deck = d;
    const on = !!d.commander && names(d).length >= 20;
    $("cmb").hidden = !on;
    if (!on) { key = ""; clearTimeout(timer); return; }
    const k = keyOf(d);
    if (k === key && answers.has(k)) return draw(answers.get(k));   // same cards: owned marks may have changed
    if (k !== key) showAll = false;
    key = k;
    if (answers.has(k)) return draw(answers.get(k));
    $("cmbSrc").textContent = "Looking for combos…";
    if (!$("cmbBody").children.length) $("cmbBody").innerHTML = '<p class="sub">Checking this deck against every known combo…</p>';
    clearTimeout(timer);
    if (asking !== k) timer = setTimeout(() => ask(d, k), 900);   // wait until the typing stops
  }

  $("cmbBody").addEventListener("click", e => {
    const add = e.target.closest("[data-cadd]"), all = e.target.closest("[data-call]");
    if (add) { e.preventDefault(); window.BUILDER.add(add.dataset.cadd); }
    if (all) { showAll = true; if (answers.has(key)) draw(answers.get(key)); }
    if (e.target.closest("a.cardlink")) e.stopPropagation();
  });

  return { render };
})();
