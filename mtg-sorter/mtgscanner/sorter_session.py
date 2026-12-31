"""The sorter's cards in the Scanner page's "This session" list.

That list held only the cards saved by the scanner of the app the page came from. A sort run
happens on the sorter's Pi, so on the server the list stayed empty however many cards were
sorted: the saved ones went straight into the collection (pi_sync.py), and the ones of a
sort-only run went nowhere at all (Nic, 2026-12-29: "nothing gets registered ever").

Here the run itself says what was read: the one going now, or the last one (run_log.py). Each
new run starts the list over (Nic, 2026-12-29); only the later steps of sorting in passes
belong to the run before them. A card that wasn't saved is listed too, and says so.

"Clear list" and the first hand scan after a run take the run's cards off the list. Nothing is
deleted by that: saved cards stay in the collection, and the run under Past runs. How much was
cleared is kept in a file, so the cards don't come back when the app restarts.

The page asks for its state several times a second, so it never waits for the Pi: it gets
what is known, and a look at the Pi starts in the background when that is REFRESH old.
"""

import csv
import io
import json
import logging
import threading
import time
from datetime import datetime

from . import config, run_log
from .decks import write_json

log = logging.getLogger(__name__)

REFRESH = 3.0            # seconds between two looks at the run
RUNS_REFRESH = 60.0      # ...and at the list of kept runs, unless a run started or ended
KEEP = 12 * 3600         # a session that ended longer ago than this isn't "this session"


class SorterSession:
    """`machine` on a server (its runs are on the Pi), `run` on the sorter itself. There, the
    saved cards are in the scanner's own session: only the ones not saved come from here."""

    def __init__(self, machine=None, run=None):
        self._status = machine.sort_status if run is None else run.status
        self._runs = machine.sort_runs if run is None else run_log.runs
        self._record = machine.sort_run_record if run is None else run_log.read
        self._unsaved_only = run is not None
        self._lock = threading.Lock()
        self._busy = False
        self._looked = self._listed = None
        self._seen = None            # (run id, running) at the last list of runs
        self._list: list[dict] = []
        self._kept: dict = {}        # (run id, cards, added) -> that kept run
        self._rows: list[dict] = []
        self._ended = 0.0
        self.since = 0.0             # when the run the list is about started (0: no run known)
        self._running = False
        self._cleared = self._read_cleared()   # (that run's start, how many of its cards are off the list)

    def rows(self) -> list[dict]:
        """The session's cards, oldest first, as last known. Never waits."""
        with self._lock:
            due = not self._busy and (self._looked is None or time.monotonic() - self._looked >= REFRESH)
            if due:
                self._busy = True
            rows = self._rows if time.time() - self._ended <= KEEP else []
            if self._cleared[0] == self.since:
                rows = rows[self._cleared[1]:]   # a run's cards only ever get added at the end
        if due:
            threading.Thread(target=self._look, name="sorter-session", daemon=True).start()
        return rows

    @staticmethod
    def _file():
        return config.DATA_DIR / "session_cleared.json"

    def _read_cleared(self) -> tuple[float, int]:
        try:
            was = json.loads(self._file().read_text())
            return float(was["since"]), max(0, int(was["cards"]))
        except (OSError, ValueError, TypeError, KeyError):
            return -1.0, 0

    def clear(self):
        """Take the cards read so far off the list. A run still going goes on listing new ones."""
        with self._lock:
            now = (self.since, len(self._rows))
            if now == self._cleared or not now[1]:
                return
            self._cleared = now
        try:
            write_json(self._file(), {"since": now[0], "cards": now[1]})
        except OSError as e:         # cleared all the same, until the app restarts
            log.warning("Couldn't keep that the session list was cleared: %s", e)

    def finished(self) -> float:
        """When the run the list is about ended, or 0: it's still going, or there's none."""
        with self._lock:
            return 0.0 if self._running else self._ended

    def _look(self):
        try:
            self.refresh()
        except Exception as e:       # the Pi is off, or an older one: what is known stays
            log.debug("Couldn't read the sorter's session: %s", e)
        finally:
            with self._lock:
                self._looked, self._busy = time.monotonic(), False

    def refresh(self):
        now = self._status()
        run_id, running = now.get("id"), bool(now.get("running"))
        if (self._listed is None or self._seen != (run_id, running)
                or time.monotonic() - self._listed >= RUNS_REFRESH):
            self._list = [r for r in self._runs() if r.get("started_at")]
            self._listed, self._seen = time.monotonic(), (run_id, running)
        runs = {r["id"]: (r["started_at"], r["started_at"] + (r.get("seconds") or 0), r) for r in self._list}
        if run_id and now.get("started_at"):
            start = now["started_at"]
            runs[run_id] = (start, time.time() if running else runs.get(run_id, (0, start))[1], None)
        rows, kept, since, ended = [], {}, 0.0, 0.0
        for rid, (start, end, listed) in sorted(runs.items(), key=lambda x: x[1][0], reverse=True):
            run = now
            if listed is not None:
                key = (rid, listed.get("cards"), listed.get("added"))
                run = self._kept.get(key) or self._record(rid)
                if run is None:      # not reachable just now: what is known stays until the next look
                    return
                kept[key] = run
            rows, since, ended = self._cards(run) + rows, start, max(ended, end)
            if not run.get("saved_before"):   # a later step of passes goes on with the run before it
                break
        ended = max([ended, *(r["_at"] for r in rows)])
        with self._lock:
            self._kept, self._rows, self._ended, self.since = kept, rows, ended, since
            self._running = running

    def _cards(self, run: dict) -> list[dict]:
        out = []
        if run.get("saved_before"):  # a later step of sorting in passes: step 1 listed these
            return out
        for c in run.get("cards") or []:
            if not isinstance(c, dict) or c.get("status") != "saved" or not c.get("name"):
                continue
            unsaved = bool(c.get("resort") and not c.get("added") and not c.get("traded"))
            if self._unsaved_only and not c.get("resort"):
                continue
            at = c.get("at")         # records from before 2026-12-29 don't have it
            out.append({
                "id": c.get("id"), "name": c["name"], "set": str(c.get("set") or "").upper(),
                "number": c.get("number"), "price": c.get("price"), "foil": bool(c.get("foil")),
                "proxy": bool(run.get("proxy")), "bin": c.get("bin"),
                "bin_label": c.get("bin_label") or f"Bin {c.get('bin')}",
                "time": datetime.fromtimestamp(at).strftime("%H:%M:%S") if at else "",
                "wanted": bool(c.get("wanted")), "needed": [], "find": c.get("find"),
                "image": f"https://api.scryfall.com/cards/{c['id']}?format=image&version=grid" if len(str(c.get("id") or "")) == 36 else "",
                "sorter": True, "unsaved": unsaved,
                "_at": at or (run.get("started_at") or 0) + (c.get("n") or 0),
            })
        return out


def _when(entry: dict) -> float:
    try:
        return datetime.fromisoformat(str(entry.get("scanned_at"))).timestamp()
    except ValueError:
        return 0.0


def most_valuable(mine: list[dict], rows: list[dict], shown: int) -> list[dict]:
    """The session's cards worth the most, for the list's "Most valuable" order."""
    best = sorted([*mine, *rows], key=lambda c: -(c.get("price") or 0))[:shown]
    return [{k: v for k, v in c.items() if not k.startswith("_")} for c in best]


def merge(state: dict, rows: list[dict], shown: int):
    """Put the sorter's cards into a scanner's state, newest first, and count them."""
    if not rows:
        return
    mine = [(_when(e), e) for e in state["session"]]
    theirs = [(r["_at"], {k: v for k, v in r.items() if k != "_at"}) for r in rows[-shown:]]
    state["session"] = [e for _, e in sorted(theirs[::-1] + mine, key=lambda x: x[0], reverse=True)][:shown]
    state["session_count"] += len(rows)
    state["session_sorter"] = len(rows)
    state["session_unsaved"] = sum(1 for r in rows if r["unsaved"])
    totals = state["totals"]
    totals["count"] += len(rows)
    totals["value"] = round(totals["value"] + sum(r["price"] or 0 for r in rows if not r["proxy"]), 2)
    for r in rows:
        if r["bin"] is not None:
            totals["bins"][r["bin"]] = totals["bins"].get(r["bin"], 0) + 1
            totals.setdefault("labels", {})[r["bin"]] = r["bin_label"]


CSV_COLUMNS = ["Card", "Set", "Number", "Finish", "Price CAD", "Bin", "Read at", "In a collection", "Proxy"]


def to_csv(mine: list[dict], rows: list[dict]) -> str:
    """The whole session as a file, the most valuable card first: `mine` are the scanner's own
    saves, `rows` the sorter's cards. With Sort only on, this is where a pile's values are kept
    (Nic, 2026-12-29)."""
    cards = [(e, _when(e), True) for e in mine] + [(r, r["_at"], not r["unsaved"]) for r in rows]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_COLUMNS)
    for c, at, saved in sorted(cards, key=lambda x: (-(x[0].get("price") or 0), x[1])):
        price = c.get("price")
        w.writerow([c.get("name"), c.get("set"), c.get("number"), "foil" if c.get("foil") else "normal",
                    "" if price is None else f"{price:.2f}", c.get("bin_label") or c.get("bin"),
                    datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M") if at else "",
                    "yes" if saved else "no", "yes" if c.get("proxy") else ""])
    return out.getvalue()
