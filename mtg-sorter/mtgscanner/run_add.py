"""Adding a sort run's cards to the collection afterwards.

A sort-only run ("Already in my collection") reads its cards and drops them in their bins
without saving them. When they turn out not to be in the collection after all, the run is
over and the cards are spread over the bins: on 2026-12-17 a run of 69 real cards went
unsaved that way, and every card had to be put in again by hand.

The run's record (run_log.py) has each card it read, so nothing is lost any more: a run
that didn't save keeps an "Add to my collection" button, for all its cards or for the
ones ticked on its review list, and the pages ask about it when the run ends. A card is
added once: the record notes which ones were, so a second press adds only the rest.

The cards go into the collection the sorter's scanner saves into, stamped with the time
they are added, so on a sorter that follows a server they travel there like any card it
saves (pi_sync.py).
"""

import logging
import threading
from datetime import datetime

from . import run_log
from .collection import COLUMNS, append_rows
from .sorting import card_price

log = logging.getLogger(__name__)

_LOCK = threading.Lock()      # one add at a time: a record is read, added from and written back


def card_of(matcher, row: dict):
    """The card a run's row is: by its id, or for a record from before the id was kept, by
    its set and collector number (and its name, when a set has that number twice)."""
    card = None
    if row.get("id"):
        try:
            card = matcher.find_card(str(row["id"]))
        except Exception:
            card = None
    if card is None and row.get("set") and row.get("number") not in (None, ""):
        try:
            same = [c for c in matcher.set_cards(str(row["set"]))
                    if str(c.collector_number).lower() == str(row["number"]).lower()]
        except Exception:
            same = []
        named = [c for c in same if c.name == row.get("name")] or same
        card = named[0] if len(named) == 1 else None
    return card


def review(run: dict) -> dict:
    """What the review list shows of a kept run: the cards that can still be added."""
    cards = [{"n": c.get("n"), "name": c.get("name"), "set": c.get("set"), "number": c.get("number"),
              "foil": bool(c.get("foil")), "price": c.get("price"), "bin": c.get("bin"),
              "bin_label": c.get("bin_label"), "by_name": bool(c.get("by_name")), "by_hand": c.get("by_hand")}
             for c in run_log.unsaved(run)]
    every = run.get("cards") or []
    return {"id": run.get("id"), "started_at": run.get("started_at"), "save": run.get("save"),
            "cards": cards, "added": sum(1 for c in every if isinstance(c, dict) and c.get("added")),
            "left": bool(run.get("left")),
            "value": round(sum(c["price"] or 0 for c in cards), 2)}


def add(run_id: str, scanner, only=None) -> dict:
    """Add a kept run's unsaved cards to the collection `scanner` saves into: all of them,
    or the ones whose numbers are in `only`. Returns {"added", "value", "numbers",
    "missing" (names of cards this database no longer has), "left_over" (still unsaved)}.
    LookupError when no such run is kept."""
    with _LOCK:
        run = run_log.read(run_id)
        if run is None:
            raise LookupError("No such run is kept")
        todo = run_log.unsaved(run)
        if only is not None:
            wanted = {int(n) for n in only if isinstance(n, int) and not isinstance(n, bool)}
            todo = [c for c in todo if c.get("n") in wanted]
        path = scanner.collection()
        now = datetime.now().isoformat(timespec="seconds")
        rows, numbers, missing, value = [], [], [], 0.0
        for c in todo:
            card = card_of(scanner.matcher, c)
            if card is None:
                missing.append(str(c.get("name") or f"card {c.get('n')}"))
                continue
            foil = bool(c.get("foil"))
            try:
                cad, source = card_price(card, foil, getattr(scanner, "vault", None), getattr(scanner, "live", None))
            except Exception:
                log.exception("Couldn't price %s", card.name)
                cad, source = None, ""
            row = dict.fromkeys(COLUMNS, "")
            row.update({"Name": card.name, "Quantity": 1, "Set code": card.set_code.upper(), "Set name": card.set_name,
                        "Collector number": card.collector_number, "Foil": "foil" if foil else "normal",
                        "Rarity": card.rarity, "Scryfall ID": card.id, "Price CAD": "" if cad is None else f"{cad:.2f}",
                        "Price source": source, "Bin": c.get("bin_label") or "", "Scanned at": now,
                        "Source": getattr(scanner, "owner", "") or ""})
            rows.append(row)
            numbers.append(c.get("n"))
            value += cad or 0
            c["added"] = now
        if rows:
            append_rows(path, rows)
            run["added_at"] = now
            run.pop("left", None)
            if not run_log.rewrite(run_id, run):
                # the cards are in the collection; the record just couldn't say so
                log.warning("Run %s: %d cards were added, but its record couldn't be marked", run_id, len(rows))
        return {"added": len(rows), "value": round(value, 2), "numbers": numbers, "missing": missing,
                "left_over": len(run_log.unsaved(run)), "at": now}


def leave(run_id: str, left: bool = True) -> bool:
    """Note that a run's cards are to be left out (the pages stop asking; the button in the
    list of past runs stays). LookupError when no such run is kept."""
    with _LOCK:
        run = run_log.read(run_id)
        if run is None:
            raise LookupError("No such run is kept")
        run["left"] = bool(left)
        return run_log.rewrite(run_id, run)
