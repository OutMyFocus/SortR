"""Where each account is: a country and a city, picked by the person (never GPS).

Everyone who signs up says where they are, and can change it in Settings. That one choice
sets three things:

* Money. Prices show in the country's own currency (CAD, USD, EUR, GBP, ...), converted with
  the Bank of Canada's daily rates (exchange.py). A currency the bank doesn't publish shows
  in euros in Europe and US dollars elsewhere.
* Where prices come from (sorting.card_price). Always the price of the exact printing and
  finish, never another printing's:
    Canada         the Canadian stores (Face to Face Games first, then the Montreal stores
                   and Hobbiesville), then Scryfall's US price of that printing
    US, Mexico     TCGplayer's market price of that printing (through Scryfall)
    Europe         Cardmarket's trend price of that printing (through Scryfall), then
                   TCGplayer's when Cardmarket has none
    elsewhere      Scryfall's US price of that printing
* Trades. Members in the same city come first on the Trades page, then the same country,
  then the same part of the world.

It's saved in place.json next to the account's cards (data/ for the owner and while
accounts are off, data/users/<name>/ for everyone else). An account that never picked
anything is in Montreal, Canada: the app's home, and how it always worked.
"""

import json
import threading
import time
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from flask import jsonify, request

from . import accounts, exchange

FILE = "place.json"
DEFAULT = {"country": "CA", "city": "Montreal"}
MAX_CITY = 60

# Markets: where a country's card prices come from.
CANADA, TCGPLAYER, CARDMARKET, SCRYFALL = "ca", "tcgplayer", "cardmarket", "scryfall"

# code: (name, currency, market, part of the world)
COUNTRIES = {
    "CA": ("Canada", "CAD", CANADA, "na"),
    "US": ("United States", "USD", TCGPLAYER, "na"),
    "MX": ("Mexico", "MXN", TCGPLAYER, "na"),
    "PR": ("Puerto Rico", "USD", TCGPLAYER, "na"),
    "GB": ("United Kingdom", "GBP", CARDMARKET, "eu"),
    "IE": ("Ireland", "EUR", CARDMARKET, "eu"),
    "FR": ("France", "EUR", CARDMARKET, "eu"),
    "DE": ("Germany", "EUR", CARDMARKET, "eu"),
    "IT": ("Italy", "EUR", CARDMARKET, "eu"),
    "ES": ("Spain", "EUR", CARDMARKET, "eu"),
    "PT": ("Portugal", "EUR", CARDMARKET, "eu"),
    "NL": ("Netherlands", "EUR", CARDMARKET, "eu"),
    "BE": ("Belgium", "EUR", CARDMARKET, "eu"),
    "LU": ("Luxembourg", "EUR", CARDMARKET, "eu"),
    "AT": ("Austria", "EUR", CARDMARKET, "eu"),
    "CH": ("Switzerland", "CHF", CARDMARKET, "eu"),
    "DK": ("Denmark", "EUR", CARDMARKET, "eu"),
    "SE": ("Sweden", "SEK", CARDMARKET, "eu"),
    "NO": ("Norway", "NOK", CARDMARKET, "eu"),
    "FI": ("Finland", "EUR", CARDMARKET, "eu"),
    "IS": ("Iceland", "EUR", CARDMARKET, "eu"),
    "PL": ("Poland", "PLN", CARDMARKET, "eu"),
    "CZ": ("Czechia", "EUR", CARDMARKET, "eu"),
    "SK": ("Slovakia", "EUR", CARDMARKET, "eu"),
    "HU": ("Hungary", "EUR", CARDMARKET, "eu"),
    "RO": ("Romania", "EUR", CARDMARKET, "eu"),
    "BG": ("Bulgaria", "EUR", CARDMARKET, "eu"),
    "GR": ("Greece", "EUR", CARDMARKET, "eu"),
    "HR": ("Croatia", "EUR", CARDMARKET, "eu"),
    "SI": ("Slovenia", "EUR", CARDMARKET, "eu"),
    "EE": ("Estonia", "EUR", CARDMARKET, "eu"),
    "LV": ("Latvia", "EUR", CARDMARKET, "eu"),
    "LT": ("Lithuania", "EUR", CARDMARKET, "eu"),
    "MT": ("Malta", "EUR", CARDMARKET, "eu"),
    "CY": ("Cyprus", "EUR", CARDMARKET, "eu"),
    "TR": ("Turkey", "TRY", CARDMARKET, "eu"),
    "BR": ("Brazil", "BRL", SCRYFALL, "sa"),
    "AR": ("Argentina", "USD", SCRYFALL, "sa"),
    "CL": ("Chile", "USD", SCRYFALL, "sa"),
    "CO": ("Colombia", "USD", SCRYFALL, "sa"),
    "PE": ("Peru", "PEN", SCRYFALL, "sa"),
    "AU": ("Australia", "AUD", SCRYFALL, "oc"),
    "NZ": ("New Zealand", "NZD", SCRYFALL, "oc"),
    "JP": ("Japan", "JPY", SCRYFALL, "as"),
    "KR": ("South Korea", "KRW", SCRYFALL, "as"),
    "CN": ("China", "CNY", SCRYFALL, "as"),
    "HK": ("Hong Kong", "HKD", SCRYFALL, "as"),
    "TW": ("Taiwan", "TWD", SCRYFALL, "as"),
    "SG": ("Singapore", "SGD", SCRYFALL, "as"),
    "MY": ("Malaysia", "MYR", SCRYFALL, "as"),
    "TH": ("Thailand", "THB", SCRYFALL, "as"),
    "ID": ("Indonesia", "IDR", SCRYFALL, "as"),
    "PH": ("Philippines", "USD", SCRYFALL, "as"),
    "IN": ("India", "INR", SCRYFALL, "as"),
    "IL": ("Israel", "USD", SCRYFALL, "as"),
    "AE": ("United Arab Emirates", "USD", SCRYFALL, "as"),
    "ZA": ("South Africa", "ZAR", SCRYFALL, "af"),
    "XX": ("Somewhere else", "USD", SCRYFALL, ""),
}

MONTREAL = {"montreal", "laval", "longueuil", "brossard", "westmount", "verdun", "lasalle", "dorval",
            "pointe-claire", "kirkland", "saint-laurent", "outremont", "mont-royal", "boucherville"}

_override: ContextVar = ContextVar("mtg_priced_for", default=None)
_cache: dict[Path, tuple[float, float | None, dict]] = {}
_lock = threading.Lock()
RECHECK = 2.0   # seconds a read place.json is trusted before looking at the file again


def plain(text: str) -> str:
    """Lowercase, no accents, single spaces: "Montréal " and "montreal" are one city."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


def clean(raw) -> dict:
    """A place from what someone typed or picked. Raises ValueError for an unknown country."""
    raw = raw if isinstance(raw, dict) else {}
    country = str(raw.get("country") or "").strip().upper()
    if country not in COUNTRIES:
        raise ValueError("Pick your country from the list")
    city = " ".join(str(raw.get("city") or "").split())[:MAX_CITY]
    return {"country": country, "city": city}


def describe(place: dict) -> dict:
    """Everything the pages need to know about a place."""
    country = place.get("country") if place.get("country") in COUNTRIES else DEFAULT["country"]
    name, currency, market, area = COUNTRIES[country]
    city = place.get("city") or ""
    if exchange.cad_per(currency) is None:      # a currency with no rate today
        currency = "EUR" if area == "eu" else "USD"
    montreal = country == "CA" and plain(city) in MONTREAL
    return {"country": country, "country_name": name, "city": city, "currency": currency, "market": market,
            "area": area, "montreal": montreal, "chosen": bool(place.get("chosen")),
            "source": source_words(market, montreal), "label": ", ".join(p for p in (city, name) if p)}


def source_words(market: str, montreal: bool = False) -> str:
    return {
        CANADA: ("Montreal stores first (Face to Face Games, Card Brawlers, L'Univers de la Carte)"
                 if montreal else "Canadian stores first (Face to Face Games, then the Montreal stores)")
                + ", then Scryfall's US price",
        TCGPLAYER: "TCGplayer market price",
        CARDMARKET: "Cardmarket trend price, then TCGplayer's when Cardmarket has none",
        SCRYFALL: "Scryfall's US price (TCGplayer)",
    }[market]


def place_file(username: str | None = None) -> Path:
    return accounts.user_file(FILE, username)


def load(username: str | None = None) -> dict:
    """The account's place, described. Montreal for anyone who never picked one."""
    path = place_file(username)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(path)
        if hit and now - hit[0] < RECHECK:
            return hit[2]
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if hit and hit[1] == mtime:
        with _lock:
            _cache[path] = (now, mtime, hit[2])
        return hit[2]
    place = dict(DEFAULT)
    if mtime is not None:
        try:
            place = clean(json.loads(path.read_text())) | {"chosen": True}
        except (OSError, ValueError):
            pass
    out = describe(place)
    with _lock:
        _cache[path] = (now, mtime, out)
    return out


def save(raw, username: str | None = None) -> dict:
    place = clean(raw)
    path = place_file(username)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(place))
    tmp.replace(path)
    with _lock:
        _cache.pop(path, None)
    return load(username)


def current() -> dict:
    """Whose money and prices this request uses: the person looking (also while they look
    at another member's cards or a trade), else whoever the work is for."""
    who = _override.get()
    return load(who[0] if who else accounts.current())


@contextmanager
def priced_for(username: str | None):
    """Price everything in `username`'s money for a while, whoever's cards they are."""
    token = _override.set((username,))
    try:
        yield
    finally:
        _override.reset(token)


def look_as(username: str | None):
    """For the rest of this request, prices are `username`'s (logins.view_as)."""
    _override.set((username,))


def forget():
    _override.set(None)


def convert(amount: float | None, source: str, target: str | None = None) -> float | None:
    """`amount` in `source` money as the current account's money, rounded to cents."""
    value = exchange.convert(amount, source, target or current()["currency"])
    return None if value is None else round(value, 2)


def prices_line(canadian: str) -> str:
    """The pages' "where prices come from" line: `canadian` in Canada, else this account's."""
    p = current()
    if p["market"] == CANADA:
        return canadian
    return f"{p['source']}, in {p['currency']}"


def closeness(mine: dict, theirs: dict) -> int:
    """0 same city, 1 same country, 2 same part of the world, 3 farther."""
    if mine["country"] == theirs["country"]:
        return 0 if mine["city"] and plain(mine["city"]) == plain(theirs["city"]) else 1
    return 2 if mine["area"] and mine["area"] == theirs["area"] else 3


def countries() -> list[dict]:
    out = [{"code": c, "name": n, "currency": cur} for c, (n, cur, _m, _a) in COUNTRIES.items() if c != "XX"]
    out.sort(key=lambda c: c["name"])
    return out + [{"code": "XX", "name": COUNTRIES["XX"][0], "currency": "USD"}]


def boot() -> dict:
    """What every page gets before its scripts run (prefs.py): the place and its money."""
    p = current()
    return {k: p[k] for k in ("country", "city", "currency", "market", "montreal", "label", "chosen", "source")} | {
        "per_cad": exchange.rate("CAD", p["currency"]) or 1.0}


def install(app):
    @app.get("/api/place")
    def place_get():
        return jsonify({"place": load(), "countries": countries()})

    @app.post("/api/place")
    def place_set():
        if accounts.enabled() and not accounts.current():
            return jsonify({"error": "Log in first"}), 401
        try:
            place = save(request.get_json(force=True, silent=True))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except OSError:
            return jsonify({"error": "Couldn't save that. Try again"}), 500
        return jsonify({"place": place, "countries": countries()})

    @app.get("/api/place/countries")
    def place_countries():
        return jsonify({"countries": countries()})
