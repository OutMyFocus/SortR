"""The scanner as an app in your web browser. It scans every card the camera sees.

    python app.py                  # the Pi camera (or webcam 0), then open http://localhost:5000
    python app.py --camera 1       # a different webcam (you can also switch on the page)
    python app.py --demo photos/   # no webcam: cycles through the photos in a folder

The page shows the live camera, the card it recognizes with its price and bin, this
session's cards, and a Photos tab where you can drop in pictures to scan. Cards are
saved to data/collection.csv, the same file scan.py uses (ready for Commander Vault).

It looks for cards anywhere in the picture. In Slots mode you draw a box for each card
position instead (a tray, an open box, spots marked on the mat) and it looks only there,
which also works for cards whose edges it can't find, like a card sitting in a box.

On the Raspberry Pi, run it with --host 0.0.0.0 and open http://<pi's address>:5000
from your laptop or phone.
"""

import argparse
import contextlib
import itertools
import json
import logging
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

# OpenCV refuses pictures bigger than this before it decodes them: a small file can claim
# to be a huge picture (a 0.7 MB PNG of 16000 x 16000 took 768 MB). 60 MP still lets a
# 48 or 50 MP phone photo through. Set before cv2 loads; the Dockerfile sets it too.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", "60000000")

import cv2
import numpy as np
from flask import Flask, Request, Response, abort, jsonify, make_response, request, send_file, send_from_directory
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException
from mtgscanner import camera as cameras_mod, config, deck_finds, deck_found, embedder, view
from mtgscanner.printings import FETCH_SECONDS, StockPictures
from mtgscanner.camera import BrowserSource, CameraSource, list_cameras  # noqa: F401  (tests patch these here)
from mtgscanner.captures import CaptureLog, true_card
from mtgscanner.collection import add_card, remove_entry, remove_last, set_finish
from mtgscanner.database import Card, Matcher, fingerprint_distance, open_matcher
from mtgscanner.vision import (_order_corners, skew, squared, bare_look, card_in_mask, changed_mask, changed_share, fill_outlines,
                               fingerprint, warp_card)
from mtgscanner.exchange import load_rate
from mtgscanner import accounts, applog, assets, backups, demo, exchange, logins, machine_account, offers, pi_sync, pile, prefs, price_watch, region, security, push, sort_rules, speed, system, wishlist
from mtgscanner.decks import deck_needs, name_key
from mtgscanner.history import add_history_routes
from mtgscanner.places import add_places_routes
from mtgscanner import review
from mtgscanner import foil as foil_signs
from mtgscanner.home import add_home_routes
from mtgscanner.kindle import add_kindle_routes
from mtgscanner.sets import add_sets_routes
from mtgscanner.news import add_news_routes
from mtgscanner.boosters import add_boosters_routes
from mtgscanner.bins import add_bins_routes
from mtgscanner.bins_check import add_check_routes
from mtgscanner.decks import add_deck_routes
from mtgscanner.allocation import add_allocation_routes
from mtgscanner.combos import add_combo_routes
from mtgscanner.deck_tokens import add_deck_token_routes
from mtgscanner.upgrades import add_upgrade_routes
from mtgscanner.deck_ideas import add_idea_routes
from mtgscanner.library import add_collection_routes, lookup
from mtgscanner.lights import Lights, add_lights_routes
from mtgscanner.auto_straighten import AutoStraighten
from mtgscanner.wishlist import add_wishlist_routes
from mtgscanner.precons import add_precon_routes
from mtgscanner.rulebook import add_rule_routes
from mtgscanner.page_trouble import add_trouble_routes
from mtgscanner import sealed
from mtgscanner.sealed import add_sealed_routes
from mtgscanner.play import add_play_routes
from mtgscanner.table import add_table_routes
from mtgscanner.vault import add_vault_routes
from mtgscanner.live import Live
from mtgscanner.feed_watch import add_feed_watch_routes
from mtgscanner.health import add_health_routes
from mtgscanner.tuning import add_tuning_routes
from mtgscanner.machine import Machine, add_machine_routes, home_at_startup
from mtgscanner.remote_machine import RemoteCameraSource, RemoteLights, RemoteMachine, remote_url
from mtgscanner.recognize import (Match, find_card_in_slot, find_cards, identify_card, identify_filled,
                                  identify_outlines, slide_network, slide_search)
from mtgscanner.sort_run import add_sort_run_routes
from mtgscanner import run_hook
from mtgscanner.passes import add_passes_routes
from mtgscanner.session_deck import add_session_deck_routes
from mtgscanner.sorter_session import SorterSession, merge as merge_session, most_valuable, to_csv as session_csv
from mtgscanner.sorting import card_price, choose_bin
from mtgscanner.system import ON_PI, add_system_routes
from mtgscanner.tracking import GONE_AFTER, Track, free_number, is_piece, pair_up
from mtgscanner.training import forget_all, ready_to_learn, train
from mtgscanner.vault_prices import VaultPrices, vault_line

WEB = Path(__file__).resolve().parent / "webui"
log = logging.getLogger("app")


# --- Camera sources -------------------------------------------------------------

# CameraSource and list_cameras live in mtgscanner/camera.py; they're imported into this
# module's namespace (tests swap them out here).
SETTINGS_FILE = (
    config.DATA_DIR / "app_settings.json"
)  # camera and "collect" picked on the page, for next time


def pinned_bare_files():
    """Where Bed is empty keeps the bare bed (Scanner.pin_bare_bed): the small grey picture
    and the view it was taken in."""
    return config.DATA_DIR / "bare_bed.png", config.DATA_DIR / "bare_bed.json"


class DemoSource:
    """Pretends to be a camera: shows each photo for a few seconds, with a blank gap
    in between (like taking one card away and putting the next one down)."""

    def __init__(self, folder: str, seconds: float = 4.0):
        exts = {".jpg", ".jpeg", ".png", ".webp"}
        self.frames = [
            cv2.imread(str(p))
            for p in sorted(Path(folder).iterdir())
            if p.suffix.lower() in exts
        ]
        self.frames = [f for f in self.frames if f is not None]
        if not self.frames:
            raise SystemExit(f"No photos found in {folder}")
        self.seconds = seconds
        self.start = time.time()
        h, w = self.frames[0].shape[:2]
        self.blank = np.full((h, w, 3), 235, np.uint8)
        self.taken_at = 0.0

    def read(self):
        time.sleep(0.05)
        self.taken_at = time.monotonic()
        t = (time.time() - self.start) % (len(self.frames) * self.seconds)
        i, into = divmod(t, self.seconds)
        return self.blank if into > self.seconds - 1 else self.frames[int(i)]


class WaitingForCamera:
    """Stands in for the camera when none opens at startup, so the page still loads and
    says so. Tries again every few seconds and hands the camera to the scanner once one
    opens. (The Pi camera only shows up after a reboot; a webcam can be plugged in live.)"""

    def __init__(self, index: int | None, seconds: float = 5.0):
        self.index, self.seconds = index, seconds
        self.on_found = None  # set to Scanner.use_source
        self._next_try = time.monotonic() + seconds

    def read(self):
        time.sleep(0.2)
        if time.monotonic() < self._next_try:
            return None
        self._next_try = time.monotonic() + self.seconds
        try:
            camera = startup_camera(self.index)
        except RuntimeError:
            return None
        print(f"Camera found: {camera.name}")
        if self.on_found:
            self.on_found(camera)
        else:
            camera.release()
        return None


# --- The scanner, running in the background ----------------------------------------

SESSION_SHOWN = 100  # cards of this session listed on the scanner page
def find_for(card, foil: bool, price, live=None) -> str | None:
    """What this card, not saved yet, could do for a deck of whoever is acting: a nicer copy
    or a better card to swap in (deck_finds.py), in a few words."""
    try:
        found = deck_finds.find(card, foil, price, deck_finds.for_rules(), ("nicer", "swap"), live=live)
    except Exception:
        return None
    return found["text"] if found else None


def needed_for(name: str) -> list[str]:
    """What you're looking for this card for, for whoever is acting: each saved deck still
    short of it, and the Bins page's wanted list while it's on. Empty when nothing needs it."""
    key = name_key(name)
    try:
        out = list(deck_needs().get(key, []))
    except Exception:
        out = []
    try:
        if key in sort_rules.wanted_counts(sort_rules.load()):
            w = sort_rules.load().get("wanted") or {}
            label = w.get("source") or "your wanted cards"
            if label not in out:
                out.append(label)
    except Exception:
        pass
    return out


FRAME_MAX_BYTES = 10 * 1024 * 1024   # the biggest picture a phone may send to /api/frame
PHOTO_MAX_BYTES = 60 * 1024 * 1024   # the biggest file the Photos tab looks at (a phone's photo is 3 to 15 MB)
JSON_MAX_BYTES = 32 * 1024 * 1024    # the most a button may send (a long import file is a few MB)
GUEST_SCANNERS = 6             # people who signed up by themselves scanning at once, all together (one phone each)
MOST_SCANNERS_EACH = 8         # phones and computers scanning at once for one person (see browser_camera)
CAMERA_TOKEN_MAX = 100         # the page makes up 36 letters (a UUID)
STREAM_RESEND_SECONDS = 2.0    # a still picture is sent again this often (see stream())
STREAM_GIVE_UP_SECONDS = 10.0  # a stream with no picture at all ends after this long
LIVE_WAIT_SECONDS = 2.0        # /api/live waits this long for a newer picture before answering
# Each saved card's number ("seq"), for every scanner: it starts from the time the app
# started, in ms, so it keeps going up after a restart and the page's alerts never wait.
_SAVE_NUMBERS = itertools.count(time.time_ns() // 1_000_000)


LOOK_SIZE = (24, 34)   # width, height of _bed_look


def _bed_look(crop):
    """The middle of the bed box (where a card covers the ribs), small, grey and blurred."""
    h, w = crop.shape[:2]
    middle = crop[int(h * 0.15):int(h * 0.85), int(w * 0.15):int(w * 0.85)]
    grey = cv2.cvtColor(middle, cv2.COLOR_BGR2GRAY) if middle.ndim == 3 else middle
    return cv2.resize(cv2.GaussianBlur(grey, (5, 5), 0), LOOK_SIZE, interpolation=cv2.INTER_AREA)


def look_likeness(a, b) -> float:
    """How alike two _bed_look pictures are, -1 to 1, whatever their brightness and contrast."""
    a = a.astype(np.float32).ravel()
    b = b.astype(np.float32).ravel()
    a -= a.mean()
    b -= b.mean()
    n = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / n if n > 1e-6 else 0.0


class BedBox(list):
    """The outlines of a card that only the bed box stands for (no edge of its own was
    found, see Scanner._whole_cards). The bed's own texture can give such a piece with
    no card there at all, so a bed box that doesn't match a card isn't kept as one."""


class FilledFrame(BedBox):
    """Where a card that fills the whole picture would be (vision.fill_outlines): a card
    held close to the phone has no edge of its own in the picture. Only a sure read
    counts as a card; anything less is dropped, as for the bed box."""


def _moved(small, last) -> bool:
    """Whether two small grey copies of the camera's picture show something else: a patch
    of it changed clearly (a card, a flap, a hand), or its light did."""
    diff = cv2.absdiff(small, last)
    return int(np.count_nonzero(diff >= config.LIVE_MOVED_LEVEL)) >= config.LIVE_MOVED_PIXELS or float(diff.mean()) >= 2.0


def _smooth(old: float | None, new: float, weight: float = 0.2) -> float:
    """A running average that follows changes gently (for the speed readout)."""
    return new if old is None else old + weight * (new - old)


def _side(quad) -> float:
    """An outline's size: the mean length of its four sides."""
    pts = np.asarray(quad, np.float32).reshape(4, 2)
    return float(np.mean([np.linalg.norm(pts[(i + 1) % 4] - pts[i]) for i in range(4)]))


def _stamp(when: float) -> str:
    """A time as add_card writes it ("Scanned at")."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(when))


class Scanner:
    """Looks at every card in the camera picture, all the time, in a background thread."""

    def __init__(self, matcher: Matcher, vault: VaultPrices | None, source, live: Live | None = None):
        self.matcher, self.vault, self.source, self.live = matcher, vault, source, live
        self.lights = None  # the RGB light bars (lights.py), which flash for saved, unsure and unknown cards
        self.lock = threading.Lock()
        # The latest camera picture for the page, made into a JPEG only when a page asks
        # for it (see the jpeg property): encoding every picture cost ~20 ms each on the
        # Pi even with no page open.
        self._preview_lock = threading.Lock()
        self._preview_frame = None   # the newest picture, not encoded yet
        self._preview = None         # the last one encoded
        self._frame_no = 0           # goes up with each picture published (_publish)
        self._preview_no = 0         # the number of the one in _preview
        self._pub_cond = threading.Condition()   # wakes the streams when a picture is published
        self.tap = None  # feed_watch.FrameTap: "Feed one card" watches the pictures through it
        self.frame_size = None  # (width, height) of the camera picture
        self.started = False  # True once the first picture arrived
        self.tracks: list[Track] = []  # the cards in view (see tracking.py)
        self._ids = itertools.count(1)
        self._table = 0   # goes up each time the tracks are forgotten (see process)
        # The Mault sorter's count of cards come into module 1 (Machine.arrivals, read through
        # card_arrivals on the Pi, sent along with each picture to the server). Each time it
        # goes up the table starts afresh, so a copy of the card before it is a new card,
        # not that card still lying there (Nic, 2026-12-09).
        self.card_arrivals = None    # () -> int, for this computer's own camera
        self._arrivals_seen = None   # the count the cards on the table belong to
        self.arrivals_full = None    # and the one that goes with jpeg_full
        self._moved_since_save = True   # the picture changed since the last card was saved
        self._arrival_waiting = None    # a count that came with a still picture waits till then (monotonic)
        self._motion_small = None       # small grey copy of the last picture, for that
        self.foil = False
        self.proxy = False  # every card saved is marked a proxy (scanning a proxy deck)
        self.auto = False
        # A pile that holds only some sets (set codes, lower case; none: any card). Its cards
        # are read as those sets' printings (pile(), recognize.identify_outlines); a card of
        # another set is still read, and marked (other_set). `sets_bin`: the bin a sort run
        # drops those into (None: the unread bin).
        self.sets: tuple[str, ...] = ()
        self.sets_bin = None
        self.mode = "auto"  # "auto": cards anywhere in the picture; "slots": only in the boxes you drew
        self.slots: list[
            list[float]
        ] = []  # each [x0, y0, x1, y1], as shares of the picture's width and height
        self.rotate = 0  # the camera picture turned clockwise this many degrees (view.py)
        self.crop: list[float] | None = None  # then cropped to this part of it; None = all of it
        self.straight = None  # then the camera's tilt and keystone undone (view.straighten_from)
        self._last_view = None  # the last picture after rotate and crop, before straightening
        self.auto_straight = config.AUTO_STRAIGHTEN  # straighten by itself from sure cards
        # Smallest outline that counts as a card, as a share of the picture (None:
        # config.MIN_CARD_AREA). Set from the card on the scan bed, it stops the scanner
        # reading an art or text box as a card of its own (Nic, 2026-11-08).
        self.min_card = None
        # Where a card lies on the bed, [x0, y0, x1, y1] as shares of the picture. With
        # min_card set, a card whose edge can't be found (a foil's black border lost in
        # glare) but whose art or text box shows there is read from this box instead.
        self.bed_box = None
        self.empty_bed = None   # fingerprint of the bare bed in the bed box (remember_empty_bed)
        # Where a card lies on the machine's bed, learned from the cards read for sure (4
        # corners as shares of the picture). A black-bordered card on the black bed often
        # gets half an outline, or one pulled to the side, and then doesn't read at all
        # (Nic, 2026-12-14: given its real edges, every card he fed read "sure"). Each card
        # lands in the same spot, so that spot is tried as one more outline of the card.
        self.card_spot = None
        self._spot_saved_at = 0.0
        self.empty_look = None  # the bare bed's middle, small and grey (_bed_look)
        self._seen = None       # the last picture as the scanner sees it (rotated, cropped, straightened)
        self.bare_bed = None    # the bed with no card on it, small and grey (note_bare_bed): a sort run's
                                # picture from just before each card, for vision.changed_mask
        # A sort run on this computer (sort_run.py) sets `sorting` while it goes, and pauses
        # the looks at the pictures (pause_looks) whenever it isn't reading a card.
        self.sorting = False
        self.look_paused = False
        self.confirming = False     # a sort run checks a read with a few more looks: locked cards get looked at too
        self.two_light = False        # a sort run's look at a glaring card: see _two_light_picture
        self.picture_locked = False   # exposure and colour held for a sort run (lock_picture)
        self._bare_refused = 0      # bare-bed pictures refused in a row (note_bare_bed)
        self._bare_candidate = None     # the last of those, and how many in a row looked alike
        self._bare_alike = 0
        self.bare_pin_stale = False     # the pressed bare bed no longer looks like the module
        # The bare bed as it was when Bed is empty was pressed (pin_bare_bed): kept on disk, so
        # it outlasts a restart and every run, and a run's own "bare" picture is only taken
        # when it looks like this one (Nic, 2026-12-16: "when I check the box that says the
        # bed is empty I want it to remember that's the bed and it doesn't have any cards").
        self.pinned_bare = None
        self._pinned_view = None    # the view (rotate, crop, straight) it was taken in
        self._load_pinned_bare()
        # The Mault sorter's run: its card is looked for anywhere in the picture, whatever
        # the Scan page's mode. Slots drawn for a table (or for another machine) aren't where
        # its card lies, and nobody sees the sorter's own Scan page to notice (its pages send
        # the browser on to the server): in the copy of the sorter here, not one card of a
        # run was read with a slot in the wrong place (2026-12-14).
        self.any_spot = False
        self._paused_seen = 0.0     # when a picture was last kept while paused
        self._table_at = 0.0        # when the tracks were last forgotten (time.monotonic)
        self._table_looks = 0       # the looks taken at cards since then
        self._found = None          # (picture, the outlines found in it) at the last look, for unread_picture
        self._bed_small = None  # the bed box, small and grey, on the last picture (_bed_still)
        self._bed_moved_at = 0.0
        self._fill_tried = 0.0  # when a card filling the whole picture was last looked for (_filled_or)
        self._auto_straight = AutoStraighten()
        self._pending_straight = None  # a new straightening, put in between cards
        self.outline = (
            46,
            119,
            232,
        )  # BGR; kept for scan.py-style drawing, the page draws its own outlines
        self.session: list[dict] = []
        self._next_source = None
        self.collect = False  # keep every scan in data/captures (see captures.py)
        self.learn = True  # learn each confirmed scan as soon as its card is taken away
        self.captures = CaptureLog(config.CAPTURES_DIR)
        # Who is scanning (a name typed on a phone), saved as each card's Source. Blank
        # for the machine itself.
        self.owner = ""
        # Whose collection the cards go into, once accounts are on (accounts.py): the
        # person a phone's scanner belongs to, or whoever used the machine last. None is
        # the owner's (and the only) collection.
        self.account = None
        # Whose scanner it is (a phone's or computer's, or a desk one): the person who
        # opened it. An admin can point it at someone else's collection ("Cards go
        # into" on the Scan page), so `account` and `by` can differ. None for the machine.
        self.by = None
        # A scanner fed by a phone's or computer's own camera (BrowserSource) lives in its
        # own thread next to the machine's. When its pictures stop it pauses, and after
        # `expire` seconds without any it stops and on_stop() drops it from the app.
        self.expire = 10 * 60.0
        self.stopped = False
        self.on_stop = None
        self.perf = {
            "fps": None,
            "ms_frame": None,
            "ms_find": None,
            "ms_identify": None,
            "frame_age_ms": None,
        }
        self._last_frame_time = None
        self._last_small = None       # a small grey copy of the last picture looked at
        self._last_look = 0.0         # when it was looked at (time.monotonic)
        self.jpeg_full = None         # the full-size picture, made only while someone streams ?full=1
        self.full_viewers = 0
        self.viewers_lock = threading.Lock()   # for full_viewers, counted by each open stream
        # The live view (_live): the pages get every camera picture on a thread of their own,
        # however long a card takes to recognize. Before, a picture was only shown once the
        # scanner had finished with it, so the Pi's picture moved at its recognizing speed
        # (a few pictures a second, each one late by that long), and a still picture only
        # 4 times a second (Nic, 2026-12-14: "the latency and frames are terrible").
        self.stream_viewers = 0       # open /stream.mjpg streams, previews and full ones
        self._viewed_at = 0.0         # when a page last asked /api/live (time.monotonic)
        self._live_thread = None
        self._motion_ref = None       # (small grey picture, when) for _picture_moved, LIVE_MOTION_GAP old
        workers = config.IDENTIFY_THREADS or min(8, os.cpu_count() or 2)
        self._pool = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="identify"
        )

    @property
    def jpeg(self) -> bytes | None:
        """The latest camera picture as a JPEG preview (None before the first one)."""
        return self.preview()[1]

    def preview(self) -> tuple[int, bytes | None]:
        """(its number, the latest picture as a JPEG preview). Encoded once per picture,
        however many pages look."""
        with self._preview_lock:
            if self._preview_frame is not None:
                self._preview, self._preview_frame = self._encode(self._preview_frame), None
                self._preview_no = self._frame_no
            return self._preview_no, self._preview

    @jpeg.setter
    def jpeg(self, value):
        with self._preview_lock:
            self._preview, self._preview_frame = value, None

    def use_source(self, source):
        """Switch cameras. The background thread makes the swap between frames."""
        with self.lock:
            pending, self._next_source = self._next_source, source
            current = self.source
        if pending is not None:  # switched twice before the first one took over
            pending.release()
        if isinstance(current, BrowserSource):
            current.release()  # stops its wait for a picture, so the swap happens right away

    def restore(self, saved: dict):
        """Settings kept from last time (see SETTINGS_FILE)."""
        self.collect, self.learn = (
            bool(saved.get("collect")),
            bool(saved.get("learn", True)),
        )
        self.mode = saved["mode"] if saved.get("mode") in ("auto", "slots") else "auto"
        self.slots = clean_slots(saved.get("slots") or []) or []
        self.sets, self.sets_bin = pile.clean_sets(saved.get("sets")) or (), pile.clean_bin(saved.get("sets_bin"))
        self.rotate = view.clean_rotation(saved.get("rotate", 0)) or 0
        self.crop = view.clean_box(saved["crop"]) if saved.get("crop") else None
        self.straight = view.clean_straighten(saved.get("straight")) if saved.get("straight") else None
        self.auto_straight = bool(saved.get("auto_straight", config.AUTO_STRAIGHTEN))
        self.min_card = clean_min_card(saved.get("min_card"))
        self.bed_box = view.clean_box(saved["bed_box"]) if saved.get("bed_box") else None
        self.card_spot = clean_spot(saved.get("card_spot"))
        try:
            empty = bytes.fromhex(saved["empty_bed"]) if saved.get("empty_bed") else None
        except (TypeError, ValueError):
            empty = None
        self.empty_bed = empty if empty and len(empty) == 64 else None
        try:
            look = np.frombuffer(bytes.fromhex(saved["empty_look"]), np.uint8) if saved.get("empty_look") else None
        except (TypeError, ValueError):
            look = None
        self.empty_look = look.reshape(LOOK_SIZE[1], LOOK_SIZE[0]) if look is not None and look.size == LOOK_SIZE[0] * LOOK_SIZE[1] else None

    def set_min_card_from_bed(self) -> float:
        """Look only for whole cards: the smallest card becomes MIN_CARD_FROM_BED of the
        biggest card seen now (the one on the bed). Raises ValueError with no card in
        view. Call with the lock held."""
        w, h = self.frame_size or (0, 0)
        tracks = [t for t in self.tracks if t.missing == 0] or list(self.tracks)
        if not tracks or not w or not h:
            raise ValueError("No card in view: lay one card on the bed, against the stop pins, and try again")
        locked = [t for t in tracks if t.status == "locked"] or tracks
        card = max(locked, key=lambda t: float(cv2.contourArea(np.asarray(t.corners, np.float32))))
        corners = np.asarray(card.corners, np.float32)
        share = float(cv2.contourArea(corners)) / float(w * h)
        value = clean_min_card(round(share * config.MIN_CARD_FROM_BED, 4))
        if value is None:
            raise ValueError("That card's outline doesn't look right: lay it flat on the bed and try again")
        self.min_card = value
        (x0, y0), (x1, y1) = corners.min(axis=0), corners.max(axis=0)
        self.bed_box = view.clean_box([x0 / w, y0 / h, x1 / w, y1 / h])
        self.empty_bed = self.empty_look = None   # measured in the old bed box: press Bed is empty again
        self.card_spot = None    # measured in the old picture
        self.forget_tracks()
        return value

    def view_settings(self) -> dict:
        """How the picture is turned, cropped and straightened, and Whole cards only: what a
        phone or computer page keeps for its camera and hands back next time (restore_view)."""
        return {"rotate": self.rotate, "crop": self.crop, "straight": self.straight,
                "auto_straight": self.auto_straight, "min_card": self.min_card, "bed_box": self.bed_box}

    def restore_view(self, saved) -> None:
        """Put back a view kept by view_settings (anything malformed is left plain). The bare
        bed isn't part of it. Call with the lock held."""
        saved = saved if isinstance(saved, dict) else {}
        self.rotate = view.clean_rotation(saved.get("rotate", 0)) or 0
        self.crop = view.clean_box(saved["crop"]) if saved.get("crop") else None
        self.straight = view.clean_straighten(saved.get("straight")) if saved.get("straight") else None
        self.auto_straight = bool(saved.get("auto_straight", False))
        self.min_card = clean_min_card(saved.get("min_card"))
        self.bed_box = view.clean_box(saved["bed_box"]) if saved.get("bed_box") and self.min_card is not None else None
        self.empty_bed = self.empty_look = None
        self.card_spot = None    # measured in the old picture
        self._auto_straight.reset()
        self._pending_straight = None
        self._last_small = None
        self.forget_tracks()

    def bed_settings(self) -> dict:
        """Whole cards only and the bare bed, as save_settings keeps them."""
        return {"min_card": self.min_card, "bed_box": self.bed_box,
                "empty_bed": self.empty_bed.hex() if self.empty_bed is not None else None,
                "empty_look": self.empty_look.tobytes().hex() if self.empty_look is not None else None,
                "card_spot": None if self.card_spot is None
                else [[round(float(x), 4), round(float(y), 4)] for x, y in self.card_spot]}

    def _bed_rect(self, frame):
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = self.bed_box[0] * w, self.bed_box[1] * h, self.bed_box[2] * w, self.bed_box[3] * h
        return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)

    def remember_empty_bed(self, frame=None, save: bool = True) -> bool:
        """Remember what the bare bed looks like inside the bed box, so the bed's own
        texture is never read as a card (Nic, 2026-11-09: the empty bed was read as
        Precise Redaction and saved again and again). `frame`: a picture as the scanner
        sees it, with nothing on the bed (default: the last one). False with no bed box
        or no picture."""
        frame = self._seen if frame is None else frame
        if not self.bed_box or frame is None:
            return False
        crop = warp_card(frame, self._bed_rect(frame))
        self.empty_bed = fingerprint(crop)
        self.empty_look = _bed_look(crop)
        if save:
            save_settings(empty_bed=self.empty_bed.hex(), empty_look=self.empty_look.tobytes().hex())
        return True

    def bed_lookalikes(self) -> set[str]:
        """The cards the bare bed itself reads closest to (its ribs read as Precise
        Redaction on Nic's bed, 2026-11-09). On the bed, a card with one of these names
        only counts when it's a sure match. Empty until the bare bed is known."""
        if self.empty_bed is None or self.matcher is None:
            return set()
        if getattr(self, "_lookalikes", (None,))[:2] != (self.empty_bed, self.sets):
            names = set()
            for matcher in {id(m): m for m in (self.matcher, Scanner.reading(self))}.values():   # a pile's cards too
                hit = matcher.rank(self.empty_bed, candidates=config.BED_LOOKALIKES)
                for cid, d in [(hit.id, hit.distance), *hit.candidates]:
                    card = matcher.get_card(cid) if cid else None
                    if card is not None and d <= config.CANDIDATE_DISTANCE:
                        names.add(card.name)
            self._lookalikes = (self.empty_bed, self.sets, names)
        return self._lookalikes[-1]

    def _screen(self, outlines, result):
        """A match the bare bed could have given (a bed lookalike, not sure, on the bed)
        is no card at all."""
        if isinstance(outlines, FilledFrame) and result is not None and result.card is not None \
                and result.confidence != "sure":
            # The whole picture read as a card, but not surely: likely a table, a binder
            # page or a hand. Not a card.
            return Match(result.corners, None, result.distance, result.margin, None, result.candidates)
        if (result is None or result.card is None or result.confidence == "sure"
                or not self.bed_box or self.frame_size is None):
            return result
        w, h = self.frame_size
        cx, cy = np.asarray(outlines[0], np.float32).mean(axis=0)
        x0, y0, x1, y1 = self.bed_box
        if not (x0 * w <= cx <= x1 * w and y0 * h <= cy <= y1 * h):
            return result
        if result.card.name not in self.bed_lookalikes():
            return result
        return Match(result.corners, None, result.distance, result.margin, None, result.candidates)

    def _bed_still(self, frame, bed) -> bool:
        """Whether the bed box has looked the same for config.BED_STILL_SECONDS."""
        small = cv2.resize(cv2.cvtColor(warp_card(frame, bed), cv2.COLOR_BGR2GRAY), (32, 45),
                           interpolation=cv2.INTER_AREA)
        now = time.monotonic()
        last, self._bed_small = self._bed_small, small
        if last is None or float(np.mean(cv2.absdiff(small, last))) >= config.BED_STILL_LEVEL:
            self._bed_moved_at = now
        return now - self._bed_moved_at >= config.BED_STILL_SECONDS

    def bed_is_empty(self, frame) -> bool:
        """Whether the bed box shows the bare bed remembered by remember_empty_bed."""
        if not self.bed_box or self.empty_bed is None:
            return False
        crop = warp_card(frame, self._bed_rect(frame))
        if fingerprint_distance(self.empty_bed, fingerprint(crop)) <= config.EMPTY_BED_DISTANCE:
            return True
        # The fingerprint misses the bare bed when the light bars dip (tower, 2026-11-09:
        # the bed read as Precise Redaction, "sure", in a dimmer picture). Its pattern of
        # ribs stays the same whatever the brightness; a card covers it.
        return (self.empty_look is not None
                and look_likeness(self.empty_look, _bed_look(crop)) >= config.EMPTY_BED_LIKENESS)

    def set_straight(self, on, corners=None):
        """Straighten the picture from the card on the bed now (True) or stop (False).
        `corners`: the card's 4 corners by hand, [[x, y], ...] as shares of the picture.
        Raises ValueError when there is no picture or no card in it. Call with the lock held."""
        self._pending_straight = None
        if not on:
            self.straight = None
            self._auto_straight.reset()
        else:
            frame = self._last_view
            if frame is None:
                raise ValueError("No camera picture yet")
            setting = view.straighten_from(frame, corners)
            if setting is None:
                raise ValueError("No card found: lay one card square on the bed, against the stop pins, and try again")
            from mtgscanner.auto_straighten import correction
            turn, stretch = correction(setting, setting["size"])
            if corners is None and (turn > config.AUTO_STRAIGHT_MAX_TURN or stretch > config.AUTO_STRAIGHT_MAX_STRETCH):
                # far more than the camera is off: the outline caught something else
                raise ValueError(f"That card's outline doesn't look right (it would turn the picture {turn:.1f}°): "
                                 "lay it square against the pins, or use a white-bordered card, and try again")
            self.straight = setting
        self._last_small = None   # the picture changes: look at the next one straight away
        self.forget_tracks()

    def set_view(self, rotate: int | None = None, crop=False):
        """Turn the picture to `rotate` degrees and/or crop it. `crop` is a box drawn on
        the picture as it shows now (so it zooms in further), None for the whole picture,
        False to leave it. Slots stay on the same spots of the table, and so does the bed
        box when the picture turns. A new crop turns Whole cards only off (its card size and
        bed box were measured on the old picture). Call with the lock held."""
        if rotate is not None and rotate != self.rotate:
            turns = (rotate - self.rotate) // 90
            if self.crop:
                self.crop = view.turn_box(self.crop, turns)
            self.slots = [view.turn_box(sl, turns) for sl in self.slots]
            if self.bed_box:
                # the card keeps its share of the picture, so min_card stays as it is
                self.bed_box = view.turn_box(self.bed_box, turns)
            self.empty_bed = self.empty_look = None   # the bare bed looks turned now: measure it again
            self.card_spot = None    # measured in the old picture
            self.rotate = rotate
        if crop is not False:
            old = self.crop
            new = None if crop is None else view.inside(crop, old)
            if new is not None and view.is_whole(new):
                new = None
            full = [view.inside(sl, old) for sl in self.slots]
            new = [round(v, 4) for v in new] if new else None
            if new != old:
                # the card on the bed is a different share of the new picture, somewhere else
                self.min_card = self.bed_box = None
                self.empty_bed = self.empty_look = None
                self.card_spot = None    # measured in the old picture
            self.crop = new
            self.slots = clean_slots([view.relative(sl, self.crop) for sl in full]) or []
            self.straight = None  # measured on the old picture: straighten again
        if rotate is not None:
            self.straight = None
        if rotate is not None or crop is not False:
            self._auto_straight.reset()
            self._pending_straight = None
            self._last_small = None
        self.forget_tracks()  # outlines and numbers belong to the old picture

    def _learn_spot(self, corners, sized: bool = False):
        """A card read for sure on the bed: move card_spot toward where it lay. Saved now
        and then, so it's known after a restart. `sized`: the outline is known to be tight on
        the card (read by its fingerprint, or sized by the slide reader); any other outline
        of another size than the spot's is left aside."""
        if not self.frame_size:
            return
        w, h = self.frame_size
        try:
            pts = _order_corners(np.asarray(corners, np.float32))
        except Exception:
            return
        sides = [float(np.linalg.norm(pts[i] - pts[(i + 1) % 4])) for i in range(4)]
        short, long_ = min(sides[0], sides[1]), max(sides[0], sides[1])
        if short <= 0 or not 1.2 <= long_ / short <= 1.65:
            return      # not a card's shape (88 x 63 mm is 1.4)
        if skew(pts) > float(config.CARD_SPOT_SKEW):
            return      # nor a rectangle: an outline that took in a shadow or lost a corner
        if cv2.contourArea(pts) < (self.min_card or 0) * w * h:
            return
        new = pts / np.array([w, h], np.float32)
        old = self.card_spot
        if old is not None and skew(old * np.array([w, h], np.float32)) > float(config.CARD_SPOT_SKEW):
            old = squared(old * np.array([w, h], np.float32)) / np.array([w, h], np.float32)   # a spot that had skewed
        if old is not None and not sized:
            was = _side(old * np.array([w, h], np.float32))
            if was > 0 and abs(_side(pts) / was - 1) > float(config.CARD_SPOT_SIZE_OFF):
                return      # not the size cards are here
        if old is not None and float(np.abs(old - new).max()) < 0.1:
            new = old * (1 - config.CARD_SPOT_WEIGHT) + new * config.CARD_SPOT_WEIGHT
        self.card_spot = new.astype(np.float32)
        now = time.monotonic()
        if old is None or now - self._spot_saved_at >= 30:
            self._spot_saved_at = now
            save_settings(card_spot=[[round(float(x), 4), round(float(y), 4)] for x, y in self.card_spot])

    @staticmethod
    def _near_spot(spot, shape, mask_shape, grow: float = 1.2):
        """255 in and around card_spot (grown `grow` times about its middle), 0 elsewhere, at
        a changed_mask's size."""
        h, w = shape[:2]
        quad = np.asarray(spot, np.float32)
        middle = quad.mean(axis=0)
        quad = (middle + (quad - middle) * grow) * np.array([mask_shape[1] / w, mask_shape[0] / h], np.float32)
        zone = np.zeros(mask_shape[:2], np.uint8)
        cv2.fillConvexPoly(zone, np.round(quad).astype(np.int32), 255)
        return zone

    def _spot_rect(self, frame):
        h, w = frame.shape[:2]
        spot = (self.card_spot * np.array([w, h], np.float32)).astype(np.float32)
        if skew(spot) > float(config.CARD_SPOT_SKEW):
            spot = squared(spot)
        return spot

    def _whole_cards(self, frame):
        """find_cards for "Whole cards only": outlines smaller than min_card (a card's art
        or text box) aren't cards. When only such a piece shows inside the bed box, the
        card's edge was lost (glare on a foil's black border), so the bed box is its outline.
        A whole card on the bed also gets the bed box as a second outline to try. Both only
        once the bare bed is known (remember_empty_bed), and never while the bed is bare."""
        h, w = frame.shape[:2]
        # Nothing covers a card on the bed, and its outlines were tuned as they are found:
        # no putting cards back together from their sides here (that's for a hand-held card).
        found = find_cards(frame, rebuild=False)
        least = self.min_card * w * h
        cards = [g for g in found if cv2.contourArea(np.asarray(g[0], np.float32)) >= least]
        if not self.bed_box:
            return cards
        x0, y0, x1, y1 = self.bed_box[0] * w, self.bed_box[1] * h, self.bed_box[2] * w, self.bed_box[3] * h
        bed = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)

        def on_bed(group):
            cx, cy = np.asarray(group[0], np.float32).mean(axis=0)
            return x0 <= cx <= x1 and y0 <= cy <= y1

        if self.empty_bed is None:
            # Without knowing what the bare bed looks like, the bed box can't be told apart
            # from the bed's own ribs, which read as a card (Nic, 2026-11-09: Precise
            # Redaction saved again and again). Only real outlines count until it's known.
            return cards
        if self.bed_is_empty(frame):
            # The bed box is the bare bed: anything outlined there is its ribs, not a card.
            return [g for g in cards if not on_bed(g)]
        if not self._bed_still(frame, bed):
            # Something is moving on the bed (a card sliding off, the tray tilting): half a
            # card and the ribs read as Precise Redaction there, ~2 s after each real card
            # (tower, 2026-11-09). The bed box only stands in for a card at rest.
            return cards
        # A black-bordered card on the black bed: only the coloured frame inside its border
        # stands out, a little under min_card on a smaller card. It's still where the card
        # is (grown back to the card's size, see config.OUTLINE_FACTORS), so it's tried as
        # one more outline of the card on the bed, never as a card of its own.
        frames = [o for g in found if on_bed(g)
                  and config.BED_FRAME_SHARE * least <= cv2.contourArea(np.asarray(g[0], np.float32)) < least
                  for o in g[:1]]
        spot = [self._spot_rect(frame)] if self.card_spot is not None else []
        if cards:
            # A whole outline on a foil is often a little off (a corner pulled in by glare),
            # and the bed box is exactly where a card lies: try it as well, best match wins.
            # On the Pi's unread cards (2026-11-09) the bed box read 3 of 6 the outline missed.
            # Where cards were read for sure before (card_spot) is tried too.
            return [[g[0], *spot, bed, *g[1:], *frames] if on_bed(g) else g for g in cards]
        if not any(on_bed(g) for g in found) and not spot:
            return []
        # Only pieces of the card were found, or nothing (a black border on the black bed),
        # but the bed isn't bare: the card lies where cards lie.
        return [BedBox([*spot, *frames, bed])]

    def _filled_or(self, cards, frame):
        """The cards found, and a card filling the whole picture (FilledFrame): looked for
        every config.FILL_TRY_SECONDS while no card in view reads (it's a few outlines
        more to read, which a picture of a table mustn't pay for every time), and on every
        picture while one is followed, in place of the pieces of it that show."""
        with self.lock:
            following = any(getattr(t, "filled", False) for t in self.tracks)
            reading = any(t.card is not None for t in self.tracks)
        now = time.monotonic()
        if not following and (reading or now - self._fill_tried < config.FILL_TRY_SECONDS):
            return cards
        self._fill_tried = now
        fills = fill_outlines(frame.shape)
        if not following:
            # Only a try: whatever else was found stays (an unknown card must keep being seen).
            return [*cards, FilledFrame(fills)]
        whole = cv2.contourArea(fills[0])
        rect = fills[0]
        # A card filling the picture is being followed: anything well inside it is a piece
        # of it (its art, its text box), not a card of its own.
        keep = [g for g in cards
                if cv2.contourArea(np.asarray(g[0], np.float32)) >= config.FILL_PIECE * whole
                or cv2.pointPolygonTest(rect, tuple(map(float, np.asarray(g[0], np.float32).mean(axis=0))), False) < 0]
        return [*keep, FilledFrame(fills)]

    def pile(self):
        """The card database as this scanner's pile sees it (Matcher.only), when sets are
        chosen for it; else None."""
        only = getattr(self.matcher, "only", None)
        if not self.sets or only is None:
            return None
        try:
            view = only(self.sets)
        except Exception:      # never let this stop a card being read: every card it is, then
            applog.problem(log, "The sets chosen for this pile couldn't be used")
            return None
        # None of the chosen sets is in this card database (the sorter's can be older than
        # the site's): every card it is, rather than a pile nothing can be part of
        return None if view is self.matcher or not getattr(view, "card_count", 1) else view

    def reading(self):
        """The matcher that reads this scanner's cards by their name or small print: the
        pile's (its names and printings first) when sets are chosen, else every card."""
        pile = getattr(self, "pile", None)      # (a stand-in scanner in a test has none)
        view = pile() if callable(pile) else None
        return self.matcher if view is None else view

    def set_sets(self, sets, sets_bin=False):
        """Choose the sets this scanner's pile holds (codes; none: any card), and, unless
        left as it is, the bin a sort run gives other sets' cards. Call with the lock held."""
        self.sets = tuple(sets or ())
        if sets_bin is not False:
            self.sets_bin = sets_bin
        self.forget_tracks()    # the cards on the table are read afresh

    def pause_looks(self, on: bool = True):
        """A sort run isn't reading a card right now (it is putting the module back, feeding
        a card or dropping one): take no looks at the pictures until it says so again. A look
        that reads nothing takes the Pi a second or more, and one started on the bare bed or
        on a card still sliding in was still going when the card had landed: the card waited
        for it, and often ran out of time unread (2026-12-14). The pictures still reach the
        pages meanwhile."""
        self.look_paused = bool(on)
        if not on:
            self._last_small = None     # look at the very next picture, whatever it looks like

    def _fresh_seen(self, timeout: float = 0.5):
        """A picture taken from now on, as the scanner sees it (turned, cropped and
        straightened), without taking it away from the scanner. The last picture the scanner
        saw when the camera can't hand one out that way."""
        fresh = getattr(self.source, "fresh", None)
        if callable(fresh):
            try:
                frame = fresh(time.monotonic(), timeout)
            except Exception:
                frame = None
            if frame is not None:
                if self.rotate or self.crop:
                    frame = view.apply(frame, self.rotate, self.crop)
                straight = self.straight
                return view.straighten(frame, straight) if straight else frame
        return self._seen

    def _two_light_picture(self):
        """One picture of the bed without a foil's shine: a picture under each of the two
        light bars alone (Lights.only), and at every spot the darker of the two. A shine is
        a reflection of a lamp, so it lies somewhere else under each bar, while the card's
        print is the same under both. Seen 2026-12-15: foils whose shine covered the art
        went unread at every brightness. None when the lights can't do it or a picture
        doesn't come; the lights stay on their last half until two_light is switched off
        (set_two_light), so the camera's exposure settles."""
        lights = self.lights
        if lights is None or not callable(getattr(lights, "only", None)):
            return None
        shots = []
        try:
            for half in ("a", "b"):
                lights.only(half)
                time.sleep(float(config.TWO_LIGHT_SETTLE))
                shot = self._fresh_seen(1.0)
                if shot is None:
                    return None
                shots.append(shot)
        except Exception:
            return None
        if shots[0].shape != shots[1].shape:
            return None
        return np.minimum(shots[0], shots[1])

    def lock_picture(self, on: bool) -> bool:
        """Hold the camera's exposure, gain and white balance for a sort run (config.
        CAMERA_LOCK_IN_RUNS); False when this camera can't."""
        lock = getattr(self.source, "lock_picture", None)
        try:
            self.picture_locked = bool(callable(lock) and lock(on)) and on
        except Exception:
            self.picture_locked = False
        return self.picture_locked

    def set_two_light(self, on: bool):
        """Start or end the looks under one light bar at a time (a sort run's glaring card)."""
        self.two_light = bool(on) and self.lights is not None and callable(getattr(self.lights, "only", None))
        if not self.two_light and self.lights is not None and callable(getattr(self.lights, "only", None)):
            try:
                self.lights.only(None)
            except Exception:
                pass
        self._last_small = None
        return self.two_light

    def card_details(self, track):
        """Foil or not, and the exact printing by the card's small print (card_details.py),
        for a card the scanner has read. Takes a second or so: not to be called with the
        lock held."""
        from mtgscanner import card_details
        with self.lock:
            card, corners = track.card, None if track.corners is None else np.array(track.corners, np.float32)
        frame = self._fresh_seen()
        return card_details.details(Scanner.reading(self), frame, corners, card)

    def read_by_name(self, since: float = 0.0, tried: list | None = None):
        """A sort run's card that its art didn't read: read its name off the picture
        (card_name.py) and make it a read card. The track of it, or None. Takes seconds:
        not to be called with the lock held. The picture as it is, and when the name isn't
        read off that, the one without a foil's shine (_two_light_picture): the lamps'
        glows lay right on the name of the foils that stayed unread (2026-12-16).
        `tried`: a list that gets what was read on the way."""
        from mtgscanner import card_name
        frame = self._fresh_seen()
        if frame is None:
            return None
        with self.lock:
            seen = [t for t in self.tracks if not t.missing and t.checked_time >= since and t.corners is not None]
            quads = [np.array(t.corners, np.float32) for t in seen]
            if self.card_spot is not None:
                quads.append(self._spot_rect(frame))
        seconds = embedder.timing("NAME_READ_SECONDS", 6.0)
        matcher = Scanner.reading(self)
        found = card_name.read(matcher, frame, quads, seconds, tried)
        if found is None and quads:
            merged = None
            try:
                merged = self._two_light_picture()
            finally:
                only = getattr(self.lights, "only", None)
                if callable(only):
                    only(None)
            if merged is not None and merged.shape == frame.shape:
                found = card_name.read(matcher, merged, quads, seconds, tried)
        if found is None:
            return None
        now = time.monotonic()
        with self.lock:
            track = next((t for t, q in zip(seen, quads) if q is found.corners or np.array_equal(q, found.corners)), None)
            if track is None or not any(t is track for t in self.tracks):
                track = Track(next(self._ids), free_number(self.tracks), found.corners)
                self.tracks.append(track)
            track.card, track.status, track.saved = found.card, "locked", False
            track.distance, track.margin, track.confidence = found.distance, 0, "likely"
            track.candidates, track.lookalikes, track.printing_pending = [], (), False
            track.streak_key, track.streak, track.streak_conf = found.card.id, 1, "likely"
            track.checked_at, track.checked_time, track.missing = track.center, now, 0
        return track

    def read_by_slide(self, since: float = 0.0):
        """A sort run's card that wasn't read while it lies where cards lie: slide a
        card-sized outline over that place until it reads (recognize.slide_search), then
        read it there as any card is (its printing too). The track of it, or None. Takes a
        second or two on the server, a few on the Pi: not to be called with the lock held.

        Seen on Nic's run of 2026-12-20: 8 of 79 cards, lying flat and clear, went unread.
        Each black-bordered card on the black module was outlined as its art box or text
        box, or as a skewed box reaching off the module, never as the card; read with its
        real outline, each read sure. Without card_spot (no card read on the bed yet) there
        is no card size to slide."""
        if self.card_spot is None:
            return None
        frame = self._fresh_seen()
        if frame is None:
            return None
        matcher = Scanner.reading(self)
        spot = self._spot_rect(frame)

        # Is the spot the size of a card? Checked on every card until it has stood three
        # times running, then now and then.
        self._size_checks = getattr(self, "_size_checks", 0) + 1
        steady = getattr(self, "_size_steady", 0)
        sizes = (tuple(config.SLIDE_NETWORK_SIZES)
                 if steady < 3 or self._size_checks % int(config.SLIDE_SIZE_EVERY) == 0 else ())
        resized = []

        def by_network(picture):
            corners = slide_network(matcher, picture, spot, time.monotonic() + float(config.SLIDE_NETWORK_SECONDS), sizes)
            if corners is None:
                return None
            if sizes:
                resized.append(abs(_side(corners) / max(_side(spot), 1.0) - 1) > 0.01)
            return corners, None

        # One allowance for the fingerprint's slides over both pictures: a card neither way
        # reads kept the sorter for 12 s a try, twice a card (2026-12-25).
        deadline = time.monotonic() + embedder.timing("SLIDE_SECONDS", 12.0)
        found = by_network(frame)
        if found is None:
            deadline += float(config.SLIDE_NETWORK_SECONDS) if embedder.get() is not None else 0.0
            found = slide_search(matcher, frame, spot, deadline=deadline)
        if found is None:
            merged = None
            try:
                merged = self._two_light_picture()
            finally:
                only = getattr(self.lights, "only", None)
                if callable(only):
                    only(None)
            if merged is not None and merged.shape == frame.shape:
                frame = merged
                found = by_network(frame)
                if found is None and (embedder.get() is None or time.monotonic() < deadline):
                    left = deadline if embedder.get() is not None else time.monotonic() + embedder.timing("SLIDE_SECONDS", 12.0)
                    found = slide_search(matcher, frame, spot, deadline=left)
        if found is None:
            return None
        corners, hit = found
        match = identify_outlines(matcher, frame, [np.asarray(corners, np.float32)], refine=False,
                                  wait=float(getattr(config, "SORT_PRINTING_WAIT", 1.5)) + 1.0)
        if match.card is None or match.confidence != "sure" or match.corners is None:
            return None
        now = time.monotonic()
        with self.lock:
            # The card's own track (seen since the feed, outlined wrong) becomes the read
            # one: a second track beside it would look like two cards on the module.
            seen = [t for t in self.tracks if not t.missing and t.checked_time >= since]
            track = seen[0] if seen else None
            for other in seen[1:]:
                if other.status != "locked":
                    self.tracks.remove(other)
            if track is None:
                track = Track(next(self._ids), free_number(self.tracks), np.asarray(match.corners, np.float32))
                self.tracks.append(track)
            track.corners = np.asarray(match.corners, np.float32)
            track.card, track.status, track.saved = match.card, "locked", False
            track.distance, track.margin, track.confidence = match.distance, match.margin, "sure"
            track.candidates = match.candidates
            track.lookalikes = tuple(getattr(match, "lookalikes", ()) or ())
            track.printing_lead = getattr(match, "printing_lead", 0)
            track.printing_pending = False
            track.streak_key, track.streak, track.streak_conf = match.card.id, 1, "sure"
            track.checked_at, track.checked_time, track.missing = track.center, now, 0
            track.seen = np.asarray(match.corners, np.float32)
            if resized:
                self._size_steady = 0 if resized[-1] else steady + 1
            self._learn_spot(match.corners, sized=True)
        return track

    def name_card(self, text: str, since: float = 0.0):
        """A sort run's card nobody could read, named by hand: make it a read card of that
        name (the printing the picture is closest to), for the run to save and bin. The
        track; ValueError when no card is called that. Nic, 2026-12-17: "if it can't
        identify the card can I have the option to manually put the name in"."""
        from mtgscanner import card_name
        matcher = Scanner.reading(self)
        name = card_name.typed(matcher, text)
        if name is None:
            raise ValueError(f"No card is called \"{str(text).strip()[:60]}\" (or more than one is close): check the spelling")
        frame = self._fresh_seen()
        with self.lock:
            seen = [t for t in self.tracks if not t.missing and t.checked_time >= since and t.corners is not None]
            quads = [np.array(t.corners, np.float32) for t in seen]
            if self.card_spot is not None and frame is not None:
                quads.append(self._spot_rect(frame))
        card, corners = card_name.typed_printing(matcher, frame, quads, name)
        if card is None:
            raise ValueError(f"No printing of {name} is in the card list")
        if corners is None:
            h, w = (frame.shape[:2] if frame is not None else (100, 100))
            corners = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
        elif frame is not None:
            embedder.learn(card.id, frame=frame, corners=corners)     # named by hand: the next one reads
        now = time.monotonic()
        with self.lock:
            track = next((t for t, q in zip(seen, quads) if q is corners), None)
            if track is None or not any(t is track for t in self.tracks):
                track = Track(next(self._ids), free_number(self.tracks), np.asarray(corners, np.float32))
                self.tracks.append(track)
            track.card, track.status, track.saved = card, "locked", False
            track.distance, track.margin, track.confidence = 0, 0, "likely"
            track.candidates, track.lookalikes, track.printing_pending = [], (), False
            track.streak_key, track.streak, track.streak_conf = card.id, 1, "likely"
            track.checked_at, track.checked_time, track.missing = track.center, now, 0
        return track

    def _view_key(self):
        return {"rotate": self.rotate, "crop": self.crop, "straight": self.straight}

    def _load_pinned_bare(self):
        try:
            meta = json.loads(pinned_bare_files()[1].read_text())
            look = cv2.imread(str(pinned_bare_files()[0]), cv2.IMREAD_GRAYSCALE)
        except (OSError, ValueError):
            return
        if look is not None and isinstance(meta, dict):
            self.pinned_bare, self._pinned_view = look, meta

    def pinned(self):
        """The bare bed pressed with Bed is empty, while the picture is still turned, cropped
        and straightened as it was then (else it shows another view: press again)."""
        if self.pinned_bare is None or self._pinned_view != json.loads(json.dumps(self._view_key())):
            return None
        return self.pinned_bare

    def pin_bare_bed(self, frame=None, save: bool = True) -> bool:
        """Bed is empty: remember the picture now as the bare bed for good (on disk with
        `save`). False with no picture."""
        if frame is None:
            frame = self._fresh_seen()
            frame = self._seen if frame is None else frame
        if frame is None:
            return False
        self.pinned_bare = bare_look(frame)
        self._pinned_view = json.loads(json.dumps(self._view_key()))
        # (a run under way starts again from it at its next card; outside a run nothing is
        # looked for by what changed, as before)
        self.bare_bed, self._bare_refused = None, 0
        self.bare_pin_stale, self._bare_candidate, self._bare_alike = False, None, 0
        if save:
            try:
                config.DATA_DIR.mkdir(exist_ok=True)
                cv2.imwrite(str(pinned_bare_files()[0]), self.pinned_bare)
                pinned_bare_files()[1].write_text(json.dumps(self._pinned_view))
            except OSError:
                pass
        return True

    def forget_pinned_bare(self, save: bool = True):
        self.pinned_bare = self._pinned_view = None
        if save:
            for f in (pinned_bare_files()[0], pinned_bare_files()[1]):
                try:
                    f.unlink()
                except OSError:
                    pass

    def note_bare_bed(self, on: bool = True) -> bool:
        """The sorter says no card is under the camera right now (its gate is clear, the
        next card not fed yet): remember a picture taken now, so the card that comes is
        found by what it changed (_with_changed). `on` False forgets it (the run is over)."""
        frame = self._fresh_seen() if on else None
        if frame is None:
            self.bare_bed, self._bare_refused = None, 0
            return False
        pinned = self.pinned()
        if pinned is not None:
            # Bed is empty was pressed: a new picture is the bare bed only when it looks like
            # that one where cards lie (the light drifts a little); else the pressed one is,
            # however many come in a row (a card lying there is never taken for the bed).
            try:
                changed = changed_mask(frame, pinned)
            except cv2.error:
                changed = None
            share = 1.0
            if changed is not None:
                mask = changed[0]
                share = (changed_share(mask, self._spot_rect(frame), frame.shape) if self.card_spot is not None
                         else cv2.countNonZero(mask) / float(mask.size))
            if share < config.BARE_NOT_BARE:
                self.bare_bed, self._bare_refused = bare_look(frame), 0
                self.bare_pin_stale, self._bare_candidate = False, None
                return True
            # Not like the pressed one: the pressed one is still the bed (a card lying there
            # is never taken for it, Nic 2026-12-16). But several such pictures in a row
            # that look like each other say the module itself looks different now (the
            # light, the camera, a part changed): the page then asks for a new press. Seen
            # 2026-12-20: the pressed picture no longer matched the module at all, so the
            # whole module counted as "changed" for every card.
            like_last = False
            if self._bare_candidate is not None:
                try:
                    again = changed_mask(frame, self._bare_candidate)
                except cv2.error:
                    again = None
                if again is not None:
                    m2 = again[0]
                    near = (changed_share(m2, self._spot_rect(frame), frame.shape) if self.card_spot is not None
                            else cv2.countNonZero(m2) / float(m2.size))
                    like_last = near < config.BARE_NOT_BARE
            self._bare_candidate = bare_look(frame)
            self._bare_alike = self._bare_alike + 1 if like_last else 1
            if self._bare_alike >= config.BARE_KEEP_MAX:
                self.bare_pin_stale = True
            self.bare_bed, self._bare_refused = pinned, self._bare_refused + 1
            return True
        old = self.bare_bed
        if old is not None and self._bare_refused < config.BARE_KEEP_MAX:
            # The gate reads clear as soon as the card has slid off its sensor, while the
            # card can still lie in view: a "bare" bed with the last card on it hid the next
            # card from the difference (only its edges changed), and clear cards were never
            # read (Vampire's Bite, 2026-12-15). The empty module looks the same every time,
            # so a picture that differs from the last bare one where cards lie is not kept.
            # A few in a row are: the camera or the light really changed then.
            try:
                changed = changed_mask(frame, old)
            except cv2.error:
                changed = None
            if changed is not None:
                mask = changed[0]
                if self.card_spot is not None:
                    share = changed_share(mask, self._spot_rect(frame), frame.shape)
                else:
                    share = cv2.countNonZero(mask) / float(mask.size)
                if share >= config.BARE_NOT_BARE:
                    self._bare_refused += 1
                    return True
        self.bare_bed, self._bare_refused = bare_look(frame), 0
        return True

    def card_gone(self) -> bool | None:
        share = self.card_left_share()
        return None if share is None else share < float(getattr(config, "CARD_GONE_SHARE", 0.2))

    def card_left_share(self) -> float | None:
        """After a sort run dropped its card: does the module look as it did before the
        card came (the picture kept by note_bare_bed), where cards lie? False: a card is
        still there. None: can't say (no bare picture, no picture now). The Mault sorter's
        gate sensor sees one spot only, and a crooked card caught in the floor door was
        counted as sorted (Nic, 2026-12-16)."""
        bare = self.bare_bed
        frame = self._fresh_seen() if bare is not None else None
        if frame is None:
            return None
        try:
            changed = changed_mask(frame, bare)
        except cv2.error:
            return None
        if changed is None:
            return None
        mask = changed[0]
        if self.card_spot is not None:
            share = changed_share(mask, self._spot_rect(frame), frame.shape)
        else:
            share = cv2.countNonZero(mask) / float(mask.size)
        return round(float(share), 3)

    def _with_changed(self, cards, frame):
        """The cards found, set against what changed since the bed was bare (a sort run's
        picture from just before the card was fed, note_bare_bed):

        * What looks the same as on the bare bed is no card (a screw, a slot, a label on the
          module), and no card fills the whole picture there: those are left out. Each cost
          a look that reads nothing, a second or more on the Pi, and could hide the card.
        * The outline of what changed, when that has a card's shape, is the card's first
          outline, or stands for the card when nothing was found there. Nic, 2026-12-14:
          black-bordered cards on the sorter's black bed got half an outline, one pulled to
          the side, or none, and were never read.
        * Something changed, but in no card's shape (the next card showing in the hopper's
          mouth as well, say): where cards were read before (card_spot) is tried."""
        bare = self.bare_bed
        if bare is None:
            return cards
        try:
            changed = changed_mask(frame, bare)
        except cv2.error:
            changed = None
        if changed is None:
            return cards
        mask, gain = changed
        spot = self._spot_rect(frame) if self.card_spot is not None else None
        if spot is not None:
            # Only what changed around where cards lie counts: with the bars dimmed for a
            # second look, the bars themselves and the module's sides changed too, and the
            # "card" found in that was the whole picture (Duty-Bound Dead, 2026-12-15).
            mask = cv2.bitwise_and(mask, self._near_spot(spot, frame.shape, mask.shape))

        def center_in(rect, group) -> bool:
            center = tuple(map(float, np.asarray(group[0], np.float32).mean(axis=0)))
            return cv2.pointPolygonTest(rect, center, False) >= 0

        # With the bars dimmed for a second look, a dark card changes the picture too little
        # to tell: nothing is left out for looking the same then, and where cards were read
        # before (card_spot) is the card's first outline.
        steady = config.BARE_GAIN_STEADY[0] <= gain <= config.BARE_GAIN_STEADY[1]
        outlines = [g for g in cards if not isinstance(g, FilledFrame)]
        same = [g for g in outlines if steady and changed_share(mask, g[0], frame.shape) < config.BARE_SAME_SHARE]
        kept = [g for g in outlines if not any(g is x for x in same)]
        if spot is not None and not steady:
            return [BedBox([spot]), *kept]
        # An outline that looks as on the bare bed is tried last, not left out, while
        # something lies where cards lie: in dim light a dark card on the black bed changes
        # the picture little, and its own outline was left out with the screws (2026-12-15).
        there = spot is not None and changed_share(mask, spot, frame.shape) >= config.BARE_THERE_SHARE
        last = same if there else []
        rect = card_in_mask(mask, frame.shape)
        if (rect is not None and spot is not None
                and cv2.contourArea(rect) > config.BARE_RECT_MAX * cv2.contourArea(spot)):
            rect = None     # much bigger than a card where cards lie: the card and something else
        if rect is None:
            if (spot is not None and changed_share(mask, spot, frame.shape) >= config.BARE_SPOT_SHARE
                    and not any(center_in(spot, g) for g in kept)):
                return [*kept, BedBox([spot]), *last]
            if there and not any(center_in(spot, g) for g in kept):
                return [*kept, *last, BedBox([spot])]
            return [*kept, *last]
        inside = [g for g in kept if center_in(rect, g)]
        if not inside:
            return [*kept, BedBox([rect]), *last]
        # One card lies there: its biggest outline is the card, the rest are pieces of it.
        # What changed comes first: it is the card's whole shape, whatever its border.
        main = max(inside, key=lambda g: cv2.contourArea(np.asarray(g[0], np.float32)))
        out = []
        for g in kept:
            if g is main:
                merged = [rect, *g]
                out.append(BedBox(merged) if isinstance(g, BedBox) else merged)
            elif not any(g is x for x in inside):
                out.append(g)
        return [*out, *last]

    def unread_picture(self, limit: int = 960) -> bytes | None:
        """What the camera showed at the scanner's last look, and what the scanner made of
        it, as a JPEG: the cards it has on its table (green: read, orange: a guess, red:
        not read), each with its name; every outline it tried that came to nothing (yellow);
        and what changed since the bed was bare (blue). A sort run keeps one for every card
        it couldn't read, so the page shows why without anyone logging in to the sorter.
        None before the first picture."""
        frame, groups = self._found or (self._seen, [])
        if frame is None:
            return None
        out = frame.copy()
        h, w = out.shape[:2]
        thick = max(2, round(max(h, w) / 320))

        def draw(corners, colour, width):
            cv2.polylines(out, [np.round(np.asarray(corners, np.float32)).astype(np.int32)], True, colour, width, cv2.LINE_AA)

        bare = self.bare_bed
        if bare is not None:
            try:
                changed = changed_mask(frame, bare)
            except cv2.error:
                changed = None
            if changed is not None:
                mask = cv2.resize(changed[0], (w, h), interpolation=cv2.INTER_NEAREST)
                contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                cv2.drawContours(out, contours, -1, (255, 150, 30), max(2, thick // 2 + 1), cv2.LINE_AA)
        for group in groups or []:
            for i, outline in enumerate(group[:4]):
                draw(outline, (0, 215, 255), thick if i == 0 else max(1, thick // 2))
        with self.lock:
            tracks = [(np.array(t.corners, np.float32), t.status, t.card.name if t.card else None, t.distance)
                      for t in self.tracks if not t.missing]
        colours = {"locked": (80, 200, 60), "unsure": (0, 140, 255)}
        scale = max(0.6, max(h, w) / 1100)
        for corners, status, name, distance in tracks:
            colour = colours.get(status, (50, 50, 230))
            draw(corners, colour, thick + 1)
            label = (name or "not read") + ("" if status == "locked" else " ?" if name else "")
            if distance is not None:
                label += f" ({distance})"
            x, y = int(corners[:, 0].min()), int(max(corners[:, 1].min() - 12, 30 * scale))
            cv2.putText(out, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 3, cv2.LINE_AA)
            cv2.putText(out, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, max(1, thick - 1), cv2.LINE_AA)
        if max(h, w) > limit:
            ratio = limit / max(h, w)
            out = cv2.resize(out, (round(w * ratio), round(h * ratio)), interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return jpeg.tobytes() if ok else None

    def _find(self, frame):
        """Every card in the picture: the outlines of each, and its slot number (None in Auto mode)."""
        if self.mode != "slots" or not self.slots or self.any_spot or self.bare_bed is not None:
            cards = self._filled_or(find_cards(frame), frame) if self.min_card is None else self._whole_cards(frame)
            cards = self._with_changed(cards, frame)
            return cards, [None] * len(cards)
        found = [
            (find_card_in_slot(frame, slot), n) for n, slot in enumerate(self.slots, 1)
        ]
        return [c for c, _ in found if c], [n for c, n in found if c]

    def stop(self):
        self.stopped = True
        source = self.source
        if hasattr(source, "release"):
            source.release()   # wakes the thread out of its wait for a picture

    def run(self):
        while not self.stopped:
            try:
                self.turn()
            except Exception:
                # One bad picture must not end the camera thread: the page's picture froze
                # for good when it did (tower, 2026-11-08, "list.remove(x): x not in list").
                applog.problem(log, "Scanner: skipped a picture")
                time.sleep(0.2)
        if self.on_stop:
            self.on_stop(self)

    def turn(self):
        """One go of the loop: switch cameras if asked, then look at the next picture."""
        with self.lock:
            new, self._next_source = self._next_source, None
            if new is not None:
                self.forget_tracks()
        if new is not None:
            old, self.source = self.source, new
            self._arrivals_seen = None
            self.started = False  # "Starting camera…" until the new one's first picture
            if hasattr(old, "release"):
                old.release()
        if self.source is None:
            time.sleep(0.2)
            return
        frame = self.source.read()
        if frame is None:
            if isinstance(self.source, BrowserSource) and self.source.gone():
                with self.lock:
                    if self.started:   # the phone went quiet: pause, and clear the table
                        self.forget_tracks()
                        self.started = False
                if self.source.quiet_for() > self.expire:
                    self.stopped = True
            time.sleep(0.2)
            return
        if self.rotate or self.crop:
            frame = view.apply(frame, self.rotate, self.crop)
        self._new_card_check(frame)
        self._last_view = frame
        if self._pending_straight is not None:
            with self.lock:
                if not self.tracks:     # between cards: the new warp can't upset a reading
                    self.straight, self._pending_straight = self._pending_straight, None
                    self._last_small = None
                    save_settings(straight=self.straight)
        if self.tap is not None and self.tap.watching:
            # A feed is watching for its card to land (feed_watch.py): hand it every
            # picture straight away and skip finding and recognizing cards until it's done,
            # which can take a few hundred ms a picture and made it see the card late.
            if self.straight:
                frame = view.straighten(frame, self.straight)
            self._seen = frame
            self.tap.put(frame)
            self._publish(frame)
            return
        if self.look_paused and self.sorting:
            # A sort run is between cards (pause_looks): the picture is kept for the pages a
            # few times a second, and nothing is looked for in it. (Only during a run: a
            # pause left behind by anything else must never stop the scanner.)
            now = time.monotonic()
            if now - self._paused_seen >= 0.1:
                self._paused_seen = now
                if self.straight:
                    frame = view.straighten(frame, self.straight)
                self._seen = frame
                if not self.live_on():
                    self._publish(frame)
            return
        # Checked before straightening, which warps the whole picture (~16 ms on the Pi):
        # most pictures are the same as the last one and are skipped.
        if self._still(frame) and time.monotonic() - self._last_look < 1 / max(0.5, config.SCAN_IDLE_FPS):
            return      # nothing has changed: no need to look again so soon
        self._last_look = time.monotonic()
        merged = self._two_light_picture() if self.two_light and self.sorting else None
        if merged is not None:
            frame = merged
        elif self.straight:
            frame = view.straighten(frame, self.straight)
        self._seen = frame
        self.process(frame)

    def _arrivals_now(self) -> int | None:
        """How many cards the machine has fed into the camera's spot so far, for the picture
        just read: the Pi's stream says so (RemoteCameraSource.arrivals), and on the Pi the
        machine's gate sensor counts them. None when nothing counts them (a phone, a webcam)."""
        counted = getattr(self.source, "arrivals", None)
        if counted is not None:
            return int(counted)
        if self.card_arrivals is None or isinstance(self.source, (BrowserSource, RemoteCameraSource)):
            return None
        try:
            return int(self.card_arrivals())
        except Exception:
            return None

    def _new_card_check(self, frame=None):
        """A new card came in where the last one lay: forget what's on the table, so the card
        gets a fresh look and is saved again even when it's another copy of the same card.
        Before, a copy fed right after the first sat where that one had been and took over its
        track (and its "saved" mark), so 2 or 3 copies fed back to back counted as one.

        A new card moves the picture (the last one leaving, this one sliding in), so a count
        only starts the table afresh once the picture has changed since the last card was
        saved. A gate that flickered while one card lay still under the camera counted it
        over and over, and that one card was saved again each time (Nic, 2026-12-14)."""
        now = self._arrivals_now()
        if now is None:
            return
        if frame is not None and self._picture_moved(frame):
            self._moved_since_save = True
        if self._arrivals_seen is not None and now != self._arrivals_seen:
            self._arrival_waiting = time.monotonic() + float(config.ARRIVAL_WAIT)
        self._arrivals_seen = now
        if self.sorting:
            # A sort run starts the table afresh itself, the moment its card has landed
            # (sort_run._mault_card). The count doing it as well wiped the table in the
            # middle of a look whenever the gate's sensor blinked under a card lying still.
            self._arrival_waiting = None
            return
        if self._arrival_waiting is None:
            return
        if self._moved_since_save:
            self._arrival_waiting = None
            with self.lock:
                self.forget_tracks()
                self._last_small = None     # look at the next picture whatever it looks like
        elif time.monotonic() > self._arrival_waiting:
            self._arrival_waiting = None    # nothing moved: the gate counted the card still lying there

    def _picture_moved(self, frame) -> bool:
        """True when this picture differs clearly from the one before it (a card moving),
        or from the one about LIVE_MOTION_GAP seconds before: at the Pi's full frame rate
        a card sliding in changes each picture only a little from the last."""
        small = cv2.cvtColor(cv2.resize(frame[::4, ::4], (64, 48), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        last, self._motion_small = self._motion_small, small
        now = time.monotonic()
        ref = self._motion_ref
        if ref is None or now - ref[1] >= float(config.LIVE_MOTION_GAP):
            self._motion_ref = (small, now)
        level = float(config.ARRIVAL_MOTION_LEVEL)
        return any(old is not None and float(np.mean(cv2.absdiff(small, old))) >= level
                   for old in (last, ref[0] if ref is not None else None))

    def _still(self, frame) -> bool:
        """True when the picture is the same as the last one looked at and no card on the
        table is waiting for an answer, so the scanner can take it easy (SCAN_IDLE_FPS)."""
        # every 4th pixel is plenty for a 64 x 48 thumbnail, and 4x quicker
        small = cv2.cvtColor(cv2.resize(frame[::4, ::4], (64, 48), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        last, self._last_small = self._last_small, small
        if last is None:
            return False
        if float(np.mean(cv2.absdiff(small, last))) >= config.SCAN_STILL_LEVEL:
            return False
        now = time.monotonic()
        with self.lock:
            return not any(self._due(t, now) for t in self.tracks)

    def _due(self, t: Track, now: float) -> bool:
        """Whether a card on the table gets a look at this picture. While a sort run waits
        for a card's name every picture counts: a card not read yet (or one whose printing's
        stock pictures were still on their way) is looked at again at once, not in a couple
        of seconds. Only for a while after the card landed (config.SORT_EAGER_SECONDS): a
        card left waiting for a person is looked at as often as any other."""
        if t.needs_check(now):
            return True
        return (self.sorting and not self.look_paused
                and (t.status != "locked" or t.printing_pending or getattr(self, "confirming", False))
                and now - self._table_at <= config.SORT_EAGER_SECONDS)

    def _publish(self, frame, arrivals=-1):
        """Keep the picture for the pages (and for a full-size stream when one is open).
        The preview is only encoded when a page asks for it (see jpeg). `arrivals` is the
        machine's card count to send with it (the scanner's own when left out)."""
        full = self._encode(frame, full=True) if self.full_viewers > 0 else None
        with self._preview_lock:
            self._preview_frame = frame
            self._frame_no += 1
        with self.lock:
            self.started = True
            self.frame_size = (frame.shape[1], frame.shape[0])
            self.jpeg_full = full
            self.arrivals_full = self._arrivals_seen if arrivals == -1 else arrivals
        with self._pub_cond:
            self._pub_cond.notify_all()

    def wait_picture(self, seen: int, timeout: float) -> int:
        """The number of the newest published picture, once it isn't `seen` (or after
        `timeout` seconds): the streams wait here instead of looking every 40 ms."""
        with self._pub_cond:
            self._pub_cond.wait_for(lambda: self._frame_no != seen or self.stopped, timeout)
            return self._frame_no

    # --- the live view ---------------------------------------------------------------

    def watch(self):
        """A page (or the server) is looking at the live picture: keep _live running."""
        self._viewed_at = time.monotonic()
        t = self._live_thread
        if t is not None and t.is_alive():
            return
        with self.viewers_lock:
            t = self._live_thread
            if t is None or not t.is_alive():
                self._live_thread = threading.Thread(target=self._live, name="live-view", daemon=True)
                self._live_thread.start()

    def _watched(self) -> bool:
        return self.stream_viewers > 0 or time.monotonic() - self._viewed_at < config.LIVE_IDLE_SECONDS

    def live_on(self) -> bool:
        """True while _live hands the pages every picture, so process() needn't."""
        t = self._live_thread
        return (t is not None and t.is_alive() and self._watched()
                and callable(getattr(self.source, "newest", None)))

    def _live(self):
        """Publish each new camera picture (turned, cropped and straightened like the
        scanner's) as soon as the camera takes it, at most LIVE_MAX_FPS a second, while
        anyone watches. The scanner still reads every picture itself and takes its time."""
        source, seq, sent, shown = None, 0, 0.0, None
        while not self.stopped and self._watched():
            if self.source is not source:
                source, seq, shown = self.source, 0, None
            newest = getattr(source, "newest", None)
            if not callable(newest) or (self.tap is not None and self.tap.watching):
                time.sleep(0.05)    # a feed being watched: turn() shows each picture itself
                continue
            fps = config.STREAM_FULL_FPS if self.full_viewers > 0 else config.LIVE_MAX_FPS
            wait = sent + 1.0 / max(1.0, float(fps)) - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                got, frame = newest(seq, 0.5)
                if frame is None:
                    time.sleep(0.02)
                    continue
                seq = got
                # A picture that shows the same as the last one sent goes out a few times a
                # second (LIVE_STILL_SECONDS), not 20 times: turning, straightening and
                # packing every picture for the server kept most of one of the Pi's four
                # cores busy day and night, while it was reading cards too (2026-12-14).
                small = cv2.cvtColor(cv2.resize(frame[::4, ::4], (64, 48), interpolation=cv2.INTER_AREA),
                                     cv2.COLOR_BGR2GRAY)
                view_now = (self.rotate, self.crop, self.straight)
                if (shown is not None and shown[1] == view_now
                        and time.monotonic() - sent < config.LIVE_STILL_SECONDS and not _moved(small, shown[0])):
                    continue
                shown = (small, view_now)
                arrivals = self._arrivals_now()   # the count that goes with this picture
                if self.rotate or self.crop:
                    frame = view.apply(frame, self.rotate, self.crop)
                straight = self.straight
                if straight:
                    frame = view.straighten(frame, straight)
                sent = time.monotonic()
                self._publish(frame, arrivals)
            except Exception:      # a bad picture mustn't end the live view
                applog.problem(log, "Live view: skipped a picture")
                time.sleep(0.2)

    def process(self, frame):
        """Find every card in one camera picture and update what's known about each."""
        t0 = time.perf_counter()
        # Read before looking at the picture: when the table is forgotten meanwhile (a sort
        # run starting its next card), this picture may still show the card before it.
        table = self._table
        if getattr(self.source, "sorting", False):
            # The sorter's Pi is running a sort and reads (and saves) every card itself:
            # this server only shows its picture. Its own reads of that picture put
            # dozens of cards that aren't there on the page (Nic, 2026-12-14).
            cards, numbers = [], []
        else:
            cards, numbers = self._find(frame)
        self._found = (frame, cards)
        t1 = time.perf_counter()
        now = time.monotonic()
        with self.lock:
            matched, new, gone = pair_up(self.tracks, cards)
            # A card held only by the bed box is looked at again soon: with no edge of its
            # own, the camera can't tell by its outline that it's been taken away.
            bed_recheck = float(getattr(config, "BED_BOX_RECHECK_SECONDS", 0.5))
            todo = [(t, outlines, self._due(t, now) or (
                        isinstance(outlines, BedBox) and now - t.checked_time >= bed_recheck))
                    for t, outlines in matched]
        # Recognizing is the slow part, so it happens without holding the lock, and
        # every card that needs a look is recognized at the same time on its own thread.
        jobs = [outlines for _, outlines, check in todo if check] + list(new)
        # Only a piece of a card that was read shows (its art box, the half beside a
        # thumb): where the whole card was is tried first, and it stays that card if it
        # still reads there.
        whole = {id(outlines): [t.corners, *outlines] for t, outlines, check in todo
                 if check and t.card is not None and not isinstance(outlines, BedBox)
                 and is_piece(outlines[0], t.corners)}
        # The machine's scan bed ("Whole cards only") gets no nudged outlines before a card
        # reads (a plain rectangle there can be pulled toward a plain card), but it does get
        # the look-alike printing check: measured on 500 bed pictures (2026-11-27) it picked
        # the right printing 72% -> 85% of the time, and the printing is what the price is.
        # A sort run's card lies in the module, and where cards lie (card_spot) can be a few
        # percent off (the camera got bumped, the card stopped a little early): there the
        # outline's sides are moved until the card reads for sure (search_edges, sure reads
        # only). Without it clear cards in plain view went unread (2026-12-15). It takes
        # seconds on the Pi, so the first look at each card goes without it: most cards
        # read there in under a second, and only a card that didn't gets the careful looks.
        # A sort run is waiting for this card: a picture that reads as nothing mustn't keep
        # the camera from the next one for long (identify_outlines' deadline). Each look at
        # the card gets longer than the one before, so a card that only reads on a late try
        # is still read.
        deadline = None
        if self.sorting and jobs:
            self._table_looks += 1
            deadline = time.monotonic() + float(config.SORT_LOOK_SECONDS) * self._table_looks
        careful = self.min_card is None or (self.sorting and self._table_looks > config.SORT_QUICK_LOOKS)
        # A pile of known sets: read as one of its cards first, among every card only when
        # that isn't sure (identify_outlines' pile).
        narrow = self.pile() if jobs else None
        extra = {} if narrow is None else {"pile": narrow}
        found = (
            list(
                self._pool.map(
                    lambda o: identify_outlines(self.matcher, frame, whole.get(id(o), o), refine=careful,
                                                printing=True, deadline=deadline, **extra), jobs
                )
            )
            if jobs
            else []
        )
        results = iter(found)
        t2 = time.perf_counter()
        with self.lock:
            self.started = True
            self.frame_size = (frame.shape[1], frame.shape[0])
            if table != self._table:
                # The tracks were forgotten while this picture was being recognized (a sort
                # run starting a card, a settings change): these answers are for a table
                # that's gone, so leave the new one alone.
                todo, new, gone = [], [], []
            for t, outlines, check in todo:
                result = self._screen(outlines, next(results)) if check else None
                if isinstance(outlines, BedBox) and result is not None and result.card is None:
                    # Only the bed box, and it isn't a card: the card has left and the
                    # bed's texture is all that's there (Nic, 2026-11-09: a card that had
                    # gone stayed "on the table").
                    self.finish_capture(t)
                    self.tracks.remove(t)
                    continue
                t.filled = isinstance(outlines, FilledFrame)
                self._update(t, outlines, result, frame)
            for outlines in new:
                result = self._screen(outlines, next(results))
                if isinstance(outlines, BedBox) and result.card is None:
                    continue        # the bare bed, not a card
                number = next(
                    (n for c, n in zip(cards, numbers) if c is outlines), None
                )
                t = Track(
                    next(self._ids), number or free_number(self.tracks), outlines[0]
                )
                t.filled = isinstance(outlines, FilledFrame)
                self.tracks.append(t)
                self._update(t, outlines, result, frame)
            # A phone sends a few pictures a second, so GONE_AFTER pictures took it 2-4 s to
            # see a card was taken away, and a copy of it put down sooner took over its saved
            # mark (2026-12-09). The time (config.GONE_SECONDS) still keeps a passing hand out.
            gone_frames = (config.PHONE_GONE_FRAMES if isinstance(self.source, BrowserSource)
                           else GONE_AFTER)
            for t in gone:
                if not t.missing:
                    t.missing_since = now
                t.missing += 1
                if t.gone(now, gone_frames) and t in self.tracks:  # card taken away
                    self.finish_capture(t)
                    self.tracks.remove(t)
            self._note_speed(t0, t1, t2)
        if not self.live_on():      # else the live view has shown it already
            self._publish(frame)

    # Called with the lock held.
    def _note_speed(self, t0, t1, t2):
        end = time.perf_counter()
        p = self.perf
        p["ms_find"] = _smooth(p["ms_find"], 1000 * (t1 - t0))
        p["ms_identify"] = _smooth(p["ms_identify"], 1000 * (t2 - t1))
        p["ms_frame"] = _smooth(p["ms_frame"], 1000 * (end - t0))
        if self._last_frame_time is not None and end > self._last_frame_time:
            p["fps"] = _smooth(p["fps"], 1 / (end - self._last_frame_time))
        self._last_frame_time = end
        taken = getattr(self.source, "taken_at", 0.0)
        if taken:
            p["frame_age_ms"] = _smooth(
                p["frame_age_ms"], 1000 * max(0.0, time.monotonic() - taken)
            )

    # Called with the lock held.
    def _update(self, t: Track, outlines, result: Match | None, frame):
        t.missing = 0
        if result is None:  # not checked this frame: just follow it
            t.follow(outlines[0])
            return
        card = result.card
        if (card is not None and t.card is not None and card.id != t.card.id
                and t.card.id in result.lookalikes
                and (t.saved or result.printing_lead <= t.printing_lead)):
            # The same card, read as another of its look-alike printings this time. Once
            # saved it stays what was saved; before that, the look that told the printings
            # apart most clearly keeps its answer (a card used to flip between printings
            # from one look to the next, and Auto could save it twice).
            card = t.card
        elif (card is not None and t.saved and t.card is not None and card.id != t.card.id
                and card.name == t.card.name):
            # Saved already, and now read as another printing of the same card that isn't
            # one of its look-alikes: still the card that was saved. It used to count as a
            # new card and was saved again each time the reading flipped between printings
            # (Nic, 2026-12-14: one Pest Infestation saved as SOC, EOC, SOC, C21, SOC).
            card = t.card
        elif card is not None:
            t.printing_lead = result.printing_lead
            t.lookalikes = tuple(result.lookalikes or ())
        # Its look-alike printings not told apart yet, their stock pictures still coming
        t.printing_pending = bool(card is not None and getattr(result, "printing_pending", False)
                                  and not t.printing_lead)
        t.corners, t.distance, t.margin = result.corners, result.distance, result.margin
        if (card is not None and result.confidence == "sure"
                and (self.min_card is not None or self.bare_bed is not None)   # the machine's bed
                and result.corners is not None and not isinstance(outlines, BedBox)):
            # (read by its fingerprint, the outline is tight on the card; the network's may be loose)
            self._learn_spot(result.corners, sized=getattr(result, "likeness", None) is None)
        t.seen = np.asarray(outlines[0], np.float32)
        t.piece = card is not None and is_piece(t.seen, t.corners)
        if (self.auto_straight and card is not None and result.confidence == "sure"
                and result.corners is not None and not t.straight_sampled
                and not isinstance(self.source, BrowserSource)):
            # a sure match: its outline lined up with the stock picture, a good sample.
            # One per card: a card sitting on the bed is seen many times over, and
            # counting every look let one card (and its own skew) set the picture.
            size = (frame.shape[1], frame.shape[0])
            t.straight_sampled = True
            if self._auto_straight.add(result.corners, self.straight, size):
                new = self._auto_straight.proposal(self.straight)
                if new is not None:
                    self._pending_straight = new
        t.candidates, t.checked_at, t.checked_time = (
            result.candidates,
            result.corners.mean(axis=0),
            time.monotonic(),
        )
        self._note_shine(t, frame, result.corners, card)
        key = card.id if card else "unknown"
        # Every look's answer (by name: printings of one card are one answer), for a sort
        # run that checks a read with a few more looks (SortRun._confirmed)
        t.looks.append((time.monotonic(), name_key(card.name) if card else None))
        del t.looks[:-12]
        if card and self.live:
            self.live.prefetch(card.id)  # today's price, usually ready by the time it's saved
        settled = t.note_check(key, result.confidence or "unknown")
        fixed = t.fix[1] if t.fix and t.fix[0] == key else None
        if not settled:
            return  # a card already decided stays on screen until the new answer is sure
        self._keep_scan(t, frame, result.corners, card, result.distance)
        shown = fixed or card
        if shown is None:
            if t.status != "unknown":
                t.saved = False
                self._light("unknown")
            t.status, t.card, t.confidence = "unknown", None, None
            return
        if t.card is None or t.card.id != shown.id:
            t.saved = False  # a different card than before
        t.card = shown
        if fixed:
            t.status, t.confidence = "locked", None  # you told it; no doubt about it
        elif t.streak_conf == "unsure":
            if t.status != "unsure":
                self._light("unsure")
            t.status, t.confidence = (
                "unsure",
                "unsure",
            )  # a guess, with the alternatives, never auto-saved
        else:
            t.status, t.confidence = "locked", t.streak_conf
        if (self.auto and t.status == "locked" and not t.saved and not getattr(self, "hold_saves", False)
                and not self.sorting and not getattr(self.source, "sorting", False)):
            # (A sort run saves the cards it reads itself, once it has their printing; and
            # the server copies what the sorter's Pi saved: the server's own Auto saved them
            # a second time, Nic 2026-12-14.)
            self._save(shown, self.foil, t, auto=True)
        elif t.saved and t.status == "locked":
            self._now_foil(t)

    def _note_shine(self, t: Track, frame, corners, card):
        """One more look at a card held under the camera: how much foil shine it shows
        (foil.shine, against its stock picture). Not in a sort run, which looks for itself
        once the card is read (card_details). Never waits for a stock picture: one that
        isn't here yet is sent for, and the next look has it."""
        if card is None or corners is None or frame is None or self.sorting or getattr(self.source, "sorting", False):
            return
        pictures = getattr(Scanner.reading(self), "pictures", None)
        here = getattr(pictures, "colour_here", None)
        if here is None:
            return
        try:
            stock = here(card.id)         # from the disk only: the lock is held, nothing is fetched here
            if stock is None:
                pictures.get_all([card.id], wait=0)
                return
            level = foil_signs.shine(warp_card(frame, np.asarray(corners, np.float32)), stock)
        except Exception:
            return
        if level is not None:
            # with the printing it was measured against: art that differs from another
            # printing's stock picture (borderless, full art) looks like shine
            t.shines.append((card.id, level))
            del t.shines[:-40]

    def finish(self, card: Card, foil: bool, track: Track | None = None, opening: bool = True) -> bool:
        """Is this copy a foil? What the printing says when it only comes one way, else the
        Foil switch (or what the page sent), else the shine the camera saw on it. Micheal,
        2027-01-01: a binder of foils scanned by phone was saved as regular cards, because
        only the switch was asked."""
        if self.proxy:
            return bool(foil)       # a printed copy is what you say it is
        known = self.printing_says(card, track)
        if known is True or foil:
            return True
        if opening and known is not False and self._opening_foils():
            return True         # pulled from a box or drop whose cards are all foils (the Sealed page)
        if known is False or track is None or self.sorting:
            return False
        # look-alikes share their picture (not after you picked the card yourself: they were the guess's)
        same = {card.id} if track.fix else {card.id, *(track.lookalikes or ())}
        return foil_signs.seen_shining([level for i, level in track.shines if i in same])

    def _opening_foils(self) -> bool:
        try:
            with accounts.acting_as(self.account):
                return sealed.opening_foil()
        except Exception:
            return False

    def printing_says(self, card: Card, track: Track | None = None, named: bool = False) -> bool | None:
        """Foil or regular, when this printing only comes one way (None: both, or not known).
        A printing the picture alone picked among look-alikes only counts when they all say
        the same: the pick is wrong often enough (a regular card read as its foil-only promo).
        `named`: its small print, or you, said which printing it is."""
        live = self.live
        if live is None or not hasattr(live, "finishes"):
            return None
        known = foil_signs.by_printing(live.finishes(card.id))
        if known is None or named or track is None or track.fix:
            return known
        for other in track.lookalikes or ():
            if other != card.id and foil_signs.by_printing(live.finishes(other)) is not known:
                return None
        return known

    # Called with the lock held.
    def _now_foil(self, t: Track):
        """A card saved as regular a moment ago shows its shine now (the phone moved): the
        copy just saved becomes the foil it is."""
        last = next((e for e in reversed(self.session) if e.get("track") == t.id), None)
        if (last is None or last.get("foil") or last.get("proxy") or t.card is None or last.get("id") != t.card.id
                or not self.finish(t.card, False, t, opening=False)):     # (its shine only: it may be from before a box was opened)
            return
        if not remote_url() and pi_sync.main_site():
            return      # the server has copied this row as it was saved: a changed one would be copied again
        path = last.get("_csv") or self.collection()
        price = card_price(t.card, True, self.vault, self.live)
        if not set_finish(path, t.card.id, last.get("scanned_at", ""), True, price):
            return
        if last.get("needed") or last.get("find"):      # the deck it was found for hears of the foil too
            with accounts.acting_as(self.account):
                deck_found.unscanned(t.card.id, False)
                deck_found.scanned(t.card, True, price[0], last.get("bin_label") or "", last.get("needed") or [], last.get("find"))
        # (it stays in the bin it was saved to: that is where you were told to put it)
        last.update({k: v for k, v in card_info(t.card, True, self.vault, live=self.live).items()
                     if k not in ("bin", "bin_label")})

    def other_set(self, card) -> bool:
        """Is this a card of a set the pile isn't said to hold? (Never with no sets chosen.)"""
        return bool(card is not None and self.sets and str(card.set_code).lower() not in self.sets
                    and self.pile() is not None)

    def collection(self):
        """The collection file this scanner saves into."""
        with accounts.acting_as(self.account):
            return accounts.collection_csv()

    # Called with the lock held.
    def _save(
        self, card: Card, foil: bool, track: Track | None = None, auto: bool = False
    ):
        path = self.collection()
        foil = self.finish(card, foil, track)
        bin_no, bin_label = choose_bin(card, foil, self.vault, self.live, path)
        price = card_price(card, foil, self.vault, self.live)
        with accounts.acting_as(self.account):   # before it's saved: then it isn't missing any more
            needed = needed_for(card.name)
            find = None if self.proxy else find_for(card, foil, price[0], self.live)
        scanned_at = add_card(path, card, foil, bin_label, price, self.owner, proxy=self.proxy,
                              check=review.doubt(track, card))
        with accounts.acting_as(self.account):   # their own alerts and wishlist
            special = not self.proxy and self._special(card, price[0], needed)
            if not self.sorting and (needed or find):    # (a sort run's come out of its record)
                deck_found.scanned(card, foil, price[0], bin_label, needed, find)
        self._light("valuable" if special else "saved")
        self.session.append(
            card_info(card, foil, self.vault, live=self.live)
            | {
                "proxy": self.proxy,
                "time": time.strftime("%H:%M:%S"),
                "scanned_at": scanned_at,
                "track": track.id if track else None,
                # goes up with every card saved: the page's alerts never miss one saved
                # in the same second as the one before
                "seq": next(_SAVE_NUMBERS),
                # the decks (or wanted list) that were short of it when it was saved
                "needed": needed,
                "find": find,      # and what it could do for a deck (deck_finds.py)
                # the collection it went into, for Undo (the machine's scanner saves into
                # whoever pressed last); never sent to the page
                "_csv": path,
            }
        )
        self._moved_since_save = False   # the next copy has to move the picture to count
        self._motion_ref = None          # ...from now on: a hand or card from before the save doesn't count
        if track:
            track.saved = True
            if track.card is None or track.card.id != card.id:
                track.card, track.status, track.confidence = card, "locked", None
            elif track.status == "unsure":
                track.status, track.confidence = (
                    "locked",
                    None,
                )  # you confirmed the guess
            if (
                track.capture
                and track.capture["card_id"] == card.id
                and track.capture["verdict"] != "corrected"
            ):
                track.capture["verdict"] = "auto-saved" if auto else "saved"

    def _light(self, event: str):
        if self.lights is not None:
            self.lights.event(event)

    @staticmethod
    def _special(card: Card, price: float | None, needed: list | None = None) -> bool:
        """Worth the alert price on the Settings page, on the wishlist, or needed by a deck."""
        try:
            alerts = wishlist.load_alerts()
            big = alerts.get("big_card")
            if big is not None and price is not None and price >= big:
                return True
            return bool(alerts.get("wishlist")) and (bool(needed) or name_key(card.name) in wishlist.wanted_names())
        except Exception:
            return False

    # Called with the lock held. Keeps one scan per card put down (and another if the
    # scanner changes its mind while the card is still there).
    def _keep_scan(self, t: Track, frame, corners, card, dist):
        key = card.id if card else "unknown"
        if not self.collect or key == t.capture_key:
            return
        self.finish_capture(t)
        camera = camera_info(self.source)
        t.capture = self.captures.capture(
            frame, corners, card, dist, camera["name"] if camera else "demo"
        )
        t.capture_key = key

    # Called with the lock held.
    def finish_capture(self, t: Track):
        record, t.capture, t.capture_key = t.capture, None, None
        if not record:
            return
        self.captures.finish(record)
        truth = true_card(
            record, include_auto=False
        )  # only what you confirmed yourself
        if self.learn and truth and record["verdict"] != "ignore":
            self.matcher.add_learned(record["crop"], truth, record["_fp"])
            embedder.learn(truth, cv2.imread(str(self.captures.folder / record["crop"])))

    # Called with the lock held.
    def forget_tracks(self):
        for t in self.tracks:
            self.finish_capture(t)
        self.tracks = []
        self._table += 1
        self._table_at = time.monotonic()
        self._table_looks = 0

    def track(self, track_id) -> Track | None:
        return next((t for t in self.tracks if t.id == track_id), None)

    def _encode(self, frame, full: bool = False) -> bytes:
        """The camera picture for the page (the page draws the outlines itself): a preview
        of STREAM_PREVIEW_PX on its long side, about a tenth of the full picture's bytes,
        which a phone or a Tailscale link can keep up with. `full` keeps the full size
        (at most 1280 wide) for the server's recognizing."""
        h, w = frame.shape[:2]
        if full:
            limit, side, quality = 1280, w, 80
        else:
            limit, side, quality = config.STREAM_PREVIEW_PX, max(h, w), config.STREAM_PREVIEW_QUALITY
        if side > limit:
            scale = limit / side
            frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()

    def saved_after(self, when: float) -> bool:
        with self.lock:
            return bool(self.session) and self.session[-1]["scanned_at"] >= _stamp(when)

    def clear_session(self):
        """Take every card off the session's list. They stay in the collection."""
        with self.lock:
            self.session = []

    def start_over(self, since: float):
        """A sort run started at `since`: the session's list starts over with it. The cards
        saved before it stay in the collection, they only leave the list."""
        start = _stamp(since)
        with self.lock:
            if self.session and self.session[0]["scanned_at"] < start:
                self.session = [e for e in self.session if e["scanned_at"] >= start]

    def state(self):
        with self.lock:
            totals = {
                "count": len(self.session),
                "value": round(sum(c["price"] or 0 for c in self.session if not c.get("proxy")), 2),
                "bins": {},
            }
            for c in self.session:
                totals["bins"][c["bin"]] = totals["bins"].get(c["bin"], 0) + 1
            visible = sorted(
                (t for t in self.tracks if not t.missing or t.status != "recognizing"),
                key=lambda t: t.number,
            )
            if isinstance(self.source, WaitingForCamera) or self.source is None:
                status = "waiting"
            elif isinstance(self.source, BrowserSource) and self.source.gone():
                status = "paused"   # the phone's page is in the background
            elif not self.started:
                status = "starting"
            elif not visible:
                status = "looking"
            elif any(t.status == "recognizing" for t in visible):
                status = "recognizing"
            elif any(t.status == "locked" for t in visible):
                status = "locked"
            else:
                status = (
                    "unsure"
                    if any(t.status == "unsure" for t in visible)
                    else "unknown"
                )
            w, h = self.frame_size or (1, 1)
            return {
                "status": status,
                "frame": {"w": w, "h": h},
                "cards": [
                    {
                        "track": t.id,
                        "number": t.number,
                        "status": t.status,
                        "saved": t.saved,
                        "verdict": t.capture["verdict"] if t.capture else None,
                        "corners": [
                            [round(float(x) / w, 4), round(float(y) / h, 4)]
                            for x, y in t.corners
                        ],
                        "confidence": t.confidence,
                        "distance": t.distance,
                        "margin": t.margin,
                        # not one of the sets chosen for this pile
                        "other_set": self.other_set(t.card),
                        "card": card_info(
                            t.card, self.finish(t.card, self.foil, t), self.vault, None if t.fix else t.distance, self.live
                        )
                        if t.card
                        else None,
                        "candidates": [
                            candidate_info(c, d, self.foil, self.vault, self.live)
                            for c, d in t.candidates
                            if t.status in ("unsure", "unknown")
                            and not (t.card and c.id == t.card.id)
                        ][:3],
                    }
                    for t in visible
                ],
                "foil": self.foil,
                "proxy": self.proxy,
                "auto": self.auto,
                "sets": [code.upper() for code in self.sets],
                "sets_bin": self.sets_bin,
                "mode": self.mode,
                "slots": self.slots,
                "view": {"rotate": self.rotate, "crop": self.crop, "straight": bool(self.straight),
                         # the warp itself, so a phone or computer can show its own video
                         # turned, cropped and straightened like this (no round trip)
                         "warp": self.straight,
                         "keep": self.view_settings() if isinstance(self._next_source or self.source, BrowserSource) else None,
                         "auto_straight": self.auto_straight,
                         "min_card": self.min_card, "bed_box": self.bed_box,
                         "empty_bed": self.empty_bed is not None,
                         "bare_pinned": self.pinned() is not None,
                         "bare_pin_stale": bool(self.bare_pin_stale),
                         "straight_samples": len(self._auto_straight.samples),
                         "straight_refused": self._auto_straight.last_refused},
                "camera": camera_info(self._next_source or self.source),
                "owner": self.owner,
                "account": self.account,
                "collect": self.collect,
                "learn": self.learn,
                "captures": self.captures.counts
                | {"open": sum(1 for t in self.tracks if t.capture)},
                # The newest cards only: the page asks several times a second, and a
                # long session would make every answer big. History has the rest.
                "session": [{k: v for k, v in e.items() if not k.startswith("_")}
                            for e in self.session[: -SESSION_SHOWN - 1 : -1]],
                "session_count": len(self.session),
                "totals": totals,
                "perf": {
                    k: (None if v is None else round(v, 1))
                    for k, v in self.perf.items()
                },
            }


def clean_slots(raw) -> list[list[float]] | None:
    """Slots as the page sends them, [x0, y0, x1, y1] each as shares of the picture,
    tidied up: clamped, corners in order, too-small ones dropped. None if malformed."""
    try:
        slots = []
        for s in raw:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in s)
            (x0, x1), (y0, y1) = sorted((x0, x1)), sorted((y0, y1))
            if x1 - x0 >= 0.02 and y1 - y0 >= 0.02:
                slots.append([round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)])
        return slots
    except (TypeError, ValueError):
        return None


def camera_info(source) -> dict | None:
    if not isinstance(source, (CameraSource, BrowserSource, RemoteCameraSource)):
        return None
    if hasattr(source, "info"):
        return source.info()
    return {"index": source.index, "name": source.name}


def card_info(card: Card, foil: bool, vault, distance=None, live=None) -> dict:
    price, source = card_price(card, foil, vault, live)
    bin_no, bin_label = choose_bin(card, foil, vault, live)
    return {
        "id": card.id,
        "name": card.name,
        "set": card.set_code.upper(),
        "set_name": card.set_name,
        "number": card.collector_number,
        "rarity": card.rarity,
        "foil": foil,
        "price": price,
        "price_source": source,
        "bin": bin_no,
        "bin_label": bin_label,
        # Scryfall serves the card's picture straight from its id.
        "image": f"https://api.scryfall.com/cards/{card.id}?format=image&version=grid",
        "match": None if distance is None else ("good" if distance <= 60 else "fair"),
    }


def candidate_info(card: Card, distance: int, foil: bool, vault, live=None) -> dict:
    """A possible other answer for a card the scanner isn't sure about."""
    info = card_info(card, foil, vault, distance, live)
    return {
        k: info[k]
        for k in ("id", "name", "set", "set_name", "number", "image", "price", "bin")
    } | {"distance": distance}


# --- Web server ----------------------------------------------------------------------


def make_lights():
    """The light bars: the Pi's own on the Pi, and on the server (MTG_MACHINE_URL) the Pi's,
    reached over the network."""
    return RemoteLights(remote_url()) if remote_url() else Lights()


NOT_AN_OBJECT = 'Send a JSON object, like {"name": "..."}'


class ObjectRequest(Request):
    """Every button sends one JSON object ({...}), and every route that reads one counts on
    it. buttons_send_an_object (in create_app) turns anything else away as it comes in, but
    not a body labelled as a form: that may be a big file, so it isn't read there. A route
    that reads such a body as JSON all the same gets an object here, or the sender a "no"."""

    def get_json(self, force=False, silent=False, cache=True):
        sent = super().get_json(force=force, silent=silent, cache=cache)
        if isinstance(sent, dict) or (sent is None and silent):
            return sent
        abort(make_response(jsonify({"error": NOT_AN_OBJECT}), 400))


def _numbers_only(value):
    """The same answer, with nothing (null) where a number isn't one."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _numbers_only(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_numbers_only(v) for v in value]
    return value


class ReadableJSON(DefaultJSONProvider):
    """Answers every browser can read. Python writes infinity and "not a number" as Infinity
    and NaN, which aren't JSON: the page that asked then reads nothing at all. One such
    number (a price cell another program wrote as "inf") emptied the whole page. It now
    comes through as nothing (null), and the rest of the answer with it."""

    def dumps(self, obj, **kwargs):
        try:
            return super().dumps(obj, allow_nan=False, **kwargs)
        except ValueError:
            return super().dumps(_numbers_only(obj), **kwargs)


def create_app(scanner: Scanner, machine: Machine | None = None, lights: Lights | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.request_class = ObjectRequest
    app.json = ReadableJSON(app)

    speed.install(app)  # gzip, "same as before" answers and long-lived scripts; first, so it runs last
    demo.install(app, scanner)  # the public demo (MTG_DEMO=1): sample cards, looking only

    # On the server, MTG_MACHINE_URL points at the sorter's Pi, which does the moving.
    machine = machine or (RemoteMachine(remote_url()) if remote_url() else Machine())
    scanner.lights = lights or scanner.lights or make_lights()
    machine_account.install(app)  # whose account the machine scans into
    machine_account.listeners[:] = [lambda user: setattr(scanner, "account", user)]
    scanner.account = machine_account.picked() or scanner.account
    pi_sync.install(app)  # the Pi follows the server: its cards copied there, its pages sent there
    prefs.install(app, WEB)  # each account's settings, the same on every device
    region.install(app)  # where each account is: its money, price source and nearby traders
    assets.install(app, WEB)  # versioned script and style links, so caches never mix old and new
    logins.install(app, WEB)  # user accounts, once they're on: logging in, and who may do what
    security.install(app, WEB)  # the optional PIN lock, checked before every page (without accounts)

    @app.before_request
    def buttons_send_an_object():
        """Every button on the pages sends one JSON object ({...}). A body that is JSON but
        something else (a list, a number, null) used to trip up the route that read it, so
        it gets a plain answer here. Pictures and files (forms, /api/frame) aren't read."""
        if request.method not in ("POST", "PUT", "PATCH", "DELETE") or not request.path.startswith("/api/"):
            return None
        if request.path == "/api/frame":   # a camera picture, read as it comes in
            return None
        kind = request.mimetype
        if kind.startswith(("multipart/", "image/")) or kind in ("application/x-www-form-urlencoded",
                                                                 "application/octet-stream"):
            return None
        if (request.content_length or 0) > JSON_MAX_BYTES:
            return jsonify({"error": "That is too much to send in one go"}), 413
        if request.is_json:
            sent = request.get_json(silent=True)   # kept, so the route doesn't read it twice
            if sent is None and request.get_data().strip() != b"null":
                return None                        # not JSON at all: the route says so itself
        else:
            try:
                sent = json.loads(request.get_data())
            except ValueError:
                return None
        if not isinstance(sent, dict):
            return jsonify({"error": NOT_AN_OBJECT}), 400
        return None

    add_machine_routes(app, machine, WEB)  # the /machine test page
    watcher = add_feed_watch_routes(app, scanner, machine)  # Feed one card, watching the camera
    add_tuning_routes(app, watcher, machine)               # the tuning run round the bins
    run = add_sort_run_routes(app, watcher, scanner, machine)   # Start sorting: the machine on its own
    sorter_session = SorterSession(machine, run)            # its cards, for the Scanner page's session list
    add_passes_routes(app, machine, WEB)                    # /machine/passes: more piles than bins
    add_health_routes(app, scanner, machine, WEB, run)      # the /machine/health page: everything it reports
    add_kindle_routes(app, machine, run)                    # /kindle: the sorter's panel for a Kindle's browser
    add_lights_routes(app, scanner.lights, WEB)  # the /lights page
    add_system_routes(app, scanner, machine, WEB)  # the /maintenance page
    add_collection_routes(app, scanner, WEB)  # the /collection page
    add_deck_routes(app, scanner, WEB)  # the /decks page
    deck_found.add_deck_found_routes(app)     # ...and the cards found for them, until they're in
    app.config["deck_found"] = deck_found.Follow(machine, run)
    add_sealed_routes(app, scanner, WEB)  # boxes and packs, opening them, graded cards
    add_rule_routes(app, WEB)    # the rulebook and the keywords
    add_precon_routes(app, scanner)  # decks sold in a box, and an Archidekt link
    add_allocation_routes(app, scanner)  # which deck uses which copy, and what's still to buy
    add_upgrade_routes(app, scanner)  # the deck builder's upgrade path (EDHREC)
    add_combo_routes(app, scanner)  # the deck builder's combos (Commander Spellbook)
    add_deck_token_routes(app, scanner)  # the tokens an open deck makes (Scryfall)
    add_idea_routes(app, scanner)  # deck ideas from your own cards
    add_bins_routes(app, scanner, WEB)  # the /bins page
    add_check_routes(app, scanner, machine, run)  # ...the last run held against its rules, decks being filled
    add_history_routes(app, scanner, WEB)  # the /history page
    add_places_routes(app, scanner, WEB)  # the /places page: which box each card is in
    review.add_review_routes(app, scanner, WEB)  # the /review page: scans the scanner wasn't sure of
    add_wishlist_routes(app, scanner, WEB)  # the /wishlist page and alerts
    offers.install(app, scanner, WEB)  # trades between members (the /offers page)
    push.add_push_routes(app, scanner, WEB)  # notifications on phones (Settings)

    def owner_only():
        if accounts.enabled() and accounts.current() != accounts.owner():
            return jsonify(error="Only the owner can change this"), 403
        return None
    run_hook.add_run_hook_routes(app, owner_only)  # a webhook told when the sorter comes on or starts a run
    add_play_routes(app, scanner, WEB)  # /play (life counter), /games (the log) and the trade binder
    add_table_routes(app, WEB)  # /table/<code>: one game on everyone's phone
    add_vault_routes(app, scanner, WEB)  # Commander Vault: /cards, Canadian prices, imports
    add_home_routes(app, scanner, machine, WEB)  # the Home page's summary
    add_sets_routes(app, scanner, WEB)  # the /sets page
    add_news_routes(app, scanner, WEB)  # the /news page: Magic news, new sets, previews, bans
    add_trouble_routes(app)  # a page that crashed on someone's phone says so in the log
    add_boosters_routes(app, scanner, WEB)  # the /boosters page: collector packs by their chase cards

    @app.get("/settings")
    def settings_page():
        return send_from_directory(WEB, "settings.html")
    live = scanner.live

    def unknown_card():
        return jsonify({"error": "Unknown card"}), 404

    @app.get("/")
    def home():
        return send_from_directory(WEB, "home.html")

    @app.get("/scan")
    def scan_page():
        return send_from_directory(WEB, "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return speed.keep_static(send_from_directory(WEB, name), WEB, name)

    # The machine's scanner answers every request, except ones from a page whose device is
    # the camera: those name their own scanner (see browser_camera below) in the X-Scanner
    # header (or ?scanner= for the picture stream), so each phone scans on its own table.
    scanners: dict[str, Scanner] = {}
    scanners_lock = threading.Lock()   # one new scanner at a time, so the count holds
    app.config["scanners"] = scanners

    # With accounts on, someone without the machine permission never gets the machine's
    # scanner: until their phone scans they get a camera-less one of their own (for the
    # Photos tab), so they only ever see and save their own cards.
    desks: dict[str, Scanner] = {}

    def current() -> Scanner:
        token = request.headers.get("X-Scanner") or request.args.get("scanner") or ""
        sc = scanners.get(token)
        if sc is None:
            sc = desk() if accounts.enabled() and not accounts.can("machine") else scanner
        # The machine's camera goes by the sorter's bins; a phone or a desk by the piles of
        # whoever is scanning, when they made some (sort_rules.py). Settled here, before
        # anything acts as another account.
        if sc is scanner:
            sort_rules.use(sort_rules.MACHINE)
        else:
            sort_rules.whose()
        return sc

    def desk() -> Scanner:
        me = accounts.current() or ""
        sc = desks.get(me)
        if sc is None:
            sc = Scanner(scanner.matcher, scanner.vault, None, scanner.live)
            sc.captures, sc.account, sc.by = scanner.captures, me, me
            sc.learn = sc.learn and not accounts.guest(me)
            desks[me] = sc
        return sc

    def refuse(message):
        abort(make_response(jsonify({"error": message, "forbidden": True}), 403))

    def acting() -> Scanner:
        """The scanner a button is pressed for. With accounts on, the machine's scanner
        needs the machine permission and then saves into the cards of whoever pressed
        it; a phone's scanner only answers to the person it belongs to (and admins)."""
        sc = current()
        if not accounts.enabled():
            return sc
        me = accounts.current()
        if sc is scanner:
            if not accounts.can("machine"):
                refuse("The machine is for people with the machine permission: pick This device's camera")
            sc.account = machine_account.for_machine(me)   # the account picked for the machine
        elif mine(sc) != me and not accounts.can("admin"):
            refuse("That's someone else's scanner")
        return sc

    def mine(sc: Scanner) -> str | None:
        """Whose scanner a phone's (or desk) scanner is: who opened it, whatever
        collection it saves into."""
        return sc.by or sc.account

    def save_for(wanted, me: str | None) -> str | None:
        """The account a phone's scanner saves into: `wanted` when an admin picked
        an existing account on the Scan page ("Cards go into"), else its person."""
        wanted = str(wanted or "").strip()[:40]
        if wanted and accounts.can("admin") and accounts.get(wanted):
            return wanted
        return me

    @app.get("/stream.mjpg")
    def stream():
        """The live picture: a preview unless ?full=1 (the server's RemoteCameraSource)."""
        sc = current()
        full = request.args.get("full") in ("1", "true", "yes")
        fps = float(config.STREAM_FULL_FPS if full else config.STREAM_PREVIEW_FPS)

        def frames():
            # Only a write notices that the page has gone, so a still picture is sent again
            # every STREAM_RESEND_SECONDS, and with no picture at all the stream ends after
            # STREAM_GIVE_UP_SECONDS (the page and the server ask again). Before, each
            # stream left behind kept a thread busy until the app restarted.
            # Each new picture is sent the moment it's published (no more looking every
            # 40 ms), at most `fps` a second, so a slow link isn't sent more than it can take.
            last, seen, began = None, -1, time.monotonic()
            sent_at = 0.0
            with sc.viewers_lock:
                sc.stream_viewers += 1
                if full:
                    sc.full_viewers += 1
            try:
                while not sc.stopped:
                    sc.watch()
                    gap = sent_at + 1.0 / max(1.0, fps) - time.monotonic()
                    if gap > 0:
                        time.sleep(gap)
                    seen = sc.wait_picture(seen, 0.5)
                    jpeg = sc.jpeg_full if full else sc.jpeg
                    arrivals = sc.arrivals_full if full else None
                    sorting = full and bool(getattr(sc, "sorting", False))
                    picture = jpeg if jpeg is not None else last
                    now = time.monotonic()
                    if picture is None:
                        if now - began >= STREAM_GIVE_UP_SECONDS:
                            return
                    elif picture is not last or now - sent_at >= STREAM_RESEND_SECONDS:
                        last, sent_at = picture, now
                        # The server's scanner learns from this when the machine fed a new card
                        # (Scanner._new_card_check); a page's <img> ignores it.
                        count = b"" if arrivals is None else b"X-Card-Arrivals: %d\r\n" % arrivals
                        # A sort run going here saves its own cards: the server's scanner
                        # mustn't save them too (RemoteCameraSource.sorting).
                        count += b"X-Sort-Run: 1\r\n" if sorting else b""
                        yield (
                            b"--frame\r\nContent-Type: image/jpeg\r\n" + count + b"\r\n" + picture + b"\r\n"
                        )
            finally:
                with sc.viewers_lock:
                    sc.stream_viewers = max(0, sc.stream_viewers - 1)
                    if full:
                        sc.full_viewers = max(0, sc.full_viewers - 1)

        return Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/live")
    def live_picture():
        """The next live picture after ?after=N (its number comes back in X-Picture). The
        Scanner page asks for the next one as soon as one has arrived, so there's only ever
        one on its way: the picture keeps up with the camera on a fast link and is never
        behind on a slow one. A stream (/stream.mjpg) through the internet piled pictures up
        in buffers along the way and fell seconds behind (Nic, 2026-12-14)."""
        sc = current()
        sc.watch()
        try:
            after = int(request.args.get("after", "-1"))
        except ValueError:
            after = -1
        sc.wait_picture(after, LIVE_WAIT_SECONDS)
        number, jpeg = sc.preview()
        if jpeg is None:
            res = make_response("", 204)
        else:
            res = make_response(jpeg)
            res.mimetype = "image/jpeg"
        res.headers["X-Picture"] = str(number)
        res.headers["Cache-Control"] = "no-store"
        return res

    @app.get("/api/state")
    def state():
        return state_for(current())

    def sorter_cards(sc: Scanner) -> list[dict]:
        """The sorter's cards for this scanner's session list, which each new run starts over."""
        if sc is not scanner:
            return []
        rows = sorter_session.rows()
        if sorter_session.since:
            sc.start_over(sorter_session.since)
        ended = sorter_session.finished()
        if ended and sc.saved_after(ended + 2):   # a hand scan after the run: a new session
            sorter_session.clear()
            sc.start_over(ended + 2)
            rows = sorter_session.rows()
        return rows

    def state_for(sc: Scanner, extra: dict | None = None):
        sorted_cards = sorter_cards(sc)
        s = sc.state() | (extra or {})
        s["db_count"] = scanner.matcher.card_count
        s["learned"] = scanner.matcher.learned_count
        rate = f"US$1 = CA${config.USD_TO_CAD:.4f}"
        s["prices"] = region.prices_line(
            vault_line(scanner.vault)
            if scanner.vault
            else f"Scryfall {'live ' if live else ''}prices in CAD ({rate})"
        )
        s["live"] = bool(live)
        s["bin_names"] = sort_rules.names()
        s["piles"] = sort_rules.has_own()   # the page says "Pile 2", not "Bin 2"
        s["alerts"] = wishlist.load_alerts()
        # Cards you're looking for, marked on the page: on your wishlist ("wanted"), or still
        # missing from a saved deck or on the Bins page's wanted list ("needed"). Whoever the
        # scanner saves for, like the alerts when a card is saved.
        with accounts.acting_as(sc.account) if sc.account else contextlib.nullcontext():
            wanted = wishlist.wanted_names()
            saved_needs = {e.get("track"): e.get("needed") for e in s["session"] if e.get("track") is not None}
            saved_finds = {e.get("track"): e.get("find") for e in s["session"] if e.get("track") is not None}
            for c in s["cards"]:
                if c["card"]:
                    c["card"]["wanted"] = name_key(c["card"]["name"]) in wanted
                    # a saved card isn't missing any more: keep what it was needed for
                    c["card"]["needed"] = needed_for(c["card"]["name"]) or (
                        (saved_needs.get(c["track"]) or []) if c["saved"] else [])
                    c["card"]["find"] = saved_finds.get(c["track"]) if c["saved"] else None if sc.proxy else find_for(
                        SimpleNamespace(id=c["card"]["id"], name=c["card"]["name"]), c["card"]["foil"],
                        c["card"]["price"], live)
            s["session"] = [c | {"wanted": name_key(c["name"]) in wanted,
                                 "needed": c.get("needed") if "needed" in c else needed_for(c["name"])}
                            for c in s["session"]]
        s["can_undo"] = bool(s["session"])   # Undo takes back this scanner's own saves, not the sorter's
        if sc is scanner:
            merge_session(s, sorted_cards, SESSION_SHOWN)
        if request.args.get("list") == "value":   # the list's "Most valuable" order: of all of them
            with sc.lock:
                mine = list(sc.session)
            s["session_top"] = most_valuable(mine, sorted_cards, SESSION_SHOWN)
        s["locked"] = security.enabled()
        if accounts.enabled():   # whose cards this scanner saves into
            whose = accounts.public(sc.account or accounts.owner())
            s["saving_to"] = {"username": whose["username"], "name": whose["name"]}
            s["me"] = accounts.current()
        s["on_pi"] = ON_PI
        s["sorter"] = ON_PI or bool(remote_url())   # a machine to run: the Scan page shows Start sorting
        s["scanners"] = [   # who else is scanning right now
            {"name": other.source.name, "owner": other.owner or (accounts.public(other.account)["name"] if other.account else ""),
             "cards": len(other.session)}
            for other in list(scanners.values()) if other is not sc and not other.stopped
        ]
        return jsonify(s)

    @app.post("/api/settings")
    def settings():
        body = request.get_json(force=True)
        sc = acting()
        remember = sc is scanner   # a phone's choices last as long as its page does
        tell_pi = False
        with sc.lock:
            for key in ("foil", "proxy", "auto", "collect", "learn"):
                if key in body and not (key in ("collect", "learn") and accounts.guest(mine(sc))):
                    setattr(sc, key, bool(body[key]))
            if "collect" in body and not sc.collect:
                for t in sc.tracks:
                    sc.finish_capture(t)
            if ("collect" in body or "learn" in body) and remember:
                save_settings(collect=sc.collect, learn=sc.learn)
            if "slots" in body:
                slots = clean_slots(body["slots"])
                if slots is None:
                    return jsonify(
                        {
                            "error": "Slots must be [x0, y0, x1, y1] each, as shares of the picture"
                        }
                    ), 400
                sc.slots = slots
            if body.get("mode") in ("auto", "slots"):
                sc.mode = body["mode"]
            if "slots" in body or "mode" in body:
                sc.forget_tracks()  # the cards on the table get their numbers afresh
                if remember:
                    save_settings(mode=sc.mode, slots=sc.slots)
            if "sets" in body or "sets_bin" in body:
                # The sets this pile holds (none: any card), and the bin a sort run gives
                # the other sets' cards (null: the unread bin).
                chosen = pile.clean_sets(body.get("sets")) if "sets" in body else sc.sets
                if chosen is None:
                    return jsonify({"error": "sets must be a list of set codes, like [\"blb\", \"dsk\"]"}), 400
                known = {str(code).lower() for code, _name, _n in scanner.matcher.sets()}
                strange = [code.upper() for code in chosen if code not in known]
                if strange:
                    return jsonify({"error": f"The card database has no set called {', '.join(strange[:5])}"}), 400
                raw_bin = body.get("sets_bin") if "sets_bin" in body else sc.sets_bin
                if raw_bin is not None and pile.clean_bin(raw_bin) is None:
                    return jsonify({"error": "sets_bin must be one of the sorter's bins, or null for the unread bin"}), 400
                sc.set_sets(chosen, raw_bin)
                if remember:
                    save_settings(sets=list(sc.sets), sets_bin=sc.sets_bin)
            if "restore_view" in body and not remember:
                # a phone or computer page putting back the view it kept for its camera
                sc.restore_view(body["restore_view"])
            if "rotate" in body or "crop" in body:
                rotate = view.clean_rotation(body["rotate"]) if "rotate" in body else None
                crop = body.get("crop", False)
                if crop not in (None, False):
                    crop = view.clean_box(crop)
                    if crop is None:
                        return jsonify({"error": "Crop must be [x0, y0, x1, y1] as shares of the picture"}), 400
                if "rotate" in body and rotate is None:
                    return jsonify({"error": "Rotate must be 0, 90, 180 or 270"}), 400
                sc.set_view(rotate, crop)
                if remember:
                    save_settings(rotate=sc.rotate, crop=sc.crop, slots=sc.slots, straight=sc.straight,
                                  **sc.bed_settings())
            if "auto_straight" in body:
                sc.auto_straight = bool(body["auto_straight"])
                if remember:
                    save_settings(auto_straight=sc.auto_straight)
            if "min_card" in body:
                raw = body["min_card"]
                if raw == "bed":
                    try:
                        sc.set_min_card_from_bed()
                    except ValueError as e:
                        return jsonify({"error": str(e)}), 400
                elif raw is None:
                    sc.min_card = None
                    sc.forget_tracks()
                else:
                    value = clean_min_card(raw)
                    if value is None:
                        return jsonify({"error": "min_card must be a share of the picture from 0.005 to 0.9, \"bed\" or null"}), 400
                    sc.min_card = value
                    sc.forget_tracks()
                if raw is None:
                    sc.bed_box = None
                    sc.empty_bed = sc.empty_look = None
                if remember:
                    save_settings(**sc.bed_settings())
            if "empty_bed" in body:
                # "now": the bed is bare, remember it; null: forget it
                if body["empty_bed"] is None:
                    sc.empty_bed = sc.empty_look = None
                    sc.forget_pinned_bare(save=remember)
                    if remember:   # a phone or desk scanner only forgets its own
                        save_settings(empty_bed=None, empty_look=None)
                elif body["empty_bed"] == "now":
                    # the bare bed for good (pin_bare_bed), and its fingerprint in the bed box
                    # when Whole cards only marks one (remember_empty_bed)
                    pinned = sc.pin_bare_bed(save=remember)
                    boxed = sc.remember_empty_bed(save=remember)
                    if not pinned and not boxed:
                        return jsonify({"error": "No picture from the camera yet: try again in a moment"}), 400
                    # The sorter's own picture, watched from the server: the Pi's scanner runs
                    # the sorting, so it is the one that has to remember (after the lock).
                    tell_pi = remember and isinstance(sc._next_source or sc.source, RemoteCameraSource)
                    sc.forget_tracks()
                else:
                    return jsonify({"error": "empty_bed must be \"now\" or null"}), 400
            if "bed_box" in body:
                box = view.clean_box(body["bed_box"]) if body["bed_box"] is not None else None
                if body["bed_box"] is not None and box is None:
                    return jsonify({"error": "bed_box must be [x0, y0, x1, y1] as shares of the picture, or null"}), 400
                if box != sc.bed_box:   # the bare bed was measured in the old box
                    sc.empty_bed = sc.empty_look = None
                sc.bed_box = box
                sc.forget_tracks()
                if remember:
                    save_settings(**sc.bed_settings())
            if "straighten" in body:
                try:
                    raw = body["straighten"]
                    # true: find the card; a list of 4 [x, y] shares: the card's corners by hand
                    sc.set_straight(bool(raw), raw if isinstance(raw, list) else None)
                except ValueError as e:
                    return jsonify({"error": str(e)}), 400
                if remember:
                    save_settings(straight=sc.straight)
            outline = str(body.get("outline", ""))
            if len(outline) == 7 and outline[0] == "#":
                try:
                    r, g, b = (int(outline[i : i + 2], 16) for i in (1, 3, 5))
                    sc.outline = (b, g, r)
                except ValueError:
                    pass
        told = getattr(machine, "bed_is_empty", None)
        if tell_pi and told is not None:
            try:
                told()
            except Exception as e:
                return jsonify({"error": f"Remembered here, but the sorter's Pi didn't take it: {e}"}), 502
        return state_for(sc)

    @app.get("/api/cameras")
    def cameras():
        cams = list_cameras()
        if remote_url():   # the server: the sorter Pi's camera, over the network
            cams.append({"index": RemoteCameraSource.index, "name": "Sorter's Pi camera", "remote": remote_url()})
        return jsonify(cams)

    @app.post("/api/camera")
    def camera():
        body = request.get_json(force=True)
        if body.get("index") == BrowserSource.index:
            return browser_camera(body)
        if not accounts.can("machine"):
            refuse("Only people with the machine permission can switch the machine's camera")
        current = camera_info(scanner._next_source or scanner.source)
        if body.get("index") == RemoteCameraSource.index:
            if not remote_url():
                return jsonify({"error": "No sorter Pi is set up here (MTG_MACHINE_URL)."}), 400
            if current and current["index"] == RemoteCameraSource.index:
                return state()
            source = RemoteCameraSource(remote_url())
            scanner.use_source(source)
            save_settings(camera={"index": source.index, "name": source.name})
            return state()
        try:
            index, name = int(body["index"]), body.get("name")
        except (KeyError, TypeError, ValueError, OverflowError):
            index = None
        if index is None or not -1000 <= index <= 1000:   # webcams count up from 0; the Pi camera is a small number too
            return jsonify({"error": "Pick a camera from the list"}), 400
        if current and current["index"] == index:
            return state()
        try:
            source = CameraSource(index, name)
        except RuntimeError as e:
            return jsonify({"error": f"{e} Is another app using it?"}), 409
        scanner.use_source(source)
        save_settings(camera={"index": source.index, "name": source.name})
        return state()

    # --- Scanning with the camera of the phone or computer that has the page open ---
    # The page picks "This device's camera" and gets a scanner of its own, fed by the
    # pictures it sends to /api/frame. Every phone scans on its own table at the same
    # time, and the machine's camera carries on untouched. The page names its scanner
    # with the token it made up, in the X-Scanner header of everything it asks for.
    # When the page closes (or goes quiet for ten minutes) its scanner is dropped.

    def make_room(me):
        """One person's scanners stay few. Every page that turns its camera on gets a scanner
        and a thread of its own, and one that just goes away keeps them for ten minutes: a
        page stuck reloading (or a script) could fill the server with them. So one more than
        MOST_SCANNERS_EACH drops the one whose page has sent no picture for the longest."""
        own = [(t, s) for t, s in list(scanners.items()) if not s.stopped and mine(s) == me]
        while len(own) >= (1 if accounts.guest(me) else MOST_SCANNERS_EACH):
            quietest = max(own, key=lambda ts: getattr(ts[1].source, "quiet_for", lambda: 0.0)())
            own.remove(quietest)
            scanners.pop(quietest[0], None)
            with quietest[1].lock:
                quietest[1].forget_tracks()
            quietest[1].stop()

    def browser_camera(body):
        token = str(body.get("token") or "")
        if not token or len(token) > CAMERA_TOKEN_MAX:
            return jsonify({"error": "Missing camera token"}), 400
        who = str(body.get("who") or "").strip()[:40]
        with scanners_lock:
            sc = scanners.get(token)
            if sc is not None and not sc.stopped and accounts.enabled() and mine(sc) != accounts.current():
                refuse("That's someone else's scanner")
            if sc is None or sc.stopped:
                make_room(accounts.current())
                stranger = accounts.guest(accounts.current())
                if stranger and sum(1 for s in list(scanners.values())
                                    if not s.stopped and accounts.guest(mine(s))) >= GUEST_SCANNERS:
                    return jsonify({"error": "Many people are scanning right now. Try again in a few minutes, "
                                             "or add photos of your cards"}), 503
                source = BrowserSource(token, str(body.get("name") or "")[:40] or None)
                sc = Scanner(scanner.matcher, scanner.vault, source, scanner.live)
                sc.captures = scanner.captures    # one log of collected scans for everyone
                sc.learn = scanner.learn and not stranger   # a stranger teaches the shared scanner nothing
                sc.by = sc.account = accounts.current()   # cards go into the phone's person's collection
                sc.on_stop = lambda gone: scanners.pop(token, None) if scanners.get(token) is gone else None
                scanners[token] = sc
                threading.Thread(target=sc.run, name=f"scanner-{token[:8]}", daemon=True).start()
        if "who" in body:
            sc.owner = who
        if "for" in body and accounts.enabled():   # ...or the one an admin picked on the page
            sc.account = save_for(body.get("for"), sc.by)
        return state_for(sc)

    # "Cards go into" on the Scan page while it scans with this device's camera: whose
    # collection a phone's or computer's scanner saves into. Nic (2026-12-03): "on the
    # manual scans I can't select whose account I'm scanning for." Admins pick any
    # account (like the machine's, machine_account.py); everyone else sees their own.
    # The page keeps the choice and hands it back each time its scanner starts.
    def scanner_account_state(sc: Scanner):
        on = accounts.enabled()
        me = accounts.current()
        admin = on and accounts.can("admin")
        people = [a for a in accounts.everyone() if not a["guest"] or a["username"] in (me, sc.account)] if on else []
        return {
            "accounts": on,
            "user": (sc.account or accounts.owner()) if on else None,
            "owner": accounts.owner() if on else None,
            "me": me,
            "can_pick": admin,
            "choices": [{"username": a["username"], "name": a["name"], "owner": a["owner"]}
                        for a in people if admin or a["username"] in (me, sc.account)],
        }

    def own_scanner() -> Scanner:
        sc = current()
        if sc is scanner:
            abort(make_response(jsonify({"error": "That's the machine's camera: pick its account on the Machine page"}), 409))
        if accounts.enabled() and mine(sc) != accounts.current() and not accounts.can("admin"):
            refuse("That's someone else's scanner")
        return sc

    @app.get("/api/scanner/account")
    def scanner_account():
        return jsonify(scanner_account_state(own_scanner()))

    @app.post("/api/scanner/account")
    def scanner_account_pick():
        if not accounts.enabled():
            return jsonify({"error": "Turn on accounts first (Settings, Accounts)."}), 400
        if not accounts.can("admin"):
            refuse("Only an admin can scan cards into someone else's account")
        sc = own_scanner()
        user = str((request.get_json(silent=True) or {}).get("user") or "").strip()[:40]
        if user and not accounts.get(user):
            return jsonify({"error": "There's no account with that username."}), 400
        with sc.lock:
            sc.account = user or mine(sc) or accounts.current()
        return jsonify(scanner_account_state(sc))

    def browser_scanner():
        token = request.headers.get("X-Scanner") or request.headers.get("X-Camera-Token") or ""
        sc = scanners.get(token)
        return sc if sc and not sc.stopped and isinstance(sc.source, BrowserSource) else None

    @app.post("/api/frame")
    def frame():
        """One picture from the device's camera (a JPEG, sent as the request body)."""
        sc = browser_scanner()
        if sc is not None and accounts.enabled() and mine(sc) != accounts.current():
            sc = None
        if sc is None:
            return jsonify({"error": "This device isn't scanning anymore: pick its camera again"}), 409
        too_big = jsonify({"error": "That picture is too big"}), 413
        if (request.content_length or 0) > FRAME_MAX_BYTES:
            return too_big
        system.hold_updates()   # scanning right now: a new version waits a few minutes
        data = request.stream.read(FRAME_MAX_BYTES + 1)
        if len(data) > FRAME_MAX_BYTES:
            return too_big
        img = decode_picture(data)
        if img is None:
            return jsonify({"error": "Couldn't read the picture"}), 400
        sc.source.push(img)
        return "", 204

    @app.post("/api/camera/focus")
    def camera_focus():
        """Focus for the Pi camera: {"cm": null} keeps refocusing by itself, {"cm": 12}
        locks the lens 12 cm away (the scan bed). Kept for next time."""
        if not accounts.can("machine"):
            refuse("Only people with the machine permission can change the machine's camera")
        cm = (request.get_json(force=True, silent=True) or {}).get("cm")
        if cm is not None:
            try:
                cm = float(cm)
            except (TypeError, ValueError):
                return jsonify({"error": "Focus distance must be a number of cm"}), 400
            if not 3 <= cm <= 1000:
                return jsonify({"error": "Focus distance must be between 3 and 1000 cm"}), 400
        source = scanner._next_source or scanner.source
        if not (hasattr(source, "set_focus") and source.set_focus(cm)):   # webcams, demo photos, phones
            return jsonify({"error": "This camera can't change its focus"}), 409
        cameras_mod.focus_cm = cm
        save_settings(focus_cm=cm)
        return state()

    @app.post("/api/camera/release")
    def release_camera():
        """The device stopped scanning: its scanner goes away (its cards are saved already)."""
        body = request.get_json(force=True, silent=True) or {}
        token = str(body.get("token") or "")
        sc = scanners.get(token)
        if sc is not None and accounts.enabled() and mine(sc) != accounts.current() and not accounts.can("admin"):
            sc = None
        if sc is not None:
            scanners.pop(token, None)
            with sc.lock:
                sc.forget_tracks()
            sc.stop()
        return "", 204

    @app.post("/api/wrong")
    def wrong():
        """The scanner named the wrong card. Kept in the capture log to improve recognition."""
        body = request.get_json(force=True)
        sc = acting()
        with sc.lock:
            t = sc.track(body.get("track"))
            if t and t.capture:
                t.capture["verdict"] = "wrong"
        return state()

    @app.get("/api/pile/sets")
    def pile_sets():
        """Every set in the card database, by name, for choosing the sets of a pile."""
        found = [{"set": code, "name": name or code, "cards": n} for code, name, n in scanner.matcher.sets()]
        found.sort(key=lambda s: (s["name"].lower(), s["set"]))
        return jsonify({"sets": found})

    @app.get("/api/search")
    def search():
        text = request.args.get("q", "").strip()
        cards = scanner.matcher.search(text) if len(text) >= 2 else []
        return jsonify([card_info(c, False, scanner.vault, live=live) for c in cards])

    @app.get("/api/printings")
    def printings():
        """Every printing of a card name, newest first, with prices: Scryfall's list when
        online, plus the ones in the database."""
        name = request.args.get("name", "").strip()
        foil = request.args.get("foil") == "1"
        found = {c.id: c for c in (live.printings(name) if live and name else [])}
        for c in scanner.matcher.printings(name):
            found.setdefault(c.id, c)
        return jsonify([card_info(c, foil, scanner.vault, live=live) for c in found.values()])

    @app.post("/api/correct")
    def correct():
        """You picked the card that's really under the camera: save it, and remember the
        right answer for training."""
        body = request.get_json(force=True)
        card = lookup(scanner, body.get("id"))
        if card is None:
            return unknown_card()
        sc = acting()
        with sc.lock:
            t = sc.track(body.get("track"))
            if t:
                if t.capture:
                    t.capture.update(verdict="corrected", correct_id=card.id)
                t.fix = (t.streak_key or "unknown", card)
                # If the wrong card was already saved for it, take that one back out.
                wrong = (
                    next(
                        (e for e in reversed(sc.session) if e["track"] == t.id),
                        None,
                    )
                    if t.saved
                    else None
                )
                if wrong and remove_entry(
                    wrong.get("_csv") or sc.collection(), wrong["id"], wrong["scanned_at"]
                ):
                    sc.session.remove(wrong)
                    with accounts.acting_as(sc.account):
                        deck_found.unscanned(wrong["id"], wrong.get("foil"))
                t.status, t.card, t.confidence, t.candidates = "locked", card, None, []
            sc._save(card, bool(body.get("foil")), t)
        return state_for(sc)

    # --- Train tab ---

    def training_info():
        include_auto = request.args.get("auto", "0") == "1"
        rows = scanner.captures.rows()
        if request.args.get("show") != "all":
            rows = [
                r for r in rows if true_card(r) is None and r["verdict"] != "ignore"
            ]
        scans = []
        for r in rows[::-1][:120]:
            truth = true_card(r)
            scans.append(
                r | {"true_name": getattr(scanner.matcher.find_card(truth), "name", "") if truth else ""}
            )
        return jsonify(
            {
                "counts": scanner.captures.counts,
                "learned": scanner.matcher.learned_count,
                "ready": len(
                    ready_to_learn(scanner.matcher, scanner.captures, include_auto)
                ),
                "scans": scans,
            }
        )

    @app.get("/api/training")
    def training():
        return training_info()

    @app.post("/api/label")
    def label():
        """Label a collected scan: {crop, id} for the right card, or {crop, verdict}
        with "saved" (the guess was right) or "ignore" (bad picture)."""
        body = request.get_json(force=True)
        changes = (
            {"verdict": "corrected", "correct_id": body["id"]}
            if body.get("id")
            else {"verdict": body["verdict"], "correct_id": ""}
            if body.get("verdict") in ("saved", "ignore")
            else None
        )
        if changes is None:
            return jsonify({"error": "Send a card id, or verdict saved/ignore"}), 400
        if not isinstance(body.get("crop"), str):
            return jsonify({"error": "Send the scan's crop, to say which scan this is"}), 400
        with scanner.lock:
            if not scanner.captures.update(body["crop"], **changes):
                return jsonify({"error": "That scan isn't in the log"}), 404
        return training_info()

    @app.post("/api/train")
    def train_now():
        include_auto = bool(request.get_json(force=True).get("include_auto", False))
        with scanner.lock:
            for t in scanner.tracks:  # include the cards on the table right now
                scanner.finish_capture(t)
        # Training reads every scan and reloads the database: seconds on the Pi. Holding the
        # scanner's lock all that time froze the picture, every page and a sort run. It
        # doesn't need it: the database has a lock of its own, and the log is only read.
        result = train(scanner.matcher, scanner.captures, include_auto)
        return jsonify(result)

    @app.post("/api/forget")
    def forget():
        return jsonify({"removed": forget_all(scanner.matcher)})

    @app.get("/captures/<path:name>")
    def capture_file(name):
        return send_from_directory(config.CAPTURES_DIR, name)

    @app.post("/api/add")
    def add():
        body = request.get_json(force=True)
        card = lookup(scanner, body.get("id"))
        if card is None:
            return unknown_card()
        sc = acting()
        with sc.lock:
            t = sc.track(body.get("track"))
            # saved already (a double click, or Auto just did): once is enough
            if not (t is not None and t.saved and t.card is not None and t.card.id == card.id):
                sc._save(card, bool(body.get("foil")), t)
        return state_for(sc)

    @app.post("/api/save_all")
    def save_all():
        """Save every recognized card on the table that isn't saved yet (not the unsure ones)."""
        foil = bool(request.get_json(force=True).get("foil"))
        sc = acting()
        with sc.lock:
            for t in sorted(sc.tracks, key=lambda t: t.number):
                if t.status == "locked" and not t.saved:
                    sc._save(t.card, foil, t)
        return state_for(sc)

    @app.post("/api/undo")
    def undo():
        sc = acting()
        result = None
        with sc.lock:
            last = sc.session[-1] if sc.session else None
            if last:
                # The exact card saved last (an import may have added rows after it since),
                # in the collection it went into (the machine saves into whoever pressed).
                path = last.get("_csv") or sc.collection()
                removed = bool(remove_entry(path, last["id"], last.get("scanned_at", ""))
                               or (not last.get("scanned_at") and remove_last(path)))
                # Gone from the collection already (deleted or changed on another page):
                # it leaves the session all the same, or Undo would be stuck on it for good.
                sc.session.pop()
                with accounts.acting_as(sc.account):
                    deck_found.unscanned(last["id"], last.get("foil"))
                result = {"undone": removed, "name": last["name"]}
                t = sc.track(last["track"])
                if removed and t and t.card and t.card.id == last["id"]:
                    t.saved = False
                    if t.capture and t.capture["verdict"] in ("saved", "auto-saved"):
                        t.capture["verdict"] = ""
        return state_for(sc, {"undo": result})

    guest_photos = threading.Semaphore(2)   # reading photos is heavy: strangers' take turns

    @app.post("/api/photos")
    def photos():
        if not accounts.guest(accounts.current()):
            return read_photos()
        if not guest_photos.acquire(timeout=40):
            return jsonify({"error": "Many people are adding photos right now. Try again in a minute"}), 503
        try:
            return read_photos()
        finally:
            guest_photos.release()

    def read_photos():
        results = []
        # "index": which of the uploaded files a result is for (phones name every photo
        # image.jpg, so the page can't go by the name)
        for index, f in enumerate(request.files.getlist("photos")):
            data = f.read(PHOTO_MAX_BYTES + 1)   # (no further: a huge file never fills the memory)
            if len(data) > PHOTO_MAX_BYTES:
                results.append({"file": f.filename, "index": index, "error": "This file is too big to be a photo"})
                continue
            frame = decode_picture(data)
            if frame is None:
                results.append({"file": f.filename, "index": index, "error": "Couldn't open this file"})
                continue
            # A photo can show a whole table of cards: report each one (and each of the
            # cards lying close enough together to come out as one outline).
            found = [
                m
                for outlines in find_cards(frame)
                for _, m in identify_card(scanner.matcher, frame, outlines, wait=FETCH_SECONDS)
            ]
            cards = [m for m in found if m.card]
            if not cards:
                # Nothing read: the card may fill the whole photo, edges and all.
                filled = identify_filled(scanner.matcher, frame, wait=FETCH_SECONDS)
                if filled is not None:
                    found = cards = [filled]
            if not found:
                results.append(
                    {"file": f.filename, "index": index, "error": "No card found in the photo"}
                )
            elif not cards:
                results.append(
                    {
                        "file": f.filename,
                        "index": index,
                        "error": "Card not recognized"
                        if len(found) == 1
                        else f"None of the {len(found)} cards recognized",
                    }
                )
            for m in cards:
                results.append(
                    {
                        "file": f.filename,
                        "index": index,
                        "card": card_info(m.card, False, scanner.vault, m.distance, live)
                        | {"confidence": m.confidence},
                    }
                )
        return jsonify(results)

    @app.get("/api/session.csv")
    def session_download():
        """This session's cards with their values, sorted without saving or not."""
        sc = current()
        rows = sorter_cards(sc)
        with sc.lock:
            mine = list(sc.session)
        if not mine and not rows:
            return Response("No cards in this session yet.", status=404)
        # (the mark at the start has Excel read the accents right)
        return Response("\ufeff" + session_csv(mine, rows), mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="session-{time.strftime("%Y-%m-%d-%H%M")}.csv"',
            "Cache-Control": "no-store"})

    @app.post("/api/session/clear")
    def session_clear():
        """Empty the list on the page, and only that: no saved card is touched, and a sort run
        stays under Past runs."""
        sc = current()
        if sc is scanner:
            sorter_session.clear()
        elif accounts.enabled() and mine(sc) != accounts.current() and not accounts.can("admin"):
            refuse("That's someone else's scanner")
        sc.clear_session()
        return state_for(sc)

    def session_cards():
        """This session's cards, oldest first, and when its sort run started (0: none did)."""
        sc = current()
        rows = sorter_cards(sc)
        with sc.lock:
            cards = list(sc.session)
        return cards + rows, sorter_session.since if sc is scanner else 0

    def session_goes_into() -> str | None:
        """Whose cards this session's are. Only looks: acting() would point the machine's
        scanner at whoever asked."""
        sc = current()
        if sc is scanner:
            return machine_account.for_machine(accounts.current())
        if mine(sc) != accounts.current() and not accounts.can("admin"):
            refuse("That's someone else's scanner")
        return sc.account
    add_session_deck_routes(app, session_cards, session_goes_into, live)   # "Make a deck"

    @app.get("/api/collection.csv")
    def download():
        path = accounts.collection_csv()
        if not path.exists():
            return Response("No cards saved yet.", status=404)
        return send_file(
            path, as_attachment=True, download_name="collection.csv"
        )

    @app.errorhandler(404)
    def not_found(_e):
        """A mistyped or old address: SortR's own page with a way back, not a bare error.
        (The login and the PIN are checked before this, as for every page.)"""
        if request.path.startswith("/api/"):
            return jsonify({"error": "That isn't something SortR knows how to do"}), 404
        page = assets.stamp(NOT_FOUND_PAGE.encode(), WEB)
        return Response(page, status=404, mimetype="text/html")

    @app.errorhandler(HTTPException)
    def refused_by_flask(e):
        """Flask's own "no" (a body it couldn't read, a GET where a POST belongs): a button
        gets an answer it can show instead of a page of HTML."""
        if not request.path.startswith("/api/") or e.response is not None or not 400 <= (e.code or 0) < 500:
            return e
        said = {400: "SortR couldn't read what was sent", 405: "That isn't something SortR knows how to do",
                413: "That is too much to send in one go"}.get(e.code) or e.description or e.name
        return jsonify({"error": said}), e.code

    @app.errorhandler(500)
    def crashed(_e):
        """Something in the app itself went wrong (the reason is in the log by now). A button
        gets an answer it can show, a page gets SortR's own page with a way back."""
        if request.path.startswith("/api/"):
            return jsonify({"error": "SortR hit a problem doing that. Try again; if it keeps happening, the "
                                     "reason is in the App log on the Maintenance page"}), 500
        page = assets.stamp(NOT_FOUND_PAGE.replace("Page not found", "Something went wrong")
                            .replace("That page doesn't exist.", "Something went wrong.")
                            .replace("The link may be old, or mistyped.",
                                     "SortR hit a problem showing this page. Try again in a moment.").encode(), WEB)
        return Response(page, status=500, mimetype="text/html")

    return app


NOT_FOUND_PAGE = """<!doctype html>
<html lang="en" data-theme="system">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <link rel="icon" href="/static/app-icon.svg" type="image/svg+xml">
  <meta name="color-scheme" content="dark light">
  <title>SortR · Page not found</title>
  <link rel="stylesheet" href="/static/style.css">
  <script src="/static/i18n.js" data-fr="/static/fr.js"></script>
  <script src="/static/look.js"></script>
</head>
<body>
  <header class="top">
    <div class="brand"><span>SortR</span></div>
  </header>
  <script src="/static/find.js"></script>
  <script src="/static/shell.js"></script>
  <main class="coll">
    <h1>That page doesn't exist.</h1>
    <p class="sub">The link may be old, or mistyped.</p>
    <p><a class="btn" href="/">Go to Home</a></p>
  </main>
</body>
</html>
"""


def decode_picture(data: bytes):
    """A picture sent to the app, or None if it can't be read (or is over the size limit at
    the top of this file, which some OpenCV versions raise as an error)."""
    try:
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        return None


def clean_spot(value):
    """4 [x, y] corners as shares of the picture (Scanner.card_spot), or None."""
    try:
        pts = np.asarray(value, np.float32).reshape(4, 2)
    except (TypeError, ValueError):
        return None
    if not np.all(np.isfinite(pts)) or pts.min() < -0.05 or pts.max() > 1.05:
        return None
    return pts


def clean_min_card(value) -> float | None:
    """A smallest-card share of the picture (0.005 to 0.9), or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return round(value, 4) if 0.005 <= value <= 0.9 else None


def load_settings() -> dict:
    try:
        saved = json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


# The scanner thread, a sort run (once per card) and the pages all save settings: one at a
# time, or two at once read each other's half-written file and kept only their own change
# (the crop, slots, bed box and camera all lost).
_SETTINGS_LOCK = threading.Lock()


def save_settings(**changes):
    with _SETTINGS_LOCK:
        try:
            config.DATA_DIR.mkdir(exist_ok=True)
            try:
                text = SETTINGS_FILE.read_bytes()
            except FileNotFoundError:
                text = b"{}"
            try:
                saved = json.loads(text)
            except ValueError:   # not JSON, or not even text
                saved = None
            if not isinstance(saved, dict):
                # damaged: keep a copy to look at, then start again from what's changed
                SETTINGS_FILE.with_suffix(".bad").write_bytes(text)
                saved = {}
            # written next to it and then swapped in, so a restart mid-write can't leave
            # half a file
            tmp = SETTINGS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(saved | changes))
            tmp.replace(SETTINGS_FILE)
        except OSError:
            pass


def startup_camera(index: int | None) -> CameraSource:
    """--camera if given; otherwise the camera picked last time on the page (found by
    name, since numbers can change when cameras are plugged in); otherwise the first."""
    cams = list_cameras()
    names = {c["index"]: c["name"] for c in cams}
    if index is None:
        index = cams[0]["index"] if cams else 0
        try:
            last = load_settings()["camera"]
            index = next(c["index"] for c in cams if c["name"] == last["name"])
        except (KeyError, TypeError, StopIteration):
            pass
    cameras_mod.focus_cm = saved_focus()  # the Pi camera opens with the focus picked last time
    try:
        return CameraSource(index, names.get(index))
    except RuntimeError as e:
        raise RuntimeError(f"{e} Try --camera 1, or --demo <folder> to test without one.")


def saved_focus() -> float | None:
    """The Pi camera focus picked on the page: None for auto, else a distance in cm."""
    cm = load_settings().get("focus_cm")
    return float(cm) if isinstance(cm, (int, float)) and 3 <= cm <= 1000 else None


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--camera",
        type=int,
        help="webcam number, -1 for the Pi camera (default: the one picked last time, else the Pi camera or webcam 0)",
    )
    parser.add_argument("--demo", help="folder of photos to use instead of a webcam")
    parser.add_argument(
        "--host", default="127.0.0.1", help="0.0.0.0 to open it from other devices"
    )
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="don't look up today's prices or other printings on Scryfall",
    )
    args = parser.parse_args()

    applog.to_terminal()   # warnings, errors and crash reports, with the time
    # The first start of a new version: a checked backup before anything is opened or changed.
    backups.before_update()
    matcher = open_matcher(config.DB_PATH)   # a damaged database is set aside, and the app still starts
    vault = VaultPrices.load(config.VAULT_PRICES)
    rate, rate_date = load_rate()
    exchange.load_all()
    print(
        f"US dollar = {rate:.4f} CAD"
        + (f" (Bank of Canada, {rate_date})" if rate_date else " (offline default)")
    )
    if args.demo:
        source = DemoSource(args.demo)
    else:
        try:
            source = startup_camera(args.camera)
        except RuntimeError as e:
            if remote_url():   # the server: no camera of its own, so watch the sorter Pi's
                source = RemoteCameraSource(remote_url())
                print(f"Camera: the sorter's Pi camera, over the network from {remote_url()}")
            else:
                print(f"{e} Starting anyway; trying again every few seconds.")
                source = WaitingForCamera(args.camera)
    if isinstance(source, CameraSource):
        print(
            f"Camera: {source.name}, {source.size[0]}x{source.size[1]} {source.format}"
            + (
                ""
                if source.format in ("MJPG", "PICM")
                else " (not MJPG: expect a low frame rate)"
            )
        )
    if not args.offline:
        # Stock pictures to tell look-alike printings apart, fetched as cards are seen.
        matcher.pictures = StockPictures(config.STOCK_DIR)
        deck_finds.online = True    # EDHREC's lists, for better cards to swap into your decks
        embedder.fill(matcher)      # sets newer than the recognizer's catalog, added in the background
    scanner = Scanner(matcher, vault, source, None if args.offline else Live())
    if isinstance(source, WaitingForCamera):
        source.on_found = scanner.use_source
    scanner.restore(load_settings())

    print(
        f"Loaded {matcher.card_count} cards ({matcher.learned_count} learned scans). Open http://localhost:{args.port} in your browser."
    )
    if not matcher.card_count:
        print(
            "The card database is empty, so nothing can be recognized yet: restore a backup on the "
            "Maintenance page, or press Download every card there (see README.md)."
        )
    machine = RemoteMachine(remote_url()) if remote_url() else Machine()
    if isinstance(machine, Machine) and ON_PI and machine.power_on():
        # Mk2: the relay gives the servos, feeder and lights their 5 V (MK2.md, Power)
        print("Machine: the power relay is on.")
        time.sleep(0.3)   # let the 5 V settle before the light bars are sent their colour
    if isinstance(machine, Machine):
        # The Mault sorter's gate 1 counts the cards fed in; each one starts the table afresh,
        # so copies of one card fed back to back each count (Scanner._new_card_check).
        machine.watch_arrivals()
        scanner.card_arrivals = lambda: machine.arrivals
    scanner.lights = make_lights()
    scanner.lights.start()  # shows the saved color (nothing happens without light bars)
    threading.Thread(target=scanner.run, daemon=True).start()
    app = create_app(scanner, machine)
    # The server: copy the cards the sorter's Pi saves into the collection here, and hand the
    # Pi this site's store prices, so the sorter prices a card as the site does.
    pi_sync.start(unlisted=app.config["weekly"].watch.unlisted)
    if not demo.ON and not price_watch.follows_a_server():
        # The cards the sorter finds for the decks go on their lists (mtgscanner/deck_found.py).
        # Not on a sorter Pi that a server reads: the decks and the lists are on the server.
        app.config["deck_found"].start()
    if not demo.ON:
        # A backup a day, kept in data/backups (mtgscanner/backups.py). Not while a sort run goes.
        backups.Daily(busy=lambda: scanner.sorting or getattr(scanner.source, "sorting", False)).start()
    if isinstance(machine, Machine) and ON_PI:
        # The servos to their saved home positions (Machine page: Home), in the background
        # so the page is up straight away.
        threading.Thread(target=home_at_startup, args=(machine,), daemon=True).start()
    # The weekly Canadian price check and card database update (see mtgscanner/vault.py).
    threading.Thread(target=app.config["weekly"].loop, daemon=True).start()
    # The price watcher: every owned card's store price, read again all day (mtgscanner/price_watch.py).
    # Not on a sorter Pi that a server reads its cards from: the server watches the prices.
    if not args.offline and not demo.ON and not price_watch.follows_a_server():
        threading.Thread(target=app.config["weekly"].watch.loop, daemon=True).start()
    try:
        app.run(host=args.host, port=args.port, threaded=True)
    finally:
        with scanner.lock:
            scanner.forget_tracks()  # log the cards still on the table


if __name__ == "__main__":
    main()
