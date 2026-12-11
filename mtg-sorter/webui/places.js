// The Places page: which box, binder or deck each card is in. A bin emptied into a box is
// told here once, and every card from that bin remembers the box.
(() => {
  const { $, esc, toast, api } = MTG;
  let data = null, only = {};          // only[bin]: "last" (the newest session) or "all"
  const cards = n => `${n.toLocaleString()} card${n === 1 ? "" : "s"}`;
  const ICON = { box: "i-box", binder: "i-binder", deck: "i-deck", other: "i-other" };
  const kindOf = name => data?.places.find(p => p.name.toLowerCase() === String(name).toLowerCase())?.kind || "box";
  const small = id => id && id.length === 36 ? `https://api.scryfall.com/cards/${id}?format=image&version=small` : "";

  function render() {
    $("totals").textContent = data.cards ? `${cards(data.cards - data.unplaced)} put away, ${data.unplaced.toLocaleString()} not yet` : "";
    $("placeList").innerHTML = data.places.map(p => `<option value="${esc(p.name)}">`).join("");
    // bins with cards that have no place yet
    $("waiting").innerHTML = data.waiting.length ? data.waiting.map((w, i) => {
      const both = w.last > 0 && w.last < w.cards, mode = only[w.bin] || (w.last > 0 ? "last" : "all");
      const n = mode === "last" ? w.last : w.cards;
      return `<div class="wait-card" data-i="${i}">
        <div class="wait-top"><span class="wait-bin"><svg><use href="#i-box" /></svg></span>
          <span><b>${esc(w.bin)}</b><span class="sub">${cards(n)} to put away</span></span></div>
        ${both ? `<div class="seg small" role="group" aria-label="Which cards"><button data-only="last" aria-pressed="${mode === "last"}">Last session (${w.last})</button><button data-only="all" aria-pressed="${mode === "all"}">All of them (${w.cards})</button></div>` : ""}
        <form class="wait-go"><svg><use href="#i-arrow" /></svg><input class="field" list="placeList" placeholder="Which box did it go into?" maxlength="40" aria-label="Where ${esc(w.bin)} went"><button class="btn primary">Put away</button></form>
      </div>`;
    }).join("") : `<p class="wait-none">${data.cards ? "Every card from the bins has a place. Sorted cards show up here after the next run." : "Nothing to put away yet. Cards show up here once you've scanned or sorted some."}</p>`;
    // the places
    const tiles = data.places.map(p => `<div class="place">
        <a class="open" href="/collection?place=${encodeURIComponent(p.name)}"><svg class="ico"><use href="#${ICON[p.kind] || "i-box"}" /></svg><b>${esc(p.name)}</b><span class="n">${p.cards.toLocaleString()}</span><span class="sub">card${p.cards === 1 ? "" : "s"}</span></a>
        <span class="acts"><button class="icon-btn" data-rename="${esc(p.name)}" aria-label="Rename ${esc(p.name)}" title="Rename"><svg><use href="#i-pen" /></svg></button><button class="icon-btn" data-delete="${esc(p.name)}" aria-label="Delete ${esc(p.name)}" title="Delete"><svg><use href="#i-trash" /></svg></button></span>
      </div>`);
    if (data.unplaced) tiles.push(`<div class="place loose"><a class="open" href="/collection?place=${encodeURIComponent("(none)")}"><svg class="ico"><use href="#i-other" /></svg><b>No place yet</b><span class="n">${data.unplaced.toLocaleString()}</span><span class="sub">card${data.unplaced === 1 ? "" : "s"}</span></a></div>`);
    $("places").innerHTML = tiles.join("") || '<p class="wait-none">No places yet. Add your first box above, or just type its name when you put a bin away.</p>';
  }
  const set = js => { data = js; render(); };
  const load = () => api("/api/places").then(set).catch(e => toast(e.message));

  $("waiting").onclick = e => {
    const b = e.target.closest("[data-only]"); if (!b) return;
    const w = data.waiting[b.closest(".wait-card").dataset.i];
    only[w.bin] = b.dataset.only; render();
  };
  $("waiting").onsubmit = async e => {
    e.preventDefault();
    const card = e.target.closest(".wait-card"), w = data.waiting[card.dataset.i], input = card.querySelector("input");
    const place = input.value.replace(/,/g, " ").trim(); if (!place) return input.focus();
    const mode = only[w.bin] || (w.last > 0 ? "last" : "all");
    try {
      const js = await api("/api/places/put", { bin: w.bin, place, only: mode });
      set(js); toast(`${cards(js.moved)} from ${w.bin} now in ${place}`);
      if ($("q").value.trim()) find();
    } catch (err) { toast(err.message); }
  };
  $("addForm").onsubmit = async e => {
    e.preventDefault();
    const name = $("newName").value.trim(); if (!name) return $("newName").focus();
    try { set(await api("/api/places/add", { name, kind: $("newKind").value })); $("newName").value = ""; toast(`Added ${name}`); }
    catch (err) { toast(err.message); }
  };
  $("places").onclick = async e => {
    const r = e.target.closest("[data-rename]"), d = e.target.closest("[data-delete]");
    try {
      if (r) {
        const to = prompt(`New name for ${r.dataset.rename}`, r.dataset.rename);
        if (to && to.trim() && to.trim() !== r.dataset.rename) { set(await api("/api/places/rename", { name: r.dataset.rename, to })); toast("Renamed"); }
      } else if (d) {
        const p = data.places.find(x => x.name === d.dataset.delete);
        if (confirm(`Delete ${d.dataset.delete}?` + (p?.cards ? ` Its ${cards(p.cards)} stay in your collection, with no place.` : ""))) {
          set(await api("/api/places/delete", { name: d.dataset.delete })); toast("Deleted");
        }
      }
    } catch (err) { toast(err.message); }
  };

  // ---------- Where is this card? ----------
  let findT, asked = 0;
  async function find() {
    const q = $("q").value.trim(), mine = ++asked;
    if (q.length < 2) { $("found").innerHTML = ""; return; }
    try {
      const js = await api("/api/places/find?q=" + encodeURIComponent(q));
      if (mine !== asked) return;
      $("found").innerHTML = js.cards.length ? js.cards.map(c => `<div class="found-card">
          ${small(c.id) ? `<img src="${esc(small(c.id))}" alt="" loading="lazy">` : '<span class="ph"></span>'}
          <span class="txt"><b>${esc(c.name)}${c.foil ? ' <span class="foil-tag">foil</span>' : ""}${c.proxy ? ' <span class="proxy-tag">proxy</span>' : ""}</b>
            <span class="sub">${esc(c.set)} #${esc(c.number)} · ${c.qty} cop${c.qty === 1 ? "y" : "ies"}</span>
            <span class="found-where">${c.where.map(w => w.place
              ? `<a class="where" href="/collection?place=${encodeURIComponent(w.place)}&q=${encodeURIComponent(c.name)}"><svg><use href="#${ICON[kindOf(w.place)]}" /></svg>${esc(w.place)}${c.qty > 1 ? ` ×${w.qty}` : ""}</a>`
              : `<span class="where loose">${w.bin ? `Still in ${esc(w.bin)}` : "No place yet"}${c.qty > 1 ? ` ×${w.qty}` : ""}</span>`).join("")}</span>
          </span></div>`).join("") : `<p class="wait-none">You have no card with “${esc(q)}” in its name.</p>`;
    } catch (err) { toast(err.message); }
  }
  $("q").oninput = () => { clearTimeout(findT); findT = setTimeout(find, 180); };
  { const q = new URLSearchParams(location.search).get("q"); if (q) { $("q").value = q; find(); } }
  load();
})();
