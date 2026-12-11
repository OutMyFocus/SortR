""""Cards go into" on the Scan page for this device's own camera: an admin scanning by
hand picks whose collection the cards are saved into (and whose decks they're needed for)."""

from mtgscanner import accounts, decks
from test_accounts import app, device, names, turn_on  # noqa: F401  (app is a fixture)
from test_scanner import db  # noqa: F401


def phone(client, token, **extra):
    return client.post("/api/camera", json={"index": "browser", "token": token, "name": "Phone camera", **extra},
                       headers={"X-Scanner": token})


def test_an_admin_scans_by_hand_into_someone_elses_cards(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    with accounts.acting_as("sam"):
        decks.save_deck("Sam's deck", "1 Card 3")
    head = {"X-Scanner": "nic-phone"}
    assert phone(nic, "nic-phone").get_json()["saving_to"]["username"] == "nic"
    picker = nic.get("/api/scanner/account", headers=head).get_json()
    assert picker["can_pick"] and picker["user"] == "nic"
    assert {c["username"] for c in picker["choices"]} == {"nic", "sam"}

    r = nic.post("/api/scanner/account", json={"user": "sam"}, headers=head)
    assert r.status_code == 200 and r.get_json()["user"] == "sam"
    state = nic.post("/api/add", json={"id": "id3"}, headers=head).get_json()
    assert state["saving_to"]["username"] == "sam"
    assert state["session"][0]["needed"] == ["Sam's deck"]          # Sam's decks, not Nic's
    assert names(tmp_path / "users" / "sam" / "collection.csv") == ["Card 3"]
    assert names(tmp_path / "collection.csv") == ["Card 1"]
    # It's still Nic's scanner: its pictures and buttons still answer to him.
    assert nic.post("/api/frame", data=b"x", headers=head).status_code == 400   # not a picture, but not refused
    assert phone(nic, "nic-phone").status_code == 200

    # Back to his own cards; an unknown account is refused.
    assert nic.post("/api/scanner/account", json={"user": "nobody"}, headers=head).status_code == 400
    assert nic.post("/api/scanner/account", json={"user": ""}, headers=head).get_json()["user"] == "nic"
    # The page hands its pick back when the scanner starts again.
    nic.post("/api/camera/release", json={"token": "nic-phone"}, headers=head)
    assert phone(nic, "nic-phone", **{"for": "sam"}).get_json()["saving_to"]["username"] == "sam"
    nic.post("/api/camera/release", json={"token": "nic-phone"}, headers=head)


def test_only_an_admin_picks(app, tmp_path):  # noqa: F811
    nic, sam = turn_on(app, tmp_path)
    head = {"X-Scanner": "sam-phone"}
    # Sam asking for Nic's cards when his scanner starts is ignored.
    assert phone(sam, "sam-phone", **{"for": "nic"}).get_json()["saving_to"]["username"] == "sam"
    picker = sam.get("/api/scanner/account", headers=head).get_json()
    assert not picker["can_pick"] and [c["username"] for c in picker["choices"]] == ["sam"]
    assert sam.post("/api/scanner/account", json={"user": "nic"}, headers=head).status_code == 403
    # The machine's camera has its own picker (the Machine page).
    assert nic.get("/api/scanner/account").status_code == 409
    sam.post("/api/camera/release", json={"token": "sam-phone"}, headers=head)
