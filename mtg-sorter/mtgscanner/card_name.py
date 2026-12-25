"""Reading a card by its name, the way a person does, when its art can't be matched.

The fingerprint reads a card by its whole face. Seen on the sorter (2026-12-15): a foil
whose shine covers the art, an extended-art or showcase printing and a card under a streak
of glare all lay clear in the picture with their name easy to read, and went into the
unread bin. The name line is black letters on a pale bar on nearly every card, and it is
read here by RapidOCR (text_reader.py), or by Tesseract where that isn't installed
(collector_line.py: with neither, nothing here reads anything).

A name alone is not taken: a misread name would save the wrong card, which is worse than
an unread one. What was read has to be (nearly) the whole name of a card, and the card in
a short name has to be read letter for letter (SHORT_NAME). The picture must also not be
far from every printing of that name (NAME_MAX_DISTANCE: a loose check, a shiny foil is far
from its own stock picture too). The printing is the one of that name the picture is
closest to, or the one its small print names; the save is marked for the Check scans page.
"""

import difflib
import logging
import re
import subprocess
import time
from dataclasses import dataclass

import cv2
import numpy as np

from . import collector_line, config, embedder, text_reader
from .database import Card
from .vision import fingerprint, warp_card

log = logging.getLogger(__name__)

# Where the name stands on the flattened card (collector_line.flatten, with its margin):
# tried a little higher and lower too, the outline is often a few percent off.
BANDS = ((0.07, 0.065, 0.80, 0.135), (0.07, 0.05, 0.80, 0.12), (0.07, 0.08, 0.80, 0.15))
MIN_LETTERS = 5          # shorter names are too easily a misread of something else
NEAR = 0.88              # how much of the name must be read right
SHORT_NAME = 8           # names with fewer letters than this: every letter
PLAIN_LEAD = 8           # a regular printing this close to the closest promo is taken instead
LINE_SECONDS = 3.0       # for the small print of a card read by its name: it settles the printing
EXACT = 0.97


@dataclass
class NameRead:
    card: Card
    corners: np.ndarray
    text: str            # what was read
    likeness: float      # 1.0: letter for letter
    distance: int | None # how far the picture is from the printing taken


def _key(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def name_keys(matcher) -> dict:
    """{letters of a name: the name} for every card (each face of a two-faced card), kept
    on the matcher."""
    keys = getattr(matcher, "_name_keys", None)
    if keys is not None:
        return keys
    keys = {}
    try:
        if callable(getattr(matcher, "names", None)):
            rows = matcher.names()      # a pile's matcher (database.SetView) lists its sets' names only
        else:
            with matcher._lock:
                rows = [r[0] for r in matcher.conn.execute("SELECT DISTINCT name FROM cards")]
    except Exception:
        log.exception("Couldn't list the card names")
        rows = []
    for name in rows:
        for face in str(name).split(" // "):
            k = _key(face)
            if len(k) >= MIN_LETTERS:
                keys.setdefault(k, name)
    by_length = {}
    for k in keys:
        by_length.setdefault(len(k), []).append(k)
    matcher._name_keys, matcher._name_lengths = keys, by_length
    return keys


def lookup(matcher, text: str) -> tuple[str | None, float]:
    """(the card name this text is, how alike) or (None, 0). With a pile's matcher
    (database.SetView) the pile's names come first: among a few hundred names a line read
    with a letter wrong is still one card's. A name the pile doesn't have is then looked up
    among every card (a card of another set that got into the pile)."""
    found = _lookup(matcher, text)
    wider = getattr(matcher, "base", None)
    if found[0] is None and wider is not None:
        return _lookup(wider, text)
    return found


def _lookup(matcher, text: str) -> tuple[str | None, float]:
    keys = name_keys(matcher)
    k = _key(text)
    if len(k) < MIN_LETTERS:
        return None, 0.0
    if k in keys:
        return keys[k], 1.0
    lengths = getattr(matcher, "_name_lengths", {})
    pool = [c for n in range(len(k) - 2, len(k) + 3) for c in lengths.get(n, ())]
    close = difflib.get_close_matches(k, pool, n=2, cutoff=NEAR)
    if not close:
        return None, 0.0
    first = difflib.SequenceMatcher(None, k, close[0]).ratio()
    if len(close) > 1 and keys[close[1]] != keys[close[0]]:
        # two different cards nearly as close: the text doesn't say which
        if first - difflib.SequenceMatcher(None, k, close[1]).ratio() < 0.04:
            return None, 0.0
    if len(close[0]) < SHORT_NAME:
        return None, 0.0
    return keys[close[0]], first


def typed(matcher, text: str) -> str | None:
    """The card name someone typed for a card the camera couldn't read: the name itself
    whatever its capitals and punctuation, else the one name clearly closest to it (a
    typo, a missing word). None when no name, or more than one, is that close. With a
    pile's matcher the pile's names are tried first, then every card's."""
    found = _typed(matcher, text)
    wider = getattr(matcher, "base", None)
    if found is None and wider is not None:
        return _typed(wider, text)
    return found


def _typed(matcher, text: str) -> str | None:
    keys = name_keys(matcher)
    k = _key(str(text or ""))
    if len(k) < 2:
        return None
    try:      # the exact name first (the keys are letters only, and leave short names out)
        exact = matcher.printings(str(text).strip())
        if exact:
            return exact[0].name
    except Exception:
        pass
    if k in keys:
        return keys[k]
    close = difflib.get_close_matches(k, list(keys), n=2, cutoff=0.8)
    if not close:
        starts = sorted({keys[c] for c in keys if c.startswith(k)})
        return starts[0] if len(starts) == 1 else None
    if len(close) > 1 and keys[close[1]] != keys[close[0]]:
        first, second = (difflib.SequenceMatcher(None, k, c).ratio() for c in close)
        if first - second < 0.04:
            return None
    return keys[close[0]]


def typed_printing(matcher, frame, quads, name: str) -> tuple[Card | None, object]:
    """Which printing of a typed name lies in the picture: the closest one over the
    outlines given (card, its outline). With no picture or outline, a regular printing."""
    best = None
    for corners in quads or []:
        card, far = (None, None) if frame is None else _printing(matcher, frame, corners, name)
        if card is not None and (best is None or far < best[1]):
            best = (card, far, corners)
    if best is not None:
        return best[0], best[2]
    try:
        same = matcher.printings(name)
    except Exception:
        same = []
    plain = [c for c in same if _plain_printing(c)]
    return ((plain or same)[-1] if same else None), None


def _inks(flat, band):
    """The name bar as black on white, both for dark letters and for light ones."""
    x0, y0, x1, y1 = band
    h, w = flat.shape[:2]
    box = flat[int(h * y0):int(h * y1), int(w * x0):int(w * x1)]
    grey = cv2.cvtColor(box, cv2.COLOR_BGR2GRAY) if box.ndim == 3 else box
    grey = cv2.resize(grey, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    even = grey.astype(np.float32) - cv2.GaussianBlur(grey, (0, 0), 40).astype(np.float32)
    even = cv2.normalize(even, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    for picture in (even, 255 - even):
        yield cv2.threshold(picture, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]


def _ocr(black) -> str:
    padded = cv2.copyMakeBorder(black, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", padded)
    if not ok:
        return ""
    try:
        out = subprocess.run([collector_line._program[0], "stdin", "stdout", "--psm", "7"],
                             input=png.tobytes(), capture_output=True, timeout=collector_line.OCR_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.decode("utf-8", "replace").strip()


def _lines(flat, band):
    """The name bar ready for reading: as it is for RapidOCR, black on white for Tesseract."""
    if text_reader.available():
        x0, y0, x1, y1 = band
        h, w = flat.shape[:2]
        yield flat[int(h * y0):int(h * y1), int(w * x0):int(w * x1)]
    else:
        yield from _inks(flat, band)


def _read(picture) -> str:
    if text_reader.available():
        return text_reader.read_line(picture)[0]
    return _ocr(picture)


def read_name(matcher, frame, corners, until: float, tried: list | None = None) -> tuple[str | None, float, str, bool]:
    """(card name, how alike, text, head down?) read off the card with these corners,
    either way up."""
    best = (None, 0.0, "", False)
    for flip in (False, True):
        try:
            flat = collector_line.flatten(frame, corners, flip)
        except cv2.error:
            return best
        for band in BANDS:
            for black in _lines(flat, band):
                if time.monotonic() > until:
                    return best
                text = _read(black)
                if tried is not None and len(_key(text)) >= 3 and len(tried) < 12:
                    tried.append(text[:40])
                name, alike = lookup(matcher, text)
                if name is not None and alike > best[1]:
                    best = (name, alike, text, flip)
                if best[1] >= EXACT:
                    return best
    return best


def agrees(matcher, frame, corners, name: str, seconds: float = 1.5) -> bool:
    """Whether the name read off the card with these corners is this card's (either face)."""
    if frame is None or not (text_reader.available() or collector_line.available()):
        return False
    read, alike, _, _ = read_name(matcher, frame, np.asarray(corners, np.float32), time.monotonic() + seconds)
    return read is not None and _key(read) == _key(name)


def _printing(matcher, frame, corners, name: str) -> tuple[Card | None, int | None]:
    """The printing of this name the picture is closest to, and how far it is."""
    try:
        same = matcher.printings(name)
    except Exception:
        return None, None
    if not same:
        return None, None
    net = embedder.get()
    if net is not None:
        found = _printing_by_network(net, frame, corners, same)
        if found is not None:
            return found
    try:
        flat = warp_card(frame, np.asarray(corners, np.float32))
        prints = [fingerprint(flat), fingerprint(cv2.rotate(flat, cv2.ROTATE_180))]
    except Exception:
        log.exception("Couldn't fingerprint a card read by its name")
        return None, None
    scored = []
    for card in same:
        near = [d for d in (matcher.distance_to(card.id, fp) for fp in prints) if d is not None]
        if near:
            scored.append((min(near), card))
    if not scored:
        return None, None
    far, best = min(scored, key=lambda s: s[0])
    if not _plain_printing(best):
        # A promo or a special printing barely ahead of a regular one: the picture can't
        # tell them apart that finely, and the card out of a pack is the regular one far
        # more often (an Island was saved as a judge promo, 2026-12-15).
        plain = [s for s in scored if _plain_printing(s[1]) and s[0] - far <= PLAIN_LEAD]
        if plain:
            far, best = min(plain, key=lambda s: s[0])
    return best, far


def _printing_by_network(net, frame, corners, same: list[Card]):
    """The printing of the name the recognizer network finds the picture most like, on the
    fingerprint's scale (0 for alike, NAME_MAX_DISTANCE + 1 when the picture isn't even a
    little like any of them: a misread name). None: the network knows none of them, or not the one this may be."""
    try:
        flat = warp_card(frame, np.asarray(corners, np.float32))
        vectors = [net.vector(flat), net.vector(cv2.rotate(flat, cv2.ROTATE_180))]
    except Exception:
        log.exception("The recognizer network couldn't look at a card read by its name")
        return None
    rows = {card_id: i for i, card_id in enumerate(net.ids)}
    scored = [(max(float(net.vectors[rows[c.id]] @ v) for v in vectors), c) for c in same if c.id in rows]
    if not scored:
        return None
    likeness, best = max(scored, key=lambda s: s[0])
    if not _plain_printing(best):
        plain = [s for s in scored if _plain_printing(s[1]) and likeness - s[0] <= config.EMBED_PRINTING_WINDOW]
        if plain:
            likeness, best = max(plain, key=lambda s: s[0])
    if likeness >= config.EMBED_NAME_LEAST:
        return best, 0
    if len(scored) < len(same):
        # Unlike every printing the network has a row for, but it has none for some of them
        # (a reprint in a set newer than its catalog, not added yet): the card may well be
        # one of those. The fingerprint, which knows them all, decides. Seen 2026-12-24:
        # "Unsummon" read right four times off a November reprint and refused each time.
        return None
    return best, int(getattr(config, "NAME_MAX_DISTANCE", 125)) + 1


def _plain_printing(card: Card) -> bool:
    return len(card.set_code) == 3 and str(card.collector_number).isdigit()


def read(matcher, frame, quads, seconds: float = 6.0, tried: list | None = None) -> NameRead | None:
    """The card lying in one of these outlines, by its name. None: no name could be read
    for sure, or the picture doesn't look like a card of that name. `tried`: a list that
    gets what was read on the way, for the run's record."""
    if frame is None or not (text_reader.available() or collector_line.available()):
        return None
    until = time.monotonic() + seconds
    limit = int(getattr(config, "NAME_MAX_DISTANCE", 125))
    for corners in quads:
        if time.monotonic() > until:
            break
        corners = np.asarray(corners, np.float32)
        name, alike, text, flip = read_name(matcher, frame, corners, until, tried)
        if name is None:
            continue
        card, far = _printing(matcher, frame, corners, name)
        if card is None or far is None or far > limit:
            log.info("Read the name %r (%s) but the picture is %s from it: not taken", name, text, far)
            if tried is not None:
                tried.append(f"{name}: picture too far ({far})")
            continue
        try:
            line = collector_line.read(frame, corners, flip, LINE_SECONDS)
            if line is not None and line.read:
                from .card_details import printing_named
                card = printing_named(matcher, card, line) or card
        except Exception:
            log.exception("Reading the small print of a card read by its name failed")
        log.info("Read by its name: %s (%s %s), read %r", card.name, card.set_code, card.collector_number, text)
        return NameRead(card, corners, text, alike, far)
    return None
