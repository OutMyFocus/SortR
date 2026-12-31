"""The Machine page's API, with fake hardware (no Pi needed)."""

import itertools
import threading
import time

import numpy as np
import pytest

from app import Scanner, create_app
from mtgscanner import config
from mtgscanner.machine import Machine
from mtgscanner.tracking import Track
from test_scanner import db  # noqa: F401  (a fixture)


class FakeServo:
    angle = None


class FakeKit:
    def __init__(self):
        self.servo = [FakeServo() for _ in range(16)]


class FakeMotor:
    def __init__(self):
        self.calls = []

    def forward(self, speed): self.calls.append(("forward", speed))
    def backward(self, speed): self.calls.append(("backward", speed))
    def stop(self): self.calls.append(("stop",))


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)   # saved angles go here, not in data/
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")   # sort runs save cards
    return tmp_path


@pytest.fixture
def machine(monkeypatch):
    monkeypatch.setattr(config, "FEED_LATE_SECONDS", 0.05)
    # Short waits for the fake hardware (tests that set their own value after this still win):
    # a fake card lands after about 0.06 s, and nothing here needs the real pins or lights wait.
    monkeypatch.setattr(config, "FEED_MAX_SECONDS", 0.6)
    monkeypatch.setattr(config, "FEED_PINS_UP_SECONDS", 0.05)
    monkeypatch.setattr(config, "SORT_LIGHTS_SETTLE", 0.1)
    m = Machine()
    m._kit, m._motor = FakeKit(), FakeMotor()
    real = m.home
    m.home = lambda pause=0, speed=None: real(pause=pause, speed=speed)   # no 0.4 s per part
    return m


@pytest.fixture
def client(db, machine):  # noqa: F811
    return create_app(Scanner(db, None, source=None), machine).test_client()


def test_named_positions_move_the_right_channel(client, machine):
    channel, positions = config.SERVOS["pins"]
    state = client.post("/api/machine/move", json={"part": "pins", "position": "down"}).get_json()
    assert machine._kit.servo[channel].angle == positions["down"]
    assert state["parts"]["pins"]["angle"] == positions["down"]


def test_slider_angles_are_kept_in_range(client, machine):
    client.post("/api/machine/move", json={"channel": 2, "angle": 250})
    assert machine._kit.servo[2].angle == 180
    assert client.post("/api/machine/move", json={"channel": 16, "angle": 90}).status_code == 400
    assert client.post("/api/machine/move", json={"part": "nope", "position": "up"}).status_code == 400


def test_relax_lets_go_of_every_servo(client, machine):
    client.post("/api/machine/move", json={"channel": 0, "angle": 90})
    client.post("/api/machine/relax", json={})
    assert machine._kit.servo[0].angle is None


def test_feeder_runs_then_stops(client, machine):
    state = client.post("/api/machine/feed", json={"seconds": 0.05, "speed": 0.5}).get_json()
    assert state["feeder"]["running"]
    assert machine._motor.calls[0] == ("forward", 0.5)
    client.post("/api/machine/stop", json={})
    assert machine._motor.calls[-1] == ("stop",)
    assert not client.get("/api/machine").get_json()["feeder"]["running"]


def test_missing_hardware_says_what_is_wrong(db):  # noqa: F811
    m = Machine()
    m._servos = lambda: None   # as on a PC: nothing to talk to
    m.servo_error = "Servo board not found"
    client = create_app(Scanner(db, None, source=None), m).test_client()
    res = client.post("/api/machine/move", json={"part": "pins", "position": "up"})
    assert res.status_code == 503 and "not found" in res.get_json()["error"]
    assert client.get("/machine").status_code == 200


class FakePCA:
    def __init__(self, mode1):
        self.mode1_reg = mode1


def test_board_that_lost_power_is_set_up_again(machine, monkeypatch):
    # A PCA9685 that was unplugged and plugged back in wakes up asleep (MODE1 bit 4).
    asleep = FakeKit()
    asleep._pca = FakePCA(0x11)
    machine._kit = asleep
    fresh = FakeKit()
    fresh._pca = FakePCA(0x20)
    monkeypatch.setattr(machine, "_servos", lambda: machine._kit or fresh)
    machine.set_angle(1, 70)
    assert fresh.servo[1].angle == 70
    assert asleep.servo[1].angle is None


def test_lost_board_is_looked_for_again(machine):
    class Broken:
        @property
        def angle(self): return None
        @angle.setter
        def angle(self, v): raise OSError(121, "Remote I/O error")
    machine._kit.servo[2] = Broken()
    with pytest.raises(OSError):
        machine.set_angle(2, 90)
    assert machine._kit is None


def test_servo_lets_go_after_a_move(machine, monkeypatch):
    monkeypatch.setattr(config, "SERVO_HOLD_SECONDS", 0.05)
    machine.set_angle(1, 70)
    assert machine._kit.servo[1].angle == 70
    time.sleep(0.2)
    assert machine._kit.servo[1].angle is None
    assert machine.angles[1] is None


def test_stop_pins_keep_holding(machine, monkeypatch):
    # The gate drops under its own weight when let go, so the pins never go limp by themselves.
    monkeypatch.setattr(config, "SERVO_HOLD_SECONDS", 0.05)
    machine.move("pins", "up")
    pins = config.SERVOS["pins"][0]
    time.sleep(0.2)
    assert machine._kit.servo[pins].angle == machine.servos()["pins"][1]["up"]
    machine.relax_all()                 # Relax still lets them go
    assert machine._kit.servo[pins].angle is None


def test_a_new_move_keeps_holding(machine, monkeypatch):
    monkeypatch.setattr(config, "SERVO_HOLD_SECONDS", 0.15)
    machine.set_angle(1, 70)
    time.sleep(0.1)
    machine.set_angle(1, 80)      # restarts the hold
    time.sleep(0.1)
    assert machine._kit.servo[1].angle == 80


def test_held_parts_still_let_go_after_the_hold_limit(machine, monkeypatch):
    # A gate or door jammed at a stop mustn't cook its servo.
    monkeypatch.setattr(config, "SERVO_HOLD_SECONDS", 0.01)
    monkeypatch.setattr(config, "SERVO_HOLD_LIMIT", 0.1)
    pins = config.SERVOS["pins"][0]
    machine.move("pins", "up")
    time.sleep(0.05)
    assert machine._kit.servo[pins].angle is not None
    time.sleep(0.2)
    assert machine._kit.servo[pins].angle is None


def test_home_sweeps_from_the_last_angle(machine, monkeypatch):
    chute = config.SERVOS["chute"][0]
    machine.set_angle(chute, 100)
    fresh = Machine()                       # as after a restart: it remembers 100
    fresh._kit = machine._kit
    sent = []
    real = fresh.set_angle
    monkeypatch.setattr(fresh, "set_angle", lambda ch, a: (sent.append((ch, a)), real(ch, a)))
    fresh.home(pause=0, speed=10_000)
    path = [a for ch, a in sent if ch == chute]
    target = fresh.servos()["chute"][1]["centre"]
    assert path[-1] == target and len(path) > 10
    assert all(abs(b - a) <= 2.01 for a, b in zip([100] + path, path))   # no jumps


# --- Feed one card, watching the camera (feed_watch.py) ---------------------------

from mtgscanner import feed_watch  # noqa: E402


class FakeCamera:
    """Hands the tap an empty bed, then (once the motor has run `after` frames) a card in
    the landing zone, from a thread like the Scanner's loop. card_stays: True = the card
    stays put; False = it slides off once the stop pins drop; "over" = it goes over the
    teeth as soon as the motor stops; "shifts" = the pins push it up out of the landing
    band but it stays on the bed."""

    def __init__(self, tap, machine, card_after=3, card_stays=True, stuck=False):
        self.tap, self.machine = tap, machine
        self.card_after, self.card_stays = card_after, card_stays
        self.stuck = stuck      # the card shows above the landing zone and never moves on
        self.running = True
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        motor_frames = 0
        landed = gone = False
        pins_since = None
        while self.running:
            frame = np.full((400, 300, 3), 120, np.uint8)
            calls = self.machine._motor.calls
            forward = self.machine.feeding and bool(calls) and calls[-1][0] == "forward"
            pins_ch, pins_at = self.machine.servos()[self.machine.stop_part()]   # pins, or Mk2's stop bar
            pins_down = self.machine.angles.get(pins_ch) == pins_at["down"]
            if forward and gone and not pins_down:
                gone, motor_frames, pins_since = False, 0, None   # the next card's feed
            if forward and not gone:
                motor_frames += 1
                if self.card_after is not None and motor_frames >= self.card_after:
                    landed = True
            if self.stuck:
                if motor_frames >= 2:
                    frame[120:230, 60:240] = 230   # half out of the slot (y 0.3-0.575), not moving
                self.tap.put(frame)
                time.sleep(0.02)
                continue
            if landed and self.card_stays == "over" and not self.machine.feeding:
                landed, gone = False, True     # it went over the teeth
            if landed and pins_down and self.card_stays in (False, "shifts"):
                pins_since = pins_since or time.monotonic()
            moved = pins_since is not None and time.monotonic() - pins_since > 0.4
            if landed and self.card_stays is False and moved:
                landed, gone = False, True     # the card slid off, 0.4 s after the pins dropped
            if landed and self.card_stays == "shifts" and moved:
                frame[150:200, 60:280] = 230   # pushed up out of the landing band, still on the bed
            elif landed:
                frame[240:290, 40:260] = 230   # a white card across the zone (y 0.6-0.72)
            self.tap.put(frame)
            time.sleep(0.02)


@pytest.fixture
def watched(db, machine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "FEED_SETTLE_SECONDS", 0.2)
    monkeypatch.setattr(config, "FEED_BACKOFF_SECONDS", 0.05)
    monkeypatch.setattr(config, "FEED_PUSH_SECONDS", 0.0)
    monkeypatch.setattr(config, "FEED_STUCK_SECONDS", 0.2)
    monkeypatch.setattr(config, "FEED_ZONE", (0.2, 0.62, 0.8, 0.70))
    scanner = Scanner(db, None, source=None)
    app = create_app(scanner, machine)
    cams = []
    yield app.test_client(), scanner, machine, cams
    for c in cams:
        c.running = False


def test_feed_one_stops_the_motor_when_a_card_lands(watched):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3))
    out = client.post("/api/machine/feed_one", json={"max_seconds": 2}).get_json()
    assert out["result"] == "landed", out
    assert out["landed_ms"] is not None and out["motor_ms"] < 1500
    assert machine._motor.calls[0][0] == "forward"
    # then a short turn backwards, so the next card goes back into the hopper
    kinds = [c[0] for c in machine._motor.calls]
    assert kinds[:3] == ["forward", "stop", "backward"] and kinds[-1] == "stop"
    assert out["backoff_ms"] == 50
    assert not machine.feeding


def test_feed_one_keeps_pushing_after_landing_then_backs_off_as_saved(watched):
    """The card shows in the landing zone while its tail is still under the gate: the
    motor runs on for the saved push so it comes free, then the saved back-off runs
    the wheels backwards (both kept with Save as the usual push on the Machine page)."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3))
    s = client.post("/api/machine/save", json={"seconds": 1.0, "speed": 0.8, "push": 0.3, "backoff": 0.7}).get_json()
    assert s["feeder_defaults"]["push"] == 0.3 and s["feeder_defaults"]["backoff"] == 0.7
    out = client.post("/api/machine/feed_one", json={"max_seconds": 2}).get_json()
    assert out["result"] == "landed", out
    assert out["push_ms"] == 300 and out["motor_ms"] >= out["landed_ms"] + 250
    assert out["backoff_ms"] == 700
    # a value sent with the call wins over the saved one
    cams[0].running = False
    cams.append(FakeCamera(scanner.tap, machine, card_after=3))    # a fresh, empty bed
    out = client.post("/api/machine/feed_one", json={"max_seconds": 2, "push": 0, "backoff": 0.1}).get_json()
    assert out["result"] == "landed", out
    assert out["push_ms"] == 0 and out["backoff_ms"] == 100
    # the back-off can be long (Nic wants the extra cards pushed well back), but not endless
    s = client.post("/api/machine/save", json={"seconds": 1.0, "speed": 0.8, "backoff": 9}).get_json()
    assert s["feeder_defaults"]["backoff"] == config.FEED_BACKOFF_MAX


def test_feed_one_stops_the_motor_when_a_card_is_held_in_the_slot(watched):
    """A card that comes part way out and stops (the gate too tight) used to leave the
    motor grinding for the full 3 s; now the feed stops and says so."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, stuck=True))
    out = client.post("/api/machine/feed_one", json={"max_seconds": 2}).get_json()
    assert out["result"] == "stuck", out
    assert out["motor_ms"] < 1500 and out["landed_ms"] is None
    assert "gate" in out["message"]
    assert "backward" not in [c[0] for c in machine._motor.calls]   # nothing landed: no back-off
    assert not machine.feeding


def test_feed_one_gives_up_when_no_card_comes(watched):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    out = client.post("/api/machine/feed_one", json={"max_seconds": 0.4}).get_json()
    assert out["result"] == "none"
    assert out["landed_ms"] is None
    assert machine._motor.calls[-1] == ("stop",)
    assert "backward" not in [c[0] for c in machine._motor.calls]   # nothing landed: no back-off


def test_feed_one_sees_a_card_that_went_over_the_teeth(watched):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=2, card_stays="over"))
    out = client.post("/api/machine/feed_one", json={"max_seconds": 2}).get_json()
    assert out["result"] == "over"


def test_feed_one_needs_a_camera(watched):
    client, *_ = watched
    r = client.post("/api/machine/feed_one", json={"max_seconds": 0.3})
    assert r.status_code == 503
    assert "camera" in r.get_json()["error"]


def test_landing_zone_is_saved_and_checked(watched):
    client, *_ = watched
    assert client.post("/api/machine/feed_zone", json={"zone": [0.1, 0.5, 0.9, 0.6]}).status_code == 200
    assert client.get("/api/machine/feed_zone").get_json()["zone"] == [0.1, 0.5, 0.9, 0.6]
    assert client.post("/api/machine/feed_zone", json={"zone": [0.5, 0.5, 0.4, 0.6]}).status_code == 400


def test_a_shadow_over_the_zone_is_not_a_card():
    ref = np.full((100, 100), 120, np.uint8)
    zone = [0.2, 0.6, 0.8, 0.7]
    darker = ref - 40   # the whole picture darker by the same amount: a hand's shadow
    assert feed_watch.changed_share(ref, darker, zone) < 0.05
    card = ref.copy()
    card[55:75, 15:85] = 230   # a card over the zone, the rest of the bed as it was
    assert feed_watch.changed_share(ref, card, zone) > 0.9


def test_scanner_skips_recognizing_while_a_feed_watches(db, monkeypatch):  # noqa: F811
    scanner = Scanner(db, None, source=None)
    tap = feed_watch.FrameTap()
    scanner.tap = tap

    class OneFrame:
        def read(self):
            return np.full((200, 100, 3), 120, np.uint8)

    scanner.source = OneFrame()
    looked = []
    monkeypatch.setattr(scanner, "process", lambda frame: looked.append(frame))
    scanner.turn()
    assert len(looked) == 1 and tap.seq == 0      # nobody watching: the normal loop
    tap.watching = 1
    scanner.turn()
    assert len(looked) == 1 and tap.seq == 1      # watching: straight to the feed, no recognizing
    assert scanner.jpeg is not None


# --- Sorting a card to a bin (Machine.drop, sort_one) ------------------------------

@pytest.fixture
def quick_sort(monkeypatch):
    """Short drop timings: pins down up to 0.7 s (the fake card leaves 0.4 s after they drop),
    doors and tilt 0.05 s."""
    monkeypatch.setattr(config, "SORT_PINS_SECONDS", 0.7)
    for name in ("SORT_DOORS_SECONDS", "SORT_TILT_SECONDS", "SORT_SHAKE_SECONDS"):
        monkeypatch.setattr(config, name, 0.05)


def moves(machine):
    """(part, position) for every named move so far, from the fake servos' angles log."""
    return machine._moves


@pytest.fixture
def logged(machine, monkeypatch):
    machine._moves = []
    real = machine.move

    def move(part, position, **how):
        machine._moves.append((part, position))
        real(part, position, **how)
    monkeypatch.setattr(machine, "move", move)
    return machine


def test_drop_to_the_door_bin_opens_the_doors_and_puts_everything_back(client, logged, quick_sort):
    r = client.post("/api/machine/drop", json={"bin": 2})
    assert r.status_code == 200, r.get_json()
    m = [x for x in moves(logged) if x != ("chute", "centre")]
    assert m[:2] == [("pins", "down"), ("door_r", "open")]
    assert ("door_l", "open") in m and ("door_r", "closed") in m and ("door_l", "closed") in m
    assert m[-1] == ("pins", "up")
    assert moves(logged)[0] == ("chute", "centre") and moves(logged)[-2] == ("chute", "centre")


def test_drop_to_a_side_bin_drops_the_pins_before_tilting(client, logged, quick_sort):
    client.post("/api/machine/drop", json={"bin": 3})
    m = moves(logged)
    assert m[:2] == [("chute", "centre"), ("pins", "down")]
    assert ("chute", "right") in m and m.index(("chute", "right")) > m.index(("pins", "down"))
    # the pins go back up before the tray tilts, so the card can't catch on the bar (Nic)
    tilt = m.index(("chute", "right"))
    assert ("pins", "up") in m[m.index(("pins", "down")):tilt]
    assert not any(part.startswith("door") for part, _ in m)
    assert m[-2:] == [("chute", "centre"), ("pins", "up")]
    assert client.post("/api/machine/drop", json={"bin": 7}).status_code == 400


def test_side_bin_tray_rocks_half_way_back_and_tilts_again(client, logged, quick_sort, monkeypatch):
    """Nic: tilt a couple of times so the card really falls. The tray goes half way back
    towards level, never fully level, between tilts."""
    monkeypatch.setattr(config, "SORT_TILT_SHAKES", 2)
    channel, positions = logged.servos()["chute"]
    angles = []
    real = logged.set_angle
    monkeypatch.setattr(logged, "set_angle", lambda ch, a: (angles.append((ch, a)), real(ch, a)))
    client.post("/api/machine/drop", json={"bin": 1})
    tilts = [x for x in moves(logged) if x == ("chute", "left")]
    assert len(tilts) >= 2                              # the tilt, then settling back on it after the shakes
    half = round(positions["centre"] + (positions["left"] - positions["centre"]) / 2, 1)
    assert [a for ch, a in angles if ch == channel].count(half) == 2
    # each shake tilts further than the saved tilt (Nic: a bigger angle when it shakes)
    side = 1 if positions["left"] >= positions["centre"] else -1
    deeper = round(positions["left"] + side * config.SORT_SHAKE_EXTRA, 1)
    assert [a for ch, a in angles if ch == channel].count(deeper) == 2
    assert moves(logged)[-2:] == [("chute", "centre"), ("pins", "up")]


def test_door_bin_keeps_the_pins_down_while_the_doors_open(client, logged, quick_sort):
    """Only a side tilt raises the pins first; through the trapdoors the card just falls."""
    client.post("/api/machine/drop", json={"bin": 2})
    m = moves(logged)
    opened = m.index(("door_r", "open"))
    assert ("pins", "up") not in m[m.index(("pins", "down")):opened]
    # once the card has fallen through, the pins rise before the doors close, so they are
    # all the way up by the next feed (Nic, 2026-11-09)
    assert m.index(("pins", "up")) < m.index(("door_r", "closed"))


def test_sort_one_feeds_then_drops_and_sees_the_bed_clear(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "landed" and out["bin"] == 1, out
    assert out["dropped"] is True and out["drop_tries"] == 1
    assert "bin 1" in out["message"]


def test_sort_one_remembers_the_bare_bed_after_a_card_has_left(watched, quick_sort, monkeypatch):
    """The card was seen leaving, so the next feed's "before" picture is the bare bed: the
    scanner keeps it, so the bed's ribs are never read as a card (Nic, 2026-11-09). The
    first feed of all doesn't: a card might have been left on the bed."""
    client, scanner, machine, cams = watched
    scanner.bed_box = [0.1, 0.1, 0.9, 0.6]
    seen = []
    monkeypatch.setattr(scanner, "remember_empty_bed", lambda frame=None, save=True: seen.append(frame) or True)
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    assert client.post("/api/machine/sort_one", json={"bin": 1}).get_json()["dropped"] is True
    assert seen == []
    cams[0].running = False
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    assert client.post("/api/machine/sort_one", json={"bin": 1}).get_json()["dropped"] is True
    assert len(seen) == 1 and seen[0] is not None


def test_sort_one_moves_on_as_soon_as_the_card_has_left_the_teeth(watched, monkeypatch):
    """Pins down at most 2 s, but the fake card slides off the moment they drop, so the
    drop goes on after the least time (0.5 s + a moment), not the full 2 s."""
    monkeypatch.setattr(config, "SORT_PINS_SECONDS", 2.0)
    monkeypatch.setattr(config, "SORT_DOORS_SECONDS", 0.05)
    monkeypatch.setattr(config, "SORT_TILT_SECONDS", 0.05)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    out = client.post("/api/machine/sort_one", json={"bin": 2}).get_json()
    assert out["result"] == "landed" and out["dropped"] is True, out
    assert 400 <= out["pins_ms"] < 1500, out["pins_ms"]


def test_sort_one_tries_the_drop_again_when_the_card_stays(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=True))
    out = client.post("/api/machine/sort_one", json={"bin": 2}).get_json()
    assert out["result"] == "landed" and out["dropped"] is False and out["drop_tries"] == 2, out
    assert "still on the bed" in out["message"]


def test_sort_one_sees_a_card_the_pins_pushed_out_of_the_landing_band(watched, quick_sort):
    """The card leaves the landing band when the pins drop, but not the bed (2026-11-06,
    B04): it is still there, so it must not count as dropped."""
    client, scanner, machine, cams = watched
    cam = FakeCamera(scanner.tap, machine, card_after=3, card_stays="shifts")
    cams.append(cam)
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "landed" and out["dropped"] is False, out


def test_sort_one_does_not_drop_when_nothing_came(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    out = client.post("/api/machine/sort_one", json={"bin": 3, "max_seconds": 0.3}).get_json()
    assert out["result"] == "none" and out["dropped"] is None and out["drop_tries"] == 0
    assert client.post("/api/machine/sort_one", json={"bin": 9}).status_code == 400


# --- The tuning run (tuning.py) --------------------------------------------------------

def wait_tune(client, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = client.get("/api/machine/tune").get_json()
        if not d["running"]:
            return d
        time.sleep(0.05)
    raise AssertionError("the tuning run didn't finish")


def test_tuning_run_goes_round_the_bins_and_scores_clean_feeds(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    r = client.post("/api/machine/tune", json={"cycles": 2, "speed": 0.8})
    assert r.status_code == 200, r.get_json()
    assert client.post("/api/machine/tune", json={}).status_code == 409    # one at a time
    d = wait_tune(client)
    assert d["done"] == "finished" and d["score"] == {"clean": 6, "total": 6}, d
    assert [f["bin"] for f in d["feeds"]] == [1, 2, 3, 1, 2, 3]
    assert d["settings"]["speed"] == 0.8 and d["changes"] == []
    saved = client.post("/api/machine/tune/save", json={}).get_json()
    assert saved["speed"] == 0.8 and saved["pins_seconds"] == 0.7
    assert machine.feeder_defaults()["speed"] == 0.8
    assert machine.sort_defaults()["pins_seconds"] == 0.7    # the quick test timing, saved


def test_tuning_run_slows_the_feeder_after_a_card_goes_over(watched, quick_sort, monkeypatch):
    monkeypatch.setattr(config, "SORT_PINS_SECONDS", 1.0)   # long enough to notice the card was never there
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=2, card_stays="over"))
    client.post("/api/machine/tune", json={"cycles": 1, "bins": [2], "speed": 0.8})
    d = wait_tune(client)
    assert d["feeds"][0]["result"] == "over" and d["feeds"][0]["clean"] is False
    assert d["settings"]["speed"] == 0.75 and d["changes"][0]["speed"] == 0.75


def test_tuning_run_stops_when_a_card_is_left_on_the_bed(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=True))
    client.post("/api/machine/tune", json={"cycles": 3, "speed": 0.8})
    d = wait_tune(client)
    assert len(d["feeds"]) == 1 and d["feeds"][0]["dropped"] is False
    assert "still on the bed" in d["done"]
    assert d["settings"]["pins_seconds"] == 0.7    # a card left on the bed isn't "slow": no pins change


def test_tuning_run_stops_when_the_hopper_is_empty(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    client.post("/api/machine/tune", json={"cycles": 2, "bins": [1], "speed": 0.9})
    d = wait_tune(client)
    assert [f["result"] for f in d["feeds"]] == ["none", "none"]
    assert "hopper" in d["done"] and d["settings"]["speed"] == 1.0   # 0.95 then 1.0
    assert client.post("/api/machine/tune", json={"bins": [9]}).status_code == 400


# --- The sort run (sort_run.py): the machine on its own ------------------------------

class FakeRecognizer:
    """Stands in for the scanner's loop during a sort run: whenever the feed watch lets
    the pictures through (tap.watching == 0, the "choose" step), it puts one recognized
    card on the scanner's table; while the feed watch is watching, the table is empty."""

    def __init__(self, scanner, card, status="locked", also=None):
        self.scanner, self.card, self.status = scanner, card, status
        self.also = also        # a second card put down at the same moment (a stacked pair)
        self.running = True
        self.ids = itertools.count(100)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while self.running:
            with self.scanner.lock:
                if self.scanner.tap.watching == 0 and not self.scanner.tracks and self.card is not None:
                    t = Track(next(self.ids), 1, np.array([[40, 240], [260, 240], [260, 290], [40, 290]], float))
                    t.card, t.status, t.checked_time = self.card, self.status, time.monotonic()
                    t.streak_key = self.card.id
                    self.scanner.tracks.append(t)
                    if self.also is not None:
                        self.scanner.tracks.append(self.also())
                elif self.scanner.tap.watching > 0:
                    self.scanner.tracks.clear()
            time.sleep(0.02)


def wait_sort(client, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = client.get("/api/machine/sort").get_json()
        if not d["running"]:
            return d
        time.sleep(0.05)
    raise AssertionError("the sort run didn't finish")


def test_sort_only_stays_on_until_it_is_switched_off(watched, quick_sort, db):
    """Nic, 2026-12-17: he sorts cards that are saved already and in his decks, and doesn't
    want them saved again. Sort only is kept from run to run, whichever page starts the run,
    until it is switched off."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.get("/api/machine/sort/only").get_json() == {"sort_only": False}
    assert client.post("/api/machine/sort/only", json={"on": "yes"}).status_code == 400
    assert client.post("/api/machine/sort/only", json={"on": True}).get_json() == {"sort_only": True}
    assert client.get("/api/machine/sort/only").get_json() == {"sort_only": True}
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is False and [c["bin"] for c in d["cards"]] == [2]     # sorted...
    assert len(scanner.session) == 0                                        # ...and not saved again
    # a server that doesn't know the choice asks to save: the sorter's own choice wins
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "save": True}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is False and len(scanner.session) == 0
    client.post("/api/machine/sort/only", json={"on": False})
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is True and len(scanner.session) == 1


def test_sort_only_switched_on_during_a_run_stops_the_saving(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 3, "speed": 0.8}).status_code == 200
    end = time.monotonic() + 20
    while time.monotonic() < end and not client.get("/api/machine/sort").get_json()["cards"]:
        time.sleep(0.02)
    client.post("/api/machine/sort/only", json={"on": True})
    d = wait_sort(client)
    assert d["save"] is False and len(d["cards"]) == 3
    assert len(scanner.session) < 3          # the cards after the switch weren't saved


def test_a_run_started_with_proxy_on_saves_its_cards_as_proxies(watched, quick_sort, db):
    """Nic, 2026-12-17: Proxy on, Start sorting, and the cards weren't saved as proxies:
    the switch was the server's, the run is the sorter's."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert scanner.proxy is False
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "proxy": True}).status_code == 200
    d = wait_sort(client)
    assert d["proxy"] is True and len(scanner.session) == 1 and scanner.session[0]["proxy"] is True
    assert scanner.proxy is False       # the sorter's own switch is back as it was
    # sort only is for cards that are in the collection already: proxies are still saved
    client.post("/api/machine/sort/only", json={"on": True})
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "proxy": True}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is True and len(scanner.session) == 2 and scanner.session[0]["proxy"] is True
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "proxy": False}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is False and len(scanner.session) == 2


def test_sort_run_recognizes_saves_and_bins_each_card(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))     # Card 1, $4.50 -> bin 2
    r = client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8})
    assert r.status_code == 200, r.get_json()
    assert client.post("/api/machine/sort", json={}).status_code == 409    # one at a time
    d = wait_sort(client)
    assert d["done"] == "did the 2 cards asked for", d
    assert [c["status"] for c in d["cards"]] == ["saved", "saved"]
    assert [c["bin"] for c in d["cards"]] == [2, 2] and d["cards"][0]["name"] == "Card 1"
    assert d["counts"]["saved"] == 2 and d["tally"] == [{"bin": 2, "label": "$1 - $10", "cards": 2}]
    assert all(c["dropped"] for c in d["cards"])
    assert len(scanner.session) == 2 and scanner.session[0]["bin"] == 2     # in the collection


class NoScryfall:
    """A scanner that is online, with a Scryfall that says nothing (live.Live's part a run asks)."""

    def prefetch(self, card_id): pass
    def card_json(self, card_id): return None
    def prices(self, card_id): return None
    def priced_at(self, card_id): return None
    def finishes(self, card_id): return None
    def language(self, card_id): return None
    def ready(self, card_id): return True


@pytest.fixture
def stores(monkeypatch, data):
    """Fake stores for a sort run that asks them (price_now.py): Card 1 is $14.99 at Face to
    Face Games, where the card database's US price makes it $6.21."""
    from mtgscanner import ca_prices, price_now, server_prices
    from test_price_watch import Shopify, f2f
    monkeypatch.setattr(config, "VAULT_PRICES", data / "vault_prices.json")
    monkeypatch.setattr(config, "SORT_PRICE_SECONDS", 3.0)
    monkeypatch.delenv("MTG_MACHINE_URL", raising=False)
    server_prices.forget()
    shops = Shopify(time.time, f2f=[f2f("Card 1", "1", "Test Set", "TST", 14.99)])
    monkeypatch.setattr(price_now, "new_shop", lambda **kw: ca_prices.Shop(
        get=shops.page, post=shops, pause=0, tries=1, timeout=4, limit=2, cooldown=300, api_only=True))
    yield shops
    server_prices.forget()


def test_sort_run_asks_the_stores_about_a_card_nobody_has_a_price_for(watched, quick_sort, db, stores):
    """A card sorted for the first time went into its bin by Scryfall's US price in Canadian
    dollars ($6.21: bin 2). Face to Face Games sells it at $14.99: bin 3, and saved at that."""
    client, scanner, machine, cams = watched
    scanner.live = NoScryfall()
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert [(c["bin"], c["price"]) for c in d["cards"]] == [(3, 14.99), (3, 14.99)], d
    assert d["cards"][0]["price_check"] == "asked" and d["cards"][1]["price_check"] == "today"
    assert d["value"] == 29.98
    assert scanner.session[0]["price"] == 14.99 and "Face to Face Games" in scanner.session[0]["price_source"]
    assert stores.calls == [("f2f", "one")] and not stores.old       # the second copy wasn't asked about again


def test_sort_run_goes_by_the_sites_price_without_asking_the_stores(watched, quick_sort, db, stores):
    """On the sorter's Pi: the site has this card at $0.75 (bin 1). Sort only, as Nic runs it."""
    from mtgscanner import exact, server_prices
    client, scanner, machine, cams = watched
    scanner.live = NoScryfall()
    server_prices.take({"rules": exact.RULES, "none": [],
                        "printings": {"Card 1|TST|1|0": [0.75, 1, "Face to Face Games", "2026-12-29"]}})
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    client.post("/api/machine/sort/only", json={"on": True})
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert [(c["bin"], c["price"], c["price_check"]) for c in d["cards"]] == [(1, 0.75, "site")], d
    assert d["save"] is False and len(scanner.session) == 0 and stores.calls == []


def test_sort_run_carries_on_when_the_stores_dont_answer(watched, quick_sort, db, stores):
    from mtgscanner import ca_prices
    client, scanner, machine, cams = watched
    scanner.live = NoScryfall()
    stores.down.add(ca_prices.STORES["f2f"][1])
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert d["done"] == "did the 2 cards asked for", d
    assert [(c["bin"], c["price"], c["price_check"]) for c in d["cards"]] == [(2, 6.21, "late"), (2, 6.21, "late")]
    assert len(stores.calls) == 1                    # asked once, not again for the next copy


def test_sort_run_pulls_wanted_cards_into_their_bin(watched, quick_sort, db):
    """Nic (2026-11-08): put the cards a deck needs into a bin of their own. The rules come
    with the start (as the server sends them); one copy is wanted, so the second Card 1
    goes by its price again."""
    from mtgscanner import sort_rules
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))     # Card 1, $4.50 -> bin 2 by price
    rules = {**sort_rules.default_rules(), "wanted": {"on": True, "bin": 3, "only": False, "text": "1 Card 1"}}
    r = client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8, "rules": rules})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert [c["bin"] for c in d["cards"]] == [3, 2], d
    assert d["cards"][0]["wanted"] and d["cards"][0]["bin_label"] == "Wanted cards"
    assert "wanted" not in d["cards"][1]
    assert d["wanted"] == {"bin": 3, "cards": 1, "source": "", "found": 1, "pulled": ["Card 1"]}
    assert not sort_rules.is_custom()              # the rules sent weren't saved on the Pi


def test_sort_run_puts_a_card_it_cannot_read_in_the_fallback_bin(watched, quick_sort, monkeypatch, db):
    monkeypatch.setattr(config, "SORT_DROP_UNREAD", True)      # the old way: no waiting
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.4)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 0.1)
    monkeypatch.setattr(config, "SORT_FALLBACK_BIN", 3)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    # a card recognized before the feed (the last one dropped, or the next one hanging
    # out of the slot at the top of the picture) doesn't count as this card
    stale = Track(1, 1, np.array([[40, 240], [260, 240], [260, 290], [40, 290]], float))
    stale.card, stale.status, stale.checked_time = db.get_card("id1"), "locked", time.monotonic() - 1
    top = Track(2, 2, np.array([[40, 10], [260, 10], [260, 60], [40, 60]], float))
    top.card, top.status, top.checked_time = db.get_card("id2"), "locked", time.monotonic() + 100
    unread = Track(3, 3, np.array([[40, 240], [260, 240], [260, 290], [40, 290]], float))
    unread.status, unread.checked_time = "unknown", time.monotonic() + 100      # no match yet: keep waiting
    scanner.tracks.extend([stale, top, unread])

    class Sticky:   # the scanner keeps re-planting the stale tracks, as it would carry on a track
        def __init__(self):
            self.running = True
            threading.Thread(target=self.loop, daemon=True).start()

        def loop(self):
            while self.running:
                with scanner.lock:
                    if not scanner.tracks:
                        for t in (stale, top, unread):
                            t.checked_time = time.monotonic() + 100
                        scanner.tracks.extend([stale, top, unread])
                time.sleep(0.02)
    cams.append(Sticky())
    scanner.frame_size = (300, 400)
    class Bars:   # the light bars: dimmed for the second look, then put back
        settings = {"brightness": 30}
        changes = []

        def update(self, raw):
            self.settings = self.settings | raw
            self.changes.append(raw["brightness"])
    scanner.lights = Bars()
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    d = wait_sort(client)
    assert d["cards"][0]["status"] == "unknown" and d["cards"][0]["bin"] == 3, d
    assert d["cards"][0]["dimmed"] is True and scanner.lights.changes == [8, 30]
    assert scanner.session == []                                          # not saved


def test_sort_run_does_not_save_an_unsure_guess(watched, quick_sort, db, monkeypatch):
    monkeypatch.setattr(config, "SORT_DROP_UNREAD", True)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id2"), status="unsure"))
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    d = wait_sort(client)
    c = d["cards"][0]
    assert c["status"] == "unsure" and c["name"] == "Card 2" and c["bin"] == config.SORT_FALLBACK_BIN, d
    assert scanner.session == []


def _wait_for(client, test, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = client.get("/api/machine/sort").get_json()
        if test(d):
            return d
        time.sleep(0.05)
    raise AssertionError(d)


def test_an_unread_card_can_be_named_by_hand_and_is_sorted_as_that_card(watched, quick_sort, db, monkeypatch):
    """Nic, 2026-12-17: "if it can't identify the card can I have the option to manually
    put the name in to register it". The waiting card takes the typed name, and is saved
    and binned like a card that was read."""
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.3)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 5)
    monkeypatch.setattr(config, "SORT_READ_NAMES", False)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id2"), status="unsure"))
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    _wait_for(client, lambda d: d.get("waiting"))
    r = client.post("/api/machine/sort/decide", json={"action": "name", "name": "Black Lotus"})
    assert r.status_code == 400 and "No card is called" in r.get_json()["error"]
    assert client.post("/api/machine/sort/decide", json={"action": "name", "name": " "}).status_code == 400
    assert client.get("/api/machine/sort").get_json()["waiting"]              # still waiting
    r = client.post("/api/machine/sort/decide", json={"action": "name", "name": "card 1"})
    assert r.status_code == 200 and r.get_json()["named"] == "Card 1"
    d = wait_sort(client)
    c = d["cards"][0]
    assert (c["status"], c["name"], c["by_hand"], c["bin"]) == ("saved", "Card 1", "named", 2), d
    assert [s["name"] for s in scanner.session] == ["Card 1"]


def test_sort_run_keeps_an_unread_card_on_the_bed_until_you_choose(watched, quick_sort, db, monkeypatch):
    """Nic: the pins only fall when the card is recognized. An unsure card waits with the
    pins up; Look again reads it afresh, and the unread bin drops it."""
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.3)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 5)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    reader = FakeRecognizer(scanner, db.get_card("id2"), status="unsure")
    cams.append(reader)
    pins = config.SERVOS["pins"]
    assert client.post("/api/machine/sort/decide", json={"action": "retry"}).status_code == 400   # nothing waits
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    d = _wait_for(client, lambda d: d.get("waiting"))
    assert d["running"] and "not recognized" in d["waiting"]["message"]
    time.sleep(0.3)
    assert machine.angles.get(pins[0]) == pins[1]["up"]          # still holding it
    assert client.post("/api/machine/sort/decide", json={"action": "jump"}).status_code == 400
    first = d["waiting"]["since"]
    client.post("/api/machine/sort/decide", json={"action": "retry"})
    _wait_for(client, lambda d: d.get("waiting") and d["waiting"]["since"] > first)   # looked again, still unsure
    client.post("/api/machine/sort/decide", json={"action": "fallback"})
    d = wait_sort(client)
    c = d["cards"][0]
    assert c["bin"] == config.SORT_FALLBACK_BIN and c["by_hand"] == "unread bin" and c["retries"] == 1, d
    assert scanner.session == []                                   # an unsure guess isn't saved


def test_sort_run_carries_on_when_the_waiting_card_is_read_after_all(watched, quick_sort, db, monkeypatch):
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.3)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 5)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    reader = FakeRecognizer(scanner, db.get_card("id1"), status="unsure")
    cams.append(reader)
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    _wait_for(client, lambda d: d.get("waiting"))
    with scanner.lock:                           # Nic turned the card the right way: read now
        reader.status = "locked"
        for t in scanner.tracks:
            t.status, t.checked_time = "locked", time.monotonic()
    d = wait_sort(client)
    assert d["cards"][0]["status"] == "saved" and d["cards"][0]["bin"] == 2, d
    assert d["waiting"] is None


def test_sort_run_stop_while_a_card_waits_leaves_it_on_the_bed(watched, quick_sort, db, monkeypatch):
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.3)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, None, status="unknown"))
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    _wait_for(client, lambda d: d.get("waiting"))
    client.post("/api/machine/sort/decide", json={"action": "stop"})
    d = wait_sort(client)
    assert "unread card on the bed" in d["done"] and d["cards"][0]["bin"] is None, d
    pins = config.SERVOS["pins"]
    assert machine.angles.get(pins[0]) == pins[1]["up"]


class FakeFullSensors:
    """Bin-full sensors whose pins the test sets: a pin in `low` sees cards."""

    def __init__(self, data_dir, low=()):
        from mtgscanner.bin_sensors import BinSensors
        self.low = set(low)
        outer = self

        class Pin:
            def __init__(self, pin):
                self.pin = pin

            @property
            def is_active(self):
                return self.pin in outer.low
        self.sensors = BinSensors(make_input=Pin)
        self.sensors.set_fitted("full", True)


def _full_bin_run(watched, db, monkeypatch, low):
    from mtgscanner import bin_sensors
    monkeypatch.setattr(config, "BIN_FULL_SAMPLE_GAP", 0.0)
    client, scanner, machine, cams = watched
    fake = FakeFullSensors(config.DATA_DIR, low)
    monkeypatch.setattr(bin_sensors, "_shared", fake.sensors)
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))     # Card 1, $4.50 -> bin 2
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    return client, machine, fake


def test_sort_run_waits_with_the_card_on_the_bed_while_its_bin_is_full(watched, quick_sort, db, monkeypatch):
    """Mk2's bin-full sensors: no card drops into a full bin. It waits, Carry on checks the
    sensor again, and once the bin is emptied the card drops where the rules said."""
    pin2 = config.BIN_FULL_PINS[2]
    client, machine, fake = _full_bin_run(watched, db, monkeypatch, {pin2})
    d = _wait_for(client, lambda d: d.get("waiting"))
    assert d["waiting"]["kind"] == "full" and d["waiting"]["bin"] == 2 and "Bin 2 is full" in d["waiting"]["message"]
    assert d["full"] == [2] and "sensor" in d["warning"]
    pins = config.SERVOS["pins"]
    time.sleep(0.3)
    assert machine.angles.get(pins[0]) == pins[1]["up"]          # still holding the card
    first = d["waiting"]["since"]
    client.post("/api/machine/sort/decide", json={"action": "retry"})     # not emptied yet
    d = _wait_for(client, lambda d: d.get("waiting") and d["waiting"]["since"] > first)
    assert "still looks full" in d["waiting"]["message"]
    fake.low.clear()                                               # emptied
    client.post("/api/machine/sort/decide", json={"action": "retry"})
    d = wait_sort(client)
    c = d["cards"][0]
    assert c["bin"] == 2 and c["dropped"] and c["waited_full"] == 2 and c["status"] == "saved", d


def test_a_card_for_a_full_bin_can_go_to_the_unread_bin(watched, quick_sort, db, monkeypatch):
    client, machine, fake = _full_bin_run(watched, db, monkeypatch, {config.BIN_FULL_PINS[2]})
    _wait_for(client, lambda d: d.get("waiting"))
    client.post("/api/machine/sort/decide", json={"action": "fallback"})
    d = wait_sort(client)
    c = d["cards"][0]
    assert c["bin"] == config.SORT_FALLBACK_BIN != 2 and c["by_hand"].startswith("unread bin") and c["dropped"], d


def test_a_card_falling_past_a_sensor_is_not_a_full_bin(data):
    from mtgscanner.bin_sensors import BinSensors
    reads = iter([True, True, False, True, True])

    class Pin:
        def __init__(self, pin):
            pass

        @property
        def is_active(self):
            return next(reads)
    sensors = BinSensors(make_input=Pin)
    assert sensors.is_full(1) is None                   # not wired yet: no answer
    sensors.set_fitted("full", True)
    assert sensors.is_full(1, gap=0) is False           # one clear read in the middle
    assert sensors.is_full(9) is None                   # no such bin


def test_sort_run_warns_when_a_bin_is_filling_up(watched, quick_sort, db, monkeypatch):
    monkeypatch.setattr(config, "SORT_BIN_WARN", 2)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8})
    d = wait_sort(client)
    assert d["full"] == [2] and "Bin 2" in d["warning"], d
    door = config.SERVOS["door_l"]
    assert machine.angles.get(door[0]) == door[1]["closed"]     # the doors are told "closed" again each card


def test_sort_run_stops_when_the_hopper_is_empty(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    client.post("/api/machine/sort", json={"speed": 0.8, "max_cards": 0})
    d = wait_sort(client)
    assert "hopper is empty" in d["done"] and d["counts"]["none"] == 2, d
    assert client.post("/api/machine/sort/stop", json={}).get_json()["running"] is False


def test_sort_run_stops_when_a_card_is_held_in_the_slot(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, stuck=True))
    client.post("/api/machine/sort", json={"speed": 0.8, "max_cards": 0})
    d = wait_sort(client)
    assert "gate" in d["done"] and d["cards"][-1]["status"] == "stuck" and d["cards"][-1]["bin"] is None, d


def test_sort_run_stops_when_two_cards_come_out_together(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))

    def second():   # a second card next to the first, as a stacked pair looks to the scanner
        t = Track(999, 2, np.array([[40, 185], [260, 185], [260, 235], [40, 235]], float))
        t.card, t.status, t.checked_time, t.streak_key = db.get_card("id2"), "locked", time.monotonic(), "id2"
        return t
    # Both cards appear in one go: added a moment apart, the run could read the first one
    # alone in between and save it (seen once on CI, 2026-11-30).
    cams.append(FakeRecognizer(scanner, db.get_card("id1"), also=second))
    client.post("/api/machine/sort", json={"max_cards": 3, "speed": 0.8})
    d = wait_sort(client)
    assert "two cards came out together" in d["done"], d
    assert d["cards"][-1]["status"] == "double" and d["cards"][-1]["bin"] is None
    pins = config.SERVOS["pins"]
    assert machine.angles.get(pins[0]) == pins[1]["up"]      # nothing was dropped
    assert scanner.session == []


def test_feed_waits_until_the_pins_are_all_the_way_up(machine, monkeypatch):
    monkeypatch.setattr(config, "FEED_PINS_UP_SECONDS", 0.6)
    slept = []
    monkeypatch.setattr(__import__("mtgscanner.machine", fromlist=["time"]).time,
                        "sleep", lambda s: slept.append(s))
    machine.move("pins", "down")
    waited = machine.pins_up()                      # just sent up: wait for the bar to rise
    assert 0.5 < waited <= 0.6 and len(slept) == 1 and abs(slept[0] - waited) < 0.01
    slept.clear()
    machine.pins_up_at -= 1.0                       # up long enough already
    assert machine.pins_up() == 0.0 and slept == []
    machine.move("pins", "up")                      # sent up again while up: no new wait
    assert machine.pins_up() == 0.0


def test_a_small_outline_inside_a_card_is_not_a_double_feed():
    """A borderless card's art box found as a second "card" must not stop the run; two
    card-sized outlines apart still do."""
    from mtgscanner.sort_run import SortRun
    from mtgscanner.tracking import Track

    def quad(cx, cy, s):
        w, h = s * 63 / 88, s
        return np.float32([[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2],
                           [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2]])
    card = Track(id=1, number=1, corners=quad(500, 1000, 600))
    art = Track(id=2, number=2, corners=quad(500, 880, 300))
    assert not SortRun._apart([card, art])
    other = Track(id=3, number=3, corners=quad(500, 1250, 590))
    assert SortRun._apart([card, other])


def test_two_unread_outlines_on_the_mault_module_are_not_two_cards(monkeypatch):
    """The Mault module is one card wide. A black-bordered card on the black bed gave two
    crooked outlines nothing was read from, and the run stopped with "two cards came out
    together" (Zombie Goliath, 2026-12-15). Two different cards read apart still stop it."""
    from types import SimpleNamespace
    from mtgscanner.sort_run import SortRun
    from mtgscanner.tracking import Track

    def quad(cx, cy, s):
        w, h = s * 63 / 88, s
        return np.float32([[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2],
                           [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2]])
    run = SortRun(None, None, None)
    monkeypatch.setattr(run, "_mault", lambda: True)
    a = Track(id=1, number=1, corners=quad(500, 700, 600))
    b = Track(id=2, number=2, corners=quad(560, 1100, 600))
    assert SortRun._apart([a, b])                              # apart, as before...
    assert not run._apart(run._double_candidates([a, b]))     # ...but nothing read: one card
    a.card, a.status = SimpleNamespace(id="x"), "locked"
    assert not run._apart(run._double_candidates([a, b]))     # one read, one piece: one card
    b.card, b.status = SimpleNamespace(id="x"), "unsure"
    assert not run._apart(run._double_candidates([a, b]))     # the same card read twice
    b.card = SimpleNamespace(id="y")
    assert run._apart(run._double_candidates([a, b]))         # two different cards: stop
    monkeypatch.setattr(run, "_mault", lambda: False)
    b.card, b.status = None, "unknown"
    assert run._double_candidates([a, b]) == [a, b]           # other machines: as before


def test_dimmed_bars_come_back_when_a_double_feed_stops_the_look(monkeypatch):
    """A double feed found during the foil second look must not leave the bars dimmed
    (the camera crawled at 4 fps and looked frozen, 2026-11-08)."""
    import threading
    from types import SimpleNamespace
    from mtgscanner.sort_run import SortRun, DoubleFeed
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 0.0)
    monkeypatch.setattr(config, "SORT_FOIL_BRIGHTNESS", 8)

    class Lights:
        settings = {"brightness": 60}
        def update(self, raw):
            self.settings = {**self.settings, **raw}
    scanner = SimpleNamespace(lock=threading.Lock(), lights=Lights())
    run = SortRun(None, scanner, None)
    def read(card, fed_at):
        assert scanner.lights.settings["brightness"] == 8     # dimmed for the second look
        raise DoubleFeed("two cards")
    monkeypatch.setattr(run, "_read", read)
    with pytest.raises(DoubleFeed):
        run._look({"fed_at": 0.0})
    assert scanner.lights.settings["brightness"] == 60


def test_a_card_left_half_out_of_the_slot_does_not_count_as_still_on_the_bed():
    """After an empty feed a card stuck about a fifth out of the slot, over the top of the
    bed. The drop check then saw the top of the view changed and stopped 3 runs with
    "still on the bed" on an empty bed (2026-11-08): it starts below the slot now."""
    from mtgscanner.feed_watch import changed_share
    empty = np.full((200, 120), 90, np.uint8)
    now = empty.copy()
    now[10:40, 20:100] = 230                      # the card sticking out of the slot
    zone = config.SORT_CHECK_ZONE
    assert changed_share(empty, now, zone) < config.SORT_GONE_SHARE
    on_bed = empty.copy()
    on_bed[50:150, 20:100] = 230                  # a card really left at the bar
    assert changed_share(empty, on_bed, zone) > config.SORT_GONE_SHARE


def test_the_camera_gets_a_moment_after_the_bars_come_back(monkeypatch):
    """The drop check compares the bed with the bright picture from before the feed; a
    picture taken while the camera was still exposed for the dimmed bars stopped a run with
    "still on the bed" on an empty bed (left_share 0.134, 2026-11-08)."""
    import threading
    from types import SimpleNamespace
    from mtgscanner import sort_run
    from mtgscanner.sort_run import SortRun
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 0.0)
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.05)
    monkeypatch.setattr(config, "SORT_LIGHTS_SETTLE", 0.7)

    class Lights:
        settings = {"brightness": 100}
        def update(self, raw):
            self.settings = {**self.settings, **raw}
    scanner = SimpleNamespace(lock=threading.Lock(), lights=Lights())
    run = SortRun(None, scanner, None)
    monkeypatch.setattr(run, "_read", lambda card, fed_at: None)
    slept = []
    real_sleep = time.sleep
    monkeypatch.setattr(sort_run.time, "sleep", lambda s: slept.append(s) or real_sleep(min(s, 0.01)))
    run._look({"fed_at": 0.0})
    assert scanner.lights.settings["brightness"] == 100 and slept[-1] == 0.7


def test_sort_one_pushes_again_at_full_power_when_nothing_came(watched, quick_sort, monkeypatch):
    """Nic, 2026-11-08: "the motor can't put the card out all the time" (the gate a hair
    low held it part way). A feed that brings nothing gets one more push at
    FEED_RETRY_SPEED before it counts as empty."""
    monkeypatch.setattr(config, "FEED_MAX_SECONDS", 0.3)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=20, card_stays=False))   # needs more than one push
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "landed" and out["retried"] == "none", out
    speeds = [c for c in machine._motor.calls if c[0] == "forward"]
    assert speeds and speeds[-1][1] == pytest.approx(config.FEED_RETRY_SPEED)


def test_feed_gives_the_pins_a_full_second_to_rise():
    """Nic (2026-11-09): "sometimes the feeder feeds the cards before the pins are fully
    up". The stop pins share the 5 V supply with the motor, so they get a full second."""
    assert config.FEED_PINS_UP_SECONDS >= 1.0


# --- One thing drives the machine at a time; errors say what happened -----------------

def test_buttons_that_move_the_machine_wait_while_a_sort_run_drives_it(watched, quick_sort, db, monkeypatch):
    """A card waiting on the bed during a run: Timed push, Home, a Bin drop or the tuning
    run used to move the machine under the run (a second card fed onto the waiting one)."""
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.3)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, None, status="unknown"))
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    _wait_for(client, lambda d: d.get("waiting"))
    pins = config.SERVOS["pins"]
    forward = sum(1 for c in machine._motor.calls if c[0] == "forward")
    for path, body in (("/api/machine/feed", {"seconds": 0.5, "speed": 0.5}),
                       ("/api/machine/move", {"part": "pins", "position": "down"}),
                       ("/api/machine/move", {"channel": pins[0], "angle": 30}),
                       ("/api/machine/home", {}), ("/api/machine/drop", {"bin": 2}),
                       ("/api/machine/feed_one", {}), ("/api/machine/sort_one", {"bin": 1}),
                       ("/api/machine/test", {}), ("/api/machine/tune", {"cycles": 1})):
        r = client.post(path, json=body)
        assert r.status_code == 409, (path, r.get_json())
        assert "wait for it to stop" in r.get_json()["error"] and "sort run" in r.get_json()["error"]
    assert sum(1 for c in machine._motor.calls if c[0] == "forward") == forward    # the motor stayed off
    assert machine.angles.get(pins[0]) == pins[1]["up"]                            # the pins stayed up
    assert client.get("/api/machine/tune").get_json()["running"] is False
    # Relax all (a jammed servo must be able to let go) and Stop still work
    assert client.post("/api/machine/relax", json={}).status_code == 200
    assert client.post("/api/machine/stop", json={}).status_code == 200
    client.post("/api/machine/sort/decide", json={"action": "stop"})
    wait_sort(client)
    assert machine.run is None
    assert client.post("/api/machine/move", json={"part": "pins", "position": "up"}).status_code == 200


def test_a_run_cannot_start_while_something_else_drives_the_machine(watched):
    from mtgscanner.machine import claim, release
    client, scanner, machine, cams = watched
    claim(machine, "one-card feed")             # as while Feed one card is running
    try:
        r = client.post("/api/machine/sort", json={"max_cards": 1})
        assert r.status_code == 409 and "one-card feed" in r.get_json()["error"]
        assert client.post("/api/machine/tune", json={"cycles": 1}).status_code == 409
        assert client.get("/api/machine/sort").get_json()["running"] is False
    finally:
        release(machine, "one-card feed")
    assert machine.run is None


def test_a_run_that_cannot_start_the_servos_says_error_not_finished(watched, quick_sort):
    """No servo board (or an I2C error): the run used to end as "Done: finished. 0 cards"."""
    client, scanner, machine, cams = watched

    def no_board(*a, **k):
        raise RuntimeError("Servo board not found")
    machine.home = no_board
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    d = wait_sort(client)
    assert d["done"].startswith("error:") and "Servo board not found" in d["done"], d
    assert machine.run is None and machine._motor.calls[-1] == ("stop",)

    def lost(*a, **k):
        raise OSError(121, "Remote I/O error")
    machine.home = lost
    client.post("/api/machine/tune", json={"cycles": 1})
    d = wait_tune(client)
    assert d["done"].startswith("error:") and "Remote I/O" in d["done"], d
    assert machine.run is None
    assert client.post("/api/machine/sort", json={"max_cards": 1}).status_code == 200   # free again
    wait_sort(client)


def test_unread_cards_never_drop_into_the_wanted_only_bin():
    """Wanted cards in bin 1 with "Only wanted cards in that bin", anything else bin 0 (no
    tray: it falls to SORT_FALLBACK_BIN, bin 1): unread cards go where bin 1's others go."""
    from mtgscanner import sort_rules
    from mtgscanner.sort_run import SortRun
    rules = sort_rules.clean({**sort_rules.default_rules(), "fallback": 0,
                              "wanted": {"on": True, "bin": 1, "only": True, "others": 2, "text": "1 Card 1"}})
    assert config.SORT_FALLBACK_BIN == 1
    assert SortRun.unread_tray(rules) == 2
    assert SortRun.tray_for(rules, 0) == 2 and SortRun.tray_for(rules, 3) == 3
    plain = sort_rules.clean({**sort_rules.default_rules(), "fallback": 0})
    assert SortRun.unread_tray(plain) == config.SORT_FALLBACK_BIN     # no wanted list: as before


def test_unread_bin_press_skips_the_wanted_only_bin(watched, quick_sort, db, monkeypatch):
    from mtgscanner import sort_rules
    monkeypatch.setattr(config, "SORT_DROP_UNREAD", True)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id2"), status="unsure"))
    rules = {**sort_rules.default_rules(), "fallback": 0,
             "wanted": {"on": True, "bin": 1, "only": True, "others": 2, "text": "1 Card 1"}}
    client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "rules": rules})
    d = wait_sort(client)
    assert d["cards"][0]["status"] == "unsure" and d["cards"][0]["bin"] == 2, d


def test_bins_page_says_which_bins_have_a_tray(client):
    from mtgscanner import sort_rules
    d = client.get("/api/bins").get_json()
    assert d["trays"] == sorted(config.SORT_BINS) and 0 not in d["trays"]
    assert d["fallback_tray"] == config.SORT_FALLBACK_BIN
    d = client.post("/api/bins/preview", json={**sort_rules.default_rules(), "fallback": 0, "wanted": {
        "on": True, "bin": 1, "only": True, "others": 3, "text": "1 Card 1"}}).get_json()
    assert d["fallback_tray"] == 3


def test_a_lost_servo_board_gives_a_readable_answer(client, machine):
    """An I2C error used to give an HTML error page, so the Machine page showed nothing."""
    class Broken:
        @property
        def angle(self): return None
        @angle.setter
        def angle(self, v): raise OSError(121, "Remote I/O error")
    machine._kit.servo[config.SERVOS["pins"][0]] = Broken()
    for path, body in (("/api/machine/move", {"part": "pins", "position": "down"}),):
        r = client.post(path, json=body)
        assert r.status_code == 503 and r.is_json, r.data[:200]
        assert "servo board" in r.get_json()["error"]     # the raw error goes to the log only
    machine._kit = FakeKit()
    machine._kit.servo[config.SERVOS["pins"][0]] = Broken()
    r = client.post("/api/machine/home", json={})
    assert r.status_code == 503 and "servo board" in r.get_json()["error"]
    assert machine.run is None                  # the Home press let go of the machine


# --- Sorter Mk2 ----------------------------------------------------------------------

@pytest.fixture
def mk2(client, machine, monkeypatch):
    monkeypatch.setattr(config, "MK2_STOP_SECONDS", 0.7)
    monkeypatch.setattr(config, "MK2_DOORS_SECONDS", 0.05)
    monkeypatch.setattr(config, "MK2_PUSH_HOLD", 0.01)
    monkeypatch.setattr(config, "MK2_PUSH_SPEED", 2000)
    state = client.post("/api/machine/save", json={"model": "mk2"}).get_json()
    assert state["model"] == "mk2", state
    return state


def test_mk2_has_its_own_five_servos(client, mk2):
    assert {p: v["channel"] for p, v in mk2["parts"].items()} == {
        "stop": 0, "push1": 1, "door_f": 2, "door_b": 3, "push2": 4}
    assert mk2["bins"] == [1, 2, 3, 4]
    assert mk2["home_at_startup"] is False      # its angles start as guesses


def test_each_machine_keeps_its_own_saved_angles(client, machine, mk2):
    client.post("/api/machine/save", json={"part": "stop", "position": "down", "angle": 112})
    assert client.post("/api/machine/save", json={"part": "pins", "position": "down", "angle": 100}).status_code == 400
    back = client.post("/api/machine/save", json={"model": "mk1"}).get_json()
    assert back["parts"]["pins"]["positions"] == config.SERVOS["pins"][1]
    again = client.post("/api/machine/save", json={"model": "mk2"}).get_json()
    assert again["parts"]["stop"]["positions"]["down"] == 112
    assert client.post("/api/machine/save", json={"model": "mk3"}).status_code == 400


def test_switching_machines_lets_every_servo_go(client, machine):
    client.post("/api/machine/move", json={"channel": 0, "angle": 120})
    client.post("/api/machine/save", json={"model": "mk2"})
    assert machine._kit.servo[0].angle is None


def test_mk2_home_raises_the_stop_bar_shuts_the_doors_and_centres_the_pushers(client, logged, mk2):
    assert client.post("/api/machine/home", json={}).status_code == 200
    homed = [ch for ch in range(5) if logged.angles.get(ch) is not None]
    assert homed == [0, 1, 2, 3, 4]
    parts = config.SERVOS_MK2
    assert logged.angles[parts["stop"][0]] == parts["stop"][1]["up"]
    assert logged.angles[parts["door_f"][0]] == parts["door_f"][1]["closed"]


def test_mk2_stop_bar_goes_up_before_any_pusher_moves(client, machine, mk2):
    """Down, the stop bar rests on the pushers: a pusher move (test button, slider, Home)
    sends the stop bar up first."""
    stop_ch, stop = config.SERVOS_MK2["stop"]
    push_ch, push = config.SERVOS_MK2["push1"]
    sent = []
    real = machine.set_angle
    machine.set_angle = lambda ch, a: real(ch, a) or sent.append((ch, a))    # in the order they finish
    client.post("/api/machine/move", json={"part": "stop", "position": "down"})
    assert machine.angles[stop_ch] == stop["down"]
    sent.clear()
    assert client.post("/api/machine/move", json={"part": "push1", "position": "left"}).status_code == 200
    assert machine.angles[stop_ch] == stop["up"] and machine.angles[push_ch] == push["left"]
    order = [ch for ch, _ in sent]
    assert order.index(stop_ch) < order.index(push_ch)
    # with the stop bar already up, a pusher move doesn't touch it
    sent.clear()
    client.post("/api/machine/move", json={"channel": push_ch, "angle": push["right"]})
    assert stop_ch not in [ch for ch, _ in sent]


def test_mk2_side_bin_drops_the_stop_bar_raises_it_then_pushes(client, logged, mk2):
    r = client.post("/api/machine/drop", json={"bin": 2})
    assert r.status_code == 200, r.get_json()
    m = moves(logged)
    down, up = m.index(("stop", "down")), m.index(("stop", "up"))
    assert down < up
    assert ("door_f", "open") not in m
    ch, pos = config.SERVOS_MK2["push1"]
    assert logged.angles[ch] == pos["centre"]          # pushed and back
    assert logged._kit.servo[ch].angle in (None, pos["centre"])


def test_mk2_drop_shuts_the_doors_before_the_card_comes_down(client, logged, mk2):
    # Nic, 2026-11-24: the doors had let go (hold limit), hung loose, and a bin 1 card fell
    # straight through to level 2. Every drop shuts both doors before the stop bar drops.
    for bin_no in (1, 3):
        logged._moves.clear()
        client.post("/api/machine/drop", json={"bin": bin_no})
        m = moves(logged)
        down = m.index(("stop", "down"))
        assert ("door_f", "closed") in m[:down] and ("door_b", "closed") in m[:down]


def test_mk2_level_2_bin_opens_both_doors_after_the_stop_bar_is_back_up(client, logged, mk2):
    client.post("/api/machine/drop", json={"bin": 3})
    m = moves(logged)
    assert m.index(("stop", "up")) < m.index(("door_f", "open"))
    opened = m.index(("door_b", "open"))
    shut = m.index(("door_f", "closed"), opened)                       # shut again after opening
    assert ("stop", "up") in m[shut - 3:]


def test_mk2_pusher_sweeps_steadily_to_the_side_and_back(machine, mk2, monkeypatch):
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a: (sent.append((ch, a)), real(ch, a)))
    machine._push(machine.servos()["push2"], "right")
    angles = [a for ch, a in sent if ch == 4]
    centre, right = config.SERVOS_MK2["push2"][1]["centre"], config.SERVOS_MK2["push2"][1]["right"]
    assert len(angles) > 10 and max(angles) == right and angles[-1] == centre
    assert all(abs(b - a) <= 4.01 for a, b in zip(angles, angles[1:]))


def test_mk2_pusher_glides_starting_and_stopping_gently(machine, mk2, monkeypatch):
    # Nic, 2026-11-26: "they moved so clunky". Small, even-timed steps that are smallest at
    # the start and the end, and the move still ends exactly on the saved angle.
    monkeypatch.setattr(config, "MK2_PUSH_SPEED", 4000)
    sent = []
    monkeypatch.setattr(machine, "set_angle", lambda ch, a: sent.append(a))
    machine._sweep(1, 60.0, 150.0)
    jumps = [b - a for a, b in zip([60.0] + sent, sent)]
    assert sent[-1] == 150.0 and len(sent) >= 90
    assert max(jumps) <= 1.61 and min(jumps) >= 0
    assert jumps[0] < jumps[len(jumps) // 2] and jumps[-1] < jumps[len(jumps) // 2]


def test_mk2_pushers_move_slowly_by_default():
    # Nic, 2026-11-24: slow pushers so a card doesn't jam (it was 130 degrees a second).
    assert config.MK2_PUSH_SPEED <= 60 and config.MK2_PUSH_STEP <= 2


def test_mk2_pusher_buttons_sweep_slowly_instead_of_jumping(client, machine, mk2, monkeypatch):
    monkeypatch.setattr(config, "MK2_PUSH_SPEED", 400)
    monkeypatch.setattr(config, "FEED_PINS_UP_SECONDS", 0.01)
    client.post("/api/machine/move", json={"part": "push1", "position": "centre"})
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a: (real(ch, a), sent.append((ch, a)))[0])
    started = time.monotonic()
    assert client.post("/api/machine/move", json={"part": "push1", "position": "left"}).status_code == 200
    took = time.monotonic() - started
    ch, pos = config.SERVOS_MK2["push1"]
    angles = [a for c, a in sent if c == ch]
    assert angles[-1] == pos["left"] and len(angles) >= 10
    assert all(abs(b - a) <= 2.01 for a, b in zip(angles, angles[1:]))
    assert took >= abs(pos["centre"] - pos["left"]) / 400 * 0.9      # it took its time


def test_mk2_first_pusher_move_with_no_known_angle_goes_straight_there(client, machine, mk2, monkeypatch):
    monkeypatch.setattr(config, "FEED_PINS_UP_SECONDS", 0.01)
    assert client.post("/api/machine/move", json={"part": "push2", "position": "right"}).status_code == 200
    ch, pos = config.SERVOS_MK2["push2"]
    assert machine.angles[ch] == pos["right"]


def test_mk2_has_no_bin_5_and_mk1_has_no_bin_4(client, mk2):
    assert client.post("/api/machine/drop", json={"bin": 5}).status_code == 400
    client.post("/api/machine/save", json={"model": "mk1"})
    assert client.post("/api/machine/drop", json={"bin": 4}).status_code == 400


def test_mk2_sort_one_feeds_against_the_stop_bar_and_drops(watched, quick_sort, monkeypatch):
    client, scanner, machine, cams = watched
    monkeypatch.setattr(config, "MK2_DOORS_SECONDS", 0.05)
    monkeypatch.setattr(config, "MK2_PUSH_HOLD", 0.01)
    monkeypatch.setattr(config, "MK2_PUSH_SPEED", 2000)
    client.post("/api/machine/save", json={"model": "mk2"})
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    out = client.post("/api/machine/sort_one", json={"bin": 4}).get_json()
    assert out["result"] == "landed" and out["bin"] == 4, out
    assert out["dropped"] is True


def test_the_tuning_run_does_not_drive_mk2_but_the_sort_run_may(watched):
    client, scanner, machine, cams = watched
    client.post("/api/machine/save", json={"model": "mk2"})
    r = client.post("/api/machine/tune", json={"cycles": 1})
    assert r.status_code >= 400 and "Mk2" in r.get_json()["error"]
    from mtgscanner.machine import claim, release
    claim(machine, "sort run")      # Nic, 2026-11-25: Start sorting on Mk2
    release(machine, "sort run")


def test_a_fresh_install_drives_the_mault_sorter(client, monkeypatch):
    # Nic, 2026-11-24: only the Sorter Mk2 is left, so no "First machine / Sorter Mk2" choice.
    from mtgscanner import config as real_config
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("cfg", pathlib.Path(real_config.__file__))
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.MACHINE_MODEL == "mault"
    monkeypatch.setattr(config, "MACHINE_MODEL", "mault")
    state = client.get("/api/machine").get_json()
    # Nic builds one sorting module first (2026-11-29): module 2's servos show once 2 are picked
    assert fresh.MAULT_MODULES == 1
    assert state["model"] == "mault" and sorted(state["parts"]) == ["m1_door", "m1_paddle", "m1_push"]
    page = client.get("/machine").get_data(as_text=True)
    assert "First machine" not in page and "data-model" not in page


def test_a_fresh_install_drives_the_tilt_flaps(client, monkeypatch):
    # Nic, 2026-12-09: the tilt-flap modules are built, so a fresh install drives the flaps
    from conftest import SHIPPED_MAULT_EJECT
    assert SHIPPED_MAULT_EJECT == "flaps"
    monkeypatch.setattr(config, "MACHINE_MODEL", "mault")
    monkeypatch.setattr(config, "MAULT_EJECT", SHIPPED_MAULT_EJECT)
    state = client.get("/api/machine").get_json()
    assert state["eject"] == "flaps"
    assert sorted(state["parts"]) == ["m1_door", "m1_flapA", "m1_flapB"]
    assert state["parts"]["m1_flapA"]["channel"] == 2 and state["parts"]["m1_flapB"]["channel"] == 1


def test_reset_keeps_which_machine_it_is(client, mk2):
    client.post("/api/machine/save", json={"part": "stop", "position": "down", "angle": 112})
    state = client.post("/api/machine/reset", json={}).get_json()
    assert state["model"] == "mk2" and state["parts"]["stop"]["positions"]["down"] == 108


class FakeRelay:
    made = []

    def __init__(self, pin, active_high=True, initial_value=False):
        self.pin, self.value = pin, int(initial_value)
        FakeRelay.made.append(self)

    def on(self): self.value = 1
    def off(self): self.value = 0


@pytest.fixture
def fake_gpio(monkeypatch):
    import sys
    import types
    FakeRelay.made = []
    monkeypatch.setitem(sys.modules, "gpiozero", types.SimpleNamespace(OutputDevice=FakeRelay))
    return FakeRelay


def test_mk2_closes_the_power_relay(client, machine, fake_gpio):
    assert machine.power_on() is False and not fake_gpio.made     # the first machine has no relay
    state = client.post("/api/machine/save", json={"model": "mk2"}).get_json()
    assert [r.pin for r in fake_gpio.made] == [config.RELAY_PIN] and fake_gpio.made[0].value == 1
    assert state["relay"] == {"on": True, "error": None}
    assert machine.power_on() is True and len(fake_gpio.made) == 1    # the same pin, not a second one


def test_a_relay_that_cannot_be_switched_says_why(client, machine, monkeypatch):
    import sys
    import types

    def broken(*a, **k):
        raise RuntimeError("pin busy")
    monkeypatch.setitem(sys.modules, "gpiozero", types.SimpleNamespace(OutputDevice=broken))
    state = client.post("/api/machine/save", json={"model": "mk2"}).get_json()
    assert state["relay"]["on"] is False and "pin busy" in state["relay"]["error"]


def test_mk2_sort_run_rests_its_own_parts_and_knows_bin_4(machine, mk2):
    from mtgscanner.sort_run import SortRun
    run = SortRun(None, None, machine)
    assert run._resting()[0] == ("stop", "up")
    assert {p for p, _ in run._resting()} == {"stop", "door_f", "door_b"}
    assert SortRun.real_bin(4, machine.bins()) == 4
    assert SortRun.real_bin(4) == 4                             # with no bins given: this machine's (Mk2)
    assert SortRun.real_bin(4, config.SORT_BINS) == config.SORT_FALLBACK_BIN   # the first machine has no bin 4
    for part, position in run._resting():
        machine.move(part, position)                           # every one is a real Mk2 part


# --- Checks before the drop and the test run (2026-11-24) ---------------------------

def test_sort_one_does_not_drop_a_card_that_went_over_the_stop(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=2, card_stays="over"))
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "over" and out["drop_tries"] == 0, out
    assert "over the stop bar" in out["message"]


def test_sort_one_stops_when_much_more_than_one_card_shows(watched, quick_sort, monkeypatch):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    real = feed_watch.FeedWatcher.bed_check
    monkeypatch.setattr(feed_watch.FeedWatcher, "bed_check",
                        lambda self, e, z: (setattr(self, "_card_shares", [0.01, 0.01, 0.01]), real(self, e, z))[1])
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "crowded" and out["drop_tries"] == 0, out
    assert "more than one" in out["message"]


def test_two_empty_feeds_in_a_row_say_reload(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    client.post("/api/machine/sort_one", json={"bin": 1})
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()
    assert out["result"] == "none" and "Reload the stack" in out["message"], out


def test_test_run_feeds_and_drops_round_the_bins_and_stops_at_a_problem(watched, quick_sort):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=None))
    assert client.post("/api/machine/test_run", json={"count": 3, "bins": [1, 2]}).status_code == 200
    for _ in range(200):
        t = client.get("/api/machine/test_run").get_json()
        if not t["running"]:
            break
        time.sleep(0.05)
    assert t["rows"] and t["rows"][0]["ok"] is False and t["rows"][0]["bin"] == 1
    assert "No card came out" in t["reason"] or "twice" in t["reason"]


def test_sort_one_sorts_a_card_already_on_the_bed_without_feeding(watched, quick_sort):
    """A card that slid out late lies on the bed at the next card's start (2026-11-25)."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=True))
    out = client.post("/api/machine/sort_one", json={"bin": 1}).get_json()   # learns nothing bare: card stays
    assert out["dropped"] is False


def test_a_waiting_card_keeps_its_stop_bar_up(machine, mk2, monkeypatch):
    # The machine lets a servo go 30 s after its last move; a card waiting for a person
    # (unread, or its bin is full) must stay held, so the run sends "stop up" again.
    from mtgscanner.sort_run import SortRun
    run = SortRun(None, None, machine)
    moves = []
    monkeypatch.setattr(machine, "move", lambda part, position: moves.append((part, position)))
    start = time.monotonic()
    run._keep_stop_up(start)
    run._keep_stop_up(start)                       # too soon: not sent twice
    assert moves == [("stop", "up")]
    run._stop_sent -= 11
    run._keep_stop_up(start)
    assert moves == [("stop", "up")] * 2
    run._stop_sent -= 11
    run._keep_stop_up(start - 601)                 # ten minutes on: left alone
    assert len(moves) == 2


# --- Mault sorter ----------------------------------------------------------------------

class FakeContinuous:
    throttle = 0.0
    fraction = 0.5


@pytest.fixture
def mault(client, machine, monkeypatch):
    for name in ("MAULT_SLIDE_SECONDS", "MAULT_PADDLE_SECONDS", "MAULT_PUSH_HOLD", "MAULT_PUSH_SECONDS", "MAULT_STAGGER"):
        monkeypatch.setattr(config, name, 0.01)
    monkeypatch.setattr(config, "MAULT_PUSH_SPEED", 20000)   # glide, but quickly in tests
    machine._kit.continuous_servo = [FakeContinuous() for _ in range(16)]
    monkeypatch.setattr(config, "MAULT_MODULES", 2)   # the whole machine (Nic's test build has 1: see below)
    state = client.post("/api/machine/save", json={"model": "mault"}).get_json()
    assert state["model"] == "mault", state
    return state


def test_mault_has_two_modules_on_the_build_guides_channels(client, mault):
    assert {p: v["channel"] for p, v in mault["parts"].items()} == {
        "m1_door": 0, "m1_paddle": 1, "m1_push": 2, "m2_door": 3, "m2_paddle": 4, "m2_push": 5}
    assert mault["bins"] == [1, 2, 3, 4, 5]
    assert mault["home_at_startup"] is False
    assert mault["feeder"]["ok"] is True          # the feeder is a servo on the same board


@pytest.fixture
def flaps(client, mault, monkeypatch):
    """The tilt-flap modules (2026-12-08), with every wait cut short."""
    for name in ("MAULT_FLAP_UP_SECONDS", "MAULT_FLAP_HOLD", "MAULT_FLAP_DOWN_SECONDS"):
        monkeypatch.setattr(config, name, 0.01)
    state = client.post("/api/machine/save", json={"mault_eject": "flaps"}).get_json()
    assert state["eject"] == "flaps", state
    return state


def test_mault_tilt_flaps_take_the_pusher_and_side_paddle_channels(client, flaps):
    assert {p: v["channel"] for p, v in flaps["parts"].items()} == {
        "m1_door": 0, "m1_flapB": 1, "m1_flapA": 2, "m2_door": 3, "m2_flapB": 4, "m2_flapA": 5}
    assert flaps["parts"]["m1_flapA"]["positions"] == {"down": 90, "up": 159}
    assert flaps["bins"] == [1, 2, 3, 4, 5]
    back = client.post("/api/machine/save", json={"mault_eject": "pusher"}).get_json()
    assert back["eject"] == "pusher" and "m1_push" in back["parts"] and "m1_flapA" not in back["parts"]
    assert client.post("/api/machine/save", json={"mault_eject": "sideways"}).status_code != 200


def test_mault_tilt_flap_positions_save_like_any_other(client, flaps):
    r = client.post("/api/machine/save", json={"part": "m1_flapA", "position": "up", "angle": 150})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["parts"]["m1_flapA"]["positions"]["up"] == 150


def _flap_angles(machine, monkeypatch):
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a, *k, **kw: (sent.append((ch, a)), real(ch, a, *k, **kw))[1])
    return sent


@pytest.mark.parametrize("bin_no,flap,other", [(2, "m1_flapA", "m1_flapB"), (1, "m1_flapB", "m1_flapA")])
def test_mault_tilt_flap_lifts_slowly_and_comes_back_down(client, machine, flaps, monkeypatch, bin_no, flap, other):
    sent = _flap_angles(machine, monkeypatch)
    r = client.post("/api/machine/drop", json={"bin": bin_no})
    assert r.status_code == 200, r.get_json()
    ch, pos = flaps["parts"][flap]["channel"], flaps["parts"][flap]["positions"]
    angles = [a for c, a in sent if c == ch]
    assert max(angles) == pytest.approx(max(pos["up"], pos["down"])) and angles[-1] == pytest.approx(pos["down"])
    assert max(abs(b - a) for a, b in zip(angles, angles[1:])) <= 2.5      # glided, never flicked
    still = flaps["parts"][other]
    assert {a for c, a in sent if c == still["channel"]} <= {still["positions"]["down"]}
    assert not [a for c, a in sent if c == flaps["parts"]["m1_door"]["channel"]
                and a == flaps["parts"]["m1_door"]["positions"]["open"]]


def test_mault_tilt_flaps_turn_the_pusher_camera_check_off(client, machine, flaps):
    assert machine.camera_check() == {"on": False, "ref": {}, "trim": {}}


def test_mault_module_2_tilt_flap_bin_lets_the_card_through_module_1_first(client, logged, machine, flaps, monkeypatch):
    sent = _flap_angles(machine, monkeypatch)
    assert client.post("/api/machine/drop", json={"bin": 3}).status_code == 200
    m = moves(logged)
    assert ("m1_door", "open") in m and ("m2_door", "open") not in m
    up = flaps["parts"]["m2_flapB"]["positions"]["up"]
    assert up in [a for c, a in sent if c == flaps["parts"]["m2_flapB"]["channel"]]


def test_mault_module_1_bin_opens_the_paddle_before_the_pusher_and_no_trapdoor(client, logged, mault):
    r = client.post("/api/machine/drop", json={"bin": 2})
    assert r.status_code == 200, r.get_json()
    m = moves(logged)
    assert m.index(("m1_paddle", "open")) < m.index(("m1_push", "right")) < m.index(("m1_push", "centre"))
    assert ("m1_door", "open") not in m and ("m2_paddle", "open") not in m
    assert m.index(("m1_push", "centre")) < len(m) - 1 - m[::-1].index(("m1_paddle", "closed"))


def test_mault_module_2_bin_lets_the_card_through_module_1_first(client, logged, mault):
    assert client.post("/api/machine/drop", json={"bin": 3}).status_code == 200
    m = moves(logged)
    assert m.index(("m1_door", "open")) < m.index(("m2_paddle", "open")) < m.index(("m2_push", "left"))
    assert ("m2_door", "open") not in m
    assert m[-1] == ("m2_door", "closed")           # everything ends shut


def test_mault_end_bin_opens_every_trapdoor_and_moves_no_pusher(client, logged, mault):
    assert client.post("/api/machine/drop", json={"bin": 5}).status_code == 200
    m = moves(logged)
    assert m.index(("m1_door", "open")) < m.index(("m2_door", "open"))
    assert not [x for x in m if x[0].endswith("_push") and x[1] != "centre"]
    assert not [x for x in m if x[1] == "open" and x[0].endswith("_paddle")]


def test_the_floor_paddle_and_the_flaps_give_a_card_time_to_slide_off():
    # At 0.4 s a flap came down under cards that were still sliding off: four sort runs in a
    # row ended with a card still on the module, and the Mault firmware's 0.6 s shut the
    # floor on a card on its way (Nic, 2026-12-14: "the floor flap should stay open longer").
    assert config.MAULT_FLAP_HOLD >= 1.5
    assert config.MAULT_SLIDE_SECONDS >= 1.5


def test_a_run_that_stops_on_a_card_left_on_the_module_names_the_part_this_build_has():
    from mtgscanner.sort_run import left_on_module
    assert "flap wait longer at the top" in left_on_module(True) and "pusher" not in left_on_module(True)
    assert "pusher a wider left and right" in left_on_module(False) and "flap" not in left_on_module(False)
    assert left_on_module(False).startswith("a card is still on the module after the push")


def test_a_card_sliding_off_the_flap_gets_time_to_leave_the_gate():
    # 1 s stopped a run while the card was still sliding off (2026-12-15)
    assert config.MAULT_CLEAR_SECONDS >= 3.0


def test_the_pi_gets_long_enough_to_read_a_card():
    # One look takes the Pi about a second, and a card that needs the bars dimmed after
    # SORT_FOIL_AFTER was read 5 s in or not at all with 6 s (2026-12-14).
    assert config.MAULT_READ_SECONDS >= config.SORT_FOIL_AFTER + 6


def _sleeps(monkeypatch):
    """Every wait the machine asks for, in seconds, without waiting that long."""
    asked = []
    real = time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: (asked.append(round(float(s), 3)), real(min(float(s), 0.001)))[1])
    return asked


def test_mault_drop_times_come_from_config_until_the_calibrate_page_saves_others(client, mault_one, monkeypatch):
    monkeypatch.setattr(config, "MAULT_SLIDE_SECONDS", 1.5)
    monkeypatch.setattr(config, "MAULT_FLAP_HOLD", 0.4)
    before = client.get("/api/machine").get_json()
    assert before["drop_times"] == {"floor_seconds": 1.5, "flap_hold": 0.4}
    after = client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": 2.5}}).get_json()
    assert after["drop_times"] == {"floor_seconds": 2.5, "flap_hold": 0.4}     # the other one stays
    assert after["parts"] == before["parts"]                                    # times only: no angle moved or changed
    after = client.post("/api/machine/save", json={"mault_drop": {"flap_hold": 1.2}}).get_json()
    assert after["drop_times"] == {"floor_seconds": 2.5, "flap_hold": 1.2}
    # kept in range: never so short the floor snaps shut at once, never minutes
    assert client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": 99, "flap_hold": 99}}
                       ).get_json()["drop_times"] == {"floor_seconds": 5.0, "flap_hold": 5.0}
    assert client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": 0, "flap_hold": -1}}
                       ).get_json()["drop_times"] == {"floor_seconds": 0.3, "flap_hold": 0.0}
    assert client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": "long"}}).status_code == 400
    assert client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": True}}).status_code == 400
    assert client.get("/api/machine").get_json()["drop_times"] == {"floor_seconds": 0.3, "flap_hold": 0.0}


def test_other_machines_have_no_mault_drop_times(client, machine):
    assert client.get("/api/machine").get_json()["drop_times"] is None


def test_mault_floor_paddle_stays_open_for_the_saved_time(client, logged, mault_one, monkeypatch):
    client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": 2.0}})
    asked = _sleeps(monkeypatch)
    logged._moves.clear()
    assert client.post("/api/machine/drop", json={"bin": 5, "wait": False}).status_code == 200
    m = moves(logged)
    assert m.index(("m1_door", "open")) < m.index(("m1_door", "closed"))
    assert 2.0 in asked                      # one module to slide through: the saved time, once


def test_mault_floors_stay_open_the_saved_time_for_each_module_on_the_way(client, logged, mault, monkeypatch):
    client.post("/api/machine/save", json={"mault_drop": {"floor_seconds": 2.0}})
    asked = _sleeps(monkeypatch)
    assert client.post("/api/machine/drop", json={"bin": 5, "wait": False}).status_code == 200
    assert 4.0 in asked and 2.0 not in asked     # two floors to slide through


def test_mault_tilt_flap_waits_at_the_top_for_the_saved_time(client, machine, flaps, monkeypatch):
    client.post("/api/machine/save", json={"mault_drop": {"flap_hold": 1.3}})
    asked = _sleeps(monkeypatch)
    assert client.post("/api/machine/drop", json={"bin": 2, "wait": False}).status_code == 200
    assert 1.3 in asked
    assert 2.0 not in asked and 1.5 not in asked      # no floor opens for a bin on module 1


def test_a_saved_drop_time_that_is_not_a_number_is_not_used(client, machine, mault_one, monkeypatch):
    from mtgscanner.machine import load_saved
    monkeypatch.setattr(config, "MAULT_SLIDE_SECONDS", 1.5)
    saved = load_saved() | {"mault_drop": {"floor_seconds": "soon", "flap_hold": None}}
    machine._write(saved)
    assert machine.drop_times() == {"floor_seconds": 1.5, "flap_hold": config.MAULT_FLAP_HOLD}
    machine._write(load_saved() | {"mault_drop": "broken"})
    assert machine.drop_times()["floor_seconds"] == 1.5


def test_mault_pushers_glide_instead_of_jumping(client, machine, mault, monkeypatch):
    # A jump threw the arm past its angle and it settled 5-10 degrees off (Nic, 2026-11-30).
    push = mault["parts"]["m1_push"]["channel"]
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"}).status_code == 200
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a, *k, **kw: (sent.append((ch, a)), real(ch, a, *k, **kw))[1])
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "left"}).status_code == 200
    angles = [a for ch, a in sent if ch == push]
    centre = mault["parts"]["m1_push"]["positions"]["centre"]
    left = mault["parts"]["m1_push"]["positions"]["left"]
    assert len(angles) >= abs(left - centre) // 2
    steps = [abs(b - a) for a, b in zip([centre] + angles, angles)]
    assert max(steps) <= 2.5
    assert angles[-1] == left
    assert machine._kit.servo[push].angle == pytest.approx(left)


def test_mault_pushers_jump_when_the_glide_is_off(client, machine, mault, monkeypatch):
    monkeypatch.setattr(config, "MAULT_PUSH_SPEED", 0)
    push = mault["parts"]["m1_push"]["channel"]
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"}).status_code == 200
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a, *k, **kw: (sent.append((ch, a)), real(ch, a, *k, **kw))[1])
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "left"}).status_code == 200
    assert [a for ch, a in sent if ch == push] == [mault["parts"]["m1_push"]["positions"]["left"]]


def test_mault_pushers_keep_holding_after_a_move(client, machine, mault, monkeypatch):
    # A limp pusher gets dragged off its angle, so it holds like the doors and paddles,
    # and still lets go after the hold limit.
    monkeypatch.setattr(config, "SERVO_HOLD_SECONDS", 0.05)
    monkeypatch.setattr(config, "SERVO_HOLD_LIMIT", 0.4)
    push = mault["parts"]["m1_push"]["channel"]
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "left"}).status_code == 200
    time.sleep(0.2)
    assert machine._kit.servo[push].angle is not None
    time.sleep(0.4)
    assert machine._kit.servo[push].angle is None


def test_mault_feeder_is_the_servo_on_channel_15_and_stops_with_no_pulse(client, machine, mault):
    r = client.post("/api/machine/feed", json={"seconds": 0.05, "speed": 0.5})
    assert r.status_code == 200, r.get_json()
    feeder = machine._kit.continuous_servo[config.MAULT_FEEDER_CHANNEL]
    assert feeder.throttle == 0.5
    assert machine._motor.calls == []               # the first machines' motor is left alone
    time.sleep(0.2)
    assert feeder.fraction is None and machine.feeding is False


def test_mault_tuning_and_one_card_feeds_still_wait(client, mault):
    # Start sorting drives the Mault sorter now (below); the camera-watched one-card feed
    # and the test run are still the first machines' only.
    r = client.post("/api/machine/feed_one", json={})
    assert r.status_code != 200
    assert "Mault" in str(r.get_json())


# --- Start sorting on the Mault sorter (2026-11-30) -------------------------------

class FakeModule:
    """Module 1 and the hopper, as the gate sensors see them: a card reaches the gate after
    `pulses` forward pulses of the feeder while the hopper has cards, and leaves on a drop
    (unless `stuck`)."""

    def __init__(self, machine, monkeypatch, cards=3, pulses=3, stuck=False, fitted=True):
        self.cards, self.pulses, self.stuck, self.fitted = cards, pulses, stuck, fitted
        self.in_gate, self.forward, self.feeds, self.drops, self.log = False, 0, [], [], []
        feed, drop, move = machine.feed, machine.drop, machine.move

        def fake_feed(seconds=None, speed=None, backward=False):
            self.feeds.append((round(float(seconds), 2), round(float(speed), 2), backward))
            self.log.append("back" if backward else "pulse")
            feed(seconds=seconds, speed=speed, backward=backward)
            if not backward and self.cards and not self.in_gate:
                self.forward += 1
                if self.forward >= self.pulses:
                    self.in_gate, self.forward = True, 0
                    self.cards -= 1

        def fake_drop(bin_no, *a, **k):
            self.drops.append(bin_no)
            self.log.append(f"drop {bin_no}")
            drop(bin_no, *a, **k)
            if not self.stuck:
                self.in_gate = False

        def fake_move(part, position, **how):
            self.log.append(f"{part} {position}")
            move(part, position, **how)

        monkeypatch.setattr(machine, "feed", fake_feed)
        monkeypatch.setattr(machine, "drop", fake_drop)
        monkeypatch.setattr(machine, "move", fake_move)
        monkeypatch.setattr(machine, "gates", lambda: {"hopper": self.cards > 0 if self.fitted else None,
                                                       1: self.in_gate if self.fitted else None})


@pytest.fixture
def mault_one(client, machine, mault, monkeypatch):
    """Nic's build: one module, with every wait cut short."""
    for name in ("MAULT_FEED_PAUSE", "MAULT_RECENTRE_PAUSE", "MAULT_RECENTRE_SETTLE", "MAULT_GATE_TIMEOUT"):
        monkeypatch.setattr(config, name, 0.01)
    monkeypatch.setattr(config, "MAULT_PULLBACK_SECONDS", 0.05)
    monkeypatch.setattr(config, "MAULT_FEED_PULSED_MAX", 0.6)
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 0.05)
    monkeypatch.setattr(config, "MAULT_HOLD_UNREAD", False)     # these tests have no camera: nothing reads
    monkeypatch.setattr(config, "MAULT_CLEAR_SECONDS", 0.1)
    assert client.post("/api/machine/save", json={"mault_modules": 1}).get_json()["bins"] == [1, 2, 5]
    return client


def sort_done(client, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = client.get("/api/machine/sort").get_json()
        if not d["running"]:
            return d
        time.sleep(0.02)
    raise AssertionError("the sort run never finished")


def test_mault_pulsed_feed_stops_at_the_gate_and_pulls_the_next_card_back(machine, mault_one, monkeypatch):
    module = FakeModule(machine, monkeypatch, pulses=4)
    out = machine.feed_pulsed(speed=0.3)
    assert out["result"] == "landed" and out["pulses"] == 4
    assert module.feeds[:4] == [(config.MAULT_FEED_PULSE, 0.3, False)] * 4       # short forward pulses
    assert module.feeds[4:] == [(config.MAULT_PULLBACK_SECONDS, config.MAULT_PULLBACK_SPEED, True)]
    feeder = machine._kit.continuous_servo[config.MAULT_FEEDER_CHANNEL]
    assert feeder.fraction is None and machine.feeding is False                   # and it stands still after


def test_mault_pull_back_turns_against_the_saved_feeder_direction(client, machine, mault_one, monkeypatch):
    client.post("/api/machine/save", json={"reverse": True})
    assert machine.feeder_defaults()["reverse"] is True
    feeder = machine._kit.continuous_servo[config.MAULT_FEEDER_CHANNEL]
    seen = []
    real = machine.stop_feeder
    monkeypatch.setattr(machine, "stop_feeder", lambda: (seen.append(feeder.throttle), real())[1])
    FakeModule(machine, monkeypatch, pulses=2)
    assert machine.feed_pulsed(speed=0.3)["result"] == "landed"
    turned = [t for t in seen if t]
    assert turned[0] == -0.3 and turned[-1] == config.MAULT_PULLBACK_SPEED       # reversed wiring: forward is minus


def test_mault_pulsed_feed_gives_up_and_says_nothing_came(machine, mault_one, monkeypatch):
    module = FakeModule(machine, monkeypatch, cards=0)
    out = machine.feed_pulsed(speed=0.3)
    assert out["result"] == "none" and out["pulses"] >= 2
    assert module.feeds[-1][2] is True              # a half-out card is pulled back in all the same
    assert machine.feeding is False


def test_mault_first_empty_feed_leaves_the_card_half_out_for_the_next_one(mault_one, machine, monkeypatch):
    """2026-12-24: 1 feed in 5 came up empty with cards in the hopper. The pull-back after it
    undid what the feed had done, so the next one started the card over."""
    module = FakeModule(machine, monkeypatch, pulses=4, cards=1)
    monkeypatch.setattr(config, "MAULT_FEED_MAX_PULSES", 3)
    out = machine.feed_pulsed(speed=0.3, keep_half_out=True)
    assert out["result"] == "none" and out["pullback"] == 0 and not any(back for _, _, back in module.feeds)
    assert machine.feed_pulsed(speed=0.3)["result"] == "landed"         # one pulse more was all it needed
    assert module.feeds[-1][2] is True                                  # a card that lands: pulled back as always
    module.in_gate, module.cards = False, 0                             # an empty hopper: pulled back too
    machine.feed_pulsed(speed=0.3, keep_half_out=True)
    assert module.feeds[-1][2] is True


def test_mault_sort_run_pulls_back_again_after_a_second_empty_feed(mault_one, machine, monkeypatch):
    module = FakeModule(machine, monkeypatch, pulses=99, cards=5)
    monkeypatch.setattr(config, "MAULT_FEED_MAX_PULSES", 2)
    assert mault_one.post("/api/machine/sort", json={}).status_code == 200
    d = sort_done(mault_one)
    assert len(d["cards"]) == 3 and "gate 1 saw no card arrive" in d["done"]
    assert [x for x in module.log if x in ("pulse", "back")] == ["pulse"] * 2 + (["pulse"] * 2 + ["back"]) * 2


def test_mault_recentre_waits_only_for_parts_that_move(machine, mault_one, monkeypatch):
    """After a drop every part stands where it goes already: waiting for each again cost every
    card 1.4 s (2026-12-25). A part that does move still gets its time, and so does the bed."""
    monkeypatch.setattr(config, "MAULT_RECENTRE_PAUSE", 0.2)
    monkeypatch.setattr(config, "MAULT_RECENTRE_SETTLE", 0.3)
    machine.recentre_mault()
    time.sleep(0.35)
    start = time.monotonic()
    machine.recentre_mault()
    assert time.monotonic() - start < 0.15              # all there, and long settled
    machine.move("m1_door", "open")
    start = time.monotonic()
    machine.recentre_mault()
    assert time.monotonic() - start >= 0.29             # the door shut: settled before the feeder turns


def test_a_slow_feeder_gets_more_pulses_before_a_feed_gives_up(machine, mault_one, monkeypatch):
    """At feeder speed 0.1 cards took 6 to 10 pulses, and half the feeds gave up at the cap of
    10 that was set for speed 0.3 (2026-12-25)."""
    from mtgscanner.machine import feed_pulse_cap
    assert [feed_pulse_cap(s) for s in (1.0, 0.3, 0.2, 0.1, 0.05)] == [10, 10, 15, 20, 20]
    FakeModule(machine, monkeypatch, pulses=14)
    monkeypatch.setattr(config, "MAULT_FEED_PULSED_MAX", 5.0)
    out = machine.feed_pulsed(speed=0.1)
    assert out["result"] == "landed" and out["pulses"] == 14
    module = FakeModule(machine, monkeypatch, pulses=14)
    assert machine.feed_pulsed(speed=0.3)["result"] == "none" and len([f for f in module.feeds if not f[2]]) == 10


def test_mault_pulsed_feed_stops_when_asked(machine, mault_one, monkeypatch):
    module = FakeModule(machine, monkeypatch, cards=0)
    out = machine.feed_pulsed(speed=0.3, should_stop=lambda: len(module.feeds) >= 2)
    assert out["result"] == "stopped" and out["pulses"] == 2


def test_mault_pulsed_feed_needs_an_empty_gate_and_a_wired_sensor(machine, mault_one, monkeypatch):
    module = FakeModule(machine, monkeypatch)
    module.in_gate = True
    with pytest.raises(RuntimeError, match="already sees a card"):
        machine.feed_pulsed()
    module.fitted = False
    with pytest.raises(RuntimeError, match="Bin-full sensors"):
        machine.feed_pulsed()
    assert module.feeds == []


def test_mault_push_into_the_bin_jumps_and_the_way_back_glides(client, machine, mault_one, monkeypatch):
    # Glided out, the push was too soft and the card stopped part way (Nic, 2026-11-30).
    state = client.get("/api/machine").get_json()["parts"]["m1_push"]
    channel, centre, left = state["channel"], state["positions"]["centre"], state["positions"]["left"]
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    sent = []
    real = machine.set_angle
    monkeypatch.setattr(machine, "set_angle", lambda ch, a, *k, **kw: (sent.append((ch, a)), real(ch, a, *k, **kw))[1])
    assert client.post("/api/machine/drop", json={"bin": 1, "wait": False}).status_code == 200
    angles = [a for ch, a in sent if ch == channel]
    out = angles.index(left)
    assert out == 0 or angles[:out] == [centre] * out          # straight to the side: no steps on the way
    back = angles[out + 1:]
    assert len(back) >= abs(left - centre) // 2 and back[-1] == centre
    assert max(abs(b - a) for a, b in zip([left] + back, back)) <= 2.5


def test_mault_sort_run_feeds_reads_and_pushes_each_card(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=3)
    r = client.post("/api/machine/sort", json={"max_cards": 3})
    assert r.status_code == 200, r.get_json()
    d = sort_done(client)
    assert d["done"] == "did the 3 cards asked for", d
    assert len(d["cards"]) == 3 and len(module.drops) == 3
    assert {c["status"] for c in d["cards"]} == {"unknown"}       # no camera here: the unread bin, no waiting
    assert set(module.drops) <= {1, 2, 5}                         # only bins this build has
    assert all(c["bin"] == b for c, b in zip(d["cards"], module.drops))
    # before every feed the module is put back, one part after the other
    firsts = [i for i, x in enumerate(module.log) if x == "pulse" and module.log[i - 1] != "pulse"]
    assert len(firsts) == 3
    for i in firsts:
        assert module.log[i - 3:i] == ["m1_push centre", "m1_paddle closed", "m1_door closed"]
    assert machine.feeding is False and machine.run is None


def test_mault_sort_run_never_pushes_a_card_it_has_not_saved(mault_one, machine, monkeypatch):
    """Nic, 2026-12-14: 6 in 10 cards went into the bins without being read or saved. An
    unread card now waits in module 1 until you choose: nothing is pushed meanwhile."""
    client = mault_one
    monkeypatch.setattr(config, "MAULT_HOLD_UNREAD", True)
    module = FakeModule(machine, monkeypatch, cards=3)
    assert client.post("/api/machine/sort", json={"max_cards": 3}).status_code == 200
    end = time.monotonic() + 5
    while not (client.get("/api/machine/sort").get_json().get("waiting")) and time.monotonic() < end:
        time.sleep(0.02)
    d = client.get("/api/machine/sort").get_json()
    assert d["running"] and d["waiting"] and "not recognized" in d["waiting"]["message"], d
    time.sleep(0.3)
    assert module.drops == []                                     # still waiting: nothing pushed
    assert client.post("/api/machine/sort/decide", json={"action": "stop"}).status_code == 200
    d = sort_done(client)
    assert module.drops == [] and "unread card" in d["done"], d


def test_mault_sort_run_sends_a_bin_this_build_lacks_to_one_it_has(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=1)
    from mtgscanner import sort_rules
    rules = sort_rules.load() | {"fallback": 3}                   # bin 3 is on module 2, which isn't built
    assert client.post("/api/machine/sort", json={"max_cards": 1, "rules": rules}).status_code == 200
    d = sort_done(client)
    assert d["done"] == "did the 1 cards asked for", d
    assert module.drops and module.drops[0] in (1, 2, 5) and d["cards"][0]["bin"] == module.drops[0]


def test_mault_sort_run_stops_when_the_hopper_is_empty(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=2)
    noted = []
    monkeypatch.setattr(Scanner, "note_bare_bed", lambda self, on=True: noted.append(on))
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "hopper is empty" in d["done"], d
    # The scanner is shown the bare bed before each card (it finds the card by what changed
    # since), and told to forget it when the run ends
    assert noted[:2] == [True, True] and noted[-1] is False and noted.count(False) == 1
    assert len(module.drops) == 2 and machine.feeding is False and machine.run is None


def test_mault_sort_run_stops_with_a_card_still_on_the_module(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=3, stuck=True)
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "still on the module" in d["done"], d
    assert len(module.drops) == config.MAULT_DROP_TRIES           # pushed again once, then stopped
    assert module.log.count("pulse") == module.pulses             # and never fed a second card onto it


def test_mault_sort_run_sorts_a_card_already_in_the_gate_without_feeding(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=0)
    module.in_gate = True
    client.post("/api/machine/sort", json={"max_cards": 1})
    d = sort_done(client)
    assert d["done"] == "did the 1 cards asked for", d
    assert len(module.drops) == 1 and module.feeds == []


def test_mault_sort_run_stops_when_gate_1_reads_a_card_over_an_empty_module(mault_one, machine, monkeypatch):
    """Nic, 2026-12-20: "it's reading that there's a card in gate 1 when there's not". The
    run took it for a card already lying there, tipped the flap on nothing, and did the same
    for the next "card" without ever feeding. It now stops and says to turn the blue screw."""
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=3, stuck=True)
    module.in_gate = True                                          # the sensor reads "card" all the time
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "blue screw" in d["done"] and "gate 1" in d["done"], d
    assert module.feeds == [] and len(module.drops) == config.MAULT_DROP_TRIES
    assert len(d["cards"]) == 1


def test_mault_sort_run_stops_at_once_when_the_camera_sees_the_bed_bare_under_a_card_reading_gate(
        mault_one, machine, monkeypatch):
    from mtgscanner.sort_run import SortRun
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=3)
    module.in_gate = True
    monkeypatch.setattr(SortRun, "_camera_sees_bare", lambda self, card=None: True)
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "blue screw" in d["done"], d
    assert module.feeds == [] and module.drops == []


def test_mault_sort_run_needs_the_gate_sensor(mault_one, machine, monkeypatch):
    client = mault_one
    module = FakeModule(machine, monkeypatch, fitted=False)
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "gate sensor" in d["done"] and "Bin-full sensors (TCRT5000) are wired" in d["done"]
    assert module.feeds == [] and module.drops == []


def test_mault_sort_run_never_calls_its_hopper_or_gate_a_full_bin(mault_one, machine, monkeypatch):
    # The Mault sorter's sensor pins are the hopper and the gates: read as bin-full sensors
    # they said "Bin 1, 2 is full" all through a run (2026-11-30).
    from mtgscanner.sort_run import SortRun
    run = SortRun(None, None, machine)
    monkeypatch.setattr(run, "_sensed_full", lambda: [1, 2])
    s = run.status()
    assert s["warning"] is None and s["full"] == []


def test_mault_sort_run_stops_mid_feed_when_stop_is_pressed(mault_one, machine, monkeypatch):
    client = mault_one
    monkeypatch.setattr(config, "MAULT_FEED_PULSED_MAX", 5.0)
    monkeypatch.setattr(config, "MAULT_FEED_PAUSE", 0.05)
    module = FakeModule(machine, monkeypatch, cards=5, pulses=10 ** 6)   # the card never arrives
    client.post("/api/machine/sort", json={})
    time.sleep(0.4)
    start = time.monotonic()
    client.post("/api/machine/sort/stop", json={})
    d = sort_done(client)
    assert time.monotonic() - start < 1.0
    assert d["done"] == "stopped" and module.drops == [] and machine.feeding is False


def test_mault_feed_gives_up_after_a_few_pulses_when_the_gate_sees_no_card(mault_one, machine, monkeypatch):
    """Nic, 2026-12-17: "the feeder occasionally spits out a ton of cards". Gate 1 missed the
    card that had arrived and the feeder went on for 5 s, about 30 pulses, twice."""
    client = mault_one
    monkeypatch.setattr(config, "MAULT_FEED_PULSED_MAX", 5.0)
    module = FakeModule(machine, monkeypatch, cards=5, pulses=10 ** 6)   # the gate never sees one
    out = machine.feed_pulsed(speed=0.3)
    assert out["result"] == "none" and out["pulses"] == config.MAULT_FEED_MAX_PULSES
    module.feeds.clear()
    client.post("/api/machine/sort", json={})
    d = sort_done(client)
    assert "gate 1 saw no card" in d["done"], d
    assert len([f for f in module.feeds if not f[2]]) == config.MAULT_FEED_TRIES * config.MAULT_FEED_MAX_PULSES


def test_mault_sort_run_lets_the_scanner_look_only_while_a_card_lies_in_the_module(mault_one, machine, monkeypatch):
    """2026-12-14: the scanner took looks all through a run. One started on the bare module,
    or on a card still sliding in, read nothing and was still going when the card had landed
    (2-3 s on the Pi, of the 6 a card gets). The run now pauses the looks until the card lies
    in the module, starts the scanner on a clean table there, and pauses again for the push."""
    import re
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=2)
    monkeypatch.setattr(Scanner, "pause_looks",
                        lambda self, on=True: module.log.append("looks off" if on else "looks on"))
    monkeypatch.setattr(config, "SORT_READ_NAMES", False)     # (reading an unread card's name pauses the looks too)
    forget = Scanner.forget_tracks

    def forget_noted(self):
        module.log.append("forget")
        forget(self)
    monkeypatch.setattr(Scanner, "forget_tracks", forget_noted)
    assert client.post("/api/machine/sort", json={"max_cards": 2}).status_code == 200
    d = sort_done(client)
    assert d["done"] == "did the 2 cards asked for", d
    steps = " ".join(x for x in module.log if x in ("pulse", "back", "forget") or x.startswith(("looks", "drop")))
    one_card = r"forget looks off ((pulse|back) )+forget looks on looks off drop \d "
    assert re.fullmatch(f"({one_card}){{2}}looks on", steps), steps    # ...and on again when the run ends


def _track(n, top, status, card=None, size=1.0):
    w, h = 120 * size, 170 * size
    t = Track(n, n, np.array([[40, top], [40 + w, top], [40 + w, top + h], [40, top + h]], float))
    t.status, t.card, t.checked_time = status, card, time.monotonic()
    t.streak_key = card.id if card else "unknown"
    return t


def _reading_run(db, machine):  # noqa: F811
    from mtgscanner.sort_run import SortRun
    scanner = Scanner(db, None, source=None)
    scanner.frame_size = (300, 400)
    return scanner, SortRun(None, scanner, machine)


def test_mault_run_takes_the_card_that_was_read_before_anything_only_taken_for_one(db, machine, mault_one):  # noqa: F811
    """A screw or a label on the module found as an "unknown" card lower in the picture was
    the one the run waited on (the lowest won): the card read beside it ran out of time."""
    scanner, run = _reading_run(db, machine)
    read, label = _track(1, 40, "locked", db.get_card("id1")), _track(2, 300, "unknown", size=0.5)
    scanner.tracks = [read, label]
    with scanner.lock:
        assert run._read({}, 0.0) is read
    guess = _track(3, 40, "unsure", db.get_card("id2"))
    scanner.tracks = [guess, label]
    with scanner.lock:
        assert run._read({}, 0.0) is guess
    read.missing = 2                    # no longer in the picture: not the card lying there now
    scanner.tracks = [read, label]
    with scanner.lock:
        assert run._read({}, 0.0) is label


def test_mault_look_goes_on_past_a_guess_until_the_card_reads_or_its_time_is_up(db, machine, mault_one, monkeypatch):  # noqa: F811
    """A card settled as a guess ("unsure") ended the look at once, most of its time unused,
    and the whole run then waited for someone to come. A later picture often reads for sure
    (sharper, or with the bars dimmed): the look goes on until one does, or the time is up."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 0.6)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "unsure", db.get_card("id2"))
    scanner.tracks = [t]
    start = time.monotonic()
    assert run._look({"fed_at": 0.0}) is t and t.status == "unsure"     # a guess is all there was...
    assert time.monotonic() - start >= 0.55                             # ...after its whole time

    def reads_for_sure():
        with scanner.lock:
            t.status, t.card, t.streak_key = "locked", db.get_card("id1"), "id1"
    threading.Timer(0.15, reads_for_sure).start()
    start = time.monotonic()
    got = run._look({"fed_at": 0.0})
    assert got is t and got.status == "locked" and got.card.id == "id1"
    assert time.monotonic() - start < 0.5                               # taken as soon as it read


def test_mault_look_waits_a_moment_for_the_pictures_that_tell_the_printing(db, machine, mault_one, monkeypatch):  # noqa: F811
    """The run saves the card the moment it is read. Read while the stock pictures of its
    look-alike printings were still on their way, it was saved as whichever printing the
    fingerprint liked: the look now waits up to SORT_PRINTING_WAIT for them."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 3.0)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    monkeypatch.setattr(config, "SORT_PRINTING_WAIT", 0.3)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    t.printing_pending = True
    scanner.tracks = [t]
    start = time.monotonic()
    assert run._look({"fed_at": 0.0}) is t
    assert 0.25 <= time.monotonic() - start < 1.5       # they never came: saved as read, after the wait
    monkeypatch.setattr(config, "SORT_PRINTING_WAIT", 2.0)
    threading.Timer(0.15, lambda: setattr(t, "printing_pending", False)).start()
    start = time.monotonic()
    assert run._look({"fed_at": 0.0}) is t
    assert time.monotonic() - start < 1.0               # they came: no longer than that


def test_mault_look_keeps_a_read_that_one_later_picture_disagrees_with(db, machine, mault_one, monkeypatch):  # noqa: F811
    """While the look waits for the printing's pictures the scanner goes on looking. One
    picture that reads as nothing doesn't undo the read (the scanner keeps it until it is
    sure of something else), so the run mustn't lose the card over it either."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 1.2)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    monkeypatch.setattr(config, "SORT_PRINTING_WAIT", 0.4)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    t.printing_pending = True
    scanner.tracks = [t]
    threading.Timer(0.15, lambda: setattr(t, "streak_key", "unknown")).start()   # the next look read nothing
    start = time.monotonic()
    assert run._look({"fed_at": 0.0}) is t and t.status == "locked"
    assert 0.3 <= time.monotonic() - start < 1.0        # at the end of the wait, not of the card's time

    # ...but a card the scanner has given up on is no read any more
    gone = _track(2, 40, "locked", db.get_card("id1"))
    gone.printing_pending = True
    scanner.tracks = [gone]

    def give_up():
        gone.status, gone.card, gone.streak_key = "unknown", None, "unknown"
    threading.Timer(0.15, give_up).start()
    assert run._look({"fed_at": 0.0}) is None


def test_mault_sort_run_keeps_what_the_camera_saw_of_a_card_it_could_not_read(mault_one, machine, monkeypatch):
    """Nic, 2026-12-14: "the cards are never recognized", and nothing was left to look at
    afterwards. The run now keeps the camera's picture of each unread card, with what the
    scanner took for the card drawn on it, and the page shows it beside Look again."""
    import cv2
    client = mault_one
    monkeypatch.setattr(config, "MAULT_HOLD_UNREAD", True)
    jpeg = cv2.imencode(".jpg", np.full((40, 30, 3), 90, np.uint8))[1].tobytes()
    monkeypatch.setattr(Scanner, "unread_picture", lambda self, limit=960: jpeg)
    FakeModule(machine, monkeypatch, cards=2)
    assert client.get("/api/machine/sort/picture/1").status_code == 404        # no run yet
    assert client.post("/api/machine/sort", json={"max_cards": 2}).status_code == 200
    end = time.monotonic() + 5
    while not (client.get("/api/machine/sort").get_json().get("waiting")) and time.monotonic() < end:
        time.sleep(0.02)
    d = client.get("/api/machine/sort").get_json()
    assert d["waiting"]["n"] == 1 and d["waiting"]["picture"] is True, d
    assert "stays in the module" in d["waiting"]["message"]         # no pins on this machine
    res = client.get("/api/machine/sort/picture/1")
    assert res.status_code == 200 and res.mimetype == "image/jpeg" and res.data == jpeg
    assert res.headers["Cache-Control"] == "no-store"
    assert client.get("/api/machine/sort/picture/2").status_code == 404        # card 2 hasn't come yet
    client.post("/api/machine/sort/decide", json={"action": "fallback"})       # into the unread bin
    end = time.monotonic() + 5
    while (client.get("/api/machine/sort").get_json().get("waiting") or {}).get("n") != 2 and time.monotonic() < end:
        time.sleep(0.02)
    client.post("/api/machine/sort/decide", json={"action": "fallback"})
    d = sort_done(client)
    assert [c.get("picture") for c in d["cards"]] == [True, True]
    assert client.get("/api/machine/sort/picture/1").data == jpeg              # still there after the run
    assert client.post("/api/machine/sort", json={"max_cards": 1}).status_code == 200   # the next run starts afresh
    client.post("/api/machine/sort/stop", json={})
    sort_done(client)


def test_a_sort_run_keeps_pictures_of_its_last_unread_cards_only(db, machine):  # noqa: F811
    from mtgscanner import sort_run
    scanner = Scanner(db, None, source=None)
    scanner.unread_picture = lambda limit=960: b"\xff\xd8 a picture"
    run = sort_run.SortRun(None, scanner, machine)
    cards = [{"n": n} for n in range(1, sort_run.KEEP_PICTURES + 4)]
    for card in cards:
        run._keep_picture(card)
        run.state["cards"].append(card)
    assert run.picture(1) is None and run.picture(3) is None
    assert run.picture(4) and run.picture(sort_run.KEEP_PICTURES + 3)
    # the page links only the pictures that are still there
    assert [c["n"] for c in run.status()["cards"] if c.get("picture")] == list(range(4, sort_run.KEEP_PICTURES + 4))
    scanner.unread_picture = lambda limit=960: None             # no picture yet: nothing kept, nothing claimed
    card = {"n": 99}
    run._keep_picture(card)
    assert "picture" not in card and run.picture(99) is None


def test_mault_waits_for_the_card_in_its_modules_gate_before_pushing(client, logged, mault, monkeypatch):
    seen = iter([False, False, True])
    asked = []
    monkeypatch.setattr(logged, "gates", lambda: (asked.append(len(logged._moves)) or {"hopper": True, 2: next(seen, True), 1: False}))
    assert client.post("/api/machine/drop", json={"bin": 4}).status_code == 200
    m = moves(logged)
    assert len(asked) >= 3 and max(asked[:3]) <= m.index(("m2_paddle", "open"))


def test_mault_pushes_anyway_when_no_card_shows_in_the_gate(client, logged, mault, monkeypatch):
    monkeypatch.setattr(config, "MAULT_GATE_TIMEOUT", 0.1)
    monkeypatch.setattr(logged, "gates", lambda: {"hopper": True, 1: False, 2: False})
    assert client.post("/api/machine/drop", json={"bin": 1}).status_code == 200
    assert ("m1_push", "left") in moves(logged)


def test_mault_sensors_show_as_not_fitted_until_ticked(client, mault):
    assert mault["gates"] == {"hopper": None, "1": None, "2": None}


# --- Mault: one module built, and the Calibrate page ------------------------------------------

class FakePin:
    def __init__(self, active=False):
        self.is_active = active


@pytest.fixture
def sensors(monkeypatch):
    """The Mault sensors on fake pins, ticked as wired. pins[16] is the hopper, pins[20] gate 1."""
    from mtgscanner import bin_sensors
    pins = {}
    fake = bin_sensors.BinSensors(make_input=lambda pin: pins.setdefault(pin, FakePin()))
    monkeypatch.setattr(bin_sensors, "_shared", fake)
    fake.set_fitted("full", True)
    return pins


def test_the_starting_angles_are_the_build_videos_with_wide_travel(client, mault):
    m1 = {p: v["positions"] for p, v in mault["parts"].items() if p.startswith("m1_")}
    assert m1 == {"m1_door": {"closed": 155, "open": 50}, "m1_paddle": {"closed": 155, "open": 50},
                  "m1_push": {"centre": 90, "left": 70, "right": 110}}
    assert mault["wide_travel"] is True and mault["pulse"] == [500, 2500]
    assert mault["percent_ticks"] == [120, 490]


def test_one_module_hides_module_2_and_its_bins(client, logged, mault):
    state = client.post("/api/machine/save", json={"mault_modules": 1}).get_json()
    assert state["modules"] == 1
    assert sorted(state["parts"]) == ["m1_door", "m1_paddle", "m1_push"]
    assert state["bins"] == [1, 2, 5]
    r = client.post("/api/machine/drop", json={"bin": 3})
    assert r.status_code == 400 and "module 2" in r.get_json()["error"]
    # a pass-through only opens module 1's floor
    assert client.post("/api/machine/drop", json={"bin": 5, "wait": False}).status_code == 200
    m = moves(logged)
    assert ("m1_door", "open") in m and not [x for x in m if x[0].startswith("m2_")]
    # and 2 brings it all back
    assert client.post("/api/machine/save", json={"mault_modules": 2}).get_json()["bins"] == [1, 2, 3, 4, 5]
    assert client.post("/api/machine/save", json={"mault_modules": 3}).status_code == 400


def test_saved_angles_stay_with_the_mault_sorter_only(client, mault):
    client.post("/api/machine/save", json={"part": "m1_door", "position": "closed", "angle": 151})
    assert client.get("/api/machine").get_json()["parts"]["m1_door"]["positions"]["closed"] == 151
    mk2 = client.post("/api/machine/save", json={"model": "mk2"}).get_json()
    assert mk2["parts"]["stop"]["positions"] == config.SERVOS_MK2["stop"][1]


def test_a_dry_test_move_does_not_wait_for_a_card(client, logged, mault, monkeypatch):
    monkeypatch.setattr(config, "MAULT_GATE_TIMEOUT", 5.0)
    monkeypatch.setattr(logged, "gates", lambda: {"hopper": False, 1: False, 2: False})   # no card ever comes
    start = time.monotonic()
    assert client.post("/api/machine/drop", json={"bin": 1, "wait": False}).status_code == 200
    assert time.monotonic() - start < 2       # no 5 s wait for a card that never comes
    assert ("m1_push", "left") in moves(logged)


def test_the_calibrate_page_is_served(client, mault):
    r = client.get("/machine/calibrate")
    assert r.status_code == 200 and b"Calibrate" in r.data


def test_sensors_read_live_and_catch_a_card_flicking_past(client, mault, sensors, monkeypatch):
    client.post("/api/machine/save", json={"mault_modules": 1})
    g = client.get("/api/machine/gates").get_json()
    assert g["fitted"] is True and g["pins"] == {"hopper": 16, "1": 20}
    assert g["now"] == {"hopper": False, "1": False}
    sensors[16].is_active = True
    flick = threading.Timer(0.05, lambda: setattr(sensors[20], "is_active", True))
    back = threading.Timer(0.1, lambda: setattr(sensors[20], "is_active", False))
    flick.start(); back.start()
    g = client.get("/api/machine/gates?ms=300").get_json()
    assert g["now"] == {"hopper": True, "1": False} and g["seen"]["1"] is True


def test_sensors_not_wired_read_as_none(client, mault):
    g = client.get("/api/machine/gates?ms=0").get_json()
    assert g["fitted"] is False and set(g["now"].values()) == {None}


def test_feed_to_the_gate_stops_when_gate_1_sees_the_card(client, machine, mault, sensors):
    feeder = machine._kit.continuous_servo[config.MAULT_FEEDER_CHANNEL]
    threading.Timer(0.1, lambda: setattr(sensors[20], "is_active", True)).start()
    r = client.post("/api/machine/feed_gate", json={"speed": 0.6, "max_seconds": 2})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()["feed"]
    assert out["seen"] is True and 0.05 < out["seconds"] < 1
    assert feeder.fraction is None and machine.feeding is False


def test_feed_to_the_gate_gives_up_and_says_so(client, machine, mault, sensors):
    r = client.post("/api/machine/feed_gate", json={"speed": 0.6, "max_seconds": 0.2}).get_json()
    assert r["feed"]["seen"] is False and "No card reached gate 1" in r["feed"]["message"]
    assert machine.feeding is False


def test_feed_to_the_gate_without_sensors_is_a_timed_push(client, machine, mault):
    r = client.post("/api/machine/feed_gate", json={"max_seconds": 0.2}).get_json()
    assert r["feed"]["seen"] is None and "No gate sensor" in r["feed"]["message"]


def test_feed_to_the_gate_is_for_the_mault_sorter_only(client):
    client.post("/api/machine/save", json={"model": "mk2"})
    assert client.post("/api/machine/feed_gate", json={}).status_code == 400


def test_gate_1_counts_each_card_fed_in(monkeypatch):
    """Mault: a card in gate 1 after it was clear for MAULT_ARRIVAL_CLEAR is a new card; a
    flicker at the sensor's edge isn't. The scanner starts afresh on each (Scanner._new_card_check)."""
    import threading
    from mtgscanner.machine import Machine
    monkeypatch.setattr(config, "MACHINE_MODEL", "mault")
    monkeypatch.setattr(config, "MAULT_ARRIVAL_CLEAR", 0.05)
    monkeypatch.setattr(config, "MAULT_ARRIVAL_POLL", 0.0)
    clock = {"t": 0.0}
    m = Machine()
    monkeypatch.setattr(m, "model", lambda: "mault")
    # (time, gate 1 sees a card): clear, card 1, a flicker, gone, card 2, gone, card 3
    script = [(0.0, False), (0.1, True), (0.11, False), (0.12, True), (0.5, False),
              (0.6, True), (0.9, False), (1.0, True), (1.1, True)]
    steps = iter(script)

    class Sensors:
        lock = threading.Lock()

        def fitted(self):
            return {"full": True}

    state = {"done": False}

    def sees(_sensors):
        try:
            clock["t"], seen = next(steps)
        except StopIteration:
            state["done"] = True
            return None
        return seen

    monkeypatch.setattr(m, "_gate_1_sees", sees)
    m._count_arrivals(stop=lambda: state["done"], sensors=Sensors(), clock=lambda: clock["t"], sleep=lambda s: None)
    assert m.arrivals == 3


# --- Sorting again without saving, and sorting in passes (passes.py) --------------------

def test_sort_run_can_sort_cards_again_without_saving_them(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    scanner.auto = True                       # the scanner's own Auto-save keeps out of it too
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))     # Card 1, $4.50 -> bin 2
    r = client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8, "save": False})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert d["save"] is False
    assert [(c["status"], c["bin"], c.get("resort")) for c in d["cards"]] == [("saved", 2, True)] * 2
    assert d["cards"][0]["price"] == pytest.approx(4.5 * config.USD_TO_CAD, abs=0.01)
    assert scanner.session == [] and not config.COLLECTION_CSV.exists()     # nothing was saved
    assert scanner.hold_saves is False        # and the scanner saves again afterwards


def test_sorting_in_passes_runs_one_step_of_the_plan(watched, quick_sort, db):
    """The first machine has bins 1 to 3: piles go into bins 1 and 2, bin 3 is kept for
    unread cards. Six rarity piles: step 1 splits them 3 and 3, step 2 takes bin 1 again."""
    from mtgscanner import passes
    from mtgscanner.library import read_rows
    client, scanner, machine, cams = watched
    js = client.get("/api/machine/passes?by=rarity").get_json()
    assert js["bins"] == [1, 2] and js["unread"] == 3
    steps = js["plan"]["steps"]
    assert steps[0]["bins"][0]["piles"] == ["Mythics", "Rares", "Uncommons"] and steps[0]["bins"][0]["next"] == 2
    assert steps[1]["load"] == {"step": 1, "bin": 1, "label": "Mythics + Rares + Uncommons"}
    assert [b["piles"] for b in steps[1]["bins"]] == [["Mythics"], ["Rares", "Uncommons"]]
    # every pile ends up alone in a bin of some step
    final = sorted(p for s in steps for b in s["bins"] if b["final"] for p in b["piles"])
    assert final == sorted(p["label"] for p in passes.piles("rarity"))
    assert client.get("/api/machine/passes?by=nonsense").status_code == 400
    assert client.post("/api/machine/sort", json={"pass": {"by": "rarity", "step": 99}}).status_code == 400

    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))     # a rare
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "pass": {"by": "rarity", "step": 1}})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert [(c["bin"], c["bin_label"]) for c in d["cards"]] == [(1, "Mythics + Rares + Uncommons")]
    assert d["save"] is True and len(scanner.session) == 1       # step 1 saves new cards
    # the saved row says the bin it really dropped into (the Places page asks about bins)
    assert [r["Bin"] for r in read_rows(config.COLLECTION_CSV)] == ["Mythics + Rares + Uncommons"]

    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "pass": {"by": "rarity", "step": 2}})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert [(c["bin"], c["bin_label"]) for c in d["cards"]] == [(2, "Rares + Uncommons")]
    assert d["save"] is False and len(scanner.session) == 1      # later steps never save again


def test_a_pass_plan_uses_as_few_runs_as_it_can():
    from mtgscanner import passes
    p = passes.plan("color", [1, 2, 3, 4], 5)
    assert p["piles"] == 8 and len(p["steps"]) == 3 and p["rounds"] == 2
    assert [b["piles"] for b in p["steps"][0]["bins"]] == [["Lands"], ["White"], ["Blue", "Black", "Red"],
                                                           ["Green", "Multicolor", "Colorless"]]
    letters = passes.plan("letter", [1, 2, 3, 4], 5)
    assert letters["piles"] == 27 and len(letters["steps"]) == 9 and letters["rounds"] == 3
    # the end bin (a tray no rule can name) is the run's unread bin
    rules = passes.rules_for("color", 1, [1, 2, 3, 4], 5)
    assert rules["unread"] == 5 and rules["names"]["5"] == rules["names"]["0"] and rules["fallback"] == 0
    assert rules["names"]["3"] == "Blue + Black + Red"
    # without a spare tray the last bin is kept for unread cards
    rules = passes.rules_for("color", 1, [1, 2, 3], 4)
    assert "unread" not in rules and rules["fallback"] == 4


def test_a_runs_own_unread_bin_takes_unread_cards(monkeypatch):
    from mtgscanner import sort_rules
    from mtgscanner.sort_run import SortRun
    monkeypatch.setattr(sort_rules, "trays", lambda: config.SORT_BINS_MAULT)
    rules = sort_rules.clean({**sort_rules.default_rules(), "unread": 5})
    assert SortRun.unread_tray(rules) == 5 and SortRun.tray_for(rules, 0) == 5 and SortRun.tray_for(rules, 2) == 2
    monkeypatch.setattr(sort_rules, "trays", lambda: config.SORT_BINS)       # a sorter with no bin 5
    assert SortRun.unread_tray(rules) == config.SORT_FALLBACK_BIN


def test_mault_pulsed_feed_uses_the_saved_pulse_and_pull_back(client, machine, mault_one, monkeypatch):
    assert client.post("/api/machine/save", json={"seconds": 0.5, "speed": 0.4, "pulse": 0.08,
                                                  "pullback": 0.3, "pullback_speed": 0.9}).status_code == 200
    d = machine.feeder_defaults()
    assert (d["pulse"], d["pullback"], d["pullback_speed"]) == (0.08, 0.3, 0.9)
    module = FakeModule(machine, monkeypatch, pulses=2)
    out = machine.feed_pulsed()
    assert out["result"] == "landed" and out["pullback"] == 0.3
    assert module.feeds == [(0.08, 0.4, False)] * 2 + [(0.3, 0.9, True)]


def test_mault_calibrate_feed_one_like_a_sort_tries_values_without_saving(client, machine, mault_one, monkeypatch):
    module = FakeModule(machine, monkeypatch, pulses=3)
    got = client.post("/api/machine/feed_pulsed", json={"speed": 0.5, "pulse": 0.06, "pullback": 0.2,
                                                         "pullback_speed": 0.6}).get_json()
    assert got["feed"]["result"] == "landed" and got["feed"]["pulses"] == 3
    assert module.feeds == [(0.06, 0.5, False)] * 3 + [(0.2, 0.6, True)]
    assert machine.feeder_defaults()["pulse"] == config.MAULT_FEED_PULSE      # trying is not saving


def test_mault_run_goes_on_when_a_slow_feed_needs_a_second_and_third_try(mault_one, machine, monkeypatch):
    """2026-12-24: cards arrived right at the last pulse, a third of the feeds gave up with the
    card half out, and two such feeds in a row stopped nine runs after 2-27 cards. With cards
    in the hopper the run now feeds a third time before it stops."""
    client = mault_one
    module = FakeModule(machine, monkeypatch, cards=2, pulses=25)     # each card needs 25 pulses: the third feed lands it
    client.post("/api/machine/sort", json={"max_cards": 3})
    d = sort_done(client)
    assert [c["result"] for c in d["cards"]] == ["none", "none", "landed"], d
