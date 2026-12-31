"""Cards found for your decks, remembered until they are in the deck.

A sort run says it while a card goes by ("Missing from Goblins", "Swap into Zombies: take out
Gravedigger"), and so does a scan by hand, but the next run or the next restart took that away
again (Nic, 2026-12-31: "whenever cards are scanned for a deck, can you save that list with
those cards so that way I don't forget"). Here each account keeps the cards that were found
for its decks: which card, what for, and the bin it dropped in. The Decks page shows them
(webui/found.js) until they are ticked off.

    GET  /api/decks/found   the lists: yours, and for the owner (whose sorter it is) also
                            the ones of the members the sorter found cards for
    POST /api/decks/found   {keys, do: "in" | "gone" | "back", user}: put in the deck, not
                            wanted, or back on the list

It never depends on a card being saved to a collection: Sort only runs count as well.

The cards of the runs come out of their records (run_log.py). On a server those are on the
sorter's Pi, so a thread there (Follow) reads the run that is going, and the kept ones it
hasn't had. A run is always taken in whole, in place of what was known of it. That gives the
same list however often it is read, and lets the start of a run be seen differently later on:

- A pile that is mostly one deck IS that deck being sorted. Its own cards aren't finds.
- The same pile sorted twice gives the same cards twice: a card counts as often as the run
  with the most copies of it had it, not once per run.
"""

import json
import logging
import re
import threading
import time

from flask import jsonify, request

from . import accounts, config, decks, sort_rules
from .allocation import deck_needs
from .ca_prices import BASICS
from .decks import name_key, write_json

log = logging.getLogger(__name__)

EVERY = 20               # seconds between two looks at the sorter
LIST_EVERY = 600         # ...and at its list of kept runs, unless a run started or ended
LOOK_BACK = 3 * 86400    # the first time: runs this old are still taken in
KEEP_DEALT = 90 * 86400  # a card dealt with is forgotten after this long
MOST = 2000              # cards kept per account
DECK_PILE = 30           # a pile of at least this many cards...
DECK_SHARE = 0.4         # ...with this much of it in one deck is that deck being sorted
BY_HAND = "hand"         # the "run" of the cards scanned by hand
WANTED = "Wanted cards"

_lock = threading.RLock()
# What deck_finds.find says, taken apart (runs from before 2026-12-31 only kept the words).
_SAID = [("missing", re.compile(r"^Missing from (?P<deck>.+)$")),
         ("nicer", re.compile(r"^Nicer copy for (?P<deck>.+): (?P<why>[^:]+)$")),
         ("swap", re.compile(r"^Swap into (?P<deck>.+): take out (?P<cut>.+)$"))]
_MORE = re.compile(r" and \d+ more$")


def _file(user: str | None = None):
    return accounts.user_file("deck_found.json", user)


def _runs_file():
    return config.DATA_DIR / "deck_found_runs.json"


def load(user: str | None = None) -> dict[str, dict]:
    try:
        cards = json.loads(_file(user).read_text())["cards"]
        return {k: c for k, c in cards.items() if isinstance(c, dict) and c.get("name") and isinstance(c.get("runs"), dict)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write(user: str | None, cards: dict[str, dict]):
    now = time.time()
    cards = {k: c for k, c in cards.items() if _open(c) or now - (c.get("dealt_at") or 0) < KEEP_DEALT}
    if len(cards) > MOST:
        cards = dict(sorted(cards.items(), key=lambda x: -(x[1].get("at") or 0))[:MOST])
    write_json(_file(user), {"cards": cards})


def _copies(c: dict) -> int:
    return max(c["runs"].values(), default=0)


def _open(c: dict) -> int:
    """How many copies are still to be put in the deck."""
    return max(0, _copies(c) - int(c.get("dealt") or 0))


# --- Whose deck it is -----------------------------------------------------------------------

def everyones_decks() -> list[dict]:
    """Every saved deck here, the owner's first: {user, id, name, said (as a member's deck is
    named in a find), needs (name keys)}."""
    out = []
    first = accounts.owner()
    for user in sorted(accounts.usernames(), key=lambda u: u != first) or [None]:
        with accounts.acting_as(user):
            saved = decks.load_decks()
        whose = accounts.public(user)["name"] + "'s " if user else ""
        for d in saved:
            name = str(d.get("name") or "Untitled deck")
            out.append({"user": user, "id": d["id"], "name": name, "said": whose + name, "needs": set(deck_needs(d))})
    return out


def _same(a: str, b: str) -> bool:
    return a[:80] == b[:80]      # (a name travels to the sorter cut at 80 letters)


def _named(name: str, known: list[dict]) -> dict | None:
    """The deck a find names. "Goblins and 2 more" is Goblins, unless a deck is called that."""
    for said in dict.fromkeys((name, _MORE.sub("", name))):
        hit = next((d for key in ("name", "said") for d in known if _same(d[key], said)), None)
        if hit:
            return hit
    return None


def _what(card: dict, known: list[dict], source: str, home: str | None) -> dict | None:
    """What a card of a run was found for: {user, deck, deck_name, kind, cut, why, also}."""
    text = str(card.get("find") or "")
    for kind, said in _SAID:
        hit = said.match(text)
        if not hit:
            continue
        ids = [str(i) for i in card.get("find_decks") or []] if isinstance(card.get("find_decks"), list) else []
        mine = [d for i in ids for d in known if d["id"] == i]
        to = mine[0] if mine else _named(hit["deck"], known)
        if to is None:
            return None           # the deck is gone, or belongs to someone who left
        parts = hit.groupdict()
        return {"user": to["user"], "deck": to["id"], "deck_name": to["name"], "kind": kind, "cut": parts.get("cut") or "",
                "why": parts.get("why") or "", "also": [d["name"] for d in mine[1:]]}
    if card.get("wanted"):
        key, own = name_key(card["name"]), [d for d in known if d["user"] == home]
        to = next((d for d in own if _same(d["name"], source)), None) or next((d for d in own if key in d["needs"]), None)
        return {"user": home, "deck": to["id"] if to else "", "deck_name": to["name"] if to else source or WANTED,
                "kind": "wanted", "cut": "", "why": "", "also": []}
    return None


def _key(what: dict, card: dict) -> str:
    where = what["deck"] or what["deck_name"]
    return "|".join((where, name_key(card["name"]), str(card.get("id") or ""), "foil" if card.get("foil") else ""))


def _entry(what: dict, card: dict, at: float) -> dict:
    return {"deck": what["deck"], "deck_name": what["deck_name"], "kind": what["kind"], "cut": what["cut"],
            "why": what["why"], "also": what["also"], "name": card["name"], "id": card.get("id"),
            "set": str(card.get("set") or "").upper(), "number": card.get("number"), "foil": bool(card.get("foil")),
            "price": card.get("price"), "bin": card.get("bin"), "bin_label": card.get("bin_label") or "", "at": at}


def _put(cards: dict, key: str, entry: dict, run: str, copies: int):
    """A card found (again): the newest sighting says where it lies now."""
    old = cards.get(key)
    if old is None:
        cards[key] = entry | {"runs": {run: copies}}
        return
    old["runs"][run] = copies
    if entry["at"] >= (old.get("at") or 0):
        old.update(entry)


# --- The sorter's runs ----------------------------------------------------------------------

def _own_pile(cards: list[dict], known: list[dict]) -> set[str]:
    """The cards of the decks this pile mostly is."""
    names = [k for k in (name_key(c["name"]) for c in cards) if k not in BASICS]
    if len(names) < DECK_PILE:
        return set()
    out: set[str] = set()
    for d in known:
        if sum(1 for k in names if k in d["needs"]) >= DECK_SHARE * len(names):
            out |= d["needs"]
    return out


def take_in(run_id: str, run: dict, source: str = "") -> bool:
    """Put what a run found on the lists, in place of what was known of that run. `source`:
    what the wanted list was filled from. Returns whether a list changed."""
    cards = [c for c in run.get("cards") or [] if isinstance(c, dict) and c.get("status") == "saved" and c.get("name")]
    known, home = everyones_decks(), accounts.owner()
    own = _own_pile(cards, known)
    source = str((run.get("wanted") or {}).get("source") or source or "")
    found: dict[str | None, dict[str, list]] = {}
    for n, c in enumerate(cards):
        if not (c.get("find") or c.get("wanted")) or name_key(c["name"]) in own:
            continue
        what = _what(c, known, source, home)
        if what is None:
            continue
        entry = _entry(what, c, float(c.get("at") or (run.get("started_at") or 0) + n))
        found.setdefault(what["user"], {}).setdefault(_key(what, c), []).append(entry)
    changed = False
    with _lock:
        for user in accounts.usernames() or [None]:
            new, listed = found.get(user) or {}, load(user)
            before = json.dumps(listed, sort_keys=True)
            for key, c in list(listed.items()):
                if run_id in c["runs"] and key not in new:
                    del c["runs"][run_id]
                    if not c["runs"]:
                        del listed[key]
            for key, entries in new.items():
                _put(listed, key, max(entries, key=lambda e: e["at"]), run_id, len(entries))
            if json.dumps(listed, sort_keys=True) != before:
                _write(user, listed)
                changed = True
    return changed


class Follow:
    """Takes in the sorter's runs. `machine` on a server (its runs are on the Pi), `run` on
    a sorter that is its own server."""

    def __init__(self, machine=None, run=None):
        from . import run_log
        self._status = machine.sort_status if run is None else run.status
        self._runs = machine.sort_runs if run is None else run_log.runs
        self._record = machine.sort_run_record if run is None else run_log.read
        self._listed, self._seen = None, None

    @staticmethod
    def _read() -> dict:
        try:
            had = json.loads(_runs_file().read_text())
            return {"since": float(had["since"]), "runs": dict(had["runs"])}
        except (OSError, ValueError, KeyError, TypeError):
            return {"since": time.time() - LOOK_BACK, "runs": {}}

    def look(self):
        now = self._status() or {}
        going = now.get("id") if now.get("running") else None
        source = self._source()
        if going:
            take_in(going, now, source)
        if self._listed is not None and self._seen == (now.get("id"), going) and time.monotonic() - self._listed < LIST_EVERY:
            return
        had = self._read()
        listed = self._runs()
        done = dict(had["runs"])
        for r in sorted(listed, key=lambda r: r.get("started_at") or 0):
            if r["id"] == going or (r.get("started_at") or 0) < had["since"] or done.get(r["id"]) == r.get("cards"):
                continue
            record = self._record(r["id"])
            if record is None:
                return             # not reachable just now: again at the next look
            take_in(r["id"], record, source)
            done[r["id"]] = r.get("cards")
        # (a run the sorter doesn't keep any more never comes again)
        kept = {r["id"] for r in listed}
        done = {k: v for k, v in done.items() if k in kept} if listed else done
        if done != had["runs"] or not _runs_file().exists():
            write_json(_runs_file(), {"since": had["since"], "runs": done})
        if listed:
            self._listed, self._seen = time.monotonic(), (now.get("id"), going)

    @staticmethod
    def _source() -> str:
        try:
            with accounts.acting_as(accounts.owner()):
                return str((sort_rules.load().get("wanted") or {}).get("source") or "")
        except Exception:
            return ""

    def loop(self):
        while True:
            try:
                self.look()
            except RuntimeError as e:      # the Pi is off: nothing is sorting either
                log.debug("Couldn't read the sorter's runs: %s", e)
            except Exception:
                log.exception("Keeping the cards found for the decks failed")
            time.sleep(EVERY)

    def start(self):
        threading.Thread(target=self.loop, name="deck-found", daemon=True).start()


# --- Scanning by hand ------------------------------------------------------------------------

def scanned(card, foil: bool, price, bin_label: str, needed: list[str], find: str | None):
    """A card scanned by hand, for whoever is acting: `needed` are the decks (or the wanted
    list) short of it, `find` what else it could do for one (app.py). Never raises."""
    try:
        me = accounts.current()
        known = [d for d in everyones_decks() if d["user"] == me]
        names = [d["name"] for d in known]
        short = [n for n in needed or [] if n in names]
        c = {"name": card.name, "id": card.id, "set": card.set_code, "number": card.collector_number, "foil": bool(foil),
             "price": price, "bin_label": bin_label}
        if short:
            c["find"] = f"Missing from {short[0]}"
            c["find_decks"] = [d["id"] for n in short for d in known if d["name"] == n]
        elif needed:
            c["wanted"] = True
        elif find:
            c["find"] = find
        else:
            return
        what = _what(c, known, (needed or [""])[0], me)
        if what is None:
            return
        with _lock:
            listed = load(me)
            key = _key(what, c)
            _put(listed, key, _entry(what, c, time.time()), BY_HAND, ((listed.get(key) or {}).get("runs") or {}).get(BY_HAND, 0) + 1)
            _write(me, listed)
    except Exception:
        log.exception("Couldn't note what %s was scanned for", getattr(card, "name", "a card"))


def unscanned(card_id, foil: bool):
    """That scan was undone or corrected: it wasn't found after all. Never raises."""
    try:
        me = accounts.current()
        with _lock:
            listed = load(me)
            hits = [k for k, c in listed.items() if c.get("id") == card_id and c["foil"] == bool(foil) and c["runs"].get(BY_HAND)]
            if not hits:
                return
            key = max(hits, key=lambda k: listed[k].get("at") or 0)
            runs = listed[key]["runs"]
            runs[BY_HAND] -= 1
            if not runs[BY_HAND]:
                del runs[BY_HAND]
            if not runs:
                del listed[key]
            _write(me, listed)
    except Exception:
        log.exception("Couldn't take an undone scan off the list")


# --- The Decks page ----------------------------------------------------------------------------

def _shown(key: str, c: dict) -> dict:
    return {k: c.get(k) for k in ("name", "id", "set", "number", "foil", "price", "kind", "cut", "why", "also", "bin", "bin_label", "at")} \
        | {"key": key, "qty": _open(c) or min(_copies(c), int(c.get("dealt") or 0)), "in": not _open(c)}


def lists(user: str | None) -> list[dict]:
    """This account's cards, deck by deck: {deck, name, cards, open}. The deck with the
    newest find first, and in it the cards still to put in first."""
    with accounts.acting_as(user):
        names = {d["id"]: str(d.get("name") or "Untitled deck") for d in decks.load_decks()}
    groups: dict[str, dict] = {}
    for key, c in sorted(load(user).items(), key=lambda x: -(x[1].get("at") or 0)):
        if not _open(c) and c.get("how") != "in":
            continue
        where = c.get("deck") or c.get("deck_name") or WANTED
        g = groups.setdefault(where, {"deck": c["deck"] if c.get("deck") in names else "",
                                      "name": names.get(c.get("deck"), c.get("deck_name") or WANTED), "cards": []})
        g["cards"].append(_shown(key, c))
    out = []
    for g in groups.values():
        g["cards"].sort(key=lambda c: c["in"])
        g["open"] = sum(c["qty"] for c in g["cards"] if not c["in"])
        out.append(g)
    return sorted(out, key=lambda g: not g["open"])


def deal(user: str | None, keys: list[str], do: str) -> int:
    with _lock:
        cards, done = load(user), 0
        for key in keys:
            c = cards.get(key)
            if c is None:
                continue
            if do == "back":
                c["dealt"] = 0
                c.pop("how", None)
            else:
                c.update(dealt=_copies(c), how=do, dealt_at=time.time())
            done += 1
        if done:
            _write(user, cards)
    return done


def _others() -> list[str]:
    """The members whose lists are shown too: to the owner, who has the sorter and the cards."""
    me = accounts.current()
    if not me or me != accounts.owner():
        return []
    return [u for u in accounts.circle(me) if u != me]


def add_deck_found_routes(app):
    def answer():
        me = accounts.current()
        people = [{"user": me or "", "name": "", "me": True, "decks": lists(me)}]
        for u in _others():
            theirs = lists(u)
            if theirs:
                people.append({"user": u, "name": accounts.public(u)["name"], "me": False, "decks": theirs})
        return jsonify({"people": people, "open": sum(g["open"] for p in people for g in p["decks"])})

    @app.get("/api/decks/found")
    def decks_found():
        return answer()

    @app.post("/api/decks/found")
    def decks_found_deal():
        js = request.get_json(force=True, silent=True)
        js = js if isinstance(js, dict) else {}
        keys, do, me = js.get("keys"), js.get("do"), accounts.current()
        if do not in ("in", "gone", "back") or not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            return jsonify(error='Send the cards\' keys, and "do": in, gone or back'), 400
        user = str(js.get("user") or "") or me
        if user != me and user not in _others():
            return jsonify(error="That's someone else's list"), 403
        if not deal(user, keys, do):
            return jsonify(error="That card isn't on the list any more"), 404
        return answer()
