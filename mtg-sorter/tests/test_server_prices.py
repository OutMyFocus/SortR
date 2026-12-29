"""The site's store prices on the sorter's Pi (server_prices.py): the sorter prices a card
with what the site shows for it, and keeps doing so when the site can't be reached."""

import json

import pytest

from mtgscanner import config, exact, server_prices
from mtgscanner.database import Card
from mtgscanner.sorting import card_price, card_price_dated
from mtgscanner.vault_prices import VaultPrices

NOW = 1_800_000_000.0
FTF = "Face to Face Games"
SOL = Card("id-sol", "Sol Ring", "afc", "Forgotten Realms Commander", "215", "uncommon", "", 1.00, 4.00)
K_SOL = "Sol Ring|AFC|215|0"
ESTIMATE = round(1.00 * config.USD_TO_CAD, 2)


@pytest.fixture(autouse=True)
def pi(tmp_path, monkeypatch):
    """A sorter's Pi: a data folder of its own, no MTG_MACHINE_URL, and a clock the test moves."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.delenv("MTG_MACHINE_URL", raising=False)
    clock = {"now": NOW}
    monkeypatch.setattr(server_prices.time, "time", lambda: clock["now"])
    server_prices.forget()
    yield clock
    server_prices.forget()


def own(rows: dict) -> VaultPrices:
    """The Pi's own price file, from its own checks."""
    return VaultPrices({"date": "Dec 20, 2026", "checked": "2026-12-20T03:00:00", "rules": exact.RULES,
                        "prices": {}, "printings": rows})


def site(rows: dict, none=()) -> dict:
    """What the server sends: its printings' rows, and the printings it found at no store."""
    return {"rules": exact.RULES, "printings": rows, "none": list(none)}


def test_the_sorter_prices_a_card_with_the_sites_store_price():
    vault = own({K_SOL: [2.00, 1, "Card Brawlers", "2026-12-20"]})
    assert card_price(SOL, False, vault) == (2.00, "Card Brawlers, this printing")
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}))
    assert card_price_dated(SOL, False, vault) == (14.99, "Face to Face Games, this printing", "2026-12-29")
    assert server_prices.known(K_SOL)


def test_a_card_the_site_found_at_no_store_has_no_store_price_on_the_sorter_either():
    """The site dropped a price no store lists any more; the Pi's own file still had it."""
    vault = own({K_SOL: [2.00, 1, "Card Brawlers", "2026-12-20"]})
    server_prices.take(site({}, none=[K_SOL]))
    assert vault.price(SOL, False) is None
    assert card_price(SOL, False, vault) == (ESTIMATE, f"Scryfall US price × {config.USD_TO_CAD:.2f}")
    assert server_prices.known(K_SOL)         # the site has spoken about it: the stores needn't be asked


def test_a_card_the_site_says_nothing_about_keeps_the_sorters_own_price():
    vault = own({K_SOL: [2.00, 1, "Card Brawlers", "2026-12-20"]})
    server_prices.take(site({"Lotus Cobra|ZNR|307|0": [9.89, 1, FTF, "2026-12-29"]}))
    assert card_price(SOL, False, vault) == (2.00, "Card Brawlers, this printing")
    assert not server_prices.known(K_SOL)     # a card the site doesn't have: the sorter asks the stores itself


def test_a_sorter_with_no_price_file_of_its_own_prices_with_the_sites():
    assert card_price(SOL, False, None) == (ESTIMATE, f"Scryfall US price × {config.USD_TO_CAD:.2f}")
    server_prices.take(site({K_SOL: [14.99, 0, FTF, "2026-12-29"]}))
    assert card_price(SOL, False, None) == (14.99, "Face to Face Games, this printing, sold out there")
    assert card_price(SOL, True, None)[0] == round(4.00 * config.USD_TO_CAD, 2)      # the foil is another printing


def test_the_sites_prices_stay_when_the_site_goes_quiet(pi):
    """The server restarts, or the network is down: sorting goes on with the prices it sent.
    Each is a store's price found on its day, like the Pi's own, and the newer one counts."""
    vault = own({K_SOL: [2.00, 1, "Card Brawlers", "2026-12-20"]})
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}))
    pi["now"] += server_prices.LIVE_SECONDS + 60
    assert not server_prices.live() and not server_prices.known(K_SOL)
    assert card_price(SOL, False, vault) == (14.99, "Face to Face Games, this printing")
    # ... until the Pi itself has found a newer one (its own checks, or the sorter asking the stores)
    vault.by_printing[K_SOL] = [12.49, 1, FTF, "2026-12-30"]
    assert card_price(SOL, False, vault) == (12.49, "Face to Face Games, this printing")


def test_no_store_lists_it_only_counts_while_the_site_is_in_touch(pi):
    vault = own({K_SOL: [2.00, 1, "Card Brawlers", "2026-12-20"]})
    server_prices.take(site({}, none=[K_SOL]))
    assert vault.price(SOL, False) is None
    pi["now"] += server_prices.LIVE_SECONDS + 60       # an old "no store lists it" proves nothing by now
    assert card_price(SOL, False, vault) == (2.00, "Card Brawlers, this printing")
    assert not server_prices.known(K_SOL)


def test_the_site_staying_in_touch_keeps_its_prices_current(pi):
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}))
    held = server_prices.held()
    assert held and server_prices.live()
    pi["now"] += server_prices.LIVE_SECONDS - 60
    assert server_prices.heard(held) is True             # "you still have my prices": they are current again
    pi["now"] += server_prices.LIVE_SECONDS - 60
    assert server_prices.live() and server_prices.known(K_SOL)
    assert server_prices.heard("another-set") is False   # the site has newer ones: these aren't confirmed
    pi["now"] += 120
    assert not server_prices.live()


def test_the_kept_prices_are_there_again_after_a_restart(pi):
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}, none=["Lotus Cobra|ZNR|307|0"]))
    held = server_prices.held()
    server_prices.forget()                               # the app starts again: only the file is left
    assert server_prices.held() == held
    assert card_price(SOL, False, None) == (14.99, "Face to Face Games, this printing")
    assert server_prices.known("Lotus Cobra|ZNR|307|0")
    assert server_prices.status()["printings"] == 1 and server_prices.status()["none"] == 1


def test_prices_found_with_other_matching_rules_arent_taken():
    with pytest.raises(ValueError):
        server_prices.take({"rules": exact.RULES + 1, "printings": {K_SOL: [14.99, 1, FTF, "2026-12-29"]}, "none": []})
    assert server_prices.held() == "" and card_price(SOL, False, None)[0] == ESTIMATE
    # ... and ones kept from before an update that changed the rules are left alone
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}))
    kept = json.loads(server_prices.prices_file().read_text())
    server_prices.prices_file().write_text(json.dumps(kept | {"rules": exact.RULES + 1}))
    server_prices.forget()
    assert server_prices.held() == "" and card_price(SOL, False, None)[0] == ESTIMATE


def test_rows_that_arent_prices_are_left_out():
    with pytest.raises(ValueError):
        server_prices.take(["not", "prices"])
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"], "A|B|1|0": "junk", "C|D|2|0": [0, 1, FTF],
                             "E|F|3|0": ["free", 1, FTF], "G|H|4|0": [3.5, 1], 7: [1.0, 1, FTF, "2026-12-29"]},
                            none=[K_SOL, "Old Card|LEA|1|0", 12]))
    st = server_prices.status()
    assert st["printings"] == 1 and st["none"] == 1       # (a printing with a price isn't "at no store")
    assert server_prices.pick("C|D|2|0", None) is None


def test_a_server_never_prices_with_a_file_left_behind(monkeypatch):
    """A machine that was a sorter's Pi and is the server now (MTG_MACHINE_URL): its own prices only."""
    server_prices.take(site({K_SOL: [14.99, 1, FTF, "2026-12-29"]}))
    monkeypatch.setenv("MTG_MACHINE_URL", "http://10.0.0.247:5000")
    assert card_price(SOL, False, None)[0] == ESTIMATE
    assert not server_prices.live() and not server_prices.known(K_SOL) and server_prices.held() == ""
