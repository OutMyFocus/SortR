"""Bin names that follow the rules (Nic, 2026-12-31: "change the bin names depending on the
conditions that are saved on it").

A bin that gets upgrades for Kim's decks is called "Upgrades for Kim's decks", and gets a new
name when its rules change. His bin 3 was still "$10+ (valuable!)" long after its rule was
about something else. A name someone typed stays: those bins are listed in the rules' "named".

Rules saved before that list was kept have none: there, a name that no ready-made setup
gives counts as typed.
"""

import json

from . import accounts, sort_rules

LONGEST = 40
REST = "Everything else"
UNUSED = "Not used"

_PLURAL = {"Sorcery": "sorceries", "Kindred": "kindred cards", "Legendary": "legendaries", "Basic": "basic lands",
           "Snow": "snow cards"}
_BEFORE = ("Legendary", "Basic", "Snow", "Kindred")        # "legendary creatures"
_COLORS = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green", "M": "multicolor", "C": "colorless"}
_FLAGS = {"noprice": "no price", "foil": "foils", "copies": "extra copies", "wishlist": "my wishlist", "gc": "Game Changers"}


class _Unknown(Exception):
    """A deck or member this computer doesn't know: the name saved with the rules stays."""


def _list(words, last="and") -> str:
    words = list(dict.fromkeys(words))
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}" if words else ""


def _money(v) -> str:
    return f"${v:g}" if float(v).is_integer() else f"${v:.2f}"


def _range(lo, hi, say=lambda v: f"{v:g}") -> str:
    if lo and hi is not None:
        return f"{say(lo)} to {say(hi)}"
    return f"under {say(hi)}" if hi is not None else f"{say(lo)} and up" if lo is not None else ""


def _member(who: str) -> str:
    if not accounts.get(who):
        raise _Unknown(who)
    return accounts.public(who)["name"]


def _deck(deck: str) -> str:
    """"my decks", a deck's name, "Kim's decks" or "Kim's Goblins"."""
    if not deck:
        return "my decks"
    if deck.startswith("@"):
        from .decks import load_decks
        who, _, one = deck[1:].partition("/")
        name = _member(who)
        if not one:
            return f"{name}'s decks"
        with accounts.acting_as(who):
            found = next((d.get("name") for d in load_decks() if d["id"] == one), None)
        if not found:
            raise _Unknown(deck)
        return f"{name}'s {found}"
    found = sort_rules.deck_info().get(deck)
    if not found:
        raise _Unknown(deck)
    return found["name"]


def _types(c) -> str:
    types = [t for t in c["types"] if not (t == "Basic" and "Land" in c["types"] and c["mode"] != "all")]
    if c["mode"] == "all":
        nouns = [t for t in types if t not in _BEFORE]
        if nouns:
            front = [t.lower() for t in types if t in _BEFORE] + [t.lower() for t in nouns[:-1]]
            return " ".join(front + [_PLURAL.get(nouns[-1], nouns[-1].lower() + "s")])
    return _list([_PLURAL.get(t, t.lower() + "s") for t in types])


def _say(c: dict) -> str:
    """A few words for one condition ("" when it asks for nothing)."""
    f = c["f"]
    if f in _FLAGS:
        return _FLAGS[f]
    if f == "price":
        return _range(c["min"], c["max"], _money)
    if f == "type":
        return _types(c)
    if f == "finds":
        what = {("missing",): "missing cards", ("nicer",): "nicer copies", ("swap",): "swaps"}.get(tuple(c["kinds"]), "upgrades")
        return f"{what} for {_deck(c['deck'])}" if c["kinds"] else ""
    if f == "deck":
        return f"fits {_deck(c['deck'])}" if c["how"] == "colors" else f"cards in {_deck(c['deck'])}"
    if f == "trade":
        return f"trades with {_member(c['who'])}" if c["who"] else "accepted trades"
    if f in ("color", "identity"):
        return _list([_COLORS[x] for x in c["colors"]], "and" if c["mode"] == "all" else "or") + " cards" if c["colors"] else ""
    if f == "rarity":
        return _list([{"mythic": "mythics", "special": "specials", "bonus": "bonus cards"}.get(v, v + "s") for v in c["values"]])
    if f == "set":
        return _list(c["values"]) + " cards" if c["values"] else ""
    if f == "ncolors":
        said = _range(c["min"], c["max"])
        return f"{said} colors" if said else ""
    if f == "mv":
        said = _range(c["min"], c["max"])
        return f"mana value {said}" if said else ""
    if f == "edhrec":
        return f"EDHREC top {c['max']}"
    if f == "format":
        return f"{c['format']} {c['status'].replace('_', ' ')}"
    if f == "name" and c["mode"] == "list":
        return "my card list"
    if f == "typeline":
        return c["text"] + " cards" if c["text"] else ""
    return f"“{c['text']}” cards" if c.get("text") else ""     # name, rules text


def _rule(r: dict, top) -> str:
    """A rule in a few words. `top`: rules above took every card from this price up."""
    said = []
    for c in r["conds"]:
        if c["f"] == "price" and not c["not"] and r["match"] != "any" and top is not None:
            c = {**c, "max": top if c["max"] is None else min(top, c["max"])}
        if c["f"] == "noprice" and c["not"]:
            c = {**c, "not": False}
            words = "cards with a price"
        else:
            words = _say(c)
        if words:
            said.append((c["f"] in ("price", "foil"), bool(c["not"]), words))
    if r["match"] != "any" and not all(turned for _, turned, _ in said):
        said = [x for x in said if not x[1]]                         # "lands", not "lands, not foils"
    said = [f"not {w}" if turned else w for _, turned, w in sorted(said, key=lambda x: x[0])]    # "lands, under $1"
    return (" or " if r["match"] == "any" else ", ").join(dict.fromkeys(said))


def _first_up(text: str) -> str:
    return text[:1].upper() + text[1:]


def _short(parts: list[str], rest: bool) -> str:
    """The parts as one name that fits: what doesn't is "and more"."""
    end = " and the rest" if rest else ""
    if len(parts) > 1:
        parts = ["trades" if p == "accepted trades" else p for p in parts]
    for n in range(len(parts), 0, -1):
        tail = end if n == len(parts) else " and more"
        listed = ", ".join(parts[:n]) if tail or " and " in parts[n - 1] else _list(parts[:n])
        said = listed + tail
        if len(said) <= LONGEST:
            return _first_up(said)
    return _first_up(parts[0][:LONGEST - 1].rsplit(" ", 1)[0].rstrip(" ,") + "…")


def _for_one_deck(rules_here: list[dict]) -> str | None:
    """The deck, when a bin has several rules and they are all for the same one."""
    decks = {next((c["deck"] for c in r["conds"] if c["f"] in ("finds", "deck") and not c["not"]), "") for r in rules_here}
    return decks.pop() or None if len(rules_here) > 1 and len(decks) == 1 else None


def from_rules(rules: dict, b: int) -> str | None:
    """The name bin `b` gets from its rules, or None when they name a deck not known here."""
    parts, here, top = [], [], None
    try:
        for r in rules["rules"]:
            if not r["on"]:
                continue
            if r["bin"] == b:
                here.append(r)
                parts.append(_rule(r, top) or "every card")
            only = r["conds"][0] if len(r["conds"]) == 1 else None
            if only and only["f"] == "price" and not only["not"] and only["max"] is None and only["min"]:
                top = only["min"] if top is None else min(top, only["min"])
        if deck := _for_one_deck(here):
            parts = [f"for {_deck(deck)}"]
    except _Unknown:
        return None
    w = rules.get("wanted") or {}
    if w.get("on") and w["bin"] == b:
        parts = ["wanted cards"] + ([] if w["only"] else parts)
    parts = list(dict.fromkeys(parts))
    rest = rules["fallback"] == b
    if not parts:
        return REST if rest else UNUSED
    return _short(parts, rest)


def _setups() -> list[dict]:
    return [sort_rules.default_rules()] + [sort_rules.clean(p[2]) for p in sort_rules.PRESETS.values() if p[2]]


def _same(a: dict, b: dict) -> bool:
    return a["rules"] == b["rules"] and a["fallback"] == b["fallback"]


def settle(rules: dict) -> dict:
    """The rules with every bin's name up to date, and "named": the bins whose name was
    typed. A ready-made setup nobody changed keeps the names it came with."""
    setups = _setups()
    names, named = dict(rules["names"]), rules.get("named")
    new = {b: from_rules(rules, int(b)) for b in names if int(b) in sort_rules.BINS}
    if named is None:
        given = {b: {s["names"].get(b) for s in setups} | {f"Bin {b}", "End bin", UNUSED, new.get(b)} for b in names}
        named = [b for b in new if names[b] not in given[b]]
    wanted_on = (rules.get("wanted") or {}).get("on")
    setup = None if wanted_on else next((s for s in setups if _same(s, rules)), None)
    for b, name in new.items():
        if b in named:
            continue
        if setup and name != UNUSED:
            names[b] = setup["names"][b]
        elif name:
            names[b] = name
    return {**rules, "names": names, "named": sorted(named)}


def stamp(who: str | None):
    """Changes when a deck or an account is renamed: names are made again then."""
    from . import decks
    out = []
    try:
        with accounts.acting_as(who):
            for path in (decks.decks_file(), accounts.users_file()):
                out.append(path.stat().st_mtime if path.exists() else None)
    except (OSError, ValueError):
        pass
    return json.dumps(out)
