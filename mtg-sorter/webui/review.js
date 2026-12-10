// Check scans: the cards the scanner saved without being sure. Each one is shown next to
// the other cards it could be: tap the right one, or say it's right as saved.
(() => {
  const { $, esc, money, toast, api } = MTG;
  let data = null;
  const when = iso => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); };
  const pick = (c, saved) => `<button class="rv-pick${saved ? " saved" : ""}" ${saved ? "data-ok" : `data-fix="${esc(c.id)}"`}>
      ${c.image ? `<img src="${esc(c.image)}" alt="" loading="lazy">` : '<span class="ph"></span>'}
      <span class="tag">${saved ? "Saved as" : "Or is it"}</span>
      <span><span class="set">${esc(c.set)} #${esc(c.number)}</span><small>${esc(c.set_name || c.name)}</small><small>${c.price == null ? "No price" : money(c.price)}</small></span>
    </button>`;
  function render() {
    const n = data.count;
    $("headline").textContent = n ? `${n.toLocaleString()} card${n === 1 ? "" : "s"} to check` : "Cards to check";
    $("allOk").hidden = n < 2;
    window.SortRReview?.(n);
    $("cards").innerHTML = data.cards.length ? data.cards.map((c, i) => `<div class="rv" data-i="${i}">
        <div class="rv-top"><b>${esc(c.name)}</b>${c.foil ? '<span class="foil-tag">foil</span>' : ""}<span class="rv-why">${esc(c.why_label)}</span><span class="sub">${esc(when(c.at))}${c.bin ? ` · ${esc(c.bin)}` : ""}</span></div>
        <div class="rv-row">${pick(c, true)}${c.others.map(o => pick(o, false)).join("")}</div>
        <div class="rv-acts"><button class="btn primary" data-ok><svg><use href="#i-check" /></svg>It's right</button><a class="btn ghost" href="/collection?q=${encodeURIComponent(c.name)}">Another printing</a><button class="btn ghost danger" data-remove><svg><use href="#i-trash" /></svg>Not this card</button></div>
      </div>`).join("") : '<p class="rv-none"><svg><use href="#i-check" /></svg>Nothing to check. Every saved card was a sure match.</p>';
  }
  const set = js => { data = js; render(); };
  $("cards").onclick = async e => {
    const box = e.target.closest(".rv"); if (!box) return;
    const c = data.cards[box.dataset.i], which = { row: c.row, id: c.id, at: c.at };
    const fix = e.target.closest("[data-fix]");
    try {
      if (fix) {
        const o = c.others.find(x => x.id === fix.dataset.fix);
        set(await api("/api/review/fix", { ...which, card: o.id })); toast(`Now ${o.name}, ${o.set} #${o.number}`);
      } else if (e.target.closest("[data-ok]")) { set(await api("/api/review/ok", which)); toast("Kept as saved"); }
      else if (e.target.closest("[data-remove]")) {
        if (confirm(`Take this ${c.name} out of your collection?`)) { set(await api("/api/review/remove", which)); toast("Removed"); }
      }
    } catch (err) { toast(err.message); api("/api/review").then(set).catch(() => {}); }
  };
  $("allOk").onclick = async () => {
    if (!confirm(`Keep all ${data.count} as they were saved?`)) return;
    try { set(await api("/api/review/ok", { all: true })); toast("All kept as saved"); } catch (err) { toast(err.message); }
  };
  api("/api/review").then(set).catch(e => toast(e.message));
})();
