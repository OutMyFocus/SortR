"""Bin names that follow the rules (mtgscanner/bin_names.py)."""

import json

import pytest

from app import Scanner, create_app
from mtgscanner import bin_names, config, decks, sort_rules
from mtgscanner.sort_rules import cond, rule
from test_bin_rules import data_dir  # noqa: F401  (the card list and an empty data folder)
from test_scanner import db  # noqa: F401


@pytest.fixture
def deck(monkeypatch):
    monkeypatch.setattr(sort_rules, "trays", lambda: config.SORT_BINS_MAULT)     # five bins

    def save(name="Zombies"):
        decks.decks_file().write_text(json.dumps({"decks": [{"id": "zom", "name": name, "text": "2 Swamp"}]}))
        sort_rules._decks.update(key=None, info=None)
    save()
    return save


def named(*rules, fallback=1, **more):
    return bin_names.settle(sort_rules.clean({"rules": list(rules), "fallback": fallback, "named": [], **more}))["names"]


FINDS = cond("finds", deck="", kinds=["missing", "nicer", "swap"])


def test_a_bin_is_called_what_its_rules_put_in_it(deck):
    names = named(rule(4, [FINDS]), rule(3, [cond("deck", deck="zom", how="list")]),
                  rule(5, [cond("type", types=["Land", "Basic", "Token"], mode="any")]),
                  rule(2, [cond("price", min=1)]), rule(1, [cond("price", max=1)]))
    assert names["4"] == "Upgrades for my decks" and names["3"] == "Cards in Zombies"
    assert names["5"] == "Lands and tokens" and names["2"] == "$1 and up" and names["1"] == "Under $1 and the rest"


@pytest.mark.parametrize("said, conds", [
    ("Foils", [cond("foil")]), ("Lands", [cond("type", types=["Land"], mode="any"), cond("foil", not_=True)]),
    ("Not foils", [cond("foil", not_=True)]), ("Cards with a price", [cond("noprice", not_=True)]),
    ("White or blue cards", [cond("color", mode="any", colors=["W", "U"])]), ("2 and up colors", [cond("ncolors", min=2)]),
    ("Accepted trades", [cond("trade", who="")]), ("Every card", [])])
def test_what_a_condition_is_called(deck, said, conds):
    assert named(rule(2, conds))["2"] == said


def test_a_price_rule_only_claims_what_is_left(deck):
    names = named(rule(4, [cond("price", min=10)]), rule(3, [cond("price", min=1)]))
    assert names["4"] == "$10 and up" and names["3"] == "$1 to $10"


def test_long_names_fit_and_bins_with_nothing_say_so(deck):
    many = [rule(2, [cond("type", types=[t], mode="any")]) for t in ("Land", "Creature", "Enchantment", "Planeswalker", "Artifact")]
    names = named(*many)
    assert len(names["2"]) <= bin_names.LONGEST and names["2"].endswith("and more")
    assert names["1"] == "Everything else" and names["3"] == "Not used"


def test_a_typed_name_stays_and_the_others_follow(deck):
    rules = sort_rules.clean({"rules": [rule(2, [cond("foil")]), rule(3, [cond("foil")])], "fallback": 1,
                              "names": {"2": "Shiny box"}, "named": ["2"]})
    names = bin_names.settle(rules)["names"]
    assert names["2"] == "Shiny box" and names["3"] == "Foils"


def test_rules_from_before_get_names_and_lose_no_rule(deck):
    """Nic's bin 3 was still "$10+ (valuable!)" when its rule was about upgrades."""
    old = sort_rules.clean({"rules": [rule(3, [FINDS]), rule(2, [cond("price", min=1)])], "fallback": 1})
    old["names"] = {**sort_rules.default_rules()["names"], "2": "My own words"}
    old.pop("named", None)
    before = json.loads(json.dumps(old))
    sort_rules.rules_file().write_text(json.dumps(old))
    sort_rules._cache["rules"] = None
    now = sort_rules.load()
    assert now["names"]["3"] == "Upgrades for my decks" and now["names"]["2"] == "My own words" and now["named"] == ["2"]
    assert now["rules"] == before["rules"] and now["fallback"] == before["fallback"]
    assert json.loads(sort_rules.rules_file().read_text()) == before           # reading them saves nothing


def test_a_ready_made_setup_keeps_its_names(deck):
    rules = sort_rules.default_rules()
    names = bin_names.settle(rules)["names"]
    assert {b: names[b] for b in "0123"} == {b: rules["names"][b] for b in "0123"} and names["4"] == "Not used"


def test_a_renamed_deck_renames_its_bin_and_a_gone_one_does_not(deck):
    import os
    sort_rules.save({"rules": [rule(2, [cond("deck", deck="zom", how="list")])], "fallback": 1})
    assert sort_rules.load()["names"]["2"] == "Cards in Zombies"
    deck("Undead")
    os.utime(decks.decks_file(), (2e9, 2e9))
    assert sort_rules.load()["names"]["2"] == "Cards in Undead"
    decks.decks_file().write_text('{"decks": []}')
    os.utime(decks.decks_file(), (2.1e9, 2.1e9))
    assert sort_rules.load()["names"]["2"]       # not known here (the Pi): some name, and no crash


def test_the_page_gets_names_for_rules_not_saved_yet(db, deck):  # noqa: F811
    client = create_app(Scanner(db, None, source=None)).test_client()
    js = client.post("/api/bins/preview", json={"rules": [rule(2, [cond("foil")])], "fallback": 1, "named": []}).get_json()
    assert js["rules"]["names"]["2"] == "Foils"
    assert client.get("/api/bins").get_json()["rules"]["names"]["2"] != "Foils"
