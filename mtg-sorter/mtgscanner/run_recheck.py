"""Reading a kept sort run's unread cards again, from the pictures the run kept of them.

A card the sorter couldn't read goes to the unread bin, and its picture stays with the
run's record (run_log.py). Once the recognizer gets better (a new version, scans it learned
since), those pictures say what the cards were: the Machine page's past runs offer "Read
again" for a run with unread cards, and list what each now reads as, sure or not. Nothing
is saved or changed: the cards are in the unread bin, and are put in again as usual.

On the server this runs on the server's own processor with the pictures fetched from the
sorter, which is several times quicker than the Pi.
"""

import logging
import re
import time

import cv2
import numpy as np

from . import embedder
from .recognize import identify_outlines

log = logging.getLogger(__name__)

_RAW = re.compile(r"^(\d{1,4})-raw\.jpg$")
SECONDS_A_CARD = 2.0
GUESS_SIZES = (0.55, 0.5, 0.6)    # a card's height as a share of the picture's longer side (0.55 on the Mault sorter, 2026-12-20)


def _outline_groups(frame, view: dict | None, scanner) -> list[list[np.ndarray]]:
    """Where a card may lie in a picture of the run, best guess first: the run's card spot
    and bed box (kept in its record since 2026-12-20), else this app's; card-sized boxes in
    the middle of the picture when neither is known (a run kept before then, read on the
    server); then any card-shaped outline found in the picture."""
    from .vision import _looks_like_card, find_card_candidates
    h, w = frame.shape[:2]
    view = view or {}
    spot = view.get("card_spot")
    if spot is None and getattr(scanner, "card_spot", None) is not None:
        spot = scanner.card_spot
    bed = view.get("bed_box") or getattr(scanner, "bed_box", None)
    groups = []
    known = []
    if spot is not None:
        known.append((np.asarray(spot, np.float32) * np.array([w, h], np.float32)).astype(np.float32))
    if bed:
        x0, y0, x1, y1 = bed[0] * w, bed[1] * h, bed[2] * w, bed[3] * h
        known.append(np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32))
    if known:
        groups.append(known)
    if spot is None:
        for share in GUESS_SIZES:
            ch = share * max(h, w)
            cw = ch * 63 / 88
            if h < w:
                cw, ch = ch, cw
            cx, cy = w / 2, h / 2
            groups.append([np.array([[cx - cw / 2, cy - ch / 2], [cx + cw / 2, cy - ch / 2],
                                     [cx + cw / 2, cy + ch / 2], [cx - cw / 2, cy + ch / 2]], np.float32)])
    try:
        found = [o for o in find_card_candidates(frame) if _looks_like_card(o)][:3]
    except Exception:
        found = []
    if found:
        groups.append(found)
    return groups


def _row(card, how: str, confidence: str | None, likeness=None) -> dict:
    return {"id": card.id, "name": card.name, "set": card.set_code, "set_name": card.set_name,
            "number": card.collector_number, "how": how, "confidence": confidence, "likeness": likeness}


def recheck(record: dict, picture, scanner) -> dict:
    """{"cards": [{"n", "picture", "read": {...} | None}], "recognizer": "network" | "fingerprint"}
    for each unread card of the run whose picture was kept. `picture(name)`: its JPEG bytes."""
    from . import card_name
    reading = getattr(scanner, "reading", None)
    matcher = reading() if callable(reading) else scanner.matcher
    names = sorted((p for p in record.get("pictures") or [] if _RAW.match(p)), key=lambda p: int(_RAW.match(p).group(1)))
    out = []
    for name in names:
        n = int(_RAW.match(name).group(1))
        row = {"n": n, "picture": name.replace("-raw", ""), "read": None}
        out.append(row)
        jpeg = picture(name)
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR) if jpeg else None
        if frame is None:
            continue
        groups = _outline_groups(frame, record.get("view"), scanner)
        best = None
        for outlines in groups:
            match = identify_outlines(matcher, frame, outlines, refine=False, printing=False,
                                      deadline=time.monotonic() + SECONDS_A_CARD)
            if match.card is not None and (best is None or (match.confidence == "sure" and best.confidence != "sure")):
                best = match
            if match.confidence == "sure":
                break
        if best is not None and best.confidence in ("sure", "likely"):
            row["read"] = _row(best.card, "picture", best.confidence, best.likeness)
            continue
        named = card_name.read(matcher, frame, [o for g in groups[:2] for o in g], SECONDS_A_CARD)
        if named is not None:
            row["read"] = _row(named.card, "name", "likely")
        elif best is not None:
            row["read"] = _row(best.card, "picture", "unsure", best.likeness)
    return {"cards": out, "recognizer": "network" if embedder.get() is not None else "fingerprint"}
