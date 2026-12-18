"""An import shows every row it can't take as written BEFORE anything is added: the line,
what it says, why, and what happens to it. And it finds each card in the card database
first, so it works with no internet and doesn't stop half way when Scryfall does."""

import csv
import io
import threading

from app import Scanner, create_app
from mtgscanner import config, vault
from mtgscanner.live import Live
from test_export_formats import CARDS, IDS, card_id, data, db  # noqa: F401  (data and db are fixtures)
from test_library import fake_fetch

URL = "/api/sources/manabox"

# One row of each kind of trouble. The line numbers are the file's own.
MESSY = '''Name,Set code,Collector number,Quantity,Foil,Purchase price,Purchase price currency
Lightning Bolt,M11,146,2,normal,1.00,CAD
,M11,146,1,normal,,
Sol Ring,C21,263,0,normal,,
Fire // Ice,MH2,290,lots,normal,,
Island,FDN,275,12000,normal,,
Séance,DKA,20,1,foil,abc,CAD
Island,FDN,276,1,normal,n/a,
+2 Mace,AFR,1,1,normal,3.00,USD
Lightnin Bolt,,,1,normal,,
Sol Ring,C21,264,1,normal,,
Sol Ring,ISD,51,1,normal,,
Blitzschlag,M11,146,1,normal,,
Sol Ring,C21,999,1,normal,,
"Jace, the Mind Sculptor",XYZ,5,1,normal,-4,
'''


def make(db, live=None):  # noqa: F811
    if live is not None:
        live.sleep = lambda seconds: None      # no polite waiting between the stand-in Scryfall's answers
    scanner = Scanner(db, None, source=None, live=live)
    return scanner, create_app(scanner).test_client()


def rows():
    if not config.COLLECTION_CSV.exists():
        return []
    with config.COLLECTION_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def scryfall(cards=(), calls=None):
    """A stand-in Scryfall that knows only `cards` (card json), by id, by set and number, or by name."""
    def collection(body):
        found = []
        for want in body["identifiers"]:
            for js in cards:
                if (want.get("id") == js["id"] or want.get("name", "").lower() == js["name"].lower()
                        or (want.get("set"), want.get("collector_number")) == (js["set"], js["collector_number"])):
                    found.append(js)
        return {"data": found}
    return Live(fake_fetch({"/cards/collection": collection}, calls))


def card_json(card_id_, name, code, number, **more):
    return {"id": card_id_, "name": name, "set": code, "set_name": "A set", "collector_number": number,
            "rarity": "rare", "colors": [], "prices": {"usd": "2.00"}} | more


def by_line(problems):
    out = {}
    for p in problems:
        out.setdefault(p["line"], []).append(p["kind"])
    return out


def test_the_preview_lists_every_row_it_cant_take_as_written(db):  # noqa: F811
    _, client = make(db)
    p = client.post(URL, json={"csv": MESSY, "preview": True}).get_json()
    assert not rows()                                             # a preview adds nothing
    assert (p["rows"], p["cards"], p["app"]) == (12, 10011, "ManaBox")
    assert p["online"] is False                                   # no Scryfall to ask: the page says so
    assert by_line(p["problems"]) == {
        3: ["empty"], 4: ["none"], 5: ["quantity"], 6: ["quantity"], 7: ["price"], 9: ["currency"],
        10: ["unchecked"], 11: ["mixed"], 12: ["mixed"], 13: ["renamed"], 14: ["printing"], 15: ["printing", "price"]}
    assert (p["problem_rows"], p["left_out"], p["unknown"], p["unknown_cards"]) == (12, 2, 0, 0)
    assert [(k["kind"], k["rows"]) for k in p["kinds"]] == [
        ("empty", 1), ("none", 1), ("unchecked", 1), ("mixed", 2), ("printing", 2), ("renamed", 1),
        ("quantity", 2), ("price", 2), ("currency", 1)]
    assert [k["label"] for k in p["kinds"]][:3] == ["No card name", "A quantity of 0", "Not in the card database"]
    assert [x["line"] for x in p["problems"] if x["left_out"]] == [3, 4]
    why = {(x["line"], x["kind"]): (x["text"], x["why"]) for x in p["problems"]}
    assert why[(3, "empty")] == ("M11,146,1,normal", "This row has no card name")
    assert why[(4, "none")] == ("Sol Ring", "The quantity is 0, so there is no card to add")
    assert why[(5, "quantity")] == ("Fire // Ice", 'The quantity "lots" isn\'t a number, so it counts as 1')
    assert why[(6, "quantity")][1] == "The quantity 12000 is over 9,999, so it counts as 9,999"
    assert why[(7, "price")] == ("Séance", 'The price "abc" isn\'t a number, so it is left blank')
    assert why[(9, "currency")][1] == "The price paid is in USD, not CAD, so it isn't kept"
    assert why[(10, "unchecked")] == ("Lightnin Bolt", "It isn't in the card database. Closest name: Lightning Bolt")
    assert why[(11, "mixed")][1] == "C21 #264 is Arcane Signet. This comes in as Sol Ring, C21 #263"
    assert why[(12, "mixed")][1] == ("ISD #51 is Delver of Secrets // Insectile Aberration, and Sol Ring isn't in ISD. "
                                     "Another printing of Sol Ring is used")
    assert why[(13, "renamed")] == ("Blitzschlag", "M11 #146 is Lightning Bolt, so it comes in as Lightning Bolt")
    assert why[(14, "printing")][1] == "C21 #999 isn't a printing of Sol Ring in the card database. It comes in as C21 #263"
    assert why[(15, "printing")][1] == ("XYZ #5 isn't a printing of Jace, the Mind Sculptor in the card database. "
                                        "It comes in as WWK #31")
    assert why[(15, "price")][1] == "The price -4 is below zero, so it is left blank"


def test_the_import_does_what_the_preview_said(db):  # noqa: F811
    scanner, client = make(db)
    js = client.post(URL, json={"csv": MESSY, "name": "Messy"}).get_json()
    assert (js["source"], js["cards"], js["left_out"], js["by_name"], js["other_printing"]) == ("Messy", 10011, 2, 1, 4)
    got = rows()
    assert len(got) == 12
    show = [(r["Name"], r["Set code"], r["Collector number"], r["Quantity"], r["Scryfall ID"]) for r in got]
    assert show[0] == ("Lightning Bolt", "M11", "146", "2", IDS[("Lightning Bolt", "m11", "146")])
    assert show[1][3] == "1" and show[2][3] == "9999"                       # "lots" is one card, 12000 is 9,999
    assert show[6] == ("Lightnin Bolt", "", "", "1", "")                    # nobody knows it: by its name alone
    ring = ("Sol Ring", "C21", "263", "1", IDS[("Sol Ring", "c21", "263")])
    assert show[7] == ring and show[8] == ring and show[10] == ring          # the name wins over a slipped number
    assert show[9] == ("Lightning Bolt", "M11", "146", "1", IDS[("Lightning Bolt", "m11", "146")])   # "Blitzschlag"
    assert show[11][:3] == ("Jace, the Mind Sculptor", "WWK", "31")
    # with no internet at all, every known card still got its set's name, rarity and a price
    assert (got[0]["Set name"], got[0]["Rarity"], got[0]["Purchase price"], got[0]["Price CAD"]) == (
        "Magic 2011", "common", "1.00", "1.00")
    assert (got[3]["Rarity"], got[3]["Purchase price"], got[3]["Price CAD"]) == ("common", "", "0.60")   # Séance foil: "abc"
    assert (got[5]["Purchase price"], got[5]["Price CAD"]) == ("", "0.08")           # +2 Mace: paid in USD, not kept
    assert (got[11]["Purchase price"], got[11]["Price CAD"]) == ("", "120.00")       # below zero: not kept
    assert "_import_index" not in scanner.matcher.__dict__                   # let go of after the import


def test_rows_that_arent_cards_are_left_out_when_asked(db):  # noqa: F811
    calls = []
    _, client = make(db, scryfall(calls=calls))
    p = client.post(URL, json={"csv": MESSY, "preview": True}).get_json()
    assert by_line(p["problems"])[10] == ["unknown"] and (p["unknown"], p["unknown_cards"]) == (1, 1)
    why = {(x["line"], x["kind"]): x["why"] for x in p["problems"]}
    assert why[(10, "unknown")] == "No card is called this. Closest name: Lightning Bolt"
    assert why[(14, "printing")] == ("C21 #999 isn't a printing of Sol Ring in the card database, and Scryfall "
                                     "doesn't know it either. It comes in as C21 #263")
    asked = [i for _, body in calls for i in body["identifiers"]]
    assert {"name": "Lightnin Bolt"} in asked and {"set": "c21", "collector_number": "999"} in asked
    assert not any(i.get("name") == "Lightning Bolt" for i in asked)        # what the database knows isn't asked about
    assert not rows()

    mend = client.post(URL, json={"csv": MESSY, "to_mend": True})
    assert mend.status_code == 200 and 'filename="rows-to-fix.csv"' in mend.headers["Content-Disposition"]
    table = list(csv.reader(io.StringIO(mend.get_data(as_text=True))))
    assert table[0] == MESSY.splitlines()[0].split(",") + ["Problem"]
    assert [(r[0], r[-1]) for r in table[1:]] == [
        ("", "Line 3: This row has no card name"),
        ("Sol Ring", "Line 4: The quantity is 0, so there is no card to add"),
        ("Lightnin Bolt", "Line 10: No card is called this. Closest name: Lightning Bolt")]
    assert all(len(r) == len(table[0]) for r in table)
    # put right, that file imports: the Problem column is just one more column nobody reads
    fixed = mend.get_data(as_text=True).replace("\n,M11", "\nLightning Bolt,M11").replace(",0,normal", ",1,normal").replace(
        "Lightnin Bolt", "Lightning Bolt")
    again = client.post(URL, json={"csv": fixed, "preview": True}).get_json()
    assert (again["rows"], again["cards"], again["problems"]) == (3, 3, [])

    js = client.post(URL, json={"csv": MESSY, "name": "Messy", "skip_unknown": True}).get_json()
    assert (js["cards"], js["left_out"], js["by_name"]) == (10010, 3, 0)
    assert len(rows()) == 11 and "Lightnin Bolt" not in [r["Name"] for r in rows()]
    # not asked to: it comes in by its name, as it always did
    js = client.post(URL, json={"csv": "Name,Quantity\nLightnin Bolt,2\n", "name": "Typo"}).get_json()
    assert (js["cards"], js["left_out"], js["by_name"]) == (2, 0, 1) and rows()[-1]["Name"] == "Lightnin Bolt"
    # a file of nothing but those
    r = client.post(URL, json={"csv": "Name,Quantity\nLightnin Bolt,2\n", "skip_unknown": True})
    assert r.status_code == 400 and "nothing was imported" in r.get_json()["error"]
    assert client.post(URL, json={"csv": "Name,Quantity\nSol Ring,2\n", "to_mend": True}).status_code == 404


def test_scryfall_is_asked_only_about_what_the_database_doesnt_have(db):  # noqa: F811
    lotus = card_json("aaaaaaaa-0000-4000-8000-000000000001", "Black Lotus", "lea", "232")
    ring = card_json(IDS[("Sol Ring", "c21", "263")], "Sol Ring", "c21", "263")
    calls = []
    live = scryfall([lotus, ring], calls)
    scanner, client = make(db, live)
    text = ("Name,Set code,Collector number,Quantity\nBlack Lotus,LEA,232,1\nSol Ring,LTC,284,1\n"
            "Lightning Bolt,M11,146,3\nSol Ring,,,2\n")
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert p["online"] is True
    assert by_line(p["problems"]) == {3: ["printing"]}
    assert p["problems"][0]["why"] == "Scryfall has no Sol Ring at LTC #284. It comes in as Sol Ring, C21 #263"
    asked = [i for _, body in calls for i in body["identifiers"]]
    assert {"set": "lea", "collector_number": "232"} in asked
    assert not any(i.get("collector_number") == "146" for i in asked)       # in the database: no question
    assert {"name": "Sol Ring"} in asked and len([i for i in asked if i == {"name": "Sol Ring"}]) == 1   # only the LTC row
    calls.clear()

    js = client.post(URL, json={"csv": text, "name": "Mix", "skip_unknown": True}).get_json()
    assert (js["cards"], js["left_out"], js["by_name"]) == (7, 0, 0)
    got = rows()
    assert [(r["Name"], r["Set code"], r["Collector number"], r["Scryfall ID"] != "") for r in got] == [
        ("Black Lotus", "LEA", "232", True), ("Sol Ring", "C21", "263", True), ("Lightning Bolt", "M11", "146", True),
        ("Sol Ring", "C21", "263", True)]
    assert scanner.matcher.find_card(lotus["id"]).name == "Black Lotus"      # remembered: it has a picture now
    # today's prices of the cards the database settled are fetched after the import, not during it
    for t in threading.enumerate():
        if t.name == "import-prices":
            t.join(5)
    assert live.priced_at(IDS[("Lightning Bolt", "m11", "146")]) is None     # (the stand-in doesn't know that card)
    assert live.priced_at(ring["id"]) and live.priced_at(lotus["id"])


def test_scryfalls_answer_is_checked_against_the_name(db):  # noqa: F811
    lotus = card_json("aaaaaaaa-0000-4000-8000-000000000001", "Black Lotus", "lea", "232")
    mox = card_json("aaaaaaaa-0000-4000-8000-000000000002", "Mox Pearl", "new", "7")
    scanner, client = make(db, scryfall([lotus, mox]))
    text = ("Name,Set code,Collector number,Quantity\n"
            "Sol Ring,NEW,7,1\n"           # the database knows Sol Ring; Scryfall says NEW #7 is another card
            "Blak Lotus,LEA,232,1\n"       # nobody knows this name; the set and number are a card
            "Black Lotus,LEA,999,1\n"      # Scryfall knows the name, not that printing
            "Mox Pearl,NEW,7,2\n")         # a card newer than the database: no trouble at all
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    why = {x["line"]: (x["kind"], x["why"]) for x in p["problems"]}
    assert why == {
        2: ("mixed", "NEW #7 is Mox Pearl. This comes in as Sol Ring, C21 #263"),
        3: ("renamed", "LEA #232 is Black Lotus, so it comes in as Black Lotus"),
        4: ("printing", "Scryfall has no Black Lotus at LEA #999. It comes in as Black Lotus, LEA #232")}
    assert (p["unknown"], p["left_out"]) == (0, 0)
    js = client.post(URL, json={"csv": text, "name": "Checked", "skip_unknown": True}).get_json()
    assert (js["cards"], js["left_out"], js["by_name"], js["other_printing"]) == (5, 0, 0, 2)
    assert [(r["Name"], r["Set code"], r["Collector number"], r["Quantity"]) for r in rows()] == [
        ("Sol Ring", "C21", "263", "1"), ("Black Lotus", "LEA", "232", "1"), ("Black Lotus", "LEA", "232", "1"),
        ("Mox Pearl", "NEW", "7", "2")]


def test_an_import_doesnt_stop_when_scryfall_does(db):  # noqa: F811
    """Scryfall not answering used to leave every row after that point without its card."""
    calls = []
    scanner, client = make(db, Live(fake_fetch({}, calls)))       # every request fails
    text = "Name,Set code,Collector number,Quantity\nLightnin Bolt,,,1\nSol Ring,C21,263,1\nIsland,FDN,276,4\nSol Ring,,,1\n"
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert by_line(p["problems"]) == {2: ["unchecked"]} and p["unknown"] == 0
    assert p["problems"][0]["why"] == "It isn't in the card database, and Scryfall didn't answer. Closest name: Lightning Bolt"
    js = client.post(URL, json={"csv": text, "name": "Down", "skip_unknown": True}).get_json()
    assert (js["cards"], js["left_out"], js["by_name"]) == (7, 0, 1)        # nobody could say it isn't a card: kept
    assert [(r["Name"], r["Collector number"], bool(r["Scryfall ID"])) for r in rows()] == [
        ("Lightnin Bolt", "", False), ("Sol Ring", "263", True), ("Island", "276", True), ("Sol Ring", "263", True)]


def test_a_long_list_of_doubts_waits_for_the_import(db):  # noqa: F811
    calls = []
    _, client = make(db, scryfall(calls=calls))
    text = "Name,Quantity\n" + "".join(f"Made Up Card {n},1\n" for n in range(vault.ASK_MOST + 1)) + "Sol Ring,1\n"
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert not calls                                               # a preview has to come back at once
    assert p["kinds"] == [{"kind": "unchecked", "label": "Not in the card database", "rows": vault.ASK_MOST + 1}]
    assert p["problems"][0]["why"] == "It isn't in the card database. Scryfall is asked when you import"
    assert (p["unknown"], p["problem_rows"]) == (0, vault.ASK_MOST + 1)
    js = client.post(URL, json={"csv": text, "name": "Long", "skip_unknown": True}).get_json()
    assert (js["cards"], js["left_out"]) == (1, vault.ASK_MOST + 1) and [r["Name"] for r in rows()] == ["Sol Ring"]
    assert len([1 for _, body in calls if "name" in body["identifiers"][0]]) == 3     # 152 names, 75 at a time


def test_only_so_many_rows_are_listed_but_all_are_counted(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(vault, "PROBLEMS_SHOWN", 30)
    _, client = make(db)
    text = "Name,Quantity,Purchase price\n" + "Sol Ring,many,oops\n" * 100 + ",1,\n"
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert {k["kind"]: k["rows"] for k in p["kinds"]} == {"empty": 1, "quantity": 100, "price": 100}
    shown = {}
    for x in p["problems"]:
        shown[x["kind"]] = shown.get(x["kind"], 0) + 1
    assert shown == {"empty": 1, "quantity": 29, "price": 20}        # the room that is left, and never under 20 a kind
    assert p["problem_rows"] == 101


def test_lines_keep_the_numbers_they_have_in_the_file(db):  # noqa: F811
    _, client = make(db)
    text = 'sep=;\n\nName;Quantity;Tags\nSol Ring;1;"a\nb"\n;2;\nLightnin Bolt;1;\n'
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert by_line(p["problems"]) == {6: ["empty"], 7: ["unchecked"]}
    mend = client.post(URL, json={"csv": text, "to_mend": True}).get_data(as_text=True)
    assert mend == "sep=;\nName;Quantity;Tags;Problem\n;2;;Line 6: This row has no card name\n"
    spaced = "\n\n\nName,Quantity\r\nSol Ring,1\r\n\r\nNope Nope,1\r\n"
    assert by_line(client.post(URL, json={"csv": spaced, "preview": True}).get_json()["problems"]) == {7: ["unchecked"]}


def test_a_pasted_list_is_checked_the_same_way(db):  # noqa: F811
    _, client = make(db, scryfall())
    text = "// my list\n\nDeck\n4 Lightning Bolt\n0 Sol Ring\n2 Lightnin Bolt (M11)\n1 Hazmat Suit (Used)\n1 Sol Ring [C21]\n"
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert (p["app"], p["rows"], p["cards"]) == ("a list of cards", 4, 8)
    assert by_line(p["problems"]) == {5: ["none"], 6: ["unknown"]}
    assert p["problems"][1]["text"] == "Lightnin Bolt"
    mend = client.post(URL, json={"csv": text, "to_mend": True})
    assert 'filename="lines-to-fix.txt"' in mend.headers["Content-Disposition"]
    assert mend.get_data(as_text=True) == (
        "# Line 5: The quantity is 0, so there is no card to add\n0 Sol Ring\n"
        "# Line 6: No card is called this. Closest name: Lightning Bolt\n2 Lightnin Bolt (M11)\n")
    fixed = mend.get_data(as_text=True).replace("0 Sol", "1 Sol").replace("Lightnin ", "Lightning ")
    again = client.post(URL, json={"csv": fixed, "preview": True}).get_json()       # the # lines are skipped
    assert (again["rows"], again["cards"], again["problems"]) == (2, 3, [])
    client.post(URL, json={"csv": text, "name": "List", "skip_unknown": True})
    assert [(r["Name"], r["Set code"], r["Collector number"], r["Quantity"]) for r in rows()] == [
        ("Lightning Bolt", "CLU", "141", "4"),              # by its name alone: the regular printing that costs least
        ("Hazmat Suit (Used)", "UST", "57", "1"),           # "(Used)" is the end of its name, not a set
        ("Sol Ring", "C21", "263", "1")]                    # the set it names, though the line has no number


def test_a_set_given_by_its_name_is_found(db):  # noqa: F811
    """Deckbox writes the set's name. The printing used to be lost: any Sol Ring came in."""
    _, client = make(db)
    text = ("Count,Tradelist Count,Name,Edition,Card Number,Condition,Language,Foil\n"
            "1,0,Sol Ring,The List,C21-263,Played,English,foil\n"
            "2,0,Lightning Bolt,Ravnica: Clue Edition,141,Near Mint,German,\n"
            "1,0,Lightning Bolt,Magic 2015 Core Set,146,Heavily Played,English,\n")
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert p["app"] == "Deckbox" and by_line(p["problems"]) == {4: ["printing"]}
    assert p["problems"][0]["why"] == ("Magic 2015 Core Set #146 isn't a printing of Lightning Bolt in the card "
                                       "database. It comes in as CLU #141")
    client.post(URL, json={"csv": text, "name": "Deckbox"})
    assert [(r["Set code"], r["Collector number"], r["Foil"], r["Condition"], r["Language"]) for r in rows()] == [
        ("PLST", "C21-263", "foil", "MP", ""), ("CLU", "141", "normal", "", "DE"), ("CLU", "141", "normal", "HP", "")]


def test_tags_and_each_apps_own_words_come_in(db):  # noqa: F811
    _, client = make(db)
    moxfield = ('"Count","Tradelist Count","Name","Edition","Condition","Language","Foil","Tags","Last Modified",'
                '"Collector Number","Alter","Proxy","Purchase Price"\n'
                '"1","0","Borborygmos, Enraged","gtc","Near Mint","English","foil","Cube, Trade, Cube","","147","False","False",""\n')
    client.post(URL, json={"csv": moxfield, "name": "Mox"})
    assert rows()[0]["Tags"] == "Cube, Trade" and rows()[0]["Scryfall ID"] == IDS[("Borborygmos, Enraged", "gtc", "147")]
    # ManaBox's "played" is its grade below "good"; everyone else's "Played" is moderately played
    manabox = ("Name,Set code,Collector number,Quantity,Condition,Purchase price currency\n"
               "Sol Ring,C21,263,1,played,\nSol Ring,C21,263,1,good,\nSol Ring,C21,263,1,poor,\n")
    cards, app_name = vault.read_import(manabox)
    assert app_name == "ManaBox" and [c["cond"] for c in cards] == ["HP", "MP", "DMG"]
    other, _ = vault.read_import("Name,Quantity,Condition\nSol Ring,1,Played\n")
    assert other[0]["cond"] == "MP"


def test_the_scryfall_id_says_which_card(db):  # noqa: F811
    _, client = make(db)
    signet = IDS[("Arcane Signet", "c21", "264")]
    text = f"Name,Scryfall ID,Quantity\nSol Ring,{signet},1\nArcane Signet,{signet},1\nAnneau solaire,{signet},1\n"
    p = client.post(URL, json={"csv": text, "preview": True}).get_json()
    assert by_line(p["problems"]) == {2: ["id"]}
    assert p["problems"][0]["why"] == "The Scryfall ID on this row is Arcane Signet, so it comes in as Arcane Signet"
    client.post(URL, json={"csv": text, "name": "Ids"})
    assert [r["Name"] for r in rows()] == ["Arcane Signet"] * 3


def test_the_card_index_is_made_again_when_cards_are_added(db):  # noqa: F811
    first = vault.card_index(db)
    assert vault.card_index(db) is first
    assert first["names"]["lim dul s vault"] == "Lim-Dûl's Vault" and first["names"]["aether vial"] == "Æther Vial"
    assert first["names"]["ice"] == "Fire // Ice" and first["set_names"]["ravnica clue edition"] == "CLU"
    assert first["at"][("PLST", "c21-263")][1] == "Sol Ring" and len(first["of"]["Island"]) == 2
    assert vault.closest_name(first, "Jace the Mind Sculpter") == "Jace, the Mind Sculptor"
    assert vault.closest_name(first, "Zzzzzzzz") == "" and vault.closest_name(first, "Sol") == ""
    from mtgscanner.database import Card
    db.remember(Card("aaaaaaaa-0000-4000-8000-000000000009", "Black Lotus", "lea", "Limited Edition Alpha", "232",
                     "rare", "", None, None))
    again = vault.card_index(db)
    assert again is not first and again["at"][("LEA", "232")][1] == "Black Lotus"
    vault.forget_index(db)
    assert "_import_index" not in db.__dict__


def test_the_card_index_is_let_go_a_while_after_a_preview(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(vault, "KEEP_INDEX", 0.05)
    _, client = make(db)
    client.post(URL, json={"csv": "Name,Quantity\nSol Ring,1\n", "preview": True})
    assert "_import_index" in db.__dict__                     # kept for the import that usually follows
    timer = db.__dict__["_import_index_timer"]
    timer.join(5)
    assert "_import_index" not in db.__dict__ and "_import_index_timer" not in db.__dict__
    # ... and an import lets go of it at once, with no timer left waiting
    monkeypatch.setattr(vault, "KEEP_INDEX", 600)
    client.post(URL, json={"csv": "Name,Quantity\nSol Ring,1\n", "preview": True})
    waiting = db.__dict__["_import_index_timer"]
    client.post(URL, json={"csv": "Name,Quantity\nSol Ring,1\n", "name": "One"})
    waiting.join(5)
    assert not waiting.is_alive() and "_import_index" not in db.__dict__ and "_import_index_timer" not in db.__dict__


def test_every_kind_of_trouble_has_a_name():
    notes = vault.Notes()
    for kind in vault.KINDS:
        notes.add(1, "x", kind, "why")
    assert {n["kind"] for n in notes} == set(vault.KINDS)
    assert len(CARDS) == len(IDS) and card_id(1) in IDS.values()
