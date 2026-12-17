"""The app's log: crash reports reach the terminal, routine request lines stay out of it."""

import io
import logging
import threading

import pytest

from app import Scanner, create_app
from mtgscanner import applog, config
from test_scanner import db  # noqa: F401  (db is a fixture)


@pytest.fixture
def terminal(monkeypatch):
    """What to_terminal() would print, caught; the root logger is put back afterwards."""
    root = logging.getLogger()
    before, level, hook = list(root.handlers), root.level, threading.excepthook
    out = io.StringIO()
    monkeypatch.setattr(applog.sys, "stderr", out)
    applog.to_terminal()
    yield out
    root.handlers[:] = before
    root.setLevel(level)
    threading.excepthook = hook
    applog._hooked = False


def request_line(text, level=logging.INFO):
    return logging.LogRecord("werkzeug", level, __file__, 1, text, (), None)


def test_looks_that_worked_stay_out_of_the_log(monkeypatch):
    monkeypatch.delenv("MTG_LOG_REQUESTS", raising=False)
    keep = applog.Routine().filter
    assert not keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "GET /api/state HTTP/1.1" 200 -'))
    assert not keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "\x1b[36mGET /static/app.js HTTP/1.1\x1b[0m" 304 -'))
    assert not keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "POST /api/frame HTTP/1.1" 204 -'))
    # a button that was pressed, and anything that failed, stays
    assert keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "POST /api/add HTTP/1.1" 200 -'))
    assert keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "GET /api/state HTTP/1.1" 500 -'))
    assert keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "GET /nothing HTTP/1.1" 404 -'))
    assert keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "POST /api/frame HTTP/1.1" 413 -'))
    assert keep(request_line('"GET /api/state HTTP/1.1" 200 -', logging.WARNING))
    other = logging.LogRecord("mtgscanner.vault", logging.INFO, __file__, 1, '"GET /x HTTP/1.1" 200 -', (), None)
    assert keep(other)                                   # only the request log is thinned
    monkeypatch.setenv("MTG_LOG_REQUESTS", "1")          # asked for: every request is back
    assert keep(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "GET /api/state HTTP/1.1" 200 -'))


def test_lines_are_plain_and_dated_once():
    plain = applog.Plain("%(asctime)s %(levelname)s %(name)s: %(message)s", "%b %d %H:%M:%S")
    line = plain.format(request_line('10.0.0.5 - - [17/Dec/2026 10:00:00] "\x1b[31mPOST /api/add HTTP/1.1\x1b[0m" 500 -'))
    assert "\x1b" not in line and "[17/Dec/2026" not in line
    assert line.endswith('INFO werkzeug: 10.0.0.5 "POST /api/add HTTP/1.1" 500 -')


def test_a_crash_in_a_button_is_written_down(db, tmp_path, monkeypatch, terminal):  # noqa: F811
    """The reason for an "error 500" used to be lost. It is in the log, and the button gets words."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    app = create_app(Scanner(db, None, source=None))

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("the reason nobody could find")

    r = app.test_client().get("/api/boom")
    assert r.status_code == 500 and "App log" in r.get_json()["error"]
    said = terminal.getvalue()
    assert "the reason nobody could find" in said and "Traceback" in said and "ERROR" in said


def test_a_crashed_background_job_is_written_down(terminal):
    def job():
        raise ValueError("price check fell over")

    t = threading.Thread(target=job, name="price-check")
    t.start()
    t.join()
    said = terminal.getvalue()
    assert "Background job price-check stopped on an error" in said and "price check fell over" in said


def test_an_error_that_keeps_coming_is_logged_once_a_minute(terminal, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(applog.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(applog, "_again", {})
    log = logging.getLogger("mtgscanner.test")

    def fail():
        try:
            raise OSError("camera unplugged")
        except OSError:
            applog.problem(log, "Scanner: skipped a picture")

    for _ in range(50):                                  # five a second, for ten seconds
        fail()
        clock[0] += 0.2
    said = terminal.getvalue()
    assert said.count("Scanner: skipped a picture") == 1 and said.count("camera unplugged") >= 1
    clock[0] += 60
    fail()
    assert "(and 49 more times since the last line)" in terminal.getvalue()


def test_to_terminal_can_be_called_twice(terminal):
    applog.to_terminal()
    assert logging.getLogger().handlers.count(applog._HANDLER) == 1
