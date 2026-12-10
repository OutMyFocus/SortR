"""The card shuffler: a wheel with 12 pockets that shuffles a deck of sleeved cards.

The hardware (hardware/shuffler/SHUFFLER.md, pins in config.py):
  * a 28BYJ-48 5 V stepper on a ULN2003 board turns the wheel (Pi GPIO18, 23, 24, 25 to IN1-IN4)
  * a continuous (360) servo with an O-ring roller feeds one card at a time from the hopper
    (servo board channel 8)
  * an MG90S opens the exit flap so the wheel empties into the tray (channel 9)
  * two TCRT5000 sensors: one sees the dark mark on the wheel's hub (home, GPIO4), one looks
    up through the hopper floor (cards left, GPIO19). Both on 3.3 V, never 5 V.

How a shuffle works. Each card goes into a pocket the Pi picks, the wheel turns so that
pocket lines up with the hopper, and the roller pushes the card in. At the end the flap opens
and the wheel empties the pockets one by one into the tray.

  Quick shuffle: one round. Every card goes into a random pocket (8 or 9 cards each).
  Perfect shuffle: two rounds, with the cards poured from the tray back into the hopper in
  between. The Pi first picks a random order for the whole deck (every order equally likely),
  then sends each card to the pocket that puts it in that order: round 1 sorts by the last
  digit of its new place, round 2 by the first digit (a radix sort, base b = the square root
  of the deck size rounded up, so 10 pockets for 100 cards). Which way round the cards lie
  inside a pocket doesn't matter: any fixed (or random) order inside a pocket still gives
  every deck order the same chance (see plan_perfect).

Like the sorter, nothing fails on a computer without the hardware: the page says what's
missing. On the server (MTG_MACHINE_URL) every action goes to the sorter Pi's own
/api/shuffler, and the shuffler is wired to that Pi.
"""

import json
import math
import random
import threading
import time
from pathlib import Path

from flask import jsonify, request, send_from_directory

from . import config

POCKETS = 12
STEP_PINS = config.SHUFFLER_STEP_PINS
HOME_PIN = config.SHUFFLER_HOME_PIN
HOPPER_PIN = config.SHUFFLER_HOPPER_PIN
HALF_STEPS = [(1, 0, 0, 0), (1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0),
              (0, 0, 1, 0), (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1)]

DEFAULTS = {
    "deck_size": 100,
    "steps_per_rev": 4076,     # half steps per turn of a 28BYJ-48 (its gearbox is 63.68:1)
    "step_dir": 1,             # -1 if the wheel turns the wrong way (Load position lines up on the right)
    "step_ms": 1.2,            # time per half step; lower is faster until the motor starts to skip
    "home_offset": 0.0,        # degrees, if the pocket edges don't line up with the hopper after Home
    "roller_channel": 8,
    "roller_dir": 1,           # -1 if the roller pulls cards back in
    "roller_speed": 1.0,       # 0.2 .. 1
    "feed_seconds": 0.9,       # roller on this long per card
    "slide_seconds": 0.5,      # then wait this long for the card to slide into its pocket
    "flap_channel": 9,
    "flap_closed": 150,
    "flap_open": 40,
    "empty_seconds": 0.8,      # wait at each pocket while it empties into the tray
    "sensor_invert": False,    # TCRT5000 modules pull their output low when they see something
}
LIMITS = {
    "deck_size": (2, POCKETS * POCKETS), "steps_per_rev": (1000, 9000), "step_dir": (-1, 1), "step_ms": (0.8, 10.0),
    "home_offset": (-30.0, 30.0), "roller_channel": (0, 15), "roller_dir": (-1, 1), "roller_speed": (0.2, 1.0),
    "feed_seconds": (0.2, 3.0), "slide_seconds": (0.0, 3.0), "flap_channel": (0, 15), "flap_closed": (0, 180),
    "flap_open": (0, 180), "empty_seconds": (0.2, 5.0),
}
PHASES = {
    "idle": "Ready", "homing": "Finding the wheel's start position", "round1": "Round 1: cards into the pockets",
    "round2": "Round 2: cards into the pockets", "pour": "Pour the tray into the hopper, then press Continue",
    "unloading": "Emptying the wheel into the tray", "done": "Done: your deck is shuffled",
    "stopped": "Stopped", "error": "Stopped by a problem",
}


def settings_file() -> Path:
    return config.DATA_DIR / "shuffler.json"


# --- which pocket each card goes into (no hardware) -----------------------------------------


def base_for(n: int) -> int:
    """Pockets per round for a perfect shuffle of n cards: the smallest b with b * b >= n."""
    if n < 2 or n > POCKETS * POCKETS:
        raise ValueError(f"A perfect shuffle takes 2 to {POCKETS * POCKETS} cards.")
    return max(2, math.isqrt(n - 1) + 1)


def plan_quick(n: int, rng=None) -> list[int]:
    """One round: card i (in feed order) goes into pocket plan[i]. Every pocket gets n/12 cards,
    give or take one, so no pocket overfills."""
    rng = rng or random.SystemRandom()
    plan = [i % POCKETS for i in range(n)]
    rng.shuffle(plan)
    return plan


def plan_perfect(n: int, rng=None, order=None) -> tuple[list[int], list[int], list[int]]:
    """Two rounds that put n cards in a random order where every order is equally likely.

    order[i] is the new place of the card fed i-th (a random permutation unless given). Round 1
    puts card i into pocket order[i] % b; the pockets empty in order 0, 1, 2 ... so round 2 is
    fed pocket 0's cards first. Round 2 puts the card fed j-th into pocket order[card] // b.
    Returns (round1, round2, order): round1[i] for the card fed i-th in round 1, round2[j] for
    the card fed j-th in round 2.

    Round 2 assumes each pocket's cards come out in the order they went in. If they come out
    reversed (or in any other fixed or random order inside the pocket), the shuffle is still
    perfect: every pocket gets the same number of cards whatever the order is, so the mix-up
    only swaps cards that share a pocket, and that is one fixed rearrangement of every
    possible result: each result still has the same chance.
    """
    rng = rng or random.SystemRandom()
    b = base_for(n)
    if order is None:
        order = list(range(n))
        rng.shuffle(order)
    round1 = [order[i] % b for i in range(n)]
    fed2 = [i for k in range(b) for i in range(n) if round1[i] == k]     # round 2's feed order
    round2 = [order[i] // b for i in fed2]
    return round1, round2, order


def simulate(n: int, rounds: list[list[int]], reverse_inside: bool = False) -> list[int]:
    """The deck after the rounds, as the original feed positions from the bottom of the tray up.
    For the tests: the tray's bottom card is fed first in the next round."""
    deck = list(range(n))
    for plan in rounds:
        pockets = {}
        for card, p in zip(deck, plan):
            pockets.setdefault(p, []).append(card)
        deck = []
        for p in sorted(pockets):
            deck += pockets[p][::-1] if reverse_inside else pockets[p]
    return deck


# --- the hardware ---------------------------------------------------------------------------


class Stopped(Exception):
    pass


class Shuffler:
    def __init__(self, kit_getter=None):
        self._kit_getter = kit_getter      # the sorter's servo board (shared with the Machine)
        self._kit = None
        self._coils = None
        self._home = None
        self._hopper = None
        self.error = None
        self.lock = threading.RLock()
        self.thread = None
        self.stop_flag = threading.Event()
        self.go_on = threading.Event()
        self.settings = self._load()
        self.pos = None                    # wheel angle in half steps from home, None until homed
        self.phase = "idle"
        self.mode = None
        self.cards = 0
        self.fed = 0
        self.message = ""
        self.pocket = None                 # the pocket lined up now (for the page's picture)

    # settings
    def _load(self) -> dict:
        s = dict(DEFAULTS)
        try:
            s.update({k: v for k, v in json.loads(settings_file().read_text()).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        return s

    def update(self, raw: dict):
        new = dict(self.settings)
        for k, v in (raw or {}).items():
            if k not in DEFAULTS:
                continue
            if isinstance(DEFAULTS[k], bool):
                new[k] = bool(v)
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} has to be a number.")
            lo, hi = LIMITS[k]
            if not lo <= v <= hi:
                raise ValueError(f"{k} has to be between {lo} and {hi}.")
            if k in ("step_dir", "roller_dir"):
                v = -1 if v < 0 else 1
            new[k] = int(round(v)) if isinstance(DEFAULTS[k], int) else v
        self.settings = new
        settings_file().parent.mkdir(parents=True, exist_ok=True)
        settings_file().write_text(json.dumps(new, indent=1))

    # parts
    def kit(self):
        if self._kit is None:
            try:
                k = self._kit_getter() if self._kit_getter else None
                if k is None:
                    from adafruit_servokit import ServoKit
                    k = ServoKit(channels=16)
                self._kit = k
            except Exception as e:
                raise RuntimeError(f"Servo board not found ({e}). Is it wired to the Pi and is I2C on?")
        return self._kit

    def coils(self):
        if self._coils is None:
            try:
                from gpiozero import OutputDevice
                self._coils = [OutputDevice(p) for p in STEP_PINS]
            except Exception as e:
                raise RuntimeError(f"Can't use the stepper pins {STEP_PINS} ({e}). Is this the Pi the shuffler is wired to?")
        return self._coils

    def _sensor(self, which):
        attr = "_home" if which == "home" else "_hopper"
        if getattr(self, attr) is None:
            try:
                from gpiozero import DigitalInputDevice
                setattr(self, attr, DigitalInputDevice(HOME_PIN if which == "home" else HOPPER_PIN, pull_up=True))
            except Exception as e:
                raise RuntimeError(f"Can't read the {which} sensor ({e}).")
        return getattr(self, attr)

    def sees(self, which) -> bool:
        """True when the sensor sees something close (a card, the hub's light plastic)."""
        v = bool(self._sensor(which).value)          # 1 = output high = nothing seen (TCRT5000)
        return v if self.settings["sensor_invert"] else not v

    def cards_left(self):
        try:
            return self.sees("hopper")
        except RuntimeError:
            return None

    # wheel
    def _check(self):
        if self.stop_flag.is_set():
            raise Stopped()

    def _step(self, n: int, ms: float | None = None):
        coils = self.coils()
        d = 1 if n > 0 else -1
        base = (ms or self.settings["step_ms"]) / 1000.0
        for k in range(abs(n)):
            if k % 64 == 0:
                self._check()
            self.pos = (self.pos or 0) + d
            for c, on in zip(coils, HALF_STEPS[(self.pos * self.settings["step_dir"]) % 8]):
                c.value = on
            ramp = max(0, 40 - min(k, abs(n) - k)) / 40.0           # slow at both ends
            time.sleep(base * (1 + 1.5 * ramp))

    def release(self):
        for c in self._coils or []:
            c.off()

    def _deg_to_steps(self, deg: float) -> int:
        return int(round(deg / 360.0 * self.settings["steps_per_rev"]))

    def turn_to(self, deg: float):
        if self.pos is None:
            self.home()
        spr = self.settings["steps_per_rev"]
        target = self._deg_to_steps((deg + self.settings["home_offset"]) % 360)
        diff = (target - self.pos) % spr
        if diff > spr / 2:
            diff -= spr
        self._step(diff)

    def home(self):
        """Turn until the home sensor sees the dark mark on the hub, then call that 0."""
        self.pos = self.pos or 0
        spr = self.settings["steps_per_rev"]
        if not self.sees("home"):                   # already on the mark: back off first
            self._step(-spr // 24)
        for _ in range(int(spr * 1.1)):
            self._step(1, 2.0)
            if not self.sees("home"):
                break
        else:
            raise RuntimeError("The wheel turned a whole way round without the home sensor seeing its mark. "
                               "Check the sensor's wires (3.3 V, GND, DO to GPIO4) and that it faces the hub.")
        start = self.pos
        for _ in range(spr // 12):                  # the far edge of the mark, then go to its middle
            self._step(1, 2.0)
            if self.sees("home"):
                break
        self._step(-((self.pos - start) // 2), 2.0)
        self.pos = 0

    @staticmethod
    def load_angle(p: int) -> float:
        """Wheel angle that lines pocket p up with the hopper (the 150 degree fin is its floor)."""
        return (120 - 30 * p) % 360

    @staticmethod
    def exit_angle(p: int) -> float:
        """Wheel angle that points pocket p down at the flap (the 330 degree fin is its floor)."""
        return (330 - 30 * p) % 360

    # roller and flap
    def feed_one(self):
        s = self.settings
        servo = self.kit().continuous_servo[int(s["roller_channel"])]
        try:
            servo.throttle = s["roller_dir"] * s["roller_speed"]
            t = time.monotonic() + s["feed_seconds"]
            while time.monotonic() < t:
                self._check()
                time.sleep(0.02)
        finally:
            servo.throttle = 0
            try:
                servo.fraction = None
            except Exception:
                pass
        time.sleep(s["slide_seconds"])

    def flap(self, open_: bool):
        s = self.settings
        servo = self.kit().servo[int(s["flap_channel"])]
        servo.angle = s["flap_open"] if open_ else s["flap_closed"]
        time.sleep(0.6)

    # a shuffle
    def _round(self, plan: list[int], phase: str):
        self.phase, self.fed = phase, 0
        self.flap(False)
        for p in plan:
            self._check()
            if self.cards_left() is False:
                self.message = (f"The hopper ran out after {self.fed} cards, not {len(plan)}. "
                                f"Set the deck size to {self.fed} for a perfect shuffle.")
                break
            self.pocket = p
            self.turn_to(self.load_angle(p))
            self.feed_one()
            self.fed += 1
        if self.cards_left():
            self.message = (f"Cards are still in the hopper after {len(plan)}. "
                            "Set the deck size to the number of cards and shuffle again.")
        self.phase = "unloading"
        self.flap(True)
        for p in sorted(set(plan)):
            self.pocket = p
            self.turn_to(self.exit_angle(p))
            t = time.monotonic() + self.settings["empty_seconds"]
            while time.monotonic() < t:
                self._check()
                time.sleep(0.05)
        self.pocket = None
        self.turn_to(self.load_angle(0))
        self.flap(False)

    def _run(self, mode: str, n: int):
        try:
            self.phase = "homing"
            self.home()
            if mode == "quick":
                self._round(plan_quick(n), "round1")
            else:
                r1, r2, _ = plan_perfect(n)
                self._round(r1, "round1")
                self.phase = "pour"
                self.release()
                self.go_on.clear()
                while not self.go_on.wait(0.2):
                    self._check()
                self.home()
                self._round(r2, "round2")
            self.phase = "done"
        except Stopped:
            self.phase, self.message = "stopped", "Stopped. Press Shuffle to start again."
        except Exception as e:
            self.phase, self.message = "error", str(e)
        finally:
            try:
                self.release()
                if self._kit is not None:
                    self._kit.continuous_servo[int(self.settings["roller_channel"])].throttle = 0
            except Exception:
                pass

    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, mode: str, cards=None):
        if mode not in ("quick", "perfect"):
            raise ValueError("mode is quick or perfect")
        n = int(cards or self.settings["deck_size"])
        if mode == "perfect":
            base_for(n)
        elif not 1 <= n <= POCKETS * 12:
            raise ValueError(f"A quick shuffle takes up to {POCKETS * 12} cards.")
        with self.lock:
            if self.busy():
                raise RuntimeError("The shuffler is already running.")
            self.coils(); self.kit(); self._sensor("home"); self._sensor("hopper")   # say what's missing now
            if n != self.settings["deck_size"]:
                self.update({"deck_size": n})
            self.stop_flag.clear()
            self.mode, self.cards, self.fed, self.message = mode, n, 0, ""
            self.thread = threading.Thread(target=self._run, args=(mode, n), daemon=True)
            self.thread.start()

    def cont(self):
        if self.phase != "pour":
            raise ValueError("Nothing to continue: the shuffler isn't waiting for you.")
        self.go_on.set()

    def stop(self):
        self.stop_flag.set()

    def test(self, action: str):
        if self.busy():
            raise RuntimeError("The shuffler is running: press Stop first.")
        acts = {
            "home": self.home,
            "load": lambda: self.turn_to(self.load_angle(0)),
            "next": lambda: self._step(self._deg_to_steps(30)),
            "exit": lambda: self.turn_to(self.exit_angle(0)),
            "feed": self.feed_one,
            "open": lambda: self.flap(True),
            "close": lambda: self.flap(False),
            "release": self.release,
        }
        if action not in acts:
            raise ValueError("Unknown test.")
        self.stop_flag.clear()
        with self.lock:
            try:
                acts[action]()
            finally:
                if action not in ("open", "close"):
                    self.release()

    def state(self) -> dict:
        hw = {}
        for name, fn in (("servos", self.kit), ("stepper", self.coils)):
            try:
                fn(); hw[name] = True
            except RuntimeError as e:
                hw[name] = False; self.error = str(e)
        sensors = {}
        for which in ("home", "hopper"):
            try:
                sensors[which] = self.sees(which)
            except RuntimeError as e:
                sensors[which] = None; self.error = str(e)
        ok = all(hw.values()) and None not in sensors.values()
        if ok:
            self.error = None
        return {"ok": ok, "error": self.error, "hardware": hw, "sensors": sensors, "phase": self.phase,
                "phase_text": PHASES.get(self.phase, self.phase), "mode": self.mode, "cards": self.cards,
                "fed": self.fed, "pocket": self.pocket, "message": self.message, "running": self.busy(), "settings": self.settings,
                "pockets": POCKETS, "base": base_for(self.settings["deck_size"]) if self.settings["deck_size"] >= 2 else None,
                "pins": {"stepper": list(STEP_PINS), "home": HOME_PIN, "hopper": HOPPER_PIN}}


class RemoteShuffler:
    """The sorter Pi's shuffler, driven from the server: the same methods, each one a request
    to the Pi's own /api/shuffler."""

    def __init__(self, link):
        self.link = link              # the server's RemoteMachine: same address, key and connection
        self.url = link.url

    def state(self) -> dict:
        try:
            s = self.link._call("/api/shuffler")
        except (RuntimeError, ValueError) as e:
            s = {"ok": False, "error": str(e), "phase": "idle", "phase_text": PHASES["idle"], "settings": dict(DEFAULTS),
                 "hardware": {}, "sensors": {}, "running": False, "fed": 0, "cards": 0, "message": "", "pockets": POCKETS}
        s["remote"] = self.url
        return s

    def start(self, mode, cards=None):
        self.link._call("/api/shuffler/start", {"mode": mode, "cards": cards})

    def cont(self):
        self.link._call("/api/shuffler/continue", {})

    def stop(self):
        self.link._call("/api/shuffler/stop", {})

    def test(self, action):
        self.link._call("/api/shuffler/test", {"action": action}, timeout=(2, 40))

    def update(self, raw):
        self.link._call("/api/shuffler/settings", dict(raw or {}))


def add_shuffler_routes(app, shuffler, web_dir):
    """The Shuffler page and its API, added to the scanner app."""

    @app.get("/shuffler")
    def shuffler_page():
        return send_from_directory(web_dir, "shuffler.html")

    def answer(action):
        try:
            action()
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 409 if "running" in str(e) else 503
        except OSError:
            return jsonify(error="Couldn't save that. Is the data folder full or read-only?"), 500
        return jsonify(shuffler.state())

    @app.get("/api/shuffler")
    def shuffler_state():
        return jsonify(shuffler.state())

    @app.post("/api/shuffler/start")
    def shuffler_start():
        b = request.get_json(silent=True) or {}
        return answer(lambda: shuffler.start(str(b.get("mode") or "perfect"), b.get("cards")))

    @app.post("/api/shuffler/continue")
    def shuffler_continue():
        return answer(shuffler.cont)

    @app.post("/api/shuffler/stop")
    def shuffler_stop():
        return answer(shuffler.stop)

    @app.post("/api/shuffler/test")
    def shuffler_test():
        b = request.get_json(silent=True) or {}
        return answer(lambda: shuffler.test(str(b.get("action"))))

    @app.post("/api/shuffler/settings")
    def shuffler_settings():
        return answer(lambda: shuffler.update(request.get_json(silent=True) or {}))
