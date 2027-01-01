// The owner in someone else's account. "Open account" on the Settings page (accounts.js) keeps
// the member's name for this tab only, and from then on every request the tab makes carries
// X-Manage-Account: the server (mtgscanner/logins.py, open_account) answers with that member's
// cards, decks, wishlist, trades and the rest, and saves changes there. A bar along the top
// says whose account it is, with the way back. Only the owner's pages load this script, and
// the server checks again on every request. It comes right after prefs.js, before any page script.
(() => {
  const KEY = "sortr-managing";
  let who = null;
  try { who = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { }
  const leave = to => { try { sessionStorage.removeItem(KEY); } catch (e) { } location.href = to; };
  window.SortRManage = {
    who: who && who.username ? who : null,
    open(username, name) { sessionStorage.setItem(KEY, JSON.stringify({ username, name: name || username })); location.href = "/"; },
    leave,
  };
  if (!who || !who.username) return;

  // The scanner, the machine and the server aren't part of anyone's account.
  if (/^\/(scan|machine|lights|maintenance)(\/|$)/.test(location.pathname)) { location.replace("/"); return; }
  document.documentElement.classList.add("managing", "lacks-scan", "lacks-machine", "lacks-admin");

  const plain = window.fetch.bind(window);
  window.SortRManage.plain = plain;       // for what belongs to the owner's own account (SortRLeft)
  window.fetch = (input, init = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url || String(input), location.href);
    if (url.origin !== location.origin) return plain(input, init);
    const headers = new Headers(init.headers || (input instanceof Request ? input.headers : {}));
    headers.set("X-Manage-Account", who.username);
    return plain(input, { ...init, headers });
  };

  function bar() {
    const el = document.createElement("div");
    el.className = "manage-bar"; el.setAttribute("role", "status");
    const text = document.createElement("span"), name = document.createElement("b"), back = document.createElement("button");
    name.textContent = who.name;
    text.append("You're in ", name, "'s account. Changes save there.");
    back.type = "button"; back.textContent = "Back to mine";
    back.onclick = () => leave("/settings");
    el.append(text, back);
    document.body.prepend(el);
    // The page's own top bar sticks right under this one.
    const fit = () => document.documentElement.style.setProperty("--manage-bar", el.offsetHeight + "px");
    fit(); new ResizeObserver(fit).observe(el);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bar); else bar();
  // The account was removed meanwhile: back to the owner's own.
  plain("/api/me", { headers: { "X-Manage-Account": who.username } }).then(r => r.ok ? r.json() : null)
    .then(s => { if (s && !s.managing) leave("/settings"); }).catch(() => { });
})();
