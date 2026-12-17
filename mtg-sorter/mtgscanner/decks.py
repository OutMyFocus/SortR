"""Deck checker: paste a decklist and see which cards you already own, which you're
missing, and what the missing ones would cost (the Decks page, /decks).

Decklists can come from almost anywhere: "4 Lightning Bolt", "4x Lightning Bolt",
"1 Sol Ring (C21) 263", Moxfield's "*F*" foil marks, "SB: 2 Duress", and section lines
like "Sideboard" or "Commander". Decks you save are kept in data/decks.json.
"""

import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

from flask import jsonify, request, send_from_directory

from . import accounts
from .ca_prices import BASICS
from .database import Card
from .files import keep_damaged
from .library import holdings, qty, read_rows
from .live import card_from_scryfall
from .sorting import card_price

SECTIONS = {"deck": "Main deck", "main": "Main deck", "maindeck": "Main deck", "mainboard": "Main deck",
            "sideboard": "Sideboard", "side": "Sideboard", "sb": "Sideboard", "commander": "Commander",
            "commanders": "Commander", "companion": "Companion", "maybeboard": "Maybeboard",
            "maybe": "Maybeboard", "considering": "Maybeboard", "tokens": "Tokens"}
_QTY = re.compile(r"^(\d{1,3})\s*[xX]?\s+(.+)$")
_TAIL = [re.compile(p) for p in (
    r"\s+\*[A-Za-z]+\*", r"\s+#\S.*$", r"\s+\^[^^]*\^", r"\s+\[[^\]]*\]", r"\s+\([A-Za-z0-9]{2,6}\)(\s+\S+)?\s*$",
    r"\s+<[^>]*>")]
MAX_LINES = 500
# Sections that aren't part of the deck you play: shown, but not counted, priced or bought.
EXTRA_SECTIONS = {"Maybeboard", "Tokens"}


def name_key(name: str) -> str:
    """Front face, lowercase: how a decklist name is matched to your cards."""
    return name.split(" // ")[0].split("/")[0].strip().lower()


def parse(text: str) -> list[dict]:
    """[{name, qty, section}], with repeated cards added together."""
    found: dict[tuple, dict] = {}
    section = "Main deck"
    about = False    # under Arena's "About" title: its "Name ..." line is the deck's name, not a card
    for raw in str(text or "").splitlines()[:MAX_LINES]:
        line = raw.strip()
        if not line or line.startswith(("//", "#")):
            if line.lower().lstrip("/# ").rstrip(":") in SECTIONS:
                section = SECTIONS[line.lower().lstrip("/# ").rstrip(":")]
            about = about and bool(line)
            continue
        bare = line.rstrip(":").strip().lower()
        if bare == "about" or (about and bare.startswith("name ")):
            about = True
            continue
        about = False
        if bare in SECTIONS or (line.endswith(":") and " " not in bare):
            section = SECTIONS.get(bare, line.rstrip(":").strip().title())
            continue
        line_section = section
        if line.upper().startswith("SB:"):
            line, line_section = line[3:].strip(), "Sideboard"
        m = _QTY.match(line)
        qty, name = (int(m.group(1)), m.group(2)) if m else (1, line)
        for pattern in _TAIL:
            name = pattern.sub("", name)
        name = name.strip()
        if not name or qty < 1:
            continue
        key = (line_section, name_key(name))
        if key in found:
            found[key]["qty"] += qty
        else:
            found[key] = {"name": name, "qty": qty, "section": line_section}
    return list(found.values())


def _cheapest_known(matcher, name: str, vault, live) -> tuple[Card | None, float | None]:
    best, best_price = None, None
    for card in matcher.printings(name) if matcher else []:
        price = card_price(card, False, vault, live)[0]
        if best is None or (price is not None and (best_price is None or price < best_price)):
            best, best_price = card, price
    return best, best_price


def check(text: str, rows: list[dict], matcher, vault=None, live=None) -> dict:
    """Compare a decklist with the collection."""
    wanted = parse(text)
    owned: dict[str, list[dict]] = {}
    for item in holdings(rows, matcher, vault, live):
        owned.setdefault(name_key(item["name"]), []).append(item)
    # Cards needed in several sections (main and sideboard) share the copies you own.
    left = {k: sum(i["qty"] for i in v) for k, v in owned.items()}
    lookups = {}
    short = [w["name"] for w in wanted if left.get(name_key(w["name"]), 0) < w["qty"]
             and w["section"] not in EXTRA_SECTIONS and name_key(w["name"]) not in BASICS]
    if live and short:
        lookups = live.by_names(short)
    lines = []
    for w in wanted:
        extra = w["section"] in EXTRA_SECTIONS
        key = name_key(w["name"])
        # Basic lands are free and everyone has a pile, so they're never missing or bought.
        basic = key in BASICS
        have = w["qty"] if basic else min(w["qty"], left.get(key, 0))
        if not extra and not basic:   # Maybeboard and Tokens rows don't use up copies the deck needs
            left[key] = left.get(key, 0) - have
        mine = owned.get(key, [])
        card, price = None, None
        if mine:
            first = max(mine, key=lambda i: i["qty"])
            image, display, found = first["image"], first["name"], True
        else:
            image, display, found = "", w["name"], False
            if basic:   # a picture of the land even when none were scanned
                land, _ = _cheapest_known(matcher, w["name"], None, None)
                if land:
                    image, display = f"https://api.scryfall.com/cards/{land.id}?format=image&version=grid", land.name
        if have < w["qty"] and not extra:
            js = lookups.get(w["name"].lower()) or lookups.get(key)
            if js:
                card = card_from_scryfall(js)
                price = card_price(card, False, vault, live)[0]
            if card is None or price is None:
                db_card, db_price = _cheapest_known(matcher, w["name"], vault, live)
                if db_card and (card is None or db_price is not None):
                    card, price = db_card, db_price
            if card:
                found, display = True, card.name
                image = image or f"https://api.scryfall.com/cards/{card.id}?format=image&version=grid"
        missing = 0 if extra else w["qty"] - have
        lines.append({
            "name": display, "asked": w["name"], "section": w["section"], "need": w["qty"], "have": have,
            "missing": missing, "found": found or basic, "image": image, "extra": extra, "basic": basic,
            "price": price if missing else None,
            "cost": round(price * missing, 2) if missing and price is not None else None,
            "where": [{"set": i["set"], "number": i["number"], "foil": i["foil"], "proxy": i["proxy"],
                       "qty": i["qty"], "bin": i["bin"], "sorted_into": i["sorted_into"]} for i in mine],
            # How many of the copies used are proxies: they fill the deck, but aren't the real card
            # (the real copies are used first).
            "proxies": 0 if basic else max(0, have - sum(i["qty"] for i in mine if not i["proxy"])),
        })
    counted = [x for x in lines if not x["extra"]]
    need = sum(x["need"] for x in counted)
    have = sum(x["have"] for x in counted)
    return {
        "lines": lines,
        "need": need,
        "have": have,
        "missing": need - have,
        "cost": round(sum(x["cost"] or 0 for x in counted), 2),
        "unpriced": sum(x["missing"] for x in counted if x["missing"] and x["cost"] is None),
        "unknown": [x["asked"] for x in counted if not x["found"]],
        "percent": round(100 * have / need) if need else 0,
        "proxies": sum(x["proxies"] for x in counted),
    }


# --- Saved decks ---------------------------------------------------------------------------

def decks_file() -> Path:
    return accounts.user_file("decks.json")


def load_decks() -> list[dict]:
    try:
        decks = json.loads(decks_file().read_text()).get("decks", [])
        return [d for d in decks if isinstance(d, dict) and d.get("id")]
    except (OSError, ValueError, AttributeError):
        return []


# One save at a time: two saves landing together could otherwise lose a deck.
_lock = threading.RLock()


def write_json(path: Path, data):
    """Save a JSON file in one go, through a temporary file of its own, so a half-written
    file is never left in its place (the wishlist, games and binder use this too)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    keep_damaged(path)   # one that couldn't be read is kept as <name>.bad, not just written over
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.stem + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(json.dumps(data, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write(decks):
    write_json(decks_file(), {"decks": decks})


# Extra things a deck can keep, besides its name and list (from the deck builder).
DECK_FLAGS = {"proxied": bool, "accent": str, "guide": str}


def save_deck(name: str, text: str, deck_id: str | None = None, create: bool = False,
              extra: dict | None = None) -> dict:
    """Save a deck (a new one without deck_id, or with create=True and an id of your own)."""
    name = (str(name or "").strip() or "Untitled deck")[:80]
    text = str(text or "")[:40000]
    with _lock:
        decks = load_decks()
        deck = next((d for d in decks if d["id"] == deck_id), None) if deck_id else None
        if deck is None:
            deck = {"id": str(deck_id)[:40] if create and deck_id else uuid.uuid4().hex[:12]}
            decks.append(deck)
        deck.update(name=name, text=text, updated=time.strftime("%Y-%m-%d %H:%M"))
        for k, kind in DECK_FLAGS.items():
            if extra and k in extra:
                deck[k] = kind(extra[k])[:200] if kind is str else kind(extra[k])
        _write(decks)
        return deck


def delete_deck(deck_id: str) -> bool:
    with _lock:
        decks = load_decks()
        keep = [d for d in decks if d["id"] != deck_id]
        if len(keep) == len(decks):
            return False
        _write(keep)
        return True


# --- Cards your decks still need (the Scan page marks them) ----------------------------

def _mtime(path: Path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


_needs_cache: dict = {}
_needs_lock = threading.Lock()


def deck_needs() -> dict[str, list[str]]:
    """{name key: [deck names]}: the cards your saved decks are still short of (fewer copies
    in your collection than the deck asks for), for whoever is acting. Basic lands,
    Maybeboard and Tokens never count. Re-worked only when the decks or the collection
    change: the Scan page asks several times a second."""
    dpath, cpath = decks_file(), accounts.collection_csv()
    sign = (str(dpath), _mtime(dpath), str(cpath), _mtime(cpath))
    with _needs_lock:
        hit = _needs_cache.get(str(dpath))
        if hit and hit[0] == sign:
            return hit[1]
    out: dict[str, list[str]] = {}
    decks = load_decks()
    if decks:
        owned: dict[str, int] = {}
        for r in read_rows(cpath):
            key = name_key(r.get("Name") or "")
            owned[key] = owned.get(key, 0) + qty(r)
        for d in decks:
            need: dict[str, int] = {}
            for w in parse(d.get("text", "")):
                key = name_key(w["name"])
                if w["section"] in EXTRA_SECTIONS or key in BASICS:
                    continue
                need[key] = need.get(key, 0) + w["qty"]
            name = str(d.get("name") or "Untitled deck")
            for key, n in need.items():
                if owned.get(key, 0) < n:
                    out.setdefault(key, []).append(name)
    with _needs_lock:
        _needs_cache[str(dpath)] = (sign, out)
    return out


# --- Web routes ------------------------------------------------------------------------------

def add_deck_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    @app.get("/decks")
    def decks_page():
        return send_from_directory(web_dir, "decks.html")

    @app.get("/api/decks")
    def decks_list():
        return jsonify({"decks": load_decks()})

    @app.post("/api/decks/check")
    def decks_check():
        text = str(body().get("text", ""))
        if not parse(text):
            return jsonify({"error": "Paste a decklist first: one card per line, like 4 Lightning Bolt"}), 400
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        return jsonify(check(text, rows, scanner.matcher, scanner.vault, getattr(scanner, "live", None)))

    @app.post("/api/decks/save")
    def decks_save():
        js = body()
        deck = save_deck(js.get("name"), js.get("text"), js.get("id"),
                         extra={k: js[k] for k in ("proxied",) if k in js})
        return jsonify({"deck": deck, "decks": load_decks()})

    @app.post("/api/decks/delete")
    def decks_delete():
        if not delete_deck(str(body().get("id", ""))):
            return jsonify({"error": "That deck isn't saved"}), 404
        return jsonify({"decks": load_decks()})
