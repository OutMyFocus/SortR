"""Which printings of a card look special: borderless, showcase, full art, extended art.

cards.db says which set a printing is from, not how it looks. That comes from Scryfall's
"Default Cards" file (every printing, about 56 MB), read once a week in the background
like the card list (vault.py) and boiled down to data/looks.json: only the printings that
aren't the plain one, by card name. Finding nicer copies for your decks (deck_finds.py)
goes by it. Without the file, foil and price still tell.
"""

import json
import threading
import time
from pathlib import Path

import requests

from . import carddb, config
from .card_facts import name_key

BULK_API = "https://api.scryfall.com/bulk-data/default-cards"
PLAIN, EXTENDED, SPECIAL = 0, 1, 2
FEWEST = 1000            # fewer special printings than this: the download was cut short

_lock = threading.Lock()
_kept: dict = {"key": None, "cards": {}}


def look_of(js: dict) -> int:
    """How special one Scryfall card looks: PLAIN, EXTENDED (extended art, etched) or SPECIAL
    (borderless, showcase, full art, a masterpiece)."""
    effects = js.get("frame_effects") or []
    if (js.get("border_color") == "borderless" or js.get("full_art") or js.get("textless")
            or "showcase" in effects or "fullart" in effects
            or js.get("set_type") == "masterpiece" or js.get("set") == "sld"):
        return SPECIAL
    return EXTENDED if "extendedart" in effects or "etched" in effects else PLAIN


def looks_file() -> Path:
    return config.DATA_DIR / "looks.json"


def mtime() -> float | None:
    try:
        return looks_file().stat().st_mtime
    except OSError:
        return None


def build(src: Path) -> int:
    """Turn a Scryfall Default Cards file into looks.json. Returns how many it lists."""
    cards: dict[str, dict[str, int]] = {}
    n = 0
    for js in carddb._cards_in(src):
        if js.get("digital") or js.get("layout") in carddb.SKIP_LAYOUTS or not js.get("id"):
            continue
        look = look_of(js)
        if look:
            cards.setdefault(name_key(js.get("name")), {})[js["id"]] = look
            n += 1
    if n < FEWEST:
        raise RuntimeError(f"Only {n} special printings found in the download, so the list is kept as it was")
    path = looks_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"built": time.strftime("%Y-%m-%dT%H:%M:%S"), "cards": cards},
                              separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return n


def download(progress=None) -> int:
    headers = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
    r = requests.get(BULK_API, headers=headers, timeout=20)
    r.raise_for_status()
    meta = r.json()
    url = meta.get("jsonl_download_uri") or meta["download_uri"]
    src = config.DATA_DIR / (".looks-cards.jsonl.gz" if url.endswith(".gz") else ".looks-cards.json")
    src.parent.mkdir(parents=True, exist_ok=True)
    try:
        if progress:
            progress("Downloading which printings have special art")
        with requests.get(url, headers=headers, timeout=60, stream=True) as r:
            r.raise_for_status()
            with src.open("wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        return build(src)
    finally:
        src.unlink(missing_ok=True)


def special(name) -> dict[str, int]:
    """{printing id: look} of this card's special printings. Don't change the answer."""
    key = (str(looks_file()), mtime())
    with _lock:
        if _kept["key"] != key:
            cards = {}
            if key[1] is not None:
                try:
                    cards = json.loads(looks_file().read_text(encoding="utf-8")).get("cards") or {}
                except (OSError, ValueError, AttributeError):
                    cards = {}
            _kept.update(key=key, cards=cards)
        return _kept["cards"].get(name_key(name)) or {}
