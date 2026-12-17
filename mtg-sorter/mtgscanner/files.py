"""Looking after the JSON files in data/ (decks, wishlist, Places, the machine's settings...).

Each of them is read with "can't be read: start from nothing", which is right for showing
a page. But the next save then wrote that nothing, plus the one change, over the file: a
decks.json with one spoiled byte in it became a decks.json with one deck. keep_damaged() is
called just before such a save, and keeps the unreadable file beside the new one.
"""

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


def keep_damaged(path) -> bool:
    """About to save over `path`. If what's there now can't be read as JSON, copy it to
    <name>.bad first (replacing an older .bad), so what was in it can still be got out by
    hand. True when a copy was kept. Never raises."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return False        # nothing there yet
    if not raw.strip():
        return False        # empty: nothing to keep
    try:
        json.loads(raw)
        return False        # fine: an ordinary save
    except ValueError:      # not JSON, or not even text
        pass
    bad = path.with_name(path.name + ".bad")
    try:
        bad.write_bytes(raw)
    except OSError:
        return False
    log.warning("%s couldn't be read, so it starts again from what is saved now. "
                "The file as it was is kept as %s", path, bad.name)
    return True
