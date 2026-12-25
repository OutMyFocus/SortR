"""Reading the small print at the bottom left of a card: its collector number, its set code
and the mark between the set code and the language, which is a star on a foil card and a
dot on a regular one (every card printed since 2014 has this line):

    R 0355                 016/361 U
    FRA • EN  Artist       CLB ★ EN  Artist

The fingerprint tells cards apart by their art, and that is not enough for three things
seen on the sorter (2026-12-15): two showcase cards of one set read as each other, a card
read as its prerelease promo, and foils priced as regular cards. The line settles all
three, as it does for a person.

The letters are read by Tesseract (the `tesseract` program; without it nothing here reads
anything and the scanner goes by the art alone, as before). The mark is told apart by its
size next to the letters.
"""

import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np

# The card, flattened this big for reading: its small print is then about 20 px tall.
READ_W, READ_H = 1000, 1396
# The outline found for a card is often a few percent off (it stops at the frame inside the
# black border, or takes in a strip of the bed), so the card is flattened with a margin
# around it and the lines are looked for in a band, not at one exact height.
MARGIN = 0.04
BANDS = ((0.03, 0.905, 0.46, 0.975), (0.03, 0.875, 0.46, 0.945), (0.03, 0.935, 0.46, 1.0))
ZOOM = 3
LANGUAGES = ("EN", "FR", "DE", "ES", "IT", "PT", "JA", "JP", "KO", "KR", "RU", "ZHS", "ZHT", "CS", "CT", "PH")
# A star is nearly as tall as the letters beside it, a dot under half as tall.
STAR_HEIGHT = 0.55
OCR_SECONDS = 4.0

_NUMBER = re.compile(r"(?<![0-9])([0-9]{1,4})(?:\s*/\s*[0-9]{2,4})?(?![0-9])")
_SET = re.compile(r"\b([A-Z0-9]{3,5})\s*\S{0,2}\s*(" + "|".join(LANGUAGES) + r")\b")
_program: list = []
# Strips are read side by side, one processor core each: one after another, a card whose small
# print can't be read held the sorter 4-5 s (2026-12-25). Three of the Pi's four cores.
_pool = ThreadPoolExecutor(3, thread_name_prefix="small-print")
_ONE_CORE = {**os.environ, "OMP_THREAD_LIMIT": "1"}


@dataclass
class Line:
    number: str | None = None      # the collector number without leading zeros ("355")
    set_code: str | None = None    # lowercase, as the database has it ("fra")
    foil: bool | None = None       # star (True), dot (False), or the mark wasn't found
    text: str = ""

    @property
    def read(self) -> bool:
        return self.number is not None and self.set_code is not None


def available() -> bool:
    if not _program:
        _program.append(shutil.which("tesseract"))
    return bool(_program[0])


def flatten(frame, corners, flip: bool = False):
    """The card in the picture as a flat READ_W x READ_H image (`flip`: it lies head down)."""
    quad = np.asarray(corners, np.float32)
    quad = quad.mean(axis=0) + (quad - quad.mean(axis=0)) * (1 + 2 * MARGIN)
    tl, tr, br, bl = quad
    if np.linalg.norm(tr - tl) > np.linalg.norm(bl - tl):     # lying sideways
        quad = np.array([bl, tl, tr, br], np.float32)
    to = np.array([[0, 0], [READ_W - 1, 0], [READ_W - 1, READ_H - 1], [0, READ_H - 1]], np.float32)
    flat = cv2.warpPerspective(frame, cv2.getPerspectiveTransform(quad, to), (READ_W, READ_H), flags=cv2.INTER_CUBIC)
    return cv2.rotate(flat, cv2.ROTATE_180) if flip else flat


def ink(flat, band=BANDS[0]):
    """The two lines of small print as black on white, three times enlarged. Light letters on
    the card's dark border, whatever glare or foil shine lies over them: the slow changes
    in brightness are taken out before the letters are cut from the background."""
    x0, y0, x1, y1 = band
    box = flat[int(READ_H * y0):int(READ_H * y1), int(READ_W * x0):int(READ_W * x1)]
    grey = cv2.cvtColor(box, cv2.COLOR_BGR2GRAY) if box.ndim == 3 else box
    grey = cv2.resize(grey, None, fx=ZOOM, fy=ZOOM, interpolation=cv2.INTER_CUBIC)
    even = grey.astype(np.float32) - cv2.GaussianBlur(grey, (0, 0), 25).astype(np.float32)
    even = cv2.normalize(even, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    _, black = cv2.threshold(255 - even, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return black


def _ocr(black) -> str:
    padded = cv2.copyMakeBorder(black, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", padded)
    if not ok:
        return ""
    try:
        out = subprocess.run(
            [_program[0], "stdin", "stdout", "--psm", "6", "-c",
             "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 /*+.-"],
            input=png.tobytes(), capture_output=True, timeout=OCR_SECONDS, env=_ONE_CORE)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.decode("utf-8", "replace")


def parse(text: str) -> tuple[str | None, str | None]:
    """(collector number, set code) from what was read, or None for what isn't there."""
    number = set_code = None
    rows = [r.strip() for r in text.upper().splitlines() if r.strip()]
    for i, row in enumerate(rows):
        hit = _SET.search(row)
        if not hit:
            continue
        set_code = hit.group(1).lower()
        # the number is on the row above (or, on some cards, at the start of this one)
        for other in ([rows[i - 1]] if i else []) + [row[:hit.start()]]:
            found = _NUMBER.search(other)
            if found:
                number = found.group(1).lstrip("0") or "0"
                break
        if number:
            break
    return number, set_code


def mark(black) -> bool | None:
    """The mark after the set code on the second line: True for a star, False for a dot.
    It is the first thing on that line, after the set code's first letters, that is lower
    than a letter and stands clear of its neighbours."""
    n, _, stats, _ = cv2.connectedComponentsWithStats(255 - black, connectivity=8)
    h_img = black.shape[0]
    blobs = [tuple(int(v) for v in stats[i][:5]) for i in range(1, n)]
    # letters of the small print: not specks, not the frame's edge or the holo stamp
    letters = [b for b in blobs if 0.10 * h_img <= b[3] <= 0.30 * h_img and b[2] <= 0.30 * h_img]
    if len(letters) < 6:
        return None
    cap = float(np.median([b[3] for b in letters]))
    lowest = max(b[1] + b[3] for b in letters)
    # the second line: everything standing on the lowest letters' line, the mark included
    row = sorted((b for b in blobs if lowest - 1.25 * cap <= b[1] and b[1] + b[3] <= lowest + 0.25 * cap
                  and b[3] >= 0.2 * cap and b[2] <= 1.3 * cap), key=lambda b: b[0])
    for i in range(2, min(len(row) - 1, 6)):
        left, b, right = row[i - 1], row[i], row[i + 1]
        clear = min(b[0] - (left[0] + left[2]), right[0] - (b[0] + b[2])) >= 0.12 * cap
        if clear and b[3] <= 0.9 * cap and b[2] <= 1.1 * cap:
            return b[3] / cap >= STAR_HEIGHT
    return None


def read(frame, corners, flip: bool | None = None, seconds: float = 1.5) -> Line | None:
    """The line of the card with these corners in the picture. `flip`: whether the card
    lies head down, when that is known (else both ways are tried). Gives up after
    `seconds`. None when it can't be read (no Tesseract, a card from before 2014, glare)."""
    if not available():
        return None
    best = None
    until = time.monotonic() + seconds
    try:
        flats = [flatten(frame, corners, way) for way in ((False, True) if flip is None else (flip,))]
    except cv2.error:
        return None
    def strip(band, flat):
        black = ink(flat, band)
        return black, _ocr(black)

    # The likeliest place alone first: most cards read there. The others side by side.
    for bands in (BANDS[:1], BANDS[1:]):
        if best is not None and time.monotonic() > until:
            break
        jobs = [_pool.submit(strip, band, flat) for band in bands for flat in flats]
        for job in jobs:
            if best is not None and time.monotonic() > until and not job.done():
                job.cancel()
                continue
            black, text = job.result()
            number, set_code = parse(text)
            line = Line(number, set_code, None, text.strip())
            if line.read:
                line.foil = mark(black)
                for other in jobs:
                    other.cancel()      # the strips not begun yet aren't needed
                return line
            if best is None or (set_code and not best.set_code):
                best = line
    return best if best is not None and (best.number or best.set_code) else None


# Cards from before 2014 have no set code in their small print, only "85/249" at the
# bottom, often in the middle or on the right after the copyright: the whole width is read.
WIDE_BANDS = ((0.03, 0.905, 0.97, 0.975), (0.03, 0.875, 0.97, 0.945), (0.03, 0.935, 0.97, 1.0))
_SLASHED = re.compile(r"(?<![0-9])([0-9]{1,4})\s*/\s*([0-9]{2,4})(?![0-9])")
_RUN = re.compile(r"(?<![0-9])([0-9]{3,8})(?![0-9])")


def numbers(text: str) -> set[str]:
    """Collector numbers the small print may show, from what was read: "85/249" gives 85,
    and so does "85249" (the slash is often lost), which also gives 852 and 8524: the
    caller only takes a number that exactly one printing of the card has."""
    found = {m.group(1).lstrip("0") or "0" for m in _SLASHED.finditer(text)}
    for m in _RUN.finditer(text):
        run = m.group(1)
        if len(run) < 4 or (len(run) == 4 and 1990 <= int(run) <= 2039):
            continue        # too short to hold a number and a total, or the copyright's year
        for cut in range(1, len(run) - 1):
            if 2 <= len(run) - cut <= 4:
                found.add(run[:cut].lstrip("0") or "0")
    return found


def read_numbers(frame, corners, flip: bool | None = None, seconds: float = 2.0) -> tuple[set[str], str]:
    """(numbers that may be the collector number, what was read) across the whole bottom
    of the card. Empty without Tesseract."""
    if not available():
        return set(), ""
    until = time.monotonic() + seconds
    try:
        flats = [flatten(frame, corners, way) for way in ((False, True) if flip is None else (flip,))]
    except cv2.error:
        return set(), ""
    texts = []
    for job in [_pool.submit(lambda b, f: _ocr(ink(f, b)), band, flat) for band in WIDE_BANDS for flat in flats]:
        if texts and time.monotonic() > until and not job.done():
            job.cancel()
            continue
        texts.append(job.result())
    text = "\n".join(texts)
    return numbers(text.upper()), text.strip()
