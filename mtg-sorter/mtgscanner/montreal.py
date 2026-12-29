"""Montreal store prices: Face to Face Games first, then other Montreal stores.

Two places use this:

* The scanner. When a card is recognized the page asks /api/montreal for it, and this
  module checks the Montreal stores right then (a few seconds, kept for 15 minutes), so
  you see what that exact printing (set, collector number, foil) costs in Montreal today.
  A store that doesn't list that printing shows nothing: never another printing's price.
  What the stores just said is also saved as that printing's price (keep), so a card
  scanned today is valued at Montreal's price right away, not at the next weekly check.
* The collection. Its Montreal column comes from the weekly Canadian price check
  (ca_prices.py), which asks these stores about every printing you own: Face to Face
  Games' price, or the next Montreal store's when it doesn't list that printing.

Stores the app can read (their Shopify search answers in JSON, like ca_prices.py):

  Face to Face Games      Montreal (and Toronto); always shown first
  Card Brawlers           Montreal, avenue du Parc
  L'Univers de la Carte   Montreal area, online

Montreal stores the app can't read: Carta Magica and L'Expédition run on Crystal
Commerce, which refuses automated requests, and Le Valet d'Coeur sits behind a bot
check. The page shows a link to search each of those in your own browser instead.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import quote_plus

from flask import jsonify, request

from . import ca_prices, exact, region
from .ca_prices import STORES, Shop, norm
from .vault_prices import printing_key

MONTREAL = ("f2f", "cb", "udc")          # in the order they're shown: Face to Face first
WHERE = {"f2f": "Montreal", "cb": "Montreal", "udc": "Montreal area"}
KEYS = {STORES[s][0]: s for s in MONTREAL}   # a store's name in the saved prices -> its key
LINKS = [                                 # Montreal stores you check yourself, by link
    ("Carta Magica", "https://www.cartamagica.com/products/search?q={q}"),
    ("L'Expédition", "https://www.expeditionjeux.com/products/search?q={q}"),
    ("Le Valet d'Coeur", "https://www.levalet.com/"),
]
CACHE_HOURS = 0.25                        # (the collection's own prices are read again all day: price_watch.py)
RETRY_SECONDS = 120                       # a store that didn't answer is asked again after this
DEADLINE = 15                             # seconds the scanner waits for the stores
FAILED = object()                         # store_lookup: the store didn't answer (not "doesn't list it")


def store_lookup(shop: Shop, store: str, name: str, set_code: str = "", set_name: str = "",
                 number: str = "", foil: bool = False, base_finishes: tuple | None = None,
                 japanese: bool = False) -> dict | None:
    """The Near Mint price of this exact printing (set, collector number, foil) at one
    store. None if the store doesn't list that printing: another printing of the card is
    never shown in its place (exact.py decides what counts as this printing). FAILED if
    the store didn't answer."""
    if not number or not (set_code or set_name):
        return None   # without a printing there's nothing exact to look for
    label, host = STORES[store]
    got = exact.find(shop, store, host, exact.Want(name, set_code, number, foil, set_name, base_finishes, japanese))
    if got is exact.FAILED:
        return FAILED
    if not got:
        return None
    return {"key": store, "store": label, "where": WHERE.get(store, ""), "price": round(got.price, 2),
            "in_stock": bool(got.in_stock), "exact": True, "title": got.title, "url": f"{host}/products/{got.handle}"}


def weekly(vault, name: str, foil: bool = False, set_code: str = "", number: str = "") -> list[dict]:
    """The Montreal store price of this exact printing from the weekly price check: Face
    to Face Games' when it lists the printing, else the next Montreal store's that does
    (one store is saved per printing). Without a printing (set and number), the per-name
    prices are not used either: they can be any printing's."""
    if not vault or not set_code or not number:
        return []
    row = vault.by_printing.get(printing_key(name, set_code, number, foil)) if hasattr(vault, "by_printing") else None
    try:
        store = KEYS.get(row[2]) if row else None      # (Hobbiesville isn't in Montreal)
        price = round(float(row[0]), 2) if store else None
    except (IndexError, TypeError, ValueError):
        store = price = None
    if price is None or price <= 0:
        return []
    return [{"key": store, "store": STORES[store][0], "where": WHERE[store], "price": price,
             "in_stock": bool(row[1]), "exact": True}]


def first(vault, name: str, foil: bool = False, set_code: str = "", number: str = "") -> dict | None:
    """The Montreal price the collection shows: Face to Face Games' price for this printing,
    or the next Montreal store's when Face to Face Games doesn't list it."""
    found = weekly(vault, name, foil, set_code, number)
    return {k: found[0][k] for k in ("price", "store", "in_stock")} if found else None


def links(name: str) -> list[dict]:
    q = quote_plus(name.split(" // ")[0])
    return [{"store": label, "url": url.format(q=q)} for label, url in LINKS]


class Montreal:
    """Checks the Montreal stores for one card at a time, and remembers the answers."""

    def __init__(self, shop: Shop | None = None, offline: bool = False, deadline: float = DEADLINE):
        # One quick try per request: the scanner is waiting, and the weekly prices fill in.
        self.shop = shop or Shop(pause=0.15, tries=1, timeout=8)
        self.offline = offline
        self.deadline = deadline
        self.cache: dict[tuple, tuple[float, list, tuple]] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(len(MONTREAL))

    def lookup(self, name: str, set_code: str = "", set_name: str = "", number: str = "",
               foil: bool = False, missed: list | None = None,
               base_finishes: tuple | None = None, japanese: bool = False) -> tuple[list[dict], bool]:
        """([store prices in Montreal order], whether they were fetched just now or cached).
        The stores that didn't answer in time are added to `missed`, when given."""
        key = (name, set_code.upper(), norm(set_name), exact.number_key(number), foil, base_finishes, japanese)
        with self.lock:
            hit = self.cache.get(key)
        if hit and time.time() - hit[0] < CACHE_HOURS * 3600:
            if missed is not None:
                missed.extend(hit[2])
            return list(hit[1]), False
        jobs = {self.pool.submit(store_lookup, self.shop, s, name, set_code, set_name, number, foil, base_finishes,
                                 japanese): s for s in MONTREAL}
        done, late = wait(jobs, timeout=self.deadline)
        for job in late:
            job.cancel()   # one still running finishes on its own; nobody waits for it
        found, failed = [], [jobs[job] for job in late]
        for job in done:
            try:
                got = job.result()
            except Exception:
                got = FAILED
            if got is FAILED:
                failed.append(jobs[job])
            elif got:
                found.append(got)
        found.sort(key=lambda s: MONTREAL.index(s["key"]))
        failed.sort(key=MONTREAL.index)
        # A full answer is kept for 15 minutes. One with a store missing is kept only a
        # couple of minutes, so that store is asked again once it's back.
        stamp = time.time() - (CACHE_HOURS * 3600 - RETRY_SECONDS if failed else 0)
        with self.lock:
            if len(self.cache) > 800:
                self.cache.clear()
            self.cache[key] = (stamp, found, tuple(failed))
        if missed is not None:
            missed.extend(failed)
        return list(found), True


def known_card(scanner, name: str, set_code: str, number: str):
    """The card database's own card with this name, set and collector number (None if it
    has none). Its set name is the one to match the stores against, and a price found for
    it can be saved under its printing."""
    matcher = getattr(scanner, "matcher", None)
    if not (matcher and name and set_code and number):
        return None
    try:
        cards = matcher.printings(name)
    except Exception:
        return None
    return next((c for c in cards if str(c.set_code).upper() == set_code.upper()
                 and str(c.collector_number) == str(number)), None)


def keep(scanner, key: str, stores: list[dict], missed: list) -> None:
    """Save what the Montreal stores just said about a printing as that printing's price,
    so a card scanned today is valued at Montreal's price right away instead of waiting
    for the weekly check: Face to Face Games' price, else the next store's that lists it
    (the weekly check's own order). If no Montreal store lists a printing one of them had
    a price for, that price is forgotten."""
    found = None
    for store in MONTREAL:
        if store in missed:
            return      # a store that comes first didn't answer: which price it is isn't sure
        if found := next((s for s in stores if s.get("key") == store), None):
            break
    vault = getattr(scanner, "vault", None)
    old = vault.by_printing.get(key) if vault is not None else None
    if found:
        row = [found["price"], 1 if found.get("in_stock") else 0, STORES[found["key"]][0]]
    elif isinstance(old, list) and len(old) > 2 and old[2] in KEYS:
        row = None
    else:
        return
    try:
        if not ca_prices.remember(key, row) or vault is None:
            return
    except (OSError, TypeError, ValueError):
        return
    if row:
        vault.by_printing[key] = row + [time.strftime("%Y-%m-%d")]
    else:
        vault.by_printing.pop(key, None)


def add_montreal_routes(app, scanner, montreal: Montreal | None = None):
    """GET /api/montreal?name=&set=&set_name=&number=&foil=1 for the scanner and collection pages."""
    montreal = montreal or Montreal(offline=getattr(scanner, "live", None) is None)
    app.config["montreal"] = montreal

    @app.get("/api/montreal")
    def montreal_prices():
        a = request.args
        name = (a.get("name") or "").strip()
        if not name:
            return jsonify({"error": "Which card?"}), 400
        foil = a.get("foil") in ("1", "true", "yes")
        if region.current()["market"] != region.CANADA:   # the Canadian stores are for accounts in Canada
            return jsonify({"name": name, "foil": foil, "links": [], "date": "", "stores": [], "checked": "elsewhere"})
        vault = getattr(scanner, "vault", None)
        out = {"name": name, "foil": foil, "links": links(name), "date": getattr(vault, "date", "") if vault else ""}
        set_code, number, set_name = a.get("set", ""), a.get("number", ""), a.get("set_name", "")
        this_week = weekly(vault, name, foil, set_code, number)
        if montreal.offline:
            return jsonify(out | {"stores": this_week, "checked": "weekly"})
        card = known_card(scanner, name, set_code, number)
        if card is not None and card.set_name:
            set_name = card.set_name
        live, base = getattr(scanner, "live", None), None
        if "★" in number and live is not None and hasattr(live, "finishes_at"):
            base = live.finishes_at(set_code, number.replace("★", ""))   # what the number without the star is
        missed = []
        # A printing that only comes in foil is a foil, whatever the page has ticked.
        made = live.finishes(card.id) if card is not None and hasattr(live, "finishes") else None
        # A card that only exists in Japanese: the store's Japanese product is that card.
        japanese = card is not None and hasattr(live, "language") and live.language(card.id) == "ja"
        stores, fresh = montreal.lookup(name, set_code, set_name, number, ca_prices.made_foil(foil, made),
                                        missed=missed, base_finishes=base, japanese=japanese)
        if fresh and card is not None:
            keep(scanner, printing_key(card.name, card.set_code, card.collector_number, foil), stores, missed)
        if not stores and missed:   # the stores didn't answer: fall back to this week's prices
            return jsonify(out | {"stores": this_week, "checked": "weekly"})
        # A store that didn't answer just now shows its price from the weekly check, marked so.
        stores += [s | {"checked": "weekly"} for s in this_week if s["key"] in missed]
        # Keep Face to Face first, whatever order the stores answered in.
        stores.sort(key=lambda s: MONTREAL.index(s["key"]))
        return jsonify(out | {"stores": stores, "checked": "today"})
