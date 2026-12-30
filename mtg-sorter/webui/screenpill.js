// The "Screen stays on" button on the Play page and at a shared table. On by default while
// the page is open; the button turns it off (remembered). SortRScreenPill(el) wires one up;
// more can be added later (the table view's menu has its own).
window.SortRScreenPill = (() => {
  const KEY = "mtg-play-awake", pills = new Set();
  let wanted = true;
  try { wanted = localStorage.getItem(KEY) !== "off"; } catch (e) { }
  function show() {
    const on = window.MTGWake && MTGWake.on;
    const words = !wanted ? "Screen can sleep" : on ? "Screen stays on" : "Tap to keep the screen on";
    for (const el of pills) {
      el.setAttribute("aria-pressed", wanted);
      el.classList.toggle("on", wanted && on); el.classList.toggle("wait", wanted && !on);
      el.querySelector("span").textContent = words;
    }
  }
  function toggle() {
    // While it says "Tap to keep the screen on", a tap on it starts it instead of turning it off.
    if (wanted && window.MTGWake && !MTGWake.on) { MTGWake.start(); return; }
    wanted = !wanted;
    try { localStorage.setItem(KEY, wanted ? "on" : "off"); } catch (e) { }
    if (window.MTGWake) wanted ? MTGWake.start() : MTGWake.stop();
    show();
  }
  const start = () => { if (wanted && window.MTGWake) MTGWake.start(); };
  if (window.MTGWake) { MTGWake.onchange = show; start(); }
  const add = el => { if (el && !pills.has(el)) { pills.add(el); el.onclick = toggle; } show(); };
  add.start = start;
  return add;
})();
