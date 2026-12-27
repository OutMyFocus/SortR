"""Scan-out: a sold pile run through the sorter comes off the collection (sold.py), and the
run report on Past runs (run_log.runs)."""

import json
from types import SimpleNamespace

import pytest

from mtgscanner import config, library, run_log, sold, trash

ROWS = ("Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Proxy\n"
        "Bolt,2,lea,161,normal,id1,\n"
        "Bolt,1,lea,161,normal,id1,yes\n"
        "Island,1,lea,290,foil,id2,\n")


@pytest.fixture
def cards(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "collection.csv"
    path.write_text(ROWS)
    return path


class Matcher:
    def find_card(self, card_id):
        names = {"id1": "Bolt", "id2": "Island", "id9": "Sol Ring"}
        return SimpleNamespace(id=card_id, name=names[card_id]) if card_id in names else None


RUN = {"cards": [{"n": 1, "status": "saved", "id": "id1", "foil": False, "price": 2.5, "bin": 2},
                 {"n": 2, "status": "saved", "id": "id1", "foil": False, "price": 2.5, "bin": 2},
                 {"n": 3, "status": "saved", "id": "id1", "foil": False, "price": 2.5, "bin": 2},
                 {"n": 4, "status": "saved", "id": "id2", "foil": True, "price": 1, "bin": 1},
                 {"n": 5, "status": "saved", "id": "id9", "foil": False, "price": 3, "bin": 3},
                 {"n": 6, "status": "unknown", "bin": 0}]}


def test_a_sold_run_takes_one_copy_of_each_card_off_real_copies_first(cards):
    out = sold.take_off(cards, "20261220-100000", sold.read_cards(RUN, Matcher()))
    assert out["removed"] == 4 and out["missing"] == ["Sol Ring"] and out["value"] == 8.5
    left = library.read_rows(cards)
    assert left == []          # 3 Bolts read: both real copies, then the proxy; and the Island
    [entry] = trash.listing(cards)
    assert entry["why"] == "Sold in the run of 20261220-100000" and entry["copies"] == 4


def test_a_run_is_taken_off_only_once_and_can_be_put_back(cards):
    cards_read = sold.read_cards({"cards": RUN["cards"][:1]}, Matcher())
    sold.take_off(cards, "r1", cards_read)
    with pytest.raises(ValueError):
        sold.take_off(cards, "r1", cards_read)
    trash.put_back(cards, trash.listing(cards)[0]["id"])
    assert sum(int(r["Quantity"]) for r in library.read_rows(cards) if r["Name"] == "Bolt") == 3


def test_a_sold_card_this_computer_has_no_record_of_still_comes_off_by_its_own_id(cards):
    """The Pi sorted a card from a set newer than the server's card list: the collection row
    (copied from the Pi) and the run both carry the card's id, the server just can't look it
    up. It was reported as "not in the collection" and stayed there."""
    with cards.open("a") as f:
        f.write("New Card,1,new,7,normal,id-new,\n")
    run = {"cards": [{"n": 1, "status": "saved", "id": "id-new", "name": "New Card", "foil": False, "price": 4}]}
    out = sold.take_off(cards, "r2", sold.read_cards(run, Matcher()))
    assert out == {"removed": 1, "value": 4.0, "missing": []}
    assert "New Card" not in [r["Name"] for r in library.read_rows(cards)]


def test_a_sold_card_with_no_id_at_all_never_takes_another_card_off(cards):
    run = {"cards": [{"n": 1, "status": "saved", "name": "Bolt", "foil": False, "price": 2.5}]}
    out = sold.take_off(cards, "r3", sold.read_cards(run, Matcher()))
    assert out["removed"] == 0 and out["missing"] == ["Bolt"]
    assert sum(int(r["Quantity"]) for r in library.read_rows(cards)) == 4


def test_the_run_report_has_value_pace_and_bins(tmp_path, monkeypatch):
    monkeypatch.setattr(run_log, "folder", lambda: tmp_path)
    (tmp_path / "20261220-100000").mkdir()
    (tmp_path / "20261220-100000" / "run.json").write_text(json.dumps(RUN | {"started_at": 1000, "written_at": 1060}))
    [r] = run_log.runs()
    assert r["value"] == 11.5 and r["per_hour"] == 360 and r["bins"] == {"0": 1, "1": 1, "2": 3, "3": 1}
