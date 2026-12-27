"""Looking after the JSON files in data/ (decks, wishlist, Places, the machine's settings...).

Each of them is read with "can't be read: start from nothing", which is right for showing
a page. But the next save then wrote that nothing, plus the one change, over the file: a
decks.json with one spoiled byte in it became a decks.json with one deck. keep_damaged() is
called just before such a save, and keeps the unreadable file beside the new one.
"""

import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


def write_private(path, data):
    """Save a JSON file that holds a secret (a token, the app's own key). It is written to
    a file of its own beside `path` that only the app can read, from its first byte on, and
    then put in place whole. Written in place and closed to others afterwards, it was open
    to every user of the computer for a moment, and a save cut short left half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.stem + ".", suffix=".tmp")   # (made for its owner only)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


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
