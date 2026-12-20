"""The browser app's API, using fake cards and Flask's test client (no camera needed)."""

import csv
import json
import time

import cv2
import numpy as np
import pytest

from app import Scanner, create_app
from mtgscanner import config
from test_scanner import db, fake_card, photograph  # noqa: F401  (db is a fixture)


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    scanner = Scanner(db, None, source=None)
    return create_app(scanner).test_client()


def jpeg(img):
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_photos_are_recognized(client):
    import io
    files = [(io.BytesIO(jpeg(photograph(fake_card(2)))), "card.jpg"),
             (io.BytesIO(jpeg(np.full((480, 640, 3), 170, np.uint8))), "empty.jpg")]
    res = client.post("/api/photos", data={"photos": files}, content_type="multipart/form-data").get_json()
    assert res[0]["card"]["id"] == "id2"
    assert res[0]["card"]["bin"] == 3
    assert res[1]["error"] == "No card found in the photo"


def test_add_and_undo(client):
    state = client.post("/api/add", json={"id": "id1", "foil": False}).get_json()
    assert state["totals"]["count"] == 1
    assert state["session"][0]["name"] == "Card 1"
    rows = list(csv.DictReader(config.COLLECTION_CSV.open()))
    assert [r["Name"] for r in rows] == ["Card 1"]

    state = client.post("/api/undo", json={}).get_json()
    assert state["totals"]["count"] == 0
    assert list(csv.DictReader(config.COLLECTION_CSV.open())) == []


def test_settings_toggle(client):
    state = client.post("/api/settings", json={"foil": True, "auto": True}).get_json()
    assert state["foil"] and state["auto"]



def test_outline_color(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    scanner = Scanner(db, None, source=None)
    client = create_app(scanner).test_client()
    client.post("/api/settings", json={"outline": "#3b8eea"})
    assert scanner.outline == (0xea, 0x8e, 0x3b)   # stored as BGR for OpenCV
    client.post("/api/settings", json={"outline": "#zzzzzz"})
    assert scanner.outline == (0xea, 0x8e, 0x3b)


class FakeCamera:
    def __init__(self, index, name=None):
        if index == 9:
            raise RuntimeError("Could not open Camera 9.")
        self.index, self.name, self.released = index, name or f"Camera {index}", False

    def release(self):
        self.released = True


def test_switch_camera(db, tmp_path, monkeypatch):  # noqa: F811
    import app
    monkeypatch.setattr(app, "CameraSource", FakeCamera)
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(app, "list_cameras", lambda: [{"index": 0, "name": "Integrated Webcam"}, {"index": 1, "name": "Brio 101"}])
    scanner = Scanner(db, None, source=FakeCamera(0, "Integrated Webcam"))
    client = create_app(scanner).test_client()

    assert [c["name"] for c in client.get("/api/cameras").get_json()] == ["Integrated Webcam", "Brio 101"]
    state = client.post("/api/camera", json={"index": 1, "name": "Brio 101"}).get_json()
    assert state["camera"] == {"index": 1, "name": "Brio 101"}
    assert "Brio 101" in (tmp_path / "settings.json").read_text()

    # Picking another before the scanner thread swapped closes the one never used.
    brio = scanner._next_source
    client.post("/api/camera", json={"index": 0, "name": "Integrated Webcam"})
    assert brio.released

    res = client.post("/api/camera", json={"index": 9})
    assert res.status_code == 409 and "Could not open" in res.get_json()["error"]


class FocusCamera(FakeCamera):
    focus = None

    def set_focus(self, cm):
        self.focus = cm
        return True

    def info(self):
        return {"index": self.index, "name": self.name, "focus": {"cm": self.focus, "choices": [12]}}


def test_set_pi_camera_focus(db, tmp_path, monkeypatch):  # noqa: F811
    import app
    from mtgscanner import camera as cameras_mod
    monkeypatch.setattr(app, "CameraSource", FakeCamera)
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(cameras_mod, "focus_cm", None)
    cam = FocusCamera(-1, "Pi camera")
    client = create_app(Scanner(db, None, source=cam)).test_client()

    state = client.post("/api/camera/focus", json={"cm": 12}).get_json()
    assert cam.focus == 12 and state["camera"]["focus"]["cm"] == 12
    assert app.saved_focus() == 12 and cameras_mod.focus_cm == 12   # kept for next time
    client.post("/api/camera/focus", json={"cm": None})
    assert cam.focus is None and app.saved_focus() is None
    assert client.post("/api/camera/focus", json={"cm": "close"}).status_code == 400
    assert client.post("/api/camera/focus", json={"cm": 1}).status_code == 400

    # A webcam can't: say so instead of pretending.
    client = create_app(Scanner(db, None, source=FakeCamera(0))).test_client()
    assert client.post("/api/camera/focus", json={"cm": 12}).status_code == 409


def test_rotate_and_crop_the_picture(db, tmp_path, monkeypatch):  # noqa: F811
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    scanner = Scanner(db, None, source=FakeCamera(0))
    client = create_app(scanner).test_client()
    client.post("/api/settings", json={"slots": [[0.5, 0.5, 1, 1]]})

    state = client.post("/api/settings", json={"crop": [0.5, 0.5, 1, 1]}).get_json()
    assert state["view"] == {"rotate": 0, "crop": [0.5, 0.5, 1, 1], "straight": False, "warp": None, "keep": None, "auto_straight": True, "min_card": None, "bed_box": None, "empty_bed": False, "bare_pinned": False, "bare_pin_stale": False, "straight_samples": 0, "straight_refused": None}
    assert state["slots"] == [[0, 0, 1, 1]]                      # same spot, now the whole picture
    state = client.post("/api/settings", json={"crop": [0, 0, 0.5, 0.5]}).get_json()
    assert state["view"]["crop"] == [0.5, 0.5, 0.75, 0.75]       # a crop of the crop
    state = client.post("/api/settings", json={"rotate": 90}).get_json()
    assert state["view"] == {"rotate": 90, "crop": [0.25, 0.5, 0.5, 0.75], "straight": False, "warp": None, "keep": None, "auto_straight": True, "min_card": None, "bed_box": None, "empty_bed": False, "bare_pinned": False, "bare_pin_stale": False, "straight_samples": 0, "straight_refused": None}
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["rotate"] == 90 and saved["crop"] == [0.25, 0.5, 0.5, 0.75]

    fresh = Scanner(db, None, source=FakeCamera(0))              # kept for next time
    fresh.restore(saved)
    assert fresh.rotate == 90 and fresh.crop == [0.25, 0.5, 0.5, 0.75]

    state = client.post("/api/settings", json={"crop": None}).get_json()
    assert state["view"]["crop"] is None
    assert client.post("/api/settings", json={"rotate": 45}).status_code == 400
    assert client.post("/api/settings", json={"crop": [0, 0, 0.01, 0.01]}).status_code == 400

    # The scanner sees the turned, cropped picture.
    client.post("/api/settings", json={"rotate": 0, "crop": [0, 0, 0.5, 1]})
    scanner.source = type("Cam", (), {"read": lambda self: np.zeros((100, 200, 3), np.uint8)})()
    seen = []
    monkeypatch.setattr(scanner, "process", lambda f: seen.append(f.shape))
    scanner.turn()
    assert seen == [(100, 100, 3)]


def show(scanner, frame, times):
    """Put a picture in front of the scanner for a few frames, like the camera loop does."""
    for _ in range(times):
        scanner.process(frame)


EMPTY = np.full((720, 960, 3), 170, np.uint8)


def table_app(db, tmp_path, monkeypatch, **settings):  # noqa: F811
    import app
    monkeypatch.setattr(config, "GONE_SECONDS", 0)      # tests show frames instantly
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    scanner = Scanner(db, None, source=None)
    client = create_app(scanner).test_client()
    client.post("/api/settings", json=settings)
    return scanner, client


def test_scans_every_card_on_the_table(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch)
    table = np.hstack([photograph(fake_card(0)), photograph(fake_card(2)), photograph(fake_card(99))])
    show(scanner, table, config.STABLE_FRAMES + 2)

    cards = client.get("/api/state").get_json()["cards"]
    assert [c["number"] for c in cards] == [1, 2, 3]
    assert sorted((c["card"] or {}).get("id", c["status"]) for c in cards) == ["id0", "id2", "unknown"]

    state = client.post("/api/save_all", json={}).get_json()
    assert sorted(e["id"] for e in state["session"]) == ["id0", "id2"]
    assert client.post("/api/save_all", json={}).get_json()["totals"]["count"] == 2   # already saved

    show(scanner, EMPTY, 10)                        # cards taken away
    assert client.get("/api/state").get_json()["cards"] == []


def test_collects_one_scan_per_card(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch, collect=True)

    show(scanner, photograph(fake_card(1)), config.STABLE_FRAMES + 3)
    track = client.get("/api/state").get_json()["cards"][0]["track"]
    client.post("/api/add", json={"id": "id1", "foil": False, "track": track})
    show(scanner, EMPTY, 10)                        # card taken away: its row is written

    show(scanner, photograph(fake_card(2)), config.STABLE_FRAMES)
    track = client.get("/api/state").get_json()["cards"][0]["track"]
    assert client.post("/api/wrong", json={"track": track}).get_json()["cards"][0]["verdict"] == "wrong"
    show(scanner, EMPTY, 10)

    show(scanner, photograph(fake_card(99)), config.STABLE_FRAMES)  # not in the database
    show(scanner, EMPTY, 10)

    rows = list(csv.DictReader((tmp_path / "captures" / "log.csv").open()))
    assert [(r["card_id"], r["result"], r["verdict"]) for r in rows] == [
        ("id1", "recognized", "saved"), ("id2", "recognized", "wrong"), ("", "unknown", "")]
    assert all((tmp_path / "captures" / r["crop"]).exists() and (tmp_path / "captures" / r["frame"]).exists() for r in rows)
    assert scanner.captures.counts == {"total": 3, "unknown": 1, "saved": 1, "wrong": 1, "corrected": 0, "labeled": 1}


def test_training_teaches_an_unknown_card(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch, collect=True, learn=False)
    mystery = photograph(fake_card(99))

    show(scanner, mystery, config.STABLE_FRAMES)
    (card,) = client.get("/api/state").get_json()["cards"]
    assert card["status"] == "unknown"
    assert [c["id"] for c in client.get("/api/search?q=Card 3").get_json()] == ["id3"]
    state = client.post("/api/correct", json={"id": "id3", "track": card["track"]}).get_json()
    assert state["cards"][0]["card"]["id"] == "id3" and state["session"][0]["id"] == "id3"
    show(scanner, mystery, 3)                       # stays on the card you picked
    assert scanner.tracks[0].card.id == "id3" and len(scanner.session) == 1
    show(scanner, EMPTY, 10)

    info = client.get("/api/training?show=all").get_json()
    assert info["ready"] == 1 and info["scans"][0]["true_name"] == "Card 3"
    assert client.post("/api/train", json={}).get_json() == {"added": 1, "removed": 0, "learned": 1}

    show(scanner, mystery, config.STABLE_FRAMES)    # now it knows this one
    assert scanner.tracks[0].status == "locked" and scanner.tracks[0].card.id == "id3"

    # Skipping the scan as a bad picture takes it back out on the next training.
    client.post("/api/label", json={"crop": info["scans"][0]["crop"], "verdict": "ignore"})
    assert client.post("/api/train", json={}).get_json()["removed"] == 1
    assert client.post("/api/forget", json={}).get_json() == {"removed": 0}


def test_keeps_learning_without_pressing_train(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch, collect=True, learn=True)
    mystery = photograph(fake_card(99))

    show(scanner, mystery, config.STABLE_FRAMES)
    track = client.get("/api/state").get_json()["cards"][0]["track"]
    client.post("/api/correct", json={"id": "id3", "track": track})
    show(scanner, EMPTY, 10)                        # taken away: learned right then
    assert scanner.matcher.learned_count == 1

    show(scanner, mystery, config.STABLE_FRAMES)
    assert scanner.tracks[0].card.id == "id3"


def test_correcting_a_saved_card_replaces_it(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    show(scanner, photograph(fake_card(2)), config.STABLE_FRAMES)    # auto-saved as Card 2
    track = client.get("/api/state").get_json()["cards"][0]["track"]
    state = client.post("/api/correct", json={"id": "id3", "track": track}).get_json()
    assert [e["id"] for e in state["session"]] == ["id3"]
    assert [r["Scryfall ID"] for r in csv.DictReader(config.COLLECTION_CSV.open())] == ["id3"]


def test_state_has_card_corners_for_the_page(db, tmp_path, monkeypatch):  # noqa: F811
    """The page draws each card's outline from its corners, given as fractions of the frame."""
    scanner, client = table_app(db, tmp_path, monkeypatch)
    show(scanner, photograph(fake_card(2)), config.STABLE_FRAMES + 2)
    state = client.get("/api/state").get_json()
    assert state["frame"] == {"w": 960, "h": 720}
    (card,) = state["cards"]
    assert len(card["corners"]) == 4
    assert all(0 <= x <= 1 and 0 <= y <= 1 for x, y in card["corners"])
    # photograph() puts the card at about x 190-560, y 90-590 of a 960x720 picture.
    xs, ys = zip(*card["corners"])
    assert 0.15 < min(xs) < 0.3 and 0.5 < max(xs) < 0.65
    assert 0.08 < min(ys) < 0.2 and 0.75 < max(ys) < 0.9


# --- Slots mode: boxes you draw on the picture, one per card position ---

def card_at(table, seed, x, y, w=200, h=280):
    """Lay a fake card flat on the table, top-left corner at (x, y)."""
    table[y:y + h, x:x + w] = cv2.resize(fake_card(seed), (w, h))


def test_slots_mode_looks_only_in_the_slots(db, tmp_path, monkeypatch):  # noqa: F811
    import json
    scanner, client = table_app(db, tmp_path, monkeypatch)
    table = EMPTY.copy()
    card_at(table, 2, 100, 100)        # in slot 1
    card_at(table, 0, 650, 100)        # outside every slot: ignored
    slots = [[0.08, 0.1, 0.34, 0.56], [0.4, 0.1, 0.62, 0.56]]     # slot 2 is empty
    state = client.post("/api/settings", json={"mode": "slots", "slots": slots}).get_json()
    assert state["mode"] == "slots" and state["slots"] == slots
    show(scanner, table, config.STABLE_FRAMES + 2)
    (c,) = client.get("/api/state").get_json()["cards"]
    assert c["number"] == 1 and c["card"]["id"] == "id2"     # numbered by slot, not by order found
    assert 0.08 < c["corners"][0][0] < 0.15                   # the card's own edges, inside the slot
    assert json.loads((tmp_path / "settings.json").read_text())["slots"] == slots   # kept for next time

    show(scanner, EMPTY, 10)
    assert client.get("/api/state").get_json()["cards"] == []
    assert client.post("/api/settings", json={"mode": "auto"}).get_json()["mode"] == "auto"
    show(scanner, table, config.STABLE_FRAMES + 2)
    assert len(client.get("/api/state").get_json()["cards"]) == 2     # Auto mode sees both again


def test_the_slot_is_the_outline_when_the_card_has_no_findable_edges(db, tmp_path, monkeypatch):  # noqa: F811
    from mtgscanner import recognize
    slot = [100 / 960, 100 / 720, 300 / 960, 380 / 720]
    scanner, client = table_app(db, tmp_path, monkeypatch, mode="slots", slots=[slot])
    table = EMPTY.copy()
    card_at(table, 2, 100, 100)
    monkeypatch.setattr(recognize, "find_cards", lambda frame, *a, **kw: [])   # as with a card in a box or a shiny sleeve
    show(scanner, table, config.STABLE_FRAMES + 2)
    (c,) = client.get("/api/state").get_json()["cards"]
    assert c["card"]["id"] == "id2"
    assert c["corners"][0] == pytest.approx(slot[:2], abs=0.03) and c["corners"][2] == pytest.approx(slot[2:], abs=0.03)

    show(scanner, EMPTY, 10)             # card taken away: an empty slot isn't a card
    assert client.get("/api/state").get_json()["cards"] == []


def test_slots_are_remembered_and_checked(db, tmp_path, monkeypatch):  # noqa: F811
    import json
    scanner, client = table_app(db, tmp_path, monkeypatch, mode="slots", slots=[[0.5, 0.9, 0.1, 0.1], [0.2, 0.2, 0.21, 0.21]])
    assert scanner.slots == [[0.1, 0.1, 0.5, 0.9]]      # corners put in order, the tiny one dropped
    again = Scanner(db, None, source=None)
    again.restore(json.loads((tmp_path / "settings.json").read_text()))
    assert again.mode == "slots" and again.slots == [[0.1, 0.1, 0.5, 0.9]]
    assert client.post("/api/settings", json={"slots": "nonsense"}).status_code == 400
    assert client.post("/api/settings", json={"slots": [[0, 0, "x", 1]]}).status_code == 400


def test_slot_occupied_tells_a_card_from_plain_table():
    from mtgscanner.recognize import slot_occupied
    assert slot_occupied(cv2.resize(fake_card(1), (200, 280)))
    assert not slot_occupied(EMPTY[100:380, 100:300])
    assert not slot_occupied(EMPTY[0:0, 0:0])


def test_starts_without_a_camera_and_picks_one_up(db, monkeypatch):  # noqa: F811
    import types

    import app

    waiting = app.WaitingForCamera(None, seconds=0)
    scanner = Scanner(db, None, source=waiting)
    waiting.on_found = scanner.use_source
    state = create_app(scanner).test_client().get("/api/state").get_json()
    assert state["status"] == "waiting"

    monkeypatch.setattr(app, "startup_camera", lambda index: (_ for _ in ()).throw(RuntimeError("none")))
    assert waiting.read() is None and scanner._next_source is None

    found = types.SimpleNamespace(name="Pi camera")
    monkeypatch.setattr(app, "startup_camera", lambda index: found)
    assert waiting.read() is None
    assert scanner._next_source is found


def test_each_phone_scans_on_its_own(db, tmp_path, monkeypatch):  # noqa: F811
    """A phone picks "This device's camera" and gets a scanner of its own: its pictures,
    its table and its session, while the machine's camera carries on untouched. Two
    phones at once don't see each other's cards, and each card remembers who scanned it."""
    from mtgscanner.camera import BrowserSource

    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(Scanner, "run", lambda self: None)   # no scanner threads: pictures are fed by hand below
    machine = Scanner(db, None, source=FakeCamera(0, "Integrated Webcam"))
    app = create_app(machine)
    client = app.test_client()
    scanners = app.config["scanners"]

    assert client.post("/api/camera", json={"index": "browser"}).status_code == 400

    nic = {"X-Scanner": "phone-1"}
    state = client.post("/api/camera", json={"index": "browser", "name": "Phone camera", "token": "phone-1", "who": "Nic"},
                        headers=nic).get_json()
    assert state["camera"]["name"] == "Phone camera" and state["camera"]["browser"] and state["owner"] == "Nic"
    phone = scanners["phone-1"]
    assert isinstance(phone.source, BrowserSource) and phone is not machine
    assert isinstance(machine.source, FakeCamera) and machine._next_source is None   # untouched

    # A picture from a page that isn't scanning is turned away; a bad picture too.
    photo = jpeg(photograph(fake_card(2)))
    assert client.post("/api/frame", data=photo, headers={"X-Scanner": "someone-else"}).status_code == 409
    assert client.post("/api/frame", data=b"not a picture", headers=nic).status_code == 400

    for _ in range(4):
        assert client.post("/api/frame", data=photo, headers=nic).status_code == 204
        phone.process(phone.source.read(timeout=0.1))
    state = client.get("/api/state", headers=nic).get_json()
    assert state["camera"]["index"] == "browser" and state["camera"]["size"] == [960, 720]
    assert state["cards"] and state["cards"][0]["card"]["id"] == "id2"
    assert client.get("/api/state").get_json()["cards"] == []   # the machine's table is empty

    # Saving from the phone: its session, and the card's Source is the name typed on it.
    state = client.post("/api/save_all", json={"foil": False}, headers=nic).get_json()
    assert state["totals"]["count"] == 1 and state["session"][0]["name"] == "Card 2"
    assert client.get("/api/state").get_json()["totals"]["count"] == 0
    rows = list(csv.DictReader(config.COLLECTION_CSV.open()))
    assert [(r["Name"], r["Source"]) for r in rows] == [("Card 2", "Nic")]
    assert client.get("/api/state").get_json()["scanners"] == [{"name": "Phone camera", "owner": "Nic", "cards": 1}]

    # A second phone gets its own scanner; picking the camera again on the first changes nothing.
    sam = {"X-Scanner": "phone-2"}
    client.post("/api/camera", json={"index": "browser", "name": "Phone camera", "token": "phone-2", "who": "Sam"}, headers=sam)
    assert set(scanners) == {"phone-1", "phone-2"} and scanners["phone-2"].owner == "Sam"
    client.post("/api/camera", json={"index": "browser", "token": "phone-1"}, headers=nic)
    assert scanners["phone-1"] is phone and phone.owner == "Nic"
    assert client.get("/api/state", headers=sam).get_json()["totals"]["count"] == 0
    assert client.post("/api/undo", json={}, headers=nic).get_json()["totals"]["count"] == 0
    assert list(csv.DictReader(config.COLLECTION_CSV.open())) == []

    # Closing the page drops its scanner; the machine never noticed any of it.
    client.post("/api/camera/release", json={"token": "nobody"})
    assert set(scanners) == {"phone-1", "phone-2"}
    client.post("/api/camera/release", json={"token": "phone-1"})
    assert set(scanners) == {"phone-2"} and phone.stopped
    back = client.get("/api/state", headers=nic).get_json()   # the page sees the machine's scanner again
    assert back["owner"] == "" and back["status"] == "starting" and back["scanners"] == [{"name": "Phone camera", "owner": "Sam", "cards": 0}]
    assert isinstance(machine.source, FakeCamera)


def test_quiet_phone_pauses_then_goes_away(db):  # noqa: F811
    """The phone's page went to the background: its table clears and the page says paused;
    after long enough with no pictures its scanner stops and is dropped."""
    import time

    from mtgscanner.camera import BrowserSource

    source = BrowserSource("phone-3")
    source.gone_after = 0.0
    source.read = lambda timeout=0: None   # no pictures, without waiting out the 2 s timeout
    sc = Scanner(db, None, source=source)
    sc.started = True
    dropped = []
    sc.on_stop = dropped.append
    time.sleep(0.01)
    assert sc.state()["status"] == "paused"
    sc.turn()                      # one go of the scanner thread's loop
    assert not sc.started and not sc.stopped
    sc.expire = 0.0
    sc.turn()
    assert sc.stopped
    sc.run()                       # the thread's loop ends at once, and the app is told
    assert dropped == [sc]


def test_scan_page_offers_start_sorting_only_where_there_is_a_sorter(client, monkeypatch):
    """The Scan page's Start sorting button shows when the app runs the machine (the Pi,
    or a server pointed at the Pi); /api/state says so."""
    assert client.get("/api/state").get_json()["sorter"] is False       # tests: no Pi, no MTG_MACHINE_URL
    page = client.get("/scan").get_data(as_text=True)
    assert 'id="sortBtn"' in page and "Start sorting" in page


def test_the_pages_scripts_parse():
    """A syntax error in a page script kills the whole page (the Scan page lost its live
    view and buttons on 2026-11-06 to a helper declared twice), so every script is parsed."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    for script in sorted((Path(__file__).resolve().parent.parent / "webui").glob("*.js")):
        check = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
        assert check.returncode == 0, f"{script.name}: {check.stderr.strip()}"


def test_whole_cards_only_measures_the_card_on_the_bed(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic: the scanner shouldn't look at small sections of the card. "Whole cards
    only" sets the smallest card from the card on the bed, so its art box or text box
    is no longer read as a card of its own."""
    monkeypatch.setattr(config, "BED_STILL_SECONDS", 0.0)   # (a bed at rest: see the moving-bed test)
    import app
    from mtgscanner.tracking import Track
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    scanner = Scanner(db, None, source=FakeCamera(0))
    client = create_app(scanner).test_client()
    # no picture or card yet: say so
    assert client.post("/api/settings", json={"min_card": "bed"}).status_code == 400

    scanner.frame_size = (100, 200)
    card = np.array([[10, 10], [70, 10], [70, 110], [10, 110]], np.float32)    # 60 x 100 = 0.3 of the picture
    art = np.array([[15, 20], [65, 20], [65, 60], [15, 60]], np.float32)       # 50 x 40 = 0.1
    scanner.tracks = [Track(1, 1, card, status="locked"), Track(2, 2, art, status="unknown")]
    state = client.post("/api/settings", json={"min_card": "bed"}).get_json()
    assert state["view"]["min_card"] == round(0.3 * config.MIN_CARD_FROM_BED, 4)
    assert scanner.tracks == []                                # looked at afresh
    assert json.loads((tmp_path / "settings.json").read_text())["min_card"] == state["view"]["min_card"]

    assert state["view"]["bed_box"] == [0.1, 0.05, 0.7, 0.55]   # where the card lay

    # the art box alone isn't a card; the whole card is
    frame = np.zeros((200, 100, 3), np.uint8)
    # (the bed box only stands in once the bare bed is known, and this isn't it)
    from mtgscanner.vision import fingerprint
    scanner.empty_bed = fingerprint(np.random.default_rng(1).integers(0, 255, (200, 100, 3), dtype=np.uint8))
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[art]])
    (outline,), _ = scanner._find(frame)
    assert np.allclose(outline[0], card)                       # the bed box stands in for the lost edge
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[card, art]])
    (outline,), _ = scanner._find(frame)
    assert outline[0] is card
    assert np.allclose(outline[1], card)                       # the bed box is tried too (2026-11-09)
    assert outline[2] is art
    # a piece outside the bed (the next card in the slot) isn't read
    up_top = np.array([[10, 150], [40, 150], [40, 190], [10, 190]], np.float32)
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[up_top]])
    assert scanner._find(frame) == ([], [])

    fresh = Scanner(db, None, source=FakeCamera(0))            # kept for next time
    fresh.restore(json.loads((tmp_path / "settings.json").read_text()))
    assert fresh.min_card == state["view"]["min_card"] and fresh.bed_box == [0.1, 0.05, 0.7, 0.55]

    assert client.post("/api/settings", json={"min_card": 0.3}).get_json()["view"]["min_card"] == 0.3
    assert client.post("/api/settings", json={"min_card": 2}).status_code == 400
    assert client.post("/api/settings", json={"bed_box": [0.2, 0.3, 0.8, 0.9]}).get_json()["view"]["bed_box"] == [0.2, 0.3, 0.8, 0.9]
    assert client.post("/api/settings", json={"bed_box": "x"}).status_code == 400
    off = client.post("/api/settings", json={"min_card": None}).get_json()["view"]
    assert off["min_card"] is None and off["bed_box"] is None


def test_forgetting_the_tracks_mid_recognition_does_not_break_the_scanner(db, monkeypatch):  # noqa: F811
    """Tower's camera thread died with "list.remove(x): x not in list" (2026-11-08): a sort
    run forgot the tracks while a picture was being recognized, then the picture's answers
    tried to remove a track that was no longer there. The picture now leaves the new table
    alone, and an error in one picture no longer ends the thread."""
    import app
    from mtgscanner.tracking import Track
    scanner = Scanner(db, None, source=FakeCamera(0))
    old = Track(1, 1, np.array([[10, 10], [70, 10], [70, 110], [10, 110]], np.float32), status="locked")
    old.missing = 99                                     # gone on this picture
    scanner.tracks = [old]
    monkeypatch.setattr(app, "find_cards", lambda frame, min_area=None, **kw: [])
    monkeypatch.setattr(app, "pair_up", lambda tracks, cards: (scanner.forget_tracks() or ([], [], [old])))
    scanner.process(np.zeros((200, 100, 3), np.uint8))   # no ValueError
    assert scanner.tracks == []


def test_an_empty_bed_does_not_keep_a_card_on_the_table(db, monkeypatch):  # noqa: F811
    """Nic (2026-11-09): "it keeps thinking this card is on the table" with the bed empty.
    The bed's texture gave a piece inside the bed box, the bed box stood in for the card's
    outline, and the card's old track lived on. A bed box that doesn't match a card is the
    bare bed: no card is kept for it, and an old card there goes."""
    monkeypatch.setattr(config, "BED_STILL_SECONDS", 0.0)   # (a bed at rest: see the moving-bed test)
    import app
    from mtgscanner.tracking import Track
    scanner = Scanner(db, None, source=FakeCamera(0))
    scanner.min_card, scanner.bed_box = 0.3, [0.1, 0.05, 0.7, 0.55]
    from mtgscanner.vision import fingerprint
    scanner.empty_bed = fingerprint(np.random.default_rng(1).integers(0, 255, (200, 100, 3), dtype=np.uint8))
    texture = np.array([[15, 20], [65, 20], [65, 60], [15, 60]], np.float32)   # a rib of the bed
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[texture]])
    frame = np.zeros((200, 100, 3), np.uint8)
    scanner.process(frame)
    assert scanner.tracks == []                                  # nothing new on a bare bed
    bed = np.array([[10, 10], [70, 10], [70, 110], [10, 110]], np.float32)
    old = Track(1, 1, bed, status="locked", card=db.get_card("id0"))
    old.checked_at, old.checked_time = bed.mean(axis=0), time.monotonic() - 1.0   # looked at 1 s ago
    old.streak_key, old.streak = "id0", 1
    scanner.tracks = [old]
    scanner.process(frame)
    assert scanner.tracks == []                                  # the card that left is gone


def test_the_bare_bed_is_remembered_and_never_read_as_a_card(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic (2026-11-09): the empty bed was read as Precise Redaction, a good match, and
    saved again and again. The scanner remembers the bare bed inside the bed box ("Bed is
    empty", and every sort run that sees its card leave), and the bed box isn't a card
    while it looks like that."""
    monkeypatch.setattr(config, "BED_STILL_SECONDS", 0.0)   # (a bed at rest: see the moving-bed test)
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    scanner = Scanner(db, None, source=FakeCamera(0))
    client = create_app(scanner).test_client()
    rng = np.random.default_rng(5)
    bare = rng.integers(0, 255, (200, 100, 3), dtype=np.uint8)          # the bed's ribs
    scanner.min_card, scanner.bed_box = 0.3, [0.1, 0.05, 0.7, 0.55]
    rib = np.array([[15, 20], [65, 20], [65, 60], [15, 60]], np.float32)
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[rib]])
    assert scanner._whole_cards(bare) == []                # bare bed not known yet: no stand-in at all
    whole_rib = np.array([[10, 10], [70, 10], [70, 110], [10, 110]], np.float32)
    scanner._seen = bare
    view = client.post("/api/settings", json={"empty_bed": "now"}).get_json()["view"]
    assert view["empty_bed"] is True
    assert scanner._whole_cards(bare) == []                # the bare bed: nothing to read
    noisy = np.clip(bare.astype(np.int16) + rng.integers(-6, 7, bare.shape), 0, 255).astype(np.uint8)
    assert scanner._whole_cards(noisy) == []               # a little camera noise is still the bed
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[whole_rib]])
    assert scanner._whole_cards(bare) == []                # ribs outlined as a whole "card": still the bed
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[rib]])
    card = bare.copy()
    card[10:110, 10:70] = rng.integers(0, 255, (100, 60, 3), dtype=np.uint8)   # a card on it
    assert len(scanner._whole_cards(card)) == 1
    fresh = Scanner(db, None, source=FakeCamera(0))        # kept for next time
    fresh.restore(json.loads((tmp_path / "settings.json").read_text()))
    assert fresh.empty_bed == scanner.empty_bed
    assert client.post("/api/settings", json={"empty_bed": None}).get_json()["view"]["empty_bed"] is False
    assert client.post("/api/settings", json={"empty_bed": "x"}).status_code == 400


def test_the_bed_box_only_stands_in_for_a_card_at_rest(db, monkeypatch):  # noqa: F811
    """Tower (2026-11-09): ~2 s after each real card, while it slid off the bed, half the
    card and the ribs in the bed box read as Precise Redaction and were saved. The bed box
    only stands in for a card once the bed has looked the same for BED_STILL_SECONDS."""
    import app
    from mtgscanner.vision import fingerprint
    monkeypatch.setattr(config, "BED_STILL_SECONDS", 1.0)
    clock = [100.0]
    monkeypatch.setattr(app.time, "monotonic", lambda: clock[0])
    scanner = Scanner(db, None, source=FakeCamera(0))
    rng = np.random.default_rng(7)
    scanner.min_card, scanner.bed_box = 0.3, [0.1, 0.05, 0.7, 0.55]
    scanner.empty_bed = fingerprint(rng.integers(0, 255, (200, 100, 3), dtype=np.uint8))
    piece = np.array([[15, 20], [65, 20], [65, 60], [15, 60]], np.float32)
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [[piece]])
    a = rng.integers(0, 255, (200, 100, 3), dtype=np.uint8)
    b = rng.integers(0, 255, (200, 100, 3), dtype=np.uint8)
    assert scanner._whole_cards(a) == []            # just seen: wait
    clock[0] += 0.5
    assert scanner._whole_cards(b) == []            # moving
    clock[0] += 0.5
    assert scanner._whole_cards(b) == []            # still for 0.5 s only
    clock[0] += 0.6
    (outline,) = scanner._whole_cards(b)             # at rest for over a second
    assert isinstance(outline, app.BedBox)


def test_a_card_is_found_by_what_it_changed_on_the_bare_bed(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-14: "the cards are never recognized" on the sorter. A card's edge can be
    lost (a black border on the black bed, glare), but the card still covers the bed: the
    sort run shows the scanner the bare bed before each card, and the card is found by what
    changed since, also once the light bars have dimmed for a second look."""
    import app
    scanner, client = table_app(db, tmp_path, monkeypatch)
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [])      # no edge found at all
    monkeypatch.setattr(config, "FILL_TRY_SECONDS", 1e9)
    scanner._fill_tried = time.monotonic()
    picture = photograph(fake_card(1))
    scanner.process(picture)
    assert scanner.state()["cards"] == []                           # as it was: nothing there
    assert not scanner.note_bare_bed()                              # no picture seen yet
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    for frame in (picture, (picture * 0.5).astype(np.uint8)):
        scanner.forget_tracks()
        for _ in range(config.STABLE_FRAMES + 1):
            scanner.process(frame)
        (card,) = scanner.state()["cards"]
        assert card["status"] == "locked" and card["card"]["name"] == "Card 1"
    scanner.forget_tracks()
    scanner.process(EMPTY)                                          # the bare bed: no card
    scanner.process((EMPTY * 0.5).astype(np.uint8))
    assert scanner.state()["cards"] == []
    scanner.note_bare_bed(False)                                    # the run is over
    scanner.process(picture)
    assert scanner.state()["cards"] == []


CARD_IN_PHOTO = np.float32([[220, 90], [560, 120], [530, 590], [190, 560]])   # where photograph() puts the card


def test_what_lay_on_the_bare_bed_is_no_card_and_what_changed_is_tried_first(db, tmp_path, monkeypatch):  # noqa: F811
    """On the sorter (2026-12-14): a label or a screw on the module found as a "card" got a
    look at every picture that read nothing (a second or more on the Pi) and could be the
    one the run waited on. What looks as it did on the bare bed is left out; and what
    changed, being the card's whole shape whatever its border, is its first outline."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    bare = EMPTY.copy()
    bare[610:700, 100:300] = 60                                     # a label on the module
    label = np.float32([[100, 610], [300, 610], [300, 700], [100, 700]])
    scanner._seen = bare
    assert scanner.note_bare_bed()
    picture = photograph(fake_card(1))
    picture[610:700, 100:300] = 60
    half = np.float32([[220, 90], [560, 120], [545, 355], [205, 325]])   # only the card's top half got an outline
    (card,) = scanner._with_changed([[label], [half]], picture)     # the label is no card
    assert np.allclose(card[1], half)
    assert cv2.contourArea(card[0]) > 1.7 * cv2.contourArea(half)   # first: what changed, the whole card
    assert np.abs(card[0] - CARD_IN_PHOTO).max() < 25
    (alone,) = scanner._with_changed([[label]], picture)            # no outline at all: it stands for the card
    assert isinstance(alone, app.BedBox) and np.abs(alone[0] - CARD_IN_PHOTO).max() < 25
    assert scanner._with_changed([[label]], bare) == []             # the bare bed: nothing there
    # With the bars dimmed for a second look too little changes to tell what was there
    # before: nothing is left out then.
    dim = (picture * 0.4).astype(np.uint8)
    assert len(scanner._with_changed([[label], [half]], dim)) == 2


def test_where_cards_were_read_is_tried_when_what_changed_has_no_cards_shape(db, tmp_path, monkeypatch):  # noqa: F811
    """The next card showing in the hopper's mouth changes the picture too: together with
    the card it is no card's shape, and the card got no outline from it at all."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    picture = photograph(fake_card(1))
    picture[0:100, 60:900] = 25                                     # the next card's edge, joined to the card
    assert scanner._with_changed([], picture) == []                 # no card's shape, and no spot known yet
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    (spot,) = scanner._with_changed([], picture)
    assert isinstance(spot, app.BedBox) and np.allclose(spot[0], CARD_IN_PHOTO, atol=1)
    own = [CARD_IN_PHOTO + 4]                                       # the card has an outline of its own there
    assert scanner._with_changed([own], picture) == [own]
    assert scanner._with_changed([], EMPTY) == []                   # nothing changed there: not tried


def test_with_the_bars_dimmed_where_cards_lie_is_the_first_outline(db, tmp_path, monkeypatch):  # noqa: F811
    """The second look with the bars dimmed changed the whole picture, the bars and the
    module's sides too: the "card" found in that was the whole picture, and a plain card
    lying in full view wasn't read (Duty-Bound Dead, 2026-12-15)."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    dim = (photograph(fake_card(1)) * 0.4).astype(np.uint8)
    junk = [np.float32([[0, 0], [959, 0], [959, 719], [0, 719]])]
    first, *rest = scanner._with_changed([junk], dim)
    assert isinstance(first, app.BedBox) and np.allclose(first[0], CARD_IN_PHOTO, atol=1)
    assert rest == [junk]


def test_a_bare_bed_with_the_last_card_still_on_it_is_not_kept(db, tmp_path, monkeypatch):  # noqa: F811
    """Gate 1 reads clear while the card can still lie in view: that picture as the "bare"
    bed hid the next card from the difference (Vampire's Bite, 2026-12-15)."""
    from mtgscanner.vision import bare_look
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    bare = scanner.bare_bed.copy()
    scanner._seen = photograph(fake_card(1))                        # the last card still lies there
    for _ in range(config.BARE_KEEP_MAX):
        assert scanner.note_bare_bed()
        assert np.array_equal(scanner.bare_bed, bare)               # the empty bed is kept
    assert scanner.note_bare_bed()                                  # every time: the camera moved,
    assert np.array_equal(scanner.bare_bed, bare_look(scanner._seen))   # so the new picture is the bed
    assert not scanner.note_bare_bed(False) and scanner.bare_bed is None   # the run is over
    scanner._seen = EMPTY
    assert scanner.note_bare_bed() and np.array_equal(scanner.bare_bed, bare)  # next run starts afresh


def test_a_dark_cards_own_outline_is_tried_last_not_left_out(db, tmp_path, monkeypatch):  # noqa: F811
    """In dim light a dark card on the black bed changed the picture little, and its own
    outline was left out as "looks like the bare bed" with the screws (2026-12-15). While
    something lies where cards lie it is tried last; on the bare bed it is still left out."""
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    picture = photograph(fake_card(1))
    same_spot = [np.float32([[700, 600], [760, 600], [760, 680], [700, 680]])]   # looks as on the bare bed
    found = scanner._with_changed([same_spot], picture)
    assert found[-1] is same_spot and len(found) >= 2
    assert scanner._with_changed([same_spot], EMPTY) == []


def test_what_changes_far_from_where_cards_lie_is_not_the_card(db, tmp_path, monkeypatch):  # noqa: F811
    """The light bars and the module's sides change with the light: only what changed
    around where cards lie (card_spot) can be the card."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    picture = photograph(fake_card(1))
    picture[:, 0:90] = 250                                          # a bar lit up at the side
    picture[:, 870:] = 250                                          # and the other side
    (card,) = scanner._with_changed([], picture)
    assert isinstance(card, app.BedBox) and np.abs(card[0] - CARD_IN_PHOTO).max() < 25


class StillCamera:
    """A camera that shows one picture."""

    def __init__(self, picture):
        self.picture = picture

    def read(self):
        return self.picture


def test_a_paused_scanner_keeps_the_picture_and_takes_no_looks(db, tmp_path, monkeypatch):  # noqa: F811
    """A sort run pauses the looks while it feeds a card and pushes one out (pause_looks):
    a look begun then read nothing and held up the card that had landed."""
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    picture = photograph(fake_card(1))
    scanner.source = StillCamera(picture)
    looks = []
    process = scanner.process
    monkeypatch.setattr(scanner, "process", lambda frame: (looks.append(1), process(frame)))
    scanner.sorting = True
    scanner.pause_looks()
    for _ in range(3):
        scanner.turn()
        time.sleep(0.11)
    assert looks == [] and scanner.state()["cards"] == []
    assert scanner._seen is picture and scanner.preview()[1] is not None    # the pages still get it
    scanner.pause_looks(False)
    scanner.turn()
    assert looks == [1]                                             # the very next picture gets its look
    # A pause only counts during a run: one left behind by anything else never stops the scanner
    scanner.sorting = False
    scanner.pause_looks()
    time.sleep(1.1 / config.SCAN_IDLE_FPS)      # a still picture gets its look this often
    scanner.turn()
    assert looks == [1, 1]


def test_a_card_a_sort_run_waits_for_is_looked_at_in_every_picture(db, tmp_path, monkeypatch):  # noqa: F811
    """A card not read yet waited RECHECK_SECONDS (2 s) for its next look: three looks in
    the 6 s a sort run gives it. While a run waits for its name, the next picture counts."""
    from mtgscanner.tracking import Track
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    now = time.monotonic()
    t = Track(1, 1, CARD_IN_PHOTO.copy(), status="unknown")
    t.checked_at, t.checked_time, t.streak_key = t.center, now, "unknown"
    assert not scanner._due(t, now + 0.1)                           # as on the Scan page
    scanner.sorting = True
    with scanner.lock:
        scanner.forget_tracks()                                     # the run: its card has landed
    assert scanner._due(t, now + 0.1)
    scanner.look_paused = True
    assert not scanner._due(t, now + 0.1)                           # not while the run feeds or pushes
    scanner.look_paused = False
    read = Track(2, 2, CARD_IN_PHOTO.copy(), status="locked", card=db.get_card("id1"))
    read.checked_at, read.checked_time, read.streak_key = read.center, now, "id1"
    assert not scanner._due(read, now + 0.1)                        # read: nothing more to ask
    read.printing_pending = True
    assert scanner._due(read, now + 0.1)                            # ...but which printing still is
    scanner._table_at = now - config.SORT_EAGER_SECONDS - 1
    assert not scanner._due(t, now + 0.1)                           # left waiting for a person: as any card


def test_each_look_of_a_sort_run_gets_a_little_longer(db, tmp_path, monkeypatch):  # noqa: F811
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    given = []

    def fake_identify(matcher, frame, outlines, refine=True, printing=None, deadline=None, **kw):
        given.append(None if deadline is None else deadline - time.monotonic())
        return app.Match(np.asarray(outlines[0], np.float32), None, 99, 0, None, [])
    monkeypatch.setattr(app, "identify_outlines", fake_identify)
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [[CARD_IN_PHOTO]])
    monkeypatch.setattr(config, "FILL_TRY_SECONDS", 1e9)
    scanner._fill_tried = time.monotonic()
    picture = photograph(fake_card(1))
    scanner.process(picture)
    assert given == [None]                                          # the Scan page: no hurry
    scanner.sorting = True
    with scanner.lock:
        scanner.forget_tracks()
    for _ in range(3):
        scanner.process(picture)
    step = config.SORT_LOOK_SECONDS
    assert [round(g / step) for g in given[1:]] == [1, 2, 3]
    with scanner.lock:
        scanner.forget_tracks()                                     # the next card starts short again
    scanner.process(picture)
    assert round(given[-1] / step) == 1


def test_a_sort_runs_first_look_skips_the_slow_edge_search(db, tmp_path, monkeypatch):  # noqa: F811
    """Live run 2026-12-15: with the edge search on every look, cards that read in under a
    second took 9-16 s on the Pi. The first look at a card is quick; later ones are careful."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner.min_card = 0.15
    given = []

    def fake_identify(matcher, frame, outlines, refine=True, printing=None, deadline=None, **kw):
        given.append(refine)
        return app.Match(np.asarray(outlines[0], np.float32), None, 99, 0, None, [])
    monkeypatch.setattr(app, "identify_outlines", fake_identify)
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [[CARD_IN_PHOTO]])
    monkeypatch.setattr(config, "FILL_TRY_SECONDS", 1e9)
    scanner._fill_tried = time.monotonic()
    picture = photograph(fake_card(1))
    scanner.sorting = True
    with scanner.lock:
        scanner.forget_tracks()
    for _ in range(3):
        scanner.process(picture)
    assert given == [False, True, True]


def test_a_sort_run_saves_its_cards_itself_and_keeps_its_table(db, tmp_path, monkeypatch):  # noqa: F811
    """Two things the scanner did on its own during a run, behind the run's back: Auto saved
    the card the moment it read, before its printing was settled; and each blink of the
    gate's sensor under a card lying still wiped the table in the middle of a look."""
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    monkeypatch.setattr(config, "ARRIVAL_WAIT", 0.0)
    picture = photograph(fake_card(1))
    count = [0]
    scanner.card_arrivals = lambda: count[0]
    scanner.source = StillCamera(picture)
    scanner.sorting = True
    for _ in range(config.STABLE_FRAMES + 2):
        scanner.turn()
    (card,) = scanner.state()["cards"]
    assert card["status"] == "locked" and not card["saved"] and scanner.session == []
    track = card["track"]
    count[0] += 1                                                   # the gate blinks
    scanner._moved_since_save = True
    for _ in range(3):
        scanner.turn()
    assert [c["track"] for c in scanner.state()["cards"]] == [track]     # still the same card on the table
    scanner.sorting = False                                         # the run is over: Auto as before
    scanner._last_small = None
    with scanner.lock:
        scanner.tracks[0].checked_time = 0.0
    scanner.turn()
    assert scanner.state()["cards"][0]["saved"] and len(scanner.session) == 1


def test_the_sorters_run_finds_its_card_whatever_the_scan_pages_slots(db, tmp_path, monkeypatch):  # noqa: F811
    """Slots are drawn for cards on a table. Left on (or drawn for another machine), the
    sorter looked for its card only inside them: in the copy of the sorter not one card of
    a run was read. Nobody sees the sorter's own Scan page (it sends the browser on to the
    server), so its run looks at the whole picture."""
    scanner, client = table_app(db, tmp_path, monkeypatch, mode="slots", slots=[[0.75, 0.02, 0.98, 0.3]])
    assert scanner.mode == "slots" and scanner.slots
    picture = photograph(fake_card(1))
    for _ in range(config.STABLE_FRAMES + 1):
        scanner.process(picture)
    assert all(c["card"] is None for c in scanner.state()["cards"])     # the slot is beside the card
    scanner.forget_tracks()
    scanner.any_spot = True                                         # the run on the Mault sorter
    for _ in range(config.STABLE_FRAMES + 1):
        scanner.process(picture)
    (card,) = scanner.state()["cards"]
    assert card["status"] == "locked" and card["card"]["name"] == "Card 1"


def test_the_picture_of_an_unread_card_shows_what_the_scanner_made_of_it(db, tmp_path, monkeypatch):  # noqa: F811
    """What the camera saw at the last look, as a JPEG, with what the scanner made of it
    drawn on: the cards on its table (green: read, red: not read), the outlines it tried
    that came to nothing (yellow) and what changed since the bed was bare (blue)."""
    import app
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    assert scanner.unread_picture() is None                         # no picture seen yet
    scanner._seen = EMPTY
    assert scanner.note_bare_bed()
    monkeypatch.setattr(config, "FILL_TRY_SECONDS", 1e9)
    scanner._fill_tried = time.monotonic()

    def drawn(picture, lo, hi):
        """How many points of the kept picture have a colour between lo and hi (BGR) that
        the camera's picture didn't have there: the lines drawn on it."""
        seen = cv2.imdecode(np.frombuffer(scanner.unread_picture(), np.uint8), cv2.IMREAD_COLOR)
        assert seen.shape == picture.shape
        lines = np.abs(seen.astype(np.int16) - picture).max(axis=2) > 50
        return int(np.count_nonzero(cv2.inRange(seen, np.array(lo, np.uint8), np.array(hi, np.uint8))[lines]))

    green, red = ((30, 150, 20), (130, 255, 110)), ((0, 0, 180), (110, 110, 255))
    yellow, blue = ((0, 170, 200), (110, 255, 255)), ((190, 100, 0), (255, 200, 110))
    beside = CARD_IN_PHOTO + np.float32([260, 40])                  # an outline beside the card: reads nothing
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [[beside]])
    picture = photograph(fake_card(1))
    for _ in range(config.STABLE_FRAMES + 3):
        scanner.process(picture)
    assert sorted(c["status"] for c in scanner.state()["cards"]) == ["locked", "unknown"]
    assert drawn(picture, *green) > 500                             # the card, read by what changed
    assert drawn(picture, *red) > 500                               # the outline beside it, not read
    assert drawn(picture, *blue) > 200                              # what changed: the card's shape
    # Something card-shaped that is no card: tried, and no card kept for it
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [])
    blank = EMPTY.copy()
    cv2.fillConvexPoly(blank, CARD_IN_PHOTO.astype(np.int32), (250, 250, 250))
    scanner.forget_tracks()
    scanner.process(blank)
    assert scanner.state()["cards"] == []
    assert drawn(blank, *yellow) > 500 and drawn(blank, *green) < 100      # (a few where yellow meets blue)
    # A page gets it small: the whole picture, not a piece of it
    small = cv2.imdecode(np.frombuffer(scanner.unread_picture(limit=480), np.uint8), cv2.IMREAD_COLOR)
    assert small.shape[:2] == (360, 480)


def test_where_cards_lie_on_the_bed_is_learned_and_tried(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic (2026-12-14): a black-bordered card on the Mault's black bed often got half an
    outline, or one pulled to the side, and never read; given its real edges it read "sure".
    The spot where cards were read for sure is learned and tried as one more outline, also
    when only a piece of the card (or nothing) was found."""
    import app
    from mtgscanner.vision import fingerprint
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "BED_STILL_SECONDS", 0.0)
    scanner = Scanner(db, None, source=None)
    rng = np.random.default_rng(3)
    scanner.min_card, scanner.bed_box = 0.2, [0.05, 0.05, 0.95, 0.95]
    scanner.empty_bed = fingerprint(rng.integers(0, 255, (200, 100, 3), dtype=np.uint8))
    scanner.frame_size = (1000, 1000)
    card = np.array([[200, 100], [700, 100], [700, 800], [200, 800]], np.float32)   # 500 x 700
    scanner._learn_spot(card)
    assert np.allclose(scanner.card_spot, card / 1000, atol=1e-3)
    assert app.load_settings()["card_spot"][0] == [0.2, 0.1]
    scanner._learn_spot(card + 10)                   # the next one lay a little off: it moves a little
    assert np.allclose(scanner.card_spot[0], [0.203, 0.103], atol=1e-3)
    scanner._learn_spot(np.array([[0, 0], [900, 0], [900, 100], [0, 100]], np.float32))   # not card-shaped
    assert np.allclose(scanner.card_spot[0], [0.203, 0.103], atol=1e-3)

    frame = rng.integers(0, 255, (1000, 1000, 3), dtype=np.uint8)
    monkeypatch.setattr(scanner, "bed_is_empty", lambda f: False)
    half = np.array([[200, 100], [700, 100], [700, 400], [200, 400]], np.float32)
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [[half]])
    (outlines,) = scanner._whole_cards(frame)         # only a piece: the spot is tried first
    assert isinstance(outlines, app.BedBox) and np.allclose(outlines[0], scanner.card_spot * 1000)
    whole = np.array([[300, 100], [800, 100], [800, 800], [300, 800]], np.float32)   # pulled to the side
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [[whole]])
    (outlines,) = scanner._whole_cards(frame)
    assert np.allclose(outlines[0], whole) and np.allclose(outlines[1], scanner.card_spot * 1000)
    monkeypatch.setattr(app, "find_cards", lambda f, **kw: [])
    (outlines,) = scanner._whole_cards(frame)         # nothing found, but the bed isn't bare
    assert isinstance(outlines, app.BedBox)
    monkeypatch.setattr(scanner, "bed_is_empty", lambda f: True)
    assert scanner._whole_cards(frame) == []          # the bare bed: no card

    scanner.restore_view({"rotate": 90})              # another view: where cards lie is measured again
    assert scanner.card_spot is None


def test_a_card_the_bare_bed_reads_as_only_counts_when_sure(db):  # noqa: F811
    """Nic (2026-11-09, evening): Precise Redaction still read from the bed. The cards the
    bare bed itself comes closest to are its lookalikes; on the bed one of them only counts
    as a sure match, so the ribs (a "good match" at best) are never saved as it."""
    from mtgscanner.recognize import Match
    from mtgscanner.vision import fingerprint
    scanner = Scanner(db, None, source=FakeCamera(0))
    scanner.frame_size = (100, 200)
    scanner.bed_box = [0.1, 0.05, 0.7, 0.55]
    scanner.empty_bed = fingerprint(fake_card(0))          # this bed reads as "Card 0"
    assert "Card 0" in scanner.bed_lookalikes()
    on_bed = [np.array([[10, 10], [70, 10], [70, 110], [10, 110]], np.float32)]
    off_bed = [np.array([[10, 130], [70, 130], [70, 190], [10, 190]], np.float32)]
    card0 = db.get_card("id0")
    likely = Match(on_bed[0], card0, 70, 8, "likely", [])
    assert scanner._screen(on_bed, likely).card is None    # the bed's lookalike, not sure: no card
    sure = Match(on_bed[0], card0, 30, 40, "sure", [])
    assert scanner._screen(on_bed, sure).card is card0     # a real one reads sure
    assert scanner._screen(off_bed, likely).card is card0  # off the bed: as before
    other = Match(on_bed[0], db.get_card("id2"), 70, 8, "likely", [])
    if "Card 2" not in scanner.bed_lookalikes():
        assert scanner._screen(on_bed, other).card is not None


def test_the_bare_bed_in_dimmer_light_is_still_the_bed(db, monkeypatch, tmp_path):  # noqa: F811
    """Tower (2026-11-09, 12:43): the light bars dipped, the bare bed's fingerprint no longer
    matched the remembered one, and the ribs outlined as a card read as Precise Redaction,
    "sure". The pattern of the bed's middle tells the bare bed apart whatever the light."""
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "EMPTY_BED_DISTANCE", -1)      # the fingerprint never matches
    scanner = Scanner(db, None, source=FakeCamera(0))
    scanner.min_card, scanner.bed_box = 0.3, [0.1, 0.05, 0.7, 0.55]
    bare = np.full((200, 100, 3), 90, np.uint8)
    for y in range(0, 200, 8):
        bare[y:y + 3] = 150                                     # the bed's ribs
    bare[:, 30:34] = 40                                         # and its centring channel
    assert scanner.remember_empty_bed(bare)
    dim = (bare.astype(np.float32) * 0.8).astype(np.uint8)
    assert scanner.bed_is_empty(dim)
    card = bare.copy()
    card[10:110, 10:70] = cv2.resize(fake_card(4), (60, 100))
    assert not scanner.bed_is_empty(card)
    ghost = [np.array([[12, 4], [68, 8], [66, 100], [14, 102]], np.float32)]
    monkeypatch.setattr(app, "find_cards", lambda f, min_area=None, **kw: [ghost])
    assert scanner._whole_cards(dim) == []                     # the ribs' outline isn't a card
    fresh = Scanner(db, None, source=FakeCamera(0))            # kept for next time
    fresh.restore(json.loads((tmp_path / "settings.json").read_text()))
    assert np.array_equal(fresh.empty_look, scanner.empty_look)


def test_turning_or_cropping_keeps_whole_cards_only_right(db, tmp_path, monkeypatch):  # noqa: F811
    """The bed box follows the bed when the picture turns; a new crop turns Whole cards only
    off (its card size and box were measured on the old picture); the bare bed is measured
    again after either. A crop that changes nothing keeps everything."""
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    scanner = Scanner(db, None, source=FakeCamera(0))
    client = create_app(scanner).test_client()
    look = np.zeros((app.LOOK_SIZE[1], app.LOOK_SIZE[0]), np.uint8)

    def measured():
        scanner.min_card, scanner.bed_box = 0.24, [0.1, 0.05, 0.7, 0.55]
        scanner.empty_bed, scanner.empty_look = bytes(64), look

    measured()
    view = client.post("/api/settings", json={"rotate": 90}).get_json()["view"]
    assert view["bed_box"] == [0.45, 0.1, 0.95, 0.7] and view["min_card"] == 0.24
    assert view["empty_bed"] is False
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["bed_box"] == [0.45, 0.1, 0.95, 0.7] and saved["empty_bed"] is None

    measured()
    view = client.post("/api/settings", json={"crop": None}).get_json()["view"]   # nothing to undo
    assert view["min_card"] == 0.24 and view["bed_box"] == [0.1, 0.05, 0.7, 0.55] and view["empty_bed"]
    view = client.post("/api/settings", json={"crop": [0, 0, 0.5, 1]}).get_json()["view"]
    assert view["min_card"] is None and view["bed_box"] is None and view["empty_bed"] is False
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["min_card"] is None and saved["bed_box"] is None and saved["empty_bed"] is None

    measured()   # turning Whole cards off, or a new bed box, forgets the bare bed too
    assert client.post("/api/settings", json={"min_card": None}).get_json()["view"]["empty_bed"] is False
    measured()
    assert client.post("/api/settings", json={"bed_box": [0.2, 0.2, 0.8, 0.8]}).get_json()["view"]["empty_bed"] is False


def test_saving_the_same_card_twice_saves_it_once(db, tmp_path, monkeypatch):  # noqa: F811
    """A double click on a card's save button (or a click just after Auto saved it) saved
    it twice. Saving it again after an Undo still works."""
    scanner, client = table_app(db, tmp_path, monkeypatch)
    show(scanner, photograph(fake_card(1)), config.STABLE_FRAMES + 2)
    track = client.get("/api/state").get_json()["cards"][0]["track"]
    client.post("/api/add", json={"id": "id1", "track": track})
    state = client.post("/api/add", json={"id": "id1", "track": track}).get_json()
    assert state["session_count"] == 1
    assert len(list(csv.DictReader(config.COLLECTION_CSV.open()))) == 1
    client.post("/api/undo", json={})
    assert client.post("/api/add", json={"id": "id1", "track": track}).get_json()["session_count"] == 1
    assert len(list(csv.DictReader(config.COLLECTION_CSV.open()))) == 1
    # without a track (the Photos tab) every press adds one
    client.post("/api/add", json={"id": "id1"})
    assert len(list(csv.DictReader(config.COLLECTION_CSV.open()))) == 2


def test_undo_moves_on_when_the_card_is_gone_already(db, tmp_path, monkeypatch):  # noqa: F811
    """The last card saved was deleted on another page: Undo used to do nothing from then
    on. It now says so and goes on to the card before. It also takes a card out of the
    collection it went into, even when the scanner saves somewhere else now."""
    from mtgscanner.collection import remove_entry
    scanner, client = table_app(db, tmp_path, monkeypatch)
    client.post("/api/add", json={"id": "id1"})
    state = client.post("/api/add", json={"id": "id2"}).get_json()
    assert remove_entry(config.COLLECTION_CSV, "id2", scanner.session[-1]["scanned_at"])   # deleted elsewhere
    state = client.post("/api/undo", json={}).get_json()
    assert state["undo"] == {"undone": False, "name": "Card 2"} and state["session_count"] == 1
    assert "_csv" not in state["session"][0]                     # where it's kept stays on the server
    first = config.COLLECTION_CSV
    monkeypatch.setattr(scanner, "collection", lambda: tmp_path / "someone-else.csv")
    state = client.post("/api/undo", json={}).get_json()
    assert state["undo"] == {"undone": True, "name": "Card 1"} and state["session_count"] == 0
    assert list(csv.DictReader(first.open())) == []
    assert client.post("/api/undo", json={}).get_json()["undo"] is None   # nothing left


def test_cards_saved_in_the_same_second_each_get_a_number(client):
    """The page's valuable-card alert went by the time saved, to the second, and missed a
    card saved in the same second as the one before."""
    client.post("/api/add", json={"id": "id1"})
    state = client.post("/api/add", json={"id": "id2"}).get_json()
    newer, older = (r["seq"] for r in state["session"])
    assert newer == older + 1


def test_photo_results_say_which_upload_they_are_for(client):
    import io
    files = [(io.BytesIO(b"not a picture"), "image.jpg"), (io.BytesIO(jpeg(photograph(fake_card(2)))), "image.jpg")]
    res = client.post("/api/photos", data={"photos": files}, content_type="multipart/form-data").get_json()
    assert [(r["index"], "card" in r) for r in res] == [(0, False), (1, True)]


def test_a_wrong_address_shows_a_page_with_a_way_home(client):
    page = client.get("/colection")
    assert page.status_code == 404 and 'href="/"' in page.get_data(as_text=True)
    assert "doesn't exist" in page.get_data(as_text=True)
    api = client.get("/api/nope")
    assert api.status_code == 404 and api.get_json()["error"]
    assert client.get("/api/add").status_code == 405           # a real address, the wrong way: as before


def test_a_phone_cannot_forget_the_machines_bare_bed(db, tmp_path, monkeypatch):  # noqa: F811
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(Scanner, "run", lambda self: None)
    (tmp_path / "settings.json").write_text(json.dumps({"empty_bed": "ab" * 64}))
    client = create_app(Scanner(db, None, source=FakeCamera(0))).test_client()
    phone = {"X-Scanner": "phone-9"}
    client.post("/api/camera", json={"index": "browser", "token": "phone-9"}, headers=phone)
    assert client.post("/api/settings", json={"empty_bed": None}, headers=phone).status_code == 200
    assert json.loads((tmp_path / "settings.json").read_text())["empty_bed"] == "ab" * 64


def test_a_huge_picture_is_turned_away(db, tmp_path, monkeypatch):  # noqa: F811
    """A phone's picture is a few hundred KB: one over FRAME_MAX_BYTES is refused unread. And
    a small file that claims a huge picture is refused before OpenCV makes room for it."""
    import subprocess
    import sys
    from pathlib import Path

    import app
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(Scanner, "run", lambda self: None)
    client = create_app(Scanner(db, None, source=None)).test_client()
    phone = {"X-Scanner": "phone-8"}
    client.post("/api/camera", json={"index": "browser", "token": "phone-8"}, headers=phone)
    res = client.post("/api/frame", data=b"x" * (app.FRAME_MAX_BYTES + 1), headers=phone)
    assert res.status_code == 413 and res.get_json()["error"]

    huge = tmp_path / "huge.png"     # 8000 x 8000, 64 MP: over the 60 MP limit
    cv2.imwrite(str(huge), np.zeros((8000, 8000), np.uint8))
    root = Path(__file__).resolve().parent.parent
    check = ("import sys, app\n"
             "print(app.decode_picture(open(sys.argv[1], 'rb').read()) is None)\n")
    env = {k: v for k, v in __import__("os").environ.items() if k != "OPENCV_IO_MAX_IMAGE_PIXELS"}
    env["OPENCV_LOG_LEVEL"] = "OFF"
    out = subprocess.run([sys.executable, "-c", check, str(huge)], cwd=root, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.stdout.strip().splitlines()[-1] == "True", out.stderr


def test_a_stream_with_no_picture_ends(client, monkeypatch):
    """Nothing is written while there's no picture, so a stream nobody watches any more
    was never noticed and kept its thread busy for good. It ends after a while now."""
    import app
    monkeypatch.setattr(app, "STREAM_GIVE_UP_SECONDS", 0.2)
    started = time.monotonic()
    res = client.get("/stream.mjpg")
    assert res.get_data() == b"" and time.monotonic() - started < 5


def test_a_still_picture_is_sent_again(db, monkeypatch):  # noqa: F811
    """A picture that doesn't change is sent again now and then, so a page that has gone
    is noticed (the write fails) and its stream ends."""
    import app
    monkeypatch.setattr(app, "STREAM_RESEND_SECONDS", 0.05)
    scanner = Scanner(db, None, source=None)
    scanner.jpeg = b"picture"
    res = create_app(scanner).test_client().get("/stream.mjpg?full=0", buffered=False)
    chunks = iter(res.response)
    assert b"picture" in next(chunks) and b"picture" in next(chunks)
    res.close()


def test_the_preview_is_only_made_when_someone_looks(db, monkeypatch):  # noqa: F811
    scanner = Scanner(db, None, source=None)
    made = []
    real = scanner._encode
    monkeypatch.setattr(scanner, "_encode", lambda frame, full=False: made.append(full) or real(frame, full))
    for _ in range(5):
        scanner._publish(np.full((200, 100, 3), 120, np.uint8))
    assert made == [] and scanner.started
    first = scanner.jpeg
    assert first is not None and scanner.jpeg is first and made == [False]   # once per new picture


def test_a_still_picture_is_not_straightened_again_and_again(db, monkeypatch):  # noqa: F811
    """Straightening warps the whole picture: it happens only for pictures looked at."""
    import app
    scanner = Scanner(db, None, source=None)
    scanner.straight = {"fake": True}
    warped = []
    monkeypatch.setattr(app.view, "straighten", lambda frame, setting: warped.append(1) or frame)
    scanner.source = type("Cam", (), {"read": lambda self: np.full((200, 100, 3), 120, np.uint8)})()
    looked = []
    monkeypatch.setattr(scanner, "process", lambda f: looked.append(f))
    for _ in range(5):
        scanner.turn()
    assert len(looked) == 1 and len(warped) == 1


def test_training_lets_the_scanner_carry_on(db, tmp_path, monkeypatch):  # noqa: F811
    """Train now reads every scan and reloads the database, which takes seconds on the Pi:
    the camera picture and the pages don't wait for it."""
    import app
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    scanner = Scanner(db, None, source=None)
    held = []

    def train(matcher, captures, include_auto):
        held.append(scanner.lock.locked())
        return {"added": 0, "removed": 0, "learned": 0}

    monkeypatch.setattr(app, "train", train)
    assert create_app(scanner).test_client().post("/api/train", json={}).get_json()["added"] == 0
    assert held == [False]


def test_settings_saved_at_the_same_time_all_stay(tmp_path, monkeypatch):
    """The scanner thread, a sort run and the pages save settings at the same time; one
    used to read the other's half-written file and keep only its own change."""
    import threading

    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    app.save_settings(crop=[0, 0, 0.5, 1], slots=[[0, 0, 1, 1]], bed_box=[0.1, 0.1, 0.9, 0.9], camera={"index": 0}, rotate=90)

    def keep_saving(key):
        for n in range(150):
            app.save_settings(**{key: n})

    threads = [threading.Thread(target=keep_saving, args=(k,)) for k in ("empty_bed", "straight")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert {"crop", "slots", "bed_box", "camera", "rotate", "empty_bed", "straight"} <= set(saved)
    assert saved["empty_bed"] == saved["straight"] == 149

    (tmp_path / "settings.json").write_text("{half a fi")      # damaged: a copy is kept
    app.save_settings(rotate=0)
    assert (tmp_path / "settings.bad").read_text() == "{half a fi"
    assert json.loads((tmp_path / "settings.json").read_text()) == {"rotate": 0}


def test_a_phone_keeps_its_own_view(db, tmp_path, monkeypatch):  # noqa: F811
    """A phone's or computer's camera can be turned, cropped and straightened too. Its
    scanner hands the view to the page to keep ("keep") and takes it back (restore_view),
    without touching the machine's saved settings."""
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(Scanner, "run", lambda self: None)
    machine = Scanner(db, None, source=FakeCamera(0))
    flask_app = create_app(machine)
    client = flask_app.test_client()
    phone = {"X-Scanner": "phone-7"}
    client.post("/api/camera", json={"index": "browser", "token": "phone-7"}, headers=phone)

    state = client.post("/api/settings", json={"rotate": 90, "crop": [0.1, 0.2, 0.9, 0.8]}, headers=phone).get_json()
    keep = state["view"]["keep"]
    assert keep["rotate"] == 90 and keep["crop"] == [0.1, 0.2, 0.9, 0.8]
    assert not (tmp_path / "settings.json").exists()                  # the machine's settings untouched
    assert machine.rotate == 0 and machine.crop is None
    assert client.get("/api/state").get_json()["view"]["keep"] is None   # the machine's camera keeps its own

    # The page comes back later with a new scanner: it hands the kept view back.
    straight = {"m": [1, 0, 0, 0, 1, 0, 0, 0, 1], "size": [640, 480]}
    again = {"X-Scanner": "phone-8"}
    client.post("/api/camera", json={"index": "browser", "token": "phone-8"}, headers=again)
    state = client.post("/api/settings", headers=again, json={"restore_view": {
        **keep, "straight": straight, "min_card": 0.3, "bed_box": [0.2, 0.2, 0.8, 0.8]}}).get_json()
    v = state["view"]
    assert v["rotate"] == 90 and v["crop"] == [0.1, 0.2, 0.9, 0.8] and v["straight"]
    assert v["min_card"] == 0.3 and v["bed_box"] == [0.2, 0.2, 0.8, 0.8]
    assert v["keep"]["straight"] == {"m": [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0], "size": [640, 480]}

    # Nothing kept (or something broken): a plain picture.
    v = client.post("/api/settings", headers=again, json={"restore_view": {"rotate": 45, "crop": "x"}}).get_json()["view"]
    assert v["rotate"] == 0 and v["crop"] is None and not v["straight"] and v["min_card"] is None

    # The machine's scanner doesn't take a view from a page.
    client.post("/api/settings", json={"restore_view": {"rotate": 180}})
    assert machine.rotate == 0


def test_marks_cards_your_decks_still_need(db, tmp_path, monkeypatch):  # noqa: F811
    """Scanning by hand marks a card a saved deck is still short of, and keeps the mark on
    it after it's saved (when it isn't missing any more)."""
    from mtgscanner import decks
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    scanner, client = table_app(db, tmp_path, monkeypatch)
    decks.save_deck("Goblins", "1 Card 1\n2 Card 2\nMaybeboard\n1 Card 0")

    show(scanner, photograph(fake_card(1)), config.STABLE_FRAMES + 2)
    (c,) = client.get("/api/state").get_json()["cards"]
    assert c["card"]["needed"] == ["Goblins"] and c["card"]["wanted"] is False
    state = client.post("/api/save_all", json={}).get_json()
    assert state["cards"][0]["saved"] and state["cards"][0]["card"]["needed"] == ["Goblins"]
    assert state["session"][0]["needed"] == ["Goblins"]
    assert "card 1" not in decks.deck_needs()            # the deck has its one copy now
    show(scanner, EMPTY, 10)

    show(scanner, photograph(fake_card(0)), config.STABLE_FRAMES + 2)   # only on the Maybeboard
    (c,) = client.get("/api/state").get_json()["cards"]
    assert c["card"]["needed"] == []
    show(scanner, EMPTY, 10)

    # The Bins page's wanted list counts too, while it's on.
    from mtgscanner import sort_rules
    rules = sort_rules.load() | {"wanted": sort_rules.clean_wanted(
        {"on": True, "source": "Commander pile", "text": "1 Card 0"})}
    sort_rules.rules_file().write_text(json.dumps(rules))
    show(scanner, photograph(fake_card(0)), config.STABLE_FRAMES + 2)
    (c,) = client.get("/api/state").get_json()["cards"]
    assert c["card"]["needed"] == ["Commander pile"]


def test_copies_of_one_card_fed_back_to_back_each_count(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-09: two or three copies of the same card fed one after another counted
    as one. Each copy lands where the one before lay, so it took over that card's track and
    its "saved" mark. Now each card the machine feeds in (gate 1, Machine.arrivals) starts
    the table afresh; with no count (a phone, a webcam) nothing changes."""
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    picture = photograph(fake_card(1))

    class Source:
        def read(self):
            return picture

    scanner.source = Source()
    fed = {"n": 0}
    scanner.card_arrivals = lambda: fed["n"]

    def look(times=config.STABLE_FRAMES + 2):
        for _ in range(times):
            scanner._last_small = None      # never "nothing changed": the test's frames are identical
            scanner.turn()

    def rows():
        return len(list(csv.DictReader(config.COLLECTION_CSV.open())))

    look()
    assert rows() == 1
    look()
    assert rows() == 1                      # the same card still lying there: saved once
    for copies in (2, 3):
        fed["n"] += 1                       # the next copy came in where the last one lay:
        Source.read = lambda self: EMPTY    # the picture moves as one leaves and the next slides in
        scanner.turn()
        Source.read = lambda self: picture
        look()
        assert rows() == copies
    # Without a count (a phone or webcam) the table isn't forgotten
    scanner.card_arrivals = None
    look()
    assert rows() == 3


def test_a_flickering_gate_does_not_save_the_card_lying_there_again(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-14: one card under the Pi's camera was saved 4 or 5 times. Gate 1 counted
    "new cards" while that card lay still, and each count forgot the table. A count now needs
    the picture to have moved since the last save; a real next copy moves it."""
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    picture = photograph(fake_card(1))
    shown = {"pic": picture}

    class Source:
        def read(self):
            return shown["pic"]

    scanner.source = Source()
    fed = {"n": 0}
    scanner.card_arrivals = lambda: fed["n"]

    def look(times=config.STABLE_FRAMES + 2):
        for _ in range(times):
            scanner._last_small = None
            scanner.turn()

    def rows():
        return len(list(csv.DictReader(config.COLLECTION_CSV.open())))

    look()
    assert rows() == 1
    for _ in range(5):                      # the gate flickers: the picture never changes
        fed["n"] += 1
        look()
    assert rows() == 1
    # The count came before the card slid in: it waits for the picture to move
    fed["n"] += 1
    look(2)
    shown["pic"] = EMPTY
    scanner.turn()
    shown["pic"] = picture
    look()
    assert rows() == 2
    # A count that waited ARRIVAL_WAIT with nothing moving is dropped
    monkeypatch.setattr(config, "ARRIVAL_WAIT", 0.0)
    fed["n"] += 1
    look()
    shown["pic"] = EMPTY                    # someone's hand later on doesn't revive it
    scanner.turn()
    shown["pic"] = picture
    look()
    assert rows() == 2


def test_a_saved_card_read_as_another_printing_is_not_saved_again(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-14: one Pest Infestation was saved as SOC, EOC, SOC, C21, SOC: each time
    the reading flipped to a printing outside the look-alikes, it counted as a new card."""
    from mtgscanner.recognize import Match
    from mtgscanner.tracking import Track
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    from mtgscanner.database import Card
    one = Card("soc-282", "Pest Infestation", "soc", "Commander", "282", "rare", "G", 0.4, None)
    other = Card("c21-65", "Pest Infestation", "c21", "Commander 2021", "65", "rare", "G", 1.5, None)
    saved = []
    monkeypatch.setattr(scanner, "_save", lambda card, foil, t=None, auto=False: (
        saved.append(card.id), setattr(t, "saved", True)))
    monkeypatch.setattr(scanner, "_keep_scan", lambda *a, **k: None)
    t = Track(1, 1, np.zeros((4, 2), np.float32))
    corners = np.array([[0, 0], [10, 0], [10, 14], [0, 14]], np.float32)

    def read(card):
        m = Match(card=card, distance=5, margin=40, confidence="sure", corners=corners)
        for _ in range(config.STABLE_FRAMES + 1):
            scanner._update(t, [corners], m, EMPTY)

    read(one)
    assert saved == [one.id]
    read(other)                             # same name, another printing
    assert saved == [one.id] and t.card.id == one.id


def test_the_pi_sends_its_card_count_with_each_picture(db, tmp_path, monkeypatch):  # noqa: F811
    """The server's scanner watches the Pi's camera: the count rides along in the stream."""
    scanner, client = table_app(db, tmp_path, monkeypatch)
    scanner.full_viewers = 1
    scanner._arrivals_seen = 7
    scanner._publish(photograph(fake_card(2)))
    scanner.stopped = False
    res = client.get("/stream.mjpg?full=1", buffered=False)
    first = next(res.response)
    res.close()
    assert b"X-Card-Arrivals: 7\r\n" in first.split(b"\xff\xd8")[0]


def test_the_servers_scanner_does_not_save_what_a_pi_sort_run_saves(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-14: during a sort run the Pi saved each card it read, the server copied it,
    and the server's own Scanner (Auto, watching the Pi camera) saved it again. The Pi now
    says in its stream that a run is going, and the server's Auto waits."""
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    picture = photograph(fake_card(1))

    class Source:
        sorting = True

        def read(self):
            return picture

    scanner.source = Source()

    def rows():
        path = config.COLLECTION_CSV
        return len(list(csv.DictReader(path.open()))) if path.exists() else 0

    for _ in range(config.STABLE_FRAMES + 2):
        scanner._last_small = None
        scanner.turn()
    assert rows() == 0
    # Nor does it show cards of its own on the page: the Pi reads them (Nic, 2026-12-14:
    # "a million cards that aren't there", pushing the buttons about)
    assert scanner.state()["cards"] == []
    Source.sorting = False                  # the run ended: Auto saves the next card again
    scanner.forget_tracks()
    for _ in range(config.STABLE_FRAMES + 2):
        scanner._last_small = None
        scanner.turn()
    assert rows() == 1

    # The Pi's side: its stream says so while its run goes
    scanner.full_viewers = 1
    scanner.sorting = True
    scanner._publish(picture)
    scanner.stopped = False
    res = client.get("/stream.mjpg?full=1", buffered=False)
    first = next(res.response)
    res.close()
    assert b"X-Sort-Run: 1\r\n" in first.split(b"\xff\xd8")[0]


def test_the_server_reads_the_pis_card_count(monkeypatch):
    from mtgscanner import remote_machine

    class Response:
        status_code = 200

        def __init__(self, parts):
            self.parts = parts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, chunk_size):
            yield from self.parts

    picture = jpeg(np.full((48, 64, 3), 90, np.uint8))
    part = b"--frame\r\nContent-Type: image/jpeg\r\nX-Card-Arrivals: 4\r\nX-Sort-Run: 1\r\n\r\n" + picture + b"\r\n"
    old = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + picture + b"\r\n"

    class Http:
        def get(self, *a, **k):
            # split so the headers and the picture come in different chunks
            return Response([part[:60], part[60:], old])

    monkeypatch.setattr(remote_machine.RemoteCameraSource, "_pump", lambda self: None)
    src = remote_machine.RemoteCameraSource("http://pi", key="", http=Http())
    seen = []
    real = src._push
    src._push = lambda j, n=None, sorting=False: (seen.append((n, sorting)), real(j, n, sorting))
    src._watch()
    assert seen == [(4, True), (None, False)]
    assert src.read(timeout=0.1) is not None and src.arrivals is None   # the newest picture: an older Pi's
    assert src.sorting is False


def test_a_copy_put_down_soon_after_on_a_phone_counts_too(db, tmp_path, monkeypatch):  # noqa: F811
    """A phone sends a few pictures a second: it now takes 3 of them without the card (and
    GONE_SECONDS) to see it was taken away, not 9, so a second copy put down a second later
    is saved too. One picture without it (a hand passing) still isn't enough."""
    from mtgscanner.camera import BrowserSource
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    scanner.source = BrowserSource("t")
    card = photograph(fake_card(1))

    def rows():
        return len(list(csv.DictReader(config.COLLECTION_CSV.open())))

    show(scanner, card, config.STABLE_FRAMES + 2)
    show(scanner, EMPTY, 1)
    show(scanner, card, config.STABLE_FRAMES + 2)
    assert rows() == 1                       # a passing hand: still the same card
    show(scanner, EMPTY, 3)
    show(scanner, card, config.STABLE_FRAMES + 2)
    assert rows() == 2                       # taken away, and another copy put down


def test_bed_is_empty_on_the_server_reaches_the_sorters_own_scanner(db, tmp_path, monkeypatch):  # noqa: F811
    """The sorting runs on the sorter's Pi, with the Pi's scanner: pressed on the server's
    Scan page while it shows the Pi's camera, Bed is empty is remembered there too. Outside
    a run nothing is looked for by what changed, as before."""
    import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")

    class PiCamera(FakeCamera):
        pass

    class Pi:
        told = 0

        def bed_is_empty(self):
            self.told += 1

    monkeypatch.setattr(app, "RemoteCameraSource", PiCamera)
    pi = Pi()
    scanner = Scanner(db, None, source=PiCamera(0))
    client = create_app(scanner, machine=pi).test_client()
    scanner._seen = EMPTY
    view = client.post("/api/settings", json={"empty_bed": "now"}).get_json()["view"]
    assert view["bare_pinned"] is True and pi.told == 1
    assert scanner.bare_bed is None
    scanner.source = FakeCamera(0)                                  # the server's own camera: its own business
    client.post("/api/settings", json={"empty_bed": "now"})
    assert pi.told == 1


def test_bed_is_empty_is_remembered_and_a_card_is_never_taken_for_the_bed(db, tmp_path, monkeypatch):  # noqa: F811
    """Nic, 2026-12-16: "when I check the box that says the bed is empty I want it to
    remember that's the bed and it doesn't have any cards". The pressed picture outlasts a
    restart, and a run's own bare picture with a card on it is never kept, however many come."""
    import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    scanner.card_spot = (CARD_IN_PHOTO / np.float32([960, 720])).astype(np.float32)
    assert scanner.pin_bare_bed(EMPTY)
    pinned = scanner.pinned_bare.copy()
    assert (tmp_path / "bare_bed.png").exists()
    scanner._seen = photograph(fake_card(1))                        # a card left lying there
    for _ in range(config.BARE_KEEP_MAX + 3):
        assert scanner.note_bare_bed()
        assert np.array_equal(scanner.bare_bed, pinned)             # the pressed bed, every time
    scanner._seen = (EMPTY * 0.9).astype(np.uint8)                  # the bare bed, a little dimmer
    assert scanner.note_bare_bed()
    assert not np.array_equal(scanner.bare_bed, pinned)             # taken: it is the bed
    again = app.Scanner.__new__(app.Scanner)                        # after a restart
    again.pinned_bare = again._pinned_view = None
    again._load_pinned_bare()
    again.rotate, again.crop, again.straight = scanner.rotate, scanner.crop, scanner.straight
    assert np.array_equal(again.pinned(), pinned)
    again.rotate = (scanner.rotate + 90) % 360                      # the picture turned: press again
    assert again.pinned() is None
    scanner.forget_pinned_bare()
    assert scanner.pinned() is None and not (tmp_path / "bare_bed.png").exists()
