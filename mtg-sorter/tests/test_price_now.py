"""A card's store price, asked for the moment the sorter needs it (price_now.py): a card
nobody has a current price for is looked up at the stores before its bin is chosen, and the
stores never hold the sorter up. The stores are faked."""

import threading
import time
from types import SimpleNamespace

import pytest

from mtgscanner import ca_prices, config, exact, price_now, region, server_prices
from mtgscanner.database import Card
from mtgscanner.sorting import card_price
from mtgscanner.vault_prices import VaultPrices
from test_exact import item
from test_price_watch import FTF, Shopify, f2f

T0 = 1_800_000_000.0
TODAY = time.strftime("%Y-%m-%d")
SOL = Card("id-sol", "Sol Ring", "afc", "Forgotten Realms Commander", "215", "uncommon", "", 1.00, 4.00)
K_SOL, K_SOL_FOIL = "Sol Ring|AFC|215|0", "Sol Ring|AFC|215|1"
SOL_AT_F2F = f2f("Sol Ring", "215", "Forgotten Realms Commander", "AFC", 2.99)
SOL_FOIL_AT_F2F = f2f("Sol Ring", "215", "Forgotten Realms Commander", "AFC", 45.00, foil=True)
ESTIMATE = (round(1.00 * config.USD_TO_CAD, 2), f"Scryfall US price × {config.USD_TO_CAD:.2f}")


@pytest.fixture(autouse=True)
def pi(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "VAULT_PRICES", tmp_path / "vault_prices.json")
    monkeypatch.setattr(config, "SORT_PRICE_SECONDS", 5.0)
    monkeypatch.delenv("MTG_MACHINE_URL", raising=False)
    server_prices.forget()
    yield
    server_prices.forget()


class Scryfall:
    """What Scryfall has said about each card (the part of live.Live that is asked)."""

    def __init__(self, **cards):
        self.cards, self.down, self.asked = cards, False, []

    def card_json(self, card_id):
        self.asked.append(card_id)
        return None if self.down else self.cards.setdefault(card_id, {"finishes": ["nonfoil", "foil"], "lang": "en"})

    def finishes(self, card_id):
        return (self.cards.get(card_id) or {}).get("finishes")

    def language(self, card_id):
        return (self.cards.get(card_id) or {}).get("lang")

    def finishes_at(self, set_code, number):
        return ("nonfoil", "foil")


class World:
    """A sorter: its own price file (or none), the stores, and a clock."""

    def __init__(self, own=None, live=None, file=True, **catalogues):
        self.now = T0
        self.stores = Shopify(lambda: self.now, **catalogues)
        if file:
            ca_prices.save({"date": "Dec 20, 2026", "checked": "2026-12-20T03:00:00", "rules": exact.RULES,
                            "prices": {}, "printings": dict(own or {}), "prev": {}})
        self.scanner = SimpleNamespace(vault=VaultPrices.load(config.VAULT_PRICES), proxy=False,
                                       live=Scryfall() if live is None else live)
        self.ask = price_now.PriceNow(self.scanner, shop=self.stores.shop(), clock=lambda: self.now)

    def price(self, card=SOL, foil=False):
        return card_price(card, foil, self.scanner.vault, None)


def test_a_card_nobody_has_a_price_for_is_asked_about_before_its_bin_is_chosen():
    """A card sorted for the first time was put in its bin by Scryfall's US price in Canadian
    dollars; the store price came minutes later, when the card lay in the wrong bin."""
    w = World(f2f=[SOL_AT_F2F])
    assert w.price() == ESTIMATE
    assert w.ask.ensure(SOL, False) == "asked"
    assert w.price() == (2.99, "Face to Face Games, this printing")
    assert ca_prices.printings_of(ca_prices.load())[K_SOL] == [2.99, 1, FTF, TODAY]      # kept, like any price found
    assert w.stores.calls == [("f2f", "one")] and not w.stores.old       # one question, to the store's API only


def test_the_next_copy_isnt_asked_about_again():
    w = World(f2f=[SOL_AT_F2F])
    w.ask.ensure(SOL, False)
    assert w.ask.ensure(SOL, False) == "today" and len(w.stores.calls) == 1
    # The foil is another printing with another price: it is asked about.
    w.stores.cat[ca_prices.STORES["f2f"][1]].append(SOL_FOIL_AT_F2F)
    assert w.ask.ensure(SOL, True) == "asked" and w.price(foil=True)[0] == 45.00 and w.price()[0] == 2.99


def test_a_card_the_site_has_spoken_about_isnt_asked_about():
    w = World(f2f=[SOL_AT_F2F])
    server_prices.take({"rules": exact.RULES, "printings": {K_SOL: [3.49, 1, FTF, "2026-12-29"]},
                        "none": [K_SOL_FOIL]})
    assert w.ask.ensure(SOL, False) == "site" and w.price()[0] == 3.49          # the site's price, not a new look
    assert w.ask.ensure(SOL, True) == "site" and w.price(foil=True)[0] == round(4.00 * config.USD_TO_CAD, 2)
    assert w.stores.calls == []


def test_a_sorter_without_a_price_file_still_gets_the_stores_price():
    w = World(file=False, f2f=[SOL_AT_F2F])
    assert w.scanner.vault is None
    assert w.ask.ensure(SOL, False) == "asked"
    assert w.price() == (2.99, "Face to Face Games, this printing")


def test_a_card_no_store_lists_keeps_the_estimate_and_isnt_asked_about_again_for_hours():
    w = World(f2f=[])
    assert w.ask.ensure(SOL, False) == "none" and w.price() == ESTIMATE
    asked = len(w.stores.calls)
    assert asked >= 4                                   # every store was asked, in their order
    assert w.ask.ensure(SOL, False) == "none" and len(w.stores.calls) == asked
    w.now += price_now.AGAIN["none"] + 60
    w.stores.cat[ca_prices.STORES["f2f"][1]].append(SOL_AT_F2F)      # a store lists it by then
    assert w.ask.ensure(SOL, False) == "asked" and w.price()[0] == 2.99


def test_one_search_that_finds_nothing_doesnt_cost_a_card_its_price():
    """A store's search doesn't show everything it sells: the price found before stays."""
    w = World(own={K_SOL: [2.49, 1, FTF, "2026-12-20"]}, f2f=[])
    assert w.ask.ensure(SOL, False) == "none"
    assert w.price() == (2.49, "Face to Face Games, this printing")


def test_a_price_of_its_own_from_another_day_is_asked_about_again():
    w = World(own={K_SOL: [2.49, 1, FTF, "2026-12-20"]}, f2f=[SOL_AT_F2F])
    assert w.ask.ensure(SOL, False) == "asked" and w.price()[0] == 2.99
    # ... and one found today isn't
    w2 = World(own={K_SOL: [2.49, 1, FTF, TODAY]}, f2f=[SOL_AT_F2F])
    assert w2.ask.ensure(SOL, False) == "today" and w2.price()[0] == 2.49 and w2.stores.calls == []


def test_stores_that_dont_answer_dont_hold_the_sorter_up():
    w = World(own={K_SOL: [2.49, 1, FTF, "2026-12-20"]}, f2f=[SOL_AT_F2F])
    w.stores.down.add(ca_prices.STORES["f2f"][1])
    assert w.ask.ensure(SOL, False) == "late"
    assert w.price() == (2.49, "Face to Face Games, this printing")      # what was known stays
    asked = len(w.stores.calls)
    assert w.ask.ensure(SOL, False) == "late" and len(w.stores.calls) == asked      # not asked again at every card
    w.stores.down.clear()
    w.now += price_now.AGAIN["late"] + 5
    assert w.ask.ensure(SOL, False) == "asked" and w.price()[0] == 2.99


def test_a_slow_store_is_waited_for_only_so_long_and_its_answer_still_counts():
    w = World(f2f=[SOL_AT_F2F])
    gate, real = threading.Event(), w.stores.__call__

    class Slow:
        def __call__(self, url, body):
            gate.wait(10)
            return real(url, body)
    w.ask.shop._post = Slow()
    began = time.monotonic()
    assert w.ask.ensure(SOL, False, wait=0.2) == "late"
    assert time.monotonic() - began < 2 and w.price() == ESTIMATE
    gate.set()                                          # the store answers after all
    end = time.monotonic() + 5
    while w.price() == ESTIMATE and time.monotonic() < end:
        time.sleep(0.02)
    assert w.price()[0] == 2.99                         # kept for the next copy
    assert w.ask.ensure(SOL, False) == "today"


def test_a_store_thats_down_is_left_alone_for_a_while():
    w = World(f2f=[SOL_AT_F2F])
    w.ask.shop = price_now.new_shop(get=w.stores.page, post=w.stores, pause=0)
    w.stores.down.add(ca_prices.STORES["f2f"][1])
    other = Card("id-cobra", "Lotus Cobra", "znr", "Zendikar Rising", "307", "rare", "G", 5.0, None)
    third = Card("id-urborg", "Urborg, Tomb of Yawgmoth", "tsr", "Time Spiral Remastered", "287", "rare", "", 30.0, None)
    assert [w.ask.ensure(c, False) for c in (SOL, other, third)] == ["late", "late", "late"]
    assert len(w.stores.calls) == 2                     # two cards in a row unanswered: the third doesn't try


def test_a_shop_says_which_store_it_is_leaving_alone():
    w = World(f2f=[SOL_AT_F2F])
    shop = price_now.new_shop(get=w.stores.page, post=w.stores, pause=0)
    host = ca_prices.STORES["f2f"][1]
    w.stores.down.add(host)
    assert not shop.resting(host)
    assert shop.page(host, "sol-ring") is None and not shop.resting(host)      # once unanswered: tried again
    assert shop.page(host, "sol-ring") is None and shop.resting(host)          # twice in a row: left alone
    assert not shop.resting(ca_prices.STORES["cb"][1])                         # the other stores are asked as before


def test_a_run_without_internet_waits_for_two_cards_not_for_every_card():
    """Scryfall and a store can each take seconds to fail. Once Face to Face Games is being
    left alone nobody is asked about the next cards at all, so they don't wait."""
    live = Scryfall()
    live.down = True
    w = World(live=live, f2f=[SOL_AT_F2F])
    w.ask.shop = price_now.new_shop(get=w.stores.page, post=w.stores, pause=0, cooldown=0.3)
    w.stores.down.add(ca_prices.STORES["f2f"][1])
    other = Card("id-cobra", "Lotus Cobra", "znr", "Zendikar Rising", "307", "rare", "G", 5.0, None)
    third = Card("id-urborg", "Urborg, Tomb of Yawgmoth", "tsr", "Time Spiral Remastered", "287", "rare", "", 30.0, None)
    assert [w.ask.ensure(c, False) for c in (SOL, other)] == ["late", "late"]
    assert w.ask.ensure(third, False) == "late"
    assert live.asked == ["id-sol", "id-cobra"] and len(w.stores.calls) == 2      # nobody was asked: it didn't wait
    # The internet is back and the store's rest is over: cards are asked about again.
    live.down = False
    w.stores.down.clear()
    time.sleep(0.35)
    w.now += price_now.AGAIN["late"] + 5
    assert w.ask.ensure(SOL, False) == "asked" and w.price()[0] == 2.99


def test_a_foil_only_card_is_asked_about_as_the_foil_it_is():
    live = Scryfall(**{"id-sol": {"finishes": ["foil"], "lang": "en"}})
    w = World(live=live, f2f=[SOL_FOIL_AT_F2F])
    assert w.ask.ensure(SOL, False) == "asked"          # scanned with Foil off; the printing only comes in foil
    assert w.price() == (45.00, "Face to Face Games, this printing")


def test_a_card_scryfall_hasnt_described_isnt_written_off():
    """It may only come in foil, or only in Japanese: "no store lists it" proves nothing yet."""
    live = Scryfall()
    live.down = True
    w = World(live=live, f2f=[SOL_FOIL_AT_F2F])
    assert w.ask.ensure(SOL, False) == "late" and live.asked == ["id-sol"]
    live.down = False
    live.cards["id-sol"] = {"finishes": ["foil"], "lang": "en"}
    w.now += price_now.AGAIN["late"] + 5
    assert w.ask.ensure(SOL, False) == "asked" and w.price()[0] == 45.00


def test_a_card_only_printed_in_japanese_is_the_stores_japanese_product():
    land = Card("id-land", "Swamp", "neo", "Kamigawa: Neon Dynasty", "298", "common", "", 0.5, 3.0)
    product = item("Swamp - Japanese [298] [Full Art] [Kamigawa: Neon Dynasty] [Foil]",
                   ("NM", "SIN-MTG-NEO-298-JPN-NM-F", 9.99, True), ("PL", "SIN-MTG-NEO-298-JPN-PL-F", 5.99, True))
    live = Scryfall(**{"id-land": {"finishes": ["nonfoil", "foil"], "lang": "ja"}})
    w = World(live=live, f2f=[product])
    assert w.ask.ensure(land, True) == "asked" and w.price(land, True)[0] == 9.99
    # Without Scryfall saying so, a Japanese product is never an English card's price.
    w2 = World(f2f=[product])
    assert w2.ask.ensure(land, True) == "none" and w2.price(land, True)[0] == round(3.0 * config.USD_TO_CAD, 2)


def test_what_cant_have_a_store_price_isnt_asked_about(monkeypatch):
    w = World(f2f=[SOL_AT_F2F])
    token = Card("id-tok", "Zombie", "tafc", "Forgotten Realms Commander Tokens", "11", "common", "", None, None)
    nameless = Card("id-x", "Sol Ring", "", "", "", "uncommon", "", 1.0, None)
    assert w.ask.ensure(token, False) == "" and w.ask.ensure(nameless, False) == ""
    w.scanner.proxy = True                              # a proxy is worth nothing
    assert w.ask.ensure(SOL, False) == ""
    w.scanner.proxy = False
    monkeypatch.setattr(config, "SORT_PRICE_SECONDS", 0)      # switched off
    assert w.ask.ensure(SOL, False) == ""
    monkeypatch.setattr(config, "SORT_PRICE_SECONDS", 5.0)
    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(region, "current", lambda: {"market": region.TCGPLAYER, "currency": "USD"})
        assert w.ask.ensure(SOL, False) == ""           # the Canadian stores are for accounts in Canada
    w.scanner.live = None                               # started offline
    assert w.ask.ensure(SOL, False) == ""
    assert w.stores.calls == []


def test_a_machine_whose_own_price_watcher_has_the_card_doesnt_ask():
    """The server, or a sorter with no server: the watcher reads that product all day."""
    w = World(own={K_SOL: [2.49, 1, FTF, "2026-12-20"]}, f2f=[SOL_AT_F2F])
    w.scanner.vault.watch = SimpleNamespace(settled=lambda key: key == K_SOL)
    assert w.ask.ensure(SOL, False) == "watched" and w.stores.calls == []
    assert w.ask.ensure(SOL, True) == "none"            # the foil isn't in its hands: asked about
