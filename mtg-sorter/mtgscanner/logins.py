"""Logging in, and who may open what, once accounts are on (see accounts.py).

Every request names its person by the login cookie. Pages and buttons need a permission:
the tables below say which. Anything not listed needs nothing for looking (GET) and
admin for changing (POST), so a new button stays safe until it's listed here.
"""

import logging
import time
from urllib.parse import quote

from flask import jsonify, make_response, redirect, request, send_from_directory

from . import accounts, config, decks, demo, prefs, region, security, system, table
from .remote_machine import server_allowed

log = logging.getLogger(__name__)

OPEN_PATHS = {"/login", "/api/login", "/api/logout", "/api/me", "/api/health", "/favicon.ico", "/sw.js",
              "/lock", "/api/lock", "/join", "/api/join", "/api/signup", "/kindle/login", "/api/place/countries"}

# Looking at these needs a permission (path, or path prefix ending in /).
GET_NEEDS = [
    ("/maintenance", "admin"), ("/api/system/", "admin"), ("/api/system", "admin"),
    ("/api/accounts", "admin"), ("/api/pi_sync", "admin"),
    ("/machine", "machine"), ("/api/machine", "machine"), ("/lights", "machine"), ("/api/lights", "machine"),
    ("/api/training", "machine"), ("/captures/", "machine"),
]
# Pressing these needs a permission. Ones that only look (export, check, preview) need none.
POST_NEEDS = {
    "": ["/api/collection/export", "/api/collection/refresh", "/api/decks/check", "/api/decks/link", "/api/decks/combos", "/api/decks/tokens", "/api/decks/ideas/build", "/api/bins/preview",
         "/api/bins/wanted/list", "/api/piles/preview",
         "/api/history/export", "/api/password", "/api/leave", "/api/logout/everywhere", "/api/prefs", "/api/push/",
         "/api/place", "/api/trouble"],
    "scan": ["/api/frame", "/api/camera", "/api/camera/release", "/api/add", "/api/save_all",
             "/api/correct", "/api/undo", "/api/session/clear", "/api/wrong", "/api/photos", "/api/settings", "/api/piles"],
    "edit": ["/api/collection/edit", "/api/collection/add", "/api/collection/delete", "/api/collection/details",
             "/api/decks/save", "/api/decks/found", "/api/session/deck", "/api/decks/delete", "/api/decks/restore", "/api/decks/share", "/api/precons/add", "/api/sealed/",
             "/api/wishlist/", "/api/alerts", "/api/games/", "/api/tables/", "/api/trades/", "/api/sources/",
             "/api/history/delete", "/api/vault/import", "/api/offers/", "/api/places/", "/api/review/",
             "/api/collection/trash"],
    "machine": ["/api/machine/", "/kindle/do", "/api/lights", "/api/bins", "/api/train", "/api/forget", "/api/label"],
    "admin": ["/api/system/", "/api/accounts", "/api/vault/run", "/api/lock/"],
}


# Looking at someone else's cards (the Collection page's "Whose cards" picker): the page
# sends this header with the member's username. Only these reads follow it; any other
# button pressed with it is refused, so nothing of theirs (or yours) changes by mistake.
VIEW_HEADER = "X-View-Account"
VIEW_GETS = {"/api/collection", "/api/collection/price-history", "/api/collection/refresh", "/api/collection/trash",
             "/api/trades", "/api/sources", "/api/offers/wants"}
VIEW_POSTS = {"/api/collection/export"}
# The owner can do everything: on another member's collection these buttons change theirs.
OWNER_EDITS = ("/api/collection/", "/api/trades/", "/api/sources/")


def can_edit_others() -> bool:
    """Only the owner changes other members' cards (from the Collection page)."""
    return accounts.enabled() and accounts.current() is not None and accounts.current() == accounts.owner()


def can_view_others() -> bool:
    """Every member can look at every other member's collection (to pick cards to trade).
    Not the people who signed up by themselves, until the owner lets them in."""
    return accounts.enabled() and accounts.current() is not None and not accounts.guest(accounts.current())


def view_as(username: str, method: str, path: str):
    """Switch this request to `username`'s cards when it only reads them, else an error
    answer (or None to leave the request as it is)."""
    me = accounts.current()
    if not username or username == me:
        return None
    reading = method in ("GET", "HEAD")
    if reading and path not in VIEW_GETS:
        return None     # pictures, card lookups and the like: nobody's cards, nothing to switch
    owner_edit = not reading and path.startswith(OWNER_EDITS) and can_edit_others()
    if not reading and path not in VIEW_POSTS and not owner_edit:
        return jsonify({"error": "You're looking at someone else's cards, so nothing can be changed here",
                        "forbidden": True}), 403
    if not can_view_others():
        return jsonify({"error": "Log in to look at other members' cards", "forbidden": True}), 403
    if username not in accounts.circle(me):
        return jsonify({"error": f"There's no account called {username}"}), 404
    if not accounts.manager():
        region.look_as(me)    # their cards, but priced in the looker's own money
    accounts.set_current(username)
    return None


# The owner can open someone's account (Settings, People and permissions, Open account) and
# use the site as them. The page then sends this header with every request (webui/manage.js).
# What belongs to a person follows it. Looking at anything else (prices, the machine) works as
# always, and changing anything else is refused, so nothing of the owner's own changes by mistake.
MANAGE_HEADER = "X-Manage-Account"
MANAGE_GETS = ("/api/home", "/api/collection", "/api/decks", "/api/wishlist", "/api/alerts", "/api/games",
               "/api/trades", "/api/sources", "/api/offers", "/api/places", "/api/review", "/api/history",
               "/api/sets", "/api/precons", "/api/sealed", "/api/spares", "/api/bins", "/api/piles", "/api/place")
MANAGE_POSTS = ("/api/collection", "/api/decks", "/api/precons", "/api/sealed", "/api/wishlist", "/api/alerts", "/api/games", "/api/trades",
                "/api/sources", "/api/offers", "/api/places", "/api/review", "/api/history", "/api/piles",
                "/api/place", "/api/bins/preview", "/api/bins/wanted/list", "/api/vault/import")
# These stay the owner's own: how the site looks, this device's notifications, and the accounts.
MANAGE_OWN_POSTS = ("/api/prefs", "/api/push", "/api/accounts")


def open_account(username: str, method: str, path: str):
    """Switch this request to the account the owner opened, else an error answer (or None
    to leave the request as it is)."""
    me = accounts.current()
    if username == me:
        return None
    if me is None or me != accounts.owner():
        return jsonify({"error": "Only the owner can open someone else's account", "forbidden": True}), 403
    account = accounts.get(username)
    if not account:
        return jsonify({"error": f"There's no account called {username}"}), 404
    reading = method in ("GET", "HEAD", "OPTIONS")
    if any(_matches(path, rule) for rule in (MANAGE_GETS if reading else MANAGE_POSTS)):
        region.look_as(me)    # their cards, in the owner's own money, as on the rest of the page
        accounts.manage(username)
        if not reading:
            log.info("%s changed %s's account: %s", me, username, path)
        return None
    if reading or any(_matches(path, rule) for rule in MANAGE_OWN_POSTS):
        return None
    return jsonify({"error": f"That isn't part of {account.get('name') or username}'s account. Go back to yours first",
                    "forbidden": True}), 403


def _matches(path: str, rule: str) -> bool:
    return path == rule or (rule.endswith("/") and path.startswith(rule)) or path.startswith(rule + "/")


def needed(method: str, path: str) -> str:
    """The permission a request needs: "" for none (just being logged in)."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return next((perm for rule, perm in GET_NEEDS if _matches(path, rule)), "")
    best = None   # the longest matching rule wins
    for perm, rules in POST_NEEDS.items():
        for rule in rules:
            if _matches(path, rule) and (best is None or len(rule) > len(best[0])):
                best = (rule, perm)
    return best[1] if best else "admin"


# People who signed up by themselves (accounts.guest) get less room than the ones the owner
# invited, so a stranger can't fill the server's disk or read about its machine.
GUEST_HIDDEN = ("/api/bins/fill", "/api/bins/wanted/sources", "/api/cameras")
GUEST_BYTES = 5 * 1024 * 1024            # the most one request sends...
GUEST_PHOTOS = 80 * 1024 * 1024          # ...but photos of cards are big
GUEST_ROOM = 60 * 1024 * 1024            # everything they keep here together
_room: dict[str, tuple[float, int]] = {}


def _kept(username: str) -> int:
    """How many bytes someone keeps here (looked at once a minute at most)."""
    at, size = _room.get(username, (0.0, 0))
    if time.monotonic() - at > 60 or not at:
        size = sum(f.stat().st_size for f in accounts.home(username).rglob("*") if f.is_file())
        if len(_room) > 2000:
            _room.clear()
        _room[username] = (time.monotonic(), size)
    return size


def guest_limits(username: str, method: str, path: str):
    if method in ("GET", "HEAD", "OPTIONS"):
        if any(_matches(path, rule) for rule in GUEST_HIDDEN):
            return jsonify([] if path == "/api/cameras" else {"decks": [], "sources": []})
        return None
    if path != "/api/frame":     # (a camera picture has its own limit)
        request.max_content_length = GUEST_PHOTOS if path == "/api/photos" else GUEST_BYTES
        if (request.content_length or 0) > request.max_content_length:
            return jsonify({"error": "That is too much to send in one go"}), 413
    adds = not path.endswith(("/delete", "/leave", "/password", "/everywhere", "/frame", "/release"))
    try:
        full = adds and _kept(username) > GUEST_ROOM
    except OSError:
        full = False
    if full:
        return jsonify({"error": "Your account is full. Delete something, or ask whoever runs this SortR for more room"}), 413
    return None


def who() -> str | None:
    """The logged-in person, or the owner for the Pi itself."""
    if security.is_local():
        return accounts.owner()
    return accounts.user_from_token(request.cookies.get(accounts.COOKIE))


def install(app, web_dir):
    @app.before_request
    def account_guard():
        accounts.set_current(None)
        region.forget()
        if not accounts.enabled():
            return None
        if server_allowed():     # the server driving this Pi's machine (remote_machine.py)
            accounts.set_current(accounts.owner())   # its camera and focus are the owner's machine
            return None
        path = request.path
        if accounts.damaged():   # users.json broke: only the Pi itself gets in until it's fixed
            if security.is_local() or path == "/api/health":
                return None
            if path.startswith(("/api/", "/captures/")) or path.endswith(".mjpg"):
                return jsonify({"error": accounts.DAMAGED, "locked": True}), 503
            return make_response(accounts.DAMAGED, 503, {"Content-Type": "text/plain; charset=utf-8"})
        username = who()
        accounts.set_current(username)
        if path in OPEN_PATHS or path.startswith("/static/") or decks.open_to_all(request.method, path) \
                or table.open_to_all(request.method, path):
            return None     # (a deck's share link, or a game's table, works for anyone who has the link)
        api = path.startswith("/api/") or path.startswith("/captures/") or path.endswith(".mjpg")
        if username is None:
            if api:
                return jsonify({"error": "Log in first", "login": True, "locked": True}), 401
            # the Kindle page has its own login form that needs no scripts (kindle.py)
            page = "/kindle/login" if path.startswith("/kindle") else "/login"
            return redirect(page + "?next=" + quote(request.full_path.rstrip("?"), safe="/"))
        perm = needed(request.method, path)
        if perm and not accounts.can(perm):
            msg = f"Your account can't do that (it needs the {perm} permission; ask {_admin_name()})"
            if api:
                return jsonify({"error": msg, "forbidden": True}), 403
            resp = make_response(send_from_directory(web_dir, "login.html"))
            resp.status_code = 403
            return resp
        if accounts.guest(username):
            refused = guest_limits(username, request.method, path)
            if refused is not None:
                return refused
        # (A deck's guide opens as a page of its own, so its link names the account instead.)
        opened = request.headers.get(MANAGE_HEADER) if api else None
        if path.startswith("/guides/") and request.args.get("account"):
            if username != accounts.owner():
                return make_response("Only the owner can open someone else's guides", 403)
            if accounts.get(request.args["account"]):
                accounts.manage(request.args["account"])
            return None
        if opened:
            refused = open_account(opened.strip().lower(), request.method, path)
            if refused is not None:
                return refused
        if api and request.headers.get(VIEW_HEADER):
            return view_as(request.headers[VIEW_HEADER].strip().lower(), request.method, path)
        return None

    @app.teardown_request
    def forget_account(_exc=None):
        accounts.set_current(None)
        region.forget()

    def _admin_name():
        o = accounts.get(accounts.owner()) or {}
        return o.get("name") or "the owner"

    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def signed_in(username):
        resp = jsonify({"ok": True, "me": me_info(username)})
        resp.set_cookie(accounts.COOKIE, accounts.session_token(username), max_age=accounts.DAYS * 86400,
                        httponly=True, samesite="Lax", secure=security.via_https())
        return resp

    def me_info(username):
        if not accounts.enabled():
            return None
        return accounts.public(username) if username else None

    @app.get("/login")
    def login_page():
        return send_from_directory(web_dir, "login.html")

    @app.get("/api/me")
    def me():
        username = accounts.current()
        opened = (request.headers.get(MANAGE_HEADER) or "").strip().lower()
        if opened and username and username == accounts.owner() and opened != username and accounts.get(opened):
            accounts.manage(opened)
            username = opened
        return jsonify({"accounts": accounts.enabled(), "me": me_info(username), "managing": bool(accounts.manager()),
                        "perms": {p: accounts.can(p) for p in accounts.PERMS} if (username or not accounts.enabled()) else {},
                        "local": security.is_local(), "demo": demo.ON, "no_machine": prefs.no_machine(),
                        "signup": accounts.signup_open()})

    @app.route("/api/system/machine", methods=["GET", "POST"])
    def machine_shown():
        """{"hidden": true}: no sorting machine here, so its pages leave the menus (admin)."""
        if request.method == "POST":
            js = request.get_json(silent=True) or {}
            if not isinstance(js.get("hidden"), bool):
                return jsonify({"error": "Say whether the machine pages are hidden"}), 400
            prefs.set_no_machine(js["hidden"])
        return jsonify({"hidden": prefs.no_machine()})

    @app.get("/api/collection/members")
    def collection_members():
        """Whose collections this person can look at: every member's, once logged in."""
        me = accounts.current()
        ok = can_view_others()
        choices = [{k: v for k, v in accounts.public(u).items() if k != "perms"}
                   for u in accounts.circle(me)] if ok else []
        return jsonify({"accounts": accounts.enabled(), "me": me, "can_view": ok, "can_edit": can_edit_others(),
                        "choices": choices})

    @app.post("/api/login")
    def login():
        if not accounts.enabled():
            return jsonify({"ok": True, "me": None})
        where = security.client_ip()
        js = body()
        username = str(js.get("username") or "").strip().lower()
        also = accounts.login_limit(username)
        wait = accounts.take_try(where, also=also)   # counted before the slow check
        if wait:
            return jsonify({"error": f"Too many wrong passwords. Wait {accounts.wait_words(wait)} and try again"}), 429
        if not accounts.check_password(username, js.get("password")):
            return jsonify({"error": "That username and password don't match"}), 403
        accounts.clear_tries(where, also_key=also and also[0])
        return signed_in(username)

    @app.post("/api/logout")
    def logout():
        resp = jsonify({"ok": True})
        resp.delete_cookie(accounts.COOKIE)
        return resp

    @app.post("/api/logout/everywhere")
    def logout_everywhere():
        username = accounts.current()
        if not username:
            return jsonify({"error": "Log in first"}), 401
        accounts.log_out_everywhere(username)
        return signed_in(username)   # ...but stay logged in here

    @app.post("/api/password")
    def change_password():
        username = accounts.current()
        if not username:
            return jsonify({"error": "Log in first"}), 401
        js = body()
        if not accounts.check_password(username, js.get("old")):
            return jsonify({"error": "Your current password isn't right"}), 403
        try:
            accounts.update(username, password=js.get("new"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return signed_in(username)

    # --- Turning accounts on, and managing them (admins) ---

    @app.get("/api/accounts")
    def accounts_list():
        return jsonify({"accounts": accounts.enabled(), "users": accounts.everyone(), "me": accounts.current(),
                        "perms": list(accounts.PERMS), "roles": accounts.ROLES, "invites": accounts.invites(),
                        "signup": accounts.signup_open()})

    # --- Invite links: an admin makes one, the person signs themselves up ---

    @app.post("/api/accounts/invite")
    def invite_make():
        js = body()
        try:
            code = accounts.create_invite(accounts.current() or accounts.owner(), js.get("role") or "member",
                                          js.get("uses", 1), js.get("days", 7), js.get("note") or "")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"code": code, "path": "/join#" + code, "invites": accounts.invites()})

    @app.post("/api/accounts/invite/cancel")
    def invite_cancel():
        try:
            accounts.cancel_invite(body().get("id"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"invites": accounts.invites()})

    @app.get("/join")
    def join_page():
        return send_from_directory(web_dir, "join.html")

    @app.post("/api/join")
    def join():
        """{code} checks a link; {code, username, password, name} makes the account and
        logs it in."""
        where = "join:" + security.client_ip()   # its own count, so wrong links don't stop logins
        wait = accounts.too_many_tries(where)
        if wait:
            return jsonify({"error": f"Too many tries. Wait {accounts.wait_words(wait)} and try again"}), 429
        js = body()
        invite = accounts.check_invite(js.get("code"))
        if invite is None:
            accounts.note_try(where, False)
            return jsonify({"error": "This invite link is used up, ran out or was cancelled. Ask for a new one"}), 404
        if "username" not in js:
            return jsonify({"invite": invite})
        try:
            place = region.clean(js["place"]) if js.get("place") else None
            username = accounts.join(js.get("code"), js.get("username"), js.get("password"), js.get("name") or "")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if place:
            try:
                region.save(place, username)
            except OSError:
                pass   # they can pick it again in Settings
        return signed_in(username)

    @app.post("/api/signup")
    def signup():
        """{username, password, name, place}: someone makes their own account (when the
        owner opened sign-up) and is logged in."""
        if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return jsonify({"error": "Sign up on SortR's own page"}), 403
        js = body()
        try:
            place = region.clean(js["place"]) if js.get("place") else None
            username = accounts.sign_up(js.get("username"), js.get("password"), js.get("name") or "",
                                        security.client_block())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        log.info("%s signed up", username)
        if place:
            try:
                region.save(place, username)
            except OSError:
                pass   # they can pick it again in Settings
        return signed_in(username)

    @app.post("/api/leave")
    def leave():
        """{password}: delete your own account and everything in it."""
        username = accounts.current()
        wait = accounts.take_try("leave:" + str(username))
        if wait:
            return jsonify({"error": f"Too many wrong passwords. Wait {accounts.wait_words(wait)} and try again"}), 429
        if not accounts.check_password(username, body().get("password")):
            return jsonify({"error": "Your password isn't right"}), 403
        try:
            accounts.leave(username)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return logout()

    @app.post("/api/accounts/signup")
    def signup_switch():
        """{"open": true}: anyone can make an account from the login page. The owner's switch."""
        on = body().get("open")
        if not isinstance(on, bool):
            return jsonify({"error": "Say whether anyone can sign up"}), 400
        if accounts.current() != accounts.owner():
            return jsonify({"error": "Only the owner can open or close sign-up"}), 403
        try:
            accounts.set_signup(on)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"signup": accounts.signup_open()})

    @app.post("/api/accounts/let_in")
    def let_in():
        """{username}: someone who signed up by themselves becomes a member like the others."""
        try:
            accounts.let_in(str(body().get("username") or ""))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"users": accounts.everyone()})

    @app.post("/api/accounts/setup")
    def accounts_setup():
        """Turn accounts on. Whoever does it becomes the owner and keeps every card already
        here. A backup of everything is saved first."""
        if accounts.enabled():
            return jsonify({"error": accounts.DAMAGED if accounts.damaged() else "Accounts are on already"}), 400
        js = body()
        try:
            accounts._clean_username(js.get("username"))
            accounts._clean_password(js.get("password"))
            saved = save_backup("before-accounts")
            username = accounts.setup(js.get("username"), js.get("password"), js.get("name") or "")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        security.remove_pin()   # the login does the PIN's job now
        accounts.set_current(username)
        resp = signed_in(username)
        resp.set_data(jsonify({"ok": True, "me": me_info(username), "backup": saved}).get_data())
        return resp

    @app.post("/api/accounts/add")
    def accounts_add():
        js = body()
        try:
            username = accounts.add(js.get("username"), js.get("password"), js.get("name") or "",
                                    js.get("perms"), js.get("role") or "member")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"added": username, "users": accounts.everyone()})

    @app.post("/api/accounts/update")
    def accounts_update():
        js = body()
        username = str(js.get("username") or "")
        perms, role = js.get("perms"), js.get("role")
        if isinstance(role, str) and role in accounts.ROLES and perms is None:
            perms = accounts.ROLES[role]
        if js.get("password") and username == accounts.owner() and accounts.current() != username:
            return jsonify({"error": "Only the owner can change the owner's password"}), 403
        try:
            accounts.update(username, name=js.get("name"), perms=perms, password=js.get("password") or None)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"users": accounts.everyone()})

    @app.post("/api/accounts/logout")
    def accounts_logout():
        """Log someone out on every device (a lost phone). Their password stays the same."""
        username = str(body().get("username") or "")
        if not accounts.get(username):
            return jsonify({"error": "There's no account called that"}), 400
        if username == accounts.owner() and accounts.current() != username:
            return jsonify({"error": "Only the owner can log the owner out"}), 403
        accounts.log_out_everywhere(username)
        if username == accounts.current():
            return signed_in(username)   # ...but stay logged in here
        return jsonify({"users": accounts.everyone()})

    @app.post("/api/accounts/remove")
    def accounts_remove():
        username = str(body().get("username") or "")
        if username == accounts.current():
            return jsonify({"error": "You can't remove your own account"}), 400
        try:
            accounts.remove(username)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"users": accounts.everyone()})


def save_backup(label: str) -> str:
    """A zip of everything in data/backups, before a big change. Returns its name."""
    dest = config.DATA_DIR / "backups" / time.strftime(f"{label}-%Y%m%d-%H%M%S.zip")
    system.save_backup(dest)   # read back before it counts
    return dest.name
