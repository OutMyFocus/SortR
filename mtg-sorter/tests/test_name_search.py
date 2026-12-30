"""Finding cards by name the way people type them: on the server (name_search.py, for the
pickers) and in the browser (webui/find.js, for the search at the top, Card lookup and Collection)."""

import gzip
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mtgscanner import carddb, config
from mtgscanner.name_search import Names, edits, key
from test_scanner import db  # noqa: F401  (db is a fixture)
from test_vault import data_dir, make, oracle  # noqa: F401  (data_dir is a fixture)

WEB = Path(__file__).resolve().parents[1] / "webui"
# The most played first
CARDS = ["Sol Ring", "Lightning Bolt", "Urza's Saga", "Bolt Bend", "The One Ring", "Krenko, Mob Boss", "Swords to Plowshares",
         "Emeritus of Conflict // Lightning Bolt", "Lim-Dûl's Vault", "Æther Vial", "Fire // Ice", "Jace, the Mind Sculptor", "Boltwave"]
TYPED = {
    "sol ring": "Sol Ring", "ring sol": "Sol Ring", "SOL RING": "Sol Ring", "sol rign": "Sol Ring",
    "urzas saga": "Urza's Saga", "urza’s saga": "Urza's Saga", "lim dul": "Lim-Dûl's Vault", "aether vial": "Æther Vial",
    "lightning bolt": "Lightning Bolt", "lightningbolt": "Lightning Bolt", "lightnig bolt": "Lightning Bolt",
    "swrods to plow": "Swords to Plowshares", "teh one ring": "The One Ring", "kernko": "Krenko, Mob Boss",
    "sol rng": "Sol Ring", "jace mind": "Jace, the Mind Sculptor", "fire ice": "Fire // Ice", "mob boss krenko": "Krenko, Mob Boss",
}
NOTHING = ("zxqzxq", "", "  ", "'", "sol ring zzz")


def test_the_letters_that_differ():
    assert key("Lim-Dûl's  Vault") == "lim duls vault" and key("Fire // Ice") == "fire ice" and key("Æther") == "aether" and key("_____ Goblin") == "blank goblin"
    assert edits("bolt", "bolt", 1) == 0 and edits("botl", "bolt", 1) == 1 and edits("blt", "bolt", 1) == 1
    assert edits("krenko", "goblin", 2) > 2 and edits("a", "abcd", 2) > 2


def test_the_server_finds_names_as_typed():
    names = Names(CARDS)
    for typed, card in TYPED.items():
        assert (names.find(typed) or names.close(typed))[0] == card, typed
    for typed in NOTHING:
        assert not (names.find(typed) or names.close(typed)), typed


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_browser_finds_names_as_typed():
    run = """
global.window = {}; require(process.argv[1]); const F = window.SortRFind, [cards, asked] = JSON.parse(process.argv[2]), ix = F.index(cards);
console.log(JSON.stringify({ found: asked.map(q => F.search(ix, q).map(h => [h.it, !!h.close])),
  numbers: ["FRA 419", "#419", "s:fra", "fra#419", "cn:12a s:fdn", "sol ring", "t:elf"].map(F.number),
  filters: ["t:elf", "goblin mv<=2", "-t:land", "sol ring", "Circle of Protection: Red"].map(F.isFilter),
  has: [["sol ring cmm commander masters 410", "cmm ring"], ["sol ring", "ring x"], ["sol ring", ""]].map(([k, q]) => F.has(k, q)) }));
"""
    asked = [*TYPED, *NOTHING, "bolt"]
    out = json.loads(subprocess.run(["node", "-e", run, str(WEB / "find.js"), json.dumps([CARDS, asked])],
                                    capture_output=True, text=True, check=True).stdout)
    found = dict(zip(asked, out["found"]))
    for typed, card in TYPED.items():
        assert found[typed][0][0] == card, typed
    assert all(found[typed] == [] for typed in NOTHING)
    assert found["lightnig bolt"][0][1] is True and found["ring sol"] == [["Sol Ring", False]]
    assert [n for n, _ in found["bolt"]][:2] == ["Lightning Bolt", "Bolt Bend"]          # the one people play first
    assert out["numbers"] == [{"set": "FRA", "cn": "419"}, {"set": "", "cn": "419"}, {"set": "fra", "cn": ""},
                              {"set": "fra", "cn": "419"}, {"set": "fdn", "cn": "12a"}, None, None]
    assert out["filters"] == [True, True, True, False, False]
    assert out["has"] == [True, False, True]


def test_the_picker_takes_a_set_a_number_and_new_cards(db):  # noqa: F811
    add = "INSERT INTO cards SELECT ?, ?, ?, 'A set', ?, 'rare', '', 1, NULL, fingerprint FROM cards WHERE id = 'id0'"
    for row in (("a", "Sol Ring", "aaa", "10"), ("b", "Sol Ring", "bbb", "20"), ("c", "Urza's Saga", "aaa", "30")):
        db.conn.execute(add, row)
    ids = lambda q: [c.id for c in db.search(q)]                        # noqa: E731
    assert ids("sol ring") == ["a", "b"] and ids("ring sol bbb") == ["b"] and ids("sol rign") == ["a", "b"]
    assert ids("BBB 20") == ["b"] and ids("aaa #30") == ["c"] and ids("urzas") == ["c"] and ids("aaa 99") == []
    # A card picked by hand that's newer than the database is found too, as soon as it's kept.
    db.conn.execute("INSERT INTO extra_cards VALUES ('new', 'Brand New Elf', 'zzz', 'New set', '1', 'rare', '', NULL, NULL)")
    assert ids("brand elf") == ["new"] and len(db.search("card", 2)) == 2


def test_the_names_the_top_search_looks_through(db, tmp_path):  # noqa: F811
    _, client = make(db)
    assert client.get("/api/cards/names").get_json() == {"cards": [], "sets": [["TST", "Test Set"]]}     # not downloaded yet
    src = tmp_path / "oracle.jsonl.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        for i in range(1100):
            f.write(json.dumps(oracle(f"Card {i:04}", edhrec_rank=2000 - i, id=f"{i:08x}-pic")) + "\n")
        f.write(json.dumps(oracle("Joke", legalities={}, games=["paper"], edhrec_rank=1)) + "\n")
    carddb.build(src, config.DATA_DIR / "carddb.json")
    cards = client.get("/api/cards/names").get_json()["cards"]
    assert cards[0] == ["Card 1099", "Creature — Elf"] and cards[-1][0] == "Joke" and len(cards) == 1101
    # and each one's picture, straight from the picture server (by name for a card without one)
    seen = client.get("/api/cards/picture?name=card 1099&size=thumb")
    assert seen.status_code == 302 and seen.location == "https://cards.scryfall.io/thumb/front/0/0/0000044b-pic.webp"
    assert "/named?exact=Joke&format=image&version=grid" in client.get("/api/cards/picture?name=Joke&size=huge").location


def test_every_page_with_the_search_has_what_finds_the_cards():
    for page in WEB.glob("*.html"):
        html = page.read_text("utf-8")
        if '"/static/shell.js"' in html:
            assert 0 < html.find('"/static/find.js"') < html.index('"/static/shell.js"'), page.name
    assert "/api/cards/names" in re.search(r"const DATA = \[(.*?)\];", (WEB / "sw.js").read_text("utf-8"), re.S).group(1)   # without a signal too
