"""Combos in a deck (the Combos panel in the Decks page's deck builder).

Commander Spellbook keeps a list of every known Commander combo. Given a deck it answers
which combos the deck already holds, and which ones are a single card short. This module
asks it (webui/combos.js shows the answer and marks the missing cards you already own),
keeps each deck's answer in data/combos/ for a week, and uses the old copy when
Commander Spellbook can't be reached.

    POST /api/decks/combos {commanders: [names], cards: [names]}
"""

import hashlib
import json
import time
from pathlib import Path

import requests
from flask import jsonify, request

from . import config
from .card_facts import name_key
from .decks import write_json

API = "https://backend.commanderspellbook.com/find-my-combos"
SITE = "https://commanderspellbook.com/combo/{id}"
TTL = 7 * 24 * 3600
MAX_NAMES = 400
MAX_ALMOST = 60
KEPT_FILES = 300


def cache_dir() -> Path:
    return config.DATA_DIR / "combos"


def deck_key(commanders: list[str], cards: list[str]) -> str:
    text = "|".join(sorted(name_key(n) for n in commanders)) + "//" + "|".join(sorted(name_key(n) for n in cards))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:24]


def compact(combo: dict, have: set[str]) -> dict:
    """The parts of one Commander Spellbook combo the panel shows."""
    cards = [u["card"]["name"] for u in combo.get("uses") or [] if (u.get("card") or {}).get("name")]
    anything = []   # "any card that does X", not one named card
    for r in combo.get("requires") or []:
        name = (r.get("template") or {}).get("name")
        if name:
            anything.append(name if (r.get("quantity") or 1) == 1 else f"{r['quantity']} x {name}")
    makes = [p["feature"]["name"] for p in combo.get("produces") or [] if (p.get("feature") or {}).get("name")]
    before = [str(combo.get(k) or "").strip() for k in ("easyPrerequisites", "notablePrerequisites")]
    return {"id": str(combo.get("id") or ""), "cards": cards,
            "missing": [n for n in cards if name_key(n) not in have],
            "also": anything, "makes": makes[:8], "steps": str(combo.get("description") or "").strip(),
            "before": "\n".join(b for b in before if b), "mana": str(combo.get("manaNeeded") or "").strip(),
            "pop": combo.get("popularity") or 0}


def ask_spellbook(commanders: list[str], cards: list[str]) -> dict:
    """Commander Spellbook's own answer for a deck (its "results")."""
    r = requests.post(API, timeout=25, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                      json={"commanders": [{"card": n} for n in commanders], "main": [{"card": n} for n in cards]})
    r.raise_for_status()
    return (r.json() or {}).get("results") or {}


def sort_out(res: dict, commanders: list[str], cards: list[str]) -> dict:
    """The combos in the deck, and the ones exactly one named card short, most played first."""
    have = {name_key(n) for n in commanders + cards}
    included = [compact(c, have) for c in res.get("included") or []]
    almost = [compact(c, have) for c in res.get("almostIncluded") or []]
    almost = [c for c in almost if len(c["missing"]) == 1]
    by_pop = lambda c: -c["pop"]   # noqa: E731
    return {"included": sorted(included, key=by_pop), "almost": sorted(almost, key=by_pop)[:MAX_ALMOST]}


def _tidy(folder: Path):
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for old in files[:-KEPT_FILES]:
        try:
            old.unlink()
        except OSError:
            pass


def combos(commanders: list[str], cards: list[str], online: bool = True, ask=None) -> dict:
    """{"source": "spellbook" | "saved" | "none", "included": [...], "almost": [...]}"""
    path = cache_dir() / f"{deck_key(commanders, cards)}.json"
    saved = None
    try:
        saved = json.loads(path.read_text("utf-8"))
        if not isinstance(saved, dict) or not isinstance(saved.get("included"), list):
            saved = None
    except (OSError, ValueError):
        pass
    if saved and time.time() - saved.get("at", 0) < TTL:
        return {**saved, "source": "spellbook"}
    if online:
        try:
            out = {**sort_out((ask or ask_spellbook)(commanders, cards), commanders, cards), "at": time.time()}
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, out)
            _tidy(path.parent)
            return {**out, "source": "spellbook"}
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OSError):
            pass
    if saved:
        return {**saved, "source": "saved"}
    return {"source": "none", "included": [], "almost": [],
            "error": "Couldn't reach Commander Spellbook just now. Try again in a bit."}


def _names(value) -> list[str]:
    out, seen = [], set()
    for n in value if isinstance(value, list) else []:
        n = str(n or "").strip()[:150]
        if n and name_key(n) not in seen:
            seen.add(name_key(n))
            out.append(n)
    return out[:MAX_NAMES]


def add_combo_routes(app, scanner):
    @app.post("/api/decks/combos")
    def decks_combos():
        js = request.get_json(force=True, silent=True) or {}
        commanders, cards = _names(js.get("commanders"))[:3], _names(js.get("cards"))
        if len(commanders) + len(cards) < 2:
            return jsonify({"source": "none", "included": [], "almost": [], "error": "Add some cards first"}), 400
        out = combos(commanders, cards, online=getattr(scanner, "live", None) is not None)
        out = {k: v for k, v in out.items() if k != "at"}
        out["site"] = SITE
        return jsonify(out)
