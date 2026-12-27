"""The Scan page's line that says which binder page and pocket a scanned card goes in.

The browser's own code (webui/pocket.js with webui/binder.js), run through node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEBUI = Path(__file__).resolve().parent.parent / "webui"
SETUP = """
const fs = require('fs');
global.window = {};
let saved = null, asked = [], drawn = 0, answers = true;
global.localStorage = { getItem: () => saved };
const names = ['Kirk', 'Spock', 'Uhura', 'Sulu', 'Scotty'];
const TRK = names.map((name, i) => ({ number: String(i + 1), name, part: 'main', qty: 0 }))
  .concat([{ number: '6', name: 'Spock', part: 'special', qty: 0 }, { number: '7', name: 'Phaser', part: 'extra', qty: 0 }]);
global.fetch = async path => { asked.push(path); return { ok: answers, json: async () => ({ set: 'TRK', cards: TRK }) }; };
const scan = (number, set = 'TRK') => ({ set, number: String(number) });
const settle = () => new Promise(r => setTimeout(r, 20));
const show = x => console.log(JSON.stringify(x));
"""


def pocket(tmp_path, code: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    load = "".join(f"eval(fs.readFileSync({json.dumps(str(WEBUI / f))}, 'utf8'));\n" for f in ("binder.js", "pocket.js"))
    script = tmp_path / "run.js"
    script.write_text(SETUP + load + "const P = window.POCKET; P.changed = () => drawn++;\n(async () => {\n" + code + "\n})();")
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_line_comes_once_the_set_is_loaded_and_the_set_is_asked_for_once(tmp_path):
    got = pocket(tmp_path, """
      const before = P.line(scan(5)); P.line(scan(4)); await settle();
      show([before, P.line(scan(5)), P.short(scan(5)), asked, drawn]);""")
    assert got == ["", "Binder: page 1, pocket 5 (middle row, middle)", "page 1, pocket 5", ["/api/sets/TRK"], 1]


def test_a_special_version_names_the_main_card_whose_pocket_it_is(tmp_path):
    got = pocket(tmp_path, "P.line(scan(6)); await settle(); show([P.line(scan(6)), P.short(scan(6))]);")
    assert got == ["Binder: a version of #2, page 1, pocket 2 (top row, middle)", "page 1, pocket 2"]


def test_a_card_outside_the_chosen_view_says_it_has_no_pocket(tmp_path):
    got = pocket(tmp_path, "P.line(scan(7)); await settle(); show([P.line(scan(7)), P.short(scan(7))]);")
    assert got == ["Binder: no pocket, it isn't one of the main cards", ""]


def test_the_pockets_a_page_chosen_on_the_sets_page_count_at_once(tmp_path):
    got = pocket(tmp_path, """
      P.line(scan(5)); await settle();
      saved = JSON.stringify({ view: 'binder', scope: 'main', per: 4 });
      show(P.line(scan(5)));""")
    assert got == "Binder: page 2, pocket 1 (top row, left)"


def test_an_unknown_number_or_no_card_shows_nothing(tmp_path):
    got = pocket(tmp_path, "P.line(scan(99)); await settle(); show([P.line(scan(99)), P.line(null), P.line({ name: 'x' }), P.short(null)]);")
    assert got == ["", "", "", ""]


def test_a_set_that_cannot_be_loaded_is_not_asked_for_over_and_over(tmp_path):
    got = pocket(tmp_path, "answers = false; P.line(scan(5)); await settle(); P.line(scan(5)); await settle(); show([P.line(scan(5)), asked.length, drawn]);")
    assert got == ["", 1, 0]
