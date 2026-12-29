"""Live lookups: today's Scryfall prices, other printings and card search.

Recognition itself stays offline (it uses the fingerprints in data/cards.db). This only
adds fresh information on top, and if the internet is down everything quietly falls
back to the prices saved in the database. (The USD to CAD rate comes from exchange.py.)

Scryfall asks apps to stay under 10 requests a second (2 a second for searches and
/cards/collection) and to cache what they fetch, so every answer is kept in memory for
a few hours.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests

from . import config
from .database import Card

API = "https://api.scryfall.com"
HEADERS = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}

CARD_TTL = 6 * 3600     # how long a fetched card (and its price) stays fresh, in seconds
FAIL_TTL = 60           # how long to wait before retrying a lookup that failed (internet blip)
BATCH = 75              # Scryfall's /cards/collection takes up to 75 cards per request
GAP = 0.1               # seconds between requests
SLOW_GAP = 0.5          # ... and between searches and /cards/collection requests
SLOW = ("/cards/collection", "/cards/search")


def get_json(url: str, body: dict | None = None) -> dict:
    """GET the url, or POST body to it as JSON."""
    if body is None:
        resp = requests.get(url, headers=HEADERS, timeout=8)
    else:
        resp = requests.post(url, json=body, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _price(card: dict, key: str) -> float | None:
    value = (card.get("prices") or {}).get(key)
    return float(value) if value else None


def card_from_scryfall(js: dict) -> Card:
    """Turn a Scryfall card object into the same Card the database gives."""
    return Card(
        id=js["id"],
        name=js["name"],
        set_code=js["set"],
        set_name=js.get("set_name", ""),
        collector_number=js.get("collector_number", ""),
        rarity=js.get("rarity", ""),
        colors=",".join(js.get("colors") or js.get("color_identity") or []),
        price_usd=_price(js, "usd"),
        price_usd_foil=_price(js, "usd_foil"),
    )


class Live:
    def __init__(self, fetch=get_json):
        self.fetch = fetch
        self._lock = threading.Lock()
        self._cards: dict[str, tuple[float, dict | None]] = {}   # id -> (fetched at, card json or None if it failed)
        self._got: dict[str, float] = {}     # id -> when Scryfall really gave the answer that is kept (a price's day)
        self._pending: set[str] = set()
        self._last_request = 0.0
        self._pool = ThreadPoolExecutor(max_workers=2)
        self.sleep = time.sleep

    def _get(self, url: str, body: dict | None = None, missing=None) -> dict | None:
        """Fetch JSON, politely spaced out. Returns None if the internet or Scryfall is down,
        and `missing` when Scryfall answers that there's no such thing (404).
        A search or /cards/collection request that Scryfall turns away as busy (429) or
        fails on its side (5xx) is tried once more, after the wait Scryfall asks for."""
        slow = any(part in url for part in SLOW)
        for attempt in range(2 if slow else 1):
            with self._lock:
                wait = self._last_request + (SLOW_GAP if slow else GAP) - time.time()
                self._last_request = time.time() + max(wait, 0)
            if wait > 0:
                self.sleep(wait)
            try:
                return self.fetch(url) if body is None else self.fetch(url, body)
            except requests.HTTPError as e:
                code = getattr(e.response, "status_code", 0) or 0
                if code == 404:
                    return missing
                if attempt or not (code == 429 or code >= 500):
                    return None
                try:
                    pause = float(e.response.headers.get("Retry-After") or 2)
                except (AttributeError, TypeError, ValueError):
                    pause = 2.0
                self.sleep(max(0.0, min(10.0, pause)))
            except Exception:
                return None
        return None

    def _remember(self, js: dict) -> None:
        with self._lock:
            now = time.time()
            self._cards[js["id"]] = (now, js)
            self._got[js["id"]] = now

    # --- Cards and prices ------------------------------------------------------------

    def _fresh(self, card_id: str) -> tuple[float, dict | None] | None:
        with self._lock:
            hit = self._cards.get(card_id)
        if hit and time.time() - hit[0] < (CARD_TTL if hit[1] else FAIL_TTL):
            return hit
        return None

    def _cached(self, card_id: str) -> dict | None:
        """The last answer for this card, fresh or not. None if it was never fetched or failed."""
        with self._lock:
            hit = self._cards.get(card_id)
        return hit[1] if hit else None

    def card_json(self, card_id: str) -> dict | None:
        """The card's Scryfall data, fetching it now if it isn't cached. None if offline."""
        if hit := self._fresh(card_id):
            return hit[1]
        js = self._get(f"{API}/cards/{quote(card_id)}")
        with self._lock:
            # Keep the old answer if this refresh failed: stale prices beat no prices.
            if js is None and (old := self._cards.get(card_id)) and old[1]:
                js = old[1]        # (its prices keep the day they were really fetched)
            elif js is not None:
                self._got[card_id] = time.time()
            self._cards[card_id] = (time.time(), js)
        return js

    def prefetch(self, card_id: str) -> None:
        """Start fetching a card in the background (used by the camera, which can't wait)."""
        if self._fresh(card_id):
            return
        with self._lock:
            if card_id in self._pending:
                return
            self._pending.add(card_id)

        def work():
            try:
                self.card_json(card_id)
            finally:
                with self._lock:
                    self._pending.discard(card_id)
        self._pool.submit(work)

    def ready(self, card_id: str) -> bool:
        """True once a lookup for this card has finished, whether or not it worked."""
        with self._lock:
            return card_id in self._cards

    def prices(self, card_id: str) -> dict | None:
        """Cached Scryfall prices for a card (never waits on the network)."""
        js = self._cached(card_id)
        return js.get("prices") if js else None

    def priced_at(self, card_id: str) -> float | None:
        """When Scryfall gave the prices that prices() returns (seconds, like time.time()).
        A refresh that failed keeps the old prices, and their old time."""
        with self._lock:
            return self._got.get(card_id) if (self._cards.get(card_id) or (0, None))[1] else None

    def finishes(self, card_id: str) -> list | None:
        """The finishes this printing was made in (nonfoil, foil, etched), when it was fetched."""
        js = self._cached(card_id)
        return js.get("finishes") if js else None

    def language(self, card_id: str) -> str | None:
        """The language this printing is in ("en", "ja"), when it was fetched. Scryfall
        gives a printing in English whenever it exists in English, so "ja" means the card
        was only ever printed in Japanese."""
        js = self._cached(card_id)
        return js.get("lang") if js else None

    def card(self, card_id: str) -> Card | None:
        js = self.card_json(card_id)
        return card_from_scryfall(js) if js else None

    def finishes_at(self, set_code: str, number: str) -> tuple | None:
        """The finishes ("nonfoil", "foil", "etched") of the card with this set and collector
        number: () when Scryfall has no such card, None when it couldn't be asked. Used for
        a number with a ★, to know what the same number without the star is (exact.py)."""
        key = (str(set_code).strip().lower(), str(number).strip().lower())
        with self._lock:
            known = getattr(self, "_at", None)
            if known is None:
                known = self._at = {}
            if key in known:
                return known[key]
        js = self._get(f"{API}/cards/{quote(key[0])}/{quote(key[1])}", missing={})
        if js is None or (js and not isinstance(js.get("finishes"), list)):
            return None
        found = tuple(js.get("finishes") or ())
        with self._lock:
            known[key] = found
        return found

    def printings(self, name: str, limit: int = 400) -> list[Card]:
        """Every paper printing of a card, newest first."""
        q = quote(f'!"{name}" game:paper')
        url = f"{API}/cards/search?q={q}&unique=prints&order=released"
        found = []
        while url and len(found) < limit:
            page = self._get(url)
            if not page:
                break
            for js in page.get("data", []):
                self._remember(js)
                found.append(card_from_scryfall(js))
            url = page.get("next_page")
        return found[:limit]

    def autocomplete(self, text: str) -> list[str]:
        page = self._get(f"{API}/cards/autocomplete?q={quote(text)}")
        return page.get("data", []) if page else []

    def fetch_many(self, card_ids: list[str], progress=None) -> int:
        """Fetch today's prices for many cards at once (the Collection page's Refresh
        prices), 75 per request. Cards fetched in the last few hours are skipped.
        Returns how many cards got fresh prices. If Scryfall stops answering part way,
        it raises an error that says how far it got (the cards done so far are kept, so
        trying again carries on from there)."""
        todo = [i for i in dict.fromkeys(card_ids) if not self._fresh(i)]
        done, misses, missed = 0, 0, 0
        for start in range(0, len(todo), BATCH):
            chunk = todo[start:start + BATCH]
            page = self._get(f"{API}/cards/collection", {"identifiers": [{"id": i} for i in chunk]})
            if not page:
                misses += 1
                missed += len(chunk)
                if misses < 2:
                    continue   # one batch can fail: carry on with the next
                break          # two in a row: Scryfall is down, or we're offline
            misses = 0
            for js in page.get("data", []):
                self._remember(js)
                done += 1
            if progress:
                progress(min(start + BATCH, len(todo)), len(todo))
        if missed and done:   # (nothing at all: offline, keep whatever prices we have)
            raise RuntimeError(f"Stopped after {done:,} of {len(todo):,} cards: Scryfall didn't answer for "
                               f"the rest. Try again in a minute")
        return done

    def cached_count(self) -> int:
        with self._lock:
            return sum(1 for _, js in self._cards.values() if js)

    def by_names(self, names: list[str]) -> dict[str, dict]:
        """Scryfall's usual printing of each card name (for pricing cards you don't own),
        75 names per request. Returns {lowercase name: card json}; names Scryfall doesn't
        know, or all of them when offline, are left out."""
        now = time.time()
        with self._lock:
            known = getattr(self, "_names", None)
            if known is None:
                known = self._names = {}
        todo = [n for n in dict.fromkeys(n.strip() for n in names if n.strip())
                if not ((hit := known.get(n.lower())) and now - hit[0] < (CARD_TTL if hit[1] else FAIL_TTL))]
        misses = 0
        for start in range(0, len(todo), BATCH):
            chunk = todo[start:start + BATCH]
            page = self._get(f"{API}/cards/collection", {"identifiers": [{"name": n} for n in chunk]})
            if not page:
                misses += 1
                if misses < 2:
                    continue   # one batch can fail: carry on with the next
                break          # offline, or Scryfall is down: price what we have
            misses = 0
            found = {}
            for js in page.get("data", []):
                self._remember(js)
                found[js["name"].lower()] = js
                found.setdefault(js["name"].split(" // ")[0].lower(), js)
            with self._lock:
                for n in chunk:
                    known[n.lower()] = (now, found.get(n.lower()))
        with self._lock:
            return {n.lower(): known[n.lower()][1] for n in names
                    if n.strip() and n.lower() in known and known[n.lower()][1]}
