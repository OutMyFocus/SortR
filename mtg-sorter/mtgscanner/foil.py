"""Telling a foil card from a regular one under the sorter's camera.

Two signs, both seen on the real machine (2026-12-15):

* The mark in the card's small print: a star on a foil, a dot on a regular card
  (collector_line.py). The surest sign, when the line can be read.
* The shine. Under the light bars a foil throws patches of every colour over the parts of
  the card that are pale and plain on its stock picture (the text box, the frame); a
  regular card stays one tint there. Measured on 13 cards of a live run: foils 0.049 to
  0.125, regular cards 0.006 to 0.019.
"""

import cv2
import numpy as np

from .vision import CARD_H, CARD_W

SHINE_FOIL = 0.035        # at or above: the shine of a foil
SHINE_REGULAR = 0.024     # at or below: a regular card; between the two it isn't said
# A card held under a phone or a webcam is looked at many times, from a little elsewhere each
# time, and a foil only shines at some of them: it is a foil once SHINE_LOOKS looks showed
# the shine, or one showed twice as much of it. Measured on 231 real phone scans
# (2027-01-01): every one of the 18 scans of regular-looking piles at or above SHINE_FOIL
# showed rainbow patches to the eye, and the regular cards stayed under 0.02; but one
# picture alone found only half of a binder of foils.
SHINE_LOOKS = 2
SHINE_SURE = 2 * SHINE_FOIL


def head_down(card_bgr, stock_bgr) -> bool:
    """Whether the card cut from the picture lies head down, going by its stock picture."""
    size = (CARD_W // 4, CARD_H // 4)
    stock = cv2.cvtColor(cv2.resize(stock_bgr, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    card = cv2.cvtColor(cv2.resize(card_bgr, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    up = float(np.mean(cv2.absdiff(card, stock)))
    down = float(np.mean(cv2.absdiff(cv2.rotate(card, cv2.ROTATE_180), stock)))
    return down < up


def shine(card_bgr, stock_bgr) -> float | None:
    """How much many-coloured shine lies on the plain parts of the card (0 = none).
    card_bgr: the card cut flat from the camera picture; stock_bgr: its stock picture."""
    if card_bgr is None or stock_bgr is None:
        return None
    stock = cv2.resize(stock_bgr, (CARD_W, CARD_H), interpolation=cv2.INTER_AREA)
    card = cv2.resize(card_bgr, (CARD_W, CARD_H), interpolation=cv2.INTER_AREA)
    if head_down(card, stock):
        card = cv2.rotate(card, cv2.ROTATE_180)
    seen = cv2.cvtColor(cv2.GaussianBlur(card, (0, 0), 2), cv2.COLOR_BGR2HSV)
    real = cv2.cvtColor(cv2.GaussianBlur(stock, (0, 0), 2), cv2.COLOR_BGR2HSV)
    inner = np.zeros(card.shape[:2], bool)
    inner[40:-40, 30:-30] = True
    plain = (real[..., 1] < 45) & (real[..., 2] > 110) & inner
    if plain.mean() < 0.05:
        return None         # hardly anything pale and plain on this card: can't say
    vivid = plain & (seen[..., 1] > 60) & (seen[..., 2] > 120)
    if vivid.sum() < 50:
        return 0.0
    hue = seen[..., 0][vivid].astype(np.float32) * (2 * np.pi / 180)
    spread = 1 - float(np.hypot(np.cos(hue).mean(), np.sin(hue).mean()))    # 0: one tint, 1: every colour
    return float(vivid.sum() / plain.sum()) * spread


def by_printing(finishes) -> bool | None:
    """What the printing itself says (`finishes`: Scryfall's list of what it was made in):
    True for one that only exists in foil, False for one never made in foil, None when it
    comes both ways or nobody knows. Of all paper printings about half come one way only."""
    made = set(finishes or ())
    if not made:
        return None
    shiny = bool(made & {"foil", "etched"})
    if shiny and "nonfoil" not in made:
        return True
    return None if shiny else False


def seen_shining(levels) -> bool:
    """Whether the looks at a hand-held card (their shine levels) show a foil."""
    levels = [v for v in levels or () if v is not None]
    return bool(levels) and (max(levels) >= SHINE_SURE or sum(v >= SHINE_FOIL for v in levels) >= SHINE_LOOKS)


def decide(mark: bool | None, shine_level: float | None) -> bool | None:
    """Foil or not, from the small print's mark and the shine; None when neither says."""
    by_shine = None
    if shine_level is not None:
        by_shine = True if shine_level >= SHINE_FOIL else False if shine_level <= SHINE_REGULAR else None
    if mark is None:
        return by_shine
    if by_shine is None or by_shine == mark:
        return mark
    # They disagree. A dot read as a star (or the other way) is one small blob misjudged;
    # shine far past the line is hard to get wrong.
    if shine_level >= 2 * SHINE_FOIL:
        return True
    if shine_level <= SHINE_REGULAR / 2:
        return False
    return None
