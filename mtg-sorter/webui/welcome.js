// The first-time guide. A new install can't recognize a single card until every card's
// picture has been downloaded once, and nothing on Home or the Scanner used to say so.
// While the card database is empty this puts one card at the top of those two pages:
// what to do, the button that does it, and how far along it is. Admins only (it asks
// /api/system/cards, which answers nobody else), and gone once the cards are there.
(() => {
  const main = document.querySelector("main");
  if (!main || document.documentElement.classList.contains("lacks-admin")) return;   // only admins can start the download
  let box = null, timer = null, began = false;   // began: the download was seen running from this page

  const get = async (method) => {
    try {
      const r = await fetch("/api/system/cards", method === "POST" ? { method, headers: { "Content-Type": "application/json" }, body: "{}" } : {});
      return r.ok ? await r.json() : null;
    } catch (e) { return null; }
  };

  function build() {
    box = document.createElement("section");
    box.className = "panel welcome";
    box.setAttribute("aria-live", "polite");
    box.innerHTML = `
      <div class="welcome-text">
        <p class="label">First-time setup</p>
        <h2>One download before the first scan</h2>
        <p class="sub">SortR recognizes a card by comparing it with a picture of every Magic card ever printed.
          It downloads them once. That takes 30 to 60 minutes, and you can leave this page while it runs.</p>
        <div class="welcome-acts">
          <button class="btn primary" type="button" id="welcomeGo">Download every card</button>
          <span class="sub" id="welcomeSay"></span>
        </div>
        <p class="sub welcome-alt">Moving from another SortR? <a href="/maintenance">Restore its backup</a> instead: it brings the cards along.</p>
      </div>
      <ol class="steps">
        <li><b>Download</b><span>Every card's picture, once. New sets are added with the same button on <em>Maintenance</em>.</span></li>
        <li><b>Pick a camera</b><span>On the <em>Scanner</em>: a webcam, the sorter's camera, or the phone in your hand.</span></li>
        <li><b>Scan</b><span>Lay a card under it and press <em>Save card</em>. Its price and its bin show up at once.</span></li>
      </ol>`;
    main.prepend(box);
    box.querySelector("#welcomeGo").addEventListener("click", async () => {
      began = true;
      say("Starting…");
      const js = await get("POST");
      if (!js) say("That didn't start. Try it from the Maintenance page.");
      check();
    });
  }
  const say = (text) => { box.querySelector("#welcomeSay").textContent = text; };

  function show(js) {
    const empty = js.cards === 0, going = js.running && js.cards < js.full;
    if (!box && !(empty || going)) return false;            // the cards are there: nothing to guide
    if (!box) {
      build();
      if (js.damaged) {      // not a new install: the old database couldn't be read and was set aside
        box.querySelector(".label").textContent = "Card database";
        box.querySelector("h2").textContent = "The card database has to be downloaded again";
        box.querySelector(".welcome-text > .sub").textContent = "The old one was damaged, so SortR set it aside and started with an empty one. " +
          "Your collection is not affected. Download every card again (30 to 60 minutes, and you can leave this page), or restore a backup.";
        box.querySelector(".welcome-alt").innerHTML = 'Have a backup "with the card database"? <a href="/maintenance">Restore it on Maintenance</a>: that is quicker, and it keeps what the scanner learned.';
        box.querySelector(".steps").hidden = true;
        box.classList.add("solo");
      }
    }
    const go = box.querySelector("#welcomeGo");
    box.classList.toggle("going", !!js.running);
    if (js.running) {
      began = true;
      go.disabled = true;
      go.textContent = "Downloading…";
      say(js.message || "Starting…");
    } else if (js.error) {
      go.disabled = false;
      go.textContent = "Carry on downloading";
      say(js.error);
    } else if (began && js.cards >= js.full) {
      box.classList.add("done");
      go.hidden = true;
      box.querySelector(".welcome-alt").hidden = true;
      box.querySelector("h2").textContent = "Ready to scan";
      box.querySelector(".welcome-text > .sub").textContent = "Every card can be recognized now. Pick a camera on the Scanner and lay a card under it.";
      say(`${js.cards.toLocaleString()} cards downloaded.`);
      if (!box.querySelector("#welcomeScan")) {
        const a = document.createElement("a");
        a.id = "welcomeScan"; a.className = "btn primary"; a.href = "/scan"; a.textContent = "Open the scanner";
        box.querySelector(".welcome-acts").prepend(a);
      }
      return false;                                         // finished: no more asking
    } else {                                                // not started, or stopped part of the way
      go.disabled = false;
      go.textContent = js.cards ? "Carry on downloading" : "Download every card";
      say(js.cards ? `${js.cards.toLocaleString()} cards so far.` : "");
    }
    return true;
  }

  async function check() {
    clearTimeout(timer);
    const js = await get();
    if (!js || typeof js.cards !== "number") return;         // not an admin, or an older server
    if (show(js)) timer = setTimeout(check, js.running ? 2000 : 20000);
  }
  check();
  document.addEventListener("visibilitychange", () => { if (!document.hidden && box && !box.classList.contains("done")) check(); });
})();
