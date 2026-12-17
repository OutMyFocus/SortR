"""The app's log: every warning, error and crash report goes to the terminal, with the time.

Python only prints a log line when some handler is attached to the root logger, and Flask
only attaches its own (the one that prints a crash report) when nothing else is. The Machine
health page listens on the root logger for its list of problems, so from the day it was added
nothing printed a crash report any more: a button answered "error 500" and the reason was
gone. to_terminal() puts a real handler there, so the reason is always in the log (the
Maintenance page's App log, `docker logs mtg-sorter`, or the terminal running app.py).

The log is also kept readable. Every open page asks how things are once a second or so, and
each ask was a line: the 3,000 lines the Maintenance page keeps were a few minutes of
"GET /api/state 200", and a warning from an hour ago had long been pushed out. Requests that
only looked and worked are left out now (Routine); anything pressed, and anything that
failed, stays. MTG_LOG_REQUESTS=1 brings every request back.
"""

import logging
import os
import re
import sys
import threading
import time

log = logging.getLogger(__name__)

ANSI = re.compile(r"\x1b\[[0-9;]*m")     # werkzeug colours its request lines
# A request that only looked (GET) and was answered, or a phone's camera picture (8 a second).
_ROUTINE = re.compile(r'"(?:(?:GET|HEAD|OPTIONS) \S+|POST /api/frame\S*) HTTP/[\d.]+" [23]\d\d ')
_WERKZEUG_DATE = re.compile(r" - - \[[^\]]*\] ")   # the time is at the start of the line already


class Routine(logging.Filter):
    """Leaves out the request lines nobody reads: looks that worked. Everything else passes."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "werkzeug" or record.levelno > logging.INFO:
            return True
        if (os.environ.get("MTG_LOG_REQUESTS") or "").strip().lower() in ("1", "true", "yes", "on"):
            return True
        try:
            return not _ROUTINE.search(ANSI.sub("", record.getMessage()))
        except Exception:
            return True


class Plain(logging.Formatter):
    """One line a time, without colour codes, and a request's own date left out."""

    def format(self, record: logging.LogRecord) -> str:
        text = ANSI.sub("", super().format(record))
        return _WERKZEUG_DATE.sub(" ", text, count=1) if record.name == "werkzeug" else text


_HANDLER = logging.StreamHandler()
_HANDLER.setLevel(logging.INFO)
_HANDLER.setFormatter(Plain("%(asctime)s %(levelname)s %(name)s: %(message)s", "%b %d %H:%M:%S"))
_HANDLER.addFilter(Routine())
_hooked = False


def to_terminal():
    """Send the log to the terminal (stderr). Safe to call more than once."""
    global _hooked
    _HANDLER.setStream(sys.stderr)
    root = logging.getLogger()
    if _HANDLER not in root.handlers:
        root.addHandler(_HANDLER)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    if not _hooked:
        _hooked = True
        threading.excepthook = _thread_crashed


def _thread_crashed(args):
    """A background job (the scanner's loop, a price check, a sort run) stopped on an error it
    didn't catch. Python would only print it; logged, it also reaches the Maintenance page's
    log and Machine health's list of problems."""
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread else "a background job"
    log.error("Background job %s stopped on an error", name,
              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


_again: dict[str, list] = {}      # what: [when it was last logged, times it came back since]
_again_lock = threading.Lock()


def problem(logger: logging.Logger, what: str, every: float = 60.0):
    """Log the error being handled (call it inside `except`), with where it happened.

    For errors that can come back with every camera picture: the first one is logged in
    full, and after that one line a minute says how often it came back, instead of five
    lines a second pushing everything else out of the log. `what` says what was skipped,
    e.g. "Scanner: skipped a picture"."""
    now = time.monotonic()
    with _again_lock:
        last = _again.get(what)
        if last and now - last[0] < every:
            last[1] += 1
            return
        more = last[1] if last else 0
        _again[what] = [now, 0]
    logger.error("%s after an error%s", what, f" (and {more} more times since the last line)" if more else "",
                 exc_info=True)
