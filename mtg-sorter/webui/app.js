// MTG Scanner page: polls the scanner's state and renders it.
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = v => v == null ? "No price" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  // Bin names come from the Bins page (state.bin_names); these are the defaults until it answers.
  let BIN_NAMES = { 0: "Unknown", 1: "Bulk", 2: "$1–10", 3: "$10+" };
  let BIN_WORD = "Bin";
  let state = null, shownId = null, toastT;
  // This page's own scanner, once its device becomes a camera: a token the page made up,
  // which names that scanner in every request (and the name typed as "who's scanning").
  // `want`: the person turned this device's camera on and hasn't pressed Stop, so the page
  // brings the camera back by itself whenever the phone pauses it (screen lock, app switch).
  const device = { on: false, want: false, stream: null, token: null, facing: "environment", torch: false, who: "",
    name: /Mobi|Android|iPhone|iPad/.test(navigator.userAgent) ? "Phone camera" : "Computer camera" };
  try { device.token = sessionStorage.getItem("mtg-cam-token"); device.who = localStorage.getItem("mtg-scanner-who") || ""; } catch (e) {}
  // "Cards go into" for this device's scans (an admin's pick, kept on this device; "" = your own).
  try { device.scanFor = localStorage.getItem("mtg-scan-for") || ""; } catch (e) { device.scanFor = ""; }
  let deviceFor = null;
  // The camera picked in the camera menu (a phone used as a laptop's webcam, say), kept for next time.
  try { device.camId = localStorage.getItem("mtg-cam-id") || ""; } catch (e) { device.camId = ""; }
  if (!device.token) {
    device.token = (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now());
    try { sessionStorage.setItem("mtg-cam-token", device.token); } catch (e) {}
  }
  // Set an element's HTML only when it changed. The state arrives several times a second,
  // and rebuilding unchanged rows restarts their animations and reloads their pictures.
  const setHTML = (el, html) => { if (el._html !== html) { el._html = html; el.innerHTML = html; } };

  function toast(msg) {
    const t = $("toast"); $("toastText").textContent = msg;
    t.hidden = true; void t.offsetWidth; t.hidden = false;   // restart the slide-in
    clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 2200);
    speak(msg);
  }
  // Screen readers read out what lands in #toastLive (always in the page, never shown).
  // Emptied first, so the same message twice is read twice.
  function speak(msg) {
    const live = $("toastLive"); if (!live) return;
    live.textContent = "";
    requestAnimationFrame(() => { live.textContent = msg; });
  }

  // Every request names this page's scanner (see "this device's camera" below). Until the
  // device scans, that name is unknown to the app and the machine's scanner answers.
  const scannerHeaders = () => ({ "X-Scanner": device.token });
  // A failed request throws an Error with the app's own words (err.status: its HTTP status).
  // A button whose request fails says why in a toast (see "unhandledrejection" below).
  async function api(path, body) {
    let r;
    try {
      r = await fetch(path, body === undefined ? { headers: scannerHeaders() }
        : { method: "POST", headers: { "Content-Type": "application/json", ...scannerHeaders() }, body: JSON.stringify(body) });
    } catch (e) {
      const err = new Error("Can't reach the scanner. Check the connection and try again");
      err.status = 0; err.fromApi = true; throw err;
    }
    if (r.status === 401) { location.href = "/lock?next=/scan"; throw new Error("Locked"); }   // the PIN lock (Settings page)
    const js = await r.json().catch(() => null);
    if (!r.ok) {
      const err = new Error(js?.error || `Something went wrong (error ${r.status}). Try again`);
      err.status = r.status; err.fromApi = true; throw err;
    }
    return js;
  }
  window.addEventListener("unhandledrejection", ev => {
    if (ev.reason?.fromApi) { ev.preventDefault(); toast(ev.reason.message); }
  });

  // ---------- look (saved in this browser, and to your account by prefs.js) ----------
  const LOOK_KEY = "mtg-scanner-look";
  const ACCENTS = [
    ["Aether", "#7c5cff"], ["Ember", "#e8772e"], ["Plains", "#d6a93c"], ["Island", "#3b8eea"], ["Swamp", "#9a6bdc"],
    ["Mountain", "#e5484d"], ["Forest", "#2fa66a"], ["Teal", "#14b8a6"], ["Rose", "#ec4899"],
  ];
  const FONTS = {
    sans: '"Inter Var", "Inter", "Segoe UI Variable Text", "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, "Helvetica Neue", Arial, sans-serif',
    rounded: 'ui-rounded, "SF Pro Rounded", "Nunito", "Quicksand", "Varela Round", "Segoe UI Variable Text", "Segoe UI", sans-serif',
    serif: '"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, "Times New Roman", serif',
    mono: 'ui-monospace, "Cascadia Code", "SF Mono", Menlo, Consolas, monospace',
  };
  const DEFAULT_LOOK = {
    v: 2, theme: "system", accent: "#7c5cff", bins: ["#6b7280", "#8b93a1", "#22b3a3", "#f2a93b"],
    layout: "left", density: "cozy", font: "sans", size: 15, radius: 18,
    glow: true, finder: true, shine: true, stats: true, source: true, pocket: true, match: true, time: true, keys: true, motion: true,
  };
  const SWITCHES = ["glow", "finder", "shine", "stats", "source", "pocket", "match", "time", "keys", "motion"];

  let look = { ...DEFAULT_LOOK };
  try {
    const saved = JSON.parse(localStorage.getItem(LOOK_KEY) || "{}") || {};
    // Saved before SortR with the old defaults (Ember orange, 16 px corners): take the new ones (see look.js).
    if (!saved.v) {
      if ((saved.accent || "").toLowerCase() === "#e8772e") delete saved.accent;
      if (saved.radius === 16) delete saved.radius;
      if (JSON.stringify(saved.bins) === JSON.stringify(["#6b7280", "#8b93a1", "#2bb3a3", "#d6a93c"])) delete saved.bins;
      delete saved.v;
    }
    look = { ...DEFAULT_LOOK, ...saved, v: 2 };
  } catch (e) {}
  // The light/dark button in the top bar changes the theme without going through this panel.
  window.addEventListener("mtg-look", e => { if (e.detail?.theme) { look.theme = e.detail.theme; syncControls(); } });

  // Dark text on light colors, white text on dark ones.
  function onColor(hex) {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
    const L = .2126 * r + .7152 * g + .0722 * b;   // whichever ink reads better on it (WCAG contrast)
    return 1.05 / (L + .05) >= (L + .05) / (.0069 + .05) ? "#ffffff" : "#121417";
  }

  function applyLook() {
    const root = document.documentElement, css = root.style;
    root.dataset.theme = look.theme;
    root.dataset.layout = look.layout;
    root.dataset.density = look.density;
    css.setProperty("--accent", look.accent);
    css.setProperty("--on-accent", onColor(look.accent));
    look.bins.forEach((c, i) => { css.setProperty(`--bin${i}`, c); css.setProperty(`--on-bin${i}`, onColor(c)); });
    css.setProperty("--font", FONTS[look.font] || FONTS.sans);
    css.setProperty("--radius", look.radius + "px");
    css.fontSize = look.size + "px";
    for (const k of SWITCHES) root.classList.toggle("no-" + k, !look[k]);
    try { localStorage.setItem(LOOK_KEY, JSON.stringify(look)); } catch (e) {}
    syncControls();
    moveTabIndicator();
    if (state) drawOutlines(state);     // the outlines follow the accent color
  }

  function syncControls() {
    for (const seg of document.querySelectorAll(".drawer .seg"))
      for (const b of seg.children) b.setAttribute("aria-pressed", look[seg.dataset.key] === b.dataset.v);
    for (const s of document.querySelectorAll(".swatch")) s.setAttribute("aria-pressed", s.dataset.c.toLowerCase() === look.accent.toLowerCase());
    $("accentCustom").value = look.accent;
    for (const inp of document.querySelectorAll("#binColors input")) inp.value = look.bins[inp.dataset.bin];
    for (const inp of document.querySelectorAll('.switch input')) inp.checked = !!look[inp.dataset.key];
    for (const inp of document.querySelectorAll('.slider input')) inp.value = look[inp.dataset.key];
    $("sizeOut").textContent = look.size + "px";
    $("radiusOut").textContent = look.radius + "px";
  }

  function buildControls() {
    $("accentSwatches").innerHTML = ACCENTS.map(([name, c]) =>
      `<button class="swatch" style="--c:${c}" data-c="${c}" title="${name}" aria-label="${name}"></button>`).join("");
    $("binColors").innerHTML = [3, 2, 1, 0].map(i =>
      `<label><span><span class="pill bin-${i}">Bin ${i}</span>${BIN_NAMES[i]}</span><input type="color" data-bin="${i}"></label>`).join("");

    $("accentSwatches").onclick = e => { const s = e.target.closest(".swatch"); if (s) { look.accent = s.dataset.c; applyLook(); } };
    $("accentCustom").oninput = e => { look.accent = e.target.value; applyLook(); };
    $("binColors").oninput = e => { const i = e.target.dataset.bin; if (i != null) { look.bins = [...look.bins]; look.bins[i] = e.target.value; applyLook(); } };
    for (const seg of document.querySelectorAll(".drawer .seg"))
      seg.onclick = e => { const b = e.target.closest("button"); if (b) { look[seg.dataset.key] = b.dataset.v; applyLook(); } };
    for (const inp of document.querySelectorAll(".switch input"))
      inp.onchange = () => { look[inp.dataset.key] = inp.checked; applyLook(); };
    for (const inp of document.querySelectorAll(".slider input"))
      inp.oninput = () => { look[inp.dataset.key] = +inp.value; applyLook(); };
    $("resetLook").onclick = () => { look = { ...DEFAULT_LOOK }; applyLook(); toast("Look reset"); };
  }

  const drawerOpen = () => $("drawer").classList.contains("open");
  function setDrawer(open) {
    $("drawer").classList.toggle("open", open);
    $("drawer").setAttribute("aria-hidden", !open);
    $("scrim").hidden = !open;
    if (open) $("closeLook").focus(); else $("lookBtn").focus();
  }
  $("lookBtn").onclick = () => setDrawer(true);
  $("closeLook").onclick = $("scrim").onclick = () => setDrawer(false);

  // ---------- live ----------
  const STATUS = { starting: "Starting camera…", waiting: "No camera connected", paused: "Camera paused", looking: "Looking for cards", recognizing: "Recognizing…", locked: "Cards recognized", unknown: "Not recognized" };
  let selected = null;     // the card shown big: its track id
  let editing = false, drag = null;   // Slots mode: drawing boxes on the picture, and the box being dragged
  let cropping = false;               // drawing the crop box (the part of the picture to keep)

  function selectedCard(s) {
    const cards = s.cards;
    let c = cards.find(x => x.track === selected);
    if (!c) { c = cards.find(x => x.card) || cards[0] || null; selected = c ? c.track : null; }
    return c;
  }

  // Each card's outline and number over the camera picture, and in Slots mode the
  // slots too. The scanner gives corners as fractions of the frame; with the SVG's
  // viewBox set to the frame and "meet" fitting it like object-fit: contain fits the
  // picture, they land on the cards at any page size. Badges are sized in screen
  // pixels, then converted (k = frame pixels per screen pixel).
  function drawOutlines(s) {
    const svg = $("overlay"), { w, h } = s.frame, box = svg.parentElement;
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    const shown = Math.min(box.clientWidth, box.clientHeight * w / h) || w;   // the picture's width on screen
    const k = w / shown;
    const f = v => v.toFixed(1);
    const badge = (x, y, n, r) => `<circle cx="${f(x)}" cy="${f(y)}" r="${f(r * k)}" vector-effect="non-scaling-stroke"/><text x="${f(x)}" y="${f(y)}" font-size="${f(14 * k)}">${n}</text>`;
    const dashes = `stroke-dasharray="${f(8 * k)} ${f(6 * k)}"`;
    const taken = new Set(s.cards.map(x => x.number));
    const slots = s.mode !== "slots" ? "" : s.slots.map((sl, i) => {
      if (taken.has(i + 1) && !editing) return "";      // the card in it shows its own outline
      const x0 = sl[0] * w, y0 = sl[1] * h, x1 = sl[2] * w, y1 = sl[3] * h;
      const del = !editing ? "" : `<g class="del" data-del="${i}" transform="translate(${f(x1)} ${f(y0)}) scale(${k.toFixed(3)})"><circle r="9"/><path d="M-3.5 -3.5 3.5 3.5M3.5 -3.5 -3.5 3.5" vector-effect="non-scaling-stroke"/></g>`;
      return `<g class="slot"><rect x="${f(x0)}" y="${f(y0)}" width="${f(x1 - x0)}" height="${f(y1 - y0)}" vector-effect="non-scaling-stroke" ${dashes}/>${badge((x0 + x1) / 2, (y0 + y1) / 2, i + 1, 11)}${del}</g>`;
    }).join("");
    const cards = s.cards.map(x => {
      const pts = x.corners.map(([cx, cy]) => [cx * w, cy * h]);
      const mx = pts.reduce((a, p) => a + p[0], 0) / pts.length, my = pts.reduce((a, p) => a + p[1], 0) / pts.length;
      const cls = `card-outline s-${x.status}${x.saved ? " saved" : ""}${x.track === selected ? " sel" : ""}`;
      return `<g class="${cls}" data-track="${x.track}"><polygon points="${pts.map(p => f(p[0]) + "," + f(p[1])).join(" ")}" vector-effect="non-scaling-stroke"/>${badge(mx, my, x.number, 13)}</g>`;
    }).join("");
    let drawing = "";
    if (drag) {
      const [ax, ay] = drag.from, [bx, by] = drag.to;
      drawing = `<rect class="drawing" x="${f(Math.min(ax, bx) * w)}" y="${f(Math.min(ay, by) * h)}" width="${f(Math.abs(bx - ax) * w)}" height="${f(Math.abs(by - ay) * h)}" vector-effect="non-scaling-stroke" ${dashes}/>`;
    }
    setHTML(svg, slots + cards + drawing);
    localView(s);
  }

  const pocketShort = c => { const p = look.pocket && POCKET.short(c); return p ? " · " + p : ""; };
  POCKET.changed = () => { if (state) render(state); if (photoResults.length) renderPhotos(); };
  let sessionOrder = "new", topCards = null;     // the session list: newest first, or the most valuable
  function render(s) {
    const prevStatus = state?.status;
    state = s;
    if (s.bin_names) BIN_NAMES = s.bin_names;
    BIN_WORD = s.piles ? "Pile" : "Bin";   // your own piles for hand scans (the Bins page), or the sorter's bins
    $("meta").classList.remove("down");
    $("metaText").textContent = `${s.db_count.toLocaleString()} cards` + (s.learned ? ` + ${s.learned.toLocaleString()} learned` : "") + ` · ${s.prices}`;
    const others = (s.scanners || []).map(o => o.owner || o.name);
    $("othersScanning").hidden = !others.length;
    $("othersScanning").textContent = others.length ? `Also scanning: ${others.join(", ")}` : "";
    if (device.on && isPhone && s.status === "locked" && prevStatus !== "locked") { try { navigator.vibrate?.(25); } catch (e) {} }
    const st = $("camStatus");
    if (!device.on && s.camera?.pi && s.camera.error) {
      // the sorter's Pi camera, over the network, isn't working: say why (it clears by itself)
      st.textContent = `${s.camera.error} More on the Maintenance page.`; st.className = "camera-status unknown warn";
    } else { st.textContent = STATUS[s.status] || s.status; st.className = "camera-status " + s.status; }
    checkPaused(s);
    showCamera(s.status !== "waiting");
    $("noCamHint").textContent = s.on_pi
      ? "On the Pi: power off, reseat the ribbon cable (contacts facing the board at both ends), then power on. It keeps looking, so the picture appears by itself once a camera works."
      : navigator.mediaDevices ? `To scan with this ${deviceWord}'s camera, open the app at its https address (through Tailscale: see deploy/UNRAID.md).`
      : "This browser can't share its camera. Try Chrome, Safari or Firefox, at the app's https address.";
    document.querySelector(".camera").classList.toggle("locked", s.status === "locked");
    const slotsOn = s.mode === "slots";
    if (!slotsOn) editing = false;
    document.querySelector(".camera").classList.toggle("slots", slotsOn);
    $("modeBtn").setAttribute("aria-pressed", slotsOn);
    $("modeText").textContent = slotsOn ? "Slots" : "Auto";
    renderFocus(s.camera?.focus);
    renderView(s);
    keepView(s);
    $("editSlotsBtn").hidden = !slotsOn;
    $("editSlotsBtn").textContent = editing ? "Done" : "Edit slots";
    $("editSlotsBtn").setAttribute("aria-pressed", editing);
    $("clearSlotsBtn").hidden = !editing || !s.slots.length;
    $("slotHint").hidden = !editing;
    $("overlay").classList.toggle("editing", editing || cropping);

    const sel = selectedCard(s), c = sel?.card;
    drawOutlines(s);
    $("emptyCard").hidden = !!c; $("cardView").hidden = !c;
    $("whichBtn").hidden = !sel || sel.status !== "unknown";
    $("emptyText").textContent = !sel ? (!slotsOn ? "Lay cards on the table under the camera" : s.slots.length ? "Put a card in a slot" : "Draw a box around each card spot: Camera tools, then Edit slots")
      : sel.status === "unknown" ? `Card ${sel.number} isn't recognized` : `Recognizing card ${sel.number}…`;
    if (c) {
      if (shownId !== c.id) { $("cardImg").src = c.image; $("cardImg").alt = c.name; shownId = c.id; }
      $("cardArt").classList.toggle("foil", !!c.foil);
      $("cardName").textContent = c.name;
      $("cardSet").textContent = `${c.set_name} · ${c.set} #${c.number} · ${c.rarity}${c.foil ? " · foil" : ""}`;
      const pocket = look.pocket ? POCKET.line(c) : "";       // where it goes in a binder of its set
      $("cardPocket").hidden = !pocket; $("cardPocket").textContent = pocket; $("cardPocket").href = "/sets#" + encodeURIComponent(c.set);
      // With Proxies on, what it's saved as: a proxy, worth nothing to the collection
      $("cardPrice").innerHTML = esc(money(c.price)) + (s.proxy ? '<span class="proxy-tag" title="Saved as a proxy: not counted in your collection\'s value">PROXY</span>' : "");
      $("cardSource").textContent = c.price_source ? c.price_source : "";
      window.Montreal?.show($("cardMontreal"), c);  // today's prices at Face to Face Games and other Montreal stores
      const b = $("cardBin"); b.textContent = `${BIN_WORD} ${c.bin} · ${c.bin_label}`; b.className = "bin bin-" + c.bin;
      b.href = BIN_WORD === "Pile" ? "/bins#piles" : "/bins";
      const m = $("cardMatch"); m.className = "match opt-match " + (c.match || "good");
      const why = lookingFor(c) || c.find || "";
      $("cardWanted").hidden = !why; $("cardWanted").textContent = why;
      $("cardWanted").title = c.needed?.length ? `Still missing from: ${c.needed.join(", ")}` : "";
      $("cardView").classList.toggle("looked-for", !!why);
      $("cardOther").hidden = !sel.other_set;      // a card of another set than the pile's (Sets in this pile)
      m.textContent = c.match == null ? "You picked this" : c.match === "good" ? "Good match" : "Fair match: check the set";
    } else { shownId = null; window.Montreal?.show($("cardMontreal"), null); $("cardView").classList.remove("looked-for"); }

    const value = s.cards.reduce((v, x) => v + (x.card?.price || 0), 0);
    $("tableCount").textContent = s.cards.length ? s.cards.length : "";
    $("tableValue").textContent = s.cards.length ? money(value) : "";
    $("cardList").hidden = s.cards.length < 2;
    setHTML($("cardList"), s.cards.map(x => {
      const name = x.card ? esc(x.card.name) : x.status === "unknown" ? "Not recognized" : "Recognizing…";
      const sub = x.card ? `${esc(x.card.set)} #${esc(x.card.number)} · ${money(x.card.price)}${pocketShort(x.card)}` : x.status === "unknown" ? "Tell it which card" : "";
      const thumb = x.card ? `<img src="${esc(x.card.image.replace("version=grid", "version=thumb"))}" alt="" loading="lazy">` : "<i></i>";
      const end = x.saved ? '<span class="done" title="Saved"><svg><use href="#i-check"/></svg></span>'
        : x.card ? `<span class="pill bin-${x.card.bin}">${x.card.bin}</span><button class="mini" data-save="${x.track}" title="Save this card"><svg><use href="#i-check"/></svg></button>` : "";
      return `<div class="tcard s-${x.status}${x.saved ? " saved" : ""}${x.track === selected ? " sel" : ""}${tagFor(x.card) ? " wanted" : ""}" data-track="${x.track}"${tagFor(x.card) ? ` title="${esc(tagFor(x.card))}"` : ""}>
        <span class="num">${x.number}</span><span class="thumb">${thumb}</span>
        <span class="info"><b>${name}${x.other_set ? '<span class="other-tag small" title="Not one of the sets chosen for this pile">other set</span>' : ""}</b><small>${sub}</small></span>${end}</div>`;
    }).join(""));

    const save = $("saveBtn");
    const unsaved = s.cards.filter(x => x.card && !x.saved).length, saved = s.cards.filter(x => x.saved).length;
    const ready = toSave(s), guess = ready ? null : guessToSave(s, sel);
    save.disabled = !ready && !guess;
    save.classList.toggle("saved", !unsaved && saved > 0);
    save.innerHTML = !unsaved && saved ? '<svg><use href="#i-check"/></svg>All saved'
      : guess ? "Save this guess <kbd>Space</kbd>"
      : ready > 1 ? `Save all ${ready} cards <kbd>Space</kbd>` : "Save card <kbd>Space</kbd>";
    $("learnSwitch").checked = s.learn;
    showSets(s);
    showSorter(s);
    $("foilBtn").setAttribute("aria-pressed", s.foil);
    $("proxyBtn").setAttribute("aria-pressed", !!s.proxy);
    if (window.showSaving) window.showSaving();
    $("autoBtn").setAttribute("aria-pressed", s.auto);
    $("collectBtn").setAttribute("aria-pressed", s.collect);
    $("collectSwitch").checked = s.collect;
    const k = s.captures;
    $("collectInfo").textContent = s.collect
      ? `On · ${k.total + k.open} scans, ${k.labeled} confirmed` + (s.learn ? " · learning" : "")
      : "Off. Keeps each scan to train the scanner";

    const t = s.totals;
    $("statCount").textContent = t.count.toLocaleString();
    $("statValue").textContent = money(t.value);
    // the four price bins, and any other bin that got cards
    // (once the sorter dropped cards: only the bins that got some, by number)
    const got = Object.keys(t.bins).map(Number).filter(b => t.bins[b]);
    const bins = (s.session_sorter ? got.sort((a, b) => a - b) : [...new Set([3, 2, 1, 0, ...got])].sort((a, b) => b - a)).map(b => [b, t.bins[b] || 0]);
    setHTML($("binBar"), bins.map(([b, n]) => `<span class="bin-${b}" style="flex-grow:${n}"></span>`).join(""));
    setHTML($("binLegend"), bins.map(([b, n]) => `<span><i class="bin-${b}"></i>${s.session_sorter ? `${b} · ` : ""}${esc((t.labels || {})[b] || BIN_NAMES[b] || `Bin ${b}`)} <b>${n}</b></span>`).join(""));

    announce(s);
    const more = (s.session_count || s.session.length) - s.session.length;
    if (s.session_top) topCards = s.session_top;
    const list = sessionOrder === "value" ? topCards || s.session : s.session;
    const small = r => r.image ? `<img class="row-art" src="${esc(r.image.replace("version=grid", "version=thumb"))}" alt="" loading="lazy">` : '<i class="row-art"></i>';
    setHTML($("sessionRows"), (list.length ? list.map(r => `<tr${tagFor(r) ? ' class="wanted"' : ""}>
        <td class="row-card">${small(r)}${esc(r.name)}${r.foil ? '<span class="foil-tag">foil</span>' : ""}${r.proxy ? '<span class="proxy-tag">proxy</span>' : ""}${r.unsaved ? '<span class="proxy-tag" title="Read with Sort only on: not added to your collection">not saved</span>' : ""}${tagFor(r) ? `<span class="wanted-tag small">${esc(tagFor(r))}</span>` : ""}</td>
        <td>${esc(r.set)} #${esc(r.number)}</td>
        <td class="num">${money(r.price)}</td>
        <td><span class="pill bin-${r.bin}">${r.bin}<span> · ${esc(r.bin_label || BIN_NAMES[r.bin])}</span></span></td>
        <td class="num opt-time">${esc(r.time)}</td></tr>`).join("")
      : '<tr class="empty-row"><td colspan="5">No cards yet</td></tr>')
      + (more > 0 ? `<tr class="empty-row"><td colspan="5">and ${more.toLocaleString()} more this session. <b>Save this list</b> has them all.</td></tr>` : ""));
    $("undoBtn").disabled = !s.can_undo;
    $("sessionCsv").disabled = $("sessionDeck").disabled = $("sessionClear").disabled = !s.session.length;
    $("sessionUnsaved").hidden = !s.session_unsaved;
    $("sessionUnsaved").textContent = s.session_unsaved
      ? `Sort only was on for ${s.session_unsaved.toLocaleString()} of these cards: they were sorted, not added to a collection. Save this list keeps their values.` : "";
  }

  // What you're looking for a card for: a deck still missing it, the Bins page's wanted
  // list, or your wishlist. "" when nothing is.
  function lookingFor(c) {
    if (!c) return "";
    const n = c.needed || [];
    if (n.length) return `Needed for ${n[0]}${n.length > 1 ? ` +${n.length - 1} more` : ""}`;
    return c.wanted ? "On your wishlist" : "";
  }
  // The same, or what else it could do for a deck: a nicer copy, a better card to swap in.
  // (No alert for those: they come up a lot more often.)
  const tagFor = c => lookingFor(c) || c?.find || "";

  // ---------- alerts: a valuable card or a wishlist card was just saved (Settings page) ----------
  // Each saved card has a number that only goes up (seq), so two cards saved in the same
  // second are both seen.
  let lastSeq = null, bannerT;
  function announce(s) {
    const newest = Math.max(0, ...s.session.map(r => r.seq || 0));
    if (lastSeq === null) { lastSeq = newest; return; }      // the page just opened: nothing is new
    if (newest <= lastSeq) return;
    const fresh = s.session.filter(r => (r.seq || 0) > lastSeq);
    lastSeq = newest;
    const a = s.alerts || {};
    const big = a.big_card != null ? fresh.filter(r => (r.price || 0) >= a.big_card).sort((x, y) => y.price - x.price)[0] : null;
    const wish = a.wishlist ? fresh.find(r => lookingFor(r)) : null;
    const hit = wish || big;
    if (!hit) return;
    const b = $("alertBanner");
    const what = hit === wish ? `${lookingFor(hit)}!` : "Valuable card!";
    b.className = "alert-banner" + (hit === wish ? " wish" : "");
    b.innerHTML = `<img src="${esc(hit.image.replace("version=grid", "version=thumb"))}" alt=""><span>${esc(what)} ${esc(hit.name)}<small>${money(hit.price)} · ${esc(hit.set)} · ${BIN_WORD.toLowerCase()} ${hit.bin}</small></span>`;
    b.hidden = true; void b.offsetWidth; b.hidden = false;
    clearTimeout(bannerT); bannerT = setTimeout(() => b.hidden = true, 5000);
    speak(`${what} ${hit.name}, ${money(hit.price)}, ${BIN_WORD.toLowerCase()} ${hit.bin}`);
    if (a.sound) window.mtgChime?.(hit === wish ? "wish" : "big");
  }
  $("alertBanner").onclick = () => $("alertBanner").hidden = true;

  // ---------- no camera: a plain message instead of an empty picture ----------
  // The picture only streams while there's a camera, so a missing one doesn't keep a
  // connection to the Pi open for nothing.
  // With this device's own camera, the page shows its video straight from the camera
  // (no round trip) and the scanner's outlines are drawn over it.
  let camShown = null;
  // This device's camera always shows its own video, which is smooth and has no delay.
  // When its picture is turned, cropped or straightened, the page turns, crops and
  // straightens the video itself the same way (localView), so the outlines and a new crop
  // box still land where they belong. (It used to show the scanner's picture then, which
  // went to the server and back and lagged, most of all over the internet.)
  const viewChanged = v => !!(v && (v.rotate || v.crop || v.straight));
  function showCamera(on) {
    const want = !on ? "off" : !device.on ? "stream" : "local";
    if (want === camShown) return;
    camShown = want;
    document.querySelector(".camera").classList.toggle("no-cam", !on);
    $("noCamera").hidden = on;
    $("localCam").hidden = want !== "local";
    if (want === "stream") pullLive(); else { liveRun++; $("stream").removeAttribute("src"); }
    $("stream").hidden = want === "local";
  }
  // The scanner's picture, one at a time (/api/live): the next is asked for as soon as one
  // has shown, so there's only ever one on its way. On the home network it keeps up with the
  // camera; through the internet it shows fewer pictures, but never old ones. (A
  // /stream.mjpg <img> piled pictures up along a slow link and fell seconds behind.)
  let liveRun = 0;
  const wait = ms => new Promise(ok => setTimeout(ok, ms));
  async function pullLive() {
    const run = ++liveRun, img = $("stream");
    let after = -1, shown = null, fails = 0;
    while (run === liveRun && camShown === "stream") {
      if (document.hidden) { await wait(500); continue; }   // nobody's looking at this tab
      try {
        const r = await fetch("/api/live?after=" + after, { cache: "no-store" });
        if (run !== liveRun) break;
        if (!r.ok) throw new Error("camera " + r.status);
        after = Number(r.headers.get("X-Picture")) || after;
        if (r.status === 204) { await wait(300); continue; }   // no picture yet
        const url = URL.createObjectURL(await r.blob());
        if (run !== liveRun) { URL.revokeObjectURL(url); break; }
        await new Promise(ok => { img.onload = img.onerror = ok; img.src = url; });
        if (shown) URL.revokeObjectURL(shown);
        shown = url;
        if (fails) { fails = 0; if ($("camStatus").dataset.lost) { $("camStatus").textContent = ""; delete $("camStatus").dataset.lost; } }
      } catch (e) {   // the app restarted, Wi-Fi blinked: try again
        fails++;
        $("camStatus").textContent = "Reconnecting to the camera…"; $("camStatus").dataset.lost = "1";
        await wait(Math.min(3000, 500 * fails));
      }
    }
  }
  $("usePhotosBtn").onclick = () => showTab("photos");

  // ---------- this device's camera: the phone or computer scans with its own camera ----------
  // The browser opens the camera, and the page sends a picture to the scanner several
  // times a second. Browsers only allow the camera on https (or localhost).
  const isPhone = /Mobi|Android|iPhone|iPad/.test(navigator.userAgent);
  const deviceWord = isPhone ? "phone" : "computer";
  const canUseDevice = !!navigator.mediaDevices?.getUserMedia && window.isSecureContext;
  const deviceHint = canUseDevice ? "" : !navigator.mediaDevices ? "This browser can't share its camera" : "Needs an https address (see Maintenance)";
  const canvas = document.createElement("canvas"), ctx = canvas.getContext("2d", { willReadFrequently: false });
  let sendT = null;

  // Open the camera (the back one on a phone, by default) and show it in the picture box.
  // camId: a camera picked by its id (the camera menu, or the iPhone's all-lens camera).
  const isIOS = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  async function openDeviceStream(camId = device.camId || device.autoCam) {
    // 1080p at 30 a second is plenty (the scanner gets at most 1280 wide): a 4K camera
    // (a mirrorless camera used as a webcam) otherwise sends four times the pixels, which
    // the browser has to unpack every frame and makes the video stutter.
    const size = { width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 30 } };
    // A phone or laptop holds the camera while it's open: let it go before asking for another one.
    if (camId && device.stream) { device.stream.getTracks().forEach(t => t.stop()); }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: camId ? { deviceId: { exact: camId }, ...size } : { facingMode: { ideal: device.facing }, ...size } });
    } catch (e) {
      if (!camId || e.name === "NotAllowedError") throw e;
      // That camera is gone (the phone app closed, unplugged): the usual one instead.
      device.autoCam = "";
      stream = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: { facingMode: { ideal: device.facing }, ...size } });
    }
    device.stream?.getTracks().forEach(t => t.stop());
    device.stream = stream;
    const v = $("localCam"); v.srcObject = stream;
    try { await v.play(); } catch (e) {}
    const track = stream.getVideoTracks()[0];
    device.camLabel = track.label || "";
    // The phone took the camera away (screen locked, another app, a call): get it back
    // as soon as the page is in front again, instead of giving up on scanning.
    track.onended = () => { if (device.want) resumeDevice(false); };
    frameSeen = Date.now(); framesFlowed = false; watchFrames(v);
    // The picture box takes the camera's shape (a phone held upright gives a tall picture).
    fitDeviceBox();
    v.onresize = fitDeviceBox;
    // Tools that this camera supports: a light, and switching between cameras.
    const caps = track.getCapabilities?.() || {};
    $("torchBtn").hidden = !caps.torch;
    $("torchBtn").setAttribute("aria-pressed", "false"); device.torch = false;
    keepFocusing(track, caps);
    $("focusBtn").hidden = false;
    let cams = [];
    try { cams = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput"); } catch (e) {}
    const now = track.getSettings?.().deviceId || "";
    // An iPhone with two or three back lenses opens only its main one, which blurs a card
    // held closer than about 15 cm. Its "Back Dual Wide" or "Back Triple" camera switches to
    // the close-up lens by itself, so that one is used (unless a camera was picked by hand).
    if (isIOS && !device.camId && !device.autoCam && device.facing === "environment" && !device.triedAuto) {
      device.triedAuto = true;
      const all = [/back triple/i, /back dual wide/i, /back dual/i]
        .map(re => cams.find(c => re.test(c.label))).find(Boolean);
      if (all && all.deviceId !== now) {
        device.autoCam = all.deviceId;
        try { await openDeviceStream(all.deviceId); return; } catch (e) { device.autoCam = ""; }
      }
    }
    device.cams = cams.filter(c => c.deviceId);
    device.camNow = device.cams.some(c => c.deviceId === now) ? now : (device.camId || device.autoCam || now);
    $("flipCamBtn").hidden = cams.length < 2;
  }
  // Keep the camera focusing by itself, where the browser lets the page ask (Chrome on
  // Android does; an iPhone always focuses by itself and doesn't let the page ask).
  function keepFocusing(track, caps) {
    const modes = caps.focusMode || [];
    if (modes.includes("continuous")) track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  }
  // The Focus button: focus on the middle of the picture again. Where the page can't steer
  // the focus (an iPhone), opening the camera again makes it focus afresh.
  $("focusBtn").onclick = async () => {
    const track = device.stream?.getVideoTracks()[0]; if (!track) return;
    const caps = track.getCapabilities?.() || {}, modes = caps.focusMode || [];
    toast("Focusing…");
    try {
      if (modes.includes("single-shot") || caps.pointsOfInterest) {
        const ask = {};
        if (caps.pointsOfInterest) ask.pointsOfInterest = [{ x: 0.5, y: 0.5 }];
        if (modes.includes("single-shot")) ask.focusMode = "single-shot";
        await track.applyConstraints({ advanced: [ask] });
        setTimeout(() => keepFocusing(track, caps), 1500);
      } else {
        await openDeviceStream();
      }
    } catch (e) { toast("This camera can't be focused from here"); }
  };
  function fitDeviceBox() {
    const v = $("localCam"), box = document.querySelector(".camera");
    const f = state?.frame, turned = viewChanged(state?.view) && f && f.w > 1 && f.h > 1;
    // the box takes the shape of the picture the scanner sees (after a crop, say)
    if (device.on && turned) box.style.aspectRatio = `${f.w} / ${f.h}`;
    else if (device.on && v.videoWidth && v.videoHeight) box.style.aspectRatio = `${v.videoWidth} / ${v.videoHeight}`;
    else box.style.aspectRatio = "";
    if (state) drawOutlines(state);
  }

  // The video turned, cropped and straightened on this device just as the scanner does it
  // to the pictures it gets (view.py: turn, then crop, then the straighten warp), as one
  // CSS perspective transform, so the browser does it on the graphics card every frame.
  // The matrix takes a point in the video's own pixels to a point in the box on screen.
  const mul = (a, b) => [0, 1, 2].flatMap(r => [0, 1, 2].map(c => a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c]));
  function viewMatrix(view, vw, vh, fw, fh, bw, bh) {
    let m = [1, 0, 0, 0, 1, 0, 0, 0, 1], w = vw, h = vh;
    const r = view.rotate || 0;   // clockwise, as cv2.rotate
    if (r === 90) { m = [0, -1, vh, 1, 0, 0, 0, 0, 1]; w = vh; h = vw; }
    else if (r === 180) m = [-1, 0, vw, 0, -1, vh, 0, 0, 1];
    else if (r === 270) { m = [0, 1, 0, -1, 0, vw, 0, 0, 1]; w = vh; h = vw; }
    const [x0, y0, x1, y1] = view.crop || [0, 0, 1, 1];
    const cw = (x1 - x0) * w, ch = (y1 - y0) * h;
    m = mul([1, 0, -x0 * w, 0, 1, -y0 * h, 0, 0, 1], m);    // crop
    m = mul([fw / cw, 0, 0, 0, fh / ch, 0, 0, 0, 1], m);     // to the scanner's picture size
    const warp = view.warp;
    if (warp && warp.m?.length === 9 && warp.size) {          // straighten, scaled to this size
      const sx = fw / warp.size[0], sy = fh / warp.size[1];
      m = mul([sx, 0, 0, 0, sy, 0, 0, 0, 1], mul(warp.m, mul([1 / sx, 0, 0, 0, 1 / sy, 0, 0, 0, 1], m)));
    }
    const k = Math.min(bw / fw, bh / fh);                    // fit in the box, as the outlines do
    return mul([k, 0, (bw - fw * k) / 2, 0, k, (bh - fh * k) / 2, 0, 0, 1], m);
  }
  let localViewKey = "";
  function localView(s) {
    const v = $("localCam"), box = v.parentElement, f = s?.frame;
    const on = device.on && viewChanged(s?.view) && f && f.w > 1 && f.h > 1 && v.videoWidth && v.videoHeight;
    if (!on) {
      if (!localViewKey) return;
      localViewKey = ""; v.classList.remove("turned");
      v.style.width = v.style.height = v.style.transform = "";
      fitDeviceBox();   // back to the camera's own shape
      return;
    }
    box.style.aspectRatio = `${f.w} / ${f.h}`;   // the shape of the scanner's picture
    const bw = box.clientWidth, bh = box.clientHeight;
    const key = JSON.stringify([s.view.rotate, s.view.crop, s.view.warp, f.w, f.h, v.videoWidth, v.videoHeight, bw, bh]);
    if (key === localViewKey) return;
    localViewKey = key;
    v.classList.add("turned");
    const [a, b, c, d, e, g, p, q, i] = viewMatrix(s.view, v.videoWidth, v.videoHeight, f.w, f.h, bw, bh);
    v.style.width = v.videoWidth + "px"; v.style.height = v.videoHeight + "px";
    v.style.transform = `matrix3d(${[a, d, 0, p, b, e, 0, q, 0, 0, 1, 0, c, g, 0, i].map(x => +x.toFixed(9)).join(",")})`;
  }
  new ResizeObserver(() => { if (state) localView(state); }).observe(document.querySelector(".camera"));

  async function startDeviceCamera() {
    if (device.on) return true;
    if (!canUseDevice) { toast(deviceHint); return false; }
    $("camStatus").textContent = `Opening this ${deviceWord}'s camera…`;
    try {
      await openDeviceStream();
    } catch (e) {
      toast(e.name === "NotAllowedError" ? "Camera permission was refused" : `Couldn't open this ${deviceWord}'s camera`);
      return false;
    }
    device.on = device.want = true; camIndex = "browser";
    window.MTGWake?.start();   // the screen stays on while this phone scans
    showDeviceTools();
    device.who = $("whoInput").value.trim().slice(0, 40);
    try { localStorage.setItem("mtg-scanner-who", device.who); } catch (e) {}
    $("camStatus").textContent = "Handing the camera to the scanner…";
    try { render(await claimScanner()); }
    catch (e) { stopDeviceCamera(false); toast(e.status === 403 ? e.message : "Couldn't hand the camera to the scanner. Check the connection and try again"); return false; }
    camsLoadedAt = Date.now(); loadCameras();   // the menu now shows this device as the camera
    sendFrame();
    toast(device.who ? `Scanning as ${device.who}` : `Scanning with this ${deviceWord}'s camera`);
    return true;
  }

  // Switch camera: the next one this phone or computer has (a phone has its back and
  // front ones, and an iPhone a few back ones; a laptop its own and a phone used as a
  // webcam). The one picked is kept for next time.
  $("flipCamBtn").onclick = async () => {
    const cams = device.cams || [];
    if (cams.length < 2) {
      device.facing = device.facing === "environment" ? "user" : "environment";
      try { await openDeviceStream(""); restoreView(); } catch (e) { toast("Couldn't switch camera"); }
      return;
    }
    const at = cams.findIndex(c => c.deviceId === device.camNow);
    const next = cams[(at + 1) % cams.length];
    device.camId = next.deviceId; device.autoCam = "";
    if (/front|user|facetime/i.test(next.label)) device.facing = "user";
    else if (/back|rear|environment/i.test(next.label)) device.facing = "environment";
    try { localStorage.setItem("mtg-cam-id", device.camId); } catch (e) {}
    try { await openDeviceStream(device.camId); toast(next.label ? `Camera: ${next.label}` : "Camera switched"); restoreView(); }
    catch (e) { toast("Couldn't switch camera"); }
  };
  $("torchBtn").onclick = async () => {
    const track = device.stream?.getVideoTracks()[0]; if (!track) return;
    try {
      await track.applyConstraints({ advanced: [{ torch: !device.torch }] });
      device.torch = !device.torch;
      $("torchBtn").setAttribute("aria-pressed", device.torch);
    } catch (e) { toast("This camera's light can't be turned on from here"); }
  };
  function showDeviceTools() {
    document.querySelector(".camera").classList.add("device");
    $("camDevice").hidden = false;
    fitDeviceBox();
  }
  $("stopDeviceBtn").onclick = () => { stopDeviceCamera(true); toast("Stopped scanning with this device"); loadCameras(); };

  // Asking the scanner for this device's camera. A phone on cellular (or Tailscale waking
  // up) drops the odd request, so a failed ask is tried again a few times before giving up.
  async function claimScanner() {
    const ask = { index: "browser", name: device.name, token: device.token, who: device.who };
    if (device.scanFor) ask.for = device.scanFor;   // whose account an admin picked for this device's scans
    let wait = 600;
    for (let tries = 0; ; tries++) {
      try {
        const s = await api("/api/camera", ask);
        device.viewFor = null; setTimeout(restoreView, 0);   // the scanner may be a new one: give it this camera's view
        if (deviceFor) deviceFor.load();   // and show whose account its cards go into
        return s;
      }
      catch (e) {
        if (e.message === "Locked" || e.status === 400 || e.status === 403 || tries >= 3 || !device.on) throw e;
        await new Promise(res => setTimeout(res, wait)); wait *= 2;
      }
    }
  }

  // A phone's or computer's view (turned, cropped, straightened, Whole cards only) is kept
  // on this device, for each of its cameras, and handed back to its scanner each time it
  // starts scanning (the scanner itself forgets it once the page is gone).
  // Kept by the camera's name ("Back Triple Camera", "HD Webcam"): its id can change from
  // one visit to the next.
  const viewKey = () => "mtg-cam-view:" + (device.camLabel || device.camNow || device.camId || device.facing);
  async function restoreView() {
    const key = viewKey();
    if (!device.on || device.viewFor === key) return;
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(key) || "null"); } catch (e) {}
    try { render(await api("/api/settings", { restore_view: saved || {} })); device.viewFor = key; } catch (e) {}
  }
  function keepView(s) {
    const keep = s.view?.keep, key = viewKey();
    if (!device.on || !keep || !s.camera?.browser || device.viewFor !== key) return;
    const text = JSON.stringify(keep);
    try { if (localStorage.getItem(key) !== text) localStorage.setItem(key, text); } catch (e) {}
  }

  // One picture after another: the next one goes as soon as the scanner took the last,
  // at most about 8 a second, and not while the page is hidden. Pictures shrink while the
  // link is slow (a phone on cellular) and grow back once it keeps up: a small picture
  // several times a second beats a sharp one every second.
  // Nothing in the loop may hang it: iPhones freeze a request that's under way when the
  // screen locks and sometimes never finish it, so every step has a time limit and the
  // next picture is always lined up (a watchdog below restarts the loop if it still stops).
  const FRAME_WIDTHS = [1280, 1024, 800, 640];
  let frameSize = 0, quickFrames = 0, loopId = 0, lastTick = 0;
  const within = (ms, promise) => Promise.race([promise, new Promise(res => setTimeout(() => res(null), ms))]);
  async function sendFrame() {
    clearTimeout(sendT);
    if (!device.on) return;
    const me = ++loopId, started = lastTick = Date.now();
    let wait = 125;
    try {
      if (document.hidden) { wait = 500; return; }
      const v = $("localCam");
      if (!v.videoWidth || device.stream?.getVideoTracks()[0]?.readyState !== "live") return;   // no picture, or a dead camera's last one
      const w = Math.min(FRAME_WIDTHS[frameSize], v.videoWidth), h = Math.round(v.videoHeight * w / v.videoWidth);
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      ctx.drawImage(v, 0, 0, w, h);
      const blob = await within(3000, new Promise(res => canvas.toBlob(res, "image/jpeg", frameSize ? 0.7 : 0.8)));
      if (!blob || !device.on || me !== loopId) return;
      const sent = Date.now(), abort = new AbortController(), giveUp = setTimeout(() => abort.abort(), 8000);
      let r;
      try { r = await fetch("/api/frame", { method: "POST", headers: { "Content-Type": "image/jpeg", ...scannerHeaders() }, body: blob, signal: abort.signal }); }
      finally { clearTimeout(giveUp); }
      if (r.status === 409) {   // the app restarted, or dropped this page after a long sleep: ask for a scanner again
        try { render(await claimScanner()); }
        catch (e) { lostScanner(); return; }
      }
      if (r.status === 401) { location.href = "/lock?next=/scan"; return; }
      const took = Date.now() - sent;
      if (took > 450 && frameSize < FRAME_WIDTHS.length - 1) { frameSize++; quickFrames = 0; }
      else if (took < 150 && frameSize > 0 && ++quickFrames >= 24) { frameSize--; quickFrames = 0; }
    } catch (e) {   // the scanner is restarting, Wi-Fi blinked, or the request timed out: keep trying
    } finally {
      if (me === loopId && device.on) sendT = setTimeout(sendFrame, wait === 500 ? 500 : Math.max(40, wait - (Date.now() - started)));
    }
  }

  // ---------- keeping this device's camera going ----------
  // An iPhone pauses the camera when the screen locks, the app goes to the background or
  // another app takes the camera, and doesn't always start it again. The page notices
  // (no new frames, the camera ended, the video stopped playing) and opens it again by
  // itself. If that needs a tap (the phone refuses without one), a button says so.
  let frameSeen = 0, framesFlowed = false, watching = false, reviving = false, reviveFails = 0, lastRevive = 0;
  function watchFrames(v) {   // note when the video last showed a new frame
    if (watching) return;
    watching = true;
    const seen = () => { frameSeen = Date.now(); framesFlowed = true; };
    if (v.requestVideoFrameCallback) { const cb = () => { seen(); v.requestVideoFrameCallback(cb); }; v.requestVideoFrameCallback(cb); }
    v.addEventListener("timeupdate", seen);
  }
  function cameraTrouble() {
    const t = device.stream?.getVideoTracks()[0], v = $("localCam");
    if (!t || t.readyState !== "live") return "ended";
    if (v.paused) return "paused";
    if (framesFlowed && Date.now() - frameSeen > 4000) return "frozen";   // only once frames had come, so a browser that never reports them isn't restarted over and over
    return null;
  }
  async function resumeDevice(tapped) {
    if (!device.want || reviving || document.hidden) return;
    reviving = true; lastRevive = Date.now();
    try {
      const trouble = cameraTrouble(), v = $("localCam");
      if (tapped || trouble === "ended" || trouble === "frozen") {
        $("camStatus").textContent = `Turning this ${deviceWord}'s camera back on…`;
        await openDeviceStream();
      } else if (trouble === "paused") await v.play();
      frameSeen = Date.now();
      if (!device.on) { device.on = true; camIndex = "browser"; showDeviceTools(); }
      render(await claimScanner());   // the scanner may have given up on this camera meanwhile
      reviveFails = 0; showResume(false);
      sendFrame();
    } catch (e) {
      if (e.message === "Locked") return;
      reviveFails++;
      if (tapped || reviveFails >= 2) showResume(true, e.name === "NotAllowedError" ? "Allow the camera for this site in Settings, then tap here" : null);
    } finally { reviving = false; }
  }
  // The button over the picture: "Camera paused, tap to turn it back on".
  function showResume(on, why) {
    $("camResume").hidden = !on; resumeForPause = false;
    if (on) $("camResumeWhy").textContent = why || "Tap to turn it back on";
  }
  $("camResume").onclick = () => resumeDevice(true);
  // Every couple of seconds: is the picture loop alive, and is the camera still sending?
  setInterval(() => {
    if (!device.want || document.hidden || reviving) return;
    if (device.on && Date.now() - lastTick > 6000) sendFrame();   // the loop got stuck: start it again
    if ((!device.on || cameraTrouble()) && $("camResume").hidden && Date.now() - lastRevive > 5000) resumeDevice(false);
  }, 2000);
  // The scanner hasn't heard from this phone for a while (status "paused") although the
  // page is in front: offer the button too, in case the automatic tries don't help.
  let resumeForPause = false;
  function checkPaused(s) {
    if (!device.want) return;
    if (s.status === "paused") {
      if ($("camResume").hidden && !reviving && Date.now() - lastRevive > 8000) { showResume(true); resumeForPause = true; }
    } else if (resumeForPause) { resumeForPause = false; showResume(false); }   // the pictures got through again by themselves
  }
  // The scanner couldn't be reached for a while: stop sending and wait for a tap (or the
  // next time the page comes back to the front).
  function lostScanner() {
    clearTimeout(sendT); device.on = false;
    showResume(true, "Lost the scanner. Tap to try again");
  }

  function stopDeviceCamera(tellScanner) {
    clearTimeout(sendT);
    const was = device.on;
    device.on = device.want = false; showResume(false);
    window.MTGWake?.stop();
    device.stream?.getTracks().forEach(t => t.stop());
    device.stream = null; $("localCam").srcObject = null;
    document.querySelector(".camera").classList.remove("device");
    $("camDevice").hidden = true;
    fitDeviceBox();
    if (was && tellScanner) api("/api/camera/release", { token: device.token }).then(() => poll()).catch(() => {});
    camShown = null; if (state) showCamera(state.status !== "waiting");
  }
  // Closing the tab: tell the scanner right away, so it goes back to its own camera.
  // (An iPhone also does this when it puts the page aside; `want` stays, so coming back
  // to the page turns the camera on again.)
  addEventListener("pagehide", () => {
    if (!device.on) return;
    device.on = false; clearTimeout(sendT);
    navigator.sendBeacon?.("/api/camera/release", new Blob([JSON.stringify({ token: device.token })], { type: "application/json" }));
  });
  // Back from the background (or the page restored from the back/forward cache): start
  // the camera again if the phone stopped it, and ask for the scanner again, which may
  // have given up on this camera meanwhile.
  const backInFront = () => {
    if (document.hidden || !device.want) return;
    frameSeen = Date.now();   // frames stop while the page is hidden: give the video a moment before calling it frozen
    reviveFails = 0; showResume(false); resumeDevice(false);
  };
  document.addEventListener("visibilitychange", backInFront);
  addEventListener("pageshow", e => { if (e.persisted) backInFront(); });
  addEventListener("focus", () => { if (device.want && !device.on) backInFront(); });
  $("noCamDevice").hidden = !canUseDevice;
  $("noCamOther").hidden = canUseDevice;
  $("deviceTitle").textContent = `Scan with this ${deviceWord}`;
  $("useDeviceCamText").textContent = `Use this ${deviceWord}'s camera`;
  $("whoInput").value = device.who;
  $("whoInput").onkeydown = e => { if (e.key === "Enter") startDeviceCamera(); };
  $("useDeviceCamBtn").onclick = startDeviceCamera;
  $("usePhotosLink").onclick = () => showTab("photos");

  // Fast while watching the camera, slower on the other tabs or with no camera, and
  // not at all while the page is in the background (it saves the Pi's time).
  let pollT = null, failures = 0;
  function nextPoll() {
    clearTimeout(pollT);
    if (document.hidden) { pollT = null; return; }
    const live = !$("tab-live").hidden && state?.status !== "waiting";
    pollT = setTimeout(poll, failures ? Math.min(5000, 1000 * failures) : live ? 400 : 1500);
  }
  async function poll() {
    try {
      render(await api("/api/state" + (sessionOrder === "value" ? "?list=value" : "")));
      failures = 0;
      if (!camsLoadedAt) { camsLoadedAt = Date.now(); loadCameras(); }
      else if (state.camera?.index !== camIndex && !$("camPick").classList.contains("busy")) { camsLoadedAt = Date.now(); loadCameras(); }
    }
    catch (e) {
      failures++;
      $("meta").classList.add("down");
      $("metaText").textContent = "Can't reach the scanner. It may be restarting; trying again…";
    }
    nextPoll();
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); else nextPoll(); });

  // Save (and Space) saves every recognized card not saved yet, as /api/save_all does: an
  // unsure guess only when it's the card shown big and nothing else is waiting.
  const toSave = s => s.cards.filter(x => x.status === "locked" && x.card && !x.saved).length;
  const guessToSave = (s, sel) => sel && sel.status === "unsure" && sel.card && !sel.saved ? sel : null;
  let saving = false;
  async function saveCurrent() {
    if (!state || saving) return;
    const guess = toSave(state) ? null : guessToSave(state, selectedCard(state));
    if (!toSave(state) && !guess) return;
    const before = state.totals.count;
    saving = true;
    try {
      render(await (guess ? api("/api/add", { id: guess.card.id, foil: state.foil, track: guess.track })
        : api("/api/save_all", { foil: state.foil })));
    } finally { saving = false; }
    const n = state.totals.count - before;
    toast(n <= 0 ? "Nothing new to save" : n === 1 ? `Saved ${state.session[0]?.name || "1 card"}` : `Saved ${n} cards`);
  }
  $("cardList").onclick = async e => {
    const row = e.target.closest(".tcard"); if (!row) return;
    const b = e.target.closest("[data-save]");
    if (b) {
      if (b.disabled) return;
      const x = state.cards.find(c => c.track === +b.dataset.save);
      if (!x?.card) return;
      b.disabled = true;   // a double click saves it once
      try { render(await api("/api/add", { id: x.card.id, foil: state.foil, track: x.track })); }
      finally { b.disabled = false; }
      return toast(`Saved ${x.card.name}`);
    }
    pickCard(+row.dataset.track);
  };
  $("overlay").onclick = e => { const g = e.target.closest("[data-track]"); if (g) pickCard(+g.dataset.track); };
  function pickCard(track) {
    selected = track; render(state);
    if (state.cards.find(c => c.track === selected)?.status === "unknown") openPicker({ live: true, track: selected });
  }

  // ---------- focus (Pi camera with autofocus): Auto, or locked at a distance ----------
  function renderFocus(f) {
    const pick = $("focusPick"), sel = $("focusSelect");
    pick.hidden = !f;
    if (!f || pick.classList.contains("busy")) return;
    const key = f.choices.join();
    if (sel.dataset.key !== key) {
      sel.innerHTML = '<option value="auto">Auto</option>' + f.choices.map(c => `<option value="${c}">${c} cm</option>`).join("");
      sel.dataset.key = key;
    }
    const want = f.cm == null ? "auto" : String(f.cm);
    if (![...sel.options].some(o => o.value === want)) sel.add(new Option(`${f.cm} cm`, want));
    if (document.activeElement !== sel) sel.value = want;
  }
  $("focusSelect").onchange = async e => {
    const v = e.target.value, pick = $("focusPick");
    pick.classList.add("busy");
    try {
      render(await api("/api/camera/focus", { cm: v === "auto" ? null : +v }));
      toast(v === "auto" ? "Focus: auto" : `Focus locked at ${v} cm`);
    } catch (err) { toast("Couldn't change the focus"); }
    pick.classList.remove("busy");
    if (state) renderFocus(state.camera?.focus);
  };

  // ---------- rotate and crop the machine camera's picture (kept on the scanner) ----------
  function renderView(s) {
    // Every camera can be turned, cropped and straightened: the machine's, and a phone's
    // or computer's (that one's view is kept on this device, for each camera: keepView).
    const machineCam = !!s.camera && !s.camera.browser, anyCam = !!s.camera, v = s.view || {};
    $("scanForWrap").hidden = !machineCam;   // whose account the machine scans into
    $("deviceForWrap").hidden = !s.camera?.browser;   // ...or this device's scans
    if (!anyCam) cropping = false;
    $("rotateBtn").hidden = $("cropBtn").hidden = !anyCam;
    $("uncropBtn").hidden = !anyCam || !v.crop || cropping;
    $("cropBtn").setAttribute("aria-pressed", cropping);
    $("cropBtn").querySelector("span").textContent = cropping ? "Cancel" : "Crop";
    $("cropHint").hidden = !cropping;
    $("straightBtn").hidden = !anyCam || cropping;
    $("straightBtn").textContent = v.straight ? "Straighten again" : "Straighten";
    $("unstraightBtn").hidden = !anyCam || !v.straight || cropping;
    $("autoStraightBtn").hidden = !anyCam || cropping;
    $("autoStraightBtn").setAttribute("aria-pressed", !!v.auto_straight);
    $("autoStraightBtn").textContent = v.auto_straight
      ? (v.straight ? "Auto straighten: on" : `Auto straighten: learning (${v.straight_samples || 0} cards)`)
      : "Auto straighten: off";
    $("wholeCardsBtn").hidden = !anyCam || cropping;
    $("wholeCardsBtn").setAttribute("aria-pressed", v.min_card != null);
    $("wholeCardsBtn").textContent = v.min_card != null ? "Whole cards only: on" : "Whole cards only: off";
    $("emptyBedBtn").hidden = !machineCam || cropping;
    $("emptyBedBtn").textContent = v.bare_pin_stale ? "Bed is empty (out of date: press with the bed bare)"
      : (v.bare_pinned || v.empty_bed) ? "Bed is empty ✓" : "Bed is empty";
  }
  $("wholeCardsBtn").onclick = async () => {
    const on = state?.view?.min_card == null;
    // api() throws on a 400, but "no card in view" is worth showing as it is
    const r = await fetch("/api/settings", { method: "POST",
      headers: { "Content-Type": "application/json", ...scannerHeaders() },
      body: JSON.stringify({ min_card: on ? "bed" : null }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return toast(d.error || "Couldn't measure the card on the bed");
    render(d);
    toast(on ? "Only whole cards are read now: parts of a card are ignored" : "Looking for cards of any size again");
  };
  $("emptyBedBtn").onclick = async () => {
    const r = await fetch("/api/settings", { method: "POST",
      headers: { "Content-Type": "application/json", ...scannerHeaders() },
      body: JSON.stringify({ empty_bed: "now" }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return toast(d.error || "Couldn't look at the bed");
    render(d);
    toast("Got it: this is the bare bed. It's remembered, also after a restart, until the picture is turned or cropped");
  };
  $("autoStraightBtn").onclick = async () => {
    const on = !(state?.view?.auto_straight);
    render(await api("/api/settings", { auto_straight: on }));
    toast(on ? "The picture now straightens itself from the cards it reads" : "Auto straighten off");
  };
  async function straighten(on) {
    // api() throws on a 400, but "no card found" is worth showing as it is
    const r = await fetch("/api/settings", { method: "POST",
      headers: { "Content-Type": "application/json", ...scannerHeaders() },
      // Undo also stops it straightening itself again
      body: JSON.stringify(on ? { straighten: true } : { straighten: false, auto_straight: false }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return toast(d.error || "Couldn't straighten the picture");
    render(d);
    toast(on ? "Straightened: the card on the bed now shows square" : "Showing the camera's picture as it is");
  }
  $("straightBtn").onclick = () => straighten(true);
  $("unstraightBtn").onclick = () => straighten(false);
  function setCropping(on) { cropping = on; if (on) editing = false; drag = null; if (state) render(state); }
  // A new crop turns Whole cards only off, and turning the picture forgets the bare bed
  // (both were measured on the old picture): say what to do again.
  function viewNote(before) {
    const v = state?.view || {};
    if (before?.min_card != null && v.min_card == null) return " Turn on Whole cards only again.";
    if ((before?.empty_bed && !v.empty_bed) || (before?.bare_pinned && !v.bare_pinned)) return " Press Bed is empty again, with the bed bare.";
    return "";
  }
  $("cropBtn").onclick = () => setCropping(!cropping);
  $("uncropBtn").onclick = async () => {
    const before = state?.view;
    render(await api("/api/settings", { crop: null }));
    toast("Showing the whole picture." + viewNote(before));
  };
  $("rotateBtn").onclick = async () => {
    const r = ((state?.view?.rotate || 0) + 90) % 360, before = state?.view;
    render(await api("/api/settings", { rotate: r }));
    toast((r ? `Turned ${r}°.` : "Not turned.") + viewNote(before));
  };

  // ---------- slots: boxes you draw on the picture, one per card position ----------
  function setEditing(on) { editing = on; if (on) cropping = false; drag = null; if (state) render(state); }
  $("modeBtn").onclick = async () => {
    const mode = state?.mode === "slots" ? "auto" : "slots";
    render(await api("/api/settings", { mode }));
    setEditing(mode === "slots" && !state.slots.length);     // nothing drawn yet: start drawing
    toast(mode === "slots" ? "Looking for cards in the slots only" : "Looking for cards anywhere");
  };
  $("editSlotsBtn").onclick = () => setEditing(!editing);
  $("clearSlotsBtn").onclick = async () => { render(await api("/api/settings", { slots: [] })); toast("Slots cleared"); };
  // Where on the camera frame the pointer is, as fractions of its width and height.
  function framePoint(e) {
    const svg = $("overlay"), p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    return [Math.min(1, Math.max(0, p.x / state.frame.w)), Math.min(1, Math.max(0, p.y / state.frame.h))];
  }
  const overlay = $("overlay");
  overlay.onpointerdown = async e => {
    if (!(editing || cropping) || !state || e.button) return;
    const del = editing && e.target.closest("[data-del]");
    if (del) { render(await api("/api/settings", { slots: state.slots.filter((_, i) => i !== +del.dataset.del) })); return; }
    drag = { from: framePoint(e), to: framePoint(e) };
    overlay.setPointerCapture(e.pointerId); e.preventDefault();
    drawOutlines(state);
  };
  overlay.onpointermove = e => { if (drag) { drag.to = framePoint(e); drawOutlines(state); } };
  overlay.onpointerup = async e => {
    if (!drag) return;
    const [ax, ay] = drag.from, [bx, by] = framePoint(e); drag = null;
    const slot = [Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)];
    if (cropping) {
      if (slot[2] - slot[0] < 0.05 || slot[3] - slot[1] < 0.05) return drawOutlines(state);   // a click, not a box
      cropping = false;
      const before = state.view;
      render(await api("/api/settings", { crop: slot }));
      return toast("Cropped. Full view brings back the whole picture." + viewNote(before));
    }
    if (slot[2] - slot[0] < 0.02 || slot[3] - slot[1] < 0.02) return drawOutlines(state);   // a click, not a box
    render(await api("/api/settings", { slots: [...state.slots, slot] }));
  };
  overlay.onpointercancel = () => { drag = null; if (state) drawOutlines(state); };
  const setting = (key) => api("/api/settings", { [key]: !state[key] }).then(render);

  $("saveBtn").onclick = saveCurrent;
  for (const b of $("sessionOrder").children) b.onclick = () => {
    sessionOrder = b.dataset.order;
    for (const o of $("sessionOrder").children) o.setAttribute("aria-pressed", o === b);
    topCards = null;
    poll();
  };
  $("camToolsBtn").onclick = () => $("camToolsBtn").setAttribute("aria-expanded", $("camTools").classList.toggle("open"));
  $("sessionCsv").onclick = () => { location.href = "/api/session.csv" + (device.token ? `?scanner=${encodeURIComponent(device.token)}` : ""); };

  // ---------- the cards found for the decks, kept on the Decks page (deck_found.py) ----------
  async function lookFound() {
    if (document.hidden) return;
    try {
      const n = (await api("/api/decks/found")).open;
      $("sessionFound").hidden = !n;
      $("sessionFound").querySelector("span").textContent = `Found for decks: ${n}`;
    } catch (e) { /* the button stays as it was */ }
  }
  lookFound(); setInterval(lookFound, 30000);

  // ---------- a deck of exactly this session's cards (session_deck.py) ----------
  let deckLook = null, deckNamed = false;        // what the server said it would hold; a name was typed
  const deckDay = () => `Scanned ${new Date().toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`;
  const closeDeck = () => { $("deckMake").hidden = true; deckLook = null; };
  const nameDeck = () => { if (!deckNamed) $("deckMakeName").value = $("deckMakeLead").value.split(" // ")[0] || deckDay(); };
  $("sessionDeck").onclick = async () => {
    let d;
    try { d = await api("/api/session/deck"); } catch (e) { return toast(e.message); }
    if (!d.count) return toast("There are no cards in this session to make a deck of");
    deckLook = d; deckNamed = false;
    const n = (k, word) => `${k.toLocaleString()} ${word}${k === 1 ? "" : "s"}`;
    $("deckMakeWhy").textContent = `A new deck of the ${n(d.count, "card")} in this session.`
      + (d.tokens ? ` ${n(d.tokens, "token")} will be listed beside it.` : "")
      + (sortRun?.running ? " The sorter is still going: cards it reads after this won't be in it." : "");
    $("deckMakeLeadRow").hidden = !d.leaders.length;
    $("deckMakeLead").innerHTML = '<option value="">No commander</option>' + d.leaders.map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    $("deckMakeLead").value = d.leader;
    $("deckMakeWhoRow").hidden = d.people.length < 2;
    $("deckMakeWho").innerHTML = d.people.map(p => `<option value="${esc(p.username)}">${p.me ? "My decks" : `${esc(p.name)}'s decks`}</option>`).join("");
    $("deckMakeNote").hidden = !d.unsaved;
    $("deckMakeNote").textContent = d.unsaved
      ? `${n(d.unsaved, "card")} ${d.unsaved === 1 ? "was" : "were"} sorted with Sort only on, so not added to a collection now. The deck shows any you don't have in yours as missing.` : "";
    nameDeck();
    $("deckMake").hidden = false;
    $("deckMakeName").focus(); $("deckMakeName").select();
  };
  $("deckMakeName").oninput = () => { deckNamed = !!$("deckMakeName").value.trim(); };
  $("deckMakeLead").onchange = nameDeck;
  $("deckMakeClose").onclick = $("deckMakeCancel").onclick = closeDeck;
  $("deckMake").onclick = e => { if (e.target === $("deckMake")) closeDeck(); };
  $("deckMake").querySelector("form").onsubmit = async e => {
    e.preventDefault();
    if (!deckLook || $("deckMakeGo").disabled) return;
    $("deckMakeGo").disabled = true;
    try {
      const out = await api("/api/session/deck", { name: $("deckMakeName").value, commander: $("deckMakeLead").value,
        user: $("deckMakeWho").value, since: deckLook.since });
      closeDeck();
      if (out.mine) location.href = "/decks?open=" + encodeURIComponent(out.id);
      else toast(`${out.name} is in ${out.owner}'s decks`);
    } catch (err) { toast(err.message); }
    finally { $("deckMakeGo").disabled = false; }
  };

  // ---------- Start sorting: the machine on its own (sort_run.py) ----------
  let sortRun = null, sortT = null;
  const cash = v => v == null ? "" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v || 0).toFixed(2);
  // What a run does with the cards it reads, always in view beside Start sorting, so a
  // run never sorts without saving (or saves as proxies) by surprise (Nic, 2026-12-17).
  const whose = () => state?.saving_to && state.me && state.saving_to.username !== state.me ? `${state.saving_to.name}'s` : "your";
  function showSaving() {
    const el = $("sortSaving"); if (!el) return;
    const running = !!sortRun?.running;
    const proxy = running && typeof sortRun.proxy === "boolean" ? sortRun.proxy : !!state?.proxy;
    const save = running && typeof sortRun.save === "boolean" ? sortRun.save : (proxy || !$("sortOnly").checked);
    const mode = !save ? "off" : proxy ? "proxy" : "on";
    el.dataset.mode = mode;
    el.textContent = mode === "off" ? "Saving: OFF. Cards are sorted and listed below with their value, not added to a collection."
      : mode === "proxy" ? `Saving: ON, as proxies (Proxy is on), into ${whose()} collection.`
      : `Saving: ON. Cards are added to ${whose()} collection.`;
    // ...and so are the sets picked for the pile: a forgotten pick is no surprise either
    const mine = running && Array.isArray(sortRun.sets);
    const sets = mine ? sortRun.sets : (state?.sets || []), others = mine ? sortRun.sets_bin : state?.sets_bin;
    $("sortSets").textContent = sets.length
      ? `Sets: only ${setsShort(sets)}. A card of another set goes to ${others ? `bin ${others}` : "the unread bin"}.` : "";
  }
  window.showSaving = showSaving;
  // The card the machine read last, big enough to see from beside the sorter
  function showLast(d) {
    const last = d?.running ? [...(d.cards || [])].reverse().find(k => k.name || ["unknown", "unsure"].includes(k.status)) : null;
    $("sortLast").hidden = !d?.running;
    if (!d?.running) return;
    const read = last?.status === "saved", img = $("sortLastImg");
    const src = last?.id ? `https://api.scryfall.com/cards/${last.id}?format=image&version=grid` : "";
    if (img.dataset.src !== src) { img.dataset.src = src; if (src) img.src = src; else img.removeAttribute("src"); }
    img.hidden = !src; img.alt = last?.name || "";
    $("sortLastArt").classList.toggle("empty", !src);
    $("sortLastName").textContent = !last ? "Waiting for the first card" : read ? last.name : last.name ? `Not sure: ${last.name}?` : `Card ${last.n} wasn't read`;
    $("sortLastSet").textContent = last?.set ? `${String(last.set).toUpperCase()} #${last.number}${last.foil ? " · foil" : ""}` : "";
    $("sortLastPrice").textContent = read ? (last.price == null ? "No price" : cash(last.price)) : "";
    const bin = $("sortLastBin");
    bin.hidden = last?.bin == null;
    if (last?.bin != null) { bin.className = "bin bin-" + last.bin; bin.textContent = `Bin ${last.bin} · ${last.bin_label || ""}`; }
    const why = last?.find || (last?.wanted ? "Wanted" : last?.other_set ? "Other set" : "");
    $("sortLastWhy").hidden = !why; $("sortLastWhy").textContent = why;
  }
  function showSortRun(d) {
    sortRun = d;
    showSaving();
    showSortAsk(d);
    showLast(d);
    const btn = $("sortBtn"), running = !!d?.running;
    btn.classList.toggle("running", running);
    // While the machine sorts, the cards it reads show in the line under the button; the
    // card list and Save buttons stay out of the way (nothing to press there, Nic 2026-12-14).
    document.body.classList.toggle("sort-running", running);
    $("sortBtnText").textContent = running ? "Stop sorting" : "Start sorting";
    if (!d || d.error) { $("sortInfo").textContent = d?.error || ""; return; }
    const cards = d.cards || [], c = d.counts || {};
    if (!cards.length && !running) {
      $("sortInfo").innerHTML = $("sortOnly").checked
        ? 'Feeds every card, reads it and drops it into the bin your <a href="/bins">Bins</a> rules give it. Nothing is saved again.'
        : 'Feeds every card, reads it, saves it and drops it into the bin your <a href="/bins">Bins</a> rules give it.';
      return;
    }
    const now = running ? "This run:" : `Done: ${esc(d.done || "")}.`;
    const others = cards.filter(k => k.other_set).length;
    $("sortInfo").innerHTML = `${now} <b>${c.saved || 0}</b> ${d.save === false ? "sorted, not saved again" : "saved"} (${cash(d.value)}), ${c.unsure || 0} unsure, ${c.unknown || 0} unread${d.wanted ? ` · wanted: <b>${d.wanted.found}</b> of ${d.wanted.cards} in bin ${d.wanted.bin}` : ""}${others ? ` · ${others} from other sets` : ""}${d.finds?.length ? ` · <a href="/machine#sortFinds"><b>${d.finds.length}</b> good for your decks</a>` : ""}${d.warning ? ` · <b>${esc(d.warning)}</b>` : ""}`;
    const w = running && d.waiting;
    $("sortWait").hidden = !w;
    if (w) $("sortWaitText").textContent = `Card ${w.n}${w.name ? ` (best guess ${w.name})` : ""}: ${w.message}`;
    // What the camera saw of a card it couldn't read (kept by the sorter): why is in the picture
    const pic = $("sortWaitPic"), src = w && w.picture ? `/api/machine/sort/picture/${w.n}?s=${Math.round(w.since || 0)}` : "";
    pic.hidden = !src;
    if (src && pic.dataset.src !== src) { pic.dataset.src = src; pic.href = src; pic.querySelector("img").src = src; }
    // a full bin waits for you to empty it: its "look again" button means carry on
    for (const b of document.querySelectorAll('[data-decide="retry"]')) b.textContent = w && w.kind === "full" ? "Bin emptied: carry on" : "Look again";
    if (running && !sortT) sortT = setInterval(pollSortRun, 2000);
    if (!running && sortT) { clearInterval(sortT); sortT = null; }
  }
  for (const b of document.querySelectorAll("[data-decide]")) b.onclick = async () => {
    try {
      const d = await sortApi("/api/machine/sort/decide", { action: b.dataset.decide });
      if (d.error) toast(d.error); else showSortRun(d);
    } catch (e) { toast("Couldn't reach the sorter."); }
  };
  // An unread card whose name you know: type it, and it is sorted and saved as that card
  $("sortNameForm").onsubmit = async e => {
    e.preventDefault();
    const name = $("sortName").value.trim();
    if (!name) return;
    try {
      const d = await sortApi("/api/machine/sort/decide", { action: "name", name });
      if (d.error) return toast(d.error);
      $("sortName").value = "";
      toast(`Taken as ${d.named || name}`);
      showSortRun(d);
    } catch (err) { toast("Couldn't reach the sorter."); }
  };
  // The run's answers carry their own "error" text (409 when one is already going, 503
  // when the machine can't), which is worth showing: so no throwing on those statuses.
  // After a run that sorted without saving: its cards can still be added to the collection
  // (run_add.py). Asked here when the run ends; the Machine page's past runs keep the button.
  const unsavedOf = run => (!run || run.error || run.save !== false || run.saved_before) ? []
    : (run.cards || []).filter(k => k.status === "saved" && k.resort && !k.added && !k.traded);
  function showSortAsk(d) {
    const loose = (!d || d.running || !d.id || d.left) ? [] : unsavedOf(d);
    $("sortAsk").hidden = !loose.length;
    if (!loose.length) return;
    const one = loose.length === 1;
    $("sortAsk").dataset.run = d.id;
    $("sortAskText").textContent = `Sort only: ${loose.length} card${one ? " was" : "s were"} read and not saved. Add ${one ? "it" : "them"} to your collection?`;
    $("sortAskAll").textContent = one ? "Add it" : `Add all ${loose.length}`;
  }
  async function addRun(id, cards) {
    let out;
    try { out = await sortApi(`/api/machine/sort/runs/${id}/add`, cards ? { cards } : {}); }
    catch (e) { out = { error: "Couldn't reach the sorter. Nothing was added" }; }
    if (out.error) { toast(out.error); return null; }
    const lost = (out.missing || []).length;
    toast(`${out.added} card${out.added === 1 ? "" : "s"} added to your collection${out.added && out.value ? ` (${cash(out.value)})` : ""}${lost ? `. ${lost} not in the card database any more` : ""}`);
    pollSortRun();
    return out;
  }
  const once = (button, work) => async () => {     // one press at a time
    if (button.disabled) return;
    button.disabled = true;
    try { await work(); } finally { button.disabled = false; }
  };
  $("sortAskAll").onclick = once($("sortAskAll"), () => addRun($("sortAsk").dataset.run));
  $("sortAskReview").onclick = () => openRun($("sortAsk").dataset.run);
  $("sortAskLeave").onclick = once($("sortAskLeave"), async () => {
    let out;
    try { out = await sortApi(`/api/machine/sort/runs/${$("sortAsk").dataset.run}/add`, { leave: true }); }
    catch (e) { out = { error: "Couldn't reach the sorter" }; }
    if (out.error) return toast(out.error);
    toast("Left out. The run keeps its Add button under Past runs on the Machine page");
    pollSortRun();
  });

  // The review list: a run's unsaved cards, each with a tick
  let runShown = null, runTicks = new Set();
  function closeRun() { $("runPick").hidden = true; runShown = null; }
  function renderRun() {
    const cards = runShown.cards;
    $("runTools").hidden = cards.length < 2;
    $("runList").innerHTML = cards.map(k => `<button class="set-row" data-n="${esc(k.n)}" aria-pressed="${runTicks.has(k.n)}">
        <i></i><code>${esc(String(k.set || "").toUpperCase())} ${esc(k.number ?? "")}</code><span>${esc(k.name || "?")}${k.foil ? '<em class="foil-tag">foil</em>' : ""}</span><small>${k.price == null ? "" : cash(k.price)}${k.bin == null ? "" : ` · bin ${esc(k.bin)}`}</small></button>`).join("");
    const ticked = cards.filter(k => runTicks.has(k.n));
    $("runSum").textContent = cards.length ? `${ticked.length} of ${cards.length} ticked · ${cash(ticked.reduce((t, k) => t + (k.price || 0), 0))}` : "";
    $("runAdd").hidden = !cards.length;
    $("runAdd").disabled = !ticked.length;
    $("runAdd").textContent = ticked.length === 1 ? "Add 1 card" : `Add ${ticked.length} cards`;
    $("runCancel").textContent = cards.length ? "Not now" : "Close";
  }
  async function openRun(id) {
    if (!/^\d{8}-\d{6}$/.test(String(id || ""))) return;
    let run;
    try { run = await sortApi(`/api/machine/sort/runs/${id}`); } catch (e) { run = null; }
    if (!run || run.error) return toast(run?.error || "Couldn't load that run");
    const cards = unsavedOf(run);
    runShown = { id, cards };
    runTicks = new Set(cards.map(k => k.n));
    const when = run.started_at ? new Date(run.started_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : id;
    const before = (run.cards || []).filter(k => k.added).length, one = cards.length === 1;
    $("runWhy").textContent = cards.length
      ? `The run of ${when} read ${cards.length} card${one ? "" : "s"} and didn't save ${one ? "it" : "them"} (sort only). Untick what shouldn't go in, then add the rest.${before ? ` ${before} of its cards were added before.` : ""}`
      : before ? `Every card the run of ${when} read is in your collection: ${before} added afterwards.`
      : `The run of ${when} has no cards to add: it saved them as it sorted, or read none.`;
    $("runPick").hidden = false;
    renderRun();
  }
  $("runClose").onclick = $("runCancel").onclick = closeRun;
  $("runPick").onclick = e => { if (e.target === $("runPick")) closeRun(); };
  $("runAll").onclick = () => { runTicks = new Set(runShown.cards.map(k => k.n)); renderRun(); };
  $("runNone").onclick = () => { runTicks = new Set(); renderRun(); };
  $("runList").onclick = e => {
    const b = e.target.closest(".set-row"); if (!b) return;
    const n = Number(b.dataset.n);
    if (runTicks.has(n)) runTicks.delete(n); else runTicks.add(n);
    renderRun();
  };
  $("runAdd").onclick = once($("runAdd"), async () => {
    const id = runShown.id, all = runTicks.size === runShown.cards.length;
    const out = await addRun(id, all ? null : runShown.cards.filter(k => runTicks.has(k.n)).map(k => k.n));
    if (out) closeRun();
  });
  // The Machine page's past runs link here: /scan?run=<the run>
  const askedRun = new URLSearchParams(location.search).get("run");
  if (askedRun) { history.replaceState(null, "", location.pathname); setTimeout(() => openRun(askedRun), 0); }

  const sortApi = async (path, body) => (await fetch(path, body === undefined ? { headers: scannerHeaders() }
    : { method: "POST", headers: { "Content-Type": "application/json", ...scannerHeaders() }, body: JSON.stringify(body) })).json();
  async function pollSortRun() {
    try { showSortRun(await sortApi("/api/machine/sort")); } catch (e) { /* no machine here */ }
  }
  // Sort only stays as it was left, here and on the Machine page, until it is unticked
  if (!document.documentElement.classList.contains("lacks-machine")) sortApi("/api/machine/sort/only").then(d => { if (typeof d.sort_only === "boolean") { $("sortOnly").checked = d.sort_only; showSaving(); if (!sortRun?.running) showSortRun(sortRun || {}); } }).catch(() => {});
  $("sortOnly").onchange = async e => {
    try {
      const d = await sortApi("/api/machine/sort/only", { on: e.target.checked });
      if (d.error) { e.target.checked = !e.target.checked; return toast(d.error); }
      toast(d.sort_only ? "Sort only: cards are sorted, not saved again. Stays on until you untick it." : "Cards are saved again as they are sorted.");
      showSaving();
      if (!sortRun?.running) showSortRun(sortRun || {});
    } catch (err) { e.target.checked = !e.target.checked; toast("Couldn't reach the sorter."); }
  };
  $("sortBtn").onclick = async () => {
    $("sortBtn").disabled = true;
    try {
      if (sortRun?.running) showSortRun(await sortApi("/api/machine/sort/stop", {}));
      else {
        // the Proxy and Foil switches of this page count for the run's cards, and so do the sets of its pile
        const d = await sortApi("/api/machine/sort", { proxy: !!state.proxy, foil: !!state.foil, sets: state.sets || [], sets_bin: state.sets_bin ?? null });
        if (d.error) toast(d.error); else { showSortRun(d); toast("Sorting. Keep your hands out of the machine."); }
      }
    } catch (e) { toast("Couldn't reach the sorter."); }
    $("sortBtn").disabled = false;
  };
  // A run started from another page or the sorter itself shows up here too
  setInterval(() => { if (sorterShown && !sortRun?.running && !document.hidden) pollSortRun(); }, 10000);
  let sorterShown = false;
  function showSorter(s) {
    if (!s.sorter || sorterShown) return;
    sorterShown = true;
    $("sorter").hidden = false;
    pollSortRun();
  }
  $("foilBtn").onclick = () => setting("foil");
  $("proxyBtn").onclick = () => setting("proxy").then(() => toast(state.proxy ? "Proxies on: cards you save are marked as proxies" : "Proxies off: cards save as real cards"));
  $("autoBtn").onclick = () => setting("auto");
  $("collectBtn").onclick = () => setting("collect").then(() => toast(state.collect ? "Collecting scans" : "Stopped collecting"));
  $("collectSwitch").onchange = e => api("/api/settings", { collect: e.target.checked }).then(render);
  $("learnSwitch").onchange = e => api("/api/settings", { learn: e.target.checked }).then(render);
  $("wrongBtn").onclick = markWrong;
  $("printBtn").onclick = otherPrinting;
  $("whichBtn").onclick = () => openPicker({ live: true, track: selected });
  $("sessionClear").onclick = async () => {
    topCards = null;
    render(await api("/api/session/clear", {}));
    toast("List cleared. Saved cards are still in your collection, and sort runs under Past runs");
  };
  $("undoBtn").onclick = async () => {
    const s = await api("/api/undo", {}); render(s);
    if (s.undo?.undone) toast(`Removed ${s.undo.name}`);
    else if (s.undo) toast(`${s.undo.name} was already taken out of the collection`);
  };

  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !$("pick").hidden) return closePicker();
    if (e.key === "Escape" && !$("setsPick").hidden) return closeSets();
    if (e.key === "Escape" && !$("runPick").hidden) return closeRun();
    if (e.key === "Escape" && !$("deckMake").hidden) return closeDeck();
    if (e.key === "Escape" && drawerOpen()) return setDrawer(false);
    if (e.key === "Escape" && editing) return setEditing(false);
    if (e.key === "Escape" && cropping) return setCropping(false);
    if (e.target.matches("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey || drawerOpen() || !$("pick").hidden || !$("setsPick").hidden || !$("runPick").hidden || !$("deckMake").hidden || window.MTGMenu?.isOpen()) return;
    if (e.key === "c" || e.key === "C") return setDrawer(true);
    if (e.key === "m" || e.key === "M") return window.MTGMenu?.toggle();
    if ($("tab-live").hidden) return;
    if (e.code === "Space") { e.preventDefault(); saveCurrent(); }
    else if (e.key === "f" || e.key === "F") setting("foil");
    else if (e.key === "x" || e.key === "X") $("proxyBtn").click();
    else if (e.key === "a" || e.key === "A") setting("auto");
    else if (e.key === "r" || e.key === "R") $("collectBtn").click();
    else if (e.key === "s" || e.key === "S") $("modeBtn").click();
    else if ((e.key === "w" || e.key === "W") && selected != null) markWrong();
    else if ((e.key === "p" || e.key === "P") && selected != null) otherPrinting();
  });

  // ---------- "which card is it?" ----------
  // live: the card under the camera (saves it and remembers the right answer).
  // crop: a collected scan in the Train tab (just labels it).
  let pickFor = null, searchT, searchN = 0;
  async function markWrong() {
    const track = selected;
    if (state?.collect) render(await api("/api/wrong", { track }));
    openPicker({ live: true, track });
  }
  function openPicker(target) {
    pickFor = target;
    $("pickScan").hidden = !target.crop;
    if (target.crop) $("pickScan").src = "/captures/" + target.crop;
    $("pickResults").innerHTML = '<p class="pick-hint">Type at least 2 letters of the card\'s name</p>';
    $("pick").hidden = false;
    $("pickInput").value = ""; $("pickInput").focus();
  }
  // Right card, wrong set: list every printing of it (Scryfall's full list when online).
  async function otherPrinting() {
    const c = state?.cards.find(x => x.track === selected)?.card;
    if (!c) return;
    openPicker({ live: true, track: selected });
    $("pickInput").value = c.name;
    $("pickResults").innerHTML = '<p class="pick-hint">Looking up every printing…</p>';
    const n = ++searchN;
    try {
      const cards = await api(`/api/printings?name=${encodeURIComponent(c.name)}&foil=${state.foil ? 1 : 0}`);
      if (n === searchN) showPicks(cards, c.id);
    } catch (e) { if (n === searchN) $("pickResults").innerHTML = '<p class="pick-hint">Couldn\'t look up the printings</p>'; }
  }
  function showPicks(cards, current) {
    $("pickResults").innerHTML = cards.length ? cards.map(c => `<button class="pick-card${c.id === current ? " is-current" : ""}" data-id="${esc(c.id)}" data-name="${esc(c.name)}">
        <img src="${esc(c.image.replace("version=grid", "version=thumb"))}" alt="" loading="lazy">
        <b>${esc(c.name)}</b><span>${esc(c.set)} #${esc(c.number)} · ${money(c.price)}</span></button>`).join("")
      : '<p class="pick-hint">No card by that name in the database</p>';
  }
  function closePicker() { $("pick").hidden = true; pickFor = null; }
  $("pickClose").onclick = closePicker;
  $("pick").onclick = e => { if (e.target === $("pick")) closePicker(); };
  $("pickInput").oninput = () => {
    clearTimeout(searchT);
    searchT = setTimeout(async () => {
      const q = $("pickInput").value.trim(), n = ++searchN;
      if (q.length < 2) { $("pickResults").innerHTML = '<p class="pick-hint">Type at least 2 letters of the card\'s name</p>'; return; }
      const cards = await api("/api/search?q=" + encodeURIComponent(q));
      if (n !== searchN) return;     // a newer search already answered
      showPicks(cards);
    }, 180);
  };
  $("pickInput").onkeydown = e => { if (e.key === "Enter") $("pickResults").querySelector(".pick-card")?.click(); };
  $("pickResults").onclick = async e => {
    const b = e.target.closest(".pick-card"); if (!b || !pickFor) return;
    const target = pickFor; closePicker();
    if (target.live) {
      render(await api("/api/correct", { id: b.dataset.id, foil: state.foil, track: target.track }));
      toast(`Saved ${b.dataset.name}` + (state.collect ? " and noted it for training" : ""));
    } else {
      renderTraining(await api("/api/label?" + trainQuery(), { crop: target.crop, id: b.dataset.id }));
      toast(`Labeled as ${b.dataset.name}`);
    }
  };

  // ---------- the sets of a pile ----------
  // A pile that holds only some sets (a box of boosters, a precon, bulk sorted by set) is
  // read as those sets' printings: quicker, and the printing is right (pile.py). The sets
  // are ticked here, kept by the scanner, and sent along when a sort run starts.
  let allSets = null, setsDraft = [];
  const SETS_SHOWN = 60;
  function setsShort(sets) { return sets.length > 4 ? `${sets.slice(0, 4).join(", ")} +${sets.length - 4} more` : sets.join(", "); }
  const setName = code => allSets?.find(x => x.set === code)?.name || "";
  function showSets(s) {
    const sets = s.sets || [], on = sets.length > 0;
    $("setsBtn").setAttribute("aria-pressed", on);
    $("setsTitle").textContent = on ? `Only ${setsShort(sets)}` : "Sets in this pile";
    $("setsInfo").textContent = on ? "Other sets' cards are still read, and marked" : "Any set. Tap to pick a pile's sets";
  }
  function closeSets() { $("setsPick").hidden = true; }
  let sorterBins = null;
  function showSetsBins(picked) {
    const bins = sorterBins || Object.keys(BIN_NAMES).map(Number).filter(b => b > 0).sort((a, b) => a - b);
    if (picked && !bins.includes(Number(picked))) bins.push(Number(picked));     // the one picked stays in the list
    $("setsBin").innerHTML = '<option value="">the unread bin</option>'
      + bins.map(b => `<option value="${b}">bin ${b}${BIN_NAMES[b] ? ` · ${esc(BIN_NAMES[b])}` : ""}</option>`).join("");
    $("setsBin").value = picked || "";
  }
  function renderSets() {
    setHTML($("setsChosen"), setsDraft.map(code => `<button class="set-chip" data-set="${esc(code)}" title="Take it out of the pile">${esc(code)}${setName(code) ? ` · ${esc(setName(code))}` : ""}<svg><use href="#i-close"/></svg></button>`).join(""));
    if (!allSets) return;
    const q = $("setsInput").value.trim().toLowerCase();
    // With nothing typed: the sets of the cards scanned lately first (a pile is often more of the same)
    const lately = [...new Set((state?.session || []).map(r => r.set))];
    const rows = q
      ? [...allSets.filter(x => x.set.toLowerCase() === q),
         ...allSets.filter(x => x.set.toLowerCase() !== q && (x.set.toLowerCase().startsWith(q) || x.name.toLowerCase().includes(q)))]
      : [...allSets.filter(x => lately.includes(x.set)), ...allSets.filter(x => !lately.includes(x.set))];
    const more = rows.length - SETS_SHOWN;
    $("setsList").innerHTML = rows.length ? rows.slice(0, SETS_SHOWN).map(x => `<button class="set-row" data-set="${esc(x.set)}" aria-pressed="${setsDraft.includes(x.set)}">
        <i></i><code>${esc(x.set)}</code><span>${esc(x.name)}</span><small>${Number(x.cards).toLocaleString()} cards</small></button>`).join("")
        + (more > 0 ? `<p class="pick-hint">and ${more.toLocaleString()} more: type a set's name or code</p>` : "")
      : `<p class="pick-hint">${allSets.length ? "No set by that name or code in the card database" : "The card database has no sets yet"}</p>`;
  }
  async function openSets() {
    setsDraft = [...(state?.sets || [])];
    $("setsInput").value = "";
    $("setsBinRow").hidden = !state?.sorter;
    showSetsBins(state?.sets_bin ? String(state.sets_bin) : "");
    if (state?.sorter && !sorterBins) {     // the bins this sorter really has (one module: 1, 2 and the end bin)
      fetch("/api/machine").then(r => r.json()).then(m => {
        if (!m.model || !Array.isArray(m.bins) || !m.bins.length) return;
        sorterBins = m.bins.map(Number).filter(b => b > 0).sort((a, b) => a - b);
        if (!$("setsPick").hidden) showSetsBins($("setsBin").value);
      }).catch(() => {});
    }
    $("setsPick").hidden = false;
    renderSets();
    if (!allSets) {
      $("setsList").innerHTML = '<p class="pick-hint">Loading the sets…</p>';
      try { allSets = (await api("/api/pile/sets")).sets || []; }
      catch (e) { $("setsList").innerHTML = '<p class="pick-hint">Couldn\'t load the sets. Close this and try again</p>'; return; }
      renderSets();
    }
    if (!isPhone) $("setsInput").focus();
  }
  async function saveSets(sets) {
    const bin = $("setsBin").value ? Number($("setsBin").value) : null;
    closeSets();
    render(await api("/api/settings", { sets, sets_bin: bin }));
    toast(sets.length ? `This pile is read as ${setsShort(sets)} only` : "Any set: every card is looked up among all sets");
  }
  $("setsBtn").onclick = openSets;
  $("setsClose").onclick = closeSets;
  $("setsPick").onclick = e => { if (e.target === $("setsPick")) closeSets(); };
  $("setsInput").oninput = renderSets;
  $("setsInput").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("setsList").querySelector(".set-row")?.click(); } };
  $("setsDone").onclick = () => saveSets(setsDraft);
  $("setsClear").onclick = () => saveSets([]);
  $("setsChosen").onclick = e => {
    const b = e.target.closest(".set-chip"); if (!b) return;
    setsDraft = setsDraft.filter(code => code !== b.dataset.set); renderSets();
  };
  $("setsList").onclick = e => {
    const b = e.target.closest(".set-row"); if (!b) return;
    const code = b.dataset.set;
    setsDraft = setsDraft.includes(code) ? setsDraft.filter(x => x !== code) : [...setsDraft, code];
    if ($("setsInput").value) { $("setsInput").value = ""; }    // ticked: back to the whole list for the next one
    renderSets();
    if (!isPhone) $("setsInput").focus();
  };

  // ---------- train tab ----------
  let reviewShow = "need", training = null;
  const includeAuto = () => $("includeAuto").checked;
  try { $("includeAuto").checked = localStorage.getItem("mtg-scanner-include-auto") !== "0"; } catch (e) {}
  const trainQuery = () => `show=${reviewShow}&auto=${includeAuto() ? 1 : 0}`;
  const VERDICTS = { "saved": "Confirmed", "auto-saved": "Auto-saved", "corrected": "Corrected", "wrong": "Marked wrong", "ignore": "Skipped" };

  async function loadTraining() { try { renderTraining(await api("/api/training?" + trainQuery())); } catch (e) {} }

  function renderTraining(t) {
    training = t;
    $("trTotal").textContent = t.counts.total.toLocaleString();
    $("trLabeled").textContent = t.counts.labeled.toLocaleString();
    $("trReady").textContent = t.ready.toLocaleString();
    $("trLearned").textContent = t.learned.toLocaleString();
    $("trainBtn").disabled = !t.ready && !t.learned;
    for (const b of $("reviewSeg").children) b.setAttribute("aria-pressed", b.dataset.v === reviewShow);
    $("scanGrid").innerHTML = t.scans.length ? t.scans.map(r => {
      const verdict = r.verdict || (r.result === "unknown" ? "unknown" : "");
      const label = r.true_name || (r.result === "unknown" ? "Not recognized" : r.name);
      const guess = r.true_name && r.name && r.true_name !== r.name ? `<span>guessed ${esc(r.name)}</span>` : "";
      const right = !r.true_name && r.result === "recognized" && r.verdict !== "wrong" ? `<button class="btn" data-act="right" title="The guess is right">Right</button>` : "";
      return `<div class="scan" data-crop="${esc(r.crop)}">
        <img src="/captures/${esc(r.crop)}" alt="" loading="lazy">
        <div class="name">${esc(label)}</div>
        <div class="meta-line">${verdict ? `<span class="verdict v-${verdict}">${VERDICTS[verdict] || "Unknown"}</span>` : ""}${guess}<span>${esc(r.time.slice(5, 16))}</span></div>
        <div class="acts">${right}<button class="btn" data-act="pick">${r.true_name ? "Change" : "Which card?"}</button>${r.verdict === "ignore" ? "" : '<button class="btn ghost" data-act="ignore" title="Bad picture, don\'t learn from it">Skip</button>'}</div>
      </div>`;
    }).join("") : `<p class="grid-empty">${t.counts.total ? "Nothing needs a label. Nice work." : "No scans yet. Turn on Collect scans, then scan some cards."}</p>`;
  }

  $("scanGrid").onclick = async e => {
    const b = e.target.closest("[data-act]"); if (!b) return;
    const crop = b.closest(".scan").dataset.crop;
    if (b.dataset.act === "pick") return openPicker({ crop });
    renderTraining(await api("/api/label?" + trainQuery(), { crop, verdict: b.dataset.act === "right" ? "saved" : "ignore" }));
  };
  $("reviewSeg").onclick = e => { const b = e.target.closest("button"); if (b) { reviewShow = b.dataset.v; loadTraining(); } };
  $("includeAuto").onchange = () => { try { localStorage.setItem("mtg-scanner-include-auto", includeAuto() ? "1" : "0"); } catch (e) {} loadTraining(); };
  $("trainBtn").onclick = async () => {
    const btn = $("trainBtn"); btn.disabled = true; btn.lastChild.textContent = "Training…";
    try {
      const r = await api("/api/train", { include_auto: includeAuto() });
      toast(r.added || r.removed ? `Learned ${r.added} new scan${r.added === 1 ? "" : "s"}` + (r.removed ? `, forgot ${r.removed}` : "") : "Already up to date");
    } finally { btn.lastChild.textContent = "Train now"; loadTraining(); }
  };
  $("forgetBtn").onclick = async () => {
    if (!confirm("Forget everything the scanner learned from your scans? Your collected scans stay, so you can train again.")) return;
    const r = await api("/api/forget", {}); toast(`Forgot ${r.removed} learned scans`); loadTraining();
  };

  // ---------- camera picker ----------
  let camIndex = undefined;
  async function loadCameras() {
    let cams = [];
    try { cams = await api("/api/cameras"); } catch (e) {}
    const sel = $("camSelect"), cur = state?.camera;
    const opts = cams.map(c => `<option value="${c.index}">${esc(c.name)}</option>`);
    if (!cur) opts.unshift(`<option value="" disabled>${state?.status === "waiting" ? "No camera" : "Demo photos"}</option>`);
    if (!cams.length) opts.push('<option value="" disabled>No cameras found</option>');
    if (navigator.mediaDevices) opts.push(`<option value="browser" ${canUseDevice ? "" : "disabled"}>This ${deviceWord}'s camera${deviceHint ? " · " + deviceHint : ""}</option>`);
    sel.innerHTML = opts.join("");
    sel.value = cur ? (cur.browser ? "browser" : String(cur.index)) : "";
    camIndex = cur?.index;
  }
  $("camSelect").onchange = async e => {
    const sel = e.target, name = sel.selectedOptions[0].textContent;
    const index = /^-?\d+$/.test(sel.value) ? +sel.value : sel.value;   // "pi" is the sorter Pi's camera
    if (sel.value === "browser") {
      $("camPick").classList.add("busy");
      if (!await startDeviceCamera()) sel.value = camIndex ?? "";
      $("camPick").classList.remove("busy");
      return;
    }
    if (device.on) stopDeviceCamera(false);   // the scanner switches straight to the chosen camera
    $("camPick").classList.add("busy");
    $("camStatus").textContent = `Switching to ${name}…`;
    try {
      const r = await fetch("/api/camera", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ index, name }) });
      const body = await r.json();
      if (!r.ok) { toast(body.error || "Couldn't switch camera"); sel.value = camIndex ?? ""; }
      else { render(body); camIndex = index; toast(`Using ${name}`); }
    } catch (err) { toast("Couldn't switch camera"); sel.value = camIndex ?? ""; }
    $("camPick").classList.remove("busy");
  };
  // Refresh the list when it's opened, so newly plugged-in cameras show up.
  $("camSelect").addEventListener("mousedown", () => { if (!$("camPick").classList.contains("busy")) refreshCams(); });
  let camsLoadedAt = 0;
  function refreshCams() { if (Date.now() - camsLoadedAt > 5000) { camsLoadedAt = Date.now(); loadCameras(); } }

  // ---------- tabs ----------
  function moveTabIndicator() {
    const b = document.querySelector('.tabs button[aria-selected="true"]'), ind = $("tabInd");
    ind.style.width = b.offsetWidth + "px";
    ind.style.transform = `translateX(${b.offsetLeft}px)`;
  }
  function showTab(name) {
    const b = document.querySelector(`.tabs button[data-tab="${name}"]`); if (!b) return;
    for (const x of document.querySelectorAll(".tabs button")) x.setAttribute("aria-selected", x === b);
    for (const s of document.querySelectorAll(".tab")) s.hidden = s.id !== "tab-" + name;
    moveTabIndicator();
    if (name === "train") loadTraining();
    history.replaceState(null, "", name === "live" ? location.pathname : "#" + name);
    nextPoll();
  }
  for (const b of document.querySelectorAll(".tabs button")) b.onclick = () => showTab(b.dataset.tab);
  addEventListener("resize", moveTabIndicator);
  document.fonts?.ready.then(moveTabIndicator);

  // ---------- photos ----------
  let photoResults = [];
  async function scanPhotos(files) {
    files = [...files];
    if (!files.length) return;
    $("photoBar").hidden = false; $("photoSummary").textContent = `Scanning ${files.length} photo${files.length > 1 ? "s" : ""}…`;
    $("addAllBtn").disabled = true;
    const fd = new FormData(); for (const f of files) fd.append("photos", f);
    // The pictures shown for photos that weren't recognized, by their place in the upload
    // (a phone names every photo image.jpg).
    const urls = files.map(f => URL.createObjectURL(f)), kept = new Set();
    try {
      const r = await fetch("/api/photos", { method: "POST", body: fd });
      if (r.status === 401) { location.href = "/lock?next=" + encodeURIComponent("/scan#photos"); return; }
      const js = await r.json().catch(() => null);
      if (!r.ok || !Array.isArray(js)) { toast(js?.error || "Couldn't scan the photos. Try again"); return; }
      const results = js.map(x => {
        const preview = x.card ? undefined : urls[x.index];
        if (preview) kept.add(x.index);
        return { ...x, preview, added: false, foil: false };
      });
      photoResults = [...results, ...photoResults];
    } catch (e) {
      toast("Couldn't reach the scanner. Check the connection and try again");
    } finally {
      urls.forEach((u, i) => { if (!kept.has(i)) URL.revokeObjectURL(u); });
      $("photoBar").hidden = !photoResults.length;
      renderPhotos();
    }
  }

  function renderPhotos() {
    const found = photoResults.filter(p => p.card);
    const waiting = found.filter(p => !p.added);
    $("photoSummary").textContent = `${found.length} of ${photoResults.length} recognized` + (waiting.length < found.length ? ` · ${found.length - waiting.length} added` : "");
    $("addAllBtn").disabled = !waiting.length;
    $("photoGrid").innerHTML = photoResults.map((p, i) => p.card ? `<div class="panel photo">
        <img src="${esc(p.card.image)}" alt="${esc(p.card.name)}" loading="lazy">
        <div class="name">${esc(p.card.name)}</div>
        <div class="sub">${esc(p.card.set)} #${esc(p.card.number)}${p.card.match === "fair" ? " · check the set" : ""}${pocketShort(p.card)}</div>
        <div class="row"><b>${money(p.card.price)}</b><span class="pill bin-${p.card.bin}">${BIN_WORD} ${p.card.bin}</span></div>
        <div class="row"><label><input type="checkbox" data-foil="${i}" ${p.foil ? "checked" : ""} ${p.added ? "disabled" : ""}> Foil</label>
          <button class="btn ${p.added ? "saved" : ""}" data-add="${i}" ${p.added ? "disabled" : ""}>${p.added ? "Added ✓" : "Add"}</button></div>
      </div>` : `<div class="panel photo">
        <img src="${esc(p.preview || "")}" alt="">
        <div class="name">${esc(p.file)}</div><div class="err">${esc(p.error)}</div>
      </div>`).join("");
  }

  async function addPhoto(i) {
    const p = photoResults[i]; if (!p || p.added) return;
    render(await api("/api/add", { id: p.card.id, foil: p.foil }));
    p.added = true;
  }

  $("photoGrid").addEventListener("click", async e => {
    const b = e.target.closest("[data-add]"); if (!b) return;
    await addPhoto(+b.dataset.add); renderPhotos(); toast("Added to collection");
  });
  $("photoGrid").addEventListener("change", e => {
    const c = e.target.closest("[data-foil]"); if (c) photoResults[+c.dataset.foil].foil = c.checked;
  });
  $("addAllBtn").onclick = async () => {
    let n = 0; for (let i = 0; i < photoResults.length; i++) if (photoResults[i].card && !photoResults[i].added) { await addPhoto(i); n++; }
    renderPhotos(); toast(`Added ${n} card${n === 1 ? "" : "s"}`);
  };
  $("photoInput").onchange = e => { scanPhotos(e.target.files); e.target.value = ""; };
  const drop = $("drop");
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); scanPhotos(e.dataTransfer.files); });

  buildControls();
  applyLook();
  if (window.scanFor) scanFor($("scanForRow"), $("scanFor"), { toast });
  if (window.scanFor) deviceFor = scanFor($("deviceForRow"), $("deviceFor"), { toast, device: true, headers: scannerHeaders, ready: () => device.on,
    changed: (d) => {
      device.scanFor = d.user === d.me ? "" : d.user;
      try { localStorage.setItem("mtg-scan-for", device.scanFor); } catch (e) {}
    } });
  // Other pages link straight to a tab (/scan#photos) or to the look (/scan?customize).
  if (/^#(photos|train)$/.test(location.hash)) showTab(location.hash.slice(1));
  if (new URLSearchParams(location.search).has("customize")) setDrawer(true);
  poll();
})();
