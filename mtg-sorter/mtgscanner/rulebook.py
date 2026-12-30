"""The official rulebook, and what every keyword means in plain words (the Rules page).

The Comprehensive Rules come from Wizards of the Coast's own text file, whose link is on
magic.wizards.com/en/rules and changes with each release: it's looked for once a week and
kept in data/rules.json, so the page works when the internet doesn't. Nothing of it ships
with the app.

What a keyword means is taken from the cards themselves: the reminder text printed most
often after it ("Trample (This creature can deal excess...)"), so a new set's keywords
explain themselves. PLAIN fills in the ones no card explains, or explains only for its own
numbers.
"""

import gzip
import json
import logging
import re
import threading
import time
from collections import Counter
from pathlib import Path

import requests
from flask import Response, jsonify, request, send_from_directory

from . import carddb, config
from .decks import write_json

log = logging.getLogger(__name__)

PAGE = "https://magic.wizards.com/en/rules"
LINK = re.compile(r"https://media\.wizards\.com/[^\"'<>]+?\.txt")
WEEK = 7 * 86400
AGAIN = 3600              # after a failed look
VERSION = 1

PLAIN = {
    "Ward": "When an opponent targets this with a spell or ability, it's countered unless they pay the ward cost.",
    "Equip": "Pay the cost to attach this to a creature you control. Only when you could cast a sorcery.",
    "Kicker": "You may pay this extra cost when you cast the spell. If you do, it does more.",
    "Scry": "Look at that many cards from the top of your library. Put any of them on the bottom and the rest back on top, in any order.",
    "Surveil": "Look at that many cards from the top of your library. Put any of them into your graveyard and the rest back on top, in any order.",
    "Mill": "Put that many cards from the top of a library into its owner's graveyard.",
    "Protection": "It can't be damaged, enchanted, equipped, blocked or targeted by anything with that quality.",
    "Affinity": "This spell costs {1} less for each of those things you control.",
    "Cycling": "Pay the cost and discard this card to draw a card.",
    "Flashback": "You may cast this from your graveyard for this cost. Then exile it.",
    "Hexproof": "Opponents can't target it with spells or abilities.",
    "Indestructible": "Damage and effects that say \"destroy\" don't destroy it.",
    "Vigilance": "Attacking doesn't cause it to tap.",
    "Haste": "It can attack and use {T} abilities the turn it comes under your control.",
    "Lifelink": "Damage it deals also makes you gain that much life.",
    "Defender": "It can't attack.",
    "Reach": "It can block creatures with flying.",
    "Cast": "Take a card from where it is (usually your hand), put it on the stack and pay its costs.",
    "Activate": "Pay an ability's cost (the part before the colon) to use it.",
    "Attach": "Put an Aura, an Equipment or a Fortification onto what it goes on.",
    "Counter": "Cancel a spell or an ability. It does nothing, and a countered spell goes to the graveyard.",
    "Create": "Put a token onto the battlefield.",
    "Destroy": "Move something from the battlefield to its owner's graveyard.",
    "Discard": "Put a card from your hand into your graveyard.",
    "Double": "Make a number or an amount twice what it was.",
    "Exchange": "Swap two things, like who controls them. If the whole swap can't happen, none of it does.",
    "Exile": "Put a card in the exile zone, outside the game's usual places.",
    "Play": "Put a land onto the battlefield, or cast a spell.",
    "Reveal": "Show a card to every player for a moment.",
    "Sacrifice": "Move something you control from the battlefield to its owner's graveyard. It can't be saved by indestructible.",
    "Search": "Look through all the cards in a zone, usually your library, for one that fits.",
    "Shuffle": "Mix a library so nobody knows the order.",
    "Triple": "Make a number or an amount three times what it was.",
    "Tap": "Turn a card sideways to show it's been used this turn.",
    "Untap": "Turn a tapped card back upright, so it can be used again.",
    "Fight": "Each of the two creatures deals damage equal to its power to the other.",
    "Fateseal": "Look at that many cards from the top of an opponent's library. Put any of them on the bottom and the rest back on top.",
    "Planeswalk": "Turn the face-up plane face down on the bottom of the planar deck and turn up the next one.",
    "Set in Motion": "Turn the top card of your scheme deck face up and do what it says.",
    "Abandon": "Turn a face-up scheme face down and put it on the bottom of the scheme deck.",
    "Monstrosity": "If it isn't monstrous yet, put that many +1/+1 counters on it and it becomes monstrous.",
    "Vote": "Each player, in turn order, picks one of the choices. What happens depends on the votes.",
    "Meld": "Two particular cards you own and control turn over and join into one big card.",
    "Explore": "Reveal the top card of your library. If it's a land, put it in your hand. If not, the creature gets a +1/+1 counter, and you keep the card on top or put it in your graveyard.",
    "Assemble": "Put a Contraption from the top of your Contraption deck onto one of your sprockets.",
    "Adapt": "If it has no +1/+1 counters on it, put that many on it.",
    "Connive": "Draw a card, then discard a card. If you discarded a nonland card, put a +1/+1 counter on this creature.",
    "Roll to Visit Your Attractions": "Roll a six-sided die. You visit each Attraction you control that has that number lit up.",
    "The Ring Tempts You": "You get the Ring's next power (four at most), and choose one of your creatures as its bearer.",
    "Face a Villainous Choice": "The player picks one of the two bad things written, and it happens.",
    "Endure": "Either put that many +1/+1 counters on it, or make a white Spirit creature token of that size.",
    "Harness": "It becomes harnessed for good, which switches on its ∞ ability.",
    "Heal": "Take that much of the damage marked on it away.",
    "Landwalk": "It can't be blocked while the defending player controls a land of that kind.",
    "Offering": "You may cast this any time you could cast an instant by sacrificing a permanent of that kind. The new spell costs less by what the sacrificed one cost.",
    "Absorb": "That much of any damage dealt to this creature is taken away.",
    "Frenzy": "When it attacks and isn't blocked, it gets that much more power until end of turn.",
    "Poisonous": "When it deals combat damage to a player, that player gets that many poison counters. Ten and they lose.",
    "Daybound": "This side is up while it's day. It turns over when it becomes night: when a player casts no spells on their own turn.",
    "Nightbound": "This side is up while it's night. It turns back when it becomes day: when a player casts two or more spells on their own turn.",
    "For Mirrodin!": "When this Equipment enters, make a 2/2 red Rebel and attach this to it.",
    "Start Your Engines!": "If you have no speed, it starts at 1. It goes up by 1 once on each of your turns when an opponent loses life. The most is 4.",
    "∞": "This ability works only once the card has been harnessed.",
}
# Everyday words that are also in the rules' keyword list: listed, but not lit up on cards.
EVERYDAY = {"activate", "attach", "cast", "counter", "create", "destroy", "discard", "double", "triple", "exchange", "exile",
            "play", "reveal", "sacrifice", "search", "shuffle", "tap", "untap", "vote", "heal", "abandon", "set in motion",
            "assemble", "offering", "enchant", "convert", "behold", "∞"}

_lock = threading.Lock()
_busy = threading.Event()
_failed_at = 0.0


def rules_file() -> Path:
    return config.DATA_DIR / "rules.json"


def parse(text: str) -> dict:
    """{date, sections: [[number, name]], rules: [[number, text, examples]], glossary: [[term, text]]}"""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    date = re.search(r"effective as of ([^.\n]+)", text)
    # The contents list comes first and names the same titles: the rules start at the second "1. Game Concepts".
    starts = [m.start() for m in re.finditer(r"^1\. Game Concepts$", text, re.M)]
    ends = [m.start() for m in re.finditer(r"^Glossary$", text, re.M)]
    credits = [m.start() for m in re.finditer(r"^Credits$", text, re.M)]
    if len(starts) < 2 or len(ends) < 2:
        raise ValueError("This doesn't look like the rulebook")
    body, words = text[starts[-1]:ends[-1]], text[ends[-1]:credits[-1] if credits and credits[-1] > ends[-1] else None]
    sections, rules = [], []
    for line in body.split("\n"):
        line = line.strip()
        if not line:
            continue
        if m := re.match(r"(\d|\d{3})\. (.+)$", line):
            sections.append([m.group(1), m.group(2)])
        elif m := re.match(r"(\d{3}\.\d+[a-z]?)\.? (.+)$", line):
            rules.append([m.group(1), m.group(2), []])
        elif rules and line.startswith("Example:"):
            rules[-1][2].append(line[8:].strip())
        elif rules:
            rules[-1][1] += "\n" + line
    glossary = []
    for block in re.split(r"\n\s*\n", words.split("\n", 1)[-1]):
        lines = [x.strip() for x in block.strip().split("\n") if x.strip()]
        if len(lines) > 1:
            glossary.append([lines[0], "\n".join(lines[1:])])
    if len(rules) < 1000:
        raise ValueError(f"Only {len(rules)} rules were found in it")
    return {"date": date.group(1).strip() if date else "", "sections": sections, "rules": rules, "glossary": glossary}


def keywords(rules: list, cards: list[dict]) -> list[dict]:
    """Every keyword: {name, rule, plain, lit (light it up on cards)}, A to Z."""
    found: list[tuple[str, str]] = []
    for number, text, _ in rules:
        if re.fullmatch(r"70[12]\.\d+", number) and len(text) < 45 and not text.endswith("."):
            name = re.sub(r"\s*\((?:Infinity)\)$", "", text)
            found += [(n, number) for n in (name.split(" and ") if name in ("Tap and Untap", "Daybound and Nightbound") else [name])]
    texts = [str(c.get("o") or "") for c in cards if "(" in str(c.get("o") or "")]
    out = []
    for name, number in found:
        plain = PLAIN.get(name, "")
        if not plain:
            pattern = re.compile(r"(?:^|\n|, )" + re.escape(name) + r"(?![\w'’])[^\n(]*\(([^)]+)\)", re.I)
            seen = Counter(m.group(1) for t in texts for m in pattern.finditer(t))
            plain = seen.most_common(1)[0][0] if seen else ""
        out.append({"name": name, "rule": number, "plain": plain, "lit": name.lower() not in EVERYDAY})
    return sorted(out, key=lambda k: k["name"].lower())


def _cards() -> list[dict]:
    try:
        return json.loads(carddb.db_file().read_text("utf-8")).get("cards") or []
    except (OSError, ValueError):
        return []


def refresh(get=requests.get) -> dict:
    """Look for the newest rulebook and keep it."""
    headers = {"User-Agent": config.USER_AGENT}
    page = get(PAGE, headers=headers, timeout=30)
    page.raise_for_status()
    link = LINK.search(page.text)
    if not link:
        raise ValueError("Wizards' rules page has no text file on it")
    r = get(link.group(0).replace(" ", "%20"), headers=headers, timeout=60)
    r.raise_for_status()
    js = parse(r.content.decode("utf-8", "replace"))
    cards = _cards()
    js |= {"v": VERSION, "at": time.time(), "cards": bool(cards), "keywords": keywords(js["rules"], cards)}
    write_json(rules_file(), js)
    return js


def load() -> dict | None:
    try:
        js = json.loads(rules_file().read_text("utf-8"))
        return js if isinstance(js, dict) and js.get("rules") else None
    except (OSError, ValueError):
        return None


def stale(js: dict | None) -> bool:
    return not js or js.get("v") != VERSION or time.time() - js.get("at", 0) > WEEK \
        or not js.get("cards") and carddb.db_file().exists()       # the card list came after it


def _look():
    global _failed_at
    try:
        refresh()
    except Exception as e:                       # the network, or a page that changed: the kept copy stays
        _failed_at = time.time()
        log.warning("The rulebook wasn't fetched: %s", e)
    finally:
        _busy.clear()


def ready() -> dict | None:
    """The kept rulebook, with a newer one looked for in the background when it's a week old."""
    js = load()
    with _lock:
        if stale(js) and not _busy.is_set() and time.time() - _failed_at > AGAIN:
            _busy.set()
            threading.Thread(target=_look, daemon=True).start()
    return js


def add_rule_routes(app, web_dir):
    def answer(js: dict):
        """Gzipped (the rules are a megabyte of text), and only sent again when they changed."""
        tag = f"{js['v']}-{int(js['at'])}"
        if request.if_none_match.contains(tag):
            return Response(status=304)
        body = json.dumps({k: js[k] for k in ("date", "sections", "rules", "glossary", "keywords")},
                          separators=(",", ":"), ensure_ascii=False).encode()
        resp = Response(mimetype="application/json")
        if "gzip" in request.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, 6)
            resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = "Accept-Encoding"
        resp.set_data(body)
        resp.set_etag(tag)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/rules")
    def rules_page():
        return send_from_directory(web_dir, "rules.html")

    @app.get("/api/rules")
    def rules_all():
        js = ready()
        if not js:
            return jsonify({"error": "The rulebook is being fetched from Wizards. Try again in a few seconds."
                            if _busy.is_set() else "The rulebook couldn't be fetched just now. Try again later.",
                            "wait": _busy.is_set()}), 503
        return answer(js)

    @app.get("/api/keywords")
    def rules_keywords():
        """Only the keywords, for lighting them up on cards."""
        js = ready()
        return jsonify({"keywords": [[k["name"], k["rule"], k["plain"]] for k in (js or {}).get("keywords", []) if k["lit"] and k["plain"]]})
