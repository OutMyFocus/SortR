// "Cards found for your decks" on the Decks page (/api/decks/found): every card the sorter, or
// a scan by hand, found for one of the decks, with its picture, what it's for and the bin it
// dropped in. A card stays until it's ticked off, so nothing found is forgotten. The owner
// sees the members' lists too: the sorter pulls cards for their decks, and has them.
(() => {
  const { $, esc, api, money, toast, copy } = MTG;
  const EVERY = 30000;                 // the sorter may be running: look again this often
  let people = [], opened = new Set(), drawn = "";

  const image = (c, version) => `https://api.scryfall.com/cards/${encodeURIComponent(c.id)}?format=image&version=${version}`;
  const day = at => new Date(at * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
  const front = n => String(n).split(" // ")[0];
  function why(c) {
    if (c.kind === "swap") return `Take out <b data-raw>${esc(front(c.cut))}</b>`;
    if (c.kind === "nicer") return `<span>Nicer copy</span>${c.why ? `: <span>${esc(c.why)}</span>` : ""}`;
    return c.kind === "missing" ? "Missing from the deck" : "On your wanted list";
  }
  const tile = (c, p) => `<article class="fnd${c.in ? " in" : ""}">
      <a class="pic" href="/cards?card=${encodeURIComponent(c.name)}">${c.id ? `<img src="${image(c, "normal")}" alt="${esc(c.name)}" loading="lazy">` : `<span class="pic-blank">${esc(c.name)}</span>`}
        ${c.qty > 1 ? `<span class="pic-qty">×${c.qty}</span>` : ""}${c.foil ? '<span class="fnd-foil">Foil</span>' : ""}</a>
      <b class="fnd-name">${esc(front(c.name))}</b>
      <p>${why(c)}</p>
      <p class="sub">${[c.bin_label ? `<span>${esc(c.bin != null && !c.bin_label.startsWith("Bin ") ? `Bin ${c.bin} · ${c.bin_label}` : c.bin_label)}</span>` : "", `<span>${esc(day(c.at))}</span>`, c.price != null ? esc(money(c.price)) : ""].filter(Boolean).join(" · ")}</p>
      ${c.also.length ? `<p class="sub">Also for ${esc(c.also.join(", "))}</p>` : ""}
      <div class="fnd-acts" data-needs="edit" data-user="${esc(p.user)}" data-key="${esc(c.key)}">${c.in
        ? '<button class="btn ghost small-btn" data-do="back">Put back on the list</button>'
        : `<button class="btn small-btn" data-do="in"><svg><use href="#i-check" /></svg>In the deck</button><button class="btn ghost small-btn" data-do="gone" title="Take it off this list" aria-label="Take ${esc(front(c.name))} off this list"><svg><use href="#i-close" /></svg></button>`}</div>
    </article>`;
  function deck(g, p, i) {
    const todo = g.cards.filter(c => !c.in), done = g.cards.filter(c => c.in), id = `${p.user}|${g.deck || g.name}`;
    return `<section class="fnd-deck">
      <div class="fnd-head"><h4>${p.me ? "" : `<span class="badge" data-raw>${esc(p.name)}</span> `}<span data-raw>${esc(g.name)}</span></h4><span class="sub">${g.open ? `${g.open} to put in` : "All put in"}</span>
        ${todo.length ? `<div class="actions"><button class="btn ghost small-btn" data-copy="${i}"><svg><use href="#i-copy" /></svg>Copy list</button>${todo.length > 1 ? `<button class="btn ghost small-btn" data-all="${i}" data-needs="edit">All in the deck</button>` : ""}</div>` : ""}</div>
      ${todo.length ? `<div class="fnd-grid">${todo.map(c => tile(c, p)).join("")}</div>` : ""}
      ${done.length ? `<details data-id="${esc(id)}"${opened.has(id) ? " open" : ""}><summary>Already put in (${done.length})</summary><div class="fnd-grid">${done.map(c => tile(c, p)).join("")}</div></details>` : ""}
    </section>`;
  }
  const groups = () => people.flatMap(p => p.decks.map(g => [g, p]));
  function draw(out) {
    const now = JSON.stringify(out);
    if (now === drawn) return;         // nothing new: the pictures and what's pressed stay as they are
    drawn = now; people = out.people;
    const all = groups();
    $("found").hidden = !all.length;
    $("foundSub").textContent = out.open ? `${out.open} still to put in` : "All put in";
    $("foundBody").innerHTML = all.map(([g, p], i) => deck(g, p, i)).join("");
  }
  async function look() {
    try { draw(await api("/api/decks/found")); } catch (e) { /* the list as it was stays */ }
  }
  async function deal(user, keys, how, said) {
    try { draw(await api("/api/decks/found", { user, keys, do: how })); if (said) toast(said); }
    catch (e) { toast(e.message); look(); }
  }

  $("foundBody").addEventListener("click", e => {
    const one = e.target.closest("[data-do]"), all = e.target.closest("[data-all]"), list = e.target.closest("[data-copy]");
    if (one) {
      const at = one.closest(".fnd-acts"), how = one.dataset.do;
      one.disabled = true;
      return deal(at.dataset.user, [at.dataset.key], how, how === "gone" ? "Taken off the list" : "");
    }
    if (all) {
      const [g, p] = groups()[all.dataset.all], keys = g.cards.filter(c => !c.in).map(c => c.key);
      if (confirm(`Are all ${keys.length} cards in the deck now?`)) deal(p.user, keys, "in", "All put in");
      return;
    }
    if (list) {
      const [g] = groups()[list.dataset.copy];
      copy(g.cards.filter(c => !c.in).map(c => `${c.qty} ${c.name}`).join("\n")).then(() => toast("List copied"), () => toast("Couldn't copy the list"));
    }
  });
  $("foundBody").addEventListener("toggle", e => { const id = e.target.dataset.id; if (id) opened[e.target.open ? "add" : "delete"](id); }, true);
  $("foundBody").addEventListener("error", e => {   // no picture: its name instead
    if (e.target.tagName !== "IMG") return;
    const blank = document.createElement("span"); blank.className = "pic-blank"; blank.textContent = e.target.alt;
    e.target.replaceWith(blank);
  }, true);
  setInterval(() => { if (!document.hidden) look(); }, EVERY);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
  // The Scanner page's "Cards for your decks" button comes in at the list.
  look().then(() => { if (location.hash === "#found" && !$("found").hidden) $("found").scrollIntoView({ block: "start" }); });
})();
