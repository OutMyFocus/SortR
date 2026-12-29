"""The sorter's cards in the Scanner page's "This session" list (sorter_session.py)."""

import csv
import io
import time
from types import SimpleNamespace

import pytest

from app import Scanner, _stamp as app_stamp, create_app
from mtgscanner import config, sorter_session
from mtgscanner.remote_machine import RemoteMachine
from mtgscanner.sorter_session import SorterSession, merge
from test_scanner import db  # noqa: F401  (a fixture)


def read(n, **more):
    return {"n": n, "status": "saved", "name": f"Card {n}", "id": f"id{n}", "set": "tst", "number": str(n),
            "price": 2.0, "bin": 5, "bin_label": "Everything else"} | more


class Pi:
    """The runs a sorter's Pi answers with."""

    def __init__(self):
        self.now = {"running": False, "cards": [], "id": None}
        self.kept, self.asked = {}, []

    def keep(self, run_id, start, end, cards, **more):
        self.kept[run_id] = {"id": run_id, "started_at": start, "written_at": end, "cards": cards} | more

    def sort_status(self):
        if self.now is None:
            raise RuntimeError("Can't reach the sorter's Pi")
        return self.now

    def sort_runs(self):
        return [{"id": k, "started_at": r["started_at"], "seconds": r["written_at"] - r["started_at"],
                 "cards": len(r["cards"]), "added": sum(1 for c in r["cards"] if c.get("added"))}
                for k, r in sorted(self.kept.items(), reverse=True)]

    def sort_run_record(self, run_id):
        self.asked.append(run_id)
        return self.kept.get(run_id)


@pytest.fixture
def pi():
    return Pi()


def names(session):
    return [r["name"] for r in session.rows()]


def test_each_new_run_starts_the_list_over(pi):
    t = time.time()
    pi.keep("20261229-100000", t - 3000, t - 700, [read(1), read(2, status="unknown", name=None)])
    s = SorterSession(pi)
    s.refresh()
    assert [r["name"] for r in s._rows] == ["Card 1"] and s.since == t - 3000   # an unread card isn't one of them
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 600, "cards": []}
    s.refresh()
    assert s._rows == [] and s.since == t - 600                    # from the start, before its first card
    pi.now["cards"].append(read(3, at=t))
    s.refresh()
    assert [r["name"] for r in s._rows] == ["Card 3"]
    assert pi.asked == ["20261229-100000"]                         # a kept run is read once


def test_the_later_steps_of_passes_go_on_with_the_same_list(pi):
    t = time.time()
    pi.keep("20261229-090000", t - 5000, t - 4000, [read(1)])
    pi.keep("20261229-100000", t - 3000, t - 2000, [read(2)])
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60, "saved_before": True,
              "cards": [read(2, resort=True)]}
    s = SorterSession(pi)
    s.refresh()
    assert [r["name"] for r in s._rows] == ["Card 2"] and s.since == t - 3000


def test_a_new_run_takes_the_scanners_own_earlier_saves_off_the_list_only(db, tmp_path):  # noqa: F811
    sc = Scanner(db, None, source=None)
    t = time.time()
    stamp = lambda at: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at))
    sc.session = [{"name": n, "bin": 1, "price": 1.0, "scanned_at": stamp(at)}
                  for n, at in (("Before", t - 100), ("First", t), ("Second", t + 5))]
    sc.start_over(t)
    assert [e["name"] for e in sc.session] == ["First", "Second"]
    assert sc.state()["session_count"] == 2


def test_the_last_run_stays_after_the_pi_restarted_or_went_off(pi):
    t = time.time()
    pi.keep("20261229-100000", t - 3000, t - 2000, [read(1)])
    s = SorterSession(pi)
    s._look()
    assert names(s) == ["Card 1"]
    pi.now = None
    s._look()
    assert names(s) == ["Card 1"]


def test_a_session_from_yesterday_is_not_this_session(pi):
    t = time.time() - sorter_session.KEEP - 60
    pi.keep("20261228-100000", t - 100, t, [read(1)])
    s = SorterSession(pi)
    s._look()
    assert names(s) == []


def test_cards_not_saved_say_so_until_they_are_added(pi):
    t = time.time()
    pi.keep("20261229-100000", t - 500, t - 100, [read(1, resort=True), read(2)])
    s = SorterSession(pi)
    s.refresh()
    assert [r["unsaved"] for r in s._rows] == [True, False]
    pi.kept["20261229-100000"]["cards"] = [read(1, resort=True, added="2026-12-29T11:00:00"), read(2)]
    s._listed = None
    s.refresh()
    assert [r["unsaved"] for r in s._rows] == [False, False]


def test_a_later_step_of_passes_does_not_count_its_cards_again(pi):
    t = time.time()
    pi.keep("20261229-100000", t - 500, t - 300, [read(1)])
    pi.keep("20261229-101000", t - 200, t - 100, [read(1, resort=True)], saved_before=True)
    s = SorterSession(pi)
    s.refresh()
    assert len(s._rows) == 1


def test_the_page_never_waits_for_the_pi(pi):
    slow = pi.sort_status
    pi.sort_status = lambda: (time.sleep(1), slow())[1]
    s = SorterSession(pi)
    start = time.monotonic()
    assert s.rows() == [] and s.rows() == []
    assert time.monotonic() - start < 0.5


def test_on_the_sorter_only_cards_the_scanner_did_not_save_are_added(pi):
    class Run:
        def status(self):
            return {"id": "20261229-110000", "running": True, "started_at": time.time() - 60,
                    "cards": [read(1), read(2, resort=True)]}
    s = SorterSession(None, Run())
    s._runs = lambda: []
    s.refresh()
    assert [r["name"] for r in s._rows] == ["Card 2"]


def test_the_scanner_page_lists_and_counts_the_sorters_cards(db, pi, monkeypatch):  # noqa: F811
    t = time.time()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60,
              "cards": [read(n, resort=True, at=t - 30 + n) for n in range(1, 121)]}
    remote = RemoteMachine("http://127.0.0.1:9", key="")
    for name in ("sort_status", "sort_runs", "sort_run_record"):
        monkeypatch.setattr(remote, name, getattr(pi, name))
    client = create_app(Scanner(db, None, source=None), remote).test_client()
    client.get("/api/state")                 # starts the look at the Pi
    for _ in range(100):
        s = client.get("/api/state").get_json()
        if s["session"]:
            break
        time.sleep(0.05)
    assert s["session_count"] == 120 and len(s["session"]) == 100
    assert s["session"][0]["name"] == "Card 120" and s["session"][0]["bin_label"] == "Everything else"
    assert s["totals"]["count"] == 120 and s["totals"]["value"] == 240.0 and s["totals"]["bins"] == {"5": 120}
    assert s["session_unsaved"] == 120
    assert s["can_undo"] is False            # Undo is for this scanner's own saves
    assert "_at" not in s["session"][0]


def test_hand_saves_and_the_sorters_cards_go_by_time():
    state = {"session": [{"name": "By hand", "scanned_at": "2026-12-29T12:00:05"}], "session_count": 1,
             "totals": {"count": 1, "value": 1.0, "bins": {1: 1}}}
    at = sorter_session._when(state["session"][0])
    s = SorterSession(Pi())
    rows = s._cards({"cards": [read(1, at=at - 3), read(2, at=at + 3)]})
    merge(state, rows, 100)
    assert [e["name"] for e in state["session"]] == ["Card 2", "By hand", "Card 1"]
    assert state["totals"] == {"count": 3, "value": 5.0, "bins": {1: 1, 5: 2},
                               "labels": {5: "Everything else"}}


def test_the_session_can_be_kept_as_a_file_with_sort_only_on(db, pi, monkeypatch):  # noqa: F811
    t = time.time()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60,
              "cards": [read(n, resort=True, at=t - 30, price=float(n)) for n in range(1, 151)]}
    remote = RemoteMachine("http://127.0.0.1:9", key="")
    for name in ("sort_status", "sort_runs", "sort_run_record"):
        monkeypatch.setattr(remote, name, getattr(pi, name))
    client = create_app(Scanner(db, None, source=None), remote).test_client()
    assert client.get("/api/session.csv").status_code == 404
    for _ in range(100):
        r = client.get("/api/session.csv")
        if r.status_code == 200:
            break
        time.sleep(0.05)
    top = client.get("/api/state?list=value").get_json()["session_top"]
    assert len(top) == 100 and top[0]["name"] == "Card 150" and "_at" not in top[0]
    rows = list(csv.DictReader(io.StringIO(r.get_data().decode("utf-8-sig"))))
    assert len(rows) == 150                                  # all of them, not the 100 shown
    assert rows[0]["Card"] == "Card 150" and rows[0]["Price CAD"] == "150.00"
    assert rows[0]["In a collection"] == "no" and rows[0]["Bin"] == "Everything else"


@pytest.fixture
def page(db, pi, monkeypatch, tmp_path):  # noqa: F811
    """A scanner page on a server whose sorter is `pi`, with its session looked at now."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sorter_session, "REFRESH", 1e9)     # only looked at when a test says so
    made = []
    real = sorter_session.SorterSession
    monkeypatch.setattr("app.SorterSession", lambda *a: made.append(real(*a)) or made[-1])
    remote = RemoteMachine("http://127.0.0.1:9", key="")
    for name in ("sort_status", "sort_runs", "sort_run_record"):
        monkeypatch.setattr(remote, name, getattr(pi, name))
    sc = Scanner(db, None, source=None)
    client = create_app(sc, remote).test_client()

    def look():
        made[0]._listed = None
        made[0]._look()
    look()
    return SimpleNamespace(sc=sc, client=client, look=look, machine=remote,
                           names=lambda: [c["name"] for c in client.get("/api/state").get_json()["session"]])


def by_hand(name, at):
    return {"name": name, "id": name, "bin": 1, "price": 1.0, "set": "TST", "scanned_at": app_stamp(at), "track": None}


def test_clear_list_empties_only_the_list(page, pi, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    (tmp_path / "collection.csv").write_bytes(b"Name,Quantity\r\nCard 1,1\r\n")
    t = time.time()
    pi.keep("20261229-100000", t - 500, t - 100, [read(1), read(2, resort=True)])
    page.look()
    assert page.names() == ["Card 2", "Card 1"]
    s = page.client.post("/api/session/clear", json={}).get_json()
    assert s["session"] == [] and s["session_count"] == 0 and s["totals"]["value"] == 0
    page.look()
    assert page.names() == []
    assert (tmp_path / "collection.csv").read_bytes() == b"Name,Quantity\r\nCard 1,1\r\n"
    assert len(pi.kept["20261229-100000"]["cards"]) == 2
    again = SorterSession(page.machine)                     # the app restarted: they don't come back
    again._look()
    assert again.rows() == []


def test_clearing_in_the_middle_of_a_run_goes_on_with_its_next_cards(page, pi):
    t = time.time()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60, "cards": [read(1, at=t - 9)]}
    page.look()
    page.client.post("/api/session/clear", json={})
    pi.now["cards"].append(read(2, at=t))
    page.look()
    assert page.names() == ["Card 2"]


def test_the_first_hand_scan_after_a_finished_run_starts_the_list_over(page, pi):
    t = time.time()
    pi.keep("20261229-100000", t - 500, t - 100, [read(1)])
    page.look()
    page.sc.session = [by_hand("During", t - 200)]
    assert sorted(page.names()) == ["Card 1", "During"]
    page.sc.session.append(by_hand("After", t))
    assert page.names() == ["After"]
    page.sc.session.append(by_hand("After too", t + 1))
    assert page.names() == ["After too", "After"]


def test_a_hand_scan_while_a_run_is_going_keeps_the_runs_cards(page, pi):
    t = time.time()
    pi.now = {"id": "20261229-110000", "running": True, "started_at": t - 60, "cards": [read(1, at=t - 9)]}
    page.look()
    page.sc.session = [by_hand("By hand", t)]
    assert page.names() == ["By hand", "Card 1"]
