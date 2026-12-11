"""The Kindle app (deploy/kindle/sortr.koplugin) is Lua that runs inside KOReader. Its
"what to show" and "website calls" files are run here in LuaJIT with stand-ins for the
KOReader parts, and the screen file is checked for syntax. Skipped without lupa."""
import json
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa.luajit21")

PLUGIN = Path(__file__).resolve().parents[1] / "deploy" / "kindle" / "sortr.koplugin"

FAKES = r"""
NULL = function() end                     -- KOReader's JSON reader gives a function for null
calls = {}                                -- every request the plugin made
answers = {}                              -- what the fake website says next (a queue)
package.loaded["json"] = {
    encode = function(t) return py_encode(t) end,
    decode = function(s) return py_decode(s) end,
}
package.loaded["ltn12"] = { source = { string = function(s) return s end } }
package.loaded["socketutil"] = {
    set_timeout = function() end, reset_timeout = function() end,
    table_sink = function(t) return t end,
}
package.loaded["socket"] = { skip = function(n, ...) return select(n + 1, ...) end }
package.loaded["socket.http"] = { request = function(req)
    calls[#calls + 1] = { url = req.url, method = req.method, body = req.source,
                          cookie = req.headers["Cookie"] }
    local a = table.remove(answers, 1)
    if not a then return nil, "connection refused" end
    req.sink[#req.sink + 1] = a.body or ""
    return 1, a.code, a.headers or {}, "HTTP/1.1 " .. a.code
end }
"""


@pytest.fixture
def lua():
    rt = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = rt.globals()

    def to_py(x):
        if lupa.lua_type(x) == "table":
            keys = list(x.keys())
            if keys and all(isinstance(k, int) for k in keys):
                return [to_py(x[k]) for k in sorted(keys)]
            return {str(k): to_py(x[k]) for k in keys}
        return x

    def to_lua(x):
        if x is None:
            return g.NULL
        if isinstance(x, dict):
            return rt.table_from({k: to_lua(v) for k, v in x.items()})
        if isinstance(x, list):
            return rt.table_from([to_lua(v) for v in x])
        return x

    g.py_encode = lambda t: json.dumps(to_py(t))
    g.py_decode = lambda s: to_lua(json.loads(s))
    rt.execute(FAKES)
    rt.execute(f'package.path = "{PLUGIN}/?.lua;" .. package.path')
    g.to_lua = to_lua
    return rt


def answer(lua, code, body=None, headers=None):
    lua.execute("answers[#answers + 1] = ...", lua.table_from({
        "code": code, "body": json.dumps(body) if body is not None else "",
        "headers": lua.table_from(headers or {})}))


def test_every_file_is_valid_lua(lua):
    for path in sorted(PLUGIN.glob("*.lua")):
        check = lua.eval("function(code, name) local f, e = loadstring(code, name); return e or 'ok' end")
        assert check(path.read_text(), path.name) == "ok"


def test_headline_and_buttons(lua):
    L = lua.require("sortrlogic")
    S = lua.globals().to_lua

    def actions(head):
        return [b.action for row in L.buttons(head).values() for b in row.values()]

    head = L.headline(S({"running": False, "done": None, "waiting": None, "tally": []}))
    assert (head.mode, head.title) == ("ready", "Ready")
    assert actions(head) == ["start", "home"]

    head = L.headline(S({"running": True, "waiting": None,
                         "tally": [{"bin": 1, "cards": 2}, {"bin": 2, "cards": 1}]}))
    assert (head.mode, head.detail) == ("sorting", "3 cards so far")
    assert actions(head) == ["stop"]
    assert L.poll_seconds(head) == 5

    head = L.headline(S({"running": True, "waiting": {"kind": "unread", "message": "Can't read it"}}))
    assert (head.mode, head.title, head.detail) == ("waiting", "A card needs you", "Can't read it")
    assert actions(head) == ["retry", "fallback", "decide_stop"]

    head = L.headline(S({"running": True, "waiting": {"kind": "full", "message": "Bin 2 is full"}}))
    assert head.title == "A bin is full"
    assert L.buttons(head)[1][1].text == "Carry on"

    head = L.headline(S({"running": False, "done": "Hopper is empty"}))
    assert (head.mode, head.detail) == ("stopped", "Hopper is empty")
    assert actions(head) == ["start", "home"]

    head = L.headline(None, "No answer")
    assert (head.mode, L.poll_seconds(head)) == ("offline", 20)
    assert actions(head) == ["refresh"]


def test_body_text(lua):
    L = lua.require("sortrlogic")
    S = lua.globals().to_lua
    status = S({"running": True, "started_at": 1000, "value": 1234.5, "warning": None, "waiting": None,
                "counts": {"saved": 7, "unsure": 1, "unknown": 2, "stuck": 1, "double": 1},
                "tally": [{"bin": 1, "label": "Bulk", "cards": 5}, {"bin": 2, "label": None, "cards": 2}]})
    health = S({"overall": "ok", "pi": {"temperature_c": 44.4}, "problems": [{"text": "Camera is slow"}]})
    home = S({"collection": {"cards": 2515, "unique": 2357, "value": 999.999}})
    text = L.body(status, health, home, 1000 + 125)
    assert "Running 2 min" in text and "CA$1,234.50 saved" in text
    assert "7 saved" in text and "2 unread" in text and "2 jams" in text
    assert "Bin 1 (Bulk):  5" in text and "Bin 2:  2" in text
    assert "Health: ok" in text and "Pi 44 °C" in text and "- Camera is slow" in text
    assert "2515 cards" in text and "CA$1,000.00" in text
    assert "This run:  0 saved" in L.body(None, None, None, 0)       # nothing known yet


def test_small_helpers(lua):
    L = lua.require("sortrlogic")
    assert L.clean_server(" mtg.outmyfocus.com/ ") == "https://mtg.outmyfocus.com"
    assert L.clean_server("10.0.0.247:5000") == "http://10.0.0.247:5000"
    assert L.clean_server("http://tower:5050//") == "http://tower:5050"
    assert L.clean_server("") == ""
    assert L.money(0) == "CA$0.00" and L.money(1234567.891) == "CA$1,234,567.89"
    assert L.run_time(0, 59) == "59 s" and L.run_time(0, 3725) == "1 h 2 min"
    headers = lua.table_from({"Set-Cookie": "other=1; Path=/, mtg_session=abc.DEF-1; Expires=Wed, 01 Jan 2027 00:00:00 GMT; HttpOnly"})
    assert L.session_cookie(headers) == "mtg_session=abc.DEF-1"
    assert L.session_cookie(lua.table_from({"content-type": "text/html"})) is None


def test_login_then_calls_send_the_cookie(lua):
    Api = lua.require("sortrapi")
    saved = []
    Api.on_cookie = saved.append
    answer(lua, 200, {"ok": True}, {"set-cookie": "mtg_session=tok123; Path=/; HttpOnly"})
    assert Api.login(Api, "nic", "pw")
    assert saved == ["mtg_session=tok123"]
    first = lua.eval("calls[1]")
    assert (first.method, first.url) == ("POST", "https://mtg.outmyfocus.com/api/login")
    assert json.loads(first.body) == {"username": "nic", "password": "pw"} and first.cookie is None

    answer(lua, 200, {"running": False, "done": None})
    status = Api.sortStatus(Api)
    assert status.running is False
    assert lua.eval("calls[2]").cookie == "mtg_session=tok123"

    answer(lua, 200, {"ok": True})
    assert Api.press(Api, "start")
    third = lua.eval("calls[3]")
    assert (third.method, third.url, third.body) == ("POST", "https://mtg.outmyfocus.com/api/machine/sort", "{}")
    answer(lua, 200, {"ok": True})
    Api.press(Api, "decide_stop")
    fourth = lua.eval("calls[4]")
    assert fourth.url.endswith("/api/machine/sort/decide") and json.loads(fourth.body) == {"action": "stop"}


def test_errors_are_plain_words(lua):
    Api = lua.require("sortrapi")
    answer(lua, 401, {"error": "Log in", "login": True})
    data, err, code = Api.sortStatus(Api)
    assert data is None and code == 401
    answer(lua, 409, {"error": "The sorter is already running"})
    data, err, code = Api.press(Api, "start")
    assert (data, err, code) == (None, "The sorter is already running", 409)
    answer(lua, 502, None)                                   # a proxy's HTML error page
    data, err, code = Api.home(Api)
    assert data is None and "502" in err
    data, err = Api.health(Api)                              # nothing answers at all
    assert data is None and "Wi-Fi" in err
    answer(lua, 401, {"error": "Wrong username or password"})
    ok, err, code = Api.login(Api, "nic", "bad")
    assert ok is None
