"""The Places page: which box, binder or deck each card is in."""

import csv

import pytest

from app import Scanner, create_app
from mtgscanner import config, places, sort_rules
from mtgscanner.collection import COLUMNS, set_bin
from mtgscanner.library import read_rows
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    sort_rules._cache["rules"] = None
    yield
    sort_rules._cache["rules"] = None


@pytest.fixture
def client(db):  # noqa: F811
    return create_app(Scanner(db, None, source=None)).test_client()


def write_csv(rows):
    """rows: (name, id, bin, scanned at[, location])."""
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for name, card_id, bin_label, when, *rest in rows:
            w.writerow({"Name": name, "Quantity": 1, "Set code": "TST", "Collector number": card_id[-1],
                        "Foil": "normal", "Scryfall ID": card_id, "Bin": bin_label, "Scanned at": when,
                        "Location": rest[0] if rest else ""})


def where():
    return [(r["Name"], r["Location"]) for r in read_rows(config.COLLECTION_CSV)]


OLD, NEW = "2026-11-01T10:00:00", "2026-12-09T18:00:00"


def test_emptying_a_bin_into_a_box_places_its_cards(client):
    write_csv([("Card 1", "id1", "Bin 1", OLD), ("Card 2", "id2", "Bin 2", NEW), ("Card 3", "id3", "Bin 2", NEW),
               ("Card 0", "id0", "Bin 2", OLD, "Binder")])
    js = client.get("/api/places").get_json()
    assert js["unplaced"] == 3 and js["cards"] == 4
    assert [(w["bin"], w["cards"], w["last"]) for w in js["waiting"]] == [("Bin 2", 2, 2), ("Bin 1", 1, 0)]
    assert [(p["name"], p["cards"]) for p in js["places"]] == [("Binder", 1)]   # typed elsewhere, still listed

    js = client.post("/api/places/put", json={"bin": "Bin 2", "place": "Box B"}).get_json()
    assert js["moved"] == 2 and js["unplaced"] == 1
    assert where() == [("Card 1", ""), ("Card 2", "Box B"), ("Card 3", "Box B"), ("Card 0", "Binder")]
    assert {"name": "Box B", "kind": "box", "cards": 2} in js["places"]
    assert [w["bin"] for w in js["waiting"]] == ["Bin 1"]


def test_only_the_last_session_can_be_put_away(client):
    write_csv([("Card 1", "id1", "Bin 1", OLD), ("Card 2", "id2", "Bin 1", NEW)])
    js = client.post("/api/places/put", json={"bin": "Bin 1", "place": "Box A", "only": "last"}).get_json()
    assert js["moved"] == 1 and where() == [("Card 1", ""), ("Card 2", "Box A")]
    assert client.post("/api/places/put", json={"bin": "", "place": "Box A"}).status_code == 400
    assert client.post("/api/places/put", json={"bin": "Bin 1", "place": " , "}).status_code == 400


def test_where_is_this_card(client):
    write_csv([("Card 1", "id1", "Bin 1", OLD, "Box A"), ("Card 1", "id1", "Bin 1", OLD, "Box A"),
               ("Card 1", "id1", "Bin 3", NEW), ("Card 2", "id2", "Bin 1", NEW, "Deck box")])
    found = client.get("/api/places/find?q=card 1").get_json()["cards"]
    assert len(found) == 1 and found[0]["qty"] == 3
    assert found[0]["where"] == [{"place": "Box A", "qty": 2, "bin": ""}, {"place": "", "qty": 1, "bin": "Bin 3"}]
    assert client.get("/api/places/find?q=").get_json()["cards"] == []
    # the Collection page shows it too
    card = next(c for c in client.get("/api/collection").get_json()["cards"] if c["id"] == "id1")
    assert card["places"] == [{"place": "Box A", "qty": 2}] and card["place"] == "Box A" and card["loose"] == 1


def test_add_rename_and_delete_a_place(client):
    write_csv([("Card 1", "id1", "Bin 1", OLD, "Box A")])
    assert client.post("/api/places/add", json={"name": "Box A", "kind": "box"}).status_code == 200
    assert client.post("/api/places/add", json={"name": "Trade binder", "kind": "binder"}).status_code == 200
    assert client.post("/api/places/add", json={"name": "  "}).status_code == 400
    js = client.post("/api/places/rename", json={"name": "box a", "to": "Shelf, top"}).get_json()
    assert js["moved"] == 1 and where() == [("Card 1", "Shelf top")]
    assert client.post("/api/places/rename", json={"name": "Shelf top", "to": "Trade binder"}).status_code == 400
    assert client.post("/api/places/rename", json={"name": "Nowhere", "to": "X"}).status_code == 404
    js = client.post("/api/places/delete", json={"name": "Shelf top"}).get_json()
    assert js["moved"] == 1 and where() == [("Card 1", "")]
    assert [p["name"] for p in js["places"]] == ["Trade binder"]


def test_collection_page_sets_a_place_for_picked_cards(client):
    write_csv([("Card 1", "id1", "Bin 1", OLD), ("Card 2", "id2", "Bin 1", OLD)])
    js = client.post("/api/collection/details", json={"keys": ["id1#normal"], "location": "Cube box"}).get_json()
    assert js["places"] == ["Cube box"] and where() == [("Card 1", "Cube box"), ("Card 2", "")]
    client.post("/api/collection/details", json={"keys": ["id1#normal"], "location": ""})
    assert where() == [("Card 1", ""), ("Card 2", "")]


def test_an_older_file_gains_the_location_column(client):
    old = COLUMNS[:-1]
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, old)
        w.writeheader()
        w.writerow({"Name": "Card 1", "Quantity": 1, "Scryfall ID": "id1", "Bin": "Bin 1", "Scanned at": OLD})
    client.post("/api/places/put", json={"bin": "Bin 1", "place": "Box A"})
    with config.COLLECTION_CSV.open() as f:
        assert next(csv.reader(f)) == COLUMNS
    assert where() == [("Card 1", "Box A")]


def test_set_bin_changes_one_saved_card():
    write_csv([("Card 1", "id1", "Bin 1", OLD), ("Card 1", "id1", "Bin 1", NEW)])
    assert set_bin(config.COLLECTION_CSV, "id1", NEW, "Bin 3")
    assert [r["Bin"] for r in read_rows(config.COLLECTION_CSV)] == ["Bin 1", "Bin 3"]
    assert not set_bin(config.COLLECTION_CSV, "id9", NEW, "Bin 3")


def test_places_page_is_served(client):
    html = client.get("/places").get_data(as_text=True)
    assert "Where is this card?" in html and 'src="/static/places.js' in html
