"""Notifications on a phone or a computer, even with SortR closed (Web Push).

Someone turns them on in Settings, on each device they want them on. On an iPhone that
only works from the app on the Home Screen (Share, then Add to Home Screen), iOS 16.4 or
newer. The device then gives the app an address at Apple's, Google's or Mozilla's push
service, and a message sent there shows up as a notification.

What is sent, each kind with its own switch:

  trades     someone sent you a trade offer, or answered yours
  wishlist   a card on your wishlist is at or under the price you set
  machine    a sort run finished, or stopped and needs a hand
  valuable   the sorter scanned a card worth more than your alert amount (Settings)

Files: data/push_keys.json holds the app's key pair (made the first time it's needed);
each account's push.json holds its devices and switches.

The message is encrypted for the one device (RFC 8291) and signed with the app's key
(VAPID, RFC 8292), so the push service can't read it and nobody else can send as SortR.
"""

import base64
import json
import logging
import os
import struct
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests
from flask import jsonify, request, send_from_directory

from . import accounts, config, files

try:   # the one extra package; without it the rest of the app works, minus notifications
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    READY = True
except ImportError:   # pragma: no cover
    READY = False

log = logging.getLogger("push")

KINDS = {
    "trades": "Trades: an offer for you, or an answer to yours",
    "wishlist": "Wishlist: a card at or under your price",
    "machine": "The sorter: a run finished, or it stopped and needs a hand",
    "valuable": "The sorter scanned a card worth more than your alert amount",
}
# Only real push services are ever written to, whatever address a browser hands over.
SERVICES = (".push.apple.com", "fcm.googleapis.com", ".googleapis.com", ".push.services.mozilla.com",
            ".notify.windows.com")
MAX_DEVICES = 10
_lock = threading.Lock()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    text = str(text or "")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _read(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


# --- The app's own key ------------------------------------------------------------------

def keys_file() -> Path:
    return config.DATA_DIR / "push_keys.json"


def _keys():
    """(private key, public key as the browser wants it). Made once, then kept: a new key
    would cut off every device that already turned notifications on."""
    with _lock:
        saved = _read(keys_file(), {})
        if saved.get("private"):
            try:
                private = serialization.load_pem_private_key(saved["private"].encode(), None)
                return private, saved["public"]
            except (ValueError, TypeError, KeyError):
                pass
        private = ec.generate_private_key(ec.SECP256R1())
        public = _b64(private.public_key().public_bytes(serialization.Encoding.X962,
                                                        serialization.PublicFormat.UncompressedPoint))
        pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        files.write_private(keys_file(), {"private": pem, "public": public})
        return private, public


def public_key() -> str:
    return _keys()[1] if READY else ""


# --- One account's devices and switches ---------------------------------------------------

def store_file(username: str | None = None) -> Path:
    return accounts.user_file("push.json", username)


def load(username: str | None = None) -> dict:
    data = _read(store_file(username), {})
    subs = [s for s in data.get("subs", []) if isinstance(s, dict) and s.get("endpoint")]
    off = [k for k in data.get("off", []) if k in KINDS]
    hook = str(data.get("hook") or "")
    return {"subs": subs, "off": off, "deals": [str(d) for d in data.get("deals", [])][:500],
            "hook": hook if hook_allowed(hook, admin=True) else ""}


# --- A chat app as well: Discord, or ntfy ---------------------------------------------------
# Not everyone keeps the site open on a phone. A Discord channel's webhook address, or an
# ntfy topic (the ntfy app on a phone, no account needed), gets the same news as the
# phone notifications. Anyone may use Discord or ntfy.sh; a server of your own (a self-hosted
# ntfy) only the owner sets, so a member can't make the server call into the home network.
HOOK_HOSTS = ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com", "ntfy.sh")


def _discord(host: str) -> bool:
    """Discord itself or one of its own addresses (ptb.discord.com). Not a site whose name only
    ends the same way: evildiscord.com is anyone's, and a member could set it as their hook."""
    return any(host == site or host.endswith("." + site) for site in ("discord.com", "discordapp.com"))


def _send(url, **kw):
    """requests.post that stops at the address it was given. A chat or push service has no
    reason to answer "post this somewhere else instead", and a server that does could send
    this app's own request into the home network (to this app itself, where a request from
    the same computer counts as the owner's)."""
    return requests.post(url, allow_redirects=False, **kw)


def hook_allowed(url: str, admin: bool = False) -> bool:
    u = urlsplit(str(url or ""))
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or len(url) > 400 or u.username or u.password:
        return False
    if _discord(host):
        return u.path.startswith("/api/webhooks/")
    if host in HOOK_HOSTS:
        return len(u.path.strip("/")) >= 1 and "/" not in u.path.strip("/")   # ntfy.sh/<topic>
    return admin


def set_hook(url: str, username: str | None = None, admin: bool = False) -> str:
    url = str(url or "").strip()
    if url and not hook_allowed(url, admin):
        raise ValueError("Paste a Discord webhook address (https://discord.com/api/webhooks/...) "
                         "or an ntfy topic (https://ntfy.sh/your-topic)")
    with _lock:
        data = _read(store_file(username), {})
        data["hook"] = url
        _save(data, username)
    return url


def send_hook(url: str, payload: dict, post=None) -> bool:
    """One message to a Discord webhook or an ntfy topic. True when it went."""
    host = (urlsplit(url).hostname or "").lower()
    title, text = payload.get("title", "SortR"), payload.get("body", "")
    try:
        if _discord(host):
            r = (post or _send)(url, json={"content": f"**{title}**\n{text}".strip()[:1900],
                                           "username": "SortR"}, timeout=10)
        else:
            r = (post or _send)(url, data=(text or title).encode(), timeout=10,
                                headers={"Title": title.encode("ascii", "replace").decode(), "Tags": "flower_playing_cards"})
        return 200 <= r.status_code < 300
    except (requests.RequestException, ValueError, TypeError) as e:
        log.warning("A message to the chat app didn't go out: %s", e)
        return False


def _save(data: dict, username: str | None = None):
    _write(store_file(username), data)


def allowed(endpoint: str) -> bool:
    url = urlsplit(str(endpoint or ""))
    host = (url.hostname or "").lower()
    return url.scheme == "https" and any(host == s.lstrip(".") or host.endswith(s) for s in SERVICES)


def subscribe(sub: dict, site: str, agent: str = "", username: str | None = None) -> int:
    """Remember a device. Returns how many this account has now."""
    sub = sub if isinstance(sub, dict) else {}
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    endpoint, p256dh, auth = str(sub.get("endpoint") or ""), str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
    if not allowed(endpoint) or len(endpoint) > 1000:
        raise ValueError("That isn't a push service this app sends to")
    try:
        if len(_unb64(p256dh)) != 65 or len(_unb64(auth)) != 16:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("The device's keys don't look right. Turn notifications off and on again")
    with _lock:
        data = load(username)
        subs = [s for s in data["subs"] if s["endpoint"] != endpoint]
        subs.append({"endpoint": endpoint, "p256dh": p256dh, "auth": auth, "site": site.rstrip("/"),
                     "device": device_name(agent), "added": time.strftime("%Y-%m-%d")})
        data["subs"] = subs[-MAX_DEVICES:]
        _save(data, username)
        return len(data["subs"])


def unsubscribe(endpoint: str, username: str | None = None) -> int:
    with _lock:
        data = load(username)
        data["subs"] = [s for s in data["subs"] if s["endpoint"] != endpoint]
        _save(data, username)
        return len(data["subs"])


def set_kinds(on: dict, username: str | None = None) -> list[str]:
    with _lock:
        data = load(username)
        off = set(data["off"])
        for kind, wanted in on.items():
            if kind in KINDS:
                off.discard(kind) if wanted else off.add(kind)
        data["off"] = sorted(off)
        _save(data, username)
        return data["off"]


def device_name(agent: str) -> str:
    a = agent or ""
    for mark, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone"), ("Macintosh", "Mac"),
                       ("Windows", "Windows PC"), ("Linux", "Linux PC")):
        if mark in a:
            return name
    return "A device"


# --- Sending ------------------------------------------------------------------------------

def encrypt(message: bytes, p256dh: str, auth: str, salt: bytes | None = None, sender=None) -> bytes:
    """The message as only that device can read it (RFC 8291, "aes128gcm", one record)."""
    device_public = _unb64(p256dh)
    device_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device_public)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    sender_public = sender.public_key().public_bytes(serialization.Encoding.X962,
                                                     serialization.PublicFormat.UncompressedPoint)
    salt = salt or os.urandom(16)
    shared = sender.exchange(ec.ECDH(), device_key)
    ikm = HKDF(hashes.SHA256(), 32, _unb64(auth), b"WebPush: info\x00" + device_public + sender_public).derive(shared)
    key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    sealed = AESGCM(key).encrypt(nonce, message + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(sender_public)) + sender_public + sealed


def signed_header(endpoint: str, site: str, now: float | None = None) -> str:
    """The Authorization header that says "this is from SortR" (VAPID)."""
    private, public = _keys()
    url = urlsplit(endpoint)
    claims = {"aud": f"{url.scheme}://{url.netloc}", "exp": int((now or time.time()) + 12 * 3600),
              "sub": site if site.startswith("https://") else "https://sortr.invalid"}
    head = _b64(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    unsigned = head + "." + _b64(json.dumps(claims, separators=(",", ":")).encode())
    r, s = decode_dss_signature(private.sign(unsigned.encode(), ec.ECDSA(hashes.SHA256())))
    token = unsigned + "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={public}"


def _post(sub: dict, payload: bytes, post=None) -> int:
    body = encrypt(payload, sub["p256dh"], sub["auth"])
    headers = {"Authorization": signed_header(sub["endpoint"], sub.get("site", "")), "Content-Encoding": "aes128gcm",
               "Content-Type": "application/octet-stream", "TTL": "86400", "Urgency": "normal"}
    r = (post or _send)(sub["endpoint"], data=body, headers=headers, timeout=10)
    return r.status_code


def deliver(username: str | None, payload: dict, post=None) -> int:
    """Send to every device of one account, now. Devices whose address is gone (the app
    was removed, notifications turned off in the phone's settings) are forgotten.
    Returns how many took it."""
    mine = load(username)
    hooked = 1 if mine["hook"] and send_hook(mine["hook"], payload, post) else 0
    if not READY:
        return hooked
    subs = mine["subs"]
    data = json.dumps(payload, separators=(",", ":")).encode()
    sent, gone = hooked, []
    for sub in subs:
        if not allowed(sub["endpoint"]):
            continue
        try:
            status = _post(sub, data, post)
        except (requests.RequestException, ValueError, TypeError, KeyError) as e:
            log.warning("A notification didn't go out: %s", e)
            continue
        if status in (404, 410):
            gone.append(sub["endpoint"])
        elif 200 <= status < 300:
            sent += 1
        else:
            log.warning("The push service answered %s for %s", status, sub.get("device"))
    if gone:
        with _lock:
            data_now = load(username)
            data_now["subs"] = [s for s in data_now["subs"] if s["endpoint"] not in gone]
            _save(data_now, username)
    return sent


def notify(username: str | None, kind: str, title: str, body: str = "", url: str = "/", tag: str = "", post=None,
           wait: bool = False) -> bool:
    """Tell one account something, if it wants that kind and has a device. Sent in the
    background (a slow push service never holds up the page that caused it). True when
    there was somewhere to send it."""
    if kind not in KINDS:
        return False
    if accounts.enabled() and username not in accounts.usernames():
        return False
    data = load(username)
    if kind in data["off"] or not ((data["subs"] and READY) or data["hook"]):
        return False
    payload = {"title": title[:120], "body": body[:300], "url": url, "tag": tag or kind}
    if wait:
        deliver(username, payload, post)
    else:
        threading.Thread(target=deliver, args=(username, payload, post), daemon=True, name="push").start()
    return True


def notify_who_can(perm: str, kind: str, title: str, body: str = "", url: str = "/", tag: str = "", **more) -> int:
    """Tell everyone with a permission (the sorter's news goes to whoever may run it)."""
    people = [u for u in accounts.usernames() if accounts.can(perm, u)] if accounts.enabled() else [None]
    return sum(1 for u in people if notify(u, kind, title, body, url, tag, **more))


# --- The wishlist ---------------------------------------------------------------------------

def wishlist_deals(scanner, **more) -> int:
    """After prices were refreshed: tell each account about wishlist cards that are now at
    or under the price they set. Each card is told once, and again only after it went back
    over the price and came down again."""
    from . import wishlist
    from .library import read_rows
    told = 0
    for username in accounts.each_user():
        data = load(username)
        if "wishlist" in data["off"] or not (data["subs"] or data["hook"]):
            continue
        items = [i for i in wishlist.load_items() if i.get("target") is not None]
        if not items and not data["deals"]:
            continue
        try:
            with scanner.lock:
                rows = read_rows(accounts.collection_csv())
            priced = wishlist.priced(items, rows, scanner.matcher, scanner.vault, getattr(scanner, "live", None))
        except Exception:   # Scryfall or a store didn't answer: next time
            continue
        deals = [i for i in priced if i["deal"] and not i["owned"]]
        fresh = [i for i in deals if i["id"] not in data["deals"]]
        if fresh:
            first = fresh[0]
            title = (f"{first['display']} is ${first['price']:.2f}" if len(fresh) == 1
                     else f"{len(fresh)} wishlist cards are at your price")
            body = (f"You wanted it at ${first['target']:.2f} or less." if len(fresh) == 1
                    else ", ".join(f"{i['display']} ${i['price']:.2f}" for i in fresh[:4]))
            if notify(username, "wishlist", title, body, "/wishlist", "wishlist", **more):
                told += 1
        if fresh or len(deals) != len(data["deals"]):
            with _lock:
                now = load(username)
                now["deals"] = [i["id"] for i in deals]
                _save(now, username)
    return told


# --- The sorter ------------------------------------------------------------------------------

_watching = threading.Lock()


def _alert_amount(username) -> float | None:
    from . import wishlist
    with accounts.acting_as(username):
        return wishlist.load_alerts().get("big_card")


def run_news(before: dict, now: dict) -> list[tuple[str, str, str]]:
    """What changed in a sort run between two looks at its status, as (kind, title, text, price):
    valuable cards that came through, a card waiting for a choice, and how the run ended.
    `before` is this function's own notes (cards seen, waiting told), updated in place."""
    news = []
    cards = now.get("cards") or []
    for c in cards[before.get("cards", 0):]:
        if c.get("status") == "saved" and isinstance(c.get("price"), (int, float)):
            news.append(("valuable", f"{c.get('name')}: ${c['price']:.2f}",
                         f"The sorter just scanned it. It went to {c.get('bin_label') or 'bin ' + str(c.get('bin'))}.",
                         c["price"]))
    before["cards"] = len(cards)
    waiting = now.get("waiting")
    if waiting and not before.get("waiting"):
        news.append(("machine", "The sorter is waiting for you", "A card is on the bed and needs a choice.", None))
    before["waiting"] = bool(waiting)
    if not now.get("running") and now.get("done"):
        reason, saved = str(now["done"]), sum(1 for c in cards if c.get("status") == "saved")
        worth = sum(c.get("price") or 0 for c in cards if c.get("status") == "saved")
        count = f"{saved} card{'' if saved == 1 else 's'} sorted, worth ${worth:,.2f}."
        if "hopper is empty" in reason:
            news.append(("machine", "The sort run is finished", count, None))
        elif reason != "stopped":   # stopped by hand: whoever pressed it knows
            news.append(("machine", "The sorter stopped and needs a hand", f"{reason[:1].upper()}{reason[1:]}. {count}", None))
    return news


def watch_run(status, every: float = 5.0, sleep=time.sleep, hours: float = 8, **more) -> bool:
    """Follow a sort run that just started until it ends, and send its news to everyone who
    may use the machine. `status` is the run's status call (the Pi's, from the server).
    One run is followed at a time. False when one is being followed already."""
    if not READY or not _watching.acquire(blocking=False):
        return False

    def tell(kind, title, text, price):
        people = [u for u in accounts.usernames() if accounts.can("machine", u)] if accounts.enabled() else [None]
        for u in people:
            if kind == "valuable":
                amount = _alert_amount(u)
                if amount is None or price < amount:
                    continue
            notify(u, kind, title, text, "/machine", kind, **more)

    def follow():
        notes, misses, until = {}, 0, time.time() + hours * 3600
        try:
            while time.time() < until:
                try:
                    now = status()
                    misses = 0
                except Exception:   # the Pi didn't answer: a few tries, then give up
                    misses += 1
                    if misses > 12:
                        return
                    sleep(every)
                    continue
                for item in run_news(notes, now):
                    tell(*item)
                if not now.get("running"):
                    return
                sleep(every)
        finally:
            _watching.release()
    threading.Thread(target=follow, daemon=True, name="push-run").start()
    return True


# --- Web routes -------------------------------------------------------------------------------

def add_push_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def answer(extra=None):
        me = accounts.current()
        data = load(me)
        # The sorter's news is for the people who may use the sorter.
        shown = {k: v for k, v in KINDS.items()
                 if k not in ("machine", "valuable") or not accounts.enabled() or accounts.can("machine", me)}
        return jsonify({"ready": READY, "key": public_key(), "hook": data["hook"],
                        "kinds": [{"key": k, "label": v, "on": k not in data["off"]} for k, v in shown.items()],
                        "devices": [{"device": s.get("device", "A device"), "added": s.get("added", ""),
                                     "endpoint": s["endpoint"]} for s in data["subs"]]} | (extra or {}))

    @app.get("/sw.js")
    def service_worker():
        """The little script the browser keeps running for notifications. It has to live
        at the top of the site to be allowed to open any page of it."""
        resp = send_from_directory(web_dir, "sw.js", mimetype="text/javascript")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    @app.get("/api/push")
    def push_state():
        return answer()

    @app.post("/api/push/subscribe")
    def push_subscribe():
        if not READY:
            return jsonify({"error": "Notifications aren't available on this copy of the app"}), 400
        try:
            # Notifications only exist on https, whatever the tunnel in front made of the request.
            subscribe(body().get("subscription") or {}, "https://" + request.host, request.headers.get("User-Agent", ""),
                      accounts.current())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer()

    @app.post("/api/push/unsubscribe")
    def push_unsubscribe():
        unsubscribe(str(body().get("endpoint") or ""), accounts.current())
        return answer()

    @app.post("/api/push/kinds")
    def push_kinds():
        on = body().get("on")
        set_kinds(on if isinstance(on, dict) else {}, accounts.current())
        return answer()

    @app.post("/api/push/hook")
    def push_hook():
        """{url}: a Discord webhook or an ntfy topic that gets the same news ("" turns it off)."""
        me = accounts.current()
        try:
            set_hook(body().get("url"), me, admin=not accounts.enabled() or accounts.can("admin", me))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer()

    @app.post("/api/push/test")
    def push_test():
        me = accounts.current()
        mine = load(me)
        if not mine["subs"] and not mine["hook"]:
            return jsonify({"error": "Turn notifications on first"}), 400
        sent = deliver(me, {"title": "SortR notifications work", "body": "This is the test you asked for.",
                            "url": "/settings", "tag": "test"})
        if not sent:
            return jsonify({"error": "The notification couldn't be sent. Turn notifications off and on again"}), 502
        return answer({"sent": sent})
