"""The price watcher: every card's store price kept right around the clock.

The weekly price check (ca_prices.py) asks the stores about every card once a week, and
store prices move every day: a sale starts, a card sells out, a price is corrected. So
between two checks the saved prices were up to a week old. The watcher closes that gap.
It runs all the time, one small request after another:

* It follows what a store changes. A store can be asked "which products changed last?"
  (Shop.changed): every two minutes the watcher reads that list, and any product on it
  that is one of your cards is read again right away. A new price or a card selling out
  reaches the collection a couple of minutes after the store made the change.
* It reads every card's product again anyway, at least once an hour, 100 products in one
  request (Shop.products). That is the safety net: nothing depends on the store's list
  of changes being complete, and the watcher counts what that list missed (status).
  At a store with only a few of your cards it skips the list and reads them all every
  five minutes: that is one request. After a pause (the app restarted, a store was away)
  every card that has waited its hour is read at once.
* It searches again for what a product's page can't settle: a card whose product is
  gone or changed (at once), a card no store lists or one priced at a store other than
  Face to Face Games (twice a day, and its usual address at Face to Face Games is asked
  for every hour), and a card found by searching rather than at its usual address (once
  a week).

It remembers which product each printing's price comes from (data/price_watch.json), so
reading a price again is one cheap question instead of a search.

Being a good guest. One request at a time, never two at once, and a pause after every
question or search to the same store. Only the stores' Storefront API is asked, never
their search and product pages (those are what a store limits first). A store that
doesn't answer or says "too many requests" is asked half as often, and half as often
again, up to once in 15 minutes, until it answers; the other stores' cards don't wait
for it. For a collection of 5,000 printings that is about 3,000 requests a day to Face
to Face Games (one every half minute), a few hundred to the other stores.

What is never done: a price is only ever the exact printing's (exact.py decides). When a
product's page no longer shows the copy that was chosen, the watcher searches the stores
again instead of guessing, and a printing loses its price only after two searches, ten
minutes apart, both found no store listing it. A store that didn't answer never costs a
card its price: what was found before stays, and the pages say how long ago every price
was last read (VaultPrices.line). Nor does a search that was made before Scryfall had
said what the printing is (one that only comes in foil, or only in Japanese, is another
product at the store): the price from before stays until Scryfall has, a day at most.

When the watcher can't keep up (a store hasn't answered it for six hours), the weekly
check and the daily check of valuable cards do their work as they did before it (fresh).
"""

import json
import logging
import threading
import time
import zlib
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import ca_prices, config, exact
from .ca_prices import PRINTING_STORES, STORES

FEED_EVERY = 120                 # seconds between two looks at what a store changed
PASS_EVERY = 3600                # every card's product is read again at least this often
FEW_EVERY = 300                  # ... every 5 minutes at a store with only a few of your cards
SEARCH_EVERY = 12 * 3600         # a card no store lists, or not priced at the first store: searched again
SEARCH_ALL_EVERY = 7 * 24 * 3600   # a card found by searching (its address isn't the usual one): over the week
RETRY = 600                      # a search that found nothing where a price was, or that a store didn't
                                 # answer: asked again (after twice as long each time a store doesn't answer)
GAP = 2.0                        # seconds between two requests to one store
MAX_GAP = 900                    # ... at most, for a store that keeps refusing
FEED_PAGES = 8                   # pages of 250 changes read to catch up; further behind, every card is read
OVERLAP = 90                     # seconds of the last look read again (a store's list can lag)
SYNC_EVERY = 60                  # how often the collections are read for new and removed cards
SAVE_EVERY = 1800                # how often the watcher's own notes are saved ...
SAVE_SOON = (50, 120)            # ... and once this many cards' products were found, this many seconds apart
DAY_SAVE_EVERY = 300             # "still the same price today" is saved this often at most
SNAPSHOT_EVERY = 3600            # the collection's value is noted again this long after prices changed
# A store refuses a question that "costs" over 1,000, and counts by what is asked for, not
# by what there is. Face to Face Games sells a card's two conditions as one product (4 copies
# asked for, 100 products a question: 800); the others have up to 30 copies (40 products: 800).
COPIES = {"f2f": 4}
COPIES_ELSE = 30
SIZES = {"f2f": 100}             # products asked for in one request
SIZE_ELSE = 40
MISSES = 2                       # searches in a row that must find nothing before a price is dropped
UNSURE_FOR = 26 * 3600           # how long "no store lists it" doesn't count for a card Scryfall hasn't described
GRACE = 900                      # after a start the watcher has this long to catch up before that counts
BEHIND = 6 * 3600                # a card not read for this long: the watcher isn't keeping up (fresh)
RECENT = 40                      # price changes kept for the Settings page

log = logging.getLogger(__name__)


def state_file():
    return config.DATA_DIR / "price_watch.json"


@dataclass
class Entry:
    """What the watcher knows about one printing."""
    store: str = ""        # the store its price comes from ("" when no store lists it)
    handle: str = ""       # that store's product
    finish: str = ""       # the copy that was chosen there: "" non-foil, "foil", or a special foil
    exact: bool = True     # ... under the card's own number (False: its number without the ★)
    seen: float = 0.0      # when the product was last read and the price confirmed
    found: float = 0.0     # when the stores were last searched for it
    foil: bool = False     # the Want it was looked for with: its finish as made ...
    japanese: bool = False   # ... whether it only exists in Japanese ...
    base: tuple | None = None   # ... and, for a number with a ★, what the number without it is
    miss: int = 0          # searches in a row that found no store listing it
    fails: int = 0         # searches in a row that a store didn't answer
    retry: float = 0.0     # not searched again before this time
    hot: bool = False      # its product is on a store's list of changes: read it now
    search: bool = False   # search the stores for it now
    lost: bool = False     # its product's page no longer shows this copy: not read again, the search decides
    guess: bool = False    # the handle is a guess that hasn't been read yet

    def row(self) -> list:
        return [self.store, self.handle, self.finish, 1 if self.exact else 0, round(self.seen), round(self.found),
                1 if self.foil else 0, 1 if self.japanese else 0, None if self.base is None else list(self.base)]

    @classmethod
    def of(cls, row) -> "Entry":
        base = row[8] if len(row) > 8 else None
        return cls(str(row[0]), str(row[1]), str(row[2]), bool(row[3]), float(row[4]), float(row[5]), bool(row[6]),
                   bool(row[7]), tuple(str(f) for f in base) if isinstance(base, list) else None)


def _spread(key: str, over: float) -> float:
    """A steady share of `over` for this key: the same every time, different from card to
    card, so cards found on one day aren't all searched again in the same minute."""
    return (zlib.crc32(key.encode("utf-8")) % 10_000) / 10_000 * over


def _earlier(stamp: str, seconds: float) -> str:
    """A store's time stamp (2026-12-29T17:30:10Z), that many seconds earlier."""
    try:
        return (datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ") - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return stamp


class Watch:
    """Keeps the store price of every owned printing right, all day. One step at a time
    (step), so the tests can run it without waiting."""

    def __init__(self, scanner, weekly=None, shop=None, offline: bool = False, clock=time.time):
        self.scanner, self.weekly, self.offline = scanner, weekly, offline
        self.shop = shop or new_shop()
        self.clock = clock
        self.lock = threading.RLock()
        self.entries: dict[str, Entry] = {}
        self.wants: dict[str, exact.Want] = {}
        self.feeds: dict[str, str] = {}          # store -> the newest change read from its list
        self.feed_at: dict[str, float] = {}      # store -> when its list was last read
        self.feed_ok: dict[str, float] = {}      # store -> since when its list has been followed without a gap
        self.fed: dict[tuple, str] = {}          # (store, handle) -> the change last acted on
        self.pass_at: dict[str, float] = {}      # store -> when its next batch of the hourly read is due
        self.gap: dict[str, float] = {}          # store -> seconds between two requests to it
        self.free_at: dict[str, float] = {}      # store -> when it may be asked again
        self.batch: dict[str, int] = {}          # store -> products asked for in one request
        self.sent: dict[str, int] = {}           # host -> requests counted so far (Shop.sent)
        self.down_since: dict[str, float] = {}   # store -> since when it hasn't answered
        self.stars: dict[str, tuple] = {}        # printing with a ★ -> what the number without it is (Scryfall)
        self.stars_at = 0.0                      # ... not asked again before this time
        self.untold: dict[str, float] = {}       # printing -> since when Scryfall hasn't said what it is (sync)
        self.suspects: dict[tuple, str] = {}     # (store, handle) -> a change the hourly read found first
        self.changes: dict[str, list | None] = {}   # prices to save now
        self.days: dict[str, list] = {}          # prices that are the same, seen on a new day
        self.recent: deque = deque(maxlen=RECENT)
        self.stats = {"day": "", "requests": {}, "changes": 0, "missed": 0, "lost": 0, "refused": 0}
        self.total = {"changes": 0, "missed": 0, "announced": 0}
        self.synced = self.saved = self.day_saved = self.changed_at = self.snapshot_at = self.began = 0.0
        self.probe_at, self.probe_from, self.stepped = 0.0, 0, 0.0
        self.unsaved = 0          # cards whose product was found or lost since the notes were last saved
        self.saved = clock()      # (the notes are saved half an hour from now, or sooner: SAVE_SOON)
        self.ready = False        # the price file is under today's matching rules
        self.state = "starting"   # for the Settings page: starting, watching, waiting, off
        self.note = ""
        self._index: dict[str, dict[str, list[str]]] = {}
        self._guesses: dict[str, str] = {}
        self._usual: dict[str, tuple] = {}       # printing -> its usual address at the first store
        self._age: tuple = (0.0, None)           # (when it was worked out, the answer): age()
        self._load()

    # --- What it remembers ------------------------------------------------------------------

    def _load(self):
        try:
            data = json.loads(state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("rules") != exact.RULES:
            return      # found with older matching rules: every card is looked for again
        for key, row in (data.get("keys") or {}).items():
            try:
                self.entries[key] = Entry.of(row)
            except (IndexError, TypeError, ValueError):
                pass
        feeds = data.get("feeds")
        self.feeds = {s: str(t) for s, t in feeds.items() if s in STORES} if isinstance(feeds, dict) else {}
        if isinstance(data.get("recent"), list):
            self.recent.extend(r for r in data["recent"] if isinstance(r, dict))
        if isinstance(data.get("total"), dict):
            self.total.update({k: int(v) for k, v in data["total"].items() if k in self.total and isinstance(v, int)})
        if isinstance(data.get("untold"), dict):     # (the day Scryfall gets isn't counted again from every restart)
            self.untold = {str(k): float(t) for k, t in data["untold"].items() if isinstance(t, (int, float))}

    def save(self):
        with self.lock:
            data = {"rules": exact.RULES, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "feeds": self.feeds,
                    "total": self.total, "recent": list(self.recent),
                    "untold": {k: round(t) for k, t in self.untold.items()},
                    "keys": {k: e.row() for k, e in self.entries.items() if not e.guess}}
        path = state_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass      # a full disk: the prices themselves are saved by ca_prices
        self.saved, self.unsaved = self.clock(), 0

    # --- Which cards ------------------------------------------------------------------------

    def sync(self, now: float):
        """Read everyone's collection: new printings are looked for, ones that left are let go."""
        self.synced = now
        data = None
        if not self.ready:
            data = ca_prices.load()
            self.ready = data.get("rules") == exact.RULES and isinstance(data.get("printings"), dict)
            if not self.ready:
                return
        w = self.weekly
        rows = w._all_rows() if w else []
        _, keys = ca_prices.wanted(rows, [], [], [])
        sets = ca_prices.set_names(rows)
        made = w._finishes(rows) if w else {}
        only_japanese = w._japanese(rows) if w else set()
        # A number with a ★: what the same number without it is. Scryfall is asked once a
        # printing; while it doesn't answer, what it said before the last restart is used.
        unknown = [k for k in keys if "★" in k.rsplit("|", 3)[2] and k not in self.stars]
        if unknown and w and now >= self.stars_at:
            told = {k: tuple(v) for k, v in w._stars(unknown).items() if v is not None}
            self.stars.update(told)
            if len(told) < len(unknown):
                self.stars_at = now + RETRY
        live = getattr(self.scanner, "live", None)
        asks = bool(w) and live is not None and hasattr(live, "finishes")    # there is a Scryfall to say what a printing is
        with self.lock:
            wants, entries, untold = {}, {}, {}
            for key in keys:
                name, set_code, number, foil = key.rsplit("|", 3)
                e = self.entries.get(key)
                if key in made:          # Scryfall has told what this printing is
                    foil_made, japanese = ca_prices.made_foil(foil == "1", made[key]), key in only_japanese
                elif e and (e.store or e.found):
                    foil_made, japanese = e.foil, e.japanese     # (what it was last looked for as)
                else:
                    foil_made, japanese = foil == "1", False
                base = self.stars.get(key, e.base if e else None)
                want = exact.Want(name, set_code, number, foil_made, sets.get(set_code, ""), base, japanese)
                if e is None or (e.foil, e.japanese, e.base) != (foil_made, japanese, base):
                    e = Entry(foil=foil_made, japanese=japanese, base=base)     # new here, or it's another product now
                # Has Scryfall said what this printing is: foil only, only in Japanese, and for a
                # number with a ★ what the number without it is? Until it has, "no store lists it"
                # proves nothing (_search). A card whose product was found needs no telling.
                found = bool(e.store and e.handle and not e.guess)
                if asks and ((key not in made and not found) or ("★" in number and base is None)):
                    untold[key] = self.untold.get(key, now)
                elif key in self.untold and not e.store and e.found and self._row(key):
                    e.search = True      # it has said so now: is the price kept for it still right? Asked at once
                wants[key], entries[key] = want, e
            self._usual = {k: v for k, v in self._usual.items() if wants.get(k) == self.wants.get(k)}
            self.wants, self.entries, self.untold = wants, entries, untold
            self._reindex()

    def _unsure(self, key: str, now: float) -> bool:
        """True while Scryfall hasn't said what this printing is (sync), for a day at most: a
        card it never describes is then taken for what the collection says it is."""
        since = self.untold.get(key)
        return since is not None and now - since < UNSURE_FOR

    def _at_first(self, key: str) -> tuple:
        """The card's usual address at the first store (exact.guesses). Kept: it is asked for at every step."""
        got = self._usual.get(key)
        if got is None:
            got = self._usual[key] = tuple(exact.guesses(PRINTING_STORES[0], self.wants[key]))
        return got

    def _reindex(self):
        index, guesses = {s: {} for s in PRINTING_STORES}, {}
        first = PRINTING_STORES[0]
        for key, e in self.entries.items():
            if e.store and e.handle and not e.guess:
                index.setdefault(e.store, {}).setdefault(e.handle, []).append(key)
            if e.store != first and not e.search:    # the first store may list it one day: its address there
                for handle in self._at_first(key):
                    guesses[handle] = key
        self._index, self._guesses = index, guesses

    def _row(self, key: str):
        vault = getattr(self.scanner, "vault", None)
        row = vault.by_printing.get(key) if vault is not None else None
        return row if isinstance(row, list) and len(row) >= 3 else None

    # --- One step ---------------------------------------------------------------------------

    def paused(self) -> str:
        """Why the watcher is standing by just now ("" when it isn't)."""
        if self.offline:
            return "The app was started offline."
        job = getattr(self.weekly, "job", None)
        if job in ("valuable", "new") or (job == "prices" and getattr(self.weekly, "printing_check", True)):
            return "The full price check is running."     # (it asks about every printing itself)
        # The very first time (nothing remembered yet): Scryfall first says what each printing
        # is, foil only or only in Japanese, so no card is looked for as the wrong product.
        live = getattr(self.scanner, "live", None)
        if not self.entries and live is not None and hasattr(live, "cached_count") and not live.cached_count() \
                and self.clock() - self.began < 600:
            return "Waiting for Scryfall to say what each printing is."
        return ""

    def step(self) -> float:
        """Do the next thing that's due, if a store is free for it. Returns how many
        seconds to wait before the next step."""
        now = self.clock()
        self.began, self.stepped = self.began or now, now
        if why := self.paused():
            self.state, self.note = "waiting", why
            return 30.0
        if now - self.synced >= SYNC_EVERY:
            self.sync(now)
        if not self.ready:
            self.state, self.note = "waiting", "Waiting for the first full price check."
            return 30.0
        self.state, self.note = "watching", ""
        vault = getattr(self.scanner, "vault", None)
        if vault is not None and getattr(vault, "watch", None) is not self:
            vault.watch = self          # the pages' "prices checked N minutes ago" line
        self._new_day()
        # What the stores changed first, then each card's turn in the hour, then the searches.
        did = (self._feed_due(now) or self._read_due(now) or self._pass_due(now) or self._probe_due(now)
               or self._search_due(now))
        self._flush(self.clock())
        # (Sooner while it finds many cards' products, as in its first hours: a restart then loses little.)
        if now - self.saved >= SAVE_EVERY or (self.unsaved >= SAVE_SOON[0] and now - self.saved >= SAVE_SOON[1]):
            self.save()
        return 0.2 if did else 2.0

    def _free(self, store: str, now: float) -> bool:
        return now >= self.free_at.get(store, 0)

    def _asked(self, store: str, began: float):
        """This store was just asked (one request, or a search's few): count the requests,
        and note how long to leave the store alone. A store that didn't answer is asked half
        as often; one that did, four times as often again, down to the usual pause."""
        host, now = urlhost(STORES[store][1]), self.clock()
        sent = getattr(self.shop, "sent", {}).get(host, 0)
        counts = self.stats["requests"]
        counts[store] = counts.get(store, 0) + sent - self.sent.get(host, 0)
        self.sent[host] = sent
        gap = self.gap.get(store, GAP)
        if self.shop.failed_at.get(host, 0) >= began:
            gap = min(MAX_GAP, max(GAP * 2, gap * 2))
            self.stats["refused"] += 1
            self.down_since.setdefault(store, now)
        else:
            gap = max(GAP, gap / 4)
            self.down_since.pop(store, None)
        self.gap[store] = gap
        self.free_at[store] = now + gap

    def _slow(self, store: str) -> bool:
        """True for a store that hasn't been answering, and is asked less often for now."""
        return self.gap.get(store, GAP) > GAP * 2

    def _few(self, store: str) -> bool:
        """True for a store with so few of your cards that reading them all is one request:
        that is cheaper than following everything the store changes."""
        return len(self._index.get(store) or {}) <= self._size(store)

    # The stores' lists of changes.

    def _feed_due(self, now: float) -> bool:
        for store in PRINTING_STORES:
            if (now - self.feed_at.get(store, 0) >= FEED_EVERY and self._free(store, now)
                    and self._index.get(store) and not self._few(store)):
                self._feed(store, now)
                return True
        return False

    def _feed(self, store: str, now: float):
        host, last = STORES[store][1], self.feeds.get(store, "")
        since = _earlier(last, OVERLAP) if last else ""
        self.feed_at[store] = now
        cursor, newest, hits, caught = None, "", {}, False
        for _ in range(FEED_PAGES):
            began = time.time()
            got = self.shop.changed(host, cursor)
            self._asked(store, began)
            if got is None:
                return          # no answer: the same stretch is read at the next look
            nodes, cursor = got
            for handle, when in nodes:
                newest = newest or when
                if not since or when < since:
                    caught = True
                    break
                hits.setdefault(handle, when)
            if caught or not cursor:
                caught = True
                break
        # (A store with nothing on its list: nothing changed. Followed from now on.)
        newest = newest or last or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        with self.lock:
            if not caught:
                # Too far behind (the watcher was off, or the store changed thousands of
                # products at once): the list can't say what was missed, so every card is read.
                self.stats["lost"] += 1
                self.feed_ok[store] = now
                for keys in self._index.get(store, {}).values():
                    for key in keys:
                        self.entries[key].hot = True
            else:
                self.feed_ok.setdefault(store, now)    # from here on the list is followed without a gap
            self.feeds[store] = max(newest, last)
            for handle, when in hits.items():
                if self.fed.get((store, handle)) == when:
                    continue                   # (acted on already, in the stretch that's read twice)
                keys = self._index.get(store, {}).get(handle)
                if keys:
                    self.fed[(store, handle)] = when
                    for key in keys:
                        self.entries[key].hot = True
                elif store == PRINTING_STORES[0] and (key := self._guesses.get(handle)) and key in self.entries:
                    self.fed[(store, handle)] = when
                    self.entries[key].search = True    # the first store may list it now
            # A change the hourly read came across before this list was read: is it on the list?
            for s, handle in [k for k in self.suspects if k[0] == store]:
                del self.suspects[(s, handle)]
                if caught:
                    self.total["announced" if handle in hits else "missed"] += 1
                    self.stats["missed"] += handle not in hits

    # Reading products again.

    def _size(self, store: str) -> int:
        return max(1, self.batch.get(store) or SIZES.get(store, SIZE_ELSE))

    def _read_due(self, now: float) -> bool:
        """Products on a store's list of changes, and cards never read yet: now."""
        first, pick = PRINTING_STORES[0], None
        with self.lock:
            for key, e in self.entries.items():     # a new card: its address at Face to Face Games is tried first
                if not e.store and not e.found and not e.search and not e.guess:
                    handles = self._at_first(key)
                    if handles:
                        e.store, e.handle, e.guess = first, handles[0], True
                        e.finish, e.exact, e.hot = ("foil" if self.wants[key].foil else ""), True, True
                    else:
                        e.search = True
            for store in PRINTING_STORES:
                if not self._free(store, now):
                    continue
                keys = [k for k, e in self.entries.items() if e.store == store and e.handle and (e.hot or not e.seen)
                        and not e.lost]
                if keys:
                    keys.sort(key=lambda k: self.entries[k].seen)
                    pick = store, keys[:self._size(store)]
                    break
        if pick:
            self._read(*pick, hot=True)
        return bool(pick)

    def _pass_due(self, now: float) -> bool:
        """The hourly read: the cards read longest ago, a batch at a time, spread evenly
        over the hour. (A store with only a few of your cards: all of them, every few
        minutes.) A card that has waited its hour is read without waiting for the batch's
        turn: after a pause, or a store that was away, the watcher catches up at once."""
        pick = None
        with self.lock:
            for store in PRINTING_STORES:
                if not self._free(store, now):
                    continue
                seen = [e.seen for e in self.entries.values() if e.store == store and e.handle and not e.guess
                        and not e.lost]
                if not seen:
                    continue
                size, every = self._size(store), FEW_EVERY if self._few(store) else PASS_EVERY
                wait = max(GAP, every / -(-len(seen) // size))
                if now < self.pass_at.setdefault(store, now + wait) and now - min(seen) < every:
                    continue
                self.pass_at[store] = now + wait
                keys = [k for k, e in self.entries.items() if e.store == store and e.handle and not e.guess
                        and not e.lost]
                keys.sort(key=lambda k: self.entries[k].seen)
                pick = store, keys[:size]
                break
        if pick:
            self._read(*pick, hot=False)
        return bool(pick)

    def _probe_due(self, now: float) -> bool:
        """Cards the first store didn't list: is there a product at their usual address there
        now? Asked for many at once, as often as the cards it does list are read. A card
        that turns up is searched for properly (the search decides, not this look)."""
        first = PRINTING_STORES[0]
        with self.lock:
            if now < self.probe_at or not self._free(first, now) or not self._guesses:
                return False
            handles, size = sorted(self._guesses), self._size(first)
            every = FEW_EVERY if self._few(first) else PASS_EVERY
            self.probe_at = now + max(GAP, every / -(-len(handles) // size))
            self.probe_from = self.probe_from if self.probe_from < len(handles) else 0
            chunk = handles[self.probe_from:self.probe_from + size]
            self.probe_from += size
        began = time.time()
        pages = self.shop.products(STORES[first][1], chunk, COPIES.get(first, COPIES_ELSE))
        self._asked(first, began)
        if pages is ca_prices.TOO_BIG:
            self.batch[first] = max(1, len(chunk) // 2)
        if not isinstance(pages, dict):
            return True
        with self.lock:
            for handle, page in pages.items():
                key = self._guesses.get(handle)
                e = self.entries.get(key) if key else None
                if page and e and not e.guess and _sure(exact.on_page(first, self.wants[key], handle, page)):
                    e.search = True
        return True

    def _read(self, store: str, keys: list[str], hot: bool):
        host = STORES[store][1]
        with self.lock:
            handles = list(dict.fromkeys(self.entries[k].handle for k in keys if k in self.entries))
        began = time.time()
        pages = self.shop.products(host, handles, COPIES.get(store, COPIES_ELSE))
        self._asked(store, began)
        if pages is ca_prices.TOO_BIG:
            self.batch[store] = max(1, len(handles) // 2)     # ask for half as many at once
            return
        if pages is None:
            return
        for handle, page in list(pages.items()):
            if page.get("more"):       # more copies than were asked for: read the whole product
                began = time.time()
                pages[handle] = self.shop.page(host, handle)
                self._asked(store, began)
        now = self.clock()
        with self.lock:
            for key in keys:
                e = self.entries.get(key)
                page = pages.get(e.handle) if e and e.store == store else None
                if page is None:
                    continue           # (not read, or the card left the collection meanwhile)
                offer = exact.on_page(store, self.wants[key], e.handle, page) if page else None
                if offer and (offer.finish, offer.exact) == (e.finish, e.exact) and (not e.guess or _sure(offer)):
                    e.guess = False
                    e.found = e.found or now      # (a search starts with this very read)
                    self._priced(key, store, offer, now, announced=hot)
                else:
                    # Gone, or no longer clearly this printing's copy: the stores are searched again.
                    if e.guess:
                        e.store = e.handle = ""
                        e.guess = False
                    else:
                        e.lost = True
                    e.search, e.hot = True, False
            self._reindex()

    def _priced(self, key: str, store: str, offer, now: float, announced: bool = True):
        """This printing's price was just read at the store: keep it."""
        e = self.entries[key]
        new, old = ca_prices.offer_row(store, offer), self._row(key)
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if not old or list(old[:3]) != new:
            self.changes[key] = new + [today]
            if old:
                self.stats["changes"] += 1
                self.total["changes"] += 1
                self.recent.append({"key": key, "was": old[0], "now": new[0], "in_stock": bool(new[1]),
                                    "was_in_stock": bool(old[1]), "store": new[2], "at": round(now)})
                if not announced and e.seen and e.store == store and e.seen >= self.feed_ok.get(store, float("inf")):
                    self.suspects[(store, offer.handle)] = key    # did the store's list say so? (_feed)
        elif len(old) < 4 or old[3] != today:
            self.days[key] = new + [today]
        self.unsaved += (e.store, e.handle) != (store, offer.handle) or not e.seen
        e.store, e.handle, e.finish, e.exact = store, offer.handle, offer.finish, offer.exact
        e.seen, e.hot = now, False

    # Searching the stores again.

    def _search_every(self, key: str, e: Entry) -> float | None:
        """How often a card is searched for again (None: never, reading its product is enough)."""
        first = PRINTING_STORES[0]
        if e.store != first or not _plain(e):
            return SEARCH_EVERY     # no store lists it, or not the first store, or a special copy
        if e.handle in self._at_first(key):
            return None             # a search would read this same product first, and stop there
        return SEARCH_ALL_EVERY

    def _search_due(self, now: float) -> bool:
        # A search asks the stores in their order. One that hasn't been answering is left
        # alone until its time (the search counts it as not answering): the others don't wait for it.
        first = PRINTING_STORES[0]
        if not all(self._free(s, now) or (s != first and self._slow(s)) for s in PRINTING_STORES):
            return False
        with self.lock:
            due, age = None, 0.0
            for key, e in self.entries.items():
                if e.guess or now < e.retry:
                    continue
                if e.search:
                    due = key
                    break
                every = self._search_every(key, e)
                if every and e.found and now - e.found - every >= age:
                    due, age = key, now - e.found - every
            want = self.wants.get(due) if due else None
        if not want:
            return False
        self._search(due, want)
        return True

    def _search(self, key: str, want):
        began = time.time()
        got, asked, silent = None, [], []
        for store in PRINTING_STORES:
            if not self._free(store, self.clock()):
                silent.append(store)       # (it hasn't been answering: not asked before its time)
                continue
            asked.append(store)
            found = exact.find(self.shop, store, STORES[store][1], want)
            if found is exact.FAILED:
                silent.append(store)
                if store == PRINTING_STORES[0]:
                    break            # the first store didn't answer: another store's price isn't sure
            elif found:
                got = (store, found)
                break
        for store in asked:
            self._asked(store, began)
        now = self.clock()
        with self.lock:
            e = self.entries.get(key)
            if e is None:
                return
            if got and e.store in silent and e.store != got[0]:
                got = None           # the store its price is from didn't answer: that price stays for now
            if got:
                first_time = not e.found
                self._priced(key, got[0], got[1], now)
                e.search, e.lost, e.miss, e.fails, e.retry = False, False, 0, 0, 0.0
                every = self._search_every(key, e)
                e.found = now - (_spread(key, every) if first_time and every else 0)
            elif silent:
                # A store didn't answer: what was found before stays, and the stores are asked
                # again after ten minutes, then twenty, forty ... (a store that is down all
                # day isn't asked about every card every ten minutes).
                e.fails += 1
                e.retry = now + min(SEARCH_EVERY, RETRY * 2 ** min(e.fails - 1, 10))
            elif e.store and e.handle and not e.lost and not e.guess and now - e.seen <= 2 * PASS_EVERY:
                # No search shows it, and its product was read at its own address a moment
                # ago: a store's search doesn't show everything it sells (Face to Face Games
                # hides what is sold out). The product is the card, so its price stays.
                e.found, e.search, e.miss, e.fails, e.retry = now, False, 0, 0, 0.0
            elif self._unsure(key, now) and self._row(key):
                # Scryfall hasn't said what this printing is yet (it may only come in foil, or
                # only in Japanese), so it may have been looked for as the wrong product: the
                # price found before stays until it has (sync then has the stores asked again).
                e.found, e.search, e.miss, e.fails, e.retry = now, False, 0, 0, 0.0
            elif self._row(key) and e.miss + 1 < MISSES:
                e.miss += 1                               # no store lists it? Asked once more before its price goes
                e.search, e.retry = True, now + RETRY
            else:
                if old := self._row(key):
                    self.changes[key] = None              # no store lists this printing any more
                    self.stats["changes"] += 1
                    self.total["changes"] += 1
                    self.recent.append({"key": key, "was": old[0], "now": None, "store": old[2], "at": round(now)})
                self.unsaved += 1
                e.store = e.handle = e.finish = ""
                e.exact, e.seen, e.found = True, now, now
                e.search, e.lost, e.hot, e.miss, e.fails, e.retry = False, False, False, 0, 0, 0.0
            self._reindex()

    # --- Saving -----------------------------------------------------------------------------

    def _new_day(self):
        today = time.strftime("%Y-%m-%d")
        if self.stats["day"] != today:
            self.stats = {"day": today, "requests": {}, "changes": 0, "missed": 0, "lost": 0, "refused": 0}

    def _flush(self, now: float):
        """Save the prices that changed, at once. Prices that are only "the same, seen
        again today" wait a few minutes, so the file isn't written for every card."""
        if not self.changes and not (self.days and now - self.day_saved >= DAY_SAVE_EVERY):
            return
        rows = self.days | self.changes
        changed = bool(self.changes)
        self.changes, self.days, self.day_saved = {}, {}, now
        try:
            if not ca_prices.remember_many(rows):
                self.ready, self.synced = False, 0.0     # the price file changed under us: look at it again
                return
        except (OSError, TypeError, ValueError):
            return
        vault = getattr(self.scanner, "vault", None)
        if vault is None:
            from .vault import reload_prices
            reload_prices(self.scanner)
        else:
            for key, row in rows.items():
                if row:
                    vault.by_printing[key] = row
                else:
                    vault.by_printing.pop(key, None)
        if changed:
            self.changed_at = now

    def _snapshot(self, now: float):
        """Prices changed: note the collections' new value, an hour apart at most."""
        if self.changed_at > self.snapshot_at and now - self.snapshot_at >= SNAPSHOT_EVERY and self.weekly:
            self.snapshot_at = now
            self.weekly._snapshot_now()

    # --- For the pages ----------------------------------------------------------------------

    def status(self) -> dict:
        now = self.clock()
        with self.lock:
            priced = [e for e in self.entries.values() if e.store and e.handle and not e.guess]
            waiting = sum(1 for e in self.entries.values() if e.guess or e.search or (e.store and not e.seen)
                          or (not e.store and not e.found))
            oldest = min((e.seen for e in priced if e.seen), default=0)
            slow = sorted(STORES[s][0] for s, g in self.gap.items() if g > GAP * 2)
            return {"on": self.state == "watching", "state": self.state, "note": self.note,
                    "cards": len(self.entries), "priced": len(priced), "waiting": waiting,
                    "oldest": round(oldest) if oldest else 0, "newest": round(max((e.seen for e in priced), default=0)),
                    "now": round(now), "changes_today": self.stats["changes"], "changes": self.total["changes"],
                    "missed": self.total["missed"], "announced": self.total["announced"],
                    "requests_today": dict(self.stats["requests"]), "refused_today": self.stats["refused"],
                    "slow": slow, "every": {"changes": FEED_EVERY, "all": PASS_EVERY},
                    "recent": list(self.recent)[-RECENT:][::-1]}

    def age(self) -> float | None:
        """Seconds since the store price that was read longest ago was read: every store
        price shown is at most this old. A card that still has a price from before and is
        waiting to be looked up (the first hours after the watcher starts) counts with that
        price's day. None while the watcher isn't at work."""
        if self.state != "watching":
            return None
        now = self.clock()
        if now - self._age[0] < 15:
            return self._age[1] + (now - self._age[0]) if self._age[1] is not None else None
        today = datetime.fromtimestamp(now).date()
        with self.lock:
            oldest = None
            for key, e in self.entries.items():
                if e.store and e.handle and not e.guess and e.seen:
                    at = e.seen
                elif row := self._row(key):
                    try:
                        days = (today - datetime.strptime(str(row[3]), "%Y-%m-%d").date()).days
                    except (IndexError, ValueError):
                        days = 7                      # (no day on it: from the last weekly check, at best)
                    if days <= 0:
                        continue                      # found at a store today (the scanner): read within the minute
                    at = now - days * 86400
                else:
                    continue                          # no store price is shown for it
                oldest = at if oldest is None else min(oldest, at)
        self._age = (now, now - oldest if oldest is not None else None)
        return self._age[1]

    def fresh(self) -> bool:
        """True while the watcher is at work and keeping up: the weekly check then leaves the
        printings to it, and the daily checks of valuable and new cards aren't needed. False
        when it has stopped, and when a store hasn't answered it for six hours or a card's
        price hasn't been read for that long: those checks then do their work as before."""
        now = self.clock()
        if self.offline or not self.stepped or now - self.stepped >= 300:
            return False
        if now - self.began < GRACE:
            return True          # (just started: it is catching up on what it missed)
        with self.lock:
            seen = [e.seen for e in self.entries.values() if e.store and e.handle and not e.guess]
            down = [t for t in self.down_since.values() if now - t >= BEHIND]
        return not down and (not seen or now - min(seen) < BEHIND)

    def unlisted(self) -> list[str]:
        """The printings no store lists: searched for, found at none, and no price is shown
        for them. The sorter's Pi is told (pi_sync.py), so it doesn't ask the stores about
        them again or price them with an older row of its own. Not the ones still being
        asked about, nor the ones Scryfall hasn't described yet (their search proves nothing)."""
        now = self.clock()
        with self.lock:
            return sorted(k for k, e in self.entries.items()
                          if not e.store and e.found and not e.search and not e.guess
                          and not self._unsure(k, now) and not self._row(k))

    def settled(self, key: str) -> bool:
        """True when this printing's store price is in the watcher's hands just now: it reads
        the product all day, or it found no store listing it. False for a card it hasn't got
        to yet or is asking about again, and whenever it isn't keeping up (fresh). The sorter
        asks before it looks a card up at the stores itself (price_now.py)."""
        if not self.fresh():
            return False
        now = self.clock()
        with self.lock:
            e = self.entries.get(key)
            if e is None or e.guess or e.search or self._unsure(key, now):
                return False
            return bool(e.store and e.handle and e.seen) or bool(not e.store and e.found)

    def read_all(self):
        """Read every card's product again now, not at its turn in the hour ("Check prices now")."""
        with self.lock:
            for e in self.entries.values():
                e.hot = bool(e.store and e.handle)

    def loop(self, first_wait: float = 45):
        """Run for as long as the app does (started by app.py, not in tests). It starts
        before the weekly jobs first look at what is due, so they know it is at work."""
        time.sleep(first_wait)
        while not self.offline:
            try:
                wait = self.step()
                self._snapshot(self.clock())
            except Exception:      # one odd answer never stops the watcher
                log.exception("The price watcher hit an error; it carries on in a minute.")
                wait = 60.0
            time.sleep(wait)


def new_shop(**kw) -> ca_prices.Shop:
    """The watcher's way of asking the stores: one try a request (a store that's busy is
    left alone and asked later, not three times in a row), half a second before each, and
    no "leave it for five minutes" of the Shop's own: the watcher does the slowing down
    (_asked), and it has to know of every request that wasn't answered. Only through the
    stores' Storefront API: the older search and product pages are never asked all day."""
    return ca_prices.Shop(**{"pause": 0.5, "tries": 1, "timeout": 20, "limit": 10 ** 9, "api_only": True} | kw)


def _plain(e: Entry) -> bool:
    return e.exact and e.finish in ("", "foil")


def _sure(offer) -> bool:
    """A plain copy under the card's own number: one product settles it (exact.find)."""
    return bool(offer) and offer.exact and offer.finish in ("", "foil")


def urlhost(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0]


def follows_a_server() -> bool:
    """True on a sorter Pi that a server reads its cards from: the server keeps the prices
    (two watchers behind one internet connection would ask every store twice)."""
    try:
        from . import pi_sync
        seen = float(json.loads(pi_sync.site_file().read_text()).get("seen") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return time.time() - seen < 7 * 24 * 3600
