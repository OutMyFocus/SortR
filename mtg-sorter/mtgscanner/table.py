"""A game at one table on everyone's own phone (the Play page's "Play together").

Someone with an account opens a table and gets a six-letter code and a QR code. Whoever
types or scans it is at the table: they pick a name and a deck, and every tap shows on
every phone. Friends need no account. When the game is over it goes into the games log of
everyone at the table who has one.

The code is all it takes to join, so a table holds nothing but the game: names, decks as
typed, life totals. Wrong codes are counted, tables close by themselves, and the games in
progress are kept in data/tables.json so an update of the server doesn't end them.
"""

import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

from flask import jsonify, make_response, request

from . import accounts, assets, config, play, security, table_rules as rules
from .decks import write_json

log = logging.getLogger(__name__)

LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"     # none that look alike (I, L, O, 0, 1)
CODE = re.compile(f"[{LETTERS}]{{6}}")
KEY = re.compile(r"[A-Za-z0-9_-]{16,64}")
MAX_TABLES = 200
MAX_PER_PERSON = 5
MAX_KEYS = 40                 # phones at one table, the ones that left included
MAX_OPS = 60                  # taps in one go
IDLE = 12 * 3600              # a table nobody touched this long closes
SETTLED = 30 * 60             # a won game nobody pressed Save on saves itself after this
SAVE_EVERY = 15               # seconds between writes of tables.json while a game goes
WAIT = 20                     # a phone's question waits this long for something to change
MAX_WAITING = 120             # questions waiting at once; past that they're answered right away
OPEN_PATHS = ("/table/", "/api/table/")


def open_to_all(method: str, path: str) -> bool:
    """A table's page and its buttons work for whoever has the code, account or not."""
    return method in ("GET", "HEAD", "POST") and path.startswith(OPEN_PATHS)


def tidy_code(raw) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def _ms() -> int:
    return int(time.time() * 1000)


class Tables:
    """Every open table. One lock for all of them: a tap takes well under a millisecond."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self.changed = threading.Condition(threading.RLock())
        self.waiting = 0
        self._tables: dict[str, dict] | None = None
        self._loaded_from = None
        self._saved = 0.0
        self._timer = None

    # --- keeping them ---

    def path(self) -> Path:
        return self._path or config.DATA_DIR / "tables.json"

    def _all(self) -> dict[str, dict]:
        if self._tables is None or self._loaded_from != self.path():
            self._loaded_from = self.path()
            try:
                got = json.loads(self.path().read_text("utf-8"))["tables"]
                self._tables = {c: t for c, t in got.items() if CODE.fullmatch(c) and isinstance(t.get("game"), dict)}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self._tables = {}
        return self._tables

    def _save(self, soon: bool = False):
        """Write the tables: now, or within SAVE_EVERY seconds for a tap on a life total."""
        left = self._saved + SAVE_EVERY - time.time()
        if soon and left > 0:
            if self._timer is None:
                self._timer = threading.Timer(left, self._save_later)
                self._timer.daemon = True
                self._timer.start()
            return
        self._saved = time.time()
        try:
            write_json(self.path(), {"tables": self._tables or {}})
        except OSError as e:
            log.warning("Couldn't keep the open tables: %s", e)

    def _save_later(self):
        with self.changed:
            self._timer = None
            if self._loaded_from == self.path():
                self._save()

    # --- opening and finding them ---

    def sweep(self, now: float | None = None):
        """Save the games that were won and left open, and close the tables nobody uses."""
        now = now or time.time()
        with self.changed:
            tables, gone = self._all(), []
            for code, t in tables.items():
                idle = now - t["used"]
                if idle > SETTLED and not t.get("over") and rules.last_one(t["game"]):
                    self._finish(t, rules.last_one(t["game"]), int(t["used"] * 1000))
                if idle > IDLE:
                    gone.append(code)
            for code in gone:
                del tables[code]
            if gone:
                self._save()
                self.changed.notify_all()

    def open(self, user: str | None, start: int, names: list | None = None) -> tuple[str, str]:
        """A new table: its code, and the key that makes this phone the host."""
        self.sweep()
        with self.changed:
            tables = self._all()
            mine = sorted((t["used"], c) for c, t in tables.items() if t["host"] == user)
            for _, code in mine[:max(0, len(mine) - MAX_PER_PERSON + 1)]:
                del tables[code]         # the ones they forgot
            if len(tables) >= MAX_TABLES:
                raise ValueError("Too many games are going on right now. Try again later")
            code = next(c for c in iter(lambda: "".join(secrets.choice(LETTERS) for _ in range(6)), None)
                        if c not in tables)
            fresh = rules.new_game(start, [rules.new_seat(self._id(), n, start) for n in (names or [])[:rules.MAX_SEATS]])
            key = secrets.token_urlsafe(18)
            tables[code] = {"host": user, "game": fresh, "keys": {key: {"seat": None, "host": True}}, "users": {},
                            "rev": 1, "used": time.time(), "done": [], "over": None, "games": 0, "id": secrets.token_hex(6)}
            self._save()
            return code, key

    @staticmethod
    def _id() -> str:
        return secrets.token_hex(3)

    def get(self, code: str) -> dict | None:
        return self._all().get(code)

    def of(self, user: str | None) -> list[dict]:
        self.sweep()
        with self.changed:
            return [{"code": c, "names": [s["name"] for s in t["game"]["seats"]]}
                    for c, t in sorted(self._all().items(), key=lambda kv: -kv[1]["used"])
                    if t["host"] == user or (user and user in t["users"].values())]

    def view(self, code: str, key: str | None = None) -> dict:
        """What a phone gets to see. Whose account sits where stays here."""
        t = self.get(code)
        mine = t["keys"].get(key or "")
        return {"code": code, "rev": t["rev"], "now": _ms(), "game": t["game"], "over": t["over"],
                "done": t["done"][-80:],
                "taken": sorted({k["seat"] for k in t["keys"].values() if k["seat"]}),
                "me": {"seat": mine["seat"], "host": mine["host"]} if mine else None}

    def wait(self, code: str, rev: int, seconds: float):
        """Hold on until the table has something newer than `rev`, for a while."""
        end = time.monotonic() + seconds
        with self.changed:
            if self.waiting >= MAX_WAITING:
                return
            self.waiting += 1
            try:
                while (t := self.get(code)) and t["rev"] <= rev and (left := end - time.monotonic()) > 0:
                    self.changed.wait(left)
            finally:
                self.waiting -= 1

    def _touch(self, t: dict, soon: bool = False):
        t["rev"] += 1
        t["used"] = time.time()
        self._save(soon)
        self.changed.notify_all()

    # --- sitting down and playing ---

    def join(self, code: str, js: dict, user: str | None) -> str:
        """Sit down: in a seat somebody left open for you, or a new one. Returns the phone's key."""
        with self.changed:
            t = self.get(code)
            key = js.get("key") if isinstance(js.get("key"), str) and js.get("key") in t["keys"] else None
            if key is None:
                if len(t["keys"]) >= MAX_KEYS:
                    raise ValueError("Too many phones joined this table. Start a new one")
                key = secrets.token_urlsafe(18)
            game, seat_id = t["game"], js.get("seat")
            name, deck = rules.text(js.get("name"), 24), rules.text(js.get("deck"), 80)
            back = next((s for s, u in t["users"].items() if user and u == user), None)
            if back and not seat_id:
                seat_id = back             # the same account on another phone sits where it sat
            if seat_id:
                seat = rules.find(game, seat_id)
                if t["users"].get(seat_id, user) != user:
                    raise ValueError(f"{seat['name']} is sitting there")
                seat["name"] = name or seat["name"]
                seat["deck"] = deck or seat["deck"]
            else:
                if not name:
                    raise ValueError("Type your name")
                seat_id = self._id()
                rules.apply(game, {"do": "add", "id": seat_id, "name": name, "deck": deck}, _ms())
            host = t["keys"].get(key, {}).get("host", False)
            t["keys"][key] = {"seat": seat_id, "host": host}
            if user:
                t["users"][seat_id] = user
            self._touch(t)
            return key

    def do(self, code: str, key: str, ops: list):
        """The taps from one phone, in order. One that was already done (sent again after a
        lost answer) is skipped, and one that can't be done doesn't hold up the others."""
        with self.changed:
            t = self.get(code)
            if key not in t["keys"]:
                raise PermissionError("Join the table first")
            said = None
            for op in ops[:MAX_OPS]:
                if not isinstance(op, dict):
                    continue
                op_id = str(op.get("i") or "")[:24]
                if op_id and op_id in t["done"]:
                    continue
                try:
                    self._one(t, op)
                except (ValueError, TypeError) as e:
                    said = str(e) if isinstance(e, ValueError) else "The table couldn't do that"
                if op_id:
                    t["done"] = t["done"][-299:] + [op_id]
            self._touch(t, soon=True)
            if said and len(ops) == 1:
                raise ValueError(said)

    def _one(self, t: dict, op: dict):
        do, now = op.get("do"), _ms()
        if do in ("roll", "planes"):
            op = op | {"r": 1 + secrets.randbelow(rules.MOST)}       # the server throws the dice
        elif do == "add":
            op = op | {"id": self._id()}
        elif do == "new" and not t["over"] and rules.last_one(t["game"]):
            self._finish(t, rules.last_one(t["game"]), now)          # won, and nobody pressed Save
        rules.apply(t["game"], op, now)
        if do == "new":
            t["over"] = None
        elif do == "remove":
            t["users"].pop(op.get("seat"), None)
            for k in t["keys"].values():
                if k["seat"] == op.get("seat"):
                    k["seat"] = None

    def finish(self, code: str, key: str, winner: str):
        with self.changed:
            t = self.get(code)
            if key not in t["keys"]:
                raise PermissionError("Join the table first")
            if not t["over"]:
                self._finish(t, winner, _ms())
                self._touch(t)

    def _finish(self, t: dict, winner: str, now: int):
        """The game is over: into the games log of everyone here who has one."""
        game = rules.as_log(t["game"], winner, now)
        t["games"] += 1
        game |= {"table": f"{t['id']}-{t['games']}", "date": time.strftime("%Y-%m-%d", time.localtime(now / 1000))}
        logs = 0
        for user in dict.fromkeys([t["host"], *t["users"].values()]):
            if accounts.enabled() and (not accounts.get(user) or not accounts.can("edit", user)):
                continue
            with accounts.acting_as(user if accounts.enabled() else None):
                try:
                    play.add_game(game)
                    logs += 1
                except (ValueError, OSError) as e:
                    log.warning("Couldn't log a game for %s: %s", user, e)
        t["over"] = {"winner": winner, "logs": logs}

    def close(self, code: str, key: str):
        with self.changed:
            t = self.get(code)
            if not t["keys"].get(key, {}).get("host"):
                raise PermissionError("Only whoever opened the table can close it")
            del self._all()[code]
            self._save()
            self.changed.notify_all()


TABLES = Tables()


def qr_svg(words: str) -> str:
    """A QR code as a small picture, black on white with its quiet border."""
    import cv2
    grid = cv2.QRCodeEncoder_create().encode(words)      # one pixel per square, 0 = black
    size = grid.shape[0]
    dark = "".join(f"M{x} {y}h1v1h-1z" for y in range(size) for x in range(size) if grid[y][x] == 0)
    rim = 0 if (grid[0] == 255).all() else 2             # OpenCV draws some of the border itself
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-rim} {-rim} {size + 2 * rim} {size + 2 * rim}" '
            f'shape-rendering="crispEdges"><path fill="#fff" d="M{-rim} {-rim}h{size + 2 * rim}v{size + 2 * rim}h-{size + 2 * rim}z"/>'
            f'<path d="{dark}"/></svg>')


# A table's page runs this site's own scripts and shows pictures from Scryfall only: names and
# decks are typed by whoever joined, and whatever is in them stays text.
PAGE_RULES = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data: https://*.scryfall.io; media-src 'self' data: blob:; connect-src 'self'; "
              "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def add_table_routes(app, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def private(resp, status=200):
        resp = make_response(resp, status)
        resp.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                             "X-Robots-Tag": "noindex, nofollow", "X-Content-Type-Options": "nosniff"})
        return resp

    def error(words, status=400):
        return private(jsonify({"error": words}), status)

    def at_table(raw):
        """(code, None), or (None, the answer that says why not)."""
        who = "table:" + security.client_ip()
        wait = accounts.too_many_tries(who)
        if wait:
            return None, error(f"Too many wrong codes. Wait {accounts.wait_words(wait)} and try again", 429)
        code = tidy_code(raw)
        if TABLES.get(code) is None:
            accounts.note_try(who, False)
            return None, error("That game isn't open any more. Check the code, or ask for a new one", 404)
        return code, None

    def address(code: str) -> str:
        """Where friends open this table: the address people reach this server at, else the
        one this page was opened at."""
        from .pi_sync import public_url
        site = public_url() or f"{'https' if security.via_https() else 'http'}://{request.host}"
        return f"{site.rstrip('/')}/table/{code}"

    @app.get("/table/<code>")
    def table_page(code):
        html = (Path(web_dir) / "table.html").read_bytes()
        resp = private(assets.stamp(html, Path(web_dir)))
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        resp.headers["Content-Security-Policy"] = PAGE_RULES
        return resp

    @app.get("/table/")
    def table_ask():
        return table_page("")       # somebody with a code to type

    @app.get("/api/tables")
    def my_tables():
        """The tables this account opened or sits at, to go back to one."""
        return private(jsonify({"tables": TABLES.of(accounts.current())}))

    @app.post("/api/tables/open")
    def table_open():
        """{start, names: [...]}: open a table. Names already typed on the Play page get a seat each."""
        js = body()
        names = [n for n in (js.get("names") if isinstance(js.get("names"), list) else []) if rules.text(n, 24)]
        try:
            code, key = TABLES.open(accounts.current(), rules.whole(js.get("start", 40), 1, 999), names)
        except ValueError as e:
            return error(str(e))
        return private(jsonify({"code": code, "key": key}))

    @app.get("/api/table/<code>")
    def table_state(code):
        code, refused = at_table(code)
        if refused is not None:
            return refused
        rev = request.args.get("rev", type=int)
        if rev is not None:
            TABLES.wait(code, rev, WAIT)
        key = request.headers.get("X-Table-Key", "")
        with TABLES.changed:
            if TABLES.get(code) is None:
                return error("Whoever opened this table closed it", 404)
            view = TABLES.view(code, key)
        me = accounts.current()
        view["you"] = accounts.public(me)["name"] if me else None      # a member's name is filled in for them
        view["link"] = address(code)
        return private(jsonify(view))

    @app.get("/api/table/<code>/qr.svg")
    def table_qr(code):
        code, refused = at_table(code)
        if refused is not None:
            return refused
        resp = private(qr_svg(address(code)))
        resp.headers["Content-Type"] = "image/svg+xml"
        return resp

    @app.post("/api/table/<code>/<what>")
    def table_change(code, what):
        if what not in ("join", "do", "finish", "close"):
            return error("There's no such button", 404)
        code, refused = at_table(code)
        if refused is not None:
            return refused
        js = body()
        key = js.get("key") if isinstance(js.get("key"), str) else ""
        with TABLES.changed:
            if TABLES.get(code) is None:
                return error("Whoever opened this table closed it", 404)
            try:
                if what == "join":
                    key = TABLES.join(code, js, accounts.current())
                elif what == "do":
                    TABLES.do(code, key, js.get("ops") if isinstance(js.get("ops"), list) else [])
                elif what == "finish":
                    TABLES.finish(code, key, js.get("winner"))
                else:
                    TABLES.close(code, key)
                    return private(jsonify({"closed": True}))
            except PermissionError as e:
                return error(str(e), 403)
            except ValueError as e:
                return error(str(e))
            return private(jsonify(TABLES.view(code, key) | {"key": key}))
