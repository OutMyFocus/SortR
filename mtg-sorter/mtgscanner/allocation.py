"""Which deck holds which copy (the Decks page's "Shared cards" panel).

Your saved decks all draw on the one collection. When two decks list the same card and
you own one copy, only one of them can be sleeved up. This works that out for every
card your decks use:

  need     copies your decks list, all decks together
  real     real copies you own; proxy: proxies you own
  free     copies no deck uses (real ones first)
  to_buy   real copies you'd still have to buy for every deck to have its own
  missing  of those, the ones with nothing standing in (not even a proxy)
  proxied  of those, the ones a proxy stands in for (a proxy you own, or a deck marked
           "complete with proxies")

Basic lands, Maybeboard and Tokens never count, as on the rest of the Decks page.
"""

from flask import jsonify

from . import accounts
from .decks import BASICS, EXTRA_SECTIONS, _cheapest_known, load_decks, name_key, parse
from .library import qty, read_rows, row_proxy

MAX_LISTED = 400


def deck_needs(deck: dict) -> dict[str, tuple[str, int]]:
    """{name key: (name as the deck writes it, copies)} for one deck's real slots."""
    out: dict[str, tuple[str, int]] = {}
    for w in parse(deck.get("text", "")):
        key = name_key(w["name"])
        if w["section"] in EXTRA_SECTIONS or key in BASICS:
            continue
        out[key] = (out.get(key, (w["name"], 0))[0], out.get(key, ("", 0))[1] + w["qty"])
    return out


def allocate(decks: list[dict], rows: list[dict]) -> list[dict]:
    """One entry per card any deck uses, most contested first."""
    real: dict[str, int] = {}
    proxy: dict[str, int] = {}
    for r in rows:
        key = name_key(r.get("Name") or "")
        book = proxy if row_proxy(r) else real
        book[key] = book.get(key, 0) + qty(r)
    cards: dict[str, dict] = {}
    for d in decks:
        name = str(d.get("name") or "Untitled deck")
        for key, (shown, n) in deck_needs(d).items():
            c = cards.setdefault(key, {"key": key, "name": shown, "decks": [], "need": 0, "_plain": 0})
            c["decks"].append({"id": d.get("id", ""), "name": name, "qty": n, "proxied": bool(d.get("proxied"))})
            c["need"] += n
            if not d.get("proxied"):
                c["_plain"] += n          # decks that want a card of their own
    out = []
    for key, c in cards.items():
        have_real, have_proxy = real.get(key, 0), proxy.get(key, 0)
        to_buy = max(0, c["need"] - have_real)
        missing = max(0, c.pop("_plain") - have_real - have_proxy)
        out.append(c | {"real": have_real, "proxy": have_proxy,
                        "free": max(0, have_real + have_proxy - c["need"]),
                        "to_buy": to_buy, "missing": missing, "proxied": to_buy - missing,
                        "shared": len(c["decks"]) > 1})
    out.sort(key=lambda c: (-c["missing"], -len(c["decks"]), -c["to_buy"], c["name"].lower()))
    return out


def uses(decks: list[dict], rows: list[dict]) -> dict[str, dict]:
    """{name key: {decks: [{name, qty}], need, real, proxy, free}} for the Collection page."""
    return {c["key"]: {k: c[k] for k in ("decks", "need", "real", "proxy", "free")} for c in allocate(decks, rows)}


def add_allocation_routes(app, scanner):
    @app.get("/api/decks/allocation")
    def decks_allocation():
        """{decks, shared: cards two or more decks use, buy: cards to buy for real, totals}."""
        decks = load_decks()
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        cards = allocate(decks, rows)
        buy = [c for c in cards if c["to_buy"]]
        for c in buy[:MAX_LISTED]:
            card, price = _cheapest_known(scanner.matcher, c["name"], scanner.vault, None)
            c["price"] = price
            c["cost"] = None if price is None else round(price * c["to_buy"], 2)
            c["image"] = f"https://api.scryfall.com/cards/{card.id}?format=image&version=small" if card else ""
        shared = [c for c in cards if c["shared"]]
        return jsonify({
            "decks": [{"id": d.get("id", ""), "name": d.get("name") or "Untitled deck", "proxied": bool(d.get("proxied"))}
                      for d in decks],
            "shared": shared[:MAX_LISTED],
            "buy": buy[:MAX_LISTED],
            "uses": {c["key"]: {"decks": [{"name": d["name"], "qty": d["qty"]} for d in c["decks"]],
                                "need": c["need"], "free": c["free"]} for c in cards},
            "totals": {"cards": len(cards), "shared": len(shared),
                       "short": sum(1 for c in shared if c["real"] + c["proxy"] < c["need"]),
                       "to_buy": sum(c["to_buy"] for c in buy), "missing": sum(c["missing"] for c in buy),
                       "proxied": sum(c["proxied"] for c in buy),
                       "cost": round(sum(c.get("cost") or 0 for c in buy), 2)},
        })
