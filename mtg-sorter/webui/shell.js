// SortR's frame, the same on every page. On a computer: a sidebar with one link per section
// (Home, Scanner, Collection, Decks, Trades, Explore, Machine, Settings), and a bar along the
// top with the page's name, search (Ctrl K), the light/dark switch and who's logged in. A
// section's other pages are a row of tabs under that bar, only while you're in the section.
// On a phone: the page's name at the top and a tab bar along the bottom (Home, Scanner,
// Collection, Decks, More), More rising as a sheet with the other sections.
// Also: a dot on Settings when the Pi's check-up finds a problem, panels that fold down to
// their title (data-fold), and the search palette that jumps to any page, any card you own or
// an action. Load it right after the header.
(() => {
  const ICONS = {
    explore: '<circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m15.5 8.5-2 5-5 2 2-5 5-2Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    home: '<path d="M4 11.5 12 5l8 6.5V19a1.5 1.5 0 0 1-1.5 1.5H15v-5.5H9v5.5H5.5A1.5 1.5 0 0 1 4 19v-7.5Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    scan: '<path d="M4 8a2 2 0 0 1 2-2h2l1.5-2h5L16 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><circle cx="12" cy="12.5" r="3.5" fill="none" stroke="currentColor" stroke-width="1.7"/>',
    collection: '<rect x="7" y="3.5" width="12" height="15" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M5 7v11.5A2.5 2.5 0 0 0 7.5 21H15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    decks: '<rect x="9" y="4" width="10" height="14" rx="1.8" transform="rotate(12 14 11)" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="5" y="5" width="10" height="14" rx="1.8" transform="rotate(-8 10 12)" fill="none" stroke="currentColor" stroke-width="1.6"/>',
    wishlist: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    offers: '<path d="M5 9h13l-3.5-3.5M19 15H6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    review: '<rect x="5" y="3.5" width="14" height="17" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m8.500 12.500 2.500 2.500 4.500-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    sealed: '<rect x="4.500" y="7.500" width="15" height="12.500" rx="1.800" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M4.500 11.500h15M12 7.500V20M12 7.500C10 4 7 4 7.500 6c.2 1 2 1.500 4.500 1.500Zm0 0C14 4 17 4 16.500 6c-.2 1-2 1.500-4.500 1.500Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>',
    places: '<path d="M4 8.5 12 4l8 4.5v7L12 20l-8-4.5v-7Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="m4 8.5 8 4.5 8-4.5M12 13v7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    history: '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 8v4.5l3 2" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    bins: '<path d="M3.5 9h17l-1.5 10.5h-14L3.5 9ZM8 9V5.5h8V9" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M12 12v4.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    calibrate: '<path d="M5 7h8m4 0h2M5 12h3m4 0h7M5 17h10m4 0h0" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><circle cx="15" cy="7" r="2" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="10" cy="12" r="2" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="17" cy="17" r="2" fill="none" stroke="currentColor" stroke-width="1.7"/>',
    passes: '<path d="M4 7h9a4 4 0 0 1 0 8H7m0 0 3-3m-3 3 3 3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M17 17h3M17 20h3" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    machine: '<path d="M13 3 5 13.5h6L10 21l8-10.5h-6L13 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    cards: '<circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m15 15 5 5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    games: '<path d="M5 20v-6M12 20V5M19 20v-9" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
    play: '<rect x="4" y="4" width="16" height="16" rx="3" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="9" cy="9" r="1.4" fill="currentColor"/><circle cx="15" cy="15" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/>',
    health: '<path d="M3 12h4l2.5-6 4 12 2.5-6H21" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    lights: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.6 10.8c.7.6 1.1 1.3 1.1 2.2h5c0-.9.4-1.6 1.1-2.2A6 6 0 0 0 12 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    maintenance: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    settings: '<circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    sets: '<rect x="4" y="4" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.7"/><rect x="13" y="4" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.7"/><rect x="4" y="13" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M13 16.5h7M16.5 13v7" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    news: '<path d="M5 5.5h11.5V18a2 2 0 0 0 2 2H6.5A1.5 1.5 0 0 1 5 18.5v-13Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M16.5 9H19v9a2 2 0 0 1-2.5 2M8 9h5.5M8 12.5h5.5M8 16h3.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    rules: '<path d="M12 6.5C10 5 7 4.500 4 5v13c3-.5 6 0 8 1.500 2-1.500 5-2 8-1.500V5c-3-.5-6 0-8 1.500Zm0 0V19.500" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    boosters: '<rect x="6.5" y="3.5" width="11" height="17" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M6.5 7h11M6.5 17h11" stroke="currentColor" stroke-width="1.7"/><path d="M12 9.3c.3 1.7 1 2.4 2.7 2.7-1.7.3-2.4 1-2.7 2.7-.3-1.7-1-2.4-2.7-2.7 1.7-.3 2.4-1 2.7-2.7Z" fill="currentColor"/>',
    more: '<circle cx="6" cy="12" r="1.6" fill="currentColor"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/><circle cx="18" cy="12" r="1.6" fill="currentColor"/>',
    search: '<circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    sun: '<circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    moon: '<path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    auto: '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor"/>',
    bolt: '<path d="M13 3 5 13.5h6L10 21l8-10.5h-6L13 3Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    photos: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="9" cy="10" r="1.8" fill="currentColor"/><path d="m4 17 5-4.5 4 3.5 3-2.5 4.5 4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    enter: '<path d="M19 6v5a3 3 0 0 1-3 3H6m0 0 4-4m-4 4 4 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    side: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M9.5 4.5v15" stroke="currentColor" stroke-width="1.7"/>',
  };
  // Every page, then the section each one is in. The menu shows only the sections; a
  // section's pages are its tabs, the first being the one the menu opens. The first four
  // sections are the phone's tab bar, with the others in its More sheet.
  const PAGES = [
    { key: "home", href: "/", label: "Home", desc: "Everything at a glance" },
    { key: "scan", href: "/scan", label: "Scanner", desc: "Scan cards with the camera or photos" },
    { key: "collection", href: "/collection", label: "Collection", desc: "Every card you've saved, stats and exports" },
    { key: "sets", href: "/sets", label: "Sets", desc: "How complete each set is, and spares to trade" },
    { key: "offers", href: "/offers", label: "Trades", desc: "Look at members' cards and trade with them" },
    { key: "wishlist", href: "/wishlist", label: "Wishlist", desc: "Cards you want, and your trade binder" },
    { key: "news", href: "/news", label: "News", desc: "New sets, previews and ban announcements" },
    { key: "boosters", href: "/boosters", label: "Boosters", desc: "Collector packs ranked by their chase cards" },
    { key: "cards", href: "/cards", label: "Card lookup", desc: "Any card, with Canadian prices" },
    { key: "rules", href: "/rules", label: "Rules", desc: "The rulebook, and what every keyword means" },
    { key: "review", href: "/review", label: "Check scans", desc: "Cards the scanner wasn't sure about" },
    { key: "places", href: "/places", label: "Places", desc: "Which box, binder or deck each card is in" },
    { key: "sealed", href: "/sealed", label: "Sealed & graded", desc: "Boxes and slabs: what you paid, what they're worth" },
    { key: "history", href: "/history", label: "Scan history", desc: "Past scanning sessions" },
    { key: "decks", href: "/decks", label: "Decks", desc: "Build decks, check them and find upgrades" },
    { key: "play", href: "/play", label: "Play", desc: "Life counter, on one phone or everyone's" },
    { key: "games", href: "/games", label: "Games", desc: "Who wins, with which deck, and every game" },
    { key: "machine", href: "/machine", label: "Machine", desc: "Test the servos and feeder" },
    { key: "passes", href: "/machine/passes", label: "Sort in passes", desc: "More piles than bins: every color, or A to Z" },
    { key: "calibrate", href: "/machine/calibrate", label: "Calibrate", desc: "Set up the Mault sorter's servos and sensors" },
    { key: "health", href: "/machine/health", label: "Machine health", desc: "Everything the sorter reports, live" },
    { key: "bins", href: "/bins", label: "Bins", desc: "What goes in each bin" },
    { key: "lights", href: "/lights", label: "Lights", desc: "Color of the light strip" },
    { key: "settings", href: "/settings", label: "Settings", desc: "Accounts, alerts, PIN lock and the look" },
    { key: "maintenance", href: "/maintenance", label: "Maintenance", desc: "Health, updates, backups" },
  ];
  const SECTIONS = [
    { key: "home", label: "Home", pages: ["home"] },
    { key: "scan", label: "Scanner", pages: ["scan", "review", "history"] },
    { key: "collection", label: "Collection", pages: ["collection", "sets", "places", "sealed"] },
    { key: "decks", label: "Decks", pages: ["decks", "play", "games"] },
    { key: "offers", label: "Trades", pages: ["offers", "wishlist"] },
    { key: "explore", label: "Explore", pages: ["cards", "rules", "boosters", "news"] },
    { key: "machine", label: "Machine", pages: ["machine", "bins", "passes", "calibrate", "health", "lights"] },
    { key: "settings", label: "Settings", pages: ["settings", "maintenance"] },
  ];
  // Shorter names where the section already says the rest.
  const TAB_NAME = { sealed: "Sealed", scan: "Scan", collection: "Cards", machine: "Controls", passes: "Passes", health: "Health" };
  const TABS = SECTIONS.slice(0, 4);                    // the phone's tab bar
  const LOOK_KEY = "mtg-scanner-look";
  const page = k => PAGES.find(p => p.key === k);
  const here = location.pathname.replace(/\/+$/, "") || "/";
  const current = PAGES.find(p => p.href === here)?.key || (here === "/" || here === "/home" ? "home" : "");
  const herePage = page(current);
  const icon = (k, cls = "nav-ico") => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[k] || ""}</svg>`;
  const cur = p => p.key === current ? ' aria-current="page"' : "";
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const root = document.documentElement;

  // ---------- what this account can open ----------
  // The page already knows what this account lacks (prefs.js), so the menus are drawn right
  // the first time; /api/me, further down, has the last word.
  const NEEDS = { machine: "machine", passes: "machine", calibrate: "machine", health: "machine", lights: "machine", maintenance: "admin", scan: "scan", review: "scan", bins: "scan", history: "scan" };
  // In a member's account (manage.js) the owner has everything of theirs, just not the scanner.
  const managing = window.SortRManage?.who;
  if (managing) { NEEDS.scan = "admin"; for (const k of ["review", "bins", "history"]) delete NEEDS[k]; }
  let blocked = new Set(Object.entries(NEEDS).filter(([, perm]) => root.classList.contains("lacks-" + perm)).map(([key]) => key));
  // No sorter to set up: the Bins page is this member's own scanning piles, next to the scanner.
  function noMachine() {
    const b = page("bins"), from = SECTIONS.find(s => s.key === "machine"), to = SECTIONS.find(s => s.key === "scan");
    b.label = "Scan piles"; b.desc = "Where each card goes when you scan";
    if (!from.pages.includes("bins")) return;
    from.pages = from.pages.filter(k => k !== "bins");
    to.pages.splice(1, 0, "bins");
  }
  if (root.classList.contains("lacks-machine")) noMachine();
  const pagesOf = s => s.pages.filter(k => !blocked.has(k));       // a section's pages for this account
  const mySection = () => SECTIONS.find(s => s.pages.includes(current));
  const secLink = (s, more = "") => {
    const pages = pagesOf(s); if (!pages.length) return "";
    const names = pages.map(k => TAB_NAME[k] || page(k).label);
    return `<a href="${page(pages[0]).href}" data-sec="${s.key}"${s === mySection() ? ` aria-current="${current === pages[0] ? "page" : "true"}"` : ""} title="${esc(pages.length > 1 ? names.join(", ") : s.label)}">${icon(s.key)}<span>${more ? `<b>${esc(s.label)}</b><small>${esc(pages.length > 1 ? names.join(" · ") : page(pages[0]).desc)}</small>` : esc(s.label)}</span></a>`;
  };

  const header = document.querySelector("header.top");
  if (!header) return;
  root.classList.add("has-shell");
  // The logo goes home, and the brand gets its colored tile.
  let brand = header.querySelector(".brand");
  if (brand && brand.tagName !== "A") {
    const a = document.createElement("a");
    a.className = brand.className; a.href = "/"; a.innerHTML = brand.innerHTML; a.setAttribute("aria-label", "SortR home");
    brand.replaceWith(a); brand = a;
  }
  if (brand) brand.innerHTML = `<span class="logo-tile"><svg class="logo" viewBox="0 0 24 24"><use href="#i-logo"/></svg></span><span class="wordmark">Sort<b>R</b></span>`;

  // ---------- the sidebar (a computer) ----------
  const side = document.createElement("aside");
  side.className = "side"; side.setAttribute("aria-label", "SortR");
  side.innerHTML = `
    <a class="side-brand" href="/" aria-label="SortR home"><span class="logo-tile"><svg class="logo" viewBox="0 0 24 24"><use href="#i-logo"/></svg></span><span class="wordmark">Sort<b>R</b></span></a>
    <nav class="side-nav" aria-label="Sections"></nav>
    <div class="side-foot">
      <a class="side-health" href="/maintenance" hidden><i class="dot"></i><span><b>Checking…</b><small>SortR health</small></span></a>
      <div class="side-row"><div class="side-who" hidden></div><button type="button" class="side-btn" data-collapse aria-label="Smaller sidebar" title="Smaller sidebar">${icon("side")}</button></div>
    </div>`;
  document.body.prepend(side);
  // "Skip to the page" for the keyboard: the first stop, before the sidebar's links.
  const skip = document.createElement("a");
  skip.className = "skip-link"; skip.href = "#page-content"; skip.textContent = "Skip to the page";
  skip.onclick = e => {
    // The page's content comes after this script, so it's looked up when the link is used.
    // Machine and Maintenance have no <main>: their first block after the top bar is it.
    const target = document.querySelector("main") || (() => {
      for (let el = header?.nextElementSibling; el; el = el.nextElementSibling) {
        if (!/^(SCRIPT|STYLE|ASIDE|NAV|SVG)$/i.test(el.tagName) && !el.hidden && !el.classList.contains("tab-bar")) return el;
      }
      return null;
    })();
    if (!target) return;
    e.preventDefault();
    if (!target.id) target.id = "page-content";
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
    target.focus();
  };
  document.body.prepend(skip);
  try { if (localStorage.getItem("sortr-side") === "mini") root.classList.add("side-mini"); } catch (e) {}
  side.querySelector("[data-collapse]").onclick = () => {
    root.classList.add("side-moves");
    const mini = root.classList.toggle("side-mini");
    try { localStorage.setItem("sortr-side", mini ? "mini" : ""); } catch (e) {}
  };

  // ---------- the top bar: the page's name and the tools ----------
  if (herePage) {
    const head = document.createElement("div");
    head.className = "page-head";
    head.innerHTML = `<span class="page-ico">${icon(herePage.key)}</span><span class="page-txt"><h1 class="page-title">${esc(herePage.label)}</h1><small class="page-desc">${esc(herePage.desc)}</small></span>`;
    (brand || header.firstChild)?.after(head);
    document.title = herePage.key === "home" ? "SortR" : `${herePage.label} · SortR`;
  }
  const tools = document.createElement("div");
  tools.className = "top-tools";
  tools.innerHTML = `<button type="button" class="tool-btn search-btn" data-palette aria-label="Search">${icon("search")}<span>Search cards, pages…</span><kbd>${isMac ? "⌘" : "Ctrl"} K</kbd></button>
    <button type="button" class="tool-btn" data-theme-toggle aria-label="Light or dark">${icon("auto")}</button>`;
  header.append(tools);
  // The section's pages, as tabs under the bar.
  const subNav = document.createElement("nav");
  subNav.className = "sub-nav"; subNav.hidden = true;
  header.after(subNav);

  // ---------- the tab bar (a phone) ----------
  const bar = document.createElement("nav");
  bar.className = "tab-bar"; bar.setAttribute("aria-label", "Sections");
  document.body.append(bar);
  // Draws the three menus for what this account can open.
  function drawMenus() {
    side.querySelector(".side-nav").innerHTML = `<div class="side-sec">${SECTIONS.map(s => secLink(s)).join("")}</div>`;
    const rest = SECTIONS.slice(TABS.length), inRest = rest.includes(mySection());
    bar.innerHTML = TABS.map(s => secLink(s)).join("")
      + `<button type="button" class="menu-btn" aria-haspopup="true" aria-expanded="false"${inRest ? ' aria-current="true"' : ""}>${icon("more")}<span>More</span></button>`;
    const sec = mySection(), pages = sec ? pagesOf(sec) : [];
    subNav.hidden = pages.length < 2 || !pages.includes(current);
    if (sec) subNav.setAttribute("aria-label", sec.label);
    subNav.innerHTML = subNav.hidden ? "" : pages.map(k => `<a href="${page(k).href}" data-key="${k}"${cur(page(k))}>${esc(TAB_NAME[k] || page(k).label)}</a>`).join("");
    const on = subNav.querySelector("[aria-current]");
    if (on) subNav.scrollLeft = on.offsetLeft - (subNav.clientWidth - on.offsetWidth) / 2;   // on a phone the row can be wider than the screen
  }
  drawMenus();
  // Card changes the last page had no answer for yet when it was left (collection.js): kept in
  // this tab with the account they belong to, and sent from here in their order. One that did
  // arrive isn't made twice (its `tap` id), so each stays here until it's answered.
  const LEFT = "left-changes";
  const left = now => {
    try {
      if (!now) return JSON.parse(sessionStorage.getItem(LEFT) || "[]");
      if (now.length) sessionStorage.setItem(LEFT, JSON.stringify(now)); else sessionStorage.removeItem(LEFT);
    } catch (e) { }
    return now || [];
  };
  window.SortRLeft = {
    sent: null,
    keep(jobs) {
      const member = window.SortRManage?.who?.username || "";
      if (jobs.length) left([...left(), ...jobs.map(j => ({ ...j, member }))]);
    },
    send() {
      if (!left().length) return;
      const ask = window.SortRManage?.plain || window.fetch;
      this.sent = (async () => {
        for (let j; (j = left()[0]);) {
          const headers = { "Content-Type": "application/json", ...(j.member ? { "X-Manage-Account": j.member } : {}) };
          try { await ask(j.path, { method: "POST", headers, body: JSON.stringify(j.body) }); } catch (e) { return; }   // no signal: the next page tries
          left(left().slice(1));
        }
      })();
    },
  };
  window.SortRLeft.send();
  // Room for a list that is still loading: as tall as it was the last time on this device, in
  // --room (the page's CSS uses it while the list is empty).
  window.SortRRoom = el => {
    const key = `room:${location.pathname}#${el.id}`;      // (not mtg- or sortr-: it stays on this device)
    try { const px = +localStorage.getItem(key); if (px) el.style.setProperty("--room", px + "px"); } catch (e) { }
    addEventListener("pagehide", () => {
      if (!el.firstElementChild || !el.offsetHeight) return;
      try { localStorage.setItem(key, el.offsetHeight); } catch (e) { }
    });
  };
  root.classList.add("has-tab-bar");
  // Scrolling down a page tucks the tab bar away so there's more to read; scrolling up, or
  // reaching the bottom of the page, brings it back.
  let lastY = scrollY, barTick = false;
  addEventListener("scroll", () => {
    if (barTick) return; barTick = true;
    requestAnimationFrame(() => {
      barTick = false;
      const y = scrollY, dy = y - lastY;
      if (Math.abs(dy) < 6) return;
      const atEnd = innerHeight + y >= document.documentElement.scrollHeight - 4;
      bar.classList.toggle("away", dy > 0 && y > 80 && !atEnd && sheet.hidden);
      lastY = y;
    });
  }, { passive: true });

  // The sheet that rises from the tab bar with the other sections.
  const sheet = document.createElement("div");
  sheet.className = "more-sheet"; sheet.hidden = true;
  sheet.innerHTML = `<div class="more-scrim"></div><nav class="more-list" aria-label="More sections"><i class="grab"></i><div class="more-body"></div></nav>`;
  document.body.append(sheet);
  const list = sheet.querySelector(".more-body");
  function setMenu(show) {
    const btn = bar.querySelector(".menu-btn");
    sheet.hidden = !show;
    btn.setAttribute("aria-expanded", show);
    if (show) {
      list.innerHTML = SECTIONS.slice(TABS.length).map(s => secLink(s, "more")).join("");
      if (window.MTGHealth) markHealth(window.MTGHealth);
      (list.querySelector("[aria-current]") || list.querySelector("a"))?.focus({ preventScroll: true });
    } else btn.focus({ preventScroll: true });
  }
  document.addEventListener("click", e => {
    const b = e.target.closest(".menu-btn");
    if (b) { setMenu(sheet.hidden); return; }
    if (e.target.closest("[data-palette]")) { palette.open(); return; }
    if (e.target.closest("[data-theme-toggle]")) { cycleTheme(); return; }
    if (!sheet.hidden && !e.target.closest(".more-list")) setMenu(false);
  });
  document.addEventListener("keydown", e => {
    if (sheet.hidden) return;
    if (e.key === "Escape") { e.stopImmediatePropagation(); setMenu(false); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const links = [...list.querySelectorAll("a")], i = links.indexOf(document.activeElement);
      if (!links.length) return;
      e.preventDefault();
      links[(i + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length].focus();
    }
  }, true);
  addEventListener("resize", () => { if (!sheet.hidden && innerWidth > 700) setMenu(false); });

  // ---------- panels that fold ----------
  // data-fold="name" on a panel shows only its title (and the few words in data-note) until
  // it's opened; style.css keeps the rest out of sight from the start. Each stays the way it
  // was left, on every device of the account. A link to something inside opens it.
  const FOLDS = "sortr-open";
  const readFolds = () => { try { return JSON.parse(localStorage.getItem(FOLDS) || "{}") || {}; } catch (e) { return {}; } };
  function setFold(el, show, keep) {
    el.classList.toggle("open", show);
    el.querySelector(".fold-btn").setAttribute("aria-expanded", show);
    if (keep) {
      const f = readFolds(); if (show) f[el.dataset.fold] = 1; else delete f[el.dataset.fold];
      try { localStorage.setItem(FOLDS, JSON.stringify(f)); } catch (e) {}
    }
    if (show) window.dispatchEvent(new CustomEvent("sortr-fold", { detail: el.dataset.fold }));   // charts draw to the width they have now
  }
  window.SortRFold = { open: el => { const f = el?.closest?.("[data-fold]"); if (f?.querySelector(".fold-btn")) setFold(f, true); } };
  function setupFolds() {
    const was = readFolds();
    for (const el of document.querySelectorAll("[data-fold]")) {
      const h = el.querySelector("h2, h3"); if (!h || el.querySelector(".fold-btn")) continue;
      const b = document.createElement("button");
      b.type = "button"; b.className = "fold-btn";
      const words = document.createElement("span"); words.className = "fold-title"; words.append(...h.childNodes); b.append(words);
      if (el.dataset.note) { const n = document.createElement("small"); n.textContent = el.dataset.note; b.append(n); }
      b.insertAdjacentHTML("beforeend", '<svg class="fold-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>');
      b.onclick = () => setFold(el, !el.classList.contains("open"), true);
      h.append(b);
      setFold(el, !!was[el.dataset.fold]);
    }
    const to = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (to && to.closest("[data-fold]")) { window.SortRFold.open(to); to.scrollIntoView({ block: "start" }); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setupFolds); else setupFolds();

  // ---------- light / dark ----------
  // The same saved look the scanner's Customize panel writes; this only changes its theme.
  const THEMES = ["system", "dark", "light"];
  const THEME_ICON = { system: "auto", dark: "moon", oled: "moon", light: "sun" };
  const THEME_NAME = { system: "Matches this device", dark: "Dark", oled: "Black (OLED)", light: "Light" };
  function readLook() { try { return JSON.parse(localStorage.getItem(LOOK_KEY) || "{}") || {}; } catch (e) { return {}; } }
  function showTheme() {
    const t = root.dataset.theme || "system";
    for (const b of document.querySelectorAll("[data-theme-toggle]")) {
      b.innerHTML = icon(THEME_ICON[t] || "auto");
      b.title = `Theme: ${THEME_NAME[t] || t}. Click to switch`;
      b.setAttribute("aria-label", `Theme: ${THEME_NAME[t] || t}. Switch`);
    }
    const dark = t === "dark" || t === "oled" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? (t === "oled" ? "#000000" : "#0b0c12") : "#f4f5f9");
  }
  function cycleTheme() {
    const t = root.dataset.theme || "system";
    // From "Matches this device", the first press always shows a change: to the opposite of
    // what the device shows now, then to the device's own, then back to matching it.
    const deviceDark = matchMedia("(prefers-color-scheme: dark)").matches;
    const opposite = deviceDark ? "light" : "dark", own = deviceDark ? "dark" : "light";
    const base = THEMES.includes(t === "oled" ? "dark" : t) ? (t === "oled" ? "dark" : t) : "system";
    const next = base === "system" ? opposite : base === opposite ? own : "system";
    const look = readLook(); look.theme = next;
    try { localStorage.setItem(LOOK_KEY, JSON.stringify(look)); } catch (e) {}
    root.classList.add("theme-swap");
    root.dataset.theme = next;
    setTimeout(() => root.classList.remove("theme-swap"), 400);
    showTheme();
    window.dispatchEvent(new CustomEvent("mtg-look", { detail: { theme: next } }));
    window.MTG?.toast?.(`Theme: ${THEME_NAME[next]}`);
  }
  showTheme();
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", showTheme);
  new MutationObserver(showTheme).observe(root, { attributes: true, attributeFilter: ["data-theme"] });

  // ---------- the search palette ----------
  // Every card in Magic (yours first), your decks, sets, pages and actions, all from one box.
  // find.js does the matching: typos, words in any order, no apostrophes needed.
  const ACTIONS = [
    { label: "Start scanning", desc: "Open the live scanner", to: "/scan", icon: "scan", words: "camera live scan" },
    { label: "Scan photos", desc: "Pictures you already took", to: "/scan#photos", icon: "photos", words: "upload pictures images" },
    { label: "Look up any card", desc: "Rules text and Canadian prices", to: "/cards", icon: "cards", words: "search find oracle", q: "/cards?q=" },
    { label: "Customize the look", desc: "Theme, accent color, font, corners", to: "/scan?customize", icon: "settings", words: "theme color accent font dark light" },
    { label: "Switch light or dark", desc: "System, dark or light", run: () => cycleTheme(), icon: "auto", words: "theme dark light mode night" },
    { label: "Add a card by hand", desc: "One you didn't scan", to: "/collection#add", icon: "collection", words: "add manual type new" },
    { label: "Export the collection", desc: "CSV for ManaBox, Moxfield and more", to: "/collection#export", icon: "collection", words: "download csv moxfield manabox" },
    { label: "New deck", desc: "Paste a decklist and check it", to: "/decks", icon: "decks", words: "decklist build commander" },
    { label: "Life counter", desc: "Start a game", to: "/play", icon: "play", words: "life game commander damage" },
  ];
  const palette = (() => {
    const el = document.createElement("div");
    el.className = "cmdk"; el.hidden = true;
    el.innerHTML = `<div class="cmdk-scrim"></div><div class="cmdk-box" role="dialog" aria-modal="true" aria-label="Search SortR">
      <div class="cmdk-input">${icon("search")}<input type="search" placeholder="Any card, deck, set or page" autocomplete="off" spellcheck="false" aria-label="Search"
        role="combobox" aria-expanded="true" aria-controls="cmdk-list" aria-autocomplete="list"><kbd>Esc</kbd><button type="button" class="cmdk-close">Close</button></div>
      <div class="cmdk-body"><div class="cmdk-list" id="cmdk-list" role="listbox" aria-label="Results"></div><aside class="cmdk-view" aria-hidden="true" hidden></aside></div>
      <div class="cmdk-foot"><span><kbd>↑</kbd><kbd>↓</kbd> to move</span><span><kbd>Enter</kbd> to open</span><span class="cmdk-note"></span></div></div>`;
    document.body.append(el);
    const input = el.querySelector("input"), listEl = el.querySelector(".cmdk-list"), note = el.querySelector(".cmdk-note"), view = el.querySelector(".cmdk-view");
    const F = window.SortRFind;
    let own = null, copies = [], every = null, sets = null, decks = null, loading = false, items = [], sel = 0, last = null;
    let prints = { key: "", cards: [] }, printsT, viewT;
    const money = v => v == null ? "" : window.sortrMoney ? window.sortrMoney(v) : "$" + Number(v).toFixed(2);
    const small = url => url ? url.replace("version=grid", "version=thumb") : "";
    const named = (n, size) => `/api/cards/picture?size=${size}&name=${encodeURIComponent(n)}`;
    const printed = (h, size) => h.id ? `https://cards.scryfall.io/${size}/front/${h.id[0]}/${h.id[1]}/${h.id}.webp` : named(h.name, size);
    // Asked for the first time the search opens on a page; each part shows as soon as it's here.
    function load() {
      if (loading) return;
      loading = true;
      const get = (path, use) => fetch(path).then(r => r.ok ? r.json() : null).then(js => { if (js) { use(js); if (!el.hidden) render(); } else loading = false; }).catch(() => { loading = false; });
      if (!own) get("/api/collection", js => {
        const by = new Map();
        copies = js.cards || [];
        for (const c of copies) {
          const k = c.name.toLowerCase(), o = by.get(k);
          if (!o) by.set(k, { name: c.name, image: c.image, qty: c.qty || 1, price: c.price, sets: new Set([c.set]) });
          else { o.qty += c.qty || 1; o.sets.add(c.set); if ((c.price || 0) > (o.price || 0)) { o.price = c.price; o.image = c.image || o.image; } }
        }
        own = F.index([...by.values()].sort((a, b) => (b.price || 0) - (a.price || 0)), c => c.name);
        own.by = by;
      });
      if (!every) get("/api/cards/names", js => {
        every = F.index(js.cards || [], c => c[0]);
        sets = F.index(js.sets || [], x => x[1]);
        if (every.items.length) note.textContent = `${every.items.length.toLocaleString()} cards to search`;
      });
      if (!decks) get("/api/decks", js => { decks = F.index(js.decks || [], d => d.name); });
    }
    const recent = () => { try { return JSON.parse(localStorage.getItem("mtg-cards-recent") || "[]"); } catch (e) { return []; } };
    const mine = n => own?.by.get(n.toLowerCase());
    const norm = s => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
    function score(text, q) {
      const t = norm(text);
      if (t.startsWith(q)) return 3;
      if (t.split(/[\s,'-]+/).some(w => w.startsWith(q))) return 2;
      return t.includes(q) ? 1 : 0;
    }
    // One result for a card: it opens its page in Card lookup, which has your copies on it too.
    const page = n => blocked.has("cards") ? "/collection?q=" + encodeURIComponent(n) : "/cards?card=" + encodeURIComponent(n);
    function ownRow(c, kind) {
      return { kind, card: c.name, label: c.name, desc: `${[...c.sets].slice(0, 6).join(", ")}${c.sets.size > 6 ? "…" : ""}${c.qty > 1 ? ` · ×${c.qty}` : ""}`, end: money(c.price), image: small(c.image), big: c.image, href: page(c.name) };
    }
    const cardRow = (name, type, kind) => ({ kind, card: name, label: name, desc: type, image: named(name, "thumb"), big: named(name, "grid"), href: page(name) });
    function findCards(raw) {
      const yours = own ? F.search(own, raw, 40) : [], all = every ? F.search(every, raw, 40) : [];
      let sure = yours.filter(h => !h.close);
      // "sol ring cmm": yours from that set
      const cut = raw.trim().match(/^(.+)\s+([a-z0-9]{3,6})$/i);
      if (own && !sure.length && cut) sure = F.search(own, cut[1], 40).filter(h => h.it.sets.has(cut[2].toUpperCase()));
      const rest = all.filter(h => !h.close);
      const a = sure.slice(0, 6).map(h => ownRow(h.it, "Your cards")), had = new Set(a.map(x => x.card.toLowerCase())), out = [...a];
      const add = (name, type, kind) => {
        const k = name.toLowerCase(), c = kind === "Did you mean" && mine(name); if (had.has(k)) return;
        had.add(k); out.push(c ? ownRow(c, kind) : cardRow(name, type, kind));
      };
      for (const h of rest.slice(0, a.length > 3 ? 8 : 10)) add(h.it[0], h.it[1], "All cards");
      // Nothing that starts like it: the closest names too, as if it was a typo.
      if (![...sure, ...rest].some(h => h.good)) {
        for (const h of all.filter(h => h.close).slice(0, 6)) add(h.it[0], h.it[1], "Did you mean");
        for (const h of yours.filter(h => h.close).slice(0, 3)) add(h.it.name, "", "Did you mean");
      }
      return out;
    }
    // "FRA 419": yours at once, then every printing with that number, from Scryfall.
    function findNumber(nq) {
      const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase(), key = `${nq.set}|${nq.cn}`.toLowerCase(), out = [], had = new Set();
      if (nq.cn) for (const c of copies) {
        if (!same(c.number, nq.cn) || nq.set && !same(c.set, nq.set) || had.has(c.set + c.number) || out.length >= 6) continue;
        had.add(c.set + c.number);
        out.push({ ...ownRow(mine(c.name), "Your cards"), desc: `${c.set} #${c.number}`, end: money(c.price), image: small(c.image), big: c.image });
      }
      if (prints.key === key) for (const h of prints.cards.slice(0, 8)) {
        if (!had.has(h.set + h.number)) out.push({ ...cardRow(h.name, "", "Printings"), desc: `${h.set} #${h.number} · ${h.set_name}`, image: printed(h, "thumb"), big: printed(h, "grid") });
      } else {
        clearTimeout(printsT);
        printsT = setTimeout(() => fetch(`/api/cards/number?set=${encodeURIComponent(nq.set)}&cn=${encodeURIComponent(nq.cn)}`).then(r => r.ok ? r.json() : null).catch(() => null).then(js => {
          const now = F.number(input.value);
          if (now && `${now.set}|${now.cn}`.toLowerCase() === key) { prints = { key, cards: js?.cards || [] }; if (!el.hidden) render(); }
        }), 300);
      }
      return out;
    }
    function render() {
      const raw = input.value.trim(), q = norm(raw), nq = F.number(raw);
      const pages = PAGES.filter(p => !blocked.has(p.key)).map(p => ({ kind: "Pages", label: p.label, desc: p.desc, href: p.href, icon: p.key, s: q ? Math.max(score(p.label, q), score(p.desc, q) && .5) : 1 })).filter(p => p.s).sort((a, b) => q ? b.s - a.s : 0);
      const acts = ACTIONS.filter(a => !(window.SortRManage?.who && a.to?.startsWith("/scan"))).map(a => ({ kind: "Actions", ...a, href: a.to, s: q ? Math.max(score(a.label, q), score(a.words, q) && .8) : (a.to === "/scan" || a.run ? 1 : 0) })).filter(a => a.s);
      if (!q) items = [...recent().slice(0, 5).map(n => mine(n) ? ownRow(mine(n), "Recent cards") : cardRow(n, "", "Recent cards")), ...acts, ...pages];
      else {
        const found = [], look = encodeURIComponent(raw), filter = F.isFilter(raw) && !nq;
        const more = { kind: "Everything else", label: filter ? `Search every card for “${raw}”` : `See every match for “${raw}”`, desc: "Card lookup, with Canadian prices and filters", href: "/cards?q=" + look, icon: "cards" };
        if (q.length > 1 && !filter) {
          if (nq) found.push(...findNumber(nq));
          found.push(...findCards(raw).filter(c => !nq || c.kind !== "Did you mean"));
          if (decks) found.push(...F.search(decks, raw).filter(h => !h.close).slice(0, 4).map(({ it }) => ({ kind: "Your decks", label: it.name, own: true, desc: "Open the deck", icon: "decks", href: "/decks?open=" + encodeURIComponent(it.id) })));
          if (sets) {
            const code = sets.items.filter(x => F.key(x.it[0]) === F.key(raw)).map(x => x.it), byName = F.search(sets, raw).filter(h => !h.close).map(h => h.it).filter(x => !code.includes(x));
            found.push(...[...code, ...byName].slice(0, 3).map(([c, name]) => ({ kind: "Sets", label: name, own: true, desc: c, icon: "sets", href: "/sets#" + encodeURIComponent(c) })));
          }
        }
        // A page's own name typed out ("rules", "coll") goes before the cards.
        const first = pages.filter(p => { const l = norm(p.label); return l === q || q.length > 3 && l.startsWith(q) && !(found[0] && F.key(found[0].label).startsWith(F.key(raw))); });
        items = [...(filter ? [more] : []), ...first, ...found, ...pages.filter(p => !first.includes(p)), ...acts, ...(q.length > 1 && !filter ? [more, { kind: "Everything else", label: `Look up “${raw}” in the rules`, desc: "The rulebook, and what every keyword means", href: "/rules?q=" + look, icon: "rules" }] : [])];
      }
      sel = Math.min(sel, Math.max(0, items.length - 1));
      let kind = null;
      listEl.innerHTML = items.length ? items.map((it, i) => {
        const h = it.kind !== kind ? `<h4>${it.kind}</h4>` : ""; kind = it.kind;
        const pic = it.image !== undefined ? `<span class="cmdk-thumb">${it.image ? `<img src="${esc(it.image)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</span>` : `<span class="cmdk-ico">${icon(it.icon)}</span>`;
        return `${h}<a class="cmdk-item" role="option" id="cmdk-opt-${i}" data-i="${i}" href="${esc(it.href || "#")}"${i === sel ? ' aria-selected="true"' : ""}>${pic}<span class="cmdk-txt"><b${it.card || it.own ? " data-raw" : ""}>${esc(it.label)}</b><small>${esc(it.desc || "")}</small></span>${it.end ? `<em>${esc(it.end)}</em>` : `<i class="cmdk-go">${icon("enter")}</i>`}</a>`;
      }).join("") : `<p class="cmdk-empty">Nothing matches “${esc(input.value)}”.</p>`;
      listEl.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
      showSel();
    }
    // Screen readers follow the highlighted result through aria-activedescendant.
    function showSel() {
      if (items[sel] && listEl.querySelector("#cmdk-opt-" + sel)) input.setAttribute("aria-activedescendant", "cmdk-opt-" + sel);
      else input.removeAttribute("aria-activedescendant");
      showCard();
    }
    // Where there's room, the highlighted card's picture, big enough to read.
    function showCard() {
      clearTimeout(viewT);
      const it = items[sel], on = !!input.value.trim() && items.some(x => x.card);
      view.hidden = !on;
      if (!on || !it?.card || !view.offsetParent) return;
      if (view.dataset.big === it.big) return;
      viewT = setTimeout(() => {
        const c = mine(it.card);
        view.dataset.big = it.big;
        view.innerHTML = `<img src="${esc(it.big)}" alt=""><b data-raw>${esc(it.card)}</b><small>${own ? (c ? `You own ${c.qty}` : "You don't own this") : ""}</small>`;
        view.querySelector("img").onerror = e => e.target.remove();
      }, view.dataset.big ? 140 : 0);
    }
    function go(i) {
      const it = items[i]; if (!it) return;
      close();
      if (it.card) try { localStorage.setItem("mtg-cards-recent", JSON.stringify([it.card, ...recent().filter(x => x !== it.card)].slice(0, 8))); } catch (e) { }
      if (it.run) it.run();
      else if (it.href) {
        // Only the part after # changing doesn't load the page, and the pages read it as they
        // load (#add, #export, #photos): then reload. Any other change loads it by itself.
        const u = new URL(it.href, location.href);
        const same = u.pathname === location.pathname && u.search === location.search;
        location.href = it.href;
        if (same) location.reload();
      }
    }
    function open() {
      if (!el.hidden) return;
      last = document.activeElement;
      el.hidden = false; input.value = ""; sel = 0; delete view.dataset.big; view.innerHTML = ""; load(); render(); fitScreen();
      requestAnimationFrame(() => input.focus());
    }
    function close() { el.hidden = true; last?.focus?.({ preventScroll: true }); }
    // A phone's keyboard covers half the results: the box ends above it.
    const vv = window.visualViewport;
    function fitScreen() { if (vv && !el.hidden) el.style.setProperty("--seen", Math.round(vv.height) + "px"); }
    vv?.addEventListener("resize", fitScreen);
    input.addEventListener("input", () => { sel = 0; render(); listEl.scrollTop = 0; });
    input.addEventListener("keydown", e => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % Math.max(1, items.length);
        for (const a of listEl.querySelectorAll(".cmdk-item")) a.toggleAttribute("aria-selected", +a.dataset.i === sel);
        listEl.querySelector('[aria-selected]')?.scrollIntoView({ block: "nearest" });
        showSel();
      } else if (e.key === "Enter") { e.preventDefault(); go(sel); }
    });
    listEl.addEventListener("click", e => { const a = e.target.closest(".cmdk-item"); if (a) { e.preventDefault(); go(+a.dataset.i); } });
    listEl.addEventListener("mousemove", e => {
      const a = e.target.closest(".cmdk-item"); if (!a || +a.dataset.i === sel) return;
      sel = +a.dataset.i; for (const x of listEl.querySelectorAll(".cmdk-item")) x.toggleAttribute("aria-selected", x === a);
      showSel();
    });
    el.querySelector(".cmdk-scrim").onclick = close;
    el.querySelector(".cmdk-close").onclick = e => { e.preventDefault(); close(); };
    // Tab stays inside the box while it's open (it's a dialog over the page).
    el.querySelector(".cmdk-box").addEventListener("keydown", e => {
      if (e.key !== "Tab" || e.ctrlKey || e.metaKey || e.altKey) return;
      const stops = [...el.querySelectorAll("input, .cmdk-close, .cmdk-item")].filter(x => x.offsetParent !== null);
      if (!stops.length) return;
      const first = stops[0], lastStop = stops[stops.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); lastStop.focus(); }
      else if (!e.shiftKey && document.activeElement === lastStop) { e.preventDefault(); first.focus(); }
    });
    document.addEventListener("keydown", e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); el.hidden ? open() : close(); return; }
      if (!el.hidden && e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); close(); }
    }, true);
    return { open, close, isOpen: () => !el.hidden };
  })();
  // Pages can open the search from a shortcut (the scanner uses M).
  window.MTGMenu = { toggle: () => palette.isOpen() ? palette.close() : palette.open(), isOpen: () => palette.isOpen() };

  // ---------- accounts hide pages; the check-up marks Maintenance ----------
  // Links in the page itself to a page this account can't open (Home's machine and health
  // tiles) stay as information but stop being links, so they don't lead to "can't open this page".
  function hideBlocked() {
    for (const k of blocked) {
      const href = PAGES.find(p => p.key === k)?.href;
      if (href) document.querySelectorAll(`a[href="${href}"]:not([data-key], [data-sec])`).forEach(a => a.removeAttribute("href"));
    }
  }
  // How many saved cards wait on the Check scans page: a count on its link (and on its section, Scanner).
  let toReview = 0;
  function markReview(n) {
    toReview = n;
    for (const a of document.querySelectorAll('[data-key="review"], [data-sec="scan"]')) {
      a.querySelector(".nav-count")?.remove();
      if (n > 0) a.insertAdjacentHTML("beforeend", `<span class="nav-count" aria-label="${n} to check">${n > 99 ? "99+" : n}</span>`);
    }
  }
  window.SortRReview = markReview;      // the Check scans page updates it as cards are checked
  fetch("/api/review/count").then(r => r.ok ? r.json() : null).then(js => { if (js) markReview(js.count); }).catch(() => {});
  const healthCard = side.querySelector(".side-health");
  function markHealth(h) {
    const state = h.overall === "ok" || blocked.has("maintenance") ? "" : h.overall;
    const tip = state ? "Maintenance: " + h.problems.map(p => p.label + ": " + p.summary).join(" · ") : "";
    for (const a of document.querySelectorAll('[data-key="maintenance"], [data-sec="settings"], .menu-btn')) {
      if (state) { a.dataset.state = state; if (!a.matches(".menu-btn")) a.title = tip; } else delete a.dataset.state;
    }
    if (!blocked.has("maintenance")) {
      const p = h.problems || [];
      healthCard.hidden = h.overall === "ok";      // nothing wrong: nothing to say
      healthCard.dataset.state = h.overall;
      healthCard.title = tip || "Everything checks out";
      healthCard.querySelector("b").textContent = h.overall === "ok" ? "All systems good" : p.length === 1 ? p[0].label : `${p.length} to check`;
      healthCard.querySelector("small").textContent = h.overall === "ok" ? "SortR health" : (p.length === 1 ? p[0].summary : "In Maintenance");
    }
  }

  async function checkHealth() {
    if (window.MTGMe && !window.MTGMe.perms.admin) return;   // Maintenance is for admins
    try {
      const r = await fetch("/api/health");
      if (!r.ok) return;
      const h = await r.json();
      if (!Array.isArray(h.problems)) return;   // not allowed to see what's wrong
      markHealth(h);
      window.MTGHealth = h;
      window.dispatchEvent(new CustomEvent("mtg-health", { detail: h }));
    } catch (e) {}
  }
  if (here !== "/lock") {
    checkHealth();
    let t = setInterval(checkHealth, 60000);
    document.addEventListener("visibilitychange", () => {
      clearInterval(t);
      if (!document.hidden) { checkHealth(); t = setInterval(checkHealth, 60000); }
    });
  }

  // ---------- lost the connection ----------
  // A thin bar at the top while the sorter can't be reached (it may be restarting).
  const net = document.createElement("div");
  net.className = "net-bar"; net.hidden = true; net.setAttribute("role", "status");
  net.innerHTML = `<i></i><span>Can't reach SortR. It may be restarting, trying again…</span>`;
  document.body.append(net);
  const realFetch = window.fetch.bind(window);
  let fails = 0;
  window.fetch = async (...a) => {
    try {
      const r = await realFetch(...a);
      if (r.status === 502 || r.status === 503 || r.status === 504) { if (++fails >= 2) net.hidden = false; } else { fails = 0; net.hidden = true; }
      sawVersion(r.headers.get("X-SortR-Version"));
      return r;
    } catch (e) {
      if (++fails >= 2 && !(e && e.name === "AbortError")) net.hidden = false;
      throw e;
    }
  };
  addEventListener("offline", () => { net.hidden = false; });
  addEventListener("online", () => { fails = 0; net.hidden = true; });

  // ---------- trouble on this page ----------
  // A page the phone closes for lack of memory can't say so, but the next one in the same tab
  // can: an open page leaves a mark, and takes it back when it's left or put away. That and a
  // script's errors go in the app's log (page_trouble.py), so a page that fails is seen.
  (() => {
    const OPEN = "page-open";
    let said = 0;
    const tell = body => { if (said++ < 3) realFetch("/api/trouble", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {}); };
    try {
      const was = sessionStorage.getItem(OPEN); if (was) tell({ page: was, kind: "closed" });
      const mark = () => { try { document.hidden ? sessionStorage.removeItem(OPEN) : sessionStorage.setItem(OPEN, location.pathname); } catch (e) {} };
      mark();
      document.addEventListener("visibilitychange", mark);
      addEventListener("pagehide", () => sessionStorage.removeItem(OPEN));
      addEventListener("pageshow", mark);
    } catch (e) {}      // no storage in this browser: nothing to tell by
    addEventListener("error", e => {
      if (!e.message || !String(e.filename || "").startsWith(location.origin)) return;
      tell({ page: location.pathname, kind: "error", said: `${e.message} (${e.filename.split("/").pop().split("?")[0] || "page"} line ${e.lineno})` });
    });
    addEventListener("unhandledrejection", e => {
      const r = e.reason; if (!(r instanceof TypeError || r instanceof ReferenceError) || /fetch|load failed|network/i.test(r.message)) return;
      tell({ page: location.pathname, kind: "error", said: `${r.name}: ${r.message}` });
    });
  })();

  // ---------- a new version of SortR ----------
  // Every answer says which version of the app sent it. When that changes, this page was
  // loaded from the one before: it loads again by itself the next time it's out of sight
  // (another tab, the phone locked, the app in the background), so nobody is interrupted.
  // Until then a small bar offers to do it now. A page with changes not saved yet (the Bins
  // page says so through MTGUnsaved) is never reloaded by itself.
  let loadedVersion = null, newVersion = false, awaySince = document.hidden ? Date.now() : 0, awayT;
  const fresh = document.createElement("div");
  fresh.className = "fresh-bar"; fresh.hidden = true; fresh.setAttribute("role", "status");
  fresh.innerHTML = `<span>SortR was updated</span><button type="button">Reload</button>`;
  fresh.querySelector("button").onclick = () => location.reload();
  document.body.append(fresh);
  const canReload = () => newVersion && !window.MTGUnsaved?.() && !root.classList.contains("tm-on");
  function sawVersion(v) {
    if (!v || newVersion) return;
    if (loadedVersion === null) { loadedVersion = v; return; }
    if (v === loadedVersion) return;
    newVersion = true;
    fresh.hidden = false;
    if (document.hidden) awayT = setTimeout(() => { if (canReload()) location.reload(); }, 15000);
  }
  document.addEventListener("visibilitychange", () => {
    clearTimeout(awayT);
    if (document.hidden) {
      awaySince = Date.now();
      if (newVersion) awayT = setTimeout(() => { if (canReload()) location.reload(); }, 15000);
    } else if (awaySince && Date.now() - awaySince > 15000 && canReload()) location.reload();
  });
  // A page nobody touches still asks now and then (most pages do already, for their own data).
  if (here !== "/lock") setInterval(() => { if (!document.hidden && !newVersion) fetch("/api/me").catch(() => {}); }, 10 * 60000);

  // ---------- no signal ----------
  // sw.js keeps this device's copy of the main pages, and says when it's showing it.
  if ("serviceWorker" in navigator && window.isSecureContext && !managing) {
    const sw = navigator.serviceWorker, READY = "sortr-kept-at";
    let pill = null;
    sw.addEventListener("message", e => {
      if (!e.data || e.data.sortr !== "kept") return;
      if (!pill) { pill = document.createElement("div"); pill.className = "kept-pill"; pill.setAttribute("role", "status"); document.body.append(pill); }
      const t = new Date(e.data.at), today = t.toDateString() === new Date().toDateString();
      pill.textContent = `No signal. This is your copy from ${today ? t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : t.toLocaleDateString([], { month: "short", day: "numeric" })}.`;
    });
    // (a moment later: a phone on the edge of a signal says "online" more than once)
    addEventListener("online", () => setTimeout(() => { if (pill && navigator.onLine && !window.MTGUnsaved?.() && !root.classList.contains("tm-on")) location.reload(); }, 2500));
    sw.register("/sw.js", { scope: "/" }).then(() => sw.ready).then(reg => {
      const last = +(localStorage.getItem(READY) || 0);
      if (!navigator.onLine || navigator.connection?.saveData || Date.now() - last < 4 * 3600e3) return;
      setTimeout(() => { reg.active?.postMessage("get-ready"); localStorage.setItem(READY, Date.now()); }, 8000);   // once the page itself has loaded
    }).catch(() => {});
  }

  // ---------- who's logged in ----------
  if (blocked.size) hideBlocked();
  fetch("/api/me").then(r => r.ok ? r.json() : null).then(s => {
    if (s && s.demo) {   // the public demo (demo.py): no machine or server pages, and a bar saying so
      blocked = new Set(Object.keys(NEEDS));
      drawMenus();
      document.documentElement.classList.add("demo");
      hideBlocked();
      healthCard.hidden = true;
      window.MTGMe = s;
      const bar = document.createElement("div");
      bar.className = "demo-bar";
      bar.innerHTML = 'Demo with sample cards: look around, changes are off. ' +
        '<a href="https://github.com/OutMyFocus/SortR#try-it" target="_blank" rel="noopener">Get SortR free</a>';
      document.body.prepend(bar);
      return;
    }
    if (!s || !s.accounts) return;
    blocked = new Set(Object.entries(NEEDS).filter(([, perm]) => !s.perms[perm] || (perm === "machine" && s.no_machine)).map(([key]) => key));
    if (!s.perms.machine || s.no_machine) noMachine();
    drawMenus(); markReview(toReview);
    hideBlocked();
    window.MTGMe = s;
    if (window.MTGHealth) markHealth(window.MTGHealth);
    if (blocked.has("maintenance")) healthCard.hidden = true;
    if (!s.me) return;
    const chip = document.createElement("a");
    chip.className = "who-chip"; chip.href = "/settings"; chip.title = managing ? `In ${s.me.name}'s account` : `Logged in as ${s.me.name}: your account`;
    const initial = document.createElement("i"), name = document.createElement("b");
    initial.textContent = (s.me.name || s.me.username).slice(0, 1).toUpperCase(); name.textContent = s.me.name;
    chip.append(initial, name);
    header.append(chip);
    const who = side.querySelector(".side-who");
    who.hidden = false; who.append(chip.cloneNode(true));
  }).catch(() => {});
})();
