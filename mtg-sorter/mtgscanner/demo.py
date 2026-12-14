"""The public demo: SortR with sample cards that anyone can click around in, changes off.

Turned on with the environment variable MTG_DEMO=1, in its own container with its own data
folder (never the real one). Then:
- every page can be looked at, except the machine, Maintenance and the server's own pages;
- nothing can be changed: only the buttons that just look (export, check a deck, preview
  bins) work, and the rest answer "Changes are off in the demo";
- the camera is off, so scanning shows what it would do but saves nothing;
- the first start fills an empty collection with sample cards from the card database, so
  there's something to see.
Every page shows a thin bar saying it's a demo, with a link to get SortR.
"""

import logging
import os
import random
import threading

from flask import jsonify, make_response, request

from . import collection, config
from .sorting import card_price

log = logging.getLogger(__name__)

ON = os.environ.get("MTG_DEMO", "").strip().lower() in ("1", "true", "yes", "on")
SAMPLE_CARDS = 160
# With no card database yet, the demo downloads these sets first (a few minutes), then adds
# its sample cards from them.
SETS = [s for s in os.environ.get("MTG_DEMO_SETS", "blb").lower().replace(" ", "").split(",") if s]
MESSAGE = "Changes are off in the demo. Get SortR free at github.com/OutMyFocus/SortR to use it for real."

# Not shown in the demo at all (the machine, the server, the camera).
HIDDEN = ("/maintenance", "/machine", "/api/machine", "/lights", "/api/lights", "/shuffler", "/api/shuffler", "/api/system", "/api/accounts",
          "/api/pi_sync", "/api/training", "/captures/", "/stream.mjpg", "/api/live", "/api/cameras", "/kindle", "/api/lock",
          "/lock", "/join")
# Buttons that only look, so they work in the demo too.
LOOKS = ("/api/collection/export", "/api/decks/check", "/api/decks/combos", "/api/decks/ideas/build",
         "/api/bins/preview", "/api/bins/wanted/list", "/api/piles/preview", "/api/history/export")


def _hidden(path: str) -> bool:
    return any(path.startswith(p) if p.endswith("/") else (path == p or path.startswith(p + "/"))
               for p in HIDDEN)


def allowed(method: str, path: str) -> bool:
    """May a visitor of the demo make this request?"""
    if path.startswith("/static/") or path in ("/api/health", "/api/me", "/sw.js", "/favicon.ico"):
        return True
    if _hidden(path):
        return False
    if method in ("GET", "HEAD", "OPTIONS"):
        return True
    return path in LOOKS


def seed(matcher, path=None, count: int = SAMPLE_CARDS) -> int:
    """Fill an empty collection with sample cards picked from the card database. Returns
    how many were added (0 when the collection already has cards or there are none)."""
    path = path or config.COLLECTION_CSV
    if path.exists() and len(collection.read_text(path).strip().splitlines()) > 1:
        return 0
    cards = []
    for code, _name, _n in matcher.sets():
        cards += matcher.set_cards(code)
    if not cards:
        return 0
    pick = random.Random(7)   # the same sample every time
    cards.sort(key=lambda c: c.id)
    chosen = pick.sample(cards, min(count, len(cards)))
    rows = []
    for card in chosen:
        foil = pick.random() < 0.12
        cad, source = card_price(card, foil)
        rows.append({
            "Name": card.name, "Quantity": pick.choice((1, 1, 1, 2, 3, 4)), "Set code": card.set_code.upper(),
            "Set name": card.set_name, "Collector number": card.collector_number,
            "Foil": "foil" if foil else "normal", "Rarity": card.rarity, "Scryfall ID": card.id,
            "Price CAD": "" if cad is None else f"{cad:.2f}", "Price source": source,
            "Bin": "", "Scanned at": "", "Source": "Sample cards",
        })
    collection.append_rows(path, rows)
    log.info("Demo: added %d sample cards", len(rows))
    return len(rows)


def _seed_safely(matcher):
    try:
        seed(matcher)
    except Exception:  # noqa: BLE001  (an empty demo is better than no demo)
        log.exception("Demo: couldn't add the sample cards")


def _download_then_seed(matcher):
    try:
        import build_db   # next to app.py
        log.info("Demo: no card database yet, downloading %s", ", ".join(SETS))
        build_db.build(build_db.cards_from_sets(SETS), on_batch=matcher.reload)
        matcher.reload()
    except Exception:  # noqa: BLE001
        log.exception("Demo: couldn't download the sample sets")
        return
    _seed_safely(matcher)


def install(app, scanner=None):
    """Lock the app down to looking only, when the demo is on."""
    if not ON:
        return
    if scanner is not None:
        if scanner.matcher.card_count:
            _seed_safely(scanner.matcher)
        else:
            threading.Thread(target=_download_then_seed, args=(scanner.matcher,), name="demo-cards",
                             daemon=True).start()

    @app.before_request
    def demo_guard():
        if allowed(request.method, request.path):
            return None
        if request.path.startswith("/api/") or request.method != "GET":
            return jsonify({"error": MESSAGE, "demo": True, "forbidden": True}), 403
        resp = make_response(
            "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>SortR demo</title><body style='font:16px system-ui;padding:40px;max-width:560px;margin:auto'>"
            "<h2>Not in the demo</h2><p>This page controls the sorting machine or the server, so it's off in the "
            "demo.</p><p><a href='/'>Back to the demo</a> · <a href='https://github.com/OutMyFocus/SortR'>"
            "Get SortR</a></p>", 403)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        return resp
