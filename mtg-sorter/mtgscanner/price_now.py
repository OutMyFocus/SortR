"""A card's store price, asked for the moment the sorter needs it.

A sort run picks a card's bin by its price a second after reading it. For a card that is in
a collection, a current store price is at hand: the price watcher reads it all day
(price_watch.py), and a sorter's Pi is sent the site's prices (server_prices.py). A card
sorted for the first time had none, so its bin was picked by Scryfall's US price in Canadian
dollars, and the store price arrived minutes later, when the card already lay in a bin.

So before the bin is chosen the run asks here (SortRun._price_first), and when nobody has a
current store price for the printing, the stores are asked right then: Face to Face Games,
then the others in their order, for this exact printing only (ca_prices.printing_offer).
What they say is kept like any price found (the price file and the scanner's prices), so
the bin, the saved card and the run's value all go by it.

No stores are asked when a current price is at hand:

* the site has spoken about the printing (it has a store price for it, or found it at no
  store) and is in touch: the sorter goes by the site, so both always say the same;
* this machine's own price watcher reads the product all day (a sorter with no server);
* a store price was found for it today (an earlier copy in this run, the scanner's look).

The stores never hold a run up. The run waits config.SORT_PRICE_SECONDS at most and then
goes by what it has (the price from before, else the estimate); an answer that comes later
is still kept, for the next copy. A store that doesn't answer two cards in a row is left
alone for five minutes, and while that store is Face to Face Games (every card is asked
about there first) nobody is asked at all, not Scryfall either: a run without internet
waits for two cards, then for one every five minutes, not for every card. Only the stores'
Storefront API is asked, one request at a time, like the watcher.

What is never done: a card doesn't lose a price over one search that found nothing (a
store's search doesn't show everything it sells), and "no store lists it" isn't believed
before Scryfall has said what the printing is (one that only comes in foil, or only in
Japanese, is another product at the store).
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late

from . import ca_prices, config, exact, region, server_prices
from .vault_prices import VaultPrices, printing_key

log = logging.getLogger(__name__)

# How long an answer stands before the stores are asked about that printing again: one no
# store lists, and one the stores (or Scryfall) didn't answer for.
AGAIN = {"none": 6 * 3600, "late": 120}
FIRST_STORE = ca_prices.STORES[ca_prices.PRINTING_STORES[0]][1]     # Face to Face Games: asked first, for every card


def new_shop(**kw) -> ca_prices.Shop:
    """The sorter's way of asking: the stores' Storefront API only, one quick try (a card is
    waiting on the bed), and a store that didn't answer twice in a row is left alone for
    five minutes."""
    return ca_prices.Shop(**{"pause": 0.1, "tries": 1, "timeout": 4, "limit": 2, "cooldown": 300,
                             "api_only": True} | kw)


class PriceNow:
    """Makes sure a current store price is at hand for a card, asking the stores if not."""

    def __init__(self, scanner, shop=None, clock=time.time):
        self.scanner, self.shop, self.clock = scanner, shop, clock
        self.lock = threading.Lock()
        self.said: dict[str, tuple[float, str]] = {}     # printing -> (when, "none" or "late")
        self.jobs: dict = {}                             # printing -> the question that is out for it
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="price-now")

    def ensure(self, card, foil: bool, wait: float | None = None) -> str:
        """Before `card` is priced: is a current store price at hand for this printing? If
        not, ask the stores, for `wait` seconds at most (config.SORT_PRICE_SECONDS).
        Returns what was done: "site" (the site's price is used), "watched" (this machine's
        watcher has it), "today" (found earlier today), "asked" (a store lists it: its price
        is kept), "none" (no store lists it), "late" (the stores didn't answer in time), or
        "" when there is nothing to ask (offline, a token, a proxy, outside Canada)."""
        wait = float(getattr(config, "SORT_PRICE_SECONDS", 0) or 0) if wait is None else wait
        scanner = self.scanner
        if wait <= 0 or scanner is None or getattr(scanner, "live", None) is None or getattr(scanner, "proxy", False):
            return ""
        name, set_code, number = card.name, (card.set_code or "").upper(), str(card.collector_number or "")
        if not (name and set_code and number) or ca_prices.token_set(set_code):
            return ""
        if region.current()["market"] != region.CANADA:
            return ""
        key = printing_key(name, set_code, number, foil)
        if server_prices.known(key):
            return "site"
        vault = getattr(scanner, "vault", None)
        watch = getattr(vault, "watch", None)
        if watch is not None and watch.settled(key):
            return "watched"
        own = vault.by_printing.get(key) if vault is not None else None
        row = server_prices.pick(key, own)
        if isinstance(row, list) and len(row) > 3 and row[3] == time.strftime("%Y-%m-%d"):
            return "today"
        now = self.clock()
        with self.lock:
            said = self.said.get(key)
            if said and now - said[0] < AGAIN[said[1]]:
                return said[1]
            job = self.jobs.get(key)
            if job is None:
                if self.shop is not None and self.shop.resting(FIRST_STORE):
                    return "late"       # it didn't answer two cards in a row: nobody is asked just now
                job = self.jobs[key] = self.pool.submit(self._ask, key, card)
        try:
            return job.result(timeout=wait)
        except Late:
            return "late"       # (the answer is still kept when it comes: _ask)

    def _ask(self, key: str, card) -> str:
        try:
            how = self._look_up(key, card)
        except Exception:       # one odd product never stops a run
            log.exception("Asking the stores about %s failed", key)
            how = "late"
        with self.lock:
            self.jobs.pop(key, None)
            if how in AGAIN:
                self.said[key] = (self.clock(), how)
                if len(self.said) > 5000:
                    self.said = dict(sorted(self.said.items(), key=lambda kv: kv[1][0])[-2500:])
            else:
                self.said.pop(key, None)
        return how

    def _look_up(self, key: str, card) -> str:
        live = self.scanner.live
        # What the printing is: only in foil? Only in Japanese? The camera has usually had
        # Scryfall asked by now; if not, it is asked here.
        made = live.finishes(card.id)
        if made is None and hasattr(live, "card_json"):
            live.card_json(card.id)
            made = live.finishes(card.id)
        japanese = live.language(card.id) == "ja" if hasattr(live, "language") else False
        number, base = str(card.collector_number), None
        if "★" in number and hasattr(live, "finishes_at"):
            base = live.finishes_at(card.set_code, number.replace("★", ""))
        if self.shop is None:
            self.shop = new_shop()
        got = ca_prices.printing_offer(self.shop, key, card.set_name or "", base, made, japanese)
        if got is ca_prices.FAILED:
            return "late"
        if not got:
            # Not described by Scryfall yet: it may have been looked for as the wrong product.
            return "none" if made is not None and ("★" not in number or base is not None) else "late"
        self._keep(key, ca_prices.offer_row(*got))
        return "asked"

    def _keep(self, key: str, row: list):
        try:
            ca_prices.remember(key, row)      # (False while there is no price file under today's rules: kept in memory)
        except (OSError, TypeError, ValueError):
            pass
        vault = getattr(self.scanner, "vault", None)
        if vault is None:
            vault = self.scanner.vault = VaultPrices({"rules": exact.RULES})
        vault.by_printing[key] = row + [time.strftime("%Y-%m-%d")]
