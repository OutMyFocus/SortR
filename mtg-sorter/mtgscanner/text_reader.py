"""Reading one line of text off a card (its name) with RapidOCR.

Tesseract read the sorter's unread cards' names as noise ("ee oe ee", 2026-12-20): it
wants clean black letters, and a card's name bar under the light bars, foil or not, is
anything but. RapidOCR's line reader (the PP-OCR models, run by onnxruntime) is trained on
photos of text. On the same 55 cards, given the name strip of a clean crop, it read about
35 names well enough to find the card, in under 0.1 s each.

Only its line reader is used (no text finding): where the name stands is known. It comes
from the rapidocr package (version 3, any Python from 3.8; it fetches its models the first
time), or the older rapidocr_onnxruntime (Python 3.12 and before). Without either nothing
here reads anything and card_name.py falls back to Tesseract.
"""

import logging
import threading

import numpy as np

log = logging.getLogger(__name__)

_engine: list = []
_lock = threading.Lock()


def _get():
    with _lock:
        if not _engine:
            engine = None
            for package in ("rapidocr", "rapidocr_onnxruntime"):
                try:
                    engine = __import__(package, fromlist=["RapidOCR"]).RapidOCR()
                    break
                except Exception as e:     # not installed, or its models won't load
                    log.info("RapidOCR (%s) isn't available: %s", package, e)
            _engine.append(engine)
        return _engine[0]


def available() -> bool:
    return _get() is not None


def read_line(img: np.ndarray) -> tuple[str, float]:
    """(the text, how sure 0-1) of a picture holding one line of text, "" when none."""
    engine = _get()
    if engine is None or img is None or img.size == 0:
        return "", 0.0
    try:
        with _lock:
            found = engine(img, use_det=False, use_cls=False, use_rec=True)
    except Exception:
        log.exception("RapidOCR failed on a line")
        return "", 0.0
    if hasattr(found, "txts"):          # rapidocr 3: an object with the lines and their scores
        if not found.txts:
            return "", 0.0
        text, score = found.txts[0], (found.scores or [0.0])[0]
    else:                               # rapidocr_onnxruntime: (list of (text, score), times)
        found = found[0] if isinstance(found, tuple) else found
        if not found:
            return "", 0.0
        text, score = found[0][0], found[0][1]
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = 0.0
    return str(text).strip(), score
