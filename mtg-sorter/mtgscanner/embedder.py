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

That catalog stops at the day its maker built it (July 2026 for the one in use). A set that
came out since isn't in it, and the network then can't name any of its cards: on the sorter
they were left to the fingerprint and the name reader, 10-30 s a card and often unread (seen
2026-12-24: 86 of a run's 290 cards were from a November set). So the printings the card
database knows and the catalog doesn't are added here: the network looks at each one's
stock picture once, in the background, and the rows are kept in data/embedder/added.npz.
A stock picture read that way lands within 0.002 of the maker's own row for the same card.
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
ADDED_FILE = "added.npz"
MOST_LEARNED = 20000   # your own scans kept (about 10 MB); the oldest go first
FILL_BATCH = 20        # new printings' rows are put in use and saved this many at a time
FILL_GIVE_UP = 25      # stock pictures that couldn't be had in a row: no internet, try later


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
        self._added_file = Path(catalog).with_name(ADDED_FILE)
        # What was put behind the maker's catalog, to save each kind in its own file (the
        # table itself only ever grows at its end, so a look under way keeps its rows).
        self._added: tuple[list, list] = ([], [])
        self._learned: tuple[list, list] = ([], [])
        self._load(self._added_file, self._added)
        self._load(self._learned_file, self._learned)

    # Your own scans: a card confirmed by hand (named in a sort run, or taught on the Train
    # tab) is kept as one more row of the catalog, so the next copy of it under the same
    # light reads closer to it than to any stock picture.
    def _load(self, file: Path, kept: tuple[list, list]):
        try:
            with np.load(file, allow_pickle=False) as z:
                vectors, ids = np.asarray(z["embeddings"], np.float32), [str(i) for i in z["card_ids"]]
        except (OSError, KeyError, ValueError):
            return
        if len(ids) and len(ids) == len(vectors) and vectors.shape[1:] == self.vectors.shape[1:]:
            self._put(ids, vectors, kept)

    def _put(self, ids: list, vectors: np.ndarray, kept: tuple[list, list]):
        kept[0].extend(ids)
        kept[1].extend(vectors)
        self.vectors = np.concatenate([self.vectors, vectors])
        self.ids = self.ids + list(ids)

    @staticmethod
    def _save(file: Path, ids: list, vectors: list) -> bool:
        tmp = file.with_suffix(".part.npz")
        try:
            np.savez(tmp, embeddings=np.asarray(vectors, np.float32), card_ids=np.array(ids))
            tmp.replace(file)
        except OSError:
            log.exception("Couldn't keep %s", file.name)
            return False
        return True

    @property
    def learned_count(self) -> int:
        return len(self._learned[0])

    @property
    def added_count(self) -> int:
        return len(self._added[0])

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
            self._put([str(card_id)], v[None], self._learned)
            self._views.clear()
            ids, kept = self._learned[0][-MOST_LEARNED:], self._learned[1][-MOST_LEARNED:]
        return self._save(self._learned_file, ids, kept)

    def missing(self, matcher) -> list[str]:
        """The matcher's printings that have no row yet (learned scans don't count: they
        show one copy under one light). Whole new sets first, the one missing most ahead."""
        with self._views_lock:
            have = set(self.ids[:self.catalog_size]) | set(self._added[0])
        todo = [i for i in matcher._rows if i not in have]
        sets = getattr(matcher, "set_codes", None)
        codes = sets() if sets is not None else {}
        if codes:
            total, lacking = {}, {}
            for i in matcher._rows:
                total[codes.get(i)] = total.get(codes.get(i), 0) + 1
            for i in todo:
                lacking[codes.get(i)] = lacking.get(codes.get(i), 0) + 1
            todo.sort(key=lambda i: (-round(lacking[codes.get(i)] / total[codes.get(i)], 1),
                                     -lacking[codes.get(i)], str(codes.get(i))))
        return todo

    def add(self, pictures: list[tuple[str, np.ndarray]]) -> int:
        """Rows for printings the catalog lacks, from their upright stock pictures."""
        rows = [(str(i), self.vector(img)) for i, img in pictures if img is not None and img.size]
        if not rows:
            return 0
        with self._views_lock:
            self._put([i for i, _ in rows], np.stack([v for _, v in rows]), self._added)
            self._views.clear()
            ids, kept = list(self._added[0]), list(self._added[1])
        self._save(self._added_file, ids, kept)
        return len(rows)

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


def _fetch(url: str, dest: Path, sha256: str | None = None):
    """Download `url` to `dest`. With `sha256` the file has to be that very file, or it is
    thrown away: a download cut short, or a file that was changed where it is kept."""
    import hashlib

    import requests
    tmp = dest.with_suffix(dest.suffix + ".part")
    seen = hashlib.sha256()
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                seen.update(chunk)
    if sha256 and seen.hexdigest() != sha256.lower():
        tmp.unlink(missing_ok=True)
        raise ValueError(f"The download of {dest.name} isn't the file this app was made for (its checksum differs)")
    tmp.replace(dest)


def _load():
    global _embedder
    try:
        folder = _folder()
        folder.mkdir(parents=True, exist_ok=True)
        model, catalog = folder / "model.onnx", folder / "catalog.npz"
        for url, dest, sha256 in ((config.EMBED_MODEL_URL, model, getattr(config, "EMBED_MODEL_SHA256", None)),
                                  (config.EMBED_CATALOG_URL, catalog, getattr(config, "EMBED_CATALOG_SHA256", None))):
            if not dest.exists():
                log.info("Fetching %s", url)
                _fetch(url, dest, sha256)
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
            "printings": _embedder.catalog_size + _embedder.added_count if _embedder is not None else 0,
            "added": _embedder.added_count if _embedder is not None else 0,
            "to_add": _fill["left"],
            # printings a whole pass left without a row (their pictures couldn't be had)
            "behind": _fill["behind"],
            "learned": _embedder.learned_count if _embedder is not None else 0}


_fill = {"started": False, "left": None, "behind": 0}


def fill(matcher, fetch=None, wait=time.sleep) -> bool:
    """Start adding the printings the catalog lacks (new sets), in the background: once per
    start of the app, and again every EMBED_FILL_AGAIN hours for cards the database got
    since. True when it was started now."""
    if not getattr(config, "EMBEDDER", False) or not getattr(config, "EMBED_FILL", True):
        return False
    with _lock:
        if _fill["started"]:
            return False
        _fill["started"] = True
    if fetch is None:
        from .printings import StockPictures
        fetch = StockPictures._download

    def work():
        waited = 0.0
        while get() is None:            # still fetching the model, or it can't be loaded
            if waited > 3600:
                return
            wait(5.0)
            waited += 5.0
        while True:
            try:
                fill_once(get(), matcher, fetch, wait)
            except Exception:
                log.exception("Adding new printings to the recognizer stopped")
            wait(3600.0 * float(getattr(config, "EMBED_FILL_AGAIN", 6.0)))
    threading.Thread(target=work, name="embedder-fill", daemon=True).start()
    return True


def fill_once(net: Embedder, matcher, fetch, wait=time.sleep) -> int:
    """One pass over the printings without a row. A picture that can't be had is left for
    the next pass; many in a row (no internet) end this one."""
    todo = net.missing(matcher)
    _fill["left"] = len(todo)
    if todo:
        log.info("Recognizer: %d printings aren't in its catalog, adding them", len(todo))
    batch, added, failed = [], 0, 0
    pause = float(getattr(config, "EMBED_FILL_PAUSE", 0.25))
    for n, card_id in enumerate(todo):
        picture = None
        try:
            data = fetch(card_id)
            picture = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        except Exception:
            picture = None
        if picture is None:
            failed += 1
            if failed >= FILL_GIVE_UP:
                break
        else:
            failed = 0
            batch.append((card_id, picture))
        if len(batch) >= FILL_BATCH or (batch and n == len(todo) - 1):
            added += net.add(batch)
            batch = []
        _fill["left"] = len(todo) - n - 1 + len(batch)
        if pause:
            wait(pause)
    if batch:
        added += net.add(batch)
    _fill["left"] = _fill["behind"] = max(0, len(todo) - added)
    if added:
        log.info("Recognizer: %d printings added", added)
    return added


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
