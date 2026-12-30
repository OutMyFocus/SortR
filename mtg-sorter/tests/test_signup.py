"""Open sign-up: strangers make their own account, and are kept apart until the owner lets them in."""

import time

import pytest

from mtgscanner import accounts, logins, security
from test_accounts import app, device, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401


@pytest.fixture(autouse=True)
def fresh():
    for book in (accounts._tries, accounts._signups, logins._room, security._tries):
        book.clear()
    yield
    for book in (accounts._tries, accounts._signups, logins._room, security._tries):
        book.clear()


def sign_up(app, username="zed", ip="203.0.113.5", **more):  # noqa: F811
    c = device(app)
    c.environ_base["HTTP_CF_CONNECTING_IP"] = ip
    r = c.post("/api/signup", json={"username": username, "password": "zed-pass-1", "name": username.title()} | more)
    return c, r


def opened(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert nic.post("/api/accounts/signup", json={"open": True}).get_json() == {"signup": True}
    return nic, sam


def test_shut_until_the_owner_opens_it(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert device(app).get("/api/me").get_json()["signup"] is False
    assert sign_up(app)[1].status_code == 400 and accounts.usernames() == ["nic", "sam"]
    assert sam.post("/api/accounts/signup", json={"open": True}).status_code == 403
    assert device(app).post("/api/accounts/signup", json={"open": True}).status_code == 401
    nic.post("/api/accounts/update", json={"username": "sam", "role": "admin"})
    assert sam.post("/api/accounts/signup", json={"open": True}).status_code == 403     # the owner's alone
    assert nic.post("/api/accounts/signup", json={"open": True}).status_code == 200
    assert device(app).get("/api/me").get_json()["signup"] is True
    assert nic.post("/api/accounts/signup", json={"open": False}).status_code == 200
    assert sign_up(app)[1].status_code == 400


def test_a_stranger_keeps_their_own_cards_and_sees_nobody(app, tmp_path):  # noqa: F811
    nic, sam = opened(app, tmp_path)
    zed, r = sign_up(app)
    assert r.status_code == 200, r.get_json()
    me = zed.get("/api/me").get_json()
    assert me["perms"] == {"scan": True, "edit": True, "machine": False, "admin": False}
    assert zed.post("/api/collection/add", json={"id": "id2"}).status_code == 200
    assert [c["name"] for c in zed.get("/api/collection").get_json()["cards"]] == ["Card 2"]
    # Nobody else's cards, names or trades...
    assert zed.get("/api/collection/members").get_json()["choices"] == []
    for who in ("nic", "sam", "nobody"):
        assert zed.get("/api/collection", headers={"X-View-Account": who}).status_code == 403
        assert zed.get("/api/collection", headers={"X-Manage-Account": who}).status_code == 403
        assert zed.post("/api/offers/send", json={"to": who, "give": [], "get": []}).status_code == 404
    offers = zed.get("/api/offers").get_json()
    assert offers["members"] == [] and offers["guest"] is True
    assert zed.get("/api/offers/matches").get_json()["matches"] == []
    # ...and nothing of the sorter.
    for path in ("/machine", "/api/machine", "/api/machine/sort", "/api/accounts", "/lights", "/captures/a.jpg", "/maintenance"):
        assert zed.get(path).status_code == 403, path
    assert zed.get("/api/cameras").get_json() == []
    # The members don't see them either, but the owner finds them in the list of people.
    for c in (nic, sam):
        assert [m["username"] for m in c.get("/api/collection/members").get_json()["choices"]] == ["nic", "sam"]
        assert "zed" not in str(c.get("/api/offers").get_json()["members"])
        assert c.get("/api/collection", headers={"X-View-Account": "zed"}).status_code == 404
    assert [u["username"] for u in nic.get("/api/accounts").get_json()["users"] if u["guest"]] == ["zed"]
    assert "zed" not in str(nic.get("/api/machine/account").get_json())


def test_letting_someone_in(app, tmp_path):  # noqa: F811
    nic, sam = opened(app, tmp_path)
    zed, _ = sign_up(app)
    assert zed.post("/api/accounts/let_in", json={"username": "zed"}).status_code == 403
    assert sam.post("/api/accounts/let_in", json={"username": "zed"}).status_code == 403
    assert nic.post("/api/accounts/let_in", json={"username": "zed"}).status_code == 200
    assert [m["username"] for m in zed.get("/api/collection/members").get_json()["choices"]] == ["nic", "sam", "zed"]
    assert sam.get("/api/collection", headers={"X-View-Account": "zed"}).status_code == 200
    assert not accounts.guest("zed")


def test_running_the_sorter_lets_someone_in(app, tmp_path):  # noqa: F811
    nic, _ = opened(app, tmp_path)
    sign_up(app)
    nic.post("/api/accounts/update", json={"username": "zed", "perms": ["scan", "edit", "machine"]})
    assert not accounts.guest("zed")


def test_names_and_passwords(app, tmp_path):  # noqa: F811
    nic, sam = opened(app, tmp_path)
    for name in ("nic", "sam", "admin", "Owner", "", "../x", "a b"):
        assert sign_up(app, name)[1].status_code == 400, name
    assert sign_up(app, password="short-1")[1].status_code == 400
    assert sign_up(app, "zedzedzed", password="zedzedzed")[1].status_code == 400
    # A name someone had before, cards or none, isn't given to a stranger.
    nic.post("/api/accounts/remove", json={"username": "sam"})
    assert sign_up(app, "sam")[1].status_code == 400
    # Other websites can't sign people up.
    c = device(app)
    r = c.post("/api/signup", json={"username": "zed", "password": "zed-pass-1"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_only_so_many_from_one_place(app, tmp_path, monkeypatch):  # noqa: F811
    opened(app, tmp_path)
    for i in range(accounts.SIGNUPS_EACH):
        assert sign_up(app, f"p{i}", ip=f"2001:db8:1:2::{i + 1}")[1].status_code == 200     # one home, many addresses
    r = sign_up(app, "p9", ip="2001:db8:1:2::99")[1]
    assert r.status_code == 400 and "tomorrow" in r.get_json()["error"]
    assert sign_up(app, "p9", ip="2001:db8:1:3::1")[1].status_code == 200
    monkeypatch.setattr(accounts, "SIGNUPS_DAY", 4)
    assert "tomorrow" in sign_up(app, "p10", ip="198.51.100.1")[1].get_json()["error"]
    monkeypatch.setattr(accounts, "SIGNUPS_DAY", 50)
    monkeypatch.setattr(accounts, "MAX_GUESTS", 4)
    assert "no room" in sign_up(app, "p10", ip="198.51.100.1")[1].get_json()["error"]


def test_a_stranger_cant_fill_the_server(app, tmp_path, monkeypatch):  # noqa: F811
    nic, _ = opened(app, tmp_path)
    zed, _ = sign_up(app)
    monkeypatch.setattr(logins, "GUEST_BYTES", 2000)
    big = {"csv": "x" * 5000, "name": "big"}
    assert zed.post("/api/sources/manabox", json=big).status_code == 413
    assert nic.post("/api/sources/manabox", json=big).status_code != 413
    monkeypatch.setattr(logins, "GUEST_ROOM", 10)
    (tmp_path / "users" / "zed" / "notes.json").write_text("x" * 50)
    logins._room.clear()
    assert zed.post("/api/collection/add", json={"id": "id2"}).status_code == 413
    assert nic.post("/api/collection/add", json={"id": "id2"}).status_code == 200
    assert zed.post("/api/logout/everywhere", json={}).status_code == 200


def test_a_stranger_teaches_the_scanner_nothing(app, tmp_path):  # noqa: F811
    opened(app, tmp_path)
    zed, _ = sign_up(app)
    s = zed.post("/api/settings", json={"collect": True, "learn": True, "foil": True}).get_json()
    assert s["collect"] is False and s["learn"] is False and s["foil"] is True


def test_the_stores_are_asked_for_members_cards_only(app, tmp_path):  # noqa: F811
    opened(app, tmp_path)
    sign_up(app)
    assert list(accounts.each_user()) == ["nic", "sam", "zed"]
    assert list(accounts.each_user(guests=False)) == ["nic", "sam"]


def test_deleting_your_own_account(app, tmp_path):  # noqa: F811
    nic, sam = opened(app, tmp_path)
    zed, _ = sign_up(app)
    zed.post("/api/collection/add", json={"id": "id2"})
    assert (tmp_path / "users" / "zed").is_dir()
    assert zed.post("/api/leave", json={"password": "wrong"}).status_code == 403 and accounts.get("zed")
    assert zed.post("/api/leave", json={"password": "zed-pass-1"}).status_code == 200
    assert accounts.get("zed") is None and not (tmp_path / "users" / "zed").exists()
    assert zed.get("/api/collection").status_code == 401
    # The owner and the people the owner added can't lose their cards that way.
    assert sam.post("/api/leave", json={"password": "sammy-1"}).status_code == 400
    assert nic.post("/api/leave", json={"password": "secret-1"}).status_code == 400
    assert (tmp_path / "collection.csv").exists() and accounts.get("sam")


def test_old_signups_dont_count_against_today(app, tmp_path):  # noqa: F811
    opened(app, tmp_path)
    accounts._signups["203.0.113.5"] = [time.time() - accounts.SIGNUP_SPAN - 5] * 9
    assert sign_up(app)[1].status_code == 200
