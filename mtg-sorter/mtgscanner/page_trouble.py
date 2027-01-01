"""Trouble a page had on someone's phone or computer, written in the app's log.

A page that the phone closed for lack of memory, or a script that stopped on an error, leaves
nothing on the server: the log said all was well while the page wouldn't open. Every page now
says so itself (webui/shell.js), and it lands with the other warnings: the App log on the
Maintenance page and the list on Machine health. Only the page's address without what was
searched on it, the error's own words and the kind of device are kept.
"""

import logging
import re
import threading
import time

from flask import jsonify, request

log = logging.getLogger(__name__)

MOST, WINDOW = 30, 3600.0        # lines an hour, from everyone together: a broken page can't fill the log
_PAGE = re.compile(r"/[\w/.-]{0,60}")
_times: list[float] = []
_lock = threading.Lock()


def device(agent: str) -> str:
    for word, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                       ("Macintosh", "Mac"), ("Linux", "Linux")):
        if word in agent:
            return name
    return "unknown device"


def _room() -> bool:
    now = time.monotonic()
    with _lock:
        _times[:] = [t for t in _times if now - t < WINDOW]
        if len(_times) >= MOST:
            return False
        _times.append(now)
        return True


def add_trouble_routes(app):
    @app.post("/api/trouble")
    def page_trouble():
        """{page, kind: "closed" or "error", said}."""
        js = request.get_json(silent=True)
        js = js if isinstance(js, dict) else {}
        page, kind = str(js.get("page") or ""), js.get("kind")
        if kind not in ("closed", "error") or not _PAGE.fullmatch(page):
            return jsonify({"error": "That isn't something SortR knows how to do"}), 400
        if _room():
            on = device(request.headers.get("User-Agent") or "")
            if kind == "closed":
                log.warning("Page %s was closed by the browser while it was open (%s): often out of memory", page, on)
            else:
                said = " ".join("".join(c if c.isprintable() else " " for c in str(js.get("said") or "")[:300]).split())
                log.warning("Page %s had an error (%s): %s", page, on, said or "no words with it")
        return jsonify({"ok": True})
