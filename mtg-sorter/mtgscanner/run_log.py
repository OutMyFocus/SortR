"""A record of every sort run, kept on the sorter: each card's result and timings, and
for every card that wasn't read the picture the scanner made of it and the plain picture
from the camera.

A run's table and pictures used to be gone with the next run or the next restart, so a
run nobody watched left nothing to learn from ("cards are never recognized", Nic,
2026-12-14; 2026-12-16: every run should be looked at, also afterwards). The last
config.SORT_RUNS_KEPT runs are kept in <data folder>/sort_runs/<start time>/:

    run.json     what GET /api/machine/sort answered at the end (written every few cards too)
    12.jpg       card 12 wasn't read: what the scanner saw and the outlines it tried
    12-raw.jpg   ...and the camera's picture as it was

A run that sorted without saving (sort only) can still be added to the collection later
from its record (run_add.py): the cards added get "added" (when), a run nobody wants
added gets "left".
"""

import json
import logging
import re
import shutil
import time
from pathlib import Path

import cv2

from . import config

log = logging.getLogger(__name__)

_ID = re.compile(r"^\d{8}-\d{6}$")
_PICTURE = re.compile(r"^\d{1,4}(-raw)?\.jpg$")
WRITE_EVERY = 5          # cards between two writes of run.json while the run goes


def folder() -> Path:
    return Path(config.DATA_DIR) / "sort_runs"


class RunLog:
    """One run's folder. Nothing here may stop a run: every failure is only logged."""

    def __init__(self, started_at: float | None = None, version: str | None = None):
        self.id = time.strftime("%Y%m%d-%H%M%S", time.localtime(started_at or time.time()))
        self.path = folder() / self.id
        self.version = version
        self._written = 0
        try:
            self.path.mkdir(parents=True, exist_ok=True)
        except OSError:
            log.exception("Couldn't make a folder for this run's record")
        prune()

    def picture(self, n: int, jpeg: bytes | None, frame=None):
        """Card `n` wasn't read: its marked-up picture, and the camera's own (`frame`)."""
        try:
            if jpeg:
                (self.path / f"{int(n)}.jpg").write_bytes(jpeg)
            if frame is not None:
                ok, raw = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
                if ok:
                    (self.path / f"{int(n)}-raw.jpg").write_bytes(raw.tobytes())
        except Exception:
            log.exception("Couldn't keep the picture of card %s", n)

    def write(self, state: dict, final: bool = False):
        """The run so far. Every WRITE_EVERY cards, and at the end (`final`)."""
        cards = state.get("cards") or []
        if not final and len(cards) - self._written < WRITE_EVERY:
            return
        self._written = len(cards)
        out = {k: v for k, v in state.items() if k != "waiting"}
        out.update({"id": self.id, "version": self.version, "written_at": time.time(),
                    "cards": [{k: v for k, v in c.items() if not k.startswith("_")} for c in cards]})
        try:
            tmp = self.path / "run.json.tmp"
            tmp.write_text(json.dumps(out, default=str))
            tmp.replace(self.path / "run.json")
        except Exception:
            log.exception("Couldn't write this run's record")


def prune(keep: int | None = None):
    keep = int(getattr(config, "SORT_RUNS_KEPT", 40)) if keep is None else keep
    try:
        old = sorted(p for p in folder().iterdir() if p.is_dir() and _ID.match(p.name))[:-keep or None]
    except OSError:
        return
    for p in old if keep > 0 else []:
        shutil.rmtree(p, ignore_errors=True)


def read(run_id: str) -> dict | None:
    if not _ID.match(str(run_id)):
        return None
    try:
        run = json.loads((folder() / run_id / "run.json").read_text())
    except (OSError, ValueError):
        return None
    try:
        run["pictures"] = sorted(p.name for p in (folder() / run_id).iterdir() if _PICTURE.match(p.name))
    except OSError:
        run["pictures"] = []
    return run


def unsaved(run: dict) -> list[dict]:
    """The cards of a run that were read and dropped in their bins but not saved (sort
    only), and not added to the collection since. None for a later step of sorting in
    passes: step 1 saved those cards."""
    if run.get("saved_before"):
        return []
    return [c for c in run.get("cards") or []
            if isinstance(c, dict) and c.get("status") == "saved" and c.get("resort") and not c.get("added")
            and not c.get("traded")]


def rewrite(run_id: str, run: dict) -> bool:
    """Write a kept run's record again (cards marked as added). False when it couldn't."""
    if not _ID.match(str(run_id)):
        return False
    path = folder() / run_id
    try:
        tmp = path / "run.json.tmp"
        tmp.write_text(json.dumps({k: v for k, v in run.items() if k != "pictures"}, default=str))
        tmp.replace(path / "run.json")
        return True
    except OSError:
        log.exception("Couldn't write the record of run %s again", run_id)
        return False


def runs() -> list[dict]:
    """The runs kept, newest first: when, how many cards, how many saved and unread, how
    long it took and why it ended; and for a run that didn't save its cards, how many
    could still be added (to_add) and how many were (added)."""
    out = []
    try:
        ids = sorted((p.name for p in folder().iterdir() if p.is_dir() and _ID.match(p.name)), reverse=True)
    except OSError:
        return out
    for run_id in ids:
        run = read(run_id)
        if run is None:
            continue
        cards = run.get("cards") or []
        saved = sum(1 for c in cards if c.get("status") == "saved")
        seconds = round((run.get("written_at") or 0) - (run.get("started_at") or 0)) if run.get("started_at") else None
        out.append({"id": run_id, "started_at": run.get("started_at"), "cards": len(cards), "saved": saved,
                    "unread": sum(1 for c in cards if c.get("status") in ("unknown", "unsure")),
                    "seconds": seconds, "done": run.get("done"), "running": bool(run.get("running")),
                    "version": run.get("version"), "pictures": len(run.get("pictures") or []),
                    "save": run.get("save"), "to_add": len(unsaved(run)),
                    "added": sum(1 for c in cards if c.get("added")), "left": bool(run.get("left")),
                    # the run report: what the cards it read are worth, and its pace
                    "value": round(sum(float(c.get("price") or 0) for c in cards if c.get("status") == "saved"), 2),
                    "per_hour": round(len(cards) * 3600 / seconds) if seconds and cards else None,
                    "bins": _bins(cards)})
    return out


def _bins(cards: list) -> dict:
    """How many cards each bin got: {"1": 40, "2": 12}."""
    out: dict[str, int] = {}
    for c in cards:
        if isinstance(c, dict) and c.get("bin") is not None:
            out[str(c["bin"])] = out.get(str(c["bin"]), 0) + 1
    return dict(sorted(out.items()))


def picture(run_id: str, name: str) -> bytes | None:
    if not _ID.match(str(run_id)) or not _PICTURE.match(str(name)):
        return None
    try:
        return (folder() / run_id / name).read_bytes()
    except OSError:
        return None
