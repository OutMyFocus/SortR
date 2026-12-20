"""Reading one line of text off a card (its name) with RapidOCR.

Tesseract read the sorter's unread cards' names as noise ("ee oe ee", 2026-12-20): it
wants clean black letters, and a card's name bar under the light bars, foil or not, is
anything but. RapidOCR's line reader (the PP-OCR models, run by onnxruntime) is trained on
photos of text. On the same 55 cards, given the name strip of a clean crop, it read about
35 names well enough to find the card, in under 0.1 s each.

Only its line reader is used (no text finding): where the name stands is known. Without
the rapidocr_onnxruntime package nothing here reads anything and card_name.py falls back
to Tesseract.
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
            try:
                from rapidocr_onnxruntime import RapidOCR
                _engine.append(RapidOCR())
            except Exception as e:     # not installed, or its models won't load
                log.info("RapidOCR isn't available (%s): names are read by Tesseract", e)
                _engine.append(None)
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
            found, _ = engine(img, use_det=False, use_cls=False)
    except Exception:
        log.exception("RapidOCR failed on a line")
        return "", 0.0
    if not found:
        return "", 0.0
    text, score = found[0][0], found[0][1]
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = 0.0
    return str(text).strip(), score
