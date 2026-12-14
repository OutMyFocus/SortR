"""The live picture moves at the camera's pace, not the scanner's (Nic, 2026-12-14: the Pi
camera's "latency and frames are terrible"). The page saw a picture only once the scanner had
finished recognizing it, a few times a second on the Pi; now each picture is shown as it's taken."""

import threading
import time

import numpy as np

from app import Scanner, create_app
from mtgscanner import config
from mtgscanner.camera import CameraSource
from test_scanner import db  # noqa: F401  (db is a fixture)


class Camera(CameraSource):
    """A camera taking a new picture every `gap` seconds, with no hardware."""

    def __init__(self, gap=0.01):
        self.index, self.name, self.format, self.size = 0, "test", "MJPG", (320, 240)
        self._cond = threading.Condition()
        self._frame, self._seq, self._given, self._stop = None, 0, 0, False
        self.taken_at, self.camera_fps = 0.0, None
        self.cap = None
        self._thread = threading.Thread(target=self._take, args=(gap,), daemon=True)
        self._thread.start()

    def _take(self, gap):
        n = 0
        while not self._stop:
            n += 1
            frame = np.full((240, 320, 3), n % 250, np.uint8)
            with self._cond:
                self._frame, self.taken_at, self._seq = frame, time.monotonic(), self._seq + 1
                self._cond.notify_all()
            time.sleep(gap)

    def release(self):
        self._stop = True
        with self._cond:
            self._cond.notify_all()


def test_newest_does_not_take_the_picture_from_the_scanner():
    cam = Camera()
    try:
        n, frame = cam.newest(0, 1.0)
        assert frame is not None and n >= 1
        assert cam.read() is not None            # the scanner still gets it
        later, _ = cam.newest(n, 1.0)
        assert later > n
    finally:
        cam.release()


def test_the_picture_moves_while_a_card_is_being_recognized(db, monkeypatch):  # noqa: F811
    """A slow recognize (half a second here) used to freeze the picture for that long."""
    scanner = Scanner(db, None, source=Camera())
    scanner.process = lambda frame: time.sleep(0.5)
    scanner._still = lambda frame: False
    threading.Thread(target=scanner.run, daemon=True).start()
    try:
        scanner.watch()
        seen, start, numbers = -1, time.monotonic(), set()
        while time.monotonic() - start < 1.0:
            seen = scanner.wait_picture(seen, 0.5)
            numbers.add(scanner.preview()[0])
        assert len(numbers) >= 10                  # many pictures a second, not 2
        assert scanner.live_on()
    finally:
        scanner.stop()


def test_the_live_view_stops_when_nobody_looks(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "LIVE_IDLE_SECONDS", 0.2)
    scanner = Scanner(db, None, source=Camera())
    try:
        scanner.watch()
        time.sleep(0.1)
        assert scanner._live_thread.is_alive()
        time.sleep(0.5)
        assert not scanner._live_thread.is_alive() and not scanner.live_on()
    finally:
        scanner.stop()


def test_the_page_gets_one_new_picture_at_a_time(db):  # noqa: F811
    scanner = Scanner(db, None, source=Camera(gap=0.02))
    client = create_app(scanner).test_client()
    try:
        first = client.get("/api/live")
        if first.status_code == 204:          # the live view had only just started
            first = client.get("/api/live?after=" + first.headers["X-Picture"])
        assert first.status_code == 200 and first.mimetype == "image/jpeg"
        assert first.headers["Cache-Control"] == "no-store" and first.data[:2] == b"\xff\xd8"
        n = int(first.headers["X-Picture"])
        nxt = client.get(f"/api/live?after={n}")
        assert int(nxt.headers["X-Picture"]) > n    # waits for a newer one, never the same again
    finally:
        scanner.stop()


def test_the_pi_sends_its_count_with_each_live_picture(db):  # noqa: F811
    """The server learns of each new card from the count riding along with the full stream."""
    scanner = Scanner(db, None, source=Camera(gap=0.02))
    scanner.card_arrivals = lambda: 7
    res = create_app(scanner).test_client().get("/stream.mjpg?full=1", buffered=False)
    try:
        first = next(iter(res.response))
        assert b"X-Card-Arrivals: 7\r\n" in first.split(b"\xff\xd8")[0]
    finally:
        res.close()
        scanner.stop()


def test_a_card_sliding_in_slowly_still_counts_as_moving(db, monkeypatch):  # noqa: F811
    """At the full frame rate each picture changes only a little from the one before; the
    change since LIVE_MOTION_GAP ago is big enough."""
    monkeypatch.setattr(config, "LIVE_MOTION_GAP", 0.05)
    scanner = Scanner(db, None, source=None)
    level = float(config.ARRIVAL_MOTION_LEVEL)
    step = max(1, int(level / 2))           # each picture: half the level brighter
    moved = []
    for i in range(8):
        moved.append(scanner._picture_moved(np.full((240, 320, 3), 60 + i * step, np.uint8)))
        time.sleep(0.03)
    assert not moved[1] or step >= level    # one picture to the next: too small on its own
    assert any(moved[2:])                   # but against the picture before: a move
    still = Scanner(db, None, source=None)
    assert not any(still._picture_moved(np.full((240, 320, 3), 60, np.uint8)) for _ in range(5))


class StillCamera(Camera):
    """A camera whose picture never changes (30 pictures a second, all the same but for
    the sensor's noise), until `move()` puts something in it."""

    def _take(self, gap):
        rng = np.random.default_rng(1)
        self.thing = 0
        while not self._stop:
            frame = np.clip(120 + rng.normal(0, 4, (240, 320, 3)), 0, 255).astype(np.uint8)
            if self.thing:
                frame[40:140, 60:60 + self.thing] = 230
            with self._cond:
                self._frame, self.taken_at, self._seq = frame, time.monotonic(), self._seq + 1
                self._cond.notify_all()
            time.sleep(gap)

    def move(self):
        self.thing += 12


def test_a_still_picture_is_sent_a_few_times_a_second_not_every_time(db, monkeypatch):  # noqa: F811
    """The server watches the sorter's camera all day. Every picture, 20 a second, was
    turned, straightened and packed for it, also when nothing moved: most of one of the
    Pi's four cores, while the Pi was reading cards (2026-12-14). A picture that shows the
    same as the last one sent now goes out every LIVE_STILL_SECONDS; anything moving still
    goes out at once."""
    monkeypatch.setattr(config, "LIVE_STILL_SECONDS", 0.25)
    cam = StillCamera(gap=0.01)
    scanner = Scanner(db, None, source=cam)
    sent = []
    publish = scanner._publish
    monkeypatch.setattr(scanner, "_publish", lambda frame, arrivals=-1: (sent.append(time.monotonic()), publish(frame, arrivals)))
    try:
        scanner.stream_viewers = 1                  # the server's stream is open
        scanner.watch()
        time.sleep(1.1)
        still = len(sent)
        assert 3 <= still <= 8                      # about 4 a second, of the camera's 100
        sent.clear()
        end = time.monotonic() + 0.5
        while time.monotonic() < end:
            cam.move()                              # a card sliding in
            time.sleep(0.03)
        assert len(sent) >= 8                       # every step of it
    finally:
        scanner.stream_viewers = 0
        scanner.stop()
