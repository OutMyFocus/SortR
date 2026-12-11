// The Shuffler page: start a quick or perfect shuffle, follow it on the wheel picture, test the parts.
(() => {
  const { $, esc, toast, api } = MTG;
  const FIELDS = [
    ["step_ms", "Wheel speed (ms per step, lower is faster)", 0.1],
    ["home_offset", "Home offset (degrees)", 0.5],
    ["feed_seconds", "Roller time per card (s)", 0.05],
    ["roller_speed", "Roller power (0.2 to 1)", 0.05],
    ["slide_seconds", "Wait for the card to slide in (s)", 0.05],
    ["empty_seconds", "Wait at each pocket when emptying (s)", 0.1],
    ["flap_closed", "Flap closed angle", 1],
    ["flap_open", "Flap open angle", 1],
    ["roller_channel", "Roller servo channel", 1],
    ["flap_channel", "Flap servo channel", 1],
  ];
  let state = null, timer;

  function drawWheel(s) {
    const used = s.mode === "perfect" ? (s.base || 12) : 12;
    let h = "";
    for (let p = 0; p < 12; p++) {
      const a0 = (120 - 30 * p) * Math.PI / 180, a1 = a0 + Math.PI / 6;   // pocket p between fins at 120-30p and 150-30p
      const pt = (r, a) => `${(r * Math.cos(a)).toFixed(1)} ${(-r * Math.sin(a)).toFixed(1)}`;
      const cls = s.running && s.pocket === p ? "pk on" : p < used ? "pk" : "pk done";
      h += `<path class="${cls}" d="M${pt(22, a0)} L${pt(100, a0)} A100 100 0 0 0 ${pt(100, a1)} L${pt(22, a1)} A22 22 0 0 1 ${pt(22, a0)}Z"/>`;
      const m = (a0 + a1) / 2;
      h += `<text x="${(68 * Math.cos(m)).toFixed(1)}" y="${(-68 * Math.sin(m) + 5).toFixed(1)}" text-anchor="middle" font-size="13" fill="currentColor">${p + 1}</text>`;
    }
    $("wheel").innerHTML = h;
  }

  function show(s) {
    state = s;
    $("dot").className = "dot " + (s.ok ? "ok" : "off");
    $("status").textContent = s.ok ? "Shuffler connected" + (s.remote ? " (on the sorter's Pi)" : "") : (s.error || "Shuffler not found");
    $("phase").textContent = s.phase_text || s.phase;
    const total = s.cards || 0, fed = s.fed || 0;
    $("bar").style.width = total ? Math.min(100, 100 * fed / total) + "%" : (s.phase === "done" ? "100%" : "0");
    $("count").textContent = s.running && total ? `${fed} of ${total} cards` : "";
    $("msg").hidden = !s.message; $("msg").textContent = s.message || "";
    $("cont").hidden = s.phase !== "pour";
    $("stop").disabled = !s.running;
    $("perfect").disabled = $("quick").disabled = s.running;
    document.querySelectorAll("#tests button").forEach((b) => { b.disabled = s.running; });
    const st = s.settings || {};
    if (document.activeElement !== $("deck")) $("deck").value = st.deck_size || 100;
    document.querySelectorAll("#sizes button").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.n === +st.deck_size)));
    for (const [k] of FIELDS) { const el = $("f_" + k); if (el && document.activeElement !== el) el.value = st[k]; }
    const sens = s.sensors || {};
    const word = (v, yes, no) => v === true ? yes : v === false ? no : "not found";
    $("sensors").textContent = `Home sensor: ${word(sens.home, "sees the hub", "sees the dark mark")}. ` +
      `Hopper sensor: ${word(sens.hopper, "cards in the hopper", "hopper empty")}.`;
    drawWheel(s);
    clearTimeout(timer);
    timer = setTimeout(refresh, s.running ? 700 : 3000);
  }

  async function refresh() { try { show(await api("/api/shuffler")); } catch (e) { timer = setTimeout(refresh, 5000); } }
  async function act(path, body = {}) { try { show(await api(path, body)); } catch (e) { toast(e.message); } }

  $("settings").innerHTML = FIELDS.map(([k, label, step]) =>
    `<label>${esc(label)}<input class="field" type="number" step="${step}" id="f_${k}" data-k="${k}"></label>`).join("");
  $("settings").addEventListener("change", (e) => {
    const k = e.target.dataset.k; if (k) act("/api/shuffler/settings", { [k]: +e.target.value });
  });
  $("sizes").onclick = (e) => { const b = e.target.closest("[data-n]"); if (b) act("/api/shuffler/settings", { deck_size: +b.dataset.n }); };
  $("deck").onchange = () => act("/api/shuffler/settings", { deck_size: +$("deck").value });
  $("perfect").onclick = () => act("/api/shuffler/start", { mode: "perfect", cards: +$("deck").value });
  $("quick").onclick = () => act("/api/shuffler/start", { mode: "quick", cards: +$("deck").value });
  $("cont").onclick = () => act("/api/shuffler/continue");
  $("stop").onclick = () => act("/api/shuffler/stop");
  $("tests").onclick = (e) => { const b = e.target.closest("[data-t]"); if (b) act("/api/shuffler/test", { action: b.dataset.t }); };
  $("flipWheel").onclick = () => act("/api/shuffler/settings", { step_dir: -(state?.settings?.step_dir || 1) });
  $("flipRoller").onclick = () => act("/api/shuffler/settings", { roller_dir: -(state?.settings?.roller_dir || 1) });
  refresh();
})();
