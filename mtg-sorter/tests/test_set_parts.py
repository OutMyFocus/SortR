"""Which cards of a set are its main cards and which are special versions (mtgscanner/sets.py):
what the Sets page counts as "the set", and what a binder by card number holds.

The card database only knows each card's number, name and prices, so the split is read from
those. The shapes below are real sets': Star Trek (326 main cards, then 261 special versions),
Foundations (extra cards after the special versions), Seventh Edition (a starred foil of every
card), Fallen Empires (several pictures of one card), Tales of Middle-earth (a one-of-one
numbered 0) and the Commander decks (a few new cards, their special versions, then the rest).
"""

from mtgscanner.sets import parts


def split(cards, set_name="Test Set") -> str:
    """m for a main card, x for an extra card, S for a special version, in the order given."""
    full = [(c + (0.25, 1.0))[:4] for c in cards]
    return "".join({"main": "m", "extra": "x", "special": "S"}[p] for p in parts(full, set_name))


def run(first: int, names) -> list[tuple]:
    return [(str(first + i), name) for i, name in enumerate(names)]


NEW = [f"Card {c}" for c in "ABCDEFGHIJKL"]


def test_a_set_with_one_of_each_card_is_all_main():
    assert split(run(1, NEW)) == "m" * 12


def test_special_versions_numbered_after_the_set_are_told_apart():
    assert split(run(1, NEW) + run(13, NEW[:10])) == "m" * 12 + "S" * 10


def test_the_order_given_does_not_matter():
    cards = run(1, NEW) + run(13, NEW[:10])
    assert split(cards[::-1]) == "S" * 10 + "m" * 12


def test_basic_lands_come_in_several_pictures_and_stay_main():
    lands = ["Plains", "Island", "Plains", "Island", "Snow-Covered Forest", "Snow-Covered Forest"]
    assert split(run(1, NEW[:6]) + run(7, lands) + run(13, NEW[:6])) == "m" * 12 + "S" * 6


def test_a_foil_only_basic_land_after_the_special_versions_is_one_of_them():
    cards = run(1, NEW[:6]) + run(7, NEW[:6]) + [("13", "Plains", None, 4.0), ("14", "Forest", 0.2, 1.0),
                                                 ("15", "Island", None, None)]
    assert split(cards) == "m" * 6 + "S" * 6 + "Sxx"


def test_new_cards_numbered_after_the_special_versions_are_extras():
    assert split(run(1, NEW[:10]) + run(11, NEW[:10]) + run(21, ["Starter 1", "Starter 2", "Starter 3"])) \
        == "m" * 10 + "S" * 10 + "x" * 3


def test_an_extra_card_keeps_its_own_special_version_apart():
    cards = run(1, NEW[:10]) + run(11, NEW[:10]) + run(21, ["Starter 1", "Starter 2", "Starter 1"])
    assert split(cards) == "m" * 10 + "S" * 10 + "xxS"


def test_a_starred_or_daggered_number_is_a_special_version():
    cards = [("1", "Card A"), ("1★", "Card A"), ("2", "Card B"), ("2★", "Card B"), ("3", "Card C"), ("3†", "Card C")]
    assert split(cards) == "mSmSmS"


def test_several_pictures_of_one_card_in_a_row_are_all_main():
    assert split([("1a", "Combat Medic"), ("1b", "Combat Medic"), ("1c", "Combat Medic"), ("2", "Card B")]) == "mmmm"


def test_a_few_special_versions_among_the_main_cards_do_not_end_them():
    # Four new legends, their four showpiece copies, then the rest of the set.
    cards = run(1, NEW[:4]) + run(5, NEW[:4]) + run(9, [f"Reprint {i}" for i in range(32)])
    assert split(cards) == "mmmm" + "SSSS" + "m" * 32


def test_the_one_of_one_numbered_zero_is_not_the_main_card():
    assert split([("0", "The One Ring"), ("1", "Card A"), ("2", "Card B"), ("3", "The One Ring")]) == "Smmm"


def test_a_card_numbered_zero_that_comes_once_is_a_main_card():
    assert split([("0", "Card Z"), ("1", "Card A")]) == "mm"


def test_decks_that_open_with_a_few_new_cards_count_the_rest_as_main_too():
    new = NEW[:8]
    cards = run(1, new) + run(9, new + new) + run(25, [f"Reprint {i}" for i in range(100)])
    assert split(cards) == "m" * 8 + "S" * 16 + "m" * 100


def test_tokens_share_names_and_are_all_main():
    tokens = ["Copy", "Soldier", "Treasure", "Copy", "Soldier", "Treasure", "Copy"]
    assert split(run(1, tokens), "Star Trek Tokens") == "m" * 7


def test_a_list_of_thousands_of_drops_has_no_main_run():
    drops = [f"Card {i}" for i in range(800)]
    assert split(run(1, drops) + run(801, drops)) == "m" * 1600


def test_a_double_faced_card_is_the_same_card_under_either_name():
    cards = run(1, NEW[:9]) + [("10", "Valki, God of Lies // Tibalt, Cosmic Impostor")] \
        + run(11, NEW[:9]) + [("20", "Valki, God of Lies")]
    assert split(cards) == "m" * 10 + "S" * 10


def test_no_cards_no_parts():
    assert parts([]) == []
