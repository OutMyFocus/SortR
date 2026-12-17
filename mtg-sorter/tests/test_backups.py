"""Backups: what one holds, the one the app makes by itself every day, and the kept ones on
the Maintenance page."""

import ast
import io
import json
import re
import sqlite3
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import Scanner, create_app
from mtgscanner import backups, config, system
from mtgscanner.machine import Machine
from test_machine import FakeKit, FakeMotor
from test_scanner import db  # noqa: F401  (a fixture)

APP = Path(__file__).resolve().parent.parent


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(system, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(system, "ADMIN", str(tmp_path / "no-helper-here"))
    monkeypatch.delenv("MTG_BACKUP_DIR", raising=False)
    monkeypatch.delenv("MTG_AUTO_BACKUP", raising=False)
    backups._last_error.clear()
    (tmp_path / "collection.csv").write_text("Name,Quantity\nOld Card,1\n")
    conn = sqlite3.connect(tmp_path / "cards.db"); conn.execute("CREATE TABLE t (x)"); conn.commit(); conn.close()
    return tmp_path


@pytest.fixture
def client(db, data):  # noqa: F811
    m = Machine()
    m._kit, m._motor = FakeKit(), FakeMotor()
    return create_app(Scanner(db, None, source=None), m).test_client()


def names_in(path) -> set[str]:
    with zipfile.ZipFile(path) as z:
        return set(z.namelist())


# --- What a backup holds --------------------------------------------------------------------

def test_every_data_file_the_code_names_is_backed_up_or_left_out_on_purpose():
    """Places, account settings, scan piles, trade offers, the PIN and the bin sensors were
    added to the app and never to the backup, so a restore brought them back empty. A new
    data file now has to be put in system.BACKUP_FILES, or in NOT_BACKED_UP with the reason."""
    named = {}
    for path in [APP / "app.py", *sorted((APP / "mtgscanner").glob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and (
                    re.fullmatch(r"[a-z_]+\.(json|csv|db|png)(\.gz|\.bak)?", node.value) or node.value == "machine_key"):
                named.setdefault(node.value, path.name)
    assert len(named) > 40                                   # the search still finds them
    unknown = {n: where for n, where in named.items()
               if n not in system.BACKUP_FILES and n not in system.NOT_BACKED_UP}
    assert not unknown, f"neither backed up nor left out on purpose: {unknown}"
    assert not set(system.BACKUP_FILES) & set(system.NOT_BACKED_UP)
    assert set(system.MACHINE_FILES) <= set(system.BACKUP_FILES)
    assert set(system.PRIVATE_FILES) <= set(system.BACKUP_FILES)
    assert len(system.BACKUP_FILES) == len(set(system.BACKUP_FILES))


def test_a_backup_holds_the_owners_places_settings_offers_and_lock(client, data):
    files = {"places.json": '{"places": [{"name": "Red box"}]}', "prefs.json": '{"theme": "dark"}',
             "scan_piles.json": '{"rules": []}', "trade_offers.json": '{"offers": [1]}', "push.json": "[]",
             "push_keys.json": '{"private": "k"}', "machine_account.json": '{"user": "nic"}',
             "scan_for.json": "{}", "pin.json": '{"hash": "x"}', "bin_sensors.json": '{"bins": 4}',
             "shuffler.json": '{"speed": 1}', "sort_only.json": '{"on": true}', "bare_bed.json": "{}",
             "pi_sync.json": '{"pi": "http://pi", "after": "2026-12-01T10:00:00"}'}
    for name, text in files.items():
        (data / name).write_text(text)
    (data / "bare_bed.png").write_bytes(b"\x89PNG picture")
    raw = client.get("/api/system/backup").data
    assert set(files) | {"bare_bed.png"} <= names_in(io.BytesIO(raw))
    for name in files:
        (data / name).unlink()
    (data / "bare_bed.png").unlink()
    r = client.post("/api/system/restore", data={"backup": (io.BytesIO(raw), "b.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 200
    for name, text in files.items():
        assert (data / name).read_text() == text, name
    assert (data / "bare_bed.png").read_bytes() == b"\x89PNG picture"
    for private in ("pin.json", "push_keys.json"):
        assert (data / private).stat().st_mode & 0o777 == 0o600


def test_everyones_cards_come_before_the_card_database_in_a_backup(client, data):
    (data / "users" / "sam").mkdir(parents=True)
    (data / "users" / "sam" / "collection.csv").write_text("Name,Quantity\nSam's Card,1\n")
    (data / "pi_sync.json").write_text("{}")
    with zipfile.ZipFile(io.BytesIO(client.get("/api/system/backup").data)) as z:
        order = z.namelist()
    assert order.index("collection.csv") < order.index("pi_sync.json") < order.index("users/sam/collection.csv") \
        < order.index("cards.db")


def test_a_card_database_that_cant_be_read_doesnt_cost_the_rest_of_the_backup(client, data):
    for name in ("cards.db-wal", "cards.db-shm"):          # the test's own database is open in it
        (data / name).unlink(missing_ok=True)
    (data / "cards.db").write_bytes(b"this is not a database at all " * 200)
    raw = client.get("/api/system/backup").data
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert z.testzip() is None
        assert "collection.csv" in z.namelist() and "cards.db" not in z.namelist()
        assert "could not be read" in z.read("cards.db-is-missing.txt").decode()
    assert not list(data.glob(".backup*"))


def test_two_backups_at_once_dont_share_a_copy_of_the_database(client, data):
    one, two = system.backup_chunks(), system.backup_chunks()
    parts = [[], []]
    for a, b in zip(one, two):          # step by step, side by side
        parts[0].append(a)
        parts[1].append(b)
    parts[0] += list(one)
    parts[1] += list(two)
    for p in parts:
        with zipfile.ZipFile(io.BytesIO(b"".join(p))) as z:
            assert z.testzip() is None and "cards.db" in z.namelist()
    assert not list(data.glob(".backup*"))


# --- The daily backup -----------------------------------------------------------------------

def test_the_daily_backup_is_small_and_holds_the_cards_once_a_week(data):
    day = date(2026, 12, 1)
    first = backups.make(day)
    assert first.name == "auto-2026-12-01-cards.zip"          # the first one holds everything
    assert {"collection.csv", "cards.db"} <= names_in(first)
    for n in range(1, 7):
        path = backups.make(day + timedelta(days=n))
        assert path.name == f"auto-2026-12-0{n + 1}.zip" and "cards.db" not in names_in(path)
        assert "collection.csv" in names_in(path)
    assert backups.make(day + timedelta(days=7)).name == "auto-2026-12-08-cards.zip"
    assert json.loads(zipfile.ZipFile(first).comment)["made_on"] == "server"
    assert not list((data / "backups").glob("*.tmp"))


def test_old_daily_backups_go_and_old_card_databases_are_taken_out(data, monkeypatch):
    monkeypatch.setattr(backups, "KEEP_DAYS", 10)
    day = date(2026, 11, 1)
    for n in range(23):
        backups.make(day + timedelta(days=n))
    kept = sorted(p.name for p in (data / "backups").iterdir())
    assert len(kept) == 10 and kept[0].startswith("auto-2026-11-14") and kept[-1].startswith("auto-2026-11-23")
    # the card database went in on the 1st, 8th, 15th and 22nd: the two newest still hold it
    assert [n for n in kept if n.endswith("-cards.zip")] == ["auto-2026-11-15-cards.zip", "auto-2026-11-22-cards.zip"]
    small = data / "backups" / "auto-2026-11-14.zip"
    assert "collection.csv" in names_in(small) and "cards.db" not in names_in(small)


def test_a_day_made_whole_keeps_its_cards_when_its_small_copy_is_made_from_it(data, monkeypatch):
    monkeypatch.setattr(backups, "KEEP_WITH_CARDS", 1)
    backups.make(date(2026, 12, 1))
    (data / "collection.csv").write_text("Name,Quantity\nOld Card,1\nNewer Card,1\n")
    backups.make(date(2026, 12, 8))
    files = sorted(p.name for p in (data / "backups").iterdir())
    assert files == ["auto-2026-12-01.zip", "auto-2026-12-08-cards.zip"]
    with zipfile.ZipFile(data / "backups" / "auto-2026-12-01.zip") as z:
        assert z.testzip() is None and "cards.db" not in z.namelist()
        assert z.read("collection.csv") == b"Name,Quantity\nOld Card,1\n"      # that day's cards
        assert json.loads(z.comment)["made_on"] == "server"


def test_the_daily_thread_makes_one_a_day_and_never_while_sorting(data):
    sorting = [True]
    daily = backups.Daily(busy=lambda: sorting[0])
    assert daily.once() is None and not (data / "backups").exists()      # a sort run is going
    sorting[0] = False
    made = daily.once()
    assert made and made.name == f"auto-{date.today().isoformat()}-cards.zip"
    assert daily.once() is None                                          # today's is there
    assert backups.check()["state"] == "ok" and "today" in backups.check()["summary"]


def test_a_daily_backup_that_cant_be_written_says_so_and_keeps_the_old_ones(data, monkeypatch):
    backups.make(date.today() - timedelta(days=5))
    before = sorted(p.name for p in (data / "backups").iterdir())

    def full_disk(**_):
        yield b"PK half a zip"
        raise OSError("No space left on device")
    monkeypatch.setattr(system, "backup_chunks", full_disk)
    assert backups.Daily().once() is None
    assert sorted(p.name for p in (data / "backups").iterdir()) == before
    c = backups.check()
    assert c["state"] == "warn" and "5 days ago" in c["summary"] and "No space left" in c["summary"]


def test_the_daily_backup_can_be_switched_off_or_sent_to_another_disk(data, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("MTG_AUTO_BACKUP", "off")
    assert backups.Daily().once() is None and backups.check()["state"] == "off"
    monkeypatch.delenv("MTG_AUTO_BACKUP")
    other = tmp_path_factory.mktemp("other-disk")
    monkeypatch.setenv("MTG_BACKUP_DIR", str(other))
    made = backups.Daily().once()
    assert made.parent == other and not (data / "backups").exists()
    assert [b["name"] for b in backups.kept()] == [made.name]


# --- The kept backups on the Maintenance page ---------------------------------------------------

def test_the_page_lists_downloads_and_restores_a_kept_backup(client, data):
    assert client.get("/api/system/backups").get_json()["backups"] == []
    r = client.post("/api/system/backups/now", json={}).get_json()
    name = r["backups"][0]["name"]
    assert name == f"auto-{date.today().isoformat()}-cards.zip" and r["backups"][0]["cards"] is True
    assert r["backups"][0]["kind"] == "auto" and r["backups"][0]["bytes"] > 100

    got = client.get(f"/api/system/backups/{name}")
    assert got.status_code == 200 and "collection.csv" in names_in(io.BytesIO(got.data))
    assert "attachment" in got.headers["Content-Disposition"]

    (data / "collection.csv").write_text("Name,Quantity\nA Mistake,1\n")
    r = client.post("/api/system/restore", json={"name": name}).get_json()
    assert "collection.csv" in r["restored"]
    assert "Old Card" in (data / "collection.csv").read_text()
    listed = client.get("/api/system/backups").get_json()["backups"]
    undo = next(b for b in listed if b["kind"] == "before-restore")     # the mistake can be had back too
    assert undo["name"] == r["saved_first"] and undo["label"] == "Before a restore"
    with zipfile.ZipFile(data / "backups" / undo["name"]) as z:
        assert b"A Mistake" in z.read("collection.csv")


@pytest.mark.parametrize("name", ["../collection.csv", "..%2Fusers.json", "nope.zip", "auto.zip/../../x", ".zip", "users.json"])
def test_only_a_kept_backup_can_be_asked_for_by_name(client, data, name):
    (data / "users.json").write_text("{}")
    assert client.get(f"/api/system/backups/{name}").status_code in (404, 308)
    r = client.post("/api/system/restore", json={"name": name})
    assert r.status_code == 404 and "Old Card" in (data / "collection.csv").read_text()
    assert backups.find(name) is None


def test_a_file_that_isnt_a_backup_is_not_offered(client, data):
    (data / "backups").mkdir()
    (data / "backups" / "auto-2026-12-01.zip").write_bytes(b"cut off half way")
    (data / "backups" / "notes.txt").write_text("hello")
    assert client.get("/api/system/backups").get_json()["backups"] == []


def test_the_checkup_has_a_line_for_backups(client, data):
    line = next(c for c in client.get("/api/system").get_json()["checks"] if c["id"] == "backups")
    assert line["state"] == "ok" and "first daily backup" in line["summary"]
    backups.make(date.today() - timedelta(days=3))
    line = next(c for c in client.get("/api/system").get_json()["checks"] if c["id"] == "backups")
    assert line["state"] == "warn" and "3 days ago" in line["summary"]
    backups.make()
    line = next(c for c in client.get("/api/system").get_json()["checks"] if c["id"] == "backups")
    assert line["state"] == "ok" and "2 daily backups kept" in line["summary"]
