// The Bins page: rules for which bin each card goes into (any mix of conditions), with a live preview.
(() => {
  const $ = id => document.getElementById(id);
  window.SortRRoom?.($("rules"));
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  const COLOR_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", M: "Multicolor", C: "Colorless" };
  let info = null, draft = null, saved = null, previewT, toastT;
  let openRule = null, openBin = null, pickFor = null;   // the rule and the bin being changed, and the bin a new rule is for
  let trades = [];     // open trades you give cards in: the wanted list can be filled from one
  api("/api/bins/wanted/sources").then(js => { trades = js.trades || []; if (draft) renderWanted(false); }).catch(() => {});
  // The same page edits two things: the sorter's bins, or the logged-in account's own piles
  // for the cards it scans by hand (/api/piles, the same rules kept with its cards).
  let MODE = location.hash === "#piles" ? "piles" : "bins";
  const piles = () => MODE === "piles";
  const BASE = () => piles() ? "/api/piles" : "/api/bins";
  const W = () => piles() ? "pile" : "bin", Wc = () => piles() ? "Pile" : "Bin";

  function toast(msg) {
    const t = $("toast"); $("toastText").textContent = msg;
    t.hidden = true; void t.offsetWidth; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 2400);
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const js = await r.json().catch(() => ({}));
    if (r.status === 401 && js.locked) { location.href = "/lock?next=" + encodeURIComponent(location.pathname); throw new Error("Locked"); }
    if (!r.ok) throw new Error(js.error || `Error ${r.status}`);
    return js;
  }
  const clone = o => JSON.parse(JSON.stringify(o));
  // key order can change while editing (the wanted list's text becomes cards), so compare sorted
  const stable = o => JSON.stringify(o, (k, v) => v && typeof v === "object" && !Array.isArray(v)
    ? Object.fromEntries(Object.keys(v).sort().map(x => [x, v[x]])) : v);
  // Names that follow the rules aren't a change of their own: only typed ones count.
  const typed = r => ({ ...r, names: Object.fromEntries(Object.entries(r.names).filter(([b]) => (r.named || []).includes(b))) });
  const dirty = () => stable(typed(draft)) !== stable(typed(saved));

  function take(js, { keepDraft = false, isSaved = false } = {}) {
    info = js;
    if (keepDraft) for (const b in js.rules.names) if (!draft.named.includes(b)) draft.names[b] = js.rules.names[b];
    if (!keepDraft) { draft = clone(js.rules); draft.named = draft.named || []; openRule = null; }
    else if (draft.wanted && draft.wanted.text !== undefined && $("wText").value === draft.wanted.text) {
      // the server read the pasted list: keep its cards, so Save and Undo compare like with like
      draft.wanted.cards = clone(js.rules.wanted.cards);
      delete draft.wanted.text;
    }
    if (isSaved || !saved) saved = clone(js.rules);
    render();
  }

  // ---------- presets ----------
  function renderPresets() {
    // The ready-made setups are written for the sorter ("lands in bin 4"): on your own table it's a pile.
    const say = t => piles() ? String(t).replace(/\bbin(s?)\b/g, "pile$1")
      : String(t).replace(/\bbin (\d)\b/g, (all, n) => `bin ${moved(+n)}`);
    $("presets").innerHTML = info.presets.map(p => `<button class="preset" data-id="${p.id}"><b>${esc(say(p.label))}</b><small>${esc(say(p.hint))}</small></button>`).join("");
  }
  $("presets").onclick = async e => {
    const b = e.target.closest(".preset"); if (!b) return;
    try {
      const wanted = draft.wanted;      // a preset is only the rules: keep the wanted list
      const js = await api(BASE() + "/preview", { preset: b.dataset.id, wanted });
      // The ready-made setups are written for 4 bins. On a sorter without some of them, the
      // highest missing bin (the preset's own pile: lands, tokens, ...) goes to the end bin and
      // any other to the next bin down that is built, instead of falling into the catch-all.
      const t = trays(), used = new Set(js.rules.rules.map(r => r.bin));
      const missing = [...used].filter(n => moved(n) !== n).sort((x, y) => y - x);
      const map = {};
      for (const n of missing) {
        const taken = new Set([...used].filter(u => !missing.includes(u)).concat(Object.values(map)));
        map[n] = !taken.has(END_BIN) ? END_BIN : (t.filter(x => x < n && x !== 0).pop() ?? END_BIN);
      }
      if (missing.length) {
        for (const r of js.rules.rules) if (map[r.bin] !== undefined) r.bin = map[r.bin];
        take(await api(BASE() + "/preview", { rules: js.rules.rules, fallback: js.rules.fallback, wanted }));
      } else take(js);
      const said = missing.map(n => `bin ${n} → bin ${map[n]}`).join(", ");
      toast(missing.length ? `Loaded for this sorter's bins (${said}). Press Save to use it` : "Loaded. Press Save to use it");
    }
    catch (err) { toast(err.message); }
  };

  // ---------- the bins ----------
  let machineInfo = null;   // GET /api/machine: model and built bins (set below)
  // The sorter's Pi says which trays its built modules have (one Mault module: 1, 2 and 5).
  const trays = () => {
    const all = info.trays || info.bins, m = machineInfo;
    if (piles() || !m || m.model !== "mault" || !Array.isArray(m.bins) || !m.bins.length) return all;
    return all.filter(b => m.bins.includes(b));
  };
  // A preset's bin that this sorter hasn't built goes to the end bin (one Mault module: bins 1, 2 and 5).
  const END_BIN = 5;
  const moved = n => {
    const t = info && machineInfo ? trays() : null;
    return !t || piles() || n === 0 || t.includes(n) || !t.includes(END_BIN) ? n : END_BIN;
  };
  // Bin 0 (the original price bins' "Unknown price") has no tray: shown only while it's used.
  const used = b => draft.fallback === b || draft.rules.some(r => r.bin === b) || (draft.wanted.on && draft.wanted.bin === b);
  const shownBins = () => info.bins.filter(b => trays().includes(b) || used(b));
  // A bin with no tray on this sorter: say where its cards really drop.
  const noTray = b => piles() || trays().includes(b) ? ""
    : `No tray on this sorter: these cards drop into bin ${info.fallback_tray} (${draft.names[info.fallback_tray] || ""}).`;
  function trayIntro() {
    $("binsTitle").textContent = piles() ? "Your piles" : "Your bins";
    for (const el of document.querySelectorAll("[data-w]")) el.textContent = el.dataset.w.replace(/\{w\}/g, W());
    document.title = piles() ? "My scanning piles · SortR" : "Bins · SortR";
    // The bar along the top names the page: say which of the two this is.
    const head = document.querySelector(".page-head");
    if (head) {
      head.querySelector(".page-title").textContent = piles() ? "My scanning piles" : "Bins";
      head.querySelector(".page-desc").textContent = piles() ? "Where each card goes when you scan" : "What goes in each bin";
    }
    // The switch: only for someone who can use both.
    const both = info.can && info.can.bins && info.can.piles;
    $("modeSwitch").hidden = !both;
    for (const b of $("modeSwitch").querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.mode === MODE);
  }
  // The bins as they stand on the Mault sorter, seen from above (Nic, 2026-12-14: "a visual
  // representation of what number is the bins"); in a row anywhere else.
  const SIDES = { 1: [1, "left"], 2: [1, "right"], 3: [2, "left"], 4: [2, "right"], 5: [null, "end"] };
  function tile(b) {
    const v = info.preview[b] || { cards: 0 };
    const tags = [draft.fallback === b ? "catch-all" : "", draft.wanted.on && draft.wanted.bin === b ? "wanted cards" : "", noTray(b) ? "no tray" : ""].filter(Boolean);
    return `<button type="button" class="bin-tile${used(b) ? "" : " idle"}" data-bin="${b}" style="--c: var(--bin${b})" aria-pressed="${openBin === b}">
      <span class="t-no">${Wc()} ${b}</span><span class="t-name">${esc(draft.names[b])}</span>
      <span class="t-count">${v.cards.toLocaleString()} card${v.cards === 1 ? "" : "s"}</span>
      ${tags.map(t => `<span class="t-tag">${t}</span>`).join("")}</button>`;
  }
  function renderBins() {
    trayIntro();
    const box = $("binTiles"), m = machineInfo, want = shownBins();
    const focus = box.contains(document.activeElement) ? document.activeElement.dataset.bin : null;
    if (openBin !== null && !want.includes(openBin)) openBin = null;
    const built = !piles() && m && m.model === "mault" && Array.isArray(m.bins) ? m.bins.filter(b => SIDES[b]) : [];
    if (!built.length) box.innerHTML = `<div class="tiles">${want.map(tile).join("")}</div>`;
    else {
      const modules = Math.max(1, ...built.map(b => SIDES[b][0] || 0)), gap = "<span></span>";
      let cells = `${gap}<span class="part">Hopper</span>${gap}`;
      for (let mod = 1; mod <= modules; mod++) {
        const [left, right] = mod === 1 ? [1, 2] : [3, 4];
        cells += (built.includes(left) ? tile(left) : gap) + `<span class="part mid"><i aria-hidden="true">↓</i>Module ${mod}</span>` + (built.includes(right) ? tile(right) : gap);
      }
      cells += gap + (built.includes(5) ? tile(5) : gap) + gap;
      const others = want.filter(b => !built.includes(b));
      box.innerHTML = `<div class="map" role="group" aria-label="Where each bin is on the sorter">${cells}</div>
        ${others.length ? `<div class="tiles">${others.map(tile).join("")}</div>` : ""}
        <p class="sub map-note">Seen from above, standing at the hopper. Not sure which side is which? Press Bin 1 on the Machine page and watch where the card goes.</p>`;
    }
    if (focus) box.querySelector(`[data-bin="${focus}"]`)?.focus();
    renderOpenBin();
  }
  $("binTiles").onclick = e => {
    const t = e.target.closest(".bin-tile"); if (!t) return;
    const b = +t.dataset.bin;
    openBin = openBin === b ? null : b;
    renderBins();
    if (openBin !== null) $("binOpen").scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  // One bin: its name, what goes in it, and a way to add something.
  function renderOpenBin() {
    const box = $("binOpen"), b = openBin;
    box.hidden = b === null;
    if (b === null) { box.innerHTML = ""; return; }
    const v = info.preview[b] || { cards: 0, value: 0, examples: [] }, own = draft.named.includes(String(b));
    const facts = `${v.cards.toLocaleString()} of your cards · ${money(v.value)}`, like = v.examples.length ? "Like " + v.examples.join(", ") : "";
    const about = own ? `<button type="button" class="btn ghost" data-auto>Name it after its rules</button>` : `<span class="sub">The name follows the rules. Type here to use your own.</span>`;
    const lines = draft.rules.map((r, i) => r.bin !== b ? "" : `<li><button type="button" class="line-link" data-go="${i}">${sayRule(r)}</button>${r.on ? "" : ' <span class="sub">Off</span>'}</li>`).join("")
      + (draft.fallback === b ? `<li>Everything else, and cards it can't read</li>` : "")
      + (draft.wanted.on && draft.wanted.bin === b ? `<li>Your wanted cards</li>` : "");
    const typing = box.contains(document.activeElement) && document.activeElement.id === "binName" && box.dataset.bin === String(b);
    if (typing) {      // only what's around the name changes while it's being typed
      box.querySelector(".o-about").innerHTML = about; box.querySelector(".o-facts").textContent = facts; return;
    }
    box.dataset.bin = b; box.style.setProperty("--c", `var(--bin${b})`);
    box.innerHTML = `<div class="o-head"><span class="bin-tag">${Wc()} ${b}</span>
        <input class="field" id="binName" value="${esc(draft.names[b])}" maxlength="40" aria-label="Name of ${W()} ${b}">
        <button type="button" class="icon-btn" data-close aria-label="Close"><svg><use href="#i-x"/></svg></button></div>
      <div class="o-about">${about}</div>
      ${lines ? `<ul class="o-lines">${lines}</ul>` : `<p>Nothing goes here yet.</p>`}
      <p class="sub"><span class="o-facts">${esc(facts)}</span>${like ? `<br>${esc(like)}` : ""}</p>
      ${noTray(b) ? `<p class="r-warn">${esc(noTray(b))}</p>` : ""}
      <button type="button" class="btn" data-addto><svg><use href="#i-plus"/></svg>Put something in this ${W()}</button>`;
  }
  $("binOpen").oninput = e => {
    if (e.target.id !== "binName") return;
    const b = String(openBin), v = e.target.value;
    draft.named = draft.named.filter(x => x !== b);
    if (v.trim()) { draft.named.push(b); draft.named.sort(); draft.names[b] = v; }     // emptied: it follows the rules again
    changed(false);
  };
  $("binOpen").onclick = e => {
    const go = e.target.closest("[data-go]");
    if (go) { openRule = draft.rules[+go.dataset.go]; renderRules(); showRule(); }
    else if (e.target.closest("[data-close]")) { openBin = null; renderBins(); }
    else if (e.target.closest("[data-auto]")) { draft.named = draft.named.filter(x => x !== String(openBin)); changed(true); }
    else if (e.target.closest("[data-addto]")) openPicker(openBin);
  };

  // ---------- rules ----------
  // Every kind of condition: its label, a new one's starting values, and its group in the menu.
  const FIELDS = {
    price: ["Price", { min: null, max: null }, "Price"], noprice: ["Has no price", {}, "Price"],
    foil: ["Foil", {}, "Price"], copies: ["Extra copies", { over: 4 }, "Price"],
    type: ["Card type", { types: ["Land"], mode: "any" }, "Card"], typeline: ["Type line has", { text: "" }, "Card"],
    color: ["Color", { mode: "any", colors: [] }, "Card"], identity: ["Color identity", { mode: "within", colors: [] }, "Card"],
    ncolors: ["Number of colors", { min: 2, max: null }, "Card"], mv: ["Mana value", { min: null, max: null }, "Card"],
    rarity: ["Rarity", { values: [] }, "Card"], set: ["Set", { values: [] }, "Card"],
    name: ["Name", { mode: "contains", text: "" }, "Card"], text: ["Rules text has", { text: "" }, "Card"],
    format: ["Format", { format: "commander", status: "legal" }, "Play"], deck: ["My decks", { deck: "", how: "list" }, "Play"],
    trade: ["Accepted trades", { who: "" }, "Play"],
    finds: ["Upgrades for decks", { deck: "", kinds: ["missing", "nicer", "swap"] }, "Play"],
    wishlist: ["On my wishlist", {}, "Play"], edhrec: ["EDHREC rank", { max: 1000 }, "Play"], gc: ["Game Changer", {}, "Play"],
  };
  const NEEDS_LIST = new Set(["identity", "type", "typeline", "mv", "format", "text", "edhrec", "gc"]);
  const FINDS = { missing: "missing from the deck", nicer: "nicer copy", swap: "better card to swap in" };
  const FINDS_MANY = { missing: "missing cards", nicer: "nicer copies", swap: "better cards to swap in" };
  // My decks, then (for the owner) every other member's: "@kim" is any of Kim's decks, "@kim/id" one.
  const members = () => info.members || [];
  const memberDecks = () => members().flatMap(m => [["@" + m.username, `any of ${m.name}'s decks`], ...m.decks.map(d => [`@${m.username}/${d.id}`, `${m.name}'s ${d.name}`])]);
  const known = id => info.decks.some(d => d.id === id) || memberDecks().some(([v]) => v === id);
  const goneName = id => id.startsWith("@") ? "another member's deck" : "a deck that's gone";
  const deckOptions = c => { const mine = opt("", "any of my decks", c.deck) + info.decks.map(d => opt(d.id, d.name, c.deck)).join("");
    return (members().length ? `<optgroup label="My decks">${mine}</optgroup>` : mine)
      + members().map(m => `<optgroup label="${esc(m.name)}'s decks">${opt("@" + m.username, `any of ${m.name}'s decks`, c.deck)}${m.decks.map(d => opt(`@${m.username}/${d.id}`, d.name, c.deck)).join("")}</optgroup>`).join("")
      + (c.deck && !known(c.deck) ? opt(c.deck, goneName(c.deck), c.deck) : ""); };
  const COLOR_MODES = { any: "has any of", all: "has all of", exact: "is exactly", within: "fits inside", group: "main color is" };
  const FORMAT_NAMES = { standard: "Standard", pioneer: "Pioneer", modern: "Modern", legacy: "Legacy", vintage: "Vintage", pauper: "Pauper",
    commander: "Commander", brawl: "Brawl", historic: "Historic", premodern: "Premodern", oathbreaker: "Oathbreaker" };
  const RARE = x => x[0].toUpperCase() + x.slice(1);
  const opt = (v, label, sel) => `<option value="${esc(v)}"${String(v) === String(sel) ? " selected" : ""}>${esc(label)}</option>`;
  const num = (k, v, ph, step = 1) => `<input class="field" type="number" min="0" step="${step}" data-c="${k}" placeholder="${ph}" value="${v ?? ""}">`;
  const chips = (k, list, have, label = x => x, dot) => `<span class="chips">${list.map(x => `<button type="button" class="chip" data-chip="${k}" data-v="${esc(x)}" aria-pressed="${have.includes(x)}">${dot ? `<i style="background:var(--mana-${x})"></i>` : ""}${esc(label(x))}</button>`).join("")}</span>`;
  const colorChips = c => chips("colors", ["W", "U", "B", "R", "G", "C"].concat(c.mode === "group" || c.mode === "any" ? ["M"] : []), c.colors, x => COLOR_NAMES[x], true);
  const owed = who => (info.trades || []).filter(t => !who || t.username === who);
  const owedCards = who => owed(who).reduce((n, t) => n + t.cards, 0);
  const traderName = who => (owed(who)[0] || members().find(m => m.username === who) || { name: who }).name;
  const deckName = id => (info.decks.find(d => d.id === id) || {}).name || (memberDecks().find(([v]) => v === id) || [])[1] || goneName(id);

  function editor(c) {
    switch (c.f) {
      case "price": return `<span class="muted">$</span>${num("min", c.min, "any", .5)}<span class="muted">up to (not incl.) $</span>${num("max", c.max, "any", .5)}`;
      case "mv": return `${num("min", c.min, "any")}<span class="muted">to</span>${num("max", c.max, "any")}`;
      case "ncolors": return `${num("min", c.min, "any")}<span class="muted">to</span>${num("max", c.max, "any")}<span class="muted">colors</span>`;
      case "color": case "identity":
        return `<select class="field" data-c="mode">${Object.entries(COLOR_MODES).map(([k, l]) => opt(k, l, c.mode)).join("")}</select>${colorChips(c)}`;
      case "type": return `<select class="field" data-c="mode">${opt("any", "any of", c.mode)}${opt("all", "all of", c.mode)}</select>${chips("types", info.types, c.types)}`;
      case "typeline": return `<input class="field wide" data-c="text" placeholder="Elf, Goblin, Equipment" value="${esc(c.text)}">`;
      case "text": return `<input class="field wide" data-c="text" placeholder="draw a card" value="${esc(c.text)}">`;
      case "rarity": return chips("values", info.rarities, c.values, RARE);
      case "set": return `<input class="field wide" data-c="sets" placeholder="Set codes, like MH3, DMU" value="${esc(c.values.join(", "))}">`;
      case "name": return `<select class="field" data-c="mode">${opt("contains", "contains", c.mode)}${opt("starts", "starts with", c.mode)}${opt("list", "is one of (one per line)", c.mode)}</select>` +
        (c.mode === "list" ? `<textarea class="field" data-c="text" placeholder="Sol Ring&#10;Lightning Bolt">${esc(c.text)}</textarea>` : `<input class="field wide" data-c="text" value="${esc(c.text)}">`);
      case "format": return `<select class="field" data-c="status">${opt("legal", "legal in", c.status)}${opt("banned", "banned in", c.status)}${opt("not_legal", "not legal in", c.status)}</select>` +
        `<select class="field" data-c="format">${info.formats.map(f => opt(f, FORMAT_NAMES[f] || f, c.format)).join("")}</select>`;
      case "deck": return `<select class="field" data-c="how">${opt("list", "the card is in", c.how)}${opt("colors", "the card fits the colors of", c.how)}</select>` +
        `<select class="field" data-c="deck">${opt("", "any of my decks", c.deck)}${info.decks.map(d => opt(d.id, d.name + (c.how === "colors" && d.ci ? ` (${d.ci})` : ""), c.deck)).join("")}${c.deck && !info.decks.some(d => d.id === c.deck) ? opt(c.deck, "A deck that's gone", c.deck) : ""}</select>` +
        (info.decks.length ? "" : `<span class="muted">No decks saved yet: add them on the Decks page.</span>`) +
        (c.how === "list" && !c.not && !piles() ? `<button type="button" class="chip" data-fill aria-pressed="${!!c.fill}" title="Counts the copies the sorter drops for the deck. Once it has as many as its list says, the rest go by the next rules">Stop when the deck has them all</button>` : "");
      case "finds": return chips("kinds", Object.keys(FINDS), c.kinds, x => FINDS[x]) + `<span class="muted">for</span><select class="field" data-c="deck">${deckOptions(c)}</select>` +
        `<span class="muted">${c.deck.startsWith("@") ? "Goes by the cards they own. A card your own decks still need stays with you. Better cards to swap in are for Commander decks." : info.decks.length ? "Nicer means special art or foil, or worth a lot more. Better cards to swap in are for Commander decks." : "No decks saved yet: add them on the Decks page."}</span>`;
      case "trade": return `<span class="muted">cards you owe</span><select class="field" data-c="who">${opt("", "anyone", c.who)}${(info.trades || []).map(t => opt(t.username, t.name, c.who)).join("")}${c.who && !owed(c.who).length ? opt(c.who, traderName(c.who), c.who) : ""}</select>
        <span class="muted">${owedCards(c.who) ? `${owedCards(c.who)} card${owedCards(c.who) === 1 ? "" : "s"} to hand over right now.` : "Nothing to hand over right now. The next trade that's accepted is picked up when a run starts."} It looks for the exact printing, regular or foil as in the trade, and stops when it has them all.</span>`;
      case "copies": return `<span class="muted">more than</span>${num("over", c.over, "4")}<span class="muted">of the same card: copy ${(c.over ?? 4) + 1} and up</span>`;
      case "edhrec": return `<span class="muted">in the top</span>${num("max", c.max, "1000")}`;
      case "noprice": return `<span class="muted">tokens, very old or odd printings</span>`;
      case "foil": return `<span class="muted">the Foil switch was on when it was scanned</span>`;
      case "wishlist": return `<span class="muted">${info.wishlist ? info.wishlist + " cards on it" : "your wishlist is empty"}</span>`;
      case "gc": return `<span class="muted">on Commander's Game Changers list</span>`;
    }
    return "";
  }

  // Plain words for a condition: "a Land", "not foil", "$10 and up".
  const list = (xs, join = "or") => xs.length <= 1 ? xs.join("") : `${xs.slice(0, -1).join(", ")} ${join} ${xs[xs.length - 1]}`;
  const range = (lo, hi, unit = "", top = "to") => lo != null && hi != null ? `${unit}${lo} ${top} ${unit}${hi}` : lo != null ? `${unit}${lo} and up` : hi != null ? `under ${unit}${hi}` : "any";
  function say(c) {
    const n = c.not ? "not " : "";
    switch (c.f) {
      case "price": return `${n}${range(c.min || null, c.max, window.sortrSymbol || "$", "to under")}`;
      case "noprice": return c.not ? "has a price" : "has no price";
      case "foil": return c.not ? "not foil" : "foil";
      case "copies": return `${n}copy ${(c.over ?? 4) + 1} or later`;
      case "type": return c.types.length ? `${n}${c.mode === "all" ? list(c.types, "and") : list(c.types.filter(t => t !== "Basic" || !c.types.includes("Land")).map(t => TYPE_MANY[t] || t.toLowerCase() + "s"), "or")}` : "any type";
      case "typeline": return `type line ${c.not ? "without" : "with"} “${c.text}”`;
      case "color": case "identity": return `${c.f === "color" ? "color" : "identity"} ${n}${COLOR_MODES[c.mode]} ${list(c.colors.map(x => COLOR_NAMES[x]), c.mode === "all" ? "and" : "or") || "(pick colors)"}`;
      case "ncolors": return `${n}${range(c.min, c.max, "", "to")} colors`;
      case "mv": return `mana value ${n}${range(c.min, c.max)}`;
      case "rarity": return `${n}${list(c.values.map(RARE)) || "any rarity"}`;
      case "set": return `${c.not ? "not from" : "from"} ${list(c.values) || "any set"}`;
      case "name": return `name ${n}${c.mode === "list" ? "on your list" : (c.mode === "starts" ? "starting with" : "with") + ` “${c.text}”`}`;
      case "text": return `rules text ${c.not ? "without" : "with"} “${c.text}”`;
      case "format": return `${n}${{ legal: "legal", banned: "banned", not_legal: "not legal" }[c.status]} in ${FORMAT_NAMES[c.format] || c.format}`;
      case "deck": return `${n}${c.how === "colors" ? "fits the colors of" : "in"} ${c.deck ? deckName(c.deck) : "one of my decks"}${c.fill && c.how === "list" && !c.not ? ", until it has them all" : ""}`;
      case "finds": return `${n}${c.kinds.length === 3 ? "upgrades" : list(c.kinds.map(k => FINDS_MANY[k])) || "nothing picked"} for ${c.deck ? deckName(c.deck) : "any of my decks"}`;
      case "trade": return `${n}cards I owe ${c.who ? traderName(c.who) : "in accepted trades"}`;
      case "wishlist": return `${n}on my wishlist`;
      case "edhrec": return `${n}top ${c.max} on EDHREC`;
      case "gc": return `${n}a Game Changer`;
    }
    return c.f;
  }
  const TYPE_MANY = { Sorcery: "sorceries", Basic: "basic lands", Legendary: "legendaries", Snow: "snow cards", Kindred: "kindred cards" };
  const firstUp = t => t.charAt(0).toUpperCase() + t.slice(1);
  const sayRule = r => r.conds.length ? r.conds.map((c, i) => `<b>${esc(i ? say(c) : firstUp(say(c)))}</b>`).join(r.match === "any" ? " or " : " and ") : "<b>Every card</b>";
  const groups = () => ["Price", "Card", "Play"].map(g => `<optgroup label="${{ Price: "Price and copies", Card: "The card", Play: "Decks and formats" }[g]}">${Object.entries(FIELDS).filter(([, v]) => v[2] === g).map(([k, v]) => opt(k, v[0])).join("")}</optgroup>`).join("");

  // Rules above that sort by price alone and together take every price: a rule below them
  // only ever sees cards with no price. (Nic, 2026-12-14: "in one of my decks → bin 5" sat
  // under "under $1" and "$1 and up", so his deck cards went to the price bins.)
  function shadowed() {
    const spans = [], out = [];
    draft.rules.forEach((r, i) => {
      if (!r.on) return;
      let at = 0;                                     // how far up from $0 the price rules above reach
      for (const [lo, hi] of [...spans].sort((a, b) => a[0] - b[0])) { if (lo > at) break; at = Math.max(at, hi); }
      const onlyNoPrice = r.conds.length && r.conds.every(c => c.f === "noprice" && !c.not);
      if (at === Infinity && !onlyNoPrice) out[i] = true;
      if (r.conds.length === 1 && r.conds[0].f === "price" && !r.conds[0].not)
        spans.push([r.conds[0].min ?? 0, r.conds[0].max ?? Infinity]);
      else if (!r.conds.length) spans.push([0, Infinity]);
    });
    return out;
  }
  // A type condition set to "all of" types no card has together (Nic, 2026-12-24: his bin 5
  // rule asked for Land AND Basic AND Token, so no card ever went there, and in a deck too).
  const SPELLS = ["Instant", "Sorcery"], PERMANENT = ["Creature", "Artifact", "Enchantment", "Planeswalker", "Land", "Battle"];
  function clash(types) {
    const has = t => types.includes(t);
    if (has("Instant") && has("Sorcery")) return "Instant and Sorcery";
    for (const sp of SPELLS) for (const p of PERMANENT) if (has(sp) && has(p)) return `${sp} and ${p}`;
    if (has("Basic") && has("Token")) return "Basic and Token";
    if (has("Basic")) { const odd = types.find(t => !["Basic", "Land", "Snow", "Legendary"].includes(t)); if (odd) return `Basic and ${odd}`; }
    if (has("Token") && has("Land")) return "Token and Land";
    return "";
  }
  function impossible(r) {
    if (r.match === "any") return r.conds.length && r.conds.every(c => !c.not && c.f === "type" && c.mode === "all" && clash(c.types)) ? r.conds.map(c => clash(c.types))[0] : "";
    const c = r.conds.find(c => !c.not && c.f === "type" && c.mode === "all" && clash(c.types));
    return c ? clash(c.types) : "";
  }
  const FLAGS = new Set(["noprice", "foil", "wishlist", "gc", "trade", "finds"]);    // these are yes or no
  const binButtons = (sel, name) => `<div class="bin-pick" role="group" aria-label="${Wc()}">${shownBins().filter(b => b || sel === 0).map(b =>
    `<button type="button" data-${name}="${b}" aria-pressed="${b === sel}" style="--c: var(--bin${b})"><b>${b}</b><span>${esc(draft.names[b])}</span></button>`).join("")}</div>`;
  // What a closed line says under its words.
  function gets(r, hits) {
    if (!r.on) return "Off";
    const t = r.conds.find(c => c.f === "trade" && !c.not);
    if (t) return owedCards(t.who) ? `${owedCards(t.who)} to hand over` : "No accepted trades right now";
    if (!hits && r.conds.some(c => c.f === "finds" && !c.not)) return "Found while sorting";
    return `${(hits || 0).toLocaleString()} of your cards`;
  }
  function warning(r, i, under, held) {
    if (under[i]) return `<div class="r-warn"><b>This rule never gets a card.</b> The price rules above it take every card that has a price first: rules are checked from the top. <button type="button" class="btn" data-top>Move it to the top</button></div>`;
    if (r.on && impossible(r)) return `<div class="r-warn"><b>This rule never gets a card.</b> It asks for cards that are ${esc(impossible(r))} at the same time, and no card is both. To catch either kind, set the card type to <b>any of</b>. <button type="button" class="btn" data-anyof>Change it to any of</button></div>`;
    const h = held[i + 1];
    return h ? `<div class="r-warn"><span><b>${esc(h.names.join(", "))}${h.cards > h.names.length ? ` and ${h.cards - h.names.length} more` : ""}</b> go to the catch-all: your decks play them, this rule leaves deck cards out, and no other rule takes them.</span> <button type="button" class="btn" data-unhold>Fill my decks with them</button></div>` : "";
  }
  function ruleEditor(r, i) {
    return `<div class="r-edit">
      ${r.conds.length > 1 ? `<div class="r-match">Cards that match
        <span class="seg"><button type="button" data-match="all" aria-pressed="${r.match !== "any"}">all</button><button type="button" data-match="any" aria-pressed="${r.match === "any"}">any</button></span>
        of these</div>` : ""}
      <div class="conds2">${r.conds.length ? r.conds.map((c, j) => `<div class="cond2${c.not ? " is-not" : ""}" data-j="${j}">
          <span class="what">${esc(FIELDS[c.f][0])}</span>
          <select class="field not-pick" data-not aria-label="Is or is not">${FLAGS.has(c.f) ? opt("", "yes", c.not ? "1" : "") + opt("1", "no", c.not ? "1" : "") : opt("", "is", c.not ? "1" : "") + opt("1", "is not", c.not ? "1" : "")}</select>${editor(c)}
          <button class="icon-btn del" data-cdel aria-label="Remove condition"><svg><use href="#i-x"/></svg></button></div>`).join("")
        : `<div class="every">No conditions: every card that gets this far goes here.</div>`}
        <select class="field add-cond" data-add aria-label="Add a condition"><option value="">+ Add a condition…</option>${groups()}</select></div>
      <div class="r-label">Goes into</div>
      ${binButtons(r.bin, "tobin")}
      <div class="r-tools">
        <button type="button" class="btn ghost" data-move="-1"${i ? "" : " disabled"}><svg><use href="#i-up"/></svg>Move up</button>
        <button type="button" class="btn ghost" data-move="1"${i < draft.rules.length - 1 ? "" : " disabled"}><svg><use href="#i-down"/></svg>Move down</button>
        <button type="button" class="btn ghost" data-dup><svg><use href="#i-copy"/></svg>Copy</button>
        <button type="button" class="btn ghost" data-off>${r.on ? "Turn off" : "Turn on"}</button>
        <button type="button" class="btn ghost" data-del><svg><use href="#i-trash"/></svg>Delete</button>
        <button type="button" class="btn done" data-done>Done</button>
      </div></div>`;
  }
  function renderRules() {
    const hits = info.rule_hits || [], under = shadowed();
    const held = Object.fromEntries((info.held_back || []).map(h => [h.rule, h]));
    $("rules").innerHTML = draft.rules.map((r, i) => { const open = r === openRule; return `<div class="rule2${r.on ? "" : " off"}${open ? " open" : ""}" data-i="${i}" style="--c: var(--bin${r.bin})">
      <button type="button" class="r-row" data-open aria-expanded="${open}">
        <span class="no">${i + 1}</span>
        <span class="r-text"><span class="r-say">${sayRule(r)}</span><span class="hits">${gets(r, hits[i])}</span></span>
        <span class="bin-tag">${Wc()} ${r.bin}</span>
        <svg class="r-arrow" aria-hidden="true"><use href="#i-down"/></svg>
      </button>
      ${warning(r, i, under, held)}
      ${open ? ruleEditor(r, i) : ""}
    </div>`; }).join("");
    const f = draft.fallback;
    $("catchAll").style.setProperty("--c", `var(--bin${f})`);
    $("catchAll").innerHTML = `<button type="button" class="r-row" data-open aria-expanded="${openRule === "rest"}">
        <span class="no" aria-hidden="true">…</span><span class="r-text"><span class="r-say"><b>Everything else</b></span><span class="hits">And cards it can't read</span></span>
        <span class="bin-tag">${Wc()} ${f}</span><svg class="r-arrow" aria-hidden="true"><use href="#i-down"/></svg></button>
      ${openRule === "rest" ? `<div class="r-edit"><div class="r-label">Goes into</div>${binButtons(f, "rest")}</div>` : ""}`;
    $("catchAll").classList.toggle("open", openRule === "rest");
    renderFactsNote();
  }
  $("catchAll").onclick = e => {
    const to = e.target.closest("[data-rest]");
    if (to) { draft.fallback = +to.dataset.rest; changed(true); }
    else if (e.target.closest("[data-open]")) { openRule = openRule === "rest" ? null : "rest"; renderRules(); }
  };
  const showRule = () => setTimeout(() => $("rules").querySelector(".rule2.open")?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 30);
  function renderFactsNote() {
    const need = draft.rules.some(r => r.on && r.conds.some(c => NEEDS_LIST.has(c.f)));
    const fmt = draft.rules.some(r => r.on && r.conds.some(c => c.f === "format" && c.format !== "commander"));
    const f = info.facts || {}, n = $("factsNote");
    let msg = "";
    if (need && !f.have) msg = "Card types, mana value, rules text and formats come from the card list, which isn't downloaded yet. Until it is, those conditions match nothing.";
    else if (fmt && !f.formats) msg = "Your card list was downloaded before formats were added, so only Commander can be checked. Update it to check the other formats.";
    n.hidden = !msg;
    n.innerHTML = msg ? `<span>${esc(msg)}</span><button class="btn ghost" id="getList" type="button">${f.have ? "Update the card list" : "Download the card list"}</button>` : "";
    if (msg) $("getList").onclick = async () => {
      try { await api("/api/vault/run", { job: "carddb" }); toast("Downloading the card list. Counts update in a minute or two"); setTimeout(() => changed(false), 60000); }
      catch (e) { toast(e.message); }
    };
  }
  const ruleAt = el => draft.rules[+el.closest(".rule2").dataset.i];
  const condAt = el => ruleAt(el).conds[+el.closest(".cond2").dataset.j];
  $("rules").oninput = e => {
    const t = e.target;
    if (t.dataset.c && t.tagName !== "SELECT") {
      const c = condAt(t), k = t.dataset.c;
      if (k === "sets") c.values = t.value.split(/[\s,]+/).map(x => x.trim().toUpperCase()).filter(Boolean);
      else if (t.type === "number") c[k] = t.value === "" ? null : +t.value;
      else c[k] = t.value;
      sayAgain(t); changed(false);
    }
  };
  // Update the rule's plain-words line while typing, without rebuilding the row.
  const sayAgain = t => { const row = t.closest(".rule2"), r = ruleAt(t); row.querySelector(".r-say").innerHTML = sayRule(r); };
  $("rules").onchange = e => {
    const t = e.target;
    if (t.hasAttribute("data-not")) { const c = condAt(t); c.not = t.value === "1"; delete c.fill; changed(true); return; }
    if (t.hasAttribute("data-add")) {
      const f = t.value; if (!f) return;
      ruleAt(t).conds.push({ f, not: false, ...clone(FIELDS[f][1]) });
      changed(true); return;
    }
    if (t.dataset.c && t.tagName === "SELECT") {
      const c = condAt(t); c[t.dataset.c] = t.value;
      if (c.f === "deck" && c.how !== "list") delete c.fill;
      if (t.dataset.c === "mode" && c.colors) c.colors = c.colors.filter(x => x !== "M" || t.value === "group" || t.value === "any");
      changed(true);
    }
  };
  $("rules").onclick = e => {
    const t = e.target, row = t.closest(".rule2"); if (!row) return;
    const i = +row.dataset.i, r = draft.rules[i];
    const chip = t.closest("[data-chip]"), to = t.closest("[data-tobin]"), match = t.closest("[data-match]");
    const move = t.closest("[data-move]"), del = t.closest("[data-del]"), dup = t.closest("[data-dup]"), cdel = t.closest("[data-cdel]");
    if (t.closest("[data-open]") || t.closest("[data-done]")) { openRule = openRule === r ? null : r; renderRules(); showRule(); return; }
    if (to) r.bin = +to.dataset.tobin;
    else if (chip) {
      const c = condAt(chip), k = chip.dataset.chip, v = chip.dataset.v;
      c[k] = c[k].includes(v) ? c[k].filter(x => x !== v) : [...c[k], v];
    } else if (t.closest("[data-fill]")) { const c = condAt(t); if (c.fill) delete c.fill; else c.fill = true; }
    else if (t.closest("[data-unhold]")) {
      const h = (info.held_back || []).find(x => x.rule === i + 1); if (!h) return;
      draft.rules.splice(i, 1, ...clone(h.fix));
    } else if (t.closest("[data-off]")) r.on = !r.on;
    else if (match) r.match = match.dataset.match;
    else if (cdel) r.conds.splice(+cdel.closest(".cond2").dataset.j, 1);
    else if (t.closest("[data-top]")) draft.rules.unshift(draft.rules.splice(i, 1)[0]);
    else if (t.closest("[data-anyof]")) r.conds.forEach(c => { if (!c.not && c.f === "type" && c.mode === "all" && clash(c.types)) c.mode = "any"; });
    else if (move) { const j = i + +move.dataset.move; [draft.rules[i], draft.rules[j]] = [draft.rules[j], draft.rules[i]]; }
    else if (dup) draft.rules.splice(i + 1, 0, openRule = clone(r));
    else if (del) draft.rules.splice(i, 1);
    else return;
    changed(true);
  };
  // ---------- adding a rule: pick what to sort out, then where it goes ----------
  const CHOICES = [
    ["Worth a lot", "Every card above a price you pick", { f: "price", min: 10, max: null }],
    ["Upgrades for decks", "Missing cards, nicer copies, better cards to swap in", { f: "finds" }, "first"],
    ["Cards in my decks", "Anything one of your decks plays", { f: "deck" }, "first"],
    ["Accepted trades", "", { f: "trade" }, "first"],
    ["Lands", "Basic lands and all the others", { f: "type", types: ["Land"] }],
    ["Tokens", "Creature tokens, treasures, emblems", { f: "type", types: ["Token"] }],
    ["A color", "One color, or a few together", { f: "color", colors: ["W"] }],
    ["Rares and mythics", "By the rarity on the card", { f: "rarity", values: ["rare", "mythic"] }],
    ["Foils", "Every foil card", { f: "foil" }],
    ["Extra copies", "Copy 5 and up of the same card", { f: "copies" }],
    ["My wishlist", "Cards you're looking for", { f: "wishlist" }],
  ];
  const hintOf = ([, hint, c]) => c.f !== "trade" ? hint : owedCards("") ? `${owedCards("")} card${owedCards("") === 1 ? "" : "s"} you owe right now` : "Cards you've agreed to hand over";
  function openPicker(bin) {
    pickFor = bin ?? null;
    $("picker").innerHTML = `<div class="p-head"><b>${bin == null ? "What do you want to sort out?" : `What goes in ${W()} ${bin}?`}</b><button type="button" class="icon-btn" data-close aria-label="Close"><svg><use href="#i-x"/></svg></button></div>
      <div class="p-grid">${CHOICES.map((c, i) => c[2].f === "trade" && piles() ? "" : `<button type="button" class="preset" data-pick="${i}"><b>${esc(c[0])}</b><small>${esc(hintOf(c))}</small></button>`).join("")}
      <label class="preset p-other"><b>Something else</b><select class="field" data-other aria-label="Something else"><option value="">Pick one…</option>${groups()}</select></label></div>`;
    $("picker").hidden = false; $("addRule").hidden = true; $("addRule").setAttribute("aria-expanded", "true");
    $("picker").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  function closePicker() { $("picker").hidden = true; $("addRule").hidden = false; $("addRule").setAttribute("aria-expanded", "false"); }
  function addRule(cond, first) {
    // an empty bin, else the one with the fewest cards that isn't the catch-all
    const free = trays().find(b => !used(b)) ?? trays().filter(b => b !== draft.fallback).sort((x, y) => (info.preview[x]?.cards || 0) - (info.preview[y]?.cards || 0))[0] ?? trays()[0];
    const r = { bin: pickFor ?? free, match: "all", on: true, conds: [{ not: false, ...clone(FIELDS[cond.f][1]), ...clone(cond) }] };
    // Above the rules that would take its cards first: the price rules, and for decks and
    // trades every other rule ("lands" would take the land a deck is missing).
    const wide = draft.rules.findIndex(x => !x.conds.length || x.conds.every(c => c.f === "price"));
    draft.rules.splice(first ? 0 : wide < 0 ? draft.rules.length : wide, 0, r);
    openRule = r; closePicker(); changed(true); showRule();
  }
  $("addRule").onclick = () => openPicker(null);
  $("picker").onclick = e => {
    const b = e.target.closest("[data-pick]");
    if (b) addRule(CHOICES[+b.dataset.pick][2], CHOICES[+b.dataset.pick][3]);
    else if (e.target.closest("[data-close]")) closePicker();
  };
  $("picker").onchange = e => { const f = e.target.value; if (e.target.dataset.other !== undefined && f) addRule({ f }, f === "finds" || f === "deck" || f === "trade"); };

  // ---------- wanted cards (checked before the rules) ----------
  const realBins = () => trays();
  const listText = w => (w.cards || []).map(c => `${c.qty} ${c.name}`).join("\n");
  function renderWanted(full) {
    const w = draft.wanted, sum = info.wanted || {};
    $("wantedPanel").classList.toggle("off", !w.on);
    $("wOn").checked = w.on; $("wOnly").checked = w.only; $("wLimit").checked = w.limit; $("wBasics").checked = w.skip_basics;
    const opts = sel => realBins().map(b => `<option value="${b}"${b === sel ? " selected" : ""}>${Wc()} ${b} · ${esc(draft.names[b])}</option>`).join("");
    if (document.activeElement !== $("wBin")) $("wBin").innerHTML = opts(w.bin);
    if (document.activeElement !== $("wOthers")) $("wOthers").innerHTML = opts(w.others);
    $("wOthersRow").hidden = !w.only;
    if (full || (document.activeElement !== $("wText") && w.text === undefined)) $("wText").value = w.text ?? listText(w);
    $("wSource").textContent = w.source ? `From ${w.source}` : "";
    const decks = info.decks || [];
    const sig = JSON.stringify([decks.map(d => d.id), trades.map(t => t.id)]);
    if ($("wDeck").dataset.sig !== sig) {
      $("wDeck").dataset.sig = sig;
      const opts = (label, list) => list.length ? `<optgroup label="${label}">${list.join("")}</optgroup>` : "";
      $("wDeck").innerHTML = '<option value="">Fill from a deck or trade…</option>'
        + opts("A deck: only the cards it still needs", decks.map(d => `<option value="need:${esc(d.id)}">${esc(d.name)}</option>`))
        + opts("A deck: every card in it", decks.map(d => `<option value="deck:${esc(d.id)}">${esc(d.name)}</option>`))
        + opts("A trade: the cards you're giving", trades.map(t => `<option value="trade:${esc(t.id)}">${esc(t.with)} (${t.cards} card${t.cards === 1 ? "" : "s"})</option>`));
    }
    $("wDeck").hidden = !decks.length && !trades.length;
    $("wWish").hidden = !info.wishlist;
    const f = $("wFound");
    if (!sum.cards) { f.innerHTML = w.on ? "The list is empty: add some cards." : ""; return; }
    const miss = (sum.missing || []).slice(0, 12).map(m => esc(m.qty > 1 ? `${m.qty} ${m.name}` : m.name));
    f.innerHTML = `<b>${sum.cards.toLocaleString()}</b> card${sum.cards === 1 ? "" : "s"} on the list (${sum.different} different).
      Your collection already has <b>${sum.found.toLocaleString()}</b> of them.` +
      (miss.length ? ` Not scanned yet: ${miss.join(", ")}${sum.missing.length > miss.length ? ` and ${sum.missing.length - miss.length} more` : ""}.` : "") +
      (w.on ? "" : " <b>Turn on Pull wanted cards to use the list.</b>");
  }
  const setWanted = (k, v) => { draft.wanted[k] = v; renderWanted(); changed(false); };
  $("wOn").onchange = () => setWanted("on", $("wOn").checked);
  $("wOnly").onchange = () => setWanted("only", $("wOnly").checked);
  $("wLimit").onchange = () => setWanted("limit", $("wLimit").checked);
  $("wBasics").onchange = () => setWanted("skip_basics", $("wBasics").checked);
  $("wBin").onchange = () => {
    const b = +$("wBin").value;
    if (draft.wanted.others === b) draft.wanted.others = realBins().find(x => x !== b);   // can't be the same bin
    $("wOthers").innerHTML = ""; setWanted("bin", b);
  };
  $("wOthers").onchange = () => setWanted("others", +$("wOthers").value);
  $("wText").oninput = () => { draft.wanted.text = $("wText").value; changed(false); };
  function fill(text, source) {
    Object.assign(draft.wanted, { text, source, on: true });
    renderWanted(true); changed(false);
    toast(`Filled from ${source}. Press Save to use it`);
  }
  $("wDeck").onchange = async () => {
    const [kind, id] = $("wDeck").value.split(/:(.*)/s); if (!id) return;
    const ask = kind === "trade" ? { trade: id } : { deck: id, missing: kind === "need" };
    try {
      const js = await api("/api/bins/wanted/list", ask);
      if (!js.text.trim()) toast(kind === "need" ? `${js.source}: nothing is missing, you have every card` : "That list is empty");
      else fill(js.text, js.source);
    }
    catch (e) { toast(e.message); }
    $("wDeck").value = "";
  };
  $("wWish").onclick = async () => {
    try { const js = await api("/api/bins/wanted/list", { wishlist: true }); fill(js.text, js.source); }
    catch (e) { toast(e.message); }
  };
  $("wClear").onclick = () => { Object.assign(draft.wanted, { text: "", source: "" }); renderWanted(true); changed(false); };

  // ---------- decks being filled ("until it has them all") ----------
  // Goes by the saved rules, and the sorter keeps the count.
  function renderFill(decks) {
    $("fillPanel").hidden = piles() || !decks.length;
    $("fillDecks").innerHTML = decks.map(d => {
      const left = d.cards.filter(c => c.have < c.need), full = !left.length;
      const shown = left.slice(0, 8).map(c => `${c.need - c.have} ${esc(c.name)}`).join(", ");
      return `<div class="fill-deck" style="--c: var(--bin${d.bin})">
        <div class="fill-head"><span class="pill bin-${d.bin}">Bin ${d.bin}</span><b>${esc(d.name)}</b><span class="sub">${d.have} of ${d.need}</span></div>
        <div class="share"><span style="width:${(100 * d.have / Math.max(1, d.need)).toFixed(1)}%"></span></div>
        <div class="fill-foot"><span class="sub">${full ? (d.trade ? "All found and ready to hand over" : "Full. The rest go by your next rules") : `Still needs ${shown}${left.length > 8 ? ` and ${left.length - 8} more` : ""}`}</span>
          ${full ? "" : `<button type="button" class="btn ghost" data-deck="${esc(d.deck)}" data-full="1">${d.trade ? "Already handed over" : "It has them all"}</button>`}
          ${d.have ? `<button type="button" class="btn ghost" data-deck="${esc(d.deck)}">Count again from 0</button>` : ""}</div></div>`;
    }).join("");
  }
  async function loadFill() {
    if (piles()) return renderFill([]);
    try { renderFill((await api("/api/bins/fill")).decks || []); }
    catch (e) { $("fillPanel").hidden = false; $("fillDecks").innerHTML = `<p class="sub">${esc(e.message)}</p>`; }
  }
  $("fillDecks").onclick = async e => {
    const b = e.target.closest("button[data-deck]"); if (!b) return;
    if (!b.dataset.full && !confirm("Start this count again from 0?")) return;
    try { renderFill((await api("/api/bins/fill", { deck: b.dataset.deck, full: !!b.dataset.full })).decks || []); }
    catch (err) { toast(err.message); }
  };

  // ---------- a real run held against the rules on the page ----------
  let checkAsk = 0, runPicked = "";
  async function checkRun() {
    if (piles() || !draft || document.documentElement.classList.contains("lacks-machine")) { $("runCheck").hidden = true; return; }
    const ask = ++checkAsk;
    try {
      const js = await api("/api/bins/check", { rules: draft, run: runPicked });
      if (ask === checkAsk) renderRun(js);
    } catch (e) { if (ask === checkAsk && !$("runCheck").hidden) $("runOut").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  }
  function renderRun(js) {
    $("runCheck").hidden = !js.run;
    if (!js.run) return;
    const when = t => new Date(t * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
    if (document.activeElement !== $("runPick"))
      $("runPick").innerHTML = js.runs.map(r => opt(r.id, `${when(r.started_at)} · ${r.saved} cards${r.running ? " so far" : ""}`, js.run)).join("");
    const cards = n => `${n.toLocaleString()} card${n === 1 ? "" : "s"}`;
    const row = r => `<li><b>${esc(r.name)}</b> <span class="sub">${esc(r.set)}${r.foil ? " · foil" : ""}${r.price ? " · " + money(r.price) : ""}</span></li>`;
    const line = b => { const was = js.went[b] || 0, now = js.would[b] || 0;
      return `<div class="run-bin" style="--c: var(--bin${b})"><span class="pill bin-${b}">Bin ${b}</span><b>${now}</b><span class="sub">${was === now ? "same as the run" : `the run put ${was} there`}</span></div>`; };
    const groups = {};
    for (const m of js.moved) (groups[`${m.went}-${m.would}`] ||= []).push(m);
    $("runOut").innerHTML = `<p>${js.moved_all ? `<b>${cards(js.moved_all)}</b> of ${js.cards} would go somewhere else by these rules.` : `Every one of the ${cards(js.cards)} went where these rules say.`}${js.left_out ? ` <span class="sub">${cards(js.left_out)} sent by hand or not known here are left out.</span>` : ""}</p>
      <div class="run-bins">${trays().map(line).join("")}</div>
      ${Object.values(groups).map(g => `<details class="run-moved"><summary>${cards(g.length)}: bin ${g[0].went} in the run, bin ${g[0].would} by these rules</summary><ul>${g.map(row).join("")}</ul></details>`).join("")}
      ${js.valuable_all ? `<details class="run-moved"><summary>${cards(js.valuable_all)} worth ${money(5)} or more ${js.valuable_all === 1 ? "goes" : "go"} to the catch-all</summary><ul>${js.valuable.map(row).join("")}</ul></details>` : ""}`;
  }
  $("runPick").onchange = () => { runPicked = $("runPick").value; checkRun(); };

  // ---------- preview and save ----------
  function changed(rerender) {
    if (rerender) { renderBins(); renderRules(); }
    updateBar();
    clearTimeout(previewT);
    previewT = setTimeout(async () => {
      try { take(await api(BASE() + "/preview", draft), { keepDraft: true }); $("saveNote").className = "sub"; updateBar(); tryAgain(); checkRun(); }
      catch (err) { $("saveNote").className = "err"; $("saveNote").textContent = err.message; $("saveBtn").disabled = true; }
    }, 350);
  }
  function updateBar() {
    const d = dirty();
    $("saveBtn").disabled = !d; $("undoBtn").disabled = !d;
    document.querySelector(".save-bar").classList.toggle("dirty", d);
    $("resetBtn").hidden = !info.custom;
    $("saveNote").className = "sub";
    $("resetBtn").textContent = piles() ? "Follow the sorter's bins again" : "Back to the original price bins";
    $("resetBtn").title = piles() ? "Drop your own piles: your hand scans go by the sorter's bins again" : "Go back to the starting price bins";
    $("saveNote").textContent = d ? "Not saved yet. The counts show what would happen."
      : piles() ? (info.custom ? "These are your saved piles." : "You're following the sorter's bins. Change anything and save to make piles of your own.")
        : info.custom ? "These are your saved rules." : "Using the starting price bins.";
  }
  // The machine says which model it is and which bins its built modules have.
  if (!document.documentElement.classList.contains("lacks-machine")) api("/api/machine").then(js => { machineInfo = js; if (draft) render(); }).catch(() => {});

  function render() {
    renderPresets(); renderBins(); renderWanted();
    // Don't rebuild the rule rows while someone is typing in them (it would lose the cursor):
    // only the counts change.
    const typing = $("rules").contains(document.activeElement) && /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (!typing) renderRules();
    else {
      const hits = info.rule_hits || [];
      $("rules").querySelectorAll(".rule2").forEach((row, i) => { const r = draft.rules[i]; if (r) row.querySelector(".hits").textContent = gets(r, hits[i]); });
      renderFactsNote();
    }
    updateBar();
  }
  $("saveBtn").onclick = async () => {
    try {
      const js = await api(BASE(), draft);
      take(js, { isSaved: true }); loadFill();
      // A sort run that is going takes the new rules from its next card (Nic, 2026-12-19:
      // tokens went by price after he saved bin 5 a minute into a run).
      toast(piles() ? "Saved. The cards you scan by hand go by these piles"
        : js.run === "following" ? "Saved. The sort that's running uses these from the next card"
        : js.run === "kept" ? "Saved. The sort that's running keeps its old rules: stop it and start again"
        : "Saved. Sorting and new scans use these bins");
    }
    catch (e) { toast(e.message); }
  };
  $("undoBtn").onclick = () => { draft = clone(saved); openRule = null; closePicker(); renderRules(); renderWanted(true); changed(false); };
  $("resetBtn").onclick = async () => {
    if (!confirm(piles() ? "Follow the sorter's bins again? Your own piles are deleted." : "Go back to the original price bins? Your rules here are deleted.")) return;
    try { take(await api(BASE() + "/reset", {}), { isSaved: true }); toast(piles() ? "Following the sorter's bins" : "Back to the price bins"); }
    catch (e) { toast(e.message); }
  };
  addEventListener("beforeunload", e => { if (draft && dirty()) { e.preventDefault(); e.returnValue = ""; } });
  window.MTGUnsaved = () => !!(draft && dirty());   // the frame never reloads a page with changes not saved

  // ---------- try a card: where would it go, and which rule sends it there ----------
  let tryPick = null, tryT, tryAsk = 0;
  $("tryName").oninput = () => {
    clearTimeout(tryT);
    const q = $("tryName").value.trim();
    if (q.length < 2) { $("tryPicks").innerHTML = ""; return; }
    tryT = setTimeout(async () => {
      const ask = ++tryAsk;
      try {
        const found = await api("/api/search?q=" + encodeURIComponent(q));
        if (ask !== tryAsk) return;
        // one button a name: the newest printing in the list stands for it
        const seen = new Set(), picks = found.filter(c => !seen.has(c.name) && seen.add(c.name)).slice(0, 6);
        $("tryPicks").innerHTML = picks.length ? picks.map(c => `<button type="button" class="chip" data-id="${esc(c.id)}">${esc(c.name)} <small>${esc((c.set || "").toUpperCase())}</small></button>`).join("")
          : '<span class="sub">No card by that name</span>';
      } catch (e) { $("tryPicks").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
    }, 250);
  };
  $("tryPicks").onclick = e => {
    const b = e.target.closest("button[data-id]"); if (!b) return;
    tryPick = b.dataset.id;
    $("tryPicks").querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", x === b));
    tryAgain();
  };
  $("tryFoil").onchange = () => tryAgain();
  async function tryAgain() {
    if (!tryPick || !draft) return;
    const ask = ++tryAsk;
    try {
      const r = await api(BASE() + "/try", { id: tryPick, foil: $("tryFoil").checked, rules: draft });
      if (ask !== tryAsk) return;
      const rule = r.rule ? draft.rules[r.rule - 1] : null;
      const why = r.wanted ? "It's on your wanted list, which is checked before the rules."
        : rule ? `Rule ${r.rule}: ${sayRule(rule)}.`
        : `No rule fits it, so it goes to the catch-all ${W()}.`;
      const kind = r.token ? "Token" : r.type || (r.known ? "" : "Type not known: the card list hasn't got this card");
      $("tryOut").innerHTML = `<div class="try-card" style="--c: var(--bin${r.bin})">
        <span class="try-bin">${Wc()} ${r.bin}</span>
        <div><b>${esc(r.name)}</b> <span class="sub">${esc(r.set)}${r.foil ? " · foil" : ""} · ${r.price == null ? "no price" : money(r.price)}${kind ? " · " + esc(kind) : ""}</span>
        <div class="try-why">${esc(draft.names[r.bin] || "")}${draft.names[r.bin] ? " · " : ""}${why}</div>${r.find ? `<div class="try-find">${esc(r.find)}</div>` : ""}</div></div>`;
    } catch (e) { if (ask === tryAsk) $("tryOut").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  }

  // ---------- the sorter's bins, or my own piles ----------
  async function open(mode) {
    MODE = mode;
    try {
      let js = await api(BASE());
      // Someone who can't change the sorter's bins, or whose address asked for piles they can't have.
      const want = js.can && !js.can.bins && js.can.piles ? "piles" : js.can && !js.can.piles ? "bins" : MODE;
      if (want !== MODE) { MODE = want; js = await api(BASE()); }
      saved = null; openBin = null; closePicker();
      take(js, { isSaved: true }); renderWanted(true); loadFill(); checkRun();
      if (draft.wanted.on) window.SortRFold?.open($("wantedPanel"));   // in use: in view
      if (!js.custom) window.SortRFold?.open($("setups"));     // first time here: the ready-made setups are the way in
      history.replaceState(null, "", piles() ? "#piles" : location.pathname + location.search);
    } catch (e) {
      if (piles()) { MODE = "bins"; return open("bins"); }   // no accounts here: only the sorter's bins
      $("saveNote").textContent = "Can't reach the scanner: " + e.message;
    }
  }
  $("modeSwitch").onclick = e => {
    const b = e.target.closest("button[data-mode]"); if (!b || b.dataset.mode === MODE) return;
    if (draft && dirty() && !confirm("Leave without saving your changes?")) return;
    clearTimeout(previewT); open(b.dataset.mode);
  };
  open(MODE);
})();
