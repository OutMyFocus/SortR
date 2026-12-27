"""Notifications on phones (mtgscanner/push.py): the app's key, the encrypted message, who
gets told what, and the Settings page's buttons."""

import base64
import json
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app import WEB
from mtgscanner import config, push, wishlist
from test_accounts import app, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401

APPLE = "https://web.push.apple.com/QGk3example"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Phone:
    """A device that turned notifications on: its key pair, and reading what it's sent."""

    def __init__(self, endpoint=APPLE):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public = self.private.public_key().public_bytes(serialization.Encoding.X962,
                                                             serialization.PublicFormat.UncompressedPoint)
        self.auth = b"0123456789abcdef"
        self.endpoint = endpoint

    def subscription(self) -> dict:
        return {"endpoint": self.endpoint, "keys": {"p256dh": b64(self.public), "auth": b64(self.auth)}}

    def read(self, body: bytes) -> dict:
        salt, (size, n) = body[:16], struct.unpack(">IB", body[16:21])
        sender_public, sealed = body[21:21 + n], body[21 + n:]
        assert size == 4096 and n == 65
        shared = self.private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender_public))
        ikm = HKDF(hashes.SHA256(), 32, self.auth, b"WebPush: info\x00" + self.public + sender_public).derive(shared)
        key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
        plain = AESGCM(key).decrypt(nonce, sealed, None)
        assert plain.endswith(b"\x02")
        return json.loads(plain[:-1])


class Service:
    """Stands in for Apple's push service: keeps what it was sent."""

    def __init__(self, status=201):
        self.status, self.got = status, []

    def __call__(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        self.got.append(SimpleNamespace(url=url, data=data, headers=headers))
        return SimpleNamespace(status_code=self.status)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)


# --- The key, the envelope, the signature -----------------------------------------------------

def test_the_app_key_is_made_once_and_kept(tmp_path):
    first = push.public_key()
    assert len(base64.urlsafe_b64decode(first + "=" * (-len(first) % 4))) == 65
    assert push.public_key() == first and "PRIVATE KEY" in json.loads((tmp_path / "push_keys.json").read_text())["private"]


def test_the_app_key_is_never_readable_by_others_not_even_while_it_is_being_saved(tmp_path, monkeypatch):
    import os
    import stat
    moved, real = [], os.replace

    def watch(src, dst):
        moved.append((stat.S_IMODE(os.stat(src).st_mode), os.path.basename(str(dst))))
        return real(src, dst)
    monkeypatch.setattr(os, "replace", watch)
    push._keys()
    assert moved == [(0o600, push.keys_file().name)]
    assert stat.S_IMODE(push.keys_file().stat().st_mode) == 0o600


def test_only_the_device_can_read_the_message():
    phone = Phone()
    body = push.encrypt(b'{"title":"Hi"}', b64(phone.public), b64(phone.auth))
    assert phone.read(body) == {"title": "Hi"}
    assert b"Hi" not in body
    with pytest.raises(Exception):
        Phone().read(body)                                   # another phone can't


def test_the_envelope_matches_the_standards_own_example():
    """RFC 8291, section 5: the same keys, salt and text have to give the same bytes."""
    un = push._unb64
    sender = ec.derive_private_key(int.from_bytes(un("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    body = push.encrypt(b"When I grow up, I want to be a watermelon",
                        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                        "BTBZMqHH6r4Tts7J_aSIgg", salt=un("DGv6ra1nlYgDCS1FRnbzlw"), sender=sender)
    assert push._b64(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8w"
                               "EqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_the_message_is_signed_as_this_app():
    header = push.signed_header(APPLE, "https://mtg.example.com", now=1_800_000_000)
    assert header.startswith("vapid t=") and header.endswith(", k=" + push.public_key())
    token = header[len("vapid t="):header.index(", k=")]
    head, claims, sig = token.split(".")
    unpad = lambda t: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))   # noqa: E731
    assert json.loads(unpad(claims)) == {"aud": "https://web.push.apple.com", "exp": 1_800_000_000 + 12 * 3600,
                                         "sub": "https://mtg.example.com"}
    raw = unpad(sig)
    key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unpad(push.public_key()))
    key.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))   # raises if it isn't ours


# --- Devices ----------------------------------------------------------------------------------

def test_only_real_push_services_are_written_to():
    phone = Phone()
    assert push.subscribe(phone.subscription(), "https://mtg.example.com", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)") == 1
    assert push.load()["subs"][0]["device"] == "iPhone"
    for bad in ("https://evil.example.com/push", "http://web.push.apple.com/x", "https://10.0.0.49:5050/api/x",
                "https://web.push.apple.com.evil.example/x"):
        with pytest.raises(ValueError):
            push.subscribe(Phone(bad).subscription(), "https://mtg.example.com")
    with pytest.raises(ValueError):
        push.subscribe({"endpoint": APPLE, "keys": {"p256dh": "AAAA", "auth": "AAAA"}}, "https://mtg.example.com")
    assert push.subscribe(phone.subscription(), "https://mtg.example.com") == 1     # the same phone again: still one
    assert push.subscribe(Phone("https://fcm.googleapis.com/fcm/send/abc").subscription(), "https://mtg.example.com") == 2
    assert push.unsubscribe(APPLE) == 1


def test_a_notification_reaches_the_phone_and_a_gone_phone_is_forgotten():
    phone, service = Phone(), Service()
    push.subscribe(phone.subscription(), "https://mtg.example.com")
    assert push.notify(None, "trades", "Sam sent you a trade offer", "You get Sol Ring", "/offers", post=service, wait=True)
    sent = service.got[0]
    assert sent.url == APPLE and sent.headers["Content-Encoding"] == "aes128gcm" and sent.headers["TTL"] == "86400"
    assert sent.headers["Authorization"].startswith("vapid t=")
    assert phone.read(sent.data) == {"title": "Sam sent you a trade offer", "body": "You get Sol Ring", "url": "/offers",
                                     "tag": "trades"}
    # That kind switched off: nothing goes out.
    push.set_kinds({"trades": False})
    assert not push.notify(None, "trades", "x", post=service, wait=True) and len(service.got) == 1
    assert push.notify(None, "wishlist", "x", post=service, wait=True)
    # The push service says the phone is gone (the app was deleted): it's dropped.
    gone = Service(410)
    assert push.deliver(None, {"title": "x"}, gone) == 0
    assert push.load()["subs"] == []
    assert not push.notify(None, "wishlist", "x", post=service, wait=True)


# --- The pages --------------------------------------------------------------------------------

def test_settings_turns_notifications_on_and_off(app, tmp_path, monkeypatch):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    state = sam.get("/api/push").get_json()
    assert state["ready"] and state["key"] == push.public_key() and state["devices"] == []
    assert {k["key"] for k in state["kinds"]} == {"trades", "wishlist"}       # a member without the machine
    assert {k["key"] for k in nic.get("/api/push").get_json()["kinds"]} == {"trades", "wishlist", "machine", "valuable"}
    assert sam.post("/api/push/test", json={}).status_code == 400            # nothing to send to yet
    phone = Phone()
    r = sam.post("/api/push/subscribe", json={"subscription": phone.subscription()},
                 headers={"User-Agent": "Mozilla/5.0 (iPhone)"})
    assert r.status_code == 200 and r.get_json()["devices"][0]["device"] == "iPhone"
    assert (tmp_path / "users" / "sam" / "push.json").exists()
    assert nic.get("/api/push").get_json()["devices"] == []                   # each account has its own
    assert sam.post("/api/push/subscribe", json={"subscription": {"endpoint": "https://evil.example/x"}}).status_code == 400
    service = Service()
    monkeypatch.setattr(push.requests, "post", service)
    assert sam.post("/api/push/test", json={}).get_json()["sent"] == 1
    assert phone.read(service.got[0].data)["title"] == "SortR notifications work"
    off = sam.post("/api/push/kinds", json={"on": {"wishlist": False}}).get_json()
    assert [k["on"] for k in off["kinds"] if k["key"] == "wishlist"] == [False]
    assert sam.post("/api/push/unsubscribe", json={"endpoint": APPLE}).get_json()["devices"] == []


def test_the_worker_script_is_served_from_the_top_without_a_login(app, tmp_path):  # noqa: F811
    turn_on(app, tmp_path)
    r = app.test_client().get("/sw.js")
    assert r.status_code == 200 and r.headers["Service-Worker-Allowed"] == "/" and "no-cache" in r.headers["Cache-Control"]
    assert b"showNotification" in r.data and b"notificationclick" in r.data
    assert '<script src="/static/push.js"></script>' in (WEB / "settings.html").read_text()
    assert 'register("/sw.js"' in (WEB / "push.js").read_text()


def test_a_trade_offer_and_its_answer_are_told(app, tmp_path, monkeypatch):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    told = []
    monkeypatch.setattr(push, "notify", lambda who, kind, title, body="", url="/", tag="", **k: told.append((who, kind, title, body, url)))
    offer = nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 1}, "give": {"id1#normal": 1}}).get_json()["offers"][0]
    assert told[-1] == ("sam", "trades", "Nic sent you a trade offer", "You get Card 1 for Card 2", "/offers")
    assert nic.post("/api/offers/send", json={"to": "sam"}).status_code == 400 and len(told) == 1   # refused: nothing told
    sam.post("/api/offers/answer", json={"id": offer["id"], "action": "accept"})
    assert told[-1][:3] == ("nic", "trades", "Sam accepted your trade offer")
    second = nic.post("/api/offers/send", json={"to": "sam", "get": {"id1#normal": 1}}).get_json()["offers"][0]
    nic.post("/api/offers/answer", json={"id": second["id"], "action": "cancel"})
    assert len(told) == 3                                                    # cancelling tells nobody


# --- The wishlist -----------------------------------------------------------------------------

def test_a_wishlist_card_at_your_price_is_told_once(db, monkeypatch):  # noqa: F811
    from app import Scanner
    scanner = Scanner(db, None, source=None)
    push.subscribe(Phone().subscription(), "https://mtg.example.com")
    item = wishlist.add("Card 2", target=5)
    price = {"now": 9.0}
    monkeypatch.setattr(wishlist, "priced", lambda items, *a, **k: [
        i | {"display": i["name"], "price": price["now"], "owned": 0, "deal": price["now"] <= i["target"]} for i in items])
    told = []
    monkeypatch.setattr(push, "notify", lambda who, kind, title, body="", url="/", tag="", **k: told.append((kind, title, body)) or True)
    assert push.wishlist_deals(scanner) == 0 and told == []                  # still over the price
    price["now"] = 4.5
    assert push.wishlist_deals(scanner) == 1
    assert told == [("wishlist", "Card 2 is $4.50", "You wanted it at $5.00 or less.")]
    assert push.load()["deals"] == [item["id"]]
    assert push.wishlist_deals(scanner) == 0 and len(told) == 1              # not again tomorrow
    price["now"] = 9.0
    push.wishlist_deals(scanner)
    price["now"] = 4.0
    assert push.wishlist_deals(scanner) == 1                                 # it came down again


# --- The sorter -------------------------------------------------------------------------------

def card(name, price, status="saved"):
    return {"status": status, "name": name, "price": price, "bin": 3, "bin_label": "$10+ (valuable!)"}


def test_what_a_sort_run_tells():
    notes = {}
    assert push.run_news(notes, {"running": True, "cards": [card("Sol Ring", 2.5)]}) == [
        ("valuable", "Sol Ring: $2.50", "The sorter just scanned it. It went to $10+ (valuable!).", 2.5)]
    assert push.run_news(notes, {"running": True, "cards": [card("Sol Ring", 2.5)]}) == []     # the same card: once
    waiting = push.run_news(notes, {"running": True, "cards": [card("Sol Ring", 2.5)], "waiting": {"kind": "bin_full"}})
    assert [n[:2] for n in waiting] == [("machine", "The sorter is waiting for you")]
    cards = [card("Sol Ring", 2.5), card("Mana Crypt", 240.0), card(None, None, "unknown")]
    end = push.run_news(notes, {"running": False, "cards": cards, "done": "nothing came out twice in a row: the hopper is empty"})
    assert end[0][0] == "valuable" and end[1][:3] == ("machine", "The sort run is finished", "2 cards sorted, worth $242.50.")
    stuck = push.run_news({}, {"running": False, "cards": [], "done": "a card went over the stop bar: take it off and start again"})
    assert stuck[0][1] == "The sorter stopped and needs a hand" and stuck[0][2].startswith("A card went over the stop bar")
    assert push.run_news({}, {"running": False, "cards": [], "done": "stopped"}) == []          # stopped by hand


def test_a_run_is_followed_to_its_end(monkeypatch):
    looks = iter([{"running": True, "cards": []},
                  {"running": True, "cards": [card("Mana Crypt", 240.0), card("Sol Ring", 2.5)]},
                  {"running": False, "cards": [card("Mana Crypt", 240.0), card("Sol Ring", 2.5)],
                   "done": "nothing came out twice in a row: the hopper is empty"}])
    told = []
    monkeypatch.setattr(push, "notify", lambda who, kind, title, *a, **k: told.append((kind, title)) or True)
    monkeypatch.setattr(wishlist, "load_alerts", lambda: {"big_card": 20.0})
    monkeypatch.setattr(push, "_watching", threading.Lock())   # (another test's run may still be followed)
    assert push.watch_run(lambda: next(looks), sleep=lambda s: None)
    for _ in range(200):
        if not push._watching.locked():
            break
        time.sleep(0.01)
    assert told == [("valuable", "Mana Crypt: $240.00"), ("machine", "The sort run is finished")]   # not the $2.50 card
    assert not push._watching.locked()


class Chat:
    """Discord or ntfy: what was posted."""
    def __init__(self):
        self.got = []

    def __call__(self, url, data=None, json=None, headers=None, timeout=None, allow_redirects=True):
        self.got.append(SimpleNamespace(url=url, data=data, json=json, headers=headers))
        return SimpleNamespace(status_code=204)


def test_discord_and_ntfy_get_the_same_news():
    chat = Chat()
    push.set_hook("https://discord.com/api/webhooks/123/abc")
    assert push.notify(None, "trades", "Sam sent you a trade offer", "You get Sol Ring", post=chat, wait=True)
    assert chat.got[0].json["content"] == "**Sam sent you a trade offer**\nYou get Sol Ring"
    push.set_hook("https://ntfy.sh/my-sortr")
    push.notify(None, "wishlist", "Deal", "Sol Ring is $1", post=chat, wait=True)
    assert chat.got[1].url == "https://ntfy.sh/my-sortr" and chat.got[1].data == b"Sol Ring is $1"
    assert chat.got[1].headers["Title"] == "Deal"
    push.set_kinds({"wishlist": False})
    assert not push.notify(None, "wishlist", "x", post=chat, wait=True)


@pytest.mark.parametrize("url", ["http://ntfy.sh/x", "https://discord.com/not-a-hook", "https://10.0.0.49/x",
                                 "https://user:pw@ntfy.sh/x", "https://ntfy.sh/a/b"])
def test_a_member_can_only_point_it_at_discord_or_ntfy(url):
    with pytest.raises(ValueError):
        push.set_hook(url)


def test_the_owner_may_use_a_self_hosted_ntfy(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert sam.post("/api/push/hook", json={"url": "https://ntfy.home.example/sortr"}).status_code == 400
    assert nic.post("/api/push/hook", json={"url": "https://ntfy.home.example/sortr"}).get_json()["hook"]
    assert sam.post("/api/push/hook", json={"url": "https://ntfy.sh/sams"}).get_json()["hook"] == "https://ntfy.sh/sams"
    assert sam.post("/api/push/hook", json={"url": ""}).get_json()["hook"] == ""


# --- A chat address can't be used to make the server call somewhere else ----------------------

@pytest.mark.parametrize("url", ["https://evildiscord.com/api/webhooks/1/x", "https://notdiscordapp.com/api/webhooks/1/x",
                                 "https://discord.com.evil.example/api/webhooks/1/x"])
def test_a_look_alike_of_discord_is_not_discord(url):
    """Anyone may point their notifications at Discord. A site whose name only ends in the
    same letters is someone else's server, and a member could have had this one call it."""
    with pytest.raises(ValueError):
        push.set_hook(url)


def test_discords_other_addresses_are_still_discord():
    push.set_hook("https://ptb.discord.com/api/webhooks/1/x")
    assert push.load()["hook"] == "https://ptb.discord.com/api/webhooks/1/x"
    push.set_hook("https://discordapp.com/api/webhooks/1/x")
    assert push.load()["hook"] == "https://discordapp.com/api/webhooks/1/x"


class Elsewhere:
    """A web server that answers a message by sending the caller on to another address
    (its own /inside), and writes down every address it was asked for."""

    def __init__(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        asked = self.asked = []

        class Answer(BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/inside":
                    self.send_response(200)
                else:
                    self.send_response(307)
                    self.send_header("Location", "/inside")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Answer)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def elsewhere():
    server = Elsewhere()
    yield server
    server.close()


def test_a_chat_message_is_not_sent_on_to_another_address(elsewhere):
    """The chat server answers "go there instead": the message stops here. Followed, such an
    answer made this server post to an address inside the home network, as itself."""
    assert push.send_hook(elsewhere.url + "/hook", {"title": "Deal", "body": "Sol Ring is $1"}) is False
    assert elsewhere.asked == ["/hook"]


def test_a_phone_notification_is_not_sent_on_to_another_address(elsewhere):
    phone = Phone(elsewhere.url + "/push")
    keys = phone.subscription()["keys"]
    sub = {"endpoint": phone.endpoint, "p256dh": keys["p256dh"], "auth": keys["auth"], "site": "https://sortr.example"}
    assert push._post(sub, b'{"title":"x"}') == 307
    assert elsewhere.asked == ["/push"]
