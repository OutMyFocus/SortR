"""The sets of a pile: "this pile holds only Bloomburrow and Duskmourn".

Chosen on the Scan page (POST /api/settings {"sets": [...]}) and kept on the scanner. The
pile's cards are then read as those sets' printings (database.SetView and
recognize.identify_outlines' pile): among a few hundred cards a dim or glaring picture
still has one clear answer, the printing is the pile's, and a look is quicker. A card of
another set that got into the pile is still read, and marked; a sort run drops it into
the bin chosen for those (the unread bin unless one is picked).

Store sorting machines ask for the sets of a pile for the same reason. In one study of
another card game, limiting a matcher to the cards on a list took it from 85 % to 96 %
right first time on real photos.
"""

from . import sort_rules

MAX_SETS = 60


def clean_sets(raw) -> tuple[str, ...] | None:
    """The sets as a page or the server sends them (a list of set codes, or nothing for
    any card): lower case, each once, in the order given. None when they are malformed."""
    if raw is None or raw == "":
        return ()
    if not isinstance(raw, (list, tuple)) or len(raw) > MAX_SETS:
        return None
    out = []
    for code in raw:
        if not isinstance(code, str) or not 2 <= len(code.strip()) <= 8 or not code.strip().isalnum():
            return None
        if code.strip().lower() not in out:
            out.append(code.strip().lower())
    return tuple(out)


def clean_bin(raw) -> int | None:
    """The bin for other sets' cards: one of the sorter's bins, or None for the unread bin."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if raw in sort_rules.BINS and raw > 0 else None
