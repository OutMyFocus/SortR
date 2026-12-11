"""Card lookup's Rulings: a card's official rulings from Scryfall, kept for a day."""

import pytest

from app import Scanner, create_app
from mtgscanner import config
from mtgscanner.live import Live
from test_library import fake_fetch
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")


RULINGS = {"data": [
    {"source": "wotc", "published_at": "2012-07-01", "comment": "The ability counts each Goblin you control."},
    {"source": "scryfall", "published_at": "2020-01-24", "comment": "A newer note about {R}."},
    {"source": "wotc", "published_at": "2013-01-01", "comment": ""}]}


def test_rulings_newest_first_and_kept(db):  # noqa: F811
    calls = []
    live = Live(fetch=fake_fetch({"/cards/named": {"id": "abc-1", "name": "Krenko, Mob Boss"}, "/cards/abc-1/rulings": RULINGS}, calls))
    client = create_app(Scanner(db, None, source=None, live=live)).test_client()
    js = client.get("/api/cards/rulings?name=Krenko, Mob Boss").get_json()
    assert js["rulings"] == [
        {"date": "2020-01-24", "text": "A newer note about {R}.", "by": "Scryfall"},
        {"date": "2012-07-01", "text": "The ability counts each Goblin you control.", "by": "Wizards of the Coast"}]
    assert "exact=Krenko%2C%20Mob%20Boss" in calls[0][0]
    client.get("/api/cards/rulings?name=krenko, mob boss")
    assert len(calls) == 2                                               # the second ask used the kept copy
    assert client.get("/api/cards/rulings").get_json() == {"rulings": []}


def test_rulings_say_so_when_scryfall_is_away(db):  # noqa: F811
    offline = create_app(Scanner(db, None, source=None, live=None)).test_client()
    assert offline.get("/api/cards/rulings?name=Sol Ring").status_code == 400
    down = create_app(Scanner(db, None, source=None, live=Live(fetch=fake_fetch({})))).test_client()
    res = down.get("/api/cards/rulings?name=Sol Ring")
    assert res.status_code == 502 and "Scryfall" in res.get_json()["error"]
