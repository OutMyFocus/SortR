"""The sorter's Pi following the server: the cards it saves are copied into the server's
collection, and its pages send the browser on to the server's site."""

import csv
import io

import pytest

from app import Scanner, create_app
from mtgscanner import accounts, ca_prices, config, exact, pi_sync, server_prices
from mtgscanner.collection import add_card
from mtgscanner.database import Card
from mtgscanner.remote_machine import KEY_HEADER
from mtgscanner.sorting import card_price
from test_pi_docker import TOWER, pi_machine
from test_scanner import db  # noqa: F401  (a fixture)

PI_URL = "http://10.0.0.247:5000"
SITE = "https://mtg.example.com"


def card(i: int) -> Card:
    return Card(f"id{i}", f"Card {i}", "tst", "Test Set", str(i), "rare", "R", 1.0, None)


class Folders:
    """The Pi and the server in one test, each with a data folder of its own."""

    def __init__(self, tmp_path, monkeypatch):
        self.mp = monkeypatch
        self.pi, self.server = tmp_path / "pi", tmp_path / "server"
        self.pi.mkdir()
        self.server.mkdir()
        self.use(self.server)

    def use(self, folder):
        self.mp.setattr(config, "DATA_DIR", folder)
        self.mp.setattr(config, "COLLECTION_CSV", folder / "collection.csv")
        self.mp.setattr(config, "VAULT_PRICES", folder / "vault_prices.json")

    def on_pi(self, fn):
        self.use(self.pi)
        try:
            return fn()
        finally:
            self.use(self.server)


@pytest.fixture
def folders(tmp_path, monkeypatch):
    pi_sync._seen.clear()
    pi_sync._learned.clear()
    server_prices.forget()
    monkeypatch.delenv("MTG_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MTG_MACHINE_URL", raising=False)
    return Folders(tmp_path, monkeypatch)


class Wire:
    """Sends PiSync's asks to the Pi's Flask test client, in the Pi's data folder."""

    def __init__(self, folders, pi_client):
        self.folders, self.pi, self.asks = folders, pi_client, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.asks.append((params, headers))
        path = url.split("5000", 1)[1]
        res = self.folders.on_pi(lambda: self.pi.get(path, query_string=params, headers=headers,
                                                     environ_base=TOWER))

        class R:
            status_code = res.status_code
            def json(self): return res.get_json()
        return R()


    def post(self, url, data=None, headers=None, timeout=None):
        path = url.split("5000", 1)[1]
        self.sent = getattr(self, "sent", []) + [path]
        if path in getattr(self, "refuses", ()):
            class No:
                status_code = 400
                def json(self): return {"error": "No."}
            return No()
        if not path.endswith("/server_prices"):
            self.posts = getattr(self, "posts", 0) + 1       # (the Bins rules)
        res = self.folders.on_pi(lambda: self.pi.post(path, data=data, headers=headers, environ_base=TOWER))

        class R:
            status_code = res.status_code
            def json(self): return res.get_json()
        return R()


def rows(path):
    if not path.exists():
        return []
    return list(csv.DictReader(io.StringIO(path.read_text())))


def saved_on_pi(folders, *ids):
    folders.on_pi(lambda: [add_card(config.COLLECTION_CSV, card(i), False, "Bulk", (0.5, "test")) for i in ids])


@pytest.fixture
def link(db, folders, monkeypatch):  # noqa: F811
    pi_client = folders.on_pi(lambda: create_app(Scanner(db, None, source=None), pi_machine()).test_client())
    sync = pi_sync.PiSync(PI_URL, key="")
    sync.http = Wire(folders, pi_client)
    return sync, pi_client


def test_cards_the_pi_saves_are_copied_to_the_server(folders, link, monkeypatch):
    sync, _ = link
    saved_on_pi(folders, 0)                  # before the link: stays on the Pi
    assert sync.sync_once() == 0
    assert rows(config.COLLECTION_CSV) == []
    saved_on_pi(folders, 1, 2)
    assert sync.sync_once() == 2
    got = rows(config.COLLECTION_CSV)
    assert [r["Name"] for r in got] == ["Card 1", "Card 2"]
    assert got[0]["Price CAD"] == "0.50" and got[0]["Bin"] == "Bulk" and got[0]["Scanned at"]
    # Asking again copies nothing twice, even for cards saved in the same second.
    assert sync.sync_once() == 0
    saved_on_pi(folders, 1)                  # another copy of the same card
    assert sync.sync_once() == 1
    assert [r["Name"] for r in rows(config.COLLECTION_CSV)] == ["Card 1", "Card 2", "Card 1"]
    assert sync.state()["copied"] == 3 and sync.state()["ok"]


def test_a_long_backlog_comes_over_in_parts(folders, link, monkeypatch):
    """Answers hold a few cards at a time, never splitting a second, and every card comes over once."""
    sync, _ = link
    sync.sync_once()
    real = pi_sync.saved_since
    monkeypatch.setattr(pi_sync, "saved_since", lambda after, limit=3: real(after, limit))
    times = [f"2099-01-01T00:00:{s:02d}" for s in (1, 1, 1, 1, 2, 3, 3)]

    def backlog():
        path = config.COLLECTION_CSV
        for i in range(7):
            add_card(path, card(i % 2), False, "Bulk", (None, ""))
        data = rows(path)
        for r, t in zip(data, times):
            r["Scanned at"] = t
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    folders.on_pi(backlog)
    assert sync.sync_once() == 7
    assert len(rows(config.COLLECTION_CSV)) == 7
    assert sync.sync_once() == 0


def test_another_pi_account_goes_to_the_same_account_or_the_owner(folders, link):
    sync, _ = link
    sync.sync_once()

    def pi_accounts():
        accounts.setup("nic", "secret123")
        accounts.add("sam", "secret123")
        accounts.add("kim", "secret123")
        for who, i in (("nic", 0), ("sam", 1), ("kim", 2)):
            add_card(accounts.collection_csv(who), card(i), False, "Bulk", (None, ""))
    folders.on_pi(pi_accounts)
    (folders.pi / "machine_key").write_text("k" * 40)
    sync.key = "k" * 40
    accounts.setup("nic", "secret123")       # the server: nic and sam, no kim
    accounts.add("sam", "secret123")
    assert sync.sync_once() == 3
    assert [r["Name"] for r in rows(config.COLLECTION_CSV)] == ["Card 0", "Card 2"]
    assert [r["Name"] for r in rows(accounts.collection_csv("sam"))] == ["Card 1"]


def test_a_locked_pi_needs_the_machine_key(folders, link):
    sync, _ = link
    folders.on_pi(lambda: accounts.setup("nic", "secret123"))
    with pytest.raises(RuntimeError, match="MTG_MACHINE_KEY"):
        sync.sync_once()
    (folders.pi / "machine_key").write_text("k" * 40)
    sync.key = "k" * 40
    sync.sync_once()
    assert sync.http.asks[-1][1][KEY_HEADER] == "k" * 40


def test_the_pis_pages_send_you_to_the_server(folders, link, monkeypatch):
    sync, pi_client = link
    monkeypatch.setenv("MTG_PUBLIC_URL", SITE + "/")

    def page(path, **kw):
        return folders.on_pi(lambda: pi_client.get(path, environ_base=TOWER, **kw))
    assert page("/collection").status_code == 200          # nobody has asked yet
    sync.sync_once()                                         # the server asks, saying where it lives
    assert sync.http.asks[-1][1][pi_sync.SITE_HEADER] == SITE
    r = page("/collection?view=grid")
    assert r.status_code == 302 and r.headers["Location"] == SITE + "/collection?view=grid"
    assert page("/").headers["Location"] == SITE + "/"
    # The server's calls, the stream and files stay on the Pi.
    assert page("/api/machine").status_code == 200
    assert page("/static/style.css").status_code == 200
    # ?stay=1 keeps this browser on the Pi.
    assert page("/collection?stay=1").status_code == 200
    assert page("/collection").status_code == 200
    # The Pi's own screen keeps its pages.
    assert folders.on_pi(lambda: pi_client.get("/collection")).status_code == 200


def test_the_pi_stops_sending_you_once_the_server_goes_quiet(folders, link, monkeypatch):
    sync, pi_client = link
    monkeypatch.setenv("MTG_PUBLIC_URL", SITE)
    sync.sync_once()
    page = lambda: folders.on_pi(lambda: pi_client.get("/scan", environ_base=TOWER))  # noqa: E731
    assert page().status_code == 302
    pi_sync._seen["seen"] -= pi_sync.FOLLOW_SECONDS + 1
    assert page().status_code == 200


def test_a_made_up_site_isnt_followed(folders, link):
    _, pi_client = link
    folders.on_pi(lambda: pi_client.get("/api/machine/saved?start=1", environ_base=TOWER,
                                        headers={pi_sync.SITE_HEADER: "javascript:alert(1)"}))
    assert folders.on_pi(lambda: pi_client.get("/scan", environ_base=TOWER)).status_code == 200


def test_the_server_learns_its_address_from_the_tunnel(db, folders, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MTG_MACHINE_URL", PI_URL)
    server = create_app(Scanner(db, None, source=None), pi_machine()).test_client()
    assert pi_sync.public_url() is None
    server.get("/settings", base_url="http://mtg.example.com", headers={"CF-Connecting-IP": "1.2.3.4"},
               environ_base={"REMOTE_ADDR": "172.17.0.5"})
    assert pi_sync.public_url() == SITE
    # the server never sends its own pages anywhere, and has no Pi cards to give
    assert server.get("/scan").status_code == 200
    assert server.get("/api/machine/saved").status_code == 404


def test_only_someone_logged_in_teaches_the_server_its_address(db, folders, monkeypatch):  # noqa: F811
    """Anyone on the home network can reach the server and say they came through the tunnel
    from any address. The Pi sends its pages to the learned address and deck share links
    start with it, so a made-up one would send people to a stranger's site."""
    monkeypatch.setenv("MTG_MACHINE_URL", PI_URL)
    accounts.setup("nic", "secret123")
    app = create_app(Scanner(db, None, source=None), pi_machine())
    stranger = app.test_client()
    stranger.get("/login", base_url="http://elsewhere.example", headers={"CF-Connecting-IP": "1.2.3.4"},
                 environ_base={"REMOTE_ADDR": "10.0.0.77"})
    assert pi_sync.public_url() is None
    nic = app.test_client()
    through_the_tunnel = {"base_url": "http://mtg.example.com", "headers": {"CF-Connecting-IP": "1.2.3.4"},
                          "environ_base": {"REMOTE_ADDR": "172.17.0.5"}}
    assert nic.post("/api/login", json={"username": "nic", "password": "secret123"},
                    **through_the_tunnel).status_code == 200
    nic.get("/settings", **through_the_tunnel)
    assert pi_sync.public_url() == SITE


def test_with_a_pin_only_someone_past_it_teaches_the_server_its_address(db, folders, monkeypatch):  # noqa: F811
    from mtgscanner import security
    monkeypatch.setenv("MTG_MACHINE_URL", PI_URL)
    security.set_pin("4821")
    app = create_app(Scanner(db, None, source=None), pi_machine())
    stranger = app.test_client()
    stranger.get("/lock", base_url="http://elsewhere.example", headers={"CF-Connecting-IP": "1.2.3.4"},
                 environ_base={"REMOTE_ADDR": "10.0.0.77"})
    assert pi_sync.public_url() is None


def test_the_maintenance_page_shows_the_link(folders, link, monkeypatch):
    sync, _ = link
    monkeypatch.setattr(pi_sync, "_sync", sync)
    sync.sync_once()
    c = pi_sync.sync_check()
    assert c["state"] == "ok" and "0 so far" in c["summary"]
    sync.error = "Can't reach the sorter's Pi at x."
    assert pi_sync.sync_check()["state"] == "off"


def test_a_run_started_on_the_pi_sorts_by_the_sites_bins_and_decks(folders, link, monkeypatch):
    """Nic, 2026-12-15: lands and cards for his decks should go to bin 5. Those rules and his
    decks are on the site; a run started on the Pi's own page went by the Pi's price rules."""
    from mtgscanner import sort_rules
    sync, _ = link
    mine = {"rules": [sort_rules.rule(5, [sort_rules.cond("type", types=["Land"])], match="any"),
                      sort_rules.rule(5, [sort_rules.cond("deck", deck="", how="list")])],
            "fallback": 1}
    monkeypatch.setattr(sort_rules, "deck_info",
                        lambda: {"d1": {"name": "Witherbloom", "names": frozenset({"blood tithe"}), "ci": "BG"}})
    sort_rules.save(mine)
    assert folders.on_pi(pi_sync.server_rules) is None        # nothing heard yet: its own rules
    sync.sync_once()
    got = folders.on_pi(pi_sync.server_rules)
    assert got["rules"][0]["bin"] == 5 and got["rules"][1]["conds"][0]["names"] == ["blood tithe"]
    assert sync.http.posts == 1
    sync.sync_once()                                            # unchanged: not sent again
    assert sync.http.posts == 1
    # The server going quiet: the Pi goes back to its own rules.
    monkeypatch.setattr(pi_sync.time, "time", lambda: 1e12)
    assert folders.on_pi(pi_sync.server_rules) is None


def a_backlog(folders, count=7):
    """Cards saved on the Pi one second apart, so they come over a few per answer."""
    def write():
        path = config.COLLECTION_CSV
        for i in range(count):
            add_card(path, card(i), False, "Bulk", (None, ""))
        data = rows(path)
        for n, r in enumerate(data):
            r["Scanned at"] = f"2099-01-01T00:00:{n:02d}"
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    folders.on_pi(write)


def test_a_pi_that_drops_off_half_way_through_a_backlog_adds_no_card_twice(folders, link, monkeypatch):
    """What had come over was only written down at the very end. The Pi dropping off the
    network between two answers (it does: 2026-12-11) left the first cards in the collection
    and nothing written down, so the next try added them again."""
    sync, _ = link
    sync.sync_once()
    real = pi_sync.saved_since
    monkeypatch.setattr(pi_sync, "saved_since", lambda after, limit=3: real(after, limit))
    a_backlog(folders)
    answer, asked = sync.http.get, []

    def drops_off(url, **kw):
        asked.append(url)
        if len(asked) == 2:
            raise pi_sync.requests.ConnectionError("the Pi dropped off")
        return answer(url, **kw)
    monkeypatch.setattr(sync.http, "get", drops_off)
    with pytest.raises(RuntimeError, match="Can't reach"):
        sync.sync_once()
    first = [r["Name"] for r in rows(config.COLLECTION_CSV)]
    assert 0 < len(first) < 7
    assert sync.state()["copied"] == len(first)             # written down already
    assert sync.sync_once() == 7 - len(first)
    assert [r["Name"] for r in rows(config.COLLECTION_CSV)] == [f"Card {i}" for i in range(7)]
    assert sync.sync_once() == 0 and sync.state()["copied"] == 7


def test_cards_are_written_down_before_the_bins_rules_go_out(folders, link, monkeypatch):
    """Sending the rules can take 20 seconds, and the app can be stopped in them (an update)."""
    sync, _ = link
    sync.sync_once()
    saved_on_pi(folders, 1, 2)
    seen = {}

    def stopped_here():
        seen.update(pi_sync._read_json(pi_sync.state_file()))
        raise SystemExit
    monkeypatch.setattr(sync, "_send_rules", stopped_here)
    with pytest.raises(SystemExit):
        sync.sync_once()
    assert seen["copied"] == 2 and len(rows(config.COLLECTION_CSV)) == 2
    monkeypatch.undo()
    folders.use(folders.server)
    again = pi_sync.PiSync(PI_URL, key="")
    again.http = sync.http
    assert again.sync_once() == 0 and len(rows(config.COLLECTION_CSV)) == 2


def test_a_collection_that_cant_be_written_doesnt_double_the_ones_that_could(folders, link, monkeypatch):
    """Cards for two accounts in one answer: the first account's are in, the second's file
    can't be written (a full disk). The first account's must not come over again."""
    sync, _ = link
    sync.sync_once()
    saved_on_pi(folders, 1, 2, 3)
    other = folders.server / "other.csv"
    monkeypatch.setattr(sync, "_target", lambda user, meant_for="": config.COLLECTION_CSV)
    real_target = sync._target
    picks = iter([config.COLLECTION_CSV, other, other])
    monkeypatch.setattr(sync, "_target", lambda user, meant_for="": next(picks))
    real_append = pi_sync.append_rows

    def full_disk(path, new_rows):
        if path == other:
            raise OSError("No space left on device")
        return real_append(path, new_rows)
    monkeypatch.setattr(pi_sync, "append_rows", full_disk)
    with pytest.raises(OSError):
        sync.sync_once()
    assert [r["Name"] for r in rows(config.COLLECTION_CSV)] == ["Card 1"]
    monkeypatch.setattr(pi_sync, "append_rows", real_append)
    monkeypatch.setattr(sync, "_target", lambda user, meant_for="": other)
    assert real_target and sync.sync_once() == 2
    assert [r["Name"] for r in rows(config.COLLECTION_CSV)] == ["Card 1"]           # not added twice
    assert [r["Name"] for r in rows(other)] == ["Card 2", "Card 3"]


# --- The site's store prices go to the sorter (server_prices.py) ------------------------------------

FTF = "Face to Face Games"
K1, K2 = "Card 1|TST|1|0", "Card 2|TST|2|0"
PRICES = "/api/machine/server_prices"


def site_prices(rows: dict):
    """The server's own price file, as its price checks keep it."""
    ca_prices.save({"date": "Dec 29, 2026", "checked": "2026-12-29T03:00:00", "rules": exact.RULES, "prices": {},
                    "printings": rows, "prev": {}})


def sorter_price(folders, i: int = 1):
    """What the sorter's Pi prices Card i at (it has no price file of its own here)."""
    return folders.on_pi(lambda: card_price(card(i), False, None))


def sends(sync) -> int:
    return getattr(sync.http, "sent", []).count(PRICES)


def later(monkeypatch, seconds: float = pi_sync.PRICES_EVERY + 1):
    """Move everyone's clock on (changed prices go to the sorter once a minute at most)."""
    now = pi_sync.time.time() + seconds
    monkeypatch.setattr(pi_sync.time, "time", lambda: now)


def test_the_site_hands_its_store_prices_to_the_sorter(folders, link, monkeypatch):
    """The sorter put cards in bins by its own prices (for most cards Scryfall's US price in
    Canadian dollars), not by the store prices the site shows."""
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    assert sorter_price(folders) == (1.38, "Scryfall US price × 1.38")
    sync.sync_once()
    assert sorter_price(folders) == (14.99, "Face to Face Games, this printing")
    assert folders.on_pi(server_prices.live) and sends(sync) == 1
    sync.sync_once()
    sync.sync_once()
    assert sends(sync) == 1                              # the same prices: not sent again
    site_prices({K1: [12.49, 0, FTF, "2026-12-29"]})     # the store changed it, the site saw that
    later(monkeypatch)
    sync.sync_once()
    assert sorter_price(folders) == (12.49, "Face to Face Games, this printing, sold out there")
    assert sends(sync) == 2
    monkeypatch.setattr(pi_sync, "_sync", sync)
    assert "sorter prices cards with this site's store prices" in pi_sync.sync_check()["summary"]


def test_every_ask_keeps_the_sites_prices_current_on_the_sorter(folders, link, monkeypatch):
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.sync_once()
    clock = [pi_sync.time.time()]
    monkeypatch.setattr(server_prices.time, "time", lambda: clock[0])
    clock[0] += server_prices.LIVE_SECONDS - 60
    sync.sync_once()                                     # nothing new to send: the ask itself says "still these"
    clock[0] += server_prices.LIVE_SECONDS - 60
    assert folders.on_pi(server_prices.live) and sends(sync) == 1
    # The server gone quiet (it restarts, the network is down): the sorter goes on with what it was sent.
    clock[0] += server_prices.LIVE_SECONDS + 60
    assert not folders.on_pi(server_prices.live)
    assert sorter_price(folders) == (14.99, "Face to Face Games, this printing")


def test_prices_that_keep_changing_go_over_once_a_minute_at_most(folders, link, monkeypatch):
    """The first hour after the price watcher starts, a price is found every few seconds: the
    Pi isn't sent the whole set (to write down on its SD card) at every ask."""
    sync, _ = link
    clock = [pi_sync.time.time()]
    monkeypatch.setattr(pi_sync.time, "time", lambda: clock[0])
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.sync_once()
    assert sends(sync) == 1                              # a sorter that has none gets them at once
    for price in (13.99, 12.99, 11.99):
        clock[0] += 15
        site_prices({K1: [price, 1, FTF, "2026-12-29"]})
        sync.sync_once()
    assert sends(sync) == 1 and sorter_price(folders)[0] == 14.99
    clock[0] += 20                                       # a minute after the last time
    sync.sync_once()
    assert sends(sync) == 2 and sorter_price(folders)[0] == 11.99


def test_a_sorter_that_lost_the_prices_is_sent_them_again(folders, link):
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.sync_once()
    folders.on_pi(lambda: server_prices.prices_file().unlink())
    server_prices.forget()
    assert sorter_price(folders)[0] == 1.38
    sync.sync_once()
    assert sorter_price(folders)[0] == 14.99 and sends(sync) == 2


def test_the_site_tells_the_sorter_which_cards_no_store_lists(folders, link, monkeypatch):
    sync, _ = link
    sync.unlisted = lambda: [K2, K1]                     # (the price watcher says; K1 has a price by now)
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.sync_once()
    assert folders.on_pi(lambda: server_prices.known(K2)) and folders.on_pi(lambda: server_prices.known(K1))
    st = folders.on_pi(server_prices.status)
    assert (st["printings"], st["none"], st["live"]) == (1, 1, True)
    assert folders.on_pi(lambda: server_prices.pick(K2, [5.0, 1, FTF, "2026-12-01"])) is None
    sync.unlisted = lambda: []                           # a store lists it again: sent as a new set
    later(monkeypatch)
    sync.sync_once()
    assert not folders.on_pi(lambda: server_prices.known(K2)) and sends(sync) == 2


def test_an_older_sorter_isnt_sent_prices(folders, link, monkeypatch):
    """A Pi that hasn't updated yet doesn't say which prices it holds: it has nowhere to keep them."""
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    real = sync.http.get

    def older(url, **kw):
        r = real(url, **kw)
        data = {k: v for k, v in r.json().items() if k != "prices"}
        r.json = lambda: data
        return r
    monkeypatch.setattr(sync.http, "get", older)
    sync.sync_once()
    sync.sync_once()
    assert sends(sync) == 0 and sorter_price(folders)[0] == 1.38


def test_a_site_without_store_prices_sends_none(folders, link):
    sync, _ = link
    sync.sync_once()                                     # no price file on the server yet
    assert sends(sync) == 0
    ca_prices.save({"date": "Dec 1, 2026", "rules": exact.RULES - 1, "prices": {},     # found with older rules:
                    "printings": {K1: [14.99, 1, FTF, "2026-12-01"]}})                # not trusted here either
    sync.sync_once()
    assert sends(sync) == 0 and folders.on_pi(server_prices.held) == ""


def test_prices_the_sorter_turns_away_arent_sent_again_at_every_ask(folders, link, monkeypatch):
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.http.refuses = (PRICES,)
    clock = [pi_sync.time.time()]
    monkeypatch.setattr(pi_sync.time, "time", lambda: clock[0])
    sync.sync_once()
    sync.sync_once()
    sync.sync_once()
    assert sends(sync) == 1
    clock[0] += pi_sync.RULES_RESEND_SECONDS + 1          # ... but again a few minutes later
    sync.http.refuses = ()
    sync.sync_once()
    assert sends(sync) == 2 and sorter_price(folders)[0] == 14.99


def test_a_sorter_that_names_the_same_prices_differently_isnt_sent_them_every_minute(folders, link, monkeypatch):
    """Two versions of the app that write a set of prices down differently, for the hours an
    update takes to reach both: the whole set doesn't go over again and again."""
    sync, _ = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    real = sync.http.get

    def other_name(url, **kw):
        r = real(url, **kw)
        data = r.json()
        data = data | ({"prices": "named-otherwise"} if data.get("prices") else {})
        r.json = lambda: data
        return r
    monkeypatch.setattr(sync.http, "get", other_name)
    sync.sync_once()
    assert sends(sync) == 1                              # it had none: sent
    later(monkeypatch)
    sync.sync_once()
    later(monkeypatch)
    sync.sync_once()
    assert sends(sync) == 1                              # the very set it was sent a moment ago: not again
    later(monkeypatch, pi_sync.RULES_RESEND_SECONDS)
    sync.sync_once()
    assert sends(sync) == 2                              # ... but after a few minutes
    site_prices({K1: [12.49, 1, FTF, "2026-12-29"]})
    later(monkeypatch)
    sync.sync_once()
    assert sends(sync) == 3 and sorter_price(folders)[0] == 12.49      # a new set goes over as usual


def test_the_sorter_says_what_it_holds_of_the_sites_prices(folders, link):
    sync, pi_client = link
    site_prices({K1: [14.99, 1, FTF, "2026-12-29"]})
    sync.sync_once()
    st = folders.on_pi(lambda: pi_client.get(PRICES, environ_base=TOWER)).get_json()
    assert st["printings"] == 1 and st["live"] is True and st["id"] == folders.on_pi(server_prices.held)
    assert sync.state()["prices"] == {"printings": 1, "none": 0, "on_sorter": True}
    # Only a set of prices is taken.
    bad = folders.on_pi(lambda: pi_client.post(PRICES, json={"printings": "all of them"}, environ_base=TOWER))
    assert bad.status_code == 400 and folders.on_pi(server_prices.status)["printings"] == 1
