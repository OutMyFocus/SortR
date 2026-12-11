"""Members looking at each other's collections, and trading cards (mtgscanner/offers.py)."""

from mtgscanner import accounts, play
from test_accounts import app, device, names, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401

VIEW = "X-View-Account"


def keys(client, who=None):
    head = {VIEW: who} if who else {}
    return {c["key"]: c["qty"] for c in client.get("/api/collection", headers=head).get_json()["cards"]}


def test_members_see_each_others_cards_read_only(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    assert sam.post("/api/add", json={"id": "id2"}).status_code == 200
    assert keys(nic, "sam") == {"id2#normal": 1}       # Nic looking at Sam's cards
    assert keys(sam, "nic") == {"id1#normal": 1}       # and Sam at Nic's: not only admins
    assert keys(nic) == {"id1#normal": 1}              # without the header, his own
    picker = sam.get("/api/collection/members").get_json()
    assert picker["can_view"] and {c["username"] for c in picker["choices"]} == {"nic", "sam"}
    assert "perms" not in picker["choices"][0]
    # Exports follow; changes are refused, and nothing of either changes.
    assert sam.post("/api/collection/export", json={"format": "moxfield"}, headers={VIEW: "nic"}).status_code == 200
    r = sam.post("/api/collection/delete", json={"cards": {"id1#normal": 1}}, headers={VIEW: "nic"})
    assert r.status_code == 403
    assert sam.post("/api/collection/add", json={"id": "id3"}, headers={VIEW: "nic"}).status_code == 403
    assert names(tmp_path / "collection.csv") == ["Card 1"]
    assert names(tmp_path / "users" / "sam" / "collection.csv") == ["Card 2"]
    assert sam.get("/api/collection", headers={VIEW: "nobody"}).status_code == 404


def test_a_trade_moves_the_cards(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    sam.post("/api/add", json={"id": "id2"})
    sam.post("/api/add", json={"id": "id3"})
    with accounts.acting_as("sam"):
        play.add_to_binder([{"name": "Card 3", "set": "TST", "number": "3", "card_id": "id3"}])
    r = nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 1, "id3#normal": 1},
                                            "give": {"id1#normal": 1}, "note": "deal?"})
    assert r.status_code == 200, r.get_json()
    offer = r.get_json()["offers"][0]
    assert offer["mine"] and offer["status"] == "open" and offer["note"] == "deal?"
    seen = sam.get("/api/offers").get_json()
    assert seen["waiting"] == 1 and not seen["offers"][0]["mine"]
    # Only Sam can accept it, only Nic can cancel it.
    assert nic.post("/api/offers/answer", json={"id": offer["id"], "action": "accept"}).status_code == 404
    assert sam.post("/api/offers/answer", json={"id": offer["id"], "action": "cancel"}).status_code == 403
    r = sam.post("/api/offers/answer", json={"id": offer["id"], "action": "accept"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["offers"][0]["status"] == "accepted"
    assert keys(nic) == {"id2#normal": 1, "id3#normal": 1}
    assert keys(sam) == {"id2#normal": 1, "id1#normal": 1}
    with accounts.acting_as("sam"):
        assert play.load_binder() == []        # Card 3 is gone from Sam's trade binder
    # Done: it can't be accepted twice.
    assert sam.post("/api/offers/answer", json={"id": offer["id"], "action": "accept"}).status_code == 409


def test_counter_decline_and_stale_offers(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    first = nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 1}}).get_json()["offers"][0]
    # Asking for more than they have, or a card they don't have, is refused.
    assert nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 5}}).status_code == 409
    assert nic.post("/api/offers/send", json={"to": "sam", "get": {"id9#normal": 1}}).status_code == 409
    assert nic.post("/api/offers/send", json={"to": "nic", "give": {"id1#normal": 1}}).status_code == 400
    assert nic.post("/api/offers/send", json={"to": "sam"}).status_code == 400
    # Sam counters: he wants Nic's card too.
    r = sam.post("/api/offers/send", json={"to": "nic", "give": {"id2#normal": 1}, "get": {"id1#normal": 1},
                                            "counter_of": first["id"]})
    assert r.status_code == 200, r.get_json()
    offers = {o["id"]: o for o in nic.get("/api/offers").get_json()["offers"]}
    assert offers[first["id"]]["status"] == "countered"
    counter = next(o for o in offers.values() if o["counter_of"] == first["id"])
    # Nic's card goes before he accepts: nothing is traded.
    nic.post("/api/collection/delete", json={"cards": {"id1#normal": 1}})
    assert nic.post("/api/offers/answer", json={"id": counter["id"], "action": "accept"}).status_code == 409
    assert keys(sam) == {"id2#normal": 1}
    assert nic.post("/api/offers/answer", json={"id": counter["id"], "action": "decline"}).get_json()["offers"][0]["status"] == "declined"


def test_viewers_cant_trade(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    nic.post("/api/accounts/update", json={"username": "sam", "perms": []})
    assert sam.post("/api/offers/send", json={"to": "nic", "get": {"id1#normal": 1}}).status_code == 403


def test_the_owner_can_change_a_members_cards(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    assert nic.get("/api/collection/members").get_json()["can_edit"]
    assert not sam.get("/api/collection/members").get_json()["can_edit"]
    head = {VIEW: "sam"}
    assert nic.post("/api/collection/add", json={"id": "id3"}, headers=head).status_code == 200
    assert nic.post("/api/collection/delete", json={"cards": {"id2#normal": 1}}, headers=head).status_code == 200
    assert names(tmp_path / "users" / "sam" / "collection.csv") == ["Card 3"]
    assert names(tmp_path / "collection.csv") == ["Card 1"]
    # Anything else pressed with the header is still refused (it isn't about Sam's cards).
    assert nic.post("/api/decks/save", json={"name": "x", "text": "1 Card 1"}, headers=head).status_code == 403


def test_what_each_side_wants(app, tmp_path):  # noqa: F811
    from mtgscanner import decks, wishlist
    nic, sam = turn_on(app, tmp_path)
    with accounts.acting_as("nic"):
        wishlist.add("Card 2")
        decks.save_deck("Nic's deck", "1 Card 1\n1 Card 3")
    with accounts.acting_as("sam"):
        wishlist.add("Card 1")
    mine = nic.get("/api/offers/wants").get_json()
    assert mine["user"] == "nic" and mine["wishlist"] == ["card 2"]
    assert mine["decks"] == {"card 3": ["Nic's deck"]}           # he has Card 1 already
    theirs = nic.get("/api/offers/wants", headers={VIEW: "sam"}).get_json()
    assert theirs["user"] == "sam" and theirs["wishlist"] == ["card 1"] and theirs["decks"] == {}


def test_the_cards_you_give_in_a_trade_can_be_pulled_from_your_boxes(app, tmp_path):  # noqa: F811
    """The Bins page fills its wanted list from an open trade: each side sees its own cards."""
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    sam.post("/api/add", json={"id": "id2"})
    r = nic.post("/api/offers/send", json={"to": "sam", "get": {"id2#normal": 2}, "give": {"id1#normal": 1}})
    offer = r.get_json()["offers"][0]
    mine = nic.get("/api/bins/wanted/sources").get_json()["trades"]
    assert mine == [{"id": offer["id"], "with": "Sam", "cards": 1}]
    assert nic.post("/api/bins/wanted/list", json={"trade": offer["id"]}).get_json() == {
        "text": "1 Card 1", "source": "Trade with Sam"}
    theirs = sam.post("/api/bins/wanted/list", json={"trade": offer["id"]}).get_json()
    assert theirs["text"] == "2 Card 2" and theirs["source"].startswith("Trade with ")
    sam.post("/api/offers/answer", json={"id": offer["id"], "action": "decline"})
    assert nic.get("/api/bins/wanted/sources").get_json() == {"trades": []}


def test_trades_that_would_work_are_found(app, tmp_path):  # noqa: F811
    from mtgscanner import wishlist
    nic, sam = turn_on(app, tmp_path)
    sam.post("/api/add", json={"id": "id2"})
    sam.post("/api/add", json={"id": "id3"})
    assert nic.get("/api/offers/matches").get_json()["matches"] == []     # nobody wants anything yet
    with accounts.acting_as("nic"):
        wishlist.add("Card 3")
    with accounts.acting_as("sam"):
        wishlist.add("Card 1")
        wishlist.add("Card 2")              # Sam's own Card 2 is wanted by Sam: never offered
    m = nic.get("/api/offers/matches").get_json()["matches"]
    assert [x["username"] for x in m] == ["sam"]
    assert [(c["key"], c["qty"], c["why"]) for c in m[0]["get"]] == [("id3#normal", 1, ["wishlist"])]
    assert [c["key"] for c in m[0]["give"]] == ["id1#normal"]
    # Sam sees the same trade from the other side.
    s = sam.get("/api/offers/matches").get_json()["matches"][0]
    assert s["username"] == "nic" and [c["key"] for c in s["get"]] == ["id1#normal"]
    assert [c["key"] for c in s["give"]] == ["id3#normal"]
    # A card Nic's own wishlist holds isn't offered away, unless it is in his trade binder.
    with accounts.acting_as("nic"):
        wishlist.add("Card 1")
    assert nic.get("/api/offers/matches").get_json()["matches"][0]["give"] == []
    with accounts.acting_as("nic"):
        play.add_to_binder([{"name": "Card 1", "set": "TST", "number": "1", "card_id": "id1"}])
    give = nic.get("/api/offers/matches").get_json()["matches"][0]["give"]
    assert [(c["key"], c["for_trade"]) for c in give] == [("id1#normal", True)]
