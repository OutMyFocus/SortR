"""Download card data and images from Scryfall and build the fingerprint database.

Every card ever printed (an 80 MB download, then about 108,000 small card pictures;
30-60 minutes on a home connection). This is what the scanner needs to know any card:
    python build_db.py --all

Only the sets in your collection, or a few sets by code (a few minutes):
    python build_db.py --mine
    python build_db.py --sets dmu,one

The Maintenance page has a button that runs --all for you. You can stop it at any time
and run it again: it skips cards it already has (and only refreshes their prices), and
cards fingerprinted by an older version get their pictures fetched again so they get
the newer fingerprint (whole card + art, see mtgscanner/vision.py).
"""

import argparse
import csv
import gzip
import io
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator, NamedTuple

import requests
from PIL import Image, features

from mtgscanner import config
from mtgscanner.database import connect
from mtgscanner.vision import FINGERPRINT_BYTES, fingerprint_pil

API = "https://api.scryfall.com"
HEADERS = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
IMAGE_THREADS = 12


class Throttle:
    """Lets at most `rate` requests a second through, across all threads."""

    def __init__(self, rate: float):
        self.gap, self.next_at, self.lock = 1.0 / rate, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            self.next_at = max(now, self.next_at) + self.gap
            delay = self.next_at - self.gap - now
        if delay > 0:
            time.sleep(delay)


# Scryfall allows 2 searches a second (https://scryfall.com/docs/api/rate-limits) and
# bans apps that keep going over. Its picture server (*.scryfall.io) has no limit.
SEARCH_THROTTLE = Throttle(1.8)
SESSION = requests.Session()
SESSION.headers["User-Agent"] = config.USER_AGENT
SESSION.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=IMAGE_THREADS + 4))


def _api_get(url: str) -> requests.Response:
    """One search request, waiting out Scryfall's "too many requests" answers."""
    for attempt in range(6):
        SEARCH_THROTTLE.wait()
        resp = requests.get(url, headers=HEADERS, timeout=30)
        if resp.status_code == 429:          # Scryfall blocks for 30 seconds after one of these
            time.sleep(31)
            continue
        if resp.status_code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        return resp
    resp.raise_for_status()
    return resp


def cards_from_sets(set_codes: list[str]) -> Iterator[dict]:
    """Yield every printing in the given sets using Scryfall's search API."""
    for code in set_codes:
        url = f"{API}/cards/search?q=e:{code}&unique=prints&include_extras=true&include_variations=true"
        while url:
            resp = _api_get(url)
            if resp.status_code == 404:   # Scryfall's way of saying "no cards match"
                print(f"No set with the code '{code}' on Scryfall, skipped. Set codes are the short "
                      "codes in each set's URL, like dmu or mkm.", file=sys.stderr)
                break
            resp.raise_for_status()
            page = resp.json()
            yield from page["data"]
            url = page.get("next_page")


def cards_from_bulk(progress: Callable[[str], None] = print) -> Iterator[dict]:
    """Download Scryfall's daily 'Default Cards' bulk file and yield each card."""
    info = requests.get(f"{API}/bulk-data/default-cards", headers=HEADERS, timeout=30).json()
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    # Scryfall now offers the file as gzipped JSON Lines (one card per line); older
    # responses had one big JSON array. Handle both.
    lines = "jsonl_download_uri" in info
    url = info["jsonl_download_uri"] if lines else info["download_uri"]
    size = info.get("compressed_size") or info.get("size") or 0
    bulk_path = config.DATA_DIR / (".default-cards.jsonl.gz" if lines else ".default-cards.json")
    progress(f"Downloading the list of every card ({size / 1e6:.0f} MB)")
    try:
        with SESSION.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with bulk_path.open("wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        # Read one card at a time, so the whole file never has to fit in memory.
        if lines:
            with gzip.open(bulk_path, "rt", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        yield json.loads(line)
        else:
            import ijson
            with bulk_path.open("rb") as f:
                yield from ijson.items(f, "item", use_float=True)
    finally:
        bulk_path.unlink(missing_ok=True)


def collection_sets() -> list[str]:
    """Set codes of every card in the collection files (everyone's, with accounts on)."""
    codes = set()
    for path in [config.COLLECTION_CSV, *config.DATA_DIR.glob("users/*/collection.csv")]:
        if not path.exists():
            continue
        with path.open(newline="", encoding="utf-8") as f:
            codes.update((row.get("Set code") or "").strip().lower() for row in csv.DictReader(f))
    codes.discard("")
    return sorted(codes)


# Which of Scryfall's pictures of a card to fingerprint, best first. "thumb" (146 x 204,
# WebP) took over from the "small" JPEG, which Scryfall serves until 1 January 2027 only
# (https://scryfall.com/blog/new-webp-images-jpeg-deprecations-237). The bigger ones are
# there in case a size is ever missing. All of them give the same fingerprint to within
# a few bits of 512 (40 cards compared, 2026-12-17: small and thumb 3 bits apart on
# average, 5 at most; two different cards about 115), so a database holds both happily.
PICTURE_SIZES = ("thumb", "small", "jpeg", "normal", "grid")
if not features.check("webp"):     # a Pillow built without WebP: the JPEGs only
    PICTURE_SIZES = ("small", "jpeg", "normal")


def picture_url(uris: dict | None) -> str | None:
    """The picture to fingerprint among one card face's "image_uris"."""
    uris = uris or {}
    return next((uris[size] for size in PICTURE_SIZES if uris.get(size)), None)


def image_url(card: dict) -> str | None:
    if "image_uris" in card:
        return picture_url(card["image_uris"])
    faces = card.get("card_faces") or []
    if faces and "image_uris" in faces[0]:  # double-faced cards: use the front
        return picture_url(faces[0]["image_uris"])
    return None


def back_url(card: dict) -> str | None:
    """The picture of a double-faced card's back face (None: one face, or one picture
    for both, as on a split or flip card)."""
    faces = card.get("card_faces") or []
    if "image_uris" in card or len(faces) < 2 or "image_uris" not in faces[1]:
        return None
    return picture_url(faces[1]["image_uris"])


def price(card: dict, key: str) -> float | None:
    value = card.get("prices", {}).get(key)
    return float(value) if value else None


def fetch_image(url: str) -> bytes | None:
    """Download one card picture, retrying when the server is busy."""
    for attempt in range(5):
        try:
            resp = SESSION.get(url, timeout=30)
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 * (attempt + 1))
                continue
            if 400 <= resp.status_code < 500:    # gone or refused: asking again won't help
                print(f"  skipped {url}: the picture server answered {resp.status_code}", file=sys.stderr)
                return None
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as e:
            if attempt == 4:
                print(f"  skipped {url}: {e}", file=sys.stderr)
            time.sleep(1 + attempt)
    return None


def fetch_fingerprint(url: str) -> bytes | None:
    try:
        data = fetch_image(url)
        return fingerprint_pil(Image.open(io.BytesIO(data))) if data else None
    except Exception as e:  # one bad image shouldn't stop the whole build
        print(f"  skipped {url}: {e}", file=sys.stderr)
        return None


class _Todo(NamedTuple):
    """One card still to fingerprint: only what its row needs, not the whole Scryfall
    entry (all of them at once took about 1.6 GB on a full build)."""
    id: str
    name: str
    set_code: str
    set_name: str | None
    collector_number: str | None
    rarity: str | None
    colors: str
    price_usd: float | None
    price_usd_foil: float | None
    url: str
    upgrade: bool           # in the database already, with an older fingerprint

    def row(self, fp: bytes) -> tuple:
        """The cards table row, in its column order."""
        return (self.id, self.name, self.set_code, self.set_name, self.collector_number, self.rarity,
                self.colors, self.price_usd, self.price_usd_foil, fp)


def _todo(card: dict, url: str, upgrade: bool) -> _Todo:
    return _Todo(card["id"], card["name"], card["set"], card.get("set_name"), card.get("collector_number"),
                 card.get("rarity"), ",".join(card.get("colors") or card.get("color_identity") or []),
                 price(card, "usd"), price(card, "usd_foil"), url, upgrade)


def build(source: Iterator[dict], db_path: Path | None = None, progress: Callable[[str], None] = print,
          on_batch: Callable[[], None] | None = None, stop: threading.Event | None = None) -> dict:
    """Fingerprint every card from source that the database doesn't have yet (or has
    only an older fingerprint for), and refresh the prices of the rest.

    progress gets a line of plain text now and then; on_batch is called every few
    thousand cards (the app reloads its fingerprints then, so new cards work right away).
    Returns {"added", "upgraded", "refreshed", "total", "skipped", "backs", "no_picture"}
    (no_picture: new cards left out because Scryfall listed no picture this build can use).
    """
    conn = connect(db_path or config.DB_PATH)
    known = {row[0]: len(row[1]) for row in conn.execute("SELECT id, fingerprint FROM cards")}
    backs_known = {row[0] for row in conn.execute("SELECT card_id FROM faces")}
    todo, backs, refreshed, seen, no_picture = [], [], 0, set(), 0
    for card in source:
        if card.get("digital") or card.get("layout") == "art_series" or card["id"] in seen:
            continue   # (a search can list the same printing twice)
        seen.add(card["id"])
        have = known.get(card["id"])
        if have is not None:
            conn.execute("UPDATE cards SET price_usd = ?, price_usd_foil = ? WHERE id = ?",
                         (price(card, "usd"), price(card, "usd_foil"), card["id"]))
            refreshed += 1
        if (have is None or have < FINGERPRINT_BYTES) and (url := image_url(card)):
            todo.append(_todo(card, url, have is not None))
        elif have is None:
            no_picture += 1     # Scryfall has no picture of it yet, or none this build knows how to ask for
        if card["id"] not in backs_known and (url := back_url(card)) and (have is not None or image_url(card)):
            backs.append((card["id"], url))     # a double-faced card's back, read on its own
    conn.commit()
    progress(f"Refreshed prices for {refreshed:,} cards already in the database. "
             f"Fingerprinting {len(todo):,} cards"
             + (f" and the backs of {len(backs):,} double-faced ones." if backs else "."))

    added = upgraded = skipped = 0
    started = time.monotonic()

    def fingerprints():
        # A small window of downloads in flight, so a stop takes effect quickly and
        # 100,000 card pictures never sit in memory at once.
        with ThreadPoolExecutor(max_workers=IMAGE_THREADS) as pool:
            for i in range(0, len(todo), 500):
                if stop is not None and stop.is_set():
                    return
                chunk = todo[i:i + 500]
                yield from zip(chunk, pool.map(fetch_fingerprint, [t.url for t in chunk]))

    for n, (card, fp) in enumerate(fingerprints(), 1):
        if fp is None:
            skipped += 1
        elif card.upgrade:
            conn.execute("UPDATE cards SET fingerprint = ? WHERE id = ?", (fp, card.id))
            upgraded += 1
        else:
            conn.execute("INSERT OR REPLACE INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", card.row(fp))
            added += 1
        if n % 500 == 0 or n == len(todo):
            conn.commit()
            rate = n / max(time.monotonic() - started, 0.1)
            left = (len(todo) - n) / rate / 60
            progress(f"Fingerprinted {n:,} of {len(todo):,} cards"
                     + (f", about {left:.0f} min left" if n < len(todo) and left >= 1 else ""))
        if on_batch and n % 5000 == 0:
            on_batch()
    conn.commit()
    # The backs of double-faced cards, once their fronts are in (a card's back only counts
    # with its front's row to name it).
    have_fronts = {row[0] for row in conn.execute("SELECT id FROM cards")}
    backs = [(card_id, url) for card_id, url in backs if card_id in have_fronts]
    backs_added = 0
    if backs and not (stop is not None and stop.is_set()):
        with ThreadPoolExecutor(max_workers=IMAGE_THREADS) as pool:
            for i in range(0, len(backs), 500):
                if stop is not None and stop.is_set():
                    break
                chunk = backs[i:i + 500]
                for (card_id, _), fp in zip(chunk, pool.map(fetch_fingerprint, [u for _, u in chunk])):
                    if fp is not None:
                        conn.execute("INSERT OR REPLACE INTO faces VALUES (?, ?)", (card_id, fp))
                        backs_added += 1
                conn.commit()
                progress(f"Fingerprinted the backs of {min(i + 500, len(backs)):,} of {len(backs):,} double-faced cards")
        if on_batch:
            on_batch()
    total = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    conn.close()
    return {"added": added, "upgraded": upgraded, "refreshed": refreshed, "skipped": skipped, "total": total,
            "backs": backs_added, "no_picture": no_picture}


def pictures_changed(done: dict) -> bool:
    """True when a build left out so many cards for want of a picture that Scryfall must
    have renamed its pictures again (as it did on 1 January 2027), not just be waiting
    for scans of a new set: this version of the app needs an update."""
    return done.get("no_picture", 0) >= 1000 and done["no_picture"] > done["added"] + done["upgraded"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sets", help="comma-separated set codes, e.g. dmu,one,mkm")
    group.add_argument("--mine", action="store_true", help="the sets of the cards in your collection")
    group.add_argument("--all", action="store_true", help="every card on Scryfall")
    args = parser.parse_args()

    if args.all:
        source = cards_from_bulk()
    else:
        codes = collection_sets() if args.mine else [c.strip().lower() for c in args.sets.split(",") if c.strip()]
        if not codes:
            parser.error("No set codes: --sets needs at least one (e.g. --sets dmu,one), "
                         "and --mine needs cards in the collection")
        print(f"Sets: {', '.join(codes)}")
        source = cards_from_sets(codes)
    done = build(source)
    print(f"Done. Added {done['added']:,} cards, gave {done['upgraded']:,} the newer fingerprint"
          + (f", skipped {done['skipped']:,} whose picture didn't download" if done["skipped"] else "")
          + (f", read the backs of {done['backs']:,} double-faced cards" if done.get("backs") else "")
          + f". The database now has {done['total']:,} cards.")
    if pictures_changed(done):
        print(f"{done['no_picture']:,} cards were left out: Scryfall's card list had no picture of them that this "
              "version can use. Update the app, then run this again.", file=sys.stderr)
    elif done.get("no_picture"):
        print(f"{done['no_picture']:,} cards have no picture on Scryfall yet. Run this again in a few days.")


if __name__ == "__main__":
    main()
