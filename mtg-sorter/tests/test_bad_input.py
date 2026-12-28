"""What the app answers when a page, a script or a file sends it something it never expected:
a plain "no" the page can show, never a crash."""

import pytest

import app as app_module
from app import Scanner, create_app
from mtgscanner import config
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    return create_app(Scanner(db, None, source=None)).test_client()


BUTTONS = ["/api/add", "/api/settings", "/api/camera", "/api/correct", "/api/label", "/api/wrong", "/api/save_all",
           "/api/prefs", "/api/lights", "/api/machine/sort", "/api/machine/sort/only", "/api/machine/move",
           "/api/decks/combos", "/api/decks/tokens", "/api/trades/add", "/api/vault/import", "/api/sources/manabox"]


@pytest.mark.parametrize("sent", ["[]", "[1, 2]", '"x"', "5", "null", "true"])
def test_a_body_that_is_not_an_object_gets_a_plain_no(client, sent):
    for path in BUTTONS:
        for kind in ("application/json", "text/plain", None):
            r = client.post(path, data=sent, content_type=kind)
            assert r.status_code == 400, (path, kind, sent, r.status_code)
            assert "JSON object" in r.get_json()["error"], (path, kind)


FORMS = ("application/x-www-form-urlencoded", "multipart/form-data; boundary=x")


@pytest.mark.parametrize("sent", ["[1, 2]", '"x"', "5", "null", "true"])
def test_a_body_that_is_not_an_object_never_crashes_a_button_when_it_comes_labelled_as_a_form(client, sent):
    """A form's body isn't checked on the way in (it may be a big file), but a button that
    reads what it got as JSON all the same has to get an object or say no."""
    for path in BUTTONS + ["/api/camera/focus", "/api/camera/release", "/api/decks/ideas/build", "/api/accounts/update",
                           "/api/push/subscribe", "/api/place", "/api/machine/server_rules"]:
        for kind in FORMS:
            r = client.post(path, data=sent, content_type=kind)
            assert r.status_code != 500, (path, kind, sent)
            assert r.status_code in (200, 204) or r.get_json()["error"], (path, kind, sent, r.status_code)


def test_labelling_a_scan_without_saying_which_scan(client):
    for sent in ({"id": "id1"}, {"verdict": "saved"}, {"verdict": "ignore", "crop": None}, {"id": "id1", "crop": ["x"]}):
        r = client.post("/api/label", json=sent)
        assert r.status_code in (400, 404) and r.get_json()["error"], (sent, r.status_code)


def test_an_account_change_with_something_else_where_a_word_belongs(client):
    for sent in ({"username": "x", "role": ["member"]}, {"username": "x", "role": {"a": 1}}, {"username": ["x"]},
                 {"username": "x", "perms": "all"}, {"username": "x", "perms": {"a": 1}}, {"username": "x", "name": [1]}):
        r = client.post("/api/accounts/update", json=sent)
        assert r.status_code in (400, 403, 404) and r.get_json()["error"], (sent, r.status_code)


def test_a_phone_notification_sign_up_that_is_not_one(client):
    from mtgscanner import push
    if not push.READY:
        pytest.skip("no notification support on this computer")
    for sent in ({"subscription": "x"}, {"subscription": 5}, {"subscription": [1]}, {"subscription": True},
                 {"subscription": {"endpoint": ["x"], "keys": "y"}}):
        r = client.post("/api/push/subscribe", json=sent)
        assert r.status_code == 400 and r.get_json()["error"], (sent, r.status_code)


def test_objects_and_empty_bodies_go_through_as_before(client):
    assert client.post("/api/add", json={"id": "id1", "foil": False}).status_code == 200
    assert client.post("/api/undo").status_code == 200                      # nothing sent at all
    assert client.post("/api/undo", data="", content_type="application/json").status_code == 200
    assert client.post("/api/sources/manabox", json={"csv": "2 Sol Ring", "preview": True}).status_code == 200
    # not JSON at all: the route that reads it says so, as before
    assert client.post("/api/add", data="{oops", content_type="application/json").status_code == 400
    assert client.post("/api/add", data="{oops", content_type="application/json").get_json()["error"]


def test_a_picture_or_a_form_is_never_read_as_json(client):
    """Camera pictures and uploaded files go to their routes untouched."""
    r = client.post("/api/frame", data=b"[1, 2]", headers={"X-Scanner": "nobody"})
    assert r.status_code == 409                                  # no such scanner: the route answered, not the check
    r = client.post("/api/system/restore", data={"name": "[1]"}, content_type="multipart/form-data")
    assert r.status_code == 404 and "isn't here" in r.get_json()["error"]
    r = client.post("/api/photos", data=b"[1, 2]", content_type="image/jpeg")
    assert r.status_code == 200 and r.get_json() == []


def test_too_much_at_once_is_refused(client, monkeypatch):
    monkeypatch.setattr(app_module, "JSON_MAX_BYTES", 100)
    r = client.post("/api/sources/manabox", json={"csv": "1 Sol Ring\n" * 50, "preview": True})
    assert r.status_code == 413 and "too much" in r.get_json()["error"]
    assert client.post("/api/sources/manabox", json={"csv": "1 Sol Ring", "preview": True}).status_code == 200


def test_flasks_own_refusals_come_back_as_json(client):
    r = client.get("/api/add")                                   # a GET where only a POST belongs
    assert r.status_code == 405 and r.get_json()["error"]
    r = client.post("/api/collection.csv")
    assert r.status_code in (404, 405) and r.get_json()["error"]
    assert client.get("/no/such/page").status_code == 404        # pages keep their own page
    assert b"<html" in client.get("/no/such/page").data


def test_picking_a_camera_that_is_not_a_number(client):
    for sent in ({}, {"index": "front"}, {"index": None}, {"index": [1]}, {"index": 1e99}, {"name": "x"}):
        r = client.post("/api/camera", json=sent)
        assert r.status_code == 400 and "camera" in r.get_json()["error"], sent


def test_the_trade_binder_takes_any_count(client):
    r = client.post("/api/trades/add", json={"cards": [{"name": "Sol Ring", "qty": "lots"}, {"name": "Opt", "qty": [2]},
                                                       {"name": "Shock", "qty": "3"}, {"name": "Duress", "qty": 1e99},
                                                       "not a card", None]})
    assert r.status_code == 200
    assert {c["name"]: c["qty"] for c in r.get_json()["cards"]} == {"Sol Ring": 1, "Opt": 1, "Shock": 3, "Duress": 99}


def test_a_vault_file_with_something_else_inside_is_refused_not_crashed(client):
    odd = [{"commander_vault": 1, "collection": "x"}, {"commander_vault": 1, "collection": [5]},
           {"commander_vault": 1, "collection": [{"name": "A", "cards": [{"n": "Sol Ring", "q": "many"}]}]},
           {"commander_vault": 1, "decks": "x"}, {"commander_vault": 1, "decks": [5]},
           {"commander_vault": 1, "decks": [{"id": 1, "name": 2, "list": 3}]},
           {"commander_vault": 1, "wishlist": 5, "trade": 5, "games": 5}, {"commander_vault": 1, "prices": []},
           {"commander_vault": True, "collection": {"a": 1}, "decks": {"a": 1}}]
    for sent in odd:
        r = client.post("/api/vault/import", json=sent)
        assert r.status_code in (200, 400), (sent, r.status_code)
        assert r.status_code == 200 or r.get_json()["error"], sent


IMPOSSIBLE = ("Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Purchase price\n"
              "Card 1,1e999,tst,1,normal,id1,2.50\nCard 2,inf,tst,2,normal,id2,2.50\n"
              "Card 3,-inf,tst,3,normal,id3,2.50\n")


def test_a_collection_file_with_an_impossible_count_still_opens(client, tmp_path):
    """One cell a spreadsheet or another app wrote as 1e999 (or "inf") used to stop the
    Collection page, the backups and Recently deleted: each such row counts as one card."""
    import csv
    import io
    import zipfile

    from mtgscanner import library, system, trash, vault
    (tmp_path / "collection.csv").write_text(IMPOSSIBLE)
    rows = list(csv.DictReader(io.StringIO(IMPOSSIBLE)))
    assert [library.qty(r) for r in rows] == [1, 1, 1]
    assert trash._copies(rows) == 3
    assert [s["cards"] for s in vault.sources(rows)] == [3]
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("collection.csv", IMPOSSIBLE)
    with zipfile.ZipFile(packed) as z:
        assert system.cards_in(z) == 3
    r = client.get("/api/collection")
    assert r.status_code == 200 and len(r.get_json()["cards"]) == 3


def test_a_count_too_big_to_be_true_never_reaches_a_page_as_infinity(client, tmp_path):
    """1e308 copies times a price is more than a number can hold: the answer then carried
    "Infinity", which no browser reads, so the whole page stayed empty."""
    import json

    from mtgscanner import library
    (tmp_path / "collection.csv").write_text(IMPOSSIBLE.replace("1e999", "1e308").replace("-inf", "9" * 400))
    assert max(library.qty(r) for r in library.read_rows(tmp_path / "collection.csv")) <= library.MOST_COPIES

    def never(word):
        raise AssertionError(f"{word} in an answer")
    for path in ("/api/collection", "/api/history", "/api/home", "/api/state"):
        r = client.get(path)
        assert r.status_code == 200, path
        json.loads(r.data, parse_constant=never)


NOT_AMOUNTS = ("inf", "-inf", "nan", "1e999", 1e308, "9" * 400)


def strict(response):
    """The answer as a browser reads it: Infinity and NaN aren't JSON there."""
    import json

    def never(word):
        raise AssertionError(f"{word} in an answer")
    return json.loads(response.data, parse_constant=never)


@pytest.mark.parametrize("sent", NOT_AMOUNTS)
def test_a_wishlist_price_that_is_not_an_amount_is_refused(client, sent):
    """"inf" and "nan" are numbers to Python, so they were saved as the price you'd pay. The
    wishlist's answer then held Infinity or NaN, the page couldn't read it and stayed empty,
    and with it the way to take the card off again."""
    r = client.post("/api/wishlist/add", json={"name": "Card 1", "target": sent})
    assert r.status_code == 400 and "price" in r.get_json()["error"].lower(), (sent, r.status_code)
    assert strict(client.get("/api/wishlist"))["items"] == []
    r = client.post("/api/alerts", json={"big_card": sent})
    assert r.status_code == 400, (sent, r.status_code)
    assert strict(client.get("/api/alerts"))["big_card"] == 20.0


@pytest.mark.parametrize("word", ["Infinity", "-Infinity", "NaN"])
def test_a_price_written_the_way_python_writes_them_is_refused_too(client, word):
    r = client.post("/api/wishlist/add", data='{"name": "Card 1", "target": %s}' % word, content_type="application/json")
    assert r.status_code == 400 and "price" in r.get_json()["error"].lower(), (word, r.status_code)
    assert strict(client.get("/api/wishlist"))["items"] == []


def test_a_saved_number_that_is_not_one_never_reaches_a_page(client, tmp_path):
    """A wishlist saved before that check, or a price cell another program wrote as "inf":
    the page still gets an answer it can read, with nothing where the number was."""
    (tmp_path / "wishlist.json").write_text(
        '{"items": [{"id": "a1", "name": "Card 1", "target": Infinity}, {"id": "a2", "name": "Card 2", "target": NaN}]}')
    (tmp_path / "collection.csv").write_text(
        "Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Price CAD,Purchase price\n"
        "Card 1,1,tst,1,normal,id1,inf,2\nCard 2,2,tst,2,normal,id2,nan,nan\nCard 3,1,tst,3,normal,id3,1e999,-inf\n"
        "Card 0,3,tst,0,normal,id0,1e308,1e308\n")
    items = strict(client.get("/api/wishlist"))["items"]
    assert [i["target"] for i in items] == [None, None]
    for path in ("/api/collection", "/api/home", "/api/history", "/api/places", "/api/review", "/api/state"):
        r = client.get(path)
        assert r.status_code == 200, path
        strict(r)


def test_a_price_cell_that_is_not_an_amount_counts_as_no_price(client, tmp_path):
    """Card 3 has no price anywhere but its own row, and that cell says "inf": it is a card
    of unknown price, not the most valuable one, and the totals are still totals."""
    (tmp_path / "collection.csv").write_text(
        "Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Price CAD,Purchase price\n"
        "Card 3,1,tst,3,normal,id3,inf,nan\nCard 1,2,tst,1,normal,id1,4.00,1e999\n")
    cards = {c["name"]: c for c in strict(client.get("/api/collection"))["cards"]}
    assert cards["Card 3"]["price"] is None and cards["Card 3"]["bin"] == 0
    assert cards["Card 3"]["paid"] is None and cards["Card 1"]["paid"] is None
    home = strict(client.get("/api/home"))["collection"]
    assert home["value"] == cards["Card 1"]["value"] > 0


def test_a_scanning_session_with_such_a_price_cell_still_adds_up(client, tmp_path):
    (tmp_path / "collection.csv").write_text(
        "Name,Quantity,Set code,Collector number,Foil,Scryfall ID,Price CAD,Bin,Scanned at\n"
        "Card 3,1,tst,3,normal,id3,nan,1,2026-12-20T10:00:00\nCard 2,1,tst,2,normal,id2,inf,1,2026-12-20T10:00:30\n"
        "Card 1,2,tst,1,normal,id1,4.00,2,2026-12-20T10:01:00\n")
    [session] = strict(client.get("/api/history"))["sessions"]
    assert session["value"] == 8.0 and session["top"]["name"] == "Card 1"
    assert [r["price"] for r in session["rows"]] == [None, None, 4.0]


@pytest.fixture
def phones(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(Scanner, "run", lambda self: None)   # no scanner threads in the test
    app = create_app(Scanner(db, None, source=None))
    return app.test_client(), app.config["scanners"]


def open_scan_page(client, token):
    return client.post("/api/camera", json={"index": "browser", "token": token})


def test_opening_the_scan_page_over_and_over_keeps_only_the_newest_few_scanners(phones):
    """Each new page (its own made-up token) got a scanner and a thread of its own, with no
    end to how many: a page stuck reloading, or someone's script, could fill the server."""
    client, scanners = phones
    first = [f"page-{i}" for i in range(app_module.MOST_SCANNERS_EACH)]
    for token in first:
        assert open_scan_page(client, token).status_code == 200
    oldest = scanners[first[0]]
    oldest.source.last_seen -= 60              # its page went quiet a minute ago
    assert open_scan_page(client, "one-more").status_code == 200
    assert set(scanners) == set(first[1:]) | {"one-more"}
    assert oldest.stopped                      # the quietest one made room
    for i in range(50):
        assert open_scan_page(client, f"again-{i}").status_code == 200
    assert len(scanners) == app_module.MOST_SCANNERS_EACH


def test_a_scan_page_that_is_still_sending_pictures_is_never_the_one_dropped(phones):
    client, scanners = phones
    for i in range(app_module.MOST_SCANNERS_EACH):
        open_scan_page(client, f"page-{i}")
    for token, sc in scanners.items():
        sc.source.last_seen -= 0 if token == "page-0" else 30   # page-0 just sent one, the others didn't
    open_scan_page(client, "new")
    assert "page-0" in scanners and "new" in scanners


def test_a_camera_token_no_page_would_make_up_is_refused(phones):
    client, scanners = phones
    r = open_scan_page(client, "x" * 5000)
    assert r.status_code == 400 and "token" in r.get_json()["error"].lower()
    assert not scanners


def test_a_file_far_too_big_to_be_a_photo_is_never_read_in(client, monkeypatch):
    """Photos had no size limit: every file was read into memory whole before being looked
    at, so one huge file (a video picked by mistake) could use up the Pi's memory."""
    import io
    monkeypatch.setattr(app_module, "PHOTO_MAX_BYTES", 1000)
    read_in = []
    real = app_module.decode_picture
    monkeypatch.setattr(app_module, "decode_picture", lambda data: read_in.append(len(data)) or real(data))
    r = client.post("/api/photos", data={"photos": [(io.BytesIO(b"x" * 5000), "holiday.mov"), (io.BytesIO(b"y" * 10), "small.jpg")]},
                    content_type="multipart/form-data")
    assert r.status_code == 200
    big, small = r.get_json()
    assert "too big" in big["error"] and big["file"] == "holiday.mov" and big["index"] == 0
    assert small["index"] == 1 and read_in == [10]             # the small one was still looked at
