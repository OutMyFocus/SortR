"""The weekly Canadian price check (what Commander Vault's weekly check-in did, now on the Pi).

For every card in your collection, your decks, your wishlist and your trade binder it
looks up the Near Mint price at Canadian stores: Face to Face Games (the main price,
a Montreal store), 401 Games, The Mythic Store, Hobbiesville, and two more Montreal
stores, Card Brawlers and L'Univers de la Carte (see montreal.py). Every printing in the
collection also gets the price of that exact printing (set, collector number and finish:
see exact.py), which is the price your cards are valued at: Face to Face Games' price,
or when it doesn't list that printing the next Montreal store's that does, then
Hobbiesville's. Everything is saved to data/vault_prices.json, which the scanner, the
bins and every page use (see vault_prices.py). Last week's main prices are kept as "prev"
for the price trends.

Between the weekly checks the price watcher (price_watch.py) keeps the printings' prices
right, all day. While it is at work this check only asks about the names, and leaves the
printings to it.

The stores all run on Shopify, which has a public API for reading a store's products (the
Storefront API, open without a key). One question to it answers with up to 25 products and
every copy of each: SKU, price, in stock or not. The older way (search, then open each
product's page) takes several requests a card, and Shopify turns a home connection away
after a few product pages ("too many requests", 429): for weeks the server got almost no
store price that way. It is only used for a store whose API doesn't answer. Requests are
spaced out, and a store that says "too many requests" is left alone as long as it asks.
"""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests

from . import config, exact

STORES = {
    "f2f": ("Face to Face Games", "https://facetofacegames.com"),
    "401": ("401 Games", "https://store.401games.ca"),
    "myth": ("The Mythic Store", "https://themythicstore.com"),
    "hob": ("Hobbiesville", "https://www.hobbiesville.com"),
    "cb": ("Card Brawlers", "https://cardbrawlers.com"),                 # Montreal, avenue du Parc
    "udc": ("L'Univers de la Carte", "https://luniversdelacarte.ca"),     # Montreal area, online
}
# Stores that list one product per printing and put Foil / Non-foil inside it as a variant.
VARIANT_FOIL = {"myth", "cb", "udc"}
# Variants in another language (L'Univers de la Carte sells French copies too).
OTHER_LANGUAGE = re.compile(r"french|fran[cç]ais|japanese|german|italian|spanish|chinese|korean|russian|portuguese", re.I)
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) mtg-sorter-price-check", "Accept": "application/json"}
SKIP = re.compile(r"art series|art card|oversized|token|displayed|proxy|playmat|sleeve|signed|deck box|booster|"
                  r"bundle|\bdeck\b|japanese|jp\b|\bjpn\b|german|french|italian|spanish|chinese|korean|russian|"
                  r"portuguese|misprint", re.I)
BASICS = {"plains", "island", "swamp", "mountain", "forest", "wastes", "snow-covered plains", "snow-covered island",
          "snow-covered swamp", "snow-covered mountain", "snow-covered forest"}
FAILED = object()      # printing_price hit an error (not "no store lists it")
MAX_PRINTINGS = 8000   # exact printings checked each week (the most valuable first)
# Asked, in this order, for the price of one exact printing: the Montreal stores (Face to
# Face Games first), then Hobbiesville. The first that lists the printing is its price.
PRINTING_STORES = ("f2f", "cb", "udc", "hob")
BUSY_WAITS = 12        # a store that says "too many requests" this many times in a row is given up on
KEEP_DAYS = 21         # a printing's price the stores stopped answering for is dropped after this
_file_lock = threading.RLock()   # data/vault_prices.json: one change at a time


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).lower().replace("’", "'")).strip()


API_PATH = "/api/2026-10/graphql.json"     # Shopify's Storefront API
_PRODUCT = ("title handle vendor variants(first: %d) { pageInfo { hasNextPage } "
            "nodes { title sku availableForSale price { amount currencyCode } } }")
SEARCH_QUERY = ("query($q: String!) { search(query: $q, first: 25, types: PRODUCT) "
                "{ nodes { ... on Product { " + _PRODUCT % 40 + " } } } }")
PAGE_QUERY = "query($h: String!) { product(handle: $h) { " + _PRODUCT % 250 + " } }"
# What a store changed last, newest first: 250 products a question (the price watcher's feed).
CHANGED_QUERY = ("query($c: String) { products(first: 250, sortKey: UPDATED_AT, reverse: true, after: $c) "
                 "{ pageInfo { hasNextPage endCursor } nodes { handle updatedAt } } }")
TOO_BIG = object()     # Shop.products(): the store found the question too big (ask for fewer at once)


def _retry_after(e) -> float:
    """How long a store asked us to wait (HTTP 429 and its Retry-After), at most 90 s."""
    try:
        return max(0.0, min(90.0, float(e.response.headers.get("Retry-After") or 5)))
    except (AttributeError, TypeError, ValueError):
        return 5.0


def _api_page(node: dict) -> dict:
    """A product from the Storefront API the way Shop.page() gives it. Only prices in
    Canadian dollars count."""
    out = []
    for v in (node.get("variants") or {}).get("nodes") or []:
        try:
            price, currency = float(v["price"]["amount"]), v["price"]["currencyCode"]
        except (KeyError, TypeError, ValueError):
            continue   # a variant without a usable price
        if currency == "CAD":
            out.append({"title": str(v.get("title") or ""), "sku": str(v.get("sku") or ""), "price": price,
                        "available": bool(v.get("availableForSale"))})
    return {"title": str(node.get("title") or ""), "vendor": str(node.get("vendor") or ""), "variants": out}


class Shop:
    """Asks the stores for their products, politely (a short pause before every request):
    the Storefront API first, and the search and product pages' JSON for a store whose API
    doesn't answer. A Shop given its own `get` (the tests) only has the JSON, unless it's
    given a `post` too.

    Only network trouble, a busy store (429) and store errors (5xx) are tried again; a store
    that says "no such page" (404 and the like) is not. A store that fails `limit` requests
    in a row is left alone for `cooldown` seconds, so a store that's down doesn't hold up
    the whole check.

    `api_only`: the Storefront API or nothing, also when it doesn't answer. The price
    watcher asks all day, and the search and product pages are what a store limits first."""

    def __init__(self, get=None, post=None, pause: float = 0.25, tries: int = 3, timeout: float = 25,
                 limit: int = 5, cooldown: float = 300, api_only: bool = False):
        self.session = requests.Session()
        self._get = get or self._http
        self._post = post or (None if get else self._http_post)
        self._no_api: dict[str, float] = {}  # host -> until when its JSON pages are used (its API refused)
        self.pause, self.tries, self.timeout = pause, max(1, tries), timeout
        self.limit, self.cooldown, self.api_only = limit, cooldown, api_only
        self.sleep = time.sleep
        self.answered = 0             # requests a store answered (the price check counts them)
        self._lock = threading.Lock()
        self._fails: dict[str, int] = {}     # host -> failed requests in a row
        self._down: dict[str, float] = {}    # host -> time it's tried again
        self._busy: dict[str, int] = {}      # host -> times in a row it stayed at "too many requests"
        self.failed_at: dict[str, float] = {}   # host -> when it last didn't answer (the watcher slows down)
        self.sent: dict[str, int] = {}       # host -> requests sent to it (the watcher counts them)

    def _http(self, url: str):
        r = self.session.get(url, headers=HEADERS, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def _http_post(self, url: str, body: dict):
        r = self.session.post(url, json=body, headers=HEADERS, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get(self, url: str, absent=None):
        """The store's JSON answer. None if it didn't answer (or refused); `absent` if it
        answered that there's no such page (404)."""
        return self._ask(url, lambda: self._get(url), absent)

    def _has_api(self, host: str) -> bool:
        return bool(self._post) and (self.api_only or self._no_api.get(host, 0) <= time.time())

    def _api(self, host: str, query: str, variables: dict, too_big=None) -> dict | None:
        """The "data" of a Storefront API answer. None if the store didn't answer; a store
        that has no such API (or didn't understand) is asked the older way for an hour.
        `too_big` when the store found the question too big to answer."""
        url = host + API_PATH
        refused, big = {}, {}
        got = self._ask(url, lambda: self._post(url, {"query": query, "variables": variables}), refused, refused, big)
        if got is big:
            return too_big
        if got is None:
            return None
        errors = got.get("errors") if isinstance(got, dict) else None
        if isinstance(errors, list) and any("THROTTLED" in str(e) for e in errors):
            self.failed_at[urlsplit(url).netloc] = time.time()
            return None                    # busy, not refusing: asked again for the next card
        if got is refused or not isinstance(got, dict) or errors or not isinstance(got.get("data"), dict):
            self._no_api[host] = time.time() + 3600
            self.failed_at[urlsplit(url).netloc] = time.time()
            return None
        return got["data"]

    def _ask(self, url: str, send, absent=None, refused=None, too_big=None):
        """Send one request, with the waits and new tries. None if there was no answer,
        `absent` for a page that isn't there (404), `refused` for any other refusal,
        `too_big` for a question the store found too big (it says so with a 429 too)."""
        host = urlsplit(url).netloc
        with self._lock:
            wait = self._down.get(host, 0) - time.time()
            busy = self._busy.get(host, 0)
            if wait > 0 and (not busy or busy > BUSY_WAITS or self.tries < 2):
                self.failed_at[host] = time.time()
                return None
        if wait > 0:      # a check with time to spare waits, or every card in its list would be skipped
            self.sleep(wait)
        for attempt in range(self.tries):
            if self.pause:
                self.sleep(self.pause)
            with self._lock:
                self.sent[host] = self.sent.get(host, 0) + 1
            try:
                got = send()
            except requests.HTTPError as e:
                code = getattr(e.response, "status_code", 0) or 0
                if code in (429, 430) and "MAX_COMPLEXITY_EXCEEDED" in str(getattr(e.response, "text", "") or ""):
                    self._ok(host, answered=False)
                    return too_big         # not "too many requests": this one question was too big
                if code in (429, 430):     # too many requests: wait as long as it asks
                    if attempt + 1 < self.tries:
                        self.sleep(_retry_after(e))
                        continue
                    with self._lock:       # (still too many: nobody asks it again before then)
                        self._down[host] = max(self._down.get(host, 0), time.time() + _retry_after(e))
                        self._busy[host] = self._busy.get(host, 0) + 1
                        self.failed_at[host] = time.time()
                    return None
                if 0 < code < 500:      # the store answered: it has no such page, or won't say
                    self._ok(host, answered=False)
                    return absent if code in (404, 410) else refused
            except OSError:             # can't connect, timed out, connection dropped
                pass
            except Exception:           # an answer that isn't JSON (a bot check, a broken page)
                break
            else:
                self._ok(host)
                return got
            if self.pause and attempt + 1 < self.tries:
                self.sleep(1.5 + 2 * attempt)
        with self._lock:
            self._fails[host] = n = self._fails.get(host, 0) + 1
            self.failed_at[host] = time.time()
            if n >= self.limit:
                self._down[host] = time.time() + self.cooldown
        return None

    def _ok(self, host: str, answered: bool = True):
        with self._lock:
            self._fails.pop(host, None)
            self._down.pop(host, None)
            self._busy.pop(host, None)
            if answered:
                self.answered += 1

    def resting(self, host: str) -> bool:
        """True while this store is being left alone: it failed `limit` requests in a row, or
        said "too many requests" (_ask). The sorter doesn't keep a card waiting for it then."""
        with self._lock:
            return self._down.get(urlsplit(host).netloc or host, 0) > time.time()

    def search(self, host: str, q: str, fields: str | None = None) -> list[dict] | None:
        """A store's best matches for these words (None if it didn't answer). `fields`
        searches something other than the titles: "variants.sku" finds a product by its SKU.
        Asked through the API, each match carries its "page" (see page()), so nothing more
        has to be read."""
        if self._has_api(host):
            data = self._api(host, SEARCH_QUERY, {"q": q})     # (it looks in the SKUs too)
            if data is not None:
                out = []
                for n in (data.get("search") or {}).get("nodes") or []:
                    if not n or not n.get("handle"):
                        continue
                    page = _api_page(n)
                    p = {"title": page["title"], "handle": n["handle"], "vendor": page["vendor"]}
                    if page["variants"]:
                        p["price_min"] = min(v["price"] for v in page["variants"])
                    if not ((n.get("variants") or {}).get("pageInfo") or {}).get("hasNextPage"):
                        p["page"] = page        # (with more copies than fit, the page is read)
                    out.append(p)
                return out
            if self._has_api(host):
                return None
        params = {"q": q, "resources[type]": "product", "resources[limit]": "10"}
        if fields:
            params["resources[options][fields]"] = fields
        d = self.get(host + "/search/suggest.json?" + urlencode(params))
        if not isinstance(d, dict):
            return None
        return ((d.get("resources") or {}).get("results") or {}).get("products") or []

    def page(self, host: str, handle: str) -> dict | None:
        """A product's page: {"title", "vendor", "variants": [{"title", "sku", "price" in
        dollars, "available"}]}. None if the page didn't load, {} if the store has no such
        product."""
        if self._has_api(host):
            data = self._api(host, PAGE_QUERY, {"h": handle})
            if data is not None:
                return _api_page(data["product"]) if data.get("product") else {}
            if self._has_api(host):
                return None
        d = self.get(f"{host}/products/{handle}.js", absent={})
        if not isinstance(d, dict):
            return None
        if not d:
            return {}
        out = []
        for v in d.get("variants") or []:
            try:
                price = float(v.get("price")) / 100
            except (AttributeError, TypeError, ValueError):
                continue   # a variant without a usable price
            out.append({"title": str(v.get("title", "")), "sku": str(v.get("sku") or ""), "price": price,
                        "available": bool(v.get("available"))})
        return {"title": str(d.get("title") or ""), "vendor": str(d.get("vendor") or ""), "variants": out}

    def products(self, host: str, handles: list[str], copies: int = 30):
        """Many products in one question, by their addresses: {handle: page} with a page like
        page() gives, {} for an address the store has no product at. A page whose copies
        didn't all fit says so with "more": True (read that one with page()). None if the
        store didn't answer, TOO_BIG if it found the question too big. Only through the
        Storefront API: the older way reads one product a request."""
        handles = list(dict.fromkeys(handles))
        if not handles:
            return {}
        if not self._has_api(host):
            self.failed_at[urlsplit(host).netloc] = time.time()
            return None
        query = ("query(" + ", ".join(f"$h{i}: String!" for i in range(len(handles))) + ") { "
                 + " ".join(f"p{i}: product(handle: $h{i}) {{ {_PRODUCT % copies} }}" for i in range(len(handles))) + " }")
        data = self._api(host, query, {f"h{i}": h for i, h in enumerate(handles)}, TOO_BIG)
        if data is None or data is TOO_BIG:
            return data
        out = {}
        for i, handle in enumerate(handles):
            node = data.get(f"p{i}")
            if not node:
                out[handle] = {}
                continue
            out[handle] = _api_page(node)
            if ((node.get("variants") or {}).get("pageInfo") or {}).get("hasNextPage"):
                out[handle]["more"] = True
        return out

    def changed(self, host: str, after: str | None = None):
        """What a store changed last, newest first: ([(handle, when it changed, as
        2026-12-29T17:30:10Z)], where the next 250 start or None). None if the store
        didn't answer. A product counts as changed when its price or its stock did."""
        if not self._has_api(host):
            self.failed_at[urlsplit(host).netloc] = time.time()
            return None
        data = self._api(host, CHANGED_QUERY, {"c": after})
        if data is None:
            return None
        found = data.get("products") or {}
        nodes = [(str(n["handle"]), str(n.get("updatedAt") or "")) for n in found.get("nodes") or []
                 if n and n.get("handle")]
        info = found.get("pageInfo") or {}
        return nodes, (info.get("endCursor") if info.get("hasNextPage") else None)

    def variants(self, host: str, handle: str, page: dict | None = None) -> list[tuple[str, float, bool]]:
        page = page or self.page(host, handle)
        return [(v["title"], v["price"], v["available"]) for v in (page or {}).get("variants", []) if v["price"]]


def _base(store: str, title: str) -> str:
    if store == "f2f":
        return title.split(" [")[0]
    if store == "myth":
        return re.split(r" \(| \[", title)[0]
    if store in ("cb", "udc"):
        return re.split(r" \(| \[| - ", title)[0]
    return re.split(r" \(| - ", title)[0]


def _title_foil(store: str, title: str) -> bool:
    if store == "f2f":
        return "[Foil]" in title or ("Foil" in title and "Non-Foil" not in title)
    if store == "401":
        return bool(re.search(r"\(Foil\)|\bFoil\b", title))
    if store == "hob":
        return bool(re.search(r"\bFoil\s*$|\) Foil", title))
    if store == "cb":      # Spell Pierce (SOA-023) - Secrets of Strixhaven Foil: a foil-only product
        return bool(re.search(r"\([A-Z0-9]{2,6}-[^)\s]+\)\s*-\s*.+\bFoil\s*$", title))
    return False   # The Mythic Store, L'Univers de la Carte (and Card Brawlers' other products): foil is a variant


def _near_mint(variant_title: str) -> bool:
    return re.match(r"^(nm|near mint)\b", variant_title.strip(), re.I) is not None


def store_price(shop: Shop, store: str, name: str):
    """[Near Mint price, in stock 1/0, foil Near Mint price] at one store; None if the
    store doesn't list the card, FAILED if it didn't answer."""
    host = STORES[store][1]
    products = shop.search(host, name.split(" // ")[0])
    if products is None:
        return FAILED
    if not products:
        return None
    want = {norm(name), norm(name.split(" // ")[0])}
    cands = []
    for p in products:
        title = p.get("title", "")
        base = _base(store, title)
        if (norm(base) not in want and norm(base.split(" // ")[0]) not in want) or SKIP.search(title):
            continue
        try:
            low = float(p.get("price_min") or p.get("price"))
        except (TypeError, ValueError):
            continue
        if p.get("handle"):
            cands.append((low, p["handle"], _title_foil(store, title), p.get("page")))
    if not cands:
        return None
    cands.sort(key=lambda c: c[:3])
    regular = [c for c in cands if not c[2]][:3]
    foils = [c for c in cands if c[2]][:2]
    if store in VARIANT_FOIL:
        regular, foils = cands[:3], []
    opts, foil_opts = [], []
    for _, handle, is_foil, page in regular + foils:
        for title, price, available in shop.variants(host, handle, page):
            if not _near_mint(title) or OTHER_LANGUAGE.search(title):
                continue
            foil = is_foil or (store in VARIANT_FOIL and "foil" in title.lower())
            (foil_opts if foil else opts).append((not available, price))
    if not opts and not foil_opts:
        return None
    best = min(opts) if opts else None
    return [best[1] if best else None, 1 if best and not best[0] else 0, min(foil_opts)[1] if foil_opts else None]


def card_prices(shop: Shop, name: str, old: dict | None = None) -> dict:
    """{store: [price, in stock, foil price]} for every store that lists the card. A store
    that didn't answer keeps the price it had in `old`."""
    out = {}
    for store in STORES:
        got = store_price(shop, store, name)
        if got is FAILED:
            got = (old or {}).get(store)
        if got is not None:
            out[store] = got
    return out


def made_foil(foil: bool, finishes=None) -> bool:
    """Whether to look for a foil: what the copy is marked as, unless its printing was never
    made that way (`finishes` is Scryfall's list for it). A foil-only promo scanned with Foil
    off is a foil, and the store sells it as one."""
    if finishes and "nonfoil" not in finishes:
        return True
    if finishes and not {"foil", "etched"} & set(finishes):
        return False
    return foil


def printing_offer(shop: Shop, key: str, set_name: str = "", base_finishes: tuple | None = None,
                   finishes=None, japanese: bool = False):
    """(store, exact.Offer) for one exact printing, key "name|SET|number|foil": the first
    store that lists it, asked in order (Face to Face Games, Card Brawlers, L'Univers de
    la Carte, Hobbiesville). Each has to list this very printing: the card's name, set,
    collector number and finish (see exact.py). Another printing is never used.
    `finishes`: what this printing was made in, when known (see made_foil). `japanese`: the
    printing only exists in Japanese. None when no store lists it. FAILED when Face to Face
    Games didn't answer (what the last check found then stays), or when another store
    didn't and no store that answered lists the printing."""
    want = want_of(key, set_name, base_finishes, finishes, japanese)
    failed = False
    for store in PRINTING_STORES:
        got = exact.find(shop, store, STORES[store][1], want)
        if got is exact.FAILED:
            if store == PRINTING_STORES[0]:
                return FAILED
            failed = True
        elif got:
            return store, got
    return FAILED if failed else None


def want_of(key: str, set_name: str = "", base_finishes: tuple | None = None, finishes=None,
            japanese: bool = False) -> exact.Want:
    """The printing a key "name|SET|number|foil" stands for, the way exact.py looks for it."""
    name, set_code, number, foil = key.split("|")
    return exact.Want(name, set_code, number, made_foil(foil == "1", finishes), set_name, base_finishes, japanese)


def offer_row(store: str, offer) -> list:
    """An offer the way a printing's price is saved: [price, in stock, store name]."""
    return [round(offer.price, 2), 1 if offer.in_stock else 0, STORES[store][0]]


def printing_price(shop: Shop, key: str, set_name: str = "", base_finishes: tuple | None = None,
                   finishes=None, japanese: bool = False) -> list | None:
    """[price, in stock, store name] for one exact printing (see printing_offer). None
    when no store lists it, FAILED when the stores didn't answer."""
    got = printing_offer(shop, key, set_name, base_finishes, finishes, japanese)
    return offer_row(*got) if isinstance(got, tuple) else got


def main_price(stores: dict) -> float | None:
    """The one price shown for a card: Face to Face Games, else the cheapest in stock."""
    if (f2f := stores.get("f2f")) and f2f[0]:
        return f2f[0]
    opts = [(not row[1], row[0]) for row in stores.values() if row and row[0]]
    return min(opts)[1] if opts else None


# --- Which cards to check ---------------------------------------------------------------

def token_set(set_code: str) -> bool:
    """True for a set of tokens: a T in front of its set's code (TFRA goes with FRA). TSR,
    TDM and TRK are sets of real cards: their codes have three letters."""
    return len(set_code) >= 4 and set_code.startswith("T")


def wanted(rows: list[dict], deck_names: list[str], wish_names: list[str], trade_names: list[str]):
    """(card names, exact-printing keys) to price this week."""
    names = {r.get("Name", "").strip() for r in rows} | set(deck_names) | set(wish_names) | set(trade_names)
    names = sorted(n for n in names if n and norm(n) not in BASICS)
    # Every printing you own is checked (basic lands too: some are worth a lot), so each card gets the price of its own printing.
    # Past MAX_PRINTINGS, the most valuable ones (then foils and special numbers) go first.
    keys = {}
    for r in rows:
        name, set_code, number = r.get("Name", "").strip(), (r.get("Set code") or "").upper(), r.get("Collector number", "")
        if not (name and set_code and number) or token_set(set_code):
            continue
        foil = (r.get("Foil") or "").lower() in ("foil", "etched", "yes", "true", "1")
        try:
            paid = float(r.get("Price CAD") or 0)
        except ValueError:
            paid = 0
        key = f"{name}|{set_code}|{number}|{1 if foil else 0}"
        rank = (-paid, not foil, not re.search(r"[a-z★]", number, re.I), key)
        keys[key] = min(keys.get(key, rank), rank)
    return names, sorted(keys, key=keys.get)[:MAX_PRINTINGS]


def set_names(rows: list[dict]) -> dict[str, str]:
    """{set code: set name} from the collection, so Face to Face Games' titles can be
    checked against the right set."""
    return {(r.get("Set code") or "").upper(): r.get("Set name", "") for r in rows
            if r.get("Set code") and r.get("Set name")}


def load(path: Path | None = None) -> dict:
    try:
        data = json.loads((path or config.VAULT_PRICES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def printings_of(data: dict) -> dict:
    """The exact-printing prices in saved price data that can be trusted: {key: [price, in
    stock, store, date found]}. Prices found with older matching rules (or brought in from
    Commander Vault) could be another printing's, so they count as not checked yet."""
    rows = data.get("printings") if isinstance(data, dict) else None
    return rows if isinstance(rows, dict) and data.get("rules") == exact.RULES else {}


def _still_good(row, today: date) -> bool:
    """True when a printing's saved price is recent enough to keep while the stores don't answer."""
    try:
        return (today - date.fromisoformat(row[3])).days <= KEEP_DAYS
    except (IndexError, TypeError, ValueError):
        return False


def remember(key: str, row: list | None, path: Path | None = None) -> bool:
    """Save one printing's store price found outside the weekly check: [price, in stock,
    store] from the scanner's look at Face to Face Games. None forgets the printing's
    saved price (the store stopped listing it). False when nothing was saved: the price
    file is still waiting for its first check under today's rules."""
    with _file_lock:
        data = load(path)
        rows = data.get("printings")
        if data.get("rules") != exact.RULES or not isinstance(rows, dict):
            return False
        if row:
            rows[key] = [round(float(row[0]), 2), 1 if row[1] else 0, row[2], date.today().isoformat()]
        elif rows.pop(key, None) is None:
            return False
        save(data, path)
        return True


def remember_many(rows: dict, path: Path | None = None) -> int:
    """Save many printings' store prices at once (the price watcher): {key: [price, in
    stock, store, day found] or None to forget that printing's price}. Returns how many
    were saved or forgotten: 0 while the price file waits for its first check under today's
    rules."""
    if not rows:
        return 0
    with _file_lock:
        data = load(path)
        saved = data.get("printings")
        if data.get("rules") != exact.RULES or not isinstance(saved, dict):
            return 0
        n = 0
        for key, row in rows.items():
            if row:
                saved[key] = [round(float(row[0]), 2), 1 if row[1] else 0, row[2],
                              row[3] if len(row) > 3 and row[3] else date.today().isoformat()]
                n += 1
            elif saved.pop(key, None) is not None:
                n += 1
        if n:
            save(data, path)
        return n


def save(data: dict, path: Path | None = None):
    path = path or config.VAULT_PRICES
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def check(names: list[str], keys: list[str] | None, shop: Shop | None = None, progress=None, workers: int = 4,
          sets: dict[str, str] | None = None, stars: dict[str, tuple | None] | None = None,
          finishes: dict[str, list] | None = None, japanese: set | None = None, owned=None) -> dict:
    """Price every name and printing, and save the result over the old prices (cards the
    stores didn't answer for keep last week's price). Returns the new price data, plus
    "failed": how many cards hit an error (those keep last week's price too), and
    "unanswered": how many printings the stores didn't answer for.

    `sets` is {set code: set name}. `stars` is, for a printing whose number has a ★,
    {key: the finishes of the card with that number without the star} (see exact.Want).
    `finishes` is {key: the finishes that printing was made in}, where known. `japanese`
    is the printings that only exist in Japanese.

    `keys` None leaves the printings' prices as they are: the price watcher
    (price_watch.py) keeps those right around the clock, and only the names are checked.
    `owned` is then the printings still in a collection: the others' prices are dropped,
    unless the watcher saved them since this check began (a card added meanwhile).

    Only what was asked for is kept: a card that left the collection and every list loses
    its saved price, so nothing old is shown as this week's.

    When no store answered at all (the internet or the stores were down) nothing is saved,
    so last week's prices and trends stay, and the check is tried again later."""
    shop = shop or Shop()
    shop.answered = 0
    watched, keys = keys is None, keys or []
    old = load()
    old_prices = old.get("prices") if isinstance(old.get("prices"), dict) else {}
    old_prev = old.get("prev") if isinstance(old.get("prev"), dict) else {}
    old_rows = printings_of(old)
    prices, printings = {n: old_prices[n] for n in names if n in old_prices}, {}
    done, failed, errors = [0], [0], []
    total, asked = len(names) + len(keys), set(keys)
    today = date.today()
    lock = threading.Lock()

    def tick(what):
        with lock:
            done[0] += 1
            if progress:
                progress(done[0], total, what)

    def fail(e):
        with lock:
            failed[0] += 1
            errors.append(e)

    def one(name):
        try:
            return name, card_prices(shop, name, old_prices.get(name))
        except Exception as e:   # one odd product never stops the whole check
            fail(e)
            return name, {}
        finally:
            tick(name)

    def printing(key):
        try:
            return key, printing_price(shop, key, (sets or {}).get(key.split("|")[1], ""), (stars or {}).get(key),
                                       (finishes or {}).get(key), key in (japanese or ()))
        except Exception as e:
            fail(e)
            return key, FAILED
        finally:
            tick(key)

    updated, unanswered = set(), 0
    with ThreadPoolExecutor(workers) as pool:
        for name, found in pool.map(one, names):
            if found:
                prices[name] = found
                updated.add(name)
        for key, found in pool.map(printing, keys):
            if found is FAILED:   # an error: the last price of this printing stays, for a few weeks
                unanswered += 1
                if (row := old_rows.get(key)) and _still_good(row, today):
                    printings[key] = row
            elif found:
                printings[key] = found + [today.isoformat()]
            # (No store lists this printing now: it gets no price, so an old one is dropped.)
    if total and failed[0] == total:
        raise RuntimeError(f"every card hit an error ({errors[0]!r})")
    if total and not shop.answered:
        raise RuntimeError(f"No store answered, so the prices from {old.get('date') or 'before'} are kept")
    # Last week's price, for the trends. A card no store answered for this time keeps its
    # old price, so it also keeps the trend it had.
    prev = {}
    for n, stores in old_prices.items():
        p = main_price(stores) if n in updated else old_prev.get(n, main_price(stores))
        if p is not None and n in prices:
            prev[n] = p
    with _file_lock:
        # Printings the scanner looked up at the stores while this check was running. (All
        # of them when the price watcher keeps the printings.)
        for key, row in printings_of(load()).items():
            if watched:
                if owned is None or key in owned or (len(row) > 3 and str(row[3]) >= today.isoformat()):
                    printings[key] = row
            elif key not in asked and row != old_rows.get(key):
                printings[key] = row
        data = {"date": f"{today:%b} {today.day}, {today.year}",
                "checked": time.strftime("%Y-%m-%dT%H:%M:%S"), "condition": "Near Mint", "rules": exact.RULES,
                "stores": [s[0] for s in STORES.values()], "prices": prices, "printings": printings, "prev": prev}
        save(data)
    return data | {"failed": failed[0], "unanswered": unanswered}
