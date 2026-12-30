// Keywords in a card's text you can tap: "Trample" lights up, and a tap says in plain words
// what it does, with the way to the official rule (mtgscanner/rulebook.py).
// KEYWORDS.light(element) does it for the text already in that element.
window.KEYWORDS = (() => {
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let words = null, pattern = null, asked = null, pop = null;
  function load() {
    return asked ||= fetch("/api/keywords").then(r => r.ok ? r.json() : null).then(js => {
      if (!js || !js.keywords || !js.keywords.length) { asked = null; return; }
      words = new Map(js.keywords.map(k => [k[0].toLowerCase(), k]));
      const names = [...words.keys()].sort((a, b) => b.length - a.length).map(n => n.replace(/[.*+?^${}()|[\]\\!]/g, "\\$&"));
      // (its other forms too: surveils, milled, connives, equipped...)
      pattern = new RegExp(`(?<![\\w'’-])(${names.join("|")})(s|es|ed|d|ped|led)?(?![\\w-])`, "gi");
    }).catch(() => { asked = null; });
  }
  function mark(el) {
    if (!pattern || !el.isConnected) return;
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), nodes = [];
    while (walk.nextNode()) if (!walk.currentNode.parentElement.closest("button, a")) nodes.push(walk.currentNode);
    let depth = 0;                                        // reminder text (in brackets) explains itself
    for (const node of nodes) {
      const text = node.data; let out = "", at = 0;
      const inside = []; for (const ch of text) { if (ch === "(") depth++; inside.push(depth); if (ch === ")" && depth) depth--; if (ch.length > 1) inside.push(depth); }
      for (const m of text.matchAll(pattern)) {
        if (inside[m.index]) continue;
        out += esc(text.slice(at, m.index)) + `<button type="button" class="kw" data-kw="${esc(m[1].toLowerCase())}">${esc(m[0])}</button>`;
        at = m.index + m[0].length;
      }
      if (!out) continue;
      const span = document.createElement("span"); span.innerHTML = out + esc(text.slice(at)); node.replaceWith(...span.childNodes);
    }
  }
  function light(el) { if (!el) return; if (pattern) mark(el); else load().then(() => mark(el)); }
  function shut() { if (pop) { pop.remove(); pop = null; } }
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-kw]");
    if (!b) { if (pop && !pop.contains(e.target)) shut(); return; }
    e.preventDefault(); shut();
    const k = words && words.get(b.dataset.kw); if (!k) return;
    pop = document.createElement("div"); pop.className = "kw-pop"; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", k[0]);
    pop.innerHTML = `<b>${esc(k[0])}</b><p>${window.VAULT ? VAULT.mana(k[2]) : esc(k[2])}</p><a href="/rules#${k[1]}">Read the official rule</a>`;
    document.body.append(pop);
    const r = b.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    pop.style.left = `${Math.max(12, Math.min(innerWidth - w - 12, r.left + r.width / 2 - w / 2))}px`;
    pop.style.top = `${r.top - h - 10 > 70 ? r.top - h - 10 : Math.min(innerHeight - h - 12, r.bottom + 10)}px`;
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") shut(); });
  addEventListener("scroll", shut, { passive: true });
  return { light, load };
})();
