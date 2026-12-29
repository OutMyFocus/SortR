"""The app keeping itself up to date: the server's updater and what the app tells it, open
pages noticing a new version, and the daily price check of the valuable cards."""

import json
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import WEB, Scanner, create_app
from mtgscanner import ca_prices, config, exact, system, vault
from test_scanner import db  # noqa: F401  (db is a fixture)

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "VAULT_PRICES", tmp_path / "vault_prices.json")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(system, "UPDATE_STATUS", tmp_path / "update_status.json")
    monkeypatch.setattr(system, "_held", [0.0])
    return tmp_path


def make(db):  # noqa: F811
    scanner = Scanner(db, None, source=None)
    return scanner, create_app(scanner).test_client()


def report(result="up to date", message="Up to date (version abc1234).", ago=60, by="unraid"):
    when = (datetime.now().astimezone() - timedelta(seconds=ago)).isoformat(timespec="seconds")
    system.UPDATE_STATUS.write_text(json.dumps({"result": result, "message": message, "time": when, "commit": "abc1234", "by": by}))


# --- Open pages and the version ------------------------------------------------------------

def test_every_api_answer_says_which_version_sent_it(db):  # noqa: F811
    _, client = make(db)
    r = client.get("/api/me")
    assert r.headers["X-SortR-Version"] == system.APP_VERSION and system.APP_VERSION
    assert client.get("/api/me", headers={"If-None-Match": r.headers["ETag"]}).headers["X-SortR-Version"]   # a 304 too
    assert "X-SortR-Version" not in client.get("/static/shell.js").headers


def test_the_frame_reloads_a_page_from_the_version_before():
    js = (WEB / "shell.js").read_text()
    assert 'sawVersion(r.headers.get("X-SortR-Version"))' in js
    assert "window.MTGUnsaved?.()" in js                      # never over changes not saved
    assert "window.MTGUnsaved = " in (WEB / "bins.js").read_text()


# --- The server's updater ------------------------------------------------------------------

def test_the_updater_script_is_sound():
    script = DEPLOY / "unraid" / "auto-update.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    text = script.read_text()
    assert "update_container" in text and "update_hold" in text and '"by": "unraid"' in text


def test_scanning_holds_an_update_back(tmp_path):
    system.hold_updates()
    hold = tmp_path / "update_hold"
    assert hold.exists()
    first = hold.stat().st_mtime_ns
    system.hold_updates()                                     # asked again at once: not touched every time
    assert hold.stat().st_mtime_ns == first


def test_maintenance_knows_the_server_updates_itself(monkeypatch):
    monkeypatch.setattr(system, "IN_DOCKER", True)
    monkeypatch.setattr(system, "HOST_BRIDGE", False)
    monkeypatch.setattr(system, "auto_updates_on", lambda: None)
    off = system.updates_check()
    assert off["state"] == "off" and "Check for updates" in off["fix"]
    report()
    assert system.server_updates_itself()
    ok = system.updates_check()
    assert ok["state"] == "ok" and "every 5 minutes" in ok["summary"]
    report(result="failed", message="Couldn't download the newest version. Is the internet up?")
    assert system.updates_check()["state"] == "warn"
    report(ago=3 * 3600)                                      # the updater went quiet: it's off again
    assert not system.server_updates_itself() and system.updates_check()["state"] == "off"
    report(by="")                                             # the Pi's own updater writes this file too
    assert not system.server_updates_itself()


# --- Prices -------------------------------------------------------------------------------

def test_valuable_cards_are_priced_again_every_day(db, monkeypatch):  # noqa: F811
    scanner, client = make(db)
    weekly = vault.Weekly(scanner)
    (config.DATA_DIR / "carddb.json").write_text("{}")
    two_days = (datetime.now() - timedelta(days=2))
    old = two_days.date().isoformat()
    ca_prices.save({"rules": exact.RULES, "checked": two_days.isoformat(timespec="seconds"), "prices": {"Sol Ring": {}},
                    "printings": {"Mana Crypt|2XM|270|0": [240.0, 1, "Face to Face Games", old],
                                  "Sol Ring|C21|263|0": [0.5, 1, "Face to Face Games", old],
                                  "Rhystic Study|PCY|45|0": [61.0, 1, "Face to Face Games", time.strftime("%Y-%m-%d")]}})
    assert weekly.due() == "valuable"

    asked = []

    def price(shop, key, set_name="", base=None, finishes=None, japanese=False):
        asked.append(key)
        return [255.0, 1, "Face to Face Games"]
    monkeypatch.setattr(ca_prices, "printing_price", price)
    assert weekly._valuable(shop=object()) == 1
    assert asked == ["Mana Crypt|2XM|270|0"]                  # not the 50 cent card, not the one found today
    saved = ca_prices.load()["printings"]
    assert saved["Mana Crypt|2XM|270|0"][:3] == [255.0, 1, "Face to Face Games"]
    assert saved["Sol Ring|C21|263|0"][0] == 0.5

    weekly._note("valuable_checked", "1 card")
    assert weekly.due() is None                               # once a day
    auto = {a["key"]: a for a in client.get("/api/vault").get_json()["auto"]}
    assert {"stores", "valuable", "scryfall", "rate", "carddb", "app", "pages"} <= set(auto)
    assert auto["valuable"]["last"] and auto["app"]["state"] == "off"


def test_a_store_that_does_not_answer_keeps_the_price(db, monkeypatch):  # noqa: F811
    scanner, _ = make(db)
    weekly = vault.Weekly(scanner)
    old = (datetime.now() - timedelta(days=2)).date().isoformat()
    ca_prices.save({"rules": exact.RULES, "checked": old + "T08:00:00", "prices": {},
                    "printings": {"Mana Crypt|2XM|270|0": [240.0, 1, "Face to Face Games", old],
                                  "The One Ring|LTR|246|0": [90.0, 1, "Face to Face Games", old]}})
    answers = {"Mana Crypt|2XM|270|0": ca_prices.FAILED, "The One Ring|LTR|246|0": None}
    monkeypatch.setattr(ca_prices, "printing_price", lambda shop, key, *a: answers[key])
    assert weekly._valuable(shop=object()) == 0
    assert ca_prices.load()["printings"]["Mana Crypt|2XM|270|0"] == [240.0, 1, "Face to Face Games", old]
    assert "The One Ring|LTR|246|0" in ca_prices.load()["printings"]   # the weekly check decides, not this one


def _own(card_id, name, set_code, number, price):
    from mtgscanner.collection import add_card
    from mtgscanner.database import Card
    add_card(config.COLLECTION_CSV, Card(card_id, name, set_code, "", number, "rare", None, None, None),
             False, "1", (price, "Scryfall US price"))


def test_cards_added_since_the_weekly_check_get_a_store_price_the_next_day(db, monkeypatch):  # noqa: F811
    scanner, _ = make(db)
    weekly = vault.Weekly(scanner)
    (config.DATA_DIR / "carddb.json").write_text("{}")
    two_days = datetime.now() - timedelta(days=2)
    ca_prices.save({"rules": exact.RULES, "checked": two_days.isoformat(timespec="seconds"), "prices": {"Sol Ring": {}},
                    "printings": {"Sol Ring|C21|263|0": [0.5, 1, "Face to Face Games", two_days.date().isoformat()]}})
    _own("a" * 36, "Sol Ring", "C21", "263", 2.0)          # priced by the weekly check: not asked again
    _own("b" * 36, "Arcane Signet", "M3C", "283", 0.5)     # scanned since: no store price yet
    _own("c" * 36, "Odd Promo", "PLST", "9", 1.0)          # scanned since, no store lists it
    answers = {"Arcane Signet|M3C|283|0": [1.25, 1, "Face to Face Games"], "Odd Promo|PLST|9|0": None}
    asked = []

    def price(shop, key, set_name="", base=None, finishes=None, japanese=False):
        asked.append(key)
        return answers[key]
    monkeypatch.setattr(ca_prices, "printing_price", price)
    assert weekly.due() == "valuable"
    assert weekly._valuable(shop=object()) == 1
    assert sorted(asked) == ["Arcane Signet|M3C|283|0", "Odd Promo|PLST|9|0"]
    assert ca_prices.load()["printings"]["Arcane Signet|M3C|283|0"][:3] == [1.25, 1, "Face to Face Games"]

    weekly._note("valuable_checked", "1 card")
    assert weekly.due() is None
    _own("d" * 36, "Urborg, Tomb of Yawgmoth", "TSR", "287", 80.0)     # scanned a minute ago: priced within the hour
    answers["Urborg, Tomb of Yawgmoth|TSR|287|0"] = ca_prices.FAILED
    assert weekly.due() == "new"
    asked.clear()
    assert weekly._valuable(shop=object(), new_only=True) == 0 and asked == ["Urborg, Tomb of Yawgmoth|TSR|287|0"]
    assert weekly.due() == "new"                            # the store didn't answer: asked again
    answers["Urborg, Tomb of Yawgmoth|TSR|287|0"] = [99.99, 1, "Face to Face Games"]
    assert weekly._valuable(shop=object(), new_only=True) == 1 and weekly.due() is None

    asked.clear()                                           # the next day: the one no store lists isn't asked again
    assert weekly._valuable(shop=object()) == 0 and asked == []


def test_the_collection_value_is_noted_every_day_without_opening_the_page(db):  # noqa: F811
    from mtgscanner import library
    scanner, client = make(db)
    weekly = vault.Weekly(scanner)
    assert weekly.snapshot() == 0                           # nothing owned, nothing noted
    _own("b" * 36, "Arcane Signet", "M3C", "283", 0.5)
    assert weekly.snapshot() == 1
    days = library.load_history()
    assert list(days) == [datetime.now().date().isoformat()] and days[next(iter(days))]["cards"] == 1
    assert library.load_card_prices()["prices"]
    weekly._snapshot_now()
    auto = {a["key"]: a for a in client.get("/api/vault").get_json()["auto"]}
    assert auto["snapshot"]["last"] and auto["snapshot"]["every"].startswith("every day")
