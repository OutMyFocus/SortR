"""What the art alone doesn't tell about a card the scanner has read: whether it is foil,
and which printing it is exactly. Asked once per card by a sort run, after the card is
read and before it is saved (a look costs up to a second or two on the Pi).

* Foil: the star in the small print and the shine on the card (foil.py).
* Printing: the set code and collector number in the small print (collector_line.py).
  They only ever choose between printings of the card that was read: what the line says
  is taken when a printing of that very name has that set and number, and is otherwise
  left aside, so a misread letter can't turn the card into another one.
* A card read as its prerelease or promo-pack twin is taken for the regular printing.
"""

import logging
from dataclasses import dataclass

from . import collector_line, config, foil
from .database import Card
from .vision import warp_card

log = logging.getLogger(__name__)


@dataclass
class Details:
    foil: bool | None = None       # None: couldn't tell
    card: Card | None = None       # the printing the small print names, when it differs from the one read
    line: str = ""                 # the small print as read ("fra 355 *"), for the run's table
    shine: float | None = None


def _plain(number: str) -> str:
    return str(number or "").lstrip("0").lower()


def _digits(number: str) -> str:
    return "".join(ch for ch in str(number or "") if ch.isdigit()).lstrip("0")


def _near(a: str, b: str) -> bool:
    """The same set code, or one letter read wrong (CLB read as CLE)."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def _is(card: Card, line) -> bool:
    """The small print names this printing. A promo's own line carries the main set's code
    and the plain number (PFRA 13p reads "0013 FRA"), so it is told from the main printing
    by its stamp, not here: only the main printing counts as named."""
    return _near(card.set_code.lower(), line.set_code) and _plain(card.collector_number) == line.number


def main_printing(matcher, card: Card) -> Card | None:
    """The regular printing of a prerelease or promo-pack card (PFRA 13p -> FRA 13), or None
    when `card` isn't one. The two share their art and frame, the promo only adds a small
    stamp, so the fingerprint picks between them by chance, and a card out of a booster or
    a deck is the regular one far more often than not (Kindred Judgment, Guiding Hydra and
    Nine-Fingers Keene were all saved as their promos on 2026-12-15)."""
    code, number = card.set_code.lower(), str(card.collector_number).lower()
    if not (len(code) == 4 and code.startswith("p") and number[-1:] in ("p", "s") and number[:-1].isdigit()):
        return None
    try:
        same = matcher.printings(card.name)
    except Exception:
        return None
    main = [c for c in same if c.set_code.lower() == code[1:] and str(c.collector_number) == number[:-1]]
    return main[0] if len(main) == 1 else None


def printing_named(matcher, card: Card, line) -> Card | None:
    """The printing of `card`'s name that the small print names, or None (the line wasn't
    read, names this very printing, or names nothing this card has)."""
    if line is None or not line.read or _is(card, line):
        return None
    try:
        same = matcher.printings(card.name)
    except Exception:
        return None
    named = [c for c in same if c.set_code.lower() == line.set_code and _plain(c.collector_number) == line.number]
    if not named:       # one letter of the set code read wrong
        named = [c for c in same if _is(c, line)]
    return named[0] if len(named) == 1 else None


def printing_by_number(matcher, card: Card, frame, corners, flip) -> Card | None:
    """The printing of `card`'s name whose collector number the bottom of the card shows,
    when exactly one printing has a number read there and it isn't `card` itself."""
    if not getattr(config, "SMALL_PRINT_NUMBERS", True):
        return None
    try:
        same = matcher.printings(card.name)
    except Exception:
        return None
    if len(same) < 2:
        return None
    # (both ways up: which way it lies was judged by the stock picture of what may be the
    # wrong printing)
    seen, _ = collector_line.read_numbers(frame, corners, None, 2 * float(getattr(config, "SMALL_PRINT_SECONDS", 1.5)))
    if not seen:
        return None
    named = [c for c in same if _plain(c.collector_number) in seen]
    if len(named) != 1 or named[0].id == card.id:
        return None
    return named[0]


def details(matcher, frame, corners, card: Card) -> Details:
    out = Details()
    if frame is None or corners is None or card is None:
        return out
    pictures = getattr(matcher, "pictures", None)
    stock = flat = flip = None
    if pictures is not None and hasattr(pictures, "colour"):
        try:
            stock = pictures.colour(card.id)
        except Exception:
            stock = None
    if stock is not None:
        try:
            flat = warp_card(frame, corners)
            flip = foil.head_down(flat, stock)       # which way up it lies: half the reading
            out.shine = foil.shine(flat, stock)
        except Exception:
            log.exception("Measuring a card's shine failed")
    line = None
    try:
        line = collector_line.read(frame, corners, flip, float(getattr(config, "SMALL_PRINT_SECONDS", 1.5)))
    except Exception:
        log.exception("Reading a card's small print failed")
    mark = None
    if line is not None and line.read:
        other = printing_named(matcher, card, line)
        if other is not None:
            out.card = other
        if other is not None or _is(card, line):
            mark = line.foil        # the line is this card's for sure: its mark counts
        out.line = f"{line.set_code} {line.number}" + ("" if line.foil is None else " ★" if line.foil else " •")
    if out.card is None and not (line is not None and line.read and _is(card, line)):
        # No set code read (or one naming nothing of this card's): a card from before 2014,
        # say, whose small print has only "85/249". The
        # art can't tell its printings apart (2026-12-20: Ghoulraiser ISD 102 and
        # Bloodthrone Vampire M11 85 read as J22 and DDP reprints); the number can.
        try:
            out.card = printing_by_number(matcher, card, frame, corners, flip)
        except Exception:
            log.exception("Reading a card's collector number failed")
    if out.card is None:
        out.card = main_printing(matcher, card)
    out.foil = foil.decide(mark, out.shine)
    return out
