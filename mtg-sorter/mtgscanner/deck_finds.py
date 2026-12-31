"""Good finds for your decks: what a card being sorted could do for one of them.

Nic, 2026-12-25: "when I sort my cards and I'm trying to find cards that I need for my
deck, can it find nicer cards than the ones I have in my decks? ... Also better cards to
swap in". Three kinds, looked for in this order:

  missing  a deck lists more copies than you own
  nicer    a deck plays this card and this copy is nicer than one of yours: special art
           (looks.py) or foil, a real card where you have a proxy, or the same look worth
           a lot more
  swap     no deck of that name has it, but it beats a card in one of your Commander
           decks, by what EDHREC's decks with the same commander play (upgrades.py). It
           comes with the card to take out. The same pairing as the deck builder's
           Upgrade path (webui/upgrades.js): lands for lands, keeping enough ramp, draw
           and removal, and no Game Changers for a deck that has none.

Which of your copies sits in the deck isn't known, so "nicer" doesn't guess: a card counts
when it would be among the best copies you own, as many as your decks play.

A rule can also look for another member's decks ("@name" for all of theirs, "@name/deck id"
for one), so the owner can sort out cards that help them (for_member). Missing and nicer then
go by the cards that member owns. A card the decks here still need is never given away.

for_rules() works it all out for whoever is acting, as plain data: a sort run on the Pi
gets it with the rules (sort_rules.resolve), as the decks, the collection and EDHREC's
lists live on the server. find() answers for one card.
"""

import json
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import accounts, card_facts, looks
from .card_facts import name_key

log = logging.getLogger(__name__)

KINDS = ("missing", "nicer", "swap")
MUCH_MORE = 2.0          # the same look and finish is nicer only when worth this many times more...
MORE_DOLLARS = 2.0       # ...and this much more, so a 20 cent card isn't "nicer" than a 10 cent one
MIXED = 1.25             # foil against special art: the one worth this many times more is nicer
MAX_SWAPS = 40           # swaps per deck, as the Upgrade path shows
MIN_GAIN = 0.08          # as the Upgrade path pairs them...
PULL_GAIN = 0.2          # ...but a card is only worth pulling out of a pile when it helps this much
KEEP_BASICS = 5
MAX_NAMES = 20000        # cards sent along to the Pi at most
WORKED_FOR = 600         # seconds before the swaps are worked out again with nothing changed

# --- Is this copy nicer? ------------------------------------------------------------------
# A copy is (look, foil, price, proxy).


def nicer(a, b) -> bool:
    """Copy a is nicer than copy b."""
    (look, foil, price, proxy), (look2, foil2, price2, proxy2) = a[:4], b[:4]
    if proxy or proxy2:
        return bool(proxy2 and not proxy)
    better, worse = (look > look2) + (foil > foil2), (look < look2) + (foil < foil2)
    if better and worse:      # one is foil, the other has the special art
        if price is not None and price2 is not None:
            return price > price2 * MIXED
        return False
    if better or worse:
        return bool(better)
    return price is not None and price2 is not None and price >= price2 * MUCH_MORE and price - price2 >= MORE_DOLLARS


def _why(a, copies) -> str:
    """What makes it nicer than the copies it beats, in a few words."""
    beaten = [c for c in copies if nicer(a, c)]
    if all(c[3] for c in beaten):
        return "a real card for your proxy"
    old = max((c for c in beaten if not c[3]), key=lambda c: (c[0], c[1], c[2] or 0))
    bits = []
    if a[0] > old[0]:
        bits.append("special art" if a[0] == looks.SPECIAL else "extended art")
    if a[1] and not old[1]:
        bits.append("foil")
    return " and ".join(bits) or "worth more"


# --- The swaps (webui/upgrades.js plan, on the server) ---------------------------------------
TARGET = {"ramp": 10, "draw": 10, "removal": 8, "wipe": 2}
_I = re.IGNORECASE
_ROLES = {
    "ramp": re.compile(r"(\{T\}: add \{|add one mana|add \{[wubrgc]\}|search your library for (a|up to \w+) (basic )?lands? card"
                       r"|put (a|up to \w+) lands? cards? .*onto the battlefield|create (a|two|\w+) treasure)", _I),
    "draw": re.compile(r"\bdraws? (a|two|three|four|x|that many|\w+) cards?\b|\bdraw cards?\b", _I),
    "removal": re.compile(r"(destroy|exile) target (creature|permanent|nonland|artifact|enchantment|planeswalker|attacking)"
                          r"|deals? (\d+|x) damage to (any target|target creature)|target creature gets -\d+/-\d+"
                          r"|target (player|opponent) sacrifices", _I),
    "wipe": re.compile(r"(destroy|exile) all (creatures|nonland|permanents|other creatures)|all creatures get -"
                       r"|deals? (\d+|x) damage to each creature|each player sacrifices all|return all (nonland|creatures)", _I),
}


def _land(row) -> bool:
    return "Land" in str(row.get("t") or "").split(" // ")[0]


def _roles(row) -> list[str]:
    return [] if _land(row) else [k for k, words in _ROLES.items() if words.search(row.get("o") or "")]


def _popular(rank) -> float:
    return max(0.0, 1 - math.log10(rank) / 4.6) if rank else 0.0


def swaps_for(deck_text: str, recs: list[dict]) -> list[dict]:
    """[{add, cut, gain}], best first: cards worth having in this Commander deck, each with
    the card it would replace. `recs`: EDHREC's cards for its commander (upgrades.compact)."""
    from .decks import BASICS, BESIDE_SECTIONS, parse
    rows = [r for r in parse(deck_text) if r["section"] not in BESIDE_SECTIONS]
    commanders = [r["name"] for r in rows if r["section"] == "Commander"][:2]
    led = [f for f in map(card_facts.row, commanders) if f]
    if not led or not recs:
        return []
    ci = set("".join(f.get("ci") or "" for f in led))
    score = {name_key(r["n"]): r["inc"] + 0.8 * max(0, r["syn"]) for r in recs}
    in_deck = {name_key(r["name"]) for r in rows}
    counts = dict.fromkeys(TARGET, 0)
    spells, lands, basics, changer = [], [], {}, any(f.get("gc") for f in led)
    for r in rows:
        key = name_key(r["name"])
        if r["name"] in commanders:
            continue
        if key in BASICS:
            basics[r["name"]] = basics.get(r["name"], 0) + r["qty"]
            continue
        f = card_facts.row(r["name"])
        if f is None:
            continue                 # a card the list hasn't got: too new, or misspelled. Never the one to cut
        changer = changer or bool(f.get("gc"))
        roles = _roles(f)
        for k in roles:
            counts[k] += r["qty"]
        if f.get("b") or not set(f.get("ci") or "") <= ci:
            s = -1.0
        else:
            s = score.get(key, 0.02 + 0.12 * _popular(f.get("e")))
        (lands if _land(f) else spells).append({"name": r["name"], "score": s, "roles": roles})
    adds = []
    for r in recs:
        key, f = name_key(r["n"]), card_facts.row(r["n"])
        if (f and not f.get("b") and set(f.get("ci") or "") <= ci and key not in in_deck and key not in BASICS
                and (changer or not f.get("gc"))):
            adds.append({"name": r["n"], "score": score[key], "land": _land(f), "roles": _roles(f)})
    adds.sort(key=lambda a: -a["score"])
    spells.sort(key=lambda c: c["score"])
    lands.sort(key=lambda c: c["score"])
    out = []
    for a in adds:
        if len(out) >= MAX_SWAPS * 2:
            break
        bonus = 0.06 * sum(1 for k in a["roles"] if counts[k] < TARGET[k])
        if a["land"]:
            cut, most = (lands[0] if lands else None), max(basics, key=basics.get, default=None)
            if most and sum(basics.values()) > KEEP_BASICS and (cut is None or cut["score"] >= 0.2):
                cut = {"name": most, "score": 0.2, "basic": True}
            if cut is None or a["score"] - cut["score"] < MIN_GAIN:
                continue
            worth = cut["score"]
            if cut.get("basic"):
                basics[most] -= 1
            else:
                lands.pop(0)
        else:
            def keep(c):       # a deck short of ramp keeps its ramp, unless ramp comes in for it
                return c["score"] + 0.1 * sum(1 for k in c["roles"] if counts[k] <= TARGET[k] and k not in a["roles"])
            cut = min(spells[:15], key=keep, default=None)
            if cut is None or a["score"] + bonus - keep(cut) < MIN_GAIN:
                continue
            worth = keep(cut)
            spells.remove(cut)
            for k in cut["roles"]:
                counts[k] -= 1
            for k in a["roles"]:
                counts[k] += 1
        out.append({"add": a["name"], "cut": cut["name"], "gain": round(a["score"] + bonus - worth, 3)})
    out.sort(key=lambda s: -s["gain"])
    return [s for s in out[:MAX_SWAPS] if s["gain"] >= PULL_GAIN]


# EDHREC's lists are asked for in the background, one commander at a time, so neither a page
# nor the start of a run waits for them: a new deck's swaps are there a few seconds later.
online = False               # app.py switches it on when live lookups are on
_pool = ThreadPoolExecutor(1, thread_name_prefix="edhrec")
_asked: dict[str, float] = {}
_asked_lock = threading.Lock()
_arrived = 0                 # lists that came in since the start: the swaps are worked out again


def _recs(commander: str) -> list[dict]:
    from . import upgrades
    s = upgrades.slug(commander)
    if not s:
        return []
    out = upgrades.recommendations(commander, online=False).get("cards") or []
    try:
        old = time.time() - upgrades.cache_file(s).stat().st_mtime > upgrades.TTL
    except OSError:
        old = True
    if old and online:
        with _asked_lock:
            if time.time() - _asked.get(s, 0) < 3600:
                return out
            _asked[s] = time.time()
        _pool.submit(_fetch, commander)
    return out


def _fetch(commander: str):
    global _arrived
    from . import upgrades
    try:
        upgrades.recommendations(commander)
    except Exception:
        log.exception("Asking EDHREC about %s failed", commander)
    _arrived += 1


# --- What your decks could use -----------------------------------------------------------------

_swaps: dict = {}
_finds: dict = {}
_lock = threading.Lock()


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _all_swaps(decks_path) -> dict:
    """{name key: [[deck id, the card to take out]]}, the most helped deck first."""
    sign = (_mtime(decks_path), _mtime(card_facts.carddb.db_file()), _arrived, int(time.time() / WORKED_FOR))
    with _lock:
        hit = _swaps.get(str(decks_path))
    if hit and hit[0] == sign:
        return hit[1]
    from .decks import load_decks, parse
    found: dict[str, list] = {}
    for d in load_decks():
        text = d.get("text") or ""
        commander = next((r["name"] for r in parse(text) if r["section"] == "Commander"), None)
        if not commander:
            continue
        for s in swaps_for(text, _recs(commander)):
            found.setdefault(name_key(s["add"]), []).append((s["gain"], d["id"], s["cut"]))
    out = {k: [[deck, cut] for _, deck, cut in sorted(v, key=lambda x: -x[0])] for k, v in found.items()}
    with _lock:
        _swaps[str(decks_path)] = (sign, out)
    return out


def for_rules() -> dict:
    """What the decks of whoever is acting could use, as plain data (don't change it):
    {"decks": {id: name},
     "cards": {name key: {"decks": [ids], "need": copies they play together, "copies":
               [[look, foil, price, proxy, how many]] you own, "own": {printing: [real plain
               copies, real foil ones]}, "looks": {printing: look}}},
     "swaps": {name key: [[deck id, the card to take out]]}}"""
    from . import decks
    from .allocation import deck_needs
    from .library import _float, qty, read_rows, row_foil, row_id, row_proxy
    decks_path, collection = decks.decks_file(), accounts.collection_csv()
    swaps = _all_swaps(decks_path)
    sign = (_mtime(decks_path), str(collection), _mtime(collection), looks.mtime())
    with _lock:
        hit = _finds.get(str(decks_path))
    if hit and hit[0] == sign and hit[1] is swaps:
        return hit[2]
    saved = decks.load_decks()
    cards: dict[str, dict] = {}
    for d in saved:
        for key, (name, n) in deck_needs(d).items():
            c = cards.setdefault(key, {"decks": [], "need": 0, "copies": [], "own": {}, "looks": looks.special(name)})
            c["decks"].append(d["id"])
            c["need"] += n
    if cards:
        for r in read_rows(collection):
            c = cards.get(name_key(r.get("Name")))
            if c is not None:
                c["copies"].append([c["looks"].get(row_id(r), 0), row_foil(r), _float(r.get("Price CAD")),
                                    row_proxy(r), qty(r)])
                if not row_proxy(r):
                    c["own"].setdefault(row_id(r), [0, 0])[bool(row_foil(r))] += qty(r)
    out = {"decks": {d["id"]: str(d.get("name") or "Untitled deck") for d in saved}, "cards": cards, "swaps": swaps}
    with _lock:
        if len(_finds) > 50:
            _finds.clear()
        _finds[str(decks_path)] = (sign, swaps, out)
    return out


def member_of(deck) -> tuple[str, str]:
    """(username, deck id) of a deck condition for another member's decks: "@kim/abc" is
    ("kim", "abc"), "@kim" is ("kim", "") for any of them. ("", deck) for your own."""
    deck = str(deck or "")
    if not deck.startswith("@"):
        return "", deck
    who, _, deck_id = deck[1:].partition("/")
    return who, deck_id


def for_member(username: str) -> dict:
    """for_rules() for a member's decks, each named as theirs ("Kim's Dragons"). "mine" when
    the cards being sorted go to that member anyway. Empty when there's no such account."""
    if not accounts.enabled() or username not in accounts.usernames():
        return {}
    mine = username == accounts.current()
    with accounts.acting_as(username):
        out = for_rules()
    name = accounts.public(username)["name"]
    return {**out, "decks": {k: f"{name}'s {v}" for k, v in out["decks"].items()}, "mine": mine}


def clean(data) -> dict:
    """for_rules() as it came over the network: anything out of shape is left out."""
    out = _clean(data)
    others = data.get("others") if isinstance(data, dict) else None
    if isinstance(others, dict):
        out["others"] = {str(who)[:60]: _clean(v) | {"mine": isinstance(v, dict) and v.get("mine") is True}
                         for who, v in list(others.items())[:200]}
    return out


def _clean(data) -> dict:
    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    data = data if isinstance(data, dict) else {}
    part = {k: data[k] if isinstance(data.get(k), dict) else {} for k in ("decks", "cards", "swaps")}
    decks = {str(k)[:60]: str(v)[:80] for k, v in list(part["decks"].items())[:2000]}
    cards, swaps = {}, {}
    for key, c in list(part["cards"].items())[:MAX_NAMES]:
        try:
            cards[str(key)] = {
                "decks": [str(d) for d in c["decks"] if str(d) in decks], "need": int(c["need"]),
                "copies": [[int(look), bool(foil), num(price), bool(proxy), int(n)] for look, foil, price, proxy, n in c["copies"]],
                "looks": {str(i): int(v) for i, v in c["looks"].items()}}
            if isinstance(c.get("own"), dict):       # (an older server doesn't send it)
                cards[str(key)]["own"] = {str(i): [int(plain), int(shiny)] for i, (plain, shiny) in c["own"].items()}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    for key, s in list(part["swaps"].items())[:MAX_NAMES]:
        if isinstance(s, list):
            good = [[str(x[0]), str(x[1])[:150]] for x in s if isinstance(x, list) and len(x) == 2 and str(x[0]) in decks]
            if good:
                swaps[str(key)] = good
    return {"decks": decks, "cards": cards, "swaps": swaps}


def _look(card, listed: dict, live) -> int:
    known = listed.get(getattr(card, "id", None) or "", 0)
    if not known and live is not None and hasattr(live, "_cached"):    # a set newer than looks.json
        try:
            js = live._cached(card.id)
        except Exception:
            js = None
        known = looks.look_of(js) if js else 0
    return known


def _is_yours(c: dict, card, foil: bool, look: int) -> bool:
    """Sorting without saving: this card can be one of the copies you own. Only when it's the
    same printing and finish as one of them; another printing is another card, even when it
    looks no different (a loose Command Tower was taken for the one in a deck)."""
    if "own" in c:
        return bool(c["own"].get(getattr(card, "id", None) or "", (0, 0))[bool(foil)])
    return any(x[0] == look and x[1] == bool(foil) and not x[3] for x in c["copies"])


def _said(ids: list[str], names: dict) -> str:
    first = names.get(ids[0], "a deck")
    return first + (f" and {len(ids) - 1} more" if len(ids) > 1 else "")


def find(card, foil: bool, price, finds: dict | None, kinds=KINDS, deck: str = "", owned: bool = False,
         taken: dict | None = None, live=None) -> dict | None:
    """What this card could do for a deck: {"kind", "text", "decks" (ids), "copy"}, or None.
    `deck`: only this one, or another member's (member_of; the answer then has "who"). `owned`: this very card is in the collection already (it's being
    sorted again, or listed). `taken`: {name key: [copies]} found earlier in this run (note)."""
    if card is None or not finds:
        return None
    key = name_key(getattr(card, "name", ""))
    who, deck_id = member_of(deck)
    if who:
        theirs = (finds.get("others") or {}).get(who)
        if not theirs:
            return None
        if theirs.get("mine"):
            return find(card, foil, price, theirs, kinds, deck_id, owned, taken, live)
        mine = (finds.get("cards") or {}).get(key)
        if mine:
            owned = owned and _is_yours(mine, card, foil, _look(card, mine["looks"], live))
            got = sum(1 for x in (taken or {}).get(key) or [] if x[4] != "swap")
            if sum(x[4] for x in mine["copies"]) + got + (0 if owned else 1) <= mine["need"]:
                return None        # a deck here plays it, and there's no copy to spare
        before = {key: (taken or {}).get(f"@{who} {key}") or []}
        found = find(card, foil, price, theirs, kinds, deck_id, False, before, live)
        return found and {**found, "who": who}
    names, before = finds.get("decks") or {}, (taken or {}).get(key) or []
    c = (finds.get("cards") or {}).get(key)
    if c is not None and (not deck or deck in c["decks"]):
        ids = [deck] if deck else c["decks"]
        copies, need = c["copies"], c["need"]
        before = [x for x in before if x[4] != "swap"]
        me = (_look(card, c["looks"], live), bool(foil), price, False)
        # sorting without saving: cards that were never saved can be among them
        owned = owned and _is_yours(c, card, foil, me[0])
        have = sum(x[4] for x in copies)
        if not owned and have + len(before) < need:
            if "missing" in kinds:
                return {"kind": "missing", "text": f"Missing from {_said(ids, names)}", "decks": ids, "copy": [*me, "missing"]}
        if "nicer" in kinds and any(nicer(me, x) for x in copies):
            if owned:      # it is one of those copies itself: only the better ones, and its equals found before it
                ahead = (sum(x[4] for x in copies if nicer(x, me))
                         + sum(1 for x in before if not nicer(x, me) and not nicer(me, x)))
            else:
                ahead = sum(x[4] for x in copies if not nicer(me, x)) + sum(1 for x in before if not nicer(me, x))
            if ahead < need:
                return {"kind": "nicer", "text": f"Nicer copy for {_said(ids, names)}: {_why(me, copies)}",
                        "decks": ids, "copy": [*me, "nicer"]}
    # A deck without it could play it, once the decks that list it have theirs.
    owned = owned and (c is None or _is_yours(c, card, foil, _look(card, c["looks"], live)))
    spare = c is None or sum(x[4] for x in c["copies"]) + (0 if owned else 1) > c["need"]
    if "swap" in kinds and spare:
        before = [x for x in (taken or {}).get(key) or [] if x[4] == "swap"]
        found = [s for s in (finds.get("swaps") or {}).get(key) or [] if not deck or s[0] == deck]
        if len(before) < len(found):
            to, cut = found[len(before)]       # the next deck, when one copy went to the first already
            return {"kind": "swap", "text": f"Swap into {names.get(to, 'a deck')}: take out {cut}", "decks": [to],
                    "copy": [0, bool(foil), price, False, "swap"]}
    return None


def new_decks(old: dict | None, new: dict | None) -> dict | None:
    """The decks were edited while a run goes: `old` finds (the run's) with what the decks look
    for in `new`. None when nothing about the decks changed, or they're someone else's. The
    copies owned stay those from the start of the run: the ones it saved since are counted by
    the run itself (note)."""
    if not old or not new or not set(old.get("decks") or {}) & set(new.get("decks") or {}):
        return None
    out = _new_decks(old, new)
    others = dict(old.get("others") or {})
    for who, theirs in (new.get("others") or {}).items():
        if who in others:
            others[who] = _new_decks(others[who], theirs) | {"mine": others[who].get("mine") is True}
    if others:
        out["others"] = others
    same = json.dumps(out, sort_keys=True) == json.dumps(old, sort_keys=True)
    return None if same else out


def _new_decks(old: dict, new: dict) -> dict:
    had = old.get("cards") or {}
    cards = {key: c | {k: had[key][k] for k in ("copies", "own") if k in had[key]} if key in had else c
             for key, c in (new.get("cards") or {}).items()}
    return {"decks": new.get("decks") or {}, "cards": cards, "swaps": new.get("swaps") or {}}


def note(taken: dict, card, found: dict):
    """A run found this card for a deck: the next copy of it counts from there."""
    key = name_key(card.name)
    taken.setdefault(f"@{found['who']} {key}" if found.get("who") else key, []).append(found["copy"])
