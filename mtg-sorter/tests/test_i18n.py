"""SortR in French (webui/i18n.js and fr.js)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "webui"
TAG = '<script src="/static/i18n.js" data-fr="/static/fr.js"></script>'


def words() -> dict:
    text = (WEB / "fr.js").read_text("utf-8")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def test_every_page_can_change_language():
    for page in WEB.glob("*.html"):
        html = page.read_text("utf-8")
        assert TAG in html, page.name
        assert html.index(TAG) < html.index("</head>"), page.name
        if "/static/look.js" in html:
            assert html.index(TAG) < html.index("/static/look.js"), page.name
    for page in ("settings.html", "login.html", "join.html", "table.html"):
        assert "data-lang" in (WEB / page).read_text("utf-8"), page


def test_the_french_asks_for_no_part_the_english_lacks():
    js = words()
    assert len(js) > 2500
    for en, fr in js.items():
        parts, used = en.count("{}"), re.findall(r"\{(\d*)s?\}", fr)
        assert fr.strip() and sum(1 for u in used if not u) <= parts, en
        assert all(1 <= int(u) <= parts for u in used if u), en
        assert "</" not in en + fr, en         # it's text, never markup


RUN = """
const fs = require("fs"), vm = require("vm");
const node = () => ({ closest: () => null, childElementCount: 0 });
let loaded = "";
const ctx = { console, window: null, localStorage: { getItem: () => "fr" }, addEventListener() {}, WeakMap, Map, setTimeout,
  NodeFilter: { SHOW_ELEMENT: 1, SHOW_TEXT: 4 }, MutationObserver: class { observe() {} }, confirm: s => { loaded = s; }, alert() {}, prompt() {},
  document: { currentScript: { dataset: { fr: "/static/fr.js" } }, readyState: "loading", addEventListener() {}, write(s) { ctx.wrote = s; },
    documentElement: { nodeType: 0 } } };
ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync("i18n.js", "utf8"), ctx); vm.runInContext(fs.readFileSync("fr.js", "utf8"), ctx);
ctx.confirm("Delete Goblins?");
console.log(JSON.stringify([ctx.wrote, loaded, ...JSON.parse(process.argv[1]).map(s => ctx.sortrSay(s))]));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_sentences_numbers_and_names():
    asked = {" Home\n": " Accueil\n", "3 cards": "3 cartes", "1 card": "1 carte", "2 copies": "2 exemplaires", "Bin 4": "Bac 4",
             "Player 2: lose 1 life": "Joueur 2\u00a0: perdre 1 point de vie", "12 of 99": "12 sur 99",
             # Names of cards, decks and people are left alone.
             "Sword of the Animist": "Sword of the Animist", "Swords to Plowshares": "Swords to Plowshares", "Own the Day": "Own the Day",
             "Plains": "Plains", "Giada, Font of Hope": "Giada, Font of Hope", "Nora": "Nora", "$4.50": "$4.50"}
    out = subprocess.run(["node", "-e", RUN, json.dumps(list(asked))], cwd=WEB, capture_output=True, text=True, timeout=30, check=True).stdout
    wrote, question, *got = json.loads(out)
    assert "/static/fr.js" in wrote and question == "Supprimer Goblins\u00a0?"
    assert dict(zip(asked, got, strict=True)) == asked
