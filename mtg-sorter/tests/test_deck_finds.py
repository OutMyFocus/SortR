"""Good finds for your decks while sorting: nicer copies, better cards to swap in, missing ones."""

import gzip
import json
import threading
from types import SimpleNamespace

import pytest

from mtgscanner import card_facts, config, deck_finds, decks, looks, sort_rules, upgrades
from mtgscanner.collection import COLUMNS, append_rows
from mtgscanner.database import Card
from mtgscanner.sort_run import SortRun

GOBLINS = "Commander\n1 Krenko, Mob Boss\nDeck\n1 Goblin Matron\n1 Goblin Piker\n1 Shock\n30 Mountain"
ALL = deck_finds.KINDS


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(deck_finds, "online", False)

    def forget():
        sort_rules._cache["rules"] = None
        card_facts.forget()
        sort_rules._decks.update(key=None, info=None)
        deck_finds._finds.clear()
        deck_finds._swaps.clear()
        looks._kept.update(key=None, cards={})
    forget()
    rows = [{"n": n, "t": t, "o": o, "ci": ci, "e": e, "lg": "c"} | more for n, t, o, ci, e, more in [
        ("Krenko, Mob Boss", "Legendary Creature — Goblin Warrior", "", "R", 500, {}),
        ("Goblin Matron", "Creature — Goblin", "", "R", 900, {}),
        ("Goblin Piker", "Creature — Goblin Warrior", "", "R", 30000, {}),
        ("Shock", "Instant", "Shock deals 2 damage to any target.", "R", 9000, {}),
        ("Mountain", "Basic Land — Mountain", "", "R", None, {}),
        ("Skirk Prospector", "Creature — Goblin", "", "R", 800, {}),
        ("Mox Ruby", "Artifact", "{T}: Add {R}.", "R", 700, {"gc": 1}),
        ("Llanowar Elves", "Creature — Elf Druid", "{T}: Add {G}.", "G", 40, {}),
        ("Goblin Lackey", "Creature — Goblin", "", "R", 850, {"b": 1})]]
    (tmp_path / "carddb.json").write_text(json.dumps({"v": 1, "n": len(rows), "cards": rows}))
    (tmp_path / "looks.json").write_text(json.dumps({"cards": {"goblin matron": {"m-borderless": 2, "m-extended": 1}}}))
    yield tmp_path
    forget()


def edhrec(tmp_path, *cards):
    path = tmp_path / "edhrec" / f"{upgrades.slug('Krenko, Mob Boss')}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"decks": 100, "cards": [{"n": n, "inc": inc, "syn": syn} for n, inc, syn in cards]}))
    deck_finds._swaps.clear()


def own(*cards):
    """(name, id, foil, price, proxy) rows in the collection."""
    append_rows(config.COLLECTION_CSV, [{k: "" for k in COLUMNS} | {
        "Name": n, "Scryfall ID": i, "Foil": "foil" if foil else "normal", "Price CAD": str(price), "Quantity": "1",
        "Proxy": "yes" if proxy else "", "Scanned at": "2026-12-01 10:00:00"} for n, i, foil, price, proxy in cards])
    deck_finds._finds.clear()


def card(name, id="x"):
    return Card(id, name, "dmu", "Set", "1", "common", "R", None, None)


def find(name, id="x", foil=False, price=1.0, **how):
    return deck_finds.find(card(name, id), foil, price, how.pop("finds", None) or deck_finds.for_rules(), **how)


def test_which_copy_is_nicer():
    plain, foil, art = (0, False, 1.0, False), (0, True, 1.0, False), (2, False, 1.0, False)
    assert deck_finds.nicer(foil, plain) and deck_finds.nicer(art, plain) and not deck_finds.nicer(plain, foil)
    assert not deck_finds.nicer(plain, plain)
    assert deck_finds.nicer((2, True, 1.0, False), art)
    # foil against special art: only when it's worth clearly more, and unknown prices say nothing
    assert deck_finds.nicer((2, False, 5.0, False), foil) and not deck_finds.nicer(art, foil)
    assert not deck_finds.nicer((2, False, None, False), foil)
    # the same look: worth a lot more, not a few cents
    assert deck_finds.nicer((0, False, 9.0, False), (0, False, 3.0, False))
    assert not deck_finds.nicer((0, False, 0.50, False), (0, False, 0.10, False))
    # any real card beats a proxy, and a proxy beats nothing
    assert deck_finds.nicer(plain, (2, True, 50, True)) and not deck_finds.nicer((2, True, 50, True), plain)


def test_a_nicer_copy_is_found_for_the_deck_that_plays_it():
    decks.save_deck("Goblins", GOBLINS)
    own(("Goblin Matron", "m-plain", False, 1.0, False))
    assert find("Goblin Matron", "m-borderless")["text"] == "Nicer copy for Goblins: special art"
    assert find("Goblin Matron", "m-plain", foil=True)["text"] == "Nicer copy for Goblins: foil"
    assert find("Goblin Matron", "m-borderless", foil=True)["text"].endswith("special art and foil")
    assert find("Goblin Matron", "m-plain") is None                      # the same again
    assert find("Llanowar Elves") is None                                # in no deck
    assert find("Mountain", foil=True) is None                           # basics never count


def test_a_card_nobody_has_yet_is_missing_and_a_real_one_replaces_a_proxy():
    decks.save_deck("Goblins", GOBLINS)
    own(("Shock", "s", False, 1.0, True))
    assert find("Goblin Matron")["text"] == "Missing from Goblins"
    assert find("Shock")["text"] == "Nicer copy for Goblins: a real card for your proxy"


def test_only_as_many_nicer_copies_as_the_decks_play():
    decks.save_deck("Goblins", GOBLINS)
    own(("Goblin Matron", "m-plain", False, 1.0, False), ("Goblin Matron", "m-borderless", False, 4.0, False))
    # the deck can have the borderless one already: another isn't nicer, a foil one still is
    assert find("Goblin Matron", "m-borderless", price=4.0) is None
    assert find("Goblin Matron", "m-borderless", foil=True, price=9.0)["kind"] == "nicer"
    # sorting cards that are saved already: that borderless copy itself comes by
    assert find("Goblin Matron", "m-borderless", price=4.0, owned=True)["kind"] == "nicer"
    assert find("Goblin Matron", "m-plain", owned=True) is None


def test_a_run_stops_at_the_copies_the_decks_play():
    decks.save_deck("Goblins", GOBLINS)
    own(("Goblin Matron", "m-plain", False, 1.0, False))
    finds, taken = deck_finds.for_rules(), {}
    first = find("Goblin Matron", "m-borderless", price=4.0, finds=finds, taken=taken)
    deck_finds.note(taken, card("Goblin Matron"), first)
    assert find("Goblin Matron", "m-borderless", price=4.0, finds=finds, taken=taken) is None
    assert find("Goblin Matron", "m-borderless", foil=True, price=9.0, finds=finds, taken=taken)   # nicer still
    # two of the same, saved already: one of them
    own(("Goblin Matron", "m-borderless", False, 4.0, False), ("Goblin Matron", "m-borderless", False, 4.0, False))
    finds, taken = deck_finds.for_rules(), {}
    found = [bool(got := find("Goblin Matron", "m-borderless", price=4.0, finds=finds, taken=taken, owned=True))
             and not deck_finds.note(taken, card("Goblin Matron"), got) for _ in range(2)]
    assert found == [True, False]


def test_a_better_card_to_swap_in_says_what_comes_out(data_dir):
    decks.save_deck("Goblins", GOBLINS)
    edhrec(data_dir, ("Goblin Matron", .7, .5), ("Skirk Prospector", .6, .5), ("Shock", .1, 0), ("Mox Ruby", .9, .1),
           ("Llanowar Elves", .9, .1), ("Goblin Lackey", .9, .5))
    assert find("Skirk Prospector")["text"] == "Swap into Goblins: take out Goblin Piker"
    assert find("Mox Ruby") is None               # a Game Changer, and the deck has none
    assert find("Llanowar Elves") is None         # not its colors
    assert find("Goblin Lackey") is None          # banned
    assert find("Skirk Prospector", kinds=("missing", "nicer")) is None
    taken = {}
    deck_finds.note(taken, card("Skirk Prospector"), find("Skirk Prospector"))
    assert find("Skirk Prospector", taken=taken) is None        # one deck, one copy


def test_a_card_that_leads_another_deck_is_never_a_swap(data_dir):
    decks.save_deck("Goblins", GOBLINS)
    edhrec(data_dir, ("Skirk Prospector", .6, .5))
    assert find("Skirk Prospector")["kind"] == "swap"
    decks.save_deck("Prospectors", "Commander\n1 Skirk Prospector\nDeck\n30 Mountain")
    deck_finds._swaps.clear()
    assert decks.leaders() == {"krenko, mob boss", "skirk prospector"}
    own(("Skirk Prospector", "p", False, 1.0, False), ("Skirk Prospector", "p", False, 1.0, False))
    assert find("Skirk Prospector") is None


def test_nothing_to_swap_without_a_commander_or_a_list(data_dir):
    decks.save_deck("Goblins", GOBLINS)
    assert find("Skirk Prospector") is None                      # EDHREC's list isn't here yet
    edhrec(data_dir, ("Skirk Prospector", .6, .5))
    assert deck_finds.swaps_for("4 Shock\n4 Goblin Piker", [{"n": "Skirk Prospector", "inc": .6, "syn": .5}]) == []


def test_a_rule_sends_the_finds_to_a_bin_and_works_on_the_pi(data_dir):
    decks.save_deck("Goblins", GOBLINS)
    own(("Goblin Matron", "m-plain", False, 1.0, False))
    rules = sort_rules.clean({"rules": [{"bin": 2, "conds": [{"f": "finds", "kinds": ["nicer"]}]}], "fallback": 1})
    assert rules["rules"][0]["conds"][0] == {"f": "finds", "not": False, "deck": "", "kinds": ["nicer"]}
    fancy = card("Goblin Matron", "m-borderless")
    assert sort_rules.pick(fancy, False, 4.0, rules)[0] == 2
    assert sort_rules.pick(card("Shock"), False, 1.0, rules)[0] == 1        # missing, and the rule wants nicer copies only
    sent = sort_rules.clean(json.loads(json.dumps(sort_rules.resolve(rules, config.COLLECTION_CSV))))
    (data_dir / "decks.json").unlink()                                        # the Pi has no decks
    deck_finds._finds.clear()
    assert sort_rules.pick(fancy, False, 4.0, sent)[0] == 2
    assert sort_rules.pick(fancy, False, 4.0, sort_rules.no_finds(sent))[0] == 1     # a proxy
    assert "finds" not in sort_rules.save(sent) and "finds" not in json.loads(sort_rules.rules_file().read_text())


def test_what_came_over_the_network_is_checked():
    assert deck_finds.clean(None) == {"decks": {}, "cards": {}, "swaps": {}}
    assert deck_finds.clean({"decks": {"a": "A"}, "cards": {"x": {"decks": 5}, "y": 1},
                             "swaps": {"z": [["a", "Out"], ["gone", "Out"], 3]}}) == {
        "decks": {"a": "A"}, "cards": {}, "swaps": {"z": [["a", "Out"]]}}


def test_a_sort_run_says_what_it_found():
    decks.save_deck("Goblins", GOBLINS)
    own(("Goblin Matron", "m-plain", False, 1.0, False))
    run = SortRun.__new__(SortRun)
    run.taken, run.found, run.filled, run.seen, run.owned, run.save = {}, {}, {}, {}, {}, False
    run.scanner = SimpleNamespace(lock=threading.Lock(), foil=True, proxy=False, vault=None, live=None, sets=())
    run.real_bin, run._bins, run._other_set = (lambda b, bins: b), (lambda: {}), (lambda c: False)
    rules = sort_rules.resolve(sort_rules.clean({"rules": [], "fallback": 1}))
    track = lambda: SimpleNamespace(card=card("Goblin Matron", "m-borderless"), status="locked", saved=False, id=1)
    run.save = True
    run.scanner._save = lambda *a, **k: None
    run.scanner.session = []
    row = {"n": 1}
    assert run._finish(row, track(), rules, 1) == 1                    # no rule for it: its usual bin...
    assert row["find"] == "Nicer copy for Goblins: special art and foil" and row["find_kind"] == "nicer"   # ...and said
    again = {"n": 2}
    run._finish(again, track(), rules, 1)
    assert "find" not in again


def test_the_list_of_special_printings(tmp_path, monkeypatch):
    monkeypatch.setattr(looks, "FEWEST", 1)
    cards = [{"id": "a", "name": "Goblin Matron", "border_color": "black"},
             {"id": "b", "name": "Goblin Matron", "border_color": "borderless"},
             {"id": "c", "name": "Goblin Matron", "frame_effects": ["extendedart"]},
             {"id": "d", "name": "Fire // Ice", "frame_effects": ["showcase"]},
             {"id": "e", "name": "Goblin Matron", "full_art": True, "digital": True}]
    src = tmp_path / "cards.jsonl.gz"
    with gzip.open(src, "wt") as f:
        f.write("\n".join(map(json.dumps, cards)))
    assert looks.build(src) == 3
    assert looks.special("goblin matron") == {"b": 2, "c": 1} and looks.special("Fire") == {"d": 2}
    monkeypatch.setattr(looks, "FEWEST", 100)
    with pytest.raises(RuntimeError):
        looks.build(src)
    assert looks.special("Fire") == {"d": 2}                          # a short download changes nothing
