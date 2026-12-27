"""What every answer says to the browser about how it may be used: not shown inside another
site's page, not guessed to be another kind of file, and not named to the sites it links to."""

import pytest

from app import Scanner, create_app
from mtgscanner import config, demo
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    return create_app(Scanner(db, None, source=None)).test_client()


@pytest.mark.parametrize("path", ["/", "/collection", "/settings", "/api/state", "/static/app.js", "/no/such/page"])
def test_a_page_cannot_be_shown_inside_another_sites_page(client, path):
    """Inside a frame on someone else's page, a button here can be put under whatever that
    page shows: a click meant for it lands on Delete (clickjacking). Without accounts
    nothing else stood in the way of that."""
    r = client.get(path)
    assert r.headers.get("X-Frame-Options") == "SAMEORIGIN", path
    assert r.headers.get("X-Content-Type-Options") == "nosniff", path
    assert r.headers.get("Referrer-Policy") == "same-origin", path


def test_a_shared_deck_keeps_its_own_stricter_rules(client):
    r = client.get("/shared/" + "a" * 32)
    assert r.headers["Referrer-Policy"] == "no-referrer" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers.get("X-Content-Type-Options") == "nosniff"


def test_the_public_demo_may_be_shown_inside_another_page(db, tmp_path, monkeypatch):  # noqa: F811
    """Nothing can be changed there, and a project page may want to show it."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(demo, "ON", True)
    r = create_app(Scanner(db, None, source=None)).test_client().get("/")
    assert "X-Frame-Options" not in r.headers and r.headers.get("X-Content-Type-Options") == "nosniff"
