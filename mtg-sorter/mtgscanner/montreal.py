"""Montreal store prices: Face to Face Games first, then other Montreal stores.

Two places use this:

* The scanner. When a card is recognized the page asks /api/montreal for it, and this
  module checks the Montreal stores right then (a few seconds, saved for 12 hours), so
  you see what that exact printing (set, collector number, foil) costs in Montreal today.
  A store that doesn't list that printing shows nothing: never another printing's price.
* The collection. Its Montreal column comes from the weekly Canadian price check
  (ca_prices.py), which already asks these stores about every card you own.

Stores the app can read (their Shopify search answers in JSON, like ca_prices.py):

  Face to Face Games      Montreal (and Toronto); always shown first
  Card Brawlers           Montreal, avenue du Parc
  L'Univers de la Carte   Montreal area, online

Montreal stores the app can't read: Carta Magica and L'Expédition run on Crystal
Commerce, which refuses automated requests, and Le Valet d'Coeur sits behind a bot
check. The page shows a link to search each of those in your own browser instead.
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import quote_plus

from flask import jsonify, request

from .ca_prices import OTHER_LANGUAGE, SKIP, STORES, VARIANT_FOIL, Shop, _base, _near_mint, _title_foil, norm, same_set
from .vault_prices import printing_key

MONTREAL = ("f2f", "cb", "udc")          # in the order they're shown: Face to Face first
WHERE = {"f2f": "Montreal", "cb": "Montreal", "udc": "Montreal area"}
LINKS = [                                 # Montreal stores you check yourself, by link
    ("Carta Magica", "https://www.cartamagica.com/products/search?q={q}"),
    ("L'Expédition", "https://www.expeditionjeux.com/products/search?q={q}"),
    ("Le Valet d'Coeur", "https://www.levalet.com/"),
]
CACHE_HOURS = 12
RETRY_SECONDS = 120                       # a store that didn't answer is asked again after this
DEADLINE = 15                             # seconds the scanner waits for the stores
MAX_PRODUCTS = 4                          # product pages read per store per card
FAILED = object()                         # store_lookup: the store didn't answer (not "doesn't list it")


def _num(n) -> str:
    return str(n or "").strip().lower().lstrip("0") or str(n or "").strip().lower()


def printing_of(store: str, title: str) -> dict:
    """What a store's product title says about the printing: set code, set name, number."""
    if store == "f2f":     # Sol Ring [1011] [Borderless] [Secret Lair Drop] [Non-Foil]
        parts = re.findall(r"\[([^\]]+)\]", title)
        number = next((p for p in parts if re.fullmatch(r"\d+[a-z★]*", p, re.I)), "")
        sets = [p for p in parts if p not in (number, "Foil", "Non-Foil") and not p.endswith("Foil")]
        return {"number": number, "set_name": sets[-1] if sets else ""}
    if store == "udc":     # Counterspell (Retro Frame) [DMR - 281]
        if m := re.search(r"\[([A-Z0-9]{2,6}) - ([^\]]+)\]", title):
            return {"set": m.group(1), "number": m.group(2)}
        return {}
    if store == "cb":      # Spell Pierce [Zendikar], or Spell Pierce (SOA-023) - Secrets of Strixhaven
        if m := re.search(r"\(([A-Z0-9]{2,6})-(\d+[a-z]*)\)\s*-\s*(.+)$", title):
            return {"set": m.group(1), "number": m.group(2), "set_name": m.group(3)}
        if m := re.search(r"\[([^\]]+)\]\s*$", title):
            return {"set_name": m.group(1)}
    return {}


def same_printing(info: dict, set_code: str, set_name: str, number: str) -> bool:
    """True only when the title is the scanned card's printing: the collector number
    matches, and so does the set (its code or its name). A title without a number, or
    without a set, is never taken for this printing."""
    if not (info.get("number") and number) or _num(info["number"]) != _num(number):
        return False
    if info.get("set") and set_code:
        return info["set"].upper() == set_code.upper()
    if info.get("set_name") and set_name:
        return same_set(info["set_name"], set_name)
    return False


def store_lookup(shop: Shop, store: str, name: str, set_code: str = "", set_name: str = "",
                 number: str = "", foil: bool = False) -> dict | None:
    """The Near Mint price of this exact printing (set, collector number, foil) at one
    store. None if the store doesn't list that printing: another printing of the card is
    never shown in its place. FAILED if the store didn't answer."""
    if not number or not (set_code or set_name):
        return None   # without a printing there's nothing exact to look for
    label, host = STORES[store]
    front = name.split(" // ")[0]
    products = shop.search(host, front)
    if products is None:
        return FAILED
    # A store's search only gives its top 10, so also search for this exact printing.
    extra = {"f2f": _num(number), "udc": set_code.upper(), "cb": set_code.upper() or set_name}.get(store)
    if extra:
        seen = {p.get("handle") for p in products}
        products += [p for p in shop.search(host, f"{front} {extra}") or [] if p.get("handle") not in seen]
    want = {norm(name), norm(front)}
    cands = []
    for p in products:
        title = p.get("title", "")
        base = _base(store, title)
        if (norm(base) not in want and norm(base.split(" // ")[0]) not in want) or SKIP.search(title):
            continue
        if store not in VARIANT_FOIL and _title_foil(store, title) != foil:
            continue
        if store in VARIANT_FOIL and re.search(r"foil", title, re.I) and not foil:
            continue   # a foil-only product (Foil Etched) is not a non-foil copy
        if p.get("handle") and same_printing(printing_of(store, title), set_code, set_name, number):
            cands.append((p["handle"], title))
    best, unread = None, False
    for handle, title in cands[:MAX_PRODUCTS]:
        variants = shop.variants(host, handle)
        if not variants:
            unread = True   # its page didn't load: don't guess from another printing
        for vtitle, price, available in variants:
            if not _near_mint(vtitle) or OTHER_LANGUAGE.search(vtitle) or price <= 0:
                continue
            if store in VARIANT_FOIL and ("foil" in vtitle.lower() or "foil" in title.lower()) != foil:
                continue
            rank = (not available, price)
            if best is None or rank < best[0]:
                best = (rank, {"key": store, "store": label, "where": WHERE.get(store, ""), "price": round(price, 2),
                               "in_stock": bool(available), "exact": True, "title": title,
                               "url": f"{host}/products/{handle}"})
    if best:
        return best[1]
    return FAILED if unread else None


def weekly(vault, name: str, foil: bool = False, set_code: str = "", number: str = "") -> list[dict]:
    """The Montreal store price of this exact printing from the weekly price check (only
    Face to Face Games is checked per printing). Without a printing (set and number),
    the per-name prices are not used either: they can be any printing's."""
    if not vault or not set_code or not number:
        return []
    row = vault.by_printing.get(printing_key(name, set_code, number, foil)) if hasattr(vault, "by_printing") else None
    try:
        price = None if not row or row[2] != STORES["f2f"][0] else round(float(row[0]), 2)
    except (IndexError, TypeError, ValueError):
        price = None
    if price is None or price <= 0:
        return []
    return [{"key": "f2f", "store": STORES["f2f"][0], "where": WHERE["f2f"], "price": price,
             "in_stock": bool(row[1]), "exact": True}]


def first(vault, name: str, foil: bool = False, set_code: str = "", number: str = "") -> dict | None:
    """The Montreal price the collection shows: Face to Face Games' price for this printing."""
    found = weekly(vault, name, foil, set_code, number)
    return {"price": found[0]["price"], "store": found[0]["store"]} if found else None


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
               foil: bool = False, missed: list | None = None) -> tuple[list[dict], bool]:
        """([store prices in Montreal order], whether they were fetched just now or cached).
        The stores that didn't answer in time are added to `missed`, when given."""
        key = (name, set_code.upper(), norm(set_name), _num(number), foil)
        with self.lock:
            hit = self.cache.get(key)
        if hit and time.time() - hit[0] < CACHE_HOURS * 3600:
            if missed is not None:
                missed.extend(hit[2])
            return list(hit[1]), False
        jobs = {self.pool.submit(store_lookup, self.shop, s, name, set_code, set_name, number, foil): s
                for s in MONTREAL}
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
        # A full answer is kept for 12 hours. One with a store missing is kept only a
        # couple of minutes, so that store is asked again once it's back.
        stamp = time.time() - (CACHE_HOURS * 3600 - RETRY_SECONDS if failed else 0)
        with self.lock:
            if len(self.cache) > 800:
                self.cache.clear()
            self.cache[key] = (stamp, found, tuple(failed))
        if missed is not None:
            missed.extend(failed)
        return list(found), True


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
        vault = getattr(scanner, "vault", None)
        out = {"name": name, "foil": foil, "links": links(name), "date": getattr(vault, "date", "") if vault else ""}
        set_code, number = a.get("set", ""), a.get("number", "")
        this_week = weekly(vault, name, foil, set_code, number)
        if montreal.offline:
            return jsonify(out | {"stores": this_week, "checked": "weekly"})
        missed = []
        stores, _ = montreal.lookup(name, set_code, a.get("set_name", ""), number, foil, missed=missed)
        if not stores and missed:   # the stores didn't answer: fall back to this week's prices
            return jsonify(out | {"stores": this_week, "checked": "weekly"})
        # A store that didn't answer just now shows its price from the weekly check, marked so.
        stores += [s | {"checked": "weekly"} for s in this_week if s["key"] in missed]
        # Keep Face to Face first, whatever order the stores answered in.
        stores.sort(key=lambda s: MONTREAL.index(s["key"]))
        return jsonify(out | {"stores": stores, "checked": "today"})
