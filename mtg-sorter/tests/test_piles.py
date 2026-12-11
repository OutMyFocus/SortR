"""Each account's own piles for the cards it scans by hand: the same rules as the sorter's
bins, kept with its cards. The machine and everyone else stay on the sorter's bins."""

import csv

from mtgscanner import logins, sort_rules
from test_accounts import app, device, names, turn_on  # noqa: F401  (app is a fixture)
from test_scan_account import phone
from test_scanner import db  # noqa: F401


def piles(**names_):
    """Everything in pile 4, called what the test says."""
    base = sort_rules.default_rules()
    return {**base, "rules": [], "fallback": 4, "names": {**base["names"], **{str(k[1:]): v for k, v in names_.items()}}}


def bins_of(path):
    return [r["Bin"] for r in csv.DictReader(path.open())]


def test_a_member_makes_piles_and_hand_scans_go_by_them(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    start = sam.get("/api/piles").get_json()
    assert start["mode"] == "piles" and start["custom"] is False        # following the sorter's bins
    assert start["can"] == {"bins": False, "piles": True}
    assert start["rules"] == nic.get("/api/bins").get_json()["rules"]
    assert start["trays"] == [1, 2, 3, 4] and start["fallback_tray"] is None

    saved = sam.post("/api/piles", json=piles(p4="Sam's keepers")).get_json()
    assert saved["custom"] is True and saved["rules"]["names"]["4"] == "Sam's keepers"
    assert (tmp_path / "users" / "sam" / sort_rules.OWN_NAME).exists()
    assert not sort_rules.machine_file().exists()                       # the sorter's bins weren't touched
    assert nic.get("/api/bins").get_json()["rules"]["fallback"] != 4

    # Sam's phone: the card's pile on the page, and in the collection once it's saved.
    head = {"X-Scanner": "sam-phone"}
    phone(sam, "sam-phone")
    state = sam.post("/api/add", json={"id": "id3"}, headers=head).get_json()
    assert state["piles"] is True and state["bin_names"]["4"] == "Sam's keepers"
    assert state["session"][0]["bin"] == 4
    assert bins_of(tmp_path / "users" / "sam" / "collection.csv") == ["Sam's keepers"]
    assert sam.get("/api/collection").get_json()["cards"][0]["bin"] == 4
    sam.post("/api/camera/release", json={"token": "sam-phone"}, headers=head)

    # Nic made none: his cards and his phone go by the sorter's bins.
    head = {"X-Scanner": "nic-phone"}
    phone(nic, "nic-phone")
    state = nic.post("/api/add", json={"id": "id3"}, headers=head).get_json()
    assert state["piles"] is False and state["session"][0]["bin"] != 4
    nic.post("/api/camera/release", json={"token": "nic-phone"}, headers=head)


def test_the_machine_keeps_its_bins_whoever_has_piles(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert nic.post("/api/piles", json=piles(p4="Nic's table")).status_code == 200
    assert (tmp_path / sort_rules.OWN_NAME).exists()                    # the owner's, next to his cards
    # The machine's camera (no phone): the sorter's bins.
    state = nic.post("/api/add", json={"id": "id3"}).get_json()
    assert state["piles"] is False and state["session"][0]["bin"] != 4
    assert "Nic's table" not in bins_of(tmp_path / "collection.csv")
    # His own phone: his piles.
    head = {"X-Scanner": "nic-phone"}
    phone(nic, "nic-phone")
    state = nic.post("/api/add", json={"id": "id2"}, headers=head).get_json()
    assert state["piles"] is True and state["session"][0]["bin"] == 4
    nic.post("/api/camera/release", json={"token": "nic-phone"}, headers=head)
    # The Bins page still edits the sorter's bins, and a sort run still reads them.
    assert nic.get("/api/bins").get_json()["mode"] == "bins"
    assert nic.get("/api/bins").get_json()["rules"]["names"]["4"] != "Nic's table"
    assert sort_rules.machine_rules()["names"]["4"] != "Nic's table"
    assert sort_rules.load()["names"]["4"] != "Nic's table"            # outside a request: the machine


def test_dropping_piles_follows_the_sorter_again(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/piles", json=piles(p4="Sam's keepers"))
    back = sam.post("/api/piles/reset", json={}).get_json()
    assert back["custom"] is False and back["rules"]["names"]["4"] != "Sam's keepers"
    assert not (tmp_path / "users" / "sam" / sort_rules.OWN_NAME).exists()
    # A try-out isn't saved.
    tried = sam.post("/api/piles/preview", json=piles(p4="Maybe")).get_json()
    assert tried["rules"]["names"]["4"] == "Maybe" and tried["custom"] is False
    assert sam.post("/api/piles", json={"rules": "nonsense"}).status_code == 400


def test_who_may_change_what(app, tmp_path):  # noqa: F811
    assert logins.needed("POST", "/api/piles") == "scan"
    assert logins.needed("POST", "/api/piles/reset") == "scan"
    assert logins.needed("POST", "/api/piles/preview") == ""
    assert logins.needed("POST", "/api/bins") == "machine"
    c = device(app)                                                     # accounts off: nobody to own piles
    assert c.get("/api/piles").status_code == 400
    assert c.get("/api/bins").get_json()["can"] == {"bins": True, "piles": False}
    nic, sam = turn_on(app, tmp_path)
    assert sam.post("/api/bins", json=piles()).status_code == 403       # the sorter's bins aren't Sam's
    assert nic.get("/api/bins").get_json()["can"] == {"bins": True, "piles": True}
