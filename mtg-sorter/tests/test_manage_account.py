"""The owner opening someone else's account (logins.open_account, webui/manage.js)."""

import logging

from mtgscanner import accounts, decks
from test_accounts import app, device, names, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401

SAM = {"X-Manage-Account": "sam"}


def deck_names(client, headers=None):
    return [d["name"] for d in client.get("/api/decks", headers=headers or {}).get_json()["decks"]]


def test_the_owner_sees_and_changes_everything_of_a_members(app, tmp_path, caplog):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/collection/add", json={"id": "id2"})
    sam.post("/api/decks/save", json={"name": "Sam's deck", "text": "1 Card 2"})
    nic.post("/api/decks/save", json={"name": "Nic's deck", "text": "1 Card 1"})
    assert deck_names(nic, SAM) == ["Sam's deck"]
    assert [c["name"] for c in nic.get("/api/collection", headers=SAM).get_json()["cards"]] == ["Card 2"]
    caplog.set_level(logging.INFO)
    for path, js in [("/api/decks/save", {"name": "A present", "text": "1 Card 3"}),
                     ("/api/collection/add", {"id": "id3"}),
                     ("/api/wishlist/add", {"name": "Card 1"}),
                     ("/api/place", {"country": "FR", "city": "Paris"})]:
        r = nic.post(path, json=js, headers=SAM)
        assert r.status_code == 200, (path, r.get_json())
    assert "nic changed sam's account: /api/decks/save" in caplog.text
    # It's all Sam's, and nothing of Nic's moved.
    assert sorted(deck_names(sam)) == ["A present", "Sam's deck"] and deck_names(nic) == ["Nic's deck"]
    assert names(tmp_path / "users" / "sam" / "collection.csv") == ["Card 2", "Card 3"]
    assert names(tmp_path / "collection.csv") == ["Card 1"]
    assert len(sam.get("/api/wishlist").get_json()["items"]) == 1 and not nic.get("/api/wishlist").get_json()["items"]
    assert sam.get("/api/place").get_json()["place"]["country"] == "FR"
    assert nic.get("/api/place").get_json()["place"]["country"] == "CA"


def test_a_viewers_account_can_be_changed_too(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    nic.post("/api/accounts/update", json={"username": "sam", "role": "viewer"})
    assert sam.post("/api/decks/save", json={"name": "x", "text": "1 Card 2"}).status_code == 403
    assert nic.post("/api/decks/save", json={"name": "x", "text": "1 Card 2"}, headers=SAM).status_code == 200
    assert nic.get("/api/piles", headers=SAM).get_json()["can"] == {"bins": False, "piles": True}


def test_only_the_owner_can_open_accounts(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    nic.post("/api/accounts/add", json={"username": "ana", "password": "analog-1", "role": "admin"})
    ana = device(app)
    assert ana.post("/api/login", json={"username": "ana", "password": "analog-1"}).status_code == 200
    stranger = device(app)
    for who, target in ((sam, "nic"), (sam, "ana"), (ana, "nic"), (ana, "sam")):
        head = {"X-Manage-Account": target}
        assert who.get("/api/decks", headers=head).status_code == 403
        assert who.post("/api/decks/save", json={"name": "x", "text": "1 Card 2"}, headers=head).status_code == 403
        assert who.get("/guides/a.html?account=" + target).status_code == 403
        me = who.get("/api/me", headers=head).get_json()
        assert me["me"]["username"] != target and not me["managing"]
    assert stranger.get("/api/decks", headers=SAM).status_code == 401
    assert stranger.get("/api/me", headers=SAM).get_json()["me"] is None
    assert deck_names(nic) == deck_names(sam) == []
    assert b"manage.js" in nic.get("/settings").data and b"manage.js" not in ana.get("/settings").data


def test_nothing_of_the_owners_changes_by_mistake(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    for path in ("/api/add", "/api/save_all", "/api/undo", "/api/settings", "/api/bins", "/api/bins/wanted",
                 "/api/machine/home", "/api/lights", "/api/system/restart", "/api/password", "/api/logout/everywhere",
                 "/api/vault/run", "/api/news/sources"):
        r = nic.post(path, json={"id": "id2"}, headers=SAM)
        assert r.status_code == 403, path
        assert "Go back to yours" in r.get_json()["error"], path
    assert nic.get("/api/decks", headers={"X-Manage-Account": "nobody"}).status_code == 404
    # The look of the site stays the owner's own.
    nic.post("/api/prefs", json={"set": {"mtg-x": "1"}}, headers=SAM)
    assert sam.get("/api/prefs").get_json()["values"] == {}
    assert nic.get("/api/prefs").get_json()["values"] == {"mtg-x": "1"}


def test_who_the_page_says_it_is(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    s = nic.get("/api/me", headers=SAM).get_json()
    assert s["managing"] and s["me"]["username"] == "sam"
    assert s["perms"] == {"scan": True, "edit": True, "machine": False, "admin": False}
    assert not nic.get("/api/me", headers={"X-Manage-Account": "gone"}).get_json()["managing"]
    s = nic.get("/api/me").get_json()       # the next request is the owner's own again
    assert not s["managing"] and all(s["perms"].values())


def test_the_owner_answers_a_trade_for_someone(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/collection/add", json={"id": "id2"})
    oid = nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 1}, "give": {"id1#normal": 1}}
                   ).get_json()["offers"][0]["id"]
    r = nic.post("/api/offers/answer", json={"id": oid, "action": "accept"}, headers=SAM)
    assert r.status_code == 200, r.get_json()
    assert names(tmp_path / "users" / "sam" / "collection.csv") == ["Card 1"]


def test_a_members_guide_opens(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    folder = tmp_path / "users" / "sam" / "guides"
    folder.mkdir(parents=True)
    (folder / "a.html").write_text("sam's guide")
    assert nic.get("/guides/a.html").status_code == 404
    assert nic.get("/guides/a.html?account=sam").data == b"sam's guide"


def test_logging_someone_out_everywhere(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert sam.post("/api/accounts/logout", json={"username": "nic"}).status_code == 403
    assert nic.post("/api/accounts/logout", json={"username": "sam"}).status_code == 200
    assert sam.get("/api/decks").status_code == 401
    assert sam.post("/api/login", json={"username": "sam", "password": "sammy-1"}).status_code == 200
    assert nic.post("/api/accounts/logout", json={"username": "nobody"}).status_code == 400
    assert nic.get("/api/decks").status_code == 200
