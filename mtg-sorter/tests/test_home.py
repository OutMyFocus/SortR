"""The Home page, the scanner's new address, and the shared page menu."""

import csv
import re
from datetime import datetime, timedelta

import pytest

from app import SESSION_SHOWN, WEB, Scanner, WaitingForCamera, create_app
from mtgscanner import config
from mtgscanner.collection import COLUMNS
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")


@pytest.fixture
def scanner(db):  # noqa: F811
    return Scanner(db, None, source=None)


@pytest.fixture
def client(scanner):
    return create_app(scanner).test_client()


def write_csv(rows):
    with config.COLLECTION_CSV.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for name, card_id, scanned, now, when in rows:
            w.writerow([name, 1, "TST", "Test Set", "1", "normal", "rare", card_id, scanned, "", "Bulk", when])


def test_home_is_the_dashboard_and_the_scanner_moved(client):
    home = client.get("/").get_data(as_text=True)
    assert 'src="/static/home.js?v=' in home
    scan = client.get("/scan").get_data(as_text=True)
    assert 'src="/static/app.js?v=' in scan


def test_no_page_names_its_scripts_with_a_version_of_its_own():
    """assets.py adds the version (a hash of the file). One typed into a page is left as it is,
    so after an update browsers went on using the old script for hours (Nic, 2026-12-29)."""
    for page in WEB.glob("*.html"):
        assert not re.search(r"/static/[\w./-]+\.(?:js|css)\?v=", page.read_text("utf-8")), page.name


def test_a_new_install_is_walked_to_the_card_download(client, scanner):
    """Home and the Scanner load the first-time guide (welcome.js), and it can ask how many
    cards there are to recognize: none on a new install, when it shows its one button."""
    for page in ("/", "/scan"):
        assert 'src="/static/welcome.js?v=' in client.get(page).get_data(as_text=True)
    state = client.get("/api/system/cards").get_json()
    assert state["cards"] == scanner.matcher.card_count > 0
    assert state["full"] == 50_000 and state["running"] is False
    guide = (WEB / "welcome.js").read_text()
    assert "/api/system/cards" in guide and "js.cards === 0" in guide


def test_every_page_has_the_shared_menu(client):
    for page in ["/", "/scan", "/collection", "/decks", "/wishlist", "/rules", "/history", "/bins", "/machine",
                 "/maintenance", "/settings", "/lights", "/cards", "/play", "/games", "/sets"]:
        html = client.get(page).get_data(as_text=True)
        assert 'src="/static/shell.js?v=' in html, page
        assert 'src="/static/look.js?v=' in html or "mtg-scanner-look" in html, page   # the saved theme


def test_menu_links_go_to_real_pages(client):
    links = re.findall(r'href: "(/[a-z]*)"', (WEB / "shell.js").read_text())
    assert {"/", "/scan", "/lights", "/cards", "/play", "/sets"} <= set(links) and len(links) == len(set(links))
    for href in links:
        assert client.get(href).status_code == 200, href


def test_home_summary_with_an_empty_collection(client):
    js = client.get("/api/home").get_json()
    assert js["collection"]["cards"] == 0
    assert js["collection"]["recent"] == []
    assert js["sessions"]["last"] is None
    assert len(js["sessions"]["days"]) == 14
    assert js["machine"]["servos"] in (True, False)
    assert [b["bin"] for b in js["collection"]["bins"]] == sorted((b["bin"] for b in js["collection"]["bins"]), reverse=True)


def test_home_summary_counts_the_collection(client):
    now = datetime.now()
    write_csv([
        ("Card 1", "id1", "4.00", None, (now - timedelta(days=2)).isoformat(timespec="seconds")),
        ("Card 2", "id2", "20.00", None, (now - timedelta(minutes=5)).isoformat(timespec="seconds")),
        ("Card 2", "id2", "20.00", None, (now - timedelta(minutes=4)).isoformat(timespec="seconds")),
    ])
    js = client.get("/api/home").get_json()
    c = js["collection"]
    assert c["cards"] == 3
    assert [r["name"] for r in c["recent"]] == ["Card 2", "Card 1"]   # newest first, each once
    assert js["sessions"]["count"] == 2
    assert js["sessions"]["week"]["cards"] == 3
    assert js["sessions"]["last"]["cards"] == 2 and "rows" not in js["sessions"]["last"]
    assert c["history"][-1]["cards"] == 3     # noted for the value chart


def test_home_says_when_there_is_no_camera(db):  # noqa: F811
    scanner = Scanner(db, None, source=WaitingForCamera(None))
    js = create_app(scanner).test_client().get("/api/home").get_json()
    assert js["scanner"]["waiting"] is True
    assert js["scanner"]["camera"] is None


def test_scanner_state_lists_only_the_newest_cards(client, scanner):
    for i in range(SESSION_SHOWN + 5):
        client.post("/api/add", json={"id": "id1", "foil": False})
    s = client.get("/api/state").get_json()
    assert s["session_count"] == SESSION_SHOWN + 5
    assert len(s["session"]) == SESSION_SHOWN
    assert s["totals"]["count"] == SESSION_SHOWN + 5
    assert s["session"][0]["scanned_at"] == scanner.session[-1]["scanned_at"]


def test_pages_have_one_header_and_no_old_menus(client):
    """Guards against a merge bringing back the old per-page menus next to the shared one."""
    for page in ["/", "/scan", "/collection", "/decks", "/wishlist", "/rules", "/history", "/bins", "/machine",
                 "/maintenance", "/settings", "/lights", "/cards", "/play", "/games", "/sets"]:
        html = client.get(page).get_data(as_text=True)
        assert html.count('class="brand"') == 1, page
        assert 'class="pages"' not in html and 'id="menuBtn"' not in html, page
        ids = re.findall(r'\sid="([^"]+)"', html)
        assert len(ids) == len(set(ids)), (page, sorted({i for i in ids if ids.count(i) > 1}))


def test_every_page_can_be_added_to_a_phone_home_screen(client):
    import json
    for page in sorted(WEB.glob("*.html")):
        html = page.read_text(encoding="utf-8")
        if page.name in ("shared.html", "table.html"):
            # A deck or a game shown to someone with no account. Added to their home screen it
            # should open that one, not the app (the app's manifest starts at its own front page).
            assert 'rel="manifest"' not in html and "viewport-fit=cover" in html
            continue
        assert 'rel="manifest" href="/static/manifest.json"' in html, page.name
        assert 'rel="apple-touch-icon"' in html, page.name
        assert "viewport-fit=cover" in html, page.name
    manifest = json.loads(client.get("/static/manifest.json").data)
    assert manifest["start_url"] == "/" and manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]
    assert client.get("/static/icon-180.png").status_code == 200


def menu_sections():
    js = (WEB / "shell.js").read_text()
    body = js[js.index("const SECTIONS = ["):js.index("const TAB_NAME")]
    return {key: re.findall(r'"([a-z]+)"', pages) for key, pages in re.findall(r'key: "([a-z]+)", label: "[A-Za-z]+", pages: \[(.*?)\]', body)}


def test_menu_is_short_and_has_every_page_once():
    js = (WEB / "shell.js").read_text()
    keys = re.findall(r'\{ key: "([a-z]+)", href:', js)
    sections = menu_sections()
    assert sorted(k for pages in sections.values() for k in pages) == sorted(keys)   # every page in exactly one section
    assert len(sections) <= 8
    # A section opens its first page; the others are tabs there. Only Machine has more than 4
    # (counting the scan piles a member without the sorter gets next to the scanner).
    assert all(len(pages) <= 4 for key, pages in sections.items() if key != "machine")
    # The phone's tab bar: the first four sections, then More with the others.
    assert list(sections)[:4] == ["home", "scan", "collection", "decks"]
    assert "const TABS = SECTIONS.slice(0, 4)" in js


def test_folded_panels_have_a_title_and_their_own_name():
    """A panel with data-fold shows only its title until it's opened, so it needs one, and
    each needs a name of its own (it's remembered by that name)."""
    names = []
    for page in sorted(WEB.glob("*.html")):
        html = page.read_text(encoding="utf-8")
        for m in re.finditer(r'<section[^>]*data-fold="([^"]+)"[^>]*>\s*(.{0,200})', html, re.S):
            names.append(m[1])
            assert re.match(r"<(h2|h3|div class=\"panel-head\">)", m[2]), (page.name, m[1])
            assert "data-note=" in m[0], (page.name, m[1])
    assert len(names) >= 10 and len(names) == len(set(names))

