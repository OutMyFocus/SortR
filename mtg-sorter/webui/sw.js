// Runs in the background for one thing: showing SortR's notifications (a trade offer, a
// wishlist card at your price, news from the sorter) and opening the right page when one
// is tapped. It keeps no copy of the pages, so the site itself always comes from the server.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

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
