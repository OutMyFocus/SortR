"""The Rules page (mtgscanner/rulebook.py), the cards that aren't for Commander, and the copy
kept on the device for when there's no signal (webui/sw.js)."""

import json
import time
from pathlib import Path

import pytest
from flask import Flask

from mtgscanner import carddb, config, rulebook

WEB = Path(__file__).resolve().parents[1] / "webui"

RULES = "\ufeffMagic Rules\r\n\r\nThese rules are effective as of November 6, 2026.\r\n\r\nContents\r\n\r\n1. Game Concepts\r\n100. General\r\nGlossary\r\nCredits\r\n\r\n" \
    + "1. Game Concepts\r\n\r\n100. General\r\n\r\n100.1. These rules apply.\r\n\r\n100.1a Two players. See rule 702.19.\r\nExample: Nora and Sam.\r\nExample: Two more.\r\n\r\n" \
    + "".join(f"101.{i}. Rule {i}.\r\n\r\n" for i in range(1, 1001)) \
    + "7. Additional Rules\r\n\r\n701. Keyword Actions\r\n\r\n701.1. Most actions are words.\r\n\r\n701.26. Tap and Untap\r\n\r\n702. Keyword Abilities\r\n\r\n" \
    + "702.19. Trample\r\n\r\n702.19a Trample changes damage.\r\n\r\n702.99. Newword\r\n\r\n" \
    + "Glossary\r\n\r\nAbility\r\n1. Text on an object.\r\n2. Something on the stack.\r\n\r\nTrample\r\nA keyword ability.\r\n\r\nCredits\r\n\r\nPeople"
CARDS = [{"n": "A", "o": "Flying, trample (It can deal extra damage.)"}, {"n": "B", "o": "Trample (It can deal extra damage.)"},
         {"n": "C", "o": "Trample (Something else.)"}, {"n": "D", "o": "Newword {2} (Pay {2}: Win.)\nTrampled things (no)"}]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(rulebook, "_failed_at", 0.0)
    rulebook._busy.clear()
    return tmp_path


def test_the_book_is_read_whole():
    js = rulebook.parse(RULES)
    assert js["date"] == "November 6, 2026"
    assert js["sections"] == [["1", "Game Concepts"], ["100", "General"], ["7", "Additional Rules"], ["701", "Keyword Actions"], ["702", "Keyword Abilities"]]
    assert js["rules"][1] == ["100.1a", "Two players. See rule 702.19.", ["Nora and Sam.", "Two more."]]
    assert js["glossary"] == [["Ability", "1. Text on an object.\n2. Something on the stack."], ["Trample", "A keyword ability."]]
    with pytest.raises(ValueError):
        rulebook.parse("<html>Not found</html>")


def test_keywords_come_from_what_the_cards_say():
    words = {k["name"]: k for k in rulebook.keywords(rulebook.parse(RULES)["rules"], CARDS)}
    assert list(words) == ["Newword", "Tap", "Trample", "Untap"]
    assert words["Trample"] == {"name": "Trample", "rule": "702.19", "plain": "It can deal extra damage.", "lit": True}
    assert words["Newword"]["plain"] == "Pay {2}: Win."
    assert words["Tap"]["plain"] and not words["Tap"]["lit"]        # an everyday word: listed, not lit up on cards


class Answer:
    status_code = 200

    def __init__(self, text):
        self.text, self.content = text, text.encode()

    def raise_for_status(self):
        pass


def test_the_newest_book_is_found_and_kept(data_dir):
    asked = []

    def get(url, **_):
        asked.append(url)
        return Answer('<a href="https://media.wizards.com/2026/downloads/MagicCompRules 20261106.txt">TXT</a>' if url == rulebook.PAGE else RULES)
    (data_dir / "carddb.json").write_text(json.dumps({"cards": CARDS}))
    js = rulebook.refresh(get)
    assert asked[1] == "https://media.wizards.com/2026/downloads/MagicCompRules%2020261106.txt"
    assert rulebook.load()["rules"] == js["rules"] and not rulebook.stale(rulebook.load())
    assert rulebook.stale({**js, "at": time.time() - 8 * 86400}) and rulebook.stale(None)

    app = Flask(__name__)
    rulebook.add_rule_routes(app, WEB)
    c = app.test_client()
    r = c.get("/api/rules", headers={"Accept-Encoding": "gzip"})
    assert r.headers["Content-Encoding"] == "gzip" and "no-cache" in r.headers["Cache-Control"]
    assert c.get("/api/rules", headers={"If-None-Match": r.headers["ETag"]}).status_code == 304
    assert len(c.get("/api/rules").get_json()["rules"]) == len(js["rules"])
    assert c.get("/api/keywords").get_json()["keywords"] == [["Newword", "702.99", "Pay {2}: Win."], ["Trample", "702.19", "It can deal extra damage."]]
    assert c.get("/rules").status_code == 200


def test_no_book_yet_says_so_and_keeps_an_old_one(data_dir, monkeypatch):
    monkeypatch.setattr(rulebook, "refresh", lambda: (_ for _ in ()).throw(OSError("away")))
    app = Flask(__name__)
    rulebook.add_rule_routes(app, WEB)
    r = app.test_client().get("/api/rules")
    assert r.status_code == 503 and r.get_json()["error"]
    assert app.test_client().get("/api/keywords").get_json() == {"keywords": []}
    (data_dir / "rules.json").write_text(json.dumps({"v": 1, "at": 1, "date": "", "sections": [], "rules": [["1", "x", []]], "glossary": [], "keywords": []}))
    assert app.test_client().get("/api/rules").status_code == 200


def scry(name, **more):
    return {"name": name, "type_line": "Creature", "oracle_text": "", "layout": "normal", "games": ["paper"], "set_type": "expansion",
            "released_at": "2020-01-01", "legalities": {"commander": "not_legal"}, **more}


def test_cards_that_are_not_for_commander_are_kept_apart(tmp_path):
    src, dst = tmp_path / "in.json", tmp_path / "carddb.json"
    cards = [scry(f"Card {i}", legalities={"commander": "legal"}) for i in range(1000)]
    cards += [scry("Joke", set_type="funny"), scry("Joke", oracle_text="another text"), scry("A Plane", layout="planar"), scry("Next Year", released_at="2099-01-01"),
              scry("Online Only", games=["arena"]), scry("A Token", layout="token", set_type="token"), scry("Art", layout="art_series")]
    src.write_text("[\n" + ",\n".join(json.dumps(c) for c in cards) + "\n]")
    assert carddb.build(src, dst) == 1000
    js = json.loads(dst.read_text())
    assert [c["n"] for c in js["others"]] == ["A Plane", "Joke", "Next Year"] and all(c["x"] for c in js["others"])
    assert js["others"][2]["new"] == "2099-01-01" and not any("x" in c for c in js["cards"])


def test_an_older_card_list_is_made_again(data_dir):
    (data_dir / "carddb.json").write_text('{"v":1,"n":5,"built":"2026-12-30T00:00:00","cards":[]}')
    assert carddb.info()["v"] == 1 < carddb.VERSION


def test_what_is_kept_for_no_signal():
    sw = (WEB / "sw.js").read_text()
    shell, vault = (WEB / "shell.js").read_text(), (WEB / "vault.js").read_text()
    for page in ("/collection", "/decks", "/play", "/cards", "/rules"):
        assert f'"{page}"' in sw and f'href: "{page}"' in shell
    # Never kept: a member's account the owner is looking at. Thrown away: at logout.
    assert 'has("X-Manage-Account")) return' in sw
    assert 'path === "/api/logout" || path === "/api/login"' in sw and "forget()" in sw
    assert 'register("/sw.js"' in shell and "S.others" in vault
