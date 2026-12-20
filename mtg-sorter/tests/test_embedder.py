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
