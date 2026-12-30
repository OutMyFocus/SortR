// "Get a deck" on the Decks page: find the deck you bought and put all its cards in the
// collection in one go, or open someone's deck from an Archidekt link (mtgscanner/precons.py).
(() => {
  const { $, esc, toast, api } = MTG, box = $("gdBox");
  let asked = 0, t = null;
  const year = d => (d || "").slice(0, 4);
  const art = n => `https://api.scryfall.com/cards/named?exact=${encodeURIComponent(String(n).split(" // ")[0]).replace(/'/g, "%27")}&format=image&version=art`;
  const isLink = s => /^(https?:\/\/|www\.)|\.(com|net)\//i.test(s);

  async function find() {
    const mine = ++asked, q = $("gdFind").value.trim();
    if (isLink(q)) {
      $("gdBody").innerHTML = '<p class="sub">Opening that deck…</p>';
      try {
        const d = await api("/api/decks/link", { link: q });
        if (mine !== asked) return;
        if (!DECKS.discardOk()) { $("gdBody").innerHTML = ""; return; }
        box.close(); DECKS.look(d.name, d.text); toast("Look it over, then press Save deck");
      } catch (e) { if (mine === asked) $("gdBody").innerHTML = `<p class="warn-line">${esc(e.message)}</p>`; }
      return;
    }
    try {
      const js = await api("/api/precons?q=" + encodeURIComponent(q));
      if (mine !== asked) return;
      $("gdBody").innerHTML = (q ? "" : '<p class="sub">The newest Commander decks. Type a name or a set to find any other deck or Secret Lair.</p>')
        + (js.decks.length ? `<ul class="gd-list">${js.decks.map(d => `<li><button type="button" data-file="${esc(d.file)}"><b>${esc(d.name)}</b><small>${esc(d.type)} · ${esc(d.set)} · ${year(d.date)}</small></button></li>`).join("")}</ul>` : '<p class="sub">No deck like that. Check the name on the box.</p>')
        + (js.more ? `<p class="sub">And ${js.more} more. Type a bit more of the name.</p>` : "");
    } catch (e) { if (mine === asked) $("gdBody").innerHTML = `<p class="warn-line">${esc(e.message)}</p>`; }
  }
  async function show(file) {
    const mine = ++asked;
    $("gdBody").innerHTML = '<p class="sub">Opening the box…</p>';
    try {
      const d = await api("/api/precons/" + encodeURIComponent(file));
      if (mine !== asked) return;
      $("gdBody").innerHTML = `<button type="button" class="link-btn" data-back>Back to the list</button>
        <div class="gd-hero" style="--art: url('${esc(art(d.lead))}')"><b>${esc(d.name)}</b><span>${esc(d.commander.join(" and ") || d.type)}</span><small>${d.count} cards${d.foils ? `, ${d.foils} foil` : ""} · ${esc(d.set)} · ${year(d.date)}</small></div>
        <button type="button" class="btn primary gd-wide" data-add="own" data-file="${esc(file)}">I bought it: add all ${d.count} cards</button>
        <p class="sub">Each card goes in your collection as the printing from the box, and the deck is saved. You can take them out again in one go under Sources on the Collection page.</p>
        <button type="button" class="btn ghost gd-wide" data-add="list" data-file="${esc(file)}">Only save the deck list</button>
        <details><summary>What’s in it</summary><ul class="gd-cards">${d.cards.map(c => `<li>${c.q > 1 ? c.q + " " : ""}${esc(c.n)}${c.f ? ' <small class="sub">foil</small>' : ""}</li>`).join("")}</ul></details>`;
    } catch (e) { if (mine === asked) $("gdBody").innerHTML = `<p class="warn-line">${esc(e.message)}</p>`; }
  }
  async function add(b) {
    const own = b.dataset.add === "own";
    if (!DECKS.discardOk()) return;
    for (const x of $("gdBody").querySelectorAll("[data-add]")) x.disabled = true;
    b.textContent = own ? "Adding the cards…" : "Saving…";
    try {
      const js = await api("/api/precons/add", { file: b.dataset.file, own, deck: true });
      box.close(); toast(own ? `${js.cards} cards are in your collection` : `Saved ${js.name}`);
      if (own) await VAULT.loadOwned(true).catch(() => null);
      await DECKS.open(js.deck);
    } catch (e) { toast(e.message); show(b.dataset.file); }
  }
  $("getDeck").onclick = () => { box.showModal(); $("gdFind").value = ""; $("gdFind").focus(); find(); };
  $("gdShut").onclick = () => box.close();
  box.addEventListener("click", e => { if (e.target === box) box.close(); });
  $("gdForm").onsubmit = e => { e.preventDefault(); clearTimeout(t); find(); };
  $("gdFind").oninput = () => { clearTimeout(t); t = setTimeout(find, 300); };
  $("gdBody").onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.add) add(b); else if (b.dataset.file) show(b.dataset.file); else if (b.hasAttribute("data-back")) find();
  };
})();
