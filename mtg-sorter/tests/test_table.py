"""A shared table (mtgscanner/table.py): one game on everyone's own phone, joined with a
code and no account, and the finished game in the log of everyone who has one."""

import json
import random
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from app import Scanner, create_app
from mtgscanner import accounts, config, play, table, table_rules as rules
from test_scanner import db  # noqa: F401  (db is a fixture)

WEB = Path(__file__).resolve().parent.parent / "webui"


@pytest.fixture
def app(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(table, "TABLES", table.Tables())
    accounts._tries.clear()
    return create_app(Scanner(db, None, source=None))


def phone(app, username=None, ip="203.0.113.7"):
    """Somebody's phone, on the internet: logged in, or a friend without an account."""
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    if username:
        c.set_cookie(accounts.COOKIE, accounts.session_token(username))
    return c


def sit(c, code, name, deck="", **more):
    r = c.post(f"/api/table/{code}/join", json={"name": name, "deck": deck, **more})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def do(c, code, key, *ops):
    return c.post(f"/api/table/{code}/do", json={"key": key, "ops": list(ops)})


@pytest.fixture
def people(app):
    accounts.setup("nora", "password1", "Nora")
    accounts.add("sam", "password1", "Sam", ["scan", "edit"])
    accounts.add("vic", "password1", "Vic", role="viewer")
    return app


# --- Joining ---

def test_friends_without_an_account_play_at_a_members_table(people):
    host, friend = phone(people, "nora"), phone(people)
    opened = host.post("/api/tables/open", json={"start": 40}).get_json()
    code = opened["code"]
    assert len(code) == 6 and not set(code) & set("ILO01")
    nora = sit(host, code, "Nora", "Krenko", key=opened["key"])
    assert nora["me"]["host"] is True
    assert friend.get(f"/table/{code}").status_code == 200
    ana = sit(friend, code.lower(), "Ana", "Wilhelt")
    assert [s["name"] for s in ana["game"]["seats"]] == ["Nora", "Ana"] and ana["me"]["host"] is False
    assert do(friend, code, ana["key"], {"do": "life", "seat": ana["me"]["seat"], "by": -3}).status_code == 200
    assert host.get(f"/api/table/{code}").get_json()["game"]["seats"][1]["life"] == 37


def test_a_table_opens_nothing_else(people):
    """The code is for one game: the rest of the site still asks a stranger to log in."""
    host, friend = phone(people, "nora"), phone(people)
    code = host.post("/api/tables/open", json={}).get_json()["code"]
    seen = friend.get(f"/api/table/{code}").get_data(as_text=True)
    assert "nora" not in seen and "key" not in json.loads(seen)
    for path in ("/api/decks", "/api/games", "/api/tables", "/api/collection", "/api/table"):
        assert friend.get(path).status_code in (401, 404), path
    assert friend.post("/api/tables/open", json={}).status_code == 401
    assert friend.post("/api/games/add", json={}).status_code == 401
    page = friend.get(f"/table/{code}")
    assert "SORTR_PREFS" not in page.get_data(as_text=True)
    assert "script-src 'self'" in page.headers["Content-Security-Policy"] and page.headers["Cache-Control"] == "no-store"


def test_looking_needs_no_seat_but_changing_does(people):
    host, watcher = phone(people, "nora"), phone(people)
    opened = host.post("/api/tables/open", json={"names": ["Ana"]}).get_json()
    code, seat = opened["code"], watcher.get(f"/api/table/{opened['code']}").get_json()["game"]["seats"][0]["id"]
    assert do(watcher, code, "", {"do": "life", "seat": seat, "by": -1}).status_code == 403
    assert watcher.post(f"/api/table/{code}/close", json={"key": "x"}).status_code == 403
    assert watcher.post(f"/api/table/{code}/finish", json={"winner": seat}).status_code == 403
    guest = sit(watcher, code, "Ana", seat=seat)
    assert watcher.post(f"/api/table/{code}/close", json={"key": guest["key"]}).status_code == 403
    assert host.post(f"/api/table/{code}/close", json={"key": opened["key"]}).status_code == 200
    assert watcher.get(f"/api/table/{code}").status_code == 404


def test_guessing_codes_is_slowed_down(people):
    stranger = phone(people, ip="203.0.113.99")
    codes = [stranger.get(f"/api/table/AAAAA{c}").status_code for c in "ABCDEFGHJKMNPQ"]
    assert codes[0] == 404 and codes[-1] == 429


def test_a_member_sits_back_down_from_another_phone(people):
    a, b, friend = phone(people, "sam"), phone(people, "sam"), phone(people)
    code = a.post("/api/tables/open", json={}).get_json()["code"]
    first, again = sit(a, code, "Sam"), sit(b, code, "Sam")
    assert first["me"]["seat"] == again["me"]["seat"] and len(again["game"]["seats"]) == 1
    r = friend.post(f"/api/table/{code}/join", json={"name": "Me", "seat": first["me"]["seat"]})
    assert r.status_code == 400 and "Sam is sitting there" in r.get_json()["error"]
    assert [t["code"] for t in a.get("/api/tables").get_json()["tables"]] == [code]
    assert phone(people, "nora").get("/api/tables").get_json()["tables"] == []


def test_six_players_at_most_and_a_name_is_needed(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    assert c.post(f"/api/table/{code}/join", json={"name": "  "}).status_code == 400
    for i in range(6):
        sit(app.test_client(), code, f"P{i}")
    assert app.test_client().post(f"/api/table/{code}/join", json={"name": "P7"}).status_code == 400


# --- Playing ---

def test_the_same_tap_sent_twice_counts_once(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    me = sit(c, code, "Ana")
    tap = {"do": "life", "seat": me["me"]["seat"], "by": -1, "i": "x-1"}
    do(c, code, me["key"], tap)
    got = do(c, code, me["key"], tap, {**tap, "i": "x-2"}).get_json()
    assert got["game"]["seats"][0]["life"] == 38 and got["done"] == ["x-1", "x-2"]


def test_a_tap_that_cannot_be_done_does_not_hold_up_the_rest(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    me = sit(c, code, "Ana")
    ok = {"do": "life", "seat": me["me"]["seat"], "by": 1}
    r = do(c, code, me["key"], {"do": "life", "seat": "nobody", "by": 1}, {"do": "life", "seat": me["me"]["seat"]}, 7, ok)
    assert r.status_code == 200 and r.get_json()["game"]["seats"][0]["life"] == 41
    assert do(c, code, me["key"], {"do": "bogus"}).status_code == 400


def test_the_server_throws_the_dice(app, monkeypatch):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    me = sit(c, code, "Ana")
    monkeypatch.setattr(table.secrets, "randbelow", lambda n: 3)
    got = do(c, code, me["key"], {"do": "roll", "what": "d20", "r": 20}).get_json()
    assert got["game"]["said"]["n"] == 4


def test_a_waiting_phone_hears_of_a_change_at_once(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    me = sit(c, code, "Ana")
    got = {}

    def listen():
        start = time.monotonic()
        got["js"] = app.test_client().get(f"/api/table/{code}?rev={me['rev']}").get_json()
        got["took"] = time.monotonic() - start
    t = threading.Thread(target=listen)
    t.start()
    time.sleep(0.3)
    do(c, code, me["key"], {"do": "life", "seat": me["me"]["seat"], "by": -5})
    t.join(5)
    assert got["js"]["game"]["seats"][0]["life"] == 35 and 0.2 < got["took"] < 4


def test_an_update_of_the_server_does_not_end_the_game(app, tmp_path, monkeypatch):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    me = sit(c, code, "Ana")
    table.TABLES._saved = 0            # the last write was a while ago
    do(c, code, me["key"], {"do": "life", "seat": me["me"]["seat"], "by": -9})
    monkeypatch.setattr(table, "TABLES", table.Tables())
    assert do(c, code, me["key"], {"do": "life", "seat": me["me"]["seat"], "by": -1}).get_json()["game"]["seats"][0]["life"] == 30


# --- The end of the game ---

def test_the_finished_game_is_in_the_log_of_everyone_with_one(people):
    nora, sam, vic, friend = phone(people, "nora"), phone(people, "sam"), phone(people, "vic"), phone(people)
    code = nora.post("/api/tables/open", json={}).get_json()["code"]
    seats = [sit(c, code, n, d) for c, n, d in ((nora, "Nora", "Krenko"), (sam, "Sam", "Wilhelt"), (vic, "Vic", ""), (friend, "Ana", "Vito"))]
    ids, key = [s["me"]["seat"] for s in seats], seats[3]["key"]
    do(friend, code, key, {"do": "begin", "seat": ids[1]})
    for _ in range(4):
        k = friend.get(f"/api/table/{code}").get_json()["game"]["turn"]["k"]
        do(friend, code, key, {"do": "next", "k": k}, {"do": "next", "k": k})       # two phones at once: one turn
    over = friend.post(f"/api/table/{code}/finish", json={"key": key, "winner": ids[3]}).get_json()["over"]
    assert over == {"winner": ids[3], "logs": 2}          # Nora and Sam: Vic's account only looks
    assert friend.post(f"/api/table/{code}/finish", json={"key": key, "winner": ids[0]}).get_json()["over"] == over
    for c in (nora, sam):
        game, = c.get("/api/games").get_json()["games"]
        assert [p["name"] for p in game["players"]] == ["Sam", "Vic", "Ana", "Nora"]    # whoever went first on top
        assert game["winner"] == 2 and game["turns"] == 2 and game["seated"] is True
    assert vic.get("/api/games").get_json()["games"] == []


def test_a_won_game_nobody_saved_saves_itself(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    a, b = sit(c, code, "Ana"), sit(app.test_client(), code, "Ben")
    do(c, code, a["key"], {"do": "life", "seat": b["me"]["seat"], "by": -40})
    assert play.load_games() == []
    table.TABLES.sweep(time.time() + table.SETTLED + 5)
    assert [g["players"][g["winner"]]["name"] for g in play.load_games()] == ["Ana"]
    table.TABLES.sweep(time.time() + table.SETTLED + 50)
    assert len(play.load_games()) == 1
    table.TABLES.sweep(time.time() + table.IDLE + 5)
    assert c.get(f"/api/table/{code}").status_code == 404


def test_a_new_game_saves_the_won_one_first(app):
    c = app.test_client()
    code = c.post("/api/tables/open", json={}).get_json()["code"]
    a, b = sit(c, code, "Ana"), sit(app.test_client(), code, "Ben")
    do(c, code, a["key"], {"do": "life", "seat": b["me"]["seat"], "by": -40})
    got = do(c, code, a["key"], {"do": "new"}).get_json()
    assert [s["life"] for s in got["game"]["seats"]] == [40, 40] and got["over"] is None
    do(c, code, a["key"], {"do": "new"})                    # nobody has won this one: nothing to save
    assert len(play.load_games()) == 1


# --- The picture friends point their camera at ---

def test_the_qr_code_opens_the_table(people):
    import cv2
    import numpy as np
    import re
    host = phone(people, "nora")
    code = host.post("/api/tables/open", json={}).get_json()["code"]
    svg = phone(people).get(f"/api/table/{code}/qr.svg", headers={"Host": "cards.example.org"}).get_data(as_text=True)
    left, _, size, _ = (int(n) for n in re.search(r'viewBox="([^"]+)"', svg).group(1).split())
    grid = np.full((size, size), 255, np.uint8)
    for x, y in re.findall(r"M(-?\d+) (-?\d+)h1v1h-1z", svg):
        grid[int(y) - left][int(x) - left] = 0
    words, *_ = cv2.QRCodeDetector().detectAndDecode(cv2.resize(np.pad(grid, 4, constant_values=255), None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST))
    assert words.endswith(f"cards.example.org/table/{code}")


# --- The rules ---

def game(n=4):
    return rules.new_game(40, [rules.new_seat(c, f"P{c}", 40) for c in "abcdef"[:n]])


def test_commander_damage_takes_life_and_21_from_one_commander_is_out():
    g = game()
    rules.apply(g, {"do": "cmd", "seat": "a", "from": "b", "which": 0, "by": 20}, 0)
    rules.apply(g, {"do": "cmd", "seat": "a", "from": "b", "which": 1, "by": 5}, 0)     # its partner counts apart
    assert g["seats"][0]["life"] == 15 and not rules.is_out(g["seats"][0])
    rules.apply(g, {"do": "cmd", "seat": "a", "from": "b", "which": 0, "by": 1}, 0)
    assert rules.is_out(g["seats"][0])
    rules.apply(g, {"do": "out", "seat": "a", "to": False}, 0)                          # a card says they can't lose
    assert not rules.is_out(g["seats"][0])


def test_the_turn_skips_whoever_is_out_and_counts_rounds_and_time():
    g = game(3)
    rules.apply(g, {"do": "begin", "seat": "b"}, 0)
    rules.apply(g, {"do": "life", "seat": "c", "by": -40}, 0)
    rules.apply(g, {"do": "next", "k": 1}, 30_000)
    assert (g["turn"]["seat"], g["turn"]["round"]) == ("a", 1) and g["times"]["b"] == [30, 1]
    rules.apply(g, {"do": "pause", "on": True}, 40_000)
    rules.apply(g, {"do": "pause", "on": False}, 900_000)
    rules.apply(g, {"do": "next", "k": 2}, 905_000)
    assert (g["turn"]["seat"], g["turn"]["round"]) == ("b", 2) and g["times"]["a"] == [15, 1]


def test_leaving_the_table_leaves_nothing_behind():
    g = game(3)
    for op in ({"do": "begin", "seat": "a"}, {"do": "mark", "what": "monarch", "seat": "a"},
               {"do": "cmd", "seat": "b", "from": "a", "by": 3}, {"do": "remove", "seat": "a"}):
        rules.apply(g, op, 1000)
    assert (g["first"], g["turn"]["seat"], g["monarch"], g["seats"][0]["cmd"]) == ("b", "b", None, {})


def random_ops(rng, n):
    seats, ops = list("abcdef"), []
    for i in range(n):
        s, o = rng.choice(seats), rng.choice(seats)
        ops.append([rng.choice([
            {"do": "life", "seat": s, "by": rng.randint(-15, 8)}, {"do": "life", "seat": s, "by": 1.5},
            {"do": "count", "seat": s, "what": rng.choice(["poison", "energy", "exp", "rad", "nope"]), "by": rng.randint(-2, 4)},
            {"do": "cmd", "seat": s, "from": o, "which": rng.randint(0, 1), "by": rng.randint(-3, 9)},
            {"do": "partner", "seat": s, "on": rng.random() < .5}, {"do": "mark", "what": "monarch", "seat": rng.choice([s, None])},
            {"do": "mark", "what": "initiative", "seat": s}, {"do": "day", "to": rng.choice(["day", "night", None, "x"])},
            {"do": "name", "seat": s, "name": rng.choice(["  Zoé   B ", "", "x" * 40, "🐉" * 30])}, {"do": "name", "seat": s, "deck": " My  deck"},
            {"do": "out", "seat": s, "to": rng.choice([True, False, None])}, {"do": "move", "seat": s, "by": rng.choice([-1, 1])},
            {"do": "begin", "seat": s}, {"do": "next", "k": rng.randint(1, 4)}, {"do": "next", "k": "now"}, {"do": "next", "k": "now"},
            {"do": "next", "k": "now"}, {"do": "turn", "seat": s}, {"do": "pause", "on": rng.random() < .5},
            {"do": "roll", "what": rng.choice(["first", "coin", "d6", "d20", "plane", "d7"]), "r": rng.randint(1, 9999)},
            {"do": "planes", "on": rng.random() < .8, "r": rng.randint(1, 9999)}, {"do": "walk"},
            {"do": "add", "id": s, "name": "New " + s, "deck": ""}, {"do": "remove", "seat": s}, {"do": "clock_off"},
            {"do": "new"} if rng.random() < .3 else {"do": "walk"}, {"do": "new", "start": rng.choice([20, 0])} if rng.random() < .3 else {"do": "walk"},
            {"do": "bogus"}]), i * 7300 + rng.randint(0, 999)])
    return ops


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the browser's rules")
def test_the_browser_and_the_server_play_by_the_same_rules(tmp_path):
    rng = random.Random(11)
    runs = [random_ops(rng, 160) for _ in range(60)]
    (tmp_path / "runs.json").write_text(json.dumps(runs))
    script = """
      const G = require(process.argv[1]), runs = JSON.parse(require("fs").readFileSync(process.argv[2]));
      console.log(JSON.stringify(runs.map(ops => {
        const g = G.newGame(40, ["a", "b", "c", "d"].map(c => G.newSeat(c, "P" + c, 40))), seen = [];
        for (let [op, now] of ops) {
          if (op.k === "now") op = { ...op, k: g.turn ? g.turn.k : 0 };
          let err = null; try { G.apply(g, op, now); } catch (e) { err = e.message; }
          seen.push([err, JSON.parse(JSON.stringify(g)), G.lastOne(g), g.seats.length ? G.asLog(g, g.seats[0].id, now) : null]);
        }
        return seen;
      })));"""
    out = subprocess.run(["node", "-e", script, str(WEB / "game.js"), str(tmp_path / "runs.json")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    for ops, theirs in zip(runs, json.loads(out.stdout)):
        g = game()
        for (op, now), (err, state, last, log) in zip(ops, theirs):
            if op.get("k") == "now":
                op = op | {"k": g["turn"]["k"] if g["turn"] else 0}
            said = None
            try:
                rules.apply(g, op, now)
            except ValueError as e:
                said = str(e)
            assert (said, json.loads(json.dumps(g)), rules.last_one(g)) == (err, state, last), op
            assert (rules.as_log(g, g["seats"][0]["id"], now) if g["seats"] else None) == log


# --- The Games page ---

def test_who_wins_from_which_seat_with_which_deck_and_how_fast(app):
    c = app.test_client()
    old = {"date": "2020-01-01", "winner": 0, "players": [{"name": "Ana", "deck": "Vito"}, {"name": "Ben"}]}
    new = {"date": time.strftime("%Y-%m-%d"), "winner": 1, "seated": True, "minutes": 90, "turns": 8,
           "players": [{"name": "Ana", "deck": "Krenko", "secs": 600, "turns": 8}, {"name": "Ben", "deck": "Wilhelt", "secs": 60, "turns": 8}]}
    assert c.post("/api/games/add", json=old).status_code == 200
    s = c.post("/api/games/add", json=new).get_json()["stats"]
    assert {p["label"]: (p["wins"], p["games"], p["turn_secs"], p["fair"]) for p in s["players"]} == {"Ana": (1, 2, 75, .5), "Ben": (1, 2, 8, .5)}
    assert [(r["label"], r["wins"]) for r in s["seats"]] == [("Went first", 0), ("Second", 1)]      # only the game that knows
    assert s["minutes"] == 90 and s["players"][0]["decks"]
    assert len(c.get("/api/games?days=30").get_json()["games"]) == 1
    assert c.get("/games").status_code == 200


def test_the_planes_are_all_there():
    planes = json.loads((WEB / "planes.json").read_text(encoding="utf-8"))
    assert len(planes) > 150 and all(len(p["id"]) == 36 and p["n"] and p["t"].split(" ")[0] in ("Plane", "Phenomenon") for p in planes)
