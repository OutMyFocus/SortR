"""The deck builder's Combos panel: Commander Spellbook's answer for a deck, cached."""

import json
import time
from pathlib import Path

import pytest
import requests

from app import Scanner, create_app
from mtgscanner import combos, config
from mtgscanner.live import Live
from test_library import fake_fetch
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    return tmp_path


def combo(cid, cards, makes, pop=10, template=None, steps="Do it.\nRepeat."):
    return {"id": cid, "uses": [{"card": {"name": n}} for n in cards],
            "requires": [{"quantity": 1, "template": {"name": template}}] if template else [],
            "produces": [{"feature": {"name": m}} for m in makes], "description": steps,
            "easyPrerequisites": "", "notablePrerequisites": "Krenko can attack.", "manaNeeded": "{R}",
            "popularity": pop}


RESULTS = {"included": [combo("1-2", ["Krenko, Mob Boss", "Skirk Prospector", "Goblin Warchief"], ["Infinite tokens"], pop=5),
                        combo("1-3", ["Krenko, Mob Boss", "Thornbite Staff"], ["Infinite damage"], pop=50)],
           "almostIncluded": [combo("9-1", ["Krenko, Mob Boss", "Breath of Fury"], ["Infinite combat"], pop=7),
                              combo("9-2", ["Skirk Prospector", "Phyrexian Altar", "Thermopod"], ["Infinite mana"], pop=99),
                              combo("9-3", ["Krenko, Mob Boss", "Mana Echoes"], ["Infinite mana"], pop=70, template="A sacrifice outlet")],
           "almostIncludedByAddingColors": [combo("7-7", ["Krenko, Mob Boss", "Intruder Alarm"], ["Infinite tokens"])]}
def age(path):
    data = json.loads(path.read_text())
    data["at"] = time.time() - combos.TTL - 60
    path.write_text(json.dumps(data))


CMD, DECK = ["Krenko, Mob Boss"], ["Skirk Prospector", "Goblin Warchief", "Thornbite Staff", "Mountain"]


def test_combos_in_the_deck_and_one_card_away():
    out = combos.combos(CMD, DECK, ask=lambda c, m: RESULTS)
    assert out["source"] == "spellbook"
    assert [c["id"] for c in out["included"]] == ["1-3", "1-2"]            # most played first
    first = out["included"][0]
    assert first["cards"] == ["Krenko, Mob Boss", "Thornbite Staff"] and first["missing"] == []
    assert first["makes"] == ["Infinite damage"] and first["mana"] == "{R}" and first["before"] == "Krenko can attack."
    # Two cards short isn't "one card away"; another color isn't offered at all.
    assert [(c["id"], c["missing"]) for c in out["almost"]] == [("9-3", ["Mana Echoes"]), ("9-1", ["Breath of Fury"])]
    assert out["almost"][0]["also"] == ["A sacrifice outlet"]


def test_answers_are_kept_for_a_week_per_deck(data_dir):
    calls = []
    def ask(c, m):
        calls.append((tuple(c), tuple(m)))
        return RESULTS
    combos.combos(CMD, DECK, ask=ask)
    combos.combos(CMD, list(reversed(DECK)), ask=ask)                      # the same deck in another order
    assert len(calls) == 1
    combos.combos(CMD, DECK + ["Goblin Chieftain"], ask=ask)               # another deck
    assert len(calls) == 2
    age(combos.cache_dir() / f"{combos.deck_key(CMD, DECK)}.json")      # a week later it asks again
    combos.combos(CMD, DECK, ask=ask)
    assert len(calls) == 3


def test_saved_copy_when_spellbook_is_down_and_a_reason_without_one(data_dir):
    def down(c, m):
        raise requests.ConnectionError("no network")
    out = combos.combos(CMD, DECK, ask=down)
    assert out["source"] == "none" and out["included"] == [] and "Commander Spellbook" in out["error"]
    assert combos.combos(CMD, DECK, online=False)["source"] == "none"
    combos.combos(CMD, DECK, ask=lambda c, m: RESULTS)
    age(combos.cache_dir() / f"{combos.deck_key(CMD, DECK)}.json")
    out = combos.combos(CMD, DECK, ask=down)
    assert out["source"] == "saved" and len(out["included"]) == 2
    assert combos.combos(CMD, DECK, ask=lambda c, m: "nonsense")["source"] == "saved"   # a broken answer


def test_route(db, monkeypatch):  # noqa: F811
    asked = []
    def ask(c, m):
        asked.append((c, m))
        return RESULTS
    monkeypatch.setattr(combos, "ask_spellbook", ask)
    client = create_app(Scanner(db, None, source=None, live=Live(fetch=fake_fetch({})))).test_client()
    js = client.post("/api/decks/combos", json={"commanders": CMD, "cards": DECK + ["skirk prospector", "", 7]}).get_json()
    assert js["source"] == "spellbook" and len(js["included"]) == 2 and "{id}" in js["site"] and "at" not in js
    assert asked[0][1] == DECK + ["7"]                                     # names once each, as text
    assert client.post("/api/decks/combos", json={"commanders": CMD}).status_code == 400
    assert client.post("/api/decks/combos", data="not json").status_code == 400


def test_anyone_logged_in_may_look_for_combos():
    from mtgscanner import logins
    assert logins.needed("POST", "/api/decks/combos") == ""


def test_decks_page_has_the_combos_panel():
    web = Path(__file__).resolve().parent.parent / "webui"
    text = (web / "decks.html").read_text()
    assert 'id="cmb"' in text and "/static/combos.js" in text
    assert "COMBOS?.render" in (web / "builder.js").read_text()
