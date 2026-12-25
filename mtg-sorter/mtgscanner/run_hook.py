"""A web address that is told when the sorter comes on and when a sort run starts.

Nic, 2026-12-25: "whenever the machine is on you're tapped into it". Whatever should look
at a run while it happens (a monitoring job, a chat bot, a home-automation scene) can't
see the sorter on the home network and so can't know when to start. With a webhook set in
Settings, the server tells it: one POST when the sorter's Pi answers again after being
off, and one each time a sort run starts, whichever page started it.

The request is a POST of {"text": "..."} with "Authorization: Bearer <token>" when a token
is set, plus any extra header lines. The address, token and headers are kept in
data/run_hook.json, readable by the app only; the token is never sent back to a page.
The server does this (it has the way out to the internet and sees the Pi every
pi_sync.SYNC_SECONDS); the Pi itself sends nothing.
"""
import json
import logging
import os
import threading
import time

import requests

from . import config

log = logging.getLogger(__name__)

RUN_GAP = 120          # seconds between two "run started" calls at least (a run restarted at once)
ON_AFTER_OFF = 600     # the Pi counts as "came on" after not answering for this long
TIMEOUT = (4, 15)
MAX_HEADERS = 8

_lock = threading.Lock()
_state = {"last_run": None, "run_at": 0.0, "seen_at": None, "off_since": None,
          "last": None}     # last: {"at", "kind", "ok", "status", "error"}


def _file():
    return config.DATA_DIR / "run_hook.json"


def load() -> dict:
    try:
        d = json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _clean_headers(text) -> dict:
    """"Name: value" lines. The Authorization header comes from the token, not from here."""
    out = {}
    lines = text.splitlines() if isinstance(text, str) else [f"{k}: {v}" for k, v in (text or {}).items()]
    for line in lines:
        name, sep, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if not sep or not name or not value:
            continue
        if name.lower() in ("authorization", "host", "content-length") or any(c in name for c in " \t\r\n"):
            continue
        if any(c in value for c in "\r\n") or len(name) > 60 or len(value) > 300:
            continue
        out[name] = value
        if len(out) >= MAX_HEADERS:
            break
    return out


def save(url=None, token=None, headers=None, on=None) -> dict:
    """Change what is given; the rest stays. url "" switches the webhook off and forgets
    the token. Raises ValueError for an address that isn't https."""
    d = load()
    if url is not None:
        url = str(url).strip()
        if url and not url.lower().startswith("https://"):
            raise ValueError("The address must start with https://")
        if len(url) > 500:
            raise ValueError("The address is too long")
        if not url:
            d = {}
        else:
            d["url"] = url
    if d.get("url"):
        if token is not None and str(token).strip():
            d["token"] = str(token).strip()[:400]
        if headers is not None:
            d["headers"] = _clean_headers(headers)
        if on is not None:
            d["on"] = bool(on)
    config.DATA_DIR.mkdir(exist_ok=True)
    path = _file()
    path.write_text(json.dumps(d))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return public()


def public() -> dict:
    """For the Settings page: everything but the token."""
    d = load()
    with _lock:
        last = dict(_state["last"]) if _state["last"] else None
    return {"url": d.get("url", ""), "token_set": bool(d.get("token")), "on": bool(d.get("url")) and d.get("on", True),
            "headers": "\n".join(f"{k}: {v}" for k, v in (d.get("headers") or {}).items()), "last": last}


def fire(kind: str, text: str, post=None) -> dict | None:
    """Tell the webhook now. None when none is set (or it is switched off)."""
    d = load()
    if not d.get("url") or d.get("on", True) is False:
        return None
    headers = dict(d.get("headers") or {})
    if d.get("token"):
        headers["Authorization"] = "Bearer " + d["token"]
    out = {"at": time.time(), "kind": kind, "ok": False, "status": None, "error": None}
    try:
        r = (post or requests.post)(d["url"], json={"text": text}, headers=headers, timeout=TIMEOUT)
        out["status"] = r.status_code
        out["ok"] = 200 <= r.status_code < 300
        if not out["ok"]:
            out["error"] = f"It answered {r.status_code}"
    except requests.RequestException as e:
        out["error"] = f"Couldn't reach it ({type(e).__name__})"
    with _lock:
        _state["last"] = out
    (log.info if out["ok"] else log.warning)("Run webhook (%s): %s", kind, "sent" if out["ok"] else out["error"])
    return out


def _in_background(kind, text):
    threading.Thread(target=fire, args=(kind, text), name="run-hook", daemon=True).start()


def set_up() -> bool:
    d = load()
    return bool(d.get("url")) and d.get("on", True) is not False


def note(status: dict | None, now: float | None = None, send=None) -> str | None:
    """Called by the server each time it asked the Pi (pi_sync): `status` is the Pi's sort
    run status, or None when the Pi didn't answer. Returns what was told ("on", "run") or
    None. `send(kind, text)` is for the tests."""
    now = time.time() if now is None else now
    send = send or _in_background
    with _lock:
        if status is None:
            if _state["off_since"] is None:
                _state["off_since"] = now
            return None
        was_off = _state["off_since"]
        first = _state["seen_at"] is None
        _state["off_since"], _state["seen_at"] = None, now
        told = None
        run_id = status.get("id") if status.get("running") else None
        if run_id and run_id != _state["last_run"] and now - _state["run_at"] >= RUN_GAP:
            _state["last_run"], _state["run_at"] = run_id, now
            told = "run"
        elif run_id is None and not first and was_off is not None and now - was_off >= ON_AFTER_OFF:
            told = "on"
        elif run_id and _state["last_run"] is None:
            _state["last_run"] = run_id
    if told == "run":
        send("run", f"The sorter started sort run {run_id}"
                    + (" (cards are saved)" if status.get("save") else " (sort only, nothing is saved)") + ".")
    elif told == "on":
        send("on", "The sorter is switched on and answering again.")
    return told


def add_run_hook_routes(app, owner_only):
    """GET/POST /api/machine/run_hook and POST /api/machine/run_hook/test (the owner's)."""
    from flask import jsonify, request

    @app.get("/api/machine/run_hook")
    def run_hook_get():
        refused = owner_only()
        return refused or jsonify(public())

    @app.post("/api/machine/run_hook")
    def run_hook_set():
        refused = owner_only()
        if refused:
            return refused
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(save(body.get("url"), body.get("token"), body.get("headers"),
                                body.get("on") if isinstance(body.get("on"), bool) else None))
        except ValueError as e:
            return jsonify(error=str(e)), 400

    @app.post("/api/machine/run_hook/test")
    def run_hook_test():
        refused = owner_only()
        if refused:
            return refused
        out = fire("test", "A test from the sorter's Settings page: no run is going.")
        if out is None:
            return jsonify(error="Save an address first"), 400
        return jsonify(public())
