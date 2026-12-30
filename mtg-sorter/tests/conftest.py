"""Shared test setup."""

import os
import sys

import pytest

from mtgscanner import config


@pytest.fixture(autouse=True)
def first_machine_by_default(monkeypatch):
    """The app now starts on the Sorter Mk2 (config.MACHINE_MODEL). Most machine tests were
    written for the first machine, whose code is still there, so they start on it; Mk2
    tests switch with {"model": "mk2"} as before."""
    monkeypatch.setattr(config, "MACHINE_MODEL", "mk1")


SHIPPED_MAULT_EJECT = config.MAULT_EJECT    # what a fresh install uses, before any test changes it


@pytest.fixture(autouse=True)
def pusher_ejector_by_default(monkeypatch):
    """Fresh installs now drive the tilt-flap modules (config.MAULT_EJECT). The Mault tests
    from before the flaps were written for the pusher and side paddles, whose code is still
    there, so they start on it; flap tests switch with {"mault_eject": "flaps"}."""
    monkeypatch.setattr(config, "MAULT_EJECT", "pusher")


@pytest.fixture(autouse=True)
def no_confirm_looks_by_default(monkeypatch):
    """A run's read now waits for a couple more looks that agree (config.SORT_CONFIRM_LOOKS).
    The run tests from before that have fake cameras that look once: they start without it;
    the confirm tests (test_read_checks.py) switch it on."""
    monkeypatch.setattr(config, "SORT_CONFIRM_LOOKS", 0)


@pytest.fixture(autouse=True)
def fingerprint_only_by_default(monkeypatch):
    """The recognizer network (embedder.py) fetches its model the first time it's asked for,
    and RapidOCR (text_reader.py) reads names in Tesseract's place. Tests from before them
    expect the fingerprint and Tesseract alone; test_embedder.py switches them on."""
    from mtgscanner import text_reader
    monkeypatch.setattr(config, "EMBEDDER", False)
    monkeypatch.setattr(text_reader, "_engine", [None])


@pytest.fixture(autouse=True)
def no_store_asks_by_default(monkeypatch):
    """A sort run asks the stores about a card nobody has a current price for
    (config.SORT_PRICE_SECONDS, price_now.py). No test reaches a real store: the run tests
    start without it, and the ones with fake stores switch it on."""
    monkeypatch.setattr(config, "SORT_PRICE_SECONDS", 0)


_result = []


def pytest_sessionfinish(session, exitstatus):
    _result.append(int(exitstatus))


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """Leave at once with the tests' own result, after it's been printed. Camera and machine
    loops started by the tests may still be inside OpenCV while Python shuts down, and that
    can abort the whole process (exit code 134) after every test has passed."""
    if _result and not hasattr(config, "workerinput"):      # a pytest-xdist worker ends its own way
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_result[-1])
