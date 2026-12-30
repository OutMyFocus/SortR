"""Commander Vault, built into the sorter.

Commander Vault used to be a separate web page with its own collection, decks and
prices. Everything it did now lives here, on the Pi:

  * the weekly Canadian price check (ca_prices.py) and the Commander card database
    (carddb.py), run in the background once a week, or now from Settings;
  * importing: a ManaBox CSV, or everything saved in Commander Vault (its "export for the
    sorter" file: collection sources, decks, wishlist, trade binder, games and prices);
  * sources: every import is its own source in collection.csv (the Source column), so a
    bad import can be removed in one go.
"""

import csv
import difflib
import io
import json
import logging
import re
import threading
import time
import unicodedata
from datetime import datetime
from urllib.parse import quote
from pathlib import Path

from flask import Response, jsonify, redirect, request, send_from_directory

from . import (accounts, ca_prices, carddb, config, decks, exact, exchange, looks, play, price_watch, region,
               server_prices, system, trash, wishlist)
from .collection import COLLECTION_LOCK, append_rows, ensure_columns
from .library import MAX_TAGS, clean_tag, condition_code, language_code, read_rows, write_rows
from .live import API, card_from_scryfall
from .montreal import add_montreal_routes
from .sorting import card_price
from .vault_prices import VaultPrices, printing_key

WEEK = 7 * 24 * 3600
SCRYFALL_EVERY = 12 * 3600    # today's Scryfall prices for the collection are fetched this often
DAY = 24 * 3600
VALUABLE_FROM = 1.0           # CAD: printings worth this or more have their store price looked up every day
VALUABLE_MOST = 1500          # at most this many a day, the most valuable first
NEW_MOST = 1500               # cards added since the weekly check: at most this many at once get their store price
NEW_AGAIN = 6                 # days before a new card no store lists is asked about again (the weekly check does it too)
SCANNED = "Scanned with the sorter"
log = logging.getLogger(__name__)


def status_file() -> Path:
    return config.DATA_DIR / "vault_status.json"


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data):
    decks.write_json(path, data)


_status_lock = threading.Lock()   # vault_status.json: one change at a time


def reload_prices(scanner) -> None:
    """Read the saved store prices again. The scanner's price object is updated in place,
    so the scanners made from it (one per phone) price with the new check too."""
    fresh = VaultPrices.load(config.VAULT_PRICES)
    if scanner.vault is not None and fresh is not None:
        scanner.vault.take(fresh)
    else:
        scanner.vault = fresh


# --- Cards to add: turning Vault and ManaBox rows into collection.csv rows ------------------

def _key(c: dict) -> tuple:
    return (c["n"], (c.get("set") or "").upper(), str(c.get("cn") or ""))


def resolve(live, cards: list[dict], asked: set | None = None) -> dict:
    """Scryfall's card for each {n, set, cn}, 75 per request. Returns {(name, set, cn): card json};
    cards it can't find (or everything, offline) are left out. `asked` gets the key of every
    card Scryfall did answer about, found or not: a card in neither wasn't looked up at all
    (no internet, or Scryfall stopped answering part way)."""
    found: dict = {}
    asked = set() if asked is None else asked
    if not live:
        return found
    key = _key
    by_id = [c for c in cards if c.get("sid")]
    rest = [c for c in cards if not c.get("sid")]
    for start in range(0, len(by_id), 75):          # the exact printing, when the file names it
        chunk = by_id[start:start + 75]
        page = live._get(f"{API}/cards/collection", {"identifiers": [{"id": c["sid"]} for c in chunk]})
        if not page:
            return found
        got = {js["id"]: js for js in page.get("data", [])}
        for c in chunk:
            if js := got.get(c["sid"]):
                found[key(c)] = js
                asked.add(key(c))
            else:
                rest.append(c)
    exact = [c for c in rest if c.get("set") and c.get("cn")]
    by_name = [c for c in rest if not (c.get("set") and c.get("cn"))]

    for start in range(0, len(exact), 75):
        chunk = exact[start:start + 75]
        page = live._get(f"{API}/cards/collection", {"identifiers": [
            {"set": c["set"].lower(), "collector_number": str(c["cn"])} for c in chunk]})
        if not page:
            return found
        got = {(js["set"].upper(), js["collector_number"]): js for js in page.get("data", [])}
        for c in chunk:
            js = got.get((c["set"].upper(), str(c["cn"])))
            if js:
                found[key(c)] = js
                asked.add(key(c))
            else:
                by_name.append(c)
    for start in range(0, len(by_name), 75):
        chunk = by_name[start:start + 75]
        page = live._get(f"{API}/cards/collection", {"identifiers": [{"name": c["n"]} for c in chunk]})
        if not page:
            return found
        got = {}
        for js in page.get("data", []):
            got[js["name"].lower()] = js
            got.setdefault(js["name"].split(" // ")[0].lower(), js)
        for c in chunk:
            asked.add(key(c))
            if js := got.get(c["n"].lower()) or got.get(c["n"].split(" // ")[0].lower()):
                found[key(c)] = js
    return found


# --- Which card each imported row is --------------------------------------------------------
#
# The card database settles most rows by itself: the Scryfall ID in the row, or its set and
# collector number. That needs no internet, so an import of thousands of cards takes seconds
# and doesn't stop half way when Scryfall does. Scryfall is asked only about what the
# database doesn't have (a set newer than it, a name it doesn't know), and for the usual
# printing of a card given by its name alone.
#
# Every row that can't come in the way it's written is noted (Notes), for the list the
# Collection page shows BEFORE anything is added: the line, what it says, why, and what
# happens to it.

ASK_MOST = 150        # rows a preview asks Scryfall about (two requests); more wait for the import itself
SUGGEST_MOST = 15     # unknown names that get "Closest name: ..." (finding one takes a moment each)
PROBLEMS_SHOWN = 400  # rows the preview lists; the counts are always of every row
KEEP_INDEX = 600      # seconds the card index is kept after a preview, for the import that usually follows
NO_PRICE = {"n/a", "na", "-", "--", "—", "none", "null", "?", "tbd"}   # how a spreadsheet says "no price"

# The kinds of trouble and what the preview calls each, in the order it shows them.
KINDS = {
    "empty": "No card name",
    "none": "A quantity of 0",
    "unknown": "Not a card",
    "unchecked": "Not in the card database",
    "mixed": "The name and the number are two different cards",
    "id": "The Scryfall ID is another card",
    "printing": "Another printing is used",
    "renamed": "Called something else in the file",
    "quantity": "A quantity that isn't a number",
    "price": "A price that isn't a number",
    "currency": "A price paid in other money",
}


class Notes(list):
    """What an import can't take as it's written, one entry a row: {line, text (what the
    row says), kind (a key of KINDS), why, left_out (never added, whatever is chosen)}.
    Rows of the kind "unknown" are left out too when the import is told to skip them."""

    def __init__(self):
        super().__init__()
        self.head: list[str] | None = None   # a table's column names as written (None: a list of cards)
        self.sep = ","                        # what's between its columns
        self.said = False                     # its first line was "sep=;" (kept in the file of rows to mend)
        self.raw: dict[int, object] = {}      # line -> the row's cells (a table) or its text (a list)

    def add(self, line, text, kind: str, why: str, left_out: bool = False):
        self.append({"line": int(line or 0), "text": " ".join(str(text).split())[:90], "kind": kind,
                     "why": why, "left_out": bool(left_out)})


def _fold(text) -> str:
    """A name as two files' spellings of it are compared: lowercase, no accents, no
    punctuation ("Lim-Dûl's Vault" and "Lim-Dul's Vault", "Fire // Ice" and "Fire / Ice")."""
    plain = str(text or "").replace("Æ", "Ae").replace("æ", "ae")
    plain = unicodedata.normalize("NFKD", plain).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def card_index(matcher) -> dict:
    """What the card database knows, laid out for checking thousands of rows fast: every
    card name (each face of a two-faced card too), every set by its code and by its name,
    the card at every set and number, and every printing of every name. Kept on the matcher
    until cards are added (forget_index() lets go of it after an import)."""
    with matcher._lock:
        stamp = tuple(matcher.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("cards", "extra_cards"))
        kept = matcher.__dict__.get("_import_index")
        if kept is not None and kept["stamp"] == stamp:
            return kept
        rows = matcher.conn.execute(
            "SELECT id, name, upper(set_code), set_name, collector_number, price_usd FROM cards UNION ALL "
            "SELECT id, name, upper(set_code), set_name, collector_number, price_usd FROM extra_cards").fetchall()
    ix: dict = {"stamp": stamp, "at": {}, "names": {}, "of": {}, "sets": {}, "set_names": {}, "lengths": {}}
    for card_id, name, code, set_name, number, usd in rows:
        printings = ix["of"].setdefault(name, [])
        name = printings[0][4] if printings else name       # one text for a name, however many printings
        printings.append((card_id, code, str(number or ""), usd, name))
        ix["at"].setdefault((code, str(number or "").lower()), (card_id, name))
        if set_name or code not in ix["sets"]:
            ix["sets"][code] = set_name or ""
    for name in ix["of"]:                                    # whole names first: a face never hides one
        ix["names"].setdefault(_fold(name) or name.lower(), name)
    for name in ix["of"]:
        if " // " in name:
            for face in name.split(" // "):
                ix["names"].setdefault(_fold(face) or face.lower(), name)
    for code, set_name in ix["sets"].items():
        if set_name:
            ix["set_names"].setdefault(_fold(set_name), code)
    for k in ix["names"]:
        ix["lengths"].setdefault(len(k), []).append(k)
    matcher.__dict__["_import_index"] = ix
    return ix


def forget_index(matcher) -> None:
    matcher.__dict__.pop("_import_index", None)
    if timer := matcher.__dict__.pop("_import_index_timer", None):
        timer.cancel()


def forget_index_later(matcher, seconds: float | None = None) -> None:
    """Let go of the index a while after a preview: it is tens of megabytes on every card,
    and only the import that usually follows a preview needs it again."""
    if timer := matcher.__dict__.pop("_import_index_timer", None):
        timer.cancel()
    timer = threading.Timer(KEEP_INDEX if seconds is None else seconds, forget_index, args=(matcher,))
    timer.daemon = True
    matcher.__dict__["_import_index_timer"] = timer
    timer.start()


def closest_name(ix: dict, name: str) -> str:
    """The card name a misspelt one most likely means ("" when none is close)."""
    k = _fold(name)
    if len(k) < 4:
        return ""
    pool = [c for n in range(len(k) - 2, len(k) + 3) for c in ix["lengths"].get(n, ())]
    close = difflib.get_close_matches(k, pool, n=1, cutoff=0.8)
    return ix["names"][close[0]] if close else ""


def _usual(printings: list[tuple]) -> tuple:
    """Of a card's printings, the one to take when the file doesn't say which: a regular
    one (a plain collector number) with a price, the cheapest, so a card given by its name
    alone is never counted as its most expensive printing."""
    return min(printings, key=lambda p: (not p[2].isdigit(), p[3] is None, p[3] or 0, p[1], p[2]))


def settle(scanner, cards: list[dict], notes: Notes | None = None, ask: str = "import") -> tuple[list, set]:
    """(the database Card each imported card is, or None for one nobody knows; the places
    in `cards` of those Scryfall was asked about and doesn't know either).

    ask: "import" (Scryfall is asked about every row the database can't settle, and for
    the usual printing of cards given by name alone), "check" (only about the rows in
    doubt), "preview" (the same, when there are at most ASK_MOST of them: a preview has to
    come back at once) or "none".
    A card's set and number in `cards` are put right where the database knows better (a
    set written as its name becomes its code)."""
    matcher, live = scanner.matcher, getattr(scanner, "live", None)
    ix = card_index(matcher)
    out: list = [None] * len(cards)
    doubt: list[tuple[int, str, str]] = []    # (place, "name" | "printing" | "any", the printing asked for)

    def say(c, kind, why, left_out=False):
        if notes is not None:
            notes.add(c.get("ln", 0), c.get("was") or c["n"], kind, why, left_out)

    for i, c in enumerate(cards):
        name = str(c["n"])
        raw = str(c.get("set") or c.get("sn") or "").strip()
        code = raw.upper() if raw.upper() in ix["sets"] else ix["set_names"].get(_fold(raw), "") if raw else ""
        if code:
            c["set"] = code                      # (Deckbox writes the set's name)
        number = str(c.get("cn") or "").strip()
        want = " ".join(x for x in (code or raw, f"#{number}" if number else "") if x)
        canon = ix["names"].get(_fold(name) or name.lower())
        if c.get("sid") and (card := matcher.find_card(c["sid"])):
            if canon and canon != card.name:
                say(c, "id", f"The Scryfall ID on this row is {card.name}, so it comes in as {card.name}")
            out[i] = card
            continue
        there = None
        if code and number:
            there = ix["at"].get((code, number.lower())) or ix["at"].get((code, number.lower().lstrip("0")))
        if there:
            card_id, its_name = there
            if canon is None or canon == its_name:
                if canon is None and c.get("lang", "EN") == "EN":
                    say(c, "renamed", f"{want} is {its_name}, so it comes in as {its_name}")
                out[i] = matcher.find_card(card_id)
                continue
            # The name is one card and the number another. The name is what a person reads
            # and checks; a number slips a column or a digit without anyone seeing.
            mine = [p for p in ix["of"][canon] if p[1] == code]
            if mine:
                pick = _usual(mine)
                say(c, "mixed", f"{want} is {its_name}. This comes in as {canon}, {code} #{pick[2]}")
                out[i] = matcher.find_card(pick[0])
                continue
            say(c, "mixed", f"{want} is {its_name}, and {canon} isn't in {code}. Another printing of {canon} is used")
            c["set"], c["cn"], raw, code, number = "", "", "", "", ""
        if canon is None and raw and not number and (whole := ix["names"].get(_fold(f"{name} {raw}"))):
            # A pasted "Hazmat Suit (Used)": the end of the name was taken for a set
            c["was"], c["n"], c["set"], canon, raw, code = name, whole, "", whole, "", ""
        if canon is None:
            doubt.append((i, "name", want))
        elif code and not number and (mine := [p for p in ix["of"][canon] if p[1] == code]):
            out[i] = matcher.find_card(_usual(mine)[0])       # the set is known and the card is in it
        elif raw:
            doubt.append((i, "printing", want))
        else:
            doubt.append((i, "any", ""))

    found, asked = {}, set()
    in_doubt = [cards[i] for i, what, _ in doubt if what != "any"]
    if live and ask == "import":
        found = resolve(live, [cards[i] for i, _, _ in doubt], asked)
    elif live and (ask == "check" or (ask == "preview" and len(in_doubt) <= ASK_MOST)):
        found = resolve(live, in_doubt, asked)
    later = ask == "preview" and bool(live) and len(in_doubt) > ASK_MOST   # the import itself will ask
    unknown, suggested = set(), 0
    for i, what, want in doubt:
        c = cards[i]
        name = str(c["n"])
        canon = ix["names"].get(_fold(name) or name.lower())
        if js := found.get(_key(c)):
            card = card_from_scryfall(js)
            same = _fold(name) in {_fold(card.name), *(_fold(face) for face in card.name.split(" // "))}
            if canon is not None and not same and ix["names"].get(_fold(card.name)) != canon:
                # Scryfall's card at that set and number is another card than the one named:
                # the name is trusted here too, never the number without saying so.
                code = (c.get("set") or "").upper()
                pick = _usual([p for p in ix["of"][canon] if p[1] == code] or ix["of"][canon])
                out[i] = matcher.find_card(pick[0])
                say(c, "mixed", f"{want} is {card.name}. This comes in as {canon}, {pick[1]} #{pick[2]}")
                continue
            out[i] = card
            matcher.remember(card)
            live._remember(js)
            if canon is None and not same and _is_printing(card, c) and c.get("lang", "EN") == "EN":
                say(c, "renamed", f"{want} is {card.name}, so it comes in as {card.name}")
            elif want and not _is_printing(card, c):
                say(c, "printing", f"Scryfall has no {name} at {want}. It comes in as {card.name}, "
                                   f"{card.set_code.upper()} #{card.collector_number}")
            continue
        answered = _key(c) in asked
        if canon is not None:                    # the database has the card, in other printings
            pick = _usual(ix["of"][canon])
            out[i] = matcher.find_card(pick[0])
            if what == "printing":
                tail = (", and Scryfall doesn't know it either" if answered else
                        ". Scryfall is asked when you import" if later else
                        ", and Scryfall didn't answer" if live and ask != "none" else "")
                say(c, "printing", f"{want} isn't a printing of {canon} in the card database{tail}. "
                                   f"{'Otherwise it' if later else 'It'} comes in as {pick[1]} #{pick[2]}")
            continue
        near = ""
        if suggested < SUGGEST_MOST:
            suggested += 1
            near = closest_name(ix, name)
        hint = f". Closest name: {near}" if near else ""
        if answered:
            unknown.add(i)
            say(c, "unknown", f"No card is called this{hint}")
        else:
            say(c, "unchecked", "It isn't in the card database" + (
                ". Scryfall is asked when you import" if later else
                ", and Scryfall didn't answer" if live and ask != "none" else "") + hint)
    return out, unknown


def _is_printing(card, c: dict) -> bool:
    """Is this card the printing the row asked for (its set, and its number when it gave one)?"""
    if (c.get("set") or "").upper() != card.set_code.upper():
        return False
    number = str(c.get("cn") or "").strip().lower()
    return not number or number in (card.collector_number.lower(), card.collector_number.lower().lstrip("0")) \
        or number.lstrip("0") == card.collector_number.lower()


def to_rows(scanner, cards: list[dict], source: str, added: str, found: list | None = None) -> list[dict]:
    """collection.csv rows for imported cards ({n, q, set, cn, f, pr}), each filled in from
    the card it is (its picture, rarity and colors come with that). `found`: settle()'s
    cards for them, when the caller has asked already. A card marked `sure` keeps its own
    Scryfall ID when nobody could be asked about it (the decks sold in a box)."""
    live = getattr(scanner, "live", None)
    if found is None:
        found = settle(scanner, cards)[0]
    when = (added or datetime.now().isoformat(timespec="seconds"))[:19].replace("Z", "")
    if "T" not in when:
        when += "T12:00:00"
    rows = []
    for c, card in zip(cards, found):
        foil = bool(c.get("f"))
        row = {"Name": c["n"], "Quantity": max(1, int(c.get("q") or 1)), "Set code": (c.get("set") or "").upper(),
               "Set name": "", "Collector number": str(c.get("cn") or ""), "Foil": "foil" if foil else "normal",
               "Rarity": "", "Scryfall ID": c["sid"] if c.get("sure") else "", "Price CAD": "", "Price source": "", "Bin": "",
               "Scanned at": when, "Source": source}
        if card is not None:
            row.update({"Name": card.name, "Set code": card.set_code.upper(), "Set name": card.set_name,
                        "Collector number": card.collector_number, "Rarity": card.rarity, "Scryfall ID": card.id})
            price, how = card_price(card, foil, scanner.vault, live)
        else:
            price, how = None, ""
        if c.get("pr") is not None:
            price, how = float(c["pr"]), "Price when it was imported"
            row["Purchase price"] = f"{float(c['pr']):.2f}"   # ManaBox's purchase price: what you paid
        if c.get("cond") and c["cond"] != "NM":
            row["Condition"] = c["cond"]
        if c.get("lang") and c["lang"] != "EN":
            row["Language"] = c["lang"]
        if c.get("px"):
            row["Proxy"] = "yes"
        if c.get("tags"):
            row["Tags"] = ", ".join(c["tags"])
        if price is not None:
            row["Price CAD"], row["Price source"] = f"{price:.2f}", how
        rows.append(row)
    return rows


# What each app's own export looks like: columns only that app writes (lowercase).
APPS = [
    ("Dragon Shield", {"folder name", "trade quantity", "price bought"}),
    ("Deckbox", {"tradelist count", "artist proof"}),
    ("Deckbox", {"tradelist count", "card number"}),
    ("Moxfield", {"tradelist count", "edition"}),
    ("TCGplayer", {"simple name", "product id"}),
    ("TCGplayer", {"tcgplayer id"}),
    ("Archidekt", {"edition code", "finish"}),
    ("Archidekt", {"multiverse id", "edition name"}),
    ("Delver Lens", {"quantityx"}),
    ("Delver Lens", {"collector's number"}),
    ("Helvault", {"oracle_id", "scryfall_id", "extras"}),
    ("ManaBox", {"manabox id"}),
    ("ManaBox", {"binder name", "binder type"}),
    ("SortR", {"scanned at", "set code"}),
    ("SortR", {"price when scanned", "bin now"}),                 # its own spreadsheet with prices
    ("ManaBox", {"purchase price currency"}),                     # a ManaBox file made by SortR, or by hand
]
LIST_LINE = re.compile(r"^(?:(\d+)\s*x?\s+)?(.+?)(?:\s+[(\[]([A-Za-z0-9]{2,6})[)\]](?:\s+([A-Za-z0-9★†-]+))?)?"
                       r"(\s+\*[FE]\*)?\s*$")
LIST_HEADS = {"deck", "commander", "sideboard", "maybeboard", "companion", "mainboard", "main", "tokens", "about"}


MAX_IMPORT = 60000     # rows in one imported file


def which_app(head: list[str]) -> str:
    """The app a CSV came from, by the columns only it writes ("" when it could be any)."""
    have = set(head)
    return next((name for name, cols in APPS if cols <= have), "")


def list_cards(text: str, notes: Notes | None = None) -> list[dict]:
    """Cards from a plain list, one per line: "4 Lightning Bolt", "1x Sol Ring (C21) 263",
    "2 Counterspell [MH2] *F*". Section titles and comments are skipped."""
    cards = []
    about = False    # under Arena's "About" title: its "Name ..." line is the deck's name, not a card
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if about and line.lower().startswith("name "):
            continue
        about = line.rstrip(":").lower() == "about"
        if not line or line.startswith(("#", "//")) or line.rstrip(":").lower() in LIST_HEADS:
            continue
        m = LIST_LINE.match(line)
        if notes is not None:
            notes.raw[number] = line
        if not m or not m.group(2).strip():
            if notes is not None:
                notes.add(number, line, "empty", "This line has no card name", True)
            continue
        count = int(m.group(1) or 1)
        if count < 1:
            if notes is not None:
                notes.add(number, line, "none", "The quantity is 0, so there is no card to add", True)
            continue
        if count > 9999 and notes is not None:
            notes.add(number, line, "quantity", "The quantity is over 9,999, so it counts as 9,999")
        cards.append({"n": m.group(2).strip(), "q": min(count, 9999), "set": m.group(3) or "", "cn": m.group(4) or "",
                      "f": 1 if m.group(5) else 0, "ln": number})
    if not cards:
        raise ValueError("No cards found: use one card per line, like 4 Lightning Bolt")
    return cards


SEPARATORS = (",", ";", "\t", "|")       # between the columns: a comma, or what a spreadsheet wrote instead
NAME_COLUMNS = {"name", "card name", "card"}


def _plain(text: str) -> str:
    """A file's text with the marks some programs add taken off: the byte-order mark, and
    old line ends (a bare CR reads as one endless line otherwise)."""
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _cells(line: str, sep: str) -> list[str]:
    try:
        return next(csv.reader([line], delimiter=sep), [])
    except csv.Error:
        return []


def _number(text: str) -> float:
    """A price or a count the way any program writes it: 1.25, 1,25, $1.25, 1 234,50 or
    1,234.50. ValueError when it isn't a number."""
    s = re.sub(r"[^\d,.-]", "", text)
    if "," in s and "." in s:      # both: the last one is the decimal mark
        last = max(s.rfind(","), s.rfind("."))
        s = re.sub(r"[,.]", "", s[:last]) + "." + s[last + 1:]
    elif "," in s:                 # 1,25 is one and a quarter; 1,234 is over a thousand
        s = s.replace(",", ".") if re.fullmatch(r"-?\d*,\d{1,2}", s) else s.replace(",", "")
    n = float(s)
    if n != n or n in (float("inf"), float("-inf")):
        raise ValueError("not a number")
    return n


def read_import(text: str, notes: Notes | None = None) -> tuple[list[dict], str]:
    """(cards, where the file came from) for anything the import box is given: a CSV from
    ManaBox, Moxfield, Archidekt, Deckbox, TCGplayer, Dragon Shield, Delver Lens or
    Helvault, or a plain list of cards. The columns may be split by commas, semicolons
    (a spreadsheet in Europe), tabs or bars. `notes` gets every row that can't be taken as
    it's written; each card carries the line it's on ("ln")."""
    text = _plain(text)
    if text.startswith("PK\x03\x04"):
        raise ValueError("That is a spreadsheet workbook, not a CSV. Save it as CSV (File > Save as) and import that")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    said = re.fullmatch(r'\s*"?sep=(.)"?\s*', first, re.I)       # Dragon Shield's first line names the separator
    skipped = 0
    if said:
        skipped = text[:text.index(first)].count("\n")           # so the lines keep the numbers they have in the file
        text = text.split(first, 1)[1]
        first = next((ln for ln in text.splitlines() if ln.strip()), "")
    for sep in dict.fromkeys(([said.group(1)] if said else []) + list(SEPARATORS)):
        head = [h.strip().lower() for h in _cells(first, sep)]
        if NAME_COLUMNS & set(head):
            if notes is not None:
                notes.sep, notes.said = sep, bool(said)
            return manabox_cards(text, sep, notes, skipped), which_app(head) or "a CSV file"
    if re.search(r",\S", first) or "\t" in first or ";" in first:   # a table, not a list of names
        raise ValueError("This file has no Name column, so the cards can't be read")
    return list_cards(text, notes), "a list of cards"


def manabox_cards(text: str, sep: str = ",", notes: Notes | None = None, skipped: int = 0) -> list[dict]:
    """The cards in a ManaBox CSV export (or any CSV with a Name column: the column names
    of Moxfield, Archidekt, Deckbox, TCGplayer, Dragon Shield, Delver Lens and Helvault
    are all known here). `skipped`: lines of the file that came before this text."""
    try:
        reader = csv.reader(io.StringIO(_plain(text)), delimiter=sep)
        rows, last = [], 0
        for r in reader:
            if any(x.strip() for x in r):
                rows.append((last + 1 + skipped, r))      # the line the row starts on
            last = reader.line_num
    except csv.Error as e:
        raise ValueError(f"This file can't be read as a table ({e}). Export it again as a CSV") from None
    if len(rows) < 2:
        raise ValueError("The file has no card rows")
    head = [h.strip().lower() for h in rows[0][1]]
    money = region.current()["currency"]     # the account's own (CAD in Canada)

    def col(*names):
        return next((head.index(n) for n in names if n in head), -1)

    def note(line, text, kind, why, left_out=False):
        if notes is not None:
            notes.add(line, text, kind, why, left_out)

    i_name, i_qty = col("name", "card name", "card"), col("quantity", "count", "qty", "quantityx", "amount")
    i_set = col("set code", "edition code", "set_code", "edition", "set")
    i_cn = col("collector number", "card number", "collector's number", "collector_number", "number")
    i_foil = col("foil", "finish", "printing", "extras")
    # (what was paid: SortR's own spreadsheet calls it "Paid each"; its "Price CAD" there is today's price)
    i_price, i_cur, i_proxy = col("purchase price", "paid each", "price cad"), col("purchase price currency"), col("proxy")
    i_cond, i_lang, i_tags = col("condition"), col("language"), col("tags")
    i_sid = col("scryfall id", "scryfall_id")
    if i_name < 0:
        raise ValueError("This doesn't look like a ManaBox export: it has no Name column")
    if notes is not None:
        notes.head = [h.strip() for h in rows[0][1]]
    # ManaBox grades like Cardmarket: its "played" is the grade below "good" (heavily played),
    # where the other apps' "Played" is moderately played.
    manabox = bool({"manabox id", "purchase price currency", "binder type"} & set(head))
    cards = []
    for line, r in rows[1:]:
        cell = lambda i: r[i].strip() if 0 <= i < len(r) else ""   # noqa: E731
        name = cell(i_name)
        if notes is not None:
            notes.raw[line] = r
        if not name:
            note(line, sep.join(x.strip() for x in r if x.strip()), "empty", "This row has no card name", True)
            continue
        if "\n" in name:   # no card's name runs over two lines: a quote opened and never closed
            raise ValueError(f'A quote mark (") near "{name.splitlines()[0][:40]}" never closes, so the rows '
                             "after it can't be read. Fix that row and import the file again")
        q, wrote = 1, cell(i_qty)
        if wrote:
            try:
                count = _number(wrote)
            except (ValueError, OverflowError):
                note(line, name, "quantity", f'The quantity "{wrote[:20]}" isn\'t a number, so it counts as 1')
            else:
                if count < 1:
                    note(line, name, "none", f"The quantity is {wrote[:20]}, so there is no card to add", True)
                    continue
                if count > 9999:
                    note(line, name, "quantity", f"The quantity {wrote[:20]} is over 9,999, so it counts as 9,999")
                q = min(int(count), 9999)
        price, wrote = None, cell(i_price)
        if wrote and wrote.lower() not in NO_PRICE:
            if i_cur >= 0 and cell(i_cur).upper() not in ("", money):
                note(line, name, "currency", f"The price paid is in {cell(i_cur)[:8]}, not {money}, so it isn't kept")
            else:
                try:
                    price = _number(wrote)
                except ValueError:
                    note(line, name, "price", f'The price "{wrote[:20]}" isn\'t a number, so it is left blank')
                else:
                    if price < 0:
                        note(line, name, "price", f"The price {wrote[:20]} is below zero, so it is left blank")
                        price = None
        code = cell(i_set)
        card = {"n": name, "q": q, "set": code if re.fullmatch(r"[A-Za-z0-9]{2,6}", code) else "", "cn": cell(i_cn),
                "f": 1 if cell(i_foil).lower() not in ("", "normal", "nonfoil", "non-foil", "no", "false", "0") else 0,
                "ln": line}
        if code and not card["set"]:
            card["sn"] = code     # a set's name (Deckbox writes those): settle() turns it into the code
        if re.fullmatch(r"[0-9a-fA-F-]{36}", cell(i_sid)):
            card["sid"] = cell(i_sid).lower()
        if price is not None:
            card["pr"] = price
        if cell(i_cond):
            card["cond"] = "HP" if manabox and cell(i_cond).lower() == "played" else condition_code(cell(i_cond))
        if cell(i_lang):
            card["lang"] = language_code(cell(i_lang))
        if cell(i_proxy).lower() in ("true", "yes", "1"):
            card["px"] = 1   # kept, marked as a proxy (worth nothing)
        if tags := [t for t in dict.fromkeys(clean_tag(x) for x in cell(i_tags).split(",")) if t][:MAX_TAGS]:
            card["tags"] = tags
        cards.append(card)
    if not cards:
        raise ValueError("The file has no card rows")
    return cards


# --- What the preview of an import says ---------------------------------------------------------

def preview(cards: list[dict], app_name: str, notes: Notes, unknown: set) -> dict:
    """What the Collection page shows before anything is added: how many cards, from which
    app, and every row that can't come in the way it's written."""
    order = list(KINDS)
    listed = sorted(notes, key=lambda n: (order.index(n["kind"]), n["line"]))
    counts: dict[str, int] = {}
    for n in listed:
        counts[n["kind"]] = counts.get(n["kind"], 0) + 1
    shown, room = [], PROBLEMS_SHOWN
    for kind in order:                    # every kind gets its share of the room, the worst first
        rows = [n for n in listed if n["kind"] == kind][:max(20, room)]
        shown += rows
        room = max(0, room - len(rows))
    return {
        "cards": sum(c["q"] for c in cards), "rows": len(cards), "app": app_name,
        "repeats": [f"{c['q']}x {c['n']}" for c in cards
                    if c["q"] >= 5 and c["n"].lower() not in ca_prices.BASICS][:12],
        "problems": shown,
        "problem_rows": len({n["line"] for n in notes}),
        "kinds": [{"kind": k, "label": KINDS[k], "rows": counts[k]} for k in order if k in counts],
        "left_out": sum(1 for n in notes if n["left_out"]),         # never added: no name, a quantity of 0
        "unknown": len(unknown),                                    # not cards: left out too, unless asked for
        "unknown_cards": sum(cards[i]["q"] for i in unknown),
    }


def rows_to_mend(notes: Notes) -> tuple[str, str]:
    """(text, file name): the rows an import leaves out, as a file to put right and import
    again. A table keeps its columns and gets a Problem column at the end; a list gets
    each line with the reason on a # line above it (the import skips those)."""
    why: dict[int, str] = {}
    for n in notes:
        if n["left_out"] or n["kind"] == "unknown":
            why.setdefault(n["line"], n["why"])
    if not why:
        return "", ""
    if notes.head is None:
        return "".join(f"# Line {line}: {why[line]}\n{notes.raw.get(line, '')}\n" for line in sorted(why)), "lines-to-fix.txt"
    out = io.StringIO()
    if notes.said:
        out.write(f"sep={notes.sep}\n")
    w = csv.writer(out, delimiter=notes.sep, lineterminator="\n")
    w.writerow(notes.head + ["Problem"])
    for line in sorted(why):
        cells = list(notes.raw.get(line) or [])
        w.writerow(cells[:len(notes.head)] + [""] * (len(notes.head) - len(cells)) + [f"Line {line}: {why[line]}"])
    return out.getvalue(), "rows-to-fix.csv"


def _price_soon(scanner, card_ids: list[str]) -> None:
    """Fetch today's Scryfall prices of cards an import just added, in the background: the
    import itself read them from the card database, whose prices are as old as its last
    update. (The twice-a-day refresh would get to them within hours anyway.)"""
    live = getattr(scanner, "live", None)
    todo = [i for i in dict.fromkeys(card_ids) if len(i) == 36]
    if not live or not todo:
        return

    def work():
        try:
            live.fetch_many(todo)
        except Exception:     # Scryfall stopped answering part way: the next refresh carries on
            pass
    threading.Thread(target=work, name="import-prices", daemon=True).start()


# --- Sources ---------------------------------------------------------------------------------

def sources(rows: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for r in rows:
        name = (r.get("Source") or "").strip() or SCANNED
        s = out.setdefault(name, {"name": name, "cards": 0, "added": r.get("Scanned at", ""), "scanned": name == SCANNED})
        try:
            s["cards"] += max(1, int(float(r.get("Quantity") or 1)))
        except (ValueError, OverflowError):
            s["cards"] += 1
        s["added"] = min(s["added"] or r.get("Scanned at", ""), r.get("Scanned at", "") or s["added"])
    return sorted(out.values(), key=lambda s: (s["scanned"], s["added"]))


def unique_source(rows: list[dict], name: str) -> str:
    taken = {(r.get("Source") or "").strip() for r in rows}
    name = (str(name or "").strip() or "ManaBox import")[:80]
    if name not in taken and name != SCANNED:
        return name
    n = 2
    while f"{name} ({n})" in taken:
        n += 1
    return f"{name} ({n})"


def add_source(scanner, cards: list[dict], name: str, notes: Notes | None = None, skip_unknown: bool = False) -> dict:
    """Put cards ({n, q, set, cn, f, sid...}) in the collection as a source of their own."""
    notes = Notes() if notes is None else notes
    found, unknown = settle(scanner, cards, notes, "import")
    left_out = sum(1 for n in notes if n["left_out"])
    if skip_unknown and unknown:
        left_out += len(unknown)
        keep = [i for i in range(len(cards)) if i not in unknown]
        cards, found = [cards[i] for i in keep], [found[i] for i in keep]
        if not cards:
            raise ValueError("None of these rows is a card SortR or Scryfall knows, so nothing was imported")
    with scanner.lock:
        rows = read_rows(accounts.collection_csv())
    name = unique_source(rows, name)
    new = to_rows(scanner, cards, name, "", found)
    with scanner.lock, COLLECTION_LOCK:
        append_rows(accounts.collection_csv(), new)
        rows = read_rows(accounts.collection_csv())
    forget_index(scanner.matcher)       # (tens of megabytes on every card: only an import needs it)
    _price_soon(scanner, [r["Scryfall ID"] for r in new if r["Scryfall ID"]])
    return {"source": name, "cards": sum(c["q"] for c in cards), "sources": sources(rows),
            "left_out": left_out,                                    # rows that weren't added
            "by_name": sum(1 for card in found if card is None),     # added without a known card
            "other_printing": sum(1 for n in notes if n["kind"] in ("printing", "mixed"))}


# --- Importing everything from Commander Vault ------------------------------------------------

def deck_text(d: dict) -> str:
    """A Vault deck ({commander, list: [[name, qty]]}) as a decklist the Decks page reads."""
    lines = []
    if d.get("commander"):
        lines += ["Commander", f"1 {d['commander']}", "", "Deck"]
    lines += [f"{int(q)} {n}" for n, q in d.get("list", []) if n]
    return "\n".join(lines)


def import_vault(scanner, data: dict) -> dict:
    """Bring in an export from Commander Vault. Anything already imported is skipped, so
    importing the same file twice does nothing the second time."""
    if not isinstance(data, dict) or not (data.get("commander_vault") or data.get("collection") or data.get("decks")):
        raise ValueError("This isn't a Commander Vault export")
    did = {"sources": 0, "cards": 0, "decks": 0, "wishlist": 0, "trade": 0, "games": 0, "prices": 0, "guides": 0}

    # The store prices are shared by every account and the sorter, so only an admin's
    # import brings them in (always true when accounts are off).
    prices = data.get("prices") or {}
    if isinstance(prices, dict) and isinstance(prices.get("prices"), dict) and prices["prices"]:
        if not accounts.can("admin"):
            did["prices_note"] = "Store prices are shared, so only an admin's import brings them in"
        else:
            have = ca_prices.load()
            if have.get("date") != prices.get("date") and (not have.get("prices") or not have.get("checked")
                                                           or _age(have["checked"]) > WEEK):
                checked = str(prices.get("checked") or "")
                if checked and _age(checked) < 0:   # a date in the future: say it was checked now
                    checked = time.strftime("%Y-%m-%dT%H:%M:%S")
                # (Without "rules": the Vault's prices for exact printings were matched by
                # its own, older rules, so they aren't used: the next check looks them up.)
                ca_prices.save({**{k: v for k, v in prices.items() if k != "rules"},
                                "checked": checked, "imported": True})
                reload_prices(scanner)
                did["prices"] = len(prices["prices"])

    with scanner.lock:
        rows = read_rows(accounts.collection_csv())
    taken = {(r.get("Source") or "").strip() for r in rows}
    new_rows = []
    for batch in data.get("collection") or []:
        name = str(batch.get("name") or "Commander Vault").strip()[:80]
        cards = [c for c in batch.get("cards") or [] if isinstance(c, dict) and c.get("n")]
        if not cards or name in taken:
            continue
        taken.add(name)
        new_rows += to_rows(scanner, cards, name, str(batch.get("added") or ""))
        did["sources"] += 1
        did["cards"] += sum(max(1, int(c.get("q") or 1)) for c in cards)
    forget_index(scanner.matcher)
    if new_rows:
        with scanner.lock:
            append_rows(accounts.collection_csv(), new_rows)

    saved = {d["id"] for d in decks.load_decks()}
    guides = data.get("guides") or {}
    guide_dir = accounts.user_file("guides")
    for name, html in guides.items():
        if re.fullmatch(r"[a-z0-9_-]{1,40}\.html", name) and isinstance(html, str):
            guide_dir.mkdir(parents=True, exist_ok=True)
            (guide_dir / name).write_text(html.replace('href="index.html"', 'href="/decks"'), encoding="utf-8")
            did["guides"] += 1
    for d in data.get("decks") or []:
        deck_id = "cv-" + re.sub(r"[^a-z0-9-]", "", str(d.get("id", "")).lower())[:20]
        if deck_id == "cv-" or deck_id in saved:
            continue
        guide = str(d.get("guide") or "")
        decks.save_deck(d.get("name"), deck_text(d), deck_id, create=True,
                        extra={"proxied": bool(d.get("proxied")), "accent": str(d.get("accent") or ""),
                               "guide": f"/guides/{guide}" if guide in guides else ""})
        did["decks"] += 1

    trades = data.get("trades") or {}
    for w in trades.get("wants") or []:
        try:
            wishlist.add(w.get("n"), w.get("max"))
            did["wishlist"] += 1
        except ValueError:
            pass
    did["trade"] = play.add_to_binder([{"name": c.get("n"), "set": c.get("set", ""), "number": c.get("cn", ""),
                                        "foil": bool(c.get("f")), "qty": c.get("q", 1)}
                                       for c in trades.get("cards") or [] if c.get("n")])
    did["games"] = play.import_games(data.get("games") or [])
    return did


# --- The weekly jobs ---------------------------------------------------------------------------

class Weekly:
    """Runs the price check and the card database update in the background: once a week
    on its own, or now when asked. Between the weekly checks the price watcher
    (price_watch.py) keeps every owned printing's store price right, around the clock;
    where it isn't running, the most valuable printings get their store price looked up
    again every day. One job at a time."""

    def __init__(self, scanner, offline: bool = False):
        self.scanner, self.offline = scanner, offline
        self.watch = price_watch.Watch(scanner, self, offline=offline)   # (app.py starts it)
        self.printing_check = False   # a price check that asks about every printing is running
        self.scryfall_at = 0.0   # when the collection's Scryfall prices were last fetched
        self.lock = threading.Lock()
        self.job = None          # "prices" or "carddb" while one runs
        self.message = ""
        self.progress = None     # [done, total]
        self.error = ""

    def status(self) -> dict:
        st = _read(status_file(), {})
        prices = ca_prices.load()
        return {
            "job": self.job, "message": self.message, "progress": self.progress, "error": self.error,
            "offline": self.offline,
            "prices": {"date": prices.get("date", ""), "checked": prices.get("checked") or st.get("prices_checked", ""),
                       "cards": len(prices.get("prices") or {}), "printings": len(ca_prices.printings_of(prices)),
                       "imported": bool(prices.get("imported"))},
            "carddb": carddb.info(),
            "last": st,
            "auto": self.auto(st, prices),
            "watch": self.watch.status(),
        }

    def auto(self, st: dict | None = None, prices: dict | None = None) -> list[dict]:
        """Everything the app keeps up to date by itself, for the Settings page: what, how
        often, and when it last did. `state` is "ok", "late" (overdue) or "off"."""
        st = _read(status_file(), {}) if st is None else st
        prices = ca_prices.load() if prices is None else prices
        checked = prices.get("checked") or ""
        daily = max((t for t in (st.get("valuable_checked_at"), checked) if t and _age(t) != float("inf")),
                    key=lambda t: -_age(t), default="")
        try:
            rate = json.loads(exchange.CACHE.read_text())
            rate_at = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(rate["fetched"]))
        except (OSError, ValueError, KeyError, TypeError):
            rate_at = ""
        built = (carddb.info() or {}).get("built") or ""

        def row(key, label, every, last, limit, note=""):
            state = "off" if self.offline else "ok" if last and _age(last) < limit else "late"
            return {"key": key, "label": label, "every": every, "last": last, "state": state, "note": note}
        if self.watch.fresh():
            # The watcher keeps the printings: what each store changed every two minutes,
            # every card again within the hour.
            w = self.watch.status()
            last = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(w["newest"])) if w["newest"] else ""
            note = f"{w['priced']:,} cards watched"
            if w["waiting"]:
                note += f", {w['waiting']:,} being looked up"
            note += f", {w['changes_today']:,} price or stock change{'' if w['changes_today'] == 1 else 's'} today"
            if w["slow"]:
                note += ". Asking less often just now, as it asked for that: " + ", ".join(w["slow"])
            # ("last" is the newest read; it is late when the card read longest ago has waited three hours.)
            behind = not w["oldest"] or w["now"] - w["oldest"] >= 3 * price_watch.PASS_EVERY
            first = [{"key": "watch", "label": "Store prices of every card you own",
                      "every": "all day: a store's change within minutes, every card again within the hour",
                      "last": last, "state": "late" if behind else "ok", "note": note},
                     row("stores", "Store prices by card name, for decklists and your wishlist", "every week", checked,
                         WEEK + 2 * DAY, st.get("prices_unanswered") or "")]
        else:
            first = [row("stores", "Store prices of every card you own", "every week", checked, WEEK + 2 * DAY,
                         st.get("prices_unanswered") or ""),
                     row("valuable", f"Store prices of your valuable cards (${VALUABLE_FROM:.0f} and up) and of cards "
                         "added since", "every day", daily, 2 * DAY)]
        rows = first + [
            row("scryfall", "Scryfall prices, for cards no store lists", "twice a day", st.get("scryfall_checked_at", ""), 2 * DAY),
            row("rate", "US to Canadian dollar rate", "every day", rate_at, 3 * DAY),
            row("snapshot", "Your collection's value and each card's price trend", "every day, and after every price check",
                st.get("snapshot_at", ""), 2 * DAY),
            row("carddb", "Card database: new sets, rules and bans", "every week", built, WEEK + 2 * DAY),
        ]
        up = system.update_status() or {}
        if system.server_updates_itself(up):
            rows.append({"key": "app", "label": "The app itself", "every": "checked every 5 minutes", "last": up.get("time", ""),
                         "state": "late" if up.get("result") == "failed" else "ok", "note": up.get("message", "")})
        elif (system.HOST_BRIDGE or system.ON_PI) and system.auto_updates_on():
            rows.append({"key": "app", "label": "The app itself", "every": "checked every 5 minutes", "last": up.get("time", ""),
                         "state": "ok", "note": up.get("message", "")})
        else:
            rows.append({"key": "app", "label": "The app itself", "every": "by hand", "last": "", "state": "off",
                         "note": "Updates when someone presses Update on the server. It can do that by itself: "
                                 "see Updates in deploy/UNRAID.md." if system.IN_DOCKER else "This copy doesn't update itself."})
        rows.append({"key": "pages", "label": "Pages left open, and the phone app", "every": "after every update", "last": "",
                     "state": "ok", "note": "They load the new version by themselves."})
        return rows

    def start(self, job: str) -> bool:
        with self.lock:
            if self.job:
                return False
            self.job, self.message, self.progress, self.error = job, "Starting", None, ""
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return True

    def _run(self, job: str):
        try:
            if job == "carddb":
                def say(m):
                    self.message = m
                    system.hold_updates()
                n = carddb.download(say)
                self._note("carddb_built", f"{n:,} cards")
            elif job == "looks":
                n = looks.download(lambda m: setattr(self, "message", m))
                self._note("looks_built", f"{n:,} printings")
            elif job == "valuable":
                n = self._valuable()
                self._note("valuable_checked", f"{n} card{'' if n == 1 else 's'}")
            elif job == "new":
                self._valuable(new_only=True)
            else:
                self._prices()
        except Exception as e:   # the network, a store, Scryfall: try again next time
            what = {"prices": "Price check", "valuable": "The daily price check of valuable and new cards",
                    "new": "The price check of cards just added",
                    "looks": "The list of special printings"}.get(job, "Card database update")
            self.error = f"{what} didn't finish: {e}"
            self._note(f"{job}_error", str(e))
        finally:
            self.job, self.progress = None, None
        if job not in ("carddb", "looks"):
            self._tell_deals()
            self._snapshot_now()   # the new prices go into today's value and trends

    def _tell_deals(self):
        """Prices just changed: a wishlist card at someone's price goes to their phone."""
        try:
            from . import push
            push.wishlist_deals(self.scanner)
        except Exception:   # a notification never gets in the way of the prices
            pass

    def _prices(self):
        rows, deck_names, wants, binder = [], [], [], []
        # Everyone's cards, decks, wishlist and binder. The stores are asked for the members'
        # cards only: guests (accounts.guest) see those prices too, and Scryfall's for the rest,
        # but a stranger's huge list can't keep the stores busy or push a member's cards out.
        for _ in accounts.each_user(guests=False):
            with self.scanner.lock:
                rows += read_rows(accounts.collection_csv())
            deck_names += [x["name"] for d in decks.load_decks() for x in decks.parse(d.get("text", ""))]
            wants += [i["name"] for i in wishlist.load_items()]
            binder += [c["name"] for c in play.load_binder()]
        names, keys = ca_prices.wanted(rows, deck_names, wants, binder)
        # With the price watcher at work the printings are its job (it reads each one every
        # hour): this check then only asks about the names, and leaves the printings alone.
        # The same on a sorter's Pi that is sent the site's prices (server_prices.py).
        watched = self._watched() and bool(ca_prices.printings_of(ca_prices.load()))
        self.printing_check = not watched

        def progress(done, total, what):
            self.progress = [done, total]
            self.message = f"Checking Canadian prices: {done} of {total}"
            system.hold_updates()   # a new version waits until the check is through
        try:
            data = ca_prices.check(names, None if watched else keys, progress=progress, sets=ca_prices.set_names(rows),
                                   stars={} if watched else self._stars(keys), finishes=self._finishes(rows),
                                   japanese=self._japanese(rows), owned=set(keys))
        finally:
            self.printing_check = False
        reload_prices(self.scanner)
        failed, silent = data.get("failed") or 0, data.get("unanswered") or 0
        self._note("prices_checked", f"{len(data['prices'])} cards"
                   + (f", {failed} hit an error and kept last week's price" if failed else ""))
        self._note("prices_unanswered", f"The stores didn't answer for {silent:,} of {len(keys):,} cards last time. "
                                        "Those are asked again every hour." if silent else "")

    def _valuable(self, shop=None, new_only: bool = False) -> int:
        """The daily look at the cards that matter most: every owned printing a store had
        at $1 or more (the 1,500 most valuable) is looked up again at Face to Face Games and
        the other stores, so a card that moved is right the next day, not next week. A
        printing no store lists just now keeps its price until the weekly check decides.
        Cards added since the weekly check (scanned, imported, typed in) get their first
        store price the same way, so they don't wait up to a week on the Scryfall estimate.
        `new_only`: just those, which are looked for every hour.
        Returns how many prices were looked up and saved."""
        saved = ca_prices.printings_of(ca_prices.load())
        today = time.strftime("%Y-%m-%d")
        keys = sorted((k for k, row in saved.items()
                       if isinstance(row, list) and len(row) >= 4 and row[3] != today
                       and isinstance(row[0], (int, float)) and row[0] >= VALUABLE_FROM),
                      key=lambda k: -saved[k][0])[:0 if new_only else VALUABLE_MOST]
        rows = self._all_rows()
        new = self._new_printings(rows, saved) if saved else []
        if not keys and not new:
            return 0
        sets, stars, made = ca_prices.set_names(rows), self._stars(keys + new), self._finishes(rows)
        only_japanese = self._japanese(rows)
        shop = shop or ca_prices.Shop()
        done, asked, fresh = 0, {}, set(new)
        todo = keys + new
        for i, key in enumerate(todo, 1):
            self.progress = [i, len(todo)]
            self.message = f"Checking today's store prices of your valuable and new cards: {i} of {len(todo)}"
            system.hold_updates()
            try:
                found = ca_prices.printing_price(shop, key, sets.get(key.split("|")[1], ""), stars.get(key),
                                                 made.get(key), key in only_japanese)
            except Exception:   # one odd product never stops the rest
                continue
            if found is ca_prices.FAILED:   # no answer: a new card is asked again in an hour
                continue
            if key in fresh:
                asked[key] = today
            if found and ca_prices.remember(key, found):
                done += 1
        if asked:
            self._asked_new(asked)
        if done:
            reload_prices(self.scanner)
        return done

    def _watched(self) -> bool:
        """True while somebody reads every printing's store price all day: the price watcher
        here, or, on a sorter's Pi, the site whose prices the Pi is sent and prices with
        (server_prices.py). The Pi's own daily checks then rest: they asked the stores about
        the same cards from the same internet connection, for prices the Pi doesn't use."""
        return self.watch.fresh() or server_prices.live()

    def _all_rows(self) -> list[dict]:
        """Every member's cards (not guests': see _prices)."""
        rows = []
        for _ in accounts.each_user(guests=False):
            with self.scanner.lock:
                rows += read_rows(accounts.collection_csv())
        return rows

    def _finishes(self, rows: list[dict]) -> dict:
        """{printing: the finishes it was made in}, for the cards Scryfall has answered about
        (every card in a collection is fetched twice a day): a foil-only promo saved with
        Foil off is looked up as the foil it is."""
        live, out = getattr(self.scanner, "live", None), {}
        if live is None or not hasattr(live, "finishes"):
            return out
        for r in rows:
            if made := live.finishes((r.get("Scryfall ID") or "").strip()):
                foil = (r.get("Foil") or "").lower() in ("foil", "etched", "yes", "true", "1")
                out[printing_key(r.get("Name", "").strip(), r.get("Set code") or "", r.get("Collector number", ""),
                                 foil)] = made
        return out

    def _japanese(self, rows: list[dict]) -> set:
        """The printings that only exist in Japanese (Scryfall says which, for the cards it
        has answered about): the Mystical Archive's Japanese paintings, Kamigawa's full-art
        lands. A store sells those as "Japanese", and that product is the card (exact.py)."""
        live, out = getattr(self.scanner, "live", None), set()
        if live is None or not hasattr(live, "language"):
            return out
        for r in rows:
            if live.language((r.get("Scryfall ID") or "").strip()) == "ja":
                foil = (r.get("Foil") or "").lower() in ("foil", "etched", "yes", "true", "1")
                out.add(printing_key(r.get("Name", "").strip(), r.get("Set code") or "", r.get("Collector number", ""),
                                     foil))
        return out

    def _new_printings(self, rows: list[dict], saved: dict) -> list[str]:
        """Printings in someone's collection that have no store price yet and weren't asked
        about in the last few days: cards added since the weekly check."""
        st = _read(status_file(), {})
        asked = st.get("new_asked") if isinstance(st.get("new_asked"), dict) else {}
        _, owned = ca_prices.wanted(rows, [], [], [])
        out = []
        for key in owned:
            if key in saved:
                continue
            try:
                if (datetime.now() - datetime.fromisoformat(asked[key])).days < NEW_AGAIN:
                    continue
            except (KeyError, TypeError, ValueError):
                pass
            out.append(key)
        return out[:NEW_MOST]

    def _asked_new(self, asked: dict):
        """Remember which new cards were just asked about (no store lists some of them), and
        forget the ones asked about long ago, so the file stays small."""
        with _status_lock:
            st = _read(status_file(), {})
            old = st.get("new_asked") if isinstance(st.get("new_asked"), dict) else {}
            keep = {}
            for k, d in old.items():
                try:
                    if (datetime.now() - datetime.fromisoformat(d)).days < NEW_AGAIN:
                        keep[k] = d
                except (TypeError, ValueError):
                    pass
            st["new_asked"] = keep | asked
            _write(status_file(), st)

    def snapshot(self) -> int:
        """Note today's value of every account's collection and the price of each card in
        it (the Collection page's value chart and price trends), whether or not anyone
        opens the page today. Returns how many accounts were noted."""
        from . import library
        n = 0
        for _ in accounts.each_user():
            with self.scanner.lock:
                rows = read_rows(accounts.collection_csv())
            if not rows:
                continue
            items = library.holdings(rows, self.scanner.matcher, self.scanner.vault, getattr(self.scanner, "live", None))
            library.note_card_prices(items)
            library.note_value(library.summarize(items))
            n += 1
        return n

    def _snapshot_now(self):
        try:
            n = self.snapshot()
            self._note("snapshot", f"{n} collection{'' if n == 1 else 's'}")
        except Exception:   # a page load notes the day too, so a miss here costs nothing
            pass

    def _stars(self, keys: list[str]) -> dict:
        """For each printing whose number has a ★: the finishes of the card with the same
        number without the star (Scryfall knows). A store that leaves the star out of its
        product can then be told apart from one selling the other card (exact.py)."""
        live, out = getattr(self.scanner, "live", None), {}
        for key in keys:
            _, set_code, number, _ = key.rsplit("|", 3)
            if "★" in number and live is not None:
                out[key] = live.finishes_at(set_code, number.replace("★", ""))
        return out

    def refresh_scryfall(self) -> int:
        """Fetch today's Scryfall prices for every card in everyone's collection (Scryfall
        updates them once a day). A card no store lists is priced from these, so they
        shouldn't be the ones the card database was built with, up to a week ago.
        Returns how many cards got fresh prices."""
        live = getattr(self.scanner, "live", None)
        if live is None:
            return 0
        return live.fetch_many(self._scryfall_ids())

    def _scryfall_ids(self) -> list[str]:
        """The Scryfall id of every card in everyone's collection."""
        ids = []
        for _ in accounts.each_user():
            with self.scanner.lock:
                ids += [(r.get("Scryfall ID") or "").strip() for r in read_rows(accounts.collection_csv())]
        return [i for i in ids if len(i) == 36]

    def _scryfall_round(self):
        """Today's Scryfall prices for every collection, when they are due (twice a day).
        When Scryfall stops answering part way, the rest is fetched at the next round (an
        hour later, and only the cards still missing), not half a day later: the price
        watcher needs to know what every printing is (foil only? only in Japanese?)."""
        if time.time() - self.scryfall_at < SCRYFALL_EVERY:
            return
        self.scryfall_at = time.time()
        try:
            n = self.refresh_scryfall()
        except Exception:
            self.scryfall_at = 0.0
            raise
        live = getattr(self.scanner, "live", None)
        if not n and live is not None and hasattr(live, "cached_count") and not live.cached_count() \
                and self._scryfall_ids():
            self.scryfall_at = 0.0      # it answered for no card at all: not done, asked again at the next round
            return
        self._note("scryfall_checked", f"{n} cards")
        self._tell_deals()
        self._snapshot_now()

    def _note(self, key, value):
        with _status_lock:
            st = _read(status_file(), {})
            st[key] = value
            st[key + "_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            _write(status_file(), st)

    def due(self) -> str | None:
        """The job that's due, if any: the card database first, then prices."""
        st = _read(status_file(), {})
        # (a list from before an update that adds to it is made again: carddb.VERSION)
        if not carddb.db_file().exists() or time.time() - carddb.db_file().stat().st_mtime > WEEK \
                or (carddb.info().get("v") or carddb.VERSION) < carddb.VERSION:
            if not _recent(st.get("carddb_error_at")):
                return "carddb"
        prices = ca_prices.load()
        checked = prices.get("checked") or ""
        age = _age(checked)
        # A "checked" date over a day in the future can't be right: check again. So do
        # prices found with older matching rules (after an update, or a Commander Vault
        # import): their exact-printing prices aren't used until they're looked up again.
        if (not prices.get("prices") or not checked or age > WEEK or age < -24 * 3600
                or prices.get("rules") != exact.RULES):
            if not _recent(st.get("prices_error_at")):
                return "prices"
            return None
        # Between the weekly checks the price watcher reads every printing all day, and a new
        # card within minutes. Where it isn't running: the valuable cards, once a day.
        watched = self._watched()
        if (not watched and age > DAY and _age(st.get("valuable_checked_at")) > DAY
                and not _recent(st.get("valuable_error_at"))):
            return "valuable"
        saved = ca_prices.printings_of(prices)
        if not watched and saved and self._new_printings(self._all_rows(), saved):
            return "new"      # cards scanned or added in the last hour
        # Once a week: which printings have special art, for nicer copies of deck cards
        # (deck_finds.py). Only where there are decks to find them for.
        if time.time() - (looks.mtime() or 0) > WEEK and not _recent(st.get("looks_error_at")) and _any_decks():
            return "looks"
        return None

    def loop(self, first_wait: float = 120):
        """Check every hour whether a job is due (started by app.py, not in tests). The
        USD to CAD rate is kept up to date here too (it's fetched again once a day), and
        so are the collection's Scryfall prices (twice a day). Every collection's value and
        card prices are noted at least once a day (snapshot)."""
        time.sleep(first_wait)
        while not self.offline:
            try:
                exchange.load_rate()
                exchange.load_all()    # the other currencies, for members outside Canada
            except Exception:
                pass
            try:
                self._scryfall_round()
            except Exception:   # Scryfall stopped answering part way: the next round carries on
                pass
            if _age(_read(status_file(), {}).get("snapshot_at")) > DAY and not self.job:
                self._snapshot_now()   # once a day at least, even with no new prices
            try:
                if (job := self.due()) and not self.job:
                    self.start(job)
            except Exception:
                pass
            time.sleep(3600)


def _any_decks() -> bool:
    """Whether anyone here has saved a deck."""
    return any(p.exists() for p in [config.DATA_DIR / "decks.json", *config.DATA_DIR.glob("users/*/decks.json")])


def _age(iso: str) -> float:
    try:
        return time.time() - datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return float("inf")


def _recent(iso, hours: float = 12) -> bool:
    return bool(iso) and _age(iso) < hours * 3600


# --- Web routes -------------------------------------------------------------------------------

def add_vault_routes(app, scanner, web_dir, weekly: Weekly | None = None):
    weekly = weekly or Weekly(scanner, offline=getattr(scanner, "live", None) is None)
    app.config["weekly"] = weekly
    add_montreal_routes(app, scanner)  # /api/montreal: today's Montreal store prices for one card

    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    @app.get("/cards")
    def cards_page():
        return send_from_directory(web_dir, "cards.html")

    @app.get("/api/carddb")
    def card_database():
        return carddb.send(request.headers)

    @app.get("/api/cards/names")
    def card_names():
        """What the search at the top of every page looks through: every card's name and type,
        the most played first, and the sets."""
        sets = sorted(([code, name or code] for code, name, _ in scanner.matcher.sets()), key=lambda s: s[1])
        return jsonify({"cards": carddb.by_popularity(), "sets": sets})

    @app.get("/api/cards/picture")
    def card_picture():
        """A card's picture by its name (?size=thumb, grid or display), for the search's list."""
        name, size = str(request.args.get("name", ""))[:200], str(request.args.get("size", "grid"))
        size = size if size in carddb.SIZES else "grid"
        at = carddb.picture(name, size)
        answer = redirect(at or f"{API}/cards/named?exact={quote(name.split(' // ')[0])}&format=image&version={size}")
        answer.headers["Cache-Control"] = f"private, max-age={86400 if at else 600}"
        return answer

    @app.get("/api/cards/number")
    def cards_by_number():
        """Printings with this collector number (and set), from Scryfall: Card lookup's "FRA 419"."""
        set_code = re.sub(r"[^a-z0-9]", "", str(request.args.get("set", "")).lower())[:6]
        number = re.sub(r"[^0-9a-z★]", "", str(request.args.get("cn", "")).lower())[:8]
        live = getattr(scanner, "live", None)
        if not (set_code or number):
            return jsonify({"cards": []})
        if live is None:
            return jsonify({"error": "Number search needs the internet (the app is offline)"}), 400
        q = " ".join(x for x in (f"set:{set_code}" if set_code else "", f"cn:{number}" if number else "",
                                 "game:paper", "lang:en") if x)
        page = live._get(f"{API}/cards/search?q={quote(q)}&unique=prints&order=set")
        cards = [{"name": js["name"], "set": js["set"].upper(), "number": js["collector_number"],
                  "id": js.get("id", ""), "set_name": js.get("set_name", "")} for js in (page or {}).get("data", [])]
        return jsonify({"cards": cards})

    # Official rulings change a few times a year at most: each card's are kept for a day.
    rulings_kept: dict[str, tuple[float, list]] = {}

    @app.get("/api/cards/rulings")
    def card_rulings():
        """The official rulings for a card, newest first, from Scryfall (Card lookup's Rulings)."""
        name = str(request.args.get("name", "")).strip()[:150]
        live = getattr(scanner, "live", None)
        if not name:
            return jsonify({"rulings": []})
        kept = rulings_kept.get(name.lower())
        if kept and time.time() - kept[0] < 24 * 3600:
            return jsonify({"rulings": kept[1]})
        if live is None:
            return jsonify({"error": "Rulings need the internet (the app is offline)"}), 400
        card = live._get(f"{API}/cards/named?exact={quote(name)}", missing={})
        if card is None:
            return jsonify({"error": "Couldn't reach Scryfall just now"}), 502
        page = live._get(f"{API}/cards/{quote(str(card['id']))}/rulings") if card.get("id") else {}
        if page is None:
            return jsonify({"error": "Couldn't reach Scryfall just now"}), 502
        rulings = [{"date": str(r.get("published_at") or ""), "text": str(r.get("comment") or ""),
                    "by": "Wizards of the Coast" if r.get("source") == "wotc" else "Scryfall"}
                   for r in page.get("data", []) if r.get("comment")]
        rulings.sort(key=lambda r: r["date"], reverse=True)
        if len(rulings_kept) > 500:
            rulings_kept.clear()
        rulings_kept[name.lower()] = (time.time(), rulings)
        return jsonify({"rulings": rulings})

    @app.get("/guides/<name>")
    def guide(name):
        resp = send_from_directory(accounts.user_file("guides"), name)
        # Guides come from Commander Vault exports, maybe someone else's. Their scripts may
        # draw the deck and charts, but in a sandbox: they can't use your login or the API.
        resp.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.get("/api/vault")
    def vault_status():
        return jsonify(weekly.status())

    @app.post("/api/vault/run")
    def vault_run():
        job = body().get("job")
        if job not in ("prices", "carddb"):
            return jsonify({"error": "Which job? prices or carddb"}), 400
        if weekly.offline:
            return jsonify({"error": "The app was started with --offline, so it can't reach the stores"}), 400
        if not weekly.start(job):
            return jsonify({"error": "Already working on it"}), 409
        if job == "prices":
            weekly.watch.read_all()     # ... and the watcher reads every card's store page again, now
        return jsonify(weekly.status())

    @app.get("/api/vault/prices")
    def vault_prices():
        """The Canadian store prices, for Card lookup and the deck builder."""
        data = ca_prices.load()
        return jsonify({k: data.get(k) for k in ("date", "checked", "stores", "prices", "prev")}
                       | {"printings": ca_prices.printings_of(data)})

    @app.post("/api/vault/import")
    def vault_import():
        try:
            did = import_vault(scanner, body())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except (TypeError, AttributeError, KeyError, IndexError, OverflowError):
            # A file with the right name on it and something else inside: say so, and keep the
            # reason for the App log. Whatever came in before the odd part stays (importing
            # the mended file again skips it).
            log.exception("A Commander Vault import had a part SortR couldn't read")
            return jsonify({"error": "Part of this file isn't laid out like a Commander Vault export, "
                                     "so SortR stopped there. Export it again from Commander Vault"}), 400
        return jsonify({"imported": did, "status": weekly.status()})

    @app.get("/api/sources")
    def sources_list():
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        return jsonify({"sources": sources(rows)})

    @app.post("/api/sources/manabox")
    def sources_manabox():
        """{csv: the file's text, name: what to call this source}. With "preview": true
        nothing is added: the answer says how many cards there are and lists every row
        that can't come in the way it's written (see settle). "skip_unknown": true leaves
        out the rows that aren't cards anyone knows; without it they come in by name
        alone. "to_mend": true answers with the rows left out, as a file to put right and
        import again."""
        js = body()
        notes = Notes()
        try:
            cards, app_name = read_import(str(js.get("csv") or ""), notes)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if len(cards) > MAX_IMPORT:
            return jsonify({"error": f"That is {len(cards)} rows: import up to {MAX_IMPORT} at a time"}), 400
        if js.get("preview"):
            _, unknown = settle(scanner, cards, notes, "preview")
            seen = preview(cards, app_name, notes, unknown)
            seen["online"] = bool(getattr(scanner, "live", None))    # can Scryfall be asked at all?
            forget_index_later(scanner.matcher)
            return jsonify(seen)
        if js.get("to_mend"):
            settle(scanner, cards, notes, "check")
            forget_index_later(scanner.matcher)
            text, file_name = rows_to_mend(notes)
            if not text:
                return jsonify({"error": "No row of this file is left out"}), 404
            return Response(text, mimetype="text/csv" if file_name.endswith(".csv") else "text/plain",
                            headers={"Content-Disposition": f'attachment; filename="{file_name}"'})
        try:
            return jsonify(add_source(scanner, cards, js.get("name"), notes, js.get("skip_unknown") is True))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    @app.post("/api/sources/remove")
    def sources_remove():
        name = str(body().get("name") or "").strip()
        if not name or name == SCANNED:
            return jsonify({"error": "Pick an imported source. Scanned cards are removed on the History page"}), 400
        with scanner.lock, COLLECTION_LOCK:   # a card saved meanwhile (a phone's scan) isn't lost
            ensure_columns(accounts.collection_csv())
            rows = read_rows(accounts.collection_csv())
            keep = [r for r in rows if (r.get("Source") or "").strip() != name]
            if len(keep) == len(rows):
                return jsonify({"error": "There's no source called that"}), 404
            write_rows(accounts.collection_csv(), keep)
            trash.keep(accounts.collection_csv(), [r for r in rows if (r.get("Source") or "").strip() == name],
                       f"Removed the import {name}")
        return jsonify({"removed": len(rows) - len(keep), "sources": sources(keep)})

