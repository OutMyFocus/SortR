"""Sealed boxes and graded cards (the /sealed page): the part of a collection that isn't loose cards.

Sealed: boosters, boxes, bundles and decks still in their wrap, each with what you paid and
what it sells for today. The list of products comes from mtgjson.com (SetList.json, once a
week); today's price is TCGplayer's market price, from tcgcsv.com, one small file a set and at
most once a day, in the account's own money. Both are shared by every account and kept in
data/sealed/, so the page works when they're away.

Opening one starts a tally: every card this account scans until it presses Done is a pull, and
the page says what the pulls are worth next to what the box cost.

Graded: a card in a slab, with its company, grade and certificate number. Nobody gives graded
prices away, so what it's worth is what the owner types; the price of the same card without a
slab is shown next to it. A graded copy can be taken out of the collection (so it isn't counted
twice) and put back.

Both lists are the account's own: sealed.json next to its cards.
"""

import json
import logging
import math
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

import requests
from flask import jsonify, request, send_from_directory

from . import accounts, config, region
from .boosters import MTGJSON, fetch_gz
from .collection import COLLECTION_LOCK
from .decks import write_json
from .library import holdings, read_rows, take_copies, write_rows
from .sorting import card_price_dated

log = logging.getLogger(__name__)

FILE_NAME = "sealed.json"
TCGCSV = "https://tcgcsv.com/tcgplayer/1/{}/prices"
CATALOGUE_EVERY = 7 * 86400
PRICES_EVERY = 20 * 3600
RETRY = 15 * 60
MOST = 2000                       # of each kind, per account
OPEN_FOR = timedelta(days=7)      # an opening nobody pressed Done on ends by itself
COMPANIES = ["PSA", "BGS", "CGC", "SGC", "TAG", "ACE", "Other"]
KINDS = {"booster_box": "Booster box", "booster_pack": "Booster pack", "booster_case": "Case", "bundle": "Bundle", "bundle_case": "Case",
         "deck": "Deck", "multiple_decks": "Decks", "deck_box": "Decks", "box_set": "Box set", "limited_aid_tool": "Kit", "limited_aid_case": "Case",
         "kit": "Kit", "subset": "Set"}
_lock = threading.RLock()         # an account's list: one change at a time
_fetching = threading.Lock()
_failed: dict[str, float] = {}


# --- The shared list of products, and their prices -------------------------------------------

def folder():
    return config.DATA_DIR / "sealed"


def _kept(name: str) -> dict:
    try:
        js = json.loads((folder() / name).read_text("utf-8"))
        return js if isinstance(js, dict) else {}
    except (OSError, ValueError):
        return {}


def _fresh(name: str, every: float, get) -> dict:
    """The kept file, fetched again when it's old. The kept one stays when the site is away."""
    js = _kept(name)
    if js and time.time() - js.get("at", 0) < every:
        return js
    with _fetching:
        js = _kept(name)
        if js and time.time() - js.get("at", 0) < every or time.time() - _failed.get(name, 0) < RETRY:
            return js
        try:
            new = {"at": time.time(), **get()}
            write_json(folder() / name, new)
            return new
        except Exception as e:          # the network, or a file that isn't what it was
            _failed[name] = time.time()
            log.warning("Sealed: %s wasn't fetched: %s", name, e)
            return js


def products_from(sets: list) -> list[dict]:
    out = []
    for s in sets if isinstance(sets, list) else []:
        for p in s.get("sealedProduct") or []:
            ids = p.get("identifiers") or {}
            if not p.get("uuid") or not p.get("name") or s.get("isOnlineOnly"):
                continue
            tcg = str(ids.get("tcgplayerProductId") or "")
            out.append({"id": p["uuid"], "name": str(p["name"]), "set": str(s.get("code") or ""), "set_name": str(s.get("name") or ""),
                        "kind": KINDS.get(p.get("category"), "Sealed"), "date": str(p.get("releaseDate") or s.get("releaseDate") or ""),
                        "tcg": tcg if tcg.isdigit() else "", "group": s.get("tcgplayerGroupId") if isinstance(s.get("tcgplayerGroupId"), int) else 0})
    return sorted(out, key=lambda p: (p["date"], p["name"]), reverse=True)


def catalogue() -> list[dict]:
    def get():
        found = products_from(fetch_gz(f"{MTGJSON}/SetList.json.gz").get("data"))
        if len(found) < 100:
            raise ValueError(f"only {len(found)} products in the list")
        return {"products": found}
    return _fresh("catalogue.json", CATALOGUE_EVERY, get).get("products") or []


def _prices(group: int) -> dict:
    """{TCGplayer product: US dollars} for one set."""
    def get():
        r = requests.get(TCGCSV.format(int(group)), headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"}, timeout=30)
        r.raise_for_status()
        out = {}
        for p in r.json().get("results") or []:
            price = p.get("marketPrice") or p.get("midPrice") or p.get("lowPrice")
            if isinstance(price, (int, float)) and price > 0:
                out[str(p.get("productId"))] = float(price)
        return {"usd": out}
    return _fresh(f"prices-{int(group)}.json", PRICES_EVERY, get)


def price_of(product: dict) -> tuple[float | None, str]:
    """(today's price in this account's money, the day it's from) of a sealed product."""
    if not product.get("tcg") or not product.get("group"):
        return None, ""
    js = _prices(product["group"])
    usd = (js.get("usd") or {}).get(str(product["tcg"]))
    return (region.convert(usd, "USD"), time.strftime("%Y-%m-%d", time.localtime(js["at"]))) if usd else (None, "")


def search(products: list[dict], words: str, most: int = 30) -> list[dict]:
    clean = lambda s: re.sub(r"[^\w\s]", "", s.lower())       # noqa: E731
    asked = clean(words).split()
    if not asked:
        return []
    hits = [p for p in products if all(w in clean(f"{p['name']} {p['set_name']} {p['set']} {p['kind']}") for w in asked)]
    # Cases last (few people have one), and the shortest name first: "Foundations Bundle" before "... Bundle Case".
    return sorted(hits, key=lambda p: (p["kind"] == "Case", len(p["name"])))[:most]


# --- One account's list ----------------------------------------------------------------------

def load() -> dict:
    try:
        js = json.loads(accounts.user_file(FILE_NAME).read_text("utf-8"))
    except (OSError, ValueError):
        js = {}
    js = js if isinstance(js, dict) else {}
    return {k: [x for x in js.get(k) or [] if isinstance(x, dict) and x.get("id")] if isinstance(js.get(k), list) else []
            for k in ("sealed", "openings", "graded")}


def save(js: dict):
    write_json(accounts.user_file(FILE_NAME), js)


def _money(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("A price is a number, like 129.99") from None
    if not math.isfinite(v) or v < 0 or v > 10_000_000:
        raise ValueError("A price is a number, like 129.99")
    return round(v, 2)


def _count(value, most: int = 999) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("How many is a whole number") from None
    if not 1 <= n <= most:
        raise ValueError(f"How many is a number from 1 to {most}")
    return n


def _text(value, most: int) -> str:
    return " ".join(str(value or "").split())[:most]


def _find(items: list[dict], ident) -> dict:
    found = next((x for x in items if x["id"] == ident), None)
    if found is None:
        raise ValueError("That isn't on your list any more. Reload the page")
    return found


def put_sealed(js: dict, ask: dict):
    """Add a product, or change one that's there (ask has its id)."""
    if ask.get("id"):
        item = _find(js["sealed"], ask["id"])
    else:
        if len(js["sealed"]) >= MOST:
            raise ValueError("That's as many as the list holds")
        item = {"id": secrets.token_hex(6), "added": time.strftime("%Y-%m-%d")}
        known = next((p for p in catalogue() if p["id"] == ask.get("product")), None)
        if known:
            item |= {"product": known["id"], **{k: known[k] for k in ("name", "set", "set_name", "kind", "tcg", "group")}}
        elif name := _text(ask.get("name"), 100):
            item |= {"name": name, "kind": "Sealed"}
        else:
            raise ValueError("Pick a product, or type its name")
    item["qty"] = _count(ask.get("qty", item.get("qty", 1)))
    if "foil" in ask:                       # ticked: every card in it is a foil
        item["foil"] = ask["foil"] is True
    item["paid"] = _money(ask["paid"]) if "paid" in ask else item.get("paid")
    if "worth" in ask:                      # typed in, for something nobody lists a price of
        item["worth"] = _money(ask["worth"])
    if item not in js["sealed"]:
        js["sealed"].append(item)
    return item


def all_foil(item: dict) -> bool:
    """Is every card in this one a foil? What was ticked for it, else its name: the foil
    version of a Secret Lair drop is sold as "... Foil"."""
    said = item.get("foil")
    name = str(item.get("name") or "")         # ("... Non Foil" and "Non-Foil" are the regular ones)
    return said if isinstance(said, bool) else bool(re.search(r"\bfoil\b", name, re.I) and not re.search(r"\bnon[\s-]*foil\b", name, re.I))


_opening: dict = {}       # {the account's file: (when it changed, when its all-foil opening ends by itself or None)}


def opening_foil() -> bool:
    """Is this account opening something whose cards are all foils right now? Then what it
    scans is saved as foil (Nic, 2027-01-01: a foil drop's cards went in as regular ones).
    Asked at every look at a card, so the file is only read again when it changed."""
    path = accounts.user_file(FILE_NAME)
    try:
        changed = path.stat().st_mtime_ns
    except OSError:
        return False
    was = _opening.get(path)
    if was is None or was[0] != changed:
        try:
            o = running(load())
            until = datetime.fromisoformat(o["start"]) + OPEN_FOR if o and o.get("foil") else None
        except Exception:
            until = None
        if len(_opening) > 500:
            _opening.clear()
        was = _opening[path] = (changed, until)
    return was[1] is not None and was[1] > datetime.now()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def running(js: dict) -> dict | None:
    """The opening that's still counting, if there is one."""
    return next((o for o in js["openings"] if not o.get("end")), None)


def pulls(opening: dict, rows: list[dict], scanner) -> dict:
    """What was scanned while this one was open: {cards, value, unpriced, top}."""
    end = opening.get("end") or "9999"
    mine = [r for r in rows if not (r.get("Source") or "").strip() and opening["start"] <= (r.get("Scanned at") or "") <= end]
    items = holdings(mine, scanner.matcher, scanner.vault, getattr(scanner, "live", None)) if mine else []
    items.sort(key=lambda i: -(i["price"] or 0))
    return {"cards": sum(i["qty"] for i in items), "value": round(sum(i["value"] or 0 for i in items), 2),
            "unpriced": sum(i["qty"] for i in items if i["price"] is None),
            "top": [{k: i[k] for k in ("name", "set", "number", "foil", "price", "image", "qty")} for i in items[:8]]}


def finish(js: dict, scanner, rows: list[dict]):
    o = running(js)
    if o:
        o["end"] = _now()
        o["pulls"] = pulls(o, rows, scanner)       # kept as it was that day: cards get sold and traded


def open_one(js: dict, ident, scanner, rows: list[dict]) -> dict:
    item = _find(js["sealed"], ident)
    finish(js, scanner, rows)
    o = {"id": secrets.token_hex(6), "name": item["name"], "kind": item.get("kind", ""), "tcg": item.get("tcg", ""),
         "paid": item.get("paid"), "worth": price_of(item)[0] or item.get("worth"), "start": _now(), "end": "", "foil": all_foil(item),
         "item": dict(item, qty=1)}
    item["qty"] -= 1
    if item["qty"] <= 0:
        js["sealed"].remove(item)
    js["openings"].append(o)
    return o


def close_again(js: dict, ident):
    """Pressed by mistake: the box goes back on the shelf. Scanned cards stay in the collection."""
    o = _find(js["openings"], ident)
    was = o.get("item") or {}
    there = next((x for x in js["sealed"] if x["id"] == was.get("id")), None)
    if there:
        there["qty"] += 1
    elif was:
        js["sealed"].append(was)
    js["openings"].remove(o)


def _card(scanner, ident: str | None):
    """The card with this Scryfall ID: from our own list, or Scryfall for one newer than it."""
    if not ident:
        return None
    live = getattr(scanner, "live", None)
    return scanner.matcher.find_card(ident) or (live.card(ident) if live and re.fullmatch(r"[0-9a-f-]{36}", ident) else None)


def put_graded(js: dict, ask: dict, scanner):
    if ask.get("id"):
        item = _find(js["graded"], ask["id"])
    else:
        if len(js["graded"]) >= MOST:
            raise ValueError("That's as many as the list holds")
        card = _card(scanner, str(ask.get("card") or ""))
        name = card.name if card else _text(ask.get("name"), 150)
        if not name:
            raise ValueError("Pick the card first")
        item = {"id": secrets.token_hex(6), "added": time.strftime("%Y-%m-%d"), "name": name, "card": card.id if card else _text(ask.get("card"), 200),
                "set": (card.set_code if card else _text(ask.get("set"), 10)).upper(),
                "number": card.collector_number if card else _text(ask.get("number"), 12), "foil": ask.get("foil") is True}
    company = _text(ask.get("company", item.get("company")), 20) or "PSA"
    grade = _text(ask.get("grade", item.get("grade")), 12)
    if not grade:
        raise ValueError("Which grade did it get?")
    item |= {"company": company, "grade": grade, "cert": re.sub(r"[^\w-]", "", str(ask.get("cert", item.get("cert")) or ""))[:24],
             "paid": _money(ask["paid"]) if "paid" in ask else item.get("paid"),
             "worth": _money(ask["worth"]) if "worth" in ask else item.get("worth")}
    if item not in js["graded"]:
        # The copy in the collection is this one: it moves here, and can go back.
        key = f"{item['card']}#{'foil' if item['foil'] else 'normal'}"
        if ask.get("take") is True:
            path = accounts.collection_csv()
            with COLLECTION_LOCK:
                left, taken, short = take_copies(read_rows(path), {key: 1})
                if short or not taken:
                    raise ValueError("That copy isn't in your collection any more")
                write_rows(path, left)
            item["row"] = taken[0]
            if item["paid"] is None and "paid" not in ask:
                item["paid"] = _money(taken[0].get("Purchase price") or None)
        js["graded"].append(item)
    return item


def ungrade(js: dict, ident, back: bool):
    item = _find(js["graded"], ident)
    if back and item.get("row"):
        path = accounts.collection_csv()
        with COLLECTION_LOCK:
            write_rows(path, read_rows(path) + [item["row"]])
    js["graded"].remove(item)


def cert_link(company: str, cert: str) -> str:
    if not cert:
        return ""
    return {"PSA": f"https://www.psacard.com/cert/{cert}", "CGC": f"https://www.cgccards.com/certlookup/{cert}/"}.get(company, "")


def shown(js: dict, scanner, rows: list[dict] | None = None) -> dict:
    """The page's answer: every item with today's worth, and what it all comes to."""
    live = getattr(scanner, "live", None)
    sealed, graded = [], []
    for x in js["sealed"]:
        price, day = price_of(x)
        worth = price if price is not None else x.get("worth")
        sealed.append({**{k: x.get(k) for k in ("id", "name", "set_name", "kind", "qty", "paid", "added", "tcg")}, "price": price,
                       "worth": worth, "typed": price is None and worth is not None, "day": day, "foil": all_foil(x),
                       "gain": None if worth is None or x.get("paid") is None else round((worth - x["paid"]) * x["qty"], 2)})
    for x in js["graded"]:
        card = _card(scanner, x.get("card"))
        raw = card_price_dated(card, bool(x.get("foil")), scanner.vault, live)[0] if card else None
        graded.append({**{k: x.get(k) for k in ("id", "name", "card", "set", "number", "foil", "company", "grade", "cert", "paid", "worth", "added")},
                       "raw": raw, "link": cert_link(x.get("company", ""), x.get("cert", "")), "from_collection": bool(x.get("row")),
                       "gain": None if x.get("worth") is None or x.get("paid") is None else round(x["worth"] - x["paid"], 2)})
    openings = []
    for o in reversed(js["openings"]):
        got = o.get("pulls") or (pulls(o, rows, scanner) if rows is not None else {"cards": 0, "value": 0, "unpriced": 0, "top": []})
        cost = o.get("paid") if o.get("paid") is not None else o.get("worth")
        openings.append({**{k: o.get(k) for k in ("id", "name", "kind", "tcg", "paid", "worth", "start", "end", "foil")}, "pulls": got, "cost": cost,
                         "result": None if cost is None else round(got["value"] - cost, 2)})
    everything = [(s["worth"], s["paid"], s["qty"]) for s in sealed] + [(g["worth"], g["paid"], 1) for g in graded]
    both = [(w, p, n) for w, p, n in everything if w is not None and p is not None]
    return {"sealed": sealed, "graded": graded, "openings": openings, "companies": COMPANIES,
            "totals": {"worth": round(sum(w * n for w, _, n in everything if w is not None), 2), "items": sum(n for _, _, n in everything),
                       "paid": round(sum(p * n for _, p, n in everything if p is not None), 2),
                       "gain": round(sum((w - p) * n for w, p, n in both), 2) if both else None}}


# --- Web routes ------------------------------------------------------------------------------

def add_sealed_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def rows() -> list[dict]:
        with scanner.lock:
            return read_rows(accounts.collection_csv())

    def answer(js: dict):
        """(cards are read only while something is being opened)"""
        o = running(js)
        if o and datetime.fromisoformat(o["start"]) + OPEN_FOR < datetime.now():
            with _lock:
                js = load()
                finish(js, scanner, rows())
                save(js)
            o = None
        return jsonify(shown(js, scanner, rows() if o else None))

    def changing(fn):
        with _lock:
            js = load()
            try:
                fn(js)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            save(js)
        return answer(js)

    @app.get("/sealed")
    def sealed_page():
        return send_from_directory(web_dir, "sealed.html")

    @app.get("/api/sealed")
    def sealed_get():
        return answer(load())

    @app.get("/api/sealed/find")
    def sealed_find():
        products = catalogue()
        if not products:
            return jsonify({"error": "The list of products can't be fetched just now. Try again later"}), 502
        return jsonify({"products": search(products, request.args.get("q", "")[:80])})

    @app.get("/api/sealed/price/<product>")
    def sealed_price(product):
        p = next((p for p in catalogue() if p["id"] == product), None)
        price, day = price_of(p) if p else (None, "")
        return jsonify({"price": price, "day": day})

    @app.post("/api/sealed/save")
    def sealed_save():
        return changing(lambda js: put_sealed(js, body()))

    @app.post("/api/sealed/remove")
    def sealed_remove():
        return changing(lambda js: js["sealed"].remove(_find(js["sealed"], body().get("id"))))

    @app.post("/api/sealed/open")
    def sealed_open():
        return changing(lambda js: open_one(js, body().get("id"), scanner, rows()))

    @app.post("/api/sealed/done")
    def sealed_done():
        return changing(lambda js: finish(js, scanner, rows()))

    @app.post("/api/sealed/unopen")
    def sealed_unopen():
        return changing(lambda js: close_again(js, body().get("id")))

    @app.post("/api/sealed/forget")
    def sealed_forget():
        """Take a finished opening off the list."""
        return changing(lambda js: js["openings"].remove(_find(js["openings"], body().get("id"))))

    @app.post("/api/sealed/graded/save")
    def graded_save():
        return changing(lambda js: put_graded(js, body(), scanner))

    @app.post("/api/sealed/graded/remove")
    def graded_remove():
        """{id, back: put the copy it came from back in the collection}"""
        return changing(lambda js: ungrade(js, body().get("id"), body().get("back") is True))
