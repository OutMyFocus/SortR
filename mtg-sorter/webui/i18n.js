// SortR in another language. The pages are written in English; when this device or account
// picked French, every sentence that lands on a page is looked up in fr.js and swapped, also
// the ones the scripts add later. A sentence that isn't in the list stays in English.
//
// fr.js: {"English": "Français"}. {} stands for a part that changes (a number, a name); in
// the French it is {} in the same order, or {2} for the second one, and {2s} for a plural s
// when the English had any ending there ("cop{}": copy, copies).
// Card names and rules text stay as they're printed: put data-raw on what isn't ours.
(() => {
  "use strict";
  const KEY = "sortr-lang", HERE = document.currentScript, NAMES = { en: "English", fr: "Français" };
  let lang = "en";
  try { lang = localStorage.getItem(KEY) === "fr" ? "fr" : "en"; } catch (e) { }
  function pick(to) {
    try { localStorage.setItem(KEY, to); } catch (e) { return; }
    setTimeout(() => location.reload(), window.SORTR_PREFS ? 900 : 0);    // after prefs.js has sent it to the account
  }
  // The language buttons, wherever a page has <span data-lang></span>.
  function buttons() {
    for (const el of document.querySelectorAll("[data-lang]")) {
      if (el.childElementCount) continue;
      for (const [k, name] of Object.entries(NAMES)) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "lang-btn"; b.textContent = name; b.lang = k; b.dataset.raw = "";
        b.setAttribute("aria-pressed", String(k === lang));
        b.onclick = () => { if (k !== lang) pick(k); };
        el.append(b);
      }
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", buttons); else buttons();
  addEventListener("sortr-prefs", e => { if (e.detail && (e.detail[KEY] || "en") !== lang && !document.querySelector("dialog[open]")) location.reload(); });
  if (lang === "en") return;

  document.documentElement.lang = lang;
  const exact = new Map(), shapes = [], done = new Map();
  const letters = s => s.replace(/[^\p{L}]/gu, "").length;
  function learn(words) {
    for (const [en, fr] of Object.entries(words)) {
      if (!en.includes("{}")) { exact.set(en, fr); continue; }
      const bits = en.split("{}");
      // Right after a letter, {} is a word's ending (card{}); anywhere else it's anything.
      const re = bits.map((b, i) => (i ? (/\p{L}$/u.test(bits[i - 1]) && !/^\p{L}/u.test(b) ? "(\\p{L}{0,3})" : "(.*?)") : "") + b.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("");
      shapes.push({ re: new RegExp("^" + re + "$", "u"), fr, size: letters(bits.join("")), all: bits.join("").length, ends: bits.map((b, i) => i > 0 && /\p{L}$/u.test(bits[i - 1]) && !/^\p{L}/u.test(b)).slice(1),
        loose: letters(bits.join("")) < 9 && !/[·:→“"(,]/.test(bits.join("")) && /^(\{\}|own|out|need|in|from|back|all|up|by|for|with|to|have)\b|^\{/i.test(en), hint: bits.reduce((a, b) => b.length > a.length ? b : a) });
    }
    shapes.sort((a, b) => b.size - a.size || b.all - a.all);
    done.clear();
  }
  function say(s, deep = 0) {
    if (!/\p{L}{2}/u.test(s)) return s;
    if (exact.has(s)) return exact.get(s);
    if (s.length > 1200) return s;
    for (const p of shapes) {
      if (!s.includes(p.hint)) continue;
      const m = p.re.exec(s);
      if (!m) continue;
      const got = m.slice(1);
      // A short frame around a long text is a sentence we don't know, not this one.
      if (p.loose && got.some(g => g.length > 60)) continue;
      // "{} of {}" is a count, not "Sword of the Animist": only numbers, or words of ours.
      if (p.loose && got.some((g, i) => !p.ends[i] && /\p{Ll}{2}/u.test(g) && (deep > 1 || say(g.trim(), deep + 1) === g.trim()))) continue;
      const part = got.map(g => deep < 2 ? say(g.trim(), deep + 1) === g.trim() ? g : g.replace(g.trim(), () => say(g.trim(), deep + 1)) : g);
      let n = 0;
      return p.fr.replace(/\{(\d*)(s?)\}/g, (_, i, plural) => { const v = part[i ? i - 1 : n++] ?? ""; return plural ? (got[i ? i - 1 : n - 1] && got[i ? i - 1 : n - 1] !== "y" ? "s" : "") : v; });
    }
    return s;
  }
  function tr(raw) {
    if (!raw || !/\p{L}{2}/u.test(raw)) return raw;
    let out = done.get(raw);
    if (out === undefined) {
      const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(raw), core = m[2].replace(/\s+/g, " "), to = say(core);
      out = to === core ? raw : m[1] + to + m[3];
      if (done.size > 6000) done.clear();
      done.set(raw, out);
    }
    return out;
  }
  window.sortrSay = tr;

  const ATTRS = ["title", "aria-label", "placeholder", "alt", "label"], SKIP = "script,style,textarea,code,.wordmark,.brand,[data-raw],[contenteditable],.oracle,.rulings p,.rb-rules,.rb-title,.rb-plain,.rb-kws";
  const mine = new WeakMap();                   // what we wrote ourselves, so it isn't looked up again
  function text(node) {
    if (mine.get(node) === node.data) return;
    const el = node.parentElement;
    if (!el || el.closest(SKIP)) return;
    const to = tr(node.data);
    if (to === node.data) return;
    // An <option> with no value is worth its text: keep the English one for the scripts.
    if (el.tagName === "OPTION" && !el.hasAttribute("value")) el.setAttribute("value", node.data.replace(/\s+/g, " ").trim());
    mine.set(node, to); node.data = to;
  }
  function attrs(el) {
    if (el.closest("[data-raw]")) return;
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (!v) continue;
      const to = tr(v);
      if (to !== v) el.setAttribute(a, to);
    }
  }
  function all(root) {
    if (root.nodeType === 3) return text(root);
    if (root.nodeType !== 1) return;
    attrs(root);
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    while (w.nextNode()) w.currentNode.nodeType === 3 ? text(w.currentNode) : attrs(w.currentNode);
  }
  function start(words) {
    learn(words);
    all(document.documentElement);
    new MutationObserver(list => {
      for (const m of list) {
        if (m.type === "childList") m.addedNodes.forEach(all);
        else if (m.type === "characterData") text(m.target);
        else attrs(m.target);
      }
    }).observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }
  for (const f of ["confirm", "alert", "prompt"]) {
    const was = window[f].bind(window);
    window[f] = (s, ...more) => was(String(s ?? "").split("\n").map(tr).join("\n"), ...more);
  }
  // Dates written the browser's way ("Dec 30") follow the language too.
  for (const f of ["toLocaleDateString", "toLocaleTimeString", "toLocaleString"]) {
    const was = Date.prototype[f];
    Date.prototype[f] = function (l, o) { return was.call(this, l === undefined || Array.isArray(l) && !l.length ? "fr-CA" : l, o); };
  }
  window.SORTR_WORDS = start;
  // While the page is still being read, the list loads in line, so no English flashes by.
  const src = HERE && HERE.dataset[lang];
  if (src && document.readyState === "loading") document.write(`<script src="${src}"><\/script>`);
})();
