// The page behind a deck's share link (/shared/<code>): the deck's name and its cards, for
// anyone who has the link. It needs no account, and asks the server for that one deck only.
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const code = location.pathname.split("/").filter(Boolean).pop() || "";
  const VIEW_KEY = "sortr-shared-view";
  let deck = null, view = "pics", toastT;
  try { if (localStorage.getItem(VIEW_KEY) === "list") view = "list"; } catch (e) {}

  function toast(msg) {
    const t = $("toast"); $("toastText").textContent = msg;
    t.hidden = true; void t.offsetWidth; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 2400);
  }
  // Some in-app browsers (a link opened from a chat) refuse the clipboard: then the old way.
  function copy(text) {
    const old = () => {
      const t = document.createElement("textarea"); t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
      document.body.append(t); t.select();
      const ok = document.execCommand("copy"); t.remove();
      return ok ? Promise.resolve() : Promise.reject(new Error("copy"));
    };
    return navigator.clipboard && window.isSecureContext ? navigator.clipboard.writeText(text).catch(old) : old();
  }

  // A card's picture and its page on Scryfall, by its name (the front face of a two-faced card).
  const front = n => String(n).split(" // ")[0];
  const picture = (n, version) => `https://api.scryfall.com/cards/named?exact=${encodeURIComponent(front(n)).replace(/'/g, "%27")}&format=image&version=${version}`;
  const cardPage = n => `https://scryfall.com/search?q=${encodeURIComponent(`!"${front(n)}"`)}`;
  const link = c => `href="${esc(cardPage(c.name))}" target="_blank" rel="noopener noreferrer"`;
  const pips = ci => [...String(ci)].filter(c => "WUBRG".includes(c)).map(c => `<span class="pip ${c}">${c}</span>`).join("");
  const mana = m => esc(m || "").replace(/\{([^}]+)\}/g, (_, s) => {
    const cls = /^[WUBRG]$/.test(s) ? s : (/^[WUBRG]\/P$/.test(s) ? s[0] : "C");
    return `<span class="pip ${cls}" title="${esc(s)}">${esc(s.length > 2 ? s.replace("/", "")[0] : s)}</span>`;
  });
  const title = g => `<h4>${esc(g.name)} <span class="sub">${g.count}${g.counted ? "" : " · not counted"}</span></h4>`;

  function drawPictures() {
    $("pics").innerHTML = deck.groups.map(g => `<section${g.counted ? "" : ' class="extra"'}>${title(g)}<div class="pic-grid">${g.cards.map(c => `<a class="pic" ${link(c)} title="${esc(c.name)}">
        <img src="${esc(picture(c.name, "thumb"))}" srcset="${esc(picture(c.name, "thumb"))} 146w, ${esc(picture(c.name, "grid"))} 488w" sizes="(max-width: 600px) 30vw, 150px" alt="${esc(c.name)}" loading="lazy">
        ${c.qty > 1 ? `<span class="pic-qty">${c.qty}×</span>` : ""}</a>`).join("")}</div></section>`).join("");
  }
  function drawList() {
    $("list").innerHTML = `<div class="idea-list">${deck.groups.map(g => `<section>${title(g)}<ul>${g.cards.map(c =>
      `<li><span class="sub">${c.qty}</span><a ${link(c)}>${esc(c.name)}</a><span class="cost">${mana(c.mana)}</span></li>`).join("")}</ul></section>`).join("")}</div>`;
  }
  function show() {
    for (const b of $("viewSeg").children) b.setAttribute("aria-pressed", b.dataset.v === view);
    $("pics").hidden = view !== "pics"; $("list").hidden = view !== "list";
    // Each is drawn the first time it's shown: the list costs nothing, the pictures a download each.
    if (view === "pics" && !$("pics").childElementCount) drawPictures();
    if (view === "list" && !$("list").childElementCount) drawList();
  }
  // A card whose picture can't be found shows its name instead.
  $("pics").addEventListener("error", e => {
    if (e.target.tagName !== "IMG") return;
    const blank = document.createElement("span"); blank.className = "pic-blank"; blank.textContent = e.target.alt;
    e.target.replaceWith(blank);
  }, true);
  $("viewSeg").onclick = e => {
    const b = e.target.closest("button"); if (!b || !deck) return;
    view = b.dataset.v; try { localStorage.setItem(VIEW_KEY, view); } catch (err) {}
    show();
  };
  $("copyList").onclick = () => deck && copy(deck.text).then(() => toast("Copied the list, one card per line"), () => toast("Couldn't copy"));

  function draw() {
    document.title = `${deck.name} · SortR`;
    $("deckName").textContent = deck.name;
    const known = deck.groups.some(g => g.cards.some(c => c.known)), bits = [];
    if (deck.commander) bits.push('<span class="badge">Commander</span>');
    if (deck.colors) bits.push(`<span class="hero-pips">${pips(deck.colors)}</span>`);
    else if (known) bits.push('<span class="hero-pips"><span class="pip C">C</span></span>');
    bits.push(`<span>${deck.cards} card${deck.cards === 1 ? "" : "s"}</span>`);
    if (deck.lands) bits.push(`<span>${deck.lands} land${deck.lands === 1 ? "" : "s"}</span>`);
    if (deck.mana != null) bits.push(`<span>Average mana value ${Number(deck.mana).toFixed(1)}</span>`);
    if (deck.updated) bits.push(`<span>Last changed ${esc(new Date(deck.updated * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }))}</span>`);
    $("deckMeta").innerHTML = bits.join("");
    if (deck.lead) { $("hero").style.setProperty("--art", `url('${picture(deck.lead, "art")}')`); $("hero").classList.add("has-art"); }
    $("hero").hidden = false; $("note").hidden = true; $("footCards").hidden = false;
    show();
  }
  function sorry(head, text) {
    $("noteTitle").textContent = head; $("noteText").textContent = text;
    $("note").hidden = false; $("hero").hidden = true; $("pics").hidden = true; $("list").hidden = true;
  }

  const gone = () => sorry("This link doesn't work any more", "Whoever sent it may have turned sharing off. Ask them for a new link.");
  // The server says so in the page itself when the link opens nothing: then there's nothing to ask for.
  if (document.body.hasAttribute("data-gone")) return gone();
  fetch("/api/shared/" + encodeURIComponent(code), { cache: "no-store" }).then(async r => {
    const js = await r.json().catch(() => ({}));
    if (r.status === 404) return gone();
    if (!r.ok) return sorry("The deck can't be shown right now", js.error || "Try again in a moment.");
    deck = js; draw();
  }).catch(() => sorry("The deck can't be shown right now", "Couldn't reach the site. Check your connection and try again."));
})();
