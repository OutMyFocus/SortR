"""The tokens a deck makes (the Tokens tab of an open deck on the Decks page).

Scryfall lists, with each card, the tokens that card makes. This module asks it about every
card in a deck and puts the same token from different cards together (a 1/1 Goblin is one
token, whichever of the deck's cards makes it), with the cards that make it. Emblems and the
marker cards some cards go with (City's Blessing, the Monarch) come after the tokens. Each
deck's answer is kept in data/deck_tokens/ for a week, and the old copy is used when
Scryfall can't be reached.

    POST /api/decks/tokens {text: the decklist}
"""

import hashlib
import json
import re
import time
from pathlib import Path

from flask import jsonify, request

from . import accounts, config
from .decks import EXTRA_SECTIONS, name_key, parse, write_json
from .library import qty, read_rows

TTL = 7 * 24 * 3600
PART_TTL = 3600         # an answer with cards or tokens Scryfall didn't give is asked again sooner
KEPT_FILES = 300
LAYOUTS = {"token", "double_faced_token", "emblem"}
_MARKER = ("Card", "Emblem", "Dungeon")     # the type lines of what isn't a token but sits beside the deck
_MAKES = re.compile(r"[^.\n]*\bcreates?\b[^.\n]*\btokens?\b[^.\n]*", re.I)
# "Whenever you create or sacrifice a token, ...": it waits for a token, it doesn't make one.
_WAITS = re.compile(r"\b(?:when|whenever|if) [^,.\n]*\bcreates?\b[^,.\n]*,?", re.I)


def cache_dir() -> Path:
    return config.DATA_DIR / "deck_tokens"


def deck_cards(text: str) -> list[str]:
    """The front-face names of the cards in a decklist, once each (not its Maybeboard or Tokens)."""
    names = {}
    for row in parse(text):
        if row["section"] not in EXTRA_SECTIONS:
            names.setdefault(name_key(row["name"]), row["name"].split(" // ")[0].strip())
    return list(names.values())


def deck_key(names: list[str]) -> str:
    return hashlib.sha1("|".join(sorted(name_key(n) for n in names)).encode("utf-8")).hexdigest()[:24]


def looks(js: dict) -> list[tuple]:
    """What tells one token from another, for each face: two Zombies are the same token when
    their size, colors and rules are, whatever set they were printed in."""
    out = []
    for face in js.get("card_faces") or [js]:
        colors = face.get("colors") if face.get("colors") is not None else js.get("colors")
        out.append((str(face.get("name") or "").lower(), str(face.get("type_line") or "").lower(),
                    face.get("power"), face.get("toughness"), "".join(sorted(colors or [])),
                    str(face.get("oracle_text") or "").strip()))
    return out


def _parts(js: dict) -> list[dict]:
    """The tokens (and emblems and markers) Scryfall lists with a card."""
    return [p for p in js.get("all_parts") or [] if p.get("id") and p["id"] != js.get("id")
            and (p.get("component") == "token" or str(p.get("type_line") or "").startswith(_MARKER))]


def _text(js: dict) -> str:
    return js.get("oracle_text") or "\n".join(f.get("oracle_text") or "" for f in js.get("card_faces") or [])


def _makes(text: str) -> str:
    """The sentence of a card's text that makes a token ("" when none does)."""
    return next((m.group(0).strip() for m in _MAKES.finditer(text) if _MAKES.search(_WAITS.sub("", m.group(0)))), "")


def _details(ids: list[str], live) -> dict[str, dict]:
    try:
        live.fetch_many(ids)
    except RuntimeError:     # Scryfall stopped part way: use what came
        pass
    return {i: js for i in ids if (js := live._cached(i))}


def look_up(names: list[str], live) -> dict | None:
    """What the deck makes, or None when Scryfall couldn't be asked."""
    cards = live.by_names(names)
    if not cards:
        return None
    makers = [(cards[n.lower()], _parts(cards[n.lower()])) for n in names if n.lower() in cards]
    known = _details(list(dict.fromkeys(p["id"] for _, parts in makers for p in parts)), live)
    found: dict[tuple, dict] = {}
    others = []
    for js, parts in makers:
        made = False
        for p in parts:
            token = known.get(p["id"])
            if token and token.get("layout") not in LAYOUTS:
                continue
            type_line = str((token or p).get("type_line") or "")
            marker = type_line.startswith(_MARKER)
            made = made or not marker
            # (Without its details, tokens of one name and type count as the same.)
            key = tuple(looks(token)) if token else (p.get("name"), type_line)
            t = found.setdefault(key, {
                "id": p["id"], "name": str((token or p).get("name") or ""), "type": type_line, "marker": marker,
                "pt": f"{token['power']}/{token['toughness']}" if token and token.get("power") is not None else "",
                "text": _text(token) if token else "", "colors": "".join((token or {}).get("colors") or []),
                "looks": [list(x) for x in looks(token)] if token else [], "by": []})
            if js["name"] not in t["by"]:
                t["by"].append(js["name"])
        if not made and (line := _makes(_text(js))):
            others.append({"name": js["name"], "text": line})
    tokens = sorted(found.values(), key=lambda t: (t["marker"], -len(t["by"]), t["name"]))
    whole = len(makers) == len(names) and all(p["id"] in known for _, parts in makers for p in parts)
    return {"tokens": tokens, "others": others, "whole": whole}


def _tidy(folder: Path):
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for old in files[:-KEPT_FILES]:
        try:
            old.unlink()
        except OSError:
            pass


def tokens(names: list[str], live) -> dict:
    """{"source": "scryfall" | "saved" | "none", "tokens": [...], "others": [...]}"""
    path = cache_dir() / f"{deck_key(names)}.json"
    saved = None
    try:
        saved = json.loads(path.read_text("utf-8"))
        if not isinstance(saved, dict) or not isinstance(saved.get("tokens"), list):
            saved = None
    except (OSError, ValueError):
        pass
    if saved and time.time() - saved.get("at", 0) < (TTL if saved.get("whole") else PART_TTL):
        return {**saved, "source": "scryfall"}
    out = look_up(names, live) if live is not None else None
    if out and (out["whole"] or not (saved and saved.get("whole"))):
        out["at"] = time.time()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, out)
            _tidy(path.parent)
        except OSError:
            pass
        return {**out, "source": "scryfall"}
    if saved:
        return {**saved, "source": "saved"}
    return {"source": "none", "tokens": [], "others": [],
            "error": "Couldn't reach Scryfall just now, so the tokens can't be shown. Try again in a bit."}


def count_owned(found: list[dict], rows: list[dict], live) -> dict[str, int]:
    """{token id: how many of it are in the collection}. A two-sided token counts for each side."""
    names = {x[0] for t in found for x in t["looks"]}
    mine: dict[str, int] = {}
    for r in rows:
        if r.get("Scryfall ID") and {n.strip().lower() for n in str(r.get("Name") or "").split(" // ")} & names:
            mine[r["Scryfall ID"]] = mine.get(r["Scryfall ID"], 0) + qty(r)
    if not mine or live is None:
        return {}
    have: dict[str, int] = {}
    for card_id, js in _details(list(mine), live).items():
        if js.get("layout") not in LAYOUTS:
            continue
        sides = looks(js)
        for t in found:
            if any(tuple(x) in sides for x in t["looks"]):
                have[t["id"]] = have.get(t["id"], 0) + mine[card_id]
    return have


def add_deck_token_routes(app, scanner):
    @app.post("/api/decks/tokens")
    def decks_tokens():
        js = request.get_json(force=True, silent=True)
        names = deck_cards(str(js.get("text") or "")) if isinstance(js, dict) else []
        if not names:
            return jsonify({"source": "none", "tokens": [], "others": [], "error": "Add some cards first"}), 400
        live = getattr(scanner, "live", None)
        out = tokens(names, live)
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        have = count_owned(out["tokens"], rows, live)
        shown = [{**{k: v for k, v in t.items() if k != "looks"}, "have": have.get(t["id"], 0)} for t in out["tokens"]]
        return jsonify({"source": out["source"], "tokens": shown, "others": out["others"], "error": out.get("error", "")})
