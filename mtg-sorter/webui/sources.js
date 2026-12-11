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

  // Look at what was picked or pasted before anything is added: how many cards, from which app.
  async function check(text, name) {
    csv = ""; $("mbImport").disabled = true;
    if (!text.trim()) return;
    try {
      const p = await api("/api/sources/manabox", { csv: text, preview: true });
      csv = text;
      $("mbPreview").innerHTML = `Looks like <b>${esc(p.app)}</b>: ${p.cards} cards in ${p.rows} rows, ready to import.` + (p.repeats.length ? ` <span class="warn">Check these quantities first, they may be scanner repeats: ${esc(p.repeats.join(", "))}.</span>` : "");
      if (!$("mbName").value) $("mbName").value = name;
      $("mbImport").disabled = false;
    } catch (e) { $("mbPreview").textContent = e.message; }
  }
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
    $("mbImport").disabled = true; $("mbPreview").textContent = "Importing, and looking each card up on Scryfall…";
    try {
      const js = await api("/api/sources/manabox", { csv, name: $("mbName").value });
      toast(`Imported ${js.cards} cards as "${js.source}"`); list(js.sources);
      $("mbFile").value = ""; $("mbPaste").value = ""; $("mbName").value = ""; csv = "";
      $("mbPreview").textContent = "Done. Each import is its own source, so a bad one can be removed in one step.";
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
