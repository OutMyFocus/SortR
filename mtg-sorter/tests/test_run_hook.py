"""The webhook that is told when the sorter comes on and when a sort run starts."""
import json

import pytest

from mtgscanner import config, run_hook
from test_scanner import db  # noqa: F401  (a fixture)


@pytest.fixture
def hook(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setitem(run_hook._state, "last_run", None)
    monkeypatch.setitem(run_hook._state, "run_at", 0.0)
    monkeypatch.setitem(run_hook._state, "seen_at", None)
    monkeypatch.setitem(run_hook._state, "off_since", None)
    monkeypatch.setitem(run_hook._state, "last", None)
    return tmp_path


class Answer:
    def __init__(self, status=200):
        self.status_code = status


def test_nothing_is_sent_until_an_address_is_saved(hook):
    assert run_hook.set_up() is False and run_hook.fire("run", "x") is None
    with pytest.raises(ValueError):
        run_hook.save(url="http://example.com/hook")           # https only
    out = run_hook.save(url="https://example.com/hook", token=" secret ", headers="X-Kind: sorter\nAuthorization: no\nbad line")
    assert out == {"url": "https://example.com/hook", "token_set": True, "on": True, "headers": "X-Kind: sorter", "last": None}
    assert "secret" not in json.dumps(out) and run_hook.set_up() is True
    assert (hook / "run_hook.json").stat().st_mode & 0o077 == 0     # the token is the app's alone


def test_the_token_is_never_readable_by_others_not_even_while_it_is_being_saved(hook, monkeypatch):
    """It was written in place, open to every user of the computer, and closed afterwards:
    for a moment anyone could read the token, and a save cut short left half a file."""
    import os
    import stat
    moved, real = [], os.replace

    def watch(src, dst):
        moved.append((stat.S_IMODE(os.stat(src).st_mode), os.path.basename(str(dst))))
        return real(src, dst)
    monkeypatch.setattr(os, "replace", watch)
    run_hook.save(url="https://example.com/hook", token="secret")
    assert moved == [(0o600, "run_hook.json")]          # written aside, private from the first byte, then put in place
    assert sorted(p.name for p in hook.iterdir()) == ["run_hook.json"]


def test_the_message_carries_the_token_and_the_headers(hook):
    run_hook.save(url="https://example.com/hook", token="secret", headers="X-Kind: sorter")
    sent = []
    out = run_hook.fire("run", "The sorter started", post=lambda url, **k: sent.append((url, k)) or Answer(200))
    assert out["ok"] is True and run_hook.public()["last"]["ok"] is True
    url, k = sent[0]
    assert url == "https://example.com/hook" and k["json"] == {"text": "The sorter started"}
    assert k["headers"] == {"X-Kind": "sorter", "Authorization": "Bearer secret"}
    assert run_hook.fire("run", "x", post=lambda url, **k: Answer(401))["error"] == "It answered 401"
    run_hook.save(url="")                                          # switched off: the token is forgotten too
    assert run_hook.load() == {} and run_hook.fire("run", "x") is None


def test_it_is_told_once_per_run_and_when_the_sorter_comes_back_on(hook):
    told = []
    send = lambda kind, text: told.append((kind, text))
    idle, run_a = {"running": False, "id": "a"}, {"running": True, "id": "a", "save": True}
    assert run_hook.note(idle, now=1000, send=send) is None                 # first sight, nothing going
    assert run_hook.note(run_a, now=1015, send=send) == "run"
    assert run_hook.note(run_a, now=1030, send=send) is None                # the same run: once
    assert told == [("run", "The sorter started sort run a (cards are saved).")]
    assert run_hook.note({"running": True, "id": "b", "save": False}, now=1045, send=send) is None    # restarted at once
    assert run_hook.note({"running": True, "id": "b", "save": False}, now=1200, send=send) == "run"
    assert "sort only" in told[-1][1]
    assert run_hook.note(None, now=2000, send=send) is None                 # switched off...
    assert run_hook.note(None, now=2500, send=send) is None
    assert run_hook.note(idle, now=2100 + run_hook.ON_AFTER_OFF, send=send) == "on"    # ...and on again
    assert run_hook.note(None, now=4000, send=send) is None                 # a short gap is not "came on"
    assert run_hook.note(idle, now=4030, send=send) is None
    assert [k for k, _ in told] == ["run", "run", "on"]


def test_only_the_owner_sets_the_webhook_and_the_token_never_comes_back(hook, monkeypatch, db):
    from app import Scanner, create_app
    from test_accounts import device

    monkeypatch.setattr(config, "COLLECTION_CSV", hook / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", hook / "captures")
    app = create_app(Scanner(db, None, source=None))
    nic = device(app)
    assert nic.post("/api/accounts/setup", json={"username": "nic", "password": "secret-1", "name": "Nic"}).status_code == 200
    nic.post("/api/accounts/add", json={"username": "sam", "password": "sammy-1", "name": "Sam", "role": "member"})
    assert nic.get("/api/machine/run_hook").get_json()["url"] == ""
    assert nic.post("/api/machine/run_hook/test", json={}).status_code == 400
    assert nic.post("/api/machine/run_hook", json={"url": "ftp://x"}).status_code == 400
    r = nic.post("/api/machine/run_hook", json={"url": "https://example.com/h", "token": "secret-token"})
    assert r.get_json()["token_set"] is True and "secret-token" not in r.get_data(as_text=True)
    assert "secret-token" not in nic.get("/api/machine/run_hook").get_data(as_text=True)
    sam = device(app)
    sam.post("/api/login", json={"username": "sam", "password": "sammy-1"})
    assert sam.get("/api/machine/run_hook").status_code == 403
    assert sam.post("/api/machine/run_hook", json={"url": ""}).status_code == 403
