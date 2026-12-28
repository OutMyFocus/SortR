"""The Tokens tab of an open deck: which tokens its cards make, from Scryfall's own list."""

import json
import time
from pathlib import Path

import pytest

from app import Scanner, create_app
from mtgscanner import config, deck_tokens, logins
from mtgscanner.live import Live
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    return tmp_path


def token(tid, name, pt="1/1", colors=("R",), text="", **more):
    p, t = pt.split("/")
    return {"id": tid, "name": name, "layout": "token", "type_line": f"Token Creature — {name}", "power": p,
            "toughness": t, "colors": list(colors), "oracle_text": text} | more


def card(name, *parts, text="", **more):
    return {"id": "c-" + name, "name": name, "layout": "normal", "type_line": "Creature", "oracle_text": text,
            "all_parts": [{"id": "c-" + name, "component": "combo_piece", "name": name, "type_line": "Creature"}]
            + [{"id": i, "component": c, "name": n, "type_line": t} for i, c, n, t in parts]} | more


def tok(tid, name):
    return (tid, "token", name, f"Token Creature — {name}")


BLESSING = {"id": "cb", "name": "City's Blessing", "layout": "token", "type_line": "Card", "oracle_text": ""}
TOKENS = [token("g1", "Goblin"), token("g2", "Goblin"), token("z1", "Zombie", "2/2", "B"),
          token("z2", "Zombie", "2/2", "B", "Decayed"), token("ln", "Lone Cleric"), BLESSING,
          {"id": "dfc", "name": "Goblin // Blood", "layout": "double_faced_token", "card_faces": [
              {k: v for k, v in token("", "Goblin").items() if k != "id"}, {"name": "Blood", "type_line": "Token Artifact — Blood"}]}]
CARDS = [card("Krenko, Mob Boss", tok("g1", "Goblin")), card("Dragon Fodder", tok("g2", "Goblin")),
         card("Grave Titan", tok("z1", "Zombie")), card("Jadar", tok("z2", "Zombie")),
         card("Lone Cleric", tok("ln", "Lone Cleric")),                      # a token copy of itself, under its own name
         card("Dryad", ("cb", "combo_piece", "City's Blessing", "Card")),
         card("Blood Artist", ("xx", "combo_piece", "Sanguine Brushstroke", "Enchantment")),   # another card, not a token
         card("Odd Maker", text="Flying\nWhen this dies, create a 3/3 token. Draw a card."),
         card("Mirkwood Bats", text="Flying\nWhenever you create or sacrifice a token, each opponent loses 1 life."),
         card("Two Faces // Back", tok("g1", "Goblin")), card("Mountain")]


def scryfall(calls=None, down=()):
    by_id, by_name = {c["id"]: c for c in TOKENS + CARDS}, {c["name"].split(" // ")[0].lower(): c for c in CARDS}

    def fetch(url, body=None):
        kind = "id" if "id" in body["identifiers"][0] else "name"
        if calls is not None:
            calls.append(kind)
        if kind in down:
            raise ConnectionError(url)
        pick = by_id if kind == "id" else by_name
        return {"data": [pick[i[kind].lower()] for i in body["identifiers"] if i[kind].lower() in pick]}
    live = Live(fetch=fetch)
    live.sleep = lambda s: None
    return live


def by_name(out):
    return {(t["name"], t["text"]): t["by"] for t in out["tokens"]}


def test_the_same_token_from_different_cards_and_sets_is_one_token():
    out = deck_tokens.tokens(["Krenko, Mob Boss", "Dragon Fodder", "Grave Titan", "Jadar", "Mountain"], scryfall())
    assert out["source"] == "scryfall" and out["others"] == []
    assert by_name(out) == {("Goblin", ""): ["Krenko, Mob Boss", "Dragon Fodder"], ("Zombie", ""): ["Grave Titan"],
                            ("Zombie", "Decayed"): ["Jadar"]}        # a decayed Zombie is another token
    assert out["tokens"][0]["pt"] == "1/1" and out["tokens"][0]["id"] == "g1"      # most makers first


def test_markers_come_last_other_cards_are_left_out_and_unlisted_makers_are_named():
    out = deck_tokens.tokens(["Dryad", "Blood Artist", "Lone Cleric", "Odd Maker", "Mirkwood Bats"], scryfall())
    assert [(t["name"], t["marker"]) for t in out["tokens"]] == [("Lone Cleric", False), ("City's Blessing", True)]
    assert out["others"] == [{"name": "Odd Maker", "text": "When this dies, create a 3/3 token"}]


def test_which_cards_of_a_list_count():
    text = "Commander\n1 Krenko, Mob Boss\n\nDeck\n2 Two Faces // Back\n1 Dragon Fodder (CMM) 217 *F*\nSideboard\n1 Jadar\nMaybeboard\n1 Grave Titan\nTokens\n1 Goblin"
    assert deck_tokens.deck_cards(text) == ["Krenko, Mob Boss", "Two Faces", "Dragon Fodder", "Jadar"]


def test_answers_are_kept_and_the_saved_copy_stands_in(data_dir):
    names, calls = ["Krenko, Mob Boss", "Grave Titan"], []
    deck_tokens.tokens(names, scryfall(calls))
    deck_tokens.tokens(list(reversed(names)), scryfall(calls))
    assert calls == ["name", "id"]                                   # the same deck in another order
    path = deck_tokens.cache_dir() / f"{deck_tokens.deck_key(names)}.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"at": time.time() - deck_tokens.TTL - 60}))
    out = deck_tokens.tokens(names, scryfall(down=("name", "id")))
    assert out["source"] == "saved" and len(out["tokens"]) == 2
    assert deck_tokens.tokens(names, scryfall(down=("id",)))["source"] == "saved"    # half an answer doesn't replace it
    none = deck_tokens.tokens(["Jadar"], scryfall(down=("name",)))
    assert none["source"] == "none" and "Scryfall" in none["error"]
    assert deck_tokens.tokens(["Jadar"], None)["source"] == "none"


def test_without_the_tokens_details_they_still_show_and_are_asked_again_soon():
    names = ["Krenko, Mob Boss", "Dragon Fodder"]
    out = deck_tokens.tokens(names, scryfall(down=("id",)))
    assert [(t["name"], len(t["by"])) for t in out["tokens"]] == [("Goblin", 2)] and not out["whole"]
    assert deck_tokens.TTL > deck_tokens.PART_TTL


def test_route_counts_the_tokens_you_have(db, data_dir):  # noqa: F811
    (data_dir / "collection.csv").write_text(
        "Name,Set code,Quantity,Scryfall ID\nGoblin,TFDN,2,g2\nGoblin // Blood,TQ07,1,dfc\nZombie,TMID,4,z2\n")
    client = create_app(Scanner(db, None, source=None, live=scryfall())).test_client()
    js = client.post("/api/decks/tokens", json={"text": "1 Krenko, Mob Boss\n1 Grave Titan"}).get_json()
    assert {t["name"]: t["have"] for t in js["tokens"]} == {"Goblin": 3, "Zombie": 0}   # the decayed ones aren't Grave Titan's
    assert "looks" not in js["tokens"][0]
    assert client.post("/api/decks/tokens", json={"text": ""}).status_code == 400


def test_anyone_logged_in_may_look_and_the_page_has_the_tab():
    assert logins.needed("POST", "/api/decks/tokens") == ""
    web = Path(__file__).resolve().parent.parent / "webui"
    page = (web / "decks.html").read_text()
    assert 'data-tab="tokens"' in page and 'data-pane="tokens"' in page and "/static/tokens.js" in page
