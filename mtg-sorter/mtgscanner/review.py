"""Check scans (the /review page): the cards the scanner saved without being sure.

Two kinds of doubt are noted when a card is saved, in the row's Check column:

  printing   the card has printings that look the same to the fingerprint (a reprint with
             the same art), and their small details (set symbol, small print) didn't
             clearly pick one. The right card, maybe the wrong set, and so the wrong price.
  look       the match was "likely", not "sure": probably right, worth one glance.

After the word come the ids of the other cards it could be. The page shows each such
card next to those others: one tap says "it's right", or picks the right one (that one
saved copy becomes the other card, priced again). The column travels with the row, so
cards the sorter saves on the Pi arrive on the server with their doubt.
"""

from flask import jsonify, request, send_from_directory

from . import accounts, config
from .collection import COLLECTION_LOCK, remove_entry
from .library import _set_price, lookup, read_rows, row_foil, row_proxy, write_rows
from .sorting import card_price

WHY = {"printing": "Which printing?", "look": "Not a sure match"}
MAX_OTHERS = 6
MAX_SHOWN = 200


def doubt(track, card) -> str:
    """What to write in the Check column for a card being saved from this track ("" when
    the scanner was sure, or you told it what the card is)."""
    if track is None or card is None or getattr(track, "fix", None):
        return ""
    if track.card is None or track.card.id != card.id:
        return ""                    # saved as something you picked, not what it guessed
    alike = [i for i in (getattr(track, "lookalikes", ()) or ()) if i != card.id]
    lead = float(getattr(track, "printing_lead", 0.0) or 0.0)
    if alike and lead < float(getattr(config, "REVIEW_PRINTING_LEAD", 0.05)):
        return " ".join(["printing"] + alike[:MAX_OTHERS])
    if getattr(track, "confidence", None) == "likely":
        others = [c.id for c, _ in (getattr(track, "candidates", None) or []) if c.id != card.id]
        return " ".join(["look"] + others[:3])
    return ""


def parse(text) -> tuple[str, list[str]]:
    """("printing" | "look" | "", [other card ids])."""
    words = str(text or "").split()
    if not words or words[0] not in WHY:
        return "", []
    return words[0], words[1:1 + MAX_OTHERS]


def _picture(card_id: str) -> str:
    return f"https://api.scryfall.com/cards/{card_id}?format=image&version=normal" if len(card_id) == 36 else ""


def _card(scanner, card_id: str) -> dict | None:
    card = scanner.matcher.find_card(card_id) if scanner.matcher else None
    if card is None:
        return None
    return {"id": card.id, "name": card.name, "set": (card.set_code or "").upper(), "set_name": card.set_name or "",
            "number": card.collector_number or "", "image": _picture(card.id)}


def waiting(scanner, rows: list[dict]) -> list[dict]:
    """The saved cards to check, newest first."""
    out = []
    for i, r in enumerate(rows):
        why, others = parse(r.get("Check"))
        if not why:
            continue
        card_id = (r.get("Scryfall ID") or "").strip()
        foil = row_foil(r)
        options = []
        for other in others:
            c = _card(scanner, other)
            if c:
                card = scanner.matcher.find_card(other)
                price = card_price(card, foil, scanner.vault, getattr(scanner, "live", None))[0]
                options.append(c | {"price": price})
        try:
            price = float(r.get("Price CAD") or "")
        except ValueError:
            price = None
        out.append({"row": i, "id": card_id, "at": r.get("Scanned at", ""), "why": why, "why_label": WHY[why],
                    "name": r.get("Name", ""), "set": (r.get("Set code") or "").upper(), "set_name": r.get("Set name", ""),
                    "number": r.get("Collector number", ""), "foil": foil, "proxy": row_proxy(r), "price": price,
                    "image": _picture(card_id), "bin": r.get("Bin", ""), "others": options})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out


def count(rows: list[dict]) -> int:
    return sum(1 for r in rows if parse(r.get("Check"))[0])


def _find(rows: list[dict], js: dict) -> int | None:
    """The row the page means: by its place in the file when that still fits, else by its
    card and time saved (rows move when cards above them are deleted)."""
    card_id, at = str(js.get("id", "")), str(js.get("at", ""))

    def fits(r):
        return (r.get("Scryfall ID") or "").strip() == card_id and r.get("Scanned at", "") == at and parse(r.get("Check"))[0]
    i = js.get("row")
    if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(rows) and fits(rows[i]):
        return i
    return next((n for n, r in enumerate(rows) if fits(r)), None)


def add_review_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def answer(**more):
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        found = waiting(scanner, rows)
        return jsonify({"cards": found[:MAX_SHOWN], "count": len(found)} | more)

    @app.get("/review")
    def review_page():
        return send_from_directory(web_dir, "review.html")

    @app.get("/api/review")
    def review_list():
        return answer()

    @app.get("/api/review/count")
    def review_count():
        with scanner.lock:
            return jsonify({"count": count(read_rows(accounts.collection_csv()))})

    @app.post("/api/review/ok")
    def review_ok():
        """It's right as saved: {row, id, at}, or {all: true} for every card waiting."""
        js = body()
        path = accounts.collection_csv()
        with scanner.lock, COLLECTION_LOCK:
            rows = read_rows(path)
            if js.get("all") is True:
                hit = [r for r in rows if parse(r.get("Check"))[0]]
            else:
                i = _find(rows, js)
                hit = [] if i is None else [rows[i]]
            if not hit:
                return jsonify({"error": "That card isn't waiting to be checked any more"}), 404
            for r in hit:
                r["Check"] = ""
            write_rows(path, rows)
        return answer(done=len(hit))

    @app.post("/api/review/fix")
    def review_fix():
        """It's really another card: {row, id, at, card: the right card's id}. That one saved
        copy becomes the other card, with that card's price."""
        js = body()
        card = lookup(scanner, str(js.get("card", "")))
        if card is None:
            return jsonify({"error": "Unknown card"}), 404
        path = accounts.collection_csv()
        with scanner.lock, COLLECTION_LOCK:
            rows = read_rows(path)
            i = _find(rows, js)
            if i is None:
                return jsonify({"error": "That card isn't waiting to be checked any more"}), 404
            r = rows[i]
            r.update({"Name": card.name, "Set code": card.set_code.upper(), "Set name": card.set_name,
                      "Collector number": card.collector_number, "Rarity": card.rarity, "Scryfall ID": card.id,
                      "Check": ""})
            _set_price(r, card_price(card, row_foil(r), scanner.vault, getattr(scanner, "live", None)))
            write_rows(path, rows)
        return answer(done=1)

    @app.post("/api/review/remove")
    def review_remove():
        """It's none of them: take that saved copy out of the collection. {row, id, at}."""
        js = body()
        path = accounts.collection_csv()
        with scanner.lock, COLLECTION_LOCK:
            if _find(read_rows(path), js) is None or not remove_entry(path, str(js.get("id", "")), str(js.get("at", ""))):
                return jsonify({"error": "That card isn't waiting to be checked any more"}), 404
        return answer(done=1)
