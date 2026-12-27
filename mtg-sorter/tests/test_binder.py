"""The binder view of a set: which cards get a pocket, and which page and pocket each one is.

This is the browser's own code (webui/binder.js), run here through node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

BINDER_JS = Path(__file__).resolve().parent.parent / "webui" / "binder.js"


def binder(tmp_path, code: str):
    """Run some JavaScript with the page's BINDER (as B) and give back what it prints."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    script = tmp_path / "run.js"
    script.write_text("const fs = require('fs');\nglobal.window = {};\n"
                      f"eval(fs.readFileSync({json.dumps(str(BINDER_JS))}, 'utf8'));\n"
                      "const B = window.BINDER;\n"
                      "const card = (number, name, part = 'main', qty = 0) => ({ number: String(number), name, part, qty });\n"
                      "const label = s => s.card ? s.card.number : '(' + s.gap + ')';\n"
                      "const show = x => console.log(JSON.stringify(x));\n" + code)
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# A small new set: six main cards, two more that only come in the starter box, and two of the
# main cards again as borderless versions. The collection has #1, #3, the starter card #7 and
# the borderless #9.
SET = """
const cards = [card(1, 'Kirk', 'main', 2), card(2, 'Spock'), card(3, 'Uhura', 'main', 1), card(4, 'Sulu'), card(5, 'Scotty'),
               card(6, 'Chekov'), card(7, 'Starter Phaser', 'extra', 1), card(8, 'Starter Shuttle', 'extra'),
               card(9, 'Kirk', 'special', 1), card(10, 'Spock', 'special')];
"""


def test_a_set_with_special_versions_offers_its_main_cards_first(tmp_path):
    got = binder(tmp_path, SET + "show(B.scopes(cards));")
    assert got == [{"id": "main", "cards": 6, "owned": 2}, {"id": "extras", "cards": 8, "owned": 3},
                   {"id": "all", "cards": 10, "owned": 4}]


def test_a_set_of_only_main_cards_has_one_view(tmp_path):
    got = binder(tmp_path, "show(B.scopes([card(1, 'A', 'main', 1), card(2, 'B')]));")
    assert got == [{"id": "all", "cards": 2, "owned": 1}]


def test_extras_are_only_offered_when_the_set_has_some(tmp_path):
    got = binder(tmp_path, "show(B.scopes([card(1, 'A'), card(2, 'B'), card(3, 'A', 'special')]).map(s => s.id));")
    assert got == ["main", "all"]


def test_only_the_cards_of_the_view_get_a_pocket(tmp_path):
    got = binder(tmp_path, SET + "show(['main', 'extras', 'all'].map(v => B.slots(cards, v).map(label)));")
    assert got == [["1", "2", "3", "4", "5", "6"], ["1", "2", "3", "4", "5", "6", "7", "8"],
                   ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]]


def test_a_number_the_card_list_lacks_keeps_its_pocket(tmp_path):
    # 3 is not in the card database yet (a card of a new set still to be shown): the binder
    # leaves its pocket empty, so 4 and 5 are already where they will stay.
    got = binder(tmp_path, "show(B.slots([card(1, 'A'), card(2, 'B'), card(4, 'D'), card(5, 'E')], 'all').map(label));")
    assert got == ["1", "2", "(3)", "4", "5"]


def test_the_first_numbers_keep_their_pockets_too(tmp_path):
    got = binder(tmp_path, "show(B.slots([card(3, 'C'), card(4, 'D')], 'all').map(label));")
    assert got == ["(1)", "(2)", "3", "4"]


def test_a_number_that_is_another_version_gets_no_pocket(tmp_path):
    # 3 is a special version: with only the main cards in the binder, 4 follows 2.
    got = binder(tmp_path, "show(B.slots([card(1, 'A'), card(2, 'B'), card(3, 'A', 'special'), card(4, 'D')], 'main').map(label));")
    assert got == ["1", "2", "4"]


def test_a_second_picture_of_a_number_is_not_a_missing_card(tmp_path):
    got = binder(tmp_path, "show(B.slots([card('1a', 'A'), card('1b', 'A'), card('2a', 'B'), card('4', 'D')], 'all').map(label));")
    assert got == ["1a", "1b", "2a", "(3)", "4"]


def test_a_big_jump_in_the_numbers_leaves_no_empty_pockets(tmp_path):
    # Star Trek's last cards are numbered 1701 and up: no thousand empty pockets before them.
    got = binder(tmp_path, "show(B.slots([card(1, 'A'), card(2, 'B'), card(1701, 'Enterprise')], 'all').map(label));")
    assert got == ["1", "2", "1701"]


def test_numbers_that_are_not_numbers_just_follow(tmp_path):
    got = binder(tmp_path, "show(B.slots([card(1, 'A'), card('P7', 'Promo'), card('★', 'Star')], 'all').map(label));")
    assert got == ["1", "P7", "★"]


def test_the_page_and_pocket_of_a_place_in_the_binder(tmp_path):
    got = binder(tmp_path, """
      const say = (i, per) => { const s = B.spot(i, per); return [s.page, s.pocket, s.where]; };
      show({ first: say(0, 9), middle: say(4, 9), last: say(8, 9), next: say(9, 9), card37: say(36, 9),
             four: say(3, 4), twelve: say(13, 12), sixteen: say(21, 16) });""")
    assert got == {"first": [1, 1, "top row, left"], "middle": [1, 5, "middle row, middle"],
                   "last": [1, 9, "bottom row, right"], "next": [2, 1, "top row, left"],
                   "card37": [5, 1, "top row, left"], "four": [1, 4, "bottom row, right"],
                   "twelve": [2, 2, "top row, 2nd from the left"], "sixteen": [2, 6, "second row, 2nd from the left"]}


def test_a_page_size_the_binder_does_not_know_is_nine(tmp_path):
    got = binder(tmp_path, "show([B.grid(9), B.grid(12), B.grid(4), B.grid(16), B.grid(7), B.grid('x')]);")
    assert got == [{"per": 9, "cols": 3, "rows": 3}, {"per": 12, "cols": 4, "rows": 3}, {"per": 4, "cols": 2, "rows": 2},
                   {"per": 16, "cols": 4, "rows": 4}, {"per": 9, "cols": 3, "rows": 3}, {"per": 9, "cols": 3, "rows": 3}]


def test_pages_count_their_cards_and_the_ones_you_have(tmp_path):
    got = binder(tmp_path, """
      const cards = []; for (let n = 1; n <= 21; n++) if (n !== 12) cards.push(card(n, 'Card ' + n, 'main', n <= 10 ? 1 : 0));
      show(B.pages(B.slots(cards, 'all'), 9).map(p => [p.page, p.from, p.to, p.cards, p.owned, p.slots.length]));""")
    # 21 pockets (number 12 keeps an empty one): 9 + 9 + 3. The empty pocket is not a card to find.
    assert got == [[1, "1", "9", 9, 9, 9], [2, "10", "18", 8, 1, 9], [3, "19", "21", 3, 0, 3]]


def test_finding_a_card_by_its_number(tmp_path):
    got = binder(tmp_path, SET + """
      const slots = B.slots(cards, 'main');
      show(['3', '#3', '003', ' 3 '].map(q => B.find(cards, slots, q).map(f => [f.card.name, f.index])));""")
    assert got == [[["Uhura", 2]]] * 4


def test_finding_a_card_by_part_of_its_name(tmp_path):
    got = binder(tmp_path, SET + "show(B.find(cards, B.slots(cards, 'main'), 'sCo').map(f => [f.card.number, f.index]));")
    assert got == [["5", 4]]


def test_a_special_version_points_at_the_pocket_of_its_main_card(tmp_path):
    # 9 is the borderless Kirk: in a binder of the main cards it has no pocket of its own, card 1 has.
    got = binder(tmp_path, SET + """
      const f = B.find(cards, B.slots(cards, 'main'), '9')[0];
      show([f.card.number, f.index, f.twin.number]);""")
    assert got == ["9", 0, "1"]


def test_a_name_is_found_once_in_the_binder_not_once_a_version(tmp_path):
    got = binder(tmp_path, SET + "show(B.find(cards, B.slots(cards, 'main'), 'kirk').map(f => [f.card.number, f.index]));")
    assert got == [["1", 0]]


def test_a_card_with_no_pocket_in_this_view_says_so(tmp_path):
    got = binder(tmp_path, SET + "show(B.find(cards, B.slots(cards, 'main'), 'starter ph').map(f => [f.card.number, f.index, f.twin || null]));")
    assert got == [["7", -1, None]]


def test_nothing_typed_or_nothing_found_is_an_empty_answer(tmp_path):
    got = binder(tmp_path, SET + "const s = B.slots(cards, 'all'); show([B.find(cards, s, ''), B.find(cards, s, 'zzz'), B.find(cards, s, '77')]);")
    assert got == [[], [], []]


def test_a_missing_card_you_have_in_another_version_is_pointed_out(tmp_path):
    # Card 2 (Spock) is missing and so is its borderless version; card 1 is owned; the collection
    # has no plain copy of card 4... but does have its showcase version, which could fill the pocket.
    got = binder(tmp_path, """
      const cards = [card(1, 'Kirk', 'main', 1), card(2, 'Spock'), card(4, 'Sulu'), card(9, 'Spock', 'special'),
                     card(11, 'Sulu', 'special', 2), card(12, 'Sulu', 'special', 1)];
      const other = B.others(cards);
      show([1, 2, 4].map(n => (other(cards.find(c => c.number == n)) || []).map(c => c.number)));""")
    assert got == [[], [], ["11", "12"]]


# ---------- a card just scanned: where does it go? (the Scan page) ----------

def test_a_scanned_card_is_told_its_page_and_pocket(tmp_path):
    got = binder(tmp_path, SET + "show(B.place(cards, '5', { scope: 'main', per: 4 }));")
    assert got == {"page": 2, "pocket": 1, "row": 1, "col": 1, "where": "top row, left"}


def test_a_scanned_special_version_is_sent_to_its_main_cards_pocket(tmp_path):
    got = binder(tmp_path, SET + "show(B.place(cards, '10', { scope: 'main', per: 9 }));")
    assert (got["page"], got["pocket"], got["twin"]) == (1, 2, "2")


def test_a_scanned_card_the_chosen_view_leaves_out_has_no_pocket(tmp_path):
    got = binder(tmp_path, SET + "show(['main', 'extras'].map(scope => B.place(cards, '8', { scope, per: 9 })));")
    assert got[0] == {"page": 0}
    assert (got[1]["page"], got[1]["pocket"]) == (1, 8)


def test_a_number_the_set_does_not_have_gives_no_place(tmp_path):
    assert binder(tmp_path, SET + "show(B.place(cards, '99', {}));") is None


def test_the_place_uses_the_view_the_sets_page_would_open(tmp_path):
    got = binder(tmp_path, SET + """
        const plain = [card(1, 'A'), card(2, 'B')], twice = [card(1, 'A'), card(2, 'A', 'special')];
        show([B.view(cards), B.view(cards, 'all'), B.view(plain, 'main'), B.view(twice, 'extras')]);""")
    assert got == ["main", "all", "all", "main"]
