"""The recognizer network (embedder.py) and how a read by it becomes a Match (recognize.py)."""

import numpy as np
import pytest

from mtgscanner import config, embedder, recognize
from mtgscanner.database import Card


class FakeSession:
    """Stands in for onnxruntime: the 'embedding' of a picture is its mean colour per channel
    over the top and bottom halves (so a picture turned head down gives another vector)."""

    class _Input:
        name = "image"

    def get_inputs(self):
        return [self._Input()]

    def run(self, _outputs, feed):
        x = feed["image"][0]                       # 3 x 448 x 448
        top, bottom = x[:, :224].mean(axis=(1, 2)), x[:, 224:].mean(axis=(1, 2))
        return [np.concatenate([top, bottom])[None].astype(np.float32)]


def _vector(session, img):
    net = embedder.Embedder.__new__(embedder.Embedder)
    net.session, net.input = session, "image"
    return net.vector(img)


class FakeMatcher:
    def __init__(self, cards):
        self.cards = {c.id: c for c in cards}
        names = {}
        self._rows = {c.id: i for i, c in enumerate(cards)}
        self._table = ([c.id for c in cards], None,
                       np.array([names.setdefault(c.name, len(names)) for c in cards], np.int32))
        self.pictures = None

    def get_card(self, card_id):
        return self.cards.get(card_id)


def _card(i, name, set_code="abc"):
    return Card(id=i, name=name, set_code=set_code, set_name=set_code, collector_number="1", rarity="c",
                colors="", price_usd=None, price_usd_foil=None)


def _picture(top, bottom):
    img = np.zeros((680, 488, 3), np.uint8)
    img[:340], img[340:] = top, bottom
    return img


@pytest.fixture
def net(tmp_path):
    session = FakeSession()
    pictures = {"red": _picture((0, 0, 200), (0, 0, 60)), "blue": _picture((200, 0, 0), (60, 0, 0)),
                "red2": _picture((0, 0, 190), (0, 0, 60)), "green": _picture((0, 200, 0), (0, 60, 0))}
    ids = list(pictures)
    vectors = np.stack([_vector(session, pictures[i]) for i in ids])
    np.savez(tmp_path / "catalog.npz", embeddings=vectors, card_ids=np.array(ids))
    return embedder.Embedder(tmp_path / "model.onnx", tmp_path / "catalog.npz", session=session), pictures


def test_reads_the_closest_card_and_its_lead(net):
    net, pictures = net
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue"), _card("green", "Green")])
    look = net.look(matcher, pictures["red"])
    assert look.id == "red" and not look.upside_down
    assert look.likeness == pytest.approx(1.0, abs=1e-5)
    assert look.margin > 0 and look.candidates[0][0] in ("blue", "green")


def test_a_card_head_down_is_read_the_other_way_up(net, monkeypatch):
    net, pictures = net
    monkeypatch.setattr(config, "EMBED_SURE_MARGIN", 2.0)     # no upright read is taken before both are seen
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue")])
    turned = pictures["blue"][::-1, ::-1].copy()
    look = net.look(matcher, turned)
    assert look.id == "blue" and look.upside_down


def test_only_the_matchers_cards_count(net):
    """A pile's matcher knows only its sets: the catalog's other printings are left out."""
    net, pictures = net
    matcher = FakeMatcher([_card("blue", "Blue"), _card("green", "Green")])
    look = net.look(matcher, pictures["red"])
    assert look.id in ("blue", "green")
    assert net.look(FakeMatcher([]), pictures["red"]) is None


def test_printings_of_the_same_card_are_its_lookalikes_not_its_rivals(net):
    net, pictures = net
    matcher = FakeMatcher([_card("red", "Red", "one"), _card("red2", "Red", "two"), _card("blue", "Blue")])
    look = net.look(matcher, pictures["red"])
    assert look.id == "red"
    assert [i for i, _ in look.printings] == ["red", "red2"]
    assert all(i != "red2" for i, _ in look.candidates)        # the margin is to another card


def test_sure_needs_a_lead_and_likeness_or_the_name(monkeypatch):
    monkeypatch.setattr(config, "EMBED_SURE_MARGIN", 0.07)
    monkeypatch.setattr(config, "EMBED_LEAST", 0.54)
    monkeypatch.setattr(config, "EMBED_CHECK_LEAST", 0.40)
    assert embedder.Look("a", 0.60, 0.08, False).sure
    assert not embedder.Look("a", 0.60, 0.05, False).sure          # a near tie
    low = embedder.Look("a", 0.48, 0.10, False)
    assert low.leads and not low.sure                               # an outline a little off
    low.named = True
    assert low.sure
    assert not embedder.Look("a", 0.35, 0.20, False, named=True).sure


def test_a_sure_read_becomes_a_sure_match(net, monkeypatch):
    net, pictures = net
    monkeypatch.setattr(embedder, "get", lambda: net)
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue"), _card("green", "Green")])
    frame = np.zeros((1000, 800, 3), np.uint8)
    frame[100:780, 150:638] = pictures["red"]
    corners = np.array([[150, 100], [637, 100], [637, 779], [150, 779]], np.float32)
    monkeypatch.setattr(config, "EMBED_LEAST", 0.5)
    match = recognize._read_outlines(matcher, frame, [corners], refine=False, wait=0, printing=False, deadline=None)
    assert match.card.id == "red" and match.confidence == "sure"
    assert match.distance == recognize.EMBED_SURE_DISTANCE and match.likeness is not None
    assert recognize.confidence_of(match.distance, match.margin) == "sure"


def test_outlines_far_from_a_card_shape_are_not_looked_at():
    card = np.array([[0, 0], [63, 0], [63, 88], [0, 88]], np.float32) * 5
    wide = np.array([[0, 0], [400, 0], [400, 200], [0, 200]], np.float32)   # a bed box
    kept = recognize._card_shaped([wide, card], 3)
    assert len(kept) == 1 and np.array_equal(kept[0], card)


def test_without_the_network_nothing_changes(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDER", False)
    assert embedder.get() is None
    assert embedder.status()["on"] is False


def test_waits_are_shorter_only_while_the_network_reads(net, monkeypatch):
    net, _ = net
    monkeypatch.setattr(config, "MAULT_READ_SECONDS", 10.0)
    monkeypatch.setattr(config, "EMBED_TIMINGS", {"MAULT_READ_SECONDS": 5.0})
    monkeypatch.setattr(embedder, "get", lambda: None)
    assert embedder.timing("MAULT_READ_SECONDS", 3.0) == 10.0
    monkeypatch.setattr(embedder, "get", lambda: net)
    assert embedder.timing("MAULT_READ_SECONDS", 3.0) == 5.0
    assert embedder.timing("NOT_A_SETTING", 2.5) == 2.5


def test_a_card_named_by_hand_is_learned_and_kept(net, tmp_path):
    net, pictures = net
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue"), _card("green", "Green")])
    odd = _picture((90, 0, 120), (30, 0, 40))          # this camera's look of Blue
    assert net.look(matcher, odd).id != "blue" or net.look(matcher, odd).margin < 0.5
    assert net.learn("blue", odd)
    assert net.learned_count == 1
    look = net.look(matcher, odd)
    assert look.id == "blue" and look.likeness == pytest.approx(1.0, abs=1e-5)
    again = embedder.Embedder(tmp_path / "model.onnx", tmp_path / "catalog.npz", session=net.session)
    assert again.learned_count == 1 and again.ids[-1] == "blue"


def test_a_run_s_unread_pictures_are_read_again(net, monkeypatch):
    import cv2
    from mtgscanner import run_recheck
    net, pictures = net
    monkeypatch.setattr(embedder, "get", lambda: net)
    monkeypatch.setattr(config, "EMBED_LEAST", 0.5)
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue"), _card("green", "Green")])
    matcher.reading = lambda: matcher
    frame = np.zeros((1000, 800, 3), np.uint8)
    frame[100:780, 150:638] = pictures["blue"]
    ok, jpeg = cv2.imencode(".png", frame)
    record = {"pictures": ["3.jpg", "3-raw.jpg"],
              "view": {"card_spot": [[150 / 800, 100 / 1000], [637 / 800, 100 / 1000], [637 / 800, 779 / 1000], [150 / 800, 779 / 1000]]}}
    out = run_recheck.recheck(record, lambda name: jpeg.tobytes() if name == "3-raw.jpg" else None, matcher)
    assert out["recognizer"] == "network"
    assert out["cards"][0]["n"] == 3 and out["cards"][0]["picture"] == "3.jpg"
    assert out["cards"][0]["read"]["id"] == "blue" and out["cards"][0]["read"]["confidence"] == "sure"


def _jpeg(img):
    import cv2
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def test_printings_newer_than_the_catalog_are_added_from_their_stock_pictures(net, tmp_path):
    net, pictures = net
    new = {"gold": _picture((0, 180, 200), (0, 50, 60)), "pink": _picture((180, 0, 200), (50, 0, 60))}
    matcher = FakeMatcher([_card("red", "Red"), _card("blue", "Blue"), _card("gold", "Gold", "new"),
                           _card("pink", "Pink", "new")])
    matcher.set_codes = lambda: {c.id: c.set_code for c in matcher.cards.values()}
    assert net.look(matcher, new["gold"]).id in ("red", "blue")        # it can't name a card it has no row for
    assert net.missing(matcher) == ["gold", "pink"]
    asked = []

    def fetch(card_id):
        asked.append(card_id)
        return _jpeg(new[card_id]) if card_id == "gold" else None      # pink's picture can't be had

    assert embedder.fill_once(net, matcher, fetch, wait=lambda s: None) == 1
    assert asked == ["gold", "pink"] and net.added_count == 1 and net.learned_count == 0
    look = net.look(matcher, new["gold"])
    assert look.id == "gold" and look.likeness > 0.99
    assert net.missing(matcher) == ["pink"]                             # tried again on the next pass
    assert embedder.status()["to_add"] == 1 and embedder.status()["behind"] == 1
    # kept: the next start has it without asking again, and learned scans still come last
    assert net.learn("blue", _picture((90, 0, 120), (30, 0, 40)))
    again = embedder.Embedder(tmp_path / "model.onnx", tmp_path / "catalog.npz", session=net.session)
    assert again.added_count == 1 and again.learned_count == 1 and again.ids[-2:] == ["gold", "blue"]
    assert again.missing(matcher) == ["pink"]


def test_filling_ends_when_no_picture_can_be_had(net, monkeypatch):
    net, _ = net
    matcher = FakeMatcher([_card(f"n{i}", f"N{i}") for i in range(40)])
    asked = []
    monkeypatch.setattr(embedder, "FILL_GIVE_UP", 5)
    assert embedder.fill_once(net, matcher, lambda i: asked.append(i), wait=lambda s: None) == 0
    assert len(asked) == 5


def test_filling_is_off_with_the_network(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDER", False)
    assert embedder.fill(object()) is False


def test_a_name_s_printing_without_a_row_is_left_to_the_fingerprint(net, monkeypatch):
    from mtgscanner import card_name
    net, pictures = net
    old, new = _card("red", "Twin"), _card("fresh", "Twin", "new")       # "fresh": a reprint the catalog lacks
    frame = _picture((0, 200, 0), (0, 60, 0))                              # looks like neither stock row of the name
    corners = np.array([[0, 0], [487, 0], [487, 679], [0, 679]], np.float32)
    assert card_name._printing_by_network(net, frame, corners, [old, new]) is None
    card, far = card_name._printing_by_network(net, frame, corners, [old])     # every printing has a row: refused
    assert card is old and far > config.NAME_MAX_DISTANCE
    card, far = card_name._printing_by_network(net, pictures["red"], corners, [old, new])
    assert card is old and far == 0


# --- where the network comes from ------------------------------------------------------

class Download:
    """Stands in for requests.get: hands out `data` in pieces."""

    def __init__(self, data: bytes):
        self.data, self.asked = data, []

    def __call__(self, url, **kw):
        self.asked.append(url)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.data[:3]
        yield self.data[3:]


def test_the_network_is_fetched_as_one_fixed_copy_not_whatever_is_newest():
    """`resolve/main/` is whatever its author uploads next: a new install would run a file
    nobody here ever tried. A commit's own address always gives the same file."""
    import re
    for url in (config.EMBED_MODEL_URL, config.EMBED_CATALOG_URL):
        assert re.search(r"/resolve/[0-9a-f]{40}/", url), url
    for sum_ in (config.EMBED_MODEL_SHA256, config.EMBED_CATALOG_SHA256):
        assert re.fullmatch(r"[0-9a-f]{64}", sum_)


def test_a_download_that_is_not_the_file_this_app_was_made_for_is_thrown_away(tmp_path, monkeypatch):
    import hashlib

    import requests
    good = b"the network, as it was tried"
    dest = tmp_path / "model.onnx"
    monkeypatch.setattr(requests, "get", Download(b"something else entirely"))
    with pytest.raises(ValueError, match="isn't the file"):
        embedder._fetch("https://example.test/model.onnx", dest, hashlib.sha256(good).hexdigest())
    assert not dest.exists() and not list(tmp_path.iterdir())      # nothing left behind to be loaded later
    monkeypatch.setattr(requests, "get", Download(good))
    embedder._fetch("https://example.test/model.onnx", dest, hashlib.sha256(good).hexdigest())
    assert dest.read_bytes() == good


def test_loading_checks_both_files(tmp_path, monkeypatch):
    from types import SimpleNamespace
    checked = []
    monkeypatch.setattr(embedder, "_folder", lambda: tmp_path)
    monkeypatch.setattr(embedder, "_fetch", lambda url, dest, sha256=None: checked.append((dest.name, sha256)))
    monkeypatch.setattr(embedder, "Embedder", lambda *a: SimpleNamespace(ids=[]))
    monkeypatch.setattr(embedder, "_embedder", None)         # (put back after the test)
    monkeypatch.setattr(embedder, "_state", dict(embedder._state))
    embedder._load()
    assert checked == [("model.onnx", config.EMBED_MODEL_SHA256), ("catalog.npz", config.EMBED_CATALOG_SHA256)]
