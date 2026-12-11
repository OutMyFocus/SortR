// Sort in passes: more piles than the sorter has bins. Pick a way to sort; the plan shows
// each run as a picture (what goes in the hopper, which piles land in which bin), and
// each run starts from here. Bins holding more than one pile go round again.
(() => {
  const { $, esc, toast, api } = MTG;
  const KEY = "sortr-passes";
  let ways = [], plan = null, run = null, timer = null;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (e) {}
  let by = saved.by || "color", done = new Set(saved.done || []), going = saved.going || null;
  const keep = () => { try { localStorage.setItem(KEY, JSON.stringify({ by, done: [...done], going, owned: $("owned").checked })); } catch (e) {} };
  $("owned").checked = !!saved.owned;
  $("owned").onchange = keep;
  const cards = n => `${n.toLocaleString()} card${n === 1 ? "" : "s"}`;

  function renderWays() {
    $("ways").innerHTML = ways.map(w => `<button class="way" data-by="${w.id}" aria-pressed="${w.id === by}"><b>${esc(w.label)}</b><small>${esc(w.hint)}</small><span class="n">${w.piles} piles</span></button>`).join("");
  }
  function render() {
    if (!plan) return;
    const steps = plan.steps, runs = steps.length;
    $("binsNote").textContent = `This sorter: ${plan.bins.length} bins for piles, bin ${plan.unread} for cards it can't read`;
    $("summary").innerHTML = `<b>${plan.piles} piles in ${runs} run${runs === 1 ? "" : "s"}.</b> ` + (runs === 1 ? "One run does it."
      : `Every card goes through at most ${plan.rounds} times. After each run, lift the bins out and keep their stacks apart: the picture says which bins are finished and which go back in.`);
    const next = steps.find(s => !done.has(s.n))?.n;
    let html = "", round = 0;
    for (const s of steps) {
      if (s.round !== round) { round = s.round; if (plan.rounds > 1) html += `<div class="round-head">Round ${round}</div>`; }
      const isDone = done.has(s.n), isNow = going === s.n && run?.running;
      const load = s.load ? `the stack from <b>bin ${s.load.bin}</b> of step ${s.load.step}` : "<b>every card</b>";
      html += `<section class="panel pstep${isDone ? " done" : ""}${isNow ? " now" : ""}" data-step="${s.n}">
        <div class="pstep-top">
          <span class="pstep-n">${isDone ? '<svg><use href="#i-check" /></svg>' : s.n}</span>
          <span class="pstep-what"><b>Step ${s.n}: load ${load}</b><span class="sub">${s.load ? esc(s.load.label) : "The whole pile you want sorted"}</span></span>
          <span class="pstep-acts">
            ${isDone ? `<button class="link-btn" data-undo="${s.n}">Not done</button>` : `<button class="link-btn" data-done="${s.n}">Mark done</button><button class="btn ${s.n === next ? "primary" : "ghost"}" data-start="${s.n}"${run?.running ? " disabled" : ""}>Start step ${s.n}</button>`}
          </span>
        </div>
        <div class="flow">
          <div class="hopper"><svg><use href="#i-stack" /></svg><span>${s.load ? `Bin ${s.load.bin}<br>of step ${s.load.step}` : "All the cards"}</span></div>
          <svg class="flow-arrow"><use href="#i-arrow" /></svg>
          <div class="bin-row">${s.bins.map(b => `<div class="pbin${b.final ? " final" : ""}">
              <span class="num">Bin ${b.bin}</span>
              <span class="piles">${b.piles.map(p => `<span class="pile">${esc(p)}</span>`).join("")}</span>
              <span class="then">${b.final ? '<svg><use href="#i-check" /></svg>Finished pile' : `<svg><use href="#i-loop" /></svg>Back in for step ${b.next}`}</span>
            </div>`).join("")}
            <div class="pbin unread"><span class="num">Bin ${plan.unread}</span><span class="piles"><span class="pile">Not read</span></span><span class="then">Put these through again</span></div>
          </div>
        </div>
      </section>`;
    }
    $("steps").innerHTML = html;
    $("footNote").textContent = done.size === runs ? "All done. On the Places page you can say which box each pile went into." : "";
    renderRun();
  }
  function renderRun() {
    const show = run && (run.running || (going && run.done && run.cards?.length));
    $("runPanel").hidden = !show;
    if (!show) return;
    const n = (run.cards || []).length, c = run.counts || {};
    $("runTitle").textContent = run.running ? `Sorting step ${going ?? ""}` : `Step ${going ?? ""} stopped`;
    $("stopBtn").hidden = !run.running;
    const unread = (c.unsure || 0) + (c.unknown || 0);
    $("runStatus").textContent = (run.running ? `${cards(n)} so far` : `${cards(n)}. ${run.done || ""}`) + (unread ? ` · ${unread} not read` : "")
      + (run.save === false ? " · not saved again" : " · saved to your collection");
    $("runTally").innerHTML = (run.tally || []).map(t => `<span><b>Bin ${t.bin}</b> ${esc(t.label)}: ${t.cards}</span>`).join("");
  }
  async function poll() {
    try { run = await api("/api/machine/sort"); } catch (e) { run = null; }
    if (run?.running && !timer) timer = setInterval(poll, 2000);
    if (!run?.running && timer) {
      clearInterval(timer); timer = null;
      // the hopper ran empty: that step is done
      if (going && run && /hopper is empty|nothing came out twice/.test(run.done || "") && (run.cards || []).length) { done.add(going); keep(); toast(`Step ${going} done`); }
    }
    render();
  }
  async function load() {
    try {
      const js = await api("/api/machine/passes?by=" + encodeURIComponent(by));
      ways = js.ways; plan = js.plan;
    } catch (e) {
      if (by !== "color") { by = "color"; return load(); }
      toast(e.message); return;
    }
    renderWays(); render();
  }
  $("ways").onclick = e => {
    const b = e.target.closest("[data-by]"); if (!b || b.dataset.by === by) return;
    if (run?.running) return toast("A run is going: stop it first");
    if (done.size && !confirm("Start a new plan? The steps you've done are cleared.")) return;
    by = b.dataset.by; done = new Set(); going = null; keep(); load();
  };
  $("steps").onclick = async e => {
    const st = e.target.closest("[data-start]"), d = e.target.closest("[data-done]"), u = e.target.closest("[data-undo]");
    if (d) { done.add(+d.dataset.done); keep(); render(); }
    if (u) { done.delete(+u.dataset.undo); keep(); render(); }
    if (!st) return;
    const n = +st.dataset.start;
    try {
      run = await api("/api/machine/sort", { pass: { by, step: n, bins: plan.bins, unread: plan.unread }, ...(n > 1 || $("owned").checked ? { save: false } : {}) });
      going = n; keep(); toast(`Step ${n} started`);
      if (!timer) timer = setInterval(poll, 2000);
      render();
    } catch (err) { toast(err.message); }
  };
  $("stopBtn").onclick = async () => { try { run = await api("/api/machine/sort/stop", {}); render(); } catch (e) { toast(e.message); } };
  load().then(poll);
})();
