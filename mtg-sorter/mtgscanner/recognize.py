"""Recognize the card in a camera frame or photo. Used by both scan.py and app.py."""

import logging
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import applog, config, embedder, printings
from .database import Card, Hit, Matcher, _name_key
from .vision import (ART_BOX, SIDES_GOOD_FIT, boost_contrast, fill_outlines, find_scored_candidates, fingerprint, grow,
                     tame_glare, warp_card)

log = logging.getLogger(__name__)

GOOD_ENOUGH = 40   # a match this close is certain: stop trying other outlines

# How sure the scanner is, from least to most.
CONFIDENCE_RANK = {"unknown": 0, "unsure": 1, "likely": 2, "sure": 3}


@dataclass
class Match:
    """What one card on the table was recognized as."""
    corners: np.ndarray                 # the outline that matched best
    card: Card | None                   # None: nothing in the database is close enough
    distance: int                       # fingerprint distance of the best match (lower is closer)
    margin: int = 0                     # lead over the closest card with a different name
    confidence: str | None = None       # "sure", "likely" or "unsure" (None when card is None)
    candidates: list[tuple[Card, int]] = field(default_factory=list)   # other possible cards, closest first
    lookalikes: tuple[str, ...] = ()    # ids of the printings the fingerprint can't tell apart (this card among them)
    printing_lead: float = 0.0          # how clearly their details chose this one (0: the fingerprint chose)
    verified: float = 0.0               # how alike its art is to the stock picture's, when that made it sure (verify)
    printing_pending: bool = False      # look-alikes not told apart yet: their stock pictures are still on their way
    other_set: bool = False             # read for sure as a card of a set the pile isn't said to hold (identify_outlines' pile)
    likeness: float | None = None       # read by the recognizer network (embedder.py): how alike, -1 to 1


def confidence_of(distance: int, margin: int) -> str | None:
    """How much to trust a match. None means it isn't a match at all."""
    if distance > config.MAX_MATCH_DISTANCE:
        return None
    if distance <= config.SURE_DISTANCE and margin >= config.SURE_MARGIN:
        return "sure"
    if distance <= config.LIKELY_DISTANCE and margin >= config.LIKELY_MARGIN:
        return "likely"
    return "unsure"


def identify_frame(matcher: Matcher, frame):
    """Find and recognize the card in a camera frame or photo.

    Returns (corners, card, distance). corners is None if nothing card-shaped was
    found. card is None if a shape was found but didn't match any known card.
    Every outline the detector proposes is tried, and the best database match wins.
    """
    best = (None, None, 10**9)
    for outlines in find_cards(frame):
        for _, m in identify_card(matcher, frame, outlines):
            if m.distance < best[2]:
                best = (m.corners, m.card, m.distance)
    return best


class Outlines(list):
    """The outlines of one card (find_cards), best first. When its main outline may really
    be two or more cards lying close together, parts holds each of those cards' outlines."""
    parts: list[list[np.ndarray]] = []


def find_cards(frame, min_area: float | None = None, rebuild: bool = True) -> list[Outlines]:
    """Every card in the picture, as a list of outlines per card.

    The detector often outlines the same card more than once (each of its methods
    finds it a little differently), so outlines whose centers sit inside each other
    are grouped as one card. The biggest clean outline of each card comes first. min_area
    is the smallest card to look for, as a share of the picture (config.MIN_CARD_AREA).

    A card whose outline is broken (a thumb over one edge, a card sticking out of the
    picture) is put back together from the sides that show, unless rebuild is off.

    Cards a few mm apart can come out as one card-shaped outline around them all (two
    cards side by side are nearly card-shaped). Such a group also carries the outlines
    of the cards inside it (Outlines.parts); the shape alone can't tell them from a split
    or Room card, so identify_card reads the whole first and the parts only if that fails.
    With rebuild off (the machine's bed, one card at a time) there are no parts.
    """
    scored = find_scored_candidates(frame, config.MIN_CARD_AREA if min_area is None else min_area, rebuild)
    cards = []
    for group in _group(scored):
        outlines = Outlines(c for _, c in group)
        if rebuild:
            outlines.parts = _parts(group)
        cards.append(outlines)
    return cards


def _group(scored: list[tuple[float, np.ndarray]]) -> list[list[tuple[float, np.ndarray]]]:
    """Outlines whose centers sit inside each other, grouped, each group best first."""
    scored = sorted(scored, key=lambda s: cv2.contourArea(s[1]), reverse=True)
    groups: list[list[tuple[float, np.ndarray]]] = []
    for fit, c in scored:
        center = tuple(map(float, c.mean(axis=0)))
        for group in groups:
            if cv2.pointPolygonTest(group[0][1], center, False) >= 0:
                group.append((fit, c))
                break
        else:
            groups.append([(fit, c)])
    # Clean outlines first (biggest first), then the guesses by how well they fit: a
    # shape stretched over a thumb is bigger than the card under it, and must not stand
    # for the card (nor push the real outline out of the ones that get tried).
    def guesses_last(scored_outline) -> float:
        fit = scored_outline[0]
        return 0.0 if fit >= SIDES_GOOD_FIT else 1.0 - fit

    return [sorted(group, key=guesses_last) for group in groups]


# An outline is likely several cards when cards inside it, each at least PART_LEAST of
# it and hardly overlapping each other (PART_OVERLAP of the smaller), cover PART_COVER of it.
PART_LEAST = 0.2           # two cards side by side are half each, four in a square a quarter
PART_COVER = 0.85
PART_OVERLAP = 0.1


def _area(outline: np.ndarray) -> float:
    return abs(float(cv2.contourArea(np.asarray(outline, np.float32))))


def _shared(a: np.ndarray, b: np.ndarray) -> float:
    """The area two (convex) outlines have in common."""
    return float(cv2.intersectConvexConvex(np.asarray(a, np.float32), np.asarray(b, np.float32))[0])


def _parts(group: list[tuple[float, np.ndarray]]) -> list[list[np.ndarray]]:
    """The cards inside a group's main outline, when it looks like several cards lying
    close together (each as a list of outlines, best first), else []."""
    main = group[0][1]
    whole = _area(main) or 1.0
    inside = [(fit, c) for fit, c in group[1:] if _area(c) < 0.9 * whole]
    big = sorted((c for _, c in inside if _shared(main, c) >= PART_LEAST * whole), key=_area, reverse=True)
    for i, first in enumerate(big):
        chosen = [first]
        for c in big[i + 1:]:
            if all(_shared(c, k) <= PART_OVERLAP * min(_area(c), _area(k)) for k in chosen):
                chosen.append(c)
        if len(chosen) >= 2 and sum(_shared(main, k) for k in chosen) >= PART_COVER * whole:
            break
    else:
        return []
    # Each card inside, with the other outlines of it (the masks often agree).
    parts = []
    for group in _group(inside):
        center = tuple(map(float, group[0][1].mean(axis=0)))
        if any(cv2.pointPolygonTest(k, center, False) >= 0 for k in chosen):
            parts.append([c for _, c in group])
    return parts if len(parts) >= 2 else []


def identify_card(matcher: Matcher, frame, outlines: list[np.ndarray],
                  **kw) -> list[tuple[list[np.ndarray], Match]]:
    """Recognize one card from find_cards, as [(outlines, match)]: one card, or, when its
    main outline doesn't read and the cards inside it (Outlines.parts) do, each of those.
    kw is passed on to identify_outlines."""
    match = identify_outlines(matcher, frame, outlines, **kw)
    parts = getattr(outlines, "parts", None)
    if not parts:
        return [(outlines, match)]
    if match.card is not None and _area(match.corners) >= 0.9 * _area(outlines[0]):
        return [(outlines, match)]      # it reads as one card (a split or Room card, say)
    # Nothing read, or only one of the cards inside did: each of them on its own.
    found = [(part, identify_outlines(matcher, frame, part, **kw)) for part in parts]
    if any(m.card is not None for _, m in found):
        return found
    return [(outlines, match)]


def identify_filled(matcher: Matcher, frame, **kw) -> Match | None:
    """The card that fills the whole picture (held close to the camera, its edges at or
    past the picture's), if it reads surely; None otherwise. Only worth a try when no
    card was found or read the usual way: see vision.fill_outlines. kw goes to
    identify_outlines."""
    match = identify_outlines(matcher, frame, fill_outlines(frame.shape), **kw)
    if match.card is None or match.confidence != "sure":
        return None
    return match


def find_card_in_slot(frame, slot: list[float]) -> list[np.ndarray] | None:
    """The card in one slot of the picture (the app's Slots mode).

    slot is [x0, y0, x1, y1] as shares of the frame's width and height. The detector
    looks just inside the slot (plus a little around it) and the card's outlines come
    back as from find_cards. If it can't outline the card (a card in a box, a glossy
    sleeve) but something is clearly there, the slot itself is the outline. None means
    the slot is empty.
    """
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = slot[0] * w, slot[1] * h, slot[2] * w, slot[3] * h
    mx, my = (x1 - x0) * config.SLOT_MARGIN, (y1 - y0) * config.SLOT_MARGIN
    ax, ay = max(0, int(x0 - mx)), max(0, int(y0 - my))
    bx, by = min(w, int(x1 + mx) + 1), min(h, int(y1 + my) + 1)
    if bx - ax < 8 or by - ay < 8:
        return None
    rect = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)
    for outlines in find_cards(frame[ay:by, ax:bx], config.SLOT_MIN_CARD, rebuild=False):
        moved = [(o + (ax, ay)).astype(np.float32) for o in outlines]
        if cv2.pointPolygonTest(rect, tuple(map(float, moved[0].mean(axis=0))), False) >= 0:
            return moved
    return [rect] if slot_occupied(frame[int(y0):int(y1) + 1, int(x0):int(x1) + 1]) else None


def slot_occupied(crop) -> bool:
    """Whether anything is in a slot: a card is full of edges (border, text, art),
    plain table or cardboard has almost none."""
    if crop.size == 0:
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    scale = 160 / max(gray.shape)
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cv2.Canny(gray, 50, 150).mean() / 255 >= config.SLOT_OCCUPIED_EDGES


def _size(outline: np.ndarray) -> float:
    return float(np.linalg.norm(outline[0] - outline[2]))


def _distinct(outlines: list[np.ndarray], limit: int = 4) -> list[np.ndarray]:
    """The outlines worth trying: not nearly the same as one already kept (the masks
    often agree), and not a small shape inside the card (a text box or the art)."""
    kept: list[np.ndarray] = []
    biggest = _size(outlines[0]) or 1.0
    for o in outlines:
        size = _size(o) or 1.0
        if size < 0.7 * biggest:
            continue
        if all(np.abs(o - k).max() > 0.015 * size for k in kept):
            kept.append(o)
        if len(kept) >= limit:
            break
    return kept or [outlines[0]]


# An outline a few percent off the card's real edge (the coloured frame inside a black
# border on a dark table, a shadow along one side) reads as the right card, but only
# just, or not surely enough to count. Each side of the outline is then nudged in and
# out, and kept where the picture comes closest to that card's stock picture; the
# result is then looked up among every card again, so it has to win on its own merits.
REFINE_STEPS = (0.04, 0.02, 0.01)      # how far a side is nudged, as a share of the card's size


def _nudge(corners: np.ndarray, side: int, share: float) -> np.ndarray:
    """The outline with one side pushed outward by a share of the card's size across it
    (inward when negative). Sides: 0 top, 1 right, 2 bottom, 3 left of the corner list."""
    a, b = side, (side + 1) % 4
    across = ((corners[(side + 2) % 4] + corners[(side + 3) % 4]) - (corners[a] + corners[b])) / 2
    moved = corners.copy()
    moved[[a, b]] -= across * share
    return moved


def refine_outline(matcher: Matcher, frame, corners: np.ndarray, card_id: str,
                   steps=REFINE_STEPS) -> np.ndarray | None:
    """The outline moved to where it reads closest to one card (None: no closer than it is)."""
    def distance(c) -> int | None:
        return matcher.distance_to(card_id, fingerprint(warp_card(frame, c)))

    start = distance(corners)
    if start is None:
        return None
    turned = np.roll(corners, 2, axis=0)        # the card may be upside down
    other = distance(turned)
    best, at = (other, turned) if other < start else (start, corners)
    first = min(start, other)
    for step in steps:
        for side in range(4):
            tries = [(distance(c), c) for c in (_nudge(at, side, step), _nudge(at, side, -step))]
            d, c = min(tries, key=lambda t: t[0])
            if d < best:
                best, at = d, c
    return at if best < first else None


EDGE_STEPS = (0.06, 0.03, 0.015)   # how far search_edges moves a side, as a share of the card
EDGE_GIVE_UP = 85      # still this far after the first, coarsest round: it isn't a card
EDGE_MOST_LOOKS = 40   # at most this many outlines tried (each about 10 ms on the server)


def search_edges(matcher: Matcher, frame, corners: np.ndarray) -> tuple[np.ndarray, Hit] | None:
    """Move each side of an outline in or out, one at a time, keeping every move that
    makes the picture read closer to any card, from big moves to small ones. Returns
    (outline, hit) only when that ends sure.

    Unlike refine_outline it isn't steered toward one card: a card on a pile shows no
    edge of its own against the cards under it, so the outline found is often the whole
    pile and no card is close enough yet to steer by. Measured on 872 of Nic's phone
    pictures: 120 more pictures read sure, none of them wrong. Outlines around things
    that aren't cards (a playmat's pattern, the box) stay far and are given up on after
    the first round, so they cost only a few looks."""
    at = np.asarray(corners, np.float32)
    plain = warp_card(frame, at)
    # Which way up the card is doesn't change while its sides move: decided once, so each
    # look after is one comparison with the database instead of two.
    turned = cv2.rotate(plain, cv2.ROTATE_180)
    up, down = matcher.rank(fingerprint(plain)), matcher.rank(fingerprint(turned))
    flip = down.distance < up.distance
    best = down if flip else up

    def look(outline):
        img = warp_card(frame, outline)
        return matcher.rank(fingerprint(cv2.rotate(img, cv2.ROTATE_180) if flip else img))

    looks = 2
    for n, step in enumerate(EDGE_STEPS):
        better = True
        while better and looks < EDGE_MOST_LOOKS:
            better = False
            for side in range(4):
                for sign in (-1, 1):
                    tried = _nudge(at, side, sign * step)
                    hit = look(tried)
                    looks += 1
                    if hit.distance < best.distance:
                        best, at, better = hit, tried, True
            if n == 0 and best.distance > EDGE_GIVE_UP:
                return None     # one round of big moves came nowhere near a card
    if confidence_of(best.distance, best.margin) != "sure":
        return None
    return at, best


SLIDE_REACH = 0.3       # how far slide_search moves the card's outline, as a share of the card's width
SLIDE_STEPS = (0.08, 0.04)   # its grid, coarse then fine (around the best coarse places)
SLIDE_KEEP = 4          # coarse places looked at again finely
SLIDE_SCALES = (1.0, 0.92, 1.08)    # sizes tried: card_spot is learned from outlines a few % off
SLIDE_GOOD = 60         # a stop this close (and clear of other names) ends the coarse slide early


def slide_network(matcher: Matcher, frame, spot: np.ndarray, deadline: float | None = None,
                  sizes: tuple = ()) -> np.ndarray | None:
    """The outline of a card lying about where cards lie (`spot`), found by the recognizer
    network alone: it is tried there and a few mm around it (config.SLIDE_NETWORK_STEPS),
    nearest first. The outline that read best once two places read sure as the same card;
    None when they never do, when two read as different cards, or without the network.
    `sizes`: that outline is also tried this much smaller or larger (0.9, 1.1), and the size
    the card is clearly most alike at is the one returned: the network reads a card through
    an outline a third too large, so nothing else says how big a card is in the picture."""
    net = embedder.get()
    if net is None:
        return None
    spot = np.asarray(spot, np.float32).reshape(4, 2)
    found = _slide_network(net, matcher, frame, spot, deadline, sizes)
    if found is None and sizes:
        # Nothing at the spot's size: the spot itself may be the wrong size (2026-12-25 it had
        # grown a fifth too large and clear cards took 20 s). Each other size gets its own time.
        middle = spot.mean(axis=0)
        for size in config.SLIDE_NETWORK_RESIZE:
            other = ((spot - middle) * float(size) + middle).astype(np.float32)
            until = None if deadline is None else time.monotonic() + float(config.SLIDE_NETWORK_SECONDS)
            found = _slide_network(net, matcher, frame, other, until, sizes)
            if found is not None:
                break
    return found


def _slide_network(net, matcher: Matcher, frame, spot: np.ndarray, deadline, sizes) -> np.ndarray | None:
    across, down = spot[1] - spot[0], spot[3] - spot[0]
    # the same number of pixels both ways: a share of the card's short side
    short = min(float(np.linalg.norm(across)), float(np.linalg.norm(down)))
    right, below = (v * short / max(float(np.linalg.norm(v)), 1.0) for v in (across, down))
    name, best = None, None
    try:
        for step in config.SLIDE_NETWORK_STEPS:
            around = [(0, 0)] if not step else [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]
            for i, j in around:
                if deadline is not None and time.monotonic() > deadline:
                    return None
                quad = (spot + right * (i * step) + below * (j * step)).astype(np.float32)
                look = net.look(matcher, warp_card(frame, quad))
                # (a higher bar than a plain read's: no outline was found here, the places are
                # only tried, and a patch of bare bed must never count)
                clear = (look is not None and look.likeness >= config.SLIDE_NETWORK_LEAST
                         and look.margin >= config.SLIDE_NETWORK_MARGIN)
                card = matcher.get_card(look.id) if clear else None
                if card is None:
                    continue
                if name is not None:
                    if _name_key(card.name) != name:
                        return None         # two cards by turns: neither is sure
                    found = (look.likeness, quad) if look.likeness > best[0] else best
                    return _best_size(net, matcher, frame, found, name, sizes)
                name, best = _name_key(card.name), (look.likeness, quad)
    except Exception:      # never let this stop a card being read: the fingerprint slides alone
        applog.problem(log, "Recognizer network skipped")
    return None


SIZE_LEAD = 0.02       # another size has to be this much more alike to be taken
SIZE_STEPS = 4         # how many steps smaller or larger one card may take the outline


def _best_size(net, matcher: Matcher, frame, found, name, sizes) -> np.ndarray:
    """`found` (likeness, outline) tried smaller and larger by `sizes`, a step at a time for
    as long as the card gets clearly more alike (at most SIZE_STEPS steps one way)."""
    likeness, quad = found
    for size in sizes:
        for _ in range(SIZE_STEPS):
            middle = quad.mean(axis=0)
            other = ((quad - middle) * float(size) + middle).astype(np.float32)
            look = net.look(matcher, warp_card(frame, other))
            card = matcher.get_card(look.id) if look is not None else None
            if card is None or _name_key(card.name) != name or look.likeness < likeness + SIZE_LEAD:
                break
            likeness, quad = look.likeness, other
        else:
            continue
        if quad is not found[1]:
            break           # it got better this way: the other way is not tried
    return quad


def slide_search(matcher: Matcher, frame, spot: np.ndarray, reach: float = SLIDE_REACH,
                 steps=SLIDE_STEPS, deadline: float | None = None) -> tuple[np.ndarray, Hit] | None:
    """A card lying where cards lie (`spot`: an outline the size of a card, from the cards
    read there before) whose own edge can't be found: the outline is slid over the place,
    left, right, up and down, and read at each stop, both ways up; the closest stop then
    has its sides moved onto the card (search_edges). Returns (outline, hit) only when
    that ends sure.

    Why: on the sorter a black-bordered card lies on the black module. Its edge barely
    shows, so the outlines found were its art box or text box, or skewed boxes reaching
    off the module, and clear cards lying flat went to the unread bin (8 of 79 in Nic's
    run of 2026-12-20, all read sure this way). The camera never moves and every card is
    the same size, so only where the card lies is unknown, and not by much."""
    spot = np.asarray(spot, np.float32).reshape(4, 2)
    across = spot[1] - spot[0]
    down = spot[3] - spot[0]
    scale = float(np.linalg.norm(across)) / max(float(np.linalg.norm(down)), 1.0)
    pictures = {}

    middle = spot.mean(axis=0)

    def look(dx: float, dy: float, size: float):
        key = (round(dx, 4), round(dy, 4), round(size, 4))
        if key not in pictures:
            quad = (spot - middle) * size + middle + across * dx + down * (dy * scale)
            img = warp_card(frame, quad)
            up = matcher.rank(fingerprint(img))
            back = matcher.rank(fingerprint(cv2.rotate(img, cv2.ROTATE_180)))
            # (the outline keeps its corner order: search_edges decides the way up again)
            pictures[key] = (min(up, back, key=lambda h: h.distance), quad)
        return pictures[key]

    def late() -> bool:
        return deadline is not None and time.monotonic() > deadline

    coarse = steps[0]
    n = int(round(reach / coarse))
    places = [(i * coarse, j * coarse, z) for z in SLIDE_SCALES for j in range(-n, n + 1) for i in range(-n, n + 1)]
    places.sort(key=lambda p: (abs(p[0]) + abs(p[1]), abs(p[2] - 1)))      # near where cards lay first
    for p in places:
        if late():
            break
        hit, _ = look(*p)
        if hit.distance <= SLIDE_GOOD and confidence_of(hit.distance, hit.margin) == "sure":
            break       # clearly the card: no need to look further away
    for fine in steps[1:]:
        best = sorted(pictures.items(), key=lambda kv: kv[1][0].distance)[:SLIDE_KEEP]
        for (dx, dy, z), _ in best:
            for j in (-1, 0, 1):
                for i in (-1, 0, 1):
                    for k in (-1, 0, 1):
                        if not late() and (i or j or k):
                            look(dx + i * fine, dy + j * fine, z + k * fine)
    if not pictures:
        return None
    hit, quad = min(pictures.values(), key=lambda v: v[0].distance)
    if hit.distance > EDGE_GIVE_UP:
        return None
    found = search_edges(matcher, frame, quad)
    if found is not None:
        return found
    if confidence_of(hit.distance, hit.margin) == "sure":
        return quad, hit
    return None


def identify_outlines(matcher: Matcher, frame, outlines: list[np.ndarray], refine: bool = True,
                      wait: float = printings.LIVE_WAIT, printing: bool | None = None,
                      deadline: float | None = None, pile: Matcher | None = None) -> Match:
    """Recognize one card from its outlines.

    With refine, an outline that reads as a card but not surely is nudged onto the card's
    real edge (see refine_outline). With printing (same as refine unless given), a card
    with look-alike printings is told from them by the details that differ (see
    printings.py; `wait` is how long that may wait for stock pictures it hasn't got yet).
    Past `deadline` (time.monotonic()) no further outline is tried: the best so far gets
    its second looks and is the answer. A sort run sets one, so a picture that reads as
    nothing (the card still moving, glare) doesn't keep the camera from the next one.

    `pile` (matcher.only(sets)): the card comes from a pile said to hold only those sets.
    It is read as one of the pile's cards first: among a few hundred cards a dim or glaring
    picture still has one clear answer, and the printing is the pile's. Only when that
    isn't sure is it looked up among every card, to catch a card of another set that got
    into the pile: read for sure as one, it is that card, with other_set set (a sort run
    drops it into the bin for those). Read by both looks as the same card, about as close
    to the pile's printing as to the other (the same art, printed in another set too), it
    is the pile's printing for sure: the fingerprint can't tell those apart, the pile can."""
    if pile is None or pile is matcher:
        return _read_outlines(matcher, frame, outlines, refine, wait, printing, deadline)
    match = _read_outlines(pile, frame, outlines, refine, wait, printing, deadline)
    if match.card is not None and match.confidence == "sure":
        return match
    wide = _read_outlines(matcher, frame, outlines, refine, wait, printing, deadline)
    if wide.card is None or wide.confidence != "sure":
        return match            # nothing says it is another set's card: the pile's sets it is
    if wide.card.set_code.lower() in getattr(pile, "set_codes", ()):
        return wide
    if (match.card is not None and _name_key(match.card.name) == _name_key(wide.card.name)
            and match.distance <= wide.distance + printings.WINDOW):
        match.confidence = "sure"
        return match
    wide.other_set = True
    return wide


def _read_outlines(matcher: Matcher, frame, outlines: list[np.ndarray], refine: bool, wait: float,
                   printing: bool | None, deadline: float | None) -> Match:
    """identify_outlines among the cards one matcher knows."""
    if printing is None:
        printing = refine
    # The recognizer network first: it reads most cards the fingerprint can't (embedder.py).
    seen = _embedded(matcher, frame, outlines)
    if seen is not None and seen[1].sure:
        return _embedded_match(matcher, frame, *seen, printing, wait)
    best: tuple[np.ndarray, Hit | None] = (outlines[0], None)
    # The outlines are compared plainly first; the slower second looks (more contrast,
    # glare painted over) are only for the one that came closest. Running them on every
    # outline cost a card the scanner doesn't know about 1.3 s of work per look.
    late = False
    for found in _distinct(outlines):
        for factor in config.OUTLINE_FACTORS:
            corners = grow(found, factor)
            hit = _rank_both_ways(matcher, warp_card(frame, corners))
            if best[1] is None or hit.distance < best[1].distance:
                best = (corners, hit)
            late = deadline is not None and time.monotonic() >= deadline
            if hit.distance <= GOOD_ENOUGH or late:
                break
        if best[1].distance <= GOOD_ENOUGH or late:
            break
    corners, hit = best
    if hit.distance > config.SURE_DISTANCE:
        again = _rank(matcher, warp_card(frame, corners), hit)
        if again.distance < hit.distance:
            hit = again
        if hit.distance > config.MAX_MATCH_DISTANCE and not late and not np.allclose(corners, outlines[0], atol=0.5):
            # Still nothing: the card's main outline, glare repair and all, in case the
            # glare is what put the others ahead of it.
            main = _rank(matcher, warp_card(frame, outlines[0]))
            if main.distance < hit.distance:
                corners, hit = outlines[0], main
    if refine and hit.id and hit.distance <= config.CANDIDATE_DISTANCE and confidence_of(hit.distance, hit.margin) != "sure":
        better = refine_outline(matcher, frame, corners, hit.id)
        if better is not None:
            again = _rank(matcher, warp_card(frame, better))
            # Nudging toward a card flatters it a little (a plain rectangle can be pulled
            # toward a plain card), so the nudged outline only counts when it's sure.
            if again.distance < hit.distance and confidence_of(again.distance, again.margin) == "sure":
                corners, hit = better, again
    if refine and confidence_of(hit.distance, hit.margin) != "sure":
        # Still not sure: the outline may hug a stack of cards, a shadow or the box the
        # card lies in rather than the card itself (Nic's real phone scans, 2026-12-01:
        # a card on top of a pile in a box often read only after a few seconds, or never).
        # Look for the card's real edge by how well the picture reads.
        found = search_edges(matcher, frame, outlines[0])
        if found is not None and found[1].distance < hit.distance:
            corners, hit = found
    closest = corners
    if hit.distance > config.MAX_MATCH_DISTANCE:
        corners = outlines[0]       # nothing matched, so the "best" outline means little: keep the card's main one
    match = _match(matcher, corners, hit)
    if printing and match.confidence != "sure":
        _verify(matcher, frame, closest, match, wait)
    if match.card is not None and match.confidence != "sure" and _sticks_out(corners, frame.shape):
        # The part outside the picture comes out black, which looks a little like any
        # dark or plain card: an outline that leaves the picture has to be sure, or it's
        # only a guess to offer.
        return Match(corners, None, hit.distance, hit.margin, None, [(match.card, hit.distance), *match.candidates])
    if printing and match.card is not None:
        _choose_printing(matcher, frame, match, wait)
    if (match.confidence in (None, "unsure") and seen is not None
            and seen[1].margin >= config.EMBED_UNSURE_MARGIN and seen[1].likeness >= config.EMBED_CHECK_LEAST):
        # Neither is sure: the network's guess goes first (it is right far more often), and
        # stays a guess: never saved without a second opinion (the card's name, by hand).
        guess = _embedded_match(matcher, frame, *seen, False, wait)
        if guess.card is None:
            return match
        guess.confidence = "unsure"
        guess.distance, guess.margin = config.LIKELY_DISTANCE, 0
        if match.card is not None and match.card.id != guess.card.id:
            guess.candidates = [(match.card, match.distance), *guess.candidates]
        return guess
    return match


EMBED_SURE_DISTANCE = 30   # what a sure read by the network counts as on the fingerprint's scale (sure, GOOD_ENOUGH)


def _embedded(matcher: Matcher, frame, outlines: list[np.ndarray]):
    """(outline, embedder.Look) of the outline the network reads most clearly, or None (no
    network yet, nothing it knows). Stops at the first sure read."""
    net = embedder.get()
    if net is None:
        return None
    best = None
    try:
        for corners in _card_shaped(outlines, config.EMBED_OUTLINES):
            look = net.look(matcher, warp_card(frame, corners))
            if look is not None and (best is None or look.margin > best[1].margin):
                best = (corners, look)
            if best is not None and best[1].sure:
                break
        if best is not None and best[1].leads and not best[1].sure:
            # Ahead, but not so alike that it can be taken on its own (the outline a little
            # off the card): its name, read off the picture, has to agree.
            from . import card_name
            card = matcher.get_card(best[1].id)
            best[1].named = card is not None and card_name.agrees(
                matcher, frame, best[0], card.name, config.EMBED_NAME_SECONDS)
    except Exception:      # never let this stop a card being read: the fingerprint reads alone
        applog.problem(log, "Recognizer network skipped")
        return None
    return best


CARD_SHAPE = 63 / 88


def _card_shaped(outlines: list[np.ndarray], limit: int) -> list[np.ndarray]:
    """Up to `limit` different outlines, the most card-shaped first. On the sorter's bed
    the detector's own outline is often a skewed shape inside the art (2026-12-20), while
    card_spot and the bed box are the card's own shape."""
    def off(o: np.ndarray) -> float:
        o = np.asarray(o, np.float32)
        w = (np.linalg.norm(o[1] - o[0]) + np.linalg.norm(o[2] - o[3])) / 2
        h = (np.linalg.norm(o[3] - o[0]) + np.linalg.norm(o[2] - o[1])) / 2
        if min(w, h) < 1:
            return 9.0
        return abs(min(w, h) / max(w, h) - CARD_SHAPE)
    kept: list[np.ndarray] = []
    for o in sorted(outlines, key=off):
        if off(o) > config.EMBED_SHAPE_OFF:
            break
        size = _size(o) or 1.0
        if all(np.abs(o - k).max() > 0.015 * size for k in kept):
            kept.append(o)
        if len(kept) >= limit:
            break
    return kept


def _embedded_match(matcher: Matcher, frame, corners, look, printing: bool, wait: float) -> Match:
    """A Match for the network's read, on the fingerprint's scale (EMBED_SURE_DISTANCE), its
    printing chosen among the look-alikes by their details when `printing`."""
    def distance(likeness: float) -> int:
        return min(config.CANDIDATE_DISTANCE, EMBED_SURE_DISTANCE + round(max(0.0, look.likeness - likeness) * 200))
    candidates = [(matcher.get_card(i), distance(s)) for i, s in look.candidates]
    match = Match(corners, matcher.get_card(look.id), EMBED_SURE_DISTANCE, max(config.SURE_MARGIN, round(look.margin * 200)),
                  "sure", [(c, d) for c, d in candidates if c is not None], likeness=round(look.likeness, 3))
    if match.card is None:
        match.confidence = None
        return match
    if len(look.printings) > 1:
        match.lookalikes = tuple(i for i, _ in look.printings[:printings.MOST])
        if printing and matcher.pictures is not None:
            card_img = warp_card(frame, corners)
            if look.upside_down:
                card_img = cv2.rotate(card_img, cv2.ROTATE_180)
            try:
                chosen = printings.pick_printing(card_img, [(i, distance(s)) for i, s in look.printings[:printings.MOST]],
                                                 matcher.pictures, wait, _taught(matcher, match.lookalikes))
            except Exception:      # never let this stop a card being read
                applog.problem(log, "Printing check skipped")
                chosen = None
            if chosen is None:
                coming = getattr(matcher.pictures, "coming", None)
                match.printing_pending = bool(coming and coming(match.lookalikes))
            else:
                card_id, match.printing_lead = chosen
                if card_id != match.card.id:
                    match.card = matcher.get_card(card_id) or match.card
    return match


PRINTING_NUDGE_STEPS = (0.03, 0.01)   # fewer, coarser nudges than refine_outline's: the printing check lines the details up itself
PRINTING_NUDGE_OVER = 20    # a match further than this has its outline nudged before choosing its printing


# Not sure by the fingerprint (a foil's sheen, a thumb, glare, a dim bed): the closest
# cards' art is then laid over the scan's (printings.align) and its fine detail compared
# pixel by pixel. On 377 test pictures the right card's art scored 0.98 (median) and no
# wrong card's above 0.50; so a card whose art scores this high, well ahead of the
# others, is sure. (Plain grey levels were tried first: a smooth patch of sky matched
# any smooth art well enough, so a patch of an art print read as a card.)
VERIFY_MOST = 3          # the closest cards (different names) compared
VERIFY_SURE = 0.8        # art this alike to the stock picture's (-1 to 1)...
VERIFY_LEAD = 0.3        # ...and this far ahead of the next card's makes the card sure
VERIFY_GLARE = 245       # pixels this bright in the scan (glare) are left out


def art_likeness(card_bgr: np.ndarray, stock: np.ndarray) -> float:
    """How alike a straightened card's art is to a prepared stock picture's (-1 to 1),
    after laying it exactly over it, either way up."""
    best = -1.0
    x0, y0, x1, y1 = ART_BOX
    for img in (card_bgr, cv2.rotate(card_bgr, cv2.ROTATE_180)):
        scan = printings.align(printings.prepare(img), stock)
        h, w = scan.shape[:2]
        box = (slice(int(y0 * h), int(y1 * h)), slice(int(x0 * w), int(x1 * w)))
        a, b = printings._detail(scan)[box], printings._detail(stock)[box]
        keep = scan[box] < VERIFY_GLARE
        if keep.sum() < 0.5 * keep.size:
            continue        # more glare than art
        a, b = a[keep] - a[keep].mean(), b[keep] - b[keep].mean()
        best = max(best, float(a @ b) / (float(np.linalg.norm(a) * np.linalg.norm(b)) + 1e-6))
    return best


def _verify(matcher: Matcher, frame, corners, match: Match, wait: float):
    """Make a match that isn't sure sure (or a near miss a match), when the art of one of
    the closest cards is clearly the scan's: see VERIFY_SURE. Changes match in place."""
    if matcher.pictures is None:
        return
    options = ([(match.card, match.distance)] if match.card is not None else []) + list(match.candidates)
    seen, cards = set(), []
    for card, distance in options:
        if card is not None and _name_key(card.name) not in seen and distance <= config.CANDIDATE_DISTANCE:
            seen.add(_name_key(card.name))
            cards.append(card)
    cards = cards[:VERIFY_MOST]
    if not cards:
        return
    try:
        stock = matcher.pictures.get_all([c.id for c in cards], wait)
        img = warp_card(frame, corners)
        scores = sorted(((art_likeness(img, stock[c.id]), c) for c in cards if c.id in stock),
                        key=lambda t: -t[0])
    except Exception:      # never let this stop a card being read
        applog.problem(log, "Art check skipped")
        return
    if len(scores) < len(cards) or not scores:
        return          # a picture missing: can't say it's ahead of that one
    score, card = scores[0]
    runner_up = scores[1][0] if len(scores) > 1 else 0.0
    if score >= VERIFY_SURE and score - runner_up >= VERIFY_LEAD:
        if match.card is None or match.card.id != card.id:
            match.candidates = [(c, d) for c, d in options if c is not None and c.id != card.id]
        match.card, match.corners, match.confidence, match.verified = card, corners, "sure", score


def _choose_printing(matcher: Matcher, frame, match: Match, wait: float):
    """Note the card's look-alike printings (same art and frame, another set) and, with
    stock pictures to go by, choose among them by the details that differ: see
    printings.py. Changes match in place."""
    corners = match.corners
    if match.distance > PRINTING_NUDGE_OVER:
        # Not a close read: the outline is likely a little off, which hides the small
        # details that tell printings apart, and can leave the right printing out of the
        # look-alikes altogether. Lay it onto the card first.
        better = refine_outline(matcher, frame, corners, match.card.id, PRINTING_NUDGE_STEPS)
        if better is not None:
            corners = better
    card_img = warp_card(frame, corners)
    turned = cv2.rotate(card_img, cv2.ROTATE_180)
    near, far = fingerprint(card_img), fingerprint(turned)
    if (matcher.distance_to(match.card.id, far) or 0) < (matcher.distance_to(match.card.id, near) or 0):
        card_img, near = turned, far            # the card is upside down in the picture
    front, back = (matcher.face_distances(match.card.id, near) if hasattr(matcher, "face_distances")
                   else (None, None))
    if back is not None and front is not None and back < front:
        return      # the back of a double-faced card is up: the stock pictures show fronts
    alike = matcher.lookalikes(match.card.id, near, printings.WINDOW, printings.MOST)
    if len(alike) < 2:
        return
    match.lookalikes = tuple(card_id for card_id, _ in alike)
    if matcher.pictures is None:
        return
    taught = _taught(matcher, match.lookalikes)
    try:
        chosen = printings.pick_printing(card_img, alike, matcher.pictures, wait, taught)
    except Exception:      # never let this stop a card being read
        applog.problem(log, "Printing check skipped")
        return
    if chosen is None:
        # Nothing to go on yet when their pictures are still being fetched: the next look
        # has them (a sort run waits a moment for that before it saves the card).
        coming = getattr(matcher.pictures, "coming", None)
        match.printing_pending = bool(coming and coming(match.lookalikes))
        return
    card_id, match.printing_lead = chosen
    if card_id != match.card.id:
        match.card = matcher.get_card(card_id)


def _taught(matcher: Matcher, card_ids) -> dict[str, list[np.ndarray]]:
    """The scans you taught for these printings, prepared for printings.pick_printing
    (none when they can't be had: the stock pictures then choose on their own)."""
    found = {}
    try:
        for card_id, scans in matcher.learned_scans(list(card_ids), printings.TAUGHT_MOST).items():
            pictures = [p for p in (matcher.pictures.taught(config.CAPTURES_DIR / scan) for scan in scans)
                        if p is not None]
            if pictures:
                found[card_id] = pictures
    except Exception:
        applog.problem(log, "Taught scans left out of the printing check")
    return found


def _sticks_out(corners: np.ndarray, shape, slack: float = 0.01) -> bool:
    """Whether an outline leaves the picture (by more than a hair)."""
    h, w = shape[:2]
    over = slack * _size(corners)
    return bool(corners.min() < -over or corners[:, 0].max() > w - 1 + over or corners[:, 1].max() > h - 1 + over)


def _match(matcher: Matcher, corners, hit: Hit) -> Match:
    conf = confidence_of(hit.distance, hit.margin)
    candidates = [(matcher.get_card(i), d) for i, d in hit.candidates if d <= config.CANDIDATE_DISTANCE]
    if conf is None:
        # Not close enough to call it, but the best guess may still help you pick: offer it first.
        if hit.distance <= config.CANDIDATE_DISTANCE:
            candidates.insert(0, (matcher.get_card(hit.id), hit.distance))
        return Match(corners, None, hit.distance, hit.margin, None, candidates)
    return Match(corners, matcher.get_card(hit.id), hit.distance, hit.margin, conf, candidates)


def identify_crop(matcher: Matcher, card_img) -> Match:
    """Recognize an already straightened card picture (a collected scan, say), with
    the same confidence and candidates as a live card gets."""
    return _match(matcher, None, _rank(matcher, card_img))


def identify(matcher: Matcher, card_img) -> tuple[Card | None, int]:
    """Return (best matching card, distance). Card is None if nothing is close enough."""
    hit = _rank(matcher, card_img)
    if hit.distance > config.MAX_MATCH_DISTANCE:
        return None, hit.distance
    return matcher.get_card(hit.id), hit.distance


def _rank(matcher: Matcher, card_img, plain: Hit | None = None) -> Hit:
    """The closest card to a card picture, looking again with more contrast and without
    glare when it isn't sure. plain: the plain look (_rank_both_ways), if already done."""
    # The card might be upside down, so try both ways and keep the better match.
    best = plain if plain is not None else _rank_both_ways(matcher, card_img)
    if best.distance > config.SURE_DISTANCE:
        # Not sure yet: a dim or foil card often comes closer with its contrast evened out.
        boosted = _rank_both_ways(matcher, boost_contrast(card_img))
        if boosted.distance < best.distance:
            best = boosted
    if best.distance > config.MAX_MATCH_DISTANCE:
        # No match: a foil's glare may be hiding the art. Paint the bright patches over
        # and look again (2026-11-06: 4 of 5 misses on the sorter were foils).
        tamed = tame_glare(card_img)
        if tamed is not None:
            again = _rank_both_ways(matcher, tamed)
            if again.distance < best.distance:
                best = again
    return best


def _rank_both_ways(matcher: Matcher, card_img) -> Hit:
    best: Hit | None = None
    for img in (card_img, cv2.rotate(card_img, cv2.ROTATE_180)):
        hit = matcher.rank(fingerprint(img))
        if best is None or hit.distance < best.distance:
            best = hit
    return best
