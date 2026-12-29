"""The Scanner page's "Make a deck": exactly this session's cards as a deck (session_deck.py)."""

import json
import time

import pytest

from app import Scanner, create_app
from mtgscanner import accounts, card_facts, decks, session_deck
from mtgscanner.remote_machine import RemoteMachine
from mtgscanner.session_deck import deck_text, pile
from test_accounts import app, device, turn_on  # noqa: F401  (app is a fixture)
from test_machine_account import login, server  # noqa: F401
from test_scanner import db  # noqa: F401
from test_sorter_session import Pi, read


@pytest.fixture(autouse=True)
def card_list(tmp_path, monkeypatch):
    from mtgscanner import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    rows = [{"n": "Boss", "t": "Legendary Creature — Goblin"}, {"n": "Mountain", "t": "Basic Land — Mountain"},
            {"n": "Bolt", "t": "Instant"}, {"n": "Day // Night", "t": "Creature // Creature"}]
    (tmp_path / "carddb.json").write_text(json.dumps({"v": 1, "n": len(rows), "cards": rows}))
    card_facts.forget()
    yield
    card_facts.forget()


def c(name, set_code="tst", **more):
    return {"name": name, "set": set_code, "id": None} | more


def test_a_deck_holds_exactly_the_pile():
    found = pile([c("Mountain"), c("Bolt"), c("Boss"), c("Mountain"), c("Day // Night"), c("Goblin", "ttst"), c("Bolt", unsaved=True)])
    assert found["count"] == 6 and found["leaders"] == ["Boss"] and found["unsaved"] == 1
    assert found["leader"] == ""                          # a small pile isn't taken for a Commander deck
    text = deck_text(found, "Boss")
    got = {(w["section"], w["name"]): w["qty"] for w in decks.parse(text)}
    assert got == {("Commander", "Boss"): 1, ("Main deck", "Day // Night"): 1, ("Main deck", "Bolt"): 2,
                   ("Main deck", "Mountain"): 2, ("Tokens", "Goblin"): 1}
    assert ("Main deck", "Boss") in {(w["section"], w["name"]) for w in decks.parse(deck_text(found))}


def test_a_second_copy_of_the_commander_stays_in_the_deck():
    assert "Deck\n1 Boss" in deck_text(pile([c("Boss"), c("Boss")]), "Boss")


def test_a_commander_deck_sized_pile_knows_its_only_leader():
    assert pile([c("Boss")] + [c("Mountain")] * 99)["leader"] == "Boss"


def sorted_by(pi, monkeypatch, db):  # noqa: F811
    remote = RemoteMachine("http://127.0.0.1:9", key="")
    for name in ("sort_status", "sort_runs", "sort_run_record"):
        monkeypatch.setattr(remote, name, getattr(pi, name))
    return create_app(Scanner(db, None, source=None), remote)


def look(client):
    for _ in range(100):
        out = client.get("/api/session/deck").get_json()
        if out["count"]:
            return out
        time.sleep(0.05)
    raise AssertionError("the run's cards never came")


def test_a_sort_only_run_makes_a_deck_without_accounts(db, monkeypatch):  # noqa: F811
    pi, t = Pi(), time.time()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60,
              "cards": [read(n, resort=True, at=t - 30, name=f"Card {n % 60}") for n in range(150)]}
    client = sorted_by(pi, monkeypatch, db).test_client()
    assert client.post("/api/session/deck", json={}).status_code == 400          # nothing read yet
    out = look(client)
    assert out["count"] == 150 and out["unsaved"] == 150 and out["people"] == []   # not just the 100 shown
    assert client.post("/api/session/deck", json={"name": "Pile", "since": out["since"] - 9}).status_code == 409
    assert client.post("/api/session/deck", json={"commander": "Card 1"}).status_code == 400
    made = client.post("/api/session/deck", json={"name": "Pile", "since": out["since"]}).get_json()
    assert made["count"] == 150 and made["mine"]
    deck = client.get("/api/decks").get_json()["decks"][0]
    assert (deck["id"], deck["name"]) == (made["id"], "Pile")
    assert sum(w["qty"] for w in decks.parse(deck["text"])) == 150
    assert client.get("/api/collection").get_json()["cards"] == []                 # Sort only stays sort only


def test_more_cards_than_a_deck_can_hold_are_refused(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(session_deck, "MOST_NAMES", 3)
    pi = Pi()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": time.time() - 60, "cards": [read(n) for n in range(4)]}
    client = sorted_by(pi, monkeypatch, db).test_client()
    look(client)
    assert client.post("/api/session/deck", json={}).status_code == 400
    assert client.get("/api/decks").get_json()["decks"] == []


def saved(user):
    with accounts.acting_as(user):
        return [d["name"] for d in decks.load_decks()]


def test_every_member_makes_decks_of_their_own_scans(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert sam.post("/api/add", json={"id": "id2"}).status_code == 200
    out = sam.get("/api/session/deck").get_json()
    assert out["count"] == 1 and [p["username"] for p in out["people"]] == ["sam"]
    assert sam.post("/api/session/deck", json={"name": "Not mine", "user": "nic"}).status_code == 403
    assert sam.post("/api/session/deck", json={"name": "Sam's"}).get_json()["mine"]
    assert saved("sam") == ["Sam's"] and saved("nic") == []
    # A viewer can't, and nobody reads someone else's phone.
    phone = {"X-Scanner": "nic-phone"}
    nic.post("/api/camera", json={"index": "browser", "token": "nic-phone", "name": "Phone"}, headers=phone)
    assert sam.get("/api/session/deck", headers=phone).status_code == 403
    assert sam.post("/api/session/deck", json={}, headers=phone).status_code == 403
    nic.post("/api/camera/release", json={"token": "nic-phone"}, headers=phone)
    nic.post("/api/accounts/update", json={"username": "sam", "role": "viewer"})
    assert sam.post("/api/session/deck", json={}).status_code == 403


def test_the_deck_goes_where_the_machines_cards_go(server):  # noqa: F811
    app_, scanner, nic = server
    nic.post("/api/machine/account", json={"user": "sam"})
    nic.post("/api/add", json={"id": "id1"})
    who = nic.get("/api/session/deck").get_json()["people"]
    assert [p["username"] for p in who] == ["sam", "nic", "kim"]
    out = nic.post("/api/session/deck", json={"name": "For Sam"}).get_json()
    assert not out["mine"] and out["owner"] == "Sam"
    assert nic.post("/api/session/deck", json={"name": "For me", "user": "nic"}).get_json()["mine"]
    assert saved("sam") == ["For Sam"] and saved("nic") == ["For me"]
    # Someone who runs the machine but isn't an admin: whose cards they are, or their own.
    kim = login(app_, "kim", "kimmy-1")
    assert [p["username"] for p in kim.get("/api/session/deck").get_json()["people"]] == ["sam", "kim"]
    assert kim.post("/api/session/deck", json={"user": "nic"}).status_code == 403


def test_looking_does_not_change_who_the_machine_saves_for(server):  # noqa: F811
    app_, scanner, nic = server
    nic.post("/api/add", json={"id": "id1"})
    kim = login(app_, "kim", "kimmy-1")
    kim.get("/api/session/deck")
    assert scanner.account == "nic"
