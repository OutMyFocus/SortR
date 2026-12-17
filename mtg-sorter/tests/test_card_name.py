"""A card its art didn't read is read by its name (card_name.py) before it counts as unread."""

import sqlite3
import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from mtgscanner import card_name, collector_line, config
from mtgscanner.database import Card


def card(set_code, number, name):
    return Card(f"{set_code}-{number}", name, set_code, set_code.upper(), number, "rare", "W", 1.0, 2.0)


class Names:
    """A matcher with these cards and nothing else."""

    def __init__(self, *cards, far=90):
        self.cards, self.far = cards, far
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.execute("CREATE TABLE cards (name TEXT)")
        self.conn.executemany("INSERT INTO cards VALUES (?)", [(c.name,) for c in cards])

    def printings(self, name):
        return [c for c in self.cards if c.name == name]

    def distance_to(self, card_id, fp):
        return self.far if isinstance(self.far, int) else self.far.get(card_id)


def test_what_was_read_is_a_card_name_or_nothing():
    m = Names(card("fra", "221", "Tetsuko Umezawa, Fugitive"), card("clb", "160", "Amethyst Dragon // Explosive Crystal"),
              card("m21", "159", "Shock"), card("lea", "1", "Giant Growth"), card("lea", "2", "Giant Grawth"))
    assert card_name.lookup(m, '} Tetsuko Umezawa, fugitive"') == ("Tetsuko Umezawa, Fugitive", 1.0)
    assert card_name.lookup(m, "|(Amethyst Dragon")[0] == "Amethyst Dragon // Explosive Crystal"   # one face of two
    name, alike = card_name.lookup(m, "Tetsuko Umezava, Fugitlve")
    assert name == "Tetsuko Umezawa, Fugitive" and 0.88 <= alike < 1
    assert card_name.lookup(m, "Shock") == ("Shock", 1.0)
    assert card_name.lookup(m, "Shack") == (None, 0.0)          # a short name: every letter or nothing
    assert card_name.lookup(m, "Giant Grewth") == (None, 0.0)   # two cards as close: it doesn't say which
    assert card_name.lookup(m, "Wrath of the bed") == (None, 0.0)
    assert card_name.lookup(m, "~ a") == (None, 0.0)


def test_a_name_typed_by_hand_finds_its_card():
    """Nic, 2026-12-17: "if it can't identify the card can I have the option to manually
    put the name in to register it"."""
    plain, promo = card("fra", "221", "Tetsuko Umezawa, Fugitive"), card("pfra", "221p", "Tetsuko Umezawa, Fugitive")
    m = Names(plain, promo, card("m21", "159", "Shock"), card("lea", "1", "Giant Growth"), card("lea", "2", "Giant Grawth"))
    assert card_name.typed(m, "tetsuko umezawa fugitive") == "Tetsuko Umezawa, Fugitive"
    assert card_name.typed(m, "Tetsuko Umezwa Fugitive") == "Tetsuko Umezawa, Fugitive"     # a typo
    assert card_name.typed(m, "tetsuko") == "Tetsuko Umezawa, Fugitive"                     # only its start
    assert card_name.typed(m, "Shock") == "Shock"
    assert card_name.typed(m, "Giant Grewth") is None        # two cards as close
    assert card_name.typed(m, "giant") is None               # ...or starting the same
    assert card_name.typed(m, "Black Lotus") is None and card_name.typed(m, " ") is None
    # no picture to compare: a regular printing, not the promo
    assert card_name.typed_printing(m, None, [], "Tetsuko Umezawa, Fugitive") == (plain, None)
    assert card_name.typed_printing(m, None, [], "Nothing") == (None, None)


def picture(name, upside=False):
    flat = np.full((collector_line.READ_H, collector_line.READ_W, 3), 15, np.uint8)
    flat[50:-120, 50:-50] = (90, 120, 150)
    flat[70:150, 70:-70] = 225                                   # the name bar
    cv2.putText(flat, name, (95, 128), cv2.FONT_HERSHEY_DUPLEX, 1.5, (20, 20, 20), 2, cv2.LINE_AA)
    frame = np.full((1700, 1300, 3), 30, np.uint8)
    frame[150:150 + collector_line.READ_H, 150:150 + collector_line.READ_W] = flat
    corners = np.array([[150, 150], [1149, 150], [1149, 1545], [150, 1545]], np.float32)
    return (cv2.rotate(frame, cv2.ROTATE_180) if upside else frame), corners


@pytest.mark.skipif(not collector_line.available(), reason="needs the tesseract program")
def test_a_card_is_read_by_its_name_off_the_picture_either_way_up():
    regular, extended = card("dom", "141", "Rite of Flame"), card("dom", "312", "Rite of Flame")
    m = Names(regular, extended, card("fra", "221", "Tetsuko Umezawa, Fugitive"), far={"dom-141": 104, "dom-312": 88})
    for upside in (False, True):
        frame, corners = picture("Rite of Flame", upside)
        nothing = np.array([[10, 10], [110, 10], [110, 150], [10, 150]], np.float32)
        found = card_name.read(m, frame, [nothing, corners], seconds=90)
        assert found is not None and found.card is extended and found.distance == 88     # the closest printing
        assert found.corners is not None and np.array_equal(found.corners, corners)
    # the picture is nothing like any printing of that name: the name alone isn't taken
    frame, corners = picture("Rite of Flame")
    assert card_name.read(Names(regular, far=config.NAME_MAX_DISTANCE + 1), frame, [corners], seconds=90) is None
    assert card_name.read(m, None, [corners]) is None
    # a promo barely closer than a regular printing: the regular one (an Island was saved as a promo)
    promo, plain, far_plain = card("psal", "E20", "Rite of Flame"), card("m21", "150", "Rite of Flame"), card("m20", "9", "Rite of Flame")
    lands = Names(promo, plain, far_plain, far={"psal-E20": 90, "m21-150": 95, "m20-9": 97})
    assert card_name.read(lands, frame, [corners], seconds=90).card is plain
    lands.far["psal-E20"] = 70
    assert card_name.read(lands, frame, [corners], seconds=90).card is promo


def test_a_sort_run_reads_the_name_of_a_card_its_art_did_not_read(monkeypatch):
    """Nic, 2026-12-15 ("speed is not an issue as long as it's reliable"): clear foils and
    extended-art cards went to the unread bin."""
    from mtgscanner.sort_run import SortRun
    found = SimpleNamespace(id=3, card=card("dom", "312", "Rite of Flame"), status="locked", saved=False)
    asked, paused = [], []

    class Scanner:
        lock = threading.Lock()

        def read_by_name(self, since, tried=None):
            asked.append(since)
            tried.append("Rite of Flarne")
            return found if len(asked) == 1 else None

        def pause_looks(self, on):
            paused.append(on)
    run = SortRun(None, Scanner(), None)
    row = {"n": 1, "fed_at": 12.5}
    assert run._by_name(row) is found and asked == [12.5]
    assert row["by_name"] is True and paused == [True]            # no look un-reads it before it is saved
    assert row["name_tried"] == ["Rite of Flarne"]                # what was read on the way, for the record
    other = {"n": 2}
    assert run._by_name(other) is None and "by_name" not in other and paused[-1] is False
    monkeypatch.setattr(config, "SORT_READ_NAMES", False)
    assert run._by_name({"n": 3}) is None and len(asked) == 2


def test_the_scanner_makes_a_card_read_by_its_name_a_read_card(monkeypatch):
    import app
    from mtgscanner.tracking import Track
    rite = card("dom", "312", "Rite of Flame")
    corners = np.array([[10, 10], [110, 10], [110, 150], [10, 150]], np.float32)
    unread = Track(1, 1, corners.copy(), status="unknown", checked_time=5.0)
    halves = []
    lights = SimpleNamespace(only=halves.append)
    merged = np.full((200, 200, 3), 9, np.uint8)
    scanner = SimpleNamespace(lock=threading.RLock(), tracks=[unread], card_spot=None, matcher=object(), lights=lights,
                              _ids=iter(range(2, 9)), _fresh_seen=lambda: np.zeros((200, 200, 3), np.uint8),
                              _two_light_picture=lambda: merged)
    seen = []

    def read(matcher, frame, quads, seconds, tried=None):
        seen.append(int(frame[0, 0, 0]))
        if frame is not merged:
            return None                 # the lamps' glow lies on the name in the plain picture
        return card_name.NameRead(rite, quads[0], "Rite of Flame", 1.0, 88)
    monkeypatch.setattr(card_name, "read", read)
    track = app.Scanner.read_by_name(scanner, 1.0)
    assert track is unread and seen == [0, 9]       # the plain picture, then the one without the shine
    assert halves == [None]                         # both bars back on afterwards
    assert (track.card, track.status, track.confidence, track.saved) == (rite, "locked", "likely", False)
    assert track.streak_key == rite.id and not track.printing_pending
    monkeypatch.setattr(card_name, "read", lambda *a: None)
    assert app.Scanner.read_by_name(scanner, 1.0) is None
