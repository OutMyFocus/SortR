"""Recognizing a card with a small neural network instead of its fingerprint.

The fingerprint (vision.py) compares the scan with one stock picture per printing, bit for
bit. On the sorter's bed that falls short: glare, a foil's rainbow, the colour of the light
and a black border on the black bed move the scan 85-100 bits from its own card, past the
78 that counts as a match. On 55 cards the sorter left unread (2026-12-17 to 12-20) the
fingerprint found 11, even on a clean crop.

Milo (https://huggingface.co/HanClinto/milo) is a 5 MB network trained on Scryfall's
pictures to give every card 128 numbers that stay alike under exactly those changes. Its
maker publishes those numbers for every printing (a catalog of about 110,000), so nothing
has to be built here. On the same 55 cards it found 46, and none of the ones it was sure of
(a lead of EMBED_SURE_MARGIN over the closest other card) were wrong. On the Pi 5 one look
takes about 0.3 s.

Both files are fetched once into data/embedder/ the first time they're needed (in the
background: until they're there the fingerprint reads alone). Milo is licensed AGPL-3.0 by
its maker; it isn't part of this repository. Without onnxruntime, or with EMBEDDER = False,
nothing changes.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import config

log = logging.getLogger(__name__)

SIZE = 448
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)
TOP = 40           # closest printings looked through for the margin and the look-alikes
LEARNED_FILE = "learned.npz"
MOST_LEARNED = 20000   # your own scans kept (about 10 MB); the oldest go first


@dataclass
class Look:
    """What the network makes of one straightened card."""
    id: str                       # the closest printing
    likeness: float               # -1 to 1: how alike (cosine)
    margin: float                 # lead over the closest printing of a different card
    upside_down: bool             # the card lay head down in the picture
    candidates: list[tuple[str, float]] = field(default_factory=list)  # next-closest other cards (id, likeness)
    printings: list[tuple[str, float]] = field(default_factory=list)   # this card's printings nearly as close
    named: bool = False           # the card's name, read off the picture, is this card's

    @property
    def leads(self) -> bool:
        """Clearly ahead of every other card, and alike enough to be checked by its name."""
        return self.margin >= config.EMBED_SURE_MARGIN and self.likeness >= config.EMBED_CHECK_LEAST

    @property
    def sure(self) -> bool:
        return self.leads and (self.likeness >= config.EMBED_LEAST or self.named)


def _folder() -> Path:
    return config.DATA_DIR / "embedder"


class Embedder:
    def __init__(self, model: Path, catalog: Path, threads: int = 2, session=None):
        if session is None:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = max(1, int(threads))
            session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.session = session
        self.input = session.get_inputs()[0].name
        with np.load(catalog, allow_pickle=False) as z:
            self.vectors = np.ascontiguousarray(z["embeddings"], dtype=np.float32)
            self.ids = [str(i) for i in z["card_ids"]]
        self.catalog_size = len(self.ids)
        self._views: dict = {}
        self._views_lock = threading.Lock()
        self._learned_file = Path(catalog).with_name(LEARNED_FILE)
        self._load_learned()

    # Your own scans: a card confirmed by hand (named in a sort run, or taught on the Train
    # tab) is kept as one more row of the catalog, so the next copy of it under the same
    # light reads closer to it than to any stock picture.
    def _load_learned(self):
        try:
            with np.load(self._learned_file, allow_pickle=False) as z:
                vectors, ids = np.asarray(z["embeddings"], np.float32), [str(i) for i in z["card_ids"]]
        except (OSError, KeyError, ValueError):
            return
        if len(ids) and vectors.shape[1:] == self.vectors.shape[1:]:
            self.vectors = np.concatenate([self.vectors, vectors])
            self.ids = self.ids + ids

    @property
    def learned_count(self) -> int:
        return len(self.ids) - self.catalog_size

    def learn(self, card_id: str, card_bgr: np.ndarray) -> bool:
        """Keep this straightened picture of a card as one more catalog row (either way up:
        it is turned to match the card's stock picture)."""
        vectors = [self.vector(card_bgr), self.vector(cv2.rotate(card_bgr, cv2.ROTATE_180))]
        try:
            own = self.vectors[self.ids.index(card_id)]
            v = max(vectors, key=lambda x: float(x @ own))
        except ValueError:          # a printing the catalog doesn't have: as it lies
            v = vectors[0]
        with self._views_lock:
            self.vectors = np.concatenate([self.vectors, v[None]])
            self.ids = self.ids + [str(card_id)]
            self._views.clear()
            learned_ids = self.ids[self.catalog_size:][-MOST_LEARNED:]
            learned = self.vectors[self.catalog_size:][-MOST_LEARNED:]
        tmp = self._learned_file.with_suffix(".part.npz")
        try:
            np.savez(tmp, embeddings=learned, card_ids=np.array(learned_ids))
            tmp.replace(self._learned_file)
        except OSError:
            log.exception("Couldn't keep the learned scans")
            return False
        return True

    def vector(self, card_bgr: np.ndarray) -> np.ndarray:
        """The 128 numbers of an upright, straightened card picture (OpenCV's BGR)."""
        img = cv2.resize(card_bgr, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)
        x = (cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - _MEAN) / _STD
        out = self.session.run(None, {self.input: x.transpose(2, 0, 1)[None].astype(np.float32)})[0]
        v = np.asarray(out, np.float32).reshape(-1)
        return v / (float(np.linalg.norm(v)) + 1e-9)

    def _view(self, matcher):
        """For each catalog row, the name number the matcher gives its card, or -1 when the
        matcher doesn't know it (a pile's matcher knows only its sets; a brand-new set may
        not be in the database yet). Kept per matcher table, made again when it changes."""
        table = matcher._table
        key = id(matcher)
        with self._views_lock:
            got = self._views.get(key)
            if got is not None and got[0] is table and len(got[1]) == len(self.ids):
                return got[1]
            ids = self.ids
        rows, names = matcher._rows, table[2]
        numbers = np.fromiter((names[rows[i]] if i in rows else -1 for i in ids),
                              dtype=np.int64, count=len(ids))
        with self._views_lock:
            if len(self._views) > 16:
                self._views.clear()
            self._views[key] = (table, numbers)
        return numbers

    def look(self, matcher, card_bgr: np.ndarray, both_ways: bool = True) -> Look | None:
        """The printing among the matcher's cards that this card is most like, either way up."""
        numbers = self._view(matcher)
        vectors = self.vectors[:len(numbers)]
        known = numbers >= 0
        if not known.any():
            return None
        best = None
        pictures = (card_bgr, cv2.rotate(card_bgr, cv2.ROTATE_180)) if both_ways else (card_bgr,)
        for turned, img in enumerate(pictures):
            sims = vectors @ self.vector(img)
            sims = np.where(known, sims, -2.0)
            if best is None or sims.max() > best[0].max():
                best = (sims, bool(turned))
            if not turned and both_ways:
                # Upright and already clearly ahead: no need to look the other way up.
                top = self._summary(best[0], numbers)
                if top.margin >= config.EMBED_SURE_MARGIN and top.likeness >= config.EMBED_LEAST:
                    top.upside_down = False
                    return top
        look = self._summary(best[0], numbers)
        look.upside_down = best[1]
        return look

    def _summary(self, sims: np.ndarray, numbers: np.ndarray) -> Look:
        k = min(TOP, len(sims))
        order = np.argpartition(-sims, k - 1)[:k]
        order = order[np.argsort(-sims[order])]
        first = int(order[0])
        name = numbers[first]
        likeness = float(sims[first])
        others, same, seen = [], [], {name}
        for i in order[1:]:
            i = int(i)
            if sims[i] <= -2.0:
                break
            if numbers[i] == name:
                if likeness - float(sims[i]) <= config.EMBED_PRINTING_WINDOW:
                    same.append((self.ids[i], float(sims[i])))
            elif numbers[i] not in seen:
                seen.add(numbers[i])
                others.append((self.ids[i], float(sims[i])))
        runner_up = others[0][1] if others else -1.0
        return Look(self.ids[first], likeness, likeness - runner_up, False, others[:5],
                    [(self.ids[first], likeness), *same])


_embedder: Embedder | None = None
_state = {"loading": False, "failed": None, "tried": 0.0}
_lock = threading.Lock()


def _fetch(url: str, dest: Path):
    import requests
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    tmp.replace(dest)


def _load():
    global _embedder
    try:
        folder = _folder()
        folder.mkdir(parents=True, exist_ok=True)
        model, catalog = folder / "model.onnx", folder / "catalog.npz"
        for url, dest in ((config.EMBED_MODEL_URL, model), (config.EMBED_CATALOG_URL, catalog)):
            if not dest.exists():
                log.info("Fetching %s", url)
                _fetch(url, dest)
        _embedder = Embedder(model, catalog, config.EMBED_THREADS)
        log.info("Card recognizer ready: %d printings", len(_embedder.ids))
    except Exception as e:      # never stops the app: the fingerprint reads alone
        _state["failed"] = str(e)
        log.exception("The card recognizer couldn't be loaded; the fingerprint reads alone")
    finally:
        _state["loading"] = False


def get() -> Embedder | None:
    """The loaded network, or None (not wanted, no onnxruntime, or still loading: it is
    then started in the background, and tried again at most every 10 minutes on failure)."""
    if _embedder is not None or not getattr(config, "EMBEDDER", False):
        return _embedder
    with _lock:
        if _state["loading"] or time.monotonic() - _state["tried"] < (600 if _state["failed"] else 0):
            return None
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            _state["failed"], _state["tried"] = "onnxruntime isn't installed", time.monotonic()
            return None
        _state["loading"], _state["failed"], _state["tried"] = True, None, time.monotonic()
    threading.Thread(target=_load, name="embedder", daemon=True).start()
    return None


def status() -> dict:
    """For the health page."""
    return {"on": bool(getattr(config, "EMBEDDER", False)), "ready": _embedder is not None,
            "loading": _state["loading"], "problem": _state["failed"],
            "printings": _embedder.catalog_size if _embedder is not None else 0,
            "learned": _embedder.learned_count if _embedder is not None else 0}


def learn(card_id: str, card_bgr: np.ndarray | None = None, frame=None, corners=None):
    """Keep a card confirmed by hand as one more catalog row, in the background (a look
    takes the Pi about 0.6 s). Nothing when the network isn't in use."""
    net = get()
    if net is None or not card_id or not getattr(config, "EMBED_LEARN", True):
        return

    def work():
        try:
            img = card_bgr
            if img is None and frame is not None and corners is not None:
                from .vision import warp_card
                img = warp_card(frame, np.asarray(corners, np.float32))
            if img is not None and img.size:
                net.learn(card_id, img)
        except Exception:
            log.exception("Couldn't learn a scan")
    threading.Thread(target=work, name="embedder-learn", daemon=True).start()


def timing(name: str, default: float) -> float:
    """config's `name` (a sort run's wait), shortened to config.EMBED_TIMINGS while the
    network reads cards."""
    value = float(getattr(config, name, default))
    if get() is not None:
        value = min(value, float(getattr(config, "EMBED_TIMINGS", {}).get(name, value)))
    return value
