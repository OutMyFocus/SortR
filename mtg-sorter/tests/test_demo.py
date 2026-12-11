"""The public demo (MTG_DEMO=1): sample cards, every page to look at, nothing to change."""

from app import Scanner, create_app
from mtgscanner import config, demo
from test_scanner import db  # noqa: F401  (db is a fixture)


def demo_client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(demo, "ON", True)
    return create_app(Scanner(db, None, source=None)).test_client()


def test_demo_fills_an_empty_collection_with_sample_cards(db, tmp_path, monkeypatch):  # noqa: F811
    client = demo_client(db, tmp_path, monkeypatch)
    text = (tmp_path / "collection.csv").read_text()
    assert text.count("Sample cards") == 4          # every card of the little test database
    assert client.get("/api/collection").status_code == 200
    # A second start adds nothing more.
    assert demo.seed(Scanner(db, None, source=None).matcher, tmp_path / "collection.csv") == 0


def test_demo_lets_people_look_but_not_change(db, tmp_path, monkeypatch):  # noqa: F811
    client = demo_client(db, tmp_path, monkeypatch)
    for page in ("/", "/collection", "/decks", "/settings", "/bins"):
        assert client.get(page).status_code == 200, page
    assert client.get("/api/me").get_json()["demo"] is True
    for path in ("/api/collection/delete", "/api/settings", "/api/accounts/setup", "/api/lock/set", "/api/prefs",
                 "/api/password", "/api/decks/save"):
        r = client.post(path, json={})
        assert r.status_code == 403 and r.get_json()["demo"], path
    for page in ("/maintenance", "/machine", "/machine/health", "/api/system", "/api/system/backup",
                 "/api/system/logs", "/stream.mjpg", "/lights"):
        assert client.get(page).status_code == 403, page
    assert client.post("/api/decks/check", json={"text": "1 Card 1"}).status_code != 403


def test_demo_is_off_by_default(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    client = create_app(Scanner(db, None, source=None)).test_client()
    assert client.get("/api/me").get_json()["demo"] is False
    assert not (tmp_path / "collection.csv").exists()
