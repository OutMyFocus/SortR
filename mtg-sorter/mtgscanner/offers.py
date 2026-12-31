"""Trades between members: one member picks cards from another member's collection (and
some of their own to give), and sends an offer. The other member accepts, declines or
answers with a counter offer; the one who sent it can cancel it while it's open. On
accept the cards move between the two collections, condition, language and tags and all.

Every offer is in data/trade_offers.json (one file for everyone: an offer belongs to two
people). The Trades page is /offers.
"""

import json
import threading
import time
import uuid
from pathlib import Path

from flask import jsonify, request, send_from_directory

from . import accounts, config, region
from .collection import COLLECTION_LOCK
from .decks import write_json
from .library import holdings, read_rows, row_key, split_key, take_copies, write_rows

MAX_CARDS = 200        # different printings on one side of an offer
MAX_OPEN = 50          # open offers one member can have sent at once
MAX_KEPT = 2000        # offers kept in the file (the oldest finished ones go first)
OPEN = "open"
OWED_DAYS = 60         # an accepted trade's cards are looked for this long (they've been handed over by then)
_lock = threading.RLock()


def offers_file() -> Path:
    return config.DATA_DIR / "trade_offers.json"


def load() -> list[dict]:
    try:
        items = json.loads(offers_file().read_text(encoding="utf-8")).get("offers", [])
        return [o for o in items if isinstance(o, dict) and o.get("id")]
    except (OSError, ValueError, AttributeError):
        return []


_kept: dict = {"stamp": None, "offers": []}


def owed(me: str | None, who: str = "") -> list[dict]:
    """The cards `me` still has to hand over (to `who`, or to anyone): the accepted trades of
    the last OWED_DAYS, oldest first, [{id, to, name, cards: [{key, qty, name, foil}]}]. In the app
    those cards moved when the trade was accepted; on the table someone has to find them, so
    a Bins rule can pull them out. Proxies are left out: the sorter can't tell them apart."""
    if not me:
        return []
    try:
        st = offers_file().stat()
        stamp = (str(offers_file()), st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    if _kept["stamp"] != stamp:         # asked once a card: the file is read when it changes
        _kept.update(stamp=stamp, offers=[o for o in load() if o.get("status") == "accepted"])
    out, since = [], time.time() - OWED_DAYS * 86400
    for o in sorted(_kept["offers"], key=lambda o: o.get("updated", 0)):
        if me not in (o.get("from"), o.get("to")) or o.get("updated", 0) < since:
            continue
        mine, to = (o.get("give"), o["to"]) if o.get("from") == me else (o.get("get"), o["from"])
        cards = [{"key": c["key"], "qty": c["qty"], "name": c["name"], "foil": bool(c.get("foil"))}
                 for c in mine or [] if not c.get("proxy")]
        if cards and (not who or to == who):
            out.append({"id": "trade:" + o["id"], "to": to, "name": name_of(to), "cards": cards})
    return out


def _save(items: list[dict]):
    if len(items) > MAX_KEPT:
        done = [o for o in items if o.get("status") != OPEN]
        drop = {o["id"] for o in sorted(done, key=lambda o: o.get("updated", 0))[:len(items) - MAX_KEPT]}
        items = [o for o in items if o["id"] not in drop]
    write_json(offers_file(), {"offers": items})


def name_of(username: str) -> str:
    a = accounts.get(username) or {}
    return a.get("name") or username


class OfferError(Exception):
    """A refusal with words written here for the page (never an exception's own text)."""
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.message = msg
        self.status = status


def _cards_of(scanner, username: str) -> dict[str, dict]:
    with scanner.lock:
        rows = read_rows(accounts.collection_csv(username))
    return {c["key"]: c for c in holdings(rows, scanner.matcher, scanner.vault, getattr(scanner, "live", None))}


def _side(scanner, username: str, picks) -> list[dict]:
    """The cards one side puts in: {key: qty} checked against what they have now."""
    if picks in (None, {}, []):
        return []
    if not isinstance(picks, dict) or len(picks) > MAX_CARDS:
        raise OfferError(f"Pick up to {MAX_CARDS} different cards on each side")
    have = _cards_of(scanner, username)
    out = []
    for key, n in picks.items():
        key = str(key)
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n != int(n) or n < 1:
            raise OfferError("Each card needs how many (a whole number, 1 or more)")
        try:
            split_key(key)
        except ValueError:
            raise OfferError("Unknown card") from None
        card = have.get(key)
        if not card:
            raise OfferError(f"{name_of(username)} doesn't have one of those cards any more", 409)
        if n > card["qty"]:
            raise OfferError(f"{name_of(username)} has only {card['qty']} {card['name']}", 409)
        out.append({"key": key, "qty": int(n), "name": card["name"], "set": card["set"], "number": card["number"],
                    "foil": card["foil"], "proxy": card["proxy"], "price": card["price"], "image": card.get("image", "")})
    return out


def value(cards: list[dict]) -> float:
    return round(sum((c.get("price") or 0) * c["qty"] for c in cards if not c.get("proxy")), 2)


def _in_my_money(cards: list[dict], currency: str) -> list[dict]:
    """An offer's cards were priced in the sender's money: show them in the viewer's."""
    mine = region.current()["currency"]
    if not currency or currency == mine:
        return cards
    return [c | {"price": region.convert(c.get("price"), currency, mine)} for c in cards]


def public(o: dict, me: str) -> dict:
    give, get = _in_my_money(o["give"], o.get("currency", "")), _in_my_money(o["get"], o.get("currency", ""))
    return o | {"from_name": name_of(o["from"]), "to_name": name_of(o["to"]), "mine": o["from"] == me,
                "give": give, "get": get, "give_value": value(give), "get_value": value(get)}


def where(username: str) -> dict:
    """A member's place, for the Trades page: "Laval, Canada" and how close to the viewer."""
    return region.load(username)


def nearness(me: str, username: str) -> int:
    """0 same city, 1 same country, 2 same part of the world, 3 farther (region.closeness)."""
    return region.closeness(where(me), where(username))


NEAR_WORDS = {0: "Same city", 1: "Same country", 2: "Nearby country", 3: ""}


MATCH_CARDS = 40       # cards shown on each side of one suggested trade


def _spare(scanner, username: str) -> tuple[list[dict], dict[str, list[str]]]:
    """What a member could part with, and what they're after.

    Could part with: every real card in their trade binder, and copies of a card past what
    their own decks use (never a card they still want themselves). Each card comes with
    "qty" (how many are free) and "for_trade". After: {name key: [why]}, why being
    "wishlist" or a deck's name."""
    from . import allocation, decks, play, wishlist
    with accounts.acting_as(username):
        cards = list(_cards_of(scanner, username).values())
        binder = {play._binder_key(c) for c in play.load_binder()}
        wants: dict[str, list[str]] = {k: ["wishlist"] for k in wishlist.wanted_names()}
        for key, names in decks.deck_needs().items():
            wants.setdefault(key, []).extend(names)
        with scanner.lock:
            rows = read_rows(accounts.collection_csv(username))
        used = {k: u["need"] for k, u in allocation.uses(decks.load_decks(), rows).items()}
    owned: dict[str, int] = {}
    for c in cards:
        if not c["proxy"]:
            owned[decks.name_key(c["name"])] = owned.get(decks.name_key(c["name"]), 0) + c["qty"]
    out = []
    for c in sorted(cards, key=lambda c: -(c["price"] or 0)):
        if c["proxy"]:
            continue
        key = decks.name_key(c["name"])
        for_trade = play._binder_key(c) in binder
        free = c["qty"] if for_trade else 0 if key in wants else min(c["qty"], owned[key] - used.get(key, 0))
        if free > 0:
            owned[key] -= 0 if for_trade else free        # two printings never share one spare copy
            out.append({"key": c["key"], "qty": free, "name": c["name"], "set": c["set"], "number": c["number"],
                        "foil": c["foil"], "price": c["price"], "image": c.get("image", ""), "for_trade": for_trade})
    return out, wants


def matches(scanner, me: str) -> list[dict]:
    """Trades that would work, one entry per member: their spare cards you're after ("get")
    and your spare cards they're after ("give"). Members with nothing either way are left
    out; the ones where both sides gain come first."""
    def side(spare, wants):
        hits = [c | {"why": wants[k]} for c in spare if (k := name_key(c["name"])) in wants]
        hits.sort(key=lambda c: (not c["for_trade"], -(c["price"] or 0)))
        return hits

    from .decks import name_key
    with region.priced_for(me):   # everyone's cards in my money
        mine, my_wants = _spare(scanner, me)
        others = {u: _spare(scanner, u) for u in accounts.circle(me) if u != me}
    out = []
    for u in others:
        if u == me:
            continue
        theirs, their_wants = others[u]
        get, give = side(theirs, my_wants), side(mine, their_wants)
        if get or give:
            near = nearness(me, u)
            out.append({"username": u, "name": name_of(u), "get": get[:MATCH_CARDS], "give": give[:MATCH_CARDS],
                        "get_count": len(get), "give_count": len(give),
                        "get_value": value(get), "give_value": value(give),
                        "where": where(u)["label"], "near": near, "near_words": NEAR_WORDS[near]})
    # Members close by first (a trade in person beats shipping), then trades good for both.
    out.sort(key=lambda m: (m["near"], not (m["get"] and m["give"]), -(m["get_value"] + m["give_value"])))
    return out


def send(scanner, me: str, to: str, give, get, note="", counter_of="") -> dict:
    to = str(to or "").strip().lower()
    if to == me:
        raise OfferError("Pick someone else to trade with")
    if to not in accounts.circle(me):
        raise OfferError(f"There's no account called {to}", 404)
    with region.priced_for(me):   # both sides in the sender's money (saved with the offer)
        give_cards, get_cards = _side(scanner, me, give), _side(scanner, to, get)
        currency = region.current()["currency"]
    if not give_cards and not get_cards:
        raise OfferError("Pick at least one card")
    with _lock:
        items = load()
        old = None
        if counter_of:
            old = next((o for o in items if o["id"] == counter_of), None)
            if not old or old["status"] != OPEN or old["to"] != me or old["from"] != to:
                raise OfferError("That offer can't be answered any more", 409)
        elif sum(1 for o in items if o["from"] == me and o["status"] == OPEN) >= MAX_OPEN:
            raise OfferError(f"You have {MAX_OPEN} offers waiting already: cancel some first")
        now = time.time()
        offer = {"id": uuid.uuid4().hex[:12], "from": me, "to": to, "give": give_cards, "get": get_cards,
                 "note": str(note or "").strip()[:500], "status": OPEN, "created": now, "updated": now,
                 "counter_of": old["id"] if old else "", "currency": currency}
        if old:
            old.update(status="countered", updated=now, replaced_by=offer["id"])
        items.append(offer)
        _save(items)
    return offer


def _drop_from_binder(username: str, keys_gone: list[str]):
    """Cards someone no longer has come off their trade binder (the Wishlist page)."""
    from . import play
    ids = {split_key(k)[:2] for k in keys_gone}
    with accounts.acting_as(username):
        for c in play.load_binder():
            if (c.get("card_id"), bool(c.get("foil"))) in ids:
                play.remove_from_binder(c["id"])


def accept(scanner, me: str, offer_id: str) -> dict:
    with _lock:
        items = load()
        o = next((x for x in items if x["id"] == offer_id), None)
        if not o or o["to"] != me:
            raise OfferError("No such offer", 404)
        if o["status"] != OPEN:
            raise OfferError("That offer isn't open any more", 409)
        a, b = o["from"], o["to"]
        pa, pb = accounts.collection_csv(a), accounts.collection_csv(b)
        with scanner.lock, COLLECTION_LOCK:
            rows_a, rows_b = read_rows(pa), read_rows(pb)
            rows_a, from_a, short_a = take_copies(rows_a, {c["key"]: c["qty"] for c in o["give"]})
            rows_b, from_b, short_b = take_copies(rows_b, {c["key"]: c["qty"] for c in o["get"]})
            if short_a or short_b:
                who = name_of(a) if short_a else name_of(b)
                raise OfferError(f"{who} doesn't have all of those cards any more, so nothing was traded. "
                                 "Send a new offer.", 409)
            when = time.strftime("%Y-%m-%d %H:%M:%S")

            def arrive(rows, giver):
                # What the giver paid and where their sorter put it don't come along
                return [dict(r, **{"Purchase price": "", "Bin": "", "Source": f"Trade with {name_of(giver)}",
                                   "Scanned at": when}) for r in rows]
            write_rows(pa, rows_a + arrive(from_b, b))
            write_rows(pb, rows_b + arrive(from_a, a))
            left_a = {k for k in (c["key"] for c in o["give"])
                      if not any(row_key(r) == k for r in rows_a)}
            left_b = {k for k in (c["key"] for c in o["get"])
                      if not any(row_key(r) == k for r in rows_b)}
        o.update(status="accepted", updated=time.time())
        _save(items)
    try:
        _drop_from_binder(a, sorted(left_a))
        _drop_from_binder(b, sorted(left_b))
    except Exception:   # the trade itself is done; a stale binder entry is harmless
        pass
    return o


def close(me: str, offer_id: str, action: str) -> dict:
    with _lock:
        items = load()
        o = next((x for x in items if x["id"] == offer_id), None)
        if not o or me not in (o["from"], o["to"]):
            raise OfferError("No such offer", 404)
        if o["status"] != OPEN:
            raise OfferError("That offer isn't open any more", 409)
        if action == "decline" and o["to"] != me:
            raise OfferError("Only the person it was sent to can decline it", 403)
        if action == "cancel" and o["from"] != me:
            raise OfferError("Only the person who sent it can cancel it", 403)
        o.update(status="declined" if action == "decline" else "cancelled", updated=time.time())
        _save(items)
    return o


def install(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def answer():
        me = accounts.current()
        mine = [public(o, me) for o in load() if me in (o["from"], o["to"])]
        mine.sort(key=lambda o: o.get("updated", 0), reverse=True)
        members = [{"username": u, "name": name_of(u), "where": where(u)["label"], "near": nearness(me, u)}
                   for u in accounts.circle(me) if u != me]
        members.sort(key=lambda m: m["near"])   # members close by first
        return jsonify({"accounts": accounts.enabled(), "me": me, "members": members, "offers": mine,
                        "guest": accounts.guest(me),
                        "waiting": sum(1 for o in mine if o["status"] == OPEN and o["to"] == me)})

    def guarded(fn):
        if not accounts.enabled() or not accounts.current():
            return jsonify({"error": "Trades between members need accounts (Settings, Accounts)"}), 400
        try:
            fn()
        except OfferError as e:
            return jsonify({"error": e.message}), e.status
        return answer()

    @app.get("/api/offers/wants")
    def offers_wants():
        """The cards someone is after, by name: their wishlist, and what their decks are still
        short of. Yours, or a member's with X-View-Account (to offer them what they want)."""
        from . import decks, wishlist
        return jsonify({"user": accounts.current(), "wishlist": sorted(wishlist.wanted_names()),
                        "decks": decks.deck_needs()})

    @app.get("/api/offers/matches")
    def offers_matches():
        """Trades that would work between you and each member (see matches())."""
        if not accounts.enabled() or not accounts.current():
            return jsonify({"matches": []})
        return jsonify({"matches": matches(scanner, accounts.current())})

    @app.get("/offers")
    def offers_page():
        return send_from_directory(web_dir, "offers.html")

    @app.get("/api/offers")
    def offers_list():
        if not accounts.enabled() or not accounts.current():
            return jsonify({"accounts": False, "me": None, "members": [], "offers": [], "waiting": 0})
        return answer()

    def tell(o: dict, what: str):
        """A notification on the other person's phone (push.py), if they turned those on."""
        from . import push

        def cards(side):
            names = ", ".join(f"{c['qty']}x {c['name']}" if c.get("qty", 1) > 1 else c["name"] for c in side[:3])
            return names + (f" and {len(side) - 3} more" if len(side) > 3 else "")
        if what in ("sent", "countered"):
            title = f"{name_of(o['from'])} " + ("sent you a trade offer" if what == "sent" else "answered with another offer")
            parts = [o["give"] and "You get " + cards(o["give"]), o["get"] and "for " + cards(o["get"])]
            push.notify(o["to"], "trades", title, " ".join(p for p in parts if p), "/offers", "offer-" + o["id"])
        else:
            title = f"{name_of(o['to'])} {'accepted' if what == 'accepted' else 'declined'} your trade offer"
            body_text = "The cards are in your collections now." if what == "accepted" else ""
            push.notify(o["from"], "trades", title, body_text, "/offers", "offer-" + o["id"])

    @app.post("/api/offers/send")
    def offers_send():
        js = body()

        def go():
            o = send(scanner, accounts.current(), js.get("to"), js.get("give"), js.get("get"),
                     js.get("note", ""), str(js.get("counter_of") or ""))
            tell(o, "countered" if o.get("counter_of") else "sent")
        return guarded(go)

    @app.post("/api/offers/answer")
    def offers_answer():
        js = body()
        action, oid = str(js.get("action") or ""), str(js.get("id") or "")
        if action not in ("accept", "decline", "cancel"):
            return jsonify({"error": "Accept, decline or cancel"}), 400
        me = accounts.current()

        def go():
            o = accept(scanner, me, oid) if action == "accept" else close(me, oid, action)
            if o["status"] in ("accepted", "declined"):
                tell(o, o["status"])
        return guarded(go)
