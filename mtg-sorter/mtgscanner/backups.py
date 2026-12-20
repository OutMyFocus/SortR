"""Backups the app makes by itself, and the list of the ones it keeps.

The Maintenance page could always make a backup, but only when somebody pressed Download,
and the only copies the app kept on its own were the ones from just before a restore. A
collection is thousands of scans. One bad import, one wrong delete or one file spoiled by a
power cut (the Commander Vault import lost from the Pi on 2026-11-03), and the newest copy
was as old as the last time anyone remembered to make one.

So once a day the app writes data/backups/auto-YYYY-MM-DD.zip: everybody's collection,
decks, wishlist, trades and Places, the prices over time and every setting. That is about
a megabyte, and the last 30 are kept. Once a week the day's backup holds the card database
as well (what the scanner learned from your own scans lives in it) and is called
auto-YYYY-MM-DD-cards.zip; the two newest of those are kept.

They are on the same disk as the data, so they undo mistakes and damaged files, not a dead
disk. For that, download a backup on the Maintenance page and keep it somewhere else, or
set MTG_BACKUP_DIR to a folder on another disk and the daily backups are written there.
MTG_AUTO_BACKUP=off turns the daily backup off.
"""

import logging
import os
import re
import threading
import time
import zipfile
import zlib
from datetime import date, datetime
from pathlib import Path

from . import config, system

log = logging.getLogger(__name__)

AUTO = re.compile(r"auto-(\d{4}-\d{2}-\d{2})(-cards)?\.zip")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.zip")   # a file's name and nothing else
KEEP_DAYS = 30          # daily backups kept
KEEP_WITH_CARDS = 2     # of those with the card database in them
CARDS_EVERY = 7         # days between two backups that hold the card database
FIRST_WAIT = 10 * 60    # seconds after the app starts before the first one: let it settle
CHECK_EVERY = 15 * 60   # then this often: is today's there yet?
LATE = 2                # days without one before the Maintenance page says so
KINDS = {"auto": "Daily backup", "before-update": "Before an update", "before-restore": "Before a restore",
         "before-accounts": "Before accounts were turned on"}
VERSION_FILE = "last-version.txt"   # in data/backups: the app version that last started here

_making = threading.Lock()   # one at a time, by itself or by the button
_last_error: list[str] = []  # why the last try by itself failed, for the Maintenance page


def on() -> bool:
    return (os.environ.get("MTG_AUTO_BACKUP") or "").strip().lower() not in ("0", "off", "no", "false")


def folder() -> Path:
    """Where the daily backups go: data/backups, or MTG_BACKUP_DIR."""
    extra = (os.environ.get("MTG_BACKUP_DIR") or "").strip()
    return Path(extra) if extra else system.BACKUP_DIR


def _folders() -> list[Path]:
    return list(dict.fromkeys([folder(), system.BACKUP_DIR]))


def _day(name: str) -> date | None:
    m = AUTO.fullmatch(name)
    try:
        return date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def _autos() -> list[Path]:
    """The daily backups, oldest first."""
    try:
        found = [p for p in folder().iterdir() if _day(p.name)]
    except OSError:
        return []
    return sorted(found, key=lambda p: (_day(p.name), p.name))


def kept() -> list[dict]:
    """Every backup kept on this machine, newest first."""
    out = []
    for where in _folders():
        try:
            files = [p for p in where.iterdir() if NAME.fullmatch(p.name) and p.is_file()]
        except OSError:
            continue
        for p in files:
            try:
                st = p.stat()
                with zipfile.ZipFile(p) as z:
                    cards = "cards.db" in z.namelist()
                    facts = system.backup_facts(z)
            except (OSError, zipfile.BadZipFile):
                continue   # half written, or not a zip at all: nothing to offer
            kind = "auto" if _day(p.name) else next((k for k in KINDS if p.name.startswith(k + "-")), "other")
            out.append({"name": p.name, "kind": kind, "label": KINDS.get(kind, "Kept here"),
                        "made": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        "bytes": st.st_size, "cards": cards,
                        # read back in full when it was made (older ones weren't, or not by this)
                        "checked": bool(facts.get("checked")), "card_count": facts.get("cards")})
    out.sort(key=lambda b: b["made"], reverse=True)
    return out


def find(name: str) -> Path | None:
    """The kept backup with this name. Only a plain file name: never a path."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        return None
    for where in _folders():
        path = where / name
        if path.is_file():
            return path
    return None


def _cards_due(today: date) -> bool:
    """True when no kept backup from the last CARDS_EVERY days holds the card database."""
    days = [_day(p.name) for p in _autos() if p.name.endswith("-cards.zip")]
    return not any(0 <= (today - d).days < CARDS_EVERY for d in days)


def _without_cards(path: Path) -> Path:
    """The same day's backup with the card database taken out, under the plain name. The
    day stays in the list; only the big part goes."""
    dest = path.with_name(path.name.replace("-cards.zip", ".zip"))
    if dest.exists():        # that day has its small one already
        path.unlink(missing_ok=True)
        return dest
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        made = path.stat()
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            out.comment = src.comment
            for m in src.infolist():
                if not m.filename.startswith("cards.db"):
                    out.writestr(m, src.read(m))
        os.utime(tmp, (made.st_atime, made.st_mtime))   # still the day it was made
        os.replace(tmp, dest)
        path.unlink()
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
        tmp.unlink(missing_ok=True)
        return path          # can't be read: leave it be, it goes when it's 30 backups old
    return dest


def prune():
    """Keep the last KEEP_DAYS backups, and the card database only in the newest KEEP_WITH_CARDS."""
    autos = _autos()
    for old in autos[:-KEEP_DAYS]:
        old.unlink(missing_ok=True)
    with_cards = [p for p in autos[-KEEP_DAYS:] if p.name.endswith("-cards.zip")]
    for old in with_cards[:-KEEP_WITH_CARDS]:
        _without_cards(old)
    for half in folder().glob("auto-*.zip.tmp"):    # cut off by a restart
        try:
            if time.time() - half.stat().st_mtime > 3600:
                half.unlink()
        except OSError:
            pass


def make(today: date | None = None, with_cards: bool | None = None) -> Path:
    """Write today's backup (again, if there is one already) and return where it is.
    Raises OSError when it can't be written; what was kept before stays as it was."""
    today = today or date.today()
    with _making:
        where = folder()
        where.mkdir(parents=True, exist_ok=True)
        if with_cards is None:   # once a week; and today's stays whole if it was made whole
            with_cards = _cards_due(today) or (where / f"auto-{today.isoformat()}-cards.zip").exists()
        dest = where / f"auto-{today.isoformat()}{'-cards' if with_cards else ''}.zip"
        system.save_backup(dest, with_cards=with_cards)   # read back before it counts
        if with_cards:   # it holds everything today's small one does
            (where / f"auto-{today.isoformat()}.zip").unlink(missing_ok=True)
        prune()
        return dest


def last_good() -> dict | None:
    """The newest backup that was read back in full when it was made, for Home."""
    good = [b for b in kept() if b["checked"]]
    if not good:
        return None
    b = good[0]
    return {"made": b["made"], "label": b["label"], "cards": b["card_count"], "kept": len(good),
            "late": (date.today() - datetime.fromisoformat(b["made"]).date()).days >= LATE,
            "error": _last_error[0] if _last_error else ""}


def _has_data() -> bool:
    return any((config.DATA_DIR / n).exists() for n in ("collection.csv", "users"))


def before_update(version: str | None = None) -> Path | None:
    """At the first start of a new version, before anything is changed: a checked backup of
    everything but the card database (which the new version doesn't touch, and which is most
    of the size), kept as before-update-... (the last 5). An update that spoils a file, or a
    picture written half by a power cut, then has a way back. Only for real versions (the
    image's MTG_VERSION), not for runs from the source. Never raises."""
    version = version if version is not None else (os.environ.get("MTG_VERSION") or "").strip()[:7]
    if not version or demo_on():
        return None
    record = system.BACKUP_DIR / VERSION_FILE
    try:
        last = record.read_text().strip()
    except OSError:
        last = ""
    if last == version:
        return None
    path = None
    if _has_data():
        try:
            with _making:
                path = system.save_kept("before-update", with_cards=False)
            log.info("Backup before the update to %s: %s", version, path.name)
        except Exception as e:
            log.warning("The backup before the update couldn't be made: %s", e)
            _last_error[:] = [str(e) or type(e).__name__]
            return None   # try again at the next start
    try:
        system.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        record.write_text(version + "\n")
    except OSError:
        pass
    return path


def demo_on() -> bool:
    try:
        from . import demo
        return bool(demo.ON)
    except Exception:
        return False


def newest_day() -> date | None:
    autos = _autos()
    return _day(autos[-1].name) if autos else None


def due(today: date | None = None) -> bool:
    return on() and newest_day() != (today or date.today())


def check() -> dict | None:
    """The Maintenance page's line about backups."""
    if not on():
        return system.check("backups", "Backups", "off", "The daily backup is switched off (MTG_AUTO_BACKUP).",
                            "Download a backup below now and then, and keep it on another computer.")
    autos = _autos()
    where = "" if folder() == system.BACKUP_DIR else f" in {folder()}"
    if not autos:
        if _last_error:
            return system.check("backups", "Backups", "warn", "The daily backup couldn't be made: " + _last_error[0],
                                "Check that the disk isn't full. Download a backup below to be safe.")
        return system.check("backups", "Backups", "ok", "The first daily backup is made within the hour, "
                            f"then one a day{where}.")
    last = _day(autos[-1].name)
    age = (date.today() - last).days
    when = "today" if age <= 0 else "yesterday" if age == 1 else f"{age} days ago"
    if age >= LATE:
        why = (" The last try failed: " + _last_error[0]) if _last_error else ""
        return system.check("backups", "Backups", "warn", f"The last daily backup is from {when}.{why}",
                            "Check that the disk isn't full. Download a backup below to be safe.")
    return system.check("backups", "Backups", "ok",
                        f"Backed up {when}. {len(autos)} daily backup{'s' if len(autos) != 1 else ''} kept{where}.")


class Daily:
    """The thread that makes the day's backup, once the app has been up a little while."""

    def __init__(self, busy=None):
        self.busy = busy or (lambda: False)   # True while a sort run goes: not then
        self._stop = threading.Event()

    def once(self) -> Path | None:
        """Make today's if it's missing and nothing is being sorted. Never raises."""
        if not due():
            return None
        try:
            if self.busy():
                return None
        except Exception:
            pass
        try:
            path = make()
        except Exception as e:   # a full disk, a folder that's gone: say so and try again later
            if not _last_error or _last_error[0] != str(e):
                log.warning("The daily backup couldn't be made: %s", e)
            _last_error[:] = [str(e) or type(e).__name__]
            return None
        _last_error.clear()
        log.info("Daily backup made: %s (%.1f MB)", path.name, path.stat().st_size / 1e6)
        return path

    def loop(self):
        if self._stop.wait(FIRST_WAIT):
            return
        while not self._stop.is_set():
            self.once()
            self._stop.wait(CHECK_EVERY)

    def start(self):
        threading.Thread(target=self.loop, name="daily-backup", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()


def add_backup_routes(app, scanner):
    """The kept backups on the Maintenance page: the list, a download, a restore, one now.
    All under /api/system/, so only an admin reaches them (logins.py)."""
    from flask import jsonify, send_file

    @app.get("/api/system/backups")
    def backups_list():
        return jsonify(backups=kept(), on=on(), keep_days=KEEP_DAYS, folder=str(folder()))

    @app.get("/api/system/backups/<name>")
    def backups_download(name):
        path = find(name)
        if not path:
            return jsonify(error="That backup isn't here any more."), 404
        return send_file(path, mimetype="application/zip", as_attachment=True, download_name="mtg-sorter-" + path.name)

    @app.post("/api/system/backups/now")
    def backups_now():
        try:
            path = make()
        except OSError as e:
            return jsonify(error=f"Couldn't make the backup: {e}"), 503
        _last_error.clear()
        return jsonify(ok=True, message=f"Backed up: {path.name}.", backups=kept())
