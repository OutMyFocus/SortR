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

The stores all run on Shopify, whose search and product pages answer in JSON, so no
web pages are scraped. Requests are spaced out so a full check takes a while (about
half an hour for 700 cards) and never hammers a store.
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
MAX_PRINTINGS = 2000   # exact printings checked each week (the most valuable first)
# Asked, in this order, for the price of one exact printing: the Montreal stores (Face to
# Face Games first), then Hobbiesville. The first that lists the printing is its price.
PRINTING_STORES = ("f2f", "cb", "udc", "hob")
KEEP_DAYS = 21         # a printing's price the stores stopped answering for is dropped after this
_file_lock = threading.RLock()   # data/vault_prices.json: one change at a time


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).lower().replace("’", "'")).strip()


def _retry_after(e) -> float | None:
    """How long a store asked us to wait (HTTP 429 and its Retry-After), at most 30 s."""
    try:
        return max(0.0, min(30.0, float(e.response.headers.get("Retry-After") or 5)))
    except (AttributeError, TypeError, ValueError):
        return 5.0


class Shop:
    """Talks to the stores' Shopify JSON, politely (a short pause before every request).

    Only network trouble, a busy store (429) and store errors (5xx) are tried again; a store
    that says "no such page" (404 and the like) is not. A store that fails `limit` requests
    in a row is left alone for `cooldown` seconds, so a store that's down doesn't hold up
    the whole check."""

    def __init__(self, get=None, pause: float = 0.25, tries: int = 3, timeout: float = 25,
                 limit: int = 5, cooldown: float = 300):
        self.session = requests.Session()
        self._get = get or self._http
        self.pause, self.tries, self.timeout = pause, max(1, tries), timeout
        self.limit, self.cooldown = limit, cooldown
        self.sleep = time.sleep
        self.answered = 0             # requests a store answered (the price check counts them)
        self._lock = threading.Lock()
        self._fails: dict[str, int] = {}     # host -> failed requests in a row
        self._down: dict[str, float] = {}    # host -> time it's tried again

    def _http(self, url: str):
        r = self.session.get(url, headers=HEADERS, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get(self, url: str, absent=None):
        """The store's JSON answer. None if it didn't answer (or refused); `absent` if it
        answered that there's no such page (404)."""
        host = urlsplit(url).netloc
        with self._lock:
            if self._down.get(host, 0) > time.time():
                return None
        for attempt in range(self.tries):
            if self.pause:
                self.sleep(self.pause)
            try:
                got = self._get(url)
            except requests.HTTPError as e:
                code = getattr(e.response, "status_code", 0) or 0
                if code == 429:
                    if attempt + 1 < self.tries:
                        self.sleep(_retry_after(e))
                    continue
                if 0 < code < 500:      # the store answered: it has no such page, or won't say
                    self._ok(host, answered=False)
                    return absent if code in (404, 410) else None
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
            if n >= self.limit:
                self._down[host] = time.time() + self.cooldown
        return None

    def _ok(self, host: str, answered: bool = True):
        with self._lock:
            self._fails.pop(host, None)
            self._down.pop(host, None)
            if answered:
                self.answered += 1

    def search(self, host: str, q: str, fields: str | None = None) -> list[dict] | None:
        """A store's ten best matches for these words (None if it didn't answer). `fields`
        searches something other than the titles: "variants.sku" finds a product by its SKU."""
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

    def variants(self, host: str, handle: str) -> list[tuple[str, float, bool]]:
        page = self.page(host, handle)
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


def store_price(shop: Shop, store: str, name: str) -> list | None:
    """[Near Mint price, in stock 1/0, foil Near Mint price] at one store; None if the
    store doesn't list the card (or didn't answer)."""
    host = STORES[store][1]
    products = shop.search(host, name.split(" // ")[0])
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
            cands.append((low, p["handle"], _title_foil(store, title)))
    if not cands:
        return None
    cands.sort()
    regular = [c for c in cands if not c[2]][:3]
    foils = [c for c in cands if c[2]][:2]
    if store in VARIANT_FOIL:
        regular, foils = cands[:3], []
    opts, foil_opts = [], []
    for _, handle, is_foil in regular + foils:
        for title, price, available in shop.variants(host, handle):
            if not _near_mint(title) or OTHER_LANGUAGE.search(title):
                continue
            foil = is_foil or (store in VARIANT_FOIL and "foil" in title.lower())
            (foil_opts if foil else opts).append((not available, price))
    if not opts and not foil_opts:
        return None
    best = min(opts) if opts else None
    return [best[1] if best else None, 1 if best and not best[0] else 0, min(foil_opts)[1] if foil_opts else None]


def card_prices(shop: Shop, name: str) -> dict:
    """{store: [price, in stock, foil price]} for every store that lists the card."""
    out = {}
    for store in STORES:
        if (got := store_price(shop, store, name)) is not None:
            out[store] = got
    return out


def printing_price(shop: Shop, key: str, set_name: str = "", base_finishes: tuple | None = None) -> list | None:
    """[price, in stock, store name] for one exact printing, key "name|SET|number|foil".
    Face to Face Games is asked first, then the other Montreal stores (Card Brawlers,
    L'Univers de la Carte), then Hobbiesville, and each has to list this very printing:
    the card's name, set, collector number and finish (see exact.py). Another printing is
    never used. None when none of them lists it. FAILED when Face to Face Games didn't
    answer (what the last check found then stays), or when another store didn't and no
    store that answered lists the printing."""
    name, set_code, number, foil = key.split("|")
    want = exact.Want(name, set_code, number, foil == "1", set_name, base_finishes)
    failed = False
    for store in PRINTING_STORES:
        label, host = STORES[store]
        got = exact.find(shop, store, host, want)
        if got is exact.FAILED:
            if store == PRINTING_STORES[0]:
                return FAILED
            failed = True
        elif got:
            return [round(got.price, 2), 1 if got.in_stock else 0, label]
    return FAILED if failed else None


def main_price(stores: dict) -> float | None:
    """The one price shown for a card: Face to Face Games, else the cheapest in stock."""
    if (f2f := stores.get("f2f")) and f2f[0]:
        return f2f[0]
    opts = [(not row[1], row[0]) for row in stores.values() if row and row[0]]
    return min(opts)[1] if opts else None


# --- Which cards to check ---------------------------------------------------------------

def wanted(rows: list[dict], deck_names: list[str], wish_names: list[str], trade_names: list[str]):
    """(card names, exact-printing keys) to price this week."""
    names = {r.get("Name", "").strip() for r in rows} | set(deck_names) | set(wish_names) | set(trade_names)
    names = sorted(n for n in names if n and norm(n) not in BASICS)
    # Every printing you own is checked, so each card gets the price of its own printing.
    # Past MAX_PRINTINGS, the most valuable ones (then foils and special numbers) go first.
    keys = {}
    for r in rows:
        name, set_code, number = r.get("Name", "").strip(), (r.get("Set code") or "").upper(), r.get("Collector number", "")
        if not (name and set_code and number) or set_code.startswith("T") or norm(name) in BASICS:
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


def save(data: dict, path: Path | None = None):
    path = path or config.VAULT_PRICES
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def check(names: list[str], keys: list[str], shop: Shop | None = None, progress=None, workers: int = 4,
          sets: dict[str, str] | None = None, stars: dict[str, tuple | None] | None = None) -> dict:
    """Price every name and printing, and save the result over the old prices (cards the
    stores didn't answer for keep last week's price). Returns the new price data, plus
    "failed": how many cards hit an error (those keep last week's price too).

    `sets` is {set code: set name}. `stars` is, for a printing whose number has a ★,
    {key: the finishes of the card with that number without the star} (see exact.Want).

    Only what was asked for is kept: a card that left the collection and every list loses
    its saved price, so nothing old is shown as this week's.

    When no store answered at all (the internet or the stores were down) nothing is saved,
    so last week's prices and trends stay, and the check is tried again later."""
    shop = shop or Shop()
    shop.answered = 0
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
            return name, card_prices(shop, name)
        except Exception as e:   # one odd product never stops the whole check
            fail(e)
            return name, {}
        finally:
            tick(name)

    def printing(key):
        try:
            return key, printing_price(shop, key, (sets or {}).get(key.split("|")[1], ""), (stars or {}).get(key))
        except Exception as e:
            fail(e)
            return key, FAILED
        finally:
            tick(key)

    updated = set()
    with ThreadPoolExecutor(workers) as pool:
        for name, found in pool.map(one, names):
            if found:
                prices[name] = found
                updated.add(name)
        for key, found in pool.map(printing, keys):
            if found is FAILED:   # an error: the last price of this printing stays, for a few weeks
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
        # Printings the scanner looked up at the stores while this check was running.
        for key, row in printings_of(load()).items():
            if key not in asked and row != old_rows.get(key):
                printings[key] = row
        data = {"date": f"{today:%b} {today.day}, {today.year}",
                "checked": time.strftime("%Y-%m-%dT%H:%M:%S"), "condition": "Near Mint", "rules": exact.RULES,
                "stores": [s[0] for s in STORES.values()], "prices": prices, "printings": printings, "prev": prev}
        save(data)
    return data | {"failed": failed[0]}
