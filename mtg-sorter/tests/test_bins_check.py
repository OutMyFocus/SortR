"""Filling decks while sorting, and a kept run held against the Bins rules."""

import json
import threading
from types import SimpleNamespace

import pytest

from app import Scanner, create_app
from mtgscanner import bins_check, config, deck_fill, decks, sort_rules
from mtgscanner.database import Card
from mtgscanner.sort_rules import cond, rule
from mtgscanner.sort_run import SortRun
from test_bin_rules import data_dir  # noqa: F401  (the card list and an empty data folder)
from test_scanner import db  # noqa: F401

LANDS = cond("type", types=["Land"], mode="any")


def card(name, number="1"):
    return Card(name, name, "dmu", "Set", number, "common", "", None, None)


@pytest.fixture
def two_decks(monkeypatch):
    monkeypatch.setattr(sort_rules, "trays", lambda: config.SORT_BINS_MAULT)     # five bins
    rows = json.loads((config.DATA_DIR / "carddb.json").read_text())
    rows["cards"] += [{"n": n, "v": 0, "t": f"Basic Land — {n}", "o": "", "ci": "B", "lg": "c"} for n in ("Swamp", "Island")]
    (config.DATA_DIR / "carddb.json").write_text(json.dumps(rows))
    decks.decks_file().write_text(json.dumps({"decks": [
        {"id": "zom", "name": "Zombies", "text": "2 Swamp\n1 Command Tower\n1 Sol Ring"},
        {"id": "elf", "name": "Elves", "text": "1 Swamp\n1 Forest\n1 Llanowar Elves"}]}))
    sort_rules._decks.update(key=None, info=None)
    assert set(sort_rules.deck_info()) == {"zom", "elf"}


def filling():
    return sort_rules.clean({"rules": [
        rule(2, [LANDS, cond("deck", deck="zom", how="list", fill=True)]),
        rule(1, [LANDS, cond("deck", deck="elf", how="list", fill=True)]),
        rule(4, [LANDS])], "fallback": 5})


def drop(rules, name, filled):
    c = card(name)
    n = sort_rules.rule_for(c, False, 0.1, rules, filled=filled)
    deck_fill.note(rules, n, sort_rules.Ask(c, False, 0.1, filled=filled), filled)
    return sort_rules.pick(c, False, 0.1, rules)[0] if n is None else rules["rules"][n - 1]["bin"]


def test_a_deck_takes_lands_until_it_has_them_all(two_decks):
    """Nic, 2026-12-26: "Fill up the necessary lands for my decks, then when it's complete
    the rest could go into bin 4"."""
    filled = {}
    for rules in (filling(), sort_rules.clean(sort_rules.resolve(filling()))):     # here, and as sent to the Pi
        filled.clear()
        assert [drop(rules, "Swamp", filled) for _ in range(5)] == [2, 2, 1, 4, 4]
        assert [drop(rules, "Forest", filled) for _ in range(2)] == [1, 4]
        assert drop(rules, "Island", filled) == 4               # no deck plays it
        assert drop(rules, "Sol Ring", filled) == 5             # in the deck, but not a land
    done = {d["deck"]: d for d in deck_fill.progress(filling(), filled)}
    assert (done["elf"]["have"], done["elf"]["need"]) == (2, 2)
    assert (done["zom"]["have"], done["zom"]["need"]) == (2, 3)
    assert [c["name"] for c in done["zom"]["cards"] if c["have"] < c["need"]] == ["Command Tower"]


def test_a_card_another_rule_sends_to_the_decks_bin_counts(two_decks):
    rules = filling()
    rules["rules"].insert(0, rule(2, [cond("foil")]))
    filled, c = {}, card("Swamp")
    ask = sort_rules.Ask(c, True, 0.1, filled=filled)
    assert deck_fill.note(rules, sort_rules.rule_for(c, True, 0.1, rules, filled=filled), ask, filled) == "zom"
    assert filled == {"zom": {"swamp": 1}}


def test_fill_only_belongs_to_a_card_in_a_deck():
    for c in (cond("deck", deck="a", how="colors", fill=True), cond("deck", deck="a", how="list", fill=True, not_=True)):
        assert "fill" not in sort_rules.clean({"rules": [rule(1, [c])], "fallback": 1})["rules"][0]["conds"][0]


def test_the_count_is_kept_between_runs_and_survives_a_bad_file():
    deck_fill.save({"zom": {"swamp": 3}})
    assert deck_fill.load() == {"zom": {"swamp": 3}}
    (config.DATA_DIR / "deck_fill.json").write_text("{nope")
    assert deck_fill.load() == {}


def test_lands_the_decks_play_are_pointed_out_and_the_fix_fills_the_decks(two_decks):
    rules = sort_rules.clean({"rules": [
        rule(3, [cond("finds", deck="zom", kinds=["nicer"])]),
        rule(4, [LANDS, cond("deck", deck="", how="list", not_=True)])], "fallback": 5})
    held = bins_check.held_back(rules)
    assert held[0]["rule"] == 2 and set(held[0]["names"]) == {"Swamp", "Forest", "Command Tower"} and held[0]["cards"] == 3
    fixed = sort_rules.clean({**rules, "rules": rules["rules"][:1] + held[0]["fix"]})
    assert not bins_check.held_back(fixed)
    filled = {}
    assert [drop(fixed, "Swamp", filled) for _ in range(3)] == [3, 3, 4]
    assert drop(fixed, "Forest", filled) == 4


def test_only_names_from_a_setup_that_is_gone_are_replaced(two_decks):
    assert bins_check.better_names(sort_rules.default_rules()) == {}
    rules = filling()
    rules["names"].update({"1": "Mine", "2": "$1 - $10", "4": "For my decks", "5": "End bin"})
    better = bins_check.better_names(rules)
    assert "1" not in better and better["2"] == "Lands" and better["4"] == "Lands" and better["5"] == "Everything else"


def test_a_bin_for_one_deck_is_named_after_it(two_decks):
    rules = filling()
    rules["rules"].insert(0, rule(2, [cond("finds", deck="zom", kinds=["nicer"])]))
    rules["names"]["2"] = "$1 - $10"
    assert bins_check.better_names(rules)["2"] == "For Zombies"


def record(tmp, cards, **more):
    folder = tmp / "sort_runs" / "20261225-221844"
    folder.mkdir(parents=True)
    run = {"started_at": 1.0, "written_at": 2.0, "cards": cards, **more}
    (folder / "run.json").write_text(json.dumps(run))


def test_the_last_run_is_held_against_the_rules(db, monkeypatch):  # noqa: F811
    client = create_app(Scanner(db, None, source=None)).test_client()
    assert client.post("/api/bins/check", json={}).get_json()["run"] is None
    one = {"status": "saved", "id": "id0", "bin": 1, "resort": True}
    record(config.DATA_DIR, [{**one, "n": 1, "price": 9.0}, {**one, "n": 2, "price": 0.2}, {"n": 3, "status": "none"},
                             {**one, "n": 4, "id": "nope"}, {**one, "n": 5, "other_set": True}])
    rules = {"rules": [rule(2, [cond("price", max=1)])], "fallback": 1}
    js = client.post("/api/bins/check", json={"rules": rules}).get_json()
    assert js["cards"] == 2 and js["same"] == 1 and js["left_out"] == 2
    assert js["went"] == {"1": 2} and js["would"] == {"1": 1, "2": 1} and js["hits"] == [1]
    assert js["moved"][0]["n"] == 2 and js["moved"][0]["would"] == 2
    assert js["valuable"][0]["n"] == 1
    assert not sort_rules.is_custom()                   # only looked


def test_the_page_shows_and_sets_a_decks_count(db, two_decks):  # noqa: F811
    client = create_app(Scanner(db, None, source=None)).test_client()
    assert client.get("/api/bins/fill").get_json() == {"decks": []}
    client.post("/api/bins", json=filling())
    client.post("/api/bins/fill", json={"deck": "zom", "full": True})
    zom = next(d for d in client.get("/api/bins/fill").get_json()["decks"] if d["deck"] == "zom")
    assert zom["have"] == zom["need"] == 3 and deck_fill.load()["zom"]["swamp"] == 2
    client.post("/api/bins/fill", json={"deck": "zom", "full": False})
    assert not deck_fill.load().get("zom")
    assert client.post("/api/bins/fill", json={"deck": "nope", "full": True}).status_code == 404


def test_a_run_counts_what_it_drops_for_a_deck(two_decks):
    deck_fill.save({"zom": {"swamp": 1}})
    scanner = SimpleNamespace(lock=threading.RLock(), foil=False, proxy=False, vault=None, live=None)
    run = SortRun(None, scanner, None)
    run.save, run.filled = False, deck_fill.load()
    rules, bins = filling(), []
    for i in range(4):
        out = {}
        track = SimpleNamespace(card=card("Swamp"), status="locked", id=i, saved=False)
        bins.append(run._finish(out, track, rules, 5))
    assert bins == [2, 1, 4, 4] and deck_fill.load() == {"zom": {"swamp": 2}, "elf": {"swamp": 1}}
    assert run.fill_count("zom", {}) == {"zom": {}, "elf": {"swamp": 1}}
