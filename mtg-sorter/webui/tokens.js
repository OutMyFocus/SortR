// The Tokens tab of the open deck (Decks page): a picture of every token the deck's cards
// make, with the cards that make it (/api/decks/tokens, from Scryfall). The tab says how
// many different tokens there are, so the deck's answer is fetched when the deck is opened.
(() => {
  const { $, esc, api } = MTG;
  const answers = new Map();   // the deck's cards -> the server's answer
  const SHOW = 4;              // makers named before "and N more"
  const AGAIN = [6, 15, 40];   // seconds until it asks again by itself, when Scryfall was busy
  let key = "", timer = null, tries = 0;

  const picture = (id, version) => `https://api.scryfall.com/cards/${encodeURIComponent(id)}?format=image&version=${version}`;
  const link = n => `<a class="cardlink" href="/cards?card=${encodeURIComponent(n)}">${esc(n.split(" // ")[0])}</a>`;
  const names = list => list.map(link).join(", ");

  function makers(by) {
    if (by.length <= SHOW + 1) return names(by);
    return `${names(by.slice(0, SHOW))}<span hidden>, ${names(by.slice(SHOW))}</span> <button class="link-btn" data-more>and ${by.length - SHOW} more</button>`;
  }
  // What the token does, without the reminder text: it tells a plain Zombie from a decayed one.
  const does = t => t.marker ? "" : t.text.replace(/\s*\([^)]*\)/g, "").replace(/\s*\n\s*/g, " · ").trim();
  const tile = t => `<article class="tok">
      <div class="pic"><img src="${picture(t.id, "thumb")}" srcset="${picture(t.id, "thumb")} 146w, ${picture(t.id, "grid")} 488w" sizes="(max-width: 600px) 44vw, 190px" alt="${esc(`${t.name} ${t.pt}`.trim())}" loading="lazy">
        ${t.have ? `<span class="pic-tag ok">✓ You have ${t.have}</span>` : ""}</div>
      <b>${esc(t.name)}${t.pt ? ` <span class="sub">${esc(t.pt)}</span>` : ""}</b>
      ${does(t) ? `<p>${VAULT.mana(does(t))}</p>` : ""}
      <p class="sub">${t.marker ? "For" : "From"} ${makers(t.by)}</p>
    </article>`;

  function draw(out) {
    const made = out.tokens.filter(t => !t.marker), marks = out.tokens.filter(t => t.marker);
    $("tokCount").textContent = made.length || "";
    $("tokSub").textContent = out.source === "none" ? "" : `${made.length} different token${made.length === 1 ? "" : "s"}${out.source === "saved" ? " · saved copy (Scryfall can't be reached)" : ""}`;
    if (out.source === "none") { $("tokBody").innerHTML = `<p class="sub">${esc(out.error || "Couldn't look for tokens")}</p><button class="btn ghost small-btn" data-again>Try again</button>`; return; }
    $("tokBody").innerHTML = (made.length ? `<div class="tok-grid">${made.map(tile).join("")}</div>`
      : out.others.length ? "" : '<p class="sub">No card in this deck makes a token.</p>')
      + (out.others.length ? `<h4>No picture for these</h4><ul class="tok-others">${out.others.map(o => `<li>${link(o.name)}: <span class="sub">${esc(o.text)}</span></li>`).join("")}</ul>` : "")
      + (marks.length ? `<h4>Emblems and marker cards</h4><p class="sub">Not tokens, but handy to have next to the deck.</p><div class="tok-grid">${marks.map(tile).join("")}</div>` : "");
  }

  function ask(k, text) {
    api("/api/decks/tokens", { text })
      .catch(e => ({ source: "none", tokens: [], others: [], error: e.message || "Couldn't look for tokens" }))
      .then(out => {
        if (out.source !== "none") answers.set(k, out);
        if (key !== k) return;
        draw(out);
        // Scryfall turns requests away for a moment when it's busy (right after an update, say).
        if (out.source === "none" && tries < AGAIN.length) timer = setTimeout(() => ask(k, text), AGAIN[tries++] * 1000);
      });
  }
  function render(wait) {
    const text = $("deckText").value, k = text.split("\n").map(l => l.trim()).filter(Boolean).join("\n");
    if (k === key && answers.has(k)) return;
    key = k; tries = 0; clearTimeout(timer);
    if (!k) { $("tokCount").textContent = ""; $("tokBody").innerHTML = ""; return; }
    if (answers.has(k)) return draw(answers.get(k));
    $("tokCount").textContent = ""; $("tokSub").textContent = "";
    $("tokBody").innerHTML = '<p class="sub">Looking for the tokens this deck makes…</p>';
    timer = setTimeout(() => ask(k, text), wait);
  }

  $("tokBody").addEventListener("click", e => {
    if (e.target.closest("[data-again]")) { key = ""; return render(0); }
    const b = e.target.closest("[data-more]"); if (!b) return;
    b.previousElementSibling.hidden = false; b.remove();
  });
  // A token whose picture can't be found shows its name instead.
  $("tokBody").addEventListener("error", e => {
    if (e.target.tagName !== "IMG") return;
    const blank = document.createElement("span"); blank.className = "pic-blank"; blank.textContent = e.target.alt;
    e.target.replaceWith(blank);
  }, true);
  document.addEventListener("deck-opened", () => render(0));
  document.addEventListener("deck-checked", () => render(0));          // a card added or taken out in the builder
  $("deckText").addEventListener("input", () => render(900));   // wait until the typing stops
  render(0);
})();
