"""Scan-out: take a sold pile off the collection by running it through the sorter.

Selling a stack used to mean finding each card on the Collection page and deleting it one
by one. Now the sold pile goes through the sorter with sort only on (nothing is saved),
and the run's **Sold: take these off my collection** button removes one copy of each card
it read. The copies go to Recently deleted ("Sold in the run of ..."), so a card read
wrong can be put back, and a run is taken off only once.
"""

import threading

from . import trash
from .collection import COLLECTION_LOCK
from .library import _same, qty, read_rows, write_rows

_LOCK = threading.Lock()


def why(run_id: str) -> str:
    return f"Sold in the run of {run_id}"


def done_before(path, run_id: str) -> bool:
    return any(e["why"] == why(run_id) for e in trash.listing(path))


def read_cards(run: dict, matcher) -> list[tuple[str, bool, str, float]]:
    """(card id, foil, name, price) for each card the run read."""
    from .run_add import card_of
    out = []
    for c in run.get("cards") or []:
        if not isinstance(c, dict) or c.get("status") != "saved":
            continue
        card = card_of(matcher, c)
        if card is not None:
            out.append((card.id, bool(c.get("foil")), card.name, float(c.get("price") or 0)))
        elif c.get("name"):   # not in this computer's card list (a newer set): the run's own id still
            out.append((str(c.get("id") or ""), bool(c.get("foil")), str(c["name"]),   # finds its row
                        float(c.get("price") or 0)))
    return out


def take_off(path, run_id: str, cards: list[tuple[str, bool, str, float]]) -> dict:
    """Remove one copy of each card from the collection at `path` (a real copy before a proxy,
    the newest first). Returns {"removed", "value", "missing": names not in the collection}.
    ValueError when this run was taken off already."""
    with _LOCK, COLLECTION_LOCK:
        if done_before(path, run_id):
            raise ValueError("This run's cards were taken off the collection already. "
                             "Recently deleted on the Collection page has them.")
        rows = read_rows(path)
        gone, missing, value = [], [], 0.0
        for card_id, foil, name, price in cards:
            hit = None
            for proxy in (False, True):
                found = [i for i, r in enumerate(rows) if r is not None and _same(r) == (card_id, foil, proxy)]
                if found:
                    hit = found[-1]
                    break
            if hit is None:
                missing.append(name)
                continue
            row = rows[hit]
            n = qty(row)
            gone.append(dict(row, Quantity="1"))
            if n > 1:
                rows[hit] = dict(row, Quantity=str(n - 1))
            else:
                rows[hit] = None
            value += price
        if gone:
            write_rows(path, [r for r in rows if r is not None])
            trash.keep(path, gone, why(run_id))
    return {"removed": len(gone), "value": round(value, 2), "missing": missing}
