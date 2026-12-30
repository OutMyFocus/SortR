"""Get a deck (mtgscanner/precons.py): the decks sold in a box, and an Archidekt link."""

import json

import pytest

from mtgscanner import accounts, config, decks, precons, vault
from mtgscanner.decks import read_rows

LIST = {"data": [
    {"code": "TRC", "fileName": "KlingonFury_TRC", "name": "Klingon Fury", "releaseDate": "2026-11-13", "type": "Commander Deck"},
    {"code": "SLD", "fileName": "HiddenPathways_SLD", "name": "Hidden Pathways", "releaseDate": "2021-01-01", "type": "Secret Lair Drop"},
    {"code": "XXX", "fileName": "Online_XXX", "name": "Klingon Online", "releaseDate": "2026-01-01", "type": "MTGO Theme Deck"},
    {"code": "BAD", "fileName": "../../users", "name": "Klingon Path", "releaseDate": "2026-01-01", "type": "Commander Deck"}]}


def card(name, n, count=1, foil=False):
    return {"name": name, "count": count, "isFoil": foil, "setCode": "TRC", "number": str(n), "identifiers": {"scryfallId": f"id-{n}"}}


DECK = {"data": {"name": "Klingon Fury", "code": "TRC", "releaseDate": "2026-11-13", "type": "Commander Deck",
                 "commander": [card("Worf, Defiant Commander", 4, foil=True)],
                 "mainBoard": [card("Sol Ring", 5), card("Plains", 9, 30)], "sideBoard": []}}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    return tmp_path


@pytest.fixture
def web(monkeypatch):
    asked = []

    def fetch(url):
        asked.append(url)
        if url.endswith("DeckList.json"):
            return LIST
        if url.endswith("KlingonFury_TRC.json"):
            return DECK
        raise precons.NoAnswer("answered 404")
    monkeypatch.setattr(precons, "_fetch", fetch)
    return asked


def test_the_list_leaves_out_online_decks_and_odd_names(web):
    assert [d["file"] for d in precons.every()] == ["KlingonFury_TRC", "HiddenPathways_SLD"]
    precons.every()
    assert len(web) == 1                                   # kept for the week


def test_an_old_list_is_used_when_the_site_is_away(monkeypatch):
    precons.folder().mkdir(parents=True, exist_ok=True)
    (precons.folder() / "list.json").write_text(json.dumps({"at": 0, "decks": [{"file": "A_B"}]}))

    def away(url):
        raise precons.NoAnswer("away")
    monkeypatch.setattr(precons, "_fetch", away)
    assert precons.every() == [{"file": "A_B"}]


def test_search(web):
    every = precons.every()
    assert [d["name"] for d in precons.search(every, "")] == ["Klingon Fury"]          # Commander decks to start with
    assert [d["name"] for d in precons.search(every, "lair 2021")] == ["Hidden Pathways"]
    assert precons.search(every, "nothing like it") == []


def test_a_deck_name_never_leaves_its_folder(web):
    for bad in ("../../users", "", "a/b", "x" * 200):
        with pytest.raises(ValueError):
            precons.deck(bad)
    assert web == []


def test_the_text_reads_back_as_the_same_deck(web):
    d = precons.deck("KlingonFury_TRC")
    back = decks.parse(precons.as_text(d["cards"]))
    assert [(c["name"], c["qty"], c["section"]) for c in back] == [
        ("Worf, Defiant Commander", 1, "Commander"), ("Sol Ring", 1, "Main deck"), ("Plains", 30, "Main deck")]


ARCHIDEKT = {"name": "Fun", "categories": [
    {"name": "Commander", "isPremier": True, "includedInDeck": True}, {"name": "Maybeboard", "includedInDeck": False},
    {"name": "Sideboard", "includedInDeck": False}, {"name": "Ramp", "includedInDeck": True}],
    "cards": [{"quantity": q, "categories": [cat], "deletedAt": gone,
               "card": {"collectorNumber": "1", "edition": {"editioncode": "tsp"}, "oracleCard": {"name": n}}}
              for n, q, cat, gone in (("Thelon", 1, "Commander", None), ("Sol Ring", 1, "Ramp", None), ("Forest", 9, "Land", None),
                                      ("Maybe", 1, "Maybeboard", None), ("Side", 1, "Sideboard", None), ("Gone", 1, "Ramp", "2026"))]}


def test_an_archidekt_link():
    asked = []
    out = precons.from_link("https://archidekt.com/decks/123/fun", lambda url: asked.append(url) or ARCHIDEKT)
    assert asked == ["https://archidekt.com/api/decks/123/"] and out["name"] == "Fun"
    assert {(c["name"], c["qty"], c["section"]) for c in decks.parse(out["text"])} == {
        ("Thelon", 1, "Commander"), ("Sol Ring", 1, "Main deck"), ("Forest", 9, "Main deck"), ("Side", 1, "Sideboard")}


def test_other_links_are_never_fetched():
    def never(url):
        raise AssertionError(url)
    for link, says in (("https://www.moxfield.com/decks/abc", "Moxfield"), ("http://10.0.0.1/decks/1", "Archidekt"), ("", "Archidekt")):
        with pytest.raises(ValueError, match=says):
            precons.from_link(link, never)


class _Scanner:
    live = None

    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.matcher = type("M", (), {"catalog": None})()


def test_i_bought_it_adds_every_card_and_saves_the_deck(web, monkeypatch):
    from flask import Flask
    monkeypatch.setattr(vault, "settle", lambda scanner, cards, notes, ask: ([None] * len(cards), {}))
    monkeypatch.setattr(vault, "forget_index", lambda m: None)
    monkeypatch.setattr(vault, "_price_soon", lambda *a: None)
    app = Flask(__name__)
    precons.add_precon_routes(app, _Scanner())
    c = app.test_client()
    assert c.get("/api/precons/KlingonFury_TRC").get_json()["count"] == 32
    out = c.post("/api/precons/add", json={"file": "KlingonFury_TRC", "own": True, "deck": True}).get_json()
    assert out["cards"] == 32 and out["source"] == "Klingon Fury precon"
    rows = {r["Name"]: r for r in read_rows(accounts.collection_csv())}
    assert rows["Worf, Defiant Commander"]["Foil"].lower() == "foil" and rows["Plains"]["Quantity"] == "30"
    assert rows["Sol Ring"]["Scryfall ID"] == "id-5"
    assert [d["name"] for d in decks.load_decks()] == ["Klingon Fury"]
    # A second copy of the same deck is a source of its own.
    again = c.post("/api/precons/add", json={"file": "KlingonFury_TRC", "own": True, "deck": False}).get_json()
    assert again["source"] != out["source"] and len(decks.load_decks()) == 1
    assert c.post("/api/precons/add", json={"file": "Nope_X", "own": True}).status_code == 502
    assert c.post("/api/precons/add", json=[1]).status_code == 400


def test_who_may():
    from mtgscanner import logins
    assert "/api/precons/add" in str(logins.POST_NEEDS) and "/api/decks/link" in str(logins.POST_NEEDS)
