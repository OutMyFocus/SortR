// Keeps the screen on while a page is open (the Play page's life counter), so a phone lying
// on the table doesn't go dark mid-game.
//   MTGWake.start()  ask for it      MTGWake.stop()  let the screen sleep again
//   MTGWake.onchange = on => ...     told whenever it turns on or off
// Phones and browsers that know the Screen Wake Lock API (Chrome on Android, Safari on
// iPhone from iOS 16.4) get it. The lock lets go by itself when the tab is hidden, so it is
// asked for again when the page comes back. Older iPhones, and a home-screen app on an
// iPhone before iOS 18.4 (where the lock doesn't work), get the old trick instead: a tiny
// silent video playing on a loop, which a phone never sleeps through. A video can only start
// from a tap, so the fallback waits for the first touch on the page.
window.MTGWake = (() => {
  let want = false, lock = null, video = null, on = false;
  const api = { start, stop, get on() { return on; }, onchange: null };
  const set = v => { if (v !== on) { on = v; if (api.onchange) api.onchange(on); } };

  async function viaLock() {
    if (lock) return true;
    if (!("wakeLock" in navigator) || !window.isSecureContext) return false;
    try {
      lock = await navigator.wakeLock.request("screen");
      lock.addEventListener("release", () => { lock = null; if (!video) set(false); });
      return true;
    } catch (e) { lock = null; return false; }
  }
  function viaVideo() {
    if (!video) {
      video = document.createElement("video");
      video.src = "/static/keep-awake.mp4";
      video.muted = true; video.loop = true; video.playsInline = true;
      video.setAttribute("muted", ""); video.setAttribute("playsinline", ""); video.setAttribute("aria-hidden", "true");
      video.style.cssText = "position:fixed;left:0;bottom:0;width:1px;height:1px;opacity:.01;pointer-events:none";
      document.body.append(video);
    }
    return video.play().then(() => true, () => false);
  }
  async function grab() {
    if (!want || document.visibilityState !== "visible") return;
    if ((lock && navigator.standalone !== true) || (video && !video.paused)) return set(true);
    // A home-screen app on an iPhone says it got the lock even where it doesn't work: it
    // plays the video as well.
    const iosApp = navigator.standalone === true;
    if (await viaLock() && !iosApp) return set(true);
    if (await viaVideo() || lock) return set(true);
    set(false);
  }
  // The first tap starts whatever couldn't start without one (the video; also a lock the
  // browser refused before the page was touched).
  const tapped = () => { if (want && (!on || (video && video.paused))) grab(); };
  document.addEventListener("pointerup", tapped, true);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") grab();
  });

  function start() { want = true; return grab(); }
  function stop() {
    want = false;
    if (lock) { lock.release().catch(() => { }); lock = null; }
    if (video) { video.pause(); }
    set(false);
  }
  return api;
})();
