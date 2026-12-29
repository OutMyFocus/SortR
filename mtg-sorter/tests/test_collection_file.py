"""collection.csv as people really leave it: edited in a spreadsheet, saved by another app,
ended without a line break. None of that may cost a card or stop a page."""

import csv

import pytest

from app import Scanner, create_app
from mtgscanner import config, library
from mtgscanner.collection import COLUMNS, add_card, append_rows, read_text, tidy
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path / "collection.csv"


def row(name, card_id, when="2026-12-01T10:00:00", **more):
    return {"Name": name, "Quantity": 1, "Scryfall ID": card_id, "Scanned at": when} | more


def names(path):
    return [r["Name"] for r in library.read_rows(path)]


def test_a_card_added_after_a_last_line_without_a_line_break_is_its_own_row(path, db):  # noqa: F811
    """Google Sheets, and most text editors, leave the last line without a line break. The
    next card used to be written onto the end of it: one row, two spoiled cards."""
    append_rows(path, [row("Card A", "a")])
    path.write_bytes(path.read_bytes().rstrip(b"\r\n"))
    append_rows(path, [row("Card B", "b")])
    assert names(path) == ["Card A", "Card B"]
    path.write_bytes(path.read_bytes().rstrip(b"\r\n"))
    add_card(path, db.get_card("id1"), False, "1", (1.0, "test"))
    assert names(path) == ["Card A", "Card B", "Card 1"]
    assert all(len(r) == len(COLUMNS) for r in csv.reader(path.open(newline="")))


def test_a_blank_file_gets_its_header_before_the_first_card(path, db):  # noqa: F811
    """An empty collection.csv took the first card saved into it as its header line."""
    for blank in (b"", b"\r\n\r\n", b"\xef\xbb\xbf"):
        path.write_bytes(blank)
        add_card(path, db.get_card("id1"), False, "1", (1.0, "test"))
        assert names(path) == ["Card 1"], blank
        assert next(csv.reader(path.open(newline=""))) == COLUMNS


@pytest.mark.parametrize("sep", [";", "\t", "|"])
def test_a_file_saved_with_another_separator_is_read_and_put_right(path, sep):
    """Excel set to French (or German, Dutch, Spanish...) saves semicolons where the comma
    is. The collection looked empty, and the next scan was refused."""
    lines = [sep.join(COLUMNS), sep.join(["Card A", "2"] + [""] * 5 + ["a"] + [""] * 12),
             sep.join(['"Borrowing 100,000 Arrows"', "1"] + [""] * 5 + ["b"] + [""] * 12)]
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    assert names(path) == ["Card A", "Borrowing 100,000 Arrows"]
    assert library.qty(library.read_rows(path)[0]) == 2
    append_rows(path, [row("Card C", "c")])           # saving puts the file right, keeping a copy
    assert names(path) == ["Card A", "Borrowing 100,000 Arrows", "Card C"]
    assert next(csv.reader(path.open(newline=""))) == COLUMNS
    assert sep in path.with_name("collection.csv.bak").read_text(encoding="utf-8").splitlines()[0]


def test_a_file_with_a_macs_line_endings_is_read(path):
    """Excel on a Mac ("CSV (Macintosh)") ends lines with a bare carriage return, which
    Python's reader refuses: every page showing the collection answered with an error."""
    path.write_bytes((",".join(COLUMNS) + "\r" + "Card A,1" + "," * 18 + "\r" + "Card B,3" + "," * 18 + "\r").encode())
    assert names(path) == ["Card A", "Card B"]
    append_rows(path, [row("Card C", "c")])
    assert names(path) == ["Card A", "Card B", "Card C"]
    assert b"\r" not in path.read_bytes().replace(b"\r\n", b"")


def test_tidy_leaves_the_apps_own_files_alone():
    own = ",".join(COLUMNS) + "\r\n" + "Card; with a semicolon,1" + "," * 18 + "\r\n"
    assert tidy(own) == (own, False)
    assert tidy("") == ("", False)
    assert tidy("just some words\nand more") == ("just some words\nand more", False)


def test_the_collection_page_reads_a_semicolon_file(path, db):  # noqa: F811
    path.write_text(";".join(COLUMNS) + "\n" + ";".join(["Card 1", "2", "TST", "Test Set", "1", "normal", "common", "id1"]
                                                         + [""] * 12) + "\n", encoding="utf-8")
    client = create_app(Scanner(db, None, source=None)).test_client()
    data = client.get("/api/collection").get_json()
    assert [(c["name"], c["qty"]) for c in data["cards"]] == [("Card 1", 2)]
    assert read_text(path).startswith("Name,Quantity,")


def test_a_row_cut_short_does_not_stop_the_collection_page(path):
    """A row that ends early (power lost while a card was being saved, say) has no set code. The
    Collection page and its export answered 500 for every card because of that one row."""
    append_rows(path, [row("Card A", "a")])
    with path.open("a", newline="", encoding="utf-8") as f:
        f.write("Card B,1\r\n")
    assert names(path) == ["Card A", "Card B"]
    client = create_app(Scanner(None, None, source=None)).test_client()
    got = client.get("/api/collection")
    assert got.status_code == 200 and {c["name"] for c in got.get_json()["cards"]} == {"Card A", "Card B"}
    assert client.get("/api/collection/export").status_code == 200


def test_rows_of_empty_bytes_are_not_cards(path, db):  # noqa: F811
    """The sorter lost power before its last saves reached the SD card: the file had grown, but
    held only zero bytes there. They were listed as cards without a name or a set."""
    append_rows(path, [row("Card A", "a")])
    with path.open("ab") as f:
        f.write(b"\0" * 173)
    add_card(path, db.get_card("id1"), False, "1", (1.0, "test"))
    assert names(path) == ["Card A", "Card 1"]


def test_a_saved_card_is_on_the_disk_before_the_next_one(path, db, monkeypatch):  # noqa: F811
    synced = []
    monkeypatch.setattr("mtgscanner.collection.os.fsync", lambda fd: synced.append(fd))
    add_card(path, db.get_card("id1"), False, "1", (1.0, "test"))
    assert len(synced) == 1
