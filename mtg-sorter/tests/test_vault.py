"""Commander Vault inside the sorter: the card database, the Canadian price check, imports,
sources, the trade binder and the games log."""

import csv
import gzip
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import requests

from app import Scanner, create_app
from mtgscanner import ca_prices, carddb, config, exact, play, vault
from mtgscanner.collection import COLUMNS, ensure_columns
from mtgscanner.live import Live
from mtgscanner.sorting import card_price
from mtgscanner.vault_prices import VaultPrices
from test_exact import Stores, item
from test_library import fake_fetch, scryfall_card
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "VAULT_PRICES", tmp_path / "vault_prices.json")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    return tmp_path


def make(db, live=None):  # noqa: F811
    scanner = Scanner(db, None, source=None, live=live)
    return scanner, create_app(scanner).test_client()


def rows():
    with config.COLLECTION_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# --- The Commander card database -----------------------------------------------------------

def oracle(name, **extra):
    return {"name": name, "cmc": 2, "type_line": "Creature — Elf", "oracle_text": "Draw a card.", "mana_cost": "{1}{G}",
            "color_identity": ["G"], "rarity": "rare", "legalities": {"commander": "legal"}, "layout": "normal",
            "power": "2", "toughness": "1", "edhrec_rank": 5} | extra


def test_card_rows_keep_what_the_builder_needs():
    row = carddb.card_row(oracle("Elf", game_changer=True))
    assert row == {"n": "Elf", "m": "{1}{G}", "v": 2, "t": "Creature — Elf", "o": "Draw a card.", "ci": "G", "r": "r",
                   "pt": "2/1", "gc": 1, "e": 5, "lg": "c"}
    banned = carddb.card_row(oracle("Banned", legalities={"commander": "banned", "modern": "legal",
                                                          "vintage": "restricted", "legacy": "banned"}))
    assert banned["b"] == 1 and banned["lg"] == "mv" and banned["bn"] == "lc"
    two = carddb.card_row(oracle("A // B", id="ab-1", card_faces=[{"image_uris": {}}, {"image_uris": {}}]))
    assert two["i"] == "ab-1" and two["f"] == 1          # its picture, and one of the back
    assert carddb.card_row(oracle("Not legal", legalities={"commander": "not_legal"})) is None
    assert carddb.card_row(oracle("Token", layout="token")) is None
    faces = carddb.card_row({"name": "A // B", "cmc": 3, "type_line": "Creature // Land", "color_identity": ["U"],
                             "rarity": "mythic", "legalities": {"commander": "legal"},
                             "card_faces": [{"name": "A", "mana_cost": "{2}{U}", "type_line": "Creature", "oracle_text": "Fly.",
                                             "power": "3", "toughness": "3"}, {"name": "B", "type_line": "Land"}]})
    assert faces["m"] == "{2}{U}" and faces["pt"] == "3/3" and "A {2}{U}" in faces["o"]


def test_build_and_serve_the_card_database(db, tmp_path):  # noqa: F811
    src = tmp_path / "oracle.jsonl.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        for i in range(1100):
            f.write(json.dumps(oracle(f"Card {i:04}")) + "\n")
        f.write(json.dumps(oracle("Nope", legalities={})) + "\n")
    assert carddb.build(src) == 1100
    assert carddb.info()["cards"] == 1100
    _, client = make(db)
    res = client.get("/api/carddb", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200 and res.headers["Content-Encoding"] == "gzip"
    data = json.loads(gzip.decompress(res.data))
    assert data["n"] == 1100 and data["cards"][0]["n"] == "Card 0000"
    assert json.loads(client.get("/api/carddb").data)["n"] == 1100


def test_a_tiny_download_never_replaces_the_database(tmp_path):
    src = tmp_path / "oracle.jsonl.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        f.write(json.dumps(oracle("Only one")) + "\n")
    with pytest.raises(RuntimeError):
        carddb.build(src)
    assert not carddb.db_file().exists()


# --- The Canadian price check --------------------------------------------------------------------

def shop_for(products: dict, variants: dict):
    """A Shop whose stores answer from these dicts: host -> search results, handle -> variants.
    A store in `products` says "no such product" (404) for a page it doesn't have; a store
    that isn't in `products` doesn't answer at all."""
    def get(url):
        for handle, vs in variants.items():
            if f"/products/{handle}.js" in url:
                return {"variants": vs}
        for host, found in products.items():
            if url.startswith(host) and "/search/suggest.json" in url:
                return {"resources": {"results": {"products": found}}}
            if url.startswith(host) and "/products/" in url:
                raise requests.HTTPError("404", response=SimpleNamespace(status_code=404, headers={}))
        raise ConnectionError(url)
    return ca_prices.Shop(get=get, pause=0)


F2F, MYTH, HOB, CB, UDC = (ca_prices.STORES[k][1] for k in ("f2f", "myth", "hob", "cb", "udc"))


def test_store_price_picks_near_mint_and_skips_other_products():
    shop = shop_for(
        {F2F: [{"title": "Sol Ring [Commander 2021]", "handle": "sr-c21", "price_min": "2.00"},
               {"title": "Sol Ring [Commander 2021] [Foil]", "handle": "sr-foil", "price_min": "9.00"},
               {"title": "Sol Ring (Oversized) [Promo]", "handle": "big", "price_min": "1.00"},
               {"title": "Sol Ring Token", "handle": "tok", "price_min": "0.10"}]},
        {"sr-c21": [{"title": "NM", "price": 249, "available": False}, {"title": "Near Mint", "price": 299, "available": True},
                    {"title": "Lightly Played", "price": 150, "available": True}],
         "sr-foil": [{"title": "NM", "price": 999, "available": True}],
         "big": [{"title": "NM", "price": 100, "available": True}]})
    assert ca_prices.store_price(shop, "f2f", "Sol Ring") == [2.99, 1, 9.99]   # in stock beats a cheaper sold-out copy
    assert ca_prices.store_price(shop, "f2f", "Mana Crypt") is None


def test_check_saves_prices_and_keeps_last_week_for_trends():
    ca_prices.save({"prices": {"Sol Ring": {"f2f": [1.5, 1, None]}, "Gone Card": {"myth": [4.0, 1, None]}}})
    shop = shop_for({F2F: [{"title": "Sol Ring [C21]", "handle": "sr", "price_min": "2"}], MYTH: []},
                    {"sr": [{"title": "NM", "price": 299, "available": True}]})
    data = ca_prices.check(["Sol Ring", "Gone Card"], [], shop=shop, workers=1)
    assert data["prices"]["Sol Ring"] == {"f2f": [2.99, 1, None]}
    assert data["prices"]["Gone Card"] == {"myth": [4.0, 1, None]}   # not answered this week: kept
    assert data["prev"] == {"Sol Ring": 1.5, "Gone Card": 4.0}
    assert json.loads(config.VAULT_PRICES.read_text())["checked"]
    # A card that isn't in the collection or any list any more loses its old price: it
    # would never be checked again, and would still be shown as this week's.
    data = ca_prices.check(["Sol Ring"], [], shop=shop, workers=1)
    assert list(data["prices"]) == ["Sol Ring"] and list(data["prev"]) == ["Sol Ring"]


def test_main_price_is_face_to_face_first():
    assert ca_prices.main_price({"f2f": [3.0, 0, None], "401": [1.0, 1, None]}) == 3.0
    assert ca_prices.main_price({"401": [2.0, 0, None], "hob": [2.5, 1, None]}) == 2.5


def test_wanted_names_and_every_printing():
    collection = [{"Name": "Sol Ring", "Set code": "C21", "Collector number": "263", "Foil": "normal", "Price CAD": "3.00"},
                  {"Name": "Island", "Set code": "FDN", "Collector number": "1", "Foil": "foil"},
                  {"Name": "Bulk", "Set code": "FDN", "Collector number": "9", "Foil": "normal", "Price CAD": "0.10"}]
    names, keys = ca_prices.wanted(collection, ["Arcane Signet", "Forest"], ["Mana Crypt"], ["Bulk"])
    assert names == ["Arcane Signet", "Bulk", "Mana Crypt", "Sol Ring"]
    # Every printing you own (basic lands too), the most valuable first.
    assert keys == ["Sol Ring|C21|263|0", "Bulk|FDN|9|0", "Island|FDN|1|1"]
    # Tokens are left out (TFRA goes with FRA), sets of real cards that start with a T are not.
    assert ca_prices.wanted([{"Name": "Urborg", "Set code": "TSR", "Collector number": "287"},
                             {"Name": "Map", "Set code": "TFRA", "Collector number": "14"}], [], [], [])[1] == ["Urborg|TSR|287|0"]
    assert ca_prices.set_names([{"Set code": "sld", "Set name": "Secret Lair Drop"}]) == {"SLD": "Secret Lair Drop"}


def test_weekly_printing_price_is_that_exact_printing():
    shop = shop_for(
        {F2F: [{"title": "Krenko, Mob Boss [335] [Retro Frame] [Ravnica Remastered] [Foil]", "handle": "rvr"},
               {"title": "Krenko, Mob Boss [2407] [Borderless] [Goblin Storm] [Secret Lair Drop] [Foil]", "handle": "sld"},
               {"title": "Sol Ring [263] [Commander Legends] [Non-Foil]", "handle": "cmr"}],
         CB: [], UDC: [], HOB: []},
        {"rvr": [{"title": "NM", "price": 1499, "available": True}],
         "sld": [{"title": "NM", "price": 7999, "available": True}],
         "cmr": [{"title": "NM", "price": 199, "available": True}]})
    assert ca_prices.printing_price(shop, "Krenko, Mob Boss|SLD|2407|1", "Secret Lair Drop") == [79.99, 1, "Face to Face Games"]
    assert ca_prices.printing_price(shop, "Krenko, Mob Boss|SLD|2407|0", "Secret Lair Drop") is None   # no non-foil
    # The same collector number in another set is another card.
    assert ca_prices.printing_price(shop, "Sol Ring|C21|263|0", "Commander 2021") is None


def test_a_printing_is_priced_at_the_first_store_that_lists_it():
    """Face to Face Games, then the other Montreal stores, then Hobbiesville."""
    lotr = "The Lord of the Rings: Tales of Middle-Earth Commander"
    hobbiesville = item("Saruman, the White Hand (LTC-8)", ("NM", "MTG-LTC-008-1234-1", 1.10, True))
    stores = Stores(
        f2f=[item("Saruman, the White Hand [91] [Extended Art] [Tales of Middle-earth Commander] [Non-Foil]",
                  ("NM", "SIN-MTG-LTC-91-ENG-NM-NF", 6.99, True))],
        cb=[item(f"Saruman, the White Hand [{lotr}]", ("Near Mint", "LTC-8-EN-NF-1", 1.00, False))],
        udc=[item("Saruman, the White Hand [LTC - 8]", ("Near Mint / English / Normal", "1", 1.25, True), vendor=lotr)],
        hob=[hobbiesville])
    shop, key, set_name = stores.shop(), "Saruman, the White Hand|LTC|8|0", "Tales of Middle-earth Commander"
    assert ca_prices.printing_price(shop, key.replace("|8|", "|91|"), set_name) == [6.99, 1, "Face to Face Games"]
    assert ca_prices.printing_price(shop, key, set_name) == [1.0, 0, "Card Brawlers"]       # sold out there: still its price
    stores.catalogues[CB].clear()
    assert ca_prices.printing_price(shop, key, set_name) == [1.25, 1, "L'Univers de la Carte"]
    stores.catalogues[UDC].clear()
    assert ca_prices.printing_price(shop, key, set_name) == [1.1, 1, "Hobbiesville"]
    stores.catalogues[HOB].clear()
    assert ca_prices.printing_price(shop, key, set_name) is None
    # A store in the middle didn't answer: "no store lists it" can't be said...
    stores.down.add(CB)
    assert ca_prices.printing_price(shop, key, set_name) is ca_prices.FAILED
    stores.catalogues[HOB].append(hobbiesville)
    assert ca_prices.printing_price(shop, key, set_name) == [1.1, 1, "Hobbiesville"]        # ... but a later store's price can
    # Face to Face Games didn't answer: its price comes first, so nothing is said at all.
    stores.down.add(F2F)
    assert ca_prices.printing_price(shop, key, set_name) is ca_prices.FAILED


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def test_check_keeps_only_what_the_stores_still_say():
    def listing(name, number, dollars):
        return item(f"{name} [{number}] [Test Set] [Non-Foil]", ("NM", f"SIN-MTG-TST-{number}-ENG-NM-NF", dollars, True))
    stores = Stores(f2f=[listing("Found", 1, 2.50), listing("Unread", 2, 9.99), listing("Stale", 3, 9.99)], cb=[], udc=[], hob=[])
    stores.broken |= {"unread-2-test-set-non-foil", "stale-3-test-set-non-foil"}      # two pages that don't load this week
    ca_prices.save({"rules": exact.RULES, "prices": {}, "printings": {
        "Found|TST|1|0": [1.0, 1, "Face to Face Games", days_ago(7)],
        "Unread|TST|2|0": [5.0, 1, "Face to Face Games", days_ago(7)],
        "Stale|TST|3|0": [6.0, 1, "Face to Face Games", days_ago(ca_prices.KEEP_DAYS + 7)],
        "Unlisted|TST|4|0": [7.0, 1, "Face to Face Games", days_ago(7)],
        "Sold|TST|5|0": [8.0, 1, "Face to Face Games", days_ago(7)],
        "Undated|TST|6|0": [9.0, 1, "Face to Face Games"]}})
    keys = ["Found|TST|1|0", "Unread|TST|2|0", "Stale|TST|3|0", "Unlisted|TST|4|0", "Undated|TST|6|0"]
    data = ca_prices.check([], keys, shop=stores.shop(), workers=1, sets={"TST": "Test Set"})
    assert data["printings"] == {
        "Found|TST|1|0": [2.5, 1, "Face to Face Games", days_ago(0)],     # found again: today's price and date
        "Unread|TST|2|0": [5.0, 1, "Face to Face Games", days_ago(7)]}    # didn't load: last week's stays for now
    # Gone: the price that hasn't been confirmed for weeks, the printing no store lists any
    # more, and the card that left the collection (it wasn't asked for).
    assert data["rules"] == exact.RULES and ca_prices.printings_of(ca_prices.load()) == data["printings"]


def test_a_price_found_between_checks_is_remembered():
    row, key = [5, True, "Face to Face Games"], "Sol Ring|C21|263|0"
    assert not ca_prices.remember(key, row)              # no price file yet
    ca_prices.save({"prices": {"Sol Ring": {}}, "printings": {}})
    assert not ca_prices.remember(key, row)              # ... or one still waiting for a check under today's rules
    ca_prices.save({"rules": exact.RULES, "prices": {"Sol Ring": {}}, "printings": {}})
    assert ca_prices.remember(key, row)
    assert ca_prices.load()["printings"] == {key: [5.0, 1, "Face to Face Games", days_ago(0)]}
    assert ca_prices.remember(key, None) and ca_prices.load()["printings"] == {}      # the store stopped listing it
    assert not ca_prices.remember(key, None)
    # One found while the weekly check runs isn't lost when the check saves.
    stores = Stores(f2f=[], cb=[], udc=[], hob=[])
    shop = stores.shop()
    shop._get = lambda url: ca_prices.remember(key, row) and stores(url)
    data = ca_prices.check([], ["Mana Crypt|2XM|270|0"], shop=shop, workers=1)
    assert data["printings"] == {key: [5.0, 1, "Face to Face Games", days_ago(0)]}


def test_prices_found_with_older_rules_are_not_used(db):  # noqa: F811
    """After an update that made the matching stricter, a saved price could be another
    printing's: it isn't shown, and the price check runs again."""
    saved = {"date": "Nov 1, 2026", "checked": date.today().isoformat() + "T08:00:00",
             "prices": {"Card 1": {"f2f": [9.0, 1, None]}}, "printings": {"Card 1|TST|1|0": [99.0, 1, "Face to Face Games"]}}
    ca_prices.save(saved)
    scanner, client = make(db)
    scanner.vault = VaultPrices.load(config.VAULT_PRICES)
    card = db.find_card("id1")
    assert card_price(card, False, scanner.vault) == (round(4.5 * config.USD_TO_CAD, 2), f"Scryfall US price × {config.USD_TO_CAD:.2f}")
    assert client.get("/api/vault/prices").get_json()["printings"] == {}
    assert client.get("/api/vault").get_json()["prices"]["printings"] == 0
    (config.DATA_DIR / "carddb.json").write_text("{}")
    assert vault.Weekly(scanner).due() == "prices"
    ca_prices.save(saved | {"rules": exact.RULES})          # the check ran
    vault.reload_prices(scanner)
    assert card_price(card, False, scanner.vault) == (99.0, "Face to Face Games, this printing")
    assert client.get("/api/vault").get_json()["prices"]["printings"] == 1 and vault.Weekly(scanner).due() is None


def test_new_prices_reach_every_scanner(db):  # noqa: F811
    """Each phone scans with its own Scanner, which shares the first one's price object."""
    ca_prices.save({"rules": exact.RULES, "date": "Nov 1, 2026", "prices": {"Card 1": {}}, "printings": {}})
    scanner, _ = make(db)
    scanner.vault = phone = VaultPrices.load(config.VAULT_PRICES)
    ca_prices.save({"rules": exact.RULES, "date": "Nov 8, 2026", "prices": {"Card 1": {}},
                    "printings": {"Card 1|TST|1|0": [7.0, 1, "Face to Face Games", days_ago(0)]}})
    vault.reload_prices(scanner)
    assert scanner.vault is phone and phone.date == "Nov 8, 2026"
    assert phone.price(db.find_card("id1"), False) == (7.0, "Face to Face Games, this printing")
    scanner.vault = None                                     # no prices yet: the first ones are simply loaded
    vault.reload_prices(scanner)
    assert scanner.vault.date == "Nov 8, 2026"


def test_scryfall_prices_are_fetched_again_for_the_whole_collection(db):  # noqa: F811
    ids = [f"{i}1111111-2222-3333-4444-555555555555" for i in range(3)]
    asked = []
    live = Live(fake_fetch({"/cards/collection": lambda body: {"data": [
        scryfall_card(i["id"], "Card", usd="9.00") for i in body["identifiers"]]}}, asked))
    scanner, _ = make(db, live)
    with config.COLLECTION_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for card_id in ids[:2] + ids[:1] + ["", "not-a-scryfall-id"]:
            w.writerow({"Name": "Card", "Quantity": "1", "Scryfall ID": card_id})
    assert vault.Weekly(scanner).refresh_scryfall() == 2
    assert [i["id"] for i in asked[0][1]["identifiers"]] == ids[:2] and len(asked) == 1
    assert live.prices(ids[0])["usd"] == "9.00" and live.prices(ids[2]) is None
    scanner.live = None
    assert vault.Weekly(scanner).refresh_scryfall() == 0     # offline: nothing to fetch


def test_scryfall_prices_that_stopped_part_way_are_finished_at_the_next_round(db):  # noqa: F811
    scanner, _ = make(db)
    weekly, rounds = vault.Weekly(scanner), []

    def refresh():
        rounds.append(len(rounds) + 1)
        if len(rounds) == 1:
            raise RuntimeError("Stopped after 75 of 150 cards: Scryfall didn't answer for the rest")
        return 75
    weekly.refresh_scryfall = refresh
    weekly._tell_deals = weekly._snapshot_now = lambda: None
    with pytest.raises(RuntimeError):
        weekly._scryfall_round()
    weekly._scryfall_round()         # the next round, an hour later: the rest is fetched, not half a day later
    assert rounds == [1, 2]
    weekly._scryfall_round()         # all there now: not asked again before its time
    assert rounds == [1, 2]


def test_scryfall_that_answered_for_no_card_is_asked_again_at_the_next_round(db):  # noqa: F811
    ids = [f"{i}1111111-2222-3333-4444-555555555555" for i in range(2)]
    asked, answers = [], {}
    live = Live(fake_fetch(answers, asked))          # Scryfall is away: every request fails
    live.sleep = lambda seconds: None
    scanner, _ = make(db, live)
    with config.COLLECTION_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for card_id in ids:
            w.writerow({"Name": "Card", "Quantity": "1", "Scryfall ID": card_id})
    weekly = vault.Weekly(scanner)
    weekly._tell_deals = weekly._snapshot_now = lambda: None
    weekly._scryfall_round()
    assert asked and not live.cached_count()
    assert "scryfall_checked_at" not in vault._read(vault.status_file(), {})     # nothing was checked: not noted as done
    answers["/cards/collection"] = lambda body: {"data": [scryfall_card(i["id"], "Card", usd="9.00")
                                                          for i in body["identifiers"]]}
    before = len(asked)
    weekly._scryfall_round()         # the next round, an hour later: it answers now
    assert len(asked) == before + 1 and live.cached_count() == 2
    assert vault._read(vault.status_file(), {}).get("scryfall_checked") == "2 cards"


def test_the_card_under_a_number_without_its_star():
    """Scryfall's 155★ is a card of its own: what 155 is tells the stores' products apart."""
    def card(url):
        if url.endswith("/cards/40k/155"):
            return {"id": "x", "finishes": ["nonfoil", "foil"]}
        if url.endswith("/cards/8ed/999"):
            raise requests.HTTPError("404", response=SimpleNamespace(status_code=404, headers={}))
        raise ConnectionError(url)
    calls = []
    live = Live(lambda url: calls.append(url) or card(url))
    live.sleep = lambda s: None
    assert live.finishes_at("40K", "155") == ("nonfoil", "foil")
    assert live.finishes_at("40k", "155") == ("nonfoil", "foil") and len(calls) == 1      # kept
    assert live.finishes_at("8ED", "999") == ()            # Scryfall has no such card
    assert live.finishes_at("8ED", "294") is None          # Scryfall didn't answer: not known
    scanner = SimpleNamespace(live=live)
    assert vault.Weekly(scanner)._stars(["A|40K|155★|1", "B|40K|12|0", "C|8ED|294★|1"]) == {
        "A|40K|155★|1": ("nonfoil", "foil"), "C|8ED|294★|1": None}


def test_a_page_the_store_refuses_is_not_a_missing_page():
    def get(url):
        code = 403 if "refused" in url else 404
        raise requests.HTTPError(str(code), response=SimpleNamespace(status_code=code, headers={}))
    shop = ca_prices.Shop(get=get, pause=0)
    assert shop.page(F2F, "gone") == {}                  # the store says there's no such product
    assert shop.page(F2F, "refused") is None             # the store wouldn't say
    assert shop.search(F2F, "Sol Ring") is None


# --- Sources: ManaBox CSVs ---------------------------------------------------------------------------

MANABOX = """Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID,Purchase price,Misprint,Altered,Condition,Language,Purchase price currency
Sol Ring,C21,Commander 2021,263,normal,uncommon,2,1,abc,1.50,false,false,near_mint,en,CAD
"Ajani, Caller of the Pride",M13,Magic 2013,1,foil,mythic,1,2,def,4.00,false,false,light_played,ja,USD
"""


def test_manabox_csv_becomes_its_own_source(db):  # noqa: F811
    _, client = make(db)
    preview = client.post("/api/sources/manabox", json={"csv": MANABOX, "preview": True}).get_json()
    assert (preview["cards"], preview["rows"]) == (3, 2)
    assert not config.COLLECTION_CSV.exists()
    js = client.post("/api/sources/manabox", json={"csv": MANABOX, "name": "New pulls"}).get_json()
    assert js["source"] == "New pulls" and js["cards"] == 3
    got = rows()
    assert [(r["Name"], r["Quantity"], r["Foil"], r["Source"]) for r in got] == [
        ("Sol Ring", "2", "normal", "New pulls"), ("Ajani, Caller of the Pride", "1", "foil", "New pulls")]
    assert got[0]["Price CAD"] == "1.50" and got[1]["Price CAD"] == ""    # a USD purchase price isn't used
    assert got[0]["Purchase price"] == "1.50" and got[1]["Purchase price"] == ""
    assert (got[0]["Condition"], got[0]["Language"]) == ("", "")          # near mint, English: left blank
    assert (got[1]["Condition"], got[1]["Language"]) == ("LP", "JA")
    again = client.post("/api/sources/manabox", json={"csv": MANABOX, "name": "New pulls"}).get_json()
    assert again["source"] == "New pulls (2)"
    names = [s["name"] for s in client.get("/api/sources").get_json()["sources"]]
    assert names == ["New pulls", "New pulls (2)"]
    res = client.post("/api/sources/remove", json={"name": "New pulls"}).get_json()
    assert res["removed"] == 2 and [s["name"] for s in res["sources"]] == ["New pulls (2)"]
    assert client.post("/api/sources/manabox", json={"csv": "a,b\n1,2"}).status_code == 400


def test_imports_are_filled_in_from_scryfall(db):  # noqa: F811
    found = {"id": "11111111-2222-3333-4444-555555555555", "name": "Sol Ring", "set": "c21", "set_name": "Commander 2021",
             "collector_number": "263", "rarity": "uncommon", "colors": [], "prices": {"usd": "1.00"}}
    live = Live(fetch=fake_fetch({"/cards/collection": {"data": [found]}}))
    scanner, client = make(db, live)
    client.post("/api/sources/manabox", json={"csv": MANABOX.splitlines()[0] + "\n" + MANABOX.splitlines()[1], "name": "x"})
    r = rows()[0]
    assert (r["Scryfall ID"], r["Set name"], r["Rarity"]) == (found["id"], "Commander 2021", "uncommon")
    assert scanner.matcher.find_card(found["id"]).name == "Sol Ring"     # remembered, so it has a picture


def test_old_csv_gets_the_source_column_without_losing_cards(db):  # noqa: F811
    old = COLUMNS[:-1]
    with config.COLLECTION_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(old)
        w.writerow(["Card 1", 1, "TST", "Test Set", "1", "normal", "rare", "id1", "4.50", "x", "Bin 2", "2026-10-01T10:00:00"])
    ensure_columns(config.COLLECTION_CSV)
    with config.COLLECTION_CSV.open(newline="", encoding="utf-8") as f:
        assert next(csv.reader(f)) == COLUMNS
    _, client = make(db)
    client.post("/api/add", json={"id": "id2"})
    got = rows()
    assert [(r["Name"], r["Source"]) for r in got] == [("Card 1", ""), ("Card 2", "")]


def test_undo_takes_back_the_scanned_card_not_an_import(db):  # noqa: F811
    _, client = make(db)
    client.post("/api/add", json={"id": "id1"})
    client.post("/api/sources/manabox", json={"csv": MANABOX, "name": "Pulls"})
    client.post("/api/undo")
    assert [r["Name"] for r in rows()] == ["Sol Ring", "Ajani, Caller of the Pride"]


# --- Bringing in Commander Vault ------------------------------------------------------------------

EXPORT = {
    "commander_vault": 1,
    "collection": [{"id": "mb-1", "name": "ManaBox scan, Oct 8", "added": "2026-10-08T23:01:44Z",
                    "cards": [{"n": "Sol Ring", "q": 2, "set": "C21", "cn": "263", "f": 0, "pr": 1.25},
                              {"n": "Ingris Stingerquill", "q": 1, "set": "FRA", "cn": "419", "f": 1}]},
                   {"id": "precon", "name": "Wretched Ranks precon", "added": "2026-10-08T12:00:00Z",
                    "cards": [{"n": "Ghoulcaller Gisa", "q": 1}]}],
    "decks": [{"id": "wretched", "name": "Wretched Ranks", "commander": "Ghoulcaller Gisa", "proxied": True,
               "guide": "wretched.html", "list": [["Sol Ring", 1], ["Swamp", 30]]}],
    "trades": {"cards": [{"n": "Ingris Stingerquill", "set": "FRA", "cn": "419", "f": 1, "q": 1}],
               "wants": [{"n": "Mana Crypt", "max": 200}]},
    "games": [{"id": "g1", "date": "2026-10-20", "winner": 1, "players": [{"guest": "Sam", "deck": "Doom"}, {"name": "Nic", "deck": "Vito"}]}],
    "prices": {"date": "Nov 1, 2026", "prices": {"Sol Ring": {"f2f": [2.49, 1, 6.0]}},
               "printings": {"Ingris Stingerquill|FRA|419|1": [299.99, 1, "Face to Face Games"]}},
    "guides": {"wretched.html": '<a href="index.html">Back</a> Guide', "../evil.html": "no"},
}


def test_import_everything_from_commander_vault(db):  # noqa: F811
    scanner, client = make(db)
    did = client.post("/api/vault/import", json=EXPORT).get_json()["imported"]
    assert did == {"sources": 2, "cards": 4, "decks": 1, "wishlist": 1, "trade": 1, "games": 1, "prices": 1, "guides": 1}
    got = rows()
    assert [(r["Name"], r["Quantity"], r["Source"], r["Scanned at"]) for r in got] == [
        ("Sol Ring", "2", "ManaBox scan, Oct 8", "2026-10-08T23:01:44"),
        ("Ingris Stingerquill", "1", "ManaBox scan, Oct 8", "2026-10-08T23:01:44"),
        ("Ghoulcaller Gisa", "1", "Wretched Ranks precon", "2026-10-08T12:00:00")]
    assert got[0]["Price CAD"] == "1.25"
    deck = client.get("/api/decks").get_json()["decks"][0]
    assert deck["name"] == "Wretched Ranks" and deck["proxied"] and deck["guide"] == "/guides/wretched.html"
    assert deck["text"].splitlines()[:4] == ["Commander", "1 Ghoulcaller Gisa", "", "Deck"]
    assert "Back" in client.get("/guides/wretched.html").get_data(as_text=True)
    assert 'href="/decks"' in client.get("/guides/wretched.html").get_data(as_text=True)
    assert scanner.vault and scanner.vault.date == "Nov 1, 2026"   # the scanner sorts by these prices right away
    binder = client.get("/api/trades").get_json()
    assert binder["cards"][0]["name"] == "Ingris Stingerquill"
    # The Vault matched printings by its own, older rules: its exact-printing prices aren't
    # used. The price check that's now due looks them up again.
    assert binder["value"] != 299.99 and scanner.vault.by_printing == {}
    (config.DATA_DIR / "carddb.json").write_text("{}")
    assert vault.Weekly(scanner).due() == "prices"
    assert client.get("/api/wishlist").get_json()["items"][0]["target"] == 200
    games = client.get("/api/games").get_json()
    assert games["games"][0]["players"][0]["name"] == "Sam" and games["stats"]["players"][0]["label"] == "Nic"
    # Twice is safe: nothing new comes in.
    again = client.post("/api/vault/import", json=EXPORT).get_json()["imported"]
    assert again["sources"] == again["decks"] == again["games"] == again["trade"] == again["prices"] == 0
    assert len(rows()) == 3
    assert client.post("/api/vault/import", json={"hello": 1}).status_code == 400


def test_vault_prices_endpoint_and_status(db):  # noqa: F811
    _, client = make(db)
    client.post("/api/vault/import", json=EXPORT)
    prices = client.get("/api/vault/prices").get_json()
    assert prices["prices"]["Sol Ring"]["f2f"][0] == 2.49
    st = client.get("/api/vault").get_json()
    assert st["prices"]["cards"] == 1 and st["prices"]["imported"] and st["offline"]
    assert client.post("/api/vault/run", json={"job": "prices"}).status_code == 400   # offline


def test_weekly_jobs_come_due(db):  # noqa: F811
    scanner, _ = make(db)
    weekly = vault.Weekly(scanner)
    assert weekly.due() == "carddb"
    (config.DATA_DIR / "carddb.json").write_text("{}")
    assert weekly.due() == "prices"
    ca_prices.save({"prices": {"Sol Ring": {}}, "checked": "2026-01-01T00:00:00"})
    assert weekly.due() == "prices"      # older than a week
    from datetime import datetime
    fresh = {"prices": {"Sol Ring": {}}, "checked": datetime.now().isoformat(timespec="seconds")}
    ca_prices.save(fresh)
    assert weekly.due() == "prices"      # found with older matching rules: looked up again now
    ca_prices.save(fresh | {"rules": exact.RULES})
    assert weekly.due() is None


# --- Games and the trade binder -------------------------------------------------------------------

def test_games_log_and_win_rates(db):  # noqa: F811
    _, client = make(db)
    for winner in (0, 0, 1):
        js = client.post("/api/games/add", json={"date": "2026-11-01", "turns": "9", "winner": winner,
                                                 "players": [{"name": "Nic", "deck": "Vito"}, {"name": "Sam", "deck": ""}]}).get_json()
    assert len(js["games"]) == 3
    assert js["stats"]["players"][0] == {"label": "Nic", "games": 3, "wins": 2, "fair": .5, "turn_secs": None,
                                         "decks": [{"label": "Vito", "games": 3, "wins": 2}]}
    assert js["stats"]["decks"] == [{"label": "Vito", "games": 3, "wins": 2, "fair": .5, "turn_secs": None}]
    assert client.post("/api/games/add", json={"players": [{"name": "Solo"}]}).status_code == 400
    js = client.post("/api/games/delete", json={"id": js["games"][0]["id"]}).get_json()
    assert len(js["games"]) == 2


def test_trade_binder(db):  # noqa: F811
    _, client = make(db)
    js = client.post("/api/trades/add", json={"name": "Card 1", "set": "tst", "number": "1", "qty": 2, "card_id": "id1"}).get_json()
    assert js["cards"][0]["set"] == "TST" and js["value"] == pytest.approx(2 * js["cards"][0]["price"])
    js = client.post("/api/trades/add", json={"name": "Card 1", "set": "TST", "number": "1"}).get_json()
    assert len(js["cards"]) == 1                      # already in it
    js = client.post("/api/trades/remove", json={"id": js["cards"][0]["key"]}).get_json()
    assert js["cards"] == []
    assert play.load_binder() == []


def test_new_pages_load(db):  # noqa: F811
    _, client = make(db)
    for page, script in (("/cards", "cards.js"), ("/play", "play.js"), ("/decks", "builder.js")):
        html = client.get(page).get_data(as_text=True)
        assert f'src="/static/{script}?v=' in html, page
        assert client.get(f"/static/{script}").status_code == 200
    assert client.get("/api/carddb").status_code == 404     # not built yet: says how to get it


# --- Saves that land together, and the deck check's extra sections -----------------------------

def test_saves_at_the_same_time_lose_nothing():
    import os
    import threading
    from mtgscanner import decks, wishlist
    ids = [decks.save_deck(f"Deck {i}", "1 Sol Ring")["id"] for i in range(8)]
    errors = []

    def work(i):
        try:
            for n in range(5):
                decks.save_deck(f"Deck {i}", f"{n + 1} Sol Ring", ids[i])
                wishlist.add(f"Card {i}-{n}")
        except Exception as e:   # pragma: no cover - the failure we're guarding against
            errors.append(e)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    saved = {d["id"]: d["text"] for d in decks.load_decks()}
    assert set(saved) == set(ids) and set(saved.values()) == {"5 Sol Ring"}
    assert len(wishlist.load_items()) == 40
    assert os.stat(decks.decks_file()).st_mode & 0o777 == 0o644      # backups can still read it
    assert not list(decks.decks_file().parent.glob("*.tmp"))


def test_deck_check_leaves_out_the_maybeboard_and_tokens():
    from mtgscanner import decks
    text = "Commander\n1 Sol Ring\n\nDeck\n2 Mana Vault\n\nMaybeboard\n1 Mana Crypt\n1 Jeweled Lotus\n\nTokens\n1 Treasure"
    r = decks.check(text, [], None)
    assert (r["need"], r["have"], r["missing"], r["cost"]) == (3, 0, 3, 0)
    assert r["unknown"] == ["Sol Ring", "Mana Vault"]                 # not Treasure
    extra = [x for x in r["lines"] if x["extra"]]
    assert [x["asked"] for x in extra] == ["Mana Crypt", "Jeweled Lotus", "Treasure"]
    assert all(x["missing"] == 0 and x["cost"] is None for x in extra)   # never copied or wishlisted


# --- The sorter's Canadian price matches the pages' -------------------------------------------------

def test_sorter_price_is_the_price_the_pages_show():
    from mtgscanner.database import Card
    from mtgscanner.vault_prices import VaultPrices
    card = Card(id="x", name="Odd Card", set_code="", set_name="", collector_number="", rarity="", colors="",
                price_usd=None, price_usd_foil=None)   # a card name without a printing
    for stores in ({"401": [2.0, 0, None], "hob": [2.5, 1, None]},     # cheaper but sold out
                   {"f2f": [0, 1, None], "401": [3.0, 1, None]},       # a $0 Face to Face entry
                   {"f2f": [4.0, 0, None], "401": [1.0, 1, None]},
                   {"401": [2.0, 0, None], "hob": [2.5, 0, None]}):    # all sold out: the cheapest
        got = VaultPrices({"prices": {"Odd Card": stores}}).price(card, False)
        assert got[0] == ca_prices.main_price(stores), stores
    assert VaultPrices({"prices": {"Odd Card": {"401": [2.0, 0, 9.0], "hob": [2.5, 1, 7.0]}}}).price(card, True) == \
        (7.0, "Hobbiesville")
    assert VaultPrices({"prices": {"Odd Card": {"f2f": [0, 0, None]}}}).price(card, False) is None


def test_a_printing_is_never_priced_with_another_printings_price():
    from mtgscanner.database import Card
    from mtgscanner.vault_prices import VaultPrices
    krenko = Card(id="k", name="Krenko, Mob Boss", set_code="sld", set_name="Secret Lair Drop", collector_number="2407",
                  rarity="rare", colors="R", price_usd=None, price_usd_foil=50.8)
    vault = VaultPrices({"prices": {"Krenko, Mob Boss": {"f2f": [4.99, 1, 14.99]}},     # the cheapest printings
                         "printings": {"Krenko, Mob Boss|SLD|2407|1": [79.99, 1, "Face to Face Games"]},
                         "rules": exact.RULES})
    assert vault.price(krenko, True) == (79.99, "Face to Face Games, this printing")
    assert vault.price(krenko, False) is None                 # not the $4.99 Foundations one
    sold_out = VaultPrices({"printings": {"Krenko, Mob Boss|SLD|2407|1": [79.99, 0, "Face to Face Games", "2026-12-01"]},
                            "rules": exact.RULES})
    assert sold_out.price(krenko, True) == (79.99, "Face to Face Games, this printing, sold out there")
    assert VaultPrices({"prices": {"Krenko, Mob Boss": {"f2f": [4.99, 1, 14.99]}}}).price(krenko, True) is None
    from mtgscanner.sorting import card_price
    price, source = card_price(krenko, True, vault)
    assert price == 79.99
    price, source = card_price(krenko, True, VaultPrices({"prices": {"Krenko, Mob Boss": {"f2f": [4.99, 1, 14.99]}}}))
    assert source.startswith("Scryfall") and price == round(50.8 * config.USD_TO_CAD, 2)   # this printing's own price


def test_a_damaged_price_file_falls_back_to_scryfall(caplog):
    from mtgscanner.vault_prices import VaultPrices
    config.VAULT_PRICES.write_text('{"date": "Nov 1", "prices": {"Sol Ri')
    assert VaultPrices.load(config.VAULT_PRICES) is None
    assert "damaged" in caplog.text                    # said in the App log
    config.VAULT_PRICES.write_text("[1, 2]")
    assert VaultPrices.load(config.VAULT_PRICES) is None
    config.VAULT_PRICES.write_text('{"prices": [1], "printings": "x"}')
    vp = VaultPrices.load(config.VAULT_PRICES)
    assert vp.by_name == {} and vp.by_printing == {}


# --- The weekly price check when stores misbehave -----------------------------------------------------

def test_a_price_check_that_reached_no_store_changes_nothing():
    ca_prices.save({"date": "Nov 11, 2026", "checked": "2026-11-11T10:00:00",
                    "prices": {"Sol Ring": {"f2f": [5.0, 1, None]}}, "prev": {"Sol Ring": 2.0}})
    before = config.VAULT_PRICES.read_text()
    with pytest.raises(RuntimeError, match="No store answered"):
        ca_prices.check(["Sol Ring", "Mana Crypt"], ["Sol Ring|C21|263|0"], shop=shop_for({}, {}), workers=2)
    assert config.VAULT_PRICES.read_text() == before


def test_a_card_nobody_answered_for_keeps_its_trend():
    ca_prices.save({"prices": {"Sol Ring": {"f2f": [1.5, 1, None]}, "Quiet": {"f2f": [5.0, 1, None]}},
                    "prev": {"Quiet": 4.0}})
    shop = shop_for({F2F: [{"title": "Sol Ring [C21]", "handle": "sr", "price_min": "2"}]},
                    {"sr": [{"title": "NM", "price": 299, "available": True}]})
    data = ca_prices.check(["Sol Ring", "Quiet"], [], shop=shop, workers=1)
    assert data["prev"] == {"Sol Ring": 1.5, "Quiet": 4.0}      # Quiet: still last week's trend, not 0


def test_one_odd_card_never_stops_the_price_check(monkeypatch):
    shop = shop_for({F2F: [{"title": "Sol Ring [C21]", "handle": "sr", "price_min": "2"},
                           {"title": "Sol Ring [C21]", "price_min": "1"}]},        # no handle
                    {"sr": [{"title": "NM", "price": "2.99x", "available": True},     # a price that isn't a number
                            {"title": "NM", "price": 299, "available": True}]})
    real = ca_prices.card_prices
    monkeypatch.setattr(ca_prices, "card_prices",
                        lambda s, name, old=None: (_ for _ in ()).throw(KeyError("handle")) if name == "Broken" else real(s, name))
    data = ca_prices.check(["Broken", "Sol Ring"], [], shop=shop, workers=1)
    assert data["prices"]["Sol Ring"]["f2f"][0] == 2.99 and data["failed"] == 1
    assert json.loads(config.VAULT_PRICES.read_text())["prices"]["Sol Ring"]
    monkeypatch.setattr(ca_prices, "card_prices", lambda s, name, old=None: {}["handle"])
    with pytest.raises(RuntimeError):                                   # every card failing is a real bug
        ca_prices.check(["A", "B"], [], shop=shop, workers=1)


def http_error(code, retry_after=None):
    import requests
    resp = requests.Response()
    resp.status_code = code
    if retry_after is not None:
        resp.headers["Retry-After"] = str(retry_after)
    return requests.HTTPError(f"{code}", response=resp)


def test_shop_retries_only_what_can_get_better():
    calls, slept = [], []

    def make_shop(answers):
        def get(url):
            calls.append(url)
            a = answers.pop(0) if answers else ConnectionError(url)
            if isinstance(a, Exception):
                raise a
            return a
        shop = ca_prices.Shop(get=get, pause=0.01)
        shop.sleep = slept.append
        return shop

    assert make_shop([http_error(404)]).get("https://a.ca/x") is None and len(calls) == 1   # no such page: once
    calls.clear(); slept.clear()
    shop = make_shop([http_error(429, 7), {"ok": 1}])
    assert shop.get("https://a.ca/x") == {"ok": 1} and len(calls) == 2 and 7.0 in slept and shop.answered == 1
    calls.clear(); slept.clear()
    assert make_shop([http_error(503), http_error(503), {"ok": 2}]).get("https://a.ca/x") == {"ok": 2}
    slept.clear()
    assert make_shop([http_error(429, 600), {"ok": 3}]).get("https://a.ca/x") == {"ok": 3}
    assert max(slept) == 90.0                       # Retry-After is capped
    # A store that's down is left alone after a few failures in a row.
    calls.clear()
    dead = make_shop([])
    for _ in range(10):
        assert dead.get("https://dead.ca/x") is None
    assert len(calls) == dead.limit * dead.tries
    assert dead.get("https://other.ca/x") is None and len(calls) == dead.limit * dead.tries + dead.tries


# --- Guides, shared prices and the weekly check ---------------------------------------------------------

def test_guides_run_in_a_sandbox(db):  # noqa: F811
    _, client = make(db)
    client.post("/api/vault/import", json=EXPORT)
    res = client.get("/guides/wretched.html")
    assert res.status_code == 200
    csp = res.headers["Content-Security-Policy"]
    assert csp.startswith("sandbox") and "allow-scripts" in csp and "allow-same-origin" not in csp
    assert res.headers["X-Content-Type-Options"] == "nosniff"


def test_only_an_admin_import_replaces_the_shared_prices(db, monkeypatch):  # noqa: F811
    from mtgscanner import accounts
    scanner, client = make(db)
    fake = dict(EXPORT, prices={"date": "Jan 1, 2099", "checked": "2099-01-01T00:00:00",
                                "prices": {"Card 1": {"f2f": [999, 1, None]}}})
    monkeypatch.setattr(accounts, "can", lambda perm, username=None: perm != "admin")
    did = client.post("/api/vault/import", json=fake).get_json()["imported"]
    assert did["prices"] == 0 and did["prices_note"] and not config.VAULT_PRICES.exists()
    monkeypatch.setattr(accounts, "can", lambda perm, username=None: True)
    assert client.post("/api/vault/import", json=fake).get_json()["imported"]["prices"] == 1
    assert not json.loads(config.VAULT_PRICES.read_text())["checked"].startswith("2099")   # not in the future
    ca_prices.save({"prices": {"Card 1": {}}, "checked": "2099-01-01T00:00:00"})
    (config.DATA_DIR / "carddb.json").write_text("{}")
    assert vault.Weekly(scanner).due() == "prices"      # a future date can't freeze the weekly check


# --- The browser's decklist reader and editor (webui/vault.js, run in node) ------------------------

MOXFIELD = """Commander
1 Thrasios, Triton Hero (C16) 46 *F*
1 Tymna the Weaver (C16) 48

Companion
1 Lurrus of the Dream-Den

Deck
1 Sol Ring (C21) 263 *F*
1x Command Tower ^Have,#37d67a^
1x Arcane Signet (c21) 263 [Ramp]
1 Swords to Plowshares (STA) 10 *E* [Removal]
1 Brainstorm <foil>
// a comment
2 Island

Maybeboard
1 Mana Crypt"""


def run_vault_js(tmp_path, code: str):
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    src = Path(__file__).resolve().parent.parent / "webui" / "vault.js"
    script = tmp_path / "run.js"
    script.write_text(
        "const fs = require('fs');\n"
        "global.window = {}; global.MTG = { esc: s => s, api: async () => ({}) };\n"
        f"eval(fs.readFileSync({json.dumps(str(src))}, 'utf8').replace('window.VAULT =', 'global.VAULT ='));\n"
        "const V = VAULT;\n" + code)
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_browser_and_pi_read_decklists_the_same(tmp_path):
    from mtgscanner import decks
    got = run_vault_js(tmp_path, f"console.log(JSON.stringify(V.parseDeck({json.dumps(MOXFIELD)})));")
    assert got["commander"] == "Thrasios, Triton Hero" and got["partner"] == "Tymna the Weaver"
    js_names = [got["commander"], got["partner"]] + [n for n, _ in got["list"]] + [n for n, _ in got["side"]]
    assert sorted(js_names) == sorted(r["name"] for r in decks.parse(MOXFIELD))
    assert "Command Tower" in js_names and "Arcane Signet" in js_names


def test_builder_edits_change_only_their_own_line(tmp_path):
    got = run_vault_js(tmp_path, f"""
      const t = {json.dumps(MOXFIELD)};
      console.log(JSON.stringify({{
        add: V.editDeckText(t, [{{ add: "Lightning Greaves" }}]),
        more: V.editDeckText(t, [{{ add: "Island" }}, {{ remove: "Sol Ring" }}]),
        cmd: V.editDeckText(t, [{{ commander: "Atraxa, Praetors' Voice" }}]),
        plain: V.editDeckText("4 Lightning Bolt", [{{ commander: "Sol Ring" }}]),
      }}));""")
    lines = MOXFIELD.splitlines()
    added = got["add"].splitlines()
    assert added == lines[:15] + ["1 Lightning Greaves"] + lines[15:]     # at the end of the Deck part
    assert got["more"].splitlines() == [x for x in lines if not x.startswith("1 Sol Ring")][:13] + ["3 Island"] + lines[15:]
    from mtgscanner import decks
    parsed = {(r["section"], r["name"]) for r in decks.parse(got["cmd"])}
    assert ("Commander", "Atraxa, Praetors' Voice") in parsed
    assert ("Main deck", "Thrasios, Triton Hero") in parsed and ("Main deck", "Tymna the Weaver") in parsed
    assert ("Companion", "Lurrus of the Dream-Den") in parsed and ("Maybeboard", "Mana Crypt") in parsed
    assert "1 Sol Ring (C21) 263 *F*" in got["cmd"]                        # set and foil marks kept
    assert {(r["section"], r["name"]) for r in decks.parse(got["plain"])} == {("Commander", "Sol Ring"),
                                                                              ("Main deck", "Lightning Bolt")}


def test_partner_commanders_share_their_colors(tmp_path):
    got = run_vault_js(tmp_path, """
      const S = V.S, card = (n, ci, t, o = "") => ({ n, ci, t, o, v: 2, m: "" });
      S.cards = [card("Thrasios, Triton Hero", "GU", "Legendary Creature — Merfolk", "Partner"),
                 card("Tymna the Weaver", "WB", "Legendary Creature — Human", "Partner"),
                 card("Swords to Plowshares", "W", "Instant"), card("Island", "", "Basic Land — Island")];
      S.byName = new Map(S.cards.map(c => [V.norm(c.n), c]));
      const d = V.parseDeck("Commander\\n1 Thrasios, Triton Hero\\n1 Tymna the Weaver\\n\\nDeck\\n1 Swords to Plowshares\\n97 Island");
      S.decks = [{ name: "Partners", ...d }];
      console.log(JSON.stringify({ checks: V.deckChecks(d).checks, count: V.deckStats(d).count,
        index: [...V.deckIndex().keys()], text: V.deckToText(d), ci: [...V.cmdCI(d)].sort() }));""")
    assert got["count"] == 100 and got["ci"] == ["B", "G", "U", "W"]
    assert all(level == "ok" for level, _ in got["checks"]), got["checks"]   # Swords is in Tymna's colors
    assert "tymna the weaver" in got["index"]
    assert got["text"].startswith("Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n")


MANA_CARDS = """
      const S = V.S, card = (n, t, m = "", o = "") => ({ n, t, m, o, ci: "", v: 2 });
      S.cards = [
        card("Plains", "Basic Land — Plains", "", "({T}: Add {W}.)"), card("Forest", "Basic Land — Forest", "", "({T}: Add {G}.)"),
        card("Mountain", "Basic Land — Mountain", "", "({T}: Add {R}.)"),
        card("Woodland Cemetery", "Land", "", "This land enters tapped unless you control a Swamp or a Forest.\\n{T}: Add {B} or {G}."),
        card("Overgrown Tomb", "Land — Swamp Forest", "", "({T}: Add {B} or {G}.)"),
        card("Command Tower", "Land", "", "{T}: Add one mana of any color in your commander's color identity."),
        card("Reliquary Tower", "Land", "", "You have no maximum hand size.\\n{T}: Add {C}."),
        card("Polluted Delta", "Land", "", "{T}, Pay 1 life, Sacrifice this land: Search your library for an Island or Swamp card, put it onto the battlefield, then shuffle."),
        card("Evolving Wilds", "Land", "", "{T}, Sacrifice this land: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle."),
        card("Nykthos, Shrine to Nyx", "Legendary Land", "", "{T}: Add {C}.\\n{2}, {T}: Choose a color. Add an amount of mana of that color equal to your devotion to that color."),
        card("Valgavoth's Lair", "Enchantment Land", "", "Hexproof\\nThis land enters tapped. As it enters, choose a color.\\n{T}: Add one mana of the chosen color."),
        card("Dryad Arbor", "Land Creature — Forest Dryad", "", "(This land isn't a spell. It's affected by summoning sickness.)"),
        card("Agadeem's Awakening // Agadeem, the Undercrypt", "Sorcery // Legendary Land", "{X}{B}{B}{B}", "Agadeem's Awakening {X}{B}{B}{B}\\nSorcery\\nReturn creature cards.\\n//\\nAgadeem, the Undercrypt\\nLegendary Land\\n{T}: Add {B}."),
        card("Llanowar Elves", "Creature — Elf Druid", "{G}", "{T}: Add {G}."),
        card("Arcane Signet", "Artifact", "{2}", "{T}: Add one mana of any color in your commander's color identity."),
        card("Sol Ring", "Artifact", "{1}", "{T}: Add {C}{C}."),
        card("Dark Ritual", "Instant", "{B}", "Add {B}{B}{B}."),
        card("Goldspan Dragon", "Creature — Dragon", "{3}{R}{R}", "Whenever this creature attacks, create a Treasure token. (It's an artifact with \\"{T}, Sacrifice this token: Add one mana of any color.\\")"),
        card("Akki Rockspeaker", "Creature — Goblin", "{1}{R}", "When this creature enters, add {R}."),
        card("Serra Angel", "Creature — Angel", "{3}{W}{W}"), card("Savannah Lions", "Creature — Cat", "{W}"),
        card("Grizzly Bears", "Creature — Bear", "{1}{G}"), card("Counterspell", "Instant", "{U}{U}"),
        card("Kitchen Finks", "Creature — Ouphe", "{1}{G/W}{G/W}"), card("Gitaxian Probe", "Sorcery", "{U/P}"),
        card("Spectral Procession", "Sorcery", "{2/W}{2/W}{2/W}"), card("Fire // Ice", "Instant // Instant", "{1}{R} // {1}{U}"),
      ];
      S.byName = new Map(S.cards.flatMap(c => [[V.norm(c.n), c], [V.norm(c.n.split(" // ")[0]), c]]));   // by its front name too
      const made = (n, all = "WUBRG") => [...V.manaColors(V.lookup(n), [...all])].sort().join("");
"""


def test_a_costs_color_symbols_say_what_can_pay_for_them(tmp_path):
    got = run_vault_js(tmp_path, MANA_CARDS + """
      const cost = n => V.costSymbols(V.lookup(n));
      console.log(JSON.stringify({ angel: cost("Serra Angel"), finks: cost("Kitchen Finks"), probe: cost("Gitaxian Probe"),
        procession: cost("Spectral Procession"), fire: cost("Fire // Ice"), ring: cost("Sol Ring"), agadeem: cost("Agadeem's Awakening") }));""")
    assert got["angel"] == [[["W"], False]] * 2 and got["ring"] == []
    assert got["finks"] == [[["G", "W"], False]] * 2         # green or white, twice
    assert got["probe"] == [[["U"], True]]                   # blue, or 2 life
    assert got["procession"] == [[["W"], True]] * 3          # each is white, or 2 of anything
    assert got["fire"] == [[["R"], False]] and got["agadeem"] == [[["B"], False]] * 3     # the front side's cost


def test_the_colors_a_card_makes_come_from_its_types_abilities_and_fetches(tmp_path):
    got = run_vault_js(tmp_path, MANA_CARDS + """
      console.log(JSON.stringify(Object.fromEntries(S.cards.map(c => [c.n.split(" // ")[0], made(c.n)])
        .concat([["tower in two colors", made("Command Tower", "WB")], ["wilds in two colors", made("Evolving Wilds", "RG")]]))));""")
    assert got["Plains"] == "W" and got["Forest"] == "G"
    assert got["Woodland Cemetery"] == "BG" and got["Overgrown Tomb"] == "BG"     # by its text, by its land types
    assert got["Command Tower"] == "BGRUW" and got["tower in two colors"] == "BW"
    assert got["Reliquary Tower"] == "" and got["Sol Ring"] == ""                 # colorless only
    assert got["Polluted Delta"] == "BU"                                          # the lands it fetches
    assert got["Evolving Wilds"] == "BGRUW" and got["wilds in two colors"] == "GR"
    assert got["Nykthos, Shrine to Nyx"] == "BGRUW" and got["Valgavoth's Lair"] == "BGRUW"
    assert got["Dryad Arbor"] == "G"
    assert got["Agadeem's Awakening"] == "B"                                      # a land on the back
    assert got["Llanowar Elves"] == "G" and got["Arcane Signet"] == "BGRUW"
    assert got["Dark Ritual"] == ""                                               # spent once
    assert got["Goldspan Dragon"] == ""                                           # a Treasure's reminder text
    assert got["Akki Rockspeaker"] == ""                                          # once, when it enters
    assert got["Serra Angel"] == ""


def test_mana_by_color_says_which_color_is_short(tmp_path):
    got = run_vault_js(tmp_path, MANA_CARDS + """
      const by = t => V.manaByColor(V.parseDeck(t));
      console.log(JSON.stringify({
        lopsided: by("6 Serra Angel\\n2 Llanowar Elves\\n4 Plains\\n14 Forest\\n1 Reliquary Tower"),
        even: by("4 Serra Angel\\n4 Savannah Lions\\n6 Grizzly Bears\\n10 Plains\\n6 Forest\\n1 Command Tower"),
        missing: by("4 Counterspell\\n4 Grizzly Bears\\n10 Forest"),
        one: by("4 Grizzly Bears\\n10 Forest"),
      }));""")
    white, green = got["lopsided"]["colors"]
    assert (white["color"], white["symbols"], white["sources"]) == ("W", 12, 4)
    assert (green["color"], green["symbols"], green["sources"]) == ("G", 2, 16)      # 14 Forests and the 2 Elves
    assert (white["tone"], white["gap"]) == ("low", 13) and (green["tone"], green["gap"]) == ("spare", 13)
    assert got["lopsided"]["makers"] == 20 and got["lopsided"]["plain"] == 1         # the Tower makes neither color
    assert [c["tone"] for c in got["even"]["colors"]] == ["ok", "ok"]
    assert got["even"]["colors"][0]["sources"] == 11                                 # the Command Tower counts for both
    blue = got["missing"]["colors"][0]
    assert (blue["color"], blue["sources"], blue["tone"]) == ("U", 0, "bad")
    assert [c["color"] for c in got["one"]["colors"]] == ["G"]                       # one color: nothing to balance


def test_a_symbol_with_a_choice_follows_the_colors_the_deck_plays(tmp_path):
    got = run_vault_js(tmp_path, MANA_CARDS + """
      const asks = t => Object.fromEntries(V.manaByColor(V.parseDeck(t)).colors.map(c => [c.color, c.symbols]));
      console.log(JSON.stringify({
        green_only: asks("4 Kitchen Finks\\n4 Grizzly Bears\\n10 Forest"),
        both: asks("4 Kitchen Finks\\n4 Savannah Lions\\n4 Grizzly Bears\\n6 Plains\\n6 Forest"),
        life: asks("4 Gitaxian Probe\\n4 Grizzly Bears\\n10 Forest"),
        blue: asks("4 Gitaxian Probe\\n4 Counterspell\\n4 Grizzly Bears\\n10 Forest"),
        procession: asks("4 Spectral Procession\\n4 Savannah Lions\\n4 Grizzly Bears\\n6 Plains\\n6 Forest"),
        other_side: asks("4 Fire // Ice\\n4 Grizzly Bears\\n6 Mountain\\n6 Forest"),
      }));""")
    assert got["green_only"] == {"G": 12}            # a green deck pays its green-or-white symbols with green
    assert got["both"] == {"W": 8, "G": 8}           # a deck of both splits them
    assert got["life"] == {"G": 4}                   # a Phyrexian symbol of a color the deck doesn't play is paid with life
    assert got["blue"] == {"U": 10, "G": 4}          # in a blue deck it is half a blue symbol
    assert got["procession"] == {"W": 10, "G": 4}    # white, or two of anything: half each
    assert got["other_side"] == {"R": 4, "G": 4}     # only the front side of a split card is counted


def test_a_land_with_another_type_is_listed_with_the_lands(tmp_path):
    got = run_vault_js(tmp_path, MANA_CARDS + """
      console.log(JSON.stringify(["Valgavoth's Lair", "Dryad Arbor", "Llanowar Elves", "Agadeem's Awakening", "Sol Ring"].map(n => V.typeOf(V.lookup(n)))));""")
    assert got == ["Land", "Land", "Creature", "Sorcery", "Artifact"]


def test_bracket_estimate_follows_the_december_2026_rules(tmp_path):
    """Bracket 3 takes up to three Game Changers and no fast-mana ones; Bracket 4 up to six,
    three of them fast mana at most; more is Bracket 5 (Wizards, 14 December 2026)."""
    got = run_vault_js(tmp_path, """
      const S = V.S, card = (n, gc) => ({ n, ci: "", t: n === "Kozilek" ? "Legendary Creature" : "Artifact", o: "", v: 2, m: "", gc });
      const slow = ["Rhystic Study", "Cyclonic Rift", "Demonic Tutor", "The One Ring", "Smothering Tithe", "Farewell", "Humility"];
      const fast = ["Mana Vault", "Chrome Mox", "Mox Opal", "Gaea’s Cradle"];
      S.cards = [card("Kozilek", 0), card("Wastes", 0), ...slow.map(n => card(n, 1)), ...fast.map(n => card(n, 1))];
      S.byName = new Map(S.cards.map(c => [V.norm(c.n), c]));
      const deck = names => V.parseDeck("Commander\\n1 Kozilek\\n\\nDeck\\n" + names.map(n => "1 " + n).join("\\n") + "\\n" + (99 - names.length) + " Wastes");
      const look = names => { const c = V.deckChecks(deck(names)); return [c.bracket, c.checks.map(x => x[1]).find(t => /Game Changer/.test(t))]; };
      console.log(JSON.stringify({
        none: look([]), three: look(slow.slice(0, 3)), one_fast: look(["Mana Vault"]),
        six: look([...slow.slice(0, 3), ...fast.slice(0, 3)]), four_slow: look(slow.slice(0, 4)),
        four_fast: look(fast), seven: look(slow) }));""")
    assert got["none"] == ["1 to 2", "No Game Changers, so Bracket 1 or 2 is possible."]
    assert got["three"][0] == "3" and got["three"][1].endswith("Bracket 3 (Clash) at least.")
    assert got["one_fast"] == ["4", "1 Game Changer (Mana Vault), fast mana among them (Mana Vault): "
                                    "Bracket 4 (High-Power) at least."]
    assert got["four_slow"][0] == "4" and "fast mana" not in got["four_slow"][1]
    assert got["six"][0] == "4" and got["six"][1].startswith("6 Game Changers (")
    assert got["four_fast"][0] == "5" and got["four_fast"][1].endswith(", 4 of them fast mana: Bracket 5 (Unlimited).")
    assert got["seven"][0] == "5" and got["seven"][1].endswith("): Bracket 5 (Unlimited).")


def test_sixty_card_deck_checks(tmp_path):
    got = run_vault_js(tmp_path, """
      const S = V.S, card = (n, t, lg, o = "") => ({ n, t, lg, o, ci: "", v: 1, m: "" });
      S.cards = [card("Lightning Bolt", "Instant", "mlvuc"), card("Monastery Swiftspear", "Creature", "spmlvuc"),
                 card("Relentless Rats", "Creature", "spmlvc", "A deck can have any number of cards named Relentless Rats."),
                 card("Duress", "Sorcery", "spmlvuc"), card("Mountain", "Basic Land — Mountain", "spmlvuc")];
      S.byName = new Map(S.cards.map(c => [V.norm(c.n), c]));
      const ok = V.constructedChecks(V.parseDeck("4 Lightning Bolt\\n4 Monastery Swiftspear\\n20 Mountain\\n12 Relentless Rats\\n20 Mountain\\n\\nSideboard\\n3 Duress"));
      const bad = V.constructedChecks(V.parseDeck("5 Lightning Bolt\\n35 Mountain\\n\\nSideboard\\n16 Duress\\n1 Black Lotus"));
      console.log(JSON.stringify({ ok, bad: { ...bad, bad: [...bad.bad] } }));""")
    ok, bad = got["ok"], got["bad"]
    assert ok["count"] == 60 and ok["legal"] == ["Modern", "Legacy", "Vintage"]   # Bolt isn't in Standard or Pioneer
    assert all(level == "ok" for level, msg in ok["checks"] if "Not legal" not in msg), ok["checks"]
    assert any(m.startswith("Not legal in Standard: Lightning Bolt") for _, m in ok["checks"])
    levels = dict((m.split(" ")[0] + " " + m.split(" ")[1], lvl) for lvl, m in bad["checks"])
    assert levels["40 cards:"] == "warn"                 # Limited size
    assert levels["17 cards"] == "bad"                   # sideboard over 15
    assert bad["bad"] == ["lightning bolt", "duress"]    # 5 and 16 copies; 35 Mountains are fine
    assert any("Black Lotus" in m and lvl == "warn" for lvl, m in bad["checks"])   # not in the database


def test_manabox_proxies_come_in_marked(db):  # noqa: F811
    _, client = make(db)
    text = "Name,Set code,Collector number,Foil,Quantity,Proxy\nSol Ring,C21,263,normal,1,true\nIsland,FDN,1,normal,1,false\n"
    client.post("/api/sources/manabox", json={"csv": text, "name": "Deck"})
    assert [(r["Name"], r["Proxy"]) for r in rows()] == [("Sol Ring", "yes"), ("Island", "")]


MOXFIELD_CSV = '''"Count","Tradelist Count","Name","Edition","Condition","Language","Foil","Tags","Last Modified","Collector Number","Alter","Proxy","Purchase Price"
"2","0","Sol Ring","c21","Near Mint","English","","","2026-01-01","263","False","False",""
"1","1","Ajani, Caller of the Pride","m13","Lightly Played","Japanese","foil","","2026-01-01","1","False","True",""
'''
DECKBOX = '''Count,Tradelist Count,Name,Edition,Card Number,Condition,Language,Foil,Signed,Artist Proof,Altered Art,Misprint,Promo,Textless,My Price
3,0,Sol Ring,Commander 2021,263,Near Mint,English,foil,,,,,,,$1.50
'''
DRAGON = '''"sep=,"
Folder Name,Quantity,Trade Quantity,Card Name,Set Code,Set Name,Card Number,Condition,Printing,Language,Price Bought,Date Bought
Binder,4,0,Sol Ring,C21,Commander 2021,263,NearMint,Foil,English,1.00,2026-01-01
'''
TCG = '''Quantity,Name,Simple Name,Set,Card Number,Set Code,Printing,Condition,Language,Rarity,Product ID,SKU
1,Sol Ring,Sol Ring,Commander 2021,263,C21,Normal,Near Mint,English,Uncommon,1,2
'''
HELVAULT = '''collector_number,extras,language,name,oracle_id,quantity,scryfall_id,set_code,set_name
263,foil,en,Sol Ring,x,2,0afa0e33-4804-4b00-b625-c2d6b61090fc,c21,Commander 2021
'''
DELVER = '''QuantityX,Name,Edition code,Collector's number,Foil
2x,Sol Ring,C21,263,
'''
CARD_LIST = '''// my pile
Commander
1 Ajani, Caller of the Pride (M13) 1 *F*

Deck
4x Lightning Bolt
Sol Ring [C21]
2 Fire // Ice (MH2) 290
'''


def test_other_apps_files_are_read():
    from mtgscanner import vault
    cards, app_name = vault.read_import(MOXFIELD_CSV)
    assert app_name == "Moxfield"
    assert [(c["n"], c["q"], c["set"], c["cn"], c["f"]) for c in cards] == [
        ("Sol Ring", 2, "c21", "263", 0), ("Ajani, Caller of the Pride", 1, "m13", "1", 1)]
    assert cards[1]["cond"] == "LP" and cards[1]["lang"] == "JA" and cards[1]["px"] == 1
    cards, app_name = vault.read_import(DECKBOX)
    assert app_name == "Deckbox"                       # its Edition is a set's name: found by name
    assert (cards[0]["q"], cards[0]["set"], cards[0]["f"]) == (3, "", 1)
    cards, app_name = vault.read_import(DRAGON)
    assert app_name == "Dragon Shield" and (cards[0]["n"], cards[0]["q"], cards[0]["set"], cards[0]["f"]) == ("Sol Ring", 4, "C21", 1)
    cards, app_name = vault.read_import(TCG)
    assert app_name == "TCGplayer" and (cards[0]["set"], cards[0]["cn"], cards[0]["f"]) == ("C21", "263", 0)
    cards, app_name = vault.read_import(HELVAULT)
    assert app_name == "Helvault" and cards[0]["sid"] == "0afa0e33-4804-4b00-b625-c2d6b61090fc" and cards[0]["f"] == 1
    cards, app_name = vault.read_import(DELVER)
    assert app_name == "Delver Lens" and (cards[0]["q"], cards[0]["cn"]) == (2, "263")
    assert vault.read_import(MANABOX)[1] == "ManaBox"


def test_a_pasted_list_is_read(db):  # noqa: F811
    from mtgscanner import vault
    cards, app_name = vault.read_import(CARD_LIST)
    assert app_name == "a list of cards"
    assert [(c["n"], c["q"], c["set"], c["cn"], c["f"]) for c in cards] == [
        ("Ajani, Caller of the Pride", 1, "M13", "1", 1), ("Lightning Bolt", 4, "", "", 0),
        ("Sol Ring", 1, "C21", "", 0), ("Fire // Ice", 2, "MH2", "290", 0)]
    _, client = make(db)
    p = client.post("/api/sources/manabox", json={"csv": CARD_LIST, "preview": True}).get_json()
    assert (p["cards"], p["rows"], p["app"]) == (8, 4, "a list of cards")
    js = client.post("/api/sources/manabox", json={"csv": "2 Sol Ring", "name": "Pasted list"}).get_json()
    assert js["source"] == "Pasted list" and js["cards"] == 2
    assert client.post("/api/sources/manabox", json={"csv": "a,b,c,d,e\n1,2,3,4,5"}).status_code == 400
    assert client.post("/api/sources/manabox", json={"csv": "   "}).status_code == 400


def test_files_a_spreadsheet_saved_are_read_too():
    """Semicolons, tabs or bars between the columns, old line ends, a "sep=" line, and prices
    and counts written with a decimal comma."""
    want = [("Sol Ring", 2, "C21"), ("Borborygmos, Enraged", 1, "GTC")]

    def got(text):
        cards, app_name = vault.read_import(text)
        assert app_name == "a CSV file"
        return [(c["n"], c["q"], c["set"]) for c in cards]

    assert got('Name,Quantity,Set code\nSol Ring,2,C21\n"Borborygmos, Enraged",1,GTC\n') == want
    assert got("Name;Quantity;Set code\nSol Ring;2;C21\nBorborygmos, Enraged;1;GTC\n") == want
    assert got("Name\tQuantity\tSet code\nSol Ring\t2\tC21\nBorborygmos, Enraged\t1\tGTC\n") == want
    assert got("Name|Quantity|Set code\nSol Ring|2|C21\nBorborygmos, Enraged|1|GTC\n") == want
    assert got("sep=;\nName;Quantity;Set code\nSol Ring;2;C21\nBorborygmos, Enraged;1;GTC\n") == want
    assert got("sep=\t\nName\tQuantity\tSet code\nSol Ring\t2\tC21\nBorborygmos, Enraged\t1\tGTC\n") == want
    assert got('\ufeffName,Quantity,Set code\rSol Ring,2,C21\r"Borborygmos, Enraged",1,GTC\r') == want   # old Mac line ends
    assert got('Name,Quantity,Set code\r\nSol Ring,2,C21\r\n"Borborygmos, Enraged",1,GTC\r\n') == want
    # Arena's "About" and "Name ..." lines aren't cards
    assert [c["n"] for c in vault.read_import("About\nName My deck\n\nDeck\n4 Lightning Bolt (M11) 146\n1 About Face\n")[0]] == [
        "Lightning Bolt", "About Face"]
    # a plain list with old line ends is still a list
    assert [c["n"] for c in vault.read_import("4 Lightning Bolt\r1x Sol Ring (C21) 263\r")[0]] == ["Lightning Bolt", "Sol Ring"]

    cards, _ = vault.read_import("Name;Quantity;Purchase price\nSol Ring;2,0;1,25\nOpt;1 234;$0.50\nShock;x;n/a\nDuress;1e999;1.234,50\n")
    assert [(c["n"], c["q"], c.get("pr")) for c in cards] == [
        ("Sol Ring", 2, 1.25), ("Opt", 1234, 0.5), ("Shock", 1, None), ("Duress", 1999, 1234.5)]
    assert [vault._number(t) for t in ("1.25", "1,25", "$1.25", "1 234,50", "1,234.50", "1.234,50", "1,234", "4x")] == [
        1.25, 1.25, 1.25, 1234.5, 1234.5, 1234.5, 1234.0, 4.0]
    for junk in ("", "abc", "1.2.3", "9" * 400):
        with pytest.raises(ValueError):
            vault._number(junk)


def test_a_file_that_cant_be_read_says_why(db):  # noqa: F811
    _, client = make(db)

    def no(text):
        r = client.post("/api/sources/manabox", json={"csv": text, "preview": True})
        assert r.status_code == 400, text[:30]
        return r.get_json()["error"]

    assert "workbook" in no("PK\x03\x04\x14\x00\x06\x00rest of an xlsx file")
    assert "no Name column" in no("Card title;Count\nSol Ring;2\n")
    assert "never closes" in no('Name,Quantity\n"Sol Ring,2\nArcane Signet,1\nOpt,1\n') and "Sol Ring" in no('Name,Quantity\n"Sol Ring,2\nOpt,1\n')
    assert "can't be read as a table" in no('Name,Quantity\n"' + "x" * 140000 + '",1\n')    # one cell bigger than any card row
    assert no("Name,Quantity\n") == "The file has no card rows"
    assert not config.COLLECTION_CSV.exists()                       # and nothing was imported
