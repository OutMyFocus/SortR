"""Which deck holds which copy, and what is still to buy for real."""

import pytest

from app import Scanner, create_app
from mtgscanner import allocation, config, sort_rules
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "USD_TO_CAD", 1.5)
    sort_rules._cache["rules"] = None
    yield
    sort_rules._cache["rules"] = None


def row(name, n=1, proxy=False):
    return {"Name": name, "Quantity": str(n), "Proxy": "yes" if proxy else ""}


def deck(name, text, **more):
    return {"id": name.lower(), "name": name, "text": text} | more


def test_two_decks_sharing_one_copy():
    decks = [deck("Krenko", "1 Sol Ring\n1 Goblin Guide\n30 Mountain\nMaybeboard\n1 Skullclamp"),
             deck("Gisa", "1 Sol Ring\n2 Skullclamp")]
    rows = [row("Sol Ring"), row("Skullclamp", 3), row("Goblin Guide", proxy=True)]
    cards = {c["name"]: c for c in allocation.allocate(decks, rows)}
    assert set(cards) == {"Sol Ring", "Goblin Guide", "Skullclamp"}          # no basics, no maybeboard
    ring = cards["Sol Ring"]
    assert ring["shared"] and [d["name"] for d in ring["decks"]] == ["Krenko", "Gisa"]
    assert (ring["need"], ring["real"], ring["free"], ring["to_buy"], ring["missing"], ring["proxied"]) == (2, 1, 0, 1, 1, 0)
    clamp = cards["Skullclamp"]
    assert not clamp["shared"] and (clamp["need"], clamp["free"], clamp["to_buy"]) == (2, 1, 0)
    guide = cards["Goblin Guide"]                                           # a proxy stands in
    assert (guide["real"], guide["proxy"], guide["to_buy"], guide["missing"], guide["proxied"]) == (0, 1, 1, 0, 1)
    assert list(cards)[0] == "Sol Ring"                                      # the contested one first


def test_a_deck_complete_with_proxies_needs_nothing_now_but_is_still_to_buy():
    decks = [deck("Vito", "1 Exquisite Blood\n1 Sol Ring", proxied=True), deck("Krenko", "1 Sol Ring")]
    cards = {c["name"]: c for c in allocation.allocate(decks, [row("Sol Ring")])}
    blood = cards["Exquisite Blood"]
    assert (blood["to_buy"], blood["missing"], blood["proxied"]) == (1, 0, 1)
    ring = cards["Sol Ring"]                    # Krenko gets the real one, Vito's is a stand-in
    assert (ring["to_buy"], ring["missing"], ring["proxied"]) == (1, 0, 1)


def test_allocation_route(db):  # noqa: F811
    client = create_app(Scanner(db, None, source=None)).test_client()
    assert client.get("/api/decks/allocation").get_json()["totals"]["cards"] == 0
    client.post("/api/add", json={"id": "id1", "foil": False})
    client.post("/api/decks/save", json={"name": "One", "text": "1 Card 1\n1 Card 2"})
    client.post("/api/decks/save", json={"name": "Two", "text": "1 Card 1"})
    js = client.get("/api/decks/allocation").get_json()
    assert [d["name"] for d in js["decks"]] == ["One", "Two"] or [d["name"] for d in js["decks"]] == ["Two", "One"]
    assert [c["name"] for c in js["shared"]] == ["Card 1"] and js["shared"][0]["need"] == 2
    buy = {c["name"]: c for c in js["buy"]}
    assert buy["Card 1"]["to_buy"] == 1 and buy["Card 1"]["price"] == pytest.approx(6.75)
    assert buy["Card 2"]["cost"] == pytest.approx(37.5)
    assert js["totals"] == {"cards": 2, "shared": 1, "short": 1, "to_buy": 2, "missing": 2, "proxied": 0,
                            "cost": pytest.approx(44.25)}
    assert js["uses"]["card 1"] == {"decks": [{"name": d["name"], "qty": 1} for d in js["shared"][0]["decks"]],
                                    "need": 2, "free": 0}
