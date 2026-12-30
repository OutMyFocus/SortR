"""Decks you didn't have to type in: the ones Wizards sells, and an Archidekt link.

"I bought this deck" (the Decks page's Get a deck): every preconstructed deck and Secret
Lair since 1993, from mtgjson.com. One button adds its cards to the collection, each as the
printing that's in the box and foil where it's foil, as a source of its own (so it can be
taken out again in one go), and saves the deck. The list of decks is kept a week in
data/precons/, each deck's cards for good.
"""

import json
import logging
import re
import threading
import time
from pathlib import Path

import requests
from flask import jsonify, request

from . import accounts, config, decks, vault
from .decks import write_json

log = logging.getLogger(__name__)

MTGJSON = "https://mtgjson.com/api/v5"
ARCHIDEKT = "https://archidekt.com/api/decks/{}/"
FRESH = 7 * 86400
FILE = re.compile(r"[A-Za-z0-9_-]{1,120}")
# Not something that comes in a box you can buy and keep.
DIGITAL = ("mtgo", "arena", "shandalar", "duel of the planeswalkers", "historic brawl", "enemy deck", "sample deck", "halfdeck")
SHOWN = 40
_lock = threading.Lock()


class NoAnswer(Exception):
    """The other site couldn't be reached, or said something that isn't a deck."""


def folder() -> Path:
    return config.DATA_DIR / "precons"


def _fetch(url: str) -> dict:
    try:
        r = requests.get(url, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"}, timeout=30)
    except requests.RequestException as e:
        raise NoAnswer(str(e)) from e
    if r.status_code != 200:
        raise NoAnswer(f"answered {r.status_code}")
    try:
        js = r.json()
    except ValueError as e:
        raise NoAnswer("sent something that isn't a deck") from e
    if not isinstance(js, dict):
        raise NoAnswer("sent something that isn't a deck")
    return js


def _kept(path: Path) -> dict | None:
    try:
        js = json.loads(path.read_text("utf-8"))
        return js if isinstance(js, dict) else None
    except (OSError, ValueError):
        return None


def every(fetch=None) -> list[dict]:
    """Every deck sold in a box, newest first: [{file, name, set, type, date}]."""
    path = folder() / "list.json"
    with _lock:
        kept = _kept(path)
        if kept and time.time() - kept.get("at", 0) < FRESH:
            return kept["decks"]
        try:
            data = (fetch or _fetch)(f"{MTGJSON}/DeckList.json").get("data") or []
        except NoAnswer as e:
            if kept:
                return kept["decks"]      # last week's list still knows nearly every deck
            raise NoAnswer(f"The list of decks couldn't be fetched just now ({e})") from e
        found = [{"file": d["fileName"], "name": str(d.get("name") or ""), "set": str(d.get("code") or ""),
                  "type": str(d.get("type") or ""), "date": str(d.get("releaseDate") or "")}
                 for d in data if isinstance(d, dict) and FILE.fullmatch(str(d.get("fileName") or ""))
                 and not any(w in str(d.get("type") or "").lower() for w in DIGITAL)]
        found.sort(key=lambda d: (d["date"], d["name"]), reverse=True)
        if found:
            write_json(path, {"at": time.time(), "decks": found})
        return found


def search(found: list[dict], words: str) -> list[dict]:
    """Decks whose name, set or kind holds every word. Commander decks first when no words are given."""
    asked = [w for w in re.sub(r"[^\w\s]", "", words.lower()).split() if w]
    if not asked:
        return [d for d in found if d["type"] == "Commander Deck"]

    def hay(d):
        return re.sub(r"[^\w\s]", "", f"{d['name']} {d['set']} {d['type']} {d['date'][:4]}".lower())
    hits = [d for d in found if all(w in hay(d) for w in asked)]
    first = re.sub(r"[^\w\s]", "", words.lower()).strip()
    return sorted(hits, key=lambda d: (not re.sub(r"[^\w\s]", "", d["name"].lower()).startswith(first), d["type"] != "Commander Deck"))


def deck(file: str, fetch=None) -> dict:
    """One deck with its cards: {name, set, type, date, cards: [{n, q, set, cn, f, sid, part}]}."""
    if not FILE.fullmatch(file or ""):
        raise ValueError("There's no deck like that")
    path = folder() / f"{file}.json"
    kept = _kept(path)
    if kept and kept.get("cards"):
        return kept
    data = (fetch or _fetch)(f"{MTGJSON}/decks/{file}.json").get("data") or {}
    cards = []
    for part, name in (("commander", "Commander"), ("mainBoard", "Main deck"), ("sideBoard", "Sideboard"),
                       ("planes", "Planes"), ("schemes", "Schemes")):
        for c in data.get(part) or []:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            cards.append({"n": str(c["name"]), "q": max(1, int(c.get("count") or 1)), "set": str(c.get("setCode") or ""),
                          "cn": str(c.get("number") or ""), "f": bool(c.get("isFoil") or c.get("isEtched")), "part": name,
                          "sid": str((c.get("identifiers") or {}).get("scryfallId") or "")})
    if not cards:
        raise NoAnswer("That deck's cards aren't listed yet")
    out = {"name": str(data.get("name") or file), "set": str(data.get("code") or ""), "type": str(data.get("type") or ""),
           "date": str(data.get("releaseDate") or ""), "cards": cards}
    write_json(path, out)
    return out


def as_text(cards: list[dict]) -> str:
    """A decklist the Decks page reads, the commander under its own line."""
    lines = []
    for part in ("Commander", "Main deck", "Sideboard"):
        mine = [c for c in cards if c["part"] == part]
        if mine:
            title = "Deck" if part == "Main deck" else part
            lines += ([""] if lines else []) + [title] + [f"{c['q']} {c['n']}" + (f" ({c['set'].upper()}) {c['cn']}" if c["set"] and c["cn"] else "") for c in mine]
    return "\n".join(lines)


# --- A link to someone's deck -------------------------------------------------------------------

def from_link(link: str, fetch=None) -> dict:
    """{name, text} of the deck behind an Archidekt link. (Moxfield turns every program away.)"""
    link = str(link or "").strip()
    if re.search(r"moxfield\.com", link, re.I):
        raise ValueError("Moxfield doesn't let other apps read its decks. On the deck's page there, press More, "
                         "Export, Copy for Moxfield, and paste the list here")
    m = re.search(r"archidekt\.com/(?:api/)?decks/(\d{1,10})", link, re.I)
    if not m:
        raise ValueError("Paste the link of a deck on Archidekt, like archidekt.com/decks/123456")
    js = (fetch or _fetch)(ARCHIDEKT.format(m.group(1)))
    # A category can be kept out of the deck (a maybeboard, cards to buy).
    kinds = {c.get("name"): c for c in js.get("categories") or [] if isinstance(c, dict)}
    cards = []
    for c in js.get("cards") or []:
        info = c.get("card") or {}
        name = (info.get("oracleCard") or {}).get("name")
        mine = c.get("categories") or []
        lead = kinds.get(mine[0], {}) if mine else {}
        if not name or c.get("deletedAt") or lead.get("includedInDeck") is False and lead.get("name") != "Sideboard":
            continue
        part = "Commander" if lead.get("isPremier") and lead.get("name") == "Commander" or "Commander" in mine[:1] else \
            "Sideboard" if "Sideboard" in mine[:1] else "Main deck"
        cards.append({"n": str(name), "q": max(1, int(c.get("quantity") or 1)), "part": part,
                      "set": str((info.get("edition") or {}).get("editioncode") or ""), "cn": str(info.get("collectorNumber") or "")})
    if not cards:
        raise ValueError("That deck is empty, or its owner keeps it private")
    return {"name": str(js.get("name") or "Archidekt deck")[:80], "text": as_text(cards)}


# --- Web routes ----------------------------------------------------------------------------------

def add_precon_routes(app, scanner):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def refused(e: Exception):
        if isinstance(e, NoAnswer):
            log.warning("Get a deck: %s", e)
            return jsonify({"error": f"That site can't be reached just now, so try again in a bit. ({e})"}), 502
        return jsonify({"error": str(e)}), 400

    @app.get("/api/precons")
    def precons_list():
        try:
            hits = search(every(), request.args.get("q", "")[:80])
        except NoAnswer as e:
            return refused(e)
        return jsonify({"decks": hits[:SHOWN], "more": max(0, len(hits) - SHOWN)})

    @app.get("/api/precons/<file>")
    def precon_one(file):
        try:
            d = deck(file)
        except (NoAnswer, ValueError) as e:
            return refused(e)
        lead = next((c for c in d["cards"] if c["part"] == "Commander"), d["cards"][0])
        return jsonify({**{k: d[k] for k in ("name", "set", "type", "date")}, "count": sum(c["q"] for c in d["cards"]),
                        "foils": sum(c["q"] for c in d["cards"] if c["f"]), "lead": lead["n"], "lead_id": lead["sid"],
                        "commander": [c["n"] for c in d["cards"] if c["part"] == "Commander"],
                        "cards": [{k: c[k] for k in ("n", "q", "f", "part")} for c in d["cards"]]})

    @app.post("/api/precons/add")
    def precon_add():
        """{file, own: put its cards in the collection, deck: save it as a deck}."""
        js = body()
        try:
            d = deck(str(js.get("file") or ""))
        except (NoAnswer, ValueError) as e:
            return refused(e)
        out = {"name": d["name"]}
        if js.get("own") is True:
            cards = [{**{k: c[k] for k in ("n", "q", "set", "cn", "f", "sid")}, "sure": bool(c["sid"])} for c in d["cards"]]
            added = vault.add_source(scanner, cards, f"{d['name']} precon")
            out |= {"source": added["source"], "cards": added["cards"]}
        if js.get("deck") is not False:
            out["deck"] = decks.save_deck(d["name"], as_text(d["cards"]))["id"]
        return jsonify(out)

    @app.post("/api/decks/link")
    def deck_from_link():
        """{link}: the deck behind it, to look at before it's saved."""
        try:
            return jsonify(from_link(body().get("link")))
        except (NoAnswer, ValueError) as e:
            return refused(e)
