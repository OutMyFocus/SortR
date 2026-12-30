"""Places (the /places page): where each card is kept.

A place is a box, a binder, a deck box or anything else you name ("Box B", "Trade binder").
Every saved copy has a Location column in collection.csv; blank means "not put away yet".

The quick way to fill it in: a sort run (or a scanning session by hand) leaves the cards in
bins or piles, and each saved row already says which one (its Bin column). When you empty
a bin into a box, tell the Places page "Bin 2 went into Box B": every card from that bin
that has no place yet gets that place. Later, "Where is this card?" answers with the box.

Places are per account (places.json next to the account's collection), like the cards.
"""

import json
import threading

from flask import jsonify, request, send_from_directory

from . import accounts
from .collection import COLLECTION_LOCK
from .decks import write_json
from .history import sessions
from .library import qty, read_rows, row_foil, row_id, row_proxy, write_rows
from .name_search import Names

FILE_NAME = "places.json"
KINDS = ("box", "binder", "deck", "other")
MAX_PLACES = 200
MAX_NAME = 40
_lock = threading.Lock()


def places_file():
    return accounts.user_file(FILE_NAME)


def clean_name(text) -> str:
    """A place's name: one line, no commas (they'd split it in a spreadsheet's eyes), at
    most MAX_NAME letters."""
    return " ".join(str(text or "").replace(",", " ").split())[:MAX_NAME].strip()


def location(row: dict) -> str:
    return (row.get("Location") or "").strip()


def load_places() -> list[dict]:
    """[{name, kind}] in the order they were added."""
    try:
        data = json.loads(places_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for p in data.get("places", []) if isinstance(data, dict) else []:
        name = clean_name(p.get("name") if isinstance(p, dict) else "")
        if name and name.lower() not in seen:
            seen.add(name.lower())
            kind = p.get("kind") if p.get("kind") in KINDS else "box"
            out.append({"name": name, "kind": kind})
    return out


def _save(places: list[dict]):
    write_json(places_file(), {"places": places})


def _find(places: list[dict], name: str) -> dict | None:
    return next((p for p in places if p["name"].lower() == name.lower()), None)


def add_place(name, kind="box") -> dict:
    name = clean_name(name)
    if not name:
        raise ValueError("Give the place a name, like Box A or Trade binder")
    with _lock:
        places = load_places()
        found = _find(places, name)
        if found:
            return found
        if len(places) >= MAX_PLACES:
            raise ValueError(f"That's {MAX_PLACES} places already: delete one first")
        place = {"name": name, "kind": kind if kind in KINDS else "box"}
        _save(places + [place])
        return place


def rename_place(path, name, to) -> int:
    """Rename a place, and every card in it. Returns how many cards moved with it."""
    name, to = clean_name(name), clean_name(to)
    if not to:
        raise ValueError("Give the place a name")
    with _lock:
        places = load_places()
        place = _find(places, name)
        if place is None:
            raise LookupError("That place isn't in the list")
        other = _find(places, to)
        if other is not None and other is not place:
            raise ValueError(f"There is a place called {other['name']} already")
        place["name"] = to
        _save(places)
    return _relabel(path, name, to)


def delete_place(path, name) -> int:
    """Take a place off the list. Its cards stay in the collection, with no place."""
    name = clean_name(name)
    with _lock:
        places = load_places()
        if _find(places, name) is None:
            raise LookupError("That place isn't in the list")
        _save([p for p in places if p["name"].lower() != name.lower()])
    return _relabel(path, name, "")


def _relabel(path, old: str, new: str) -> int:
    moved = 0
    with COLLECTION_LOCK:
        rows = read_rows(path)
        for r in rows:
            if location(r).lower() == old.lower() and location(r):
                r["Location"] = new
                moved += qty(r)
        if moved:
            write_rows(path, rows)
    return moved


def _last_session(rows: list[dict]):
    """(start, end) of the newest scanning session as ISO texts, or None."""
    found = sessions(rows)
    return (found[0]["start"], found[0]["end"]) if found else None


def _in_span(row: dict, span) -> bool:
    at = (row.get("Scanned at") or "").strip()
    return bool(span) and span[0] <= at <= span[1]


def waiting(rows: list[dict]) -> list[dict]:
    """The bins (or piles) with cards that have no place yet, fullest first:
    [{bin, cards, last: cards of the newest session, newest: ISO time}]."""
    span = _last_session(rows)
    out: dict[str, dict] = {}
    for r in rows:
        label = (r.get("Bin") or "").strip()
        if location(r) or not label:
            continue
        w = out.setdefault(label, {"bin": label, "cards": 0, "last": 0, "newest": ""})
        w["cards"] += qty(r)
        if _in_span(r, span):
            w["last"] += qty(r)
        w["newest"] = max(w["newest"], (r.get("Scanned at") or "").strip())
    return sorted(out.values(), key=lambda w: (-w["last"], -w["cards"], w["bin"]))


def put_away(path, bin_label: str, place: str, only_last: bool = False) -> int:
    """Every card saved into that bin that has no place yet now lives in `place` (only the
    newest session's cards when only_last). Returns how many cards that was."""
    bin_label = str(bin_label or "").strip()
    place = add_place(place)["name"]
    if not bin_label:
        raise ValueError("Pick the bin you emptied")
    moved = 0
    with COLLECTION_LOCK:
        rows = read_rows(path)
        span = _last_session(rows) if only_last else None
        for r in rows:
            if location(r) or (r.get("Bin") or "").strip() != bin_label:
                continue
            if only_last and not _in_span(r, span):
                continue
            r["Location"] = place
            moved += qty(r)
        if moved:
            write_rows(path, rows)
    return moved


def counts(rows: list[dict]) -> tuple[dict[str, int], int]:
    """({place name in lower case: cards}, cards with no place)."""
    by: dict[str, int] = {}
    loose = 0
    for r in rows:
        where = location(r).lower()
        if where:
            by[where] = by.get(where, 0) + qty(r)
        else:
            loose += qty(r)
    return by, loose


def find(rows: list[dict], text: str, limit: int = 40) -> list[dict]:
    """Cards whose name fits `text` (typos forgiven, like every other search), with where each copy is:
    [{name, set, number, foil, proxy, id, qty, where: [{place, qty}]}], "" = no place yet."""
    names = Names(sorted({(r.get("Name") or "").strip() for r in rows}, key=str.lower))
    order = names.find(text or "") or names.close(text or "")
    place = {name: i for i, name in enumerate(order)}
    if not place:
        return []
    out: dict[tuple, dict] = {}
    for r in rows:
        name = (r.get("Name") or "").strip()
        if name not in place:
            continue
        key = (row_id(r), row_foil(r), row_proxy(r))
        c = out.setdefault(key, {"name": name, "set": (r.get("Set code") or "").upper(),
                                 "number": r.get("Collector number") or "", "foil": key[1], "proxy": key[2],
                                 "id": (r.get("Scryfall ID") or "").strip(), "qty": 0, "_where": {}})
        c["qty"] += qty(r)
        w = c["_where"].setdefault(location(r).lower(), [location(r), 0, (r.get("Bin") or "").strip()])
        w[1] += qty(r)
    found = sorted(out.values(), key=lambda c: (place[c["name"]], c["set"]))
    for c in found:
        c["where"] = [{"place": w[0], "qty": w[1], "bin": "" if w[0] else w[2]}
                      for w in sorted(c.pop("_where").values(), key=lambda w: (not w[0], w[0].lower()))]
    return found[:limit]


def add_places_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def rows():
        with scanner.lock:
            return read_rows(accounts.collection_csv())

    def answer(**more):
        found = rows()
        by, loose = counts(found)
        places = load_places()
        known = {p["name"].lower() for p in places}
        # a place typed on the Collection page (or in a spreadsheet) that isn't on the list yet
        extra = sorted({(r.get("Location") or "").strip() for r in found
                        if (r.get("Location") or "").strip().lower() not in known | {""}}, key=str.lower)
        seen = set()
        for name in extra:
            if name.lower() not in seen:
                seen.add(name.lower())
                places.append({"name": name, "kind": "other"})
        return jsonify({
            "places": [p | {"cards": by.get(p["name"].lower(), 0)} for p in places],
            "waiting": waiting(found),
            "unplaced": loose,
            "cards": loose + sum(by.values()),
            "kinds": list(KINDS),
        } | more)

    def changing(action):
        try:
            with scanner.lock:
                out = action()
        except LookupError as e:
            return jsonify({"error": str(e)}), 404
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer(**(out or {}))

    @app.get("/places")
    def places_page():
        return send_from_directory(web_dir, "places.html")

    @app.get("/api/places")
    def places_get():
        return answer()

    @app.get("/api/places/find")
    def places_find():
        return jsonify({"cards": find(rows(), request.args.get("q", ""), 12)})

    @app.post("/api/places/add")
    def places_add():
        js = body()
        return changing(lambda: add_place(js.get("name"), js.get("kind")) and None)

    @app.post("/api/places/rename")
    def places_rename():
        js = body()
        return changing(lambda: {"moved": rename_place(accounts.collection_csv(), js.get("name"), js.get("to"))})

    @app.post("/api/places/delete")
    def places_delete():
        js = body()
        return changing(lambda: {"moved": delete_place(accounts.collection_csv(), js.get("name"))})

    @app.post("/api/places/put")
    def places_put():
        """{bin: the bin's label, place: "Box B", only: "last" (the newest session) or "all"}."""
        js = body()
        return changing(lambda: {"moved": put_away(accounts.collection_csv(), js.get("bin"), js.get("place"),
                                                   js.get("only") == "last")})
