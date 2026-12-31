"""Filling decks while sorting: "in this deck, until it has them all".

Nic, 2026-12-26: "Fill up the necessary lands for my decks, then when it's complete the
rest could go into bin 4". A deck condition with "fill" on counts the copies it sends to
the deck. Wilhelt lists 17 Swamps: the first 17 go to its bin, the 18th is the next rule's.

The count goes on from run to run (filling a deck takes more than one hopper) and is kept
on the computer that sorts, in data/deck_fill.json: {deck id: {name key: copies}}. The
Bins page shows it and can start a deck again or call it full. It counts what the sorter
dropped, not what was in the deck before: nobody has told it that.

The cards owed in an accepted trade are counted the same way (offers.owed), under the
trade's id and by printing: "id#foil" and not a name, as a trade is for one printing.
"""

import json
import logging
import threading

from . import config
from .card_facts import name_key

log = logging.getLogger(__name__)
_lock = threading.Lock()
MAX_DECKS, MAX_CARDS = 500, 1000


def needs(rows: list[dict]) -> dict[str, int]:
    """{name key: copies} a decklist asks for (decks.parse rows, basic lands too)."""
    out: dict[str, int] = {}
    for r in rows:
        key = name_key(r["name"])
        out[key] = out.get(key, 0) + r["qty"]
    return out


def clean_needs(data) -> dict:
    """{deck id: {name key: copies}} as it came over the network or from the file."""
    out = {}
    for deck, cards in list(data.items())[:MAX_DECKS] if isinstance(data, dict) else []:
        if isinstance(cards, dict):
            out[str(deck)[:60]] = {str(k)[:150]: int(n) for k, n in list(cards.items())[:MAX_CARDS]
                                   if isinstance(n, int) and not isinstance(n, bool) and n > 0}
    return out


def room(wanted: dict, key: str, filled: dict) -> str | None:
    """The first deck that still wants a copy of this card, or None."""
    return next((d for d, cards in wanted.items() if filled.get(d, {}).get(key, 0) < cards.get(key, 0)), None)


def note(rules: dict, n: int | None, ask, filled: dict) -> str | None:
    """Rule `n` took this card: count it for the deck it fills, and return the deck. A card
    another rule sends to the same bin (a nicer copy of that land) fills the deck as well."""
    from . import sort_rules
    if not n:
        return None
    hit = rules["rules"][n - 1]
    for r in [hit] + [r for r in rules["rules"] if r is not hit and r["bin"] == hit["bin"] and r.get("on", True)]:
        for c in r["conds"]:
            if sort_rules.counted(c) and sort_rules.fits(r, ask):
                key = ask.printing() if c["f"] == "trade" else ask.key
                deck = room(sort_rules.fill_needs(c), key, filled)
                if deck is not None:
                    got = filled.setdefault(deck, {})
                    got[key] = got.get(key, 0) + 1
                    return deck
    return None


# --- The count, on the computer that sorts --------------------------------------------

def _file():
    return config.DATA_DIR / "deck_fill.json"


def load() -> dict:
    try:
        return clean_needs(json.loads(_file().read_text()))
    except (OSError, ValueError):
        return {}


def save(filled: dict):
    """Never stops a run: a count that can't be written is only logged."""
    try:
        with _lock:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = _file().with_suffix(".tmp")
            tmp.write_text(json.dumps(filled))
            tmp.replace(_file())
    except OSError:
        log.exception("Couldn't write the count of cards for the decks")


def progress(rules: dict, filled: dict) -> list[dict]:
    """For the Bins page: each deck being filled, [{deck, name, bin, need, have, cards:
    [{name, key, need, have}]}], with the cards its rule can take (its lands, say)."""
    from . import card_facts, sort_rules
    from .bins_check import _Named
    decks, out = sort_rules.deck_info(), {}
    trades = {}
    if any(c["f"] == "trade" for r in rules["rules"] for c in r["conds"]):
        from . import accounts, offers
        trades = {t["id"]: t for t in offers.owed(accounts.current())}
    for r in rules["rules"]:
        for c in r["conds"] if r.get("on", True) else []:
            if not sort_rules.counted(c):
                continue
            if c["f"] == "trade":
                for one in sort_rules.fill_needs(c):
                    if one in trades and one not in out:
                        got = filled.get(one, {})
                        out[one] = {"deck": one, "name": f"Trade with {trades[one]['name']}", "trade": True, "bin": r["bin"],
                                    "cards": {x["key"]: {"key": x["key"], "name": x["name"] + (" (foil)" if x["foil"] else ""),
                                                         "need": x["qty"], "have": min(x["qty"], got.get(x["key"], 0))}
                                              for x in trades[one]["cards"]}}
                continue
            free = {**r, "conds": [x for x in r["conds"] if x is not c]}
            for deck, cards in sort_rules.fill_needs(c).items():
                d = out.setdefault(deck, {"deck": deck, "name": decks.get(deck, {}).get("name", "A deck"),
                                          "bin": r["bin"], "cards": {}})
                for key, n in cards.items():
                    if key not in d["cards"] and (not free["conds"] or sort_rules.fits(free, _Named(key), False, 1.0)):
                        d["cards"][key] = {"key": key, "name": (card_facts.row(key) or {}).get("n", key), "need": n,
                                           "have": min(n, filled.get(deck, {}).get(key, 0))}
    for d in out.values():
        d["cards"] = sorted(d["cards"].values(), key=lambda x: (x["have"] - x["need"], x["name"]))
        d["need"], d["have"] = (sum(x[k] for x in d["cards"]) for k in ("need", "have"))
    return [d for d in out.values() if d["cards"]]
