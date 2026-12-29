"""The site's store prices, on the sorter's Pi.

The app runs twice (pi_sync.py): the server keeps the cards and reads their store prices
all day (price_watch.py), and the sorter's Pi reads the cards and picks their bins. The Pi
priced a card with what it had itself: its own price file from its own weekly check, and
for a card it had never saved, Scryfall's US price in Canadian dollars. So a card could go
into another bin than the price on the site says, and a run's value wasn't the site's.

Now the server hands the Pi its store prices (PiSync, along with the asks it makes every 15
seconds anyway): the price row of every printing as the site shows it, and which of its
printings it found at no store. The Pi keeps them (data/server_prices.json), and every
price on the Pi goes through pick():

* While the server is in touch, a printing it has a price for is priced with that, and a
  printing it found at no store has no store price here either (the Pi's own older row for
  it isn't used: the site dropped that price for a reason).
* A printing the server says nothing about (it is in no collection there yet) keeps the
  Pi's own price. The sorter asks the stores about such a card before it picks the bin
  (price_now.py).
* The server gone quiet (it is restarting, the network is down): what it sent stays. Each
  row is a store's price found on its day, like the Pi's own, and the newer of the two
  counts. "No store lists it" is not kept past LIVE_SECONDS: by then it proves nothing.

Only prices found with today's matching rules (exact.RULES) are taken or used, as everywhere
else. A server (MTG_MACHINE_URL set) has no such file and never looks at one.
"""

import hashlib
import json
import os
import re
import threading
import time

from . import config, exact

LIVE_SECONDS = 30 * 60     # the server said "these are my prices" this recently: they are the site's prices now
MAX_PRINTINGS = 200_000    # far more than any collection holds (a body that isn't prices is turned away)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}$")

_lock = threading.Lock()
_kept: dict = {}           # data folder -> Kept (the tests play the Pi and the server in one process)


class Kept:
    """What the server last sent, as the Pi holds it."""

    def __init__(self, ident: str = "", rows: dict | None = None, none=(), at: float = 0.0):
        self.ident, self.rows, self.none, self.at = ident, rows or {}, frozenset(none), at

    def live(self) -> bool:
        return bool(self.ident) and time.time() - self.at < LIVE_SECONDS


def prices_file():
    return config.DATA_DIR / "server_prices.json"


def _on_a_server() -> bool:
    return bool((os.environ.get("MTG_MACHINE_URL") or "").strip())


def clean(data) -> dict:
    """What a server sent, as {"rules", "printings": {key: [price, in stock, store, day]},
    "none": [keys]}: rows that aren't a price are left out. ValueError when it isn't a set
    of prices at all, or when they were found with other matching rules than this app's."""
    if not isinstance(data, dict) or not isinstance(data.get("printings"), dict):
        raise ValueError("These aren't store prices.")
    if data.get("rules") != exact.RULES:
        raise ValueError("These prices were found with other matching rules: both apps need the same version.")
    if len(data["printings"]) > MAX_PRINTINGS:
        raise ValueError("That is too many prices.")
    rows = {}
    for key, row in data["printings"].items():
        if not isinstance(key, str) or key.count("|") < 3 or not isinstance(row, list) or len(row) < 3:
            continue
        try:
            price = round(float(row[0]), 2)
        except (TypeError, ValueError):
            continue
        if not price > 0 or not isinstance(row[2], str) or not row[2]:
            continue
        day = row[3] if len(row) > 3 and isinstance(row[3], str) and _DAY.match(row[3]) else ""
        rows[key] = [price, 1 if row[1] else 0, row[2][:60], day]
    none = data.get("none") if isinstance(data.get("none"), list) else []
    none = sorted({k for k in none[:MAX_PRINTINGS] if isinstance(k, str) and k.count("|") >= 3 and k not in rows})
    return {"rules": exact.RULES, "printings": rows, "none": none}


def text_of(data: dict) -> str:
    """A set of prices as the text that is sent and kept: the same prices, the same text."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def ident_of(text: str) -> str:
    """A short name for a set of prices: the server and the Pi tell by it whether the Pi
    holds the server's latest."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _read() -> Kept:
    try:
        data = json.loads(prices_file().read_text(encoding="utf-8"))
        got = clean(data)
        return Kept(ident_of(text_of(got)), got["printings"], got["none"], float(data.get("at") or 0))
    except (OSError, ValueError, TypeError):
        return Kept()      # nothing kept, or kept under older matching rules: the Pi's own prices


def _state() -> Kept | None:
    """What this Pi holds of the server's prices (None on a server)."""
    if _on_a_server():
        return None
    folder = str(config.DATA_DIR)
    kept = _kept.get(folder)
    if kept is None:
        with _lock:
            kept = _kept.get(folder)
            if kept is None:
                kept = _kept[folder] = _read()
    return kept


def forget():
    """Read the kept prices from the file again at the next ask (the tests' restart)."""
    with _lock:
        _kept.clear()


def take(data) -> str:
    """On the Pi: keep the prices the server just sent, and price with them from now on.
    Returns their name (ident_of). ValueError when they can't be taken (clean)."""
    got = clean(data)
    ident, now = ident_of(text_of(got)), time.time()
    path = prices_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text_of(got | {"at": now}), encoding="utf-8")
    os.replace(tmp, path)
    with _lock:
        _kept[str(config.DATA_DIR)] = Kept(ident, got["printings"], got["none"], now)
    return ident


def held() -> str:
    """The name of the prices kept here ("" for none)."""
    kept = _state()
    return kept.ident if kept else ""


def heard(ident) -> bool:
    """The server, with each of its asks, names the prices it shows right now. When they are
    the ones kept here they are confirmed as the site's prices of this moment."""
    kept = _state()
    if not kept or not kept.ident or not ident or str(ident) != kept.ident:
        return False
    kept.at = time.time()
    return True


def live() -> bool:
    """True while the server is in touch and the Pi holds its latest prices."""
    kept = _state()
    return bool(kept) and kept.live()


def known(key: str) -> bool:
    """True when the site has spoken about this printing just now: it has a store price
    for it, or it found no store listing it. The stores needn't be asked about it here."""
    kept = _state()
    return bool(kept) and kept.live() and (key in kept.rows or key in kept.none)


def _day(row) -> str:
    return row[3] if isinstance(row, list) and len(row) > 3 and isinstance(row[3], str) else ""


def pick(key: str, own):
    """The price row a printing is priced with here: the site's (see the top of this file),
    or `own`, the row of this machine's own price file (None when it has none)."""
    kept = _state()
    if not kept or not kept.ident:
        return own
    theirs = kept.rows.get(key)
    if kept.live():
        if theirs is not None:
            return theirs
        return None if key in kept.none else own
    if theirs is None or (own is not None and _day(own) > _day(theirs)):
        return own
    return theirs


def status() -> dict:
    """For the Maintenance page and for checking by hand: what is kept here, and how old."""
    kept = _state()
    if not kept or not kept.ident:
        return {"id": "", "printings": 0, "none": 0, "live": False, "age": None}
    return {"id": kept.ident, "printings": len(kept.rows), "none": len(kept.none), "live": kept.live(),
            "age": max(0, round(time.time() - kept.at))}
