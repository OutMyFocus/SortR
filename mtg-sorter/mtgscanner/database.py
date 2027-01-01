"""The card database: every known card with its fingerprint and price.

It's a single SQLite file (data/cards.db) that build_db.py creates.
"""

import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import carddb, config, name_search

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,          -- Scryfall's unique ID for this printing
    name TEXT NOT NULL,
    set_code TEXT NOT NULL,
    set_name TEXT,
    collector_number TEXT,
    rarity TEXT,
    colors TEXT,                  -- e.g. "W,U" (empty for colorless)
    price_usd REAL,               -- NULL if Scryfall has no price
    price_usd_foil REAL,
    fingerprint BLOB NOT NULL     -- perceptual hash: 64 bytes (whole card + art), 32 in older databases
);

-- Extra fingerprints taught from your own scans (the Train tab). A card can have
-- several. Kept when build_db.py refreshes the cards.
CREATE TABLE IF NOT EXISTS learned (
    scan TEXT PRIMARY KEY,        -- the picture it came from, in data/captures
    card_id TEXT NOT NULL,
    fingerprint BLOB NOT NULL,
    added TEXT
);

-- The back face of a double-faced card (one that turns over, a modal one): its own
-- fingerprint, so the card reads whichever face is up. Made by build_db.py.
CREATE TABLE IF NOT EXISTS faces (
    card_id TEXT PRIMARY KEY,     -- the card (cards.id) whose back this is
    fingerprint BLOB NOT NULL
);

-- Printings picked by hand that aren't in the cards table (fetched from Scryfall with
-- the "Other printing" picker). No fingerprint of their own; scans taught to them in the
-- Train tab work like any other learned scan.
CREATE TABLE IF NOT EXISTS extra_cards (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    set_code TEXT NOT NULL,
    set_name TEXT,
    collector_number TEXT,
    rarity TEXT,
    colors TEXT,
    price_usd REAL,
    price_usd_foil REAL
);
"""

# A card looked up by its name read the whole table, every printing ever made: 5 ms, and
# Decks and the Wishlist do it for a hundred names.
NAME_INDEX = "CREATE INDEX IF NOT EXISTS cards_by_name ON cards (name COLLATE NOCASE)"

_COLUMNS = "id, name, set_code, set_name, collector_number, rarity, colors, price_usd, price_usd_foil"


@dataclass
class Card:
    id: str
    name: str
    set_code: str
    set_name: str
    collector_number: str
    rarity: str
    colors: str
    price_usd: float | None
    price_usd_foil: float | None


@dataclass
class Hit:
    """The closest card to one fingerprint, and how clear-cut that is."""
    id: str
    distance: int                 # bits that differ from the closest fingerprint (0 = identical)
    margin: int                   # how many more bits the closest card with a DIFFERENT name is away
    candidates: list[tuple[str, int]] = field(default_factory=list)   # (id, distance) of the next-closest names


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    # The app reads from both its camera thread and its web server, so allow sharing.
    conn = sqlite3.connect(path, check_same_thread=False, timeout=60)
    try:
        # Write-ahead logging lets the app keep reading while build_db.py adds cards.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    except BaseException:
        conn.close()   # not left open on a file that open_matcher is about to move away
        raise
    try:
        conn.execute(NAME_INDEX)
        conn.commit()
    except sqlite3.Error:
        pass           # a read-only or full disk: names are found without it, slower
    return conn


def is_damaged(e: BaseException) -> bool:
    """True when SQLite says the file itself is spoiled ("file is not a database", "database
    disk image is malformed"). Not when it's only locked, read-only, or on a disk that is
    full or gone: those pass, and the database must be left exactly where it is."""
    if not isinstance(e, sqlite3.DatabaseError):
        return False
    code = getattr(e, "sqlite_errorcode", None)   # Python 3.11 and later
    if code is not None:
        return code & 0xFF in (11, 26)             # SQLITE_CORRUPT, SQLITE_NOTADB
    return type(e) is sqlite3.DatabaseError        # before 3.11 those two come as the plain class


DAMAGED_KEPT = 2    # set-aside databases kept (each is tens of MB)


def set_aside(path: Path) -> Path | None:
    """Move a database that can't be read out of the way, with its write-ahead files, and
    return where it went (None when it can't be moved). Nothing is deleted but older
    set-aside copies beyond DAMAGED_KEPT."""
    aside = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        os.replace(path, aside)
    except OSError:
        return None
    for extra in ("-wal", "-shm"):
        try:
            os.replace(str(path) + extra, str(aside) + extra)
        except OSError:
            pass
    old = sorted(p for p in path.parent.glob(path.name + ".damaged-*") if not p.name.endswith(("-wal", "-shm")))
    for p in old[:-DAMAGED_KEPT]:
        for name in (str(p), str(p) + "-wal", str(p) + "-shm"):
            try:
                os.unlink(name)
            except OSError:
                pass
    return aside


def set_aside_copies(path: Path) -> list[str]:
    """The names of the damaged databases kept beside this one, newest last."""
    try:
        return sorted(p.name for p in path.parent.glob(path.name + ".damaged-*") if not p.name.endswith(("-wal", "-shm")))
    except OSError:
        return []


def open_matcher(path: Path) -> "Matcher":
    """The card database, loaded and ready to match against.

    A database that is damaged (a power cut while it was written, a failing memory card)
    used to stop the whole app at start: no page opened, in Docker the container restarted
    for ever, and the collection, which was fine, couldn't be reached either. Now the file
    is set aside as cards.db.damaged-<time> and the app starts with an empty database: every
    page works, nothing is recognized, and Home and Maintenance say how to get the cards
    back (a kept backup, or Download every card)."""
    conn = None
    try:
        conn = connect(path)
        return Matcher(conn)
    except sqlite3.DatabaseError as e:
        if conn is not None:
            conn.close()
        if not is_damaged(e):
            raise
        aside = set_aside(path)
        if aside is None:
            raise
        log.error("The card database %s is damaged (%s). It is kept as %s and the app starts with an empty "
                  "one: restore a backup or press Download every card on the Maintenance page.", path, e, aside.name)
    return Matcher(connect(path))


# Lookup table: how many 1-bits are in each possible byte value (0-255). Only used
# with NumPy older than 2.0, which lacks np.bitwise_count.
_POPCOUNT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint16)


def _popcount(x: np.ndarray) -> np.ndarray:
    """The 1-bits in each row of 64-bit numbers."""
    if hasattr(np, "bitwise_count"):
        # Column by column: a sum along each short row is about twice as slow over 100k rows.
        counts = np.bitwise_count(x)
        total = counts[:, 0].astype(np.uint16)
        for k in range(1, counts.shape[1]):
            total += counts[:, k]
        return total
    return _POPCOUNT[x.view(np.uint8)].sum(axis=1)


def _split(fps: list[bytes]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fingerprints as (whole-card hashes, art hashes, has art) arrays of 64-bit numbers.

    A fingerprint is 64 bytes: 32 for the whole card, then 32 for its art (vision.py).
    Databases built before the art fingerprint have 32-byte ones; they still match on
    the whole card until build_db.py refreshes them."""
    n = len(fps)
    whole = np.zeros((n, 4), dtype=np.uint64)
    art = np.zeros((n, 4), dtype=np.uint64)
    has_art = np.zeros(n, dtype=bool)
    if n:
        buf = np.frombuffer(b"".join(fp[:32].ljust(32, b"\0") for fp in fps), dtype=np.uint64)
        whole[:] = buf.reshape(n, 4)
        long = [i for i, fp in enumerate(fps) if len(fp) >= 64]
        if long:
            art[long] = np.frombuffer(b"".join(fps[i][32:64] for i in long), dtype=np.uint64).reshape(-1, 4)
            has_art[long] = True
    return whole, art, has_art


def _distances(table: tuple, fp: bytes) -> np.ndarray:
    """Bits that differ between the fingerprint and every known one (0-256).

    With both art fingerprints there, it's the average of the whole-card and art
    distances: a different card has to look alike in both to come close."""
    whole, art, has_art = table
    d = _popcount(np.bitwise_xor(whole, np.frombuffer(fp[:32], dtype=np.uint64)))
    if len(fp) >= 64 and has_art.any():
        da = _popcount(np.bitwise_xor(art, np.frombuffer(fp[32:64], dtype=np.uint64)))
        d = np.where(has_art, (d + da) // 2, d)
    return d


def fingerprint_distance(a: bytes, b: bytes) -> int:
    """How far apart two fingerprints are, on the same scale as a match's distance."""
    return int(_distances(_split([a]), b)[0])


def _name_key(name: str) -> str:
    """Printings of the same card count as one answer, whatever the set."""
    return name.split(" // ")[0].strip().lower()


class Matcher:
    """Loads every fingerprint into memory and finds the closest one to a scan."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._lock = threading.Lock()
        # Stock pictures to tell look-alike printings apart (printings.StockPictures), when
        # the app has the internet for them. None: the fingerprint's choice stands.
        self.pictures = None
        self.reload()

    def reload(self):
        """Read the fingerprints again, e.g. after training or after build_db.py added cards."""
        with self._lock:
            rows = self.conn.execute("SELECT id, name, fingerprint FROM cards").fetchall()
            backs = self.conn.execute(
                "SELECT f.card_id, c.name, f.fingerprint FROM faces f JOIN cards c ON c.id = f.card_id").fetchall()
            learned = self.conn.execute(
                "SELECT l.card_id, c.name, l.fingerprint FROM learned l JOIN "
                "(SELECT id, name FROM cards UNION ALL SELECT id, name FROM extra_cards) c ON c.id = l.card_id").fetchall()
        # An empty database (a fresh install, before build_db.py or a restored backup) still
        # starts: every scan simply comes back as not recognized, and the Maintenance page says why.
        cards = len(rows)
        rows += backs + learned
        ids = [r[0] for r in rows]
        # Every card name gets a number, so "is this the same card?" is an integer compare.
        self._name_numbers: dict[str, int] = {}
        names = np.fromiter((self._name_numbers.setdefault(_name_key(r[1]), len(self._name_numbers)) for r in rows),
                            dtype=np.int32, count=len(rows))
        # Fingerprints as 64-bit numbers: comparing those is much faster.
        hashes = _split([bytes(r[2]) for r in rows])
        self.card_count, self.learned_count, self.back_count = cards, len(learned), len(backs)
        # The stock fingerprints (every card's front, then the backs) come first, then the learned ones.
        self._stock = cards + len(backs)
        # Cards still on the whole-card-only fingerprint (built before the art one was added).
        self.old_count = int((~hashes[2][:self.card_count]).sum())
        # Where each card's own (stock) fingerprint is in the table, for distance_to(), and
        # its back's, for a double-faced card.
        self._rows = {card_id: i for i, card_id in reversed(list(enumerate(ids[:cards])))}
        self._backs = {card_id: cards + k for k, card_id in enumerate(ids[cards:self._stock])}
        self._table = ids, hashes, names   # swapped in one step, so a scan never sees half of it

    def set_codes(self) -> dict[str, str]:
        """Every printing's set code, by its id."""
        with self._lock:
            return dict(self.conn.execute("SELECT id, set_code FROM cards").fetchall())

    def add_learned(self, scan: str, card_id: str, fp: bytes):
        """Learn one scan right away (the Keep learning switch), without a full reload."""
        with self._lock:
            self.conn.execute("INSERT OR REPLACE INTO learned VALUES (?, ?, ?, datetime('now', 'localtime'))", (scan, card_id, fp))
            self.conn.commit()
            row = self._card_row(card_id)
            if row is None:
                return   # a card it doesn't know at all: nothing to learn it as
            ids, hashes, names = self._table
            number = self._name_numbers.setdefault(_name_key(row[1]), len(self._name_numbers))
            one = _split([fp])
            hashes = tuple(np.concatenate([a, b]) for a, b in zip(hashes, one))
            self._table = (ids + [card_id], hashes, np.append(names, np.int32(number)))
            self.learned_count += 1

    def learned_scans(self, card_ids: list[str], most: int) -> dict[str, list[str]]:
        """The scans taught to each of these cards (pictures in data/captures), newest
        first, at most `most` each."""
        if not card_ids:
            return {}
        marks = ",".join("?" * len(card_ids))
        with self._lock:
            rows = self.conn.execute(f"SELECT card_id, scan FROM learned WHERE card_id IN ({marks}) "
                                     "ORDER BY added DESC, rowid DESC", list(card_ids)).fetchall()
        found: dict[str, list[str]] = {}
        for card_id, scan in rows:
            scans = found.setdefault(card_id, [])
            if len(scans) < most:
                scans.append(scan)
        return found

    def _closest(self, dists: np.ndarray) -> int:
        # On a tie, the last one wins: learned scans come after the cards, and what
        # you taught it beats the stock picture.
        i = len(dists) - 1 - int(dists[::-1].argmin())
        if i >= self._stock and dists[i] > config.MAX_LEARNED_DISTANCE:
            i = int(dists[:self._stock].argmin())   # not close enough to trust: stock pictures only
        return i

    def distance_to(self, card_id: str, fp: bytes) -> int | None:
        """How far a fingerprint is from one card's stock picture (None: no such card),
        either face of a double-faced card. Much cheaper than rank(), which compares
        with every card."""
        front, back = self.face_distances(card_id, fp)
        return front if back is None or front is None else min(front, back)

    def face_distances(self, card_id: str, fp: bytes) -> tuple[int | None, int | None]:
        """How far a fingerprint is from a card's front and from its back (None: no such
        card, or no back)."""
        ids, (whole, art, has_art), _ = self._table
        out = []
        for i in (self._rows.get(card_id), self._backs.get(card_id)):
            if i is None or i >= len(ids) or ids[i] != card_id:
                out.append(None)
            else:
                out.append(int(_distances((whole[i:i + 1], art[i:i + 1], has_art[i:i + 1]), fp)[0]))
        return out[0], out[1]

    def lookalikes(self, card_id: str, fp: bytes, window: int, most: int) -> list[tuple[str, int]]:
        """The printings of this card that the fingerprint can hardly tell apart from it:
        same name, and no more than `window` bits further from fp than the closest of
        them. (card id, distance), this card first, then the closest ones."""
        ids, hashes, names = self._table
        i = self._rows.get(card_id)
        if i is None or i >= len(ids) or ids[i] != card_id:
            return []
        same = np.flatnonzero(names[:self._stock] == names[i])
        whole, art, has_art = hashes
        dists = _distances((whole[same], art[same], has_art[same]), fp)
        nearest: dict[str, int] = {}     # each printing once, by its closer face
        for d, j in zip(dists, same):
            card = ids[int(j)]
            nearest[card] = min(int(d), nearest.get(card, 10 ** 6))
        if len(nearest) < 2:
            return []
        least = min(nearest.values())
        close = [(d, card) for card, d in nearest.items() if d <= least + window]
        mine = next((d for d, other in close if other == card_id), None)
        if mine is None or len(close) < 2:
            return []
        rest = sorted((d, other) for d, other in close if other != card_id)[:most - 1]
        return [(card_id, mine)] + [(other, d) for d, other in rest]

    def best_match(self, fp: bytes) -> tuple[str, int]:
        """Return (card id, distance) of the closest card. Smaller distance is better."""
        ids, hashes, _ = self._table
        if not ids:
            return "", 256
        dists = _distances(hashes, fp)
        i = self._closest(dists)
        return ids[i], int(dists[i])

    def rank(self, fp: bytes, candidates: int = 3) -> Hit:
        """The closest card, how far behind the closest *different* card is (the margin),
        and the next few different cards in case the first guess is wrong."""
        ids, hashes, names = self._table
        if not ids:
            return Hit("", 256, 0)   # nothing to compare with: as far from a match as it gets
        dists = _distances(hashes, fp)
        i = self._closest(dists)
        others = dists[names != names[i]]
        margin = int(others.min()) - int(dists[i]) if others.size else 256
        hit = Hit(ids[i], int(dists[i]), margin)
        if candidates:
            k = min(len(dists) - 1, 48)
            top = np.argpartition(dists, k)[:k + 1]
            seen = {int(names[i])}
            for j in top[np.argsort(dists[top], kind="stable")]:
                if int(names[j]) in seen:
                    continue
                seen.add(int(names[j]))
                hit.candidates.append((ids[j], int(dists[j])))
                if len(hit.candidates) >= candidates:
                    break
        return hit

    def search(self, text: str, limit: int = 24) -> list[Card]:
        """Cards for picking the right one by hand, best first: by name, forgiving about
        accents, apostrophes, word order and typos (name_search.py), by name and set code
        ("sol ring cmm"), or by set code and number ("FRA 419")."""
        text = " ".join(str(text or "").split())
        out: dict[str, Card] = {}
        if m := name_search.NUMBER.fullmatch(text):
            out = {c.id: c for c in self._numbered(m[1], m[2])}
        names = self._names_index()
        found, code = names.find(text), ""
        if not found and " " in text:
            front, last = text.rsplit(" ", 1)
            if last.upper() in self._set_codes():
                found, code = names.find(front) or names.close(front), last.lower()
        if not found and not out:
            found = names.close(text)
        # (each name has a printing or more, so the first `limit` names are enough, unless
        # only one set's are wanted)
        for card in self._named(found[:300] if code else found[:limit]):
            if not code or card.set_code.lower() == code:
                out.setdefault(card.id, card)
        return list(out.values())[:limit]

    def _named(self, names: list[str]) -> list[Card]:
        """Every printing of these cards, in the names' order."""
        marks, place = ",".join("?" * len(names)), {n: i for i, n in enumerate(names)}
        with self._lock:
            rows = self.conn.execute(f"SELECT {_COLUMNS} FROM cards WHERE name IN ({marks}) "
                                     f"UNION SELECT {_COLUMNS} FROM extra_cards WHERE name IN ({marks})", names * 2).fetchall()
        return sorted((Card(*r) for r in rows), key=lambda c: (place[c.name], c.set_code, c.collector_number))

    def _numbered(self, set_code: str, number: str) -> list[Card]:
        with self._lock:
            rows = self.conn.execute(
                " UNION ".join(f"SELECT {_COLUMNS} FROM {table} WHERE lower(set_code) = ? AND lower(collector_number) = ?"
                               for table in ("cards", "extra_cards")), (set_code.lower(), number.lower()) * 2).fetchall()
        return [Card(*r) for r in rows]

    def _set_codes(self) -> set[str]:
        self._names_index()
        return self.__dict__["_found_by"][2]

    def _names_index(self) -> "name_search.Names":
        """Every card name ready to search, made again when cards were added since."""
        with self._lock:
            now = self.conn.execute("SELECT (SELECT count(*) FROM cards), (SELECT count(*) FROM extra_cards)").fetchone()
        kept = self.__dict__.get("_found_by")
        if kept is None or kept[0] != now:
            with self._lock:
                names = [r[0] for r in self.conn.execute("SELECT name FROM cards UNION SELECT name FROM extra_cards")]
                sets = {r[0] for r in self.conn.execute("SELECT upper(set_code) FROM cards UNION SELECT upper(set_code) FROM extra_cards")}
            played = {n.lower(): i for i, (n, _) in enumerate(carddb.by_popularity())}
            names.sort(key=lambda n: (played.get(n.lower(), len(played)), n))
            kept = self.__dict__["_found_by"] = now, name_search.Names(names), sets
        return kept[1]

    def printings(self, name: str) -> list[Card]:
        """Every printing of this exact card name in the database."""
        with self._lock:
            rows = self.conn.execute(f"SELECT {_COLUMNS} FROM cards WHERE name = ? COLLATE NOCASE "
                                     f"UNION SELECT {_COLUMNS} FROM extra_cards WHERE name = ? COLLATE NOCASE "
                                     "ORDER BY set_code", (name, name)).fetchall()
        return [Card(*r) for r in rows]

    def sets(self) -> list[tuple[str, str, int]]:
        """(set code, set name, cards) for every set in the database."""
        with self._lock:
            return self.conn.execute("SELECT upper(set_code), max(set_name), count(*) FROM cards "
                                     "GROUP BY upper(set_code)").fetchall()

    def names(self) -> list[str]:
        """Every card name in the database, once each."""
        with self._lock:
            return [r[0] for r in self.conn.execute("SELECT DISTINCT name FROM cards")]

    def only(self, sets) -> "Matcher":
        """This matcher knowing the cards of these sets and no others (set codes, any case):
        see SetView. With no sets, the matcher itself. Views are kept and made again by
        themselves when cards were added or learned since."""
        key = frozenset(code for code in (str(s).strip().lower() for s in (sets or ())) if code)
        if not key:
            return self
        with _VIEWS_LOCK:       # scanners on other threads ask too
            views = self.__dict__.setdefault("_views", {})
            view = views.get(key)
            if view is None or view._source is not self._table:
                view = SetView(self, key)
                views.pop(key, None)
                while len(views) >= VIEWS_KEPT:
                    views.pop(next(iter(views)))
                views[key] = view
            return view

    def set_lists(self) -> dict[str, list[tuple]]:
        """{SET: (collector number, name, price, foil price) of each of its cards}, in one query."""
        out: dict[str, list[tuple]] = {}
        with self._lock:
            rows = self.conn.execute(
                "SELECT upper(set_code), collector_number, name, price_usd, price_usd_foil FROM cards").fetchall()
        for code, *card in rows:
            out.setdefault(code, []).append(tuple(card))
        return out

    def set_cards(self, set_code: str) -> list[Card]:
        """Every card of one set in the database."""
        with self._lock:
            rows = self.conn.execute(f"SELECT {_COLUMNS} FROM cards WHERE upper(set_code) = ?",
                                     (set_code.upper(),)).fetchall()
        return [Card(*r) for r in rows]

    def get_card(self, card_id: str) -> Card:
        card = self.find_card(card_id)
        if card is None:
            raise KeyError(card_id)
        return card

    def find_card(self, card_id: str) -> Card | None:
        """The card with this Scryfall id, or None if the database doesn't have it."""
        with self._lock:
            row = self._card_row(card_id)
        return Card(*row) if row else None

    def remember(self, card: Card):
        """Keep a printing that isn't in the cards table (picked from Scryfall by hand)."""
        with self._lock:
            if self.conn.execute("SELECT 1 FROM cards WHERE id = ?", (card.id,)).fetchone():
                return
            self.conn.execute(f"INSERT OR REPLACE INTO extra_cards ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              (card.id, card.name, card.set_code, card.set_name, card.collector_number,
                               card.rarity, card.colors, card.price_usd, card.price_usd_foil))
            self.conn.commit()

    def _card_row(self, card_id: str):
        return (self.conn.execute(f"SELECT {_COLUMNS} FROM cards WHERE id = ?", (card_id,)).fetchone()
                or self.conn.execute(f"SELECT {_COLUMNS} FROM extra_cards WHERE id = ?", (card_id,)).fetchone())


VIEWS_KEPT = 4      # set views kept per database (each scanner can have a pile of its own)
_VIEWS_LOCK = threading.Lock()


class SetView(Matcher):
    """The card database as a pile sees it: only the cards of the sets the pile holds.

    Most cards have been printed many times, often with the same art, and across every set
    there are more than 100,000 printings to tell apart. A pile that is known to hold one
    set (a box of boosters, a precon, bulk sorted by set) needs none of that: compared with
    a few hundred cards a glaring or dim picture still has one clear answer, the printing
    is that set's, and a look takes a fraction of the time. Store machines ask for the
    sets of a pile for the same reason.

    It shares the database's connection and stock pictures, and reads like a Matcher:
    rank, lookalikes and the distances only know its sets' cards (and what was taught for
    them); looking a card up by its id or name still finds any card."""

    def __init__(self, base: Matcher, sets: frozenset):
        self.base, self.set_codes = base, frozenset(sets)
        self.conn, self._lock = base.conn, base._lock
        self._source = None
        self.reload()

    @property
    def pictures(self):
        return self.base.pictures

    def only(self, sets) -> Matcher:
        return self.base.only(sets)

    def reload(self):
        """Take the pile's cards out of the database's table as it is now."""
        base = self.base
        table = ids, hashes, names = base._table
        cards, stock = min(base.card_count, len(ids)), min(base._stock, len(ids))
        codes = sorted(self.set_codes)
        marks = ",".join("?" * len(codes))
        with self._lock:
            mine = {r[0] for r in self.conn.execute(
                f"SELECT id FROM cards WHERE lower(set_code) IN ({marks}) "
                f"UNION SELECT id FROM extra_cards WHERE lower(set_code) IN ({marks})", codes * 2)}
        keep = np.fromiter((i in mine for i in ids), dtype=bool, count=len(ids))
        kept = [ids[int(i)] for i in np.flatnonzero(keep)]
        n_cards, n_stock = int(keep[:cards].sum()), int(keep[:stock].sum())
        self.card_count, self.back_count, self.learned_count = n_cards, n_stock - n_cards, len(kept) - n_stock
        self._stock = n_stock
        self._name_numbers = base._name_numbers
        whole, art, has_art = (h[keep] for h in hashes)
        self.old_count = int((~has_art[:n_cards]).sum())
        self._rows = {card_id: i for i, card_id in reversed(list(enumerate(kept[:n_cards])))}
        self._backs = {card_id: n_cards + k for k, card_id in enumerate(kept[n_cards:n_stock])}
        self._table = kept, (whole, art, has_art), names[keep]
        self._source = table

    def add_learned(self, scan: str, card_id: str, fp: bytes):
        self.base.add_learned(scan, card_id, fp)     # the next only() makes the view again

    def face_distances(self, card_id: str, fp: bytes) -> tuple[int | None, int | None]:
        """A card of another set (one named by hand, say) is still measured."""
        front, back = super().face_distances(card_id, fp)
        if front is None and back is None:
            return self.base.face_distances(card_id, fp)
        return front, back

    def names(self) -> list[str]:
        codes = sorted(self.set_codes)
        with self._lock:
            return [r[0] for r in self.conn.execute(
                f"SELECT DISTINCT name FROM cards WHERE lower(set_code) IN ({','.join('?' * len(codes))})", codes)]

    def printings(self, name: str) -> list[Card]:
        """The pile's printings of this name; every printing when the pile has none of it."""
        every = self.base.printings(name)
        mine = [c for c in every if c.set_code.lower() in self.set_codes]
        return mine or every
