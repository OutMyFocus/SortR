"""Each account's settings follow it to every device (mtgscanner/prefs.py, webui/prefs.js)."""

import json
import re
from pathlib import Path

from test_accounts import AWAY, app, device, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401


def boot(page) -> dict:
    """The settings a page was handed, and a check that they come before every other script."""
    html = page.get_data(as_text=True)
    m = re.search(r"<script>window\.SORTR_PREFS=(.*?);</script>", html)
    assert m, "the page has no settings"
    assert html.index("SORTR_PREFS") < html.index("/static/look.js") if "/static/look.js" in html else True
    first_script = html.index("<script")
    assert html.index("window.SORTR_PREFS") == first_script + len("<script>")
    assert re.search(r'/static/prefs\.js\?v=\w+', html)
    return json.loads(m.group(1))


def test_without_accounts_one_set_of_settings(app, tmp_path):  # noqa: F811
    c = device(app)
    assert boot(c.get("/collection")) == {"user": "", "values": {}, "saved": False, "lacks": []}
    r = c.post("/api/prefs", json={"set": {"mtg-scanner-look": '{"theme":"dark"}', "sortr-side": "mini"}})
    assert r.status_code == 200, r.get_json()
    other = device(app)   # another phone
    assert boot(other.get("/play"))["values"] == {"mtg-scanner-look": '{"theme":"dark"}', "sortr-side": "mini"}
    assert (tmp_path / "prefs.json").exists()
    # forgetting one keeps the rest
    c.post("/api/prefs", json={"set": {"sortr-side": None}})
    assert c.get("/api/prefs").get_json()["values"] == {"mtg-scanner-look": '{"theme":"dark"}'}


def test_each_account_has_its_own_and_they_follow_it(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert nic.post("/api/prefs", json={"set": {"mtg-play-awake": "off", "mtg-life": '{"players":[]}'}}).status_code == 200
    assert sam.post("/api/prefs", json={"set": {"mtg-scanner-look": '{"theme":"light"}'}}).status_code == 200
    # Nic on his phone: logs in, the page arrives with his settings and not Sam's
    phone = device(app)
    assert phone.post("/api/login", json={"username": "Nic", "password": "secret-1"}).status_code == 200
    got = boot(phone.get("/play"))
    assert got["user"] == "nic" and got["saved"] is True
    assert got["values"] == {"mtg-play-awake": "off", "mtg-life": '{"players":[]}'}
    assert boot(sam.get("/"))["values"] == {"mtg-scanner-look": '{"theme":"light"}'}
    assert (tmp_path / "users" / "sam" / "prefs.json").exists()


def test_pages_before_login_get_nothing(app, tmp_path):  # noqa: F811
    turn_on(app, tmp_path)
    stranger = device(app)
    r = stranger.get("/login")
    assert "SORTR_PREFS" not in r.get_data(as_text=True)
    assert stranger.get("/api/prefs").status_code == 401
    assert stranger.post("/api/prefs", json={"set": {"sortr-side": "mini"}}).status_code == 401


def test_a_viewer_keeps_settings_too(app, tmp_path):  # noqa: F811
    nic, _ = turn_on(app, tmp_path)
    assert nic.post("/api/accounts/add", json={"username": "vic", "password": "viewer-1", "name": "Vic",
                                               "perms": []}).status_code == 200
    vic = device(app)
    assert vic.post("/api/login", json={"username": "vic", "password": "viewer-1"}).status_code == 200
    assert vic.post("/api/prefs", json={"set": {"sortr-home": "{}"}}).status_code == 200


def test_bad_settings_are_refused(app):  # noqa: F811
    c = device(app)
    assert c.post("/api/prefs", json={"set": {"bad key!": "x"}}).status_code == 400
    assert c.post("/api/prefs", json={"set": {"sortr-x": 5}}).status_code == 400
    assert c.post("/api/prefs", json={"set": {"sortr-x": "x" * 300_000}}).status_code == 400
    r = c.post("/api/prefs", json={"set": {"sortr-x": "1"}}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert c.get("/api/prefs").get_json()["values"] == {}


def test_settings_in_a_page_cant_break_out_of_the_script(app):  # noqa: F811
    c = device(app)
    c.post("/api/prefs", json={"set": {"sortr-x": "</script><script>alert(1)</script>"}})
    html = c.get("/").get_data(as_text=True)
    assert "</script><script>alert(1)" not in html
    assert boot(c.get("/"))["values"]["sortr-x"] == "</script><script>alert(1)</script>"


def test_a_page_knows_what_its_account_cant_use(app, tmp_path):  # noqa: F811
    """A member sees no sorter buttons and a viewer no scanning ones: the page is told which
    permissions its account lacks, and hides what is marked for them."""
    nic, sam = turn_on(app, tmp_path)
    assert boot(nic.get("/"))["lacks"] == []
    assert boot(sam.get("/decks"))["lacks"] == ["machine", "admin"]
    assert nic.post("/api/accounts/add", json={"username": "vic", "password": "viewer-1", "name": "Vic",
                                               "perms": []}).status_code == 200
    vic = device(app)
    assert vic.post("/api/login", json={"username": "vic", "password": "viewer-1"}).status_code == 200
    assert boot(vic.get("/"))["lacks"] == ["scan", "edit", "machine", "admin"]
    web = Path(__file__).resolve().parent.parent / "webui"
    assert 'classList.add("lacks-" + p)' in (web / "prefs.js").read_text("utf-8")
    css = (web / "style.css").read_text("utf-8")
    for perm in ("scan", "edit", "machine", "admin"):
        assert f':root.lacks-{perm} [data-needs~="{perm}"]' in css
    # the sorter's button on the Decks page is one of them
    assert re.search(r'id="pullDeck"[^>]*data-needs="machine"', (web / "decks.html").read_text("utf-8"))
