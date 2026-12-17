"""What the app answers when a page, a script or a file sends it something it never expected:
a plain "no" the page can show, never a crash."""

import pytest

import app as app_module
from app import Scanner, create_app
from mtgscanner import config
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    return create_app(Scanner(db, None, source=None)).test_client()


BUTTONS = ["/api/add", "/api/settings", "/api/camera", "/api/correct", "/api/label", "/api/wrong", "/api/save_all",
           "/api/prefs", "/api/lights", "/api/machine/sort", "/api/machine/sort/only", "/api/machine/move",
           "/api/decks/combos", "/api/trades/add", "/api/vault/import", "/api/sources/manabox", "/api/shuffler/test"]


@pytest.mark.parametrize("sent", ["[]", "[1, 2]", '"x"', "5", "null", "true"])
def test_a_body_that_is_not_an_object_gets_a_plain_no(client, sent):
    for path in BUTTONS:
        for kind in ("application/json", "text/plain", None):
            r = client.post(path, data=sent, content_type=kind)
            assert r.status_code == 400, (path, kind, sent, r.status_code)
            assert "JSON object" in r.get_json()["error"], (path, kind)


def test_objects_and_empty_bodies_go_through_as_before(client):
    assert client.post("/api/add", json={"id": "id1", "foil": False}).status_code == 200
    assert client.post("/api/undo").status_code == 200                      # nothing sent at all
    assert client.post("/api/undo", data="", content_type="application/json").status_code == 200
    assert client.post("/api/sources/manabox", json={"csv": "2 Sol Ring", "preview": True}).status_code == 200
    # not JSON at all: the route that reads it says so, as before
    assert client.post("/api/add", data="{oops", content_type="application/json").status_code == 400
    assert client.post("/api/add", data="{oops", content_type="application/json").get_json()["error"]


def test_a_picture_or_a_form_is_never_read_as_json(client):
    """Camera pictures and uploaded files go to their routes untouched."""
    r = client.post("/api/frame", data=b"[1, 2]", headers={"X-Scanner": "nobody"})
    assert r.status_code == 409                                  # no such scanner: the route answered, not the check
    r = client.post("/api/system/restore", data={"name": "[1]"}, content_type="multipart/form-data")
    assert r.status_code == 404 and "isn't here" in r.get_json()["error"]
    r = client.post("/api/photos", data=b"[1, 2]", content_type="image/jpeg")
    assert r.status_code == 200 and r.get_json() == []


def test_too_much_at_once_is_refused(client, monkeypatch):
    monkeypatch.setattr(app_module, "JSON_MAX_BYTES", 100)
    r = client.post("/api/sources/manabox", json={"csv": "1 Sol Ring\n" * 50, "preview": True})
    assert r.status_code == 413 and "too much" in r.get_json()["error"]
    assert client.post("/api/sources/manabox", json={"csv": "1 Sol Ring", "preview": True}).status_code == 200


def test_flasks_own_refusals_come_back_as_json(client):
    r = client.get("/api/add")                                   # a GET where only a POST belongs
    assert r.status_code == 405 and r.get_json()["error"]
    r = client.post("/api/collection.csv")
    assert r.status_code in (404, 405) and r.get_json()["error"]
    assert client.get("/no/such/page").status_code == 404        # pages keep their own page
    assert b"<html" in client.get("/no/such/page").data


def test_picking_a_camera_that_is_not_a_number(client):
    for sent in ({}, {"index": "front"}, {"index": None}, {"index": [1]}, {"index": 1e99}, {"name": "x"}):
        r = client.post("/api/camera", json=sent)
        assert r.status_code == 400 and "camera" in r.get_json()["error"], sent


def test_the_trade_binder_takes_any_count(client):
    r = client.post("/api/trades/add", json={"cards": [{"name": "Sol Ring", "qty": "lots"}, {"name": "Opt", "qty": [2]},
                                                       {"name": "Shock", "qty": "3"}, {"name": "Duress", "qty": 1e99},
                                                       "not a card", None]})
    assert r.status_code == 200
    assert {c["name"]: c["qty"] for c in r.get_json()["cards"]} == {"Sol Ring": 1, "Opt": 1, "Shock": 3, "Duress": 99}


def test_a_vault_file_with_something_else_inside_is_refused_not_crashed(client):
    odd = [{"commander_vault": 1, "collection": "x"}, {"commander_vault": 1, "collection": [5]},
           {"commander_vault": 1, "collection": [{"name": "A", "cards": [{"n": "Sol Ring", "q": "many"}]}]},
           {"commander_vault": 1, "decks": "x"}, {"commander_vault": 1, "decks": [5]},
           {"commander_vault": 1, "decks": [{"id": 1, "name": 2, "list": 3}]},
           {"commander_vault": 1, "wishlist": 5, "trade": 5, "games": 5}, {"commander_vault": 1, "prices": []},
           {"commander_vault": True, "collection": {"a": 1}, "decks": {"a": 1}}]
    for sent in odd:
        r = client.post("/api/vault/import", json=sent)
        assert r.status_code in (200, 400), (sent, r.status_code)
        assert r.status_code == 200 or r.get_json()["error"], sent
