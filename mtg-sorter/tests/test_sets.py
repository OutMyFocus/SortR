"""The Sets page: set completion and spare copies."""

import csv

import pytest

from app import Scanner, create_app
from mtgscanner import config
from mtgscanner.collection import COLUMNS
from mtgscanner.sets import number_key, spares
from mtgscanner.vision import fingerprint
from test_scanner import db, fake_card  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")


@pytest.fixture
def client(db):  # noqa: F811
    return create_app(Scanner(db, None, source=None)).test_client()


def write_csv(rows, code="TST", set_name="Test Set"):
    """rows: (name, card id, collector number, quantity, foil)"""
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for name, card_id, number, n, foil in rows:
            w.writerow([name, n, code, set_name, number, "foil" if foil else "normal", "rare", card_id, "1.00", "",
                        "Bulk", "2026-11-01T10:00:00"])


def add_set(db, code, set_name, cards):  # noqa: F811
    """Put cards in the card database: (collector number, card name) each."""
    picture = fingerprint(fake_card(0))
    for number, name in cards:
        db.conn.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, 'common', '', 0.25, 1.0, ?)",
                        (f"{code}-{number}", name, code, set_name, number, picture))
    db.conn.commit()


# A new set the way they are numbered now: its twelve cards, then ten of them again as
# special versions (borderless, showcase) under higher numbers.
CREW = [(str(n), f"Officer {n}") for n in range(1, 13)]
CREW_AGAIN = [(str(12 + n), f"Officer {n}") for n in range(1, 11)]


def test_collector_numbers_sort_like_the_set():
    assert sorted(["10", "2", "10a", "1", "★3"], key=number_key) == ["1", "2", "10", "10a", "★3"]


def test_set_completion(client):
    write_csv([("Card 0", "id0", "0", 1, False), ("Card 2", "id2", "2", 3, False), ("Card 2", "id2", "2", 1, True)])
    sets = client.get("/api/sets").get_json()["sets"]
    assert sets == [{"set": "TST", "name": "Test Set", "total": 4, "owned": 2, "copies": 5, "percent": 50.0}]
    d = client.get("/api/sets/tst").get_json()
    assert (d["total"], d["owned"]) == (4, 2)
    assert [c["number"] for c in d["cards"]] == ["0", "1", "2", "3"]
    two = d["cards"][2]
    assert (two["qty"], two["foil"]) == (4, 1)
    assert d["by_rarity"]["rare"] == {"total": 4, "owned": 2}
    assert client.get("/api/sets/zzz").status_code == 404


def test_numbers_the_database_lacks_dont_make_a_set_complete(client):
    # #0, #1, #2 and a variant the database doesn't have: 3 of 4, on the list and the set's page.
    write_csv([("Card 0", "id0", "0", 1, False), ("Card 1", "id1", "1", 1, False), ("Card 2", "id2", "2", 1, False),
               ("Card 2", "", "2★", 1, False)])
    listed = client.get("/api/sets").get_json()["sets"][0]
    page = client.get("/api/sets/tst").get_json()
    assert (listed["owned"], listed["percent"], listed["copies"]) == (3, 75.0, 4)
    assert listed["owned"] == page["owned"] == 3
    assert [c["number"] for c in page["cards"] if not c["qty"]] == ["3"]


def test_a_set_with_special_versions_counts_its_main_cards(client, db):  # noqa: F811
    add_set(db, "trk", "Star Set", CREW + CREW_AGAIN)
    write_csv([("Officer 1", "trk-1", "1", 1, False), ("Officer 2", "trk-2", "2", 2, False),
               ("Officer 1", "trk-13", "13", 1, True)], "TRK", "Star Set")
    sets = {s["set"]: s for s in client.get("/api/sets").get_json()["sets"]}
    star = sets["TRK"]
    assert (star["total"], star["owned"], star["percent"]) == (22, 3, 13.6)      # every version, as before
    assert star["main"] == {"total": 12, "owned": 2, "percent": 16.7}            # the set as a binder holds it
    assert "main" not in sets["TST"]                                             # a set that is only main cards


def test_sets_are_listed_by_how_much_of_the_main_set_you_have(client, db):  # noqa: F811
    add_set(db, "trk", "Star Set", CREW + CREW_AGAIN)
    add_set(db, "old", "Old Set", [(str(n), f"Relic {n}") for n in range(1, 11)])
    # 3 of Star Set's 12 main cards (25 %, but only 14 % of its 22 versions), 2 of Old Set's 10 (20 %).
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for code, name, number in [("TRK", "Star Set", "1"), ("TRK", "Star Set", "2"), ("TRK", "Star Set", "3"),
                                   ("OLD", "Old Set", "1"), ("OLD", "Old Set", "2")]:
            w.writerow(["A card", 1, code, name, number, "normal", "common", "", "1.00", "", "Bulk", "2026-11-01T10:00:00"])
    assert [s["set"] for s in client.get("/api/sets").get_json()["sets"]] == ["TRK", "OLD", "TST"]


def test_each_card_of_a_set_says_which_part_of_it_it_is(client, db):  # noqa: F811
    add_set(db, "trk", "Star Set", CREW + CREW_AGAIN)
    cards = client.get("/api/sets/trk").get_json()["cards"]
    assert [c["part"] for c in cards] == ["main"] * 12 + ["special"] * 10
    assert {c["part"] for c in client.get("/api/sets/tst").get_json()["cards"]} == {"main"}


def test_the_set_list_follows_cards_added_to_the_card_database(client, db):  # noqa: F811
    write_csv([("Card 9", "id9", "9", 1, False)])
    before = client.get("/api/sets").get_json()["sets"][0]
    assert (before["total"], before["owned"]) == (4, 0)
    add_set(db, "tst", "Test Set", [("9", "Card 9")])          # build_db.py or a new set filling in
    after = client.get("/api/sets").get_json()["sets"][0]
    assert (after["total"], after["owned"]) == (5, 1)


def test_empty_collection_has_no_started_sets(client):
    sets = client.get("/api/sets").get_json()["sets"]
    assert sets[0]["owned"] == 0 and sets[0]["percent"] == 0


def test_spares_keep_a_playset_and_offer_the_cheapest(client):
    items = [
        {"key": "a#normal", "id": "a", "name": "Bolt", "set": "AAA", "number": "1", "foil": False, "price": 5.0, "image": "", "qty": 3},
        {"key": "b#normal", "id": "b", "name": "Bolt", "set": "BBB", "number": "9", "foil": False, "price": 0.5, "image": "", "qty": 3},
        {"key": "c#normal", "id": "c", "name": "Island", "set": "AAA", "number": "2", "foil": False, "price": 0.1, "image": "", "qty": 20},
        {"key": "d#normal", "id": "d", "name": "Rare", "set": "AAA", "number": "3", "foil": False, "price": 9.0, "image": "", "qty": 1},
    ]
    found = spares(items, keep=4)
    assert [s["name"] for s in found] == ["Bolt"]           # basic lands left out, one Rare isn't spare
    bolt = found[0]
    assert (bolt["have"], bolt["spare"]) == (6, 2)
    assert [(p["set"], p["spare"]) for p in bolt["printings"]] == [("BBB", 2)]   # the cheap printing goes
    assert {s["name"] for s in spares(items, keep=4, lands=True)} == {"Island", "Bolt"}
    assert {s["name"] for s in spares(items, keep=0)} == {"Bolt", "Rare"}


def test_spares_api(client):
    write_csv([("Card 1", "id1", "1", 6, False)])
    js = client.get("/api/spares?keep=4").get_json()
    assert js["keep"] == 4 and js["cards"] == 2
    assert client.get("/api/spares?keep=nope").get_json()["keep"] == 4
    assert client.get("/sets").status_code == 200
