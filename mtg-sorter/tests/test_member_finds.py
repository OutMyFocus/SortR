"""Good finds for another member's decks: the owner's Bins rules can sort out cards that help them."""

import json

import pytest
from test_accounts import app, turn_on  # noqa: F401  (app is a fixture)
from test_deck_finds import GOBLINS, card, data_dir, edhrec, own  # noqa: F401  (data_dir is a fixture)
from test_scanner import db  # noqa: F401  (db is a fixture)

from mtgscanner import accounts, deck_finds, decks, sort_rules

MATRON = card("Goblin Matron", "m-borderless")


def rules_for(deck, kinds=("missing", "nicer", "swap")):
    return {"rules": [{"bin": 3, "conds": [{"f": "finds", "deck": deck, "kinds": list(kinds)}]}], "fallback": 1}


@pytest.fixture
def two(app, data_dir):  # noqa: F811
    nic, sam = turn_on(app, data_dir)
    deck = sam.post("/api/decks/save", json={"name": "Goblins", "text": GOBLINS}).get_json()["deck"]["id"]
    return nic, sam, deck


def pick(c, rules, **how):
    """The bin for a card on the Pi: the rules resolved by the owner, sent as JSON, and no accounts there."""
    with accounts.acting_as("nic"):
        sent = json.loads(json.dumps(sort_rules.resolve(sort_rules.clean(rules))))
    return sort_rules.pick(c, False, 4.0, sort_rules.clean(sent), **how)[0]


def test_the_owner_sees_every_members_decks_and_nobody_else_does(two):
    nic, sam, deck = two
    assert nic.get("/api/bins").get_json()["members"] == [
        {"username": "sam", "name": "Sam", "decks": [{"id": deck, "name": "Goblins"}]}]
    nic.post("/api/accounts/update", json={"username": "sam", "perms": ["scan", "edit", "machine"]})
    assert sam.get("/api/bins").get_json()["members"] == []
    for path in ("/api/bins", "/api/bins/preview", "/api/piles"):
        r = sam.post(path, json=rules_for("@nic"))
        assert r.status_code == 400 and "owner" in r.get_json()["error"], path
    assert sam.post("/api/bins/try", json={"id": "id1", "rules": rules_for("@nic")}).status_code == 400
    # a rule the owner saved stays there when someone who runs the machine saves the bins
    assert nic.post("/api/bins", json=rules_for("@sam")).status_code == 200
    assert sam.post("/api/bins", json=rules_for("@sam")).status_code == 200


def test_a_rule_finds_cards_for_a_members_deck(two, data_dir):  # noqa: F811
    _, _, deck = two
    for which in ("@sam", f"@sam/{deck}"):
        assert pick(MATRON, rules_for(which)) == 3                  # Sam hasn't got one
    assert pick(MATRON, rules_for("")) == 1                         # and it isn't in Nic's decks
    assert pick(MATRON, rules_for("@sam/gone")) == 1 and pick(MATRON, rules_for("@nobody")) == 1
    edhrec(data_dir, ("Skirk Prospector", .6, .5))
    with accounts.acting_as("nic"):
        rules = sort_rules.resolve(sort_rules.clean(rules_for("@sam")))
    ask = sort_rules.Ask(card("Skirk Prospector"), False, 1.0, finds=rules["finds"])
    assert sort_rules.said_find(rules, 1, ask)["text"] == "Swap into Sam's Goblins: take out Goblin Piker"
    assert sort_rules.said_find(rules, None, ask) is None           # no rule took it for Sam: nothing to say


def test_nicer_goes_by_the_cards_that_member_owns(two):
    with accounts.acting_as("nic"):
        own(("Goblin Matron", "m-borderless", True, 9.0, False))    # Nic's own copy says nothing
    with accounts.acting_as("sam"):
        path = accounts.collection_csv()
    path.parent.mkdir(parents=True, exist_ok=True)
    from mtgscanner.collection import COLUMNS, append_rows
    append_rows(path, [{k: "" for k in COLUMNS} | {"Name": "Goblin Matron", "Scryfall ID": "m-plain", "Foil": "normal",
                                                   "Price CAD": "4", "Quantity": "1"}])
    deck_finds._finds.clear()
    assert pick(MATRON, rules_for("@sam", ["nicer"])) == 3
    assert pick(MATRON, rules_for("@sam", ["missing"])) == 1
    assert pick(card("Goblin Matron", "m-plain"), rules_for("@sam")) == 1


def test_a_card_your_own_deck_needs_is_not_given_away_and_one_is_enough(two):
    with accounts.acting_as("nic"):
        decks.save_deck("Mine", GOBLINS)
        own(("Goblin Matron", "m-plain", False, 1.0, False))
    only = card("Goblin Matron", "m-plain")
    assert pick(only, rules_for("@sam"), owned=True) == 1           # Nic's only copy
    assert pick(MATRON, rules_for("@sam")) == 3                     # a second one is spare
    with accounts.acting_as("nic"):
        finds = sort_rules.resolve(sort_rules.clean(rules_for("@sam")))["finds"]
    taken: dict = {}
    got = deck_finds.find(MATRON, False, 4.0, finds, deck="@sam", taken=taken)
    assert got["text"] == "Missing from Sam's Goblins"
    deck_finds.note(taken, MATRON, got)
    assert deck_finds.find(MATRON, False, 4.0, finds, deck="@sam", taken=taken) is None


def test_a_sort_into_that_members_own_account(two):
    with accounts.acting_as("sam"):
        finds = sort_rules.resolve(sort_rules.clean(rules_for("@sam")))["finds"]
        assert finds["others"]["sam"]["mine"] is True
        assert deck_finds.find(MATRON, False, 4.0, finds, deck="@sam")["kind"] == "missing"


def test_sort_only_takes_another_printing_for_another_card(two, data_dir):  # noqa: F811
    """Nic, 2026-12-31: "i want it to pull all good cards". With Sort only on, a loose copy that
    looked no different from one in a deck was taken for that very copy, and left behind."""
    with accounts.acting_as("nic"):
        decks.save_deck("Two", "Deck\n2 Goblin Matron")
        decks.save_deck("Goblins", "Commander\n1 Krenko, Mob Boss\nDeck\n1 Goblin Piker\n30 Mountain")
        decks.save_deck("Burn", "Deck\n1 Skirk Prospector")
        own(("Goblin Matron", "m-plain", False, 1.0, False), ("Skirk Prospector", "p-old", False, 1.0, False))
        edhrec(data_dir, ("Skirk Prospector", .6, .5))
        finds = deck_finds.clean(json.loads(json.dumps(deck_finds.for_rules())))
    goblins = next(k for k, v in finds["decks"].items() if v == "Goblins")

    def kind(c, foil=False, deck=""):
        got = deck_finds.find(c, foil, 1.0, finds, owned=True, deck=deck)
        return got and got["kind"]
    assert kind(card("Goblin Matron", "m-plain")) is None               # the one Nic has
    assert kind(card("Goblin Matron", "m-other")) == "missing"          # a second one, for a deck that plays two
    assert kind(card("Goblin Matron", "m-plain"), foil=True) == "missing"
    for deck in ("", goblins):
        assert kind(card("Skirk Prospector", "p-old"), deck=deck) is None   # the one in Burn
        assert kind(card("Skirk Prospector", "p-new"), deck=deck) == "swap"
    # a server that doesn't say which printings: as before
    for c in finds["cards"].values():
        del c["own"]
    assert kind(card("Goblin Matron", "m-other")) is None


def test_the_owners_decks_count_whoever_the_machine_sorts_for(two):
    from mtgscanner import machine_account, pi_sync
    with accounts.acting_as("nic"):
        decks.save_deck("Mine", "Deck\n1 Shock")
        sort_rules.save(sort_rules.clean({"fallback": 1, "rules": [
            {"bin": 4, "conds": [{"f": "finds", "deck": ""}]}, {"bin": 3, "conds": [{"f": "finds", "deck": "@sam"}]}]}))
    sync = pi_sync.PiSync("http://pi.test", key="")
    for picked in ("", "sam"):
        with accounts.acting_as("nic"):
            machine_account.pick(picked)
        rules = sort_rules.clean(json.loads(json.dumps(sync._rules_now())))
        assert list(rules["finds"]["decks"].values()) == ["Mine"], picked
        assert sort_rules.pick(card("Shock"), False, 1.0, rules, owned=True)[0] == 4, picked
        assert sort_rules.pick(MATRON, False, 1.0, rules, owned=True)[0] == 3, picked


def test_a_run_takes_the_decks_edited_since_it_started(two, data_dir):  # noqa: F811
    from mtgscanner.sort_run import SortRun
    nic, sam, deck = two
    rules = sort_rules.clean({"fallback": 1, "rules": [
        {"bin": 4, "conds": [{"f": "finds", "deck": ""}]}, {"bin": 3, "conds": [{"f": "finds", "deck": "@sam"}]}]})

    def sent(**more):
        with accounts.acting_as("nic"):
            return sort_rules.clean(json.loads(json.dumps(sort_rules.resolve(rules)))) | more
    with accounts.acting_as("nic"):
        mine = decks.save_deck("Mine", "Deck\n1 Shock")["id"]
    run = SortRun(None, None, None)
    run.rules, run.follows, run.state["running"] = sent(), "sent", True
    assert not run.follow_decks(sent())                                 # nothing changed
    with accounts.acting_as("nic"):
        own(("Shock", "s", False, 1.0, False))
    assert not run.follow_decks(sent())                                 # only a card saved: the run counts those itself
    with accounts.acting_as("nic"):
        decks.save_deck("Mine", "Deck\n1 Shock\n1 Skirk Prospector", mine)
    sam.post("/api/decks/save", json={"id": deck, "name": "Goblins", "text": GOBLINS + "\n1 Llanowar Elves"})
    new = sent(rules=[])
    run.follows = "fixed"
    assert not run.follow_decks(new)                                    # one step of passes keeps its own
    run.follows = "sent"
    assert run.follow_decks(new) and len(run.rules["rules"]) == 2       # the decks, not the bins
    assert sort_rules.pick(card("Skirk Prospector"), False, 1.0, run.rules)[0] == 4
    assert sort_rules.pick(card("Llanowar Elves"), False, 1.0, run.rules)[0] == 3
    assert run.rules["finds"]["cards"]["shock"]["copies"] == []         # copies: from the start of the run
    with accounts.acting_as("sam"):
        assert not run.follow_decks({"finds": deck_finds.for_rules()})  # someone else's decks


def test_the_servers_rules_reach_a_run_that_is_going(two, monkeypatch):
    from mtgscanner import pi_sync
    heard = []
    monkeypatch.setitem(pi_sync.rules_heard, "run", heard.append)
    nic, _, _ = two
    assert nic.post("/api/machine/server_rules", json={"rules": [], "fallback": 1}).status_code == 200
    assert heard and heard[0]["fallback"] == 1
