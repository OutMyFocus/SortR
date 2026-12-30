// Runs in the background for two things.
// 1. Notifications (a trade offer, a wishlist card at your price, news from the sorter), and
//    opening the right page when one is tapped.
// 2. No signal: it keeps a copy of the pages people need at a store or a table (their cards,
//    decks, the life counter, card lookup, the rules) and of what those pages ask the server.
//    The server always goes first; the copy is only for when it can't be reached. The copy is
//    this account's own, on this device, and goes when it logs out.
const KEPT = "sortr-kept-1", FILES = "sortr-files-1", PICS = "sortr-pics-1";
const PAGES = ["/", "/collection", "/decks", "/play", "/cards", "/rules", "/games", "/wishlist", "/sealed"];
const DATA = ["/api/me", "/api/home", "/api/collection", "/api/sources", "/api/decks", "/api/decks/allocation", "/api/vault",
  "/api/vault/prices", "/api/carddb", "/api/cards/names", "/api/rules", "/api/keywords", "/api/games", "/api/wishlist", "/api/sealed", "/api/trades",
  "/api/collection/members", "/api/review/count", "/api/system/cards"];
const ASKS = ["/api/decks/check", "/api/decks/tokens"];     // asked with a POST, but only questions: kept by what was asked
const MOST_PICS = 700, MOST_DECKS = 40;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith("sortr-") && ![KEPT, FILES, PICS].includes(k)) await caches.delete(k);
  await self.clients.claim();
})()));

// ---------- keeping ----------
const stamped = async r => {
  const h = new Headers(r.headers); h.set("x-sortr-kept", String(Date.now())); h.delete("x-sortr-version"); h.delete("content-encoding"); h.delete("content-length");
  return new Response(await r.blob(), { status: 200, headers: h });
};
async function keep(key, r) { try { await (await caches.open(KEPT)).put(key, await stamped(r)); } catch (e) { /* no room: the site works without */ } }
async function forget() { await caches.delete(KEPT); }
const askKey = async (path, body) => {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body));
  return `${path}?asked=${[...new Uint8Array(d)].map(x => x.toString(16).padStart(2, "0")).join("")}`;
};
// A page's scripts and styles, by the versioned addresses it names them with; older versions go.
async function keepFiles(html) {
  const c = await caches.open(FILES), have = new Set((await c.keys()).map(k => k.url));
  for (const m of html.matchAll(/["'(](\/static\/[\w./-]+\?v=[0-9a-f]+)["')]/g)) {
    const url = new URL(m[1], location.origin).href; if (have.has(url)) continue;
    try {
      const r = await fetch(url); if (!r.ok) continue;
      await c.put(url, r);
      for (const old of have) if (old.split("?")[0] === url.split("?")[0] && old !== url) await c.delete(old);
    } catch (e) { return; }
  }
}
async function trim(name, most) { const c = await caches.open(name), all = await c.keys(); for (const k of all.slice(0, Math.max(0, all.length - most))) await c.delete(k); }

// ---------- answering ----------
const later = ms => new Promise((_, no) => setTimeout(() => no(new Error("slow")), ms));
async function tell(e, r) {
  const c = e.clientId && await self.clients.get(e.clientId);
  if (c) c.postMessage({ sortr: "kept", at: +r.headers.get("x-sortr-kept") });
}
// The server's answer, or the kept one when it can't be reached (or takes too long and there is one).
async function serverFirst(e, key, ask, wait, page) {
  const kept = await (await caches.open(KEPT)).match(key);
  const live = ask().then(async r => {
    if (r.ok && !r.redirected) { const copy = r.clone(), html = page ? r.clone().text() : null; e.waitUntil(keep(key, copy).then(async () => page && keepFiles(await html)).catch(() => null)); }
    else if (page && r.type === "opaqueredirect" || r.status === 401) e.waitUntil(forget());      // logged out
    return r;
  });
  e.waitUntil(live.catch(() => null));
  if (!kept) return live;
  try { return await Promise.race([live, later(wait)]); }
  catch (err) { e.waitUntil(tell(e, kept)); return kept; }
}
const NO_SIGNAL = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="dark light"><title>SortR · No signal</title>
<style>body{font:17px/1.5 system-ui,sans-serif;max-width:430px;margin:14vh auto 0;padding:0 22px}a{display:block;padding:14px 16px;margin:8px 0;border:1px solid #8886;border-radius:14px;color:inherit;text-decoration:none;font-weight:600}</style>
<h1>No signal</h1><p>This page needs the internet. These still work:</p><a href="/collection">Your collection</a><a href="/decks">Your decks</a><a href="/play">Life counter</a><a href="/cards">Card lookup</a><a href="/rules">Rules</a></html>`;

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.destination === "image" && /^(cards|svgs|api)\.scryfall\.(io|com)$/.test(url.host)) return e.respondWith(picture(e));
  if (url.origin !== location.origin || req.headers.has("X-Manage-Account")) return;    // (the owner in a member's account: never kept)
  const path = url.pathname.replace(/(.)\/$/, "$1");
  if (req.method === "POST") {
    if (path === "/api/logout" || path === "/api/login") { e.waitUntil(forget()); return; }
    if (ASKS.includes(path)) e.respondWith((async () => {
      const again = req.clone(), body = await req.text();
      return serverFirst(e, await askKey(path, body), () => fetch(again), 12000);
    })());
    return;
  }
  if (req.method !== "GET") return;
  if (req.mode === "navigate") {
    const page = PAGES.includes(path);
    e.respondWith((page ? serverFirst(e, path, () => fetch(req), 6000, true) : fetch(req))
      .catch(() => new Response(NO_SIGNAL, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } })));
  } else if (DATA.includes(path)) e.respondWith(serverFirst(e, path + url.search, () => fetch(req), 12000));
  else if (url.pathname.startsWith("/static/")) e.respondWith((async () => {
    const files = await caches.open(FILES);
    const hit = url.search.startsWith("?v=") && await files.match(req.url); if (hit) return hit;
    try {
      const r = await fetch(req);
      if (r.ok && r.status === 200 && r.type === "basic" && !/\.mp4$/.test(url.pathname)) e.waitUntil(files.put(req.url, r.clone()).catch(() => null));
      return r;
    } catch (err) { const old = await files.match(req.url, { ignoreSearch: true }); if (old) return old; throw err; }
  })());
});
async function picture(e) {
  const c = await caches.open(PICS), hit = await c.match(e.request.url); if (hit) return hit;
  try {
    const r = await fetch(e.request.url, { mode: "cors", credentials: "omit" });
    if (r.ok) e.waitUntil(c.put(e.request.url, r.clone()).catch(() => null));
    return r;
  } catch (err) { return fetch(e.request); }
}

// ---------- getting it ready ----------
// Asked by a page once in a while (shell.js), so everything's there before the signal goes:
// each page with its files, what they ask, and what every deck's cards tab shows.
let busy = false;
async function getReady() {
  if (busy) return; busy = true;
  try {
    const me = await fetch("/api/me").then(r => r.json()); if (me.accounts && !me.me) return forget();
    for (const p of PAGES) { const r = await fetch(p); if (r.ok && !r.redirected) { const html = await r.clone().text(); await keep(p, r); await keepFiles(html); } }
    for (const p of DATA) { const r = await fetch(p).catch(() => null); if (r && r.ok && !r.redirected) await keep(p, r); }
    const decks = await fetch("/api/decks").then(r => r.json()).then(j => j.decks || []);
    for (const d of decks.slice(0, MOST_DECKS)) for (const p of ASKS) {
      const body = JSON.stringify({ text: d.text }), key = await askKey(p, body);
      const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body }); if (r.ok) await keep(key, r);
    }
    await trim(PICS, MOST_PICS); await trim(KEPT, 400);
  } catch (e) { /* the signal went: next time */ } finally { busy = false; }
}
self.addEventListener("message", e => { if (e.data === "get-ready") e.waitUntil(getReady()); });

// ---------- notifications ----------
self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "SortR", {
    body: d.body || "",
    icon: "/static/icon-192.png",
    badge: "/static/icon-192.png",
    tag: d.tag || "sortr",
    data: { url: d.url || "/" },
  }));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(list => {
    for (const c of list) {
      if ("focus" in c) return (c.navigate ? c.navigate(url).catch(() => null) : Promise.resolve()).then(() => c.focus());
    }
    return self.clients.openWindow(url);
  }));
});
