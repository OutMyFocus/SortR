"""The cards found for the decks, kept until they're put in (deck_found.py)."""

import json
import time

import pytest

from mtgscanner import accounts, config, deck_found, decks
from test_accounts import app, device  # noqa: F401  (app is a fixture)
from test_machine_account import login, server  # noqa: F401
from test_scanner import db  # noqa: F401  (a fixture)
from test_sorter_session import Pi, read

GOBLINS = "Commander\n1 Krenko, Mob Boss\nDeck\n1 Goblin Matron\n1 Goblin Piker\n4 Shock\n30 Mountain"


@pytest.fixture
def two(server):  # noqa: F811
    """The owner has Goblins, Sam has Dragons."""
    app, _, nic = server  # noqa: F811
    nic.post("/api/decks/save", json={"name": "Goblins", "text": GOBLINS})
    sam = login(app, "sam", "sammy-1")
    sam.post("/api/decks/save", json={"name": "Dragons", "text": "1 Shivan Dragon\n1 Shock"})
    return app, nic, sam


def found(n, name, text, **more):
    return read(n, name=name, find=text, resort=True, at=1000 + n) | more


def run(*cards, start=1000, **more):
    return {"started_at": start, "cards": list(cards)} | more


def seen(client):
    return {(p["name"], g["name"], c["name"], c["kind"], c["qty"], c["in"])
            for p in client.get("/api/decks/found").get_json()["people"] for g in p["decks"] for c in g["cards"]}


def test_a_sort_only_run_puts_its_finds_on_each_decks_list(two):
    _, nic, sam = two
    assert deck_found.take_in("20261231-100000", run(
        found(1, "Goblin Piker", "Missing from Goblins and 1 more", bin=4, bin_label="Upgrades for my decks"),
        found(2, "Skirk Prospector", "Swap into Goblins: take out Mogg Fanatic"),
        found(3, "Shivan Dragon", "Nicer copy for Sam's Dragons: special art and foil", foil=True), read(4)))
    assert seen(nic) == {("", "Goblins", "Goblin Piker", "missing", 1, False), ("", "Goblins", "Skirk Prospector", "swap", 1, False),
                         ("Sam", "Dragons", "Shivan Dragon", "nicer", 1, False)}
    assert seen(sam) == {("", "Dragons", "Shivan Dragon", "nicer", 1, False)}      # a member sees only theirs
    cards = {c["name"]: c for c in nic.get("/api/decks/found").get_json()["people"][0]["decks"][0]["cards"]}
    assert cards["Goblin Piker"]["bin"] == 4 and cards["Skirk Prospector"]["cut"] == "Mogg Fanatic"
    assert not config.COLLECTION_CSV.exists()                                       # nothing was saved for it


def test_the_deck_ids_of_a_run_win_over_the_words(two):
    _, nic, _ = two
    ids = [d["id"] for d in nic.get("/api/decks").get_json()["decks"]]
    nic.post("/api/decks/save", json={"id": ids[0], "name": "Red deck", "text": GOBLINS})     # renamed during the run
    deck_found.take_in("20261231-100000", run(found(1, "Goblin Piker", "Missing from Goblins", find_decks=ids),
                                              found(2, "Shock", "Missing from Gone deck")))
    assert seen(nic) == {("", "Red deck", "Goblin Piker", "missing", 1, False)}


def test_the_same_pile_sorted_again_is_not_counted_twice(two):
    _, nic, _ = two
    a, b = found(1, "Shock", "Missing from Goblins", id="s"), found(2, "Shock", "Missing from Goblins", id="s")
    deck_found.take_in("20261231-100000", run(a, b))
    assert deck_found.take_in("20261231-100000", run(a, b)) is False                 # read again: nothing changed
    deck_found.take_in("20261231-110000", run(a | {"bin": 3, "at": 9000}))
    assert seen(nic) == {("", "Goblins", "Shock", "missing", 2, False)}
    card = nic.get("/api/decks/found").get_json()["people"][0]["decks"][0]["cards"][0]
    assert card["bin"] == 3                                                          # where it lies now


def test_a_deck_being_sorted_is_not_a_pile_of_finds(two):
    _, nic, _ = two
    pile = [found(n, "Shock", "Missing from Goblins", id="s") for n in range(4)]
    pile += [read(10 + n, name=x) for n, x in enumerate(["Goblin Matron", "Goblin Piker"] * 8)]
    deck_found.take_in("20261231-100000", run(*pile))
    assert len(seen(nic)) == 1                                                       # a few cards say nothing yet
    pile += [read(50 + n, name="Other") for n in range(9)] + [found(90, "Shivan Dragon", "Missing from Sam's Dragons")]
    deck_found.take_in("20261231-100000", run(*pile))
    assert seen(nic) == {("Sam", "Dragons", "Shivan Dragon", "missing", 1, False)}   # only what isn't in that deck


def test_wanted_cards_go_to_the_deck_that_lists_them(two):
    _, nic, _ = two
    cards = [read(1, name="Shock", wanted=True), read(2, name="Sol Ring", wanted=True)]
    deck_found.take_in("20261231-100000", run(*cards, wanted={"source": "Goblin swaps"}))
    assert seen(nic) == {("", "Goblins", "Shock", "wanted", 1, False), ("", "Goblin swaps", "Sol Ring", "wanted", 1, False)}


def test_ticked_off_put_back_and_taken_off(two):
    _, nic, sam = two
    r = run(found(1, "Goblin Piker", "Missing from Goblins"), found(2, "Shivan Dragon", "Missing from Sam's Dragons"))
    deck_found.take_in("20261231-100000", r)
    key = {c["name"]: (p["user"], c["key"]) for p in nic.get("/api/decks/found").get_json()["people"]
           for g in p["decks"] for c in g["cards"]}
    do = lambda who, name, what: who.post("/api/decks/found", json={"user": key[name][0], "keys": [key[name][1]], "do": what})
    assert do(nic, "Goblin Piker", "in").get_json()["open"] == 1
    assert ("", "Goblins", "Goblin Piker", "missing", 1, True) in seen(nic)
    deck_found.take_in("20261231-110000", r)                                         # sorted again: still dealt with
    assert ("", "Goblins", "Goblin Piker", "missing", 1, True) in seen(nic)
    deck_found.take_in("20261231-120000", run(*[found(n, "Goblin Piker", "Missing from Goblins", id="id1") for n in (1, 2)]))
    assert ("", "Goblins", "Goblin Piker", "missing", 1, False) in seen(nic)          # but one more copy is a new one
    assert do(nic, "Goblin Piker", "back").status_code == 200
    assert ("", "Goblins", "Goblin Piker", "missing", 2, False) in seen(nic)
    assert do(nic, "Shivan Dragon", "gone").status_code == 200 and seen(sam) == set()   # the owner deals with Sam's
    assert sam.post("/api/decks/found", json={"user": "nic", "keys": [key["Goblin Piker"][1]], "do": "in"}).status_code == 403
    assert nic.post("/api/decks/found", json={"keys": ["x"], "do": "in"}).status_code == 404
    assert nic.post("/api/decks/found", json={"keys": "x", "do": "eat"}).status_code == 400


def test_following_the_sorter(two, monkeypatch):
    _, nic, _ = two
    pi, t = Pi(), time.time()
    pi.keep("20261220-100000", t - 9 * 86400, t, [found(1, "Shock", "Missing from Goblins")])     # too long ago
    pi.keep("20261231-100000", t - 5000, t - 4000, [found(1, "Goblin Piker", "Missing from Goblins")])
    pi.now = {"id": "20261231-110000", "running": True, "started_at": t, "cards": []}
    f = deck_found.Follow(pi)
    f.look()
    assert {x[2] for x in seen(nic)} == {"Goblin Piker"} and pi.asked == ["20261231-100000"]
    pi.now["cards"].append(found(1, "Goblin Matron", "Missing from Goblins"))
    f.look()                                                                         # while it goes
    assert {x[2] for x in seen(nic)} == {"Goblin Piker", "Goblin Matron"}
    pi.keep("20261231-110000", t, t + 60, [*pi.now["cards"], found(2, "Shock", "Missing from Goblins")])
    pi.now = {"running": False, "id": "20261231-110000", "cards": []}
    f.look()                                                                         # and its last cards
    assert {x[2] for x in seen(nic)} == {"Goblin Piker", "Goblin Matron", "Shock"}
    deck_found.Follow(pi).look()                                                     # the app started again
    assert pi.asked == ["20261231-100000", "20261231-110000"]
    pi.now = None
    with pytest.raises(RuntimeError):
        f.look()                                                                     # off: the lists stay
    assert len(seen(nic)) == 3


def test_scanning_by_hand_and_undo(two, server):  # noqa: F811
    _, nic, _ = two
    _, scanner, _ = server
    card = next(iter(scanner.matcher.set_cards(scanner.matcher.sets()[0][0])))
    nic.post("/api/decks/save", json={"name": "By hand", "text": f"1 {card.name}"})
    assert nic.post("/api/add", json={"id": card.id}).status_code == 200
    assert seen(nic) == {("", "By hand", card.name, "missing", 1, False)}
    nic.post("/api/undo", json={})
    assert seen(nic) == set()


def test_without_accounts(app, tmp_path):  # noqa: F811
    decks.save_deck("Goblins", GOBLINS)
    deck_found.take_in("20261231-100000", run(found(1, "Goblin Piker", "Missing from Goblins")))
    c = app.test_client()
    assert not accounts.enabled() and seen(c) == {("", "Goblins", "Goblin Piker", "missing", 1, False)}
    (config.DATA_DIR / "deck_found.json").write_text("{broken")
    assert c.get("/api/decks/found").get_json()["open"] == 0
    assert json.loads(json.dumps(deck_found.load())) == {}
