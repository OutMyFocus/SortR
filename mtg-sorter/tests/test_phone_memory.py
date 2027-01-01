"""A phone closes a page that asks for too much memory, and iOS then says "A problem repeatedly
occurred". What costs the most is drawing: every blurred part is a layer of its own, and a long
list of card pictures is drawn whole unless the page says otherwise."""
import re

from app import WEB

# The parts that may blur what's behind them: a page shows one or two of each, never one a card.
BLURRED = {".top", ".cam-btn", ".camera-status", ".cam-pick", ".modal", ".more-scrim", ".cmdk-scrim", ".tab-bar", ".cam-resume",
           ".others-scanning", ".line-chart .empty p", ".select-bar"}


def rules(name):
    css = re.sub(r"/\*.*?\*/", "", (WEB / name).read_text(encoding="utf-8"), flags=re.S)
    return [(" ".join(m[1].split()), m[2]) for m in re.finditer(r"([^{};]+)\{([^{}]*)\}", css)]


def test_nothing_that_repeats_down_a_page_blurs_whats_behind_it():
    for path in sorted(WEB.glob("*.css")):
        blurred = {s for s, body in rules(path.name) if "backdrop-filter" in body}
        assert blurred <= BLURRED | {".lock-box"}, f"{path.name}: {sorted(blurred - BLURRED)}"


def test_card_pictures_out_of_sight_arent_drawn():
    assert any(s == ".tile" and "content-visibility: auto" in body for s, body in rules("collection.css"))


def test_only_the_first_panels_of_a_list_ease_in():
    assert any(".panel:nth-child(n+9)" in s and "animation: none" in body for s, body in rules("style.css"))


def test_a_collection_still_loading_doesnt_look_empty():
    """On a slow signal the pages said 0 cards, $0.00 until the real numbers came."""
    for page, ids in (("collection.html", ("tCards", "tValue", "tTop", "tSets")), ("home.html", ("kCards", "kValue", "kSets"))):
        html = (WEB / page).read_text(encoding="utf-8")
        assert all(f'id="{i}">–<' in html for i in ids)
