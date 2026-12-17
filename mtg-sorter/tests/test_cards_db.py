"""The card database itself: the two-part fingerprint, older databases, and building it."""

import io
import threading
import time

import cv2
import numpy as np
from PIL import Image

import build_db
from mtgscanner import config, system
from mtgscanner.database import Matcher, connect
from mtgscanner.vision import FINGERPRINT_BYTES, fingerprint, fingerprint_pil
from test_scanner import fake_card
from test_system import client, data  # noqa: F401  (fixtures)
from test_scanner import db  # noqa: F401


def _insert(conn, i, fp, name=None):
    conn.execute("INSERT INTO cards VALUES (?, ?, 'tst', 'Test Set', ?, 'rare', '', 1.0, NULL, ?)",
                 (f"id{i}", name or f"Card {i}", str(i), fp))


def test_fingerprint_is_whole_card_then_art():
    card = fake_card(5)
    fp = fingerprint(card)
    assert len(fp) == FINGERPRINT_BYTES == 64
    rgb = Image.fromarray(cv2.cvtColor(card, cv2.COLOR_BGR2RGB))
    assert fingerprint_pil(rgb) == fp
    # A card whose art differs, with the same frame, differs mostly in the art half.
    other = card.copy()
    cv2.rectangle(other, (60, 100), (420, 360), (10, 200, 30), -1)
    fp2 = fingerprint(other)
    bits = lambda a, b: int(np.unpackbits(np.frombuffer(a, np.uint8) ^ np.frombuffer(b, np.uint8)).sum())
    assert bits(fp[32:], fp2[32:]) > bits(fp[:32], fp2[:32])


def test_older_whole_card_fingerprints_still_match(tmp_path):
    """A database from before the art fingerprint keeps working, mixed with new rows."""
    conn = connect(tmp_path / "cards.db")
    for i in range(4):
        fp = fingerprint(fake_card(i))
        _insert(conn, i, fp[:32] if i % 2 else fp)     # cards 1 and 3 have the old 32-byte one
    conn.commit()
    m = Matcher(conn)
    assert m.old_count == 2
    for i in range(4):
        hit = m.rank(fingerprint(fake_card(i)))
        assert hit.id == f"id{i}" and hit.distance == 0
    # and a learned scan (64 bytes) joins in without a reload
    m.add_learned("scan.jpg", "id1", fingerprint(fake_card(1)))
    assert m.rank(fingerprint(fake_card(1))).id == "id1"


def _scryfall_card(i, usd="1.00"):
    return {"id": f"id{i}", "name": f"Card {i}", "set": "tst", "set_name": "Test Set", "collector_number": str(i),
            "rarity": "rare", "colors": ["G"], "prices": {"usd": usd, "usd_foil": None},
            "image_uris": {"small": f"https://cards.scryfall.io/small/{i}.jpg"}}


def test_build_adds_new_cards_upgrades_old_ones_and_refreshes_prices(tmp_path, monkeypatch):
    path = tmp_path / "cards.db"
    conn = connect(path)
    _insert(conn, 0, fingerprint(fake_card(0)))           # up to date: only its price changes
    _insert(conn, 1, fingerprint(fake_card(1))[:32])      # older fingerprint: fetched again
    conn.commit()
    fetched = []

    def fake_fetch(url):
        fetched.append(url)
        i = int(url.rsplit("/", 1)[1].split(".")[0])
        buf = io.BytesIO()
        Image.fromarray(cv2.cvtColor(fake_card(i), cv2.COLOR_BGR2RGB)).save(buf, "JPEG")
        return fingerprint_pil(Image.open(buf))

    monkeypatch.setattr(build_db, "fetch_fingerprint", fake_fetch)
    source = [_scryfall_card(0, "9.99"), _scryfall_card(1), _scryfall_card(2),
              _scryfall_card(2),                                 # listed twice: counted once
              {**_scryfall_card(3), "digital": True}]          # digital-only cards are left out
    batches = []
    result = build_db.build(iter(source), path, progress=lambda s: None, on_batch=lambda: batches.append(1))
    assert result == {"added": 1, "upgraded": 1, "refreshed": 2, "skipped": 0, "total": 3, "backs": 0,
                      "no_picture": 0}
    assert sorted(u.rsplit("/", 1)[1] for u in fetched) == ["1.jpg", "2.jpg"]
    conn = connect(path)
    rows = dict(conn.execute("SELECT id, length(fingerprint) FROM cards").fetchall())
    assert rows == {"id0": 64, "id1": 64, "id2": 64}
    assert conn.execute("SELECT price_usd FROM cards WHERE id = 'id0'").fetchone()[0] == 9.99


def _double_faced(i: int) -> dict:
    card = _scryfall_card(i)
    del card["image_uris"]
    card["name"] = f"Card {i} // Back {i}"
    card["card_faces"] = [{"image_uris": {"small": f"https://cards.scryfall.io/small/{i}.jpg"}},
                          {"image_uris": {"small": f"https://cards.scryfall.io/small/{i + 50}.jpg"}}]
    return card


def test_double_faced_cards_read_on_either_face(tmp_path, monkeypatch):
    """A double-faced card's back gets its own fingerprint, so the card reads whichever
    face is up; a database built before that gets the backs on its next build."""
    path = tmp_path / "cards.db"
    conn = connect(path)
    _insert(conn, 4, fingerprint(fake_card(4)))   # in the database already, from before backs were read
    conn.commit()
    fetched = []

    def fake_fetch(url):
        fetched.append(url)
        i = int(url.rsplit("/", 1)[1].split(".")[0])
        return fingerprint(fake_card(i))

    monkeypatch.setattr(build_db, "fetch_fingerprint", fake_fetch)
    result = build_db.build(iter([_double_faced(3), {**_double_faced(4)}]), path, progress=lambda s: None)
    assert result["added"] == 1 and result["backs"] == 2
    assert sorted(u.rsplit("/", 1)[1] for u in fetched) == ["3.jpg", "53.jpg", "54.jpg"]
    matcher = Matcher(connect(path))
    assert matcher.card_count == 2 and matcher.back_count == 2
    hit = matcher.rank(fingerprint(fake_card(53)))        # the back of card 3, face up
    assert hit.id == "id3" and hit.distance == 0
    front, back = matcher.face_distances("id3", fingerprint(fake_card(53)))
    assert back == 0 and front > 0
    assert matcher.distance_to("id3", fingerprint(fake_card(53))) == 0
    # Built again: nothing more to fetch.
    fetched.clear()
    build_db.build(iter([_double_faced(3), _double_faced(4)]), path, progress=lambda s: None)
    assert fetched == []


def test_search_waits_out_too_many_requests(monkeypatch):
    calls = []

    class Resp:
        def __init__(self, code, body=None):
            self.status_code, self._body = code, body

        def json(self):
            return self._body

        def raise_for_status(self):
            assert self.status_code < 400

    answers = [Resp(429), Resp(200, {"data": [{"id": "a"}], "next_page": None})]
    monkeypatch.setattr(build_db.requests, "get", lambda url, **kw: calls.append(url) or answers.pop(0))
    monkeypatch.setattr(build_db.time, "sleep", lambda s: None)
    monkeypatch.setattr(build_db, "SEARCH_THROTTLE", build_db.Throttle(1000))
    assert [c["id"] for c in build_db.cards_from_sets(["tst"])] == ["a"]
    assert len(calls) == 2


def test_maintenance_downloads_every_card_and_reloads(client, monkeypatch):  # noqa: F811
    """The check-up says the database is too small, and its button builds it in the background."""
    checks = {c["id"]: c for c in client.get("/api/system").get_json()["checks"]}
    assert checks["cards"]["state"] == "warn" and checks["cards"]["action"] == "cards_build"
    release = threading.Event()

    def fake_bulk(say):
        say("Downloading the list of every card")
        release.wait(5)
        return iter([])

    monkeypatch.setattr(build_db, "cards_from_bulk", fake_bulk)
    monkeypatch.setattr(build_db, "build", lambda source, **kw: {"added": 5, "upgraded": 0, "refreshed": 4,
                                                                  "skipped": 0, "total": 9})
    r = client.post("/api/system/cards", json={})
    assert r.status_code == 200 and "Downloading every card" in r.get_json()["message"]
    assert client.get("/api/system/cards").get_json()["running"]
    assert "already" in client.post("/api/system/cards", json={}).get_json()["message"]
    release.set()
    for _ in range(100):
        state = client.get("/api/system/cards").get_json()
        if not state["running"]:
            break
        time.sleep(0.05)
    assert state["message"].startswith("Done. 9 cards") and not state["error"]


# --- Scryfall's pictures: the WebP "thumb" took over from the "small" JPEG (gone after 1 January 2027)


def _pictures(i, *sizes):
    ext = {"thumb": "webp", "grid": "webp"}
    return {size: f"https://cards.scryfall.io/{size}/{i}.{ext.get(size, 'jpg')}" for size in sizes}


def test_the_build_asks_for_the_new_small_picture_and_falls_back(tmp_path, monkeypatch):
    fetched = []
    monkeypatch.setattr(build_db, "fetch_fingerprint", lambda url: fetched.append(url) or fingerprint(fake_card(1)))
    both = {**_scryfall_card(1), "image_uris": _pictures(1, "small", "normal", "thumb", "grid", "jpeg")}
    old_only = {**_scryfall_card(2), "image_uris": _pictures(2, "small", "normal")}       # before the change
    new_only = {**_scryfall_card(3), "image_uris": _pictures(3, "thumb", "grid", "jpeg")}   # after it
    big_only = {**_scryfall_card(4), "image_uris": _pictures(4, "jpeg")}
    faces = {**_double_faced(5), "card_faces": [{"image_uris": _pictures(5, "thumb", "jpeg")},
                                                {"image_uris": _pictures(55, "thumb", "jpeg")}]}
    result = build_db.build(iter([both, old_only, new_only, big_only, faces]), tmp_path / "cards.db",
                            progress=lambda s: None)
    assert result["added"] == 5 and result["backs"] == 1 and result["no_picture"] == 0
    assert sorted(u.split("cards.scryfall.io/")[1] for u in fetched) == [
        "jpeg/4.jpg", "small/2.jpg", "thumb/1.webp", "thumb/3.webp", "thumb/5.webp", "thumb/55.webp"]


def test_a_pillow_without_webp_keeps_to_the_jpegs(monkeypatch):
    monkeypatch.setattr(build_db, "PICTURE_SIZES", ("small", "jpeg", "normal"))
    assert build_db.picture_url(_pictures(1, "thumb", "grid", "jpeg")).endswith("jpeg/1.jpg")
    assert build_db.picture_url({}) is None and build_db.picture_url(None) is None


def test_a_webp_picture_gives_the_same_fingerprint_as_the_jpeg(monkeypatch):
    card = Image.fromarray(cv2.cvtColor(fake_card(7), cv2.COLOR_BGR2RGB)).resize((146, 204))
    as_bytes = {}
    for kind in ("JPEG", "WEBP"):
        buf = io.BytesIO()
        card.save(buf, kind, quality=85)
        as_bytes[kind] = buf.getvalue()
    assert as_bytes["WEBP"][:4] == b"RIFF"
    monkeypatch.setattr(build_db, "fetch_image", lambda url: as_bytes["WEBP" if url.endswith(".webp") else "JPEG"])
    webp, jpeg = build_db.fetch_fingerprint("x/7.webp"), build_db.fetch_fingerprint("x/7.jpg")
    assert len(webp) == FINGERPRINT_BYTES
    apart = int(np.unpackbits(np.frombuffer(webp, np.uint8) ^ np.frombuffer(jpeg, np.uint8)).sum())
    assert apart <= 24          # two different cards are about 115 bits apart


def test_cards_with_no_picture_this_build_knows_are_counted_not_silently_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(build_db, "fetch_fingerprint", lambda url: fingerprint(fake_card(1)))
    unknown = [{**_scryfall_card(i), "image_uris": {"some_new_name": "https://cards.scryfall.io/x.avif"}}
               for i in range(1200)]
    said = []
    result = build_db.build(iter([_scryfall_card(5000)] + unknown), tmp_path / "cards.db", progress=said.append)
    assert result["added"] == 1 and result["no_picture"] == 1200 and result["total"] == 1
    assert build_db.pictures_changed(result)
    # A few cards Scryfall has no scan of yet are nothing to worry about.
    assert not build_db.pictures_changed({"added": 0, "upgraded": 0, "no_picture": 40})
    assert not build_db.pictures_changed({"added": 5000, "upgraded": 0, "no_picture": 1200})
    assert not build_db.pictures_changed({"added": 5, "upgraded": 0})      # (a result from before the count)
    # A card that is in already and has lost its picture is not "new without a picture".
    again = build_db.build(iter([{**_scryfall_card(5000), "image_uris": {}}]), tmp_path / "cards.db",
                           progress=lambda s: None)
    assert again["no_picture"] == 0 and again["refreshed"] == 1


def test_a_picture_that_is_gone_is_asked_for_once(monkeypatch):
    calls, naps = [], []

    class Resp:
        status_code, content = 404, b"gone"

        def raise_for_status(self):
            raise build_db.requests.HTTPError("404")

    monkeypatch.setattr(build_db.SESSION, "get", lambda url, **kw: calls.append(url) or Resp())
    monkeypatch.setattr(build_db.time, "sleep", naps.append)
    assert build_db.fetch_image("https://cards.scryfall.io/small/gone.jpg") is None
    assert len(calls) == 1 and naps == []
    # A busy server is still waited out.
    answers = [type("R", (), {"status_code": 503})(), type("R", (), {"status_code": 200, "content": b"ok",
                                                                  "raise_for_status": lambda self: None})()]
    monkeypatch.setattr(build_db.SESSION, "get", lambda url, **kw: answers.pop(0))
    assert build_db.fetch_image("https://cards.scryfall.io/thumb/a.webp") == b"ok" and naps == [2]


def test_maintenance_says_to_update_when_the_card_list_comes_without_pictures(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(build_db, "cards_from_bulk", lambda say: iter([]))
    monkeypatch.setattr(build_db, "build", lambda source, **kw: {"added": 0, "upgraded": 0, "refreshed": 9, "skipped": 0,
                                                                  "total": 9, "backs": 0, "no_picture": 108_000})
    client.post("/api/system/cards", json={})
    for _ in range(100):
        state = client.get("/api/system/cards").get_json()
        if not state["running"]:
            break
        time.sleep(0.05)
    assert "no picture this version of SortR can use for 108,000 cards" in state["error"]
    assert "Update SortR first" in state["error"] and not state["message"]
    checks = {c["id"]: c for c in client.get("/api/system").get_json()["checks"]}
    assert checks["cards"]["state"] == "warn" and "Update SortR first" in checks["cards"]["summary"]


def test_maintenance_mentions_new_cards_that_have_no_picture_yet(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(build_db, "cards_from_bulk", lambda say: iter([]))
    monkeypatch.setattr(build_db, "build", lambda source, **kw: {"added": 300, "upgraded": 0, "refreshed": 9, "skipped": 0,
                                                                  "total": 309, "backs": 0, "no_picture": 12})
    client.post("/api/system/cards", json={})
    for _ in range(100):
        state = client.get("/api/system/cards").get_json()
        if not state["running"]:
            break
        time.sleep(0.05)
    assert state["message"] == ("Done. 309 cards in the database, 300 new. 12 new cards have no picture on "
                                "Scryfall yet: press it again in a few days.") and not state["error"]
