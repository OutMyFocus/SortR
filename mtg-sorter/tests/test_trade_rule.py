"""A Bins rule that pulls out the cards you owe in accepted trades (offers.owed)."""

import json
import threading
import time
from types import SimpleNamespace

import pytest

from mtgscanner import accounts, config, deck_fill, offers, sort_rules
from mtgscanner.database import Card
from mtgscanner.sort_rules import cond, rule
from mtgscanner.sort_run import SortRun
from test_accounts import app, turn_on  # noqa: F401  (app is a fixture)
from test_bin_rules import data_dir  # noqa: F401
from test_scanner import db  # noqa: F401


def side(key, qty, name, **more):
    return {"key": key, "qty": qty, "name": name, "foil": key.endswith("#foil"), **more}


def trade(id, frm, to, give, get, status="accepted", days=1):
    return {"id": id, "from": frm, "to": to, "give": give, "get": get, "status": status, "updated": time.time() - days * 86400}


@pytest.fixture
def traded(app, tmp_path, monkeypatch):  # noqa: F811
    clients = turn_on(app, tmp_path)
    monkeypatch.setattr(sort_rules, "trays", lambda: config.SORT_BINS_MAULT)
    monkeypatch.setattr(accounts, "current", lambda: "nic")
    offers._save([
        trade("a", "nic", "sam", [side("id2#normal", 2, "Card 2"), side("id5#normal", 1, "Card 5", proxy=True)], [side("id9#normal", 1, "Card 9")]),
        trade("b", "sam", "nic", [side("id8#normal", 1, "Card 8")], [side("id3#foil", 1, "Card 3")]),
        trade("open", "nic", "sam", [side("id4#normal", 1, "Card 4")], [], status="open"),
        trade("old", "nic", "sam", [side("id6#normal", 1, "Card 6")], [], days=90)])
    return clients


def card(n):
    return Card(f"id{n}", f"Card {n}", "tst", "Test", str(n), "common", "", None, None)


def rules_for(who=""):
    return sort_rules.clean({"rules": [rule(3, [cond("trade", who=who)]), rule(2, [cond("price", max=1)])], "fallback": 1})


def test_only_what_you_owe_from_accepted_trades(traded):
    owed = {t["id"]: [(c["key"], c["qty"]) for c in t["cards"]] for t in offers.owed("nic")}
    assert owed == {"trade:a": [("id2#normal", 2)], "trade:b": [("id3#foil", 1)]}     # no proxy, none open, none old
    assert {c["key"] for t in offers.owed("sam") for c in t["cards"]} == {"id9#normal", "id8#normal"}
    assert offers.owed("nic", "someone") == [] and offers.owed(None) == []


def test_the_rule_takes_the_exact_printing_until_it_has_them_all(traded):
    for rules in (rules_for(), sort_rules.clean(sort_rules.resolve(rules_for()))):       # here, and as sent to the Pi
        filled = {}

        def drop(n, foil=False, rules=rules, filled=filled):
            hit = sort_rules.rule_for(card(n), foil, 0.5, rules, filled=filled)
            deck_fill.note(rules, hit, sort_rules.Ask(card(n), foil, 0.5, filled=filled), filled)
            return rules["rules"][hit - 1]["bin"]
        assert [drop(2) for _ in range(3)] == [3, 3, 2]
        assert [drop(3), drop(3, True), drop(3, True)] == [2, 3, 2]                      # the foil one was traded
        assert drop(4) == drop(6) == drop(9) == 2
    done = {d["deck"]: d for d in deck_fill.progress(rules_for(), filled)}
    assert done["trade:a"]["name"] == "Trade with Sam" and (done["trade:a"]["have"], done["trade:a"]["need"]) == (2, 2)


def test_a_run_doesnt_save_a_traded_card_into_your_collection_again(traded):
    saves = []
    scanner = SimpleNamespace(lock=threading.RLock(), foil=False, proxy=False, vault=None, live=None)

    def keep(shown, foil, track, auto=False):
        saves.append(shown.id)
        track.saved = True
        track.result = {"price": 0.5, "proxy": False}
    scanner._save = keep
    run = SortRun(None, scanner, None)
    run.save, run.filled = True, {}
    out = {}
    track = SimpleNamespace(card=card(2), status="locked", id=1, saved=False)
    assert run._finish(out, track, rules_for(), 1) == 3
    assert out["traded"] is True and saves == []


def test_the_page_says_who_is_owed_and_keeps_your_own_copies_out(traded):
    nic, _ = traded
    assert nic.post("/api/add", json={"id": "id2"}).status_code == 200
    js = nic.get("/api/bins").get_json()
    assert js["trades"] == [{"username": "sam", "name": "Sam", "trades": 2, "cards": 3}]
    js = nic.post("/api/bins/preview", json=rules_for()).get_json()
    assert js["preview"]["3"]["cards"] == 0 and js["rules"]["names"]["3"] == "Accepted trades"     # the Card 2 you own isn't theirs


def test_already_handed_over(traded):
    nic, _ = traded
    assert nic.post("/api/bins", json=rules_for()).status_code == 200
    assert {d["deck"] for d in nic.get("/api/bins/fill").get_json()["decks"]} == {"trade:a", "trade:b"}
    assert nic.post("/api/bins/fill", json={"deck": "trade:a", "full": True}).status_code == 200
    left = {d["deck"]: d["need"] - d["have"] for d in nic.get("/api/bins/fill").get_json()["decks"]}
    assert left == {"trade:a": 0, "trade:b": 1}
    assert sort_rules.rule_for(card(2), False, 5, rules_for(), filled=deck_fill.load()) is None


def test_a_bad_file_owes_nothing(traded):
    offers.offers_file().write_text("{")
    offers._kept["stamp"] = None
    assert offers.owed("nic") == []
    assert json.loads(json.dumps(sort_rules.resolve(rules_for())))["rules"][0]["conds"][0]["needs"] == {}
