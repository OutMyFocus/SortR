"""The price watcher (price_watch.py): store prices kept right around the clock. The stores are faked."""

import json
import time
from types import SimpleNamespace

import pytest
import requests

from mtgscanner import ca_prices, config, exact, price_watch, vault
from mtgscanner.vault_prices import VaultPrices
from test_exact import Api, _found, _words, item

T0 = 1_800_000_000.0     # the tests' clock starts here


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "VAULT_PRICES", tmp_path / "vault_prices.json")
    return tmp_path


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Shopify:
    """Stores behind Shopify's Storefront API: they answer a search, one product, many
    products at once, and "what did you change last?", from catalogues the tests change."""

    def __init__(self, clock, **catalogues):
        self.clock = clock
        self.cat = {ca_prices.STORES[k][1]: list(v) for k, v in catalogues.items()}
        self.changes = {host: [] for host in self.cat}     # host -> [(handle, when)]
        self.calls, self.down, self.most = [], set(), None
        self.old = []             # requests for the older search and product pages
        self.hidden = set()       # products the store's search doesn't show (they are still at their address)
        self.broken = 0           # how many of the next questions the store's API answers with an error

    def shop(self) -> ca_prices.Shop:
        return price_watch.new_shop(get=self.page, post=self, pause=0)

    def page(self, url):      # the older way (the search and product pages): these stores refuse it
        self.old.append(url)
        raise ConnectionError(url)

    def asked(self, store: str, kind: str | None = None) -> int:
        return sum(1 for s, k in self.calls if s == store and kind in (None, k))

    def set(self, store: str, handle: str, price=None, stock=None, announce=True):
        """A store changes a product's Near Mint price or stock, and (usually) lists the change."""
        host = ca_prices.STORES[store][1]
        nm = next(p for p in self.cat[host] if p["handle"] == handle)["variants"][0]
        nm["price"] = nm["price"] if price is None else price
        nm["available"] = nm["available"] if stock is None else stock
        if announce:
            self.changes[host].append((handle, stamp(self.clock())))

    def add(self, store: str, product: dict):
        host = ca_prices.STORES[store][1]
        self.cat.setdefault(host, []).append(product)
        self.changes.setdefault(host, []).append((product["handle"], stamp(self.clock())))

    def __call__(self, url: str, body: dict):
        host, v = url.removesuffix(ca_prices.API_PATH), body["variables"]
        store = next(k for k, s in ca_prices.STORES.items() if s[1] == host)
        kind = "many" if "h0" in v else "one" if "h" in v else "search" if "q" in v else "changed"
        self.calls.append((store, kind))
        if host in self.down:
            raise ConnectionError(url)
        if self.broken:
            self.broken -= 1
            return {"errors": [{"message": "Internal error. Looks like something went wrong on our end."}]}
        products = self.cat.get(host, [])
        by_handle = {p["handle"]: p for p in products}
        if kind == "many":
            if self.most and len(v) > self.most:      # Shopify's "this question costs too much"
                raise requests.HTTPError("429", response=SimpleNamespace(
                    status_code=429, headers={}, text='{"errors":[{"extensions":{"code":"MAX_COMPLEXITY_EXCEEDED"}}]}'))
            return {"data": {f"p{i}": by_handle.get(v[f"h{i}"]) and Api.node(by_handle[v[f"h{i}"]])
                             for i in range(len(v))}}
        if kind == "one":
            return {"data": {"product": by_handle.get(v["h"]) and Api.node(by_handle[v["h"]])}}
        if kind == "search":
            words = _words(v["q"])
            return {"data": {"search": {"nodes": [Api.node(p) for p in products if p["handle"] not in self.hidden and any(
                _found(words, _words(t)) for t in [p["title"]] + [x["sku"] for x in p["variants"]])]}}}
        newest = sorted(self.changes.get(host, []), key=lambda c: c[1], reverse=True)
        at = int(v["c"] or 0)
        return {"data": {"products": {"pageInfo": {"hasNextPage": len(newest) > at + 250, "endCursor": str(at + 250)},
                                      "nodes": [{"handle": h, "updatedAt": t} for h, t in newest[at:at + 250]]}}}


def card(name, set_code, number, foil=False, set_name="", card_id=""):
    return {"Name": name, "Set code": set_code, "Set name": set_name, "Collector number": number,
            "Foil": "foil" if foil else "", "Price CAD": "1", "Scryfall ID": card_id}


class World:
    """A collection, the stores, a clock, and the watcher looking after them."""

    def __init__(self, cards, saved=None, live=None, **catalogues):
        self.now = T0
        self.stores = Shopify(lambda: self.now, **catalogues)
        self.cards = list(cards)
        ca_prices.save({"date": "Dec 1, 2026", "checked": "2026-12-01T00:00:00", "rules": exact.RULES, "prices": {},
                        "printings": saved or {}, "prev": {}})
        self.scanner = SimpleNamespace(vault=VaultPrices.load(config.VAULT_PRICES), live=live, lock=_NoLock(), matcher=None)
        self.weekly = vault.Weekly(self.scanner)
        self.weekly._all_rows = lambda: list(self.cards)
        self.snapshots = 0
        self.weekly._snapshot_now = lambda: setattr(self, "snapshots", self.snapshots + 1)
        self.watch = self.new_watch()

    def new_watch(self):
        w = price_watch.Watch(self.scanner, self.weekly, shop=self.stores.shop(), clock=lambda: self.now)
        self.weekly.watch = w
        return w

    def run(self, seconds: float, tick: float = 3.0):
        """Let the watcher work for this long."""
        end = self.now + seconds
        while self.now < end:
            self.watch.step()
            self.now += tick

    def price(self, key: str):
        row = ca_prices.printings_of(ca_prices.load()).get(key)
        assert row == self.scanner.vault.by_printing.get(key)     # the pages and the file say the same
        return row and tuple(row[:3])


class _NoLock:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def f2f(name, number, set_name, code, price, stock=True, foil=False, extra=""):
    """A Face to Face Games product: Sol Ring [215] [Forgotten Realms Commander] [Non-Foil]."""
    finish = "Foil" if foil else "Non-Foil"
    title = f"{name} [{number}] {f'[{extra}] ' if extra else ''}[{set_name}] [{finish}]"
    sku = f"SIN-MTG-{code}-{number}-ENG-%s-{'F' if foil else 'NF'}"
    return item(title, ("NM", sku % "NM", price, stock), ("PL", sku % "PL", round(price * 0.8, 2), False))


SOL = f2f("Sol Ring", "215", "Forgotten Realms Commander", "AFC", 2.99)
COBRA = f2f("Lotus Cobra", "307", "Zendikar Rising", "ZNR", 9.89, extra="Showcase")     # (not at its usual address)
URBORG = f2f("Urborg, Tomb of Yawgmoth", "287", "Time Spiral Remastered", "TSR", 99.99)
CARDS = [card("Sol Ring", "AFC", "215", set_name="Forgotten Realms Commander"),
         card("Lotus Cobra", "ZNR", "307", set_name="Zendikar Rising"),
         card("Urborg, Tomb of Yawgmoth", "TSR", "287", set_name="Time Spiral Remastered")]
K_SOL, K_COBRA, K_URBORG = "Sol Ring|AFC|215|0", "Lotus Cobra|ZNR|307|0", "Urborg, Tomb of Yawgmoth|TSR|287|0"
FTF = "Face to Face Games"


def world(**kw) -> World:
    return World(CARDS, f2f=[item(**p) if False else json.loads(json.dumps(p)) for p in (SOL, COBRA, URBORG)], **kw)


@pytest.fixture
def few(monkeypatch):
    """A store with more of your cards than fit in one request: its list of changes is followed."""
    monkeypatch.setattr(price_watch, "SIZES", {"f2f": 2})
    monkeypatch.setattr(price_watch, "SIZE_ELSE", 2)


# --- Finding the cards --------------------------------------------------------------------------------

def test_new_cards_get_their_price_in_minutes():
    w = world()
    w.run(60)
    assert w.price(K_SOL) == (2.99, 1, FTF) and w.price(K_URBORG) == (99.99, 1, FTF)
    assert w.price(K_COBRA) == (9.89, 1, FTF)        # not at its usual address: found by searching
    st = w.watch.status()
    assert st["on"] and st["cards"] == st["priced"] == 3 and not st["waiting"]
    # The usual addresses were asked for in one request, not one a card.
    assert w.stores.calls[0] == ("f2f", "many") and w.stores.asked("f2f", "many") == 1


def test_a_card_added_later_is_priced_at_the_next_look():
    w = World(CARDS[:1], f2f=[dict(SOL), dict(URBORG)])
    w.run(30)
    assert w.price(K_URBORG) is None
    w.cards.append(CARDS[2])
    w.run(price_watch.SYNC_EVERY + 30)
    assert w.price(K_URBORG) == (99.99, 1, FTF)
    w.cards.pop()                                    # ... and one that left is let go
    w.run(price_watch.SYNC_EVERY + 30)
    assert K_URBORG not in w.watch.entries


# --- Following what the stores change -----------------------------------------------------------------

def test_a_stores_change_reaches_the_collection_within_minutes(few):
    w = world()
    w.run(200)
    before = w.stores.asked("f2f")
    w.stores.set("f2f", URBORG["handle"], price=89.99)       # a sale starts
    w.run(price_watch.FEED_EVERY + 30)
    assert w.price(K_URBORG) == (89.99, 1, FTF)
    assert w.price(K_SOL) == (2.99, 1, FTF)
    # It took a look at the store's list of changes or two, and one read of that one product.
    assert w.stores.asked("f2f") - before <= 3
    change = w.watch.status()["recent"][0]
    assert (change["key"], change["was"], change["now"]) == (K_URBORG, 99.99, 89.99)


def test_a_card_that_sells_out_says_so(few):
    w = world()
    w.run(200)
    w.stores.set("f2f", SOL["handle"], stock=False)
    w.run(price_watch.FEED_EVERY + 30)
    assert w.price(K_SOL) == (2.99, 0, FTF)


def test_every_card_is_read_again_within_the_hour_whatever_the_list_says(few):
    w = world()
    w.run(price_watch.PASS_EVERY + 200)
    w.stores.set("f2f", URBORG["handle"], price=79.99, announce=False)    # the store's list misses this one
    w.run(price_watch.PASS_EVERY)
    assert w.price(K_URBORG) == (79.99, 1, FTF)
    w.run(price_watch.FEED_EVERY * 2)
    st = w.watch.status()
    assert st["missed"] == 1 and st["announced"] == 0    # ... and the watcher counted that the list missed it
    w.stores.set("f2f", SOL["handle"], price=3.25)       # one the list does say, a moment before the hourly read
    w.watch._read("f2f", [K_SOL], hot=False)
    w.run(price_watch.FEED_EVERY * 2)
    st = w.watch.status()
    assert w.price(K_SOL) == (3.25, 1, FTF) and st["missed"] == 1 and st["announced"] == 1


def test_no_card_waits_longer_than_the_hour_and_a_pause_is_caught_up_at_once(few):
    names = [f"Goblin {chr(65 + i)}" for i in range(12)]
    goods = [f2f(n, str(i + 1), "Forgotten Realms Commander", "AFC", 1.0 + i) for i, n in enumerate(names)]
    w = World([card(n, "AFC", str(i + 1), set_name="Forgotten Realms Commander") for i, n in enumerate(names)], f2f=goods)
    w.run(120)

    def oldest():
        return w.now - min(e.seen for e in w.watch.entries.values())
    assert w.watch.status()["priced"] == 12
    worst, before = 0.0, w.stores.asked("f2f", "many")
    for _ in range(3 * 3600 // 30):
        w.run(30)
        worst = max(worst, oldest())
    assert worst <= price_watch.PASS_EVERY + 120     # two cards a request here: six requests an hour, evenly
    assert w.scanner.vault.line() in ("Canadian store prices, every card checked in the last hour",
                                      f"Canadian store prices, every card checked in the last {round(oldest() / 60) + 1} minutes")
    assert 16 <= w.stores.asked("f2f", "many") - before <= 20
    w.weekly.job, w.weekly.printing_check = "prices", True       # a full price check runs: the watcher stands by
    w.run(2 * 3600, tick=60)
    assert oldest() > 2 * 3600
    w.weekly.job = None
    w.run(120)
    assert oldest() <= 150                           # every card was read again right away, not over the next hour


def test_cards_waiting_for_a_search_dont_hold_up_the_hourly_read(monkeypatch):
    monkeypatch.setattr(price_watch, "SIZES", {"f2f": 8})
    monkeypatch.setattr(price_watch, "PASS_EVERY", 60)           # (an "hour" of one minute)
    usual = [f"Goblin {chr(65 + i)}" for i in range(12)]
    odd = [f"Zombie {chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(40)]      # not at their usual address
    goods = [f2f(n, str(i + 1), "Forgotten Realms Commander", "AFC", 2.0) for i, n in enumerate(usual)]
    goods += [f2f(n, str(i + 101), "Forgotten Realms Commander", "AFC", 3.0, extra="Showcase") for i, n in enumerate(odd)]
    cards = [card(n, "AFC", str(i + 1), set_name="Forgotten Realms Commander") for i, n in enumerate(usual)]
    cards += [card(n, "AFC", str(i + 101), set_name="Forgotten Realms Commander") for i, n in enumerate(odd)]
    w = World(cards, f2f=goods)
    worst = 0.0
    for _ in range(80):
        w.run(3)
        seen = [e.seen for e in w.watch.entries.values() if e.store and not e.guess and e.seen]
        worst = max(worst, w.now - min(seen)) if seen else worst
    st = w.watch.status()
    assert st["priced"] == 52 and not st["waiting"]          # forty searches, one after the other ...
    assert worst <= 75                                       # ... and no card's price waited longer than its "hour"


def test_a_store_with_few_of_your_cards_is_read_directly():
    w = world()
    w.run(200)
    w.stores.set("f2f", SOL["handle"], price=3.49)
    w.run(price_watch.FEW_EVERY + 30)
    assert w.price(K_SOL) == (3.49, 1, FTF)
    assert w.stores.asked("f2f", "changed") == 0    # reading three products is one request already


def test_the_watcher_catches_up_after_being_away(few):
    w = world()
    w.run(200)
    host = ca_prices.STORES["f2f"][1]
    w.now += 6 * 3600                                # the server was off for six hours ...
    w.stores.set("f2f", URBORG["handle"], price=109.99, announce=False)
    w.stores.changes[host] += [(f"other-{i}", stamp(w.now - i)) for i in range(price_watch.FEED_PAGES * 250 + 10)]
    w.run(120)                                       # ... and the store's list can't say what it missed:
    assert w.price(K_URBORG) == (109.99, 1, FTF)     # every card is read again right away


# --- When a page doesn't settle it --------------------------------------------------------------------

def test_a_price_is_only_dropped_after_two_searches_found_nothing(few):
    w = world()
    w.run(200)
    host = ca_prices.STORES["f2f"][1]
    w.stores.cat[host] = [p for p in w.stores.cat[host] if p["handle"] != URBORG["handle"]]   # delisted
    while not w.watch.entries[K_URBORG].miss:
        w.run(30)
    assert w.price(K_URBORG) == (99.99, 1, FTF)      # one search found nothing: not enough to drop a price
    w.run(price_watch.RETRY - 60)
    assert w.price(K_URBORG) == (99.99, 1, FTF)
    w.run(120)
    assert w.price(K_URBORG) is None
    assert w.watch.status()["recent"][0]["now"] is None
    w.stores.add("f2f", dict(URBORG))                # listed again: found within minutes
    w.run(price_watch.FEW_EVERY + 60)
    assert w.price(K_URBORG) == (99.99, 1, FTF)


def test_a_product_that_became_another_printing_is_never_trusted(few):
    w = world()
    w.run(200)
    host = ca_prices.STORES["f2f"][1]
    product = next(p for p in w.stores.cat[host] if p["handle"] == SOL["handle"])
    product["title"] = "Sol Ring [215] [Forgotten Realms Commander] [Foil]"      # the same address, now the foil
    for v in product["variants"]:
        v["sku"], v["price"] = v["sku"].replace("-NF", "-F"), 45.0
    w.stores.changes[host].append((SOL["handle"], stamp(w.now)))
    w.run(price_watch.FEED_EVERY + price_watch.RETRY + 120)
    assert w.price(K_SOL) is None                    # never the foil's $45 for a non-foil card


def test_a_card_moves_to_the_first_store_when_it_starts_listing_it(few):
    hob = item("Sol Ring (AFC-215)", ("NM", "MTG-AFC-215-1", 4.25, True))
    w = World(CARDS[:1], f2f=[], hob=[hob])
    w.run(120)
    assert w.price(K_SOL) == (4.25, 1, "Hobbiesville")
    w.stores.add("f2f", dict(SOL))
    w.run(price_watch.FEW_EVERY + 60)
    assert w.price(K_SOL) == (2.99, 1, FTF)


def test_a_card_no_store_lists_is_searched_again_later():
    w = World(CARDS[:1], f2f=[])
    w.run(120)
    assert w.price(K_SOL) is None and w.watch.status()["priced"] == 0
    w.stores.cat[ca_prices.STORES["f2f"][1]].append(dict(SOL))
    w.run(price_watch.SEARCH_EVERY + 120, tick=60)
    assert w.price(K_SOL) == (2.99, 1, FTF)


def test_the_watcher_says_which_cards_it_found_at_no_store(few):
    """The sorter's Pi is told (server_prices.py), so it needn't ask the stores about them
    itself, and doesn't price them with an older row of its own."""
    w = world()
    assert w.watch.unlisted() == []                  # nothing searched for yet: nothing is known
    w.run(200)
    assert w.watch.unlisted() == []
    host = ca_prices.STORES["f2f"][1]
    w.stores.cat[host] = [p for p in w.stores.cat[host] if p["handle"] != URBORG["handle"]]   # delisted
    while not w.watch.entries[K_URBORG].miss:
        w.run(30)
    assert w.watch.unlisted() == []                  # one search found nothing: its price is still shown
    w.run(price_watch.RETRY + 60)
    assert w.price(K_URBORG) is None and w.watch.unlisted() == [K_URBORG]
    w.stores.add("f2f", dict(URBORG))                # listed again
    w.run(price_watch.FEW_EVERY + 60)
    assert w.watch.unlisted() == []


def test_the_watcher_says_whether_a_cards_price_is_in_its_hands(few):
    """The sorter asks before it looks a card up at the stores itself (price_now.py)."""
    w = world()
    assert not w.watch.settled(K_SOL)                # it hasn't started
    w.run(200)
    assert w.watch.settled(K_SOL) and w.watch.settled(K_COBRA)
    assert not w.watch.settled("Black Lotus|LEA|232|0")      # not a card it looks after
    host = ca_prices.STORES["f2f"][1]
    w.stores.cat[host] = [p for p in w.stores.cat[host] if p["handle"] != URBORG["handle"]]   # delisted
    while not w.watch.entries[K_URBORG].miss:
        w.run(30)
    assert not w.watch.settled(K_URBORG)             # it is being asked about again
    w.run(price_watch.RETRY + 60)
    assert w.watch.settled(K_URBORG)                 # found at no store: that is settled too
    w.stores.down.add(host)                          # the watcher can't keep up: nothing is in its hands
    w.run(price_watch.BEHIND + 1800, tick=60)
    assert not w.watch.settled(K_SOL)


def test_a_sold_out_card_keeps_its_price_when_the_stores_search_hides_it(monkeypatch):
    monkeypatch.setattr(price_watch, "SEARCH_ALL_EVERY", 2 * 3600)
    w = world()
    w.run(60)
    assert w.watch.entries[K_COBRA].handle == COBRA["handle"]      # found by searching: searched again now and then
    w.stores.set("f2f", COBRA["handle"], stock=False)
    w.stores.hidden.add(COBRA["handle"])             # Face to Face Games' search hides what is sold out
    searches = w.stores.asked("f2f", "search")
    w.run(3 * 3600, tick=30)
    assert w.stores.asked("f2f", "search") > searches                # it was searched for, and not found ...
    assert w.price(K_COBRA) == (9.89, 0, FTF)        # ... but its own page still shows it: the price stays
    assert not w.watch.entries[K_COBRA].search and w.watch.status()["waiting"] == 0
    host = ca_prices.STORES["f2f"][1]
    w.stores.cat[host] = [p for p in w.stores.cat[host] if p["handle"] != COBRA["handle"]]     # really gone now
    w.run(price_watch.FEW_EVERY + price_watch.RETRY + 300, tick=30)
    assert w.price(K_COBRA) is None


def test_a_search_a_store_didnt_answer_leaves_the_price_and_keeps_reading_it():
    hob = item("Sol Ring (AFC-215)", ("NM", "MTG-AFC-215-1", 4.25, True))
    w = World(CARDS[:1], f2f=[], hob=[hob])
    w.run(120)
    assert w.price(K_SOL) == (4.25, 1, "Hobbiesville")
    w.stores.down.add(ca_prices.STORES["f2f"][1])    # the first store stops answering ...
    e = w.watch.entries[K_SOL]
    w.watch._search(K_SOL, w.watch.wants[K_SOL])     # ... and the card's search, twice a day, comes round
    assert (e.fails, e.retry) == (1, w.now + price_watch.RETRY) and not e.lost
    assert w.price(K_SOL) == (4.25, 1, "Hobbiesville")
    w.stores.set("hob", hob["handle"], price=4.75)
    w.run(price_watch.FEW_EVERY + 60)
    assert w.price(K_SOL) == (4.75, 1, "Hobbiesville")     # its page at Hobbiesville is still read
    w.watch._search(K_SOL, w.watch.wants[K_SOL])
    assert (e.fails, e.retry) == (2, w.now + 2 * price_watch.RETRY)     # asked again after longer and longer
    before = w.stores.asked("f2f")
    w.run(6 * 3600, tick=60)
    assert w.stores.asked("f2f") - before <= 30      # a store that's down isn't asked every two seconds all day
    w.stores.down.clear()
    w.stores.add("f2f", dict(SOL))
    w.run(2 * 3600, tick=30)
    assert w.price(K_SOL) == (2.99, 1, FTF) and not w.watch.entries[K_SOL].fails


def test_a_store_that_is_down_doesnt_hold_up_the_others():
    hob = item("Arcane Signet (AFC-197)", ("NM", "MTG-AFC-197-1", 1.25, True))
    signet = card("Arcane Signet", "AFC", "197", set_name="Forgotten Realms Commander")
    w = World(CARDS[:1], f2f=[dict(SOL), json.loads(json.dumps(COBRA))], hob=[hob])
    w.stores.down.add(ca_prices.STORES["hob"][1])
    w.cards.append(signet)                           # only Hobbiesville lists it, and Hobbiesville is down
    w.run(3600, tick=10)
    assert w.price("Arcane Signet|AFC|197|0") is None and w.watch.entries["Arcane Signet|AFC|197|0"].fails
    assert w.watch.status()["slow"] == ["Hobbiesville"]
    w.watch.gap["hob"], w.watch.free_at["hob"] = price_watch.MAX_GAP, w.now + price_watch.MAX_GAP
    w.cards.append(CARDS[1])                         # a new card that has to be searched for
    w.run(price_watch.SYNC_EVERY + 60)
    assert w.price(K_COBRA) == (9.89, 1, FTF)        # it didn't wait for Hobbiesville's turn
    w.stores.down.clear()
    w.run(3 * 3600, tick=30)
    assert w.price("Arcane Signet|AFC|197|0") == (1.25, 1, "Hobbiesville")


def test_a_price_stays_when_its_own_store_is_the_one_not_answering():
    hob = item("Sol Ring (AFC-215)", ("NM", "MTG-AFC-215-1", 4.25, True))
    w = World(CARDS[:1], f2f=[], hob=[hob])
    w.run(120)
    e = w.watch.entries[K_SOL]
    e.store, e.handle = "cb", "sol-ring-afc"         # (as if Card Brawlers, asked before Hobbiesville, had it)
    w.scanner.vault.by_printing[K_SOL] = [3.5, 1, "Card Brawlers", "2026-12-01"]
    ca_prices.remember_many({K_SOL: [3.5, 1, "Card Brawlers", "2026-12-01"]})
    w.watch.gap["cb"], w.watch.free_at["cb"] = price_watch.MAX_GAP, w.now + 600      # Card Brawlers isn't answering
    w.watch._search(K_SOL, w.watch.wants[K_SOL])
    assert w.price(K_SOL) == (3.5, 1, "Card Brawlers") and e.fails == 1       # not Hobbiesville's, for now


# --- Being a good guest -------------------------------------------------------------------------------

def test_only_the_stores_api_is_asked_never_their_pages():
    w = world()
    w.stores.broken = 2                              # the API has a bad moment
    w.run(price_watch.RETRY * 4, tick=5)
    assert not w.stores.old                          # ... and the watcher doesn't go and read the web pages instead
    assert w.price(K_SOL) == (2.99, 1, FTF) and w.price(K_COBRA) == (9.89, 1, FTF)
    assert w.watch.status()["refused_today"] >= 1


def test_every_request_is_counted():
    w = world()
    w.run(60)
    assert w.watch.status()["requests_today"] == {"f2f": w.stores.asked("f2f")}
    assert w.stores.asked("f2f") >= 3                # one for the three addresses, and Lotus Cobra's search


def test_a_store_that_stops_answering_is_asked_less_and_less_and_prices_stay(few):
    w = world()
    w.run(200)
    host = ca_prices.STORES["f2f"][1]
    w.stores.down.add(host)
    before = w.stores.asked("f2f")
    w.run(3600)
    asked = w.stores.asked("f2f") - before
    assert asked < 25                                # not once every two seconds for an hour
    assert w.price(K_URBORG) == (99.99, 1, FTF) and w.price(K_SOL) == (2.99, 1, FTF)
    assert w.watch.status()["slow"] == [FTF]
    w.stores.down.clear()
    w.stores.set("f2f", URBORG["handle"], price=94.99)
    w.run(price_watch.MAX_GAP + 600)
    assert w.price(K_URBORG) == (94.99, 1, FTF)      # back to work once the store answers again
    assert not w.watch.status()["slow"]


def test_never_two_requests_to_one_store_closer_than_the_gap(few):
    w = world()
    times = []
    real = w.stores.__call__
    w.watch.shop._post = lambda url, body: (times.append((url, w.now)), real(url, body))[1]
    w.run(900, tick=0.5)
    host = ca_prices.STORES["f2f"][1]
    mine = [t for url, t in times if url.startswith(host)]
    # (one search asks a store a few things in a row; between any two steps there is the gap)
    steps = sorted(set(mine))
    assert all(b - a >= price_watch.GAP for a, b in zip(steps, steps[1:]))


def test_a_question_the_store_finds_too_big_is_asked_in_halves():
    w = world()
    w.stores.most = 1
    w.run(300)
    assert w.price(K_SOL) == (2.99, 1, FTF) and w.price(K_URBORG) == (99.99, 1, FTF)
    assert w.watch.batch["f2f"] == 1 and not w.watch.status()["slow"]      # (not taken for "too many requests")


def test_it_stands_by_while_the_full_price_check_runs():
    w = world()
    w.weekly.job, w.weekly.printing_check = "prices", True
    w.run(120)
    assert not w.stores.calls and w.watch.status()["state"] == "waiting"
    w.weekly.printing_check = False                  # a check of the names only: the watcher keeps going
    w.run(60)
    assert w.price(K_SOL) == (2.99, 1, FTF)


def test_it_waits_for_prices_found_under_todays_rules():
    w = world()
    ca_prices.save({"rules": exact.RULES - 1, "prices": {}, "printings": {}})
    w.watch.ready = False
    w.run(120)
    assert not w.stores.calls and w.watch.status()["state"] == "waiting"


def test_check_prices_now_reads_every_card_again(few):
    w = world()
    w.run(200)
    w.stores.set("f2f", URBORG["handle"], price=120.0, announce=False)
    w.watch.read_all()
    w.run(30)
    assert w.price(K_URBORG) == (120.0, 1, FTF)


# --- What it remembers --------------------------------------------------------------------------------

def test_a_restart_carries_on_where_it_was(few):
    w = world()
    w.run(200)
    w.watch.save()
    calls = len(w.stores.calls)
    w.watch = w.new_watch()
    assert w.watch.entries[K_COBRA].handle == COBRA["handle"]
    w.run(60)
    assert w.stores.asked("f2f", "search") == 1      # nothing is searched for again
    assert len(w.stores.calls) - calls <= 3
    data = json.loads(price_watch.state_file().read_text())
    data["rules"] = exact.RULES - 1                  # found with older matching rules: all looked for again
    price_watch.state_file().write_text(json.dumps(data))
    assert not price_watch.Watch(w.scanner, w.weekly, shop=w.stores.shop()).entries


def test_what_it_finds_is_saved_soon_while_it_finds_a_lot(monkeypatch):
    w = world()
    w.run(240)
    assert not price_watch.state_file().exists()     # three cards: saved with the half-hourly notes
    monkeypatch.setattr(price_watch, "SAVE_SOON", (2, 30))
    w = world()
    w.run(240)
    assert len(json.loads(price_watch.state_file().read_text())["keys"]) == 3


def test_a_price_seen_again_on_a_new_day_gets_that_day():
    day = time.strftime("%Y-%m-%d", time.localtime(T0))
    w = world(saved={K_SOL: [2.99, 1, FTF, "2026-12-01"]})
    w.run(price_watch.DAY_SAVE_EVERY + 60)
    assert ca_prices.load()["printings"][K_SOL] == [2.99, 1, FTF, day]
    assert w.watch.status()["changes"] == 0          # the same price: not a change


def test_the_pages_say_how_fresh_the_prices_are():
    w = world()
    assert w.scanner.vault.line() == "Canadian store prices, Dec 1, 2026"
    w.run(120)
    assert w.scanner.vault.line() == "Canadian store prices, every card checked in the last 3 minutes"
    rows = {r["key"]: r for r in w.weekly.auto()}
    assert rows["watch"]["state"] == "ok" and "3 cards watched" in rows["watch"]["note"] and "valuable" not in rows
    w.watch.offline = True
    w.run(60)
    assert w.scanner.vault.line() == "Canadian store prices, Dec 1, 2026"
    assert "valuable" in {r["key"] for r in w.weekly.auto()}


def test_a_price_from_before_that_isnt_read_yet_is_not_called_fresh():
    w = world(saved={K_COBRA: [9.5, 1, FTF, "2027-01-10"]})      # found five days before the tests' clock
    w.watch.step()                                   # the usual addresses are read; Lotus Cobra still has to be searched for
    assert w.watch.status()["waiting"] == 1 and w.price(K_COBRA) == (9.5, 1, FTF)
    assert w.scanner.vault.line() == "Canadian store prices, some not checked for 5 days"
    w.run(60)
    assert w.price(K_COBRA) == (9.89, 1, FTF)
    assert w.scanner.vault.line() == "Canadian store prices, every card checked in the last 2 minutes"


def test_the_collections_value_is_noted_again_after_a_change(few):
    w = world()
    w.run(200)
    w.watch._snapshot(w.now)
    first = w.snapshots
    w.stores.set("f2f", URBORG["handle"], price=89.99)
    w.run(price_watch.FEED_EVERY + 30)
    w.now += price_watch.SNAPSHOT_EVERY
    w.watch._snapshot(w.now)
    w.watch._snapshot(w.now + 5)
    assert w.snapshots == first + 1


# --- What a printing is -------------------------------------------------------------------------------

class Live:
    """Scryfall, for the few things the watcher asks it."""

    def __init__(self, cards: dict):
        self.cards = cards

    def cached_count(self): return len(self.cards)
    def finishes(self, card_id): return (self.cards.get(card_id) or {}).get("finishes")
    def language(self, card_id): return (self.cards.get(card_id) or {}).get("lang")
    def finishes_at(self, set_code, number): return ()


def test_a_card_that_only_exists_in_japanese_is_priced_as_the_stores_japanese_product():
    swamp = item("Swamp - Japanese [298] [Full Art] [Kamigawa: Neon Dynasty] [Foil]",
                 ("NM", "SIN-MTG-NEO-298-JPN-NM-F", 9.99, True), ("PL", "SIN-MTG-NEO-298-JPN-PL-F", 5.99, True))
    cards = [card("Swamp", "NEO", "298", True, "Kamigawa: Neon Dynasty", "s1")]
    w = World(cards, live=Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "ja"}}), f2f=[swamp])
    w.run(120)
    assert w.price("Swamp|NEO|298|1") == (9.99, 1, FTF)
    # Without Scryfall saying so, a Japanese product is never an English card's price.
    w = World(cards, live=Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}}), f2f=[swamp])
    w.run(120)
    assert w.price("Swamp|NEO|298|1") is None


def test_a_foil_only_card_saved_as_non_foil_keeps_its_price_while_scryfall_is_away():
    foil = f2f("Karazikar, the Eye Tyrant", "49", "Forgotten Realms Commander", "AFC", 12.74, foil=True)
    cards = [card("Karazikar, the Eye Tyrant", "AFC", "49", False, "Forgotten Realms Commander", "k1")]
    key = "Karazikar, the Eye Tyrant|AFC|49|0"
    w = World(cards, live=Live({"k1": {"finishes": ["foil"], "lang": "en"}}), f2f=[foil])
    w.run(120)
    assert w.price(key) == (12.74, 1, FTF)           # the card only comes in foil: the foil's price
    w.watch.save()
    w.scanner.live = Live({})                        # after a restart Scryfall hasn't answered yet
    w.watch = w.new_watch()
    w.run(price_watch.PASS_EVERY + price_watch.RETRY * 2 + 300, tick=20)
    assert w.price(key) == (12.74, 1, FTF)


def test_what_scryfall_said_about_a_star_number_is_kept_over_a_restart():
    wh = "Warhammer 40,000 Commander"
    surge = item(f"Cryptothrall [155] [{wh}] [Surge Foil]", ("NM", "SIN-MTG-40K-155-ENG-NM-SF", 69.99, True))
    plain = item(f"Cryptothrall [155] [{wh}] [Non-Foil]", ("NM", "SIN-MTG-40K-155-ENG-NM-NF", 0.99, True))
    key = "Cryptothrall|40K|155★|1"
    live = Live({"c1": {"finishes": ["foil"], "lang": "en"}})
    live.finishes_at = lambda set_code, number: ("nonfoil",)     # 155 without the star only comes in non-foil
    w = World([card("Cryptothrall", "40K", "155★", True, wh, "c1")], live=live, f2f=[surge, plain])
    w.run(120)
    assert w.price(key) == (69.99, 1, FTF)
    w.watch.save()
    live.finishes_at = lambda set_code, number: None             # after a restart Scryfall doesn't answer
    w.watch = w.new_watch()
    w.run(price_watch.PASS_EVERY + price_watch.RETRY * 2 + 300, tick=20)
    assert w.watch.wants[key].base_finishes == ("nonfoil",) and w.price(key) == (69.99, 1, FTF)


KARAZIKAR = "Karazikar, the Eye Tyrant|AFC|49|0"


def karazikar_world(live, listed=True, **kw) -> World:
    """A foil-only card saved with Foil off, with a store price from before. Scryfall (which
    knows it only comes in foil) has answered about other cards, not yet about this one."""
    foil = f2f("Karazikar, the Eye Tyrant", "49", "Forgotten Realms Commander", "AFC", 12.74, foil=True)
    cards = [card("Karazikar, the Eye Tyrant", "AFC", "49", False, "Forgotten Realms Commander", "k1"),
             card("Sol Ring", "AFC", "215", set_name="Forgotten Realms Commander", card_id="s1")]
    return World(cards, saved={KARAZIKAR: [11.99, 1, FTF, "2026-12-01"]}, live=live,
                 f2f=[json.loads(json.dumps(p)) for p in ([foil, SOL] if listed else [SOL])], **kw)


def test_a_price_isnt_dropped_while_scryfall_hasnt_said_what_the_printing_is():
    live = Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}})
    w = karazikar_world(live)
    w.run(price_watch.RETRY * 3, tick=20)            # searches for a non-foil copy find nothing, twice
    assert w.price(KARAZIKAR) == (11.99, 1, FTF)     # ... which proves nothing yet: the price from before stays
    assert "not checked for" in w.scanner.vault.line()       # (and the pages don't call it fresh)
    live.cards["k1"] = {"finishes": ["foil"], "lang": "en"}  # Scryfall says: it only comes in foil
    w.run(price_watch.SYNC_EVERY + 120)
    assert w.price(KARAZIKAR) == (12.74, 1, FTF)


def test_once_scryfall_has_said_what_it_is_a_card_no_store_lists_loses_its_old_price():
    live = Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}})
    w = karazikar_world(live, listed=False)
    w.run(price_watch.RETRY * 3, tick=20)
    assert w.price(KARAZIKAR) == (11.99, 1, FTF)
    live.cards["k1"] = {"finishes": ["nonfoil", "foil"], "lang": "en"}    # it does come in non-foil: looked for rightly
    w.run(price_watch.SYNC_EVERY + price_watch.RETRY * 2 + 300, tick=20)
    assert w.price(KARAZIKAR) is None                # two searches that count, ten minutes apart


def test_a_card_scryfall_never_describes_follows_the_usual_rule_after_a_day():
    w = karazikar_world(Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}}), listed=False)
    w.run(price_watch.UNSURE_FOR - 3600, tick=60)
    assert w.price(KARAZIKAR) == (11.99, 1, FTF)
    w.run(3600 + price_watch.SEARCH_EVERY + price_watch.RETRY * 2 + 600, tick=60)
    assert w.price(KARAZIKAR) is None


def test_the_day_scryfall_gets_isnt_counted_again_from_the_start_at_a_restart():
    w = karazikar_world(Live({"s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}}), listed=False)
    w.run(price_watch.UNSURE_FOR - 3600, tick=60)
    assert w.price(KARAZIKAR) == (11.99, 1, FTF)
    w.watch.save()
    w.watch = w.new_watch()                          # the app restarts (it does at every update)
    w.run(3600 + price_watch.SEARCH_EVERY + price_watch.RETRY * 2 + 600, tick=60)
    assert w.price(KARAZIKAR) is None


def test_a_restart_doesnt_search_again_for_the_cards_no_store_lists():
    live = Live({"k1": {"finishes": ["nonfoil", "foil"], "lang": "en"}, "s1": {"finishes": ["nonfoil", "foil"], "lang": "en"}})
    cards = [card("Karazikar, the Eye Tyrant", "AFC", "49", False, "Forgotten Realms Commander", "k1"),
             card("Sol Ring", "AFC", "215", set_name="Forgotten Realms Commander", card_id="s1")]
    w = World(cards, live=live, f2f=[json.loads(json.dumps(SOL))])
    w.run(600)                                       # Karazikar was searched for: no store lists it
    assert w.price(KARAZIKAR) is None and w.watch.entries[KARAZIKAR].found
    searches = w.stores.asked("f2f", "search")
    w.watch.save()
    known, live.cards = live.cards, {}               # after a restart Scryfall's answers aren't there yet ...
    w.watch = w.new_watch()
    w.run(120)
    live.cards = known                               # ... and two minutes later they are
    w.run(600)
    assert w.stores.asked("f2f", "search") == searches     # nothing new to ask: it is searched again at its time


def test_a_star_numbers_price_stays_while_scryfall_hasnt_said_what_the_plain_number_is():
    wh = "Warhammer 40,000 Commander"
    surge = item(f"Cryptothrall [155] [{wh}] [Surge Foil]", ("NM", "SIN-MTG-40K-155-ENG-NM-SF", 69.99, True))
    plain = item(f"Cryptothrall [155] [{wh}] [Non-Foil]", ("NM", "SIN-MTG-40K-155-ENG-NM-NF", 0.99, True))
    key = "Cryptothrall|40K|155★|1"
    live = Live({"c1": {"finishes": ["foil"], "lang": "en"}})
    live.finishes_at = lambda set_code, number: None             # Scryfall doesn't answer about number 155
    w = World([card("Cryptothrall", "40K", "155★", True, wh, "c1")], saved={key: [64.99, 1, FTF, "2026-12-01"]},
              live=live, f2f=[surge, plain])
    w.run(price_watch.RETRY * 3, tick=20)
    assert w.price(key) == (64.99, 1, FTF)           # which copy is the ★ card's can't be told yet: nothing is dropped
    live.finishes_at = lambda set_code, number: ("nonfoil",)     # 155 without the star only comes in non-foil
    w.run(price_watch.RETRY + price_watch.SYNC_EVERY + 300, tick=20)
    assert w.price(key) == (69.99, 1, FTF)


# --- The weekly check, with the watcher at work -------------------------------------------------------

def test_the_weekly_check_leaves_the_printings_to_the_watcher():
    w = world()
    w.run(120)
    assert w.watch.fresh()
    names = ["Sol Ring"]
    data = ca_prices.check(names, None, shop=w.stores.shop())
    assert data["printings"][K_URBORG][:3] == [99.99, 1, FTF] and "Sol Ring" in data["prices"]
    assert ca_prices.printings_of(ca_prices.load()).keys() == {K_SOL, K_COBRA, K_URBORG}


def test_the_daily_checks_come_back_when_the_watcher_cant_keep_up(few):
    w = world()
    w.run(200)
    assert w.watch.fresh()
    w.stores.down.add(ca_prices.STORES["f2f"][1])
    w.run(price_watch.BEHIND - 1800, tick=60)
    assert w.watch.fresh()                           # a store that's away for a few hours: still the watcher's job
    w.run(3600, tick=60)
    assert not w.watch.fresh()                       # six hours: the weekly and daily checks do theirs again
    assert "valuable" in {r["key"] for r in w.weekly.auto()}
    assert w.scanner.vault.line() == "Canadian store prices, some not checked for 7 hours"
    w.stores.down.clear()
    w.run(price_watch.MAX_GAP + 600, tick=30)
    assert w.watch.fresh()


def test_the_weekly_check_forgets_the_prices_of_cards_nobody_owns_any_more():
    gone = "Black Lotus|LEA|232|0"
    w = world(saved={gone: [99999.0, 1, FTF, "2026-12-01"]})
    w.run(120)
    kept = ca_prices.check(["Sol Ring"], None, shop=w.stores.shop())
    assert gone in kept["printings"]                 # (not told who owns what: nothing is dropped)
    data = ca_prices.check(["Sol Ring"], None, shop=w.stores.shop(), owned={K_SOL, K_COBRA, K_URBORG})
    assert data["printings"].keys() == {K_SOL, K_COBRA, K_URBORG}


def test_the_daily_checks_are_only_due_without_the_watcher(monkeypatch):
    w = world()
    (config.DATA_DIR / "carddb.json").write_text("{}")
    monkeypatch.setattr(vault.carddb, "db_file", lambda: config.DATA_DIR / "carddb.json")
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 2 * 86400))
    ca_prices.save({"prices": {"Sol Ring": {}}, "checked": old, "rules": exact.RULES,
                    "printings": {K_SOL: [2.99, 1, FTF, "2026-12-01"]}})
    w.weekly._new_printings = lambda rows, saved: ["x"]
    assert w.weekly.due() == "valuable"              # the watcher hasn't started
    w.run(60)
    assert w.watch.fresh() and w.weekly.due() is None
    w.now += 600                                     # ... or stopped
    assert not w.watch.fresh() and w.weekly.due() == "valuable"


def test_a_sorter_that_has_the_sites_prices_leaves_the_stores_to_the_site(monkeypatch):
    """The Pi's own daily checks asked the stores about the cards the site already reads all
    day, from the same internet connection. With the site's prices at hand they rest."""
    from mtgscanner import server_prices
    monkeypatch.delenv("MTG_MACHINE_URL", raising=False)
    server_prices.forget()
    w = world()
    (config.DATA_DIR / "carddb.json").write_text("{}")
    monkeypatch.setattr(vault.carddb, "db_file", lambda: config.DATA_DIR / "carddb.json")
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 2 * 86400))
    ca_prices.save({"prices": {"Sol Ring": {}}, "checked": old, "rules": exact.RULES,
                    "printings": {K_SOL: [2.99, 1, FTF, "2026-12-01"]}})
    w.weekly._new_printings = lambda rows, saved: ["x"]
    asked = []
    monkeypatch.setattr(vault.ca_prices, "check", lambda names, keys, **kw: asked.append(keys) or {"prices": {}})
    assert w.weekly.due() == "valuable"              # on its own (the watcher isn't running on a sorter's Pi)
    w.weekly._prices()
    assert asked[-1] is not None                     # ... and its weekly check asks about every printing
    server_prices.take({"rules": exact.RULES, "printings": {K_SOL: [2.99, 1, FTF, "2026-12-29"]}, "none": []})
    assert w.weekly.due() is None                    # the site is in touch: its prices are the ones used
    w.weekly._prices()
    assert asked[-1] is None                         # the weekly check keeps to the card names
    real = time.time
    monkeypatch.setattr(server_prices.time, "time", lambda: real() + server_prices.LIVE_SECONDS + 60)
    assert w.weekly.due() == "valuable"              # the site gone quiet: the Pi looks after its own again
    server_prices.forget()


def test_many_prices_are_saved_in_one_go():
    ca_prices.save({"rules": exact.RULES, "prices": {}, "printings": {"a|S|1|0": [1.0, 1, FTF, "2026-12-01"]}})
    assert ca_prices.remember_many({"a|S|1|0": None, "b|S|2|0": [2.5, 0, FTF], "c|S|3|0": None}) == 2
    assert ca_prices.load()["printings"] == {"b|S|2|0": [2.5, 0, FTF, time.strftime("%Y-%m-%d")]}
    ca_prices.save({"rules": exact.RULES - 1, "prices": {}, "printings": {}})
    assert ca_prices.remember_many({"b|S|2|0": [2.5, 0, FTF]}) == 0      # waiting for a check under today's rules
