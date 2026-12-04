// "Whose cards" on the Collection page: every member can look at every other member's
// collection, to pick cards to ask for in a trade (the Trades page, offers.js).
// /collection?member=<username> shows that member's cards, read-only. Every request the page
// makes then carries X-View-Account; the server (mtgscanner/logins.py) answers the reads with
// that member's cards and refuses anything that would change them, except for the owner,
// who can change any member's cards.
window.MTGMember = (() => {
  const member = (new URLSearchParams(location.search).get("member") || "").trim().toLowerCase();
  if (member) {
    document.documentElement.classList.add("viewing");
    const plain = window.fetch.bind(window);
    window.fetch = (input, init = {}) => {
      const url = typeof input === "string" ? input : input.url;
      if (!url.startsWith("/")) return plain(input, init);
      const headers = new Headers(init.headers || (typeof input === "string" ? {} : input.headers));
      headers.set("X-View-Account", member);
      return plain(input, { ...init, headers });
    };
  }
  const nameOf = c => c.name && c.name !== c.username ? `${c.name} (${c.username})` : c.username;

  async function setup() {
    const bar = document.getElementById("memberBar"), select = document.getElementById("memberPick");
    const note = document.getElementById("memberNote");
    if (!bar || !select) return;
    let s = null;
    try { s = await fetch("/api/collection/members").then(r => r.ok ? r.json() : null); } catch (e) { /* page works without it */ }
    if (member && (!s || !s.can_view)) {
      bar.hidden = false; select.hidden = true;
      note.textContent = "Log in to look at other members' cards.";
      return;
    }
    if (!s || !s.accounts || !s.can_view || (s.choices || []).length < 2) return;
    const mine = member || s.me;
    select.innerHTML = "";
    for (const c of s.choices) {
      const o = document.createElement("option");
      o.value = c.username;
      o.textContent = c.username === s.me ? `${nameOf(c)}, you` : nameOf(c);
      select.appendChild(o);
    }
    select.value = mine;
    bar.hidden = false;
    const who = s.choices.find(c => c.username === member);
    const whose = who ? who.name || member : member;
    if (s.can_edit) document.documentElement.classList.remove("viewing");   // the owner can change them too
    if (member && member !== s.me) {
      note.innerHTML = "";
      note.append(s.can_edit
        ? `Looking at ${whose}'s cards. As the owner you can change them: edits, adds and deletes go into their collection. `
        : `Looking at ${whose}'s cards (read-only). Tap a card, or Select a few, then Ask to trade. `);
      const wants = document.createElement("a");
      wants.href = "/offers?with=" + encodeURIComponent(member) + "&show=want";
      wants.textContent = "Their cards I want (wishlist, decks)";
      note.append(wants, " · ");
      const back = document.createElement("a");
      back.href = "/collection"; back.textContent = "Back to my cards";
      note.append(back);
      const meta = document.getElementById("metaText");
      if (meta && /Loading your/.test(meta.textContent)) meta.textContent = `Loading ${who ? who.name || member : member}'s collection…`;
    } else {
      note.textContent = "";
    }
    select.onchange = () => {
      const u = select.value;
      location.href = u && u !== s.me ? "/collection?member=" + encodeURIComponent(u) : "/collection";
    };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup); else setup();
  return { member, viewing: !!member };
})();
