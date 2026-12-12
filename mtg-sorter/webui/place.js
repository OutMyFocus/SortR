// Settings, "Where you are": the account's country and city (mtgscanner/region.py). They set
// the money prices are shown in, where prices come from, and which traders come first.
(() => {
  "use strict";
  const { $, esc, api, toast } = window.MTG;
  if (!$("placePanel")) return;
  let saved = null;

  function line(p) {
    return `Now: ${esc(p.label)} · prices in ${esc(p.currency)} · ${esc(p.source)}` +
      (p.chosen ? "" : " (not picked yet: Montreal is the default)");
  }

  async function load() {
    try {
      const js = await api("/api/place");
      const pick = $("plCountry");
      pick.innerHTML = js.countries.map(c => `<option value="${esc(c.code)}">${esc(c.name)}${c.code === "XX" ? "" : ` (${esc(c.currency)})`}</option>`).join("");
      saved = js.place;
      pick.value = saved.country; $("plCity").value = saved.city || "";
      $("plMsg").innerHTML = line(saved);
    } catch (e) { $("plMsg").textContent = "Couldn't load where you are: " + e.message; }
  }

  $("plSave").onclick = async () => {
    try {
      const js = await api("/api/place", { country: $("plCountry").value, city: $("plCity").value.trim() });
      const moneyChanged = !saved || saved.currency !== js.place.currency || saved.market !== js.place.market;
      saved = js.place;
      $("plMsg").innerHTML = line(saved);
      toast("Saved");
      if (moneyChanged) setTimeout(() => location.reload(), 600);   // every price on the page changes money
    } catch (e) { toast(e.message); }
  };

  load();
})();
