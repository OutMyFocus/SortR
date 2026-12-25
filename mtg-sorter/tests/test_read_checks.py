"""Sort-run reads made surer (2026-12-20): a card-sized outline slid over where cards lie
when the card's own edge isn't found, and a couple more looks that must agree with a read
before the card is saved."""

import threading
import time

import cv2
import numpy as np

from mtgscanner import config
from mtgscanner.recognize import slide_network, slide_search
from test_machine import _reading_run, _track, client, data, machine, mault, mault_one  # noqa: F401  (fixtures)
from test_scanner import db, fake_card  # noqa: F401  (a fixture)


def _module(card=None, at=(260, 140), size=(300, 419)):
    """A black-bordered card lying on a black, speckled module, as the sorter's camera sees it."""
    rng = np.random.default_rng(5)
    bed = np.clip(rng.normal(38, 10, (800, 820, 3)), 0, 255).astype(np.uint8)
    if card is not None:
        x, y = at
        bed[y:y + size[1], x:x + size[0]] = cv2.resize(card, size, interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(bed, (3, 3), 0)


def _quad(x, y, w, h):
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.float32)


def test_slide_search_reads_a_black_card_on_the_black_module_from_where_cards_lay(db):  # noqa: F811
    """Its edge doesn't show on the module, so only its art was outlined and it went unread
    (Nic's run, 2026-12-20). Slid from where cards lay before, it reads, both ways up."""
    for turned in (False, True):
        card = fake_card(1)
        frame = _module(cv2.rotate(card, cv2.ROTATE_180) if turned else card)
        spot = _quad(260 + 70, 140 - 45, 300, 419)       # cards lay a little off from here before
        found = slide_search(db, frame, spot)
        assert found is not None, turned
        corners, hit = found
        assert hit.id == "id1"
        assert np.abs(corners.mean(axis=0) - (260 + 150, 140 + 209.5)).max() < 20


def test_slide_search_reads_nothing_on_a_bare_module(db):  # noqa: F811
    assert slide_search(db, _module(), _quad(260, 140, 300, 419)) is None


def test_slide_search_stops_at_its_deadline(db):  # noqa: F811
    start = time.monotonic()
    slide_search(db, _module(), _quad(260, 140, 300, 419), deadline=time.monotonic() - 1)
    assert time.monotonic() - start < 0.5


def _look(t, looks, run, monkeypatch, card=None):
    monkeypatch.setattr(config, "SORT_CONFIRM_LOOKS", 2)
    monkeypatch.setattr(config, "SORT_CONFIRM_SECONDS", 0.8)
    card = {"fed_at": 0.0} if card is None else card

    def add():
        for name in looks:
            time.sleep(0.1)
            t.looks.append((time.monotonic(), name))
    threading.Timer(0.05, add).start()
    start = time.monotonic()
    got = run._look(card)
    return got, card, time.monotonic() - start


def test_a_read_waits_for_two_more_looks_that_say_the_same(db, machine, mault_one, monkeypatch):  # noqa: F811
    """Nic, 2026-12-20: "when it does recognize a card i want to try and look again a couple
    of times as well"."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 3.0)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    scanner.tracks = [t]
    got, card, took = _look(t, ["card 1", "card 1"], run, monkeypatch)
    assert got is t and card["confirm"] == "2/2"
    assert 0.2 <= took < 0.6                      # after the two looks, not before, not much later
    assert scanner.confirming is False            # the scanner stops looking at read cards again


def test_a_read_the_next_looks_dont_repeat_is_no_read_yet(db, machine, mault_one, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 0.3)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    monkeypatch.setattr(config, "SORT_SLIDE", False)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    scanner.tracks = [t]
    got, card, took = _look(t, ["card 2", None], run, monkeypatch)
    assert card["doubted"] >= 1 and card["confirm"].startswith("0/")


def test_a_read_still_counts_when_no_more_looks_come_in_time(db, machine, mault_one, monkeypatch):  # noqa: F811
    """A card read just before its time is up (or a camera that stopped) isn't lost over it."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 0.2)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 99)
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    scanner.tracks = [t]
    got, card, took = _look(t, [], run, monkeypatch)
    assert got is t and card["confirm"] == "0/0" and took < 1.5


def test_the_scanner_looks_again_at_read_cards_while_a_run_checks_them(db, machine):  # noqa: F811
    scanner, run = _reading_run(db, machine)
    t = _track(1, 40, "locked", db.get_card("id1"))
    t.checked_at = t.center
    scanner.sorting, scanner._table_at = True, time.monotonic()
    assert not scanner._due(t, time.monotonic())
    scanner.confirming = True
    assert scanner._due(t, time.monotonic())


def test_a_pressed_bare_bed_that_no_longer_looks_like_the_module_asks_for_a_new_press(db, tmp_path, monkeypatch):  # noqa: F811
    """2026-12-20: the module looked different from the pressed picture everywhere (light or
    parts changed), so every card's "what changed" was the whole module. The pressed picture
    stays the bed (a card is never taken for it), but the page now says to press again."""
    from test_app import EMPTY, table_app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    assert scanner.pin_bare_bed(EMPTY)
    pinned = scanner.pinned_bare.copy()
    scanner._seen = np.full_like(EMPTY, 230)                # the module looks nothing like it now
    for x in range(0, EMPTY.shape[1], 40):
        scanner._seen[:, x:x + 15] = 20
    for n in range(config.BARE_KEEP_MAX):
        assert scanner.note_bare_bed()
        assert np.array_equal(scanner.bare_bed, pinned)
        assert scanner.bare_pin_stale is (n + 1 >= config.BARE_KEEP_MAX)
    assert scanner.pin_bare_bed(scanner._seen) and scanner.bare_pin_stale is False     # pressed again


def test_numbers_of_old_small_print_are_read_with_or_without_the_slash():
    from mtgscanner.collector_line import numbers
    assert "85" in numbers("TM & 1993-2010 WIZARDS OF THE COAST LLC 85/249")
    assert "85" in numbers("LLE 85249 Y")                 # the slash lost
    assert "115" in numbers("LLC 11549")                  # "115/249" with a digit lost too
    assert numbers("1993-2010 WIZARDS 2020") == set()     # years are no numbers


def test_an_old_card_gets_the_printing_its_number_names(monkeypatch):
    """2026-12-20: Bloodthrone Vampire (M11 85/249) was read as its DDP reprint: same art,
    and before 2014 the small print has no set code."""
    from mtgscanner import card_details, collector_line
    from mtgscanner.database import Card

    def card(set_code, number):
        return Card(f"{set_code}{number}", "Bloodthrone Vampire", set_code, set_code, number, "", "", None, None)
    printings = [card("ddp", "46"), card("m11", "85"), card("m13", "83"), card("roe", "98")]

    class Matcher:
        def printings(self, name):
            return printings
    monkeypatch.setattr(collector_line, "read_numbers", lambda *a: ({"8", "85", "852"}, "LLE 85249"))
    got = card_details.printing_by_number(Matcher(), printings[0], None, None, None)
    assert got is printings[1]
    monkeypatch.setattr(collector_line, "read_numbers", lambda *a: ({"8", "83", "85"}, ""))
    assert card_details.printing_by_number(Matcher(), printings[0], None, None, None) is None   # two fit: keep it


def _network(monkeypatch, reads):
    """A stand-in recognizer network: `reads(outline middle)` -> (printing id, likeness) or None."""
    from types import SimpleNamespace
    from mtgscanner import embedder, recognize
    from mtgscanner.embedder import Look
    asked = []

    def look(matcher, middle):
        asked.append(middle)
        got = reads(middle)
        return None if got is None else Look(got[0], got[1], 0.2, False)
    monkeypatch.setattr(embedder, "get", lambda: SimpleNamespace(look=look))
    monkeypatch.setattr(recognize, "warp_card", lambda frame, quad: np.asarray(quad).mean(axis=0))
    return asked


def test_the_network_finds_a_card_near_where_cards_lie_once_two_places_agree(db, monkeypatch):  # noqa: F811
    """2026-12-25: half the cards of a run waited 4-8 s for the fingerprint's slide."""
    spot = _quad(100, 100, 300, 419)
    middle = spot.mean(axis=0)
    # it reads only a little to the right of where cards lay
    asked = _network(monkeypatch, lambda m: ("id1", 0.7 + (m[0] - middle[0]) / 1000) if m[0] > middle[0] + 5 else None)
    found = slide_network(db, None, spot)
    assert found is not None and found.mean(axis=0)[0] > middle[0] + 5
    assert len(asked) <= 9
    # one place alone is no read, and two that disagree aren't either
    hits = iter([("id1", 0.8)])
    _network(monkeypatch, lambda m: next(hits, None))
    assert slide_network(db, None, spot) is None
    hits = iter([("id1", 0.8), ("id2", 0.8), ("id1", 0.8)])
    _network(monkeypatch, lambda m: next(hits, None))
    assert slide_network(db, None, spot) is None
    asked = _network(monkeypatch, lambda m: ("id1", 0.8))
    assert slide_network(db, None, spot, deadline=time.monotonic() - 1) is None and asked == []


def test_the_lights_stay_as_they_are_once_a_card_is_read(db, machine, mault_one, monkeypatch):  # noqa: F811
    """A read card being checked by a few more looks got the bars switched and dimmed under
    it, which made those looks slow: 14 of 44 cards in one run (2026-12-24)."""
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 2.0)
    monkeypatch.setattr(config, "SORT_TWO_LIGHT_AFTER", 0.1)
    monkeypatch.setattr(config, "SORT_FOIL_AFTER", 0.2)
    monkeypatch.setattr(config, "SORT_CONFIRM_LOOKS", 2)
    scanner, run = _reading_run(db, machine)
    switched = []
    scanner.set_two_light = lambda on: switched.append(on) or True
    monkeypatch.setattr(run, "_dim_lights", lambda: switched.append("dim"))
    t = _track(1, 40, "locked", db.get_card("id1"))
    t.looks = []
    scanner.tracks = [t]
    from mtgscanner.decks import name_key
    name = name_key(t.card.name)
    threading.Timer(0.5, lambda: t.looks.extend([(time.monotonic(), name)] * 2)).start()
    row = {"fed_at": 0.0}
    assert run._look(row) is t and row["confirm"] == "2/2"
    assert switched == [] and "two_light" not in row


def test_a_skewed_card_spot_is_used_as_the_rectangle_it_stands_for():
    """2026-12-25: the sorter's saved spot had crept to a shape with its bottom side 6 degrees
    off its top one. Black-bordered cards, which are found by it, took 30 s each or went unread."""
    import app
    from types import SimpleNamespace
    from mtgscanner.vision import skew, squared
    w, h = 1080, 1920
    seen = np.array([[0.1714, 0.242], [0.788, 0.2599], [0.7494, 0.7695], [0.1484, 0.7167]], np.float32)   # the Pi's, that night
    assert skew(seen * [w, h]) > 5
    scanner = SimpleNamespace(card_spot=seen)
    frame = np.zeros((h, w, 3), np.uint8)
    spot = app.Scanner._spot_rect(scanner, frame)
    assert skew(spot) < 0.1
    sides = [float(np.linalg.norm(spot[(i + 1) % 4] - spot[i])) for i in range(4)]
    assert abs(sides[0] - sides[2]) < 1 and abs(sides[1] - sides[3]) < 1 and 1.3 < sides[1] / sides[0] < 1.55
    assert np.abs(spot.mean(axis=0) - (seen * [w, h]).mean(axis=0)).max() < 1
    # a true rectangle, also a turned one, stays as it is
    straight = _quad(200, 300, 630, 880)
    assert skew(straight) < 0.01 and np.allclose(squared(straight), straight, atol=0.5)
    scanner.card_spot = straight / np.float32([w, h])
    assert np.allclose(app.Scanner._spot_rect(scanner, frame), straight, atol=0.5)
    a = np.radians(4.0)
    turn = np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]], np.float32)
    turned = (straight - straight.mean(axis=0)) @ turn + straight.mean(axis=0)
    assert skew(turned) < 0.01 and np.allclose(squared(turned), turned, atol=0.5)


def test_a_skewed_outline_does_not_move_where_cards_lie(monkeypatch, tmp_path):
    import app
    from types import SimpleNamespace
    saved = []
    monkeypatch.setattr(app, "save_settings", lambda **k: saved.append(k))
    straight = _quad(200, 300, 630, 880)
    scanner = SimpleNamespace(frame_size=(1080, 1920), card_spot=None, min_card=None, _spot_saved_at=0.0)
    app.Scanner._learn_spot(scanner, straight)
    assert np.allclose(scanner.card_spot * [1080, 1920], straight, atol=0.5)
    bad = straight.copy()
    bad[3] += (0, -90)                      # its bottom left corner pulled up: a shadow, a lost edge
    app.Scanner._learn_spot(scanner, bad)
    assert np.allclose(scanner.card_spot * [1080, 1920], straight, atol=0.5)
    # a spot that skewed before this was checked is squared the first time a good card comes
    scanner.card_spot = (bad / np.float32([1080, 1920])).astype(np.float32)
    app.Scanner._learn_spot(scanner, straight)
    from mtgscanner.vision import skew
    assert skew(scanner.card_spot * np.float32([1080, 1920])) < 0.5


def test_an_outline_of_another_size_does_not_move_where_cards_lie(monkeypatch):
    """2026-12-25: the recognizer network read cards through an outline that took in the
    module's wall as well, and the spot grew to that: a fifth too wide."""
    import app
    from types import SimpleNamespace
    monkeypatch.setattr(app, "save_settings", lambda **k: None)
    card = _quad(200, 300, 630, 880)
    scanner = SimpleNamespace(frame_size=(1080, 1920), card_spot=None, min_card=None, _spot_saved_at=0.0)
    app.Scanner._learn_spot(scanner, card)
    big = _quad(60, 280, 800, 1118)
    app.Scanner._learn_spot(scanner, big)
    assert np.allclose(scanner.card_spot * [1080, 1920], card, atol=0.5)
    app.Scanner._learn_spot(scanner, card + 20)                 # the same size, a little off: it follows
    assert np.allclose(scanner.card_spot * [1080, 1920], card + 6, atol=0.5)
    app.Scanner._learn_spot(scanner, big, sized=True)           # the slide reader checked the size: taken
    assert np.allclose(scanner.card_spot * [1080, 1920], big, atol=0.5)


def test_the_network_slide_takes_the_size_the_card_is_most_alike_at(db, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    from mtgscanner import embedder, recognize
    from mtgscanner.embedder import Look
    spot = _quad(100, 100, 300, 419)

    def look(matcher, quad):        # the card is 8 % smaller than the spot: the nearer in size, the more alike
        size = float(np.linalg.norm(quad[1] - quad[0])) / 300
        return Look("id1", 0.8 - abs(size - 0.92), 0.2, False)
    monkeypatch.setattr(embedder, "get", lambda: SimpleNamespace(look=look))
    monkeypatch.setattr(recognize, "warp_card", lambda frame, quad: np.asarray(quad))
    plain = slide_network(db, None, spot)
    assert abs(np.linalg.norm(plain[1] - plain[0]) - 300) < 1
    sized = slide_network(db, None, spot, None, (0.92, 1.08))
    assert abs(np.linalg.norm(sized[1] - sized[0]) - 276) < 1


def test_the_network_slide_finds_a_card_when_the_spot_is_the_wrong_size(db, monkeypatch):  # noqa: F811
    """2026-12-25: the spot was a fifth too large and the slide found nothing in it."""
    from types import SimpleNamespace
    from mtgscanner import embedder, recognize
    from mtgscanner.embedder import Look
    spot = _quad(100, 100, 360, 463)                # a card here is 300 wide

    def look(matcher, quad):
        off = abs(float(np.linalg.norm(quad[1] - quad[0])) / 300 - 1)
        return Look("id1", 0.8 - 2 * off, 0.2, False) if off < 0.08 else Look("id1", 0.4, 0.01, False)
    monkeypatch.setattr(embedder, "get", lambda: SimpleNamespace(look=look))
    monkeypatch.setattr(recognize, "warp_card", lambda frame, quad: np.asarray(quad))
    assert slide_network(db, None, spot) is None
    found = slide_network(db, None, spot, None, (0.92, 1.08))
    assert abs(np.linalg.norm(found[1] - found[0]) - 300) < 15
