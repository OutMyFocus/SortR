"""A run that sorted without saving (sort only) can be added to the collection later, all
of it or the cards ticked on its review list (run_add.py)."""

import csv
import threading
import time
from types import SimpleNamespace

import pytest

from app import Scanner, create_app
from mtgscanner import config, machine_account, pi_sync, run_add, run_log
from test_machine import FakeCamera, FakeRecognizer, machine, quick_sort, wait_sort, watched  # noqa: F401  (fixtures)
from test_scanner import db  # noqa: F401  (a fixture)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """Nothing here writes into the app's own data folder: runs are recorded and cards saved."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")


def rows():
    if not config.COLLECTION_CSV.exists():
        return []
    with config.COLLECTION_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def kept_run(cards, **more):
    """A run's record on disk, as a sort run leaves it."""
    rec = run_log.RunLog(1_800_000_000.0, "abc1234")
    rec.write({"running": False, "started_at": 1_800_000_000.0, "done": "the hopper is empty", "save": False,
               "cards": cards} | more, final=True)
    return rec.id


def read_card(n, card_id, **more):
    """Card `n` of a sort-only run: read, dropped in a bin, not saved."""
    return {"n": n, "status": "saved", "resort": True, "id": card_id, "name": f"Card {card_id[-1]}", "set": "tst",
            "number": card_id[-1], "price": 1.5, "bin": 2, "bin_label": "$1 - $10"} | more


def scanner_for(db):  # noqa: F811
    return SimpleNamespace(matcher=db, vault=None, live=None, owner="", collection=lambda: config.COLLECTION_CSV)


def test_the_unsaved_cards_of_a_run_are_the_read_ones_that_were_not_saved():
    run = {"cards": [read_card(1, "id1"), {"n": 2, "status": "saved", "id": "id2"},          # saved by the run itself
                     {"n": 3, "status": "unknown"}, {"n": 4, "status": "unsure", "name": "Card 0"},
                     read_card(5, "id3", added="2026-12-17T14:00:00"), "junk"]}
    assert [c["n"] for c in run_log.unsaved(run)] == [1]
    assert run_log.unsaved({}) == [] and run_log.unsaved({"cards": None}) == []


def test_a_sort_only_run_is_added_to_the_collection_afterwards(db):  # noqa: F811
    run_id = kept_run([read_card(1, "id1"), read_card(2, "id2", foil=True, bin=3, bin_label="$10+ (valuable!)"),
                       {"n": 3, "status": "unknown", "bin": 1}, read_card(4, "id1")])
    listed = run_log.runs()[0]
    assert (listed["save"], listed["to_add"], listed["added"], listed["left"]) == (False, 3, 0, False)
    out = run_add.add(run_id, scanner_for(db))
    assert out["added"] == 3 and out["numbers"] == [1, 2, 4] and out["missing"] == [] and out["left_over"] == 0
    saved = rows()
    assert [(r["Name"], r["Foil"], r["Bin"], r["Quantity"]) for r in saved] == [
        ("Card 1", "normal", "$1 - $10", "1"), ("Card 2", "foil", "$10+ (valuable!)", "1"), ("Card 1", "normal", "$1 - $10", "1")]
    assert saved[0]["Scryfall ID"] == "id1" and saved[0]["Set code"] == "TST" and saved[0]["Collector number"] == "1"
    assert saved[0]["Price CAD"] and saved[0]["Scanned at"] == out["at"] and saved[0]["Proxy"] == ""
    assert saved[1]["Price CAD"] == ""              # no foil price is known for it: never the regular one's
    assert out["value"] == round(sum(float(r["Price CAD"] or 0) for r in saved), 2) > 0
    # the record says so: a second press adds nothing
    kept = run_log.read(run_id)
    assert [c.get("added") for c in kept["cards"]] == [out["at"], out["at"], None, out["at"]] and kept["added_at"] == out["at"]
    assert run_add.add(run_id, scanner_for(db))["added"] == 0 and len(rows()) == 3
    listed = run_log.runs()[0]
    assert (listed["to_add"], listed["added"]) == (0, 3)


def test_only_the_cards_ticked_are_added_and_the_rest_can_follow(db):  # noqa: F811
    run_id = kept_run([read_card(1, "id1"), read_card(2, "id2"), read_card(3, "id3")])
    out = run_add.add(run_id, scanner_for(db), only=[2, 9, True])
    assert out["numbers"] == [2] and out["left_over"] == 2 and [r["Name"] for r in rows()] == ["Card 2"]
    assert run_add.add(run_id, scanner_for(db), only=[])["added"] == 0
    out = run_add.add(run_id, scanner_for(db))
    assert out["numbers"] == [1, 3] and len(rows()) == 3
    shown = run_add.review(run_log.read(run_id))
    assert shown["cards"] == [] and shown["added"] == 3


def test_a_record_from_before_the_id_was_kept_is_added_by_set_and_number(db):  # noqa: F811
    old = {"n": 1, "status": "saved", "resort": True, "name": "Card 2", "set": "TST", "number": "2", "price": 30, "bin": 3}
    gone = {"n": 2, "status": "saved", "resort": True, "name": "Vanished", "set": "zzz", "number": "7", "bin": 1}
    stale = read_card(3, "no-such-id", name="Card 3", number="3")       # the id is gone, its set and number aren't
    run_id = kept_run([old, gone, stale])
    out = run_add.add(run_id, scanner_for(db))
    assert out["added"] == 2 and out["missing"] == ["Vanished"] and out["left_over"] == 1
    assert [r["Scryfall ID"] for r in rows()] == ["id2", "id3"]
    assert run_add.card_of(db, {"set": "tst"}) is None and run_add.card_of(db, {}) is None


def test_a_run_can_be_left_out_and_still_added_later(db):  # noqa: F811
    run_id = kept_run([read_card(1, "id1")])
    assert run_add.leave(run_id) is True
    assert run_log.runs()[0]["left"] is True and run_log.runs()[0]["to_add"] == 1 and rows() == []
    assert run_add.add(run_id, scanner_for(db))["added"] == 1
    assert run_log.runs()[0]["left"] is False
    with pytest.raises(LookupError):
        run_add.add("20990101-000000", scanner_for(db))
    with pytest.raises(LookupError):
        run_add.leave("../../etc")


def test_a_collection_that_cannot_be_written_adds_nothing_and_marks_nothing(db, monkeypatch):  # noqa: F811
    run_id = kept_run([read_card(1, "id1")])

    def full(path, rows):
        raise OSError("No space left on device")
    monkeypatch.setattr(run_add, "append_rows", full)
    with pytest.raises(OSError):
        run_add.add(run_id, scanner_for(db))
    assert run_log.runs()[0]["to_add"] == 1 and run_log.read(run_id)["cards"][0].get("added") is None


# --- on the sorter: the run, then the button ---------------------------------------------

def test_a_sort_only_run_keeps_what_it_read_and_the_button_adds_it(watched, quick_sort, db):  # noqa: F811
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8, "save": False}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is False and [c["status"] for c in d["cards"]] == ["saved", "saved"]
    assert all(c["resort"] and c["id"] == "id1" for c in d["cards"]) and rows() == []
    listed = client.get("/api/machine/sort/runs").get_json()["runs"][0]
    assert listed["id"] == d["id"] and listed["to_add"] == 2 and listed["save"] is False
    # the review list's ticks: card 2 only
    r = client.post(f"/api/machine/sort/runs/{d['id']}/add", json={"cards": [2]})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()
    assert out["added"] == 1 and [c["n"] for c in out["run"]["cards"]] == [1] and len(rows()) == 1
    # ...and the run on the page knows which
    assert [bool(c.get("added")) for c in client.get("/api/machine/sort").get_json()["cards"]] == [False, True]
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 1
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 0
    assert [r["Name"] for r in rows()] == ["Card 1", "Card 1"]
    assert scanner.session == []                    # no scan of this session: they come from the record
    # junk and runs that aren't kept
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={"cards": "all"}).status_code == 400
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={"cards": [1.5]}).status_code == 400
    assert client.post("/api/machine/sort/runs/20990101-000000/add", json={}).status_code == 404
    assert client.post("/api/machine/sort/runs/nope/add", json={}).status_code == 404


def test_a_run_that_saved_its_cards_has_nothing_to_add(watched, quick_sort, db):  # noqa: F811
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8}).status_code == 200
    d = wait_sort(client)
    assert d["save"] is True and len(rows()) == 1 and "resort" not in d["cards"][0] and d["cards"][0]["id"] == "id1"
    assert client.get("/api/machine/sort/runs").get_json()["runs"][0]["to_add"] == 0
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 0
    assert len(rows()) == 1


def test_a_run_that_is_still_going_is_not_added_yet(watched, quick_sort, db):  # noqa: F811
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 3, "speed": 0.8, "save": False}).status_code == 200
    end = time.monotonic() + 20
    while time.monotonic() < end and not client.get("/api/machine/sort").get_json()["cards"]:
        time.sleep(0.02)
    going = client.get("/api/machine/sort").get_json()
    if going["running"]:
        r = client.post(f"/api/machine/sort/runs/{going['id']}/add", json={})
        assert r.status_code == 409 and "still going" in r.get_json()["error"]
    d = wait_sort(client)
    assert rows() == []
    # leaving it out stops the pages asking; the button still adds it
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={"leave": True}).get_json()["left"] is True
    assert client.get("/api/machine/sort").get_json()["left"] is True and rows() == []
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 3
    assert "left" not in client.get("/api/machine/sort").get_json()


def test_a_run_that_just_ended_is_added_once_its_record_is_whole(watched, quick_sort, db, monkeypatch):  # noqa: F811
    """The pages see "done" a moment before the run's last cards are written to its record.
    An Add pressed in that moment waits for them: no card is missed, none is added twice."""
    from mtgscanner import sort_run
    write = sort_run.SortRun._record

    written = threading.Event()

    def on_a_slow_disk(self, final=False):
        if final:
            written.wait(20)          # the last write takes as long as this test says
        write(self, final)
    monkeypatch.setattr(sort_run.SortRun, "_record", on_a_slow_disk)
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    assert client.post("/api/machine/sort", json={"max_cards": 2, "speed": 0.8, "save": False}).status_code == 200
    d = wait_sort(client)
    monkeypatch.setattr(sort_run, "RECORD_WAIT", 0.05)          # asked too soon, and not willing to wait
    r = client.post(f"/api/machine/sort/runs/{d['id']}/add", json={})
    assert r.status_code == 409 and "still being written" in r.get_json()["error"] and rows() == []
    monkeypatch.setattr(sort_run, "RECORD_WAIT", 20.0)
    threading.Timer(0.3, written.set).start()                   # the disk gets there while this Add waits
    r = client.post(f"/api/machine/sort/runs/{d['id']}/add", json={})
    assert r.status_code == 200 and r.get_json()["added"] == 2 and len(rows()) == 2
    listed = client.get("/api/machine/sort/runs").get_json()["runs"][0]
    assert (listed["id"], listed["to_add"], listed["added"]) == (d["id"], 0, 2)
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 0 and len(rows()) == 2


# --- on the server: the sorter does it, and its cards come over ---------------------------

def test_the_server_has_the_sorter_add_the_run_and_fetches_its_cards(db, monkeypatch):  # noqa: F811
    from mtgscanner.remote_machine import RemoteMachine
    remote = RemoteMachine("http://10.0.0.247:5000", key="")
    sent, poked = [], []
    monkeypatch.setattr(remote, "_call", lambda path, body=None, timeout=None: sent.append((path, body)) or {"added": 2})
    monkeypatch.setattr(pi_sync, "poke", lambda: poked.append(1))
    server = create_app(Scanner(db, None, source=None), remote).test_client()
    r = server.post("/api/machine/sort/runs/20261217-142520/add", json={"cards": [1, 2]})
    assert r.status_code == 200 and r.get_json() == {"added": 2}
    assert sent == [("/api/machine/sort/runs/20261217-142520/add", {"cards": [1, 2], "account": machine_account.header_value()})]
    assert poked == [1]
    # a run id of another shape never reaches the sorter
    assert server.post("/api/machine/sort/runs/..%2Fx/add", json={}).status_code in (400, 404)
    assert len(sent) == 1


# --- sorting in passes: a later step's cards were saved by step 1 -------------------------

def test_a_later_pass_never_offers_its_cards(watched, quick_sort, db):  # noqa: F811
    from mtgscanner import passes
    assert passes.later_step({"pass": {"by": "rarity", "step": 2}}) is True
    assert passes.later_step({"pass": {"by": "rarity", "step": "x"}}) is True
    assert passes.later_step({"pass": {"by": "rarity"}}) is False and passes.later_step({"pass": {"step": 1}}) is False
    assert passes.later_step({}) is False and passes.later_step({"pass": "2"}) is False
    client, scanner, machine, cams = watched
    cams.append(FakeCamera(scanner.tap, machine, card_after=3, card_stays=False))
    cams.append(FakeRecognizer(scanner, db.get_card("id1")))
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "pass": {"by": "rarity", "step": 2}})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert d["save"] is False and d["saved_before"] is True and d["cards"][0]["resort"] is True
    listed = client.get("/api/machine/sort/runs").get_json()["runs"][0]
    assert listed["to_add"] == 0
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 0 and rows() == []
    # step 1 with sort only on saves nothing either, and its cards can be added
    r = client.post("/api/machine/sort", json={"max_cards": 1, "speed": 0.8, "save": False, "pass": {"by": "rarity", "step": 1}})
    assert r.status_code == 200, r.get_json()
    d = wait_sort(client)
    assert d["save"] is False and "saved_before" not in d
    assert client.post(f"/api/machine/sort/runs/{d['id']}/add", json={}).get_json()["added"] == 1


def test_the_server_tells_the_sorter_which_runs_are_later_passes(db, monkeypatch):  # noqa: F811
    from mtgscanner.remote_machine import RemoteMachine
    remote = RemoteMachine("http://10.0.0.247:5000", key="")
    sent = []
    monkeypatch.setattr(remote, "sort_start", lambda body: sent.append(body) or {"running": True})
    monkeypatch.setattr(remote, "state", lambda: {"model": "mk1", "bins": [1, 2, 3]})
    server = create_app(Scanner(db, None, source=None), remote).test_client()
    assert server.post("/api/machine/sort", json={"max_cards": 1, "pass": {"by": "rarity", "step": 2}}).status_code == 200
    assert sent[-1]["save"] is False and sent[-1]["saved_before"] is True and "pass" not in sent[-1]
    assert server.post("/api/machine/sort", json={"max_cards": 1, "pass": {"by": "rarity", "step": 1}}).status_code == 200
    assert sent[-1]["save"] is True and "saved_before" not in sent[-1]
    assert server.post("/api/machine/sort", json={"max_cards": 1, "save": False}).status_code == 200
    assert sent[-1]["save"] is False and "saved_before" not in sent[-1]
