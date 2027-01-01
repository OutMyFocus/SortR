"""A tap on a saved card shows at once, and a collection is priced without looking everything up
again for every card in it."""
import json
import shutil
import sqlite3
import subprocess

import pytest

from app import WEB
from mtgscanner import accounts, database, deck_finds, library, sort_rules
from test_library import REPRINT, client, live  # noqa: F401  (fixtures)
from test_scanner import db  # noqa: F401  (a fixture)


def change(tmp_path, code):
    """Run some JavaScript with the page's own change.js (as C) and give back what it prints."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    script = tmp_path / "run.js"
    script.write_text("global.window = {};\n" + (WEB / "change.js").read_text(encoding="utf-8")
                      + "\nconst C = window.SortRChange, show = x => console.log(JSON.stringify(x));\n" + code)
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def post(client, what="edit", **body):  # noqa: F811
    return client.post(f"/api/collection/{what}", json=body).get_json()


@pytest.mark.parametrize("body", [
    {"key": "id1#normal", "step": 1}, {"key": "id1#normal", "step": -1}, {"key": "id2#normal", "step": -1},
    {"key": "id1#normal", "foil": True}, {"key": "id1#normal", "delete": True}, {"key": "id1#normal", "printing": REPRINT},
    {"keys": ["id1#normal"], "proxy": True}, {"keys": ["id1#normal", "id2#normal"], "condition": "LP"},
    {"keys": ["id1#normal"], "add_tag": "Trade"}, {"keys": ["id1#normal"], "location": "Box 1"},
    {"keys": ["id1#normal"], "paid": 2.5}])
def test_a_tap_shows_what_the_server_then_says(client, tmp_path, body):  # noqa: F811
    for card in ("id1", "id1", "id2"):
        client.post("/api/add", json={"id": card})
    client.post("/api/add", json={"id": "id1", "foil": True})     # the foil joins these
    before = client.get("/api/collection").get_json()
    answer = post(client, "details" if "keys" in body else "edit", **body, brief=True)
    after = client.get("/api/collection").get_json()
    assert "cards" not in answer
    here, merged = change(tmp_path, f"""
      const before = {json.dumps(before["cards"])}, answer = {json.dumps(answer)};
      const now = C.apply(before, {json.dumps(body)}).cards;
      show([now, C.merge(now, answer)]);""")
    want = {c["key"]: c for c in after["cards"]}
    assert {c["key"]: c for c in merged} == want                  # the short answer is enough
    for k in ("qty", "foil", "proxy", "tags", "place", "condition"):
        assert {c["key"]: c[k] for c in here} == {key: c[k] for key, c in want.items()}, k
    assert answer["summary"] == after["summary"]


def test_two_quick_taps_both_count(tmp_path):
    """Foil twice in a row: the second tap finds the card under its new key."""
    got = change(tmp_path, """
      const c = { key: "a#normal", id: "a", name: "A", qty: 2, price: 3, value: 6, foil: false, proxy: false };
      const one = C.apply([c], { key: "a#normal", foil: true }), key = one.keys["a#normal"];
      show([key, C.apply(one.cards, { key, foil: false }).cards, C.apply(one.cards, { key: "gone#normal", step: 1 }).cards.length]);""")
    assert got[0] == "a#foil" and got[1][0]["key"] == "a#normal" and got[1][0]["qty"] == 2 and got[2] == 1


def test_cards_that_came_in_meanwhile_mean_reading_the_list_again(client, tmp_path):  # noqa: F811
    client.post("/api/add", json={"id": "id1"})
    before = client.get("/api/collection").get_json()["cards"]
    client.post("/api/add", json={"id": "id2"})                   # the sorter saved one
    answer = post(client, key="id1#normal", step=1, brief=True)
    assert change(tmp_path, f"show(C.merge({json.dumps(before)}, {json.dumps(answer)}))") is None


def test_the_decks_are_looked_up_once_for_a_whole_collection(client, db, monkeypatch):  # noqa: F811
    """A rule for a member's decks looked all of them up again for every card: over half the
    wait on every page that shows cards."""
    accounts.setup("nic", "a long password", "Nic")
    accounts.add("kim", "a long password", "Kim")
    rule = [{"bin": 3, "on": True, "match": "all", "conds": [{"f": "finds", "kinds": list(deck_finds.KINDS), "deck": d, "not": False}]}
            for d in ("", "@kim")]
    sort_rules.save({"rules": rule, "fallback": 1})
    asked = []
    real = deck_finds.for_rules
    monkeypatch.setattr(deck_finds, "for_rules", lambda: asked.append(1) or real())
    rows = [{"Name": f"Card {i}", "Quantity": "1", "Set code": "AAA", "Collector number": str(i), "Foil": "normal"} for i in range(50)]
    library.holdings(rows, db)
    assert len(asked) == 2          # the decks here, and Kim's


def test_a_card_is_found_by_name_without_reading_every_printing(tmp_path):
    conn = database.connect(tmp_path / "cards.db")
    plan = " ".join(str(r) for r in conn.execute("EXPLAIN QUERY PLAN SELECT id FROM cards WHERE name = ? COLLATE NOCASE", ("x",)))
    assert "cards_by_name" in plan
    conn.close()


def test_a_database_that_cant_take_the_index_still_opens(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "NAME_INDEX", "CREATE INDEX broken ON nothing (name)")
    conn = database.connect(tmp_path / "cards.db")
    assert isinstance(conn, sqlite3.Connection)
    conn.close()


def test_a_tap_sent_again_by_the_next_page_counts_once(client):  # noqa: F811
    client.post("/api/add", json={"id": "id1"})
    tap = {"key": "id1#normal", "step": 2, "brief": True, "tap": "abcdefgh1"}
    assert "changed" in post(client, **tap)
    assert post(client, **tap) == {"again": True}                 # the page was left before the answer came
    post(client, **{**tap, "tap": "abcdefgh2"})
    client.post("/api/collection/edit", json={"key": "id1#normal", "step": 1})      # without one: as always
    assert client.get("/api/collection").get_json()["cards"][0]["qty"] == 6
    what = {"keys": ["id1#normal"], "proxy": True, "tap": "abcdefgh3"}
    post(client, "details", **what)
    assert post(client, "details", **what) == {"again": True}
