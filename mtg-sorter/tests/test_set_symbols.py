"""Set symbols: the name of the picture Scryfall keeps for a set's symbol.

Most sets keep it under their own code. A token or promo set uses its main set's, and a few
hundred older or special sets use another one (Secret Lair's is a star). The page's own code
(webui/setsym.js) is run here through node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SETSYM_JS = Path(__file__).resolve().parent.parent / "webui" / "setsym.js"


def symbols(tmp_path, codes: list[str]) -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed here")
    script = tmp_path / "run.js"
    script.write_text("const fs = require('fs');\nglobal.window = {};\n"
                      f"eval(fs.readFileSync({json.dumps(str(SETSYM_JS))}, 'utf8'));\n"
                      f"console.log(JSON.stringify({json.dumps(codes)}.map(c => window.SETSYM.name(c))));\n")
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_set_keeps_its_symbol_under_its_own_code(tmp_path):
    assert symbols(tmp_path, ["TRK", "dmu", "M21"]) == ["trk", "dmu", "m21"]


def test_token_and_promo_sets_use_their_main_sets_symbol(tmp_path):
    assert symbols(tmp_path, ["TTRK", "PDMU", "SMID"]) == ["trk", "dmu", "mid"]


def test_sets_whose_symbol_has_another_name(tmp_path):
    # Secret Lair's star, an oversized set's main set, the first duel deck, The List.
    assert symbols(tmp_path, ["SLD", "OARC", "EVG", "PLST"]) == ["star", "arc", "dd1", "planeswalker"]


def test_a_set_scryfall_has_no_symbol_for_asks_for_none(tmp_path):
    # World Championship decks only have Scryfall's blank stand-in: better no symbol than that.
    assert symbols(tmp_path, ["WC99"]) == [""]


def test_a_code_that_could_not_be_a_set_asks_for_nothing(tmp_path):
    assert symbols(tmp_path, ["", "a", "bad code", "x'); }", None]) == ["", "", "", "", ""]


def test_a_set_newer_than_the_list_is_tried_under_its_own_code(tmp_path):
    assert symbols(tmp_path, ["ZZ9", "TZZ9"]) == ["zz9", "zz9"]
