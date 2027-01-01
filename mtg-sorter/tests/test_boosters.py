"""The Boosters page: which packs there are, what's in them and how often, card prices in
each account's money, the store's price of a pack, and what's kept when the internet is down."""

import gzip
import json
import re
import subprocess
import threading
import time
from datetime import datetime, timezone

import pytest
import requests

from app import WEB, Scanner, create_app
from mtgscanner import boosters as module
from mtgscanner import config, exchange, region
from mtgscanner.boosters import (Boosters, build_model, catalogue_from, finish_for, handle_for, label_for, price_of,
                                 read_prices, reduce_cards, spread, stats, store_title, title_matches, worth)
from test_accounts import app, device, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401  (db is a fixture)

DAY = "2026-12-13"
NOW = datetime(2026, 12, 13, 12, tzinfo=timezone.utc).timestamp()
HOUR = 3600.0
USD, EUR = 1.40, 1.50          # Canadian dollars for one US dollar and for one euro, in these tests
EUR_PER_USD = USD / EUR


def product(name, kind=None, set_code="tst", category="booster_pack", subtype="collector", **more):
    p = {"name": name, "category": category, "subtype": subtype, "identifiers": {"tcgplayerProductId": "5001"}}
    if kind:
        p["contents"] = {"pack": [{"code": kind, "set": set_code}]}
    return p | more


SETLIST = {"data": [
    {"code": "OLD", "name": "Older Set", "releaseDate": "2022-02-18", "sealedProduct": [
        product("Older Set Collector Booster Pack", "collector", "old")]},
    {"code": "TST", "name": "Test Set: Tales of Testing", "releaseDate": "2026-11-13", "isUniversesBeyond": True,
     "sealedProduct": [
         product("Test Set Collector Booster Display", "collector", category="booster_box"),
         product("Test Set Collector Booster Pack (Minimal Packaging)", "collector"),
         product("Test Set Collector Booster Pack", "collector", releaseDate="2026-11-20"),
         product("Test Set Collector Booster Pack", "collector", releaseDate="2030-01-01"),     # listed twice
         product("Test Set Japanese Collector Booster Pack", "collector-jp"),
         product("Test Set Special Edition Collector Booster Pack", "collector-special"),
         product("Test Set Play Booster Pack", "play", subtype="play")]},
    {"code": "NYO", "name": "Not Yet Out", "releaseDate": "2027-02-05", "sealedProduct": [
        product("Not Yet Out Collector Booster Pack")]},           # nobody knows what's in it yet
    {"code": "DIG", "name": "Only Online", "releaseDate": "2026-12-01", "isOnlineOnly": True, "sealedProduct": [
        product("Only Online Collector Booster Pack", "collector", "dig")]},
]}


def card(uuid, name, number, finishes=("nonfoil", "foil"), set_code="TST", **more):
    return {"uuid": uuid, "name": name, "number": number, "setCode": set_code, "language": "English",
            "layout": "normal", "identifiers": {"scryfallId": f"{uuid:0>8}-aaaa-bbbb-cccc-000000000000"},
            "finishes": list(finishes), "borderColor": "black", "frameVersion": "2015"} | more


# A collector booster of four cards. Three packs in four: 2 foil commons, a rare, a foil rare.
# The fourth: 2 foil commons, a rare, a card off the bonus sheet.
TST = {"data": {"code": "TST", "name": "Test Set: Tales of Testing", "releaseDate": "2026-11-13", "cards": [
    card("c1", "Common One", "1"), card("c2", "Common Two", "2"), card("r1", "Rare One", "10"),
    card("r2", "Rare Two // Its Other Side", "11", layout="transform"), card("m1", "Mythic One", "20"),
    card("m1b", "Mythic One", "120", borderColor="borderless", promoTypes=["surgefoil"]),
    card("h1", "Mythic One", "200", finishes=["foil"], promoTypes=["serialized", "doublerainbow"]),
], "booster": {
    "collector": {
        "sourceSetCodes": ["TST", "SPG"],
        "boosters": [{"weight": 3, "contents": {"foilCommon": 2, "rare": 1, "foilRare": 1}},
                     {"weight": 1, "contents": {"foilCommon": 2, "rare": 1, "bonus": 1}},
                     {"weight": 0, "contents": {"bonus": 4}}],
        "sheets": {
            "foilCommon": {"foil": True, "totalWeight": 2, "cards": {"c1": 1, "c2": 1}},
            "rare": {"foil": False, "totalWeight": 4, "cards": {"r1": 2, "r2": 1, "m1": 1}},
            "foilRare": {"foil": True, "totalWeight": 4, "cards": {"r1": 2, "r2": 1, "m1": 1}},
            "bonus": {"foil": True, "totalWeight": 4, "cards": {"m1b": 2, "h1": 1, "s1": 1}},
        }},
    "collector-special": {
        "boosters": [{"weight": 1, "contents": {"only": 2}}],
        "sheets": {"only": {"foil": True, "totalWeight": 2, "cards": {"m1b": 1, "m1": 1}}}},
    "play": {"boosters": [{"weight": 1, "contents": {"rare": 1}}],
             "sheets": {"rare": {"foil": False, "totalWeight": 1, "cards": {"r1": 1}}}},
}}}
SPG = {"data": {"code": "SPG", "name": "Special Guests", "releaseDate": "2023-11-17", "cards": [
    card("s1", "Special Guest", "5", set_code="SPG", borderColor="borderless")]}}
OLD = {"data": {"code": "OLD", "name": "Older Set", "releaseDate": "2022-02-18", "cards": [
    card("o1", "Old Rare", "7", frameEffects=["extendedart"]), card("o2", "Old Common", "8")],
    "booster": {"collector": {
        "boosters": [{"weight": 1, "contents": {"all": 1, "ea": 1}}],
        "sheets": {"all": {"foil": False, "totalWeight": 1, "cards": {"o2": 1}},
                   "ea": {"foil": True, "totalWeight": 4, "cards": {"o1": 1, "o2": 3}}}}}}}


def one(normal=None, foil=None, etched=None):
    return {"retail": {k: {"2026-12-12": 999.0, DAY: v} for k, v in (("normal", normal), ("foil", foil), ("etched", etched))
                       if v is not None}}


def priced(tcg=None, cardmarket=None):
    paper = {k: one(**v) for k, v in (("tcgplayer", tcg), ("cardmarket", cardmarket)) if v}
    return {"paper": paper, "mtgo": {"cardhoarder": one(normal=0.01)}}


PRICES = {"meta": {"date": DAY}, "data": {
    "c1": priced({"foil": 0.20}, {"foil": 0.15}),
    "c2": priced({"foil": 0.30}, {"foil": 0.25}),
    "r1": priced({"normal": 2.00, "foil": 4.00}, {"normal": 1.50, "foil": 3.00}),
    "r2": priced({"normal": 1.00}, {"normal": 1.00, "foil": 2.00}),       # TCGplayer has no foil price
    "m1": priced({"normal": 10.00, "foil": 20.00}, {"normal": 8.00, "foil": 15.00}),
    "m1b": priced({"foil": 400.00}, {"foil": 30.00}),                     # the two are far apart
    "s1": priced({"foil": 100.00}),                                       # Cardmarket has no price
    "o1": priced({"normal": 3.00, "foil": 12.00}, {"foil": 9.00}),
    "o2": priced({"normal": 0.10, "foil": 0.50}),
    "zz": priced({"normal": 5000.00}),                                    # a card that's in no pack
    "h0": {"paper": {}},
}}
# What the cards of one Test Set pack are worth together, on average, in US dollars.
AVERAGE = (1 * 0.20 + 1 * 0.30 + 0.5 * 2.00 + 0.25 * 1.00 + 0.25 * 10.00 + 0.375 * 4.00
           + 0.1875 * (2.00 / EUR_PER_USD) + 0.1875 * 20.00 + 0.125 * 400.00 + 0.0625 * 100.00)

TITLE = "Test Set: Tales of Testing - Collector Booster Pack"
SPECIAL = "Test Set: Tales of Testing - Special Edition Collector Booster Pack"


def listing(title, price, available=True):
    return {"title": title, "vendor": "Wizards of the Coast",
            "variants": [{"title": "Default Title", "sku": "x", "price": price, "available": available}]}


class Web:
    """Stands in for mtgjson.com: counts what's asked, can be down."""

    def __init__(self):
        self.calls = []
        self.down = False
        self.files = {"SetList": SETLIST, "TST": TST, "SPG": SPG, "OLD": OLD}
        self.prices = PRICES
        self.seen = None        # called with each file's name as it's fetched

    def _name(self, url):
        name = url.rsplit("/", 1)[1].removesuffix(".json.gz")
        self.calls.append(name)
        if self.down:
            raise requests.ConnectionError("down")
        if self.seen:
            self.seen(name)
        return name

    def gz(self, url):
        assert url.startswith("https://mtgjson.com/api/v5/")
        name = self._name(url)
        if name not in self.files:
            raise requests.HTTPError("404", response=type("R", (), {"status_code": 404})())
        return self.files[name]

    def download(self, url, path):
        assert self._name(url) == "AllPricesToday"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.prices if isinstance(self.prices, bytes) else gzip.compress(json.dumps(self.prices).encode()))


class Store:
    """Stands in for Face to Face Games' product pages and search."""

    def __init__(self):
        self.calls = []
        self.down = False
        self.pages = {
            "universes-beyond-test-set-tales-of-testing-collector-booster-pack": listing("Universes Beyond: " + TITLE, 70.00),
            "tst-special": listing(SPECIAL, 500.00, available=False),
            "tst-jp": listing("Test Set: Tales of Testing - Japanese Collector Booster Pack", 20.00),
        }
        self.found = [{"title": "Test Set: Tales of Testing - Japanese Collector Booster Pack", "handle": "tst-jp"},
                      {"title": SPECIAL, "handle": "tst-special"}]

    def page(self, host, handle):
        assert host == "https://facetofacegames.com"
        self.calls.append(handle)
        return None if self.down else self.pages.get(handle, {})

    def search(self, host, q):
        self.calls.append("search: " + q)
        return None if self.down else [r for r in self.found if "Special" in q]


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "USD_TO_CAD", USD)
    monkeypatch.setattr(exchange, "CAD_PER", {"EUR": EUR, "GBP": 1.80, "JPY": 0.01})


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def store():
    return Store()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def boosters(web, store, clock):
    return Boosters(online=True, fetch_gz=web.gz, download=web.download, shop=store, clock=clock, pause=0)


@pytest.fixture
def client(db, boosters):  # noqa: F811
    sortr = create_app(Scanner(db, None, source=None))
    sortr.extensions["boosters"] = boosters
    return sortr.test_client()


def place(country, city=""):
    return region.describe({"country": country, "city": city})


def by_key(snapshot):
    return {p["key"]: p for p in snapshot["packs"]}


TST_MODEL = build_model(TST["data"]["booster"]["collector"],
                        (reduce_cards(TST) | reduce_cards(SPG)).get)


# ---------- which packs there are ----------

def test_the_packs_come_from_the_list_of_sets():
    packs = catalogue_from(SETLIST)
    # Newest first. No box, no Japanese pack, no play booster, no online-only set, and no
    # pack whose contents aren't known yet. A pack listed twice is there once.
    assert [p["key"] for p in packs] == ["tst-collector", "tst-collector-special", "old-collector"]
    tst, special, old = packs
    assert tst == {"key": "tst-collector", "set": "TST", "kind": "collector", "name": "Test Set: Tales of Testing",
                   "edition": "", "released": "2026-11-20", "tcg": "5001", "ub": True}
    assert special["edition"] == "Special Edition" and special["released"] == "2026-11-13"    # the set's own day
    assert old["ub"] is False
    assert catalogue_from({}) == [] and catalogue_from({"data": [{"code": "bad code!"}, {}]}) == []


def test_only_the_very_pack_is_matched_at_the_store():
    tst, special, _old = catalogue_from(SETLIST)
    assert store_title(tst) == TITLE and store_title(special) == SPECIAL
    assert handle_for(TITLE) == "test-set-tales-of-testing-collector-booster-pack"
    assert handle_for("Marvel's Spider-Man - Collector Booster Pack") == "marvels-spider-man-collector-booster-pack"
    assert title_matches(TITLE, tst)
    assert title_matches("Universes Beyond: " + TITLE, tst)
    assert title_matches("TEST SET - TALES OF TESTING – Collector Booster Pack", tst)
    assert title_matches("Test Set: Tales of Testing - VIP Collector Booster Pack", tst)
    for other in ["Test Set: Tales of Testing - Japanese Collector Booster Pack",
                  "Test Set: Tales of Testing - Collector Booster Box",
                  "Test Set: Tales of Testing - Collector Booster Pack (Sealed Case of 12)",
                  "Test Set: Tales of Testing Commander - Collector Booster Pack",
                  "Test Set - Collector Booster Pack", "Test Set: Tales of Testing - Play Booster Pack",
                  SPECIAL, ""]:
        assert not title_matches(other, tst), other
    assert title_matches(SPECIAL, special) and not title_matches(TITLE, special)


# ---------- what's in a pack ----------

def test_which_finish_a_sheet_holds():
    both, all3 = ["nonfoil", "foil"], ["nonfoil", "foil", "etched"]
    assert finish_for("rareMythic", False, both) == "nonfoil"
    assert finish_for("foilRareMythic", True, both) == "foil"
    assert finish_for("foilEtchedLegends", True, all3) == "etched"       # a sheet of etched cards
    assert finish_for("foilShowcase", True, all3) == "foil"
    assert finish_for("sketchCommonUncommon", True, all3) == "foil"      # "sketch" is not "etched"
    assert finish_for("foilMystical", True, ["etched"]) == "etched"      # the card's only shiny finish
    assert finish_for("extendedArt", False, ["foil"]) == "foil"          # a card that only comes in foil
    assert finish_for("extendedArt", False, ["etched"]) == "etched"
    assert finish_for("anything", True, []) == "foil" and finish_for("anything", False, []) == "nonfoil"


def test_a_cards_version_in_a_few_words():
    def words(finish="foil", **more):
        return label_for(reduce_cards({"data": {"releaseDate": "2026-01-01", "cards": [card("x", "X", "1", **more)]}})["x"], finish)
    assert words("nonfoil") == "Nonfoil" and words() == "Foil" and words("etched") == "Etched foil"
    assert words(borderColor="borderless", promoTypes=["surgefoil"]) == "Borderless, surge foil"
    assert words("nonfoil", frameEffects=["extendedart"]) == "Extended art, nonfoil"
    assert words(frameEffects=["showcase"], promoTypes=["neonink", "neoninkred"]) == "Showcase, red neon ink"
    assert words(borderColor="borderless", promoTypes=["neoninkmulticolor"]) == "Borderless, multicolour neon ink"
    assert words(promoTypes=["serialized", "doublerainbow"]) == "Numbered, double rainbow foil"
    assert words(promoTypes=["headliner", "gleaminggold"], borderColor="borderless") == "Headliner, gleaming gold"
    assert words(language="Japanese", borderColor="borderless") == "Japanese, borderless, foil"
    assert words(frameVersion="1997") == "Retro frame, foil"
    assert words(isFullArt=True) == "Full art, foil"
    assert words(promoTypes=["sparklefoil"]) == "Sparkle foil"           # a foil this file has no name for yet
    # Before the modern frame, the old frame was just the frame.
    old = reduce_cards({"data": {"releaseDate": "1998-06-15", "cards": [card("x", "X", "1", frameVersion="1997")]}})["x"]
    assert label_for(old, "nonfoil") == "Nonfoil"


def test_two_faced_cards_go_by_their_front():
    cards = reduce_cards({"data": {"code": "TST", "cards": [
        card("a", "Front // Back", "1", layout="transform"), card("b", "Fire // Ice", "2", layout="split"),
        {"name": "No id"}]}})
    assert cards["a"]["name"] == "Front" and cards["b"]["name"] == "Fire // Ice" and len(cards) == 2
    assert cards["a"]["id"] == "0000000a-aaaa-bbbb-cccc-000000000000" and cards["a"]["set"] == "TST"


def test_how_often_each_card_turns_up():
    m = TST_MODEL
    per = {(c[module.UUID], c[module.FINISH]): c[module.PER] for c in m["cards"]}
    assert per == {("c1", "foil"): 1.0, ("c2", "foil"): 1.0,                          # 2 cards off a sheet of 2
                   ("r1", "nonfoil"): 0.5, ("r2", "nonfoil"): 0.25, ("m1", "nonfoil"): 0.25,
                   ("r1", "foil"): 0.375, ("r2", "foil"): 0.1875, ("m1", "foil"): 0.1875,   # 3 packs in 4
                   ("m1b", "foil"): 0.125, ("h1", "foil"): 0.0625, ("s1", "foil"): 0.0625}  # 1 pack in 4
    assert m["size"] == 4 and sum(per.values()) == pytest.approx(4)
    assert m["unknown"] == 0 and [share for share, _ in m["layouts"]] == [0.75, 0.25]    # the weightless one is gone
    numbered = [c[module.NAME] + " " + c[module.NUMBER] for c in m["cards"] if c[module.NUM]]
    assert numbered == ["Mythic One 200"]
    guest = next(c for c in m["cards"] if c[module.UUID] == "s1")
    assert guest[module.SET] == "SPG" and guest[module.LABEL] == "Borderless, foil"     # from another set's file


def test_a_sheet_that_goes_in_whole_and_cards_nobody_knows():
    booster = {"boosters": [{"weight": 1, "contents": {"fixed": 1, "rest": 2}}],
               "sheets": {"fixed": {"fixed": True, "foil": False, "cards": {"a": 1, "b": 2}},
                          "rest": {"foil": True, "cards": {"a": 1, "ghost": 1}},
                          "empty": {"foil": True, "cards": {}}}}
    cards = reduce_cards({"data": {"cards": [card("a", "A", "1"), card("b", "B", "2")]}})
    m = build_model(booster, cards.get)
    per = {(c[module.UUID], c[module.FINISH]): c[module.PER] for c in m["cards"]}
    # The fixed sheet's three cards are all in every pack. The unknown card still takes
    # half of the other sheet, so "a" in foil is one card in every pack, not two.
    assert per == {("a", "nonfoil"): 1.0, ("b", "nonfoil"): 2.0, ("a", "foil"): 1.0}
    assert m["size"] == 5 and m["unknown"] == 1
    with pytest.raises(ValueError):
        build_model({"boosters": [], "sheets": {}}, cards.get)


# ---------- prices ----------

def write_prices(path, data=PRICES, packed=True):
    raw = json.dumps(data).encode()
    path.write_bytes(gzip.compress(raw) if packed else raw)
    return path


def test_todays_prices_of_the_wanted_cards(tmp_path):
    got, day = read_prices(write_prices(tmp_path / "p.gz"), {"r1", "r2", "s1", "h0", "nope"})
    assert day == DAY
    assert got == {"r1": [2.00, 4.00, None, 1.50, 3.00, None],      # the newest day's price, not the day before's
                   "r2": [1.00, None, None, 1.00, 2.00, None],
                   "s1": [None, 100.00, None, None, None, None]}    # no "zz": nobody asked for it
    assert read_prices(write_prices(tmp_path / "plain.json", packed=False), {"c1"})[0] == {"c1": [None, 0.20, None, None, 0.15, None]}
    assert read_prices(write_prices(tmp_path / "empty.gz", {"data": {}}), {"c1"}) == ({}, "")


def test_a_price_is_the_exact_finishs_price():
    row = [2.00, 4.00, None, 1.50, 3.00, None]
    assert price_of(row, "nonfoil", "usd", EUR_PER_USD) == (2.00, "TCGplayer", False)
    assert price_of(row, "foil", "usd", EUR_PER_USD) == (4.00, "TCGplayer", False)
    assert price_of(row, "foil", "eur", EUR_PER_USD) == (3.00, "Cardmarket", False)
    assert price_of(row, "etched", "usd", EUR_PER_USD) == (None, "", False)       # never the foil's price
    assert price_of(None, "foil", "usd", EUR_PER_USD) == (None, "", False)


def test_the_other_markets_price_when_one_has_none():
    only_cm, only_tcg = [None, None, None, None, 2.00, None], [None, 100.00, None, None, None, None]
    price, whose, rough = price_of(only_cm, "foil", "usd", EUR_PER_USD)
    assert price == pytest.approx(2.00 / EUR_PER_USD) and whose == "Cardmarket" and not rough
    price, whose, rough = price_of(only_tcg, "foil", "eur", EUR_PER_USD)
    assert price == pytest.approx(100.00 * EUR_PER_USD) and whose == "TCGplayer" and not rough
    assert price_of(only_cm, "foil", "eur", EUR_PER_USD) == (2.00, "Cardmarket", False)
    assert price_of(only_cm, "foil", "usd", None) == (None, "", False)            # no rate: no guess
    # Both have one, far apart: each account still gets its own market's, marked as rough.
    apart = [None, 400.00, None, None, 30.00, None]
    assert price_of(apart, "foil", "usd", EUR_PER_USD) == (400.00, "TCGplayer", True)
    assert price_of(apart, "foil", "eur", EUR_PER_USD) == (30.00, "Cardmarket", True)
    assert price_of([None, 30.00, None, None, 400.00, None], "foil", "usd", EUR_PER_USD)[2] is True
    assert price_of([None, 30.00, None, None, 70.00, None], "foil", "usd", EUR_PER_USD)[2] is False


def test_a_packs_numbers():
    prices, _ = read_prices_from(PRICES)
    s, value = stats(TST_MODEL, prices, "usd", EUR_PER_USD)
    assert s["average"] == round(AVERAGE, 2) == 66.15
    assert s["priced"] == 1.0
    assert [(h["name"], h["number"], h["finish"], h["price"]) for h in s["hits"]] == [
        ("Mythic One", "120", "foil", 400.00), ("Special Guest", "5", "foil", 100.00), ("Mythic One", "20", "foil", 20.00),
        ("Mythic One", "20", "nonfoil", 10.00), ("Rare One", "10", "foil", 4.00), ("Rare Two", "11", "foil", 2.14),
        ("Rare One", "10", "nonfoil", 2.00), ("Rare Two", "11", "nonfoil", 1.00), ("Common Two", "2", "foil", 0.30),
        ("Common One", "1", "foil", 0.20)]
    assert s["hits"][0]["rough"] and s["hits"][0]["per"] == 0.125 and s["hits"][5]["from"] == "Cardmarket"
    # The numbered card is listed on its own: not a hit, not in the average.
    assert [(h["name"], h["number"], h["price"]) for h in s["numbered"]] == [("Mythic One", "200", None)]
    assert s["numbered_count"] == 1
    assert len(value) == len(TST_MODEL["cards"]) and sorted(v for v in value if v)[-1] == 400.00
    # In euros it's Cardmarket's prices, and another card comes first.
    e, _ = stats(TST_MODEL, prices, "eur", EUR_PER_USD)
    assert [(h["name"], h["price"], h["from"]) for h in e["hits"]][:2] == [
        ("Special Guest", round(100 * EUR_PER_USD, 2), "TCGplayer"), ("Mythic One", 30.00, "Cardmarket")]


def test_a_card_without_a_price_counts_as_nothing():
    prices, _ = read_prices_from(PRICES)
    del prices["m1b"], prices["c1"]
    s, value = stats(TST_MODEL, prices, "usd", EUR_PER_USD)
    assert s["average"] == round(AVERAGE - 0.125 * 400 - 0.20, 2)
    assert s["priced"] == round((4 - 0.0625 - 0.125 - 1) / (4 - 0.0625), 3)
    assert "Common One" not in {h["name"] for h in s["hits"]} and s["hits"][0]["name"] == "Special Guest"
    assert stats(TST_MODEL, {}, "usd", EUR_PER_USD)[0] | {"numbered": []} == {
        "average": 0, "priced": 0, "hits": [], "numbered": [], "numbered_count": 1}


def read_prices_from(data):
    out = {}
    for uuid, entry in data["data"].items():
        row = []
        for shop in ("tcgplayer", "cardmarket"):
            retail = (entry["paper"].get(shop) or {}).get("retail") or {}
            row += [(retail.get(f) or {}).get(DAY) for f in ("normal", "foil", "etched")]
        out[uuid] = row
    return out, DAY


def test_what_the_cards_of_a_whole_pack_are_worth():
    prices, _ = read_prices_from(PRICES)
    _, value = stats(TST_MODEL, prices, "usd", EUR_PER_USD)
    chances = spread(TST_MODEL, value, 40.00)           # US$0 to US$40 in steps of under 7 cents
    step = 40.00 / module.STEPS
    assert len(chances) == module.STEPS + 1 and chances.sum() == pytest.approx(1)

    def more_than(dollars):
        return chances[int(dollars / step) + 1:].sum()
    # More than $9.50: 3 packs in 4 need a mythic as the rare or the foil rare. The fourth
    # needs one of the bonus sheet's two priced cards (3 in 4), or a mythic as its rare.
    assert more_than(9.50) == pytest.approx(0.75 * (1 - 0.75 * 0.75) + 0.25 * (0.75 + 0.25 * 0.25))
    # More than $17: the foil mythic, or one of those bonus cards. Smaller cards never add up to it.
    assert more_than(17.00) == pytest.approx(0.75 * 0.25 + 0.25 * 0.75)
    # The last step is "$40 or more": the US$100 and US$400 cards.
    assert chances[-1] == pytest.approx(0.25 * 0.75)
    # The worst pack there is: two 20-cent commons, the $1 rare and the numbered card, which counts as nothing.
    assert more_than(1.30) == pytest.approx(1) and more_than(1.45) == pytest.approx(1 - 0.25 ** 4)
    # A sheet that goes in whole is in every pack, and two cards off one sheet are two draws.
    cards = reduce_cards(TST).get
    fixed = build_model({"boosters": [{"weight": 1, "contents": {"s": 1, "two": 2}}],
                         "sheets": {"s": {"fixed": True, "foil": False, "cards": {"m1": 1, "c1": 3}},
                                    "two": {"foil": False, "cards": {"r1": 1, "r2": 3}}}}, cards)
    by_name = {c[module.NAME]: i for i, c in enumerate(fixed["cards"])}
    worths = [0.0] * len(fixed["cards"])
    worths[by_name["Mythic One"]], worths[by_name["Common One"]], worths[by_name["Rare One"]] = 5.00, 1.00, 10.00
    chances = spread(fixed, worths, 40.00)              # always $5 + 3 x $1, and $10 for each Rare One
    assert chances[int(8.00 / step) - 1:int(8.00 / step) + 2].sum() == pytest.approx(0.75 ** 2)
    assert chances[int(18.00 / step) - 1:int(18.00 / step) + 2].sum() == pytest.approx(2 * 0.25 * 0.75)
    assert chances[int(28.00 / step) - 1:int(28.00 / step) + 2].sum() == pytest.approx(0.25 ** 2)


def test_a_typical_pack_and_how_many_packs_beat_a_price():
    prices, _ = read_prices_from(PRICES)
    s, value = stats(TST_MODEL, prices, "usd", EUR_PER_USD)
    # The middle pack holds a mythic, a cheap foil rare and two foil commons: US$12.64. The
    # average pack is US$66.15, because one pack in 8 holds the US$400 card.
    typical, chance = worth(TST_MODEL, value, s["average"])
    assert typical == pytest.approx(12.64, abs=0.7) and chance is None
    assert worth(TST_MODEL, value, s["average"], 50.00)[1] == pytest.approx(0.25 * 0.75, abs=0.002)
    assert worth(TST_MODEL, value, s["average"], 17.00)[1] == pytest.approx(0.375, abs=0.002)
    assert worth(TST_MODEL, value, s["average"], 0.50)[1] == pytest.approx(1, abs=0.002)     # every pack
    assert worth(TST_MODEL, value, s["average"], 1000.00)[1] == 0                           # no pack
    assert worth(TST_MODEL, [None] * len(value), 0) == (None, None)                         # no prices at all


# ---------- fetching, keeping, a dead internet ----------

def test_the_first_visit_reads_everything_once(boosters, web, store):
    boosters.refresh(store=True, wait=True)
    assert web.calls == ["SetList", "TST", "SPG", "OLD", "AllPricesToday"]       # each set's file once
    d = boosters.snapshot(place("CA", "Montreal"))
    assert [p["key"] for p in d["packs"]] == ["tst-collector", "tst-collector-special", "old-collector"]
    assert all(p["ready"] for p in d["packs"]) and d["errors"] == {} and d["building"] is None
    assert d["prices"] == {"date": DAY, "from": "TCGplayer", "estimate": True}
    assert d["store"]["name"] == "Face to Face Games" and d["store"]["updated"] == NOW
    # Nothing is old yet: looking again asks nobody, and neither does a restart.
    asked = len(store.calls)
    boosters.refresh(store=True, wait=True)
    again = Boosters(online=True, fetch_gz=web.gz, download=web.download, shop=store, clock=boosters.clock, pause=0)
    again.refresh(store=True, wait=True)
    assert len(web.calls) == 5 and len(store.calls) == asked
    assert again.snapshot(place("CA", "Montreal")) == d
    assert not list((config.DATA_DIR / "boosters").rglob("*.tmp")) and not list((config.DATA_DIR / "boosters").rglob("*.part"))


def test_each_thing_is_fetched_again_when_its_old(boosters, web, store, clock):
    boosters.refresh(store=True, wait=True)
    del web.calls[:], store.calls[:]
    clock.now += 7 * HOUR                           # the store's prices: every 6 hours
    boosters.refresh(store=True, wait=True)
    assert web.calls == [] and len(store.calls) > 0
    del store.calls[:]
    clock.now += 14 * HOUR                          # card prices: once a day
    boosters.refresh(wait=True)
    assert web.calls == ["AllPricesToday"]
    del web.calls[:]
    clock.now += 3 * 24 * HOUR                      # the list of packs: every 3 days
    boosters.refresh(wait=True)
    assert web.calls == ["SetList", "AllPricesToday"]
    del web.calls[:]
    clock.now += 5 * 24 * HOUR                      # a new set's packs: every week. The old set's: not yet
    boosters.refresh(wait=True)
    assert web.calls == ["SetList", "TST", "SPG", "AllPricesToday"]
    del web.calls[:]
    clock.now += 60 * 24 * HOUR
    boosters.refresh(wait=True)
    assert "OLD" in web.calls


def test_the_refresh_button_asks_the_store_sooner_but_not_at_once(boosters, web, store, clock):
    boosters.refresh(store=True, wait=True)
    del store.calls[:]
    clock.now += 5 * 60
    boosters.refresh(now=True, store=True, wait=True)
    assert store.calls == []                        # asked 5 minutes ago: that's fresh enough
    clock.now += 6 * 60
    boosters.refresh(now=True, store=True, wait=True)
    assert "universes-beyond-test-set-tales-of-testing-collector-booster-pack" in store.calls
    assert not any("old" in c for c in store.calls)     # a pack the store doesn't carry: asked once a day


def test_the_store_is_only_asked_for_canadian_accounts(boosters, web, store):
    boosters.refresh(wait=True)
    assert store.calls == [] and boosters.snapshot(place("US"))["packs"][0]["ready"]
    boosters.refresh(store=True, wait=True)
    assert store.calls and by_key(boosters.snapshot(place("CA")))["tst-collector"]["store"]["price"] == 70.00


def test_a_dead_internet_keeps_the_last_numbers(boosters, web, store, clock):
    boosters.refresh(store=True, wait=True)
    before = boosters.snapshot(place("CA"))
    web.down = store.down = True
    clock.now += 2 * 24 * HOUR
    del web.calls[:], store.calls[:]
    boosters.refresh(store=True, wait=True)
    d = boosters.snapshot(place("CA"))
    assert d["errors"] == {"Face to Face Games": "Couldn't reach the site", "card prices": "Couldn't reach the site"}
    assert d["packs"] == before["packs"] and d["prices"] == before["prices"]
    assert len(store.calls) == 3                    # three silences in a row: the store is left alone
    # It isn't tried again on every look, only after a while.
    asked = (len(web.calls), len(store.calls))
    boosters.refresh(store=True, wait=True)
    assert (len(web.calls), len(store.calls)) == asked
    web.down = store.down = False
    clock.now += 16 * 60
    boosters.refresh(store=True, wait=True)
    assert boosters.snapshot(place("CA"))["errors"] == {}


def test_no_internet_the_first_time(boosters, web):
    web.down = True
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("CA"))
    assert d["packs"] == [] and d["errors"] == {"catalogue": "Couldn't reach the site"} and d["building"] is None
    boosters.refresh(wait=True)
    assert web.calls == ["SetList"]                 # not again right away


def test_offline_never_fetches(web, store):
    b = Boosters(online=False, fetch_gz=web.gz, download=web.download, shop=store)
    b.refresh(now=True, store=True, wait=True)
    d = b.snapshot(place("CA"))
    assert web.calls == [] and store.calls == [] and d["packs"] == [] and d["online"] is False


def test_a_set_file_that_cant_be_read_leaves_the_other_packs(boosters, web, clock):
    del web.files["OLD"]
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    packs = by_key(d)
    assert packs["tst-collector"]["ready"] and not packs["old-collector"]["ready"]
    assert d["errors"] == {"pack contents": "The site answered 404"}
    web.files["OLD"] = OLD                          # MTGJSON has it again: read on a later look
    clock.now += 16 * 60
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    assert by_key(d)["old-collector"]["ready"] and d["errors"] == {}


def test_a_damaged_prices_file_is_fetched_again(boosters, web, clock):
    boosters.refresh(wait=True)
    before = boosters.snapshot(place("US"))["packs"]
    web.prices = b"<html>Sorry, try later</html>"
    clock.now += 21 * HOUR
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    assert d["errors"] == {"card prices": "Couldn't read what the site sent"} and d["packs"] == before
    assert not (config.DATA_DIR / "boosters" / "AllPricesToday.json.gz").exists()
    web.prices = json.loads(json.dumps(PRICES))
    web.prices["data"]["m1b"] = priced({"foil": 500.00}, {"foil": 30.00})
    clock.now += 16 * 60
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    assert d["errors"] == {} and d["packs"][0]["hits"][0]["price"] == 500.00


def test_the_newest_packs_show_before_the_rest_is_read(boosters, web, monkeypatch):
    monkeypatch.setattr(module, "FIRST", 2)         # really 8: after that many packs the first numbers show
    seen = {}

    def look(name):
        if name == "OLD":                           # the third pack's file is being fetched
            seen.update(by_key(boosters.snapshot(place("US"))))
    web.seen = look
    boosters.refresh(wait=True)
    assert seen["tst-collector"]["ready"] and seen["tst-collector-special"]["ready"] and not seen["old-collector"]["ready"]
    assert all(p["ready"] for p in boosters.snapshot(place("US"))["packs"])


def test_numbers_saved_by_an_older_version_are_worked_out_again(boosters, web, monkeypatch):
    boosters.refresh(wait=True)
    monkeypatch.setattr(module, "MODEL", module.MODEL + 1)
    again = Boosters(online=True, fetch_gz=web.gz, download=web.download, clock=boosters.clock, pause=0)
    assert not again.snapshot(place("US"))["packs"][0]["ready"]
    del web.calls[:]
    for _ in range(3):
        again.refresh(wait=True)
    assert web.calls == ["TST", "SPG", "OLD"]       # the packs are read again, once
    assert all(p["ready"] for p in again.snapshot(place("US"))["packs"])


def test_a_lost_file_is_made_again(boosters, web):
    boosters.refresh(wait=True)
    folder = config.DATA_DIR / "boosters"
    (folder / "prices.json").unlink()
    (folder / "summary.json").unlink()
    (folder / "packs" / "old-collector.json").write_text("{ not json")
    again = Boosters(online=True, fetch_gz=web.gz, download=web.download, clock=boosters.clock, pause=0)
    for _ in range(4):
        again.refresh(wait=True)
    assert all(p["ready"] for p in again.snapshot(place("US"))["packs"])
    calls = len(web.calls)
    again.refresh(wait=True)
    assert len(web.calls) == calls                  # and then it's quiet again


# ---------- the store's price of a pack ----------

def test_the_stores_price_of_each_pack(boosters, store):
    boosters.refresh(store=True, wait=True)
    packs = by_key(boosters.snapshot(place("CA", "Montreal")))
    tst, special, old = packs["tst-collector"], packs["tst-collector-special"], packs["old-collector"]
    assert tst["store"] == {"price": 70.00, "available": True,
                            "url": "https://facetofacegames.com/products/universes-beyond-test-set-tales-of-testing-collector-booster-pack"}
    # Found by searching; the Japanese pack the search also finds is not it.
    assert special["store"] == {"price": 500.00, "available": False, "url": "https://facetofacegames.com/products/tst-special"}
    assert old["store"] == {"absent": True}
    assert "tst-jp" not in store.calls
    # $70 is US$50 at the day's rate: 3 packs in 16 are worth more (the ones with a big bonus card).
    assert tst["beat"] == pytest.approx(0.1875, abs=0.002) and "beat" not in old
    # $500 is US$357: only the US$400 mythic gets there, half the sheet, two cards a pack.
    assert special["beat"] == pytest.approx(1 - 0.5 ** 2, abs=0.002)
    # Next time the address that worked is asked first.
    del store.calls[:]
    boosters.clock.now += 7 * HOUR
    boosters.refresh(store=True, wait=True)
    assert store.calls[0] == "universes-beyond-test-set-tales-of-testing-collector-booster-pack"
    assert store.calls[1] == "tst-special" and len([c for c in store.calls if c.startswith("search")]) == 0


def test_a_new_pack_price_changes_how_many_packs_beat_it(boosters, store, clock):
    boosters.refresh(store=True, wait=True)
    store.pages["universes-beyond-test-set-tales-of-testing-collector-booster-pack"] = listing(TITLE, 23.80)
    clock.now += 7 * HOUR
    boosters.refresh(store=True, wait=True)
    tst = by_key(boosters.snapshot(place("CA")))["tst-collector"]
    # US$17 now: a pack with the foil mythic is worth more too.
    assert tst["store"]["price"] == 23.80 and tst["beat"] == pytest.approx(0.375, abs=0.002)


def test_the_cheapest_copy_in_stock_is_the_packs_price(boosters, store):
    store.pages["universes-beyond-test-set-tales-of-testing-collector-booster-pack"]["variants"] = [
        {"title": "A", "sku": "", "price": 60.00, "available": False}, {"title": "B", "sku": "", "price": 75.00, "available": True},
        {"title": "C", "sku": "", "price": 80.00, "available": True}, {"title": "D", "sku": "", "price": 0, "available": True}]
    boosters.refresh(store=True, wait=True)
    assert by_key(boosters.snapshot(place("CA")))["tst-collector"]["store"]["price"] == 75.00


def test_a_page_that_is_another_product_is_not_the_packs_price(boosters, store):
    # The address we'd guess holds something else: its price must not be used.
    store.pages = {"test-set-tales-of-testing-collector-booster-pack": listing("Test Set: Tales of Testing - Collector Booster Box", 900.00)}
    boosters.refresh(store=True, wait=True)
    assert by_key(boosters.snapshot(place("CA")))["tst-collector"]["store"] == {"absent": True}


# ---------- what each account sees ----------

def test_canada_sees_canadian_dollars_and_the_store(boosters):
    boosters.refresh(store=True, wait=True)
    d = boosters.snapshot(place("CA", "Toronto"))
    tst = by_key(d)["tst-collector"]
    assert d["currency"] == "CAD" and tst["average"] == round(66.15 * USD, 2) and tst["size"] == 4
    assert tst["typical"] == pytest.approx(12.64 * USD, abs=1.0)        # the middle pack: far under the average
    # One of each card, the most expensive version of it, and how many more versions there are.
    assert [(h["name"], h["number"], h["price"], h["more"]) for h in tst["hits"]] == [
        ("Mythic One", "120", 560.00, 2), ("Special Guest", "5", 140.00, 0), ("Rare One", "10", 5.60, 1),
        ("Rare Two", "11", 3.00, 1), ("Common Two", "2", 0.42, 0)]
    top = tst["hits"][0]
    assert top == {"name": "Mythic One", "set": "TST", "number": "120", "id": "00000m1b-aaaa-bbbb-cccc-000000000000",
                   "finish": "foil", "label": "Borderless, surge foil", "price": 560.00, "odds": 8.0, "rough": True,
                   "from": "", "more": 2}
    assert tst["hits"][3]["from"] == "Cardmarket" and tst["hits"][1]["odds"] == 16.0
    assert tst["numbered_count"] == 1 and tst["numbered"][0]["label"] == "Numbered, double rainbow foil"
    assert tst["numbered"][0]["price"] is None and tst["priced"] == 1.0
    assert tst["links"] == {"TCGplayer": "https://www.tcgplayer.com/product/5001"} and tst["ub"] is True


def test_the_us_sees_us_dollars_and_no_store(boosters):
    boosters.refresh(store=True, wait=True)
    d = boosters.snapshot(place("US", "Boston"))
    tst = by_key(d)["tst-collector"]
    assert d["currency"] == "USD" and d["store"] is None and d["prices"]["estimate"] is False
    assert "store" not in tst and "beat" not in tst
    assert tst["average"] == 66.15 and tst["hits"][0]["price"] == 400.00 and tst["typical"] == pytest.approx(12.64, abs=0.7)
    assert boosters.snapshot(place("JP"))["packs"][0]["hits"][0]["price"] == 400.00 * USD / 0.01     # yen


def test_europe_sees_cardmarkets_prices_in_its_money(boosters):
    boosters.refresh(store=True, wait=True)
    d = boosters.snapshot(place("FR", "Lyon"))
    tst = by_key(d)["tst-collector"]
    assert d["currency"] == "EUR" and d["store"] is None and d["prices"]["from"] == "Cardmarket"
    assert [(h["name"], h["price"], h["from"], h["rough"]) for h in tst["hits"]][:3] == [
        ("Special Guest", 93.33, "TCGplayer", False), ("Mythic One", 30.00, "", True), ("Rare One", 3.00, "", False)]
    assert list(tst["links"]) == ["Cardmarket"] and "Test%20Set" in tst["links"]["Cardmarket"]
    assert 0 < tst["typical"] < tst["average"]
    pounds = by_key(boosters.snapshot(place("GB")))["tst-collector"]
    assert pounds["hits"][1]["price"] == round(30.00 * EUR / 1.80, 2)


def test_one_pack_with_all_its_top_cards(boosters):
    boosters.refresh(store=True, wait=True)
    full = boosters.pack("tst-collector", place("CA"))
    assert len(full["hits"]) == 10 and "more" not in full["hits"][0]
    assert [h["price"] for h in full["hits"]] == sorted((h["price"] for h in full["hits"]), reverse=True)
    assert full["store"]["price"] == 70.00 and len(full["numbered"]) == 1
    assert boosters.pack("nope-collector", place("CA")) is None


# ---------- the page ----------

def test_the_page_and_its_api(client, boosters, web):
    assert client.get("/boosters").status_code == 200
    boosters.refresh(store=True, wait=True)
    d = client.get("/api/boosters").get_json()
    assert [p["key"] for p in d["packs"]] == ["tst-collector", "tst-collector-special", "old-collector"]
    assert d["currency"] == "CAD" and d["store"]["name"] == "Face to Face Games" and d["building"] is None
    full = client.get("/api/boosters/tst-collector").get_json()
    assert full["name"] == "Test Set: Tales of Testing" and len(full["hits"]) == 10
    r = client.get("/api/boosters/tst-nothing")
    assert r.status_code == 404 and r.get_json() == {"error": "No such pack"}
    # Someone who says they live in the US gets US dollars and no store.
    region.save({"country": "US", "city": "Boston"})
    d = client.get("/api/boosters?refresh=1").get_json()
    assert d["currency"] == "USD" and d["store"] is None and d["packs"][0]["hits"][0]["price"] == 400.00
    assert len(web.calls) == 5                      # Refresh with nothing old: nothing is fetched


def test_opening_the_page_starts_the_fetching_in_the_background(client, boosters, web):
    gate = threading.Event()
    web.seen = lambda name: gate.wait(10)            # the internet is slow
    d = client.get("/api/boosters").get_json()       # the page gets its answer anyway
    assert d["packs"] == [] and d["building"]["step"] in ("start", "catalogue")
    assert client.get("/api/boosters").get_json()["building"]      # a second look starts no second worker
    gate.set()
    for _ in range(500):
        if not boosters.busy:
            break
        time.sleep(0.02)
    d = client.get("/api/boosters").get_json()
    assert d["building"] is None and len(d["packs"]) == 3 and all(p["ready"] for p in d["packs"])
    assert by_key(d)["tst-collector"]["store"]["price"] == 70.00     # Montreal by default: the store was asked
    assert web.calls == ["SetList", "TST", "SPG", "OLD", "AllPricesToday"]


def test_something_unexpected_never_leaves_the_page_working(boosters, web, clock):
    def broken():
        raise RuntimeError("a bug")
    boosters._do_packs = broken
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    assert d["building"] is None and boosters.busy is False and d["errors"] == {"numbers": "Couldn't read what the site sent"}
    boosters.refresh(wait=True)
    assert web.calls == ["SetList"]                  # and it isn't tried again on every look
    del boosters._do_packs
    clock.now += 16 * 60
    boosters.refresh(wait=True)
    d = boosters.snapshot(place("US"))
    assert d["errors"] == {} and all(p["ready"] for p in d["packs"])


def test_an_offline_sorter_shows_the_saved_numbers(db, boosters, web):  # noqa: F811
    boosters.refresh(wait=True)
    sortr = create_app(Scanner(db, None, source=None))
    assert sortr.extensions["boosters"].online is False   # no live prices: nothing is fetched here either
    del web.calls[:]
    d = sortr.test_client().get("/api/boosters?refresh=1").get_json()
    assert d["online"] is False and web.calls == [] and all(p["ready"] for p in d["packs"])


def test_page_follows_the_shared_layout(client):
    html = client.get("/boosters").get_data(as_text=True)
    assert 'src="/static/shell.js?v=' in html and 'src="/static/look.js?v=' in html
    assert html.count('class="brand"') == 1
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    used = set(re.findall(r'\$\("([A-Za-z]+)"\)', (WEB / "boosters.js").read_text(encoding="utf-8")))
    assert len(used) > 10 and used <= set(ids)      # every element the script reaches for is on the page


def test_the_page_is_a_short_list_that_opens_pack_by_pack():
    """Each pack is one row until it is opened. Opening them all is kept on the device it was
    asked on, so a phone doesn't get the long page a computer asked for."""
    js = (WEB / "boosters.js").read_text(encoding="utf-8")
    assert "data-fold" not in js   # style.css hides all but the title of a data-fold panel: every row was blank
    assert "data-pack=" in js and 'aria-expanded="false"' in js and 'aria-expanded="true"' in js
    kept = re.search(r"const DEVICE_ONLY = /(.+)/;", (WEB / "prefs.js").read_text(encoding="utf-8"))
    assert kept and re.match(kept.group(1), "mtg-boosters-cards")
    assert not re.match(kept.group(1), "mtg-boosters-sort")     # the way to sort still follows the account


def test_every_pack_open_stays_light_enough_for_a_phone():
    """An iPhone closed the page again and again with every pack's cards showing: each card's badge
    blurred what's behind it and every pack was drawn at once, over 1 GB of graphics memory."""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "boosters.css").read_text(encoding="utf-8"), flags=re.S)
    assert "backdrop-filter" not in css
    rules = {m[1].strip(): m[2] for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)}
    assert "content-visibility: auto" in rules[".pack:not(.folded)"]     # out of sight, not drawn
    assert "animation: none" in rules[".pack-list > .pack"]               # no layer a pack while it opens


def test_a_page_the_phone_closed_opens_folded_the_next_time():
    js = (WEB / "boosters.js").read_text(encoding="utf-8")
    code = js[js.index("  let showCards = "):js.index("  const flipped")]
    run = """
      const kept = new Map(Object.entries(JSON.parse(process.argv[1]))), timers = [], on = {};
      const localStorage = { removeItem: k => kept.delete(k) };
      const saved = k => kept.get(k) || "", save = (k, v) => kept.set(k, v), CARDS = "mtg-boosters-cards";
      const setTimeout = f => timers.push(f), clearTimeout = () => {}, addEventListener = (n, f) => { on[n] = f; };
      const document = { hidden: false, addEventListener };
    """ + code + """
      const start = [showCards, kept.get(OPENING) || ""]; timers.forEach(f => f());
      console.log(JSON.stringify([...start, kept.get(OPENING) || "", kept.get(CARDS) || ""]));
    """
    def visit(**kept):
        out = subprocess.run(["node", "-e", run, json.dumps({k.replace("_", "-"): v for k, v in kept.items()})], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)
    assert visit() == [False, "", "", ""]
    assert visit(mtg_boosters_cards="all") == [True, "1", "", "all"]                      # opened fine: the mark goes
    assert visit(mtg_boosters_cards="all", boosters_opening="1") == [False, "", "", ""]   # it never got that far last time


def test_members_see_it_in_their_own_money(app, tmp_path, web, store):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    b = app.extensions["boosters"] = Boosters(online=True, fetch_gz=web.gz, download=web.download, shop=store, pause=0)
    b.refresh(store=True, wait=True)
    assert sam.post("/api/place", json={"country": "FR", "city": "Lyon"}).status_code == 200
    mine = nic.get("/api/boosters").get_json()
    theirs = sam.get("/api/boosters?refresh=1").get_json()      # a member may look, and press Refresh
    assert mine["currency"] == "CAD" and mine["store"] and "store" in mine["packs"][0]
    assert theirs["currency"] == "EUR" and theirs["store"] is None and "store" not in theirs["packs"][0]
    assert sam.get("/boosters").status_code == 200 and sam.get("/api/boosters/tst-collector").status_code == 200
    assert device(app).get("/api/boosters").status_code == 401   # not logged in: nothing
