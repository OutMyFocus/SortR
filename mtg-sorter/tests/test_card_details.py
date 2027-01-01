"""Foil or not, and the exact printing, for a card a sort run has read (card_details.py,
collector_line.py, foil.py)."""

import cv2
import numpy as np
import pytest

from mtgscanner import card_details, collector_line, foil
from mtgscanner.database import Card
from mtgscanner.vision import CARD_H, CARD_W


def card(set_code, number, name="Kindred Judgment"):
    return Card(f"{set_code}-{number}", name, set_code, set_code.upper(), number, "rare", "W", 1.0, 2.0)


class Printings:
    def __init__(self, *cards):
        self.cards = cards

    def printings(self, name):
        return [c for c in self.cards if c.name == name]


def test_the_small_print_gives_the_number_and_the_set():
    assert collector_line.parse("R 0355\nFRA EN  SOMEONE") == ("355", "fra")
    assert collector_line.parse("016/361 U\nCLB * EN DAN SCOTT") == ("16", "clb")
    assert collector_line.parse(". .\nU 0034\nMSH +EN LEE WOO-CHUL") == ("34", "msh")
    assert collector_line.parse("nothing to see") == (None, None)


def test_a_star_is_told_from_a_dot():
    def line(star):
        img = np.full((230, 1150), 255, np.uint8)
        cv2.putText(img, "R 0129", (40, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 0, 5)
        cv2.putText(img, "MSH", (40, 180), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 0, 5)
        if star:
            pts = []
            for i in range(10):
                r = 15 if i % 2 == 0 else 7
                a = -np.pi / 2 + i * np.pi / 5
                pts.append((205 + r * np.cos(a), 164 + r * np.sin(a)))
            cv2.fillPoly(img, [np.array(pts, np.int32)], 0)
        else:
            cv2.circle(img, (205, 164), 6, 0, -1)
        cv2.putText(img, "EN  SOMEONE", (245, 180), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 0, 5)
        return img
    assert collector_line.mark(line(True)) is True
    assert collector_line.mark(line(False)) is False
    assert collector_line.mark(np.full((230, 1150), 255, np.uint8)) is None


def test_the_line_only_chooses_between_printings_of_the_card_that_was_read():
    regular, showcase, promo = card("fra", "13"), card("fra", "322"), card("pfra", "13p")
    m = Printings(regular, showcase, promo, card("fra", "355", "Solitary Cell"))
    read = collector_line.Line("322", "fra", False)
    assert card_details.printing_named(m, regular, read) is showcase
    assert card_details.printing_named(m, showcase, read) is None                 # it is that one already
    # one letter of the set code read wrong still names it; another card's number names nothing
    assert card_details.printing_named(m, regular, collector_line.Line("322", "fro", None)) is showcase
    assert card_details.printing_named(m, regular, collector_line.Line("355", "fra", None)) is None
    assert card_details.printing_named(m, regular, collector_line.Line(None, "fra", None)) is None


def test_a_card_read_as_its_promo_twin_is_the_regular_printing():
    regular, promo, stamped = card("fra", "13"), card("pfra", "13p"), card("pclb", "289s", "Nine-Fingers Keene")
    m = Printings(regular, promo, stamped, card("clb", "289", "Nine-Fingers Keene"))
    assert card_details.main_printing(m, promo) is regular
    assert card_details.main_printing(m, stamped).set_code == "clb"
    assert card_details.main_printing(m, regular) is None
    assert card_details.main_printing(Printings(promo), promo) is None            # no regular printing known


def stock_picture():
    img = np.full((CARD_H, CARD_W, 3), 235, np.uint8)            # a pale card...
    img[60:300, 40:-40] = (40, 90, 160)                          # ...with its art
    return img


def test_many_coloured_shine_on_the_plain_parts_is_a_foil():
    stock = stock_picture()
    regular = cv2.convertScaleAbs(stock, alpha=0.9, beta=-5)
    shiny = regular.copy()
    hsv = cv2.cvtColor(shiny, cv2.COLOR_BGR2HSV)
    for i, x in enumerate(range(40, CARD_W - 80, 60)):           # patches of every colour over the text box
        hsv[330:620, x:x + 45] = ((i * 25) % 180, 150, 220)
    shiny = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    assert foil.shine(regular, stock) <= foil.SHINE_REGULAR
    assert foil.shine(shiny, stock) >= foil.SHINE_FOIL
    assert foil.shine(cv2.rotate(shiny, cv2.ROTATE_180), stock) >= foil.SHINE_FOIL      # head down too
    tinted = regular.copy()
    tinted[330:620] = (150, 160, 235)                            # one warm tint (the light bars) is no foil
    assert foil.shine(tinted, stock) <= foil.SHINE_REGULAR
    dark = np.full_like(stock, 20)
    assert foil.shine(dark, dark) is None                        # nothing plain to judge by


def test_the_mark_and_the_shine_decide_together():
    assert foil.decide(True, None) is True and foil.decide(False, None) is False
    assert foil.decide(None, 0.10) is True and foil.decide(None, 0.01) is False
    assert foil.decide(None, 0.03) is None and foil.decide(None, None) is None
    assert foil.decide(False, 0.12) is True         # a star misread as a dot under strong shine
    assert foil.decide(True, 0.005) is False
    assert foil.decide(False, 0.04) is None         # they disagree and neither is clear


@pytest.mark.skipif(not collector_line.available(), reason="needs the tesseract program")
def test_the_small_print_is_read_off_a_card_in_the_picture():
    flat = np.full((collector_line.READ_H, collector_line.READ_W, 3), 15, np.uint8)
    flat[60:1260, 60:-60] = 200
    cv2.putText(flat, "R 0355", (70, 1300), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (235, 235, 235), 2, cv2.LINE_AA)
    cv2.putText(flat, "FRA", (70, 1335), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (235, 235, 235), 2, cv2.LINE_AA)
    cv2.circle(flat, (138, 1327), 3, (235, 235, 235), -1)
    cv2.putText(flat, "EN  ARTIST NAME", (152, 1335), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (235, 235, 235), 2, cv2.LINE_AA)
    frame = np.full((1700, 1300, 3), 30, np.uint8)
    frame[150:150 + collector_line.READ_H, 150:150 + collector_line.READ_W] = flat
    corners = np.array([[150, 150], [1149, 150], [1149, 1545], [150, 1545]], np.float32)
    line = collector_line.read(frame, corners, seconds=10)
    assert line is not None and (line.number, line.set_code) == ("355", "fra")
    upside = cv2.rotate(frame, cv2.ROTATE_180)
    flipped = np.array([[150, 155], [1149, 155], [1149, 1550], [150, 1550]], np.float32)
    line = collector_line.read(upside, flipped, seconds=10)
    assert line is not None and (line.number, line.set_code) == ("355", "fra")


def test_a_sort_run_saves_a_foil_as_foil_and_the_printing_its_small_print_names(monkeypatch):
    """Nic, 2026-12-15: foils were saved and priced as regular cards, and Kindred Judgment
    was saved as its prerelease promo."""
    import threading
    from types import SimpleNamespace
    from mtgscanner import sort_rules, sort_run
    from mtgscanner.sort_run import SortRun
    promo, regular = card("pfra", "13p"), card("fra", "13")
    saves = []

    class Scanner:
        lock = threading.Lock()
        foil = False
        session = []
        vault = live = None

        def card_details(self, track):
            return card_details.Details(foil=True, card=regular, line="fra 13 ★", shine=0.1)

        def _save(self, shown, foil, track, auto=False):
            saves.append((shown, foil))
            self.session.append({"track": track.id, "price": 2.0, "proxy": False})
            track.saved = True
    track = SimpleNamespace(id=7, card=promo, status="locked", saved=False)
    run = SortRun(None, Scanner(), None)
    run.taken, run.seen, run.owned = {}, {}, {}
    picked = []
    monkeypatch.setattr(sort_rules, "wanted_for", lambda *a, **k: None)
    monkeypatch.setattr(sort_rules, "pick", lambda shown, foil, *a, **k: picked.append((shown, foil)) or (1, "Bulk"))
    monkeypatch.setattr(run, "real_bin", lambda b, bins: b)
    monkeypatch.setattr(run, "_bins", lambda: [1, 2, 5])
    row = {"n": 1}
    run._details(row, track)
    assert row["foil"] is True and row["small_print"] == "fra 13 ★"
    run._finish(row, track, {"names": {"1": "Bulk"}}, 1)
    assert saves == [(regular, True)] and picked == [(regular, True)]
    assert (row["set"], row["number"], row["status"]) == ("fra", "13", "saved")
    # a card that isn't read is left alone, and so is everything when the look fails
    other = {"n": 2}
    run._details(other, SimpleNamespace(id=8, card=None, status="unknown", saved=False))
    assert "foil" not in other and run._extra == {}


def test_a_card_not_read_at_once_gets_looks_under_one_light_bar_at_a_time(monkeypatch):
    """Foils whose shine covered the art went unread at every brightness (2026-12-15): the
    run asks the scanner for two-light looks first, and dims the bars only later."""
    import threading
    from types import SimpleNamespace
    from mtgscanner import config
    from mtgscanner.sort_run import SortRun
    monkeypatch.setattr(config, "SORT_TWO_LIGHT_AFTER", 0.0)
    monkeypatch.setattr(config, "SORT_TWO_LIGHT_DIM_AFTER", 60.0)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 0.0)
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 0.2)
    monkeypatch.setattr(config, "SORT_RECOGNIZE_SECONDS", 0.2)
    monkeypatch.setattr(config, "SORT_LIGHTS_SETTLE", 0.0)
    calls = []

    class Lights:
        settings = {"brightness": 25}
        def update(self, raw): calls.append(("brightness", raw))
    scanner = SimpleNamespace(lock=threading.Lock(), lights=Lights(), tracks=[],
                              set_two_light=lambda on: calls.append(("two", on)) or True)
    run = SortRun(None, scanner, None)
    monkeypatch.setattr(run, "_read", lambda card, fed_at: None)
    row = {"fed_at": 0.0}
    assert run._look(row) is None
    assert calls == [("two", True), ("two", False)]        # both bars back on, and never dimmed
    assert row["two_light"] is True and not row.get("dimmed")
    # a scanner that can't (no bars): dimmed as before
    calls.clear()
    scanner.set_two_light = lambda on: calls.append(("two", on)) or False
    row = {"fed_at": 0.0}
    run._look(row)
    assert ("two", True) in calls and any(c[0] == "brightness" for c in calls) and row["dimmed"] is True


def test_small_print_strips_are_read_side_by_side(monkeypatch):
    """One after another, a card whose small print couldn't be read held the sorter for 4-5 s
    (2026-12-25). The likeliest strip is still tried alone first; the rest go together."""
    import threading
    import time
    import numpy as np
    from mtgscanner import collector_line
    monkeypatch.setattr(collector_line, "available", lambda: True)
    at_once, most = [0], [0]
    lock = threading.Lock()

    def slow(black, text=""):
        with lock:
            at_once[0] += 1
            most[0] = max(most[0], at_once[0])
        time.sleep(0.5)      # (long next to a busy test computer's hiccups: the limits below leave 0.3 s for those)
        with lock:
            at_once[0] -= 1
        return text
    monkeypatch.setattr(collector_line, "_ocr", slow)
    frame = np.full((400, 300, 3), 90, np.uint8)
    corners = np.array([[20, 20], [280, 20], [280, 380], [20, 380]], np.float32)
    start = time.monotonic()
    assert collector_line.read(frame, corners, False, seconds=5) is None       # nothing readable: every strip tried
    assert time.monotonic() - start < 1.3 and most[0] == 2                     # 1 alone, then 2 together (1.5 s in a row)
    start = time.monotonic()
    assert collector_line.read_numbers(frame, corners, False, seconds=5) == (set(), "")
    assert time.monotonic() - start < 0.8 and most[0] == 3                     # all 3 together (1.5 s in a row)
    # read on the first strip: the others are never begun
    monkeypatch.setattr(collector_line, "_ocr", lambda black: slow(black, "R 0355\nFRA EN Artist"))
    start = time.monotonic()
    line = collector_line.read(frame, corners, False, seconds=5)
    assert (line.number, line.set_code) == ("355", "fra") and time.monotonic() - start < 0.8


def test_a_printing_that_only_comes_one_way_says_so():
    assert foil.by_printing(["foil"]) is True and foil.by_printing(["etched"]) is True
    assert foil.by_printing(["nonfoil"]) is False
    assert foil.by_printing(["nonfoil", "foil"]) is None
    assert foil.by_printing(None) is None and foil.by_printing([]) is None


def test_a_hand_held_card_is_a_foil_once_its_shine_showed_twice_or_strongly():
    assert not foil.seen_shining([]) and not foil.seen_shining([None, 0.01, 0.02])
    assert not foil.seen_shining([0.04, 0.01])              # once, and weakly: not yet
    assert foil.seen_shining([0.04, 0.01, 0.05])
    assert foil.seen_shining([0.01, 0.09])
