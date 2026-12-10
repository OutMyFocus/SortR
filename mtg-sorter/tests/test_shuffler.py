"""The card shuffler: which pocket each card goes into, a whole shuffle on fake hardware, and the page."""

import itertools
import random
import time as real_time
from collections import Counter

import pytest

from app import Scanner, create_app
from mtgscanner import config, logins, shuffler as S
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")


# --- the plans --------------------------------------------------------------------------------


@pytest.mark.parametrize("n,b", [(2, 2), (4, 2), (5, 3), (40, 7), (60, 8), (99, 10), (100, 10), (101, 11), (144, 12)])
def test_base_is_the_smallest_square_that_fits(n, b):
    assert S.base_for(n) == b and b <= S.POCKETS


def test_too_many_cards_for_a_perfect_shuffle():
    with pytest.raises(ValueError):
        S.base_for(145)


@pytest.mark.parametrize("n", [7, 40, 60, 99, 100, 144])
def test_perfect_shuffle_puts_every_card_in_its_new_place(n):
    r1, r2, order = S.plan_perfect(n, random.Random(n))
    b = S.base_for(n)
    assert max(r1) < b and max(r2) < b
    assert max(Counter(r1).values()) <= b and max(Counter(r2).values()) <= b + 1   # no pocket overfills
    deck = S.simulate(n, [r1, r2])
    assert [order[c] for c in deck] == list(range(n))


@pytest.mark.parametrize("reverse", [False, True])
def test_every_order_is_equally_likely(reverse):
    """All 24 orders of 4 cards, even when each pocket gives its cards back upside down."""
    n, runs, rng = 4, 24000, random.Random(1)
    seen = Counter()
    for _ in range(runs):
        r1, r2, _ = S.plan_perfect(n, rng)
        seen[tuple(S.simulate(n, [r1, r2], reverse_inside=reverse))] += 1
    assert len(seen) == 24
    assert all(abs(c - runs / 24) < 0.15 * runs / 24 for c in seen.values())


def test_reversed_pockets_still_give_one_to_one_results():
    n = 6
    results = set()
    for order in itertools.permutations(range(n)):
        r1, r2, _ = S.plan_perfect(n, order=list(order))
        results.add(tuple(S.simulate(n, [r1, r2], reverse_inside=True)))
    assert len(results) == 720


def test_quick_shuffle_fills_the_pockets_evenly():
    plan = S.plan_quick(100, random.Random(3))
    assert sorted(Counter(plan).values()) == [8] * 8 + [9] * 4


def test_pocket_angles_line_up_with_the_fins():
    assert S.Shuffler.load_angle(0) == 120 and S.Shuffler.load_angle(4) == 0 and S.Shuffler.load_angle(11) == 150
    assert S.Shuffler.exit_angle(0) == 330 and S.Shuffler.exit_angle(11) == 0


# --- fake hardware ----------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s
        real_time.sleep(0)


class Servo:
    def __init__(self):
        self.angle = None
        self.throttle = 0
        self.fraction = None


class Kit:
    def __init__(self):
        self.servo = [Servo() for _ in range(16)]
        self.continuous_servo = [Servo() for _ in range(16)]


class Pin:
    def __init__(self):
        self.value = 0

    def off(self):
        self.value = 0


class Sensor:
    def __init__(self, read):
        self.read = read

    @property
    def value(self):
        return self.read()


class FakeShuffler(S.Shuffler):
    """The wheel starts at a random angle; the dark mark is 4 degrees wide at physical 0."""

    def __init__(self, cards=12):
        self.kit_ = Kit()
        super().__init__(lambda: self.kit_)
        self.phys = random.Random(5).randrange(4076)
        self.hopper_cards = cards
        self.fed_at = []          # (pocket, wheel angle in degrees) at each card fed
        self._coils = [Pin() for _ in range(4)]
        self._home = Sensor(lambda: 1 if (self.phys % 4076) < 23 or (self.phys % 4076) > 4076 - 23 else 0)
        self._hopper = Sensor(lambda: 0 if self.hopper_cards > 0 else 1)

    def _step(self, n, ms=None):
        before = self.pos or 0
        super()._step(n, ms)
        self.phys += (self.pos or 0) - before

    def feed_one(self):
        super().feed_one()
        self.fed_at.append((self.pocket, (self.pos * 360 / 4076) % 360))
        self.hopper_cards -= 1


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(S, "time", c)
    return c


def wait(sh, phase):
    for _ in range(20000):
        if sh.phase == phase:
            return
        real_time.sleep(0.001)
    raise AssertionError(f"stuck in {sh.phase}: {sh.message}")


def test_home_finds_the_middle_of_the_mark(clock):
    sh = FakeShuffler()
    sh.home()
    assert sh.pos == 0 and abs(((sh.phys + 2038) % 4076) - 2038) <= 2


def test_a_perfect_shuffle_on_fake_hardware(clock):
    sh = FakeShuffler(cards=12)
    sh.start("perfect", 12)
    wait(sh, "pour")
    assert len(sh.fed_at) == 12
    for p, ang in sh.fed_at:      # the pocket was lined up with the hopper for every card
        assert abs((ang - S.Shuffler.load_angle(p) + 180) % 360 - 180) < 0.2
    assert sh.kit_.servo[9].angle == S.DEFAULTS["flap_closed"]
    sh.hopper_cards = 12
    sh.cont()
    wait(sh, "done")
    assert len(sh.fed_at) == 24 and not sh.message
    assert all(c.value == 0 for c in sh._coils)          # the motor is let go at the end
    assert sh.kit_.continuous_servo[8].throttle == 0


def test_short_deck_says_so(clock):
    sh = FakeShuffler(cards=10)
    sh.start("quick", 12)
    wait(sh, "done")
    assert "after 10 cards" in sh.message


def test_stop(clock):
    sh = FakeShuffler(cards=12)
    sh.start("perfect", 12)
    wait(sh, "pour")
    sh.stop()
    wait(sh, "stopped")
    assert not sh.busy()


def test_settings_are_checked_and_kept(tmp_path):
    sh = S.Shuffler()
    sh.update({"deck_size": 60, "step_dir": -1, "sensor_invert": 1})
    assert S.Shuffler().settings["deck_size"] == 60 and sh.settings["step_dir"] == -1 and sh.settings["sensor_invert"] is True
    with pytest.raises(ValueError):
        sh.update({"flap_open": 400})


# --- the page ---------------------------------------------------------------------------------


@pytest.fixture
def client(db):  # noqa: F811
    return create_app(Scanner(db, None, source=None)).test_client()


def test_page_and_state_without_hardware(client):
    assert client.get("/shuffler").status_code == 200
    s = client.get("/api/shuffler").get_json()
    assert s["ok"] is False and s["error"] and s["phase"] == "idle" and s["settings"]["deck_size"] == 100
    r = client.post("/api/shuffler/start", json={"mode": "perfect"})
    assert r.status_code == 503 and r.get_json()["error"]
    assert client.post("/api/shuffler/start", json={"mode": "perfect", "cards": 500}).status_code == 400
    assert client.post("/api/shuffler/settings", json={"deck_size": 60}).get_json()["settings"]["deck_size"] == 60


def test_shuffler_needs_the_machine_permission():
    assert logins.needed("GET", "/shuffler") == "machine"
    assert logins.needed("GET", "/api/shuffler") == "machine"
    assert logins.needed("POST", "/api/shuffler/start") == "machine"


def test_the_server_sends_the_shuffler_to_the_pi(db):  # noqa: F811
    from mtgscanner.remote_machine import RemoteMachine
    from test_pi_docker import Wire
    pi_client = create_app(Scanner(db, None, source=None)).test_client()
    remote = RemoteMachine("http://10.0.0.247:5000", key="")
    remote.http = Wire(pi_client)
    server = create_app(Scanner(db, None, source=None), remote).test_client()
    s = server.get("/api/shuffler").get_json()
    assert s["remote"] == "http://10.0.0.247:5000" and s["phase"] == "idle"
    r = server.post("/api/shuffler/settings", json={"deck_size": 40})
    assert r.status_code == 200 and pi_client.get("/api/shuffler").get_json()["settings"]["deck_size"] == 40
