// The Collection page's Sources panel: import another app's file (or a pasted list) as its own source, see every
// source, and remove one (with its cards) in one go. Came from Commander Vault.
(() => {
  const { $, esc, toast, api } = MTG;
  let csv = "";

  function list(sources) {
    $("sourceList").innerHTML = sources.length ? sources.map(s => `<div class="source-row">
        <span><b>${esc(s.name)}</b><small class="sub" style="display:block">${s.cards} card${s.cards === 1 ? "" : "s"}${s.added ? " · " + esc(s.added.slice(0, 10)) : ""}${s.scanned ? " · remove scans on the History page" : ""}</small></span>
        ${s.scanned ? "" : `<button class="btn ghost danger" data-src="${esc(s.name)}">Remove</button>`}</div>`).join("")
      : '<p class="sub">No cards yet.</p>';
  }
  const load = () => api("/api/sources").then(js => list(js.sources)).catch(() => { });

  // Look at what was picked or pasted before anything is added: how many cards, from which app, and every row
  // that can't come in the way it's written (the line it's on, what it says, why, and what happens to it).
  const rowsWord = n => `${n.toLocaleString()} row${n === 1 ? "" : "s"}`;
  const FATE = {   // what happens to the rows of each kind
    empty: "left out", none: "left out", unknown: "", unchecked: "checked when you import", mixed: "imported by its name",
    id: "imported", printing: "imported", renamed: "imported", quantity: "imported as 1 card", price: "imported, no price paid", currency: "imported, no price paid",
  };
  let seen = null;   // the last preview
  const START = $("mbPreview").textContent;   // what the panel says before a file is picked
  function showCheck() {
    const p = seen, box = $("mbCheck");
    box.hidden = !p || !p.problems.length;
    if (box.hidden) return;
    const skip = $("mbSkip").checked;
    $("mbCheckTitle").textContent = `${rowsWord(p.problem_rows)} to look at before you import`;
    $("mbSkipRow").hidden = !p.unknown;
    $("mbSkipText").textContent = `Leave out the ${rowsWord(p.unknown)} that ${p.unknown === 1 ? "isn't a card" : "aren't cards"}. Off: ${p.unknown === 1 ? "it comes" : "they come"} in by name, with no picture or price`;
    const out = p.left_out + (skip ? p.unknown : 0);
    $("mbMend").hidden = !out;
    $("mbMendText").textContent = `Download the ${rowsWord(out)} left out, to fix`;
    $("mbProblems").innerHTML = p.kinds.map(k => {
      const rows = p.problems.filter(x => x.kind === k.kind);
      const fate = k.kind === "unknown" ? (skip ? "left out" : "imported by name only")
        : k.kind === "unchecked" && !p.online ? "imported by name only" : FATE[k.kind];   // no Scryfall to ask (offline)
      const bad = fate === "left out";
      return `<details class="ic-kind${bad ? " is-out" : ""}" ${bad || k.kind === "unknown" || k.kind === "mixed" || k.rows <= 6 ? "open" : ""}>
        <summary><span class="ic-name"><b>${esc(k.label)}</b> <span class="ic-count">${rowsWord(k.rows)}</span></span><span class="ic-fate">${esc(fate)}</span></summary>
        <ol>${rows.map(x => `<li><span class="ic-line">Line ${x.line}</span><span class="ic-text">${esc(x.text)}</span><span class="ic-why">${esc(x.why)}</span></li>`).join("")}</ol>
        ${rows.length < k.rows ? `<p class="sub">And ${rowsWord(k.rows - rows.length)} more like ${rows.length === 1 ? "this" : "these"}.</p>` : ""}
      </details>`;
    }).join("");
  }
  let asked = 0;     // only the newest look is shown: an older, slower answer never replaces it
  async function check(text, name) {
    const mine = ++asked;
    csv = ""; seen = null; $("mbImport").disabled = true; showCheck();
    if (!text.trim()) { $("mbPreview").textContent = START; return; }
    $("mbPreview").textContent = "Reading the rows…";
    try {
      const p = await api("/api/sources/manabox", { csv: text, preview: true });
      if (mine !== asked) return;
      csv = text; seen = p;
      const fine = p.problems.length ? ` ${rowsWord(p.problem_rows)} need a look first: the list is below.` : " Every row reads fine. Ready to import.";
      $("mbPreview").innerHTML = `Looks like <b>${esc(p.app)}</b>: ${p.cards.toLocaleString()} cards in ${rowsWord(p.rows)}.${fine}` + (p.repeats.length ? ` <span class="warn">Check these quantities first, they may be scanner repeats: ${esc(p.repeats.join(", "))}.</span>` : "");
      if (!$("mbName").value) $("mbName").value = name;
      $("mbSkip").checked = true;
      showCheck();
      $("mbImport").disabled = false;
    } catch (e) { if (mine === asked) $("mbPreview").textContent = e.message; }
  }
  $("mbSkip").onchange = showCheck;
  $("mbMend").onclick = async () => {
    if (!csv) return;
    try { toast(`Downloaded ${await MTG.download("/api/sources/manabox", { csv, to_mend: true })}. Fix the rows and import that file`); }
    catch (e) { toast(e.message); }
  };
  $("mbFile").onchange = async () => {
    const f = $("mbFile").files[0];
    if (f) { $("mbPaste").value = ""; check(await f.text(), f.name.replace(/\.(csv|txt)$/i, "")); }
  };
  let wait = 0;
  $("mbPaste").oninput = () => {
    clearTimeout(wait); $("mbFile").value = "";
    wait = setTimeout(() => check($("mbPaste").value, "Pasted list"), 500);
  };
  $("mbImport").onclick = async () => {
    if (!csv) return;
    $("mbImport").disabled = true; $("mbPreview").textContent = "Importing…";
    try {
      const js = await api("/api/sources/manabox", { csv, name: $("mbName").value, skip_unknown: $("mbSkip").checked });
      const notes = [js.left_out ? `${rowsWord(js.left_out)} left out` : "", js.by_name ? `${rowsWord(js.by_name)} came in by name only` : ""].filter(Boolean);
      toast(`Imported ${js.cards.toLocaleString()} cards as "${js.source}"` + (notes.length ? `. ${notes.join(", ")}` : "")); list(js.sources);
      $("mbFile").value = ""; $("mbPaste").value = ""; $("mbName").value = ""; csv = ""; seen = null; showCheck();
      $("mbPreview").textContent = `Done: ${js.cards.toLocaleString()} cards added as "${js.source}".` + (notes.length ? ` ${notes.join(", ")}.` : "") + " Each import is its own source, so a bad one can be removed in one step.";
      window.COLLECTION?.reload();
    } catch (e) { toast(e.message); $("mbImport").disabled = false; $("mbPreview").textContent = e.message; }
  };
  $("sourceList").onclick = async e => {
    const b = e.target.closest("[data-src]"); if (!b) return;
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Remove it and its cards?"; return; }
    try {
      const js = await api("/api/sources/remove", { name: b.dataset.src });
      toast(`Removed ${js.removed} row${js.removed === 1 ? "" : "s"}`); list(js.sources); window.COLLECTION?.reload();
    } catch (err) { toast(err.message); }
  };
  load();
})();
