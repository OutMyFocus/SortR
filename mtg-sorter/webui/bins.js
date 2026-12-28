// The Bins page: rules for which bin each card goes into (any mix of conditions), with a live preview.
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  const COLOR_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", M: "Multicolor", C: "Colorless" };
  let info = null, draft = null, saved = null, previewT, toastT;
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
  const dirty = () => stable(draft) !== stable(saved);

  function take(js, { keepDraft = false, isSaved = false } = {}) {
    info = js;
    if (!keepDraft) draft = clone(js.rules);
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
        for (const n of missing) if (js.rules.names[n] && !used.has(map[n])) js.rules.names[map[n]] = js.rules.names[n];
        take(await api(BASE() + "/preview", { ...js.rules, wanted }));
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
    const t = trays(), list = t.length > 1 ? `${t.slice(0, -1).join(", ")} and ${t[t.length - 1]}` : `${t[0]}`;
    $("trayNote").textContent = piles()
      ? "These piles are yours: the Scanner tells you which pile each card you scan goes on. "
      : `The sorter has ${t.length} bin${t.length === 1 ? "" : "s"}: ${list}. `;
    $("binsTitle").textContent = piles() ? "What goes in each of your piles" : "What goes in each bin";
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
  function renderBins() {
    const p = info.preview, total = Math.max(1, Object.values(p).reduce((n, b) => n + b.cards, 0));
    const box = $("binCards"), want = shownBins();
    trayIntro();
    const have = [...box.querySelectorAll("[data-name]")].map(i => +i.dataset.name);
    if (have.length && have.join() === want.join()) {   // update in place, so typing a bin's name isn't interrupted
      for (const b of want) {
        const card = box.querySelector(`[data-name="${b}"]`).closest(".bin-card"), v = p[b];
        const note = card.querySelector(".no-tray");
        note.textContent = noTray(b); note.hidden = !note.textContent;
        card.querySelector(".count").innerHTML = `${v.cards.toLocaleString()} <span class="sub">cards · ${money(v.value)}</span>`;
        card.querySelector(".share span").style.width = (100 * v.cards / total).toFixed(1) + "%";
        card.querySelector(".ex").textContent = v.examples.length ? "Like " + v.examples.join(", ") : "Nothing from your collection";
        card.querySelector(".catch").hidden = draft.fallback !== b;
        const input = card.querySelector("input");
        if (input !== document.activeElement) input.value = draft.names[b];
      }
      return;
    }
    box.innerHTML = want.map(b => {
      const v = p[b] || { cards: 0, value: 0, examples: [] };
      return `<div class="panel bin-card" style="--c: var(--bin${b})">
        <div class="head"><span class="pill bin-${b}">${Wc()} ${b}</span><input class="field" data-name="${b}" value="${esc(draft.names[b])}" maxlength="40" aria-label="Name of ${W()} ${b}"></div>
        <div class="count">${v.cards.toLocaleString()} <span class="sub">cards · ${money(v.value)}</span></div>
        <div class="share"><span style="width:${(100 * v.cards / total).toFixed(1)}%"></span></div>
        <div class="ex">${v.examples.length ? "Like " + v.examples.map(esc).join(", ") : "Nothing from your collection"}</div>
        <div class="sub catch"${draft.fallback === b ? "" : " hidden"}>Catch-all: gets anything no rule takes</div>
        <div class="sub no-tray"${noTray(b) ? "" : " hidden"}>${esc(noTray(b))}</div>
      </div>`;
    }).join("");
  }
  $("binCards").oninput = e => { const i = e.target.closest("[data-name]"); if (i) { draft.names[i.dataset.name] = i.value; changed(false); } };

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
    finds: ["Good finds for decks", { deck: "", kinds: ["missing", "nicer", "swap"] }, "Play"],
    wishlist: ["On my wishlist", {}, "Play"], edhrec: ["EDHREC rank", { max: 1000 }, "Play"], gc: ["Game Changer", {}, "Play"],
  };
  const NEEDS_LIST = new Set(["identity", "type", "typeline", "mv", "format", "text", "edhrec", "gc"]);
  const FINDS = { missing: "missing from the deck", nicer: "nicer copy", swap: "better card to swap in" };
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
  const binOptions = sel => shownBins().map(b => opt(b, `${Wc()} ${b} · ${draft.names[b]}`, sel)).join("");
  const num = (k, v, ph, step = 1) => `<input class="field" type="number" min="0" step="${step}" data-c="${k}" placeholder="${ph}" value="${v ?? ""}">`;
  const chips = (k, list, have, label = x => x, dot) => `<span class="chips">${list.map(x => `<button type="button" class="chip" data-chip="${k}" data-v="${esc(x)}" aria-pressed="${have.includes(x)}">${dot ? `<i style="background:var(--mana-${x})"></i>` : ""}${esc(label(x))}</button>`).join("")}</span>`;
  const colorChips = c => chips("colors", ["W", "U", "B", "R", "G", "C"].concat(c.mode === "group" || c.mode === "any" ? ["M"] : []), c.colors, x => COLOR_NAMES[x], true);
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
      case "price": return `price ${n}${range(c.min, c.max, window.sortrSymbol || "$", "to under")}`;
      case "noprice": return c.not ? "has a price" : "has no price";
      case "foil": return c.not ? "not foil" : "foil";
      case "copies": return `${n}copy ${(c.over ?? 4) + 1} or later`;
      case "type": return c.types.length ? `${n}${list(c.types, c.mode === "all" ? "and" : "or")}` : "any type";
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
      case "finds": return `${n}${list(c.kinds.map(k => FINDS[k])) || "nothing picked"} for ${c.deck ? deckName(c.deck) : "one of my decks"}`;
      case "wishlist": return `${n}on my wishlist`;
      case "edhrec": return `${n}top ${c.max} on EDHREC`;
      case "gc": return `${n}a Game Changer`;
    }
    return c.f;
  }
  const sayRule = r => r.conds.length ? r.conds.map(c => `<b>${esc(say(c))}</b>`).join(r.match === "any" ? " or " : " and ") : "<b>every card</b>";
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
  function renderRules() {
    const hits = info.rule_hits || [], under = shadowed();
    const held = Object.fromEntries((info.held_back || []).map(h => [h.rule, h]));
    const owned = Object.values(info.preview || {}).reduce((n, b) => n + (b.cards || 0), 0);
    $("rules").innerHTML = draft.rules.length ? draft.rules.map((r, i) => `<div class="rule2${r.on ? "" : " off"}" data-i="${i}" style="--c: var(--bin${r.bin})">
      <div class="r-head">
        <span class="no">${i + 1}</span>
        <label class="switch" title="Turn this rule on or off"><input type="checkbox" data-on${r.on ? " checked" : ""}><span></span></label>
        <span class="r-goto">→ <select class="field" data-k="bin" aria-label="Bin">${binOptions(r.bin)}</select></span>
        <span class="hits">${r.on ? `${(hits[i] || 0).toLocaleString()} of your cards` : "Off"}</span>
        <span class="tools">
          <button class="icon-btn" data-move="-1" aria-label="Move up"${i ? "" : " disabled"}><svg><use href="#i-up"/></svg></button>
          <button class="icon-btn" data-move="1" aria-label="Move down"${i < draft.rules.length - 1 ? "" : " disabled"}><svg><use href="#i-down"/></svg></button>
          <button class="icon-btn" data-dup aria-label="Copy rule"><svg><use href="#i-copy"/></svg></button>
          <button class="icon-btn" data-del aria-label="Delete rule"><svg><use href="#i-trash"/></svg></button>
        </span>
      </div>
      <div class="r-say">${sayRule(r)} <span>→ ${W()} ${r.bin}</span></div>
      ${under[i] ? `<div class="r-warn"><b>This rule never gets a card.</b> The price rules above it take every card that has a price first: rules are checked from the top. <button type="button" class="btn" data-top>Move it to the top</button></div>`
        : r.on && impossible(r) ? `<div class="r-warn"><b>This rule never gets a card.</b> It asks for cards that are ${esc(impossible(r))} at the same time, and no card is both. To catch either kind, set the card type to <b>any of</b>. <button type="button" class="btn" data-anyof>Change it to any of</button></div>`
        : r.on && owned && !hits[i] ? `<div class="r-note">None of your ${owned.toLocaleString()} cards fit this rule. If that's not what you meant, check “any” and “all” here.</div>` : ""}
      ${held[i + 1] ? `<div class="r-warn"><span><b>${esc(held[i + 1].names.join(", "))}${held[i + 1].cards > held[i + 1].names.length ? ` and ${held[i + 1].cards - held[i + 1].names.length} more` : ""}</b> go to the catch-all: your decks play them, this rule leaves deck cards out, and no other rule takes them.</span> <button type="button" class="btn" data-unhold>Fill my decks with them</button></div>` : ""}
      ${r.conds.length > 1 ? `<div class="r-match">Cards that match
        <span class="seg"><button type="button" data-match="all" aria-pressed="${r.match !== "any"}">all</button><button type="button" data-match="any" aria-pressed="${r.match === "any"}">any</button></span>
        of these</div>` : ""}
      <div class="conds2">${r.conds.length ? r.conds.map((c, j) => `<div class="cond2${c.not ? " is-not" : ""}" data-j="${j}">
          <button type="button" class="not-btn" data-not aria-pressed="${!!c.not}" title="Turn this condition around">NOT</button>
          <span class="what">${esc(FIELDS[c.f][0])}</span>${editor(c)}
          <button class="icon-btn del" data-cdel aria-label="Remove condition"><svg><use href="#i-x"/></svg></button></div>`).join("")
        : `<div class="every">No conditions: every card that gets this far goes here.</div>`}</div>
      <div class="add-cond"><select class="field" data-add aria-label="Add a condition"><option value="">+ Add a condition…</option>${groups()}</select></div>
    </div>`).join("") : '<p class="sub">No rules: every card goes to the catch-all bin.</p>';
    $("fallback").innerHTML = binOptions(draft.fallback);
    renderFactsNote();
  }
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
  const sayAgain = t => { const row = t.closest(".rule2"), r = ruleAt(t); row.querySelector(".r-say").innerHTML = `${sayRule(r)} <span>→ ${W()} ${r.bin}</span>`; };
  $("rules").onchange = e => {
    const t = e.target;
    if (t.dataset.k === "bin") { ruleAt(t).bin = +t.value; changed(true); return; }
    if (t.hasAttribute("data-on")) { ruleAt(t).on = t.checked; changed(true); return; }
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
    const chip = t.closest("[data-chip]"), not = t.closest("[data-not]"), match = t.closest("[data-match]");
    const move = t.closest("[data-move]"), del = t.closest("[data-del]"), dup = t.closest("[data-dup]"), cdel = t.closest("[data-cdel]");
    if (chip) {
      const c = condAt(chip), k = chip.dataset.chip, v = chip.dataset.v;
      c[k] = c[k].includes(v) ? c[k].filter(x => x !== v) : [...c[k], v];
    } else if (t.closest("[data-fill]")) { const c = condAt(t); if (c.fill) delete c.fill; else c.fill = true; }
    else if (t.closest("[data-unhold]")) {
      const h = (info.held_back || []).find(x => x.rule === i + 1); if (!h) return;
      draft.rules.splice(i, 1, ...clone(h.fix));
    } else if (not) { const c = condAt(not); c.not = !c.not; delete c.fill; }
    else if (match) r.match = match.dataset.match;
    else if (cdel) r.conds.splice(+cdel.closest(".cond2").dataset.j, 1);
    else if (t.closest("[data-top]")) draft.rules.unshift(draft.rules.splice(i, 1)[0]);
    else if (t.closest("[data-anyof]")) r.conds.forEach(c => { if (!c.not && c.f === "type" && c.mode === "all" && clash(c.types)) c.mode = "any"; });
    else if (move) { const j = i + +move.dataset.move; [draft.rules[i], draft.rules[j]] = [draft.rules[j], draft.rules[i]]; }
    else if (dup) draft.rules.splice(i + 1, 0, clone(r));
    else if (del) draft.rules.splice(i, 1);
    else return;
    changed(true);
  };
  $("addRule").onclick = () => {
    const free = trays().find(b => !draft.rules.some(r => r.bin === b)) ?? trays()[0];
    draft.rules.push({ bin: free, match: "all", on: true, conds: [{ f: "type", not: false, ...clone(FIELDS.type[1]) }] });
    changed(true);
    setTimeout(() => { const all = $("rules").querySelectorAll(".rule2"); all[all.length - 1]?.scrollIntoView({ behavior: "smooth", block: "center" }); }, 50);
  };
  // The cards worth keeping out for your decks, in a bin of their own. First, or a rule like
  // "in one of my decks" would take them before it.
  $("addFinds").onclick = () => {
    const free = trays().find(b => !draft.rules.some(r => r.bin === b)) ?? trays()[0];
    draft.rules.unshift({ bin: free, match: "all", on: true, conds: [{ f: "finds", not: false, ...clone(FIELDS.finds[1]) }] });
    changed(true);
    setTimeout(() => $("rules").querySelector(".rule2")?.scrollIntoView({ behavior: "smooth", block: "center" }), 50);
  };
  $("fallback").onchange = () => { draft.fallback = +$("fallback").value; changed(true); };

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

  // ---------- bin names left over from a ready-made setup ----------
  function renderNames() {
    const better = Object.entries(info.better_names || {}), n = $("namesNote");
    n.hidden = !better.length;
    if (better.length) n.innerHTML = `<span>${better.length === 1 ? "A bin still has a name" : "Some bins still have names"} from an older setup: ${better.map(([b, name]) => `bin ${b} “${esc(draft.names[b])}” could be <b>${esc(name)}</b>`).join(", ")}.</span>
      <button type="button" class="btn ghost" id="useNames">Use ${better.length === 1 ? "that name" : "those names"}</button>`;
    if (better.length) $("useNames").onclick = () => { for (const [b, name] of better) draft.names[b] = name; changed(true); };
  }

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
        <div class="fill-foot"><span class="sub">${full ? "Full. The rest go by your next rules" : `Still needs ${shown}${left.length > 8 ? ` and ${left.length - 8} more` : ""}`}</span>
          ${full ? "" : `<button type="button" class="btn ghost" data-deck="${esc(d.deck)}" data-full="1">It has them all</button>`}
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
    if (!b.dataset.full && !confirm("Start this deck's count again from 0?")) return;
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
    if (rerender) renderRules();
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
    $("saveNote").textContent = d ? "Not saved yet. The counts above show what would happen."
      : piles() ? (info.custom ? "These are your saved piles." : "You're following the sorter's bins. Change anything and save to make piles of your own.")
        : info.custom ? "These are your saved rules." : "Using the starting price bins.";
  }
  // ---------- where each bin is (the Mault sorter, seen from above) ----------
  // Nic (2026-12-14): "a visual representation of what number is the bins". The machine
  // says which model it is and which bins its built modules have (/api/machine).
  if (!document.documentElement.classList.contains("lacks-machine")) api("/api/machine").then(js => { machineInfo = js; if (draft) render(); }).catch(() => {});
  const SIDES = { 1: [1, "left"], 2: [1, "right"], 3: [2, "left"], 4: [2, "right"], 5: [null, "end"] };
  function renderMap() {
    const box = $("binMap"), m = machineInfo;
    if (piles() || !m || m.model !== "mault" || !Array.isArray(m.bins) || !m.bins.length) { box.hidden = true; return; }
    const built = m.bins.filter(b => SIDES[b]);
    const modules = Math.max(1, ...built.map(b => SIDES[b][0] || 0));
    const unread = info.fallback_tray;
    const bin = b => {
      if (!built.includes(b)) return `<div class="spot gap"></div>`;
      const notes = [b === draft.fallback || (b === unread && !trays().includes(draft.fallback)) ? "catch-all" : "", draft.wanted.on && draft.wanted.bin === b ? "wanted cards" : "",
                     used(b) || b === unread ? "" : "no rule sends cards here"].filter(Boolean);
      return `<div class="spot bin" style="--c: var(--bin${b})"><span class="no">Bin ${b}${b === 5 ? " (end)" : ""}</span>
        <span class="nm">${esc(draft.names[b] || "")}</span>${notes.length ? `<span class="tag">${notes.join(" · ")}</span>` : ""}</div>`;
    };
    let cells = `<div class="spot gap"></div><div class="spot part">Hopper</div><div class="spot gap"></div>
      <div class="spot gap"></div><div class="spot arrow" aria-hidden="true">↓</div><div class="spot gap"></div>`;
    for (let mod = 1; mod <= modules; mod++) {
      const left = mod === 1 ? 1 : 3, right = mod === 1 ? 2 : 4;
      cells += `${bin(left)}<div class="spot part">◀ Module ${mod} ▶${mod === 1 ? '<span class="sub">camera reads here</span>' : ""}</div>${bin(right)}`;
      cells += `<div class="spot gap"></div><div class="spot arrow" aria-hidden="true">↓</div><div class="spot gap"></div>`;
    }
    cells += `<div class="spot gap"></div>${bin(5)}<div class="spot gap"></div>`;
    box.innerHTML = `<div class="map-title"><h3>Where each bin is</h3>
      <span class="sub">Seen from above, standing at the hopper and looking down the machine</span></div>
      <div class="map">${cells}</div>
      <div class="sub map-note">Bin 5 is straight through, past the last module. Not sure which side is which on yours? Press Bin 1 on the Machine page and watch where the card goes.</div>`;
    box.hidden = false;
  }

  function render() {
    renderPresets(); renderBins(); renderNames(); renderMap(); renderWanted();
    // Don't rebuild the rule rows while someone is typing in them (it would lose the cursor):
    // only the counts change.
    const typing = $("rules").contains(document.activeElement) && /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (!typing) renderRules();
    else {
      const hits = info.rule_hits || [];
      $("rules").querySelectorAll(".rule2").forEach((row, i) => { const r = draft.rules[i]; row.querySelector(".hits").textContent = r && r.on ? `${(hits[i] || 0).toLocaleString()} of your cards` : "Off"; });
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
  $("undoBtn").onclick = () => { draft = clone(saved); renderRules(); renderWanted(true); changed(false); };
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
      saved = null; $("binCards").innerHTML = "";
      take(js, { isSaved: true }); renderWanted(true); loadFill(); checkRun();
      if (draft.wanted.on) window.SortRFold?.open($("wantedPanel"));   // in use: in view
      $("setups").open = !js.custom;     // first time here: the ready-made setups are the way in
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
