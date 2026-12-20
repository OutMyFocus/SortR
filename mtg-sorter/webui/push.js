// Settings, "Notifications on this device": turning Web Push on and off for this phone or
// computer, the switches for each kind of news, and the test button. The notifications
// themselves are shown by /sw.js, which keeps running when SortR is closed.
(() => {
  const { $, toast, api } = MTG;
  const panel = $("pushPanel");
  if (!panel) return;
  const iOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const installed = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
  const can = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  let info = null, mine = null;   // the server's answer, and this device's own subscription

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function keyBytes(b64) {
    const pad = "=".repeat((4 - b64.length % 4) % 4), raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, c => c.charCodeAt(0));
  }
  const worker = () => navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(() => navigator.serviceWorker.ready);

  function show(state, text) {
    $("pushState").className = "push-state " + state;
    $("pushState").querySelector("span").textContent = text;
  }
  function render() {
    const here = !!(mine && info.devices.some(d => d.endpoint === mine.endpoint));
    $("pushHow").hidden = true;
    $("pushOn").hidden = $("pushTest").hidden = $("pushOff").hidden = true;
    if (!info.ready) show("blocked", "Notifications aren't available on this copy of SortR.");
    else if (!can && iOS && !installed) { show("", "On an iPhone, notifications work from the Home Screen app:"); $("pushHow").hidden = false; }
    else if (!can) show("blocked", location.protocol !== "https:" && location.hostname !== "localhost"
      ? "Notifications need the https address of SortR." : "This browser can't show notifications.");
    else if (Notification.permission === "denied") show("blocked", "Notifications are blocked for SortR in this device's settings. Allow them there, then come back.");
    else if (here) { show("on", "On for this device."); $("pushTest").hidden = $("pushOff").hidden = false; }
    else { show("", "Off on this device."); $("pushOn").hidden = false; }
    $("pushKinds").hidden = !info.devices.length && !info.hook;
    if (document.activeElement !== $("pushHook")) $("pushHook").value = info.hook || "";
    if (info.hook) $("pushTest").hidden = false;
    $("pushKinds").innerHTML = info.kinds.map(k => `<label class="switch"><input type="checkbox" data-kind="${esc(k.key)}"${k.on ? " checked" : ""}><span></span>${esc(k.label)}</label>`).join("");
    const others = info.devices.filter(d => !mine || d.endpoint !== mine.endpoint);
    $("pushDevices").textContent = others.length ? `Also on: ${others.map(d => d.device).join(", ")}.` : "";
  }
  async function load() {
    try { info = await api("/api/push"); } catch (e) { show("blocked", e.message); return; }
    if (can) {
      try { const reg = await navigator.serviceWorker.getRegistration("/"); mine = reg ? await reg.pushManager.getSubscription() : null; } catch (e) { mine = null; }
      // This device says it's on but the server forgot it (a restore, another account): tell it again.
      if (mine && info.ready && Notification.permission === "granted" && !info.devices.some(d => d.endpoint === mine.endpoint)) {
        try { info = await api("/api/push/subscribe", { subscription: mine.toJSON() }); } catch (e) {}
      }
    }
    render();
  }

  $("pushOn").onclick = async () => {
    $("pushOn").disabled = true;
    try {
      // Asked for right here, on the tap: an iPhone only shows its question then.
      const ok = await Notification.requestPermission();
      if (ok !== "granted") { toast("Notifications weren't allowed"); return; }
      const reg = await worker();
      mine = await reg.pushManager.getSubscription() || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(info.key) });
      info = await api("/api/push/subscribe", { subscription: mine.toJSON() });
      toast("Notifications are on for this device");
    } catch (e) { toast(e.message || "Couldn't turn notifications on"); }
    finally { $("pushOn").disabled = false; render(); }
  };
  $("pushOff").onclick = async () => {
    try {
      const endpoint = mine && mine.endpoint;
      if (mine) await mine.unsubscribe();
      mine = null;
      if (endpoint) info = await api("/api/push/unsubscribe", { endpoint });
      toast("Notifications are off for this device");
    } catch (e) { toast(e.message); }
    render();
  };
  $("pushTest").onclick = async () => {
    $("pushTest").disabled = true;
    try { await api("/api/push/test", {}); toast("Sent. It should show up in a few seconds"); }
    catch (e) { toast(e.message); }
    $("pushTest").disabled = false;
  };
  $("pushKinds").onchange = async e => {
    const box = e.target.closest("[data-kind]"); if (!box) return;
    try { info = await api("/api/push/kinds", { on: { [box.dataset.kind]: box.checked } }); } catch (err) { toast(err.message); }
    render();
  };
  $("pushHookSave").onclick = async () => {
    $("pushHookSave").disabled = true;
    try {
      info = await api("/api/push/hook", { url: $("pushHook").value.trim() });
      toast(info.hook ? "Saved. Send a test to see it arrive" : "Discord / ntfy turned off");
    } catch (e) { toast(e.message); }
    $("pushHookSave").disabled = false;
    render();
  };
  load();
})();
