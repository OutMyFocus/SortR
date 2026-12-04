"""The Kindle page (/kindle): built on the server, plain forms, no scripts."""

import pytest

from app import Scanner, create_app
from mtgscanner import config, kindle, sort_run
from mtgscanner.machine import Machine
from mtgscanner.remote_machine import RemoteMachine
from test_accounts import AWAY
from test_machine import FakeKit, FakeMotor
from test_scanner import db  # noqa: F401  (a fixture)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "MACHINE_MODEL", "mk2")
    return tmp_path


@pytest.fixture
def machine():
    m = Machine()
    m._kit, m._motor = FakeKit(), FakeMotor()
    return m


@pytest.fixture
def app(db, machine):  # noqa: F811
    return create_app(Scanner(db, None, source=None), machine)


def test_the_page_is_plain_html_with_big_buttons(app):
    r = app.test_client().get("/kindle")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/html")
    assert "<script" not in page                      # an e-ink browser: no scripts
    assert "Ready" in page and 'value="start"' in page and 'value="home"' in page
    assert 'http-equiv="refresh"' in page
    assert 'http-equiv="refresh"' not in app.test_client().get("/kindle?auto=0").get_data(as_text=True)


def test_start_and_stop_go_through_the_sort_run(app, monkeypatch):
    seen = []
    monkeypatch.setattr(sort_run.SortRun, "start", lambda self, *a: seen.append("start") or {})
    monkeypatch.setattr(sort_run.SortRun, "stop", lambda self: seen.append("stop") or {})
    c = app.test_client()
    r = c.post("/kindle/do", data={"action": "start"})
    assert r.status_code == 303 and r.headers["Location"] == "/kindle"
    c.post("/kindle/do", data={"action": "stop"})
    assert seen == ["start", "stop"]


def test_home_moves_the_machine(app, machine):
    r = app.test_client().post("/kindle/do", data={"action": "home"})
    assert r.status_code == 303 and "msg=" not in r.headers["Location"]


def test_a_choice_with_no_card_waiting_says_why(app):
    c = app.test_client()
    r = c.post("/kindle/do", data={"action": "fallback"})
    assert "msg=No%20card%20is%20waiting" in r.headers["Location"]
    assert "No card is waiting" in c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Unknown button" in c.get(c.post("/kindle/do", data={"action": "boom"}).headers["Location"]).get_data(as_text=True)


def test_the_server_shows_when_the_pi_is_not_reachable(db):  # noqa: F811
    server = create_app(Scanner(db, None, source=None), RemoteMachine("http://127.0.0.1:9")).test_client()
    page = server.get("/kindle").get_data(as_text=True)
    assert "Sorter not reachable" in page
    assert 'value="start" ' not in page or "disabled" in page


def test_headline_and_run_time():
    assert kindle.headline({"running": True, "tally": [{"bin": 1, "cards": 2}, {"bin": 3, "cards": 1}]})[:2] == \
        ("Sorting", "3 cards so far")
    assert kindle.headline({"running": True, "waiting": {"kind": "full", "message": "Bin 2 is full"}}) == \
        ("A bin is full", "Bin 2 is full", "warn")
    assert kindle.headline({"done": "Hopper empty"})[0] == "Stopped"
    assert kindle.headline(None, "Pi off")[2] == "bad"
    assert kindle.run_time(100, 160) == "1 min" and kindle.run_time(0.5, 0.5 + 3700) == "1 h 1 min"


def test_waiting_card_shows_the_three_choices():
    page = kindle.render({"running": True, "waiting": {"message": "Card not recognized"}}, None, None)
    for action in ("retry", "fallback", "stopwait"):
        assert f'value="{action}"' in page
    assert "Look again" in page and "Card not recognized" in page


def test_with_accounts_the_kindle_logs_in_without_scripts(app):
    owner = app.test_client()
    owner.environ_base.update(AWAY)
    assert owner.post("/api/accounts/setup", json={"username": "Nic", "password": "secret-1", "name": "Nic"}).status_code == 200
    k = app.test_client()
    k.environ_base.update(AWAY)
    r = k.get("/kindle")
    assert r.status_code == 302 and r.headers["Location"].startswith("/kindle/login?next=/kindle")
    login = k.get("/kindle/login?next=/kindle")
    assert login.status_code == 200 and "<script" not in login.get_data(as_text=True)
    bad = k.post("/kindle/login", data={"username": "nic", "password": "nope", "next": "/kindle"})
    assert bad.status_code == 403
    ok = k.post("/kindle/login", data={"username": "Nic", "password": "secret-1", "next": "https://evil.example"})
    assert ok.status_code == 303 and ok.headers["Location"] == "/kindle"     # never another website
    page = k.get("/kindle").get_data(as_text=True)
    assert "Ready" in page and "Log out" in page
    assert k.get("/kindle/logout").status_code == 303
    assert k.get("/kindle").status_code == 302
