"""The Boosters page: which collector booster packs hold the most expensive cards.

For every collector booster it shows the cards worth the most that a pack can hold, how
often each one turns up ("1 in 1,700 packs"), what the cards of a pack are worth together
(on average, and in a typical pack, which is less), and, in Canada, what the pack costs at
Face to Face Games today and how many packs are worth more than that.

Where it comes from:
  * mtgjson.com. SetList.json lists every set's sealed products. Each set's own file says
    what goes into its packs: the sheets a pack is filled from, the cards on each sheet and
    how heavily each one is weighted. That gives the odds. AllPricesToday.json has today's
    TCGplayer (US dollars) and Cardmarket (euros) price of every printing in every finish.
  * Face to Face Games' product pages, for the price of a pack and whether it's in stock
    (the same polite Shopify JSON the weekly price check reads, see ca_prices.Shop).

Which numbers an account sees follows where it is (region.py): TCGplayer prices in Canada,
the US and most of the world, Cardmarket prices in Europe, all in the account's own money.
A card only the other one has a price for gets that price, and the page says whose it is.
Only Canadian accounts get the store's pack price.

Nothing is fetched until someone opens the page. The first time it reads about a hundred
set files (a few minutes, the newest packs show up first); after that the card prices are
fetched once a day, the store's pack prices every few hours and a set's pack contents now
and then. Everything is kept in data/boosters/, so the page opens at once and still shows
the last numbers when the internet is down.

Rules the numbers follow:
  * A card's price is the price of that exact printing in that finish. No price: it
    counts as nothing, never as another printing's price.
  * Numbered cards (1 of 500 and the like) are listed on their own and left out of the
    average and of the biggest hit: too few are sold for their prices to mean much.
  * The odds are estimates: they are worked out from what Wizards has published about
    each pack, as collected by MTGJSON.
"""

import gzip
import json
import re
import threading
import time
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import quote

import numpy as np
import requests
from flask import jsonify, request, send_from_directory

from . import ca_prices, config, exchange, region

MTGJSON = "https://mtgjson.com/api/v5"
MODEL = 1                      # bump when the saved pack files or the numbers change: all is rebuilt

CATALOGUE_EVERY = 3 * 86400    # the list of packs is fetched again this often (seconds)
PACK_EVERY = 60 * 86400        # an older set's pack contents are read again this often
PACK_EVERY_NEW = 7 * 86400     # ... and a new set's (MTGJSON still corrects those)
NEW_DAYS = 120                 # a set is "new" this many days after it comes out
PRICES_EVERY = 20 * 3600       # card prices: once a day
STORE_EVERY = 6 * 3600         # the store's pack prices
STORE_NOW = 10 * 60            # the Refresh button asks the store again after this long
ABSENT_EVERY = 24 * 3600       # a pack the store doesn't list is looked for again this often
RETRY = 15 * 60                # after a failed fetch, wait this long before trying again
FIRST = 8                      # the first time: packs read before the first numbers show
HITS = 60                      # cards kept per pack, the most expensive ones
NUMBERED = 12                  # numbered cards kept per pack
TOP = 5                        # cards shown per pack in the list
ROUGH = 3.0                    # TCGplayer and Cardmarket this many times apart: a rough price
STEPS = 600                    # how finely the worth of a whole pack is told apart (see spread)

# The kinds of pack shown, by MTGJSON's name for them, and what the page calls each.
KINDS = {"collector": "", "collector-special": "Special Edition"}
SKIP_PRODUCT = re.compile(r"minimal packaging|hanger|retail|sample|japanese|omega|\bbox\b|display|\bcase\b", re.I)

# The store asked for pack prices, and the accounts that see them.
STORE = {"key": "f2f", "name": ca_prices.STORES["f2f"][0], "host": ca_prices.STORES["f2f"][1],
         "currency": "CAD", "market": region.CANADA}
BASES = {"usd": "USD", "eur": "EUR"}     # the two moneys the numbers are worked out in

# MTGJSON's promoTypes that name a special foil or print, as the page words them.
FOILS = {
    "surgefoil": "surge foil", "galaxyfoil": "galaxy foil", "silverfoil": "silver foil", "halofoil": "halo foil",
    "textured": "textured foil", "fracturefoil": "fracture foil", "manafoil": "mana foil", "ripplefoil": "ripple foil",
    "raisedfoil": "raised foil", "confettifoil": "confetti foil", "gilded": "gilded foil",
    "doublerainbow": "double rainbow foil", "rainbowfoil": "rainbow foil", "cosmicfoil": "cosmic foil",
    "singularityfoil": "singularity foil", "dragonscalefoil": "dragonscale foil", "facetfoil": "facet foil",
    "stepandcompleat": "step-and-compleat foil", "embossed": "embossed foil", "invisibleink": "invisible ink",
    "gleaminggold": "gleaming gold", "oilslick": "oil slick foil",
}
# ... and the ones that name a look. The first one a card has is used.
STYLES = {
    "headliner": "headliner", "poster": "poster", "japanshowcase": "Japan showcase", "concept": "concept art",
    "silverscroll": "silver scroll", "scroll": "scroll", "doubleexposure": "double exposure", "magnified": "magnified",
    "portrait": "portrait", "dossier": "dossier", "vault": "vault frame", "imagine": "Imagine",
    "sourcematerial": "source material", "godzillaseries": "Godzilla series", "draculaseries": "Dracula series",
    "ravnicacity": "Ravnica city", "boxtopper": "box topper",
}
NEON = {"threecolor": "three-colour", "multicolor": "multicolour"}
FINISHES = ("nonfoil", "foil", "etched")
# One card of a saved pack: [uuid, finish, name, set, number, Scryfall id, label, numbered, copies per pack]
UUID, FINISH, NAME, SET, NUMBER, ID, LABEL, NUM, PER = range(9)


# ---------- small helpers ----------

def plain(text: str) -> str:
    """A name for comparing: lowercase, no accents, no punctuation. "Marvel's Spider-Man"
    and "MARVELS SPIDER MAN" are the same."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    text = text.replace("&", " and ").replace("'", "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def handle_for(title: str) -> str:
    """The address a Shopify store gives a product with this title."""
    return plain(title).replace(" ", "-")


def store_title(pack: dict) -> str:
    """What the store most likely calls a pack."""
    return f"{pack['name']} - {(pack.get('edition') + ' ') if pack.get('edition') else ''}Collector Booster Pack"


def title_matches(title: str, pack: dict) -> bool:
    """Is this store product that pack, and nothing else? The set's whole name has to be
    there with nothing added: a Japanese pack, a box or another set that starts with the
    same words is not it (a missing price beats a wrong one)."""
    got = plain(title).removeprefix("universes beyond ")
    want = plain(pack["name"]) + (" " + plain(pack["edition"]) if pack.get("edition") else "")
    # Face to Face calls Double Masters 2022's collector booster a "VIP Collector Booster".
    return got in (want + " collector booster pack", want + " vip collector booster pack")


def catalogue_from(setlist: dict) -> list[dict]:
    """MTGJSON's SetList to the packs the page shows, newest first. A pack MTGJSON has no
    contents for yet (a set that isn't out) is left out until it has."""
    out = {}
    for s in setlist.get("data") or []:
        code = str(s.get("code") or "").upper()
        if not re.fullmatch(r"[A-Z0-9]{2,6}", code) or s.get("isOnlineOnly"):
            continue
        for p in s.get("sealedProduct") or []:
            if p.get("category") != "booster_pack" or p.get("subtype") != "collector":
                continue
            if SKIP_PRODUCT.search(str(p.get("name") or "")):
                continue
            inside = [str(c.get("code") or "") for c in (p.get("contents") or {}).get("pack") or []
                      if str(c.get("set") or "").upper() == code]
            kind = next((k for k in inside if k in KINDS), None)
            key = f"{code.lower()}-{kind}"
            if not kind or key in out:
                continue
            ids = p.get("identifiers") or {}
            tcg = str(ids.get("tcgplayerProductId") or "")
            out[key] = {"key": key, "set": code, "kind": kind, "name": str(s.get("name") or code),
                        "edition": KINDS[kind], "released": str(p.get("releaseDate") or s.get("releaseDate") or ""),
                        "tcg": tcg if tcg.isdigit() else "", "ub": bool(s.get("isUniversesBeyond"))}
    return sorted(out.values(), key=lambda p: (p["released"], p["key"]), reverse=True)


def reduce_cards(set_json: dict) -> dict[str, dict]:
    """What the page needs of every card in one MTGJSON set file, by MTGJSON's card id."""
    data = set_json.get("data") or {}
    old = str(data.get("releaseDate") or "9999") < "2003-07"     # the old frame was the only frame
    out = {}
    for c in data.get("cards") or []:
        uuid = c.get("uuid")
        if not uuid:
            continue
        name = str(c.get("name") or "")
        if c.get("layout") not in ("split", "aftermath"):
            name = name.split(" // ")[0]       # a two-faced card goes by its front
        out[uuid] = {
            "name": name, "set": str(c.get("setCode") or data.get("code") or "").upper(),
            "number": str(c.get("number") or ""), "id": str((c.get("identifiers") or {}).get("scryfallId") or ""),
            "finishes": [f for f in c.get("finishes") or [] if f in FINISHES],
            "promo": [str(p) for p in c.get("promoTypes") or []], "frame": [str(f) for f in c.get("frameEffects") or []],
            "border": str(c.get("borderColor") or ""), "full": bool(c.get("isFullArt")),
            "language": str(c.get("language") or "English"),
            "retro": not old and str(c.get("frameVersion") or "") in ("1993", "1997"),
        }
    return out


def finish_for(sheet: str, foil: bool, finishes: list[str]) -> str:
    """Which finish of a card a sheet holds. MTGJSON only says "foil" or not, so a foil sheet
    named for etched cards holds the etched ones, and a card that only exists in one shiny
    finish comes in that one."""
    if foil:
        if "etched" in finishes and ("etched" in sheet.lower() or "foil" not in finishes):
            return "etched"
        return "foil" if "foil" in finishes or not finishes else finishes[0]
    if "nonfoil" in finishes or not finishes:
        return "nonfoil"
    return "foil" if "foil" in finishes else "etched"


def label_for(card: dict, finish: str) -> str:
    """A card's version in a few words: "Borderless, surge foil", "Extended art, nonfoil",
    "Numbered, double rainbow foil", "Japanese, borderless, foil"."""
    promo = card.get("promo") or []
    words = []
    if "serialized" in promo:
        words.append("numbered")
    if card.get("language", "English") != "English":      # a Japanese or Klingon card in an English pack
        words.append(card["language"])
    style = next((STYLES[p] for p in STYLES if p in promo), "")
    if not style:
        frame = card.get("frame") or []
        style = ("borderless" if card.get("border") == "borderless" else "showcase" if "showcase" in frame
                 else "extended art" if "extendedart" in frame else "retro frame" if card.get("retro")
                 else "full art" if card.get("full") or "fullart" in frame else "")
    if style:
        words.append(style)
    if finish == "nonfoil":
        words.append("nonfoil")
    elif finish == "etched":
        words.append("etched foil")
    else:
        shiny = next((FOILS[p] for p in FOILS if p in promo), "")
        ink = next((p[7:] for p in promo if p.startswith("neonink") and len(p) > 7), None)
        if "neonink" in promo or ink is not None:
            shiny = f"{NEON.get(ink, ink)} neon ink" if ink else "neon ink"
        if not shiny:      # a foil MTGJSON names that this file doesn't know yet: "sparklefoil"
            shiny = next((p[:-4] + " foil" for p in promo if p.endswith("foil") and len(p) > 4), "foil")
        words.append(shiny)
    text = ", ".join(words)
    return text[:1].upper() + text[1:]


def build_model(booster: dict, find) -> dict:
    """One kind of pack, worked out from MTGJSON's description of it.

    MTGJSON gives the ways a pack can be put together ("boosters", each with a weight and
    how many cards it takes from which sheet) and the sheets (each card's weight on it).
    A card's copies per pack is, over every way: the way's share x cards taken from the
    sheet x the card's share of the sheet. `find` turns a card id into reduce_cards' card.
    """
    ways = [w for w in booster.get("boosters") or [] if (w.get("weight") or 0) > 0]
    total = sum(w["weight"] for w in ways)
    if not total:
        raise ValueError("no pack contents")
    cards, index, sheets, where, unknown = [], {}, [], {}, 0
    for name, s in (booster.get("sheets") or {}).items():
        inside = {u: w for u, w in (s.get("cards") or {}).items() if isinstance(w, (int, float)) and w > 0}
        weight = sum(inside.values())
        if not weight:
            continue
        row = {"fixed": bool(s.get("fixed")), "total": weight, "cards": []}
        for uuid, w in inside.items():
            card = find(uuid)
            if card is None:        # still takes its place on the sheet
                unknown += 1
                continue
            finish = finish_for(name, bool(s.get("foil")), card["finishes"])
            i = index.get((uuid, finish))
            if i is None:
                i = index[(uuid, finish)] = len(cards)
                cards.append([uuid, finish, card["name"], card["set"], card["number"], card["id"],
                              label_for(card, finish), 1 if "serialized" in card["promo"] else 0, 0.0])
            row["cards"].append([i, w])
        where[name] = len(sheets)
        sheets.append(row)
    layouts, size = [], 0.0
    for way in ways:
        share = way["weight"] / total
        takes = []
        for name, count in (way.get("contents") or {}).items():
            if name not in where or not count:
                continue
            sheet = sheets[where[name]]
            takes.append([where[name], count])
            # A fixed sheet goes into the pack whole: a card's weight is its copies.
            size += share * (sheet["total"] if sheet["fixed"] else count)
            for i, w in sheet["cards"]:
                cards[i][PER] += share * (w if sheet["fixed"] else count * w / sheet["total"])
        layouts.append([share, takes])
    for c in cards:
        c[PER] = float(f"{c[PER]:.8g}")
    return {"v": MODEL, "size": round(size, 2), "unknown": unknown, "cards": cards, "layouts": layouts, "sheets": sheets}


def _latest(by_day) -> tuple[float | None, str]:
    """MTGJSON's {"2026-12-13": 4.5} to (the newest price, its day)."""
    if not isinstance(by_day, dict) or not by_day:
        return None, ""
    day = max(by_day)
    value = by_day[day]
    return (float(value), str(day)) if isinstance(value, (int, float)) and value > 0 else (None, "")


def _open(path: Path):
    """A downloaded file, unpacked if it's gzip (it normally is)."""
    with open(path, "rb") as f:
        packed = f.read(2) == b"\x1f\x8b"
    return gzip.open(path, "rb") if packed else open(path, "rb")


def read_prices(path: Path, wanted: set[str]) -> tuple[dict[str, list], str]:
    """The wanted cards' prices out of MTGJSON's AllPricesToday file:
    {card id: [TCGplayer normal, foil, etched (US dollars), Cardmarket normal, foil, etched
    (euros)]} and the day the prices are from. The file is read as a stream: loaded whole
    it would need about 600 MB of memory."""
    import ijson   # only needed here

    out, newest = {}, ""
    with _open(path) as f:
        for uuid, entry in ijson.kvitems(f, "data", use_float=True):
            if uuid not in wanted or not isinstance(entry, dict):
                continue
            paper = entry.get("paper") if isinstance(entry.get("paper"), dict) else {}
            row = []
            for shop in ("tcgplayer", "cardmarket"):
                retail = (paper.get(shop) or {}).get("retail") or {}
                for finish in ("normal", "foil", "etched"):
                    price, day = _latest(retail.get(finish))
                    newest = max(newest, day)
                    row.append(price)
            if any(p is not None for p in row):
                out[uuid] = row
    return out, newest


def price_of(row: list | None, finish: str, base: str, eur_per_usd: float | None) -> tuple[float | None, str, bool]:
    """(a card's price in the base money, whose price it is, is it a rough one).

    "usd" is TCGplayer's price and "eur" is Cardmarket's. When that one has no price for
    the card, the other one's is used, turned into the base money (the page says whose it
    is). Rough: both sell it, at prices ROUGH times apart, which happens when few are sold."""
    if not row:
        return None, "", False
    i = FINISHES.index(finish)
    usd, eur = row[i], row[3 + i]
    if usd and eur and eur_per_usd:
        ratio = usd * eur_per_usd / eur
        rough = ratio > ROUGH or ratio < 1 / ROUGH
        return (usd, "TCGplayer", rough) if base == "usd" else (eur, "Cardmarket", rough)
    if base == "usd":
        if usd:
            return usd, "TCGplayer", False
        return (eur / eur_per_usd, "Cardmarket", False) if eur and eur_per_usd else (None, "", False)
    if eur:
        return eur, "Cardmarket", False
    return (usd * eur_per_usd, "TCGplayer", False) if usd and eur_per_usd else (None, "", False)


def stats(model: dict, prices: dict, base: str, eur_per_usd: float | None) -> tuple[dict, list]:
    """One pack's numbers in one money, and every card's price in it (for spread).

    average: what the cards of a pack are worth together, on average (each card's price x
    its copies per pack). priced: how much of the pack has a price at all (0-1).
    hits: the HITS most expensive cards. numbered: the numbered cards, priced ones first."""
    value = [None] * len(model["cards"])
    hits, numbered = [], []
    average = priced = slots = 0.0
    for i, c in enumerate(model["cards"]):
        if c[PER] <= 0:
            continue
        price, source, rough = price_of(prices.get(c[UUID]), c[FINISH], base, eur_per_usd)
        hit = {"name": c[NAME], "set": c[SET], "number": c[NUMBER], "id": c[ID], "finish": c[FINISH],
               "label": c[LABEL], "price": None if price is None else round(price, 2), "per": c[PER],
               "from": source, "rough": rough}
        if c[NUM]:
            numbered.append(hit)
            continue
        slots += c[PER]
        if price is not None:
            value[i] = price
            average += c[PER] * price
            priced += c[PER]
            hits.append(hit)
    hits.sort(key=lambda h: (-h["price"], h["name"], h["number"]))
    numbered.sort(key=lambda h: (h["price"] is None, -(h["price"] or 0), h["name"], h["number"]))
    return {"average": round(average, 2), "priced": round(priced / slots, 3) if slots else 0.0,
            "hits": hits[:HITS], "numbered": numbered[:NUMBERED], "numbered_count": len(numbered)}, value


def _both(a, b):
    """The worth of two lots of cards together, from the spread of each. Whatever comes to
    the top step or past it stays in the top step."""
    full = np.convolve(a, b)
    if len(full) <= STEPS + 1:
        return full
    out = full[:STEPS + 1].copy()
    out[STEPS] += full[STEPS + 1:].sum()
    return out


def spread(model: dict, value: list, top: float):
    """How likely each worth of one whole pack is. Entry i is the chance that the cards of
    a pack are worth about i x top / STEPS together; the last entry, `top` or more.

    Worked out exactly, not by opening pretend packs: the spread of one card from a sheet,
    added to itself for every card taken from that sheet, added over the sheets, for each
    way a pack is put together. A card's price is shared between the two steps it lies
    between, so the average stays right. Every card is drawn on its own. Numbered and
    unpriced cards count as worth nothing (`value` is stats' list)."""
    step = top / STEPS
    one = []                # per sheet: the spread of one card from it (of all of it, if fixed)
    for sheet in model["sheets"]:
        d = np.zeros(STEPS + 2)
        if sheet["fixed"]:
            cards, total = [(sum((value[i] or 0) * w for i, w in sheet["cards"]), 1.0)], 1.0
        else:
            cards, total = [(value[i] or 0, w) for i, w in sheet["cards"]], sheet["total"]
            d[0] = max(0.0, total - sum(w for _, w in cards))      # cards nobody knows: worth nothing
        for worth, w in cards:
            x = min(worth / step, STEPS)
            i = int(x)
            d[i] += w * (1 - (x - i))
            d[i + 1] += w * (x - i)
        d = np.trim_zeros(d[:STEPS + 1] / total, "b")
        one.append(d if len(d) else np.ones(1))
    several, out = {}, np.zeros(STEPS + 1)
    for share, takes in model["layouts"]:
        pack = np.ones(1)
        for s, count in takes:
            n = 1 if model["sheets"][s]["fixed"] else int(count)
            if (s, n) not in several:
                d = np.ones(1)
                for _ in range(n):
                    d = _both(d, one[s])
                several[(s, n)] = d
            pack = _both(pack, several[(s, n)])
        out[:len(pack)] += share * pack
    return out


def worth(model: dict, value: list, average: float, price: float | None = None) -> tuple[float | None, float | None]:
    """(what the cards of a typical pack are worth together: half the packs hold less and
    half hold more; the chance (0-1) that a pack's cards are worth more than `price`).
    The typical pack is worth less than the average one: a few big cards pull the average up."""
    top = max(3 * average, 1.2 * (price or 0))       # the middle pack is never worth twice the average
    if top <= 0:
        return None, None
    chances, step = spread(model, value, top), top / STEPS
    typical = int(np.searchsorted(np.cumsum(chances), 0.5)) * step
    if not price:
        return round(typical, 2), None
    at = price / step
    j = int(round(at))                               # the step the price is in counts for the part above it
    beat = float(chances[j + 1:].sum() + chances[j] * (j + 0.5 - at))
    return round(typical, 2), min(1.0, max(0.0, beat))


# ---------- fetching ----------

def fetch_gz(url: str):
    """One of MTGJSON's .json.gz files, unpacked and read."""
    resp = requests.get(url, headers={"User-Agent": config.USER_AGENT, "Accept": "*/*"}, timeout=90)
    resp.raise_for_status()
    body = resp.content
    return json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)


def download(url: str, path: Path):
    """A big file straight to disk (never half a file: it's renamed once it's all there)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with requests.get(url, headers={"User-Agent": config.USER_AGENT, "Accept": "*/*"}, timeout=90, stream=True) as resp:
        resp.raise_for_status()
        with open(part, "wb") as f:
            for chunk in resp.iter_content(1 << 16):
                f.write(chunk)
    part.replace(path)


def _read(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def _short_error(e: Exception) -> str:
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return f"The site answered {e.response.status_code}"
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return "Couldn't reach the site"
    return "Couldn't read what the site sent"


class Boosters:
    def __init__(self, online: bool = True, fetch_gz=fetch_gz, download=download, shop=None, clock=time.time,
                 pause: float = 0.15):
        self.online = online
        self.fetch_gz = fetch_gz
        self.download = download
        self.shop = shop                 # made when the store is first asked
        self.clock = clock
        self.pause = pause               # seconds between two MTGJSON files
        self.sleep = time.sleep
        self.lock = threading.RLock()
        self.busy = False
        self.progress = None             # {"step", "done", "total"} while the worker runs
        self.errors: dict[str, str] = {}
        self.tried: dict[str, float] = {}    # step (or pack key) -> when it last failed
        self.want_store = False          # has a Canadian account opened the page?
        self._state = self._cat = self._shop_data = self._sum = None

    # --- files in data/boosters/ ---
    @staticmethod
    def _dir() -> Path:
        return config.DATA_DIR / "boosters"

    def _pack_path(self, key: str) -> Path:
        return self._dir() / "packs" / f"{key}.json"

    def state(self) -> dict:
        """When each thing was last fetched: {"catalogue", "raw", "prices_for", "date",
        "store": times, "built": {pack: time}}."""
        if self._state is None:
            saved = _read(self._dir() / "state.json")
            self._state = saved if isinstance(saved, dict) else {}
            if not isinstance(self._state.get("built"), dict):
                self._state["built"] = {}
        return self._state

    def _save_state(self):
        try:
            _write(self._dir() / "state.json", self.state())
        except OSError:
            pass

    def catalogue(self) -> list[dict]:
        if self._cat is None:
            saved = _read(self._dir() / "catalogue.json")
            self._cat = [p for p in saved if isinstance(p, dict) and p.get("key")] if isinstance(saved, list) else []
        return self._cat

    def store(self) -> dict:
        """{pack: {"handle", "title", "price", "available", "at"} or {"absent": True, "at"}}"""
        if self._shop_data is None:
            saved = _read(self._dir() / "store.json")
            self._shop_data = saved if isinstance(saved, dict) else {}
        return self._shop_data

    def summary(self) -> dict:
        if self._sum is None:
            saved = _read(self._dir() / "summary.json")
            ok = isinstance(saved, dict) and saved.get("v") == MODEL and isinstance(saved.get("packs"), dict)
            self._sum = saved if ok else {"packs": {}}
        return self._sum

    # --- what's due ---
    def _may(self, step: str) -> bool:
        return self.clock() - self.tried.get(step, 0) >= RETRY

    def _fail(self, step: str, e: Exception, words: str | None = None):
        self.tried[step] = self.clock()
        self.errors[words or step] = _short_error(e)

    def _eur_per_usd(self) -> float | None:
        return exchange.convert(1.0, "USD", "EUR")

    def _signature(self) -> list:
        """Everything the saved numbers depend on. A different one: work them out again."""
        st = self.state()
        prices = sorted([k, v["price"]] for k, v in self.store().items() if isinstance(v, dict) and v.get("price"))
        return [MODEL, st.get("prices_for"), sorted([k, v] for k, v in st["built"].items()), prices,
                round(exchange.cad_per("USD") or 0, 3), round(self._eur_per_usd() or 0, 3)]

    def _stale_packs(self) -> list[dict]:
        """Packs to read (again): the ones never read first, newest first."""
        now, built = self.clock(), self.state()["built"]
        recent = date.fromtimestamp(now - NEW_DAYS * 86400).isoformat()     # out since then: a new set
        out = []
        for p in self.catalogue():
            at = built.get(p["key"])
            every = PACK_EVERY_NEW if p.get("released", "") >= recent else PACK_EVERY
            if (at is None or now - at > every) and self._may(p["key"]):
                out.append(p)
        return sorted(out, key=lambda p: built.get(p["key"]) is not None)

    def _due(self, now: bool) -> bool:
        st, t = self.state(), self.clock()
        if not self._may("work"):       # something went wrong that this file didn't expect: wait
            return False
        if (not self.catalogue() or t - st.get("catalogue", 0) > CATALOGUE_EVERY) and self._may("catalogue"):
            return True
        if not self.catalogue():
            return False
        if self.want_store and t - st.get("store", 0) > (STORE_NOW if now else STORE_EVERY) and self._may("store"):
            return True
        if self._stale_packs():
            return True
        if not st["built"]:
            return False
        if (t - st.get("raw", 0) > PRICES_EVERY or st.get("prices_for") is None) and self._may("prices"):
            return True
        return (st.get("prices_for") is not None and self._may("numbers")
                and self.summary().get("sig") != self._signature())

    def refresh(self, now: bool = False, store: bool = False, wait: bool = False):
        """Fetch what's old, in the background (wait=True: before returning). `now` is the
        Refresh button; `store`: a Canadian account is looking, so pack prices are wanted."""
        if not self.online:
            return
        with self.lock:
            self.want_store = self.want_store or store
            if self.busy or not self._due(now):
                return
            self.busy = True
            self.progress = {"step": "start", "done": 0, "total": 0}
        if wait:
            self._work(now)
        else:
            threading.Thread(target=self._work, args=(now,), daemon=True, name="boosters").start()

    # --- the worker ---
    def _step(self, step: str, done: int = 0, total: int = 0):
        with self.lock:
            self.progress = {"step": step, "done": done, "total": total}

    def _work(self, now: bool):
        try:
            self._do_catalogue()
            if self.want_store:
                self._do_store(now)
            self._do_packs()
            self._do_prices()
            self._do_summary()
        except Exception as e:      # never leave the page saying "working" for ever
            self._fail("work", e, "numbers")
        finally:
            with self.lock:
                self.busy, self.progress = False, None

    def _do_catalogue(self):
        st = self.state()
        if (self.catalogue() and self.clock() - st.get("catalogue", 0) <= CATALOGUE_EVERY) or not self._may("catalogue"):
            return
        self._step("catalogue")
        try:
            packs = catalogue_from(self.fetch_gz(MTGJSON + "/SetList.json.gz"))
            if not packs:
                raise ValueError("no packs in the list")
            _write(self._dir() / "catalogue.json", packs)
        except Exception as e:
            return self._fail("catalogue", e)
        with self.lock:
            self._cat = packs
            st["catalogue"] = self.clock()
            self.errors.pop("catalogue", None)
            self._save_state()

    def _store_one(self, pack: dict, old: dict | None) -> dict | None:
        """The store's price of one pack, {"absent": True} if it doesn't list it, None if
        the store didn't answer."""
        host, t = STORE["host"], self.clock()
        guess = handle_for(store_title(pack))
        handles = [(old or {}).get("handle"), guess, "universes-beyond-" + guess]
        seen = set()
        for handle in [h for h in handles if h and not (h in seen or seen.add(h))]:
            page = self.shop.page(host, handle)
            if page is None:
                return None
            found = self._priced(page, pack, handle, t)
            if found:
                return found
        results = self.shop.search(host, store_title(pack).replace(" - ", " "))
        if results is None:
            return None
        for r in results:
            handle = str(r.get("handle") or "")
            if handle and handle not in seen and title_matches(str(r.get("title") or ""), pack):
                page = self.shop.page(host, handle)
                if page is None:
                    return None
                found = self._priced(page, pack, handle, t)
                if found:
                    return found
        return {"absent": True, "at": t}

    @staticmethod
    def _priced(page: dict, pack: dict, handle: str, t: float) -> dict | None:
        if not page or not title_matches(page.get("title", ""), pack):
            return None
        variants = [v for v in page.get("variants") or [] if v.get("price")]
        if not variants:
            return None
        best = min(variants, key=lambda v: (not v["available"], v["price"]))
        return {"handle": handle, "title": page["title"], "price": round(best["price"], 2),
                "available": bool(best["available"]), "at": t}

    def _do_store(self, now: bool):
        st, saved = self.state(), self.store()
        if self.clock() - st.get("store", 0) <= (STORE_NOW if now else STORE_EVERY) or not self._may("store"):
            return
        if self.shop is None:
            self.shop = ca_prices.Shop()
        packs, silent = self.catalogue(), 0
        for n, pack in enumerate(packs):
            old = saved.get(pack["key"]) if isinstance(saved.get(pack["key"]), dict) else None
            if old and old.get("absent") and self.clock() - old.get("at", 0) < ABSENT_EVERY:
                continue
            self._step("store", n, len(packs))
            got = self._store_one(pack, old)
            if got is None:
                silent += 1
                if silent >= 3:      # the store isn't answering: keep the prices we have
                    self._fail("store", requests.ConnectionError(), STORE["name"])
                    break
                continue
            silent = 0
            with self.lock:
                saved[pack["key"]] = got
        else:
            st["store"] = self.clock()
            self.errors.pop(STORE["name"], None)
        with self.lock:
            try:
                _write(self._dir() / "store.json", saved)
            except OSError:
                pass
            self._save_state()

    def _set(self, code: str, memo: dict) -> dict:
        """One MTGJSON set file, fetched once per run: its cards and its packs."""
        if code not in memo:
            if memo and self.pause:
                self.sleep(self.pause)
            js = self.fetch_gz(f"{MTGJSON}/{code}.json.gz")
            data = js.get("data") if isinstance(js, dict) else None
            if not isinstance(data, dict):
                raise ValueError("not a set file")
            boosters = data.get("booster") if isinstance(data.get("booster"), dict) else {}
            memo[code] = {"cards": reduce_cards(js), "boosters": {k: v for k, v in boosters.items() if k in KINDS}}
        return memo[code]

    def _build(self, pack: dict, memo: dict) -> dict:
        booster = self._set(pack["set"], memo)["boosters"].get(pack["kind"])
        if not isinstance(booster, dict):
            raise ValueError("no pack contents")
        codes = [pack["set"]] + [str(c).upper() for c in booster.get("sourceSetCodes") or []]
        sources = [self._set(c, memo)["cards"] for c in dict.fromkeys(codes) if re.fullmatch(r"[A-Z0-9]{2,6}", c)]
        model = build_model(booster, lambda uuid: next((s[uuid] for s in sources if uuid in s), None))
        return model | {"key": pack["key"], "built": self.clock()}

    def _do_packs(self):
        todo = self._stale_packs()
        if not todo:
            return
        st, memo, failed = self.state(), {}, 0
        first = not st["built"]
        for n, pack in enumerate(todo):
            self._step("packs", n, len(todo))
            try:
                model = self._build(pack, memo)
                _write(self._pack_path(pack["key"]), model)
            except Exception as e:
                self._fail(pack["key"], e, "pack contents")
                failed += 1
                if failed >= 3:     # MTGJSON isn't answering: go on with what's here
                    break
                continue
            failed = 0
            with self.lock:
                st["built"][pack["key"]] = model["built"]
                self.errors.pop("pack contents", None)
                self._save_state()
            if first and n + 1 == FIRST and len(todo) > FIRST:
                # The first time: show the newest packs now, the rest when they're read.
                self._do_prices()
                self._do_summary()

    def _do_prices(self):
        st = self.state()
        raw = self._dir() / "AllPricesToday.json.gz"
        if not st["built"]:
            return
        if (not raw.exists() or self.clock() - st.get("raw", 0) > PRICES_EVERY) and self._may("prices"):
            self._step("prices")
            try:
                self.download(MTGJSON + "/AllPricesToday.json.gz", raw)
                with self.lock:
                    st["raw"] = self.clock()
                    self._save_state()
            except Exception as e:
                self._fail("prices", e, "card prices")
        if not raw.exists():
            return
        made_for = [st.get("raw", 0), len(st["built"]), max(st["built"].values())]
        if st.get("prices_for") == made_for and (self._dir() / "prices.json").exists():
            return
        self._step("prices")
        wanted = set()
        for key in list(st["built"]):
            model = _read(self._pack_path(key)) or {}
            wanted.update(c[UUID] for c in model.get("cards") or [])
        try:
            cards, day = read_prices(raw, wanted)
            if not cards:
                raise ValueError("no prices in the file")
            _write(self._dir() / "prices.json", {"date": day, "cards": cards})
        except Exception as e:
            self._fail("prices", e, "card prices")
            try:
                raw.unlink()     # a damaged download: fetch it again after a while
            except OSError:
                pass
            with self.lock:
                st["raw"] = 0
                self._save_state()
            return
        with self.lock:
            st["prices_for"], st["date"] = made_for, day
            self.errors.pop("card prices", None)
            self._save_state()

    def _do_summary(self):
        st = self.state()
        if not st["built"] or st.get("prices_for") is None or self.summary().get("sig") == self._signature():
            return
        prices = (_read(self._dir() / "prices.json") or {}).get("cards")
        if not isinstance(prices, dict) or not prices:
            self.tried["numbers"] = self.clock()      # the prices file is gone: don't spin
            with self.lock:
                st["prices_for"] = None               # ... and read the prices again next time
            return
        self._step("numbers")
        eur_per_usd, store, packs = self._eur_per_usd(), self.store(), {}
        for key in list(st["built"]):
            model = _read(self._pack_path(key))
            if not isinstance(model, dict) or model.get("v") != MODEL:
                with self.lock:
                    st["built"].pop(key, None)       # gone or from an older version: read it again
                continue
            entry = {"size": model["size"]}
            for base in BASES:
                entry[base], value = stats(model, prices, base, eur_per_usd)
                # The store's pack price is only shown beside TCGplayer's card prices (Canada).
                price = (store.get(key) or {}).get("price") if base == "usd" else None
                above = exchange.convert(price, STORE["currency"], BASES[base]) if price else None
                entry[base]["typical"], chance = worth(model, value, entry[base]["average"], above)
                if chance is not None:
                    entry["beat"] = {"price": price, "chance": round(chance, 4)}
            packs[key] = entry
        summary = {"v": MODEL, "sig": self._signature(), "at": self.clock(), "date": st.get("date", ""), "packs": packs}
        try:
            _write(self._dir() / "summary.json", summary)
        except OSError:
            pass
        with self.lock:
            self._sum = summary
            self.errors.pop("numbers", None)
            self._save_state()

    # --- the page ---
    def _pack(self, p: dict, place: dict, full: bool) -> dict:
        base = "eur" if place.get("market") == region.CARDMARKET else "usd"
        usual = "Cardmarket" if base == "eur" else "TCGplayer"
        money = place.get("currency") or "CAD"

        def conv(amount, source):
            value = exchange.convert(amount, source, money)
            return None if value is None else round(value, 2)

        def card(h):
            return {"name": h["name"], "set": h["set"], "number": h["number"], "id": h["id"], "finish": h["finish"],
                    "label": h["label"], "price": conv(h["price"], BASES[base]),
                    "odds": round(1 / h["per"], 2) if h["per"] > 0 else None, "rough": bool(h.get("rough")),
                    # Whose price, when it isn't the one this account's prices come from.
                    "from": h.get("from") if h.get("from") != usual else ""}

        item = {"key": p["key"], "set": p["set"], "name": p["name"], "edition": p.get("edition", ""),
                "released": p.get("released", ""), "ub": bool(p.get("ub")), "ready": False, "links": {}}
        words = f"{p['name']} {p.get('edition') or ''} Collector Booster".replace("  ", " ")
        if place.get("market") == region.CARDMARKET:
            item["links"]["Cardmarket"] = "https://www.cardmarket.com/en/Magic/Products/Search?searchString=" + quote(words)
        elif p.get("tcg"):
            item["links"]["TCGplayer"] = f"https://www.tcgplayer.com/product/{p['tcg']}"
        sold = None
        if place.get("market") == STORE["market"]:
            sold = self.store().get(p["key"])
            if isinstance(sold, dict) and sold.get("price"):
                item["store"] = {"price": conv(sold["price"], STORE["currency"]), "available": bool(sold.get("available")),
                                 "url": f"{STORE['host']}/products/{sold['handle']}"}
            elif isinstance(sold, dict) and sold.get("absent"):
                item["store"] = {"absent": True}
        s = self.summary()["packs"].get(p["key"]) or {}
        b = s.get(base)
        if not b:
            return item
        hits = [card(h) for h in b["hits"]]
        if not full:        # one of each card: five Traveling Chocobos would hide the rest
            versions, best = {}, []
            for h in hits:
                versions[h["name"]] = versions.get(h["name"], 0) + 1
                if versions[h["name"]] == 1:
                    best.append(h)
            hits = [h | {"more": versions[h["name"]] - 1} for h in best[:TOP]]
        item |= {"ready": True, "size": s.get("size"), "average": conv(b["average"], BASES[base]),
                 "typical": conv(b.get("typical"), BASES[base]), "priced": b["priced"],
                 "hits": hits, "numbered": [card(h) for h in b["numbered"]][:None if full else 3],
                 "numbered_count": b["numbered_count"]}
        beat = s.get("beat")
        if beat and isinstance(sold, dict) and sold.get("price") == beat.get("price"):
            item["beat"] = beat["chance"]
        return item

    def snapshot(self, place: dict) -> dict:
        """Everything the page shows, in the money of the account that's looking."""
        with self.lock:
            canada = place.get("market") == STORE["market"]
            europe = place.get("market") == region.CARDMARKET
            st = self.state()
            return {
                "packs": [self._pack(p, place, False) for p in self.catalogue()],
                "currency": place.get("currency") or "CAD",
                "prices": {"date": self.summary().get("date") or "", "from": "Cardmarket" if europe else "TCGplayer",
                           "estimate": canada},
                "store": {"name": STORE["name"], "url": STORE["host"], "updated": st.get("store")} if canada else None,
                "building": dict(self.progress) if self.busy and self.progress else None,
                "online": self.online, "errors": dict(self.errors), "updated": self.summary().get("at"),
            }

    def pack(self, key: str, place: dict) -> dict | None:
        """One pack with all its top cards."""
        with self.lock:
            p = next((p for p in self.catalogue() if p["key"] == key), None)
            return self._pack(p, place, True) if p else None


def add_boosters_routes(app, scanner, web_dir, boosters: Boosters | None = None):
    # --offline (no Scryfall prices) also means nothing is fetched here; saved numbers still show.
    # The Boosters object lives in app.extensions["boosters"] so tests can swap in a fake internet.
    app.extensions["boosters"] = boosters or Boosters(online=getattr(scanner, "live", None) is not None)

    @app.get("/boosters")
    def boosters_page():
        return send_from_directory(web_dir, "boosters.html")

    @app.get("/api/boosters")
    def boosters_list():
        b, place = app.extensions["boosters"], region.current()
        b.refresh(now=request.args.get("refresh") == "1", store=place["market"] == STORE["market"])
        return jsonify(b.snapshot(place))

    @app.get("/api/boosters/<key>")
    def boosters_pack(key):
        pack = app.extensions["boosters"].pack(key, region.current())
        if pack is None:
            return jsonify({"error": "No such pack"}), 404
        return jsonify(pack)
