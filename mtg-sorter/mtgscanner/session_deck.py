"""A deck out of the Scanner page's "This session" list: exactly the cards that were just
scanned or sorted, with "Make a deck" (Nic, 2026-12-29).

    GET  /api/session/deck   what the deck would hold, who could lead it, whose decks it can go in
    POST /api/session/deck   {name, commander, user, since}: save it as a deck

Anyone who may change their own cards can use it, on the machine's camera or on their own
phone's. The deck goes where the session's cards go (the "Cards go into" account), or into
the decks of whoever pressed; an admin may pick any account, as for the cards.

The cards needn't be saved to a collection: a deck is a list, so a Sort only run makes one
too. The Decks page then counts those cards as still to get, and the answer says how many.
"""

from types import SimpleNamespace

from flask import jsonify, request

from . import accounts, card_facts
from .deck_ideas import can_lead, type_group
from .decks import MAX_LINES, name_key, save_deck

GROUPS = ("Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Other", "Land")
MOST_NAMES = MAX_LINES - 20     # different cards: a longer list wouldn't be read back whole
COMMANDER_SIZE = 90             # around this many cards, the only possible leader is taken to lead


def pile(cards: list[dict], live=None) -> dict:
    """The session's cards as a deck holds them: each name once, with its copies."""
    found: dict[str, dict] = {}
    for c in cards:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        token = bool(card_facts.facts(SimpleNamespace(id=c.get("id"), name=name, set_code=c.get("set")), live)["token"])
        key = ("token " if token else "") + name_key(name)
        if key not in found:
            row = None if token else card_facts.row(name)
            found[key] = {"name": name, "qty": 0, "token": token, "group": type_group(row) if row else "Other",
                          "leads": bool(row and can_lead(row))}
        found[key]["qty"] += 1
    each = sorted(found.values(), key=lambda x: (GROUPS.index(x["group"]), x["name"].lower()))
    deck = [x for x in each if not x["token"]]
    count, leaders = sum(x["qty"] for x in deck), [x["name"] for x in deck if x["leads"]]
    return {"deck": deck, "tokens": [x for x in each if x["token"]], "count": count, "leaders": leaders,
            "leader": leaders[0] if len(leaders) == 1 and count >= COMMANDER_SIZE else "",
            "unsaved": sum(1 for c in cards if c.get("unsaved"))}


def deck_text(found: dict, commander: str = "") -> str:
    """The list as the Decks page reads it. Tokens go in their own section, outside the count."""
    lines = ["Commander", f"1 {commander}", ""] if commander else []
    lines.append("Deck")
    for x in found["deck"]:
        n = x["qty"] - (x["name"] == commander)
        if n:
            lines.append(f"{n} {x['name']}")
    if found["tokens"]:
        lines += ["", "Tokens"] + [f"{x['qty']} {x['name']}" for x in found["tokens"]]
    return "\n".join(lines) + "\n"


def add_session_deck_routes(app, session, goes_into, live=None):
    """`session()` gives (the session's cards, when its sort run started or 0), and
    `goes_into()` the account they are saved into, refusing someone else's scanner."""

    def people() -> list[dict]:
        """Whose decks it can go in, the default first. Empty while accounts are off."""
        if not accounts.enabled():
            return []
        me, into = accounts.current(), goes_into() or accounts.owner()
        first = [into] + ([me] if me and me != into else [])
        rest = [a["username"] for a in accounts.everyone() if a["username"] not in first] if accounts.can("admin") else []
        return [{"username": u, "name": accounts.public(u)["name"], "me": u == me} for u in first + rest]

    @app.get("/api/session/deck")
    def session_deck_look():
        who = people()
        cards, since = session()
        found = pile(cards, live)
        return jsonify({"count": found["count"], "tokens": sum(x["qty"] for x in found["tokens"]),
                        "names": len(found["deck"]), "leaders": found["leaders"], "leader": found["leader"],
                        "unsaved": found["unsaved"], "since": since, "people": who})

    @app.post("/api/session/deck")
    def session_deck_make():
        js = request.get_json(force=True, silent=True)
        js = js if isinstance(js, dict) else {}
        who = people()
        user = str(js.get("user") or "") or (who[0]["username"] if who else "")
        if who and user not in [p["username"] for p in who]:
            return jsonify({"error": "Only an admin can put a deck in someone else's account"}), 403
        cards, since = session()
        if "since" in js and js["since"] != since:
            return jsonify({"error": "A new sort run has started, so this list has changed. Open Make a deck again"}), 409
        found = pile(cards, live)
        if not found["count"]:
            return jsonify({"error": "There are no cards in this session to make a deck of"}), 400
        if len(found["deck"]) + len(found["tokens"]) > MOST_NAMES:
            return jsonify({"error": f"That's too many for one deck: {len(found['deck']):,} different cards. "
                                     f"A deck holds up to {MOST_NAMES}"}), 400
        commander = str(js.get("commander") or "")
        if commander and commander not in found["leaders"]:
            return jsonify({"error": f"{commander[:80]} can't lead this deck"}), 400
        name = str(js.get("name") or "").strip() or commander or "Scanned cards"
        if who:
            with accounts.acting_as(user):
                deck = save_deck(name, deck_text(found, commander))
        else:
            deck = save_deck(name, deck_text(found, commander))
        mine = not who or user == accounts.current()
        return jsonify({"id": deck["id"], "name": deck["name"], "count": found["count"], "mine": mine,
                        "owner": "" if mine else accounts.public(user)["name"]})
