"""Shared test setup."""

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
