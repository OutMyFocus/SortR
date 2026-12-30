// The Rules page: search the official rulebook, and every keyword in plain words.
(() => {
  const { $, esc, api } = MTG, mana = t => VAULT.mana(t);
  const norm = s => String(s).toLowerCase().replace(/[’‘]/g, "'").replace(/[“”]/g, '"').normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  let R = null, byNum = new Map(), title = new Map(), letter = "";
  const group = n => (n.match(/^\d{3}\.\d+/) || [n])[0];
  const isHead = r => r[1].length < 60 && !/[.”"]$/.test(r[1]);
  const link = (n, text) => `<a href="#${n}">${text}</a>`;

  // A rule's words: symbols as pictures, the rules it names as links, and what was searched for marked.
  function words(text, find) {
    let html = mana(text).replace(/\b(\d{3}(?:\.\d+[a-z]?)?)\b(?![^<]*>)/g, m => (byNum.has(m) || title.has(m)) ? link(m, m) : m);
    for (const w of find || []) if (w.length > 1) html = html.replace(new RegExp(`(${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})(?![^<]*>)`, "gi"), "<mark>$1</mark>");
    return html;
  }
  const rule = (r, find, big) => `<li id="r${r[0]}"${big ? ' class="on"' : ""}><a class="rb-n" href="#${r[0]}">${r[0]}</a><div>${isHead(r) ? `<b>${esc(r[1])}</b>` : `<p>${words(r[1], find)}</p>`}${r[2].map(x => `<p class="rb-ex"><b>Example</b> ${words(x, find)}</p>`).join("")}</div></li>`;
  const kw = k => `<li><a href="#${k.rule}"><b>${esc(k.name)}</b><span>${mana(k.plain)}</span></a></li>`;

  // ---------- the front: keywords and the contents ----------
  function front() {
    const letters = [...new Set(R.keywords.map(k => k.name[0].toUpperCase()))].filter(l => /[A-Z]/.test(l));
    const list = letter ? R.keywords.filter(k => k.name[0].toUpperCase() === letter)
      : ["Deathtouch", "Double Strike", "First Strike", "Flash", "Flying", "Haste", "Hexproof", "Indestructible", "Lifelink", "Menace", "Protection", "Reach", "Scry", "Trample", "Vigilance", "Ward"].map(n => R.keywords.find(k => k.name === n)).filter(Boolean);
    $("rbOut").innerHTML = `<section class="panel rb-pad"><div class="panel-head"><h3>What keywords mean</h3><span class="sub">${R.keywords.length} keywords</span></div>
        <div class="rb-letters" role="group" aria-label="First letter"><button class="chip" data-l="" aria-pressed="${!letter}">Common</button>${letters.map(l => `<button class="chip" data-l="${l}" aria-pressed="${l === letter}">${l}</button>`).join("")}</div>
        <ul class="rb-kws">${list.map(kw).join("")}</ul></section>
      <section class="panel rb-pad"><div class="panel-head"><h3>The whole rulebook</h3><span class="sub">From ${esc(R.date)}</span></div>
        ${R.sections.filter(s => s[0].length === 1).map(s => `<details class="rb-sec"><summary>${s[0]}. ${esc(s[1])}</summary><ul>${R.sections.filter(x => x[0].length === 3 && x[0][0] === s[0]).map(x => `<li>${link(x[0], `<span class="rb-n">${x[0]}</span> ${esc(x[1])}`)}</li>`).join("")}</ul></details>`).join("")}
        <p class="sub">The official Comprehensive Rules, straight from Wizards of the Coast.</p></section>`;
  }
  // ---------- one part of the book ----------
  function open(n) {
    const top = n.slice(0, 3), g = group(n), name = title.get(top) || "", whole = n.length === 3;
    const manyHeads = whole && (top === "701" || top === "702");
    const list = R.rules.filter(r => whole ? r[0].startsWith(top + ".") && (!manyHeads || !/[a-z]$/.test(r[0])) : group(r[0]) === g);
    const k = !whole && R.keywords.find(x => x.rule === g);
    $("rbOut").innerHTML = `<section class="panel rb-pad"><p class="rb-crumbs"><a href="#">Rules</a>${whole ? "" : ` › ${link(top, `${top}. ${esc(name)}`)}`}</p>
      <h2 class="rb-title">${whole ? `${top}. ${esc(name)}` : esc(k ? k.name : list[0] && isHead(list[0]) ? list[0][1] : `Rule ${g}`)}</h2>
      ${k ? `<p class="rb-plain"><b>In plain words</b> ${mana(k.plain)}</p>` : ""}
      <ul class="rb-rules">${list.map(r => rule(r, null, r[0] === n && n !== g)).join("")}</ul></section>`;
    const el = n !== g && document.getElementById("r" + n);
    if (el) el.scrollIntoView({ block: "center" }); else scrollTo(0, 0);
  }
  // ---------- search ----------
  function search(q) {
    const num = q.trim().match(/^\d{3}(\.\d+[a-z]?)?$/);
    if (num && (byNum.has(num[0]) || title.has(num[0]))) return open(num[0]);
    const t = norm(q).split(/\s+/).filter(Boolean), all = s => t.every(w => s.includes(w));
    const start = s => norm(s).startsWith(norm(q).trim());
    const k = R.keywords.filter(x => all(norm(x.name)) || q.length > 3 && all(norm(x.name + " " + x.plain))).sort((a, b) => start(b.name) - start(a.name));
    const g = R.glossary.filter(x => all(norm(x[0]))), rules = R.rules.filter(r => !isHead(r) && all(r._k ||= norm(r[1])));
    // The rules under a title that says it come first.
    const under = r => { const h = byNum.get(group(r[0])); return +(all(norm((h && isHead(h) ? h[1] : "") + " " + (title.get(r[0].slice(0, 3)) || "")))); };
    rules.sort((a, b) => under(b) - under(a));
    $("rbOut").innerHTML = !k.length && !g.length && !rules.length ? '<section class="panel rb-pad"><p class="sub">Nothing in the rulebook says that. Try fewer words.</p></section>'
      : (k.length ? `<section class="panel rb-pad"><h3>Keywords</h3><ul class="rb-kws">${k.slice(0, 6).map(kw).join("")}</ul></section>` : "")
      + (g.length ? `<section class="panel rb-pad"><h3>Words of the game</h3><dl class="rb-gl">${g.slice(0, 6).map(x => `<dt>${esc(x[0])}</dt><dd>${words(x[1], t)}</dd>`).join("")}</dl></section>` : "")
      + (rules.length ? `<section class="panel rb-pad"><div class="panel-head"><h3>Rules</h3><span class="sub">${rules.length > 40 ? `the first 40 of ${rules.length}` : rules.length}</span></div><ul class="rb-rules">${rules.slice(0, 40).map(r => rule(r, t)).join("")}</ul></section>` : "");
  }
  function draw() {
    const q = $("rbQ").value.trim(), n = decodeURIComponent(location.hash.slice(1));
    if (q) search(q); else if (byNum.has(n) || title.has(n) && n.length === 3) open(n); else front();
  }
  let t = null;
  $("rbQ").oninput = () => { clearTimeout(t); t = setTimeout(() => R && draw(), 150); };
  addEventListener("hashchange", () => { $("rbQ").value = ""; if (R) draw(); });
  $("rbOut").onclick = e => {
    const l = e.target.closest("[data-l]"); if (l) { letter = l.dataset.l; return front(); }
    const a = e.target.closest('a[href^="#"]');           // the same rule again, from a search
    if (a && a.getAttribute("href") === (location.hash || "#")) { e.preventDefault(); $("rbQ").value = ""; draw(); }
  };
  async function start(tries = 0) {
    try { R = await api("/api/rules"); }
    catch (e) {
      $("rbOut").innerHTML = `<section class="panel rb-pad"><p class="sub">${esc(e.message)}</p></section>`;
      if (tries < 8) setTimeout(() => start(tries + 1), 4000);
      return;
    }
    byNum = new Map(R.rules.map(r => [r[0], r])); title = new Map(R.sections);
    const q = new URLSearchParams(location.search).get("q"); if (q) $("rbQ").value = q;
    draw();
  }
  start();
})();
