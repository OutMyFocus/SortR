"""A saved deck's earlier versions, and the link that shows one deck to someone who has no
account (and shows them nothing else)."""

import json
import re
from pathlib import Path

import pytest

from app import Scanner, create_app
from mtgscanner import accounts, card_facts, config, decks, security, system
from test_scanner import db  # noqa: F401  (db is a fixture)

AWAY = {"REMOTE_ADDR": "10.0.0.5"}   # a phone, not the sorter itself
WEB = Path(__file__).resolve().parent.parent / "webui"
DAY = 86400
LIST = """Commander
1 Tatyova, Benthic Druid

Deck
1 Sol Ring
1 Cultivate (M21) 177
// borrowed from Sam, give it back
1 Llanowar Elves
1 Made Up Card
30 Forest

Sideboard
2 Duress

Maybeboard
1 Counterspell"""
CARDS = [("Tatyova, Benthic Druid", "{3}{G}{U}", 5, "Legendary Creature — Merfolk Druid", "GU"),
         ("Sol Ring", "{1}", 1, "Artifact", ""), ("Cultivate", "{2}{G}", 3, "Sorcery", "G"),
         ("Llanowar Elves", "{G}", 1, "Creature — Elf Druid", "G"), ("Forest", "", 0, "Basic Land — Forest", "G"),
         ("Duress", "{B}", 1, "Sorcery", "B"), ("Counterspell", "{U}{U}", 2, "Instant", "U")]


@pytest.fixture
def clock(monkeypatch):
    """The time the app reads, moved by hand: t[0] += seconds."""
    t = [1_800_000_000]
    monkeypatch.setattr(decks.time, "time", lambda: t[0])
    return t


@pytest.fixture
def app(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    accounts._tries.clear()
    card_facts.forget()
    yield create_app(Scanner(db, None, source=None))
    card_facts.forget()
    accounts._tries.clear()


def device(app):
    c = app.test_client()
    c.environ_base.update(AWAY)
    return c


def card_list(tmp_path):
    """The list of every card (carddb.json), with the few cards these decks use."""
    rows = [{"n": n, "m": m, "v": v, "t": t, "o": "", "ci": ci} for n, m, v, t, ci in CARDS]
    (tmp_path / "carddb.json").write_text(json.dumps({"v": 1, "n": len(rows), "cards": rows}))
    card_facts.forget()


def people(app):
    """Accounts on: Nic owns the site, Sam is a member, Vi can only look."""
    nic = device(app)
    assert nic.post("/api/accounts/setup", json={"username": "nic", "password": "secret-1"}).status_code == 200
    for name, role in (("sam", "member"), ("vi", "viewer")):
        assert nic.post("/api/accounts/add", json={"username": name, "password": "pass-123", "role": role}).status_code == 200
    sam, vi = device(app), device(app)
    assert sam.post("/api/login", json={"username": "sam", "password": "pass-123"}).status_code == 200
    assert vi.post("/api/login", json={"username": "vi", "password": "pass-123"}).status_code == 200
    return nic, sam, vi


def save(client, text, deck_id=None, name="Burn"):
    r = client.post("/api/decks/save", json={"id": deck_id, "name": name, "text": text})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["deck"]


def versions(client, deck_id):
    return client.get("/api/decks/history", query_string={"id": deck_id}).get_json()


# --- Earlier versions -------------------------------------------------------------------------

def test_a_change_keeps_the_list_from_before(app, clock):
    c = device(app)
    deck = save(c, "4 Lightning Bolt\n4 Shock")
    assert deck["versions"] == 0 and versions(c, deck["id"])["versions"] == []
    clock[0] += 3 * DAY
    deck = save(c, "4 Lightning Bolt\n2 Shock\n2 Lava Spike\nSideboard\n1 Duress", deck["id"])
    assert deck["versions"] == 1
    assert c.get("/api/decks").get_json()["decks"][0]["versions"] == 1
    h = versions(c, deck["id"])
    assert h["cards"] == 8 and h["since"] == clock[0]              # the sideboard isn't part of the 8
    [v] = h["versions"]
    assert v["at"] == clock[0] - 3 * DAY and v["cards"] == 8       # named by when that list became the deck's
    assert v["add"] == [{"name": "Shock", "qty": 2}]               # bringing it back: two Shocks come back,
    assert v["cut"] == [{"name": "Lava Spike", "qty": 2}, {"name": "Duress", "qty": 1, "in": "Sideboard"}]   # these go


def test_changes_close_together_count_as_one(app, clock):
    """The builder saves after every card: what's kept is the list from before the sitting."""
    c = device(app)
    deck = save(c, "4 Lightning Bolt")
    clock[0] += DAY
    for n in (1, 2, 3, 4):                                         # four cards added a minute apart
        clock[0] += 60
        deck = save(c, f"4 Lightning Bolt\n{n} Shock", deck["id"])
    assert deck["versions"] == 1
    assert [v["cards"] for v in versions(c, deck["id"])["versions"]] == [4]
    clock[0] += decks.FOLD                                         # a while later: that list is kept too
    deck = save(c, "4 Lightning Bolt\n4 Shock\n1 Fireblast", deck["id"])
    assert [v["cards"] for v in versions(c, deck["id"])["versions"]] == [8, 4]


def test_a_new_decks_first_list_is_kept_even_when_it_changes_at_once(app, clock):
    c = device(app)
    deck = save(c, "4 Lightning Bolt")                             # built, then changed a minute later
    clock[0] += 60
    deck = save(c, "4 Lightning Bolt\n4 Shock", deck["id"])
    clock[0] += 60
    deck = save(c, "4 Lightning Bolt\n4 Shock\n4 Lava Spike", deck["id"])
    assert [v["cards"] for v in versions(c, deck["id"])["versions"]] == [4]


def test_only_a_change_of_cards_makes_a_version(app, clock):
    c = device(app)
    deck = save(c, "4 Lightning Bolt\n4 Shock")
    clock[0] += DAY
    # A new name, another order, a note, set codes, the proxies switch: the same cards.
    save(c, "// burn!\n4 Shock (M21) 159\n4x Lightning Bolt", deck["id"], name="Burn, renamed")
    c.post("/api/decks/save", json={"id": deck["id"], "name": "Burn", "text": "4 Shock\n4 Lightning Bolt", "proxied": True})
    assert versions(c, deck["id"])["versions"] == []
    assert versions(c, deck["id"])["since"] == clock[0] - DAY      # the cards are as old as they were


def test_a_deck_from_before_versions_keeps_its_list_at_the_first_change(app, clock, tmp_path):
    (tmp_path / "decks.json").write_text(json.dumps({"decks": [
        {"id": "old", "name": "Old", "text": "4 Lightning Bolt", "updated": "2026-11-02 18:30"}]}))
    c = device(app)
    assert c.get("/api/decks").get_json()["decks"][0]["versions"] == 0
    deck = save(c, "4 Lightning Bolt\n1 Shock", "old", name="Old")
    [v] = versions(c, deck["id"])["versions"]
    assert v["cards"] == 4 and v["add"] == [] and v["cut"] == [{"name": "Shock", "qty": 1}]
    import time
    assert time.strftime("%Y-%m-%d %H:%M", time.localtime(v["at"])) == "2026-11-02 18:30"


def test_bringing_a_version_back_keeps_the_list_it_replaces(app, clock):
    c = device(app)
    deck = save(c, "4 Lightning Bolt\n4 Shock")
    clock[0] += DAY
    deck = save(c, "4 Lightning Bolt\n4 Lava Spike", deck["id"])
    clock[0] += 120                                                # two minutes later: a mistake, back it goes
    first = versions(c, deck["id"])["versions"][0]["at"]
    r = c.post("/api/decks/restore", json={"id": deck["id"], "at": first})
    assert r.status_code == 200
    got = r.get_json()
    assert got["deck"]["text"] == "4 Lightning Bolt\n4 Shock" and got["deck"]["versions"] == 2
    assert c.get("/api/decks").get_json()["decks"][0]["text"] == "4 Lightning Bolt\n4 Shock"
    h = versions(c, deck["id"])
    assert h["since"] == clock[0]
    newest, oldest = h["versions"]
    assert newest["add"] == [{"name": "Lava Spike", "qty": 4}] and newest["cut"] == [{"name": "Shock", "qty": 4}]
    assert oldest["add"] == oldest["cut"] == []                    # the same cards as the deck now
    # ...and the replaced list comes back the same way.
    assert c.post("/api/decks/restore", json={"id": deck["id"], "at": newest["at"]}).get_json()["deck"]["text"].endswith("Lava Spike")
    assert len(versions(c, deck["id"])["versions"]) == 2           # nothing new to keep: both lists are there
    for bad in ({"id": deck["id"], "at": 12345}, {"id": "nope", "at": first}, {"id": deck["id"]}, {"id": deck["id"], "at": "x"}):
        assert c.post("/api/decks/restore", json=bad).status_code == 404
    assert c.get("/api/decks/history", query_string={"id": "nope"}).status_code == 404


def test_only_the_newest_versions_are_kept_and_they_go_with_the_deck(app, clock, tmp_path):
    c = device(app)
    deck = save(c, "1 Shock")
    for n in range(2, decks.KEEP_VERSIONS + 6):
        clock[0] += DAY
        deck = save(c, f"{n} Shock", deck["id"])
    kept = versions(c, deck["id"])["versions"]
    assert len(kept) == decks.KEEP_VERSIONS and kept[0]["cards"] == decks.KEEP_VERSIONS + 4 and kept[-1]["cards"] == 5
    assert len({v["at"] for v in kept}) == len(kept)
    assert c.post("/api/decks/delete", json={"id": deck["id"]}).status_code == 200
    assert json.loads((tmp_path / "deck_history.json").read_text()) == {"decks": {}}


def test_a_damaged_history_file_doesnt_stop_saving(app, clock, tmp_path):
    c = device(app)
    deck = save(c, "4 Lightning Bolt")
    (tmp_path / "deck_history.json").write_text('{"decks": {"' + deck["id"] + '": [{"at": "soon"}, 7], "x": 3}}{')
    clock[0] += DAY
    assert save(c, "4 Shock", deck["id"])["versions"] == 1
    assert (tmp_path / "deck_history.json.bad").exists()           # the spoiled one is set aside, not written over


def test_versions_are_each_persons_own(app, clock, tmp_path):
    nic, sam, vi = people(app)
    deck = save(sam, "4 Lightning Bolt")
    clock[0] += DAY
    save(sam, "4 Shock", deck["id"])
    assert (tmp_path / "users" / "sam" / "deck_history.json").exists() and not (tmp_path / "deck_history.json").exists()
    at = versions(sam, deck["id"])["versions"][0]["at"]
    for other in (nic, vi):                                        # not theirs: for them that deck isn't there
        assert other.get("/api/decks/history", query_string={"id": deck["id"]}).status_code == 404
    assert nic.post("/api/decks/restore", json={"id": deck["id"], "at": at}).status_code == 404
    assert vi.post("/api/decks/restore", json={"id": deck["id"], "at": at}).status_code == 403    # a viewer changes nothing
    assert device(app).get("/api/decks/history", query_string={"id": deck["id"]}).status_code == 401
    assert sam.post("/api/decks/restore", json={"id": deck["id"], "at": at}).status_code == 200


def test_the_owners_versions_are_in_a_backup():
    assert decks.HISTORY_FILE in system.BACKUP_FILES


# --- The link that shows one deck -------------------------------------------------------------

def share(client, deck_id, on=True):
    r = client.post("/api/decks/share", json={"id": deck_id, "on": on})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["deck"].get("share")


def test_a_deck_is_shown_to_nobody_until_its_link_is_turned_on(app, clock):
    nic, sam, vi = people(app)
    deck = save(sam, LIST, name="Simic lands")
    assert "share" not in deck
    stranger = device(app)
    code = share(sam, deck["id"])
    assert re.fullmatch(r"[A-Za-z0-9_-]{24}", code)
    assert share(sam, deck["id"]) == code                          # on already: the same link
    assert sam.get("/api/decks").get_json()["decks"][0]["share"] == code
    assert stranger.get(f"/api/shared/{code}").status_code == 200
    assert stranger.get(f"/shared/{code}").status_code == 200
    # Off: the link is dead for good, and turning it on again makes another one.
    assert share(sam, deck["id"], on=False) is None
    assert stranger.get(f"/api/shared/{code}").status_code == 404
    assert stranger.get(f"/shared/{code}").status_code == 404
    again = share(sam, deck["id"])
    assert again != code and stranger.get(f"/api/shared/{code}").status_code == 404
    assert stranger.get(f"/api/shared/{again}").status_code == 200
    # A deleted deck's link dies with it.
    assert sam.post("/api/decks/delete", json={"id": deck["id"]}).status_code == 200
    assert stranger.get(f"/api/shared/{again}").status_code == 404


def test_only_the_decks_own_person_makes_its_link(app, clock):
    nic, sam, vi = people(app)
    deck = save(sam, LIST)
    stranger = device(app)
    assert stranger.post("/api/decks/share", json={"id": deck["id"], "on": True}).status_code == 401
    assert vi.post("/api/decks/share", json={"id": deck["id"], "on": True}).status_code == 403     # a viewer changes nothing
    assert nic.post("/api/decks/share", json={"id": deck["id"], "on": True}).status_code == 404    # not the owner's deck
    assert sam.post("/api/decks/share", json={"id": deck["id"]}).status_code == 400                # on or off must be said
    assert sam.post("/api/decks/share", json={"id": deck["id"], "on": "yes"}).status_code == 400
    assert "share" not in sam.get("/api/decks").get_json()["decks"][0]
    code = share(sam, deck["id"])
    assert nic.get("/api/decks").get_json()["decks"] == []         # nobody else's list of decks carries the link
    with accounts.acting_as("sam"):
        assert decks.shared_deck(code)["id"] == deck["id"]


def test_the_link_shows_the_deck_and_nothing_else(app, clock, tmp_path):
    nic, sam, vi = people(app)
    card_list(tmp_path)
    sam.post("/api/collection/add", json={"id": "id1"})
    deck = save(sam, LIST, name="Simic lands")
    save(nic, "4 Card 1", name="Nic's own deck")
    code = share(sam, deck["id"])
    stranger = device(app)
    r = stranger.get(f"/api/shared/{code}")
    view = r.get_json()
    assert view["name"] == "Simic lands" and view["commander"] and view["lead"] == "Tatyova, Benthic Druid"
    assert view["cards"] == 35 and view["lands"] == 30 and view["colors"] == "UG" and view["updated"] == clock[0]
    assert view["mana"] == 2.5                                     # (5 + 1 + 3 + 1) / 4: the cards it knows, lands aside
    assert [(g["name"], g["count"], g["counted"]) for g in view["groups"]] == [
        ("Commander", 1, True), ("Creatures", 1, True), ("Sorceries", 1, True), ("Artifacts", 1, True),
        ("Lands", 30, True), ("Other cards", 1, True), ("Sideboard", 2, True), ("Maybeboard", 1, False)]
    sol = view["groups"][3]["cards"][0]
    assert sol == {"name": "Sol Ring", "qty": 1, "mana": "{1}", "mv": 1.0, "known": True}
    # The list to copy holds the cards only: the note typed into the deck stays private.
    assert view["text"].startswith("Commander\n1 Tatyova, Benthic Druid\n\nDeck\n1 Sol Ring\n1 Cultivate\n1 Llanowar Elves")
    assert view["text"].endswith("Sideboard\n2 Duress\n\nMaybeboard\n1 Counterspell")
    everything = r.get_data(as_text=True)
    for private in ("borrowed", "Sam", "sam", deck["id"], code, "M21", "price", "Card 1", "Nic", "proxied", "where"):
        assert private not in everything, private
    assert set(view) == {"name", "commander", "lead", "colors", "cards", "lands", "mana", "updated", "groups", "text"}
    # Nothing else opens without a login: not the other pages, not even with the link in hand.
    for path in ("/api/decks", "/api/collection", "/api/decks/history?id=" + deck["id"], "/api/me/x", "/api/shared", "/api/prefs"):
        assert stranger.get(path).status_code in (401, 404), path
    assert stranger.get("/decks").status_code == 302 and stranger.get("/shared").status_code == 302
    assert stranger.get("/shared/").status_code in (302, 404)
    for path in (f"/api/shared/{code}", f"/shared/{code}"):        # looking only
        assert stranger.post(path, json={}).status_code in (302, 401, 405), path     # sent to the login
    assert stranger.get(f"/api/shared/{code}/more").status_code == 404
    assert stranger.get(f"/api/shared/..%2Fdecks").status_code == 404


def test_the_shared_page_carries_nothing_of_anyones_account(app, clock, tmp_path):
    """Every other page gets the account's settings written into it. This one is for
    strangers, with accounts on or off."""
    c = device(app)                                                # no accounts: everything is the one person's
    c.post("/api/prefs", json={"set": {"mtg-deck-draft": "my secret draft", "mtg-scanner-look": "{}"}})
    c.post("/api/place", json={"country": "CA", "city": "Montreal"})
    deck = save(c, LIST, name='Lands <script>alert(1)</script> & "more"')
    code = share(c, deck["id"])
    assert "SORTR_PREFS" in c.get("/decks").get_data(as_text=True)
    r = c.get(f"/shared/{code}")
    page = r.get_data(as_text=True)
    for private in ("SORTR_PREFS", "SORTR_PLACE", "secret draft", "Montreal", "prefs.js", "shell.js"):
        assert private not in page, private
    # The deck's name is in the page for link previews, as plain text whatever was typed.
    assert "<title>Lands &lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;more&quot; · SortR</title>" in page
    assert "<script>alert" not in page and 'og:title" content="Lands &lt;script&gt;' in page
    assert re.search(r'src="/static/shared\.js\?v=\w+"', page)     # versioned, like every page's scripts
    assert "no-store" in r.headers["Cache-Control"] and r.headers["Referrer-Policy"] == "no-referrer"
    assert "noindex" in r.headers["X-Robots-Tag"] and "script-src 'self'" in r.headers["Content-Security-Policy"]
    data = c.get(f"/api/shared/{code}")
    assert "no-store" in data.headers["Cache-Control"] and "noindex" in data.headers["X-Robots-Tag"]
    dead = c.get("/shared/" + "A" * 24)
    assert dead.status_code == 404 and "<title>SortR · A shared deck</title>" in dead.get_data(as_text=True)
    assert "no-store" in dead.headers["Cache-Control"]
    # The page itself: no script written into it, and its own script asks for the one deck only.
    html, js = (WEB / "shared.html").read_text(), (WEB / "shared.js").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and 'name="referrer" content="no-referrer"' in html
    assert re.findall(r"""fetch\(\s*["'`]([^"'`]+)""", js) == ["/api/shared/"]


def test_a_pin_lock_still_lets_a_share_link_through(app, clock):
    owner = device(app)
    deck = save(owner, LIST)
    code = share(owner, deck["id"])
    assert owner.post("/api/lock/set", json={"pin": "4821"}).status_code == 200
    stranger = device(app)
    assert stranger.get("/api/decks").status_code == 401 and stranger.get("/decks").status_code == 401
    assert stranger.get(f"/shared/{code}").status_code == 200
    assert stranger.get(f"/api/shared/{code}").get_json()["cards"] == 35
    assert stranger.post("/api/decks/share", json={"id": deck["id"], "on": False}).status_code == 401
    assert stranger.get("/api/shared/" + "B" * 24).status_code == 404


def test_codes_that_open_nothing(app, clock):
    nic, sam, vi = people(app)
    deck = save(sam, LIST)
    code = share(sam, deck["id"])
    stranger = device(app)
    for bad in ("x", code[:-1], code + "A", code.swapcase(), "a" * 24, "%00" * 8, "é" * 24):
        assert stranger.get(f"/api/shared/{bad}").status_code == 404, bad
        accounts._tries.clear()
    # A deck file touched by hand: an empty or odd code opens nothing either.
    path = accounts.user_file("decks.json", "sam")
    data = json.loads(path.read_text())
    data["decks"][0]["share"] = ""
    path.write_text(json.dumps(data))
    assert decks.shared_deck("") is None and stranger.get("/api/shared/").status_code in (401, 404)
    data["decks"][0]["share"] = 12345678901234567890
    path.write_text(json.dumps(data))
    assert decks.shared_deck("12345678901234567890") is None


def test_trying_link_after_link_gets_a_pause(app, clock):
    nic, sam, vi = people(app)
    code = share(sam, save(sam, LIST)["id"])
    guesser = device(app)
    for n in range(accounts.TRIES):
        assert guesser.get("/api/shared/" + f"{n:024d}").status_code == 404
    r = guesser.get("/api/shared/" + "9" * 24)
    assert r.status_code == 429 and "Wait" in r.get_json()["error"]
    assert guesser.get(f"/api/shared/{code}").status_code == 429   # even a good link waits its turn
    assert guesser.get(f"/shared/{code}").status_code == 429
    other = app.test_client()                                      # someone else isn't held up
    other.environ_base.update({"REMOTE_ADDR": "10.0.0.77"})
    assert other.get(f"/api/shared/{code}").status_code == 200


def test_a_dead_links_page_says_so_itself_and_counts_once(app, clock):
    """The page of a link that opens nothing is told so by the server, so its script
    doesn't ask a second time (which would count the one visit twice)."""
    c = device(app)
    code = share(c, save(c, LIST)["id"])
    assert "data-gone" not in c.get(f"/shared/{code}").get_data(as_text=True)
    for n in range(accounts.TRIES):
        r = c.get("/shared/" + f"{n:024d}")
        assert r.status_code == 404 and "<body data-gone" in r.get_data(as_text=True), n
    r = c.get(f"/shared/{code}")                                   # now it's a wait, which the page asks about itself
    assert r.status_code == 429 and "data-gone" not in r.get_data(as_text=True)
    assert "<title>SortR · A shared deck</title>" in r.get_data(as_text=True)
    js = (WEB / "shared.js").read_text()
    assert js.index('hasAttribute("data-gone")') < js.index("fetch(")


def test_a_removed_persons_links_stop_working(app, clock):
    nic, sam, vi = people(app)
    code = share(sam, save(sam, LIST)["id"])
    stranger = device(app)
    assert stranger.get(f"/api/shared/{code}").status_code == 200
    assert nic.post("/api/accounts/remove", json={"username": "sam"}).status_code == 200
    assert stranger.get(f"/api/shared/{code}").status_code == 404


def test_the_demo_shares_nothing(db, tmp_path, monkeypatch):  # noqa: F811
    from mtgscanner import demo
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    deck = decks.save_deck("Burn", "4 Card 1")
    monkeypatch.setattr(demo, "ON", True)
    c = create_app(Scanner(db, None, source=None)).test_client()
    for path in ("/api/decks/share", "/api/decks/restore"):
        r = c.post(path, json={"id": deck["id"], "on": True})
        assert r.status_code == 403 and r.get_json()["demo"], path
    assert "share" not in decks.load_decks()[0]


def test_the_rules_for_who_may_press_what():
    from mtgscanner.logins import needed
    assert needed("POST", "/api/decks/share") == "edit" and needed("POST", "/api/decks/restore") == "edit"
    assert needed("GET", "/api/decks/history") == ""
    assert decks.open_to_all("GET", "/shared/abc") and decks.open_to_all("HEAD", "/api/shared/abc")
    for method, path in (("POST", "/shared/abc"), ("POST", "/api/shared/abc"), ("GET", "/shared"), ("GET", "/api/shared"),
                         ("GET", "/api/decks"), ("GET", "/sharedx/abc"), ("DELETE", "/api/shared/abc")):
        assert not decks.open_to_all(method, path), (method, path)


# --- The Decks page ---------------------------------------------------------------------------

def test_the_decks_page_has_both_windows_and_their_buttons():
    html, js = (WEB / "decks.html").read_text(), (WEB / "decks.js").read_text()
    for name in ("shareDeck", "versions", "verList", "verIntro", "share", "shareOn", "shareRow", "shareLink",
                 "shareCopy", "shareSend", "shareSee"):
        assert f'id="{name}"' in html and f'$("{name}")' in js, name
    assert re.search(r'id="shareDeck"[^>]*data-needs="edit"', html)        # hidden from an account that can't change decks
    assert re.search(r'id="shareOn"', html) and "checked" not in re.search(r'<input[^>]*id="shareOn"[^>]*>', html).group(0)
    for used in set(re.findall(r'href="#(i-[a-z-]+)"', html + js)):        # every icon these use is drawn in the page
        assert f'<symbol id="{used}"' in html, used
    assert "/api/decks/history" in js and "/api/decks/restore" in js and "/api/decks/share" in js


def test_the_deck_check_puts_the_printing_you_own_first_with_its_place():
    from types import SimpleNamespace
    from mtgscanner import decks
    items = [{"name": "Sol Ring", "set": "C21", "number": "263", "foil": False, "proxy": True, "qty": 3, "bin": 1,
              "sorted_into": "", "place": "", "image": "proxy.jpg"},
             {"name": "Sol Ring", "set": "C20", "number": "252", "foil": False, "proxy": False, "qty": 1, "bin": 2,
              "sorted_into": "", "place": "Red box", "image": "real.jpg"}]
    old = decks.holdings
    decks.holdings = lambda *a, **k: items
    try:
        line = decks.check("1 Sol Ring", [], SimpleNamespace(printings=lambda n: []))["lines"][0]
    finally:
        decks.holdings = old
    assert line["image"] == "real.jpg" and line["where"][0]["place"] == "Red box" and line["proxies"] == 0
