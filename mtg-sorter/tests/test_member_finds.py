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
    assert pick(MATRON, rules_for("@sam"), owned=True) == 1         # Nic's only copy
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
