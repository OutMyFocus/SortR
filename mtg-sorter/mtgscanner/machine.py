"""The sorter's moving parts: the servos on the PCA9685 board and the feeder motor.

Two machines: the first one (four servos: stop pins, chute tilt, two trapdoors) and Mk2
(five: stop bar, two pushers, two trapdoors). Which one is saved on the Machine page;
each has its own parts, home order and saved angles.

Nothing here talks to the hardware until it's first used, and nothing fails if the
hardware isn't there (a PC, or a Pi with nothing wired up yet): each part reports
what's missing instead. The Machine page (/machine in the app) uses this to test
every part by hand. Pins, channels and starting angles are in config.py.

Angles you find and save on the Machine page go in data/machine_settings.json and win
over config.py. That file isn't in git, so saving there never blocks an update (editing
config.py on the Pi would: see deploy/update.sh).
"""

import copy
import functools
import json
import math
import threading
import time

from flask import jsonify, request, send_from_directory

from . import config, files, health, pusher_check


def settings_file():
    return config.DATA_DIR / "machine_settings.json"


def last_angles_file():
    return config.DATA_DIR / "servo_last.json"


def load_saved() -> dict:
    try:
        saved = json.loads(settings_file().read_text())
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


MODELS = {"mk1": "First machine", "mk2": "Sorter Mk2", "mault": "Mault sorter"}


def model_of(saved: dict) -> str:
    """The machine this is: what was saved, else config.MACHINE_MODEL (the Mault sorter)."""
    if saved.get("model") in MODELS:
        return saved["model"]
    return getattr(config, "MACHINE_MODEL", "mault")


def eject_of(saved: dict) -> str:
    """The Mault sorter's card ejector: "flaps" (tilt flaps) or "pusher" (pusher + side
    paddles), as the Calibrate page saved it, else config.MAULT_EJECT."""
    eject = saved.get("mault_eject", getattr(config, "MAULT_EJECT", "pusher"))
    return "flaps" if eject == "flaps" else "pusher"


# The two waits a card gets on its way to a Mault bin, as the Calibrate page saves them
# ("mault_drop" in the settings file): key -> (config.py's name, shortest, longest), seconds.
MAULT_DROP_TIMES = {"floor_seconds": ("MAULT_SLIDE_SECONDS", 0.3, 5.0),
                    "flap_hold": ("MAULT_FLAP_HOLD", 0.0, 5.0)}


def is_mault_parts(parts) -> bool:
    return parts is config.SERVOS_MAULT or parts is getattr(config, "SERVOS_MAULT_FLAPS", None)


def parts_for(model: str, saved: dict | None = None) -> dict:
    """{part: (channel, {position: angle})} as config.py has them, for that machine (the
    Mault sorter's tilt-flap parts when that ejector is saved)."""
    if model == "mault":
        if eject_of(load_saved() if saved is None else saved) == "flaps":
            return config.SERVOS_MAULT_FLAPS
        return config.SERVOS_MAULT
    return config.SERVOS_MK2 if model == "mk2" else config.SERVOS


def per_model(model: str, name: str, default=None):
    """config.<NAME>_MK2 or _MAULT for those machines, config.<NAME> for the first one."""
    suffix = {"mk2": "_MK2", "mault": "_MAULT"}.get(model, "")
    return getattr(config, name + suffix, default)


class Busy(RuntimeError):
    """Something else is driving the machine right now (a sort run, a tuning run, a card
    being fed): the Machine page's buttons wait until it has stopped."""


def saves(method):
    """For every Machine method that reads the settings file, changes something and writes it
    back: one at a time. The camera check saves its trim from the sort run's thread, so a
    Save pressed on a page at that moment used to be able to read the file before the trim
    went in and write it back without it (or the other way round). (Nic, 2026-11-30)"""
    @functools.wraps(method)
    def one_at_a_time(self, *args, **kwargs):
        with self._saving:
            return method(self, *args, **kwargs)
    return one_at_a_time


class PusherOff(RuntimeError):
    """The camera sees a Mault pusher off centre and the nudges didn't bring it back: stop
    rather than keep sorting (Nic, 2026-11-30)."""


# The Mault sorter's hopper and gate sensors are read only once the Machine health page's
# bin-full switch is on (they share its pins and its switch): said in the switch's own words.
SENSORS_OFF = ("module 1's gate sensor is switched off: on Machine health, turn on \"Bin-full sensors "
               "(TCRT5000) are wired\" (on the Mault sorter it switches on the hopper and gate sensors too), "
               "then press Start again")


def busy_message(who: str) -> str:
    return f"The {who} is using the machine: wait for it to stop, then try again."


def claim(machine, who: str):
    """Mark the machine as driven by `who` ("sort run", "tuning run", ...) until release().
    Raises Busy when something else drives it. Only the Flask routes and the runs' start
    call this, never the moves themselves, since a run's own thread makes those moves.
    A machine without the guard (RemoteMachine on the server: the Pi checks) is let through."""
    lock = getattr(machine, "run_lock", None)
    if lock is None:
        return
    model = getattr(machine, "model", lambda: "mk1")()
    if model == "mault" and who in ("tuning run", "one-card feed", "test run"):
        raise RuntimeError(f"The {who} doesn't drive the Mault sorter yet. Use Start sorting, or the "
                           "Calibrate page's feed and Bin buttons.")
    if who == "tuning run" and model == "mk2":
        raise RuntimeError(f"The {who} doesn't drive Mk2 yet. Set each part's angles on the Machine page "
                           "and try the Bin buttons; runs come once those work.")
    with lock:
        if machine.run is not None:
            raise Busy(busy_message(machine.run))
        machine.run = who


def release(machine, who: str):
    lock = getattr(machine, "run_lock", None)
    if lock is None:
        return
    with lock:
        if machine.run == who:
            machine.run = None


def check_free(machine):
    """Raises Busy while a run (or a card being fed) is driving the machine."""
    who = getattr(machine, "run", None)
    if isinstance(who, str):
        raise Busy(busy_message(who))


def feed_pulse_cap(speed: float) -> int:
    """Pulses a feed may take before it gives up. config.MAULT_FEED_MAX_PULSES was set at
    feeder speed 0.3, where a card takes 3 to 6. A slower feeder moves the card less each
    pulse: at 0.1 cards took 6 to 10, and half the feeds gave up with the card nearly there
    (2026-12-25). So the cap grows as the speed drops, up to three times: the card's way out
    before giving up stays about the same, and a gate that misses a card still can't have
    the feeder push a pile out. (Up to twice at first: at 0.1 one card in eight then took 11
    to 20 pulses and 13 of 14 empty feeds gave up at exactly 20, the same night.)"""
    base = max(1, int(getattr(config, "MAULT_FEED_MAX_PULSES", 10)))
    at = float(getattr(config, "MAULT_FEED_CAP_SPEED", 0.3))
    return int(round(base * min(3.0, max(1.0, at / max(0.05, float(speed))))))


class Machine:
    def __init__(self):
        self.lock = threading.Lock()
        self._kit = None          # the PCA9685, once found
        self._motor = None        # the feeder motor, once found
        self.servo_error = None   # why the servo board couldn't be used, if it couldn't
        self.feeder_error = None
        self.angles = {}          # last angle sent to each channel (None: relaxed)
        self.moved_at = None      # when a servo was last sent somewhere it wasn't
        self.feeding = False
        self._stop_timer = None
        self._relax_timers = {}   # channel -> timer that lets that servo go after a move
        self.pins_up_at = None    # when the stop pins were last sent up from somewhere else
        self.run_lock = threading.Lock()
        self.run = None           # what drives the machine on its own right now (see claim)
        self._relay = None        # Mk2's power relay, once switched on
        self.relay_error = None
        # The Mault pusher's camera check (pusher_check.py; Nic, 2026-11-30)
        self.look = None             # look(settle, timeout) -> picture or None; feed_watch sets it on the computer with the camera
        self._saving = threading.RLock()   # held over every read-change-write of the settings file (see saves)
        self._trims = None           # {channel: degrees} the camera check keeps under a Mault pusher (read when first needed; _write forgets it)
        self._nudges = {}            # channel -> this stay's extra degrees from the camera check (never saved)
        self._camera_proposal = {}   # part -> (time.monotonic(), reference, trim under the sweep) from Camera calibrate, waiting for Save
        self.camera_last = {}        # part -> the last check, for the page
        self.camera_counts = {"ok": 0, "fixed": 0, "unsure": 0, "unseen": 0, "moved": 0, "stuck": 0}
        self._unseen_row = {}        # part -> checks in a row that couldn't be done
        # Mault: cards that have come into module 1, counted from its gate sensor (watch_arrivals).
        # The scanner starts afresh each time it goes up, so two or three copies of the same
        # card fed one after another each count (Nic, 2026-12-09: they were seen as one card).
        self.arrivals = 0
        self._arrivals_thread = None

    # --- connecting ---------------------------------------------------------

    def _servos(self):
        if self._kit is None:
            try:
                from adafruit_servokit import ServoKit
                self._kit = ServoKit(channels=16)
                self.servo_error = None
            except Exception as e:   # not a Pi, I2C off, board not wired
                self.servo_error = f"Servo board not found ({e}). Is I2C on and is it wired to pins 1, 3, 5 and 6?"
        return self._kit

    def _feeder(self):
        if self._motor is None:
            try:
                from gpiozero import Motor
                self._motor = Motor(*config.FEEDER_PINS, pwm=True)
                self.feeder_error = None
            except Exception as e:
                self.feeder_error = f"Feeder motor not available ({e})."
        return self._motor

    def power_on(self) -> bool:
        """Mk2: close the power relay (config.RELAY_PIN) so the servos, feeder and lights get
        their 5 V. It stays closed while the app runs. Nothing happens on the first machine,
        which has no relay. Returns True when the relay is (now) closed."""
        if self.model() != "mk2" or not getattr(config, "RELAY_PIN", None):
            return False
        with self.lock:
            if self._relay is None:
                try:
                    from gpiozero import OutputDevice
                    self._relay = OutputDevice(config.RELAY_PIN, active_high=True, initial_value=True)
                    self.relay_error = None
                except Exception as e:   # not a Pi, or the pin is taken
                    self.relay_error = f"Couldn't switch the power relay on GPIO{config.RELAY_PIN} ({e})."
                    return False
            self._relay.on()
            # The servo board was without power until now: it wakes up asleep, so set it up again.
            self._kit = None
        return True

    # --- settings: config.py, with what was saved on the page on top ---------

    def model(self) -> str:
        """"mk1" (the first machine) or "mk2", as saved on the Machine page."""
        return model_of(load_saved())

    @saves
    def set_model(self, model: str):
        """Switch machines. Every servo lets go first, so nothing holds at the other
        machine's angle; each machine keeps its own saved angles."""
        if model not in MODELS:
            raise ValueError(f"Unknown machine: {model!r} (it's one of {', '.join(MODELS)})")
        saved = load_saved()
        if model_of(saved) == model:
            return
        try:
            self.relax_all()
        except (RuntimeError, OSError):
            pass     # no servo board here: nothing is holding anyway
        saved["model"] = model
        self._write(saved)
        self._nudges.clear()
        if model == "mk2":
            self.power_on()

    def parts(self) -> dict:
        """This machine's parts as config.py has them (no saved angles)."""
        return parts_for(self.model())

    @staticmethod
    def _servos_key(model: str) -> str:
        return {"mk2": "servos_mk2", "mault": "servos_mault"}.get(model, "servos")

    def mault_modules(self) -> int:
        """How many Mault sorting modules are built (1 or 2): config.MAULT_MODULES until the
        Calibrate page saves another number."""
        n = load_saved().get("mault_modules", getattr(config, "MAULT_MODULES", 2))
        return 2 if n == 2 else 1

    @saves
    def set_mault_modules(self, n: int):
        """Module 2 built or not. Its servos let go when it's taken away, so none holds."""
        n = int(n)
        if n not in (1, 2):
            raise ValueError("The Mault sorter has 1 or 2 sorting modules")
        saved = load_saved()
        saved["mault_modules"] = n
        self._write(saved)
        if n == 1:
            for part, (channel, _) in config.SERVOS_MAULT.items():
                if part.startswith("m2_"):
                    try:
                        self.set_angle(channel, None)
                    except (RuntimeError, OSError):
                        pass     # no servo board here: nothing is holding anyway

    def mault_eject(self) -> str:
        """"flaps" or "pusher": what tips the card off a Mault module (eject_of)."""
        return eject_of(load_saved())

    @saves
    def set_mault_eject(self, eject: str):
        """Tilt flaps or pusher + side paddles. The flaps sit on the pusher's and side paddles'
        channels with other angles, so those servos let go: nothing is driven to an angle
        that was saved for the other parts."""
        if eject not in ("flaps", "pusher"):
            raise ValueError("The card ejector is \"flaps\" or \"pusher\"")
        saved = load_saved()
        saved["mault_eject"] = eject
        self._write(saved)
        for part, (channel, _) in config.SERVOS_MAULT.items():
            if part.endswith(("_push", "_paddle")):
                try:
                    self.set_angle(channel, None)
                except (RuntimeError, OSError):
                    pass     # no servo board here: nothing is holding anyway

    def drop_times(self) -> dict:
        """The waits a card gets on its way to a Mault bin, in seconds. floor_seconds: the
        floor paddle stays open this long for each module the card slides through.
        flap_hold: a tilt flap waits this long at the top before it comes back down. As the
        Calibrate page saved them, else config.MAULT_SLIDE_SECONDS and MAULT_FLAP_HOLD."""
        saved = load_saved().get("mault_drop")
        saved = saved if isinstance(saved, dict) else {}
        out = {}
        for key, (name, low, high) in MAULT_DROP_TIMES.items():
            v = saved.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[key] = min(high, max(low, float(v)))
            else:
                out[key] = float(getattr(config, name))
        return out

    @saves
    def save_drop_times(self, floor_seconds=None, flap_hold=None):
        """Keep how long the floor paddle stays open and how long a flap waits at the top
        (drop_times). Only times are kept here: no angle changes."""
        given = {"floor_seconds": floor_seconds, "flap_hold": flap_hold}
        saved = load_saved()
        kept = saved.get("mault_drop")
        kept = dict(kept) if isinstance(kept, dict) else {}
        for key, (_, low, high) in MAULT_DROP_TIMES.items():
            v = given[key]
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
                raise ValueError("A time in seconds, please")
            kept[key] = round(min(high, max(low, float(v))), 2)
        saved["mault_drop"] = kept
        self._write(saved)

    def bins(self) -> dict:
        """The bins this machine can drop into: {number: how}."""
        if self.model() == "mk2":
            return config.SORT_BINS_MK2
        if self.model() == "mault":
            built = self.mault_modules()
            return {b: how for b, how in config.SORT_BINS_MAULT.items() if how[0] is None or how[0] <= built}
        return getattr(config, "SORT_BINS", {1: "left", 2: "centre", 3: "right"})

    def stop_part(self) -> str:
        """The part that holds the card on the bed: the stop pins, or Mk2's stop bar."""
        return "stop" if self.model() == "mk2" else "pins"

    def servos(self) -> dict:
        """{part: (channel, {position: angle})}, with saved angles applied."""
        all_saved = load_saved()
        model = model_of(all_saved)
        saved = all_saved.get(self._servos_key(model), {})
        parts = copy.deepcopy(parts_for(model, all_saved))
        if model == "mault":    # only the modules that are built (Calibrate page)
            built = self.mault_modules()
            parts = {p: v for p, v in parts.items() if not (p[:1] == "m" and p[1:2].isdigit() and int(p[1]) > built)}
        for part, positions in saved.items():
            if part in parts and isinstance(positions, dict):
                for pos, angle in positions.items():
                    if pos in parts[part][1] and isinstance(angle, (int, float)):
                        parts[part][1][pos] = max(0, min(180, angle))
        return parts

    def feeder_defaults(self) -> dict:
        saved = load_saved().get("feeder", {})
        return {"seconds": float(saved.get("seconds", config.FEEDER_SECONDS)),
                "speed": float(saved.get("speed", config.FEEDER_SPEED)),
                "reverse": bool(saved.get("reverse", False)),
                # Feed one card: forward push after the card lands, then the wheels run
                # backwards (feed_watch.py); only kept when saved from the Machine page
                "backoff": float(saved.get("backoff", config.FEED_BACKOFF_SECONDS)),
                "push": float(saved.get("push", getattr(config, "FEED_PUSH_SECONDS", 0.0))),
                # Mault's pulsed feed (feed_pulsed, what a sort run uses), tuned on the Calibrate page
                "pulse": float(saved.get("pulse", config.MAULT_FEED_PULSE)),
                "pause": float(saved.get("pause", config.MAULT_FEED_PAUSE)),
                "pullback": float(saved.get("pullback", config.MAULT_PULLBACK_SECONDS)),
                "pullback_speed": float(saved.get("pullback_speed", config.MAULT_PULLBACK_SPEED))}

    def _write(self, saved: dict):
        with self._saving:
            try:
                config.DATA_DIR.mkdir(parents=True, exist_ok=True)
                files.keep_damaged(settings_file())   # unreadable settings are kept as .bad, not written over
                tmp = settings_file().with_suffix(".tmp")
                tmp.write_text(json.dumps(saved, indent=2))
                tmp.replace(settings_file())
            finally:
                # The camera check's trims are read again after any save. Forgotten AFTER the
                # file is in place: forgotten before, a pusher move in between read the old
                # file back in and kept its trim after the switch was turned off.
                self._trims = None

    @saves
    def save_position(self, part: str, position: str, angle: float):
        """Keep an angle as a part's named position, e.g. save_position("pins", "down", 58)."""
        saved = load_saved()
        model = model_of(saved)
        parts = parts_for(model, saved)
        if part not in parts or position not in parts[part][1]:
            raise ValueError(f"Unknown part or position: {part} {position}")
        angle = round(max(0.0, min(180.0, float(angle))), 1)
        saved.setdefault(self._servos_key(model), {}).setdefault(part, {})[position] = angle
        self._write(saved)

    @saves
    def save_feeder(self, seconds: float, speed: float, backoff=None, push=None,
                    pulse=None, pause=None, pullback=None, pullback_speed=None):
        """The timed push's seconds and speed (the speed is Feed one card's too), and, when
        given, Feed one card's forward push after landing and its back-off, in seconds, and
        the Mault pulsed feed's pulse, pause, pull-back seconds and pull-back speed."""
        saved = load_saved()
        feeder = saved.setdefault("feeder", {})
        feeder.update(seconds=round(min(5.0, max(0.05, float(seconds))), 2),
                      speed=round(min(1.0, max(0.1, float(speed))), 2))
        if backoff is not None:
            feeder["backoff"] = round(min(float(getattr(config, "FEED_BACKOFF_MAX", 1.0)), max(0.0, float(backoff))), 2)
        if push is not None:
            feeder["push"] = round(min(1.0, max(0.0, float(push))), 2)
        for key, value, low, high in (("pulse", pulse, 0.02, 0.5), ("pause", pause, 0.02, 1.0),
                                      ("pullback", pullback, 0.0, 1.5), ("pullback_speed", pullback_speed, 0.1, 1.0)):
            if value is not None:
                feeder[key] = round(min(high, max(low, float(value))), 2)
        self._write(saved)

    def sort_defaults(self) -> dict:
        """How a card is dropped into a bin (config.SORT_*), with what the tuning run saved."""
        saved = load_saved().get("sort", {})
        out = {}
        for key, name in (("pins_seconds", "SORT_PINS_SECONDS"), ("doors_seconds", "SORT_DOORS_SECONDS"),
                          ("tilt_seconds", "SORT_TILT_SECONDS")):
            v = saved.get(key, getattr(config, name))
            out[key] = float(v) if isinstance(v, (int, float)) else float(getattr(config, name))
        return out

    @saves
    def save_sort(self, **timings):
        """Keep drop timings (pins_seconds, doors_seconds, tilt_seconds) from the tuning run."""
        saved = load_saved()
        sort = saved.setdefault("sort", {})
        for key in ("pins_seconds", "doors_seconds", "tilt_seconds"):
            if timings.get(key) is not None:
                sort[key] = round(min(10.0, max(0.1, float(timings[key]))), 2)
        self._write(saved)

    @saves
    def set_feeder_reverse(self, on: bool):
        """For a motor fitted the other way round: "forward" then turns it backwards."""
        saved = load_saved()
        saved.setdefault("feeder", {})["reverse"] = bool(on)
        self._write(saved)

    @saves
    def reset_saved(self):
        """Back to the angles and feeder settings in config.py. The old file is kept as
        machine_settings.json.bak, so a reset pressed by mistake can be undone by hand.
        Which machine it is stays as it was."""
        f = settings_file()
        if f.exists():
            model = self.model()
            f.replace(f.with_name(f.name + ".bak"))
            if model != "mk1":
                self._write({"model": model})
        # the camera check's reference and trims went with the file
        self._trims = None
        self._nudges.clear()
        self._camera_proposal.clear()
        self.camera_last.clear()
        self._unseen_row.clear()

    def wide_travel(self) -> bool:
        return bool(load_saved().get("wide_travel", config.SERVO_WIDE_TRAVEL))

    def home_at_startup(self) -> bool:
        saved = load_saved()
        if model_of(saved) in ("mk2", "mault"):
            model = model_of(saved)
            return bool(saved.get("home_at_startup_" + model, per_model(model, "HOME_AT_STARTUP", False)))
        return bool(saved.get("home_at_startup", config.HOME_AT_STARTUP))

    @saves
    def set_home_at_startup(self, on: bool):
        saved = load_saved()
        model = model_of(saved)
        saved["home_at_startup_" + model if model in ("mk2", "mault") else "home_at_startup"] = bool(on)
        self._write(saved)

    def pulse_range(self) -> tuple[int, int]:
        """The servo pulse widths (microseconds) that 0 and 180 mean. ServoKit's default
        750-2250 only turns an MG90S about 130-140 real degrees; 500-2500 gives about the
        full 180. 90 is 1500 either way, so a horn fitted at 90 stays put."""
        return config.SERVO_PULSE_WIDE if self.wide_travel() else config.SERVO_PULSE

    @saves
    def set_wide_travel(self, on: bool):
        saved = load_saved()
        saved["wide_travel"] = bool(on)
        self._write(saved)

    # --- the Mault pusher's camera check: its settings (pusher_check.py) ------

    def camera_check(self) -> dict:
        """The camera check as saved: {"on", "ref": {part: reference}, "trim": {part: degrees}}.
        On means the switch isn't off AND Camera calibrate has been saved, so it comes on by
        itself the first time and never runs without a reference. A reference or trim that was
        mangled in the file counts as not there. Not the Mault sorter: off, nothing."""
        saved = load_saved()
        if model_of(saved) != "mault" or eject_of(saved) == "flaps":    # the flaps have no pusher to watch
            return {"on": False, "ref": {}, "trim": {}}
        raw = saved.get("pusher_camera")
        raw = raw if isinstance(raw, dict) else {}
        refs = raw.get("ref") if isinstance(raw.get("ref"), dict) else {}
        trims = raw.get("trim") if isinstance(raw.get("trim"), dict) else {}
        most = float(config.PUSHCAM_MAX_TRIM)
        ref, trim = {}, {}
        for part in config.MAULT_PUSHERS:
            clean = pusher_check.clean_ref(refs.get(part))
            if clean is None:
                continue
            ref[part] = clean
            t = trims.get(part)
            ok = isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t)
            trim[part] = min(most, max(-most, float(t))) if ok else 0.0
        return {"on": raw.get("on", True) is not False and bool(ref), "ref": ref, "trim": trim}

    def _camera_saved(self) -> tuple[dict, dict]:
        """The settings file and its "pusher_camera" part, ready to change and _write."""
        saved = load_saved()
        if not isinstance(saved.get("pusher_camera"), dict):
            saved["pusher_camera"] = {}
        cam = saved["pusher_camera"]
        for key in ("ref", "trim"):
            if not isinstance(cam.get(key), dict):
                cam[key] = {}
        return saved, cam

    @saves
    def set_camera_check(self, on: bool):
        """The Calibrate page's switch: check the pusher with the camera on every card."""
        if on and not self.camera_check()["ref"]:
            raise ValueError("Press Camera calibrate first: the camera has to learn where the dots are.")
        saved, cam = self._camera_saved()
        cam["on"] = bool(on)
        self._write(saved)
        self._nudges.clear()

    @saves
    def _save_trim(self, part: str, trim: float):
        saved, cam = self._camera_saved()
        cam["trim"][part] = round(float(trim), 1)
        self._write(saved)

    @saves
    def camera_reference_save(self, keep: bool, part: str = "m1_push"):
        """Save (or with keep=False throw away) what the last Camera calibrate found. It only
        waits 15 minutes: a browser tab left open must not save a sweep from before the camera
        was moved. The trim that was under the pusher during the sweep is kept with it: the
        reference is where the dots are with THAT trim under the saved angles, so the pusher
        stays exactly where the owner just looked at it. (The first version swept bare and
        put the trim back to 0 here: doing Camera calibrate again after a trim had been
        learned threw the correction away and called the off-centre place the new centre.)"""
        if not keep:
            self._camera_proposal.pop(part, None)
            return
        if part not in self._camera_proposal:
            raise ValueError("Press Camera calibrate first.")
        at, ref, under = self._camera_proposal[part]
        if time.monotonic() - at > 900:
            self._camera_proposal.pop(part, None)
            raise ValueError("That Camera calibrate is too old: press it again.")
        saved, cam = self._camera_saved()
        cam["ref"][part] = ref | {"saved_at": time.time()}
        cam["trim"][part] = round(float(under), 1)
        self._write(saved)
        self._camera_proposal.pop(part, None)
        if part in config.SERVOS_MAULT:
            self._nudges.pop(config.SERVOS_MAULT[part][0], None)
        # checks made against the old reference say nothing about this one ("the camera
        # moved" would otherwise stay on the page after it has just been put right)
        self.camera_last.pop(part, None)
        self._unseen_row.pop(part, None)
        health.event("pusher", f"Camera calibrate saved for module {part[1]}'s pusher ({len(ref['dots'])} dots)",
                     part=part)

    def _offset(self, channel: int) -> float:
        """Degrees the camera check keeps under this channel's asked angle: the saved trim plus
        this stay's nudge. 0 for anything but a Mault pusher with a saved reference and the
        check on. Camera calibrate's sweep, the slider and Go to all get the same trim, so
        they all stand the pusher in the same place."""
        trims = self._trims
        if trims is None:
            with self._saving:      # not half way through a save: the file and what is kept here agree
                cc = self.camera_check()
                trims = self._trims = {config.SERVOS_MAULT[part][0]: cc["trim"].get(part, 0.0)
                                       for part in cc["ref"]} if cc["on"] else {}
        if channel not in trims:
            return 0.0
        return trims[channel] + self._nudges.get(channel, 0.0)

    def _set_nudge(self, channel: int, asked: float, nudge: float):
        """Glide this stay's nudge to `nudge` degrees, a degree at a time at the homing speed
        (a jump is what threw the pusher off in the first place). The asked angle stays the
        same, so the page and the log keep showing the angle that was saved."""
        old = self._nudges.get(channel, 0.0)
        steps = max(1, int(math.ceil(abs(nudge - old))))
        speed = float(config.SERVO_HOME_SPEED)
        for i in range(1, steps + 1):
            self._nudges[channel] = nudge if i == steps else old + (nudge - old) * i / steps
            self.set_angle(channel, asked)
            if speed > 0:
                time.sleep(abs(nudge - old) / steps / speed)

    # --- servos -------------------------------------------------------------

    def set_angle(self, channel: int, angle: float | None):
        """Move one servo (0-180), or relax it with None so it stops holding."""
        if not 0 <= channel <= 15:
            raise ValueError("Channel must be 0-15")
        if angle is not None:
            angle = max(0.0, min(180.0, float(angle)))
        parts = self.parts()
        if angle is not None and parts is config.SERVOS_MK2:
            self._stop_up_before_push(channel, angle)
        held = (config.SERVO_KEEP_HOLDING_MAULT if is_mault_parts(parts) else
                getattr(config, "SERVO_KEEP_HOLDING_MK2" if parts is config.SERVOS_MK2 else "SERVO_KEEP_HOLDING", ()))
        keep = {parts[p][0] for p in held if p in parts}
        # The camera check's trim and nudge go UNDER a Mault pusher's angle, here and nowhere
        # else: self.angles, the health log and servo_last.json keep the angle that was asked
        # for. The Calibrate page fills its slider from that and saves what the slider shows,
        # so a trim on top would creep into the saved positions (Nic, 2026-11-30).
        sent = angle
        if is_mault_parts(parts):
            if angle is None or angle != self.angles.get(channel):
                self._nudges.pop(channel, None)      # a nudge belongs to one stay at one angle
            if angle is not None:
                off = self._offset(channel)
                if off:
                    sent = pusher_check.offset_angle(angle, off)
        with self.lock:
            kit = self._fresh_servos()
            if kit is None:
                raise RuntimeError(self.servo_error)
            try:
                servo = kit.servo[channel]
                if hasattr(servo, "set_pulse_width_range"):   # cheap: no I2C, just the scale
                    servo.set_pulse_width_range(*self.pulse_range())
                servo.angle = sent
            except OSError:
                self._kit = None   # board unplugged or lost: find it again next time
                health.event("servo", f"Lost the servo board moving channel {channel}", "bad", channel=channel)
                raise
            if angle is not None and angle != self.angles.get(channel):
                self.moved_at = time.monotonic()
            self.angles[channel] = angle
            health.servo_moved(channel, angle)
            if angle is not None:
                self._remember(channel, angle)
            old = self._relax_timers.pop(channel, None)
            if old:
                old.cancel()
            # Let go once it has had time to get there. A servo held against something it
            # can't push past draws full current and gets hot. Parts that have to keep
            # holding (the gate, the doors) still let go after SERVO_HOLD_LIMIT with no new
            # move, so one jammed at a stop can't cook its servo.
            hold = (getattr(config, "SERVO_HOLD_LIMIT", 0) if channel in keep
                    else getattr(config, "SERVO_HOLD_SECONDS", 0))
            if angle is not None and hold > 0:
                token = object()
                t = threading.Timer(hold, self._relax_after_move, (channel, token))
                t.daemon = True
                t.token = token
                self._relax_timers[channel] = t
                t.start()

    def _stop_up_before_push(self, channel: int, angle: float):
        """Mk2: down, the stop bar rests on the pushers, so a pusher never moves until the
        stop bar is up. Any pusher move (a sort, Home, a test button, a slider) first sends
        the stop bar up and waits config.FEED_PINS_UP_SECONDS for it to get there."""
        servos = self.servos()
        pushers = {servos[p][0] for p in getattr(config, "MK2_PUSHERS", ("push1", "push2")) if p in servos}
        if channel not in pushers or self.angles.get(channel) == angle or "stop" not in servos:
            return
        stop_ch, stop_pos = servos["stop"]
        up = stop_pos.get("up")
        if up is None or self.angles.get(stop_ch) == float(up):
            return
        self.set_angle(stop_ch, up)
        self.pins_up_at = time.monotonic()
        time.sleep(float(getattr(config, "FEED_PINS_UP_SECONDS", 0.6)))

    def _remember(self, channel: int, angle: float):
        """Keep the last angle sent to each servo in data/servo_last.json, so homing after
        a restart can sweep from where the part was instead of jumping."""
        last = self.last_angles()
        if last.get(str(channel)) == angle:
            return
        last[str(channel)] = angle
        try:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = last_angles_file().with_suffix(".tmp")
            tmp.write_text(json.dumps(last))
            tmp.replace(last_angles_file())
        except OSError:
            pass   # only a nicety: homing then just goes straight there

    def last_angles(self) -> dict:
        try:
            last = json.loads(last_angles_file().read_text())
            return last if isinstance(last, dict) else {}
        except (OSError, ValueError):
            return {}

    def _relax_after_move(self, channel, token):
        with self.lock:
            t = self._relax_timers.get(channel)
            if t is None or t.token is not token:
                return            # moved again since: that move has its own timer
            self._relax_timers.pop(channel, None)
            try:
                if self._kit is not None:
                    self._kit.servo[channel].angle = None
                    self.angles[channel] = None
            except OSError:
                self._kit = None

    def _fresh_servos(self):
        """The servo board, set up again if it lost power since we last used it.

        A PCA9685 forgets its 50 Hz setting when its power goes off and on, and wakes
        up asleep. Moves sent to it then do nothing, so check and start over if so."""
        kit = self._servos()
        if kit is None:
            return None
        try:
            asleep = kit._pca.mode1_reg & 0x10
        except (AttributeError, OSError):
            asleep = False     # can't tell (fake board in tests, or a read error): carry on
        if asleep:
            self._kit = None
            kit = self._servos()
        return kit

    def move(self, part: str, position: str, jump: bool = False):
        """Move a part to one of its named positions, e.g. move("pins", "down"). `jump`: go
        straight there even if this part normally glides (the Mault push into a bin)."""
        try:
            channel, positions = self.servos()[part]
            angle = positions[position]
        except KeyError:
            raise ValueError(f"Unknown part or position: {part} {position}")
        moving = self.angles.get(channel) != angle
        start = self.angles.get(channel)
        if start is None:   # let go (relaxed) or just started: sweep from where it was last sent
            start = self.last_angles().get(str(channel))
        speed = None if jump else self._glide_speed(part)
        if speed and start is not None and angle is not None:
            self._sweep(channel, float(start), float(angle), speed)   # smoothly, no jump
        else:
            self.set_angle(channel, angle)
        if part in ("pins", "stop") and position == "up" and moving:
            self.pins_up_at = time.monotonic()

    def pins_up(self) -> float:
        """Put the stop pins up and wait until they are all the way up (config.FEED_PINS_UP_SECONDS
        after they were sent up; no wait if they were up already), so the next card can't
        arrive under a stop bar that is still rising. Returns how long it waited."""
        if self.model() == "mault":
            return 0.0          # no stop bar: the card waits in the module's gate
        self.move(self.stop_part(), "up")
        if self.pins_up_at is None:
            return 0.0
        left = self.pins_up_at + float(getattr(config, "FEED_PINS_UP_SECONDS", 0.6)) - time.monotonic()
        if left <= 0:
            return 0.0
        time.sleep(left)
        return round(left, 2)

    def relax_all(self):
        for channel, _ in self.parts().values():
            self.set_angle(channel, None)

    def home(self, pause: float = 0.4, speed: float | None = None):
        """Every part to its home position (config.SERVO_HOME), with the saved angles, one
        at a time so they don't all draw current at once. Each one sweeps there slowly
        (config.SERVO_HOME_SPEED degrees a second) from the last angle it was sent, so
        nothing slams into a stop; a part with no last angle goes straight there."""
        speed = speed or config.SERVO_HOME_SPEED
        servos, last = self.servos(), self.last_angles()
        health.event("move", "Home: every part to its home position")
        order = per_model(self.model(), "SERVO_HOME")
        for part, position in order.items():
            if part not in servos or position not in servos[part][1]:
                continue
            channel, target = servos[part][0], float(servos[part][1][position])
            start = last.get(str(channel))
            # Pushers no faster than a sort moves them (MK2_PUSH_SPEED / MAULT_PUSH_SPEED).
            glide = self._glide_speed(part)
            part_speed = min(speed, glide) if glide else speed
            if glide and isinstance(start, (int, float)) and part_speed > 0:
                self._sweep(channel, float(start), target, part_speed)   # the same glide as a sort
            elif isinstance(start, (int, float)) and part_speed > 0:
                steps = int(abs(target - start) // 2)            # 2 degree steps
                for i in range(1, steps + 1):
                    self.set_angle(channel, start + (target - start) * i / (steps + 1))
                    time.sleep(2 / part_speed)
            self.set_angle(channel, target)
            time.sleep(pause)

    def drop(self, bin_no: int, pins_seconds=None, doors_seconds=None, tilt_seconds=None, card_gone=None,
             wait_for_card: bool = True):
        """Send the card on the bed to a bin (config.SORT_BINS): drop the stop pins so the
        card slides onto the level tray, then open the trapdoors (bin 2) or tilt the chute
        to the side (bins 1 and 3); then put everything back. About 6 s. Nothing watches the
        camera here (sort_one in feed_watch.py does that). The tray stays level while the
        card slides: tilted first, the card turns as it comes down and catches on the rail
        (seen on the right side, 2026-11-06). `card_gone`, if given, is asked every 0.1 s
        while the pins are down and ends the wait early (after config.SORT_PINS_MIN_SECONDS
        plus a moment to clear) once it says True: sort_one passes the camera's view."""
        if self.model() == "mk2":
            return self._drop_mk2(bin_no, card_gone)
        if self.model() == "mault":
            return self._drop_mault(bin_no, wait_for_card)
        bins = getattr(config, "SORT_BINS", {1: "left", 2: "centre", 3: "right"})
        try:
            position = bins[int(bin_no)]
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"No such bin: {bin_no!r} (bins are {', '.join(map(str, bins))})")
        defaults = self.sort_defaults()
        pins_seconds = float(defaults["pins_seconds"] if pins_seconds is None else pins_seconds)
        doors_seconds = float(defaults["doors_seconds"] if doors_seconds is None else doors_seconds)
        tilt_seconds = float(defaults["tilt_seconds"] if tilt_seconds is None else tilt_seconds)
        use_doors = int(bin_no) == getattr(config, "SORT_DOOR_BIN", 2)
        servos = self.servos()
        if "chute" not in servos or position not in servos["chute"][1]:
            raise ValueError(f"The chute has no '{position}' position: set it on the Machine page")

        def hold(where, seconds, until=None):
            # The chute lets go SERVO_HOLD_SECONDS after a move (so a stalled servo can't
            # cook); a tray left loose sags under the card, so send the angle again meanwhile.
            start = time.monotonic()
            end = start + seconds
            resend = start + 1.0
            least = start + float(getattr(config, "SORT_PINS_MIN_SECONDS", 0.5))
            while True:
                now = time.monotonic()
                if now >= end:
                    return seconds
                if until is not None and until():
                    if self.last_gone_at is None:
                        self.last_gone_at = round(now - start, 2)
                    if now >= least:
                        time.sleep(min(0.3, max(0.0, end - now)))   # let it clear the teeth
                        return round(time.monotonic() - start, 2)
                if now >= resend:
                    self.move("chute", where)
                    resend = now + 1.0
                time.sleep(min(0.1 if until is not None else 1.0, max(0.0, end - time.monotonic())))

        self.last_gone_at = None     # when card_gone first said so, seconds after pins down
        try:
            self.move("chute", "centre")
            self.move("pins", "down")
            self.last_pins_seconds = hold("centre", pins_seconds, card_gone)   # the card slides onto the level tray
            if use_doors:
                self.move("door_r", "open")
                self.move("door_l", "open")
                hold("centre", doors_seconds)
                # The card has fallen through: pins up now, while the doors close, so they
                # are all the way up before the next card is fed (Nic, 2026-11-09: after a
                # trapdoor drop the next card came while the pins were still rising).
                self.move("pins", "up")
                self.move("door_r", "closed")
                self.move("door_l", "closed")
                hold("centre", 0.4)
            else:
                # Pins back up before the tilt: a card sliding sideways off the tray caught
                # on the lowered stop bar (Nic, 2026-11-08).
                if getattr(config, "SORT_PINS_UP_BEFORE_TILT", True):
                    self.move("pins", "up")
                    hold("centre", float(getattr(config, "SORT_PINS_UP_SETTLE", 0.3)))
                self.move("chute", position)
                hold(position, tilt_seconds)        # and off the side of the tilted tray
                self._shake(servos["chute"], position)
        finally:
            self.move("chute", "centre")
            self.move("pins", "up")

    def _drop_mk2(self, bin_no, card_gone=None):
        """Mk2 (MK2.md, Software changes): the stop bar drops and the card lands on level 1;
        the stop bar goes back up before anything else moves (down, it hangs over level 1's
        pusher). Bins 1 and 2: level 1's pusher slides the card off to that side and comes back.
        Bins 3 and 4: both trapdoors open, the card falls to level 2, the doors shut, then
        level 2's pusher does the same."""
        bins = config.SORT_BINS_MK2
        try:
            pusher, side = bins[int(bin_no)]
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"No such bin: {bin_no!r} (bins are {', '.join(map(str, bins))})")
        servos = self.servos()
        for part in ("stop", pusher) + (("door_f", "door_b") if pusher == "push2" else ()):
            if part not in servos:
                raise ValueError(f"Mk2 has no {part}")
        stop_seconds = float(getattr(config, "MK2_STOP_SECONDS", 0.6))
        self.last_gone_at = None
        self.last_pins_seconds = 0.0
        try:
            self.move("push1", "centre")
            self.move("push2", "centre")
            # The doors let go after SERVO_HOLD_LIMIT with no new move and then hang loose:
            # a card dropped onto them falls straight through to level 2 (Nic, 2026-11-24).
            # Shut them, and give them time to get there, before the card comes down.
            for door in ("door_f", "door_b"):
                if door in servos:
                    self.move(door, "closed")
            time.sleep(float(getattr(config, "MK2_DOORS_SECONDS", 0.8)))
            self.move("stop", "down")
            start = time.monotonic()
            least = start + float(getattr(config, "MK2_STOP_MIN_SECONDS", 0.8))
            clear = float(getattr(config, "MK2_STOP_CLEAR_SECONDS", 0.3))
            while time.monotonic() < start + stop_seconds:
                if card_gone is not None and self.last_gone_at is None and card_gone():
                    self.last_gone_at = round(time.monotonic() - start, 2)
                if self.last_gone_at is not None and time.monotonic() >= max(least, start + self.last_gone_at + clear):
                    break
                time.sleep(0.05)
            self.last_pins_seconds = round(time.monotonic() - start, 2)
            self.move("stop", "up")
            time.sleep(float(getattr(config, "FEED_PINS_UP_SECONDS", 0.6)))
            if pusher == "push2":
                self.move("door_f", "open")
                self.move("door_b", "open")
                time.sleep(float(getattr(config, "MK2_DOORS_SECONDS", 0.8)))
                self.move("door_f", "closed")
                self.move("door_b", "closed")
                time.sleep(0.3)
            self._push(servos[pusher], side)
        finally:
            for part, position in (("stop", "up"), ("door_f", "closed"), ("door_b", "closed"),
                                   ("push1", "centre"), ("push2", "centre")):
                if part in servos:
                    self.move(part, position)

    def _drop_mault(self, bin_no, wait_for_card: bool = True):
        """Mault sorter: the card waits in module 1's gate. For a bin on a later module (or
        the end bin) the trapdoors before it open one after the other and the card slides on.
        At its module the paddle opens, the pusher slides the card off to that side, waits,
        comes back, and the paddle shuts. Everything ends shut, pushers in the middle.
        wait_for_card=False skips waiting for the gate sensor (the Calibrate page's dry test moves)."""
        bins = self.bins()
        try:
            module, side = bins[int(bin_no)]
        except (KeyError, TypeError, ValueError):
            if str(bin_no).isdigit() and int(bin_no) in config.SORT_BINS_MAULT:
                raise ValueError(f"Bin {bin_no} is on module 2, which isn't built yet: pick 2 modules on the Calibrate page")
            raise ValueError(f"No such bin: {bin_no!r} (bins are {', '.join(map(str, bins))})")
        servos = self.servos()
        modules = sorted({int(p[1]) for p in servos if p.startswith("m") and p.endswith("_door")})
        through = [m for m in modules if module is None or m < module]
        stagger = float(config.MAULT_STAGGER)
        times = self.drop_times()
        self.last_gone_at = None
        self.last_pins_seconds = 0.0
        try:
            for m in through:
                self.move(f"m{m}_door", "open")
                time.sleep(stagger)
            if through:
                # every floor on the way stays open until the card has had its time to slide
                # through each of them: shut sooner, a floor closed on a card still on its way
                time.sleep(times["floor_seconds"] * len(through))
            if module is not None and f"m{module}_flapA" in servos:
                if wait_for_card:
                    self._wait_for_gate(module)
                self._tip_flap(servos[f"m{module}_{config.MAULT_FLAP_FOR_SIDE[side]}"], times["flap_hold"])
            elif module is not None:
                if f"m{module}_push" not in servos:
                    raise ValueError(f"The Mault sorter has no module {module}")
                if wait_for_card:
                    self._wait_for_gate(module)
                self.move(f"m{module}_paddle", "open")
                time.sleep(float(config.MAULT_PADDLE_SECONDS))
                # The pusher glides (MAULT_PUSH_SPEED); it gets at least MAULT_PUSH_SECONDS
                # to reach each end, counting the glide itself.
                # Out to the side in one jump, so the card is thrown clear (MAULT_PUSH_OUT_GLIDES);
                # back to the centre in a glide, so the centre stays where it was saved.
                started = time.monotonic()
                self.move(f"m{module}_push", side, jump=not getattr(config, "MAULT_PUSH_OUT_GLIDES", False))
                time.sleep(max(0.0, float(config.MAULT_PUSH_SECONDS) - (time.monotonic() - started))
                           + float(config.MAULT_PUSH_HOLD))
                started = time.monotonic()
                self.move(f"m{module}_push", "centre")
                time.sleep(max(0.0, float(config.MAULT_PUSH_SECONDS) - (time.monotonic() - started)))
                # The card is gone and the paddle is still open, as in Camera calibrate: the
                # camera looks at the pusher's green dots and nudges it back if it came back
                # off centre (pusher_check.py). Does nothing unless the check is switched on.
                self.check_pusher(f"m{module}_push", side)
        finally:
            for m in modules:
                for part, position in ((f"m{m}_flapA", "down"), (f"m{m}_flapB", "down"), (f"m{m}_push", "centre"),
                                       (f"m{m}_paddle", "closed"), (f"m{m}_door", "closed")):
                    if part in servos:
                        self.move(part, position)
                        time.sleep(stagger)

    def _tip_flap(self, flap, hold=None):
        """Lift a tilt flap slowly (config.MAULT_FLAP_UP_SECONDS) so the card slides off over
        its hinge into the bin, wait at the top (`hold` seconds: drop_times), and bring it
        back down (MAULT_FLAP_DOWN_SECONDS). Both moves glide (_sweep): a jump flicks the card."""
        channel, positions = flap
        down, up = float(positions["down"]), float(positions["up"])
        span = abs(up - down)
        start = self.angles.get(channel)
        if start is None or abs(float(start) - down) > 0.5:
            self.set_angle(channel, down)
        if span > 0:
            self._sweep(channel, down, up, span / max(0.1, float(config.MAULT_FLAP_UP_SECONDS)))
        time.sleep(float(self.drop_times()["flap_hold"] if hold is None else hold))
        if span > 0:
            self._sweep(channel, up, down, span / max(0.1, float(config.MAULT_FLAP_DOWN_SECONDS)))

    def gates(self) -> dict:
        """The Mault sorter's card sensors: {"hopper": cards in it?, 1: card in module 1's gate?, ...}.
        None for one that isn't fitted (Machine health, "Bin-full sensors (TCRT5000) are wired") or can't be read."""
        from . import bin_sensors
        sensors = bin_sensors.shared()
        fitted = sensors.fitted()["full"]
        seen = {}
        for where, pin in config.MAULT_GATE_PINS.items():
            seen[where] = None
            if not fitted:
                continue
            try:
                with sensors.lock:
                    low = sensors._low(int(pin))
                seen[where] = low if config.BIN_FULL_ACTIVE_LOW else not low
            except Exception:
                pass
        return seen

    def watch_arrivals(self):
        """Start counting the cards that come into module 1 (self.arrivals), in the background.
        A card counts when gate 1 sees one after it has been clear for config.MAULT_ARRIVAL_CLEAR
        seconds, so a card wobbling at the sensor's edge doesn't count twice. Does nothing on
        the other machines or while the gate sensors aren't ticked as wired (asked again every
        couple of seconds). Safe to call more than once."""
        if self._arrivals_thread is not None:
            return
        self._arrivals_thread = threading.Thread(target=self._count_arrivals, name="gate-1-arrivals", daemon=True)
        self._arrivals_thread.start()

    def _gate_1_sees(self, sensors) -> bool | None:
        try:
            with sensors.lock:
                low = sensors._low(int(config.MAULT_GATE_PINS[1]))
        except Exception:
            return None
        return low if config.BIN_FULL_ACTIVE_LOW else not low

    def _count_arrivals(self, stop=None, sensors=None, clock=time.monotonic, sleep=time.sleep):
        from . import bin_sensors
        sensors = sensors or bin_sensors.shared()
        poll = float(getattr(config, "MAULT_ARRIVAL_POLL", 0.03))
        clear_for = float(getattr(config, "MAULT_ARRIVAL_CLEAR", 0.3))
        active, asked = False, None
        clear_since = None      # since when gate 1 has been clear (None: it sees a card, or not known yet)
        while not (stop and stop()):
            now = clock()
            if asked is None or now - asked >= 2.0:      # the settings file: not read on every poll
                asked = now
                try:
                    active = self.model() == "mault" and sensors.fitted()["full"]
                except Exception:
                    active = False
                if not active:
                    clear_since = None
            if not active:
                sleep(0.5)
                continue
            sees = self._gate_1_sees(sensors)
            now = clock()
            if sees is None:
                clear_since = None
            elif not sees:
                if clear_since is None:
                    clear_since = now
            else:
                if clear_since is not None and now - clear_since >= clear_for:
                    self.arrivals += 1
                clear_since = None
            sleep(poll)

    def _wait_for_gate(self, module):
        """Give the card until config.MAULT_GATE_TIMEOUT to show up in this module's gate before
        the paddle and pusher move. No sensor fitted there: carry on at once (the slide time
        has passed). Returns True/False for seen or not, None with no sensor."""
        end = time.monotonic() + float(config.MAULT_GATE_TIMEOUT)
        while True:
            seen = self.gates().get(module)
            if seen is None or seen:
                return seen
            if time.monotonic() >= end:
                health.event("sort", f"No card seen in module {module}'s gate: pushing anyway", "warn")
                return False
            time.sleep(0.05)

    # --- the Mault pusher's camera check: looking and nudging (pusher_check.py) ---

    def _look(self, settle: float, timeout: float):
        """One fresh picture of the module through self.look, or None: no camera here, no
        picture in time, or the camera code tripping over something. Never raises, so a
        camera fault can only ever skip a check."""
        if self.look is None:
            return None
        try:
            return self.look(settle, timeout)
        except Exception:
            return None

    def module_picture(self):
        """A picture of module 1 for module_empty, or None when that can't be checked: not the
        Mault sorter, no camera here, or Camera calibrate not saved (it is what says where the
        module is in the picture)."""
        if self.model() != "mault" or "m1_push" not in self.camera_check()["ref"]:
            return None
        return self._look(float(config.MAULT_EMPTY_SETTLE), float(config.PUSHCAM_FRAME_SECONDS))

    def module_empty(self, before) -> bool | None:
        """After a push: does module 1 look as it did before the card came (`before`, from
        module_picture)? The gate sensor only sees one spot: a card pushed just off it but still
        lying on the module read as sorted (7 cards in a row, 2026-11-30). None: can't tell
        (no picture either time), so the gate's word stands."""
        from .feed_watch import changed_share, small_gray
        box = pusher_check.module_box(self.camera_check()["ref"].get("m1_push"))
        if before is None or box is None:
            return None
        now = self.module_picture()
        if now is None or now.shape != before.shape:
            return None
        try:
            share = changed_share(small_gray(before), small_gray(now), box)
        except Exception:
            return None
        return share < float(config.MAULT_EMPTY_SHARE)

    def check_pusher(self, part: str, side: str | None = None) -> dict:
        """Look at a Mault pusher that should be standing at its centre and nudge it back if
        the camera sees it off (Nic, 2026-11-30: "calibrate it each time you sort a card").
        Called by every drop right after the pusher comes back; `side` is the push it just
        made, for the log. About 0.15 s when nothing is wrong.

        It never moves anything it can't see: no picture, a card in the gate, the dots hidden
        or the camera moved all skip the check (counted, shown on the Calibrate page and in
        the health log) and the sort carries on. Only the offset under the angle changes,
        within config.PUSHCAM_MAX_TRIM and the servo's safe range; the saved positions are
        never touched. Still off after config.PUSHCAM_TRIES nudges: the pusher is put back as
        it was and PusherOff is raised, which stops a drop and a sort run. A reference with no
        dot on the plate only watches: off centre is said ("unsure"), nothing is nudged.
        Returns the check as the page shows it, or {"status": "off"} when the check is
        switched off or this pusher has no reference."""
        cc = self.camera_check()
        servos = self.servos() if cc["on"] and part in cc["ref"] else {}
        if part not in servos:
            return {"status": "off"}
        channel, centre = servos[part][0], float(servos[part][1]["centre"])
        trim = cc["trim"].get(part, 0.0)
        offset = trim + self._nudges.get(channel, 0.0)
        t0 = time.monotonic()
        why = None
        if self.angles.get(channel) != centre:
            why = "the pusher isn't standing at its centre"
        elif self.gates().get(int(part[1])):
            why = f"a card is in module {part[1]}'s gate"
        elif self.look is None:
            why = "no camera on this computer"
        if why:
            out = {"status": "unseen", "why": why, "error": None, "error_after": None, "offset": offset, "tries": 0}
        else:
            def look(after_move):
                return self._look(float(config.PUSHCAM_NUDGE_SETTLE if after_move else config.PUSHCAM_SETTLE),
                                  float(config.PUSHCAM_FRAME_SECONDS))

            def goto(total):
                if self.angles.get(channel) != centre:
                    return False      # a slider or a button moved it meanwhile: leave it alone
                self._set_nudge(channel, centre, total - trim)
                return True
            out = pusher_check.correct(look, goto, cc["ref"][part], centre, offset, pusher_check.room(centre))
        row = self._record_check(part, channel, out, side, trim, t0)
        if out["status"] == "stuck":
            raise PusherOff(row["text"])
        return row

    def _record_check(self, part, channel, out, side, trim, t0) -> dict:
        """Keep one check for the page (camera_last, camera_counts) and the health log, and
        after a nudge that worked move part of it into the saved trim."""
        status = out["status"]
        text, level = pusher_check.describe(part, out, side)
        if status == "fixed":
            new = pusher_check.learned(trim, out["offset"])
            try:
                self._save_trim(part, new)
            except OSError:
                pass          # couldn't save (disk full): the nudge still stands for this stay
            else:
                # the same total stays under the pusher: nothing moves, the split just changes
                self._nudges[channel] = out["offset"] - new
                text += f" Trim is now {new:+.1f}."
                trim = new
        self.camera_counts[status] = self.camera_counts.get(status, 0) + 1
        before = (self.camera_last.get(part) or {}).get("status")
        skipped = status in ("unseen", "moved")
        streak = self._unseen_row.get(part, 0) + 1 if skipped else 0
        self._unseen_row[part] = streak
        # "ok" is counted, not listed: a long run would push the problems out of the list.
        # A skipped check, or one that only watched, is listed when it starts happening, not
        # for every card after that.
        listed = (status in ("fixed", "stuck") or (status == "unsure" and before != "unsure")
                  or (skipped and (streak == 1 or (status == "moved" and before != "moved"))))
        if skipped and streak == int(config.PUSHCAM_SKIPS_WARN):
            text = (f"The camera hasn't been able to check {pusher_check.who(part)} for {streak} cards in a row "
                    f"({out.get('why')}). Lights on? Something lying on module {part[1]}? "
                    "If the camera moved, press Camera calibrate.")
            listed = True
        row = {"at": time.time(), "status": status, "side": side, "why": out.get("why") or "",
               "error": out.get("error"), "error_after": out.get("error_after"),
               "offset": round(float(out.get("offset") or 0.0), 1), "trim": trim, "tries": out.get("tries", 0),
               "ms": round(1000 * (time.monotonic() - t0)), "text": text}
        self.camera_last[part] = row
        if listed:
            health.event("pusher", text, level, part=part, error=out.get("error"), trim=trim, tries=out.get("tries", 0))
        return row

    def camera_calibrate(self, part: str = "m1_push") -> dict:
        """Camera calibrate (Calibrate page): with the module empty, sweep a Mault pusher slowly
        from its saved left to its saved right and back, a few degrees at a time, taking a
        picture at each stop, and let pusher_check.learn work out where the green dots go.
        The saved trim (if the check is on and has learned one) stays under the angles, as it
        is under the slider and Go to in step 2; only this stay's nudge is dropped. So the
        pusher is left standing exactly where Go to centre puts it, to be looked at before
        Save, and "not straight: set its centre in step 2, calibrate again" gets somewhere.
        It is never asked past the saved left and right. Nothing is saved here: the answer (a
        table, a small picture with the dots marked, a plain message) goes to the page and
        the reference waits for camera_reference_save. About 15 s."""
        if self.model() != "mault":
            raise ValueError("Camera calibrate is for the Mault sorter.")
        servos = self.servos()
        if part not in config.MAULT_PUSHERS or part not in servos:
            raise ValueError(f"No such pusher: {part}")
        n = int(part[1])
        channel, positions = servos[part]
        centre, left, right = (float(positions[k]) for k in ("centre", "left", "right"))
        lo, hi = sorted((left, right))
        if hi - lo < 10 or not lo + 2 <= centre <= hi - 2:
            raise ValueError("Save the pusher's centre, left and right first (step 2): centre has to sit "
                             "between left and right, at least 10 degrees apart.")
        if self.gates().get(n):
            raise ValueError(f"Take the card out of module {n} first.")
        if self.look is None:
            raise RuntimeError("This computer has no camera on the machine: open the Pi's own page.")
        if self._look(0.0, 2.0) is None:      # before anything moves
            raise RuntimeError("No camera picture: is the camera on and picked on the Scan page?")
        angles = pusher_check.sweep_angles(lo, centre, hi, config.PUSHCAM_SWEEP_STEP)
        order = angles + angles[-2::-1]       # up, then back down: the difference is the linkage's play
        paddle = f"m{n}_paddle"
        speed = float(config.SERVO_HOME_SPEED)
        started = time.monotonic()
        shots, at = [], centre
        self._nudges.pop(channel, None)
        under = self._offset(channel)      # the trim the whole sweep has under it
        health.event("pusher", f"Camera calibrate: sweeping module {n}'s pusher from {lo:g} to {hi:g} degrees", part=part)
        try:
            if paddle in servos:
                self.move(paddle, "open")          # out of the pusher's way, as in a sort
                time.sleep(float(config.MAULT_PADDLE_SECONDS))
            self.move(part, "centre")
            for a in order:
                self._sweep(channel, at, a, speed)
                at = a
                shots.append((a, self._look(float(config.PUSHCAM_SWEEP_SETTLE), 2.0)))
        finally:
            try:
                self._sweep(channel, at, centre, speed)
            finally:
                if paddle in servos:
                    self.move(paddle, "closed")
        out = pusher_check.learn(shots, centre)
        if out["ok"] and self._offset(channel) != under:
            # the switch was flipped (or a trim saved) half way: the pictures don't belong together
            out = out | {"ok": False, "table": [], "message": "The camera check was switched or its trim changed "
                                                              "during the sweep: press Camera calibrate again."}
            out.pop("ref", None)
        ref, seen = out.pop("ref", None), out.pop("seen", None)
        pictures = [pic for a, pic in shots if pic is not None and a == centre] + [pic for _, pic in shots if pic is not None]
        out["preview"] = pusher_check.preview(pictures[0] if pictures else None, ref, centre, seen)
        out.update(part=part, centre=centre, seconds=round(time.monotonic() - started, 1))
        if out["ok"]:
            self._camera_proposal[part] = (time.monotonic(), ref, under)
        else:
            self._camera_proposal.pop(part, None)
        health.event("pusher", "Camera calibrate: " + out["message"], "info" if out["ok"] else "warn", part=part)
        return out

    def _camera_state(self, servos: dict) -> dict:
        """The camera check for the Calibrate page and Machine health: on or off, and per built
        pusher its reference (in short; "fixed" 0 means it only watches), trim, and the last check."""
        cc = self.camera_check()
        parts = {}
        for part in servos:
            if part not in config.MAULT_PUSHERS:
                continue
            ref = cc["ref"].get(part)
            parts[part] = {
                "reference": None if ref is None else {"saved_at": ref.get("saved_at"), "dots": len(ref["dots"]),
                                                       "fixed": len(ref["fixed"]), "slack": ref["slack"],
                                                       "swept": ref["swept"]},
                "pending": part in self._camera_proposal,
                "trim": cc["trim"].get(part, 0.0),
                "nudge": round(self._nudges.get(servos[part][0], 0.0), 1),
                "unseen_row": self._unseen_row.get(part, 0),
                "last": self.camera_last.get(part)}
        return {"on": cc["on"], "camera": self.look is not None,
                "tolerance": float(config.PUSHCAM_TOLERANCE), "max_trim": float(config.PUSHCAM_MAX_TRIM),
                "skips_warn": int(config.PUSHCAM_SKIPS_WARN),
                "counts": dict(self.camera_counts), "parts": parts}

    def gates_watch(self, ms: float = 0) -> dict:
        """The Mault sensors for the Calibrate page: {"fitted", "pins", "now": {where: True/False/None},
        "seen": {where: saw a card at any moment in the next `ms` milliseconds}}. A card flicking
        past a gate is quicker than the page asks, so it reads every 10 ms for up to a second."""
        from . import bin_sensors
        ms = max(0.0, min(1000.0, float(ms or 0)))
        built = self.mault_modules()
        wanted = {k: v for k, v in config.MAULT_GATE_PINS.items() if k == "hopper" or int(k) <= built}
        now = {k: v for k, v in self.gates().items() if k in wanted}
        seen = dict(now)
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            time.sleep(0.01)
            for k, v in self.gates().items():
                if k in seen and v:
                    seen[k] = True
            now = {k: v for k, v in self.gates().items() if k in wanted}
        return {"fitted": bin_sensors.shared().fitted()["full"],
                "pins": {str(k): v for k, v in wanted.items()},
                "now": {str(k): v for k, v in now.items()},
                "seen": {str(k): v for k, v in seen.items()}}

    def recentre_mault(self):
        """Mault: put every module back before a card is fed, one part at a time (the 5 V
        supply sags when two servos start together): pusher to the centre, paddles shut,
        trapdoor shut, then a moment to settle. Parts that stand there already are told
        again (so they keep holding) but not waited for, and the settling counts from the
        last part that really moved."""
        servos = self.servos()
        pause = float(getattr(config, "MAULT_RECENTRE_PAUSE", 0.3))
        for m in range(1, self.mault_modules() + 1):
            for part, position in ((f"m{m}_flapA", "down"), (f"m{m}_flapB", "down"), (f"m{m}_push", "centre"),
                                   (f"m{m}_paddle", "closed"), (f"m{m}_door", "closed")):
                if part in servos:
                    channel, positions = servos[part]
                    there = self.angles.get(channel) == positions[position]
                    self.move(part, position)
                    if not there:
                        time.sleep(pause)
        settle = float(getattr(config, "MAULT_RECENTRE_SETTLE", 0.8))
        if self.moved_at is not None:
            settle -= time.monotonic() - self.moved_at
        if settle > 0:
            time.sleep(settle)

    def feed_pulsed(self, speed=None, should_stop=None, pulse=None, pause=None,
                    pullback=None, pullback_speed=None, keep_half_out: bool = False) -> dict:
        """Mault: feed one card into module 1 the way that worked by hand: the feeder turns in
        short pulses (config.MAULT_FEED_PULSE) and gate 1 is read in the pause after each
        (MAULT_FEED_PAUSE), so it stops the moment the card arrives instead of dragging the
        next one out with it. Then it runs backwards for a moment (MAULT_PULLBACK_*), which
        pulls the following card back into the hopper. Gives up after MAULT_FEED_PULSED_MAX
        seconds, and at once when should_stop() says so; both end with the same pull-back, so
        a card that came half way out goes back in. With keep_half_out a feed that gave up
        with cards still in the hopper isn't pulled back: the next feed brings the card the
        rest of the way instead of starting it over.
        The pulse, pause and pull-back come from the saved feeder settings (Calibrate page)
        unless given here.
        Returns {"result": "landed" | "none" | "stopped", "pulses", "seconds", "pullback"}.
        Raises RuntimeError when gate 1's sensor isn't wired or already sees a card."""
        if self.model() != "mault":
            raise ValueError("The pulsed feed is for the Mault sorter (it watches module 1's gate sensor)")
        before = self.gates().get(1)
        if before is None:
            raise RuntimeError(SENSORS_OFF)
        if before:
            raise RuntimeError("Gate 1 already sees a card: take it off the module (or check the sensor).")
        d = self.feeder_defaults()
        speed = min(1.0, max(0.1, float(speed or d["speed"])))
        pulse = min(0.5, max(0.02, float(d["pulse"] if pulse is None else pulse)))
        pause = min(1.0, max(0.02, float(d["pause"] if pause is None else pause)))
        back = min(1.5, max(0.0, float(d["pullback"] if pullback is None else pullback)))
        back_speed = min(1.0, max(0.1, float(d["pullback_speed"] if pullback_speed is None else pullback_speed)))
        limit = min(15.0, max(0.5, float(getattr(config, "MAULT_FEED_PULSED_MAX", 5.0))))
        start = time.monotonic()
        result, pulses = "none", 0
        try:
            most = feed_pulse_cap(speed)
            # (the time allowed grows with the pulses: 30 pulses take 6 s)
            limit *= most / max(1, int(getattr(config, "MAULT_FEED_MAX_PULSES", 10)))
            while result == "none" and time.monotonic() - start < limit and pulses < most:
                if should_stop is not None and should_stop():
                    result = "stopped"
                    break
                self.feed(seconds=pulse, speed=speed)
                pulses += 1
                time.sleep(pulse)
                self.stop_feeder()
                end = time.monotonic() + pause
                while True:
                    if self.gates().get(1):
                        result = "landed"
                        break
                    if time.monotonic() >= end:
                        break
                    time.sleep(0.01)
            took = round(time.monotonic() - start, 2)
            if keep_half_out and result == "none" and self.gates().get("hopper") is True:
                back = 0.0
            if back > 0 and pulses:
                self.feed(seconds=back, speed=back_speed, backward=True)
                time.sleep(back)
        finally:
            self.stop_feeder()      # never leave the feeder turning
        health.event("feed", f"Pulsed feed: {result} after {pulses} pulses, {took:g} s"
                     if result != "none" else f"Pulsed feed: nothing reached gate 1 in {took:g} s ({pulses} pulses)",
                     "info" if result == "landed" else "warn")
        return {"result": result, "pulses": pulses, "seconds": took, "pullback": back if pulses else 0.0}

    def feed_to_gate(self, speed=None, max_seconds=None) -> dict:
        """Mault: turn the feeder until module 1's gate sensor sees a card, keep pushing for the
        saved "push after" seconds, and stop; or stop after max_seconds (config.MAULT_FEED_MAX_SECONDS).
        With no gate sensor ticked as wired it is a timed push of max_seconds.
        Returns {"seen": True/False/None, "seconds", "message"}."""
        if self.model() != "mault":
            raise ValueError("Feed to the gate is for the Mault sorter (it watches module 1's gate sensor)")
        limit = min(5.0, max(0.2, float(max_seconds or getattr(config, "MAULT_FEED_MAX_SECONDS", 3.0))))
        after = float(self.feeder_defaults().get("push") or 0.0)
        before = self.gates().get(1)
        if before:
            return {"seen": True, "seconds": 0.0,
                    "message": "Gate 1 already sees a card: take it out (or check the sensor), then try again."}
        start = time.monotonic()
        self.feed(seconds=limit, speed=speed)
        if before is None:
            return {"seen": None, "seconds": limit,
                    "message": f"No gate sensor ticked as wired, so the feeder just turned for {limit:g} s."}
        try:
            while time.monotonic() < start + limit:
                if self.gates().get(1):
                    took = round(time.monotonic() - start, 2)
                    if after > 0:
                        time.sleep(after)
                    return {"seen": True, "seconds": took,
                            "message": f"Gate 1 saw the card after {took:g} s" + (f", then pushed {after:g} s more." if after else ".")}
                time.sleep(0.01)
        finally:
            self.stop_feeder()
        return {"seen": False, "seconds": limit,
                "message": f"No card reached gate 1 in {limit:g} s. Cards in the hopper? Feeder turning the right way?"}

    def _feeder_servo(self):
        """The Mault feeder's continuous servo on the servo board, or None with servo_error set."""
        kit = self._fresh_servos()
        return None if kit is None else kit.continuous_servo[int(config.MAULT_FEEDER_CHANNEL)]

    def _glide_speed(self, part):
        """Degrees a second a pusher sweeps at, or None for a part that just jumps. Mk2 pushers
        glide at MK2_PUSH_SPEED. Mault pushers glide at MAULT_PUSH_SPEED: a fast jump threw the
        arm past its angle and it settled 5-10 degrees off, centre 80 ending at 85-90
        (Nic, 2026-11-30). 0 turns the Mault glide off."""
        model = self.model()
        if model == "mk2" and part in getattr(config, "MK2_PUSHERS", ()):
            return float(getattr(config, "MK2_PUSH_SPEED", 45)) or None
        if model == "mault" and part in getattr(config, "MAULT_PUSHERS", ()):
            return float(getattr(config, "MAULT_PUSH_SPEED", 0)) or None
        if model == "mault" and part in getattr(config, "MAULT_FLAPS", ()):
            return float(getattr(config, "MAULT_FLAP_SPEED", 0)) or None    # never slammed up or down
        return None

    def _sweep(self, channel, a, b, speed=None):
        """Turn a pusher from angle a to b at a slow average speed (config.MK2_PUSH_SPEED
        degrees a second), so it eases the card along instead of shoving it into a jam
        (Nic, 2026-11-24). It starts and stops gently (a cosine ease) and moves in steps of
        about config.MK2_PUSH_STEP degrees at a steady rate, which a cheap servo follows as one
        smooth glide instead of a row of little jerks (Nic, 2026-11-26: "they moved so clunky")."""
        speed = float(speed or getattr(config, "MK2_PUSH_SPEED", 45))
        step = float(getattr(config, "MK2_PUSH_STEP", 1))
        span = b - a
        steps = max(1, int(math.ceil(abs(span) / step)))
        tick = abs(span) / speed / steps
        for i in range(1, steps + 1):
            eased = (1 - math.cos(math.pi * i / steps)) / 2
            self.set_angle(channel, b if i == steps else round(a + span * eased, 2))
            time.sleep(tick)

    def _push(self, pusher, side, speed=None):
        """Sweep a pusher from the centre to one side at a steady speed, wait, and sweep back."""
        channel, positions = pusher
        centre, end = float(positions["centre"]), float(positions[side])
        self._sweep(channel, centre, end, speed)
        time.sleep(float(getattr(config, "MK2_PUSH_HOLD", 0.3)))
        self._sweep(channel, end, centre, speed)

    def _shake(self, chute, position, shakes=None, seconds=None):
        """Rock the tilted tray half way back towards level and tilt it again, a few times
        (config.SORT_TILT_SHAKES), so a card left on the tray slides off. Half way, not level:
        a card nearly off the edge shouldn't slide back into the middle."""
        shakes = int(getattr(config, "SORT_TILT_SHAKES", 0) if shakes is None else shakes)
        seconds = float(getattr(config, "SORT_SHAKE_SECONDS", 0.4) if seconds is None else seconds)
        channel, positions = chute
        if shakes <= 0 or "centre" not in positions:
            return
        tilted, level = float(positions[position]), float(positions["centre"])
        half = round(level + (tilted - level) / 2, 1)
        # Each shake tilts further than the saved tilt (Nic, 2026-11-08: "a bigger angle when
        # it shakes"), by config.SORT_SHAKE_EXTRA degrees away from level.
        extra = float(getattr(config, "SORT_SHAKE_EXTRA", 0.0))
        side = 1.0 if tilted >= level else -1.0
        deeper = round(max(0.0, min(180.0, tilted + side * extra)), 1)
        for _ in range(shakes):
            self.set_angle(channel, half)
            time.sleep(seconds)
            if extra > 0:
                self.set_angle(channel, deeper)
            else:
                self.move("chute", position)
            time.sleep(seconds)
        if extra > 0:
            self.move("chute", position)

    def self_test(self, pause: float = 0.6) -> list[dict]:
        """Moves every servo through its positions and back, then nudges the feeder.
        Returns what worked, one line per part, for the Maintenance page."""
        report = []
        for part, (channel, positions) in self.servos().items():
            try:
                names = list(positions)
                for pos in names + names[:1]:      # through each one, then back to the first
                    self.move(part, pos)
                    time.sleep(pause)
                self.set_angle(channel, None)
                report.append({"part": part, "ok": True, "detail": "moved to " + ", ".join(names)})
            except (RuntimeError, OSError, ValueError) as e:
                report.append({"part": part, "ok": False, "detail": str(e)})
        try:
            self.feed(seconds=0.3, speed=0.6)
            time.sleep(0.4)
            report.append({"part": "feeder", "ok": True, "detail": "turned for 0.3 seconds"})
        except (RuntimeError, OSError, ValueError) as e:
            report.append({"part": "feeder", "ok": False, "detail": str(e)})
        return report

    # --- feeder -------------------------------------------------------------

    def feed(self, seconds: float = None, speed: float = None, backward: bool = False):
        """Turn the feeder roller for a moment, then stop on its own."""
        defaults = self.feeder_defaults()
        seconds = min(5.0, max(0.05, float(seconds or defaults["seconds"])))
        speed = min(1.0, max(0.1, float(speed or defaults["speed"])))
        mault = self.model() == "mault"
        with self.lock:
            motor = self._feeder_servo() if mault else self._feeder()
            if motor is None:
                raise RuntimeError(self.servo_error if mault else self.feeder_error)
            if self._stop_timer:
                self._stop_timer.cancel()
            if defaults["reverse"]:
                backward = not backward
            if mault:
                motor.throttle = -speed if backward else speed
            else:
                (motor.backward if backward else motor.forward)(speed)
            health.feeder_pulse(seconds, speed, backward)
            self.feeding = True
            self._stop_timer = threading.Timer(seconds, self.stop_feeder)
            self._stop_timer.daemon = True
            self._stop_timer.start()

    def stop_feeder(self):
        with self.lock:
            if self._stop_timer:
                self._stop_timer.cancel()
                self._stop_timer = None
            if self._motor is not None:
                self._motor.stop()
            if self._kit is not None and self.model() == "mault":
                try:
                    # no pulse at all, so the servo stands still instead of creeping
                    self._kit.continuous_servo[int(config.MAULT_FEEDER_CHANNEL)].fraction = None
                except OSError:
                    self._kit = None
            self.feeding = False

    # --- for the page -------------------------------------------------------

    def state(self) -> dict:
        servos, defaults = self.servos(), self.feeder_defaults()
        model = self.model()
        factory = parts_for(model)
        cam = self._camera_state(servos) if model == "mault" else None
        with self.lock:
            self._servos()
            if model != "mault":
                self._feeder()
            feeder_ok = self._kit is not None if model == "mault" else self._motor is not None
            return {
                "servos": {"ok": self._kit is not None, "error": self.servo_error},
                "feeder": {"ok": feeder_ok, "error": self.servo_error if model == "mault" else self.feeder_error,
                           "running": self.feeding},
                "parts": {part: {"channel": ch, "positions": pos,
                                 "factory": factory[part][1],
                                 "angle": self.angles.get(ch)}
                          for part, (ch, pos) in servos.items()},
                "feeder_defaults": defaults,
                "sort_defaults": self.sort_defaults(),
                "wide_travel": self.wide_travel(),
                "home_at_startup": self.home_at_startup(),
                "customized": settings_file().exists(),
                "model": model,
                "relay": {"on": self._relay is not None and bool(self._relay.value),
                          "error": self.relay_error} if model == "mk2" else None,
                "models": MODELS,
                "gates": {str(k): v for k, v in self.gates().items()} if model == "mault" else None,
                "modules": self.mault_modules() if model == "mault" else None,
                "eject": self.mault_eject() if model == "mault" else None,
                "drop_times": self.drop_times() if model == "mault" else None,
                "camera_check": cam,
                "pulse": list(self.pulse_range()),
                "percent_ticks": list(getattr(config, "MAULT_PERCENT_TICKS", (120, 490))),
                "bins": list(self.bins()),
            }


def add_machine_routes(app, machine: Machine, web_dir):
    """The Machine page and its API, added to the scanner app."""

    @app.get("/machine")
    def machine_page():
        return send_from_directory(web_dir, "machine.html")

    @app.get("/machine/calibrate")
    def calibrate_page():
        return send_from_directory(web_dir, "calibrate.html")

    # the error itself goes to the log; the page gets the plain advice
    HARDWARE = "Lost touch with the servo board. Check its power and wiring, then try again."
    SAVING = "Couldn't save that. Is the data folder full or read-only?"

    def answer(action, oserror=HARDWARE, guard=None):
        """Run a page action. guard="check": refused (409) while a run drives the machine;
        guard="claim": also keeps runs out until this action is done (Home, Bin drops)."""
        try:
            if guard == "claim":
                claim(machine, "move you started")
                try:
                    action()
                finally:
                    release(machine, "move you started")
            else:
                if guard:
                    check_free(machine)
                action()
        except Busy as e:
            return jsonify(error=str(e)), 409
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except PusherOff as e:   # check_pusher has put it in the health log already
            return jsonify(error=str(e)), 503
        except RuntimeError as e:
            health.event("error", f"{request.path}: {e}", "bad")
            return jsonify(error=str(e)), 503
        except OSError as e:     # the servo board lost power, an I2C glitch, a full disk
            print(f"Machine: {oserror} ({e})")
            health.event("error", f"{request.path}: {oserror}", "bad")
            return jsonify(error=oserror), 503
        return jsonify(machine.state())

    @app.get("/api/machine")
    def machine_state():
        return jsonify(machine.state())

    @app.post("/api/machine/move")
    def machine_move():
        body = request.get_json(silent=True) or {}
        if "angle" in body:
            return answer(lambda: machine.set_angle(int(body.get("channel", -1)), body["angle"]), guard="check")
        return answer(lambda: machine.move(str(body.get("part")), str(body.get("position"))), guard="check")

    @app.post("/api/machine/home")
    def machine_home():
        return answer(machine.home, guard="claim")

    @app.post("/api/machine/relax")
    def machine_relax():
        return answer(machine.relax_all)

    @app.post("/api/machine/feed")
    def machine_feed():
        body = request.get_json(silent=True) or {}
        return answer(lambda: machine.feed(body.get("seconds"), body.get("speed"),
                                           bool(body.get("backward"))),
                      "Lost touch with the feeder motor. Check its wiring, then try again.", guard="check")

    @app.post("/api/machine/stop")
    def machine_stop():
        return answer(machine.stop_feeder)

    @app.post("/api/machine/drop")
    def machine_drop():
        """Send the card on the bed to a bin (no feeding, no camera)."""
        body = request.get_json(silent=True) or {}
        if body.get("wait") is False:   # the Calibrate page's dry test: no card, no waiting for one
            return answer(lambda: machine.drop(body.get("bin"), wait_for_card=False), guard="claim")
        return answer(lambda: machine.drop(body.get("bin"), body.get("pins_seconds"),
                                           body.get("doors_seconds"), body.get("tilt_seconds")), guard="claim")

    @app.get("/api/machine/gates")
    def machine_gates():
        """The Mault sensors, live: ?ms=300 also says whether each one saw a card at any
        moment in the next 300 ms (Calibrate page)."""
        try:
            return jsonify(machine.gates_watch(float(request.args.get("ms") or 0)))
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503

    @app.post("/api/machine/feed_gate")
    def machine_feed_gate():
        """Mault: feed until module 1's gate sees a card (Calibrate page)."""
        body = request.get_json(silent=True) or {}
        out = {}
        def run():
            out.update(machine.feed_to_gate(body.get("speed"), body.get("max_seconds")))
        got = answer(run, "Lost touch with the feeder servo. Check its wiring, then try again.", guard="claim")
        if isinstance(got, tuple):
            return got
        return jsonify(got.get_json() | {"feed": out})

    @app.post("/api/machine/feed_pulsed")
    def machine_feed_pulsed():
        """Mault: feed one card the way a sort run does: short pulses until gate 1 sees it,
        then the pull-back (Calibrate page, Feed one like a sort). Values not given are the saved ones."""
        body = request.get_json(silent=True) or {}
        out = {}
        def num(key):
            v = body.get(key)
            return None if v in (None, "") else float(v)
        def run():
            out.update(machine.feed_pulsed(num("speed"), pulse=num("pulse"), pause=num("pause"),
                                           pullback=num("pullback"), pullback_speed=num("pullback_speed")))
        got = answer(run, "Lost touch with the feeder servo. Check its wiring, then try again.", guard="claim")
        if isinstance(got, tuple):
            return got
        return jsonify(got.get_json() | {"feed": out})

    @app.post("/api/machine/camera_calibrate")
    def machine_camera_calibrate():
        """Mault: sweep a pusher and learn where its green dots go (Calibrate page, Camera
        check). Nothing is saved until /api/machine/save {"camera_reference": true}."""
        body = request.get_json(silent=True) or {}
        out = {}
        def run():
            out.update(machine.camera_calibrate(str(body.get("part") or "m1_push")))
        got = answer(run, guard="claim")
        if isinstance(got, tuple):
            return got
        return jsonify(got.get_json() | {"calibrate": out})

    @app.post("/api/machine/save")
    def machine_save():
        """Keep an angle as a named position, or the feeder's seconds and speed."""
        body = request.get_json(silent=True) or {}
        # the camera check's two saves come first: they name their pusher with "pusher", never "part"
        if "camera_reference" in body:
            return answer(lambda: machine.camera_reference_save(bool(body["camera_reference"]),
                                                                str(body.get("pusher") or "m1_push")), SAVING)
        if "camera_check" in body:
            return answer(lambda: machine.set_camera_check(bool(body["camera_check"])), SAVING)
        if "part" in body:
            return answer(lambda: machine.save_position(str(body["part"]), str(body.get("position")),
                                                        body.get("angle")), SAVING)
        if "model" in body:
            return answer(lambda: machine.set_model(str(body["model"])), SAVING, guard="check")
        if "mault_modules" in body:
            return answer(lambda: machine.set_mault_modules(body["mault_modules"]), SAVING, guard="check")
        if "mault_eject" in body:
            return answer(lambda: machine.set_mault_eject(str(body["mault_eject"])), SAVING, guard="check")
        if "mault_drop" in body:
            times = body["mault_drop"] if isinstance(body["mault_drop"], dict) else {}
            return answer(lambda: machine.save_drop_times(times.get("floor_seconds"), times.get("flap_hold")), SAVING)
        if "home_at_startup" in body:
            return answer(lambda: machine.set_home_at_startup(bool(body["home_at_startup"])), SAVING)
        if "wide_travel" in body:
            return answer(lambda: machine.set_wide_travel(bool(body["wide_travel"])), SAVING)
        if "sort" in body:
            return answer(lambda: machine.save_sort(**(body["sort"] if isinstance(body["sort"], dict) else {})), SAVING)
        if "reverse" in body and "seconds" not in body:
            return answer(lambda: machine.set_feeder_reverse(bool(body["reverse"])), SAVING)
        return answer(lambda: machine.save_feeder(body.get("seconds"), body.get("speed"),
                                                  body.get("backoff"), body.get("push"),
                                                  body.get("pulse"), body.get("pause"),
                                                  body.get("pullback"), body.get("pullback_speed")), SAVING)

    @app.post("/api/machine/reset")
    def machine_reset():
        return answer(machine.reset_saved, SAVING)

    @app.post("/api/machine/test")
    def machine_test():
        try:
            claim(machine, "self-test")
        except Busy as e:
            return jsonify(error=str(e)), 409
        try:
            report = machine.self_test()
        finally:
            release(machine, "self-test")
        return jsonify(machine.state() | {"test": report})


def home_at_startup(machine: Machine, tries: int = 3, wait: float = 5.0):
    """Run once when the app starts (app.py main): put every part in its home position with
    the saved angles, unless that's turned off on the Machine page. The servo board can
    take a moment to show up after boot, so it tries a few times."""
    if not machine.home_at_startup():
        return
    for attempt in range(tries):
        try:
            machine.home()
            print("Machine: every part is at its home position.")
            return
        except (RuntimeError, OSError, ValueError) as e:
            error = e
            if attempt < tries - 1:
                time.sleep(wait)
    print(f"Machine: couldn't go to the home positions at startup ({error}).")
