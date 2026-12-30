"""Each account's settings follow it to every phone, tablet and computer.

The pages keep their settings in the browser (the look, the Play page's life counter and
screen-on switch, the Collection page's filters, the sidebar, and so on). That used to stay
on one device. Now every page gets the account's saved settings first thing, before any of
its own scripts run, and webui/prefs.js sends each change back here as it happens.

They live in prefs.json next to the account's cards (data/ for the owner, and while accounts
are off; data/users/<name>/ for everyone else), as {"values": {key: text}, "updated": time}.
Settings that only make sense on one device (which camera, whose cards this phone scans
into, the cached card database) stay on the device: prefs.js says which.
"""

import json
import re
import threading
import time
from pathlib import Path

from flask import jsonify, request

from . import accounts, assets, demo, region
from .decks import write_json

FILE = "prefs.json"
MAX_VALUE = 200_000        # one setting (a game in progress, a deck draft) is far smaller
MAX_TOTAL = 1_000_000
KEY = re.compile(r"^[\w.:-]{1,80}$")
# Pages that get no settings: before logging in, the Kindle's own script-free pages, and a
# deck's share link or a game's table (anyone may open them, so nothing of the account goes in).
SKIP_PAGES = ("/login", "/join", "/lock", "/kindle", "/shared/", "/table/")
HEAD = re.compile(rb"<head(\s[^>]*)?>", re.IGNORECASE)
_lock = threading.Lock()


def prefs_file(username: str | None = None) -> Path:
    return accounts.user_file(FILE, username)


def load(username: str | None = None) -> dict:
    """{"values": {...}, "saved": False} for an account that never saved any."""
    try:
        data = json.loads(prefs_file(username).read_text("utf-8"))
        values = data.get("values") if isinstance(data, dict) else None
        if isinstance(values, dict):
            return {"values": {k: v for k, v in values.items() if isinstance(v, str)}, "saved": True,
                    "updated": data.get("updated", 0)}
    except (OSError, ValueError):
        pass
    return {"values": {}, "saved": False, "updated": 0}


def change(changes: dict, username: str | None = None) -> dict:
    """Set (text) or forget (None) some settings; the others stay as they are."""
    if not isinstance(changes, dict):
        raise ValueError("Send the settings as {name: value}")
    for k, v in changes.items():
        if not isinstance(k, str) or not KEY.match(k):
            raise ValueError(f"That isn't a setting name: {str(k)[:40]}")
        if v is not None and not isinstance(v, str):
            raise ValueError(f"The setting {k} must be text")
        if v is not None and len(v) > MAX_VALUE:
            raise ValueError(f"The setting {k} is too big to keep")
    with _lock:
        values = load(username)["values"]
        for k, v in changes.items():
            if v is None:
                values.pop(k, None)
            else:
                values[k] = v
        if sum(len(k) + len(v) for k, v in values.items()) > MAX_TOTAL:
            raise ValueError("That's more settings than an account can keep")
        data = {"values": values, "updated": time.time()}
        path = prefs_file(username)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, data)
    return {"values": values, "saved": True, "updated": data["updated"]}


# "Do you have a sorting machine?" Someone who only scans with a phone or a webcam has no
# use for the Machine, Calibrate, Health and Lights pages: switched off, they leave every
# menu and page for everyone (nothing is locked: the switch only hides them).
MACHINE_FILE = "no_machine.json"


def no_machine() -> bool:
    try:
        return bool(json.loads((config_dir() / MACHINE_FILE).read_text()).get("hidden"))
    except (OSError, ValueError, AttributeError):
        return False


def set_no_machine(hidden: bool):
    write_json(config_dir() / MACHINE_FILE, {"hidden": bool(hidden)})


def config_dir() -> Path:
    from . import config
    return config.DATA_DIR


def lacks() -> list[str]:
    """The permissions this request's account doesn't have (none while accounts are off).
    The pages leave out what it can't use: prefs.js marks the page, style.css hides anything
    with data-needs for a permission on this list."""
    if demo.ON:
        return ["machine", "admin"]   # the demo shows no machine or server pages (demo.py)
    out = [p for p in accounts.PERMS if not accounts.can(p)]
    if no_machine() and "machine" not in out:
        out.append("machine")
    return out


def _snippet() -> bytes:
    me = accounts.current()
    data = load()
    boot = {"user": me or "", "values": data["values"], "saved": data["saved"], "lacks": lacks()}
    text = json.dumps(boot, separators=(",", ":")).replace("<", "\\u003c")
    place = json.dumps(region.boot(), separators=(",", ":")).replace("<", "\\u003c")
    return (b'<script>window.SORTR_PREFS=' + text.encode() + b';</script><script>window.SORTR_PLACE=' + place.encode() + b';</script>'
            b'<script src="/static/prefs.js"></script>'
            # Only the owner can open someone else's account (logins.open_account).
            + (b'<script src="/static/manage.js"></script>' if me and me == accounts.owner() else b""))


def install(app, web_dir):
    web_dir = Path(web_dir)

    @app.get("/api/prefs")
    def prefs_get():
        data = load()
        return jsonify({"user": accounts.current() or "", **data})

    @app.post("/api/prefs")
    def prefs_set():
        body = request.get_json(silent=True, force=True) or {}
        try:
            data = change(body.get("set") or {})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"user": accounts.current() or "", **data})

    @app.after_request
    def hand_pages_their_settings(resp):
        """Put the account's settings at the top of every page, ahead of its own scripts
        (some of them read the look before the page is even drawn)."""
        if (resp.status_code != 200 or resp.mimetype != "text/html" or request.method != "GET"
                or request.path.startswith(SKIP_PAGES) or "Content-Security-Policy" in resp.headers):
            return resp
        if accounts.enabled() and not accounts.current():
            return resp
        if resp.is_streamed and not resp.direct_passthrough:
            return resp
        try:
            resp.direct_passthrough = False
            body = resp.get_data()
        except (RuntimeError, OSError):
            return resp
        m = HEAD.search(body)
        if not m or b"window.SORTR_PREFS" in body:
            return resp
        body = body[:m.end()] + assets.stamp(_snippet(), web_dir) + body[m.end():]
        resp.set_data(body)
        resp.headers["Cache-Control"] = "no-cache"
        return resp
