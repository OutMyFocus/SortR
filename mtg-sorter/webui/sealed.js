// The Sealed & graded page: boxes, packs and decks still in their wrap, what they're worth,
// opening one and comparing its pulls with its price, and cards in a slab (mtgscanner/sealed.py).
(() => {
  const { $, esc, toast, api, money } = MTG, box = $("slBox");
  const signed = v => (v > 0 ? "+" : v < 0 ? "−" : "") + money(Math.abs(v));
  const tone = v => v > 0 ? "up" : v < 0 ? "down" : "";
  const photo = tcg => tcg ? `<img src="https://product-images.tcgplayer.com/fit-in/437x437/${esc(tcg)}.jpg" alt="" loading="lazy">` : '<span class="sl-nopic"><svg><use href="#i-box" /></svg></span>';
  // Our own id for a card Scryfall doesn't know yet is "Name|SET|7": its picture is found by name.
  const cardPic = (id, size, name) => { if (!id && !name) return '<span class="sl-nopic"><svg><use href="#i-box" /></svg></span>';
    const at = /^[0-9a-f-]{36}$/.test(id) ? encodeURIComponent(id) + "?" : `named?exact=${encodeURIComponent(name)}&`;
    return `<img src="https://api.scryfall.com/cards/${at}format=image&version=${size}" alt="" loading="lazy">`; };
  const day = s => { const t = new Date(s); return isNaN(t) ? "" : t.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }); };
  let D = null, timer = null, owned = null;

  const paidLine = x => x.paid == null ? "" : `<span>Paid ${money(x.paid)}${x.gain ? ` <b class="${tone(x.gain)}">${signed(x.gain)}</b>` : ""}</span>`;
  const sealedTile = x => `<article class="sl-item"><div class="sl-pic">${photo(x.tcg)}${x.qty > 1 ? `<span class="sl-n">×${x.qty}</span>` : ""}</div>
      <div class="sl-txt"><b>${esc(x.name)}</b><span class="sl-worth">${x.worth == null ? "No price yet" : money(x.worth)}${x.qty > 1 && x.worth != null ? ' <small>each</small>' : ""}</span>${paidLine(x)}
      <div class="sl-acts" data-needs="edit"><button class="btn primary small-btn" data-open="${x.id}">Open one</button><button class="btn ghost small-btn" data-edit="${x.id}">Edit</button></div></div></article>`;
  const slab = x => `<article class="sl-item"><div class="sl-pic slab"><span class="sl-label"><i>${esc(x.company)}</i><b>${esc(x.grade)}</b></span>${cardPic(x.card, "normal", x.name)}</div>
      <div class="sl-txt"><b>${esc(x.name)}</b><small>${esc([x.set, x.number && "#" + x.number, x.foil && "foil"].filter(Boolean).join(" "))}</small><span class="sl-worth">${x.worth == null ? "Worth not typed in" : money(x.worth)}</span>
      ${x.raw != null ? `<span>Without the slab ${money(x.raw)}</span>` : ""}${paidLine(x)}${x.cert ? `<span>${x.link ? `<a href="${esc(x.link)}" target="_blank" rel="noopener">Certificate ${esc(x.cert)}</a>` : `Certificate ${esc(x.cert)}`}</span>` : ""}
      <div class="sl-acts" data-needs="edit"><button class="btn ghost small-btn" data-gedit="${x.id}">Edit</button></div></div></article>`;
  const pullCards = list => `<div class="sl-pulls">${list.map(c => `<figure title="${esc(c.name)}">${c.image ? `<img src="${esc(c.image)}" alt="${esc(c.name)}" loading="lazy">` : `<span class="sl-nopic">${esc(c.name)}</span>`}<figcaption>${c.price == null ? "–" : money(c.price)}${c.foil ? " foil" : ""}</figcaption></figure>`).join("")}</div>`;

  function draw(js) {
    D = js; const t = js.totals, now = js.openings.find(o => !o.end), past = js.openings.filter(o => o.end);
    $("slWorth").textContent = money(t.worth); $("slPaid").textContent = money(t.paid);
    $("slGain").textContent = t.gain == null ? "–" : signed(t.gain); $("slGain").className = tone(t.gain);
    $("slItems").textContent = `${t.items} thing${t.items === 1 ? "" : "s"}`;
    $("slSealed").innerHTML = js.sealed.map(sealedTile).join("") || '<p class="sub">Nothing sealed yet. Add a box and SortR follows what it’s worth.</p>';
    $("slGraded").innerHTML = js.graded.map(slab).join("") || '<p class="sub">No graded cards yet.</p>';
    const p = $("slOpenPanel"); p.hidden = !now;
    if (now) {
      const cost = now.cost, got = now.pulls.value, pct = cost ? Math.min(100, got / cost * 100) : 0;
      p.innerHTML = `<div class="panel-head"><h3>Opening ${esc(now.name)}</h3></div>
        <div class="sl-now"><div class="sl-big ${cost != null ? tone(got - cost) : ""}">${money(got)}</div><div class="sub">from ${now.pulls.cards} card${now.pulls.cards === 1 ? "" : "s"}${cost != null ? `, and it cost ${money(cost)}` : ""}${now.pulls.unpriced ? ` (${now.pulls.unpriced} without a price)` : ""}</div>
        ${cost ? `<div class="sl-bar"><i style="width:${pct}%"></i></div>` : ""}</div>
        <p class="sub">Scan each card you pull. Everything you scan counts until you press Done.${now.foil ? " Its cards are all foils, so each one is saved as a foil." : ""}</p>
        <div class="sl-acts" data-needs="edit"><a class="btn primary" href="/scan">Scan the pulls</a><button class="btn ghost" data-done>Done</button><button class="btn ghost" data-unopen="${now.id}">I didn’t open it</button></div>
        ${now.pulls.top.length ? pullCards(now.pulls.top) : ""}`;
    }
    $("slPast").hidden = !past.length;
    $("slOpenings").innerHTML = past.map(o => `<details class="sl-was"><summary><span><b>${esc(o.name)}</b><small>${esc(day(o.start))} · ${o.pulls.cards} card${o.pulls.cards === 1 ? "" : "s"}</small></span><span class="sl-res"><b class="${tone(o.result)}">${o.result == null ? money(o.pulls.value) : signed(o.result)}</b><small>${money(o.pulls.value)}${o.cost == null ? "" : ` from ${money(o.cost)}`}</small></span></summary>
      ${o.pulls.top.length ? pullCards(o.pulls.top) : '<p class="sub">No cards were scanned while it was open.</p>'}<button class="link-btn" data-forget="${o.id}" data-needs="edit">Take it off this list</button></details>`).join("");
    clearTimeout(timer); if (now) timer = setTimeout(() => document.hidden ? null : load(), 6000);
  }
  const load = () => api("/api/sealed").then(draw).catch(e => toast(e.message));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  async function send(path, body, said) {
    try { draw(await api("/api/sealed/" + path, body)); if (said) toast(said); box.close(); return true; }
    catch (e) { toast(e.message); return false; }
  }

  // ---------- the window ----------
  function show(title, html) { $("slTitle").textContent = title; $("slBody").innerHTML = html; if (!box.open) box.showModal(); $("slBody").querySelector("input")?.focus(); }
  $("slShut").onclick = () => box.close();
  box.addEventListener("click", e => { if (e.target === box) box.close(); });
  const field = (name, label, value = "", more = "") => `<label class="sl-f"><span>${label}</span><input class="field" name="${name}" value="${esc(value ?? "")}" ${more}></label>`;
  const MONEY = 'type="number" min="0" step="0.01" inputmode="decimal" placeholder="Leave empty if you don’t know"';

  let wait = null, asked = 0;
  function finder(place, run) {
    $("slBody").innerHTML = `<input class="field sl-find" type="search" placeholder="${place}" aria-label="${place}" autocomplete="off" spellcheck="false"><div class="sl-hits" aria-live="polite"></div>`;
    const input = $("slBody").querySelector("input"), out = $("slBody").querySelector(".sl-hits");
    input.oninput = () => { clearTimeout(wait); wait = setTimeout(async () => {
      const mine = ++asked, q = input.value.trim(); if (q.length < 2) { out.innerHTML = ""; return; }
      let html; try { html = await run(q); } catch (e) { html = `<p class="sub">${esc(e.message)}</p>`; }
      if (mine === asked) out.innerHTML = html;
    }, 300); };
    input.focus(); return out;
  }
  function sealedForm(p, x) {
    show(x ? "Edit" : "Add it", `<div class="sl-picked">${photo(p.tcg)}<div><b>${esc(p.name)}</b><small id="slToday">${x ? (x.price != null ? `${money(x.price)} today` : "") : p.id ? "Looking up today’s price…" : ""}</small></div></div>
      <form class="sl-form">${field("qty", "How many", x ? x.qty : 1, 'type="number" min="1" max="999" inputmode="numeric"')}${field("paid", "Paid for each", x ? x.paid : "", MONEY)}${!p.tcg && (!x || x.price == null) ? field("worth", "Worth each today", x ? x.worth : "", MONEY) : ""}
      <label class="sl-check"><input type="checkbox" name="foil"${(x ? x.foil : /\bfoil\b/i.test(p.name) && !/\bnon[\s-]*foil\b/i.test(p.name)) ? " checked" : ""}> Every card in it is a foil</label>
      <button class="btn primary">Save</button>${x ? '<button type="button" class="btn ghost" data-gone>Remove it</button>' : ""}</form>`);
    if (!x && p.id) api("/api/sealed/price/" + encodeURIComponent(p.id)).then(js => { if ($("slToday")) $("slToday").textContent = js.price != null ? `${money(js.price)} today` : "No price listed for it"; }).catch(() => {});
    $("slBody").querySelector("form").onsubmit = e => {
      e.preventDefault(); const f = new FormData(e.target), body = { qty: f.get("qty"), paid: f.get("paid"), foil: f.has("foil") };
      if (f.has("worth")) body.worth = f.get("worth");
      if (x) body.id = x.id; else if (p.id) body.product = p.id; else body.name = p.name;
      send("save", body, x ? "Saved" : `Added ${p.name}`);
    };
    const gone = $("slBody").querySelector("[data-gone]"); if (gone) gone.onclick = () => confirm(`Take ${x.name} off your list?`) && send("remove", { id: x.id }, "Removed");
  }
  $("slAdd").onclick = () => {
    show("Add a box or pack", ""); let found = [];
    finder("Name of the box, like Foundations play booster box", async q => {
      found = (await api("/api/sealed/find?q=" + encodeURIComponent(q))).products;
      return found.map((p, i) => `<button type="button" class="sl-hit" data-i="${i}">${photo(p.tcg)}<span><b>${esc(p.name)}</b><small>${esc(p.kind)} · ${esc(p.set_name)} · ${esc(p.date.slice(0, 4))}</small></span></button>`).join("")
        + `<button type="button" class="sl-hit" data-own="${esc(q)}"><span class="sl-nopic"><svg><use href="#i-plus" /></svg></span><span><b>Add “${esc(q)}”</b><small>Not in the list? You type what it’s worth</small></span></button>`;
    }).onclick = e => { const b = e.target.closest("button"); if (!b) return; if (b.dataset.own) sealedForm({ name: b.dataset.own }); else sealedForm(found[+b.dataset.i]); };
  };

  function gradeForm(c, x) {
    show(x ? "Edit" : "The slab", `<div class="sl-picked">${cardPic(x ? x.card : c.id, "small", (x || c).name)}<div><b>${esc((x || c).name)}</b><small>${esc([(x || c).set, "#" + (x || c).number, (x || c).foil && "foil"].filter(Boolean).join(" "))}</small></div></div>
      <form class="sl-form"><label class="sl-f"><span>Company</span><select name="company">${D.companies.map(n => `<option${x && x.company === n ? " selected" : ""}>${n}</option>`).join("")}</select></label>
      ${field("grade", "Grade", x ? x.grade : "", 'maxlength="12" placeholder="10, 9.5, Authentic" required')}${field("cert", "Certificate number", x ? x.cert : "", 'maxlength="24" inputmode="numeric"')}
      ${field("paid", "Paid, grading included", x ? x.paid : c.paid, MONEY)}${field("worth", "Worth today", x ? x.worth : "", MONEY)}
      ${!x && !c.own ? '<label class="sl-check"><input type="checkbox" name="foil"> It’s a foil</label>' : ""}${!x && c.own ? '<label class="sl-check"><input type="checkbox" name="take" checked> Move it here from my collection, so it isn’t counted twice</label>' : ""}
      <button class="btn primary">Save</button>${x ? `<button type="button" class="btn ghost" data-gone>${x.from_collection ? "Back to my collection" : "Remove it"}</button>` : ""}</form>`);
    $("slBody").querySelector("form").onsubmit = e => {
      e.preventDefault(); const f = new FormData(e.target), body = Object.fromEntries(["company", "grade", "cert", "paid", "worth"].map(k => [k, f.get(k)]));
      if (x) body.id = x.id; else Object.assign(body, { card: c.id, name: c.name, set: c.set, number: c.number, foil: c.own ? c.foil : f.has("foil"), take: f.has("take") });
      send("graded/save", body, "Saved").then(ok => { if (ok) owned = null; });
    };
    const gone = $("slBody").querySelector("[data-gone]"); if (gone) gone.onclick = () => confirm(x.from_collection ? `Put ${x.name} back with your other cards?` : `Take ${x.name} off your list?`) && send("graded/remove", { id: x.id, back: x.from_collection }, "Done").then(() => { owned = null; });
  }
  $("slGrade").onclick = () => {
    show("Add a graded card", ""); let found = [];
    finder("The card’s name", async q => {
      owned ||= (await api("/api/collection").catch(() => ({ cards: [] }))).cards.filter(c => !c.proxy);
      const mine = owned.filter(c => c.name.toLowerCase().includes(q.toLowerCase())).slice(0, 8).map(c => ({ ...c, own: true }));
      const all = q.length > 3 ? (await api("/api/printings?name=" + encodeURIComponent(mine[0]?.name || q)).catch(() => [])).slice(0, 60) : [];
      found = [...mine, ...all];
      const row = (c, i) => `<button type="button" class="sl-hit" data-i="${i}">${cardPic(c.id, "small", c.name)}<span><b>${esc(c.name)}</b><small>${esc(c.set)} #${esc(c.number)}${c.foil ? " foil" : ""}${c.price != null ? " · " + money(c.price) : ""}</small></span></button>`;
      return (mine.length ? `<h4>In your collection</h4>${mine.map(row).join("")}` : "") + (all.length ? `<h4>Every printing</h4>${all.map((c, i) => row(c, i + mine.length)).join("")}` : "") || '<p class="sub">No card by that name. Type the whole name.</p>';
    }).onclick = e => { const b = e.target.closest("[data-i]"); if (b) gradeForm(found[+b.dataset.i]); };
  };

  document.querySelector("main").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.edit) { const x = D.sealed.find(s => s.id === d.edit); sealedForm(x, x); }
    else if (d.gedit) { const x = D.graded.find(s => s.id === d.gedit); gradeForm(null, x); }
    else if (d.open) { const x = D.sealed.find(s => s.id === d.open); if (confirm(`Open one ${x.name} now? Everything you scan counts as its cards until you press Done.`)) send("open", { id: d.open }, "Scan what you pull").then(ok => ok && scrollTo({ top: 0, behavior: "smooth" })); }
    else if ("done" in d) send("done", {}, "Counted");
    else if (d.unopen) send("unopen", { id: d.unopen }, "Back with your sealed boxes");
    else if (d.forget) send("forget", { id: d.forget });
  });
  load();
})();
