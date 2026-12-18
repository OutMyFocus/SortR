"""The sets of a pile: a pile said to hold only some sets is read as those sets' cards.
A card of another set is still read, marked, and sorted into a bin of its own."""

import json

import pytest

import app as app_module
from app import Scanner, create_app
from mtgscanner import card_name, config, pile, printings, sort_rules
from mtgscanner.database import Matcher, SetView, connect
from mtgscanner.recognize import confidence_of, identify_outlines
from mtgscanner.sort_run import SortRun
from mtgscanner.vision import fingerprint
from test_machine import FakeCamera, FakeRecognizer, machine, quick_sort, wait_sort, watched  # noqa: F401  (fixtures)
from test_printings import PHOTO_CORNERS, STOCK, printing, stock_pictures
from test_scanner import fake_card, photograph

# One card printed in two sets with the same picture (Twin: TST and REP), and one card
# each that only its own set has.
CARDS = (("first", "Twin", "tst", "Test Set", STOCK["first"]),
         ("reprint", "Twin", "rep", "Reprints", STOCK["reprint"]),
         ("other", "Loner", "tst", "Test Set", STOCK["other"]),
         ("pal", "Pal of Mine", "rep", "Reprints", fake_card(4)),
         ("stray", "Stray Cat", "oth", "Others", fake_card(3)))


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "cards.db")
    for number, (card_id, name, code, set_name, picture) in enumerate(CARDS, 1):
        conn.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, 'rare', '', 1.0, NULL, ?)",
                     (card_id, name, code, set_name, str(number), fingerprint(picture)))
    conn.commit()
    return Matcher(conn)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """Nothing here writes into the app's own data folder: runs are recorded and cards saved."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(app_module, "SETTINGS_FILE", tmp_path / "settings.json")


@pytest.fixture
def client(db):
    scanner = Scanner(db, None, source=None)
    return create_app(scanner).test_client(), scanner


# --- the card database as a pile sees it ---------------------------------------------

def test_a_pile_knows_only_the_cards_of_its_sets(db):
    view = db.only(["REP"])
    assert isinstance(view, SetView) and view.set_codes == {"rep"}
    assert (view.card_count, view.back_count, view.learned_count) == (2, 0, 0)
    # the same picture is the pile's printing to the pile, whichever printing it is of
    for which in (0, 1):
        assert view.rank(fingerprint(printing(which))).id == "reprint"
    assert db.rank(fingerprint(printing(0))).id == "first"
    # a card of another set is nothing the pile knows
    hit = view.rank(fingerprint(STOCK["other"]))
    assert hit.id in ("reprint", "pal") and confidence_of(hit.distance, hit.margin) is None
    assert view.distance_to("reprint", fingerprint(printing(1))) <= 5
    assert view.lookalikes("reprint", fingerprint(printing(1)), printings.WINDOW, printings.MOST) == []   # one printing left
    assert sorted(view.names()) == ["Pal of Mine", "Twin"] and len(db.names()) == 4
    # looking a card up by its id or name still finds any card, and so does measuring it
    assert view.get_card("stray").name == "Stray Cat"
    assert [c.id for c in view.printings("Twin")] == ["reprint"]
    assert [c.id for c in view.printings("Loner")] == ["other"]     # none in the pile: every printing
    assert view.distance_to("other", fingerprint(STOCK["other"])) <= 5
    assert view.pictures is db.pictures


def test_a_pile_view_is_kept_and_made_again_when_the_database_changes(db):
    view = db.only(["rep"])
    assert db.only(("REP ", "rep")) is view and view.only(["rep"]) is view
    assert db.only([]) is db and db.only(None) is db and db.only([" "]) is db
    assert db.only(["rep", "tst"]) is not view and db.only(["tst", "rep"]).card_count == 4
    assert db.only(["nope"]).card_count == 0                          # no such set: a pile of nothing
    # a scan taught for one of the pile's cards counts in the pile from the next look on
    taught = fingerprint(fake_card(41))
    view.add_learned("scan-1", "pal", taught)
    again = db.only(["rep"])
    assert again is not view and again.learned_count == 1
    assert again.rank(taught).id == "pal" and again.rank(taught).distance == 0
    # ...and one taught for another set's card doesn't
    db.add_learned("scan-2", "stray", fingerprint(fake_card(42)))
    assert db.only(["rep"]).learned_count == 1
    # at most a few are kept
    for code in "abcdefgh":
        db.only([code * 3])
    assert len(db._views) <= 4


def test_a_database_rebuilt_under_a_pile_gives_it_the_new_cards(db):
    view = db.only(["rep"])
    db.conn.execute("INSERT INTO cards VALUES ('new', 'Newcomer', 'rep', 'Reprints', '9', 'rare', '', 1.0, NULL, ?)",
                    (fingerprint(fake_card(50)),))
    db.conn.commit()
    db.reload()
    again = db.only(["rep"])
    assert again is not view and again.card_count == 3
    assert again.rank(fingerprint(fake_card(50))).id == "new"


# --- reading a card of a pile ---------------------------------------------------------

@pytest.mark.parametrize("which", [0, 1])
def test_a_card_printed_in_other_sets_too_is_the_piles_printing(db, tmp_path, which):
    """The fingerprint can't tell the two printings of Twin apart (test_printings.py); the
    pile can: a pile of REP holds the REP one, and no stock picture is needed to say so."""
    fetched = []
    db.pictures = stock_pictures(tmp_path, fetched)
    m = identify_outlines(db, photograph(printing(which)), [PHOTO_CORNERS], pile=db.only(["rep"]))
    assert m.card.id == "reprint" and m.confidence == "sure" and not m.other_set
    assert m.lookalikes == () and fetched == []
    m = identify_outlines(db, photograph(printing(which)), [PHOTO_CORNERS], pile=db.only(["tst"]))
    assert m.card.id == "first" and m.confidence == "sure" and not m.other_set


def test_a_card_of_another_set_is_still_read_and_marked(db):
    m = identify_outlines(db, photograph(STOCK["other"]), [PHOTO_CORNERS], pile=db.only(["rep"]))
    assert m.card.id == "other" and m.confidence == "sure" and m.other_set is True
    # with no pile, or a pile of every card, nothing is marked
    assert identify_outlines(db, photograph(STOCK["other"]), [PHOTO_CORNERS]).other_set is False
    assert identify_outlines(db, photograph(STOCK["other"]), [PHOTO_CORNERS], pile=db).other_set is False
    # the pile's own card is read at the first look, among its own cards only
    m = identify_outlines(db, photograph(fake_card(4)), [PHOTO_CORNERS], pile=db.only(["rep"]))
    assert m.card.id == "pal" and not m.other_set


def test_a_picture_that_is_no_card_reads_as_nothing_with_a_pile(db):
    m = identify_outlines(db, photograph(fake_card(99)), [PHOTO_CORNERS], pile=db.only(["rep"]))
    assert m.card is None and m.other_set is False


def test_a_dim_read_of_the_piles_card_stays_the_piles(db, monkeypatch):
    """Not sure among the pile's cards, and not sure among every card either: nothing says
    it is another set's card, so the pile's read stands as it is."""
    from mtgscanner import recognize
    from mtgscanner.database import Hit
    seen = []

    def rank(matcher, img):
        seen.append(type(matcher).__name__)
        return Hit("pal", 70, 6) if isinstance(matcher, SetView) else Hit("stray", 72, 6)
    monkeypatch.setattr(recognize, "_rank_both_ways", rank)
    monkeypatch.setattr(recognize, "_rank", lambda matcher, img, plain=None: rank(matcher, img))
    monkeypatch.setattr(recognize, "refine_outline", lambda *a: None)
    monkeypatch.setattr(recognize, "search_edges", lambda *a: None)
    m = identify_outlines(db, photograph(fake_card(4)), [PHOTO_CORNERS], pile=db.only(["rep"]))
    assert m.card.id == "pal" and m.confidence == "likely" and not m.other_set
    assert "SetView" in seen and "Matcher" in seen          # both looks were taken


def test_the_same_card_seen_by_both_looks_is_the_piles_printing_for_sure(db, monkeypatch):
    """The pile's look isn't sure, the look among every card is, and names the same card in
    another set about as close: that is the pile's printing."""
    from mtgscanner import recognize
    from mtgscanner.database import Hit

    def rank(matcher, img):
        return Hit("reprint", 64, 4) if isinstance(matcher, SetView) else Hit("first", 58, 30)
    monkeypatch.setattr(recognize, "_rank_both_ways", rank)
    monkeypatch.setattr(recognize, "_rank", lambda matcher, img, plain=None: rank(matcher, img))
    monkeypatch.setattr(recognize, "refine_outline", lambda *a: None)
    monkeypatch.setattr(recognize, "search_edges", lambda *a: None)
    m = identify_outlines(db, photograph(printing(0)), [PHOTO_CORNERS], pile=db.only(["rep"]), printing=False)
    assert m.card.id == "reprint" and m.confidence == "sure" and not m.other_set


# --- choosing the sets ----------------------------------------------------------------

def test_clean_sets_and_the_bin_for_other_sets():
    assert pile.clean_sets(None) == () and pile.clean_sets("") == () and pile.clean_sets([]) == ()
    assert pile.clean_sets(["BLB", " dsk ", "blb"]) == ("blb", "dsk")
    for bad in ("blb", ["b"], [12], ["bl b"], ["blb; drop"], {"blb": 1}, ["x" * 9], ["blb"] * 61):
        assert pile.clean_sets(bad) is None, bad
    assert pile.clean_bin(2) == 2 and pile.clean_bin(None) is None
    for bad in (0, -1, 99, True, "2", 2.0):
        assert pile.clean_bin(bad) is None, bad


def test_the_scan_page_chooses_the_sets_and_they_are_kept(client, db, tmp_path):
    client, scanner = client
    found = client.get("/api/pile/sets").get_json()["sets"]
    assert found == [{"set": "OTH", "name": "Others", "cards": 1}, {"set": "REP", "name": "Reprints", "cards": 2},
                     {"set": "TST", "name": "Test Set", "cards": 2}]
    state = client.get("/api/state").get_json()
    assert state["sets"] == [] and state["sets_bin"] is None
    state = client.post("/api/settings", json={"sets": ["REP"], "sets_bin": 3}).get_json()
    assert state["sets"] == ["REP"] and state["sets_bin"] == 3
    assert scanner.sets == ("rep",) and isinstance(scanner.pile(), SetView)
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["sets"] == ["rep"] and saved["sets_bin"] == 3
    # the bin alone can change, and the sets alone
    assert client.post("/api/settings", json={"sets_bin": None}).get_json()["sets_bin"] is None
    assert scanner.sets == ("rep",)
    assert client.post("/api/settings", json={"sets": ["rep", "tst"]}).get_json()["sets"] == ["REP", "TST"]
    # a restart starts with them
    again = Scanner(db, None, source=None)
    again.restore(json.loads((tmp_path / "settings.json").read_text()))
    assert again.sets == ("rep", "tst") and again.sets_bin is None
    # any set again
    assert client.post("/api/settings", json={"sets": []}).get_json()["sets"] == []
    assert scanner.pile() is None and scanner.reading() is db


def test_sets_the_database_does_not_have_and_junk_are_refused(client):
    client, scanner = client
    r = client.post("/api/settings", json={"sets": ["rep", "xyz"]})
    assert r.status_code == 400 and "XYZ" in r.get_json()["error"]
    for bad in ("rep", [5], [["rep"]]):
        r = client.post("/api/settings", json={"sets": bad})
        assert r.status_code == 400 and "set codes" in r.get_json()["error"], bad
    for bad in (0, 99, "2"):
        r = client.post("/api/settings", json={"sets": ["rep"], "sets_bin": bad})
        assert r.status_code == 400 and "sets_bin" in r.get_json()["error"], bad
    assert scanner.sets == () and scanner.sets_bin is None           # nothing was half taken


def test_saved_sets_that_are_damaged_start_as_any_set(db):
    scanner = Scanner(db, None, source=None)
    scanner.restore({"sets": "rep", "sets_bin": "three"})
    assert scanner.sets == () and scanner.sets_bin is None
    scanner.restore({"sets": ["rep"], "sets_bin": 2})
    assert scanner.sets == ("rep",) and scanner.sets_bin == 2


def test_sets_this_database_lacks_leave_every_card_readable(db):
    """The sorter's card database can be older than the site's: a pile of sets it doesn't
    have yet is read as any card, not as a pile no card can be part of."""
    scanner = Scanner(db, None, source=None)
    scanner.sets = ("zzz",)
    assert scanner.pile() is None and scanner.reading() is db
    assert scanner.other_set(db.get_card("other")) is False


def test_the_scanner_reads_a_pile_and_marks_the_cards_of_other_sets(client, db):
    client, scanner = client
    client.post("/api/settings", json={"sets": ["rep"]})
    scanner.process(photograph(printing(0)))            # Twin's first printing, in a pile of REP
    assert [t.card.id for t in scanner.tracks] == ["reprint"]
    shown = client.get("/api/state").get_json()["cards"]
    assert shown[0]["card"]["set"] == "REP" and shown[0]["other_set"] is False
    with scanner.lock:
        scanner.forget_tracks()
    scanner.process(photograph(STOCK["other"]))         # a Test Set card got into the pile
    assert [t.card.id for t in scanner.tracks] == ["other"]
    assert client.get("/api/state").get_json()["cards"][0]["other_set"] is True
    # with any set, the same pictures are the fingerprint's choice and nothing is marked
    client.post("/api/settings", json={"sets": []})
    assert scanner.tracks == []                         # the table is read afresh
    scanner.process(photograph(STOCK["other"]))
    assert client.get("/api/state").get_json()["cards"][0]["other_set"] is False


def test_a_phone_scanner_has_sets_of_its_own(client, db, tmp_path):
    """Each scanner has its pile: the sets picked on a phone are the phone's, and aren't
    saved as the sorter's."""
    client, scanner = client
    head = {"X-Scanner": "my-phone"}
    assert client.post("/api/camera", json={"index": "browser", "token": "my-phone", "name": "Phone camera"}, headers=head).status_code == 200
    state = client.post("/api/settings", json={"sets": ["tst"]}, headers=head).get_json()
    assert state["sets"] == ["TST"]
    assert scanner.sets == () and client.get("/api/state").get_json()["sets"] == []
    assert not (tmp_path / "settings.json").exists() or "sets" not in json.loads((tmp_path / "settings.json").read_text())


# --- names read off the card ----------------------------------------------------------

def test_a_name_is_looked_up_among_the_piles_names_first(db):
    view = db.only(["rep"])
    assert card_name.lookup(view, "Pal of Mine")[0] == "Pal of Mine"
    assert card_name.lookup(view, "Pal of Mlne")[0] == "Pal of Mine"        # a letter read wrong
    assert card_name.lookup(view, "Stray Cat")[0] == "Stray Cat"            # not in the pile: any card
    assert card_name.lookup(view, "Nothing At All Like It")[0] is None
    assert card_name.typed(view, "stray cat") == "Stray Cat" and card_name.typed(view, "twin") == "Twin"
    # the printing of a typed name: the pile's
    card, _ = card_name.typed_printing(view, None, [], "Twin")
    assert card.id == "reprint"
    card, _ = card_name.typed_printing(db, None, [], "Twin")
    assert card.id in ("first", "reprint")


# --- a sort run -----------------------------------------------------------------------

def test_a_sort_run_drops_other_sets_cards_in_their_own_bin(watched, quick_sort, db):
    """A run of a REP pile: Loner (Test Set) is read, saved like any card, and dropped in
    the bin picked for other sets' cards instead of the bin its price gives it."""
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("other")))
    by_price = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8})
    assert by_price.status_code == 200
    d = wait_sort(client)
    usual = d["cards"][0]["bin"]
    assert d["sets"] == [] and "other_set" not in d["cards"][0]
    picked = next(b for b in (3, 2, 1) if b != usual)
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "sets": ["REP"], "sets_bin": picked})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    card = d["cards"][0]
    assert d["sets"] == ["REP"] and d["sets_bin"] == picked
    assert card["status"] == "saved" and card["other_set"] is True and card["bin"] == picked
    assert len(scanner.session) == 2                    # saved all the same
    assert scanner.sets == () and scanner.sets_bin is None       # the sorter's own pile is back as it was
    # no bin picked: where unread cards go
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "sets": ["rep"]})
    assert r.status_code == 200
    d = wait_sort(client)
    assert d["cards"][0]["other_set"] is True
    assert d["cards"][0]["bin"] == SortRun.unread_tray(sort_rules.machine_rules())


def test_a_sort_run_sorts_the_piles_own_cards_as_always(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("pal")))
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    usual = wait_sort(client)["cards"][0]["bin"]
    picked = next(b for b in (3, 2, 1) if b != usual)
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "sets": ["rep"], "sets_bin": picked}).status_code == 200
    card = wait_sort(client)["cards"][0]
    assert card["bin"] == usual and "other_set" not in card


def test_a_wanted_card_of_another_set_still_goes_to_the_wanted_bin(watched, quick_sort, db):
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("other")))
    rules = {**sort_rules.default_rules(), "wanted": {"on": True, "bin": 3, "only": False, "text": "1 Loner"}}
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "rules": rules, "sets": ["rep"], "sets_bin": 1})
    assert r.status_code == 200, r.get_json()
    card = wait_sort(client)["cards"][0]
    assert card["wanted"] is True and card["bin"] == 3 and "other_set" not in card


def test_the_sorters_own_sets_count_when_a_run_names_none(watched, quick_sort, db):
    """A run started on the sorter's own page sends no sets: the ones picked on its Scan
    page count, and stay after the run."""
    client, scanner, machine, cams = watched
    with scanner.lock:
        scanner.set_sets(("rep",), 3)
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("other")))
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert d["sets"] == ["REP"] and d["cards"][0]["other_set"] is True and d["cards"][0]["bin"] == 3
    assert scanner.sets == ("rep",) and scanner.sets_bin == 3
    # sets that make no sense are left out, the run still starts with the sorter's own
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "sets": "rep"}).status_code == 200
    assert wait_sort(client)["sets"] == ["REP"]


def test_the_server_sends_its_piles_sets_with_a_run(db, tmp_path, monkeypatch):
    """The site starts the run, the sorter's own scanner reads the cards: the sets picked
    on the site's Scan page travel with the start, like the Proxy and Foil switches."""
    from mtgscanner.remote_machine import RemoteMachine
    remote = RemoteMachine("http://10.0.0.247:5000", key="")
    sent = []
    monkeypatch.setattr(remote, "sort_start", lambda body: sent.append(body) or {"running": True})
    scanner = Scanner(db, None, source=None)
    server = create_app(scanner, remote).test_client()
    assert server.post("/api/machine/sort", json={"max_cards": 1}).status_code == 200
    assert sent[-1]["sets"] == [] and sent[-1]["sets_bin"] is None      # any set: said too, so the sorter's own pick doesn't count
    scanner.sets, scanner.sets_bin = ("rep",), 2
    assert server.post("/api/machine/sort", json={"max_cards": 1}).status_code == 200
    assert sent[-1]["sets"] == ["rep"] and sent[-1]["sets_bin"] == 2
    # the page's own choice wins over the scanner's
    assert server.post("/api/machine/sort", json={"max_cards": 1, "sets": ["TST"], "sets_bin": None}).status_code == 200
    assert sent[-1]["sets"] == ["TST"] and sent[-1]["sets_bin"] is None
    # ...unless it makes no sense
    assert server.post("/api/machine/sort", json={"max_cards": 1, "sets": "tst"}).status_code == 200
    assert sent[-1]["sets"] == ["rep"] and sent[-1]["sets_bin"] == 2
