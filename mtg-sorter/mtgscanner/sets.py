"""The Sets page: how much of each set you own, what's missing, and spare copies to trade.

A set's size is the number of its cards in the card database (build_db.py --sets adds
whole sets): every printing the database knows for that set, its extra-numbered variants
included. A set that has such variants also says how much of its main cards you have,
which is what a binder of the set holds.
"""

import re
from collections import Counter

from flask import jsonify, request, send_from_directory

from . import accounts
from .decks import name_key
from .library import holdings, read_rows, row_foil, row_proxy, qty
from .sorting import card_price

PLAYSET = 4  # copies most players keep of a card; the rest are spares
BASIC_LANDS = {"plains", "island", "swamp", "mountain", "forest", "wastes"}


def number_key(number: str):
    """Collector numbers in the order printed: 2 before 10, 10a after 10."""
    m = re.match(r"(\d+)(.*)", number or "")
    return (0, int(m.group(1)), m.group(2)) if m else (1, 0, number or "")


# --- A set's main cards and its special versions -----------------------------------------
#
# A new set is its main cards (Star Trek: numbers 1 to 326), and then the same cards again as
# special versions: borderless, showcase, extended art, foil-only (numbers 327 and up, 261 of
# them). Someone filling a binder by card number, or asking how complete a set is, means the
# main cards. The card database only keeps each card's number, name and prices, so the split
# is read from those: a name that comes a second time further on is a special version.

MAIN, EXTRA, SPECIAL = "main", "extra", "special"
LOOK_AHEAD = 10        # cards looked at to tell where the special versions begin
MOSTLY = 0.7           # this share of them has to be cards that came before
FEW_NEW = 0.25         # main cards are under this share: a deck set, its other cards count as main
BIGGEST_SET = 1500     # more cards than this is a list of drops (Secret Lair, The List), not a set


def _basic_land(key: str) -> bool:
    return key in BASIC_LANDS or (key.startswith("snow-covered ") and key[len("snow-covered "):] in BASIC_LANDS)


def _marked(number: str) -> bool:
    """12★ or 450†: a sign after the number marks another version of card 12 (12a is a second
    picture of it, or one half of it, and counts like any card)."""
    m = re.match(r"\d+(.*)", number or "")
    return bool(m and m.group(1) and not m.group(1).isalpha())


def parts(cards: list[tuple], set_name: str = "") -> list[str]:
    """What each card of one set is: MAIN, EXTRA or SPECIAL. cards: (collector number, name,
    price, foil price) in any order; the answer is in the same order.

    MAIN is the set as numbered: every card up to where the special versions begin, with its
    basic lands (which come in several pictures). SPECIAL is a card that came before under
    another number, or a number with a sign after it. EXTRA is a new card numbered after the
    special versions began (Foundations' starter cards, a deck's reprints): not a special
    version of anything, but not in the boosters' main run either."""
    if not cards:
        return []
    if len(cards) > BIGGEST_SET or (set_name or "").strip().lower().endswith("tokens"):
        return [MAIN] * len(cards)        # tokens share names (Copy, Soldier) without being versions
    order = sorted(range(len(cards)), key=lambda i: number_key(str(cards[i][0] or "")))
    numbers = [str(cards[i][0] or "") for i in order]
    keys = [name_key(str(cards[i][1] or "")) for i in order]
    count = Counter(keys)
    # Set aside from the start: a marked number, and a one-of-one numbered 0 of a card in the set.
    aside = [_marked(n) or (n == "0" and count[k] > 1) for n, k in zip(numbers, keys)]
    total = len(keys)

    # Where the special versions begin: the first card that came before (and not just before:
    # 1a, 1b and 1c are pictures of one card), followed mostly by more cards that came before.
    begin, last = total, {}
    repeats = [False] * total
    for i, k in enumerate(keys):
        if aside[i] or _basic_land(k):
            continue
        if k in last and i - last[k] > 1:
            repeats[i] = True
            if begin == total:
                before = {keys[j] for j in range(i) if not aside[j]}
                ahead = [keys[j] for j in range(i, total) if not aside[j] and not _basic_land(keys[j])][:LOOK_AHEAD]
                if sum(x in before for x in ahead) >= MOSTLY * len(ahead):
                    begin = i
        last[k] = i

    found: list[str] = []
    seen: set[str] = set()
    for i, k in enumerate(keys):
        price, foil = cards[order[i]][2], cards[order[i]][3]
        if aside[i]:
            part = SPECIAL
        elif i < begin:
            part = SPECIAL if repeats[i] else MAIN
        elif _basic_land(k):
            part = SPECIAL if price is None and foil is not None else EXTRA   # foil only: a special land
        elif k in seen:
            part = EXTRA if keys[i - 1] == k and found[-1] == EXTRA else SPECIAL
        else:
            part = EXTRA
        if not aside[i]:
            seen.add(k)
        found.append(part)
    if found.count(MAIN) < FEW_NEW * (found.count(MAIN) + found.count(EXTRA)):
        found = [MAIN if part == EXTRA else part for part in found]
    out = [MAIN] * total
    for place, i in enumerate(order):
        out[i] = found[place]
    return out


def split_sets(matcher, listed: list[tuple]) -> dict[str, dict[str, str]]:
    """{SET: {collector number: its part}} for every set in the card database. Worked out once
    and kept until the list of sets (their names and sizes) changes: it reads every card."""
    key = tuple(tuple(row) for row in listed)
    kept = matcher.__dict__.get("_set_split")
    if kept is None or kept[0] != key:
        names = {code: name for code, name, _total in listed}
        found = {}
        for code, cards in matcher.set_lists().items():
            found[code] = dict(zip((c[0] for c in cards), parts(cards, names.get(code) or "")))
        kept = matcher.__dict__["_set_split"] = (key, found)
    return kept[1]


def owned_by_set(rows: list[dict]) -> dict[str, dict[str, dict]]:
    """{SET: {collector number: {"qty": n, "foil": n}}} from the collection rows. Proxies
    don't count: a set is only done with the real cards."""
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        if row_proxy(r):
            continue
        code = (r.get("Set code") or "").strip().upper()
        number = (r.get("Collector number") or "").strip()
        if not code or not number:
            continue
        o = out.setdefault(code, {}).setdefault(number, {"qty": 0, "foil": 0})
        o["qty"] += qty(r)
        if row_foil(r):
            o["foil"] += qty(r)
    return out


def _price(card, vault, live):
    return card_price(card, False, vault, live)[0]


def progress(matcher, rows: list[dict], vault=None, live=None) -> list[dict]:
    """Every set in the database: how many of its cards you have, sets you've started first."""
    owned = owned_by_set(rows)
    listed = matcher.sets()
    split = split_sets(matcher, listed)
    out = []
    for code, name, total in listed:
        have = owned.get(code, {})
        kinds = split.get(code, {})
        # Only numbers the database has for the set count, the same as the set's own page
        # (a variant or promo number it doesn't know would make a set look complete).
        n = len(have.keys() & kinds.keys())
        entry = {"set": code, "name": name or code, "total": total, "owned": n,
                 "copies": sum(o["qty"] for o in have.values()),
                 "percent": round(100 * n / total, 1) if total else 0}
        main = sum(part == MAIN for part in kinds.values())
        if 0 < main < len(kinds):      # the set has special versions or extras: its main cards apart
            mine = sum(kinds.get(number) == MAIN for number in have)
            entry["main"] = {"total": main, "owned": mine, "percent": round(100 * mine / main, 1)}
        out.append(entry)

    def order(s):       # sets you've started first, the fullest (by its main cards) on top
        shown = s.get("main") or s
        return (-(s["owned"] > 0), -shown["percent"], -shown["owned"], s["name"])
    out.sort(key=order)
    return out


def set_detail(matcher, code: str, rows: list[dict], vault=None, live=None) -> dict | None:
    cards = matcher.set_cards(code)
    if not cards:
        return None
    have = owned_by_set(rows).get(code.upper(), {})
    cards = sorted(cards, key=lambda c: number_key(c.collector_number))
    kinds = parts([(c.collector_number, c.name, c.price_usd, c.price_usd_foil) for c in cards], cards[0].set_name or "")
    items = []
    for c, part in zip(cards, kinds):
        o = have.get(c.collector_number) or {"qty": 0, "foil": 0}
        price = _price(c, vault, live)
        items.append({"id": c.id, "name": c.name, "number": c.collector_number, "rarity": (c.rarity or "").lower(),
                      "price": price, "qty": o["qty"], "foil": o["foil"], "part": part,
                      "image": f"https://api.scryfall.com/cards/{c.id}?format=image&version=grid"})
    missing = [i for i in items if not i["qty"]]
    by_rarity: dict[str, dict] = {}
    for i in items:
        r = by_rarity.setdefault(i["rarity"] or "unknown", {"total": 0, "owned": 0})
        r["total"] += 1
        r["owned"] += 1 if i["qty"] else 0
    return {
        "set": code.upper(), "name": cards[0].set_name or code.upper(),
        "total": len(items), "owned": len(items) - len(missing),
        "missing_value": round(sum(i["price"] or 0 for i in missing), 2),
        "owned_value": round(sum((i["price"] or 0) * i["qty"] for i in items if i["qty"]), 2),
        "by_rarity": by_rarity,
        "cards": items,
    }


def spares(items: list[dict], keep: int = PLAYSET, lands: bool = False) -> list[dict]:
    """Cards you have more than `keep` copies of (any printing counts toward the copies
    you keep), most valuable spares first. Basic lands are left out unless asked.
    Proxies aren't spares: nobody trades for one."""
    by_name: dict[str, list[dict]] = {}
    for it in items:
        if it.get("proxy"):
            continue
        by_name.setdefault(name_key(it["name"]), []).append(it)
    out = []
    for key, group in by_name.items():
        if not lands and key in BASIC_LANDS:
            continue
        total = sum(it["qty"] for it in group)
        extra = total - keep
        if extra <= 0:
            continue
        # Keep the best copies, offer the cheapest ones as spares.
        cheap_first = sorted(group, key=lambda it: (it["price"] is None, it["price"] or 0))
        offered, left = [], extra
        for it in cheap_first:
            if left <= 0:
                break
            n = min(left, it["qty"])
            offered.append({k: it[k] for k in ("key", "id", "name", "set", "number", "foil", "price", "image")} | {"spare": n})
            left -= n
        out.append({"name": group[0]["name"], "have": total, "spare": extra, "printings": offered,
                    "value": round(sum((p["price"] or 0) * p["spare"] for p in offered), 2)})
    out.sort(key=lambda s: (-s["value"], -s["spare"], s["name"]))
    return out


def add_sets_routes(app, scanner, web_dir):
    def rows():
        with scanner.lock:
            return read_rows(accounts.collection_csv())

    @app.get("/sets")
    def sets_page():
        return send_from_directory(web_dir, "sets.html")

    @app.get("/api/sets")
    def sets_list():
        return jsonify({"sets": progress(scanner.matcher, rows(), scanner.vault, getattr(scanner, "live", None))})

    @app.get("/api/sets/<code>")
    def sets_one(code):
        found = set_detail(scanner.matcher, code, rows(), scanner.vault, getattr(scanner, "live", None))
        if found is None:
            return jsonify({"error": "That set isn't in the card database"}), 404
        return jsonify(found)

    @app.get("/api/spares")
    def spares_list():
        try:
            keep = max(0, min(99, int(request.args.get("keep", PLAYSET))))
        except ValueError:
            keep = PLAYSET
        items = holdings(rows(), scanner.matcher, scanner.vault, getattr(scanner, "live", None))
        found = spares(items, keep, request.args.get("lands") == "1")
        return jsonify({"keep": keep, "spares": found, "cards": sum(s["spare"] for s in found),
                        "value": round(sum(s["value"] for s in found), 2)})
