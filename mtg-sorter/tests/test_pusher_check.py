"""The Mault pusher's camera check (pusher_check.py and its hooks in machine.py), with made-up
pictures of the module, fake servos and a fake camera. No Pi, no camera and no waiting needed.

The pictures are drawn by scene(): grey plastic, two dark slots, a teal dot in each that slides
along its slot as the pusher angle changes (not in a straight line and not evenly, like the real
linkage), the gate sensor's red LED, and whatever a test adds. Every size in a scene comes from
the picture's size, and nothing in the code under test knows where scene() puts things."""

import base64
import inspect
import json
import math
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import test_machine as tm
from app import Scanner, create_app
from mtgscanner import config, health
from mtgscanner import pusher_check as pc
from mtgscanner.feed_watch import FeedWatcher
from mtgscanner.machine import Machine, PusherOff, settings_file
from mtgscanner.remote_machine import RemoteMachine
from test_machine import client, data, logged, machine, mault, mault_one, sensors  # noqa: F401  (fixtures)
from test_pi_docker import Wire
from test_scanner import db  # noqa: F401  (a fixture)

SIZE = (540, 960)      # half today's 1080x1920 picture: quicker to draw, same shape


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    for name in ("PUSHCAM_SETTLE", "PUSHCAM_NUDGE_SETTLE", "PUSHCAM_SWEEP_SETTLE"):
        monkeypatch.setattr(config, name, 0)
    monkeypatch.setattr(config, "PUSHCAM_FRAME_SECONDS", 0.05)
    monkeypatch.setattr(config, "SERVO_HOME_SPEED", 20000)
    health.reset()


# --- made-up pictures ---------------------------------------------------------------------

def dot_xy(angle, size=SIZE, which=0, travel=1.0):
    """Where a pusher finger's dot is drawn for a pusher angle: mostly along the slot (the
    picture's y), by the sine of the angle from 80, with a sideways bow. travel: how far the
    dots slide for a degree, as a share of the usual (a camera further away, a shorter arm)."""
    w, h = size
    t = travel * math.sin(math.radians(angle - 80.0)) / 0.5
    return (0.47, 0.475)[which] * w + 0.012 * w * t * t, (0.357, 0.594)[which] * h + 0.085 * h * t


def dot_radius(size=SIZE):
    return 5.3 * math.sqrt(size[0] * size[1] / (1080 * 1920))     # about 88 px of dot at 1080x1920


_NOISE = {}


def _noise(shape, level, seed):
    """Camera noise. A few fields per size are drawn once and used again: drawing a new one
    for every picture is most of the time these tests would take."""
    key = (shape, seed % 5)
    if key not in _NOISE:
        _NOISE[key] = np.random.default_rng(seed % 5).normal(0, 1, shape).astype(np.float32)
    return _NOISE[key] * level


PLATE = (0.58, 0.475)          # where scene(fixed=True) draws the dot on the plate: beside the slots
BETWEEN = (0.4775, 0.475)      # on the strip of plate between the two slots, where MAULT.md says to draw it


def scene(angle, size=SIZE, shift=(0, 0), card=False, green_card=False, noise=6, fixed=False, hide=(), turn=0,
          dark=False, travel=1.0, rub=None, shows=None):
    """A picture of module 1 from above with the pusher at `angle`. shift: the camera bumped
    that many pixels; card: a card lying over both slots; green_card: a green card away from
    the slots; fixed: a third dot on the plate that stays put (True, or where as a share of
    the picture); hide: dots (0, 1) rubbed away; turn: the picture turned 90/180/270 degrees;
    dark: the lights off; travel: see dot_xy; rub: {dot: share of its width left} for a dot
    that is partly rubbed off; shows: {dot: (lo, hi)}, the pusher angles a dot shows through
    its slot at (elsewhere it is under the plate; within 2 degrees of an end, half under)."""
    w, h = size
    sx, sy = shift
    img = np.full((h, w, 3), 150, np.float32)

    def rect(x0, y0, x1, y1, colour):
        cv2.rectangle(img, (round(x0 * w + sx), round(y0 * h + sy)), (round(x1 * w + sx), round(y1 * h + sy)), colour, -1)

    def dot(x, y, share=1.0):
        cv2.circle(img, (round((x + sx) * 16), round((y + sy) * 16)), round(dot_radius(size) * share * 16),
                   (90, 100, 20), -1, cv2.LINE_AA, 4)
    rect(0.435, 0.255, 0.52, 0.46, (18, 18, 18))          # the two slots
    rect(0.435, 0.49, 0.52, 0.70, (18, 18, 18))
    rect(0.80, 0.10, 0.83, 0.115, (40, 40, 235))          # the gate sensor's red LED
    if green_card:
        rect(0.62, 0.55, 0.97, 0.85, (70, 170, 60))
    for which in (0, 1):
        share = (rub or {}).get(which, 1.0)
        if shows and which in shows:
            lo, hi = shows[which]
            if not lo <= angle <= hi:
                continue
            if min(angle - lo, hi - angle) < 2:
                share *= 0.5
        if which not in hide:
            dot(*dot_xy(angle, size, which, travel), share)
    if fixed:
        fx, fy = PLATE if fixed is True else fixed
        dot(fx * w, fy * h)
    if card:
        rect(0.25, 0.22, 0.72, 0.74, (235, 235, 235))     # white border
        rect(0.28, 0.25, 0.69, 0.71, (60, 90, 170))       # the card's face
    if noise:
        img += _noise(img.shape, noise, round(angle * 10))
    if dark:
        img *= 0.08
    img = np.clip(img, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(np.rot90(img, turn // 90)) if turn else img


def sweep(lo=60, centre=80, hi=100, real=lambda sent, going: sent, **kw):
    """Camera calibrate's pictures without a machine, in the machine's own order: from the
    centre down to lo, up to hi and back down. real(sent, going) is where the pusher really
    stands for an angle sent (going: +1 reached going up, -1 coming down). So lo is reached
    coming down both times and hi going up, once: neither end is ever seen from both sides."""
    angles = pc.sweep_angles(lo, centre, hi, config.PUSHCAM_SWEEP_STEP)
    order = [(angles[0], -1)] + [(a, 1) for a in angles[1:]] + [(a, -1) for a in angles[-2::-1]]
    return [(a, scene(real(a, going), **kw)) for a, going in order]


def learned_ref(**kw):
    out = pc.learn(sweep(**kw), kw.get("centre", 80))
    assert out["ok"], out["message"]
    return out["ref"]


@pytest.fixture(scope="module")
def ref():
    """A reference learned on the plain scene, pusher centre 80, swept 60-100."""
    return learned_ref()


class Linkage:
    """The fake camera over the fake servos: called as look(settle, timeout), it draws the
    module with the pusher where the fake servo was SENT, plus what a real linkage adds:
    slip (it settles that many degrees off), play (it lags by half of it, either way) or
    stuck_at (it stands there whatever it is sent). camera=False: no picture."""

    def __init__(self, machine, channel=2, slip=0.0, stuck_at=None, play=0.0, camera=True, **scene_kw):
        self.machine, self.channel = machine, channel
        self.slip, self.stuck_at, self.play, self.camera = slip, stuck_at, play, camera
        self.scene_kw = scene_kw
        self.looks = 0
        self._last, self._going = None, 1

    def angle(self):
        sent = self.machine._kit.servo[self.channel].angle
        if sent is None:
            sent = 90.0 if self._last is None else self._last
        if self._last is not None and sent != self._last:
            self._going = 1 if sent > self._last else -1
        self._last = sent
        if self.stuck_at is not None:
            return self.stuck_at
        return sent + self.slip - self._going * self.play / 2

    def __call__(self, settle=0.0, timeout=0.5):
        self.looks += 1
        return scene(self.angle(), **self.scene_kw) if self.camera else None


class Recording:
    """A fake servo that keeps every angle it was sent."""

    def __init__(self):
        self.sent, self._angle = [], None

    @property
    def angle(self):
        return self._angle

    @angle.setter
    def angle(self, v):
        self._angle = v
        self.sent.append(v)


@pytest.fixture
def eye(mault, machine):
    """The Mault sorter with a camera looking at module 1's pusher (channel 2), and the third
    green dot on the plate (without it the check only watches)."""
    machine.look = Linkage(machine, fixed=True)
    return machine.look


@pytest.fixture
def camera_on(client, eye, machine):
    """Camera calibrate pressed and saved, so the check is on."""
    r = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"})
    assert r.status_code == 200 and r.get_json()["calibrate"]["ok"], r.get_json()
    state = client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).get_json()
    assert state["camera_check"]["on"] is True, state
    eye.looks = 0
    return eye


def camera_state(client):
    return client.get("/api/machine").get_json()["camera_check"]


def card_in_gate(client, sensors, there: bool):
    """A card in module 1's gate, or not (GPIO20; the fake pin exists once it has been read)."""
    client.get("/api/machine/gates")
    sensors[20].is_active = there


def pusher_events(level=None):
    return [e for e in health.EVENTS if e["kind"] == "pusher" and (level is None or e["level"] == level)]


# --- the detector ------------------------------------------------------------------------

def test_both_dots_are_found_and_nothing_else_is():
    found = pc.blobs(scene(80))
    assert len(found) == 2          # not the red LED, the grey plastic or the dark slots
    for which, (x, y, area) in enumerate(found):
        ex, ey = dot_xy(80, SIZE, which)
        assert abs(x - ex) < 1 and abs(y - ey) < 1
        assert 0.5 < area / (math.pi * dot_radius() ** 2) < 2      # about as big as it was drawn
    # only inside a box: the other dot isn't looked at
    x, y = dot_xy(80, SIZE, 1)
    assert len(pc.blobs(scene(80), (x - 20, y - 20, x + 20, y + 20))) == 1
    assert pc.dot_width(math.pi * 4) == pytest.approx(4)


def test_a_missing_dot_is_named_and_nothing_is_measured(ref):
    out = pc.measure(scene(80, hide=(1,)), ref, 80)
    assert out["status"] == "unseen" and out["why"] == "dot 2 of 2 not found" and out["error"] is None
    assert pc.measure(scene(80, hide=(0,)), ref, 80)["why"] == "dot 1 of 2 not found"
    assert pc.measure(None, ref, 80)["why"] == "no picture from the camera"


def test_a_card_over_the_slots_is_unseen_not_a_moved_camera(ref):
    out = pc.measure(scene(80, card=True), ref, 80)
    assert out["status"] == "unseen" and "not found" in out["why"]


def test_a_green_card_elsewhere_changes_nothing(ref):
    with_card = pc.learn(sweep(green_card=True), 80)
    assert with_card["ok"] and with_card["dots"] == 2 and with_card["fixed"] == 0
    assert with_card["ref"]["dots"] == ref["dots"]
    plain, green = pc.measure(scene(86), ref, 80), pc.measure(scene(86, green_card=True), ref, 80)
    assert green["status"] == "ok" and green["error"] == plain["error"]


def test_noise_and_specks_invent_no_dots(ref):
    noisy = scene(80, noise=14, hide=(0, 1))
    rng = np.random.default_rng(3)
    for _ in range(40):          # green specks a pixel or two big, all over the picture
        x, y = int(rng.integers(5, SIZE[0] - 5)), int(rng.integers(5, SIZE[1] - 5))
        noisy[y:y + 1, x:x + 2] = (90, 100, 20)
    assert pc.blobs(noisy) == []
    assert pc.measure(noisy, ref, 80)["status"] == "unseen"
    out = pc.learn(sweep(noise=14), 80)
    assert out["ok"] and out["dots"] == 2 and out["fixed"] == 0


def test_lights_off_is_unseen(ref):
    out = pc.measure(scene(80, dark=True), ref, 80)
    assert out["status"] == "unseen"
    assert not pc.learn(sweep(dark=True), 80)["ok"]


@pytest.mark.parametrize("size", [(540, 960), (1080, 1920)])
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_any_picture_size_and_any_way_up(size, turn):
    """Nothing about the picture is a constant: learn it, then read angles back."""
    got = learned_ref(size=size, turn=turn)
    assert got["size"] == list(size if turn in (0, 180) else size[::-1]) and len(got["dots"]) == 2
    for angle in (63, 80, 91):
        out = pc.measure(scene(angle, size=size, turn=turn), got, 80)
        assert out["status"] == "ok", out
        assert out["angle"] == pytest.approx(angle, abs=0.5)


def test_between_the_learned_points_the_bent_linkage_still_reads_right(ref):
    for angle in (61.5, 66, 70.3, 77.7, 82, 85.9, 93.1, 98):       # none of them a stop of the sweep
        out = pc.measure(scene(angle), ref, 80)
        assert out["status"] == "ok" and out["angle"] == pytest.approx(angle, abs=0.7)
        assert out["error"] == pytest.approx(angle - 80, abs=0.7) and len(out["found"]) == 2


def test_on_track_at_the_points_between_them_and_past_the_ends():
    points, angles = [(10, 100), (10, 120), (14, 140)], [70, 80, 90]
    for p, a in zip(points, angles):
        assert pc.on_track(points, angles, p) == pytest.approx((a, 0))
    assert pc.on_track(points, angles, (10, 110)) == pytest.approx((75, 0))
    assert pc.on_track(points, angles, (13, 110)) == pytest.approx((75, 3))       # 3 px beside the line
    assert pc.on_track(points, angles, (10, 80)) == pytest.approx((60, 0))        # past the low end: carries on
    angle, off = pc.on_track(points, angles, (18, 160))
    assert angle == pytest.approx(100) and off == pytest.approx(0)
    assert pc.track_at(points, angles, 75) == pytest.approx((10, 110))
    assert pc.track_at(points, angles, 50) == (10, 100) and pc.track_at(points, angles, 99) == (14, 140)


def test_learn_reports_the_play_in_the_linkage():
    out = pc.learn(sweep(real=lambda sent, going: sent - going * 0.6), 80)       # 1.2 degrees between up and down
    assert out["ok"] and out["slack"] == pytest.approx(1.2, abs=0.4)
    assert pc.learn(sweep(), 80)["slack"] < 0.2


@pytest.mark.parametrize("lo, centre, hi", [(67, 90, 113), (70, 90, 110)])
@pytest.mark.parametrize("play", [6, 8])
def test_a_sloppy_linkage_keeps_both_its_dots(lo, centre, hi, play):
    """Play is what this whole check is for. The two ends of the sweep are only reached from
    one side, so with 6-8 degrees of play their dots stood on top of their neighbours' and
    Camera calibrate threw both dots away ("No green dot moved with the pusher"). With left
    and right 23 degrees from centre the last step is only 3 degrees, the worst case."""
    lagging = lambda sent, going: sent - going * play / 2
    out = pc.learn(sweep(lo, centre, hi, real=lagging), centre)
    assert out["ok"] and out["dots"] == 2, out["message"]
    assert out["slack"] == pytest.approx(play, abs=0.8)
    got = out["ref"]
    for which, dot in enumerate(got["dots"]):
        # each learned point is where the dot is with the pusher truly AT that angle, ends included
        for angle, (x, y) in zip(got["angles"], dot["xy"]):
            ex, ey = dot_xy(angle, SIZE, which)
            assert math.hypot(x - ex, y - ey) < 2.0, (angle, which)
    for angle in (lo, lo + 1.5, centre, hi - 1.5, hi):
        assert pc.measure(scene(angle), got, centre)["angle"] == pytest.approx(angle, abs=0.8)


# Nic's module (2026-11-30): each finger's dot only shows through its slot for about half the
# swing, the bottom one at the low angles and the top one at the high ones, with a few degrees
# in between where neither shows.
HALVES = {1: (50, 82), 0: (88, 110)}


def test_dots_that_show_for_part_of_the_swing_are_each_learned_where_they_show():
    out = pc.learn(sweep(56, 80, 104, shows=HALVES), 80)
    assert out["ok"] and out["dots"] == 2, out["message"]
    top, bottom = out["ref"]["dots"]
    assert top["angles"][0] >= 88 and top["angles"][-1] == 104
    assert bottom["angles"][0] == 56 and 78 <= bottom["angles"][-1] <= 82
    for which, dot in ((0, top), (1, bottom)):
        assert len(dot["xy"]) == len(dot["angles"])
        for angle, (x, y) in zip(dot["angles"], dot["xy"]):
            assert math.hypot(x - dot_xy(angle, SIZE, which)[0], y - dot_xy(angle, SIZE, which)[1]) < 2.0, (which, angle)
    assert "only shows for part of the swing" in out["message"] and "no dot shows" in out["message"]
    assert "right at the end of where a dot shows" in out["message"]       # centre 80 is the bottom dot's last
    assert "right at the end" not in pc.learn(sweep(56, 80, 104, shows={1: (50, 92), 0: (88, 110)}), 80)["message"]
    rows = {row["angle"]: row["dots"] for row in out["table"]}
    assert rows[56][0] is None and rows[56][1] is not None and rows[104][1] is None and rows[104][0] is not None
    assert pc.clean_ref(json.loads(json.dumps(out["ref"]))) == out["ref"]


@pytest.mark.parametrize("angle", [57, 64, 72, 79, 90, 97, 103])
def test_a_dot_that_shows_part_way_reads_the_pusher_on_its_own(angle):
    """With one dot under the plate the other says where the pusher is, and the hidden dot's
    line carried on (the slots are in line) never claims the dot that shows."""
    got = learned_ref(lo=56, centre=80, hi=104, shows=HALVES)
    out = pc.measure(scene(angle, shows=HALVES), got, 80)
    assert out["status"] == "ok", out["why"]
    assert out["angle"] == pytest.approx(angle, abs=0.8) and len(out["found"]) == 1


def test_where_neither_dot_shows_the_check_is_skipped():
    got = learned_ref(lo=56, centre=80, hi=104, shows=HALVES)
    out = pc.measure(scene(85, shows=HALVES), got, 80)
    assert out["status"] == "unseen" and "no dot shows" in out["why"]
    # a card over the slots is the same: nothing is read, nothing moves
    assert pc.measure(scene(70, shows=HALVES, card=True), got, 80)["status"] == "unseen"


def test_no_dot_showing_at_centre_says_so():
    out = pc.learn(sweep(56, 80, 104, shows={1: (50, 70), 0: (88, 110)}), 80)
    assert not out["ok"] and "at its centre" in out["message"]


def test_a_part_way_dot_has_to_lie_inside_the_sweep_in_the_settings_file():
    got = learned_ref(lo=56, centre=80, hi=104, shows=HALVES)
    dot = got["dots"][0]
    for bad in ([], [200.0] * len(dot["xy"]), dot["angles"][::-1], "some"):
        assert pc.clean_ref(got | {"dots": [dot | {"angles": bad}]}) is None, bad
    assert pc.clean_ref(got | {"dots": [dot | {"xy": dot["xy"][:-1]}]}) is None


def test_a_stroke_too_short_to_measure_says_so():
    """Left and right 16 degrees apart pass Camera calibrate's own "at least 10" rule, but
    with the camera far off the dots hardly move. That is not "no dot moved": say what it is."""
    out = pc.learn(sweep(72, 80, 88, travel=0.42), 80)
    assert not out["ok"] and "ref" not in out
    assert re.match(r"The green dots only moved about 1\d pixels over the sweep: too little", out["message"])
    assert "left and right further apart" in out["message"]
    assert pc.learn(sweep(60, 80, 100, travel=0.42), 80)["ok"]          # the same camera, a full stroke: fine


def test_a_servo_that_settles_off_still_gives_a_usable_reference():
    """The sweep is slow, but say the servo still stood 3 degrees over at every stop. The
    reference is then simply where the dots ARE at each angle sent, which is what counts."""
    got = learned_ref(real=lambda sent, going: sent + 3)
    assert pc.measure(scene(83), got, 80)["error"] == pytest.approx(0, abs=0.7)
    assert pc.measure(scene(88), got, 80)["error"] == pytest.approx(5, abs=0.7)


def test_learn_says_no_in_plain_words():
    nothing_moves = pc.learn(sweep(real=lambda sent, going: 80), 80)
    assert not nothing_moves["ok"] and "ref" not in nothing_moves and nothing_moves["table"] == []
    assert nothing_moves["message"].startswith("No green dot moved with the pusher")
    assert len(nothing_moves["seen"]) == 2          # what the camera did see, for the red rings
    no_pictures = pc.learn([(a, None) for a in (60, 70, 80, 90, 100)], 80)
    assert not no_pictures["ok"] and no_pictures["message"] == "No picture from the camera."
    shots = sweep()
    shots[3] = (shots[3][0], scene(shots[3][0], size=(1080, 1920)))
    assert "changed size" in pc.learn(shots, 80)["message"]
    busy = scene(80)
    for i in range(300):         # a green pattern, 300 dot-sized spots
        cv2.circle(busy, (20 + 14 * (i % 30), 700 + 14 * (i // 30)), 3, (90, 100, 20), -1)
    shots = [(a, busy if a == 60 else pic) for a, pic in sweep()]
    out = pc.learn(shots, 80)
    assert not out["ok"] and out["message"].startswith("Too much green") and "ref" not in out


def test_a_spot_that_jumps_about_or_stays_put_is_not_a_pusher_dot():
    rng = np.random.default_rng(7)
    shots = []
    for a, pic in sweep(hide=(0, 1), fixed=True):
        x, y = int(rng.integers(80, 180)), int(rng.integers(300, 600))        # a reflection, somewhere new each time
        cv2.circle(pic, (x, y), 3, (90, 100, 20), -1)
        shots.append((a, pic))
    out = pc.learn(shots, 80)
    assert not out["ok"] and out["dots"] == 0 and "ref" not in out


def test_a_dot_on_the_plate_is_kept_as_one_that_stays_put():
    out = pc.learn(sweep(fixed=True), 80)
    assert out["ok"] and out["dots"] == 2 and out["fixed"] == 1
    assert out["ref"]["fixed"][0]["xy"] == pytest.approx([0.58 * SIZE[0], 0.475 * SIZE[1]], abs=1)
    assert "that stay put" in out["message"] and "add a green dot" not in out["message"]
    plain = pc.learn(sweep(), 80)
    assert plain["fixed"] == 0 and "add a green dot on the plate" in plain["message"]
    assert "it only watches" in plain["message"]
    one = pc.learn(sweep(hide=(1,)), 80)
    assert one["ok"] and one["dots"] == 1 and "Only one moving dot" in one["message"]


@pytest.mark.parametrize("travel", [1.0, 0.42])
def test_a_dot_between_the_slots_is_kept_however_short_the_travel(travel):
    """Between the two slots is where MAULT.md says to draw it. With the dots only sliding a
    little (travel 0.42 is about 2.4 px a degree at 1080x1920) that spot is further from
    either track than the track is long, and it used to be dropped: the message then asked
    for the dot that was already there."""
    out = pc.learn(sweep(travel=travel, fixed=BETWEEN), 80)
    assert out["ok"] and out["dots"] == 2 and out["fixed"] == 1, out["message"]
    assert out["ref"]["fixed"][0]["xy"] == pytest.approx([BETWEEN[0] * SIZE[0], BETWEEN[1] * SIZE[1]], abs=1)
    assert "add a green dot" not in out["message"]
    got = pc.measure(scene(86, travel=travel, fixed=BETWEEN), out["ref"], 80)
    assert got["status"] == "ok" and got["error"] == pytest.approx(6, abs=0.8)
    # a green spot at the far edge of the picture is still not part of the module
    far = pc.learn(sweep(travel=travel, fixed=(0.9, 0.05)), 80)
    assert far["ok"] and far["fixed"] == 0


@pytest.mark.parametrize("lo, centre, hi, step", [(70, 90, 110, 4), (60, 80, 100, 4), (64.5, 80, 97, 4), (20, 90, 160, 4),
                                                  (84, 90, 96, 4), (70, 73, 110, 5)])
def test_the_sweep_stops_at_left_centre_and_right_exactly(lo, centre, hi, step):
    angles = pc.sweep_angles(lo, centre, hi, step)
    assert angles[0] == lo and angles[-1] == hi and centre in angles
    assert angles == sorted(set(angles)) and len(angles) >= 5
    gaps = [b - a for a, b in zip(angles, angles[1:])]
    # A stop within half a step of an end is left out (two pictures nearly on top of each
    # other teach nothing), so the last gap can be up to a step and a half; never more.
    assert max(gaps) <= 1.5 * step + 0.01 and min(gaps) > 0.4
    inner = [a for a in angles if a not in (lo, hi)]
    assert all(b - a <= step + 0.01 for a, b in zip(inner, inner[1:]))


def test_a_reference_survives_the_settings_file_and_junk_does_not(ref):
    kept = pc.clean_ref(json.loads(json.dumps(ref | {"saved_at": 1764523829.1})))
    assert kept == ref | {"saved_at": 1764523829.1}
    assert pc.measure(scene(85), kept, 80)["error"] == pytest.approx(5, abs=0.7)
    assert pc.clean_ref(ref) == ref                 # no saved_at: none is made up
    junk = [None, "ref", [], {}, ref | {"size": [540]}, ref | {"size": [540, -1]}, ref | {"angles": [60, 70, 80]},
            ref | {"angles": ref["angles"][::-1]}, ref | {"swept": [100, 60]}, ref | {"dots": []},
            ref | {"dots": [ref["dots"][0]] * 5}, ref | {"dots": [{"area": 20, "xy": ref["dots"][0]["xy"][:-1]}]},
            ref | {"dots": [{"area": 0, "xy": ref["dots"][0]["xy"]}]}, ref | {"dots": "two"},
            ref | {"dots": [{"area": 20, "xy": [[1, float("nan")]] * len(ref["angles"])}]},
            ref | {"fixed": [{"area": 20}]}, ref | {"fixed": "one"}, ref | {"slack": -1}, ref | {"slack": "a bit"},
            ref | {"angles": [200 + i for i in range(len(ref["angles"]))]}]
    for raw in junk:
        assert pc.clean_ref(raw) is None, raw


def test_a_camera_bumped_sideways_is_seen_as_moved(ref):
    """Off the line the dots slid along by more than a dot-width: no extra dot needed for this."""
    bump = 1.5 * pc.dot_width(ref["dots"][0]["area"])
    for shift in ((bump, 0), (-bump, 0)):
        out = pc.measure(scene(80, shift=shift), ref, 80)
        assert out["status"] == "moved" and "off the line it slid along" in out["why"], out
    assert pc.measure(scene(80, shift=(1, 0)), ref, 80)["status"] == "ok"       # a pixel is not a bump


def test_a_camera_moved_a_lot_is_seen_as_moved_not_as_no_dots(ref):
    out = pc.measure(scene(80, shift=(120, 70)), ref, 80)
    assert out["status"] == "moved" and "somewhere else in the picture" in out["why"]
    one_dot = learned_ref(hide=(1,))                 # one dot only: nothing to tell a pair by, so it is just unseen
    assert pc.measure(scene(80, shift=(120, 70), hide=(1,)), one_dot, 80)["status"] == "unseen"


def test_a_bump_along_the_slot_needs_the_dot_on_the_plate():
    """The one thing the two pusher dots can't tell apart by themselves: the camera sliding
    exactly along the slots looks the same as the pusher turning. The third dot settles it."""
    with_plate_dot = learned_ref(fixed=True)
    out = pc.measure(scene(80, shift=(0, 12), fixed=True), with_plate_dot, 80)
    assert out["status"] == "moved" and "the dot on the plate is 12 px" in out["why"]
    assert pc.measure(scene(80, fixed=True), with_plate_dot, 80)["status"] == "ok"
    assert pc.measure(scene(80), with_plate_dot, 80)["why"] == "the dot on the plate wasn't found"
    without = learned_ref()
    out = pc.measure(scene(80, shift=(0, 12)), without, 80)
    assert out["status"] == "ok" and out["error"] == pytest.approx(4.3, abs=0.8)      # read as a pusher error
    # ... which is why, without the plate dot, that reading is only ever reported, never acted on
    done = []
    got = pc.correct(lambda after_move: scene(80, shift=(0, 12)), done.append, without, 80, 0.0, pc.room(80))
    assert got["status"] == "unsure" and got["error"] == pytest.approx(4.3, abs=0.8) and got["offset"] == 0.0
    assert done == []


def test_a_small_bump_is_taken_off_by_the_dot_on_the_plate():
    """A camera that gave less than a dot's width: not worth a new Camera calibrate, but along
    the slots it read as up to a few degrees of pusher and was nudged. The plate dot moved by
    the same pixels, so they are taken off the pusher dots before they are read."""
    with_plate_dot, without = learned_ref(fixed=True), learned_ref()
    for shift in ((0, 4), (0, -4), (3, 3), (-2, 4)):
        out = pc.measure(scene(80, shift=shift, fixed=True), with_plate_dot, 80)
        assert out["status"] == "ok" and out["error"] == pytest.approx(0, abs=0.4), (shift, out)
        out = pc.measure(scene(87, shift=shift, fixed=True), with_plate_dot, 80)
        assert out["status"] == "ok" and out["error"] == pytest.approx(7, abs=0.7), (shift, out)
    assert abs(pc.measure(scene(80, shift=(0, 4)), without, 80)["error"]) > 1        # what it read as before


@pytest.mark.parametrize("shift", [(0, 45), (0, -40), (8, 36), (0, 20)])
def test_a_big_bump_along_the_slots_is_a_moved_camera_not_a_lost_dot(ref, shift):
    """The plate dot is looked for a whole track's length around where it was: knocked 45 px
    along the slots it used to be "not found" (couldn't see), which sends nobody to Camera
    calibrate."""
    with_plate_dot = learned_ref(fixed=True)
    out = pc.measure(scene(80, shift=shift, fixed=True), with_plate_dot, 80)
    assert out["status"] == "moved" and "the dot on the plate is" in out["why"], out
    # the plate dot rubbed away, nothing moved: the pusher dots are not taken for it
    out = pc.measure(scene(84), with_plate_dot, 80)
    assert out["status"] == "unseen" and out["why"] == "the dot on the plate wasn't found"


@pytest.mark.parametrize("fixed", [False, True, BETWEEN])
@pytest.mark.parametrize("angle", [46, 50, 106, 112, 120])
def test_a_pusher_far_past_the_end_of_its_stroke_reads_as_far_out(angle, fixed):
    """Jammed at the side, or the horn slipped two teeth: both dots are past the ends of
    their learned tracks (60-100 here), still the same distance apart. That used to be "the
    camera has moved", so the run carried on with a pusher that was far out. The camera
    didn't move: the dots are on their own lines, carried on."""
    got = learned_ref(fixed=fixed)
    out = pc.measure(scene(angle, fixed=fixed), got, 80)
    assert out["status"] == "ok", out
    assert out["angle"] == pytest.approx(angle, abs=3)          # past the ends the line is straight, the linkage isn't
    if fixed:       # with the dot on the plate it is acted on: 15 degrees is all there is, so it stops
        moved = []
        done = pc.correct(lambda after_move: scene(angle, fixed=fixed), lambda o: moved.append(o) or True, got, 80,
                          0.0, pc.room(80))
        assert done["status"] == "stuck" and done["why"] == "deaf" and moved[-1] == 0.0


def test_only_so_far_past_the_end_is_still_the_pusher(ref, monkeypatch):
    monkeypatch.setattr(config, "PUSHCAM_FAR", 10.0)
    assert pc.measure(scene(108), ref, 80)["status"] == "ok"
    assert pc.measure(scene(118), ref, 80)["status"] == "moved"     # two dots the right way apart, nowhere they could be


def test_a_dot_worn_small_is_not_found_and_never_a_moved_camera(ref):
    """One band of sizes everywhere a dot is looked for. With a wider one for "somewhere
    else in the picture", a dot rubbed to a third was not found by its track and then found
    again "elsewhere", exactly where it should be: "the camera has moved", with nothing moved."""
    for which in (0, 1):
        out = pc.measure(scene(80, rub={which: 0.55}), ref, 80)
        assert out["status"] == "unseen" and out["why"] == f"dot {which + 1} of 2 not found", out
    out = pc.measure(scene(80, rub={0: 0.55, 1: 0.55}), ref, 80)
    assert out["status"] == "unseen"
    assert pc.measure(scene(80, rub={0: 0.8}), ref, 80)["status"] == "ok"        # a bit worn still reads


def test_another_picture_size_or_a_centre_outside_the_sweep_needs_a_new_calibrate(ref):
    out = pc.measure(scene(80, size=(1080, 1920)), ref, 80)
    assert out["status"] == "moved" and out["why"] == "the picture is 1080x1920 now, it was 540x960 at Camera calibrate"
    out = pc.measure(scene(80), ref, 104)
    assert out["status"] == "moved" and "outside what Camera calibrate swept" in out["why"]
    assert pc.measure(scene(96), ref, 96)["error"] == pytest.approx(0, abs=0.7)      # re-saved inside the sweep: fine
    assert pc.measure("not a picture", ref, 80) | {"found": []} == {
        "status": "unseen", "error": None, "angle": None, "why": "couldn't read the picture", "found": []}


def test_dots_that_disagree_are_not_believed(ref):
    """The two fingers are one part: if they read 12 degrees apart, something else is green."""
    pic = scene(73).copy()
    half = round(0.475 * SIZE[1])
    pic[half:] = scene(87)[half:]
    out = pc.measure(pic, ref, 80)
    assert out["status"] == "unseen" and re.match(r"the dots don't agree \(1[345]\.\d degrees apart\)$", out["why"]), out


def decoded(preview):
    assert preview.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(preview.split(",", 1)[1])
    assert raw[:2] == b"\xff\xd8"
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)


def test_the_preview_is_a_small_picture_with_the_marks_drawn_on(ref):
    frame = scene(80, size=(1080, 1920))
    big = learned_ref(size=(1080, 1920), fixed=True)
    before = frame.copy()
    pic = decoded(pc.preview(frame, big, 80))
    assert pic.shape[1] <= 480 and pic.shape[0] <= 640
    assert np.array_equal(frame, before)             # the scanner's own picture is not drawn on
    yellow = (pic[:, :, 2] > 180) & (pic[:, :, 1] > 180) & (pic[:, :, 0] < 110)
    blue = (pic[:, :, 0] > 180) & (pic[:, :, 1] < 110) & (pic[:, :, 2] < 110)
    assert yellow.sum() > 50 and blue.sum() > 20     # the tracks, and the square on the plate dot
    # nothing learned: the whole picture, a red ring on every green spot seen
    failed = pc.learn(sweep(real=lambda sent, going: 80), 80)
    pic = decoded(pc.preview(scene(80), None, 80, failed["seen"]))
    assert pic.shape[1] <= 480 and pic.shape[0] / pic.shape[1] == pytest.approx(960 / 540, abs=0.01)
    red = (pic[:, :, 2] > 180) & (pic[:, :, 1] < 110) & (pic[:, :, 0] < 110)
    assert red.sum() > 20
    assert pc.preview(None, ref, 80) == ""


# --- the correction loop, in numbers only ---------------------------------------------------

@pytest.fixture
def numbers(monkeypatch):
    """correct() with the picture work taken out: a "picture" is just the angle the pusher
    stands at (or a ready-made answer from measure, or None for no picture)."""
    def measure(frame, ref, centre):
        if isinstance(frame, dict):
            return frame
        if frame is None:
            return {"status": "unseen", "error": None, "angle": None, "why": "no picture from the camera", "found": []}
        return {"status": "ok", "error": round(frame - centre, 2), "angle": frame, "why": "", "found": []}
    monkeypatch.setattr(pc, "measure", measure)


ON_PLATE = {"fixed": [{"area": 20.0, "xy": [300.0, 450.0]}]}     # a reference with a dot that stays put


class Sim:
    """A pusher at its centre and the camera over it. off: degrees it stands off; follow: how
    much of each degree of offset it really moves; script: what the looks answer instead."""

    def __init__(self, off=0.0, centre=80.0, offset=0.0, follow=1.0, script=None, refuse=False):
        self.centre, self.off, self.follow, self.refuse = centre, off, follow, refuse
        self.start = self.offset = offset
        self.script = list(script or [])
        self.did, self.gotos = [], []

    def real(self):
        return self.centre + self.off + self.follow * (self.offset - self.start)

    def look(self, after_move):
        self.did.append("look")
        return self.script.pop(0) if self.script else self.real()

    def goto(self, offset):
        self.did.append("goto")
        self.gotos.append(offset)
        if self.refuse:
            return False
        self.offset = offset
        return True

    def correct(self, ref=None, room=None):
        return pc.correct(self.look, self.goto, ON_PLATE | (ref or {"slack": 0.0}), self.centre, self.start,
                          room or pc.room(self.centre))


def test_within_tolerance_nothing_moves(numbers):
    sim = Sim(off=2.5)
    out = sim.correct()
    assert out == {"status": "ok", "error": 2.5, "error_after": 2.5, "offset": 0.0, "tries": 0, "why": ""}
    assert sim.did == ["look"]


def test_seven_degrees_off_is_nudged_back_after_a_second_look(numbers):
    sim = Sim(off=7)
    out = sim.correct()
    assert out["status"] == "fixed" and out["tries"] <= 2
    assert out["offset"] == pytest.approx(-7) and out["error"] == 7 and abs(out["error_after"]) <= 3
    assert sim.did[:3] == ["look", "look", "goto"]       # looked twice before anything moved
    assert sim.real() == pytest.approx(80)


def test_two_looks_that_disagree_move_nothing(numbers):
    sim = Sim(script=[87, 84.5])        # still swinging back in the first picture
    out = sim.correct()
    assert out["status"] == "unseen" and out["why"] == "the pusher was still moving in the picture"
    assert sim.gotos == [] and out["offset"] == 0.0
    settled = Sim(script=[83.4, 82.8])  # just over, then just inside: the second, steadier look counts
    assert settled.correct()["status"] == "ok" and settled.gotos == []


def test_a_servo_that_only_follows_half_way_still_gets_there(numbers):
    sim = Sim(off=8, follow=0.5)
    out = sim.correct()
    assert out["status"] == "fixed" and 1 < out["tries"] <= config.PUSHCAM_TRIES
    assert abs(sim.real() - 80) <= config.PUSHCAM_TOLERANCE


def test_a_slipped_horn_runs_out_of_room_and_is_put_back(numbers):
    sim = Sim(off=25)
    out = sim.correct()
    assert out["status"] == "stuck" and out["why"] == "limit" and out["error"] == 25
    lo, hi = pc.room(80)
    assert (lo, hi) == (-15, 15) and all(lo <= g <= hi for g in sim.gotos)
    assert sim.gotos[-1] == 0.0 and out["offset"] == 0.0 and sim.offset == 0.0        # as it was
    # already at the limit when the check starts: nothing is tried at all
    at_limit = Sim(off=9, offset=-15.0)
    out = at_limit.correct()
    assert out["status"] == "stuck" and out["why"] == "limit" and at_limit.gotos == []


def test_a_pusher_that_does_not_move_when_nudged_is_called_that(numbers):
    sim = Sim(off=4.5, follow=0.0)
    out = sim.correct()
    assert out["status"] == "stuck" and out["why"] == "deaf" and out["tries"] == config.PUSHCAM_TRIES
    assert sim.gotos[-1] == 0.0 and out["offset"] == 0.0
    # held further off: it reaches the limit first, but it still didn't move, and that is the news
    held = Sim(off=9, follow=0.0)
    out = held.correct()
    assert out["status"] == "stuck" and out["why"] == "deaf" and held.gotos[-1] == 0.0
    # one that does move, but flops past the middle every time (a loose horn screw)
    loose = Sim(off=5, follow=2.2)
    out = loose.correct()
    assert out["status"] == "stuck" and out["why"] == "tries" and out["tries"] == config.PUSHCAM_TRIES
    assert loose.gotos[-1] == 0.0


def test_without_a_dot_on_the_plate_the_check_only_watches(numbers):
    """Two finger dots can't tell a pusher that turned from a camera knocked along the
    slots. So with no dot that stays put in the reference nothing is ever nudged."""
    for fixed in ({}, {"fixed": []}):
        sim = Sim(off=7)
        out = pc.correct(sim.look, sim.goto, {"slack": 0.0} | fixed, 80.0, 0.0, pc.room(80))
        assert out == {"status": "unsure", "error": 7, "error_after": 7, "offset": 0.0, "tries": 0,
                       "why": "no dot on the plate"}
        assert sim.gotos == [] and sim.did == ["look", "look"]
    sim = Sim(off=2.5)                  # within tolerance it is simply fine, plate dot or not
    assert pc.correct(sim.look, sim.goto, {"slack": 0.0}, 80.0, 0.0, pc.room(80))["status"] == "ok"
    sim = Sim(off=25)                   # however far off it reads
    assert pc.correct(sim.look, sim.goto, {"slack": 0.0}, 80.0, 0.0, pc.room(80))["status"] == "unsure" and sim.gotos == []


@pytest.mark.parametrize("status", ["unseen", "moved"])
def test_nothing_moves_when_the_first_look_cannot_measure(numbers, status):
    first = {"status": status, "error": None, "angle": None, "why": "because", "found": []}
    sim = Sim(off=9, script=[first])
    out = sim.correct()
    assert out["status"] == status and out["why"] == "because" and out["offset"] == 0.0 and out["tries"] == 0
    assert sim.gotos == [] and sim.did == ["look"]


def test_dots_lost_half_way_put_the_pusher_back(numbers):
    sim = Sim(off=7, script=[87, 87, None])       # a hand over the camera after the first nudge
    out = sim.correct()
    assert out["status"] == "unseen" and out["offset"] == 0.0 and out["tries"] == 1
    assert sim.gotos == [-7.0, 0.0] and sim.offset == 0.0


def test_a_pusher_moved_by_something_else_is_left_alone(numbers):
    sim = Sim(off=7, refuse=True)
    out = sim.correct()
    assert out["status"] == "unseen" and out["why"] == "something else moved the pusher"
    assert out["offset"] == 0.0 and len(sim.gotos) == 1


def test_offsets_stay_inside_the_limit_and_the_safe_range():
    assert pc.room(90) == (-15, 15)
    assert pc.room(165) == (-15, 5)                  # 170 is as far as the servo is asked to go
    assert pc.room(12) == (-2, 15)
    assert pc.room(175) == (-15, 0)                  # saved past the safe end: only ever back towards it
    assert pc.offset_angle(165, 9) == 170
    assert pc.offset_angle(175, 5) == 175            # saved out there by hand: left as asked, not pushed further
    assert pc.offset_angle(80, 0) == 80 and pc.offset_angle(80, -4.5) == 75.5
    assert pc.offset_angle(12, -9) == 10


def test_play_wider_than_the_tolerance_widens_it(numbers):
    sim = Sim(off=4)
    assert sim.correct(ref={"slack": 5.0})["status"] == "ok" and sim.gotos == []
    assert Sim(off=4).correct(ref={"slack": 1.0})["status"] == "fixed"


def test_the_trim_keeps_a_share_of_each_nudge_and_never_passes_the_limit():
    assert pc.learned(0.0, -7.0) == -2.1
    assert pc.learned(-2.1, -7.0) == -3.6
    assert pc.learned(14.0, 40.0) == 15.0 and pc.learned(-14.9, -15.0) == -14.9
    assert pc.learned(-14.0, -400.0) == -15.0


def run_cards(slip_of, cards=200):
    """Sort `cards` cards in numbers: each comes back slip_of(card) degrees off; the trim is
    kept between cards, the nudge is not. Returns (trims, [nudged?], worst error left)."""
    trim, trims, nudged, worst = 0.0, [], [], 0.0
    for i in range(cards):
        sim = Sim(off=slip_of(i) + trim, offset=trim)
        out = sim.correct()
        assert out["status"] in ("ok", "fixed"), out
        if out["status"] == "fixed":
            trim = pc.learned(trim, out["offset"])
        trims.append(trim)
        nudged.append(out["status"] == "fixed")
        worst = max(worst, abs(out["error_after"]))
    return trims, nudged, worst


def test_overshoot_that_depends_on_the_side_does_not_make_the_trim_swing(numbers):
    trims, nudged, worst = run_cards(lambda i: 4 if i % 2 else -4)      # left pushes one way, right the other
    assert max(abs(t) for t in trims) <= 1.5
    assert worst <= config.PUSHCAM_TOLERANCE and all(nudged)


def test_a_steady_slip_moves_into_the_trim_and_the_nudges_stop(numbers):
    trims, nudged, worst = run_cards(lambda i: 6)
    assert not any(nudged[6:]) and worst <= config.PUSHCAM_TOLERANCE
    assert -6.5 <= trims[-1] <= -3


def test_every_outcome_is_a_plain_sentence():
    said = {
        "ok": pc.describe("m1_push", {"status": "ok", "error": -1.24}),
        "fixed": pc.describe("m1_push", {"status": "fixed", "error": 6.8, "error_after": -0.4, "tries": 1}, "left"),
        "unseen": pc.describe("m2_push", {"status": "unseen", "why": "dot 2 of 2 not found"}),
        "moved": pc.describe("m1_push", {"status": "moved", "why": "the camera has moved: dot 1 is 9 px off the line it slid along"}),
        "unsure": pc.describe("m1_push", {"status": "unsure", "why": "no dot on the plate", "error": -7.3, "error_after": -7.3}, "right"),
        "limit": pc.describe("m1_push", {"status": "stuck", "why": "limit", "error": 25.0, "error_after": 10.0, "tries": 1}),
        "deaf": pc.describe("m1_push", {"status": "stuck", "why": "deaf", "error": 8.0, "error_after": 8.1, "tries": 3}),
        "tries": pc.describe("m1_push", {"status": "stuck", "why": "tries", "error": 14.0, "error_after": 6.2, "tries": 3}),
    }
    assert said["ok"] == ("Module 1's pusher is 1.2 degrees off centre: fine.", "info")
    assert said["fixed"] == ("Module 1's pusher came back 6.8 degrees off centre after a left push: "
                             "nudged it back (0.4 off now).", "info")
    assert said["unseen"] == ("Couldn't see Module 2's pusher's green dots (dot 2 of 2 not found): "
                              "check skipped, nothing moved.", "warn")
    assert said["moved"][1] == "warn" and said["moved"][0].startswith("Camera calibrate needs doing again (the camera has moved")
    assert said["moved"][0].endswith("Press Camera calibrate on the Calibrate page.")
    assert said["unsure"][1] == "warn" and said["unsure"][0].startswith(
        "Module 1's pusher reads 7.3 degrees off centre after a right push, but was not nudged: with no green dot on the plate")
    assert said["unsure"][0].endswith("Draw a green dot on the plate between the slots, then press Camera calibrate.")
    assert said["limit"][1] == "bad" and "25.0 degrees off centre" in said["limit"][0] and "limit 15 degrees" in said["limit"][0]
    assert "slipped a tooth" in said["limit"][0]
    assert said["deaf"][1] == "bad" and said["deaf"][0].startswith("Module 1's pusher did not move when the camera check nudged it (8.1")
    assert said["tries"][1] == "bad" and "still 6.2 degrees off centre after 3 nudges" in said["tries"][0]
    assert "after a" not in pc.describe("m1_push", {"status": "fixed", "error": 5, "error_after": 0}, "end")[0]
    for text, _ in said.values():
        assert text[0].isupper() and text.endswith(".")


# --- on the machine: Camera calibrate ---------------------------------------------------------

def test_camera_calibrate_sweeps_between_left_and_right_and_saves_nothing(client, logged, eye, machine):
    pusher = machine._kit.servo[2] = Recording()
    r = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"})
    assert r.status_code == 200, r.get_json()
    state = r.get_json()
    cal = state["calibrate"]
    assert cal["ok"] and cal["dots"] == 2 and cal["fixed"] == 1 and cal["part"] == "m1_push" and cal["centre"] == 90
    assert cal["message"].startswith("Found 2 dot(s) that move with the pusher and 1 that stay put.")
    assert min(pusher.sent) == 70 and max(pusher.sent) == 110          # the saved left and right, never past them
    assert pusher.sent[-1] == 90                                       # left standing at the saved centre
    steps = [abs(b - a) for a, b in zip(pusher.sent, pusher.sent[1:])]
    assert max(steps) <= 2.5                                           # a glide, no jump
    m = tm.moves(logged)
    assert m[0] == ("m1_paddle", "open") and m[-1] == ("m1_paddle", "closed")
    assert machine._kit.servo[1].angle == 155
    assert [row["angle"] for row in cal["table"]] == [70, 74, 78, 82, 86, 90, 94, 98, 102, 106, 110]
    assert all(len(row["dots"]) == 2 and len(row["dots"][0]) == 2 for row in cal["table"])
    assert eye.looks == 1 + 21                                         # one before moving, then up and back down
    pic = decoded(cal["preview"])
    assert pic.shape[1] <= 480
    assert "ref" not in cal and "seen" not in cal
    # nothing is saved, and nothing is switched on, until Save
    assert "pusher_camera" not in json.loads(settings_file().read_text())
    cam = state["camera_check"]
    assert cam["on"] is False and cam["camera"] is True
    assert cam["parts"]["m1_push"] | {"last": None} == {"reference": None, "pending": True, "trim": 0.0, "nudge": 0.0,
                                                        "unseen_row": 0, "last": None}
    assert [e["text"] for e in pusher_events()][0].startswith("Camera calibrate: sweeping module 1's pusher from 70 to 110")
    assert pusher_events()[-1]["text"].startswith("Camera calibrate: Found 2 dot(s)")


def test_a_calibrate_that_finds_nothing_says_so_and_shows_what_it_saw(client, eye, machine):
    eye.stuck_at = 90                   # the horn screw is out: the servo turns, the fingers don't
    r = client.post("/api/machine/camera_calibrate", json={})
    assert r.status_code == 200
    cal = r.get_json()["calibrate"]
    assert cal["ok"] is False and cal["table"] == [] and cal["message"].startswith("No green dot moved with the pusher")
    assert decoded(cal["preview"]).shape[1] <= 480
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["pending"] is False
    assert client.post("/api/machine/save", json={"camera_reference": True}).status_code == 400
    assert pusher_events("warn")[-1]["text"].startswith("Camera calibrate: No green dot moved")


def test_save_keeps_the_reference_and_cancel_drops_it(client, eye, machine):
    r = client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"})
    assert r.status_code == 400 and r.get_json()["error"] == "Press Camera calibrate first."
    assert client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).status_code == 200
    state = client.post("/api/machine/save", json={"camera_reference": False, "pusher": "m1_push"}).get_json()     # Cancel
    assert state["camera_check"]["parts"]["m1_push"]["pending"] is False
    assert client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).status_code == 400
    assert "pusher_camera" not in json.loads(settings_file().read_text())

    assert client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).status_code == 200
    at, proposal, under = machine._camera_proposal["m1_push"]
    machine._camera_proposal["m1_push"] = (at - 1000, proposal, under)  # the tab was left open over lunch
    r = client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"})
    assert r.status_code == 400 and "too old" in r.get_json()["error"]

    assert client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).status_code == 200
    before = time.time()
    state = client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).get_json()
    cam = state["camera_check"]
    assert cam["on"] is True
    part = cam["parts"]["m1_push"]
    assert part["pending"] is False and part["trim"] == 0.0
    assert part["reference"]["dots"] == 2 and part["reference"]["fixed"] == 1 and part["reference"]["swept"] == [70, 110]
    assert part["reference"]["saved_at"] >= before
    kept = json.loads(settings_file().read_text())["pusher_camera"]
    assert kept["trim"] == {"m1_push": 0.0} and "on" not in kept
    assert kept["ref"]["m1_push"]["size"] == [540, 960] and len(kept["ref"]["m1_push"]["dots"]) == 2
    assert state["parts"]["m1_push"]["positions"] == {"centre": 90, "left": 70, "right": 110}     # the saved angles are Nic's
    assert pusher_events()[-1]["text"] == "Camera calibrate saved for module 1's pusher (2 dots)"


def calibrate_and_save(client):
    cal = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).get_json()["calibrate"]
    assert cal["ok"], cal["message"]
    return client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).get_json()


def test_camera_calibrate_again_keeps_the_trim_and_stands_the_pusher_where_go_to_centre_does(client, camera_on, machine):
    """The linkage sits 7 degrees off and the check has learned a trim for it. Then Camera
    calibrate is pressed again (the camera was swapped, or bumped). The sweep has the same
    trim under it as the slider and Go to centre in step 2, and Save keeps it. The first
    version swept bare and put the trim back to 0: the pusher jumped by the whole trim, that
    off-centre place became the new "centre", and every check after it said "fine"."""
    camera_on.slip = 7
    for _ in range(7):
        assert dry_drop(client, machine)[0].status_code == 200
    part = camera_state(client)["parts"]["m1_push"]
    trim = part["trim"]
    assert -7.5 <= trim <= -4 and part["nudge"] == 0.0
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})          # step 2: Go to centre
    sent, really = machine._kit.servo[2].angle, camera_on.angle()
    assert sent == pytest.approx(90 + trim) and abs(really - 90) <= config.PUSHCAM_TOLERANCE

    pusher = machine._kit.servo[2] = Recording()
    cal = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).get_json()["calibrate"]
    assert cal["ok"], cal["message"]
    assert min(pusher.sent) == pytest.approx(70 + trim) and max(pusher.sent) == pytest.approx(110 + trim)
    assert pusher.sent[-1] == pytest.approx(sent)             # left standing exactly where Go to centre stands it
    assert camera_on.angle() == pytest.approx(really)
    # "Not straight? Cancel, set its centre in step 2, calibrate again" now gets somewhere: same place
    client.post("/api/machine/save", json={"camera_reference": False, "pusher": "m1_push"})
    client.post("/api/machine/move", json={"part": "m1_push", "position": "left"})
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine._kit.servo[2].angle == pytest.approx(sent)

    state = calibrate_and_save(client)
    assert state["camera_check"]["parts"]["m1_push"]["trim"] == trim          # kept, not put back to 0
    assert json.loads(settings_file().read_text())["pusher_camera"]["trim"] == {"m1_push": trim}
    assert state["parts"]["m1_push"]["positions"] == {"centre": 90, "left": 70, "right": 110}
    for _ in range(3):
        r, _ = dry_drop(client, machine)
        last = r.get_json()["camera_check"]["parts"]["m1_push"]["last"]
        assert last["status"] == "ok" and abs(last["error"]) < 1
        assert camera_on.angle() == pytest.approx(really, abs=0.01)           # the pusher never left where it was held
    assert camera_state(client)["parts"]["m1_push"]["trim"] == trim
    client.post("/api/machine/move", json={"part": "m1_push", "position": "left"})
    assert machine._kit.servo[2].angle == pytest.approx(70 + trim)            # left and right didn't shift either


def test_a_slipped_tooth_is_put_right_the_way_the_message_says(client, camera_on, machine):
    """"Take the horn off, press Go to centre, put it back on straight, then press Camera
    calibrate." Followed to the letter, with a trim already learned, that has to end with the
    pusher straight and the check agreeing."""
    camera_on.slip = 10
    for _ in range(8):
        assert dry_drop(client, machine)[0].status_code == 200
    trim = camera_state(client)["parts"]["m1_push"]["trim"]
    assert trim <= -6
    camera_on.slip = 10 + 14.4                        # the horn jumps a tooth
    r, _ = dry_drop(client, machine)
    assert r.status_code == 503 and "slipped a tooth" in r.get_json()["error"]
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})          # Go to centre
    camera_on.slip = 90 - machine._kit.servo[2].angle                                         # horn back on, straight
    assert camera_on.angle() == pytest.approx(90)
    state = calibrate_and_save(client)
    assert camera_on.angle() == pytest.approx(90)                             # the sweep left it straight
    assert state["camera_check"]["parts"]["m1_push"]["trim"] == trim
    for bin_no in (1, 2, 1):
        r, _ = dry_drop(client, machine, bin_no)
        last = r.get_json()["camera_check"]["parts"]["m1_push"]["last"]
        assert r.status_code == 200 and last["status"] == "ok" and abs(last["error"]) < 1
        assert camera_on.angle() == pytest.approx(90, abs=0.01)


def test_camera_calibrate_with_the_switch_off_starts_the_trim_again_at_zero(client, camera_on, machine):
    """Off, nothing is under the pusher's angles: not under the slider, and not under the
    sweep. A reference learned like that belongs to a trim of 0."""
    machine._save_trim("m1_push", -4.0)
    client.post("/api/machine/save", json={"camera_check": False})
    pusher = machine._kit.servo[2] = Recording()
    state = calibrate_and_save(client)
    assert min(pusher.sent) == 70 and max(pusher.sent) == 110 and pusher.sent[-1] == 90
    assert state["camera_check"]["on"] is False and state["camera_check"]["parts"]["m1_push"]["trim"] == 0.0
    client.post("/api/machine/save", json={"camera_check": True})
    client.post("/api/machine/move", json={"part": "m1_push", "position": "left"})
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert pusher.angle == 90
    r, _ = dry_drop(client, machine)
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["last"]["status"] == "ok"


def test_the_switch_flipped_during_the_sweep_makes_it_start_again(client, camera_on, machine):
    """Half the pictures with the trim under the pusher and half without don't make a reference."""
    machine._save_trim("m1_push", -4.0)

    def look(settle=0.0, timeout=0.5):
        if camera_on.looks == 8:
            machine.set_camera_check(False)
        return camera_on(settle, timeout)
    machine.look = look
    r = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"})
    cal = r.get_json()["calibrate"]
    assert r.status_code == 200 and cal["ok"] is False and cal["table"] == []
    assert cal["message"].startswith("The camera check was switched or its trim changed during the sweep")
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["pending"] is False
    assert client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).status_code == 400


def test_camera_calibrate_copes_with_a_sloppy_linkage(client, mault, machine):
    """8 degrees of play, and left and right 23 degrees from centre (a 3 degree last step):
    on the machine's own sweep, which reaches left only from above and right only from below."""
    client.post("/api/machine/save", json={"part": "m1_push", "position": "left", "angle": 67})
    client.post("/api/machine/save", json={"part": "m1_push", "position": "right", "angle": 113})
    machine.look = Linkage(machine, play=8, fixed=True)
    cal = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).get_json()["calibrate"]
    assert cal["ok"] and cal["dots"] == 2 and cal["fixed"] == 1, cal["message"]
    assert cal["slack"] == pytest.approx(8, abs=0.8)
    assert [row["angle"] for row in cal["table"]][:2] == [67, 70] and cal["table"][-1]["angle"] == 113


def test_dots_that_show_for_half_the_swing_still_put_the_pusher_right(client, mault, machine):
    """Nic's module on the real sweep (centre 90, left 70, right 110): Camera calibrate learns
    each dot where it shows, and a pusher that came back 7 degrees short is nudged back."""
    machine.look = Linkage(machine, fixed=True, shows={1: (60, 97), 0: (95, 120)})
    cal = client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).get_json()["calibrate"]
    assert cal["ok"] and cal["dots"] == 2 and cal["fixed"] == 1, cal["message"]
    assert "part of the swing" in cal["message"]
    client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"})
    machine.look.slip = -7
    r, _ = dry_drop(client, machine, 2)
    last = r.get_json()["camera_check"]["parts"]["m1_push"]["last"]
    assert last["status"] == "fixed", last
    assert last["error"] == pytest.approx(-7, abs=0.8) and abs(last["error_after"]) < 1.5


def test_camera_calibrate_says_why_it_will_not_start(client, mault, machine, sensors):
    calibrate = lambda part="m1_push": client.post("/api/machine/camera_calibrate", json={"part": part})
    pusher = machine._kit.servo[2] = Recording()
    machine.look = None
    r = calibrate()
    assert r.status_code == 503 and r.get_json()["error"] == "This computer has no camera on the machine: open the Pi's own page."
    machine.look = Linkage(machine, camera=False)
    r = calibrate()
    assert r.status_code == 503 and r.get_json()["error"].startswith("No camera picture")
    assert pusher.sent == []                                            # nothing moved for either
    machine.look = Linkage(machine)
    card_in_gate(client, sensors, True)
    r = calibrate()
    assert r.status_code == 400 and r.get_json()["error"] == "Take the card out of module 1 first."
    card_in_gate(client, sensors, False)
    assert calibrate("m1_paddle").status_code == 400 and calibrate("m9_push").status_code == 400
    client.post("/api/machine/save", json={"mault_modules": 1})
    r = calibrate("m2_push")
    assert r.status_code == 400 and r.get_json()["error"] == "No such pusher: m2_push"
    machine.run = "sort run"
    assert calibrate().status_code == 409
    machine.run = None
    client.post("/api/machine/save", json={"part": "m1_push", "position": "centre", "angle": 112})
    r = calibrate()
    assert r.status_code == 400 and r.get_json()["error"].startswith("Save the pusher's centre, left and right first (step 2)")
    client.post("/api/machine/save", json={"part": "m1_push", "position": "centre", "angle": 90})
    client.post("/api/machine/save", json={"part": "m1_push", "position": "left", "angle": 86})
    client.post("/api/machine/save", json={"part": "m1_push", "position": "right", "angle": 94})
    assert calibrate().status_code == 400                               # left and right only 8 degrees apart
    assert pusher.sent == [] and machine.look.looks == 0
    client.post("/api/machine/save", json={"model": "mk2"})
    r = calibrate()
    assert r.status_code == 400 and r.get_json()["error"] == "Camera calibrate is for the Mault sorter."


def test_the_switch_needs_a_reference_and_off_means_nothing_is_added(client, eye, machine):
    assert camera_state(client)["on"] is False
    r = client.post("/api/machine/save", json={"camera_check": True})
    assert r.status_code == 400 and r.get_json()["error"].startswith("Press Camera calibrate first")
    assert client.post("/api/machine/save", json={"camera_check": False}).status_code == 200      # off is always allowed
    client.post("/api/machine/camera_calibrate", json={})
    state = client.post("/api/machine/save", json={"camera_reference": True}).get_json()
    assert state["camera_check"]["on"] is False          # switched off by hand before: Save doesn't turn it on
    assert client.post("/api/machine/save", json={"camera_check": True}).get_json()["camera_check"]["on"] is True
    machine._save_trim("m1_push", -5.0)
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine._kit.servo[2].angle == 85
    assert client.post("/api/machine/save", json={"camera_check": False}).get_json()["camera_check"]["on"] is False
    client.post("/api/machine/move", json={"part": "m1_push", "position": "left"})
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine._kit.servo[2].angle == 90             # the trim is kept, but not used while it's off
    assert camera_state(client)["parts"]["m1_push"]["trim"] == -5.0
    eye.looks = 0
    assert client.post("/api/machine/drop", json={"bin": 1, "wait": False}).status_code == 200
    assert eye.looks == 0 and machine.check_pusher("m1_push") == {"status": "off"}


# --- on the machine: the check after every card ----------------------------------------------

def dry_drop(client, machine, bin_no=1):
    """A dry test drop; returns (the answer, every angle sent to module 1's pusher during it)."""
    pusher = machine._kit.servo[2]
    if not isinstance(pusher, Recording):
        fresh = Recording()
        fresh._angle = pusher.angle
        pusher = machine._kit.servo[2] = fresh
    pusher.sent.clear()
    r = client.post("/api/machine/drop", json={"bin": bin_no, "wait": False})
    return r, list(pusher.sent)


def test_a_pusher_that_came_back_right_costs_one_look_and_no_move(client, camera_on, machine):
    client.post("/api/machine/save", json={"camera_check": False})
    r, without = dry_drop(client, machine)
    assert r.status_code == 200 and camera_on.looks == 0
    client.post("/api/machine/save", json={"camera_check": True})
    r, with_check = dry_drop(client, machine)
    assert r.status_code == 200, r.get_json()
    assert with_check == without                      # exactly the same angles: nothing added, nothing extra
    assert camera_on.looks == 1
    cam = r.get_json()["camera_check"]
    assert cam["counts"] == {"ok": 1, "fixed": 0, "unsure": 0, "unseen": 0, "moved": 0, "stuck": 0}
    last = cam["parts"]["m1_push"]["last"]
    assert last["status"] == "ok" and abs(last["error"]) < 1 and last["tries"] == 0 and last["side"] == "left"
    assert last["text"].endswith("degrees off centre: fine.") and last["trim"] == 0.0 and last["ms"] >= 0
    assert [e for e in pusher_events() if "fine" in e["text"]] == []     # counted, not listed


def test_a_pusher_that_came_back_seven_degrees_off_is_nudged_back(client, camera_on, machine):
    camera_on.slip = 7
    r, sent = dry_drop(client, machine, 2)
    assert r.status_code == 200, r.get_json()
    state = r.get_json()
    part = state["camera_check"]["parts"]["m1_push"]
    last = part["last"]
    assert last["status"] == "fixed" and last["side"] == "right" and last["tries"] == 1
    assert last["error"] == pytest.approx(7, abs=0.7) and abs(last["error_after"]) < 1
    assert last["offset"] == pytest.approx(-7, abs=0.7)
    assert machine._kit.servo[2].angle == pytest.approx(90 - last["error"], abs=0.05)      # centre plus the offset
    assert camera_on.angle() == pytest.approx(90, abs=1)                    # so the pusher really stands at centre
    assert state["parts"]["m1_push"]["angle"] == 90                         # the page still shows the saved angle
    assert state["parts"]["m1_push"]["positions"] == {"centre": 90, "left": 70, "right": 110}
    assert "servos_mault" not in json.loads(settings_file().read_text())    # no saved position was written
    assert part["trim"] == -2.1 and part["nudge"] == pytest.approx(-4.9, abs=0.7)
    assert json.loads(settings_file().read_text())["pusher_camera"]["trim"] == {"m1_push": -2.1}
    assert machine.last_angles()["2"] == 90
    event = pusher_events()[-1]
    assert event["level"] == "info" and event["part"] == "m1_push" and event["trim"] == -2.1
    assert event["error"] == last["error"] and event["tries"] == 1
    assert re.match(r"Module 1's pusher came back [67]\.\d degrees off centre after a right push: nudged it back", event["text"])
    assert event["text"].endswith("Trim is now -2.1.")
    steps = [abs(b - a) for a, b in zip(sent, sent[1:])]
    assert max(steps) <= 2.5                                                # the nudge glides too
    assert camera_on.looks == 3                                             # one, one more to be sure, one after


def test_the_nudge_is_for_one_stay_and_the_trim_sits_under_every_angle(client, camera_on, machine):
    camera_on.slip = 7
    r, _ = dry_drop(client, machine)
    nudged = machine._kit.servo[2].angle
    assert nudged == pytest.approx(83, abs=0.7)          # still there after the drop's own last "centre"
    assert client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"}).status_code == 200
    assert machine._kit.servo[2].angle == nudged         # asked for centre again: the same stay
    state = client.post("/api/machine/move", json={"part": "m1_push", "position": "left"}).get_json()
    assert machine._kit.servo[2].angle == pytest.approx(70 - 2.1)        # the nudge is gone, the trim is under it
    assert state["parts"]["m1_push"]["angle"] == 70 and state["camera_check"]["parts"]["m1_push"]["nudge"] == 0.0
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine._kit.servo[2].angle == pytest.approx(90 - 2.1)
    state = client.post("/api/machine/move", json={"channel": 2, "angle": 100}).get_json()       # the slider
    assert machine._kit.servo[2].angle == pytest.approx(100 - 2.1) and state["parts"]["m1_push"]["angle"] == 100
    client.post("/api/machine/move", json={"channel": 2, "angle": None})
    assert machine._kit.servo[2].angle is None
    # every other part gets exactly its angle
    client.post("/api/machine/move", json={"part": "m1_paddle", "position": "open"})
    client.post("/api/machine/move", json={"part": "m2_push", "position": "right"})
    client.post("/api/machine/move", json={"channel": 0, "angle": 101})
    assert (machine._kit.servo[1].angle, machine._kit.servo[5].angle, machine._kit.servo[0].angle) == (50, 110, 101)
    assert client.post("/api/machine/home", json={}).status_code == 200
    assert machine._kit.servo[2].angle == pytest.approx(90 - 2.1) and machine._kit.servo[5].angle == 90


def test_a_steady_slip_ends_up_in_the_trim_and_the_nudging_stops(client, camera_on, machine):
    camera_on.slip = 7
    seen = []
    for _ in range(7):
        r, _ = dry_drop(client, machine)
        assert r.status_code == 200, r.get_json()
        seen.append(r.get_json()["camera_check"]["parts"]["m1_push"]["last"]["status"])
    assert seen[0] == "fixed" and seen[-3:] == ["ok", "ok", "ok"] and seen.count("fixed") <= 4
    part = camera_state(client)["parts"]["m1_push"]
    assert -7.5 <= part["trim"] <= -4 and part["nudge"] == 0.0
    assert abs(camera_on.angle() - 90) <= config.PUSHCAM_TOLERANCE + 0.5


def test_a_card_in_the_gate_skips_the_check_without_looking(client, camera_on, machine, sensors):
    client.post("/api/machine/save", json={"camera_check": False})
    _, without = dry_drop(client, machine)
    client.post("/api/machine/save", json={"camera_check": True})
    card_in_gate(client, sensors, True)               # a second card came down behind the first
    r, sent = dry_drop(client, machine)
    assert r.status_code == 200 and sent == without and camera_on.looks == 0
    cam = r.get_json()["camera_check"]
    assert cam["counts"]["unseen"] == 1 and cam["parts"]["m1_push"]["unseen_row"] == 1
    assert cam["parts"]["m1_push"]["last"]["why"] == "a card is in module 1's gate"
    assert len(pusher_events("warn")) == 1 and "check skipped, nothing moved" in pusher_events("warn")[0]["text"]
    card_in_gate(client, sensors, False)
    r, _ = dry_drop(client, machine)
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["unseen_row"] == 0 and camera_on.looks == 1


def test_a_moved_camera_never_trims_and_says_to_calibrate_again(client, camera_on, machine):
    client.post("/api/machine/save", json={"camera_check": False})
    _, without = dry_drop(client, machine)
    client.post("/api/machine/save", json={"camera_check": True})
    camera_on.scene_kw["shift"] = (8, 0)              # bumped a dot-width and a half sideways
    for n in range(1, 7):
        r, sent = dry_drop(client, machine)
        assert r.status_code == 200 and sent == without
        part = r.get_json()["camera_check"]["parts"]["m1_push"]
        assert part["last"]["status"] == "moved" and part["trim"] == 0.0 and part["nudge"] == 0.0 and part["unseen_row"] == n
        assert len(pusher_events("warn")) == (1 if n < 5 else 2)
    first, fifth = pusher_events("warn")
    assert first["text"].startswith("Camera calibrate needs doing again (the camera has moved: the dot on the plate is 8 px")
    assert fifth["text"].startswith("The camera hasn't been able to check Module 1's pusher for 5 cards in a row")
    assert json.loads(settings_file().read_text())["pusher_camera"]["trim"] == {"m1_push": 0.0}
    assert camera_state(client)["counts"]["moved"] == 6
    # A card over the slots next (just "couldn't see": the streak goes on, nothing new is
    # said), then the moved camera shows again: that change is said once more.
    health.reset()
    camera_on.scene_kw.update(shift=(0, 0), card=True)
    dry_drop(client, machine)
    assert pusher_events() == [] and camera_state(client)["parts"]["m1_push"]["last"]["status"] == "unseen"
    camera_on.scene_kw.update(shift=(8, 0), card=False)
    dry_drop(client, machine)
    assert [e["text"][:32] for e in pusher_events("warn")] == ["Camera calibrate needs doing aga"]
    # Camera calibrate done again with the camera where it is now: the old complaint goes, and the check works
    assert client.post("/api/machine/camera_calibrate", json={"part": "m1_push"}).get_json()["calibrate"]["ok"]
    assert camera_state(client)["parts"]["m1_push"]["last"]["status"] == "moved"      # not saved yet
    state = client.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).get_json()
    assert state["camera_check"]["parts"]["m1_push"] | {"reference": None} == {
        "reference": None, "pending": False, "trim": 0.0, "nudge": 0.0, "unseen_row": 0, "last": None}
    r, _ = dry_drop(client, machine)
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["last"]["status"] == "ok"


@pytest.mark.parametrize("shift, slip", [((0, 12), 0), ((3, 20), 0), ((0, 0), 7)])
def test_without_the_dot_on_the_plate_nothing_is_nudged_and_no_trim_is_kept(client, mault, machine, shift, slip):
    """Two finger dots only, as the machine was first marked. A camera knocked along the
    slots (the pusher standing perfectly right) reads as a pusher 4-7 degrees off. Nudging on
    that moved a good pusher off centre and kept it there as trim, up to the whole limit. So
    with no dot that stays put the check says what it reads, and that is all: the same goes
    for a pusher that really is off, because the camera can't know which it is."""
    eye = machine.look = Linkage(machine)             # no dot on the plate
    state = calibrate_and_save(client)
    cam = state["camera_check"]
    assert cam["on"] is True and cam["parts"]["m1_push"]["reference"]["fixed"] == 0
    client.post("/api/machine/save", json={"camera_check": False})
    _, without = dry_drop(client, machine)
    client.post("/api/machine/save", json={"camera_check": True})
    eye.scene_kw["shift"], eye.slip = shift, slip
    for n in range(1, 4):
        r, sent = dry_drop(client, machine)
        assert r.status_code == 200 and sent == without               # not one angle more than with the check off
        cam = r.get_json()["camera_check"]
        part = cam["parts"]["m1_push"]
        assert part["last"]["status"] == "unsure" and abs(part["last"]["error"]) > config.PUSHCAM_TOLERANCE
        assert part["trim"] == 0.0 and part["nudge"] == 0.0 and part["unseen_row"] == 0
        assert cam["counts"]["unsure"] == n and cam["counts"]["fixed"] == 0
        assert machine._kit.servo[2].angle == 90
    assert json.loads(settings_file().read_text())["pusher_camera"]["trim"] == {"m1_push": 0.0}
    said = pusher_events("warn")
    assert len(said) == 1                                             # when it starts, not for every card
    assert re.match(r"Module 1's pusher reads \d+\.\d degrees off centre after a left push, but was not nudged", said[0]["text"])
    assert "Draw a green dot on the plate between the slots, then press Camera calibrate." in said[0]["text"]
    problems = health.camera_check_problems(machine.state()["camera_check"])
    assert [(p["state"], p["text"]) for p in problems] == [("warn", part["last"]["text"])]
    assert problems[0]["fix"].startswith("Draw a green dot on the plate")
    # the dot is drawn, Camera calibrate done again: now it is put right
    eye.scene_kw["fixed"] = True
    state = calibrate_and_save(client)
    assert state["camera_check"]["parts"]["m1_push"]["reference"]["fixed"] == 1
    eye.slip = slip + 7                               # 7 degrees further off than when it was learned
    r, _ = dry_drop(client, machine)
    assert r.get_json()["camera_check"]["parts"]["m1_push"]["last"]["status"] == "fixed"
    assert health.camera_check_problems(machine.state()["camera_check"]) == []


def test_a_pusher_jammed_far_out_stops_the_drop_and_is_not_taken_for_a_moved_camera(client, camera_on, machine):
    camera_on.stuck_at = 128                          # 18 degrees past its saved right: off the end of what was swept
    r, sent = dry_drop(client, machine)
    assert r.status_code == 503 and r.get_json()["error"].startswith("Module 1's pusher did not move"), r.get_json()
    part = camera_state(client)["parts"]["m1_push"]
    assert part["last"]["status"] == "stuck" and part["last"]["error"] == pytest.approx(38, abs=4)
    assert part["trim"] == 0.0 and machine._kit.servo[2].angle == 90
    assert camera_state(client)["counts"]["moved"] == 0


def test_a_pusher_that_cannot_be_brought_back_stops_the_drop(client, camera_on, machine):
    camera_on.stuck_at = 98                           # held 8 degrees off, whatever it is sent
    r, sent = dry_drop(client, machine)
    assert r.status_code == 503
    error = r.get_json()["error"]
    assert error.startswith("Module 1's pusher did not move when the camera check nudged it (8.")
    assert "Bin 1 under Test moves" in error
    assert min(sent) >= 70 - 0.01 and max(sent) <= 110                    # the nudges stayed small
    # everything ends shut, the pusher back as it was, nothing learned
    assert machine._kit.servo[2].angle == 90 and machine._kit.servo[1].angle == 155 and machine._kit.servo[0].angle == 155
    state = client.get("/api/machine").get_json()
    part = state["camera_check"]["parts"]["m1_push"]
    assert part["trim"] == 0.0 and part["nudge"] == 0.0 and part["last"]["status"] == "stuck"
    assert state["camera_check"]["counts"]["stuck"] == 1
    bad = [e for e in health.EVENTS if e["level"] == "bad"]
    assert [(e["kind"], e["text"]) for e in bad] == [("pusher", error)]   # said once, and not as a plain "error"
    assert machine.run is None                                            # the page's buttons work again
    with pytest.raises(PusherOff, match="did not move"):
        machine.drop(1, wait_for_card=False)


def test_a_horn_slipped_a_tooth_stops_with_the_slipped_tooth_message(client, camera_on, machine):
    camera_on.slip = 19                               # it moves when nudged, but 15 degrees is all there is
    r, sent = dry_drop(client, machine, 2)
    assert r.status_code == 503 and "no room left to correct it (limit 15 degrees)" in r.get_json()["error"]
    assert "slipped a tooth" in r.get_json()["error"]
    assert min(sent) >= 90 - config.PUSHCAM_MAX_TRIM - 0.01
    assert machine._kit.servo[2].angle == 90 and camera_state(client)["parts"]["m1_push"]["trim"] == 0.0


def test_a_wild_saved_trim_is_cut_to_the_limit_and_angles_stay_in_the_safe_range(client, camera_on, machine):
    saved = json.loads(settings_file().read_text())
    saved["pusher_camera"]["trim"]["m1_push"] = 99
    machine._write(saved)
    assert camera_state(client)["parts"]["m1_push"]["trim"] == 15.0
    pusher = machine._kit.servo[2] = Recording()
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert pusher.angle == 105
    for asked in (160, 168, 170, 11, 10):
        client.post("/api/machine/move", json={"channel": 2, "angle": asked})
    assert max(pusher.sent) == 170 and min(pusher.sent) >= 10
    client.post("/api/machine/move", json={"channel": 2, "angle": 176})           # asked for by hand, past the safe end
    assert pusher.angle == 176                                                    # left as asked, not pushed further
    saved["pusher_camera"]["trim"]["m1_push"] = "lots"
    machine._write(saved)
    assert camera_state(client)["parts"]["m1_push"]["trim"] == 0.0


def test_the_settings_come_back_after_a_restart_and_junk_is_ignored(client, camera_on, machine):
    machine._save_trim("m1_push", -3.2)
    again = Machine()
    assert again.camera_check() == machine.camera_check()
    cc = again.camera_check()
    assert cc["on"] is True and cc["trim"] == {"m1_push": -3.2} and list(cc["ref"]) == ["m1_push"]
    again._kit = tm.FakeKit()
    again.set_angle(2, 90)
    assert again._kit.servo[2].angle == pytest.approx(86.8)      # the trim is under it straight away
    good = json.loads(settings_file().read_text())
    for junk in ("on", ["ref"], {"on": "yes", "ref": "m1_push", "trim": 5},
                 {"ref": {"m1_push": {"size": "big"}}, "trim": {"m1_push": -3}},
                 {"ref": {"m9_push": good["pusher_camera"]["ref"]["m1_push"]}}):
        machine._write(good | {"pusher_camera": junk})
        state = client.get("/api/machine").get_json()
        assert state["camera_check"]["on"] is False and state["camera_check"]["parts"]["m1_push"]["reference"] is None
        camera_on.looks = 0
        assert client.post("/api/machine/drop", json={"bin": 1, "wait": False}).status_code == 200
        assert camera_on.looks == 0 and machine._kit.servo[2].angle == 90
        assert client.post("/api/machine/save", json={"camera_check": True}).status_code == 400
    machine._write(good)
    assert camera_state(client)["on"] is True
    state = client.post("/api/machine/reset", json={}).get_json()
    assert state["model"] == "mault" and state["camera_check"]["on"] is False
    assert state["camera_check"]["parts"]["m1_push"]["reference"] is None
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine._kit.servo[2].angle == 90


def test_a_pusher_move_during_a_save_does_not_keep_the_old_trim(client, camera_on, machine, monkeypatch):
    """The switch is turned off while a run is gliding the pusher. A glide step that falls
    between "forget the trims" and "the new file is in place" read the old file back in, and
    the pusher kept its trim under every angle although the page said off."""
    machine._save_trim("m1_push", -6.0)
    machine.set_angle(2, 90)
    assert machine._kit.servo[2].angle == 84
    replace = Path.replace

    def slow_replace(tmp, target):
        if Path(target) == settings_file():
            machine.set_angle(2, 91)                  # the run's glide step, at the worst moment
        return replace(tmp, target)
    monkeypatch.setattr(Path, "replace", slow_replace)
    assert client.post("/api/machine/save", json={"camera_check": False}).status_code == 200
    monkeypatch.undo()
    assert machine.camera_check()["on"] is False
    for asked in (90, 70, 110):
        machine.set_angle(2, asked)
        assert machine._kit.servo[2].angle == asked


def test_a_trim_save_and_a_page_save_do_not_lose_each_other(client, camera_on, machine, monkeypatch):
    """The run's thread saves a trim after a nudge; at that moment an angle is saved on the
    Calibrate page. Each reads the whole file and writes it back, so one used to be able to
    undo the other. Now the second waits for the first."""
    page = threading.Thread(target=machine.save_position, args=("m1_paddle", "open", 61))
    write = machine._write

    def write_slowly(saved):
        if not page.ident:                            # the trim is read and about to be written: the page saves now
            page.start()
            page.join(0.05)
            assert page.is_alive()                    # ... and has to wait its turn
        write(saved)
    monkeypatch.setattr(machine, "_write", write_slowly)
    machine._save_trim("m1_push", -4.0)
    page.join(5)
    assert not page.is_alive()
    saved = json.loads(settings_file().read_text())
    assert saved["pusher_camera"]["trim"] == {"m1_push": -4.0}
    assert saved["servos_mault"]["m1_paddle"]["open"] == 61
    assert machine.servos()["m1_paddle"][1]["open"] == 61 and machine.camera_check()["trim"] == {"m1_push": -4.0}


@pytest.mark.parametrize("model", ["mk1", "mk2"])
def test_the_other_machines_know_nothing_of_it(client, machine, model, ref, monkeypatch):
    monkeypatch.setattr(config, "MK2_PUSH_SPEED", 20000)
    looks = []
    machine.look = lambda settle=0, timeout=0: looks.append(1)
    # even with a Mault reference and a trim lying in the settings file
    machine._write({"model": model, "pusher_camera": {"on": True, "ref": {"m1_push": ref}, "trim": {"m1_push": -6}}})
    state = client.get("/api/machine").get_json()
    assert state["model"] == model and state["camera_check"] is None
    assert machine.camera_check() == {"on": False, "ref": {}, "trim": {}}
    for part, (channel, positions) in machine.servos().items():
        for position, angle in positions.items():
            assert client.post("/api/machine/move", json={"part": part, "position": position}).status_code == 200
            assert machine._kit.servo[channel].angle == angle
    client.post("/api/machine/move", json={"channel": 2, "angle": 77})
    assert machine._kit.servo[2].angle == 77
    assert machine.check_pusher("m1_push") == {"status": "off"} and looks == []
    assert client.post("/api/machine/camera_calibrate", json={}).status_code == 400
    assert client.post("/api/machine/save", json={"camera_check": True}).status_code == 400
    assert looks == [] and machine._nudges == {}


def test_module_2_without_a_reference_is_left_alone(client, camera_on, machine):
    assert client.post("/api/machine/drop", json={"bin": 3, "wait": False}).status_code == 200
    assert camera_on.looks == 0 and machine._kit.servo[5].angle == 90
    cam = camera_state(client)
    assert cam["parts"]["m2_push"] == {"reference": None, "pending": False, "trim": 0.0, "nudge": 0.0,
                                       "unseen_row": 0, "last": None}
    assert sum(cam["counts"].values()) == 0
    assert machine.check_pusher("m2_push") == {"status": "off"}


def test_a_pusher_not_standing_at_its_centre_is_not_touched(client, camera_on, machine):
    machine.set_angle(2, None)                        # let go: it could be anywhere
    out = machine.check_pusher("m1_push")
    assert out["status"] == "unseen" and out["why"] == "the pusher isn't standing at its centre"
    assert camera_on.looks == 0 and machine._kit.servo[2].angle is None
    client.post("/api/machine/move", json={"part": "m1_push", "position": "left"})
    assert machine.check_pusher("m1_push")["status"] == "unseen" and machine._kit.servo[2].angle == 70
    client.post("/api/machine/move", json={"part": "m1_push", "position": "centre"})
    assert machine.check_pusher("m1_push", "left")["status"] == "ok" and camera_on.looks == 1


def test_no_picture_in_time_skips_the_check(client, camera_on, machine):
    camera_on.camera = False
    r, sent = dry_drop(client, machine)
    assert r.status_code == 200
    last = r.get_json()["camera_check"]["parts"]["m1_push"]["last"]
    assert last["status"] == "unseen" and last["why"] == "no picture from the camera"
    machine.look = None
    assert machine.check_pusher("m1_push")["why"] == "no camera on this computer"

    def broken(settle, timeout):
        raise OSError("the camera fell over")
    machine.look = broken
    assert machine.check_pusher("m1_push")["status"] == "unseen"        # a camera fault only ever skips the check
    assert machine._kit.servo[2].angle == 90


# The Mault drop and sort run tests of test_machine.py, and how many times each one pushes a
# card off module 1 with the gate reading empty (which is when the camera looks).
MAULT_TESTS = [
    (tm.test_mault_module_1_bin_opens_the_paddle_before_the_pusher_and_no_trapdoor, 1),
    (tm.test_mault_module_2_bin_lets_the_card_through_module_1_first, 0),
    (tm.test_mault_end_bin_opens_every_trapdoor_and_moves_no_pusher, 0),
    (tm.test_mault_waits_for_the_card_in_its_modules_gate_before_pushing, 0),
    (tm.test_mault_pushes_anyway_when_no_card_shows_in_the_gate, 1),
    (tm.test_a_dry_test_move_does_not_wait_for_a_card, 1),
    (tm.test_one_module_hides_module_2_and_its_bins, 0),
    (tm.test_mault_push_into_the_bin_jumps_and_the_way_back_glides, 1),
    (tm.test_mault_sort_run_feeds_reads_and_pushes_each_card, None),
    (tm.test_mault_sort_run_sends_a_bin_this_build_lacks_to_one_it_has, None),
    (tm.test_mault_sort_run_stops_when_the_hopper_is_empty, None),
    (tm.test_mault_sort_run_stops_with_a_card_still_on_the_module, None),
    (tm.test_mault_sort_run_sorts_a_card_already_in_the_gate_without_feeding, None),
]


@pytest.mark.parametrize("test, looks", MAULT_TESTS, ids=lambda t: getattr(t, "__name__", ""))
def test_the_mault_tests_pass_unchanged_with_the_check_on(test, looks, camera_on, machine, request):
    """The Mault drop and sort run tests in test_machine.py run there with the check off.
    Here the very same functions run again with Camera calibrate saved and the check on."""
    assert machine.camera_check()["on"] is True
    args = {name: request.getfixturevalue(name) for name in inspect.signature(test).parameters}
    test(**args)
    assert machine.camera_check()["on"] is True and machine.camera_counts["stuck"] == 0
    if looks is not None:
        assert camera_on.looks == looks and machine.camera_counts["ok"] == looks
    else:
        # the runs' fake module keeps its card in the gate until the whole drop is over, so
        # the check finds a card there and steps aside; the run goes on as it did. (The run may
        # still look at the empty module before a feed, to tell later that the card has gone.)
        assert machine.camera_counts["ok"] == machine.camera_counts["fixed"] == 0


# --- the camera hook, the page, the run, the server -------------------------------------------

def test_the_watcher_hands_out_the_picture_turned_but_not_cropped(db, machine):  # noqa: F811
    class Source:
        def __init__(self):
            self.asked = []

        def fresh(self, after, timeout):
            self.asked.append((after, timeout))
            return np.zeros((40, 60, 3), np.uint8)
    scanner = Scanner(db, None, source=None)
    watcher = FeedWatcher(scanner, machine)
    assert machine.look is None                      # nothing looks until the app wires it up
    assert watcher.look(0, 0.1) is None              # no camera
    scanner.source = object()
    assert watcher.look(0, 0.1) is None              # a phone's camera, the demo: no machine camera
    scanner.source = Source()
    scanner.rotate, scanner.crop = 270, [0.2, 0.2, 0.8, 0.8]
    before = time.monotonic()
    pic = watcher.look(0, 0.25)
    assert pic.shape == (60, 40, 3)                  # turned as on the Scan page, the whole picture
    after, timeout = scanner.source.asked[0]
    assert after >= before and timeout == 0.25       # a picture taken from now on, not an old one
    # and create_app wires it to the machine on the computer that has the camera
    wired = Machine()
    wired._kit = tm.FakeKit()
    create_app(Scanner(db, None, source=None), wired)
    assert wired.look.__func__ is FeedWatcher.look


def test_the_calibrate_page_has_the_camera_check(client, mault):
    page = client.get("/machine/calibrate").get_data(as_text=True)
    assert "Camera check" in page and "Camera calibrate" in page
    assert "Check the pusher with the camera on every card" in page
    assert 'id="camPanel"' in page and 'id="camSave"' in page and 'id="camCancel"' in page and 'id="camLast"' in page
    assert "/api/machine/camera_calibrate" in page
    # the last-check line names every kind of check it counts, and takes "5 in a row" from the sorter
    for word in ("fine", "nudged", "not nudged", "not seen", "stopped"):
        assert word in page
    assert "skips_warn" in page and "unseen_row || 0) >= 5" not in page
    state = client.get("/api/machine").get_json()["camera_check"]
    assert state["skips_warn"] == config.PUSHCAM_SKIPS_WARN and set(state["counts"]) == {
        "ok", "fixed", "unsure", "unseen", "moved", "stuck"}
    guide = (Path(__file__).parents[1] / "hardware" / "mault" / "MAULT.md").read_text()
    assert "## Camera check (the green dots)" in guide and "Camera calibrate" in guide


def test_a_sort_run_stops_on_a_pusher_that_is_off(db, machine, monkeypatch):  # noqa: F811
    from mtgscanner.sort_run import SortRun
    sentence = pc.describe("m1_push", {"status": "stuck", "why": "tries", "error": 9.0, "error_after": 6.0, "tries": 3})[0]

    class Watcher:
        def sort_one(self, *a, **k):
            raise PusherOff(sentence)
    run = SortRun(Watcher(), Scanner(db, None, source=None), machine)
    run.start(speed=0.5)
    run.thread.join(timeout=10)
    status = run.status()
    assert status["running"] is False and status["done"] == sentence     # the plain sentence, not "error: ..."
    assert len(status["cards"]) == 1
    assert machine.run is None                                           # released
    ended = [e for e in health.EVENTS if e["kind"] == "run"][-1]
    assert ended["level"] == "warn" and ended["text"] == "Sort run ended: " + sentence


class Module(tm.FakeModule):
    """test_machine's fake module and hopper, except that the card leaves the gate the moment
    the pusher swings out, as on the real machine (there it only leaves once the whole drop
    is over, which is after the camera has looked)."""

    def __init__(self, machine, monkeypatch, **kw):
        super().__init__(machine, monkeypatch, **kw)
        move = machine.move

        def pushing(part, position, **how):
            move(part, position, **how)
            if part.endswith("_push") and position in ("left", "right") and not self.stuck:
                self.in_gate = False
        monkeypatch.setattr(machine, "move", pushing)


def to_bin_1():
    """Bins page rules that send every unread card to bin 1 (the test scanner reads nothing)."""
    from mtgscanner import sort_rules
    return sort_rules.load() | {"fallback": 1}


def test_start_sorting_checks_the_pusher_after_every_card(camera_on, mault_one, machine, monkeypatch):
    client = mault_one
    camera_on.slip = 7                               # the pusher comes back 7 degrees over, every time
    module = Module(machine, monkeypatch, cards=6)
    assert client.post("/api/machine/sort", json={"max_cards": 6, "rules": to_bin_1()}).status_code == 200
    d = tm.sort_done(client)
    assert d["done"] == "did the 6 cards asked for", d
    assert module.drops == [1] * 6
    cam = camera_state(client)
    assert cam["counts"]["ok"] + cam["counts"]["fixed"] == 6 and cam["counts"]["unseen"] == cam["counts"]["stuck"] == 0
    assert 1 <= cam["counts"]["fixed"] <= 4          # nudged at first, then the trim had it
    part = cam["parts"]["m1_push"]
    assert part["last"]["status"] == "ok" and part["last"]["side"] == "left" and -7.5 <= part["trim"] <= -4
    assert abs(camera_on.angle() - 90) <= config.PUSHCAM_TOLERANCE + 0.5
    assert machine.run is None and machine.feeding is False


class Lingering(Module):
    """A card that slides off the gate sensor on a push but stays lying on module 1 for the
    first `lingers` pushes, and the camera over it drawing the card while it is there."""

    def __init__(self, machine, monkeypatch, eye, lingers=1, **kw):
        super().__init__(machine, monkeypatch, **kw)
        self.on, self.lingers, self.left = False, lingers, lingers
        feed, move = machine.feed, machine.move

        def fed(*a, **k):
            feed(*a, **k)
            if self.in_gate and not self.on:
                self.on, self.left = True, self.lingers

        def pushing(part, position, **how):
            move(part, position, **how)
            if part.endswith("_push") and position in ("left", "right") and self.on:
                if self.left:
                    self.left -= 1
                else:
                    self.on = False
        monkeypatch.setattr(machine, "feed", fed)
        monkeypatch.setattr(machine, "move", pushing)
        machine.look = lambda settle=0.0, timeout=0.5: (eye.__call__(settle, timeout) if not self.on
                                                        else scene(eye.angle(), fixed=True, card=True))


def test_a_card_pushed_off_the_sensor_but_still_on_the_module_is_pushed_again(camera_on, mault_one, machine,
                                                                               monkeypatch):
    """The gate sensor sees one spot: 7 cards in a row slid just off it, stayed on the module
    and were counted as sorted (2026-11-30). The camera now checks the module looks empty."""
    client = mault_one
    module = Lingering(machine, monkeypatch, camera_on, lingers=1, cards=2)
    client.post("/api/machine/sort", json={"max_cards": 2, "rules": to_bin_1()})
    d = tm.sort_done(client)
    assert d["done"] == "did the 2 cards asked for", d
    assert module.drops == [1, 1, 1, 1] and not module.on          # each card took a second push
    again = [e["text"] for e in health.EVENTS if e["kind"] == "sort" and "camera still sees it" in e["text"]]
    assert len(again) == 2


def test_a_card_that_stays_on_the_module_stops_the_run(camera_on, mault_one, machine, monkeypatch):
    client = mault_one
    module = Lingering(machine, monkeypatch, camera_on, lingers=5, cards=3)
    client.post("/api/machine/sort", json={"rules": to_bin_1()})
    d = tm.sort_done(client)
    assert d["done"].startswith("a card is still on the module after the push"), d
    assert module.drops == [1] * config.MAULT_DROP_TRIES and module.on                    # no second card fed on top of it
    assert machine.run is None and machine.feeding is False


def test_without_camera_calibrate_the_gate_sensor_alone_says(mault_one, machine, monkeypatch, eye):
    """No reference yet: nothing says where the module is in the picture, so the camera keeps out of it."""
    client = mault_one
    module = Lingering(machine, monkeypatch, eye, lingers=5, cards=2)
    client.post("/api/machine/sort", json={"max_cards": 2, "rules": to_bin_1()})
    d = tm.sort_done(client)
    assert d["done"] == "did the 2 cards asked for" and module.drops == [1, 1]
    assert machine.module_picture() is None


def test_start_sorting_stops_on_a_pusher_it_cannot_bring_back(camera_on, mault_one, machine, monkeypatch):
    client = mault_one
    camera_on.stuck_at = 98                          # caught on something, 8 degrees off
    module = Module(machine, monkeypatch, cards=5)
    client.post("/api/machine/sort", json={"rules": to_bin_1()})
    d = tm.sort_done(client)
    assert d["done"].startswith("Module 1's pusher did not move when the camera check nudged it (8."), d
    assert "error" not in d["done"][:8]
    assert module.drops == [1] and len(d["cards"]) == 1          # stopped there: no second card was fed onto it
    assert module.log.count("pulse") == module.pulses
    assert machine.run is None and machine.feeding is False
    assert machine._kit.servo[2].angle == 90 and machine._kit.servo[1].angle == 155     # put back, shut
    ended = [e for e in health.EVENTS if e["kind"] == "run"][-1]
    assert ended["level"] == "warn" and ended["text"] == "Sort run ended: " + d["done"]
    assert [e["kind"] for e in health.EVENTS if e["level"] == "bad"] == ["pusher"]


def test_start_sorting_carries_on_when_the_dots_cannot_be_seen(camera_on, mault_one, machine, monkeypatch):
    client = mault_one
    camera_on.scene_kw["dark"] = True                # the lights went off
    module = Module(machine, monkeypatch, cards=3)
    client.post("/api/machine/sort", json={"max_cards": 3, "rules": to_bin_1()})
    d = tm.sort_done(client)
    assert d["done"] == "did the 3 cards asked for" and module.drops == [1] * 3
    cam = camera_state(client)
    assert cam["counts"]["unseen"] == 3 and cam["parts"]["m1_push"]["unseen_row"] == 3
    assert cam["parts"]["m1_push"]["trim"] == 0.0 and machine._kit.servo[2].angle == 90
    assert len(pusher_events("warn")) == 1           # said once, not for every card


def test_the_server_only_passes_the_camera_check_on_to_the_pi(db, client, eye, machine):  # noqa: F811
    """The Pi has the camera and the servos. The server's Calibrate page presses the same
    buttons, and every one of them is done by the Pi."""
    remote = RemoteMachine("http://10.0.0.247:5000", key="")
    remote.http = Wire(client)
    server = create_app(Scanner(db, None, source=None), remote).test_client()
    assert not hasattr(remote, "look") and not hasattr(remote, "check_pusher")      # it can't look for itself
    r = server.post("/api/machine/save", json={"camera_check": True})
    assert r.status_code == 400 and r.get_json()["error"].startswith("Press Camera calibrate first")     # the Pi's no
    pusher = machine._kit.servo[2] = Recording()
    r = server.post("/api/machine/camera_calibrate", json={"part": "m1_push"})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()
    assert out["remote"] == "http://10.0.0.247:5000"
    assert out["calibrate"]["ok"] and out["calibrate"]["preview"].startswith("data:image/jpeg;base64,")
    assert len(out["calibrate"]["table"]) == 11
    assert min(pusher.sent) == 70 and max(pusher.sent) == 110 and eye.looks == 22     # the Pi's servo, the Pi's camera
    assert out["camera_check"]["parts"]["m1_push"]["pending"] is True
    state = server.post("/api/machine/save", json={"camera_reference": True, "pusher": "m1_push"}).get_json()
    assert state["camera_check"]["on"] is True and machine.camera_check()["on"] is True
    assert "m1_push" in json.loads(settings_file().read_text())["pusher_camera"]["ref"]
    state = server.post("/api/machine/save", json={"camera_check": False}).get_json()
    assert state["camera_check"]["on"] is False and machine.camera_check()["on"] is False
    server.post("/api/machine/save", json={"camera_check": True})
    eye.slip = 7
    assert server.post("/api/machine/drop", json={"bin": 1, "wait": False}).status_code == 200
    shown = server.get("/api/machine").get_json()["camera_check"]
    assert shown == machine.state()["camera_check"] and shown["parts"]["m1_push"]["last"]["status"] == "fixed"
    eye.slip, eye.stuck_at = 0, 99
    r = server.post("/api/machine/drop", json={"bin": 1, "wait": False})
    assert r.status_code == 503 and r.get_json()["error"].startswith("Module 1's pusher did not move")
