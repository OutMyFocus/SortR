"""Foil or not for cards scanned by hand (a phone, a webcam, the machine's camera outside a
sort run): the printing's own finishes, the Foil switch, and the shine the camera saw."""

import csv
from types import SimpleNamespace

from mtgscanner import config
from mtgscanner.collection import COLUMNS, add_card, set_finish
from mtgscanner.database import Card

from test_app import db, fake_card, photograph, show, table_app  # noqa: F401


class Finishes:
    """Stands in for live.Live: only what finish() asks."""
    def __init__(self, made):
        self.made = made

    def finishes(self, card_id):
        return self.made.get(card_id)

    def prices(self, card_id):
        return None

    def prefetch(self, card_id):
        pass

    def priced_at(self, card_id):
        return None

    def language(self, card_id):
        return None


def rows():
    return list(csv.DictReader(config.COLLECTION_CSV.open()))


def test_the_shine_seen_on_a_card_makes_it_a_foil(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch)
    show(scanner, photograph(fake_card(2)), config.STABLE_FRAMES)
    (track,) = scanner.tracks
    card = track.card
    assert scanner.finish(card, False, track) is False
    track.shines = [(card.id, 0.05), (card.id, 0.01), (card.id, 0.06)]
    assert scanner.finish(card, False, track) is True
    assert client.get("/api/state").get_json()["cards"][0]["card"]["foil"] is True
    state = client.post("/api/add", json={"id": card.id, "foil": False, "track": track.id}).get_json()
    assert state["session"][-1]["foil"] is True
    assert [r["Foil"] for r in rows()] == ["foil"]
    # the shine measured against another printing's picture says nothing about this one
    track.shines = [("another printing", 0.2), ("another printing", 0.2)]
    assert scanner.finish(card, False, track) is False
    track.lookalikes = ("another printing",)                     # ...unless they look alike
    assert scanner.finish(card, False, track) is True
    track.fix = ("guess", card)                                  # (not once you picked the card yourself)
    assert scanner.finish(card, False, track) is False
    track.fix, track.shines = None, [(card.id, 0.2)]
    scanner.proxy = True                                         # a proxy is what you say it is
    assert scanner.finish(card, False, track) is False


def test_the_printing_overrules_the_shine_and_a_foil_only_printing_is_a_foil(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, _ = table_app(db, tmp_path, monkeypatch)
    show(scanner, photograph(fake_card(2)), config.STABLE_FRAMES)
    (track,) = scanner.tracks
    card = track.card
    track.shines = [(card.id, 0.2), (card.id, 0.2)]
    scanner.live = Finishes({card.id: ["nonfoil"]})
    assert scanner.finish(card, False, track) is False           # never made in foil
    assert scanner.finish(card, True, track) is True             # ...but you said so yourself
    scanner.live = Finishes({card.id: ["foil"]})
    track.shines = []
    assert scanner.finish(card, False, track) is True            # only exists in foil
    scanner.live = Finishes({card.id: ["nonfoil", "foil"]})
    assert scanner.finish(card, False, track) is False
    # a printing the picture couldn't tell from another only counts when both say the same
    scanner.live = Finishes({card.id: ["foil"], "twin": ["nonfoil", "foil"]})
    track.lookalikes = (card.id, "twin")
    assert scanner.finish(card, False, track) is False
    assert scanner.printing_says(card, track, named=True) is True
    scanner.live = Finishes({card.id: ["foil"], "twin": ["foil"]})
    assert scanner.finish(card, False, track) is True


def test_a_card_saved_before_its_shine_showed_becomes_a_foil(db, tmp_path, monkeypatch):  # noqa: F811
    scanner, client = table_app(db, tmp_path, monkeypatch, auto=True)
    picture = photograph(fake_card(2))
    show(scanner, picture, config.STABLE_FRAMES)                 # auto-saved, no shine seen yet
    (track,) = scanner.tracks
    assert [r["Foil"] for r in rows()] == ["normal"]
    track.shines = [(track.card.id, 0.09)]
    with scanner.lock:
        scanner._now_foil(track)
    assert [r["Foil"] for r in rows()] == ["foil"]
    assert scanner.session[-1]["foil"] is True and len(scanner.session) == 1
    with scanner.lock:
        scanner._now_foil(track)                                 # once is enough
    assert len(rows()) == 1


def test_one_saved_card_changes_its_finish(tmp_path):
    path = tmp_path / "c.csv"
    card = Card("id1", "Card 1", "tst", "Test", "1", "rare", "W", 1.0, 2.0)
    first = add_card(path, card, False, "Bin", (1.0, "x"))
    assert set_finish(path, "id1", first, True, (2.5, "y")) is True
    (row,) = list(csv.DictReader(path.open()))
    assert row["Foil"] == "foil" and row["Price CAD"] == "2.50" and row["Price source"] == "y"
    assert set_finish(path, "id1", "never", True) is False
    # two copies saved in the same second: each call changes one of them
    path2 = tmp_path / "d.csv"
    at = add_card(path2, card, False, "Bin", (1.0, "x"))
    rows2 = list(csv.reader(path2.open()))
    rows2.append(list(rows2[1]))
    with path2.open("w", newline="") as f:
        csv.writer(f).writerows(rows2)
    assert set_finish(path2, "id1", at, True) and set_finish(path2, "id1", at, True)
    assert [r["Foil"] for r in csv.DictReader(path2.open())] == ["foil", "foil"]
    assert set_finish(path2, "id1", at, True) is False
    assert list(row) == COLUMNS


def test_each_look_at_a_card_measures_its_shine(db, tmp_path, monkeypatch):  # noqa: F811
    import cv2
    import numpy as np
    from mtgscanner.tracking import Track
    from mtgscanner.vision import CARD_H, CARD_W

    scanner, _ = table_app(db, tmp_path, monkeypatch)
    stock = np.full((CARD_H, CARD_W, 3), 235, np.uint8)          # a pale card with its art
    stock[60:300, 40:-40] = (40, 90, 160)
    card = Card("pale", "Pale Card", "tst", "Test", "1", "rare", "W", 1.0, 2.0)
    asked = []

    class Pictures:
        folder = tmp_path / "stock"

        def colour_here(self, card_id):
            return stock if (self.folder / f"{card_id}.jpg").is_file() else None

        def get_all(self, ids, wait=0):
            asked.append(list(ids))
            return {}

    scanner.matcher.pictures = Pictures()
    shiny = cv2.cvtColor(stock, cv2.COLOR_BGR2HSV)
    for i, x in enumerate(range(40, CARD_W - 80, 60)):           # patches of every colour over the text box
        shiny[330:620, x:x + 45] = ((i * 25) % 180, 150, 220)
    frame = np.full((900, 700, 3), 90, np.uint8)
    frame[100:100 + CARD_H, 100:100 + CARD_W] = cv2.cvtColor(shiny, cv2.COLOR_HSV2BGR)
    corners = np.float32([[100, 100], [100 + CARD_W, 100], [100 + CARD_W, 100 + CARD_H], [100, 100 + CARD_H]])
    track = Track(1, 1, corners)

    scanner._note_shine(track, frame, corners, card)             # its stock picture isn't here yet: sent for
    assert asked == [["pale"]] and track.shines == []
    Pictures.folder.mkdir()
    (Pictures.folder / "pale.jpg").write_bytes(b"x")
    scanner._note_shine(track, frame, corners, card)
    scanner._note_shine(track, frame, corners, card)
    assert len(track.shines) == 2 and scanner.finish(card, False, track) is True
    plain = np.full((900, 700, 3), 90, np.uint8)
    plain[100:100 + CARD_H, 100:100 + CARD_W] = stock
    other = Track(2, 2, corners)
    for _ in range(5):
        scanner._note_shine(other, plain, corners, card)
    assert len(other.shines) == 5 and scanner.finish(card, False, other) is False
    scanner.sorting = True                                       # a sort run looks for itself
    scanner._note_shine(other, frame, corners, card)
    assert len(other.shines) == 5
