// The Wishlist page: cards you want, with the price you'd pay.
(() => {
  const { $, esc, money, toast, api, copy } = MTG;
  let data = null, show = "all", nameT, asked = 0;

  async function load() { try { data = await api("/api/wishlist"); render(); } catch (e) { toast(e.message); } }

  function render() {
    const items = data.items, need = items.filter(i => !i.owned);
    $("tCount").textContent = items.length;
    $("tCountSub").textContent = items.length ? `${need.length} you don't have yet` : "Add cards you're looking for";
    $("tDeals").textContent = data.deals;
    $("tOwned").textContent = data.owned;
    $("tCost").textContent = money(need.reduce((v, i) => v + (i.price || 0), 0));
    for (const b of $("showSeg").children) b.setAttribute("aria-pressed", b.dataset.v === show);
    const list = items.filter(i => show === "all" || (show === "deal" ? i.deal : show === "owned" ? i.owned : !i.owned))
      .sort((a, b) => (b.deal - a.deal) || (b.owned > 0) - (a.owned > 0) || a.display.localeCompare(b.display));
    $("wish").innerHTML = list.length ? list.map(i => `<div class="wish-card${i.deal ? " deal" : ""}" data-id="${esc(i.id)}">
        <span class="art">${i.image ? `<img src="${esc(i.image.replace("version=grid", "version=thumb"))}" srcset="${esc(i.image.replace("version=grid", "version=thumb"))} 146w, ${esc(i.image)} 488w" sizes="110px" alt="" loading="lazy">` : `<span class="noimg">${esc(i.name)}</span>`}</span>
        <div class="wish-info">
          <b>${esc(i.display)}${i.foil ? '<span class="foil-tag">foil</span>' : ""}</b>
          <span class="sub">${i.found ? `${money(i.price)} today${i.set ? " · " + esc(i.set) : ""}` : "Couldn't find this card. Check the spelling"}</span>
          ${i.deal ? '<span class="badge good">At your price!</span>' : ""}${i.owned ? `<span class="badge">You have ${i.owned}</span>` : ""}
          <label class="target">Up to $<input class="field price" type="number" min="0" step="0.5" value="${i.target ?? ""}" placeholder="any" data-target></label>
          <button class="link-btn" data-remove>Remove</button>
        </div>
      </div>`).join("") : `<p class="results-empty">${data.items.length ? "Nothing here" : "Your wishlist is empty. Add a card above, or press Add the missing cards to my wishlist on the Decks page."}</p>`;
  }

  async function addCard() {
    const name = $("wName").value.trim();
    if (!name) return $("wName").focus();
    try {
      data = await api("/api/wishlist/add", { name, target: $("wTarget").value, foil: $("wFoil").checked });
      render(); toast(`Added ${name}`); $("wName").value = ""; $("wTarget").value = ""; $("wName").focus();
    } catch (e) { toast(e.message); }
  }
  $("wAdd").onclick = addCard;
  // Cards to pick while typing, with their pictures (find.js: typos forgiven, most played first).
  let sug = [], sugAt = -1, names = null;
  function drawSug() {
    $("wSug").innerHTML = sug.map((c, i) => `<li role="option" data-i="${i}" aria-selected="${i === sugAt}"><img src="/api/cards/picture?size=thumb&name=${encodeURIComponent(c[0])}" alt="" onerror="this.style.visibility='hidden'"><span class="sg"><b data-raw>${esc(c[0])}</b><small>${esc(c[1])}</small></span></li>`).join("");
    $("wSug").hidden = !sug.length; $("wName").setAttribute("aria-expanded", !!sug.length);
    $("wSug").querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }
  const hideSug = () => { clearTimeout(nameT); asked++; sug = []; sugAt = -1; drawSug(); };
  function pickSug(i) { $("wName").value = sug[i][0]; hideSug(); $("wName").focus(); }
  $("wName").onkeydown = e => {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && sug.length) { e.preventDefault(); sugAt = (sugAt + (e.key === "ArrowDown" ? 1 : -1) + sug.length) % sug.length; drawSug(); }
    else if (e.key === "Escape") hideSug();
    else if (e.key === "Enter") { e.preventDefault(); if (sugAt >= 0) pickSug(sugAt); else { hideSug(); addCard(); } }
  };
  $("wSug").onmousedown = e => { const li = e.target.closest("li[data-i]"); if (li) { e.preventDefault(); pickSug(+li.dataset.i); } };
  $("wSug").onclick = e => e.preventDefault();      // (it's inside the box's label)
  $("wName").onblur = () => setTimeout(hideSug, 150);
  $("wTarget").onkeydown = e => { if (e.key === "Enter") addCard(); };
  $("wName").oninput = () => {
    clearTimeout(nameT);
    nameT = setTimeout(async () => {
      const q = $("wName").value.trim(), mine = ++asked; if (q.length < 2) { sug = []; return drawSug(); }
      names ||= api("/api/cards/names").then(js => window.SortRFind.index(js.cards || [], c => c[0]));
      const ix = await names.catch(() => names = null);
      if (mine !== asked) return;
      sug = ix ? window.SortRFind.search(ix, q, 10).map(h => h.it) : []; sugAt = -1; drawSug();
    }, 120);
  };
  $("wish").onchange = async e => {
    if (!e.target.matches("[data-target]")) return;
    const id = e.target.closest(".wish-card").dataset.id;
    try { data = await api("/api/wishlist/update", { id, target: e.target.value }); render(); toast("Price saved"); }
    catch (err) { toast(err.message); }
  };
  $("wish").onclick = async e => {
    if (!e.target.closest("[data-remove]")) return;
    const id = e.target.closest(".wish-card").dataset.id;
    try { data = await api("/api/wishlist/remove", { id }); render(); toast("Removed"); } catch (err) { toast(err.message); }
  };
  $("showSeg").onclick = e => { const b = e.target.closest("button"); if (b && data) { show = b.dataset.v; render(); } };
  $("copyBtn").onclick = () => {
    const lines = (data?.items || []).filter(i => !i.owned && i.found).map(i => `1 ${i.display}`).join("\n");
    if (!lines) return toast("Nothing to copy");
    copy(lines + "\n").then(() => toast("Copied. Paste it into a shop's mass entry box"), () => toast("Couldn't copy"));
  };
  load();

  // ---------- trade binder ----------
  let binder = [];
  function renderBinder(js) {
    binder = js.cards || [];
    $("bValue").textContent = binder.length ? (n => `${n} card${n === 1 ? "" : "s"} worth ${money(js.value)}`)(binder.reduce((n, c) => n + c.qty, 0)) : "Cards you'd trade away. Mark them with For trade on a card in your Collection.";
    $("binderCards").innerHTML = binder.length ? binder.map(c => `<div class="wish-card" data-bid="${esc(c.id)}">
        <span class="art">${c.image ? `<img src="${esc(c.image)}" alt="" loading="lazy">` : `<span class="noimg">${esc(c.name)}</span>`}</span>
        <div class="wish-info"><b>${esc(c.name)}${c.foil ? '<span class="foil-tag">foil</span>' : ""}</b>
          <span class="sub">${c.qty}x · ${esc(c.set)} ${esc(c.number)} · ${money(c.price)} each</span>
          <button class="link-btn" data-bremove>Take back</button></div></div>`).join("")
      : '<p class="results-empty">Nothing in your trade binder yet.</p>';
  }
  $("binderCards").onclick = async e => {
    if (!e.target.closest("[data-bremove]")) return;
    try { renderBinder(await api("/api/trades/remove", { id: e.target.closest("[data-bid]").dataset.bid })); toast("Taken out of the binder"); } catch (err) { toast(err.message); }
  };
  $("binderCopy").onclick = () => {
    if (!binder.length) return toast("The binder is empty");
    copy(binder.map(c => `${c.qty} ${c.name} (${c.set}) ${c.number}${c.foil ? " *F*" : ""}`).join("\n") + "\n").then(() => toast("Copied"), () => toast("Couldn't copy"));
  };
  api("/api/trades").then(renderBinder).catch(() => { });
})();
