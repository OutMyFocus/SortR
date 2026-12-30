// Finding a card by its name, the way people type it: no accents or apostrophes needed
// ("urzas saga"), words in any order ("ring sol"), run together ("lightningbolt"), only the
// start of each ("jace mind"), and with a typo or two ("lightnig bolt"). The search at the top
// of every page, Card lookup and Collection all ask here, so they find the same cards.
// The scanner's own picker does the same on the server (mtgscanner/name_search.py).
(() => {
  const key = s => String(s ?? "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/æ/g, "ae").replace(/œ/g, "oe").replace(/ø/g, "o")
    .replace(/['’‘`´".]/g, "").replace(/_+/g, " blank ").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
  // list: anything, the most wanted first (a tie goes to the earlier one). name(x): its name.
  function index(list, name = x => x) {
    const items = list.map((it, i) => {
      const faces = String(name(it) ?? "").split(" // ").map(key), k = faces.join(" ");
      return { it, i, k, faces, words: k.split(" "), run: k.replace(/ /g, "") };
    });
    return { items, vocab: null };
  }
  // How well the words of q fit a name: 0 for not at all, else 1 (in the middle of a word) to 8 (it's the name).
  function fit(x, q, words, run) {
    if (x.k === q) return 8;
    if (x.faces.includes(q)) return 7;
    if (x.faces.some(f => f.startsWith(q))) return 6;
    if ((" " + x.k).includes(" " + q)) return 5.9;
    if (words.length > 1) {
      const left = [...x.words];
      if (words.every(w => { let at = left.indexOf(w); if (at < 0) at = left.findIndex(y => y.startsWith(w)); if (at < 0) return false; left.splice(at, 1); return true; })) return 4;
    }
    if (run.length > 3 && x.run.startsWith(run)) return 4;
    return run.length > 2 && x.run.includes(run) ? 1 : 0;
  }
  // Letters to add, drop, change or swap to make a from b, or anything over `most` when it's more.
  function edits(a, b, most) {
    if (Math.abs(a.length - b.length) > most) return most + 1;
    let two = [], one = Array.from({ length: b.length + 1 }, (_, j) => j);
    for (let i = 1; i <= a.length; i++) {
      const row = [i]; let least = i;
      for (let j = 1; j <= b.length; j++) {
        let d = Math.min(one[j] + 1, row[j - 1] + 1, one[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d = Math.min(d, two[j - 2] + 1);
        row.push(d); if (d < least) least = d;
      }
      if (least > most) return most + 1;
      two = one; one = row;
    }
    return one[b.length];
  }
  const slips = w => w.length < 4 ? 0 : w.length < 8 ? 1 : 2;
  const sorted = w => [...w].sort().join("");
  // Names where every word is close to one that was typed: Map of item -> how many letters are off.
  function close(ix, words) {
    if (!ix.vocab) { ix.vocab = new Map(); for (const x of ix.items) for (const w of new Set(x.words)) { if (!ix.vocab.has(w)) ix.vocab.set(w, []); ix.vocab.get(w).push(x); } }
    let found = null;
    words.forEach((w, n) => {
      const most = slips(w), last = n === words.length - 1, here = new Map(), mixed = w.length === 3 && sorted(w);      // ("teh", "rng")
      for (const [v, xs] of ix.vocab) {
        let d = v.startsWith(w) ? 0 : most ? edits(w, v, most) : mixed && (v.length === 3 ? sorted(v) === mixed : v.length === 4 && v[0] === w[0] && edits(w, v, 1) === 1) ? 1 : 9;
        if (last && d > most && most && v.length > w.length) d = edits(w, v.slice(0, w.length), most) + .5;      // still typing this word
        if (d > (mixed ? 1 : most + .5)) continue;
        for (const x of xs) if ((!found || found.has(x)) && !(here.get(x) <= d)) here.set(x, d);
      }
      if (found) for (const [x, d] of here) here.set(x, d + found.get(x));
      found = here;
    });
    return found || new Map();
  }
  // The best matches, best first: [{ it, s, close }]. close: only with a typo forgiven.
  function search(ix, text, limit = 1e9) {
    const q = key(text); if (!q) return [];
    const words = q.split(" "), run = q.replace(/ /g, ""), n = Math.log(ix.items.length + 2), out = [];
    // Between names that fit about as well, the more wanted one: "bolt" is Lightning Bolt.
    const wanted = x => 2 * (1 - Math.log(x.i + 1) / n);
    for (const x of ix.items) { const s = fit(x, q, words, run); if (s) out.push({ it: x.it, s: s > 6 ? 90 + s : s + wanted(x), good: s >= 4 }); }
    out.sort((a, b) => b.s - a.s);
    // Nothing that starts like what was typed: it may be a typo.
    if (run.length > 3 && !out.some(o => o.good)) {
      const have = new Set(out.map(o => o.it)), more = [];
      for (const [x, d] of close(ix, words)) if (!have.has(x.it)) more.push({ it: x.it, s: wanted(x) - 2 * d - Math.abs(x.words.length - words.length) * .3, close: true });
      out.push(...more.sort((a, b) => b.s - a.s).slice(0, 40));
    }
    return out.slice(0, limit);
  }
  // Is every word typed somewhere in this text? (key() of the text; for lists that also hold sets and places)
  const has = (k, text) => { const q = key(text); return !q || k.includes(q) || q.split(" ").every(w => (" " + k).includes(" " + w)); };
  // "FRA 419", "#419", "cn:419", "s:fra", "fra#419": one printing, or a set's.
  function number(raw) {
    const t = String(raw).trim(); let m;
    if ((m = t.match(/^(?:s|set|e):([a-z0-9]{2,6})(?:\s+(?:cn:|#)?([0-9]+[a-z★]?))?$/i))) return { set: m[1], cn: m[2] || "" };
    if ((m = t.match(/^(?:cn:|#)([0-9]+[a-z★]?)(?:\s+(?:s|set):([a-z0-9]{2,6}))?$/i))) return { set: m[2] || "", cn: m[1] };
    if ((m = t.match(/^([a-z0-9]{2,6})\s*[ #-]\s*([0-9]+[a-z★]?)$/i)) && /[a-z]/i.test(m[1])) return { set: m[1], cn: m[2] };
    return null;
  }
  // Card lookup's own words, like t:goblin or mv<=3.
  const isFilter = raw => /(^|\s)-?[a-z]+(:|<=|>=|<|>|=)\S/i.test(raw);
  window.SortRFind = { key, index, search, has, number, isFilter };
})();
