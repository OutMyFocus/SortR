"""Recently deleted cards: kept 30 days, so a delete can be put back.

Deleting a card on the Collection page (or fewer copies, or many at once with Select, or a
whole imported source) used to be for good: the only way back was a whole backup, which
also takes back everything saved since. Now the rows that go are kept in trash.json next
to that account's collection.csv, with when and why, and the Collection page's Recently
deleted puts any of them back as they were (price paid, tags, place and all).

Entries older than KEEP_DAYS go, and only the newest MAX_ROWS rows are kept, so the file
stays small. It's in every backup like the rest of the account's files.
"""

import json
import logging
import os
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path

from .collection import COLLECTION_LOCK

log = logging.getLogger(__name__)

NAME = "trash.json"
KEEP_DAYS = 30
MAX_ROWS = 20_000   # rows kept at most, newest first: a few MB
_lock = threading.Lock()


def path_for(collection: Path) -> Path:
    """Each collection's own trash: data/trash.json for the owner's, users/<name>/trash.json."""
    return collection.with_name(NAME)


def _load(path: Path) -> list[dict]:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in items if isinstance(e, dict) and isinstance(e.get("rows"), list)] if isinstance(items, list) else []


def _fresh(items: list[dict]) -> list[dict]:
    """Newest first, none older than KEEP_DAYS, at most MAX_ROWS rows in all."""
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    items = sorted((e for e in items if str(e.get("at", "")) >= cutoff), key=lambda e: e.get("at", ""), reverse=True)
    out, rows = [], 0
    for e in items:
        if rows + len(e["rows"]) > MAX_ROWS and out:
            break
        out.append(e)
        rows += len(e["rows"])
    return out


def _save(path: Path, items: list[dict]):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(items, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def keep(collection: Path, rows: list[dict], why: str):
    """Keep these deleted rows for KEEP_DAYS. Never raises: a delete mustn't fail because
    its copy couldn't be kept."""
    rows = [dict(r) for r in rows if r and (r.get("Name") or "").strip()]
    if not rows:
        return
    entry = {"id": secrets.token_hex(6), "at": datetime.now().isoformat(timespec="seconds"), "why": why, "rows": rows}
    path = path_for(collection)
    try:
        with _lock:
            _save(path, _fresh([entry] + _load(path)))
    except OSError as e:
        log.warning("Deleted cards couldn't be kept in %s: %s", path, e)


def _copies(rows: list[dict]) -> int:
    n = 0
    for r in rows:
        try:
            n += max(1, int(float(r.get("Quantity") or 1)))
        except (ValueError, OverflowError):
            n += 1
    return n


def listing(collection: Path) -> list[dict]:
    """What the Recently deleted list shows, newest first."""
    out = []
    for e in _fresh(_load(path_for(collection))):
        names = list(dict.fromkeys((r.get("Name") or "").strip() for r in e["rows"]))
        out.append({"id": e["id"], "at": e["at"], "why": e.get("why", ""), "copies": _copies(e["rows"]),
                    "names": names[:6], "more": max(0, len(names) - 6),
                    "cards": [{"name": (r.get("Name") or "").strip(), "set": r.get("Set code", ""),
                               "number": r.get("Collector number", ""), "foil": r.get("Foil", ""),
                               "qty": r.get("Quantity", "1"), "id": r.get("Scryfall ID", "")}
                              for r in e["rows"][:60]]})
    return out


def put_back(collection: Path, entry_id: str) -> int:
    """Put a deleted entry's rows back in the collection, as they were. Returns how many
    copies went back; 0 if there's no such entry (put back already, or too old)."""
    from .library import read_rows, write_rows   # library uses keep(): import here, not at the top
    path = path_for(collection)
    with COLLECTION_LOCK, _lock:
        items = _fresh(_load(path))
        entry = next((e for e in items if e.get("id") == entry_id), None)
        if entry is None:
            return 0
        rows = read_rows(collection)
        write_rows(collection, rows + [dict(r) for r in entry["rows"]])
        _save(path, [e for e in items if e is not entry])
    return _copies(entry["rows"])
