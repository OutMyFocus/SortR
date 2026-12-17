"""A power cut, a full disk or a bad memory card leaves a file that is no longer what it was:
half written, or plain noise. One spoiled file must never stop a page, or the whole app."""

import json

import pytest

from app import Scanner, create_app
from mtgscanner import config, library
from test_scanner import db  # noqa: F401  (db is a fixture)

NOISE = bytes(range(128, 256)) * 4     # not text in any encoding the app reads


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return create_app(Scanner(db, None, source=None)).test_client()


def test_card_prices_that_are_noise_are_kept_aside_and_the_pages_still_open(client, tmp_path):
    """card_prices.json full of bytes that aren't text took Home, Collection and each card's
    price chart down with an error, until someone deleted the file by hand."""
    client.post("/api/add", json={"id": "id1"})
    library.card_prices_file().write_bytes(NOISE)
    assert library.load_card_prices() == {"days": [], "prices": {}}
    assert (tmp_path / "card_prices.json.bad").read_bytes() == NOISE
    assert [c["name"] for c in client.get("/api/collection").get_json()["cards"]] == ["Card 1"]
    assert client.get("/api/home").status_code == 200
    key = client.get("/api/collection").get_json()["cards"][0]["key"]
    assert client.get("/api/collection/price-history", query_string={"key": key}).status_code == 200
    assert len(library.load_card_prices()["days"]) == 1     # and today's prices are noted again


def test_a_value_history_that_is_noise_is_kept_aside(client, tmp_path):
    library.history_file().write_bytes(NOISE)
    assert library.load_history() == {}
    assert (tmp_path / "price_history.json.bad").read_bytes() == NOISE
    library.note_value({"value": 5.0, "cards": 1}, "2026-10-31")
    assert list(library.load_history()) == ["2026-10-31"]
    assert client.get("/api/collection").status_code == 200


def test_scanner_settings_that_are_noise_are_kept_aside(tmp_path, monkeypatch):
    """Saving a setting read the old file as text first: noise in it and no setting could be
    saved again, from the Scan page or by a sort run."""
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_bytes(NOISE)
    assert app.load_settings() == {}
    app.save_settings(rotate=90)
    assert (tmp_path / "settings.bad").read_bytes() == NOISE
    assert json.loads((tmp_path / "settings.json").read_text()) == {"rotate": 90}


# --- The card database ----------------------------------------------------------------------

def a_database(path, cards=1):
    from mtgscanner.database import connect
    conn = connect(path)
    for n in range(cards):
        conn.execute("INSERT INTO cards VALUES (?, ?, 'tst', 'Test Set', ?, 'common', '', 1.0, 2.0, ?)",
                     (f"id{n}", f"Card {n}", str(n), bytes(64)))
    conn.commit()
    conn.close()


def test_a_card_database_that_is_noise_is_set_aside_and_the_app_starts(tmp_path, caplog):
    """cards.db spoiled by a power cut stopped the app at start with "file is not a database":
    no page opened at all, and in Docker the container restarted for ever."""
    from mtgscanner.database import open_matcher, set_aside_copies
    path = tmp_path / "cards.db"
    path.write_bytes(NOISE * 40)
    (tmp_path / "cards.db-wal").write_bytes(b"left over")
    matcher = open_matcher(path)
    assert matcher.card_count == 0
    aside = set_aside_copies(path)
    assert len(aside) == 1 and (tmp_path / aside[0]).read_bytes() == NOISE * 40      # kept, not deleted
    wal = tmp_path / "cards.db-wal"                                                # the old one's isn't the new one's
    assert not wal.exists() or wal.read_bytes() != b"left over"
    assert "damaged" in caplog.text and aside[0] in caplog.text
    matcher.conn.close()
    assert open_matcher(path).card_count == 0 and len(set_aside_copies(path)) == 1   # the new one is fine


def test_a_card_database_torn_in_the_middle_is_set_aside_too(tmp_path):
    from mtgscanner.database import open_matcher, set_aside_copies
    path = tmp_path / "cards.db"
    a_database(path, cards=400)
    raw = bytearray(path.read_bytes())
    assert len(raw) > 8 * 4096
    raw[4096:4096 * 6] = NOISE[:200] * (4096 * 5 // 200) + bytes(4096 * 5 % 200)   # pages 2-6: noise
    path.write_bytes(bytes(raw))
    for extra in ("cards.db-wal", "cards.db-shm"):
        (tmp_path / extra).unlink(missing_ok=True)
    assert open_matcher(path).card_count == 0
    assert len(set_aside_copies(path)) == 1


def test_a_good_card_database_is_left_alone_and_only_two_damaged_ones_are_kept(tmp_path, monkeypatch):
    from mtgscanner import database
    path = tmp_path / "cards.db"
    a_database(path, cards=3)
    m = database.open_matcher(path)
    assert m.card_count == 3 and database.set_aside_copies(path) == []
    m.conn.close()
    stamps = iter(["20261201-000001", "20261201-000002", "20261201-000003"])
    monkeypatch.setattr(database.time, "strftime", lambda fmt: next(stamps))
    for _ in range(3):
        path.write_bytes(NOISE)
        database.open_matcher(path).conn.close()
    assert database.set_aside_copies(path) == ["cards.db.damaged-20261201-000002", "cards.db.damaged-20261201-000003"]


def test_a_database_that_is_only_busy_or_out_of_reach_is_never_set_aside(tmp_path, monkeypatch):
    """Locked by build_db.py, or on a disk that has gone: that passes. Moving the database away
    then would throw every card and every learned scan out for nothing."""
    import sqlite3

    from mtgscanner import database
    path = tmp_path / "cards.db"
    a_database(path, cards=2)

    def locked(_path):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(database, "connect", locked)
    with pytest.raises(sqlite3.OperationalError):
        database.open_matcher(path)
    assert path.exists() and database.set_aside_copies(path) == []
    assert not database.is_damaged(sqlite3.OperationalError("unable to open database file"))
    assert not database.is_damaged(sqlite3.IntegrityError("UNIQUE constraint failed"))
    assert not database.is_damaged(OSError("gone"))


def test_maintenance_says_the_database_was_damaged_and_what_to_do(db, tmp_path, monkeypatch):  # noqa: F811
    from mtgscanner import system
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "cards.db")

    class Empty:
        card_count = learned_count = 0
    scanner = Scanner(db, None, source=None)
    scanner.matcher = Empty()
    assert "is empty" in system.database_check(scanner)["summary"]
    (tmp_path / "cards.db.damaged-20261217-030000").write_bytes(NOISE)
    c = system.database_check(scanner)
    assert c["state"] == "bad" and "was damaged" in c["summary"] and "cards.db.damaged-20261217-030000" in c["summary"]
    assert "collection is not affected" in c["summary"] and c["action"] == "cards_build"


def test_the_guide_on_home_is_told_when_the_database_was_damaged(db, tmp_path, monkeypatch):  # noqa: F811
    """An empty database on a new install and one set aside as damaged get different words."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "cards.db")
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    scanner = Scanner(db, None, source=None)
    client = create_app(scanner).test_client()
    state = client.get("/api/system/cards").get_json()
    assert state["cards"] > 0 and state["damaged"] is False
    (tmp_path / "cards.db.damaged-20261217-030000").write_bytes(NOISE)
    assert client.get("/api/system/cards").get_json()["damaged"] is False   # there are cards: nothing to say

    class Empty:
        card_count = learned_count = 0
    scanner.matcher = Empty()
    state = client.get("/api/system/cards").get_json()
    assert state["cards"] == 0 and state["damaged"] is True
    (tmp_path / "cards.db.damaged-20261217-030000").unlink()
    assert client.get("/api/system/cards").get_json()["damaged"] is False   # a new install


# --- The JSON files: decks, wishlist, Places, the machine's settings ------------------------------

def test_a_deck_file_that_cant_be_read_is_kept_when_the_next_deck_is_saved(client, tmp_path):
    """decks.json with a spoiled byte read as "no decks", and saving one new deck then wrote
    that one deck over all the others. The unreadable file is kept beside it now."""
    from mtgscanner import decks
    spoiled = b'{"decks": [{"id": "a1", "name": "Goblins", "text": "30 Mountain"}, {"id": \xff\xfe'
    decks.decks_file().write_bytes(spoiled)
    assert decks.load_decks() == []
    decks.save_deck("New deck", "1 Card 1")
    assert (tmp_path / "decks.json.bad").read_bytes() == spoiled
    assert [d["name"] for d in decks.load_decks()] == ["New deck"]
    decks.save_deck("Another", "1 Card 2")                   # a good file is simply saved over
    assert (tmp_path / "decks.json.bad").read_bytes() == spoiled
    assert len(decks.load_decks()) == 2


@pytest.mark.parametrize("name", ["wishlist.json", "games.json", "trades.json", "places.json", "prefs.json",
                                  "trade_offers.json"])
def test_every_file_saved_through_write_json_keeps_an_unreadable_one(tmp_path, name):
    from mtgscanner.decks import write_json
    path = tmp_path / name
    path.write_text('{"items": [{"id": 1, "name": "Sol Ri')       # cut off by a power cut
    write_json(path, {"items": []})
    assert (tmp_path / (name + ".bad")).read_text() == '{"items": [{"id": 1, "name": "Sol Ri'
    assert json.loads(path.read_text()) == {"items": []}


def test_nothing_is_kept_for_a_file_that_is_fine_empty_or_new(tmp_path):
    from mtgscanner.files import keep_damaged
    path = tmp_path / "decks.json"
    assert keep_damaged(path) is False                            # not there yet
    path.write_text("  \n")
    assert keep_damaged(path) is False                            # empty
    path.write_text('{"decks": []}')
    assert keep_damaged(path) is False                            # fine
    assert not (tmp_path / "decks.json.bad").exists()
    path.write_bytes(NOISE)
    assert keep_damaged(path) is True and (tmp_path / "decks.json.bad").read_bytes() == NOISE


def test_machine_settings_that_cant_be_read_are_kept_when_a_setting_is_saved(tmp_path, monkeypatch):
    """The servo angles and feeder timings took hours at the machine to get right. A spoiled
    machine_settings.json read as "factory settings", and the next save wrote those over it."""
    from mtgscanner import machine as machine_module
    from mtgscanner.machine import Machine
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    spoiled = b'{"servos": {"m1_door": {"open": 135, "closed": 50}}, "feeder": {"speed": 0.3, \x00\x00\x00'
    machine_module.settings_file().write_bytes(spoiled)
    assert machine_module.load_saved() == {}
    Machine()._write({"feeder": {"speed": 0.4}})
    assert (tmp_path / "machine_settings.json.bad").read_bytes() == spoiled
    assert machine_module.load_saved() == {"feeder": {"speed": 0.4}}


def test_bin_rules_that_cant_be_read_are_kept_when_rules_are_saved(tmp_path, monkeypatch):
    from mtgscanner import sort_rules
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = sort_rules.rules_file()
    path.write_text('{"bins": [{"label": "Rares", "when": [')
    sort_rules.save(sort_rules.default_rules())
    assert (tmp_path / (path.name + ".bad")).read_text() == '{"bins": [{"label": "Rares", "when": ['
    assert json.loads(path.read_text())
