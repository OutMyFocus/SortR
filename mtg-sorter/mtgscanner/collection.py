"""Save scanned cards to a CSV file.

The columns use ManaBox's export format (Name, Quantity, Set code, Collector
number, Foil), so ManaBox, Moxfield and most spreadsheet apps read it. The Source
column says where a card came from: blank for cards the scanner saved, or the name of
an import (a ManaBox CSV, or a source brought over from Commander Vault).
"""

import csv
import io
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

from .database import Card

COLUMNS = ["Name", "Quantity", "Set code", "Set name", "Collector number", "Foil", "Rarity",
           "Scryfall ID", "Price CAD", "Price source", "Bin", "Scanned at", "Source",
           # Filled in on the Collection page (blank: near mint, English, price not known, no tags)
           "Condition", "Language", "Purchase price", "Tags",
           # "yes" for a proxy (a printed copy, not the real card): kept, but worth nothing
           "Proxy",
           # Where the copy is kept (a box, a binder, a deck box): set on the Places page when
           # a bin is emptied, or on the Collection page. Blank: not put away yet.
           "Location",
           # Set when the scanner saved a card it wasn't sure of (the Check scans page, review.py):
           # "printing" or "look", then the ids of the other cards it could be. Blank: fine.
           "Check"]
# The columns the scanner fills in itself, in order (add_card writes these, the rest blank).
SCANNED_COLUMNS = COLUMNS[:13]

# Every change to a collection file goes through this one lock. Each phone has a scanner
# (and a lock) of its own, so the scanner locks alone let a phone's scan land while the
# Collection page was rewriting the file, and that scan was lost. Take it after a scanner's
# lock, never before one. It's an RLock because the writers below call each other.
COLLECTION_LOCK = threading.RLock()


def read_text(path: Path) -> str:
    """The file's text, as the kind of CSV this app writes. Copes with a file saved by a
    spreadsheet app: a BOM at the start ("CSV UTF-8"), the old Windows encoding instead of
    UTF-8, and the other kinds of CSV that tidy() knows. Zero bytes are dropped: they're where
    a save was cut off by a power cut, and were read as cards without a name."""
    data = path.read_bytes().replace(b"\0", b"")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return tidy(text)[0]


# What a spreadsheet app may put between the columns instead of a comma.
_OTHER_SEPARATORS = (";", "\t", "|")


def tidy(text: str) -> tuple[str, bool]:
    """(the text as the kind of CSV this app writes, whether it had to be changed).

    Spreadsheet apps save other kinds. Excel on a Mac ends each line with a bare carriage
    return ("CSV (Macintosh)"), which Python's reader refuses outright. Excel set to French,
    German and most other languages puts semicolons between the columns (the comma is their
    decimal mark), and some apps save tabs. Read as they were, the first made every page
    that shows the collection fail, and the others made the collection look empty."""
    changed = False
    if "\r" in text and "\r" in text.replace("\r\n", ""):
        text, changed = text.replace("\r\n", "\n").replace("\r", "\n"), True
    first = next((line for line in text.split("\n") if line.strip()), "")
    try:
        if "Name" not in [h.strip() for h in next(csv.reader([first]), [])]:
            for sep in _OTHER_SEPARATORS:
                if "Name" in [h.strip() for h in next(csv.reader([first], delimiter=sep), [])]:
                    out = io.StringIO()
                    csv.writer(out).writerows(csv.reader(io.StringIO(text), delimiter=sep))
                    return out.getvalue(), True
    except csv.Error:
        pass
    return text, changed


def _needs_header(path: Path) -> bool:
    """Whether rows added to this file need the header line first: there's no file yet, or
    it's blank (a blank file used to take the first card saved into it as its header)."""
    try:
        with path.open("rb") as f:
            start = f.read(4096)
    except FileNotFoundError:
        return True
    if start.lstrip(b"\xef\xbb\xbf").strip():
        return False
    if path.stat().st_size <= 4096:
        path.write_bytes(b"")     # only blank lines (or a lone BOM): start it afresh
        return True
    return False


def _end_last_line(path: Path):
    """A file whose last line doesn't end with a line break gets one before rows are added.
    Without it the next card was written onto the end of the last one: both were spoiled.
    A file edited by hand, or downloaded from Google Sheets, ends that way."""
    try:
        with path.open("rb+") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                return
            f.seek(-1, os.SEEK_END)
            if f.read(1) not in (b"\n", b"\r"):
                f.write(b"\r\n")
    except FileNotFoundError:
        pass


def replace_csv(path: Path, fieldnames: list[str], rows, plain: bool = False):
    """Write the whole file to a temporary file next to it, then swap it in all at once,
    so a reader (or a crash halfway) never sees half a file. `rows` are dicts, or lists
    when plain is True."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", newline="", encoding="utf-8") as f:
            if plain:
                csv.writer(f).writerows(rows)
            else:
                w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def extra_columns(header) -> list[str]:
    """Columns someone added by hand (a Notes column, say), kept after ours."""
    return [h for h in header if h and h not in COLUMNS]


def ensure_columns(path: Path):
    """Rewrite an older CSV (from before a column was added) with today's columns, so new
    rows line up with the header. Does nothing when the header is already current.
    A copy of the file is kept as collection.csv.bak before it is rewritten."""
    with COLLECTION_LOCK:
        if not path.exists():
            return
        data = path.read_bytes()
        try:
            text, recoded = data.decode("utf-8"), False
        except UnicodeDecodeError:   # saved by Excel in the old Windows encoding
            text, recoded = data.decode("cp1252", errors="replace"), True
        bom = text.startswith("﻿")
        text, tidied = tidy(text.lstrip("﻿"))   # semicolons, tabs or a Mac's line endings
        header = next(csv.reader(io.StringIO(text)), [])
        if not header or (header[:len(COLUMNS)] == COLUMNS and not bom and not recoded and not tidied):
            return
        backup = path.with_name(path.name + ".bak")
        shutil.copyfile(path, backup)
        if "Name" not in header:
            raise ValueError(f"{path.name} has no Name column, so cards can't be saved into it. "
                             f"A copy was kept as {backup.name}. Fix the file's first line, "
                             "or restore a backup on the Maintenance page.")
        rows = list(csv.DictReader(io.StringIO(text)))
        replace_csv(path, COLUMNS + extra_columns(header), rows)


def append_rows(path: Path, rows: list[dict]):
    """Add several rows at once (an import). Each row is a dict keyed by COLUMNS."""
    with COLLECTION_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        ensure_columns(path)
        is_new = _needs_header(path)
        _end_last_line(path)
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            if is_new:
                w.writeheader()
            w.writerows(rows)


def _read_lists(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(read_text(path))))


def remove_last(path: Path) -> bool:
    """Delete the most recently added card. Returns False if the file has no cards."""
    with COLLECTION_LOCK:
        if not path.exists():
            return False
        rows = _read_lists(path)
        while len(rows) > 1 and not any(x.strip() for x in rows[-1]):
            rows.pop()   # blank lines at the end aren't cards
        if len(rows) < 2:
            return False
        replace_csv(path, [], rows[:-1], plain=True)
        return True


def remove_entry(path: Path, card_id: str, scanned_at: str) -> bool:
    """Delete one particular saved card (matched by Scryfall ID and time saved)."""
    with COLLECTION_LOCK:
        if not path.exists():
            return False
        rows = _read_lists(path)
        if not rows:
            return False
        head = rows[0]
        try:
            id_col, at_col = head.index("Scryfall ID"), head.index("Scanned at")
        except ValueError:
            return False
        for i in range(len(rows) - 1, 0, -1):
            r = rows[i]
            if len(r) > max(id_col, at_col) and r[id_col] == card_id and r[at_col] == scanned_at:
                del rows[i]
                replace_csv(path, [], rows, plain=True)
                return True
        return False


def set_finish(path: Path, card_id: str, scanned_at: str, foil: bool, price: tuple[float | None, str] | None = None) -> bool:
    """Change the Foil of one saved card (matched like remove_entry): the camera saw its
    shine only after it was saved. price: (CAD, source) as that finish, or None to keep it."""
    with COLLECTION_LOCK:
        if not path.exists() or not scanned_at:
            return False
        rows = _read_lists(path)
        if not rows:
            return False
        head = rows[0]
        try:
            id_col, at_col, foil_col = head.index("Scryfall ID"), head.index("Scanned at"), head.index("Foil")
            cad_col, source_col = head.index("Price CAD"), head.index("Price source")
        except ValueError:
            return False
        for i in range(len(rows) - 1, 0, -1):
            r = rows[i]
            if len(r) > max(id_col, at_col, foil_col, cad_col, source_col) and r[id_col] == card_id and r[at_col] == scanned_at:
                if r[foil_col] == ("foil" if foil else "normal"):
                    continue        # a second copy saved in the same second: this one is done
                r[foil_col] = "foil" if foil else "normal"
                if price is not None:
                    r[cad_col] = "" if price[0] is None else f"{price[0]:.2f}"
                    r[source_col] = price[1] if price[0] is not None else ""
                replace_csv(path, [], rows, plain=True)
                return True
        return False


def set_bin(path: Path, card_id: str, scanned_at: str, label: str) -> bool:
    """Change the Bin of one saved card (matched like remove_entry): a sort run dropped it
    into another bin than the one it was saved with (a wanted card, a full bin, bin 0)."""
    with COLLECTION_LOCK:
        if not path.exists():
            return False
        rows = _read_lists(path)
        if not rows:
            return False
        head = rows[0]
        try:
            id_col, at_col, bin_col = head.index("Scryfall ID"), head.index("Scanned at"), head.index("Bin")
        except ValueError:
            return False
        for i in range(len(rows) - 1, 0, -1):
            r = rows[i]
            if len(r) > max(id_col, at_col, bin_col) and r[id_col] == card_id and r[at_col] == scanned_at:
                if r[bin_col] != label:
                    r[bin_col] = label
                    replace_csv(path, [], rows, plain=True)
                return True
        return False


def add_card(path: Path, card: Card, foil: bool, bin_label: str, price: tuple[float | None, str],
             origin: str = "", proxy: bool = False, check: str = "") -> str:
    """price is (CAD price, source), as returned by sorting.card_price(). `origin` goes in
    the Source column: who the card came from (a name typed on a phone; blank for the
    machine). proxy: it's a proxy, not the real card (the Proxy column says yes). check: the
    scanner's doubt about it, for the Check scans page (review.doubt).
    Returns the time it was saved, which remove_entry() uses to find it again."""
    with COLLECTION_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        ensure_columns(path)
        is_new = _needs_header(path)
        _end_last_line(path)
        cad, source = price
        scanned_at = datetime.now().isoformat(timespec="seconds")
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if is_new:
                w.writerow(COLUMNS)
            w.writerow([
                card.name,
                1,
                card.set_code.upper(),
                card.set_name,
                card.collector_number,
                "foil" if foil else "normal",
                card.rarity,
                card.id,
                "" if cad is None else f"{cad:.2f}",
                source,
                bin_label,
                scanned_at,
                origin,
            ] + [{"Proxy": "yes" if proxy else "", "Check": check}.get(c, "") for c in COLUMNS[len(SCANNED_COLUMNS):]])
            f.flush()
            os.fsync(f.fileno())   # on the disk now: the sorter is often switched off at the wall
    return scanned_at
