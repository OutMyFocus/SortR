"""Deck checker: paste a decklist and see which cards you already own, which you're
missing, and what the missing ones would cost (the Decks page, /decks).

Decklists can come from almost anywhere: "4 Lightning Bolt", "4x Lightning Bolt",
"1 Sol Ring (C21) 263", Moxfield's "*F*" foil marks, "SB: 2 Duress", and section lines
like "Sideboard" or "Commander". Decks you save are kept in data/decks.json.

A saved deck keeps its earlier versions (data/deck_history.json): each time its cards
change, the list as it was stays, and can be brought back. And a deck can be shown to
someone who has no account, through a link its owner turns on (/shared/<code>).
"""

import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from html import escape
from pathlib import Path
from urllib.parse import quote

from flask import jsonify, make_response, request, send_from_directory

from . import accounts, assets, card_facts, security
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
# Beside the deck rather than in it: a deck's size (60 cards, 100 with its commander) is
# counted without these, as the Decks page counts it (webui/vault.js parseDeck).
BESIDE_SECTIONS = EXTRA_SECTIONS | {"Sideboard", "Companion"}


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
        # The printings you own, the ones to use first on top: real copies before proxies,
        # then the one you have most of. The deck's picture is that printing.
        mine = sorted(owned.get(key, []), key=lambda i: (bool(i["proxy"]), -i["qty"]))
        card, price = None, None
        if mine:
            first = mine[0]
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
                       "qty": i["qty"], "bin": i["bin"], "sorted_into": i["sorted_into"],
                       "place": i.get("place") or ""} for i in mine],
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
        now = int(time.time())
        if deck is None:
            deck = {"id": str(deck_id)[:40] if create and deck_id else uuid.uuid4().hex[:12], "since": now}
            decks.append(deck)
        else:
            since = _since(deck)
            if cards_in(deck.get("text")) != cards_in(text):
                _keep_before_a_change(deck, since, now)
                since = now
            deck["since"] = since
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
        history = _history()
        if history.pop(deck_id, None) is not None:     # its earlier versions go with it
            write_json(history_file(), {"decks": history})
        return True


# --- Earlier versions of a deck -------------------------------------------------------------
# Each time a saved deck's cards change, the list as it was is kept, so a change can be
# looked at and taken back. The builder saves after every card, so changes that follow
# each other within FOLD seconds count as one: what's kept is the list from before them.

HISTORY_FILE = "deck_history.json"
KEEP_VERSIONS = 30
FOLD = 10 * 60


def history_file() -> Path:
    return accounts.user_file(HISTORY_FILE)


def _history() -> dict[str, list[dict]]:
    """{deck id: [{"at": when that list became the deck's, "text": the list}], oldest first}."""
    try:
        data = json.loads(history_file().read_text()).get("decks", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: [v for v in vs if isinstance(v, dict) and isinstance(v.get("at"), int) and isinstance(v.get("text"), str)]
            for k, vs in data.items() if isinstance(vs, list)}


def cards_in(text) -> dict[tuple[str, str], int]:
    """{(section, name key): copies}: the cards of a list, however it's typed or ordered."""
    return {(w["section"], name_key(w["name"])): w["qty"] for w in parse(text)}


def _since(deck: dict) -> int:
    """When this deck's list last changed. A deck saved before versions were kept only
    says when it was last saved."""
    if isinstance(deck.get("since"), int):
        return deck["since"]
    try:
        return int(time.mktime(time.strptime(str(deck.get("updated")), "%Y-%m-%d %H:%M")))
    except (ValueError, OverflowError):
        return 0


def _keep(versions: list[dict], text: str, at: int) -> bool:
    """Add a list to a deck's earlier versions. Not an empty one, and each list only once:
    one that's kept already moves up to now, so going back and forth between two lists
    doesn't push the older ones out."""
    cards = cards_in(text)
    if not cards or (versions and cards_in(versions[-1]["text"]) == cards):
        return False
    versions[:] = [v for v in versions if cards_in(v["text"]) != cards]
    if versions:
        at = max(at, versions[-1]["at"] + 1)     # the page names a version by its time
    versions.append({"at": int(at), "text": text})
    del versions[:-KEEP_VERSIONS]
    return True


def _keep_before_a_change(deck: dict, since: int, now: int):
    """The deck's cards are about to change: keep its list as it is, unless this change
    follows another one closely (then the list from before those is kept already)."""
    history = _history()
    versions = history.setdefault(deck["id"], [])
    if (now - since >= FOLD or not versions) and _keep(versions, deck.get("text") or "", since):
        write_json(history_file(), {"decks": history})


def _count(rows: list[dict]) -> int:
    """How many cards the deck itself holds (its sideboard and maybeboard aside)."""
    return sum(w["qty"] for w in rows if w["section"] not in BESIDE_SECTIONS)


def _more(rows: list[dict], than: list[dict]) -> list[dict]:
    """The cards `rows` holds more copies of than `than` does, and how many more."""
    other = {(w["section"], name_key(w["name"])): w["qty"] for w in than}
    out = []
    for w in rows:
        extra = w["qty"] - other.get((w["section"], name_key(w["name"])), 0)
        if extra > 0:
            out.append({"name": w["name"], "qty": extra} | ({} if w["section"] == "Main deck" else {"in": w["section"]}))
    return out


def leaders() -> set[str]:
    """The commanders of all your saved decks (name keys). A card that leads a deck is spoken
    for, so it's never suggested for another one."""
    return {name_key(n) for d in load_decks()
            for n in [r["name"] for r in parse(d.get("text")) if r["section"] == "Commander"][:2]}


def deck_versions(deck_id: str) -> dict | None:
    """A saved deck's earlier versions, newest first, each with what bringing it back
    would do to the deck as it is now: the cards that come back ("add") and the ones that
    go ("cut")."""
    deck = next((d for d in load_decks() if d["id"] == deck_id), None)
    if deck is None:
        return None
    now = parse(deck.get("text"))
    versions = []
    for v in reversed(_history().get(deck_id, [])):
        then = parse(v["text"])
        versions.append({"at": v["at"], "cards": _count(then), "add": _more(then, now), "cut": _more(now, then)})
    return {"id": deck_id, "name": deck.get("name") or "Untitled deck", "since": _since(deck), "cards": _count(now),
            "versions": versions, "kept": KEEP_VERSIONS, "fold_minutes": FOLD // 60}


def restore_deck(deck_id: str, at) -> dict | None:
    """Make an earlier version the deck's list again. The list it replaces is kept as a
    version too, so nothing is lost: it can be brought back the same way."""
    with _lock:
        decks = load_decks()
        deck = next((d for d in decks if d["id"] == deck_id), None)
        history = _history()
        versions = history.get(deck_id, [])
        version = next((v for v in versions if v["at"] == at), None)
        if deck is None or version is None:
            return None
        if cards_in(deck.get("text")) != cards_in(version["text"]):
            if _keep(versions, deck.get("text") or "", _since(deck)):
                write_json(history_file(), {"decks": history})
            deck.update(text=version["text"], updated=time.strftime("%Y-%m-%d %H:%M"), since=int(time.time()))
            _write(decks)
        return deck


def listing() -> list[dict]:
    """The saved decks as the Decks page gets them: each says how many earlier versions
    it has."""
    history = _history()
    return [d | {"versions": len(history.get(d["id"], []))} for d in load_decks()]


# --- A link that shows one deck -------------------------------------------------------------
# Off until the deck's owner turns it on. The link ends in a long random code: whoever has
# the link sees that deck's name and cards, with no login, and nothing else. Turning it off
# forgets the code, so the old link never works again; turning it on again makes a new one.

SHARE_CODE = re.compile(r"[A-Za-z0-9_-]{20,64}")
SHARED_PATHS = ("/shared/", "/api/shared/")      # open without a login, for looking only


def open_to_all(method: str, path: str) -> bool:
    """A share link's page, or its data: the two things anyone may ask for."""
    return method in ("GET", "HEAD") and path.startswith(SHARED_PATHS)


def share_deck(deck_id: str, on: bool) -> dict | None:
    with _lock:
        decks = load_decks()
        deck = next((d for d in decks if d["id"] == deck_id), None)
        if deck is None:
            return None
        if on and not deck.get("share"):
            deck["share"] = secrets.token_urlsafe(18)
        elif not on and "share" in deck:
            del deck["share"]
        else:
            return deck
        _write(decks)
        return deck


def shared_deck(code) -> dict | None:
    """The deck a share link's code opens, whoever's it is. None when no deck has it."""
    code = str(code or "")
    if not SHARE_CODE.fullmatch(code):
        return None
    for username in accounts.usernames() or [None]:
        with accounts.acting_as(username):
            for d in load_decks():
                mine = d.get("share")
                if isinstance(mine, str) and hmac.compare_digest(mine.encode(), code.encode()):
                    return d
    return None


_KINDS = ("Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment")
_GROUPS = {"Creature": "Creatures", "Planeswalker": "Planeswalkers", "Battle": "Battles", "Instant": "Instants",
           "Sorcery": "Sorceries", "Artifact": "Artifacts", "Enchantment": "Enchantments", "Land": "Lands"}
OTHER = "Other cards"


def _kind(type_line: str) -> str:
    front = type_line.split(" // ")[0]
    return "Land" if "Land" in front else next((k for k in _KINDS if k in front), "")


def public_view(deck: dict) -> dict:
    """What a share link shows: the deck's name, and its cards by type. It's built from
    the cards themselves, so notes typed into the list stay out of it, and it says nothing
    of the collection, prices, or whose deck it is."""
    groups: dict[str, list[dict]] = {}
    lines: dict[str, list[str]] = {}
    colors: dict[bool, set] = {True: set(), False: set()}
    count = lands = spells = 0
    mana = 0.0
    lead: dict[bool, str] = {}                  # the first commander, and the first card
    for w in parse(deck.get("text")):
        row = card_facts.row(w["name"]) or {}
        name, section = row.get("n") or w["name"], w["section"]
        kind = _kind(row.get("t", ""))
        lines.setdefault(section, []).append(f"{w['qty']} {name}")
        lead.setdefault(section == "Commander", name)
        if section not in BESIDE_SECTIONS:
            count += w["qty"]
            colors[section == "Commander"].update(row.get("ci", ""))
            if kind == "Land":
                lands += w["qty"]
            elif row:
                spells += w["qty"]
                mana += float(row.get("v") or 0) * w["qty"]
        group = section if section != "Main deck" else _GROUPS.get(kind, OTHER)
        groups.setdefault(group, []).append({"name": name, "qty": w["qty"], "mana": row.get("m", ""),
                                            "mv": float(row.get("v") or 0), "known": bool(row)})
    by_type = [g for g in list(_GROUPS.values()) + [OTHER] if g in groups]
    for g in by_type:
        groups[g].sort(key=lambda c: (0 if g == "Lands" else c["mv"], c["name"].lower()))
    if by_type == [OTHER]:                      # no card list yet: the deck as one part
        groups = {("Main deck" if g == OTHER else g): cards for g, cards in groups.items()}
        by_type = ["Main deck"]
    first = [g for g in ("Commander", "Companion") if g in groups]
    order = first + by_type + [g for g in groups if g not in first and g not in by_type]
    ci = colors[True] or colors[False]
    # The list to copy: one line a card, the commander first, the way most sites take it.
    parts = [s for s in ("Commander", "Companion") if s in lines] + [s for s in lines if s not in ("Commander", "Companion")]
    text = "\n\n".join("\n".join([("Deck" if s == "Main deck" else s)] * (len(parts) > 1) + lines[s]) for s in parts)
    return {
        "name": deck.get("name") or "Untitled deck", "commander": "Commander" in groups,
        "lead": lead.get(True) or lead.get(False) or "",
        "colors": "".join(c for c in "WUBRG" if c in ci), "cards": count, "lands": lands,
        "mana": round(mana / spells, 1) if spells else None, "updated": _since(deck),
        "groups": [{"name": g, "count": sum(c["qty"] for c in groups[g]),
                    "counted": g not in EXTRA_SECTIONS, "cards": groups[g]} for g in order],
        "text": text,
    }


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

    def site() -> str | None:
        """The address people reach this server at, for share links (None: the one the page
        itself was opened at)."""
        from .pi_sync import public_url
        return public_url()

    @app.get("/api/decks")
    def decks_list():
        return jsonify({"decks": listing(), "site": site()})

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
        return changed(deck)

    @app.post("/api/decks/delete")
    def decks_delete():
        if not delete_deck(str(body().get("id", ""))):
            return jsonify({"error": "That deck isn't saved"}), 404
        return jsonify({"decks": listing(), "site": site()})

    def changed(deck: dict):
        """The answer to a button that changed one deck: that deck, and all of them."""
        decks = listing()
        return jsonify({"deck": next((d for d in decks if d["id"] == deck["id"]), deck), "decks": decks, "site": site()})

    # --- Earlier versions ---

    @app.get("/api/decks/history")
    def decks_history():
        found = deck_versions(str(request.args.get("id", "")))
        if found is None:
            return jsonify({"error": "That deck isn't saved"}), 404
        return jsonify(found)

    @app.post("/api/decks/restore")
    def decks_restore():
        js = body()
        deck = restore_deck(str(js.get("id", "")), js.get("at"))
        if deck is None:
            return jsonify({"error": "That version isn't kept any more"}), 404
        return changed(deck)

    # --- The link that shows one deck ---

    @app.post("/api/decks/share")
    def decks_share():
        js = body()
        if not isinstance(js.get("on"), bool):
            return jsonify({"error": "Say whether the link is on or off"}), 400
        deck = share_deck(str(js.get("id", "")), js["on"])
        if deck is None:
            return jsonify({"error": "That deck isn't saved"}), 404
        return changed(deck)

    GONE = "This link doesn't work any more. Whoever sent it may have turned sharing off."

    # The shared page runs this site's own two scripts and nothing else, and shows pictures
    # from Scryfall only: a deck's name and card names are typed by a member, and whatever is
    # in them stays text.
    SHARED_RULES = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data: https://api.scryfall.com https://*.scryfall.io; connect-src 'self'; "
                    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def private(resp, status=200):
        """Never kept by a browser or a tunnel, never passed on to other sites, never listed
        by a search engine."""
        resp = make_response(resp, status)
        resp.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                             "X-Robots-Tag": "noindex, nofollow", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": SHARED_RULES})
        return resp

    def guessing() -> int:
        """Seconds this visitor has to wait after too many links that open nothing."""
        return accounts.too_many_tries("share:" + security.client_ip())

    @app.get("/shared/<code>")
    def shared_page(code):
        """The page behind a share link. The same page says so when the link is dead."""
        wait = guessing()
        deck = None if wait else shared_deck(code)
        html = (Path(web_dir) / "shared.html").read_text(encoding="utf-8")
        head = "<title>SortR · A shared deck</title>"
        if deck:
            view = public_view(deck)
            about = f"{view['cards']} cards" + (", a Commander deck" if view["commander"] else "")
            art = ("https://api.scryfall.com/cards/named?exact=" + quote(view["lead"].split(" // ")[0], safe="")
                   + "&format=image&version=art") if view["lead"] else ""
            head = (f"<title>{escape(view['name'])} · SortR</title>"
                    f'<meta property="og:title" content="{escape(view["name"])}">'
                    f'<meta property="og:description" content="{escape(about)}, shared with SortR">'
                    + (f'<meta property="og:image" content="{escape(art)}">' if art else ""))
        elif not wait:
            # A dead link counts once, here: the page is told, so it doesn't ask again.
            accounts.note_try("share:" + security.client_ip(), False)
            html = html.replace("<body", "<body data-gone", 1)
        html = html.replace("<title>SortR</title>", head, 1)
        resp = private(assets.stamp(html.encode("utf-8"), Path(web_dir)), 200 if deck else 429 if wait else 404)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        return resp

    @app.get("/api/shared/<code>")
    def shared_data(code):
        wait = guessing()
        if wait:
            return private(jsonify({"error": f"Too many tries. Wait {accounts.wait_words(wait)} and try again"}), 429)
        deck = shared_deck(code)
        if deck is None:
            accounts.note_try("share:" + security.client_ip(), False)   # codes are far too long to guess
            return private(jsonify({"error": GONE}), 404)
        return private(jsonify(public_view(deck)))
