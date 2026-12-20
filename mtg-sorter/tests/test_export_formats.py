"""Every export, one check each: the file is what the other site describes, and reading it
back gives the same collection.

"The same" as far as the format can say it. A ManaBox file names each printing by its
Scryfall ID, a Deckbox file by the set's name and the card's number, TCGplayer's list only
by the set, and the list of names by nothing but the name. CARRIES says what each one
holds; adding a format without adding it there fails a test, so no export goes out
unchecked.

The cards are the awkward ones: commas and quote marks in a name, accents, two-part names,
brackets, a name that starts with a plus sign, tokens, one card in two sets, two cards of
one name in one set, a collector number with a dash in it."""

import csv
import io
import re
import time
from collections import Counter
from types import SimpleNamespace

import pytest

from app import Scanner, create_app
from mtgscanner import config, library, vault
from mtgscanner.collection import append_rows
from mtgscanner.database import Matcher, connect
from mtgscanner.live import Live
from mtgscanner.sorting import card_price_dated
from mtgscanner.vault_prices import VaultPrices, printing_key
from test_library import fake_fetch

# (name, set, set's name, collector number, rarity, US price, US foil price)
CARDS = [
    ("Lightning Bolt", "m11", "Magic 2011", "146", "common", 1.00, 4.00),
    ("Lightning Bolt", "clu", "Ravnica: Clue Edition", "141", "uncommon", 0.80, None),
    ("Borborygmos, Enraged", "gtc", "Gatecrash", "147", "mythic", 0.50, 2.00),
    ('Kongming, "Sleeping Dragon"', "ptk", "Portal Three Kingdoms", "39", "rare", 60.00, None),
    ("Lim-Dûl's Vault", "all", "Alliances", "107", "uncommon", 9.00, None),
    ("Fire // Ice", "mh2", "Modern Horizons 2", "290", "rare", 0.75, 3.00),
    ("Hazmat Suit (Used)", "ust", "Unstable", "57", "common", 0.25, 1.00),
    ("+2 Mace", "afr", "Adventures in the Forgotten Realms", "1", "common", 0.05, 0.20),
    ("Sol Ring", "c21", "Commander 2021", "263", "uncommon", 1.50, None),
    ("Sol Ring", "plst", "The List", "C21-263", "uncommon", 2.00, 5.00),
    ("Arcane Signet", "c21", "Commander 2021", "264", "common", 0.60, None),
    ("Treasure", "tmh3", "Modern Horizons 3 Tokens", "16", "common", None, None),
    ("Delver of Secrets // Insectile Aberration", "isd", "Innistrad", "51", "common", 1.20, 6.00),
    ("Séance", "dka", "Dark Ascension", "20", "common", 0.10, 0.40),
    ("Jace, the Mind Sculptor", "wwk", "Worldwake", "31", "mythic", 80.00, 300.00),
    ("Island", "fdn", "Foundations", "275", "common", 0.05, 0.25),
    ("Island", "fdn", "Foundations", "276", "common", 0.06, 0.25),
    ("Æther Vial", "dst", "Darksteel", "91", "uncommon", 12.00, 90.00),
]


def card_id(n: int) -> str:
    return f"{n:08d}-0000-4000-8000-000000000000"


IDS = {(name, code, number): card_id(n) for n, (name, code, _, number, *_) in enumerate(CARDS, 1)}

# What is in the collection: (card, quantity, foil, and anything else about those copies)
OWNED = [
    (("Lightning Bolt", "m11", "146"), 3, False, {}),
    (("Lightning Bolt", "m11", "146"), 1, True, {"Condition": "LP"}),
    (("Lightning Bolt", "clu", "141"), 2, False, {}),
    (("Borborygmos, Enraged", "gtc", "147"), 1, True, {"Tags": "Cube, Trade"}),
    (('Kongming, "Sleeping Dragon"', "ptk", "39"), 1, False, {"Condition": "MP"}),
    (("Lim-Dûl's Vault", "all", "107"), 1, False, {"Language": "DE"}),
    (("Fire // Ice", "mh2", "290"), 2, False, {}),
    (("Hazmat Suit (Used)", "ust", "57"), 1, False, {}),
    (("+2 Mace", "afr", "1"), 4, False, {}),
    (("Sol Ring", "c21", "263"), 1, False, {"Purchase price": "2.50"}),
    (("Sol Ring", "plst", "C21-263"), 1, True, {}),
    (("Treasure", "tmh3", "16"), 5, False, {}),
    (("Delver of Secrets // Insectile Aberration", "isd", "51"), 1, False, {"Condition": "HP", "Language": "JA"}),
    (("Séance", "dka", "20"), 1, False, {"Condition": "DMG"}),
    (("Jace, the Mind Sculptor", "wwk", "31"), 1, False, {"Proxy": "yes"}),
    (("Island", "fdn", "275"), 10, False, {}),
    (("Island", "fdn", "276"), 7, False, {}),
    (("Æther Vial", "dst", "91"), 1, False, {}),
]

# What each format can say about a card. "printing": exactly which one. "set": only its set.
CARRIES = {
    "manabox": ("printing", "foil", "condition", "language"),
    "moxfield": ("printing", "foil", "condition", "language", "proxy", "tags"),
    "archidekt": ("printing", "foil", "condition", "language", "tags"),
    "deckbox": ("printing", "foil", "condition", "language"),
    "prices": ("printing", "foil", "condition", "language", "proxy", "tags"),
    "text": ("printing", "foil"),
    "tcgplayer": ("set",),
    "names": (),
}
# Sell lists for a store or a market: they leave the proxies out (nobody buys those), and
# Card Kingdom's has no header line, so they're checked on their own below.
SELL = {"cardkingdom": (), "manapool": ()}

# The columns each site's file must start with, as the site lists them. A site finds its
# columns by these names: one renamed or dropped and the import there fails.
HEADERS = {
    "manabox": ["Name", "Set code", "Set name", "Collector number", "Foil", "Rarity", "Quantity", "Scryfall ID",
                "Condition", "Language", "Purchase price", "Purchase price currency"],
    "moxfield": ["Count", "Tradelist Count", "Name", "Edition", "Condition", "Language", "Foil", "Tags",
                 "Last Modified", "Collector Number", "Alter", "Proxy", "Purchase Price"],
    "archidekt": ["Quantity", "Name", "Finish", "Condition", "Language", "Edition Name", "Edition Code",
                  "Collector Number", "Scryfall ID", "Purchase Price", "Tags"],
    "deckbox": ["Count", "Tradelist Count", "Name", "Edition", "Card Number", "Condition", "Language", "Foil",
                "Signed", "Artist Proof", "Altered Art", "Misprint", "Promo", "Textless", "My Price"],
}
# The words each site takes for a card's condition and finish
WORDS = {
    "manabox": {"Condition": {"near_mint", "excellent", "good", "played", "poor"}, "Foil": {"normal", "foil"}},
    "moxfield": {"Condition": {"Near Mint", "Lightly Played", "Moderately Played", "Heavily Played", "Damaged"},
                 "Foil": {"", "foil"}, "Proxy": {"True", "False"}},
    "archidekt": {"Condition": {"NM", "LP", "MP", "HP", "D"}, "Finish": {"Normal", "Foil"}},
    "deckbox": {"Condition": {"Near Mint", "Good (Lightly Played)", "Played", "Heavily Played", "Poor"},
                "Foil": {"", "foil"}},
}


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "VAULT_PRICES", tmp_path / "vault_prices.json")
    monkeypatch.setattr(config, "USD_TO_CAD", 1.5)


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "cards.db")
    for n, (name, code, set_name, number, rarity, usd, usd_foil) in enumerate(CARDS, 1):
        conn.execute("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?)",
                     (card_id(n), name, code, set_name, number, rarity, usd, usd_foil, bytes([n]) * 64))
    conn.commit()
    return Matcher(conn)


def own(db, owned=OWNED):
    """Put the cards in the collection file, one row each, and give them back priced."""
    rows = []
    for n, (key, qty, foil, more) in enumerate(owned):
        card = db.get_card(IDS[key])
        rows.append({"Name": card.name, "Quantity": qty, "Set code": card.set_code.upper(), "Set name": card.set_name,
                     "Collector number": card.collector_number, "Foil": "foil" if foil else "normal",
                     "Rarity": card.rarity, "Scryfall ID": card.id, "Scanned at": f"2026-12-01T10:{n:02d}:00"} | more)
    append_rows(config.COLLECTION_CSV, rows)
    return library.holdings(library.read_rows(config.COLLECTION_CSV), db)


def says(carries, card_id, name, set_code, foil, condition, language, proxy, tags):
    """What a format with these fields tells about one card: the rest it can't say."""
    which = card_id if "printing" in carries else (name, set_code.upper()) if "set" in carries else name
    return (which, foil if "foil" in carries else None, condition if "condition" in carries else None,
            language if "language" in carries else None, proxy if "proxy" in carries else None,
            tuple(sorted(tags)) if "tags" in carries else None)


def read_back(db, text):
    """An exported file through the import, with no internet: (what it says, the notes)."""
    notes = vault.Notes()
    cards, app_name = vault.read_import(text, notes)
    found, unknown = vault.settle(SimpleNamespace(matcher=db, live=None), cards, notes, "none")
    return cards, found, notes, app_name


def table(text):
    return list(csv.reader(io.StringIO(text.lstrip(library.BOM))))


def test_every_export_format_has_its_check():
    assert set(CARRIES) | set(SELL) == set(library.EXPORTS)
    assert set(HEADERS) == set(library.PRICED) == set(WORDS)


@pytest.mark.parametrize("fmt", list(CARRIES))
def test_an_export_read_back_is_the_same_collection(db, fmt):
    items = own(db)
    text, file_name, mime = library.export(items, fmt)
    carries = CARRIES[fmt]
    want = Counter()
    for i in items:
        want[says(carries, i["id"], i["name"], i["set"], i["foil"], i["condition"], i["language"], i["proxy"],
                  i["tags"])] += i["qty"]
    cards, found, notes, _ = read_back(db, text)
    assert not notes, [(n["line"], n["kind"], n["why"]) for n in notes]     # nothing of its own to complain about
    assert all(card is not None for card in found)
    got = Counter()
    for c, card in zip(cards, found):
        got[says(carries, card.id, card.name, card.set_code, bool(c["f"]), c.get("cond", "NM"), c.get("lang", "EN"),
                 bool(c.get("px")), c.get("tags", []))] += c["q"]
    assert got == want
    assert sum(got.values()) == sum(qty for _, qty, _, _ in OWNED) == 44
    assert file_name.endswith("." + library.EXPORTS[fmt][2]) and mime in ("text/csv", "text/plain")


@pytest.mark.parametrize("fmt", ["manabox", "prices"])
def test_what_you_paid_comes_back_from_the_files_that_say_it(db, fmt):
    cards, found, notes, _ = read_back(db, library.export(own(db), fmt)[0])
    paid = {(card.name, card.set_code, card.collector_number, bool(c["f"])): c["pr"]
            for c, card in zip(cards, found) if c.get("pr") is not None}
    assert paid == {("Sol Ring", "c21", "263", False): 2.5}      # the one card with a price paid; today's prices aren't it


@pytest.mark.parametrize("fmt", list(library.PRICED))
def test_a_sites_file_is_what_the_site_describes(db, fmt):
    items = own(db)
    rows = table(library.export(items, fmt)[0])
    assert rows[0] == HEADERS[fmt]
    assert not library.export(items, fmt)[0].startswith(library.BOM)      # the mark is for spreadsheets only
    assert len(rows) == 1 + len(items) and all(len(r) == len(rows[0]) for r in rows)   # no row a cell short or long
    for row in rows[1:]:
        cells = dict(zip(rows[0], row))
        for column, allowed in WORDS[fmt].items():
            assert cells[column] in allowed, (column, cells[column])
        count = cells.get("Count") or cells.get("Quantity")
        assert count.isdigit() and int(count) >= 1
        assert cells["Name"] == cells["Name"].strip() and cells["Name"]
    # the price paid is written as a plain number, with the money it's in where the site has a column for it
    paid = next(dict(zip(rows[0], r)) for r in rows[1:] if r[rows[0].index("Name")] == "Sol Ring"
                and "263" == r[rows[0].index(next(h for h in rows[0] if "umber" in h))])
    if fmt == "manabox":
        assert (paid["Purchase price"], paid["Purchase price currency"]) == ("2.50", "CAD")
    elif fmt == "deckbox":
        assert paid["My Price"] == "$2.25"                                 # today's price: Deckbox has no column for paid
    else:
        assert paid["Purchase Price"] == "2.50"


@pytest.mark.parametrize("fmt", list(library.PRICED))
def test_prices_go_after_the_sites_own_columns(db, fmt):
    """Asked for, each card's price, its money and the day it's from are three more columns
    at the END: every column the site reads is where it was, cell for cell."""
    items = own(db)
    plain, priced = table(library.export(items, fmt)[0]), table(library.export(items, fmt, True)[0])
    assert priced[0] == HEADERS[fmt] + library.PRICE_COLUMNS == plain[0] + ["Price", "Price currency", "Price date"]
    assert [r[:len(plain[0])] for r in priced] == plain
    assert all(len(r) == len(priced[0]) for r in priced)
    for row in priced[1:]:
        price, money, day = row[-3:]
        if price:
            assert re.fullmatch(r"\d+\.\d\d", price) and money == "CAD" and re.fullmatch(r"(\d{4}-\d\d-\d\d)?", day)
        else:
            assert (money, day) == ("", "")                                # the token: nobody has a price
    assert sum(1 for r in priced[1:] if not r[-3]) == 1
    # and the file with prices still reads back as the same cards
    cards, found, notes, _ = read_back(db, library.export(items, fmt, True)[0])
    assert not notes and sum(c["q"] for c in cards) == 44 and all(found)
    assert all("pr" not in c or fmt != "manabox" or c["n"] == "Sol Ring" for c in cards)   # today's price isn't "paid"


def test_the_lists_to_paste_stay_lists(db):
    """A price on the line would stop the paste working at the other site."""
    items = own(db)
    for fmt in ("text", "tcgplayer", "names"):
        assert library.export(items, fmt, True)[0] == library.export(items, fmt)[0]
    text = library.export(items, "text")[0].splitlines()
    assert "1 Sol Ring (PLST) C21-263 *F*" in text and '1 Kongming, "Sleeping Dragon" (PTK) 39' in text
    assert "4 +2 Mace (AFR) 1" in text and "1 Hazmat Suit (Used) (UST) 57" in text
    assert "1 Lim-Dûl's Vault [ALL]" in library.export(items, "tcgplayer")[0].splitlines()
    names = library.export(items, "names")[0].splitlines()
    assert "6 Lightning Bolt" in names and "17 Island" in names and "2 Sol Ring" in names   # a name's printings together


def test_the_spreadsheet_has_each_price_its_money_and_its_day(db):
    items = own(db)
    text = library.export(items, "prices")[0]
    assert text.startswith(library.BOM)            # or Excel shows Lim-Dûl's Vault as Lim-DÃ»l's Vault
    rows = table(text)
    head = rows[0]
    # the columns people already have formulas on keep their letters: new ones go last
    assert head[:19] == ["Name", "Set", "Set name", "Number", "Rarity", "Foil", "Quantity", "Price CAD", "Value CAD",
                         "Price when scanned", "Paid each", "Gain on what you paid", "Condition", "Language", "Tags",
                         "Price source", "Bin now", "First scanned", "Proxy"]
    assert head[19:] == ["Price currency", "Price date"]
    by_name = {(r[0], r[3], r[5]): dict(zip(head, r)) for r in rows[1:]}
    bolt = by_name[("Lightning Bolt", "146", "")]
    assert (bolt["Price CAD"], bolt["Value CAD"], bolt["Price currency"], bolt["Quantity"]) == ("1.50", "4.50", "CAD", "3")
    assert by_name[("Treasure", "16", "")]["Price currency"] == ""          # no price: no money either
    jace = by_name[("Jace, the Mind Sculptor", "31", "")]
    assert (jace["Proxy"], jace["Price CAD"], jace["Value CAD"]) == ("yes", "120.00", "0.00")   # a proxy is worth nothing
    assert vault.read_import(text)[1] == "SortR"


def test_which_app_a_file_is_from(db):
    items = own(db)
    said = {fmt: read_back(db, library.export(items, fmt)[0])[3] for fmt in CARRIES}
    assert said == {"moxfield": "Moxfield", "archidekt": "Archidekt", "deckbox": "Deckbox", "manabox": "ManaBox",
                    "tcgplayer": "a list of cards", "text": "a list of cards", "names": "a list of cards",
                    "prices": "SortR"}


def test_the_export_routes_take_the_price_switch(db):
    own(db)
    client = create_app(Scanner(db, None, source=None)).test_client()
    js = client.get("/api/collection").get_json()
    assert {e["id"] for e in js["exports"] if e["prices"]} == set(library.PRICED)
    card = next(c for c in js["cards"] if c["name"] == "Arcane Signet") if any(
        c["name"] == "Arcane Signet" for c in js["cards"]) else js["cards"][0]
    assert card["currency"] == "CAD" and "price_date" in card

    def head(res):
        assert res.status_code == 200
        return table(res.get_data(as_text=True))[0]

    assert head(client.post("/api/collection/export", json={"format": "moxfield"})) == HEADERS["moxfield"]
    assert head(client.post("/api/collection/export", json={"format": "moxfield", "prices": True}))[-3:] == library.PRICE_COLUMNS
    assert head(client.get("/api/collection/export?format=deckbox&prices=1"))[-3:] == library.PRICE_COLUMNS
    assert head(client.get("/api/collection/export?format=deckbox")) == HEADERS["deckbox"]
    assert head(client.post("/api/collection/export", json={"format": "manabox", "prices": "yes"})) == HEADERS["manabox"]
    session = {"start": "2026-12-01T10:00:00", "end": "2026-12-01T10:30:00"}
    assert head(client.post("/api/history/export", json=session | {"format": "manabox"})) == HEADERS["manabox"]
    assert head(client.post("/api/history/export", json=session | {"format": "manabox", "prices": True}))[-3:] == library.PRICE_COLUMNS
    raw = client.get("/api/collection/export?format=prices").data
    assert raw.startswith(b"\xef\xbb\xbf")         # the mark is in the bytes that are sent


# --- the day a price is from ----------------------------------------------------------------

def test_a_store_price_is_dated_the_day_the_store_was_asked(db):
    bolt = db.get_card(IDS[("Lightning Bolt", "m11", "146")])
    ring = db.get_card(IDS[("Sol Ring", "c21", "263")])
    stores = VaultPrices({"date": "Dec 14, 2026", "checked": "2026-12-14T03:10:00", "rules": vault.exact.RULES,
                          "printings": {printing_key("Lightning Bolt", "M11", "146", False): [2.25, 1, "Face to Face Games", "2026-12-16"],
                                        printing_key("Sol Ring", "C21", "263", False): [3.0, 1, "401 Games"]}})
    assert card_price_dated(bolt, False, stores) == (2.25, "Face to Face Games, this printing", "2026-12-16")   # found again since
    assert card_price_dated(ring, False, stores) == (3.0, "401 Games, this printing", "2026-12-14")   # the whole check's day
    older = VaultPrices({"date": "Dec 7, 2026", "rules": vault.exact.RULES,
                         "printings": {printing_key("Sol Ring", "C21", "263", False): [3.0, 1, "401 Games"]}})
    assert older.day() == "2026-12-07" and card_price_dated(ring, False, older)[2] == "2026-12-07"
    assert VaultPrices({"date": "sometime"}).day() == ""
    fresh = VaultPrices({"date": "Dec 14, 2026", "checked": "2026-12-14T03:10:00"})
    older.take(fresh)
    assert older.day() == "2026-12-14"


def test_a_scryfall_price_is_dated_the_day_it_was_fetched(db):
    bolt = db.get_card(IDS[("Lightning Bolt", "m11", "146")])
    js = {"id": bolt.id, "name": bolt.name, "set": "m11", "collector_number": "146", "prices": {"usd": "2.00"}}
    answers = {f"/cards/{bolt.id}": js}
    live = Live(fake_fetch(answers))
    assert card_price_dated(bolt, False, None, live) == (1.5, "Scryfall US price × 1.50", "")   # the database's: no day known
    assert live.priced_at(bolt.id) is None
    live.card_json(bolt.id)
    price, source, day = card_price_dated(bolt, False, None, live)
    assert (price, day) == (3.0, time.strftime("%Y-%m-%d")) and source.startswith("Scryfall today")
    # a refresh that fails keeps the old price, and the day it is really from
    then = time.time() - 3 * 24 * 3600
    live._got[bolt.id] = then
    live._cards[bolt.id] = (then, js)
    answers.clear()
    assert live.card_json(bolt.id) == js and live.priced_at(bolt.id) == then
    assert card_price_dated(bolt, False, None, live)[2] == time.strftime("%Y-%m-%d", time.localtime(then))


def test_the_collection_says_the_day_of_every_price(db):
    config.COLLECTION_CSV.write_text(
        "Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Price CAD,Scanned at\n"
        f"Lightning Bolt,1,M11,146,normal,{IDS[('Lightning Bolt', 'm11', '146')]},1.00,2026-11-02T09:00:00\n"
        f"Treasure,1,TMH3,16,normal,{IDS[('Treasure', 'tmh3', '16')]},0.30,2026-11-03T09:00:00\n"
        f"Treasure,1,TMH3,16,normal,{IDS[('Treasure', 'tmh3', '16')]},0.50,2026-11-20T09:00:00\n"
        f"Séance,1,DKA,20,foil,{IDS[('Séance', 'dka', '20')]},,2026-11-04T09:00:00\n"
        f"Arcane Signet,1,C21,264,foil,{IDS[('Arcane Signet', 'c21', '264')]},,2026-11-05T09:00:00\n", encoding="utf-8")
    live = Live(fake_fetch({}))
    live._remember({"id": IDS[("Séance", "dka", "20")], "prices": {"usd": "0.10", "usd_foil": None}})
    live._remember({"id": IDS[("Lightning Bolt", "m11", "146")], "prices": {"usd": "3.00"}})
    items = {i["name"]: i for i in library.holdings(library.read_rows(config.COLLECTION_CSV), db, None, live)}
    today = time.strftime("%Y-%m-%d")
    assert (items["Lightning Bolt"]["price"], items["Lightning Bolt"]["price_date"]) == (4.5, today)
    # nobody prices the token today: the price it was scanned at, dated the last scan
    assert (items["Treasure"]["price"], items["Treasure"]["price_source"], items["Treasure"]["price_date"]) == (
        0.4, "Price when it was scanned", "2026-11-20")
    # Scryfall has no foil price today, so the foil is priced from the card database: no day is known for that
    assert (items["Séance"]["price"], items["Séance"]["price_date"]) == (0.6, "")
    assert (items["Arcane Signet"]["price"], items["Arcane Signet"]["price_date"]) == (None, "")   # no price: no day
    assert {i["currency"] for i in items.values()} == {"CAD"}


def test_the_sell_lists_leave_out_proxies_and_match_each_site(db):
    items = own(db)
    real = [i for i in items if not i["proxy"]]
    assert len(real) < len(items)                         # the test cards hold a proxy
    rows = table(library.export(items, "cardkingdom")[0])
    assert len(rows) == len(real) and all(len(r) == 4 for r in rows)          # title, edition, foil, quantity
    assert {r[2] for r in rows} <= {"true", "false"} and all(r[3].isdigit() for r in rows)
    assert not any(r[0] == "Name" for r in rows)                                 # no header line
    pool = library.export(items, "manapool")[0]
    cards, found, notes, app = read_back(db, pool)
    assert app == "ManaBox" and sum(c["q"] for c in cards) == sum(i["qty"] for i in real)
