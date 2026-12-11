// "Cards go into": whose account the machine scans into (mtgscanner/machine_account.py).
// Used by the Machine page (Start sorting) and the Scan page (on the machine's camera).
// scanFor(row, select, {note, toast, changed}) fills the picker and keeps it in step; it stays hidden while
// accounts are off. Only an admin can change it; others see whose account it is.
// With {device: true, headers} it's the picker for a phone's or computer's own scanner instead
// (/api/scanner/account, the Scan page on This device's camera): whose collection hand scans save into.
window.scanFor = function (row, select, opts = {}) {
  const note = opts.note, say = opts.toast || window.toast || (() => {});
  const url = opts.device ? "/api/scanner/account" : "/api/machine/account";
  const headers = () => (opts.headers ? opts.headers() : {});
  let last = null;
  const nameOf = (c) => c.name && c.name !== c.username ? `${c.name} (${c.username})` : c.username;
  const label = (c) => !c.owner ? nameOf(c) : c.name && c.name !== c.username ? `${c.name} (${c.username}, owner)` : `${c.username} (owner)`;
  function show(s) {
    last = s;
    row.hidden = !s || !s.accounts;
    if (row.hidden) return;
    select.innerHTML = "";
    for (const c of s.choices || []) {
      const o = document.createElement("option");
      o.value = c.username; o.textContent = label(c);
      select.appendChild(o);
    }
    select.value = s.user || "";
    select.disabled = !s.can_pick;
    select.title = opts.device
      ? (s.can_pick ? "Whose collection the cards you scan with this device are saved into"
        : "Only an admin can scan cards into someone else's account")
      : s.can_pick ? "Whose collection the cards the machine scans and sorts are saved into"
        : "Only an admin can change whose account the machine scans into";
    if (note) {
      const who = (s.choices || []).find((c) => c.username === s.user);
      note.textContent = who && !who.owner ? `Sort runs and the machine's scanner save into ${nameOf(who)}'s cards.` : "";
    }
  }
  async function load() {
    try {
      // Without the machine permission the server refuses /api/machine/account (403), and the
      // row has nothing to show, so don't ask.
      // A phone's own scanner only exists once its camera starts (app.js loads this again then);
      // asking before that gets the machine's camera and a 409.
      if (opts.ready && !opts.ready()) return;
      const me = window.MTGMe || await fetch("/api/me").then((r) => r.ok ? r.json() : null);
      if (!opts.device && me && me.accounts && me.perms && !me.perms.machine) { row.hidden = true; return; }
      const res = await fetch(url, { headers: headers() });
      if (res.ok) show(await res.json());
    } catch (e) { /* the page carries on without it */ }
  }
  select.addEventListener("change", async () => {
    const want = select.value;
    select.disabled = true;
    let data = null;
    try {
      const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...headers() },
        body: JSON.stringify({ user: want }) });
      data = await res.json();
    } catch (e) { data = { error: "Couldn't save that." }; }
    if (data.error) {
      say(data.error);
      show(last);
      return;
    }
    show(data);
    const who = (data.choices || []).find((c) => c.username === data.user);
    say(opts.device ? `Cards you scan now go into ${who ? nameOf(who) : data.user}'s collection.`
      : `Saved: the machine's cards now go into ${who ? nameOf(who) : data.user}'s collection.`);
    if (opts.changed) opts.changed(data);
  });
  load();
  return { load, get: () => last };
};
