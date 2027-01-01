"""A page that was closed by the phone, or stopped on an error, says so in the app's log."""
import json
import logging
import subprocess

import pytest

from app import WEB, Scanner, create_app
from mtgscanner import page_trouble
from test_accounts import app, device, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401  (db is a fixture)

IPHONE = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15"}


@pytest.fixture(autouse=True)
def fresh():
    page_trouble._times.clear()


def test_it_lands_in_the_log(db, caplog):  # noqa: F811
    c = create_app(Scanner(db, None, source=None)).test_client()
    with caplog.at_level(logging.WARNING):
        assert c.post("/api/trouble", json={"page": "/boosters", "kind": "closed"}, headers=IPHONE).status_code == 200
        assert c.post("/api/trouble", json={"page": "/decks", "kind": "error", "said": "TypeError:\nx is null" + "y" * 900}).status_code == 200
    said = [r.getMessage() for r in caplog.records if r.name == page_trouble.__name__]
    assert said[0].startswith("Page /boosters was closed by the browser while it was open (iPhone)")
    assert "TypeError: x is null" in said[1] and "\n" not in said[1] and len(said[1]) < 400


def test_only_what_a_page_says_and_not_without_end(db, caplog):  # noqa: F811
    c = create_app(Scanner(db, None, source=None)).test_client()
    for js in ({}, [], {"page": "/x?q=secret", "kind": "closed"}, {"page": "https://a.b", "kind": "closed"}, {"page": "/x", "kind": "other"}):
        assert c.post("/api/trouble", json=js).status_code == 400
    with caplog.at_level(logging.WARNING):
        for _ in range(page_trouble.MOST + 20):
            assert c.post("/api/trouble", json={"page": "/x", "kind": "closed"}).status_code == 200
    assert len([r for r in caplog.records if r.name == page_trouble.__name__]) == page_trouble.MOST


def test_members_can_and_strangers_cant(app, tmp_path):  # noqa: F811
    _, sam = turn_on(app, tmp_path)
    assert sam.post("/api/trouble", json={"page": "/decks", "kind": "closed"}).status_code == 200
    assert device(app).post("/api/trouble", json={"page": "/decks", "kind": "closed"}).status_code == 401


def test_the_page_tells_a_crash_from_leaving():
    js = (WEB / "shell.js").read_text(encoding="utf-8")
    code = js[js.index("  // ---------- trouble on this page"):js.index("  // ---------- a new version of SortR")]
    run = """
      const tab = new Map(), sent = [];
      const sessionStorage = { getItem: k => tab.get(k) ?? null, setItem: (k, v) => tab.set(k, v), removeItem: k => tab.delete(k) };
      const realFetch = async (u, o) => { sent.push(JSON.parse(o.body)); };
      function open(pathname) {
        const on = {}, addEventListener = (n, f) => { (on[n] ||= []).push(f); }, document = { hidden: false, addEventListener };
        const location = { pathname, origin: "https://x" };
        new Function("sessionStorage", "realFetch", "addEventListener", "document", "location", CODE)(sessionStorage, realFetch, addEventListener, document, location);
        return { fire: (n, e) => (on[n] || []).forEach(f => f(e || {})), document };
      }
      let p = open("/boosters"); p.fire("pagehide");                                   // left the usual way
      p = open("/decks"); p.document.hidden = true; p.fire("visibilitychange");        // put away, then dropped by the phone
      p = open("/boosters");                                                           // and this one dies while it's open
      const none = sent.length; p = open("/boosters");
      p.fire("unhandledrejection", { reason: new Error("SortR can't be reached") });   // no signal isn't a fault of the page
      p.fire("error", { message: "TypeError: a", filename: "https://x/static/a.js?v=1", lineno: 3 });
      p.fire("error", { message: "Script error.", filename: "" });                     // a browser extension's
      console.log(JSON.stringify([none, sent]));
    """
    out = subprocess.run(["node", "-e", f"const CODE = {json.dumps(code)};\n{run}"], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [0, [{"page": "/boosters", "kind": "closed"},
                                          {"page": "/boosters", "kind": "error", "said": "TypeError: a (a.js line 3)"}]]
