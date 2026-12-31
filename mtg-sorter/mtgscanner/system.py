"""Looking after the Pi: health, updates, restarts, logs, Wi-Fi and backups.

The Maintenance page (/maintenance in the app) is built on this. Everything here reads
what it can and says plainly when something isn't available, so the page also opens on
a PC (where most of it is "only on the Pi").

The app runs as the user nic, not as root. Anything that needs root (restarting the
service, rebooting, saving a Wi-Fi network) goes through one small helper,
deploy/mtg-sorter-admin, which deploy/install.sh puts in /usr/local/sbin and lets nic
run with sudo without a password. It only does the handful of jobs it knows.
"""

import csv
import io
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
import zlib
import logging
from collections import deque
from datetime import datetime
from pathlib import Path

from . import applog, config
from .collection import COLLECTION_LOCK

log = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = APP_DIR.parent
ADMIN = "/usr/local/sbin/mtg-sorter-admin"
UPDATE_STATUS = config.DATA_DIR / "update_status.json"   # written by deploy/update.sh
BACKUP_DIR = config.DATA_DIR / "backups"                 # copies made before a restore
SETUP_HINT = ("The maintenance helper isn't installed yet. It installs itself within 5 minutes of an "
              "update, or run: bash ~/HomeLab/mtg-sorter/deploy/setup.sh")
DOCKER_HINT = ("This copy runs as a Docker container on the server, so it has no Pi to reboot, shut down "
               "or update from here. Updates arrive as a new image: on Unraid's Docker tab press Check for "
               "updates, then Update next to mtg-sorter (your data stays). The sorter's own Pi has its own "
               "Maintenance page.")
ON_PI = sys.platform.startswith("linux") and Path("/proc/device-tree/model").exists()
# The Docker image (see ../Dockerfile and deploy/UNRAID.md): no hardware, and updates come as a new image.
IN_DOCKER = bool(os.environ.get("MTG_IN_DOCKER")) or Path("/.dockerenv").exists()
# The Pi running the Docker image (deploy/mtg-sorter-docker.service sets MTG_HOST_BRIDGE).
# The app can't use sudo from inside the container, so it asks the Pi for root jobs by
# dropping a file in data/host/ that deploy/mtg-sorter-host picks up. See deploy/PI_DOCKER.md.
HOST_BRIDGE = IN_DOCKER and bool(os.environ.get("MTG_HOST_BRIDGE"))
# Which copy of the app this is: the Docker image's commit, else when it started. Every answer
# carries it (speed.py), so an open page notices an update and loads the new version itself.
APP_VERSION = os.environ.get("MTG_VERSION", "")[:7] or f"run-{int(time.time())}"
SELF_UPDATE_QUIET = 30 * 60   # the server's updater reports every 5 minutes; silent this long, it's off


def host_dir() -> Path:
    return config.DATA_DIR / "host"


def run(cmd: list[str], timeout: float = 10, input: str | None = None) -> tuple[bool, str]:
    """Runs a command, returning (worked, its output). Never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)


def admin_installed() -> bool:
    if HOST_BRIDGE:
        return host_dir().is_dir()
    return Path(ADMIN).exists()


def ask_host(args, input: str | None = None, timeout: float = 30) -> tuple[bool, str]:
    """From inside Docker on the Pi: has the Pi run mtg-sorter-admin with these arguments."""
    rid = f"{int(time.time() * 1000)}-{secrets.token_hex(4)}"
    req, res = host_dir() / f"req-{rid}.json", host_dir() / f"res-{rid}.json"
    tmp = req.with_suffix(".tmp")
    tmp.write_text(json.dumps({"args": list(args), "input": input or ""}))
    os.chmod(tmp, 0o600)
    tmp.replace(req)   # whole, so the Pi never reads half a request
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            answer = json.loads(res.read_text())
            res.unlink(missing_ok=True)
            return bool(answer.get("ok")), str(answer.get("out") or "")
        except (OSError, ValueError):
            time.sleep(0.2)
    req.unlink(missing_ok=True)
    return False, ("The Pi didn't pick up the job. Is mtg-sorter-host.path running? "
                   "On the Pi: sudo systemctl enable --now mtg-sorter-host.path")


def admin(*args: str, input: str | None = None, timeout: float = 30) -> str:
    """Asks the root helper to do one of its jobs. Raises RuntimeError in plain words."""
    if not admin_installed():
        raise RuntimeError(SETUP_HINT)
    if HOST_BRIDGE:
        ok, out = ask_host(args, input=input, timeout=timeout)
        if not ok:
            raise RuntimeError(out or "That didn't work.")
        return out
    ok, out = run(["sudo", "-n", ADMIN, *args], timeout=timeout, input=input)
    if not ok:
        if "password is required" in out or "a terminal is required" in out:
            raise RuntimeError("The Pi asked for a password, so the helper isn't fully set up. " + SETUP_HINT)
        raise RuntimeError(out or "That didn't work.")
    return out


def later(*args: str, delay: float = 1.0):
    """Runs an admin job after the page has had its answer (for restart, reboot, power off)."""
    def go():
        time.sleep(delay)
        try:
            admin(*args)
        except RuntimeError as e:
            log.error("%s failed: %s", " ".join(args), e)
    threading.Thread(target=go, daemon=True).start()


# --- Readings --------------------------------------------------------------------------

def model() -> str | None:
    try:
        return Path("/proc/device-tree/model").read_text().strip("\x00\n ")
    except OSError:
        return None


def temperature() -> float | None:
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


# What each bit of `vcgencmd get_throttled` means.
THROTTLE_BITS = {0: "under-voltage now", 1: "speed capped now", 2: "slowed down now", 3: "too hot now",
                 16: "under-voltage since it started", 17: "speed capped since it started",
                 18: "slowed down since it started", 19: "too hot since it started"}


def throttled() -> int | None:
    ok, out = run(["vcgencmd", "get_throttled"], timeout=3)
    m = re.search(r"0x([0-9a-fA-F]+)", out) if ok else None
    return int(m.group(1), 16) if m else None


def supply_volts() -> float | None:
    """The 5 V coming in, as the Pi 5 measures it."""
    ok, out = run(["vcgencmd", "pmic_read_adc", "EXT5V_V"], timeout=3)
    m = re.search(r"=([\d.]+)V", out) if ok else None
    return round(float(m.group(1)), 2) if m else None


def uptime() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def memory() -> dict | None:
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        kb = lambda k: int(info[k].split()[0])  # noqa: E731
        return {"total_mb": kb("MemTotal") // 1024, "free_mb": kb("MemAvailable") // 1024}
    except (OSError, ValueError, KeyError):
        return None


def disk() -> dict:
    u = shutil.disk_usage(config.DATA_DIR if config.DATA_DIR.exists() else APP_DIR)
    return {"total_gb": round(u.total / 1e9, 1), "free_gb": round(u.free / 1e9, 1),
            "used_pct": round(100 * u.used / u.total)}


def ip_address() -> str | None:
    try:   # the address the Pi would use to reach the internet (nothing is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def wifi() -> dict:
    """The Wi-Fi network in use, its signal (0-100) and the networks saved on the Pi.
    in_use lists the saved profiles that are connected now. A profile's name isn't always
    its network's name (Raspberry Pi Imager calls the first one "preconfigured")."""
    if not shutil.which("nmcli"):
        return {"available": False}
    now = {"available": True, "ssid": None, "signal": None, "saved": [], "in_use": []}
    ok, out = run(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "device", "wifi", "list", "--rescan", "no"])
    for line in out.splitlines() if ok else []:
        active, *ssid, signal = line.replace("\\:", "\x00").split(":")
        if active == "yes":
            now["ssid"] = ":".join(ssid).replace("\x00", ":")
            now["signal"] = int(signal) if signal.isdigit() else None
    ok, out = run(["nmcli", "-t", "-f", "NAME,TYPE,ACTIVE", "connection", "show"])
    for line in out.splitlines() if ok else []:
        parts = line.replace("\\:", "\x00").rsplit(":", 2)
        if len(parts) != 3:
            continue
        name, kind, active = parts
        if kind == "802-11-wireless":
            name = name.replace("\x00", ":")
            now["saved"].append(name)
            if active == "yes":
                now["in_use"].append(name)
    return now


def tailscale_ip() -> str | None:
    if not shutil.which("tailscale"):
        return None
    ok, out = run(["tailscale", "ip", "-4"], timeout=3)
    return out.splitlines()[0] if ok and out else None


_internet = {"at": 0.0, "ok": None}


def internet() -> bool:
    """Can the Pi reach Scryfall (for prices)? Checked at most once a minute."""
    if time.monotonic() - _internet["at"] > 60:
        try:
            socket.create_connection(("api.scryfall.com", 443), timeout=3).close()
            _internet["ok"] = True
        except OSError:
            _internet["ok"] = False
        _internet["at"] = time.monotonic()
    return _internet["ok"]


def git(*args: str) -> str | None:
    ok, out = run(["git", "-C", str(REPO_DIR), *args], timeout=5)
    return out if ok else None


def version() -> dict:
    """Which version of the code is running, and whether GitHub has a newer one."""
    head = git("rev-parse", "--short", "HEAD")
    if not head:
        built = os.environ.get("MTG_VERSION", "")[:7]   # the Docker image's commit
        return {"available": False, "commit": built, "docker": True} if built else {"available": False}
    when, subject = (git("log", "-1", "--format=%cI%x00%s") or "\x00").split("\x00", 1)
    upstream = git("rev-parse", "--short", "origin/main")
    behind = git("rev-list", "--count", "HEAD..origin/main")
    changed = git("diff", "--name-only", "HEAD")   # files edited here (they'd block updates)
    return {"available": True, "commit": head, "date": when, "subject": subject,
            "branch": git("rev-parse", "--abbrev-ref", "HEAD"), "latest": upstream,
            "behind": int(behind) if behind and behind.isdigit() else None,
            "local_edits": (changed or "").splitlines()}


def update_status() -> dict | None:
    try:
        return json.loads(UPDATE_STATUS.read_text())
    except (OSError, ValueError):
        return None


_autoupdate = {"at": -1e9, "on": None}


def server_updates_itself(st: dict | None = None) -> bool:
    """True on the server (Docker) while deploy/unraid/auto-update.sh keeps reporting: the
    container is then updated by the server itself, and nobody has to press Update."""
    st = update_status() if st is None else st
    if not (IN_DOCKER and not HOST_BRIDGE and st and st.get("by") == "unraid"):
        return False
    try:
        age = time.time() - datetime.fromisoformat(st.get("time", "")).timestamp()
    except (TypeError, ValueError):
        return False
    return -3600 < age < SELF_UPDATE_QUIET


_held = [0.0]


def hold_updates():
    """Somebody is in the middle of something a restart would interrupt (scanning with a
    phone, a price check): say so, and the server's updater waits with a new version. The
    mark is a file it looks at, good for 3 minutes, so it's touched again while it lasts."""
    now = time.monotonic()
    if now - _held[0] < 30:
        return
    _held[0] = now
    try:
        (config.DATA_DIR / "update_hold").touch()
    except OSError:
        pass


def auto_updates_on() -> bool | None:
    if HOST_BRIDGE:   # asked of the Pi at most once a minute (every page's header checks)
        if time.monotonic() - _autoupdate["at"] > 60:
            ok, out = ask_host(["autoupdate", "state"], timeout=5)
            _autoupdate.update(at=time.monotonic(), on={"enabled": True, "disabled": False}.get(out.strip()) if ok else None)
        return _autoupdate["on"]
    if not shutil.which("systemctl"):
        return None
    ok, out = run(["systemctl", "is-enabled", "mtg-sorter-update.timer"], timeout=5)
    return out.strip() == "enabled" if out else None


def as_service() -> bool:
    """True when systemd started the app (so Restart brings it back by itself)."""
    return bool(os.environ.get("INVOCATION_ID"))


# --- The check-up ----------------------------------------------------------------------

def check(id, label, state, summary, fix=None, action=None) -> dict:
    """One line of the check-up. state: ok, warn, bad, or off (not on this computer)."""
    return {"id": id, "label": label, "state": state, "summary": summary, "fix": fix, "action": action}


POWER_FIX = ("Use the official Raspberry Pi 27 W USB-C supply (5 V, 5 A), or a 5 V supply of at least 5 A "
             "with a short, thick cable. A weak supply makes the Pi slow down, lose Wi-Fi and crash.")


def power_check() -> dict:
    flags, volts = throttled(), supply_volts()
    if flags is None:
        return check("power", "Power supply", "off", "Only measured on the Pi.")
    v = f" The Pi measures {volts:.2f} V coming in." if volts else ""
    if flags & 0x1:
        return check("power", "Power supply", "bad", "Not enough power right now." + v, POWER_FIX)
    if flags & 0x10000:
        return check("power", "Power supply", "warn",
                     "The power dipped too low at some point since the Pi started." + v, POWER_FIX)
    return check("power", "Power supply", "ok", "Power is fine." + v)


def temperature_check() -> dict:
    t, flags = temperature(), throttled() or 0
    if t is None:
        return check("temp", "Temperature", "off", "Only measured on the Pi.")
    fix = "Make sure the Pi's fan spins and the vents in the case aren't blocked."
    if t >= 80 or flags & 0x8:
        return check("temp", "Temperature", "bad", f"{t:.0f} °C: too hot, the Pi is slowing itself down.", fix)
    if t >= 70:
        return check("temp", "Temperature", "warn", f"{t:.0f} °C: warm.", fix)
    return check("temp", "Temperature", "ok", f"{t:.0f} °C")


def disk_check() -> dict:
    d = disk()
    text = f"{d['free_gb']} GB free of {d['total_gb']} GB"
    fix = ("Saved scans add up: turn off Collect scans in the Train tab if you don't need more. Or download "
           "a backup and move to a bigger SD card.")
    if d["free_gb"] < 0.5:
        return check("disk", "Storage", "bad", text + ": almost full. Saving cards can fail.", fix)
    if d["free_gb"] < 2 or d["used_pct"] > 90:
        return check("disk", "Storage", "warn", text + ": getting full.", fix)
    return check("disk", "Storage", "ok", text)


def memory_check() -> dict:
    m = memory()
    if not m:
        return check("memory", "Memory", "off", "Only measured on the Pi.")
    mb = lambda n: f"{n / 1024:.1f} GB" if n >= 1024 else f"{n} MB"
    text = f"{mb(m['free_mb'])} free of {mb(m['total_mb'])}"
    if m["free_mb"] < 200:
        return check("memory", "Memory", "warn", text + ": low.", "Restart the app, or reboot the Pi.", "restart")
    return check("memory", "Memory", "ok", text)


def network_check() -> dict:
    w, ip = wifi(), ip_address()
    if not ip:
        return check("network", "Network", "bad", "Not connected to a network.",
                     "Check the Wi-Fi router is on. See MAINTENANCE.md, \"Wi-Fi is gone\".")
    where = f"Wi-Fi \"{w['ssid']}\", signal {w['signal']}%" if w.get("ssid") else "Connected"
    text = f"{where}, address {ip}"
    if w.get("signal") is not None and w["signal"] < 35:
        return check("network", "Network", "warn", text + ": weak signal.",
                     "Move the sorter closer to the router, or turn it so the Pi's side faces the router.")
    return check("network", "Network", "ok", text)


def internet_check() -> dict:
    if internet():
        return check("internet", "Internet", "ok", "Can reach Scryfall for prices and GitHub for updates.")
    return check("internet", "Internet", "warn", "Can't reach the internet.",
                 "Scanning still works, but prices fall back to the saved ones and updates wait. "
                 "Check your router's internet connection.")


def camera_check(scanner) -> dict:
    src = type(scanner.source).__name__
    if src == "DemoSource":
        return check("camera", "Camera", "ok", "Using demo photos instead of a camera.")
    if src == "WaitingForCamera" or scanner.source is None:
        device = ("On the Scan page, pick \"This device's camera\" to scan with your phone's or "
                  "computer's camera (needs the https address), or scan photos.")
        if IN_DOCKER:   # the server has no camera of its own; that's expected, not a problem
            return check("camera", "Camera", "off", "No camera on the server.", device)
        if not ON_PI:
            return check("camera", "Camera", "bad", "No camera found.", device)
        return check("camera", "Camera", "bad", "No camera found.",
                     "Power off, then check the ribbon cable: contacts facing the board at both ends, latches "
                     "pressed down. Then turn the Pi back on. See MAINTENANCE.md, \"Camera not found\".")
    perf = scanner.perf or {}
    name = getattr(scanner.source, "name", None) or "Camera"
    if src == "RemoteCameraSource":   # the server watching the sorter Pi's camera
        error = getattr(scanner.source, "error", None)
        if error:
            return check("camera", "Camera", "warn", f"{name}: {error}",
                         "The server shows the Pi's camera over the network. Check that the Pi is on and its "
                         "app is running; its own Maintenance page says whether its camera works.")
        return check("camera", "Camera", "ok", f"{name}, over the network from the sorter's Pi.")
    if not scanner.started:
        return check("camera", "Camera", "warn", f"{name} is starting…")
    age = perf.get("frame_age_ms")
    if age is not None and age > 3000:
        return check("camera", "Camera", "bad", f"{name} stopped sending pictures.",
                     "Restart the app. If it keeps happening, reseat the camera cable.", "restart")
    fps = perf.get("fps")
    return check("camera", "Camera", "ok", f"{name}" + (f", {fps:.0f} pictures a second" if fps else ""))


def machine_checks(machine) -> list[dict]:
    if machine is None:
        return []
    s = machine.state()
    i2c = Path("/dev/i2c-1").exists()
    out = []
    if s["servos"]["ok"]:
        out.append(check("servos", "Servo board", "ok", "Found the servo board."))
    elif ON_PI and not i2c:
        out.append(check("servos", "Servo board", "bad", "I2C is turned off, so the Pi can't talk to the servo board.",
                         "Run the setup (it turns I2C on), then reboot: bash ~/HomeLab/mtg-sorter/deploy/setup.sh"))
    elif ON_PI:
        out.append(check("servos", "Servo board", "warn", "Servo board not found.",
                         "Check its 4 wires to the Pi: VCC to pin 1, SDA to pin 3, SCL to pin 5, GND to pin 6."))
    else:
        out.append(check("servos", "Servo board", "off", "Only on the Pi."))
    if s["feeder"]["ok"]:
        out.append(check("feeder", "Feeder motor", "ok", "Feeder driver ready (GPIO 17 and 27)."))
    else:
        out.append(check("feeder", "Feeder motor", "warn" if ON_PI else "off",
                         (s["feeder"]["error"] or "Not available.") if ON_PI else "Only on the Pi.",
                         "Check the motor driver's IN1 and IN2 wires go to GPIO 17 and 27." if ON_PI else None))
    return out


def lights_check(scanner) -> dict | None:
    """The RGB light bars are optional, so a missing SPI is "off", never a warning."""
    lights = getattr(scanner, "lights", None)
    if lights is None:
        return None
    s = lights.state()
    where = "On the sorter's Pi: " if s.get("remote") else ""
    if s["ok"]:
        return check("lights", "Light bars", "ok",
                     where + "SPI is on, so the Pi can send colors to the light bars on GPIO10 (pin 19). "
                     "It can't tell whether they're plugged in.")
    return check("lights", "Light bars", "off",
                 where + "Optional. " + (s["error"] or "Not available."),
                 "Only needed with RGB light bars: open the Lights page and press Turn SPI on."
                 if ON_PI or s.get("remote") else None)


def database_check(scanner) -> dict:
    from .cardbuild import FULL_DATABASE
    build = getattr(scanner, "card_build", None)
    job = build.state() if build else {}
    n = scanner.matcher.card_count
    learned = scanner.matcher.learned_count
    have = f"{n:,} cards" + (f", {learned:,} learned scans" if learned else "")
    if job.get("running"):
        return check("cards", "Card database", "ok", f"{have}. Downloading every card: {job['message']}")
    if job.get("error"):
        return check("cards", "Card database", "warn", job["error"], None, "cards_build")
    if not n:
        from .database import set_aside_copies
        aside = set_aside_copies(config.DB_PATH)
        if aside:   # database.open_matcher moved a damaged one out of the way
            return check("cards", "Card database", "bad",
                         "The card database was damaged, so the app started with an empty one and no card can "
                         f"be recognized. Your collection is not affected. The damaged file is kept as data/{aside[-1]}.",
                         "Restore a backup below that says \"with the card database\", or press Download every "
                         "card (30-60 minutes).", "cards_build")
        return check("cards", "Card database", "bad", "The card database is empty, so no card can be recognized.",
                     "Press Download every card (30-60 minutes), or restore a backup below.", "cards_build")
    if n < FULL_DATABASE:
        return check("cards", "Card database", "warn",
                     f"Only {n:,} cards, so cards from other sets can't be recognized.",
                     "Press Download every card: about 108,000 printings, 30-60 minutes. "
                     "Scanning keeps working while it runs.", "cards_build")
    old = getattr(scanner.matcher, "old_count", 0)
    if old:
        return check("cards", "Card database", "warn",
                     f"{have}. {old:,} of them still have the older fingerprint, which mixes up look-alike cards.",
                     "Press Download every card to give them the newer one. Scanning keeps working while it runs.",
                     "cards_build")
    return check("cards", "Card database", "ok", have)


def updates_check() -> dict:
    v, st, on = version(), update_status(), auto_updates_on()
    if HOST_BRIDGE:   # the Pi, on the server's image: update-docker.sh pulls it every 5 minutes
        built = f" (version {v['commit']})" if v.get("commit") else ""
        if st and st.get("result") in ("failed", "rolled back"):
            return check("updates", "Updates", "warn", st.get("message", "The last update didn't work."),
                         "Press Update now to try again. If it keeps failing, see the update log below.", "update")
        if on is False:
            return check("updates", "Updates", "warn", "Automatic updates are off.", "Turn them on below.",
                         "autoupdate_on")
        return check("updates", "Updates", "ok", f"Same Docker image as the server{built}. "
                     "The Pi checks for a new one every 5 minutes.", None, "update")
    if IN_DOCKER:
        built = f" Version {v['commit']}." if v.get("commit") else ""
        if server_updates_itself(st):
            if st.get("result") == "failed":
                return check("updates", "Updates", "warn", st.get("message", "The last update didn't work."),
                             "The server tries again every 5 minutes. If it keeps failing, press Update next "
                             "to mtg-sorter on Unraid's Docker tab.")
            return check("updates", "Updates", "ok", (st.get("message") or "Up to date.")
                         + " The server checks for a new version every 5 minutes and installs it by itself.")
        return check("updates", "Updates", "off", "Running in Docker: updates arrive as a new image." + built,
                     "On Unraid's Docker tab, press Check for updates, then Update next to mtg-sorter. "
                     "The server can do that by itself: see Updates in deploy/UNRAID.md.")
    if not v.get("available"):
        return check("updates", "Updates", "off", "Not a git copy, so it can't update itself.")
    if not ON_PI:
        return check("updates", "Updates", "off", f"Version {v['commit']}. Only the Pi updates itself.")
    if v["local_edits"]:
        return check("updates", "Updates", "bad",
                     "Updates are stuck: files were changed on the Pi (" + ", ".join(v["local_edits"][:3]) + ").",
                     "Press Fix updates. It sets those edits aside (nothing is deleted) and gets the latest version.",
                     "update_force")
    if st and st.get("result") in ("failed", "rolled back"):
        return check("updates", "Updates", "warn", st.get("message", "The last update didn't work."),
                     "Press Update now to try again. If it keeps failing, see the update log below.", "update")
    if on is False:
        return check("updates", "Updates", "warn", "Automatic updates are off.", "Turn them on below.", "autoupdate_on")
    if v.get("behind"):
        return check("updates", "Updates", "ok", f"An update is waiting ({v['behind']} new change"
                     f"{'s' if v['behind'] != 1 else ''}). It installs within 5 minutes.", None, "update")
    return check("updates", "Updates", "ok", f"Up to date (version {v['commit']}).")


def helper_check() -> dict | None:
    if not ON_PI:
        return None
    if admin_installed():
        return None
    return check("helper", "Maintenance buttons", "warn", "Restart, Update and Reboot don't work yet.", SETUP_HINT)


def checkup(scanner, machine) -> list[dict]:
    checks = [power_check(), temperature_check(), camera_check(scanner), *machine_checks(machine),
              lights_check(scanner),
              database_check(scanner), network_check(), internet_check(), disk_check(), memory_check(),
              updates_check(), helper_check(), pi_sync_check(), backups_check()]
    return [c for c in checks if c]


def backups_check() -> dict | None:
    from . import backups, demo
    return None if demo.ON else backups.check()


def pi_sync_check() -> dict | None:
    from . import pi_sync
    return pi_sync.sync_check()


def overall(checks: list[dict]) -> str:
    states = {c["state"] for c in checks}
    return "bad" if "bad" in states else "warn" if "warn" in states else "ok"


def summary(scanner, machine) -> dict:
    checks = checkup(scanner, machine)
    up = uptime()
    return {
        "overall": overall(checks),
        "checks": checks,
        "on_pi": ON_PI,
        "docker": IN_DOCKER, "pi_docker": HOST_BRIDGE,
        "model": model(),
        "hostname": socket.gethostname(),
        "uptime_s": up,
        "version": version(),
        "update": update_status(),
        "self_updating": server_updates_itself(),
        "app_version": APP_VERSION,
        "auto_updates": auto_updates_on(),
        "helper": admin_installed(),
        "service": as_service(),
        "wifi": wifi(),
        "ip": ip_address(),
        "tailscale_ip": tailscale_ip(),
        "throttled": [text for bit, text in THROTTLE_BITS.items() if (throttled() or 0) >> bit & 1],
        "cards": scanner.card_build.state() if getattr(scanner, "card_build", None) else None,
    }


# --- Logs ------------------------------------------------------------------------------

LOGS = {"app": "mtg-sorter", "updates": "mtg-sorter-update", "system": None}


class RingLog(logging.Handler):
    """The last few thousand log lines, kept in memory: in Docker the container's output goes
    to Unraid, not to journalctl, so the Maintenance page's App log reads from here."""
    def __init__(self, keep: int = 3000):
        super().__init__(level=logging.INFO)
        self.lines: deque[str] = deque(maxlen=keep)
        # Without the looks that worked (every open page makes one a second): they pushed
        # whatever mattered out of these lines within minutes.
        self.addFilter(applog.Routine())
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%b %d %H:%M:%S"))

    def emit(self, record):
        try:
            self.lines.append(ANSI.sub("", self.format(record)))   # werkzeug colours its banner
        except Exception:
            pass


ANSI = re.compile(r"\x1b\[[0-9;]*m")
RING = RingLog()


def keep_logs_in_memory():
    """Docker only: the request log and any warnings end up in RING for the Maintenance page."""
    root = logging.getLogger()
    if RING not in root.handlers:
        root.addHandler(RING)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    werkzeug = logging.getLogger("werkzeug")   # the request log; it reaches the root handler too
    if werkzeug.level == logging.NOTSET or werkzeug.level > logging.INFO:
        werkzeug.setLevel(logging.INFO)


def logs(which: str, lines: int = 200) -> str:
    if which not in LOGS:
        raise ValueError("Pick app, updates or system")
    lines = max(10, min(2000, int(lines)))
    if IN_DOCKER and not HOST_BRIDGE:
        if which != "app":
            raise RuntimeError("Only the app's log is kept here. The container's whole log is on Unraid's "
                               "Docker tab: the mtg-sorter icon, then Logs.")
        return "\n".join(list(RING.lines)[-lines:]) or "(nothing logged since the app started)"
    if admin_installed():
        try:
            return admin("logs", which, str(lines))
        except RuntimeError:
            pass
    if not shutil.which("journalctl"):
        raise RuntimeError("Logs are only kept on the Pi. On this computer, look at the terminal running app.py.")
    cmd = ["journalctl", "--no-pager", "-o", "short", "-n", str(lines)]
    cmd += ["-u", LOGS[which]] if LOGS[which] else ["-b", "-p", "warning"]
    ok, out = run(cmd)
    if not ok:
        raise RuntimeError(out or "Couldn't read the logs. " + SETUP_HINT)
    return out


# --- Wi-Fi -----------------------------------------------------------------------------

def add_wifi(ssid: str, password: str):
    """Saves another Wi-Fi network. The Pi joins it on its own when the current one is gone."""
    ssid, password = (ssid or "").strip(), password or ""
    if not 1 <= len(ssid.encode()) <= 32:
        raise ValueError("Type the network's name (up to 32 characters).")
    if password and not 8 <= len(password) <= 63:
        raise ValueError("Wi-Fi passwords are 8 to 63 characters.")
    if "\n" in ssid or "\n" in password:
        raise ValueError("Names and passwords can't have line breaks.")
    now = wifi()
    if ssid == now.get("ssid") or ssid in now.get("in_use", []):
        # Saving it again replaces the profile in use, which drops the connection (and a
        # mistyped password would leave a headless Pi offline).
        raise ValueError("That's the network the Pi is using right now. Saving it again would drop the "
                         "connection. To change its password, connect the Pi by cable or to another saved "
                         "network first.")
    admin("wifi-add", input=f"{ssid}\n{password}\n")


def forget_wifi(name: str):
    if not name or "\n" in name:
        raise ValueError("Pick a network.")
    now = wifi()
    if name == now.get("ssid") or name in now.get("in_use", []):
        raise ValueError("That's the network the Pi is using right now, so forgetting it would cut you off.")
    admin("wifi-forget", input=name + "\n")


# --- Backups ---------------------------------------------------------------------------

# What a backup holds, all from data/. Scans (captures/) are big and optional: what the
# scanner learned from them is already in cards.db.
# The owner's own files sit in data/ itself (accounts.py), so each one has to be named here:
# until 2026-12-17 the second half of this list wasn't, and a restore brought back the cards
# without their Places, the account's settings, its own scan piles, the trade offers between
# members, the PIN, and the sorter's bin sensors and bare-bed picture. tests/test_backups.py
# now fails when the code names a data file that is neither here nor in NOT_BACKED_UP.
# pi_sync.json comes right after the collection: it says which of the sorter's cards are
# in that collection already, so after a restore the cards saved since come over again.
BACKUP_FILES = ["collection.csv", "pi_sync.json", "cards.db", "app_settings.json", "machine_settings.json",
                "vault_prices.json", "usd_cad.json", "decks.json", "sealed.json", "deck_history.json", "deck_found.json", "deck_found_runs.json", "wishlist.json", "alerts.json",
                "sort_rules.json", "games.json", "trades.json", "price_history.json", "card_prices.json",
                "users.json", "lights.json", "news_settings.json", "machine_key", "place.json", "fx_rates.json",
                "places.json", "prefs.json", "scan_piles.json", "trade_offers.json", "push.json", "push_keys.json",
                "machine_account.json", "scan_for.json", "pin.json", "bin_sensors.json",
                "sort_only.json", "deck_fill.json", "bare_bed.png", "bare_bed.json", "trash.json", "no_machine.json", "run_hook.json"]
# Folders a backup holds too: everyone else's cards (accounts.py) and deck guides.
BACKUP_FOLDERS = ["users", "guides"]
# What belongs to one machine rather than to the cards: its camera and scan bed, its servos,
# sensors and light bars, its logins, its lock and its machine key, and the phones it sends
# notifications to. A restore can leave these as they are, for a backup made on the other
# kind of machine (the server's backup restored on the sorter Pi).
MACHINE_FILES = ["app_settings.json", "machine_settings.json", "users.json", "lights.json", "machine_key",
                 "pin.json", "bin_sensors.json", "sort_only.json", "deck_fill.json", "bare_bed.png", "bare_bed.json",
                 "machine_account.json", "scan_for.json", "push.json", "push_keys.json"]
# Written back readable by the app's user only
PRIVATE_FILES = ["machine_key", "users.json", "pin.json", "push_keys.json"]
# Also kept in data/, and left out on purpose: each is made again by itself, or only says
# how things stood a moment ago.
NOT_BACKED_UP = {
    "rules.json": "the official rulebook: fetched again each week",
    "list.json": "every deck sold in a box: fetched again each week",
    "tables.json": "the shared games going on right now; a finished one is in games.json",
    "session_cleared.json": "which cards were cleared off the Scanner page's session list",
    "carddb.json": "every card's rules text: the weekly job downloads it again",
    "carddb.json.gz": "the same, as it was downloaded",
    "news_cache.json": "the news, fetched again",
    "looks.json": "which printings have special art: the weekly job downloads it again",
    "vault_status.json": "when the price jobs last ran",
    "price_watch.json": "which store product each card's price is read from: the price watcher finds them again",
    "servo_last.json": "where the servos stood when the app stopped",
    "server_rules.json": "the server's Bins rules: the server sends them to the Pi every few minutes",
    "server_prices.json": "the server's store prices: the server sends them to the Pi again within the minute",
    "main_site.json": "the server's address: the Pi hears it again every few seconds",
    "update_status.json": "what the updater did last",
    "users.json.bak": "the copy of users.json the app keeps beside it",
    "run.json": "the record of one sort run (data/sort_runs), for finding faults",
    "log.csv": "the list of saved scans (data/captures): it goes along when the scans do",
    "state.json": "booster packs (data/boosters), downloaded again",
    "catalogue.json": "booster packs (data/boosters), downloaded again",
    "store.json": "booster packs (data/boosters), downloaded again",
    "summary.json": "booster packs (data/boosters), downloaded again",
    "prices.json": "booster packs (data/boosters), downloaded again",
}


def machine_kind() -> str:
    """"pi" for the sorter's Pi (git copy or Docker), "server" for anything else."""
    return "pi" if ON_PI or HOST_BRIDGE else "server"


def backup_source(z: zipfile.ZipFile) -> str | None:
    """Which kind of machine made this backup ("pi" or "server"), from the zip's comment.
    None for backups made before it was written down."""
    try:
        kind = json.loads(z.comment.decode() or "{}").get("made_on")
    except (ValueError, AttributeError):
        return None
    return kind if kind in ("pi", "server") else None


class _Chunks:
    """Where the zip is written while it streams: it only keeps what hasn't been sent yet.
    It can't seek, so zipfile writes each file's sizes after its data instead."""
    def __init__(self):
        self.parts, self.pos = [], 0

    def write(self, b):
        self.parts.append(bytes(b))
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self) -> bytes:
        out = b"".join(self.parts)
        self.parts.clear()
        return out


def backup_chunks(with_scans: bool = False, with_cards: bool = True):
    """A zip of your collection, card database (with training), and settings, in pieces as
    it's made. With the saved scans it can be several GB, so it's never all in memory.
    with_cards False leaves the card database out: it's most of the zip, and the one thing
    in it that Download every card brings back (the daily backups do this, see backups.py)."""
    out, data = _Chunks(), config.DATA_DIR
    kind = machine_kind()
    for stale in data.glob(".backup*.db"):   # left by a backup that was cut off (a restart mid-way)
        try:
            if time.time() - stale.stat().st_mtime > 3600:
                stale.unlink()
        except OSError:
            pass
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = json.dumps({"sortr": 1, "made_on": kind}).encode()
        z.writestr("README.txt", "MTG sorter backup, " + time.strftime("%Y-%m-%d %H:%M") + ", made on " +
                   ("the sorter Pi" if kind == "pi" else "a server or computer") +
                   ".\nRestore it from the app's Maintenance page.\n")
        yield out.take()

        def add(path: Path, name: str):
            try:
                info = zipfile.ZipInfo.from_file(path, name)
                if path.name == "collection.csv":
                    # Read whole while nothing writes to it: a backup made as cards were being
                    # saved could hold the first half of the last card's line.
                    with COLLECTION_LOCK:
                        src = io.BytesIO(path.read_bytes())
                else:
                    src = open(path, "rb")
            except FileNotFoundError:   # deleted while the backup was being made
                return
            with src:
                info.compress_type = zipfile.ZIP_DEFLATED
                with z.open(info, "w") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
                        yield out.take()
            yield out.take()

        def add_folder(folder: str):
            if (data / folder).is_dir():
                for path in sorted((data / folder).rglob("*")):
                    if path.is_file() and path.suffix not in (".tmp", ".restoring"):
                        yield from add(path, path.relative_to(data).as_posix())

        # The small files and everyone's cards first, within a moment of each other, so they
        # fit together (a card the sorter saves meanwhile is in all of them or in none); the
        # card database and the scans, which take their time, after.
        for name in BACKUP_FILES:
            if not name.endswith(".db") and (data / name).exists():
                yield from add(data / name, name)
        for folder in BACKUP_FOLDERS:
            yield from add_folder(folder)
        for name in BACKUP_FILES:
            if name.endswith(".db") and with_cards and (data / name).exists():
                # Copied through SQLite so it's consistent while the app runs. Each backup has
                # its own copy: two made at once (a download and the daily one) used to share
                # data/.backup.db, and each spoiled the other's.
                tmp = data / f".backup-{secrets.token_hex(4)}.db"
                try:
                    try:
                        src, dst = sqlite3.connect(data / name), sqlite3.connect(tmp)
                        try:
                            with dst:
                                src.backup(dst)
                        finally:
                            src.close(); dst.close()
                    except sqlite3.Error as e:
                        # A damaged database mustn't cost the backup of everything else.
                        log.warning("The backup is without %s, which can't be read: %s", name, e)
                        z.writestr(name + "-is-missing.txt", f"{name} could not be read ({e}), so this backup "
                                   "is without it. Everything else is here. Restoring it leaves the card "
                                   "database as it is.\n")
                        yield out.take()
                        continue
                    yield from add(tmp, name)
                finally:
                    tmp.unlink(missing_ok=True)
        if with_scans:
            yield from add_folder("captures")
    yield out.take()


def make_backup(with_scans: bool = False) -> io.BytesIO:
    """The whole backup zip in memory (fine without the scans: those are what's big)."""
    buf = io.BytesIO(b"".join(backup_chunks(with_scans)))
    buf.seek(0)
    return buf


def cards_in(z: zipfile.ZipFile) -> int:
    """How many cards a backup holds: every collection in it (everyone's), copies counted."""
    total = 0
    for m in z.infolist():
        if m.filename == "collection.csv" or (m.filename.startswith("users/") and m.filename.endswith("/collection.csv")):
            text = z.read(m).decode("utf-8-sig", errors="replace")
            for row in csv.DictReader(io.StringIO(text)):
                if (row.get("Name") or "").strip():
                    try:
                        total += max(0, int(float(row.get("Quantity") or 1)))
                    except (ValueError, OverflowError):
                        total += 1
    return total


def backup_facts(z: zipfile.ZipFile) -> dict:
    """What save_backup wrote in the zip's comment: when it was checked and how many cards."""
    try:
        facts = json.loads(z.comment.decode() or "{}")
    except (ValueError, AttributeError):
        return {}
    return facts if isinstance(facts, dict) else {}


def save_backup(dest: Path, with_cards: bool = True) -> dict:
    """Write a backup to dest and read every byte of it back before it counts. A backup that
    can't be read is none: written half by a power cut, or onto a failing SD card, it would
    only show up the day it's needed. The zip's comment then says it was checked and how
    many cards it holds, for the Maintenance and Home pages. Raises OSError if anything goes
    wrong; dest is then left as it was."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        with open(tmp, "wb") as f:
            for chunk in backup_chunks(with_scans=False, with_cards=with_cards):
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        with zipfile.ZipFile(tmp) as z:   # read it all back
            bad = z.testzip()
            if bad:
                raise OSError(f"{bad} in the new backup can't be read back")
            facts = backup_facts(z) | {"checked": datetime.now().isoformat(timespec="seconds"),
                                       "cards": cards_in(z)}
        with zipfile.ZipFile(tmp, "a") as z:
            z.comment = json.dumps(facts).encode()
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as e:
        tmp.unlink(missing_ok=True)
        raise OSError(f"the new backup can't be read back ({e})")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return facts


def save_kept(kind: str, with_cards: bool = True, keep: int = 5) -> Path:
    """A checked backup in data/backups named after why it was made (before-restore-...),
    keeping the newest `keep` of that kind."""
    dest = BACKUP_DIR / time.strftime(f"{kind}-%Y%m%d-%H%M%S.zip")
    save_backup(dest, with_cards=with_cards)
    for old in sorted(BACKUP_DIR.glob(f"{kind}-*.zip"))[:-keep]:
        old.unlink(missing_ok=True)
    return dest


def _safe_member(name: str) -> bool:
    if name in BACKUP_FILES:
        return True
    parts = Path(name).parts
    return (len(parts) >= 2 and parts[0] in ["captures"] + BACKUP_FOLDERS and ".." not in parts
            and not name.startswith("/") and "\\" not in name)


DAMAGED = "That backup is damaged, or the disk is full. Nothing was changed."


def restore_backup(stream, keep_settings: bool = False) -> dict:
    """Puts a backup back. The current data is saved in data/backups first, just in case.
    keep_settings leaves this machine's own settings and logins (MACHINE_FILES) as they are.
    Everything is unpacked next to the old files first, so a damaged zip or a full disk
    changes nothing. Returns what was restored; the app must restart afterwards to use it."""
    try:
        z = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        raise ValueError("That isn't a backup zip file.")
    members = [m for m in z.infolist() if not m.is_dir() and _safe_member(m.filename)]
    if not members:
        raise ValueError("That zip doesn't look like an MTG sorter backup (no collection or card database in it).")
    kept = sorted({m.filename for m in members if m.filename in MACHINE_FILES}) if keep_settings else []
    members = [m for m in members if m.filename not in kept]
    if not members:
        raise ValueError("That backup only holds settings, and you chose to keep this machine's own.")
    free = shutil.disk_usage(config.DATA_DIR).free
    if sum(m.file_size for m in members) > free:
        raise ValueError("There isn't enough free space to unpack that backup. Nothing was changed.")

    try:   # checked like every other backup: a copy that can't be read back is no way back
        before = save_kept("before-restore")
    except OSError:
        raise ValueError("Couldn't save a copy of what's here now first (is the disk full?). Nothing was changed.")

    # 1. Unpack every file next to the one it replaces. Any trouble: undo, and nothing changed.
    staged = []
    try:
        for m in members:
            dest = config.DATA_DIR / m.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".restoring")
            staged.append((m.filename, tmp, dest))
            with z.open(m) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            if m.filename in PRIVATE_FILES:
                os.chmod(tmp, 0o600)
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError):
        for _, tmp, _ in staged:
            tmp.unlink(missing_ok=True)
        raise ValueError(DAMAGED)

    # 2. Swap them in. Each swap is a rename, so only a failing SD card stops this halfway.
    restored = []
    try:
        if any(name == "cards.db" for name, _, _ in staged):   # the old database's write-ahead files
            for extra in ("cards.db-wal", "cards.db-shm"):       # would confuse the new one
                (config.DATA_DIR / extra).unlink(missing_ok=True)
        for name, tmp, dest in staged:
            os.replace(tmp, dest)
            restored.append(name)
    except OSError:
        for _, tmp, _ in staged:
            tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Only part of the backup went back. What was here before is in data/backups/"
                           f"{before.name}: restore that to undo it.")
    return {"restored": restored, "kept": kept, "saved_first": before.name, "made_on": backup_source(z)}


# --- The Maintenance page and its API ---------------------------------------------------

def restart_in_place():
    """Replaces the running app with a fresh copy of itself: the same command line, the same
    process id, so the container (or whatever runs it) sees nothing stop."""
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execv(sys.executable, [sys.executable, *sys.argv])
    except OSError:
        os._exit(0)   # the last resort: exit, and let a restart policy bring the app back


def add_system_routes(app, scanner, machine, web_dir):
    if IN_DOCKER and not HOST_BRIDGE:
        keep_logs_in_memory()
    from flask import Response, jsonify, request, send_from_directory

    def answer(action, then=None):
        try:
            result = action()
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        return jsonify(result if isinstance(result, dict) else {"ok": True, "message": then})

    def need_helper():
        if IN_DOCKER and not HOST_BRIDGE:
            raise RuntimeError(DOCKER_HINT)
        if not admin_installed():
            raise RuntimeError(SETUP_HINT)

    @app.get("/maintenance")
    def maintenance_page():
        return send_from_directory(web_dir, "maintenance.html")

    def may_see_problems() -> bool:
        """/api/health answers anyone (it's how Docker and the page tell the app is up), but
        what's wrong, with addresses inside it, is only for the people who run Maintenance."""
        from . import accounts, security
        if accounts.enabled():
            if accounts.current() is None:   # not logged in, or users.json is damaged
                return security.is_local()
            return accounts.can("admin")
        return security.allowed()

    @app.get("/api/health")
    def health():
        """Quick answer for "is it up, and is anything wrong?" (the page header uses it)."""
        checks = checkup(scanner, machine)
        if not may_see_problems():
            return jsonify(alive=True, overall=overall(checks))
        problems = [c for c in checks if c["state"] in ("bad", "warn")]
        return jsonify(alive=True, overall=overall(checks),
                       problems=[{"label": c["label"], "summary": c["summary"], "state": c["state"]}
                                 for c in problems])

    @app.get("/api/system")
    def system_state():
        return jsonify(summary(scanner, machine))

    def soon(*args, message):
        def go():
            need_helper()
            later(*args)
        return answer(go, message)

    def docker_restart():
        # The app starts itself over in place (same process, same container), so it doesn't
        # depend on a Docker restart policy: Unraid's templates set none, and a container
        # whose only process exits just stays stopped.
        threading.Timer(1.0, restart_in_place).start()

    @app.post("/api/system/restart")
    def restart():
        if IN_DOCKER:
            return answer(docker_restart, "Restarting the app. The page comes back in about 10 seconds.")
        return soon("restart", message="Restarting the app. The page comes back in about 10 seconds.")

    @app.post("/api/system/reboot")
    def reboot():
        return soon("reboot", message="Rebooting the Pi. The page comes back in about a minute.")

    @app.post("/api/system/poweroff")
    def poweroff():
        return soon("poweroff", message="Shutting down. Unplug it once the green light on the Pi stops flashing.")

    @app.post("/api/system/update")
    def update():
        force = bool((request.get_json(silent=True) or {}).get("force"))
        # The update restarts the app when there's something new, so it runs after answering.
        return soon("update-force" if force else "update",
                    message="Checking GitHub. If there's a new version the app restarts with it in a minute.")

    from .cardbuild import FULL_DATABASE, CardBuild
    scanner.card_build = CardBuild(scanner.matcher)

    @app.get("/api/system/cards")
    def cards_build_state():
        """How the download is going, and how many cards there are to recognize ("full": the
        count from which it's every card and not a test build). The first-time guide reads it."""
        from .database import set_aside_copies
        n = scanner.matcher.card_count
        return jsonify(scanner.card_build.state() | {
            "cards": n, "full": FULL_DATABASE,
            "damaged": not n and bool(set_aside_copies(config.DB_PATH))})   # empty because the old one was set aside

    @app.post("/api/system/cards")
    def cards_build():
        """Download every card's picture and fingerprint it (see cardbuild.py)."""
        if not scanner.card_build.start(everything=True):
            return jsonify(ok=True, message="It's already downloading.")
        return jsonify(ok=True, message="Downloading every card. Scanning keeps working, and new cards "
                       "are recognized as they arrive. This takes 30-60 minutes.")

    @app.post("/api/system/cards/stop")
    def cards_build_stop():
        scanner.card_build.stop()
        return jsonify(ok=True, message="Stopping after the cards in progress. Press Download every card to carry on.")

    @app.post("/api/system/docker")
    def use_docker():
        """The Pi only: switch between its git copy and the server's Docker image (PI_DOCKER.md)."""
        on = bool((request.get_json(silent=True) or {}).get("on"))
        if not ON_PI:
            return jsonify(error="Only the Pi can switch to the Docker image."), 400
        return answer(lambda: admin("docker", "on" if on else "off"),
                      "Switching to the server's Docker image. The first time takes 5-10 minutes (it downloads "
                      "Docker and the image), then the page comes back by itself." if on else
                      "Going back to the git copy. The page comes back in about a minute.")

    @app.post("/api/system/autoupdate")
    def autoupdate():
        on = bool((request.get_json(silent=True) or {}).get("on"))
        if IN_DOCKER and not HOST_BRIDGE:
            return jsonify(error=DOCKER_HINT), 400
        _autoupdate["at"] = -1e9   # read it fresh next time
        return answer(lambda: admin("autoupdate", "on" if on else "off"),
                      "Automatic updates are " + ("on." if on else "off."))

    @app.get("/api/system/logs")
    def system_logs():
        which, lines = request.args.get("which", "app"), request.args.get("lines", 200)
        try:
            text = logs(which, int(lines))
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        if request.args.get("download"):
            return Response(text, mimetype="text/plain", headers={
                "Content-Disposition": f"attachment; filename=mtg-sorter-{which}-log.txt"})
        return jsonify(text=text)

    @app.get("/api/system/backup")
    def backup():
        # Sent as it's made, so a backup with GBs of scans never sits in the Pi's memory.
        name = time.strftime("mtg-sorter-backup-%Y-%m-%d.zip")
        return Response(backup_chunks(with_scans=bool(request.args.get("scans"))), mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    from . import backups
    backups.add_backup_routes(app, scanner)

    @app.post("/api/system/restore")
    def restore():
        """Put back a backup: one sent from this device ("backup", a zip file), or one of
        those kept on this machine ("name", from GET /api/system/backups)."""
        f = request.files.get("backup")
        sent = request.get_json(silent=True)
        sent = sent if isinstance(sent, dict) else {}
        name = request.form.get("name") or sent.get("name")
        if f:
            stream = f.stream
        elif name:
            path = backups.find(name)
            if not path:
                return jsonify(error="That backup isn't here any more."), 404
            stream = open(path, "rb")
        else:
            return jsonify(error="Pick a backup zip file."), 400

        keep = str(request.form.get("keep_settings") or sent.get("keep_settings") or "").lower() in ("1", "true", "on")

        def go():
            try:
                done = restore_backup(stream, keep_settings=keep)
            finally:
                if not f:
                    stream.close()
            kept = " This machine's own camera, machine and login settings stayed as they were." if done["kept"] else ""
            done["restarting"] = IN_DOCKER or admin_installed()
            if IN_DOCKER:
                docker_restart()
            elif done["restarting"]:
                later("restart")
            done["message"] = ("Restored. The app restarts to load it." if done["restarting"]
                               else "Restored. Restart the app (or the Pi) to load it.") + kept
            return done
        return answer(go)

    @app.post("/api/system/wifi")
    def wifi_add():
        body = request.get_json(silent=True) or {}
        return answer(lambda: add_wifi(body.get("ssid"), body.get("password")),
                      "Saved. The Pi will join that network by itself whenever it's in range "
                      "and the current one isn't.")

    @app.post("/api/system/wifi/forget")
    def wifi_forget():
        body = request.get_json(silent=True) or {}
        return answer(lambda: forget_wifi(body.get("name")), "Forgotten.")
