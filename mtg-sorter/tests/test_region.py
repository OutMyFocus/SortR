"""Where each account is (mtgscanner/region.py): its money, where its prices come from, and
traders close by first. Always the exact printing's price, whatever the country."""

import json

import pytest

from mtgscanner import accounts, config, exact, exchange, region
from mtgscanner.database import Card
from mtgscanner.sorting import card_price
from mtgscanner.vault_prices import VaultPrices, printing_key
from test_accounts import app, device, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401

CARD = Card("abc", "Sol Ring", "c21", "Commander 2021", "263", "uncommon", "", 2.00, 8.00)


class Live:
    """Today's Scryfall answer for one card: TCGplayer (usd) and Cardmarket (eur) prices."""
    def __init__(self, prices, finishes=None):
        self._prices, self._finishes = prices, finishes

    def prices(self, card_id):
        return self._prices

    def finishes(self, card_id):
        return self._finishes


@pytest.fixture
def rates(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "USD_TO_CAD", 1.40)
    monkeypatch.setattr(exchange, "CAD_PER", {"EUR": 1.50, "GBP": 1.80, "JPY": 0.01})
    return tmp_path


def live_here(country, city=""):
    region.save({"country": country, "city": city})


def test_nobody_picked_anything_is_montreal(rates):
    p = region.load()
    assert p["country"] == "CA" and p["city"] == "Montreal" and p["currency"] == "CAD" and p["montreal"]
    assert not p["chosen"]
    # Montreal works exactly as before: the store price of this printing, then Scryfall x the rate.
    vault = VaultPrices({"prices": {}, "by_printing": {}})
    assert card_price(CARD, False, vault) == (2.80, "Scryfall US price × 1.40")


def test_canada_keeps_the_store_price_of_the_exact_printing(rates):
    live_here("CA", "Toronto")
    vault = VaultPrices({"rules": exact.RULES,
                         "printings": {printing_key("Sol Ring", "c21", "263", False): [3.25, 1, "Face to Face Games"]}})
    price, how = card_price(CARD, False, vault)
    assert price == 3.25 and "Face to Face Games" in how
    assert not region.load()["montreal"] and region.load()["currency"] == "CAD"


def test_united_states_gets_tcgplayer_in_us_dollars(rates):
    live_here("US", "Seattle")
    vault = VaultPrices({"prices": {"Sol Ring": {"f2f": [99.0, 1, 99.0]}}})   # Canadian stores are not asked
    assert card_price(CARD, False, vault) == (2.00, "TCGplayer US price")
    assert card_price(CARD, True, vault, Live({"usd": "1.10", "usd_foil": "7.50", "eur": "1.00"})) == \
        (7.50, "TCGplayer today US price")


def test_europe_gets_cardmarket_in_its_own_money(rates):
    live_here("FR", "Lyon")
    today = Live({"usd": "2.00", "usd_foil": "8.00", "eur": "1.20", "eur_foil": "6.00"})
    assert card_price(CARD, False, None, today) == (1.20, "Cardmarket price")
    assert card_price(CARD, True, None, today) == (6.00, "Cardmarket price")
    live_here("GB", "Leeds")      # pounds: 1.20 EUR x 1.50 / 1.80
    price, how = card_price(CARD, False, None, today)
    assert price == 1.00 and how.startswith("Cardmarket price ×")
    # Cardmarket has no price for this finish: TCGplayer's for that same finish, never another finish's.
    live_here("DE")
    price, how = card_price(CARD, True, None, Live({"usd": "2.00", "usd_foil": "8.00", "eur": "1.20"}))
    assert price == round(8.00 * 1.40 / 1.50, 2) and how.startswith("Scryfall today US price")


def test_never_another_finish_or_printing(rates):
    live_here("DE")
    # Only a non-foil Cardmarket price: a foil copy isn't priced with it.
    assert card_price(Card("x", "X", "s", "S", "1", "", "", None, None), True, None, Live({"eur": "5.00"})) == (None, "")
    # A foil-only printing scanned without Foil gets the foil price (the only finish it comes in).
    price, how = card_price(CARD, False, None, Live({"eur_foil": "4.00"}, ["foil"]))
    assert price == 4.00 and "only finish" in how


def test_elsewhere_gets_scryfall_in_local_money(rates):
    live_here("JP", "Osaka")
    assert card_price(CARD, False) == (280.0, "Scryfall US price × 140.00")
    live_here("AR")        # a currency with no daily rate: US dollars
    assert region.load()["currency"] == "USD" and card_price(CARD, False) == (2.00, "Scryfall US price")


def test_bad_places_are_refused(rates):
    with pytest.raises(ValueError):
        region.save({"country": "ZZ"})
    with pytest.raises(ValueError):
        region.save({})
    assert region.save({"country": "ca", "city": "  Montréal  "})["montreal"]
    assert len(region.save({"country": "US", "city": "x" * 500})["city"]) == region.MAX_CITY


def test_other_currencies_come_from_the_bank_of_canada(tmp_path, monkeypatch):
    monkeypatch.setattr(exchange, "ALL_CACHE", tmp_path / "fx_rates.json")
    monkeypatch.setattr(exchange, "CAD_PER", dict(exchange.DEFAULT_CAD_PER))
    answer = {"observations": [{"d": "2019-12-31", "FXVNDCAD": {"v": "0.000056"}},
                               {"d": "2026-12-11", "FXEURCAD": {"v": "1.6000"}, "FXGBPCAD": {"v": "1.9000"},
                                "FXUSDCAD": {"v": "1.4371"}}]}
    calls = []

    class Reply:
        def json(self):
            return answer

    def get(url, **kw):
        calls.append(url)
        return Reply()
    monkeypatch.setattr(exchange.requests, "get", get)
    rates = exchange.load_all()
    assert rates["EUR"] == 1.60 and rates["GBP"] == 1.90 and "USD" not in rates
    assert json.loads((tmp_path / "fx_rates.json").read_text())["date"] == "2026-12-11"
    exchange.load_all()
    assert len(calls) == 1                                   # a day's rates are kept, not asked again
    assert exchange.convert(10, "EUR", "GBP") == pytest.approx(10 * 1.6 / 1.9)
    assert exchange.convert(10, "EUR", "XYZ") is None


def test_sign_up_settings_and_pages_carry_the_place(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert nic.get("/api/place").get_json()["place"]["city"] == "Montreal"     # Nic never picked: Montreal
    r = sam.post("/api/place", json={"country": "FR", "city": "Lyon"})
    assert r.status_code == 200 and r.get_json()["place"]["currency"] == "EUR"
    assert sam.post("/api/place", json={"country": "nowhere"}).status_code == 400
    assert json.loads((tmp_path / "users" / "sam" / "place.json").read_text()) == {"country": "FR", "city": "Lyon"}
    assert nic.get("/api/place").get_json()["place"]["currency"] == "CAD"      # Sam's choice is Sam's
    page = sam.get("/settings").get_data(as_text=True)
    assert 'window.SORTR_PLACE={"country":"FR"' in page and '"currency":"EUR"' in page
    # Someone joining from an invite link says where they are.
    code = nic.post("/api/accounts/invite", json={"role": "member"}).get_json()["code"]
    new = device(app)
    assert new.get("/api/place/countries").status_code == 200                 # before logging in
    r = new.post("/api/join", json={"code": code, "username": "kai", "password": "kai-pass-1",
                                    "place": {"country": "US", "city": "Boston"}})
    assert r.status_code == 200, r.get_json()
    assert region.load("kai")["label"] == "Boston, United States"
    assert new.post("/api/join", json={"code": code, "username": "kai2", "password": "kai-pass-1",
                                       "place": {"country": "??"}}).status_code in (400, 404)


def test_looking_at_a_member_prices_in_your_own_money(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/place", json={"country": "US", "city": "Boston"})
    sam.post("/api/add", json={"id": "id1"})                     # Card 1: Scryfall says US$4.50
    own = sam.get("/api/collection").get_json()["cards"][0]
    assert own["price"] == 4.50
    seen = nic.get("/api/collection", headers={"X-View-Account": "sam"}).get_json()["cards"][0]
    assert seen["price"] == round(4.50 * config.USD_TO_CAD, 2)    # Nic sees it in CAD


def test_trade_matches_put_members_close_by_first(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    accounts.add("lea", "lea-pass-1", "Lea")
    with accounts.acting_as("lea"):
        region.save({"country": "CA", "city": "Montréal"})
    with accounts.acting_as("sam"):
        region.save({"country": "FR", "city": "Lyon"})
    members = nic.get("/api/offers").get_json()["members"]
    assert [m["username"] for m in members] == ["lea", "sam"]
    assert members[0]["near"] == 0 and members[1]["near"] == 3 and members[1]["where"] == "Lyon, France"
    assert offers_near("nic", "lea") == 0 and offers_near("sam", "lea") == 3


def offers_near(a, b):
    from mtgscanner import offers
    return offers.nearness(a, b)
