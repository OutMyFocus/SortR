// Keeps the screen on while a page wants it (the Play page's life counter, scanning with
// the phone's camera), so a phone lying on the table doesn't go dark.
//   MTGWake.start()  ask for it      MTGWake.stop()  let the screen sleep again
//   MTGWake.onchange = on => ...     told whenever it turns on or off
// Two ways, used together where one alone isn't enough:
// - The Screen Wake Lock API (Chrome on Android, Safari from iOS 16.4). The phone lets go of
//   it whenever the page is hidden, and on an iPhone a lock asked for again without a tap
//   can look held while the screen still sleeps. So it is asked for again on every tap
//   (at most every 15 s), and right away when the page comes back.
// - A tiny looping video with a silent sound track, muted, which a phone doesn't sleep
//   through. It is used on every iPhone (where the lock alone has let screens sleep: home
//   screen apps before iOS 18.4, Low Power Mode, a lock gone stale) and wherever the lock
//   is refused. A video can only start from a tap, so it waits for the first touch.
window.MTGWake = (() => {
  const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const hasLock = "wakeLock" in navigator && window.isSecureContext;
  let want = false, lock = null, video = null, on = false, lastAsk = 0;
  const api = { start, stop, get on() { return on; }, onchange: null };
  const set = v => { if (v !== on) { on = v; if (api.onchange) api.onchange(on); } };
  const videoOn = () => !!video && !video.paused;
  // On an iPhone only the playing video is trusted; elsewhere the lock is enough.
  const refresh = () => set(want && (isIOS ? videoOn() : !!lock || videoOn()));

  // A new lock first, then the old one let go, so the screen is never without one.
  async function askLock() {
    if (!hasLock) return false;
    lastAsk = Date.now();
    try {
      const fresh = await navigator.wakeLock.request("screen");
      const old = lock; lock = fresh;
      fresh.addEventListener("release", () => { if (lock === fresh) lock = null; refresh(); });
      if (old) old.release().catch(() => { });
      if (!want) { fresh.release().catch(() => { }); lock = null; }
      return true;
    } catch (e) { return false; }
  }
  function playVideo() {
    if (!video) {
      video = document.createElement("video");
      video.muted = true; video.loop = true; video.playsInline = true;
      for (const a of ["muted", "playsinline", "webkit-playsinline", "disablepictureinpicture", "disableremoteplayback"]) video.setAttribute(a, "");
      video.setAttribute("aria-hidden", "true"); video.setAttribute("title", "");
      // On the screen (an iPhone doesn't count a video that's out of sight) but too small and
      // faint to see, and never in the way of a tap.
      video.style.cssText = "position:fixed;right:0;bottom:0;width:2px;height:2px;opacity:.02;pointer-events:none;z-index:-1";
      video.src = "/static/keep-awake.mp4?v=2";
      // A short loop can stall on some phones: jump back before it ends.
      video.addEventListener("timeupdate", () => { if (video.currentTime > 8) video.currentTime = 0.5; });
      video.addEventListener("pause", refresh); video.addEventListener("playing", refresh);
      document.body.append(video);
    }
    return video.play().then(() => true, () => false);
  }
  async function grab(tap) {
    if (!want || document.visibilityState !== "visible") return refresh();
    const needVideo = isIOS || !hasLock;
    if (!lock || (tap && Date.now() - lastAsk > 15000)) {
      if (!(await askLock()) && hasLock) { /* refused (no tap yet, Low Power Mode): the video carries it */ }
    }
    if ((needVideo || !lock) && !videoOn()) await playVideo();
    refresh();
  }
  document.addEventListener("pointerup", () => { if (want) grab(true); }, true);
  document.addEventListener("touchend", () => { if (want && !on) grab(true); }, true);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") grab(false); else refresh(); });
  addEventListener("pageshow", e => { if (e.persisted) grab(false); });

  function start() { want = true; return grab(false); }
  function stop() {
    want = false;
    if (lock) { lock.release().catch(() => { }); lock = null; }
    if (video) video.pause();
    refresh();
  }
  return api;
})();
