"""Sealed boxes, opening one, and graded cards (mtgscanner/sealed.py)."""

import csv
import time
from datetime import datetime, timedelta

import pytest

from app import Scanner, create_app
from mtgscanner import accounts, config, region, sealed
from mtgscanner.collection import COLUMNS
from mtgscanner.library import read_rows
from test_scanner import db  # noqa: F401  (db is a fixture)

SETS = [{"code": "TST", "name": "Test Set", "releaseDate": "2026-01-01", "tcgplayerGroupId": 77, "sealedProduct": [
    {"uuid": "box", "name": "Test Set Play Booster Box", "category": "booster_box", "identifiers": {"tcgplayerProductId": "501"}},
    {"uuid": "case", "name": "Test Set Box Case", "category": "booster_case", "identifiers": {}},
    {"uuid": "odd", "name": "Test Set Oddity", "identifiers": {"tcgplayerProductId": "../x"}},
    {"name": "No id"}]}, {"code": "ONL", "name": "Online", "isOnlineOnly": True, "sealedProduct": [{"uuid": "o", "name": "Test Online Box"}]}]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(sealed, "catalogue", lambda: sealed.products_from(SETS))
    monkeypatch.setattr(sealed, "_prices", lambda group: {"at": 1.8e9, "usd": {"501": 100.0}} if group == 77 else {})
    monkeypatch.setattr(region, "convert", lambda v, _from: round(v * 1.4, 2))
    return tmp_path


@pytest.fixture
def client(db):  # noqa: F811
    return create_app(Scanner(db, None, source=None)).test_client()


def scanned(*cards):
    """cards: (id, when[, source])"""
    new = not config.COLLECTION_CSV.exists()
    with config.COLLECTION_CSV.open("a", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        if new:
            w.writeheader()
        for ident, when, *source in cards:
            w.writerow({"Name": f"Card {ident[-1]}", "Quantity": 1, "Set code": "TST", "Collector number": ident[-1], "Foil": "normal",
                        "Scryfall ID": ident, "Scanned at": when.isoformat(timespec="seconds"), "Source": source[0] if source else ""})


def post(client, path, **js):
    return client.post("/api/sealed/" + path, json=js)


def test_the_list_of_products():
    found = sealed.products_from(SETS)
    assert {p["id"] for p in found} == {"box", "case", "odd"}
    assert next(p for p in found if p["id"] == "odd")["tcg"] == ""          # only a number makes a picture address
    assert [p["id"] for p in sealed.search(found, "test box")] == ["box", "case"]     # cases last
    assert sealed.search(found, "!!") == [] and sealed.search(found, "nothing") == []


def test_a_box_with_paid_and_todays_price(client):
    assert client.get("/sealed").status_code == 200
    assert client.get("/api/sealed/find?q=booster").get_json()["products"][0]["id"] == "box"
    assert client.get("/api/sealed/price/box").get_json()["price"] == 140
    js = post(client, "save", product="box", qty=2, paid="120.50").get_json()
    x = js["sealed"][0]
    assert (x["name"], x["worth"], x["gain"], x["tcg"]) == ("Test Set Play Booster Box", 140, 39, "501")
    assert js["totals"] == {"worth": 280, "items": 2, "paid": 241, "gain": 39}
    js = post(client, "save", id=x["id"], qty=1, paid="").get_json()
    assert (js["sealed"][0]["qty"], js["sealed"][0]["paid"], js["totals"]["gain"]) == (1, None, None)
    js = post(client, "save", name="Old gift box", qty=1, paid=20, worth=50).get_json()
    assert js["sealed"][1]["worth"] == 50 and js["sealed"][1]["typed"]
    for bad in ({"product": "box", "qty": 0}, {"product": "box", "qty": 1, "paid": "abc"}, {"product": "box", "qty": 1, "paid": "nan"},
                {"product": "box", "qty": 1, "paid": -1}, {"qty": 1}, {"id": "gone", "qty": 1}):
        assert post(client, "save", **bad).status_code == 400
    assert len(client.get("/api/sealed").get_json()["sealed"]) == 2
    assert len(post(client, "remove", id=x["id"]).get_json()["sealed"]) == 1


def test_opening_a_box_counts_what_is_scanned(client):
    now = datetime.now()
    scanned(("id2", now - timedelta(hours=1)))                               # scanned before: not a pull
    ident = post(client, "save", product="box", qty=1, paid=12).get_json()["sealed"][0]["id"]
    js = post(client, "open", id=ident).get_json()
    assert js["sealed"] == [] and js["openings"][0]["pulls"]["cards"] == 0
    soon = datetime.now()
    scanned(("id1", soon), ("id2", soon), ("id3", soon), ("id0", soon, "A deck")) # an imported list isn't a pull
    got = client.get("/api/sealed").get_json()["openings"][0]
    assert got["pulls"]["cards"] == 3 and got["pulls"]["unpriced"] == 1
    assert [c["name"] for c in got["pulls"]["top"]] == ["Card 2", "Card 1", "Card 3"]
    assert got["pulls"]["value"] == round(sum(c["price"] or 0 for c in got["pulls"]["top"]), 2) > 0
    assert got["result"] == round(got["pulls"]["value"] - 12, 2)
    done = post(client, "done").get_json()["openings"][0]
    assert done["end"] and done["pulls"] == got["pulls"]
    config.COLLECTION_CSV.unlink()                                            # sold: the opening stays as it was
    assert client.get("/api/sealed").get_json()["openings"][0]["pulls"] == got["pulls"]
    js = post(client, "unopen", id=done["id"]).get_json()
    assert js["openings"] == [] and js["sealed"][0]["qty"] == 1


def test_opening_one_of_two_and_a_forgotten_one_ends(client):
    ident = post(client, "save", product="box", qty=2).get_json()["sealed"][0]["id"]
    js = post(client, "open", id=ident).get_json()
    assert js["sealed"][0]["qty"] == 1 and js["openings"][0]["cost"] == 140   # nothing typed in: today's price
    js = post(client, "open", id=ident).get_json()                            # the next one ends the first
    assert [bool(o["end"]) for o in js["openings"]] == [False, True]
    kept = sealed.load()
    kept["openings"][1]["start"] = (datetime.now() - timedelta(days=8)).isoformat(timespec="seconds")
    sealed.save(kept)
    js = client.get("/api/sealed").get_json()
    assert all(o["end"] for o in js["openings"])
    assert len(post(client, "forget", id=js["openings"][0]["id"]).get_json()["openings"]) == 1


def test_a_graded_card_moves_out_of_the_collection_and_back(client):
    scanned(("id2", datetime.now()), ("id1", datetime.now()))
    assert post(client, "graded/save", card="id2", grade="").status_code == 400
    js = post(client, "graded/save", card="id2", company="PSA", grade="10", cert="123 45<", paid=30, worth=90, take=True).get_json()
    g = js["graded"][0]
    assert (g["name"], g["cert"], g["link"], g["gain"], g["from_collection"]) == ("Card 2", "12345", "https://www.psacard.com/cert/12345", 60, True)
    assert g["raw"] > 0
    assert [r["Name"] for r in read_rows(config.COLLECTION_CSV)] == ["Card 1"]
    assert post(client, "graded/save", card="id2", grade="9", take=True).status_code == 400      # no second copy
    js = post(client, "graded/save", id=g["id"], grade="9.5", company="BGS").get_json()
    assert (js["graded"][0]["grade"], js["graded"][0]["worth"], js["graded"][0]["link"]) == ("9.5", 90, "")
    assert post(client, "graded/remove", id=g["id"], back=True).get_json()["graded"] == []
    assert [r["Name"] for r in read_rows(config.COLLECTION_CSV)] == ["Card 1", "Card 2"]
    assert post(client, "graded/remove", id=g["id"], back=True).status_code == 400
    assert len(read_rows(config.COLLECTION_CSV)) == 2


def test_a_broken_file_or_a_site_that_is_away(client, monkeypatch):
    accounts.user_file("sealed.json").write_text('{"sealed": "x", "graded": [1, {"id": ""}]}')
    assert client.get("/api/sealed").get_json()["sealed"] == []
    monkeypatch.setattr(sealed, "catalogue", lambda: [])
    assert client.get("/api/sealed/find?q=a").status_code == 502


def test_a_kept_file_stays_when_the_site_is_away(monkeypatch):
    monkeypatch.setattr(sealed, "_failed", {})
    calls = []

    def away():
        calls.append(1)
        raise OSError("away")
    assert sealed._fresh("x.json", 10, lambda: {"a": 1})["a"] == 1
    assert sealed._fresh("x.json", 0, away)["a"] == 1
    assert sealed._fresh("x.json", 0, away)["a"] == 1 and len(calls) == 1     # and it isn't asked again at once


def test_what_is_scanned_while_an_all_foil_one_is_open_is_a_foil(db):  # noqa: F811
    scanner = Scanner(db, None, source=None)
    client = create_app(scanner).test_client()
    card = db.find_card("id1")
    assert scanner.finish(card, False) is False
    js = post(client, "save", name="Secret Lair Drop Something Foil", qty=2, worth=50).get_json()["sealed"][0]
    plain = [s for s in post(client, "save", product="box", qty=1).get_json()["sealed"] if s["name"] != js["name"]][0]
    assert js["foil"] is True and plain["foil"] is False
    assert scanner.finish(card, False) is False                               # on the shelf: nothing changes
    assert post(client, "open", id=js["id"]).get_json()["openings"][0]["foil"] is True
    assert scanner.finish(card, False) is True
    assert scanner.finish(card, False, opening=False) is False               # (a card saved earlier isn't changed by it)
    post(client, "done")
    assert scanner.finish(card, False) is False
    post(client, "open", id=plain["id"])                                      # a box of regular cards
    assert scanner.finish(card, False) is False
    post(client, "done")
    ticked = post(client, "save", id=js["id"], foil=False).get_json()["sealed"][0]   # unticked: not all foils after all
    assert ticked["foil"] is False
    post(client, "open", id=js["id"])
    assert scanner.finish(card, False) is False


def test_a_non_foil_product_is_not_all_foils_and_an_old_opening_ends():
    assert sealed.all_foil({"name": "Secret Lair Drop Fallout Rad Foil"}) is True
    assert sealed.all_foil({"name": "Secret Lair Bundle December Superdrop Non Foil"}) is False
    assert sealed.all_foil({"name": "The Lost Caverns of Ixalan Non-Foil Box Topper Pack"}) is False
    assert sealed.all_foil({"name": "A Box", "foil": True}) is True
    start = datetime.now() - sealed.OPEN_FOR + timedelta(seconds=3)
    sealed.save({"sealed": [], "graded": [], "openings": [{"id": "a", "name": "X Foil", "foil": True, "start": start.isoformat(timespec="seconds"), "end": ""}]})
    assert sealed.opening_foil() is True
    time.sleep(3.2)
    assert sealed.opening_foil() is False                                     # a week old: over, with the file untouched
