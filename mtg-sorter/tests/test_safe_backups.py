"""Backups you can trust: every backup is read back before it counts, Home shows the last
good one, a backup is saved at the first start of a new version, and deleted cards wait 30
days in Recently deleted."""

import json
import zipfile
from datetime import datetime, timedelta

import pytest

from mtgscanner import backups, config, library, system, trash
from test_backups import client, data  # noqa: F401  (fixtures)
from test_scanner import db  # noqa: F401  (a fixture)

ROWS = ("Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Tags,Purchase price\n"
        "Bolt,3,lea,161,normal,id1,burn,2.5\n"
        "Island,2,lea,290,normal,id2,,\n"
        "Bolt,1,m10,146,foil,id3,,\n")


@pytest.fixture
def cards(data):  # noqa: F811
    (data / "collection.csv").write_text(ROWS)
    return data / "collection.csv"


def facts(path):
    with zipfile.ZipFile(path) as z:
        return json.loads(z.comment.decode())


# --- Checked backups ---------------------------------------------------------------------

def test_a_saved_backup_is_read_back_and_says_how_many_cards_it_holds(cards, data):  # noqa: F811
    (data / "users" / "sam").mkdir(parents=True)
    (data / "users" / "sam" / "collection.csv").write_text("Name,Quantity\nForest,4\n")
    path = backups.make(with_cards=False)
    f = facts(path)
    assert f["checked"] and f["cards"] == 3 + 2 + 1 + 4      # everyone's, copies counted
    assert f["made_on"] in ("pi", "server") and f["sortr"] == 1   # what was there before stays
    listed = backups.kept()[0]
    assert listed["checked"] and listed["card_count"] == 10


def test_a_backup_that_cant_be_read_back_is_not_kept(cards, data, monkeypatch):  # noqa: F811
    def broken(**_):
        yield b"PK\x03\x04 not really a zip"
    monkeypatch.setattr(system, "backup_chunks", broken)
    with pytest.raises(OSError):
        system.save_backup(data / "backups" / "x.zip")
    assert not list((data / "backups").glob("x.zip*"))


def test_the_copy_before_a_restore_is_checked_too(client, cards, data):  # noqa: F811
    good = backups.make(with_cards=False)
    r = client.post("/api/system/restore", json={"name": good.name})
    assert r.status_code == 200, r.get_json()
    before = sorted((data / "backups").glob("before-restore-*.zip"))
    assert before and facts(before[-1])["checked"]


# --- Before an update ---------------------------------------------------------------------

def test_a_new_version_saves_a_backup_once_before_anything_changes(cards, data):  # noqa: F811
    first = backups.before_update("aaaaaaa")
    assert first and first.name.startswith("before-update-") and facts(first)["checked"]
    with zipfile.ZipFile(first) as z:
        assert "cards.db" not in z.namelist() and "collection.csv" in z.namelist()
    assert backups.before_update("aaaaaaa") is None            # the same version again: nothing
    assert (data / "backups" / backups.VERSION_FILE).read_text().strip() == "aaaaaaa"
    assert backups.kept()[0]["label"] == "Before an update"


def test_no_backup_before_an_update_for_runs_from_the_source_or_an_empty_machine(data, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MTG_VERSION", raising=False)
    assert backups.before_update() is None
    (data / "collection.csv").unlink()
    assert backups.before_update("bbbbbbb") is None            # nothing to keep yet
    assert not list((data / "backups").glob("before-update-*"))


def test_only_the_last_five_backups_before_an_update_are_kept(cards, data, monkeypatch):  # noqa: F811
    stamps = iter(f"2026121{i}-120000" for i in range(8))
    real = system.time.strftime
    monkeypatch.setattr(system.time, "strftime",
                        lambda fmt, *a: fmt.replace("%Y%m%d-%H%M%S", next(stamps)) if "%Y%m%d-%H%M%S" in fmt else real(fmt, *a))
    for i in range(8):
        backups.before_update(f"v{i}")
    assert len(list((data / "backups").glob("before-update-*.zip"))) == 5


# --- Home ----------------------------------------------------------------------------------

def test_home_shows_the_owner_the_last_good_backup(client, cards, data):  # noqa: F811
    assert client.get("/api/home").get_json()["backup"]["none"]
    backups.make(with_cards=False)
    b = client.get("/api/home").get_json()["backup"]
    assert b["cards"] == 6 and b["kept"] == 1 and not b["late"] and b["label"] == "Daily backup"


def test_a_backup_from_before_the_check_doesnt_count_as_good(cards, data):  # noqa: F811
    (data / "backups").mkdir()
    with zipfile.ZipFile(data / "backups" / "auto-2026-12-01.zip", "w") as z:
        z.writestr("collection.csv", ROWS)
    assert backups.kept()[0]["checked"] is False
    assert backups.last_good() is None


# --- Recently deleted -----------------------------------------------------------------------

def test_deleting_a_card_keeps_it_and_put_back_brings_it_back_as_it_was(cards):
    assert library.set_quantity(cards, "id1#normal", 0)
    assert "Bolt,3,lea" not in cards.read_text()
    [entry] = trash.listing(cards)
    assert entry["why"] == "Deleted" and entry["copies"] == 3 and entry["names"] == ["Bolt"]
    assert trash.put_back(cards, entry["id"]) == 3
    row = next(r for r in library.read_rows(cards) if r["Scryfall ID"] == "id1")
    assert row["Quantity"] == "3" and row["Tags"] == "burn" and row["Purchase price"] == "2.5"
    assert trash.listing(cards) == [] and trash.put_back(cards, entry["id"]) == 0   # once only


def test_one_fewer_keeps_just_the_one_copy(cards):
    library.change_quantity(cards, "id1#normal", -1)
    [entry] = trash.listing(cards)
    assert entry["why"] == "Fewer copies" and entry["copies"] == 1
    trash.put_back(cards, entry["id"])
    assert sum(int(r["Quantity"]) for r in library.read_rows(cards) if r["Scryfall ID"] == "id1") == 3


def test_more_copies_isnt_a_delete(cards):
    library.set_quantity(cards, "id2#normal", 5)
    assert trash.listing(cards) == []


def test_many_at_once_and_a_removed_import_are_kept_too(client, cards, data):  # noqa: F811
    deleted, _ = library.delete_many(cards, {"id1#normal": 3, "id3#foil": 1})
    assert deleted == 2
    [entry] = trash.listing(cards)
    assert entry["copies"] == 4 and entry["why"] == "Deleted 2 at once"
    with cards.open("a") as f:
        f.write("Sol Ring,1,c21,263,normal,id9,,\n")
    rows = library.read_rows(cards)
    for r in rows:
        r["Source"] = "Moxfield" if r["Name"] == "Sol Ring" else ""
    library.write_rows(cards, rows)
    assert client.post("/api/sources/remove", json={"name": "Moxfield"}).status_code == 200
    assert trash.listing(cards)[0]["why"] == "Removed the import Moxfield"


def test_the_trash_forgets_after_30_days(cards, data):  # noqa: F811
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    (data / trash.NAME).write_text(json.dumps([{"id": "x", "at": old, "why": "Deleted", "rows": [{"Name": "Old"}]}]))
    assert trash.listing(cards) == [] and trash.put_back(cards, "x") == 0
    library.set_quantity(cards, "id2#normal", 0)
    assert [e["id"] for e in json.loads((data / trash.NAME).read_text())] != ["x"]   # gone from the file too


def test_the_collection_page_lists_and_puts_back(client, cards):
    r = client.post("/api/collection/edit", json={"key": "id2#normal", "delete": True, "seen": 2})
    assert r.status_code == 200
    listed = client.get("/api/collection/trash").get_json()
    assert listed["keep_days"] == 30 and listed["deleted"][0]["names"] == ["Island"]
    r = client.post("/api/collection/trash/restore", json={"id": listed["deleted"][0]["id"]})
    assert r.status_code == 200 and r.headers["X-Put-Back"] == "2"
    assert "cards" in r.get_json() and "Island,2,lea" in cards.read_text()
    assert client.post("/api/collection/trash/restore", json={"id": "nope"}).status_code == 404


def test_each_member_has_their_own_trash(data):  # noqa: F811
    theirs = data / "users" / "sam" / "collection.csv"
    assert trash.path_for(theirs) == data / "users" / "sam" / "trash.json"
    assert trash.path_for(config.COLLECTION_CSV) == data / "trash.json"
    assert "trash.json" in system.BACKUP_FILES


def test_no_sorting_machine_hides_its_pages_for_everyone(client, data):  # noqa: F811
    from mtgscanner import prefs
    assert client.get("/api/system/machine").get_json() == {"hidden": False}
    assert "machine" not in prefs.lacks()
    assert client.post("/api/system/machine", json={"hidden": True}).get_json() == {"hidden": True}
    assert "machine" in prefs.lacks() and client.get("/api/me").get_json()["no_machine"] is True
    assert "lacks-machine" in client.get("/").get_data(as_text=True) or "machine" in json.dumps(prefs.lacks())
    assert client.post("/api/system/machine", json={"hidden": "yes"}).status_code == 400
    assert "no_machine.json" in system.BACKUP_FILES
