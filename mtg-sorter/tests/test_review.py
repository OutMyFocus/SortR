"""Check scans: cards the scanner saved without being sure."""

import csv
from types import SimpleNamespace

import pytest

from app import Scanner, create_app
from mtgscanner import config, review, sort_rules
from mtgscanner.collection import COLUMNS
from mtgscanner.library import read_rows
from mtgscanner.tracking import Track
from test_scanner import db  # noqa: F401  (db is a fixture)

import numpy as np


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "USD_TO_CAD", 1.5)
    sort_rules._cache["rules"] = None
    yield
    sort_rules._cache["rules"] = None


@pytest.fixture
def scanner(db):  # noqa: F811
    return Scanner(db, None, source=None)


@pytest.fixture
def client(scanner):
    return create_app(scanner).test_client()


def track(card, **more):
    t = Track(1, 1, np.zeros((4, 2), np.float32))
    t.card, t.status, t.confidence = card, "locked", "sure"
    for k, v in more.items():
        setattr(t, k, v)
    return t


def test_doubt_is_noted_only_when_the_scanner_was_not_sure(db):  # noqa: F811
    card, other = db.get_card("id1"), db.get_card("id2")
    assert review.doubt(None, card) == ""                                   # added by hand
    assert review.doubt(track(card), card) == ""                            # a sure match
    assert review.doubt(track(card, lookalikes=("id1", "id2"), printing_lead=0.3), card) == ""   # told apart clearly
    assert review.doubt(track(card, lookalikes=("id1", "id2"), printing_lead=0.01), card) == "printing id2"
    assert review.doubt(track(card, lookalikes=("id1", "id2")), card) == "printing id2"          # only the fingerprint chose
    assert review.doubt(track(card, confidence="likely", candidates=[(other, 40)]), card) == "look id2"
    assert review.doubt(track(card, lookalikes=("id1", "id2"), fix=("id2", card)), card) == ""   # you said so
    assert review.doubt(track(other, lookalikes=("id1", "id2")), card) == ""                     # you picked another card
    assert review.parse("printing a b") == ("printing", ["a", "b"]) and review.parse("") == ("", [])
    assert review.parse("nonsense a") == ("", [])


def test_a_doubtful_scan_is_saved_with_its_doubt_and_fixed_with_one_tap(client, scanner, db):  # noqa: F811
    card = db.get_card("id1")
    with scanner.lock:
        scanner._save(card, False, track(card, lookalikes=("id1", "id2")), auto=True)
        scanner._save(card, False, track(card), auto=True)                  # a sure one
    rows = read_rows(config.COLLECTION_CSV)
    assert [r["Check"] for r in rows] == ["printing id2", ""]
    assert client.get("/api/review/count").get_json() == {"count": 1}
    js = client.get("/api/review").get_json()
    c = js["cards"][0]
    assert js["count"] == 1 and c["name"] == "Card 1" and c["why"] == "printing" and c["row"] == 0
    assert [(o["id"], o["set"], o["number"]) for o in c["others"]] == [("id2", "TST", "2")]
    assert c["others"][0]["price"] == pytest.approx(37.5)                   # $25.00 at 1.5

    r = client.post("/api/review/fix", json={"row": c["row"], "id": c["id"], "at": c["at"], "card": "id2"})
    assert r.status_code == 200 and r.get_json()["count"] == 0
    rows = read_rows(config.COLLECTION_CSV)
    assert [(r["Name"], r["Scryfall ID"], r["Collector number"], r["Check"]) for r in rows] == [
        ("Card 2", "id2", "2", ""), ("Card 1", "id1", "1", "")]
    assert rows[0]["Price CAD"] == "37.50"                                  # priced again as what it is
    assert client.post("/api/review/fix", json={"row": 0, "id": "id1", "at": c["at"], "card": "id2"}).status_code == 404


def write(rows):
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for name, card_id, at, check in rows:
            w.writerow({"Name": name, "Quantity": 1, "Set code": "TST", "Collector number": card_id[-1], "Foil": "normal",
                        "Scryfall ID": card_id, "Bin": "Bulk", "Scanned at": at, "Check": check})


def test_keeping_removing_and_keeping_all(client):
    write([("Card 1", "id1", "2026-12-01T10:00:00", "look id2"), ("Card 2", "id2", "2026-12-01T10:00:05", "printing id3"),
           ("Card 3", "id3", "2026-12-01T10:00:09", "look"), ("Card 0", "id0", "2026-12-01T10:00:12", "")])
    cards = client.get("/api/review").get_json()["cards"]
    assert [c["name"] for c in cards] == ["Card 3", "Card 2", "Card 1"]     # newest first
    c1 = next(c for c in cards if c["name"] == "Card 1")
    # the row moved since the page was loaded: found again by its card and time
    r = client.post("/api/review/ok", json={"row": 3, "id": "id1", "at": c1["at"]})
    assert r.get_json()["count"] == 2 and r.get_json()["done"] == 1
    c2 = next(c for c in cards if c["name"] == "Card 2")
    assert client.post("/api/review/remove", json={"row": c2["row"], "id": "id2", "at": c2["at"]}).get_json()["count"] == 1
    assert [r["Name"] for r in read_rows(config.COLLECTION_CSV)] == ["Card 1", "Card 3", "Card 0"]
    assert client.post("/api/review/ok", json={"all": True}).get_json() == {"cards": [], "count": 0, "done": 1}
    assert client.post("/api/review/ok", json={"all": True}).status_code == 404
    assert all(not r["Check"] for r in read_rows(config.COLLECTION_CSV))


def test_copies_added_by_hand_carry_no_doubt(client):
    write([("Card 1", "id1", "2026-12-01T10:00:00", "look id2")])
    client.post("/api/collection/edit", json={"key": "id1#normal", "qty": 3})
    assert [r["Check"] for r in read_rows(config.COLLECTION_CSV)] == ["look id2", ""]


def test_review_page_is_served(client):
    html = client.get("/review").get_data(as_text=True)
    assert "Cards to check" in html and 'src="/static/review.js' in html
