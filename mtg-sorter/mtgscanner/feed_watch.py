"""Feed one card while watching the camera, and stop the motor as soon as it lands.

Why a timed push can't do this: the feeder's wheels sit about 20 mm behind its gate
(roller_y in hardware/feeder.scad). When a card has gone as far as they can push it, its
last 20 mm is still under the stack, so it hangs in the slot until the next card drags it
out, and then two or three come at once and the first one flies over the stop teeth. The
same push time gave 0, 1 or 3 cards in Nic's tests (2026-11-05), depending on grip.

So instead the motor runs until the camera sees a card drop into the LANDING ZONE, a
band across the bed just above the stop teeth, then stops at once. A card hanging in the
slot doesn't reach the zone; the moment it comes free and slides down, it does.

The zone is a box [x0, y0, x1, y1] as shares of the camera picture (after the Scanner
page's Rotate and Crop). It's kept in data/machine_settings.json ("feeder": {"zone": ...})
and set with POST /api/machine/save {"feed_zone": [...]}; config.FEED_ZONE until then.
The bed must be empty when a feed starts: the zone is compared with how it looked then.
"""

import threading
import time

import cv2
import numpy as np
from flask import jsonify, request

from . import config, health, view
from .machine import Busy, claim, load_saved, release

SMALL_W = 160   # pictures are compared at this width: plenty to see a card, and quick


def small_gray(frame) -> np.ndarray:
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (SMALL_W, max(1, round(h * SMALL_W / w))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    return cv2.GaussianBlur(gray, (5, 5), 0)


def clean_zone(zone):
    """[x0, y0, x1, y1] shares of the picture, or None if it isn't one."""
    try:
        x0, y0, x1, y1 = (float(v) for v in zone)
    except (TypeError, ValueError):
        return None
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        return None
    return [round(v, 4) for v in (x0, y0, x1, y1)]


def changed_share(ref: np.ndarray, now: np.ndarray, zone) -> float:
    """How much of the zone looks different from the reference picture (0-1)."""
    if ref.shape != now.shape:
        return 0.0
    h, w = ref.shape
    x0, y0, x1, y1 = zone
    top, left = int(y0 * h), int(x0 * w)
    rows = slice(top, max(top + 1, int(y1 * h)))
    cols = slice(left, max(left + 1, int(x1 * w)))
    # A shadow or the lights changing shifts the whole picture a little; a card is a big
    # local change. Taking out the whole picture's typical shift (the median, which the bed
    # around the card sets) keeps a passing hand from counting as a card.
    shift = int(np.median(now.astype(np.int16) - ref.astype(np.int16)))
    diff = np.abs(now[rows, cols].astype(np.int16) - ref[rows, cols].astype(np.int16) - shift)
    return float(np.count_nonzero(diff > config.FEED_DIFF_LEVEL)) / diff.size


class FrameTap:
    """The machine camera's latest picture, small and grey, handed over by the Scanner's
    loop (Scanner.tap). Only kept while a feed is watching, so it costs nothing otherwise."""

    def __init__(self):
        self.cond = threading.Condition()
        self.watching = 0
        self.seq = 0
        self.small = None
        self.full = None     # the same picture at full size, as the scanner sees it

    def put(self, frame):
        if not self.watching:
            return
        small = small_gray(frame)
        with self.cond:
            self.small, self.full, self.seq = small, frame, self.seq + 1
            self.cond.notify_all()

    def next(self, after: int, timeout: float):
        """The first picture newer than `after`: (seq, picture), or (after, None) on a timeout."""
        end = time.monotonic() + timeout
        with self.cond:
            while self.seq <= after:
                left = end - time.monotonic()
                if left <= 0:
                    return after, None
                self.cond.wait(left)
            return self.seq, self.small


def feed_zone() -> list:
    saved = load_saved().get("feeder", {})
    return clean_zone(saved.get("zone")) or list(config.FEED_ZONE)


def save_zone(machine, zone):
    zone = clean_zone(zone)
    if zone is None:
        raise ValueError("The zone is [x0, y0, x1, y1], each 0-1, as shares of the picture")
    saved = load_saved()
    saved.setdefault("feeder", {})["zone"] = zone
    machine._write(saved)


class FeedWatcher:
    def __init__(self, scanner, machine):
        self.scanner, self.machine = scanner, machine
        self.tap = FrameTap()
        self._bed_clear = False   # the last sort_one saw its card leave the bed
        self._card_shares = []    # how much of the bed a good landed card covers (last few)
        self.nones = 0            # feeds in a row where nothing came out
        self.test = {"running": False, "rows": [], "stop": False}
        scanner.tap = self.tap
        self.busy = threading.Lock()

    def _hold_lights(self, on: bool):
        """The light bars stand still while the camera is watched (Lights.hold), since a
        colour effect cycling under the bed reads as a change in the picture."""
        lights = getattr(self.scanner, "lights", None)
        if lights is None or not hasattr(lights, "hold"):
            return
        try:
            (lights.hold if on else lights.release)()
        except Exception:
            pass

    def look(self, settle: float = 0.0, timeout: float = 0.5):
        """One fresh picture for the pusher's camera check (pusher_check.py): taken after standing
        still `settle` seconds, turned as on the Scan page but NOT cropped or straightened (Crop
        can be changed and Straighten moves by itself between cards; either would look like the
        camera moving). None with no machine camera here or no picture in time.
        (Nic, 2026-11-30)"""
        fresh = getattr(self.scanner.source, "fresh", None)
        if fresh is None:
            return None
        if settle > 0:
            time.sleep(settle)
        frame = fresh(time.monotonic(), timeout)
        return None if frame is None else view.apply(frame, self.scanner.rotate, None)

    def _feeder_setting(self, name, value, default, top):
        """A per-call value, else the one saved from the Machine page (Machine.feeder_defaults),
        else the config default; clamped to 0..top seconds."""
        if value is None:
            try:
                value = self.machine.feeder_defaults().get(name)
            except Exception:
                value = None
        if value is None:
            value = default
        return min(float(top), max(0.0, float(value)))

    def feed_one(self, speed=None, max_seconds=None, zone=None, backoff=None, settle=None, push=None) -> dict:
        """Run the feeder until a card lands in the zone (or max_seconds pass), keep pushing
        for `push` seconds more so the card's tail clears the gate (config.FEED_PUSH_SECONDS,
        or what the Machine page saved), then stop, then turn the wheels backwards for
        `backoff` seconds (config.FEED_BACKOFF_SECONDS, or as saved) so the next card, which
        followed it out of the slot, goes back into the hopper. `settle`
        (config.FEED_SETTLE_SECONDS) is how long to watch afterwards to see where the card
        came to rest; sort_one passes 0 and drops the pins straight away instead.
        Returns what happened: result is "landed", "over" (it went past the zone, over the
        teeth), or "none" (nothing reached the zone: no grip, or a card hanging in the slot)."""
        zone = clean_zone(zone) if zone is not None else feed_zone()
        if zone is None:
            raise ValueError("The zone is [x0, y0, x1, y1], each 0-1, as shares of the picture")
        max_seconds = min(5.0, max(0.2, float(max_seconds or config.FEED_MAX_SECONDS)))
        if not self.busy.acquire(blocking=False):
            raise RuntimeError("Already feeding a card")
        self.tap.watching += 1
        self._hold_lights(True)
        try:
            # Never feed into a stop bar that is still on its way up (or down).
            pins_up = getattr(self.machine, "pins_up", None)
            if pins_up is not None:
                pins_up()
            seq, ref = self.tap.next(self.tap.seq, timeout=2.0)
            if ref is None:
                raise RuntimeError("No camera picture to watch: is the Pi camera on and picked on the Scanner page?")
            trace, landed_ms, stuck = [], None, False
            # The bed between the slot and the landing zone: a card held in the slot shows
            # here and then stops moving while the motor runs on.
            above = [zone[0], min(float(getattr(config, "FEED_STUCK_TOP", 0.3)), zone[1]), zone[2], zone[1]]
            # Mk2 since the camera was turned (2026-11-26): the stop is at the right end of the
            # bed box and cards come in from the left, so "between the slot and the zone" is
            # the bed to the LEFT of the zone, not the strip above it.
            box = getattr(self.scanner, "bed_box", None)
            try:
                box = [float(v) for v in box] if box is not None and len(box) == 4 else None
            except (TypeError, ValueError):
                box = None
            if box is not None and zone[0] - box[0] > zone[1] - box[1]:
                above = [box[0], zone[1], zone[0], zone[3]]
            still_since, prev = None, ref
            t0 = time.monotonic()
            # The machine's own timer stops the motor at max_seconds even if this thread dies.
            self.machine.feed(seconds=max_seconds, speed=speed)
            try:
                while time.monotonic() - t0 < max_seconds:
                    seq, now = self.tap.next(seq, timeout=0.5)
                    if now is None:
                        continue
                    share = changed_share(ref, now, zone)
                    trace.append([round(1000 * (time.monotonic() - t0)), round(share, 3)])
                    if share >= config.FEED_LAND_SHARE:
                        landed_ms = trace[-1][0]
                        break
                    if above[0] < above[2] and above[1] < above[3] and changed_share(ref, now, above) >= config.FEED_LAND_SHARE / 2 \
                            and changed_share(prev, now, above) < getattr(config, "FEED_STILL_SHARE", 0.02):
                        still_since = still_since or time.monotonic()
                        if time.monotonic() - still_since >= getattr(config, "FEED_STUCK_SECONDS", 0.6):
                            stuck = True
                            break
                    else:
                        still_since = None
                    prev = now
                if landed_ms is not None:
                    # Seen landing, but its tail may still be under the gate: the motor stops
                    # the moment the card shows in the zone, which sits above the pins. A
                    # little more push frees it, so it slides down onto the pins and the
                    # back-off can't drag it back up (2026-11-07: cards stopped 15 mm short).
                    push = self._feeder_setting("push", push, getattr(config, "FEED_PUSH_SECONDS", 0.0), 1.0)
                    left = max_seconds - (time.monotonic() - t0)
                    if push > 0 and left > 0:
                        time.sleep(min(push, left))
            finally:
                self.machine.stop_feeder()
            motor_ms = round(1000 * (time.monotonic() - t0))
            backoff = self._feeder_setting("backoff", backoff, config.FEED_BACKOFF_SECONDS,
                                           getattr(config, "FEED_BACKOFF_MAX", 1.0))
            if landed_ms is not None and backoff:
                # The wheels drive the next card out behind the one that landed (they touch it as
                # soon as the first card's tail passes them). It ends up hanging over the landed
                # card and pins it, so pull it back into the hopper: a short turn the other way.
                self.machine.feed(seconds=backoff, speed=speed, backward=True)
                time.sleep(backoff)
                self.machine.stop_feeder()
            # Let it come to rest, then look again: still there, or did it go over the teeth?
            share = trace[-1][1] if trace else 0.0
            wait = float(config.FEED_SETTLE_SECONDS if settle is None else settle)
            if landed_ms is None and not stuck:
                # Nothing was seen landing: a card let go just as the motor stopped is still
                # sliding. Look a little longer, so it isn't called "none" and then pushed
                # again at full power with the next card (two cards on the bed, 2026-11-26).
                wait = max(wait, float(getattr(config, "FEED_LATE_SECONDS", 0.6)))
            settle_end = time.monotonic() + wait
            while time.monotonic() < settle_end:
                seq, now = self.tap.next(seq, timeout=0.5)
                if now is not None:
                    share = changed_share(ref, now, zone)
                    trace.append([round(1000 * (time.monotonic() - t0)), round(share, 3)])
            if stuck:
                result = "stuck"
            elif landed_ms is None:
                result = "landed" if share >= config.FEED_LAND_SHARE else "none"
            else:
                result = "landed" if share >= config.FEED_LAND_SHARE / 2 else "over"
            out = {"result": result, "landed_ms": landed_ms, "motor_ms": motor_ms,
                   "push_ms": round(1000 * (push if landed_ms is not None else 0)) if landed_ms is not None else 0,
                   "backoff_ms": round(1000 * backoff) if landed_ms is not None else 0,
                   "zone": zone, "settled_share": round(share, 3), "trace": trace}
            health.feed_result(out)
            return out
        finally:
            self._hold_lights(False)
            self.tap.watching -= 1
            self.busy.release()


    def _gone_check(self):
        """(zone, cut-off) for "has the card left the bed?": the Scanner page's saved bed box
        when there is one (Mk2 on its new camera spot, 2026-11-25: the fixed SORT_CHECK_ZONE
        took in both light bars, whose glare made an empty bed read 6-11 % changed, around the
        8 % cut-off; inside the bed box an empty bed is 3-6 % and a card 60 %), else the old zone."""
        box = clean_zone(getattr(self.scanner, "bed_box", None))
        if box is not None:
            return box, float(getattr(config, "SORT_GONE_BOX_SHARE", 0.18))
        return (clean_zone(getattr(config, "SORT_CHECK_ZONE", None)) or [0.05, 0.05, 0.95, 0.95],
                float(getattr(config, "SORT_GONE_SHARE", 0.05)))

    def bed_check(self, empty, zone):
        """A short look after landing, before anything drops. Returns None when one card
        lies at the stop, else why not: "over" (the stop area is empty again: the card went
        over the stop bar), "crowded" (much more of the bed changed than one card covers:
        a hand, two cards, or a card standing up nearer the camera)."""
        if empty is None:
            return None
        wait = float(getattr(config, "BED_CHECK_SECONDS", 0.25))
        seq, now = self.tap.seq, None
        end = time.monotonic() + max(0.05, wait)
        while time.monotonic() < end:
            seq, pic = self.tap.next(seq, timeout=max(0.05, end - time.monotonic()))
            now = pic if pic is not None else now
        if now is None:
            return None
        if changed_share(empty, now, zone) < config.FEED_LAND_SHARE / 2:
            return "over"
        check, _ = self._gone_check()
        share = changed_share(empty, now, check)
        self._last_bed_share = round(share, 3)
        if len(self._card_shares) >= 3:
            typical = float(np.median(self._card_shares))
            if share > typical * float(getattr(config, "BED_CROWDED_TIMES", 1.6)):
                return "crowded"
        return None

    def check_bin(self, bin_no) -> int:
        bins = (self.machine.bins() if hasattr(self.machine, "bins")
                else getattr(config, "SORT_BINS", {1: "left", 2: "centre", 3: "right"}))
        if bin_no not in bins and str(bin_no) not in map(str, bins):
            raise ValueError(f"No such bin: {bin_no!r} (bins are {', '.join(map(str, bins))})")
        return int(bin_no)

    def sort_one(self, bin_no, speed=None, drop=None, backoff=None, choose=None, push=None) -> dict:
        """Feed one card and drop it into a bin, watching the camera: feed_one, then
        Machine.drop, then a look at the landing zone to see that the card has gone. If it
        is still there (a slow slider, or a card stuck half on the doors), the drop is done
        again, config.SORT_RETRIES times. Returns the feed's result plus "bin", "dropped"
        (True/False/None when no card landed) and "drop_tries".

        `choose(fed)`, if given, is asked for the bin once the card has landed (bin_no may
        then be None): the sort run (sort_run.py) lets the scanner recognize the card
        meanwhile, so the camera's pictures go to the scanner, not the feed watch, while
        it runs."""
        if bin_no is not None or choose is None:
            bin_no = self.check_bin(bin_no)
        drop = {k: drop[k] for k in ("pins_seconds", "doors_seconds", "tilt_seconds")
                if isinstance(drop, dict) and drop.get(k) is not None}
        self.tap.watching += 1
        self._hold_lights(True)
        try:
            seq, empty = self.tap.next(self.tap.seq, timeout=2.0)   # the bed before the card
            remember = getattr(self.scanner, "remember_empty_bed", None)
            if self._bed_clear and remember is not None and empty is not None:
                # The last card was seen leaving, so the bed is bare: keep the scanner's
                # idea of the empty bed up to date (the light and the bed change), so its
                # ribs are never read as a card (2026-11-09).
                try:
                    remember(self.tap.full, save=True)
                except Exception:
                    pass
            self._bed_clear = False
            # Feed without the settle wait or the back-off: the pins drop the moment the
            # card lands, with the back-off turning at the same time (the machine's own
            # timer stops it), so the card is on its way before the next one can follow
            # it out of the slot. Measured 2026-11-06: the old order dropped the pins 1.4 s
            # after landing, and the card behind caught the landed one meanwhile.
            # A card already on the bed (it slid out late, after the last feed gave up:
            # 2026-11-25): the "before" picture would hold it, and once it dropped the bed
            # looked nothing like that picture. Compare with the last bare bed seen: if a card
            # lies there, sort that one without feeding, and keep the bare bed as the reference.
            zone_now = feed_zone()
            bare = getattr(self, "_bare", None)
            check, gone_share = self._gone_check()
            if (bare is not None and empty is not None and bare.shape == empty.shape
                    and changed_share(bare, empty, check) >= gone_share
                    and changed_share(bare, empty, zone_now) >= config.FEED_LAND_SHARE):
                fed = {"result": "landed", "landed_ms": 0, "motor_ms": 0, "push_ms": 0, "backoff_ms": 0,
                       "zone": zone_now, "settled_share": 1.0, "trace": [], "already": True}
                empty = bare
            else:
                fed = self.feed_one(speed=speed, backoff=0, settle=0, push=push)
            retry = getattr(config, "FEED_RETRY_SPEED", None)
            if fed["result"] in ("none", "stuck") and retry and not fed.get("already"):
                # The gate held the card part way out (set a hair low, or a sticky new
                # card): one more push at full power usually gets it through, where the
                # run used to stop on "nothing came out" (2026-11-08).
                again = self.feed_one(speed=float(retry), backoff=0, settle=0, push=push)
                # Still nothing: keep the first answer ("stuck" says more than "none", since
                # the retry's picture already had the held card in it).
                fed = (again if again["result"] not in ("none", "stuck") else fed) | {"retried": fed["result"]}
            out = fed | {"bin": bin_no, "dropped": None, "drop_tries": 0}
            self.nones = self.nones + 1 if fed["result"] == "none" else 0
            out["nones_in_row"] = self.nones
            if fed["result"] in ("none", "stuck"):
                return out
            # Before dropping: is there one card, lying flat, at the stop? (2026-11-24: hands,
            # a nose-up card and a card that went over the stop bar all counted as "landed".)
            look = self.bed_check(empty, fed["zone"])
            if look:
                out["result"] = look
                health.feed_result({"result": look, "landed_ms": fed.get("landed_ms"), "motor_ms": fed.get("motor_ms")})
                return out
            backoff = self._feeder_setting("backoff", backoff, config.FEED_BACKOFF_SECONDS,
                                           getattr(config, "FEED_BACKOFF_MAX", 1.0))
            if backoff and not fed.get("already"):
                self.machine.feed(seconds=backoff, speed=speed, backward=True)
                out["backoff_ms"] = round(1000 * backoff)
            if choose is not None:
                self.tap.watching -= 1      # the scanner gets the pictures: let it look
                try:
                    bin_no = self.check_bin(choose(fed))
                finally:
                    self.tap.watching += 1
                out["bin"] = bin_no
            check, gone_share = self._gone_check()
            latest = {"seq": seq}

            def card_gone():
                # Asked while the pins are down: has the landing band emptied, i.e. has the
                # card slid off the teeth? Then the drop needn't wait the whole pins time.
                latest["seq"], now = self.tap.next(latest["seq"], timeout=0.1)
                if empty is None or now is None:
                    return False
                return changed_share(empty, now, fed["zone"]) < config.FEED_LAND_SHARE / 2

            out["bed_share"] = getattr(self, "_last_bed_share", None)
            for attempt in range(1 + max(0, int(getattr(config, "SORT_RETRIES", 1)))):
                self.machine.drop(bin_no, card_gone=card_gone, **drop)
                out["drop_tries"] = attempt + 1
                out["pins_ms"] = round(1000 * getattr(self.machine, "last_pins_seconds", 0))
                gone_at = getattr(self.machine, "last_gone_at", None)
                if attempt == 0 and gone_at is not None and gone_at < getattr(config, "SORT_OVER_SECONDS", 0.3):
                    # The band was empty before the pins could have let the card go: it
                    # never rested on the teeth, it went over them (the feed was too fast).
                    out["result"] = "over"
                seq = max(seq, latest["seq"])
                seq, now = self.tap.next(self.tap.seq, timeout=2.0)
                if empty is None or now is None:
                    out["dropped"] = None        # no picture to compare: can't tell
                    break
                # Gone = the view looks like the empty bed again, over nearly the whole
                # picture (not just the landing band: a card the pins pushed up or turned
                # leaves the band but not the bed, and counted as dropped, 2026-11-06).
                share = changed_share(empty, now, check)
                out["dropped"] = share < gone_share
                out["left_share"] = round(share, 3)
                if out["dropped"]:
                    self._bed_clear = True
                    self._bare = now
                    break
            health.drop_result(out)
            if out.get("result") == "over":
                health.event("feed", f"Bin {bin_no}: the card went over the stop teeth (the feed was too fast)", "warn")
            if out.get("result") == "landed" and out.get("dropped") and out.get("bed_share"):
                self._card_shares = (self._card_shares + [out["bed_share"]])[-10:]
        finally:
            self._hold_lights(False)
            self.tap.watching -= 1
        return out


MESSAGES = {
    "landed": "Fed one card: it landed on the bed.",
    "over": "A card came out but slid past the stop teeth: try a lower speed.",
    "none": "No card came out. If the stack was just touched or is low, square it up, check the "
            "bottom card lies flat over the wheels, keep 20+ cards in, and try again.",
    "none_twice": "Nothing came out twice in a row: the stack is probably empty, or the bottom card "
                  "is bent or sitting off the wheels. Reload the stack.",
    "crowded": "Stopped before dropping: the camera sees more than one flat card (a hand, two cards, "
               "or a card standing up). Clear the bed, then go again.",
    "stuck": "A card came part way out and stopped: the gate is holding it. Open the gate a little "
             "(one card should slide through by hand, two together shouldn't) and take the card off the bed.",
}


def add_feed_watch_routes(app, scanner, machine):
    """POST /api/machine/feed_one: feed a card watching the camera. On the server (no
    hardware) the Pi does it, since the Pi has both the motor and the camera."""
    watcher = None if hasattr(machine, "feed_one") else FeedWatcher(scanner, machine)
    if watcher is not None:
        # The pusher's camera check looks through this. The server has no watcher (the Pi has
        # the camera and the servos), so it can never calibrate from its own side.
        machine.look = watcher.look
    run = machine.feed_one if watcher is None else watcher.feed_one
    LOST = "Lost touch with the sorter's servo board or motor. Check its power and wiring, then try again."

    def guarded(action):
        """One card fed by hand: refused while a run drives the machine, and keeps a run
        from starting until it's done. The checks are here, not in feed_one or sort_one,
        because the runs call those from their own thread."""
        claim(machine, "one-card feed")
        try:
            return action()
        finally:
            release(machine, "one-card feed")

    @app.post("/api/machine/feed_one")
    def machine_feed_one():
        body = request.get_json(silent=True) or {}
        try:
            out = guarded(lambda: run(body.get("speed"), body.get("max_seconds"), body.get("zone"),
                                      body.get("backoff"), push=body.get("push")))
        except Busy as e:
            return jsonify(error=str(e)), 409
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        except OSError as e:
            print(f"Machine: {LOST} ({e})")
            return jsonify(error=LOST), 503
        return jsonify(out | {"message": MESSAGES.get(out.get("result"), "")})

    @app.post("/api/machine/sort_one")
    def machine_sort_one():
        body = request.get_json(silent=True) or {}
        run_sort = machine.sort_one if watcher is None else watcher.sort_one
        try:
            out = guarded(lambda: run_sort(body.get("bin"), body.get("speed"), body.get("drop"),
                                           body.get("backoff"), push=body.get("push")))
        except Busy as e:
            return jsonify(error=str(e)), 409
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        except OSError as e:
            print(f"Machine: {LOST} ({e})")
            return jsonify(error=LOST), 503
        if out.get("result") == "none" and out.get("nones_in_row", 0) >= 2:
            message = MESSAGES["none_twice"]
        elif out.get("result") in ("none", "stuck", "crowded"):
            message = MESSAGES[out["result"]]
        elif out.get("result") == "over":
            message = "Stopped before dropping: the card went over the stop bar. Take it off and go again."
        elif out.get("dropped") is False:
            message = f"A card came out but it is still on the bed after {out['drop_tries']} drop(s): check the doors and the bin."
        elif out.get("dropped") is None:
            message = f"Fed a card and dropped it to bin {out['bin']} (no picture to check it went)."
        else:
            message = f"Fed a card and dropped it to bin {out['bin']}."
        return jsonify(out | {"message": message})

    # --- Test run: feed and drop N cards in turn, stop at the first problem ---------------

    def test_loop(count, bins):
        t = watcher.test
        try:
            claim(machine, "test run")
        except Busy as e:
            t.update(running=False, reason=str(e))
            return
        reason = f"done: {count} cards"
        try:
            for i in range(count):
                if t["stop"]:
                    reason = "stopped"
                    break
                bin_no = bins[i % len(bins)]
                t0 = time.monotonic()
                try:
                    out = watcher.sort_one(bin_no)
                except Exception as e:
                    reason = f"error: {e}"
                    break
                ok = out.get("result") == "landed" and out.get("dropped") is not False
                row = {"n": i + 1, "bin": bin_no, "result": out.get("result"),
                       "landed_ms": out.get("landed_ms"), "dropped": out.get("dropped"),
                       "seconds": round(time.monotonic() - t0, 1), "ok": ok}
                t["rows"].append(row)
                if not ok:
                    key = out.get("result")
                    if key == "none" and out.get("nones_in_row", 0) >= 2:
                        key = "none_twice"
                    reason = MESSAGES.get(key) or ("The card is still on the bed after the drop."
                                                   if out.get("dropped") is False else f"Stopped: {key}")
                    break
        finally:
            try:
                machine.stop_feeder()
            except Exception:
                pass
            release(machine, "test run")
            t.update(running=False, reason=reason)

    @app.post("/api/machine/test_run")
    def machine_test_run():
        if watcher is None:
            return jsonify(error="Run the test from the Pi's own page: http://10.0.0.247:5000/machine?stay=1"), 400
        body = request.get_json(silent=True) or {}
        if body.get("stop"):
            watcher.test["stop"] = True
            return jsonify(watcher.test)
        if watcher.test["running"]:
            return jsonify(error="A test run is already going."), 409
        try:
            count = max(1, min(100, int(body.get("count") or 10)))
            bins = [watcher.check_bin(b) for b in (body.get("bins") or list(machine.bins()))]
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        if not bins:
            return jsonify(error="No bins to drop into."), 400
        watcher.test = {"running": True, "stop": False, "rows": [], "count": count, "reason": None}
        threading.Thread(target=test_loop, args=(count, bins), daemon=True).start()
        return jsonify(watcher.test)

    @app.get("/api/machine/test_run")
    def machine_test_status():
        return jsonify(watcher.test if watcher is not None else {"running": False, "rows": []})

    @app.get("/api/machine/feed_zone")
    def machine_feed_zone_get():
        if watcher is None:
            try:
                return jsonify({"zone": machine.feed_zone()})
            except (RuntimeError, ValueError) as e:      # the sorter's Pi is off
                return jsonify(error=str(e)), 503
        return jsonify({"zone": feed_zone()})

    @app.post("/api/machine/feed_zone")
    def machine_feed_zone():
        body = request.get_json(silent=True) or {}
        try:
            if watcher is None:
                machine.save_feed_zone(body.get("zone"))
            else:
                save_zone(machine, body.get("zone"))
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        except OSError as e:
            print(f"Machine: couldn't save the feed zone ({e})")
            return jsonify(error="Couldn't save the zone. Is the data folder full or read-only?"), 503
        return jsonify({"zone": clean_zone(body.get("zone"))})

    return watcher
