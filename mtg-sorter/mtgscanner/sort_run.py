"""The sort run: the machine working on its own. Card after card it feeds one onto the
bed, lets the scanner recognize it, saves it to the collection, picks its bin by the Bins
page rules (sort_rules.py) and drops it there, until the hopper is empty or you press Stop.

Started with POST /api/machine/sort (Start sorting on the Machine page) and watched with
GET /api/machine/sort; it runs on its own thread on the Pi, which has the motor, the
camera and a scanner. Each card is FeedWatcher.sort_one with a `choose` step in the
middle: once the card has landed on the stop teeth the camera's pictures go back to the
scanner, which recognizes the card as on the Scan page; then the pins drop and the card
is dropped into its bin, with the usual check that the bed is clear.

What each card ends up as:
  saved     recognized for sure: saved to the collection, dropped into its rules bin
  unsure    the scanner's best guess wasn't sure, or
  unknown   not recognized in time (config.SORT_RECOGNIZE_SECONDS, with the light bars
            dimmed for a second look after SORT_FOIL_AFTER: foils glare). Nic (2026-11-07):
            the pins only drop for a recognized card. So the run waits with the pins up
            and the card on the bed ("waiting" in the status) until you choose on the page:
            Look again, Unread bin (drop it into the fallback bin: the Bins page's
            "everything else", or config.SORT_FALLBACK_BIN when that is bin 0, and never
            the bin kept for wanted cards only: see unread_tray), or Stop. If
            the scanner reads the card meanwhile (you straightened it, say), it carries on
            by itself. config.SORT_DROP_UNREAD = True drops it to the fallback bin at once.
  none      nothing reached the bed (the run stops after two in a row: hopper empty)
  stuck     a card came part way out and stopped moving: the gate holds it; the run stops
  double    two cards came out together: the run stops with the pins up, nothing dropped

A full bin (Mk2's bin-full sensors, once the Machine health page says they're wired): the
card isn't dropped into it. It waits on the bed with the stop bar up ("waiting", kind
"full") until you empty the bin and press Carry on (the sensor must see it empty by then),
send it to the unread bin instead, or press Stop.

The run stops on its own when a card is left on the bed after the retries (something is
caught) or when nothing came out twice in a row. On the Mault sorter it also stops when the
camera sees a pusher standing off centre and can't nudge it back (machine.check_pusher).

Wanted cards (Bins page, 2026-11-08): a card on the wanted list goes to the wanted bin,
whatever the price rules say, until the listed number of copies has been pulled in this
run. The rules are fixed when the run starts. Started from the server (MTG_MACHINE_URL),
the server sends its own Bins page rules with the start, so the list you made there is
the one the Pi uses; started on the Pi's own page, the Pi's saved rules are used.

Prices (2026-12-29): a card's bin, its saved price and the run's value go by the store
price the site shows. On the sorter's Pi those are the server's prices, handed over all day
(server_prices.py); a card nobody has a current price for is asked about at the stores
before its bin is picked, a few seconds at most (_price_first, price_now.py).
"""

import logging
import math
import threading
import json
import time

import numpy as np

from flask import Response, jsonify, request

from . import accounts, config, deck_fill, deck_finds, embedder, health, machine_account, passes, pi_sync, pile, price_now, push, run_add, run_log, sold, sort_rules
from .collection import set_bin
from .sorting import card_price
from .machine import SENSORS_OFF, PusherOff, claim, release

log = logging.getLogger(__name__)

GATE_STUCK = ("gate 1 keeps reading a card. If the module is empty, its sensor is set too sensitive: turn "
              "gate 1's blue screw counter-clockwise a little at a time until Calibrate > Sensors shows it "
              "clear with nothing on the module (lay a card on it: it should read card), then press Start again")

DIMMED = "dimmed"           # _dim_lights: the bars were dimmed with Lights.dim


def left_on_module(flaps: bool) -> str:
    """Why a Mault run stopped with a card still on module 1, and what to try: the words
    for the tilt flaps, or for the pusher."""
    if flaps:
        return ("a card is still on the module after the flap tipped twice: take it off. If it only slid part "
                "way, let the flap wait longer at the top (Calibrate page, Test moves); if two cards "
                "came out together, turn the hopper's spring screw 1/8 turn")
    return ("a card is still on the module after the push: take it off. If it only moved part "
            "way, give the pusher a wider left and right on the Calibrate page; if two cards "
            "came out together, turn the hopper's spring screw 1/8 turn")
LANDED_FROM = 0.45          # a landed card's middle is below this share of the picture's height
MAX_CARDS = 1000
KEEP_PICTURES = 12          # what the camera saw is kept for this many unread cards of a run
RECORD_WAIT = 5.0           # seconds a request waits for a run that just ended to finish writing its record


class DoubleFeed(RuntimeError):
    """Two cards reached the bed at once; the run stops rather than sort them as one."""


class StopHere(RuntimeError):
    """Stop pressed while a card waited on the bed: the run ends with the pins up."""


class SortRun:
    def __init__(self, watcher, scanner, machine, sensors=None):
        self.watcher, self.scanner, self.machine = watcher, scanner, machine
        self.sensors = sensors      # the bin sensors (bin_sensors.shared() unless given)
        self.lock = threading.Lock()
        self.thread = None
        self.stop_asked = False
        self._empty_feeds = 0       # feeds in a row that brought no card
        self.decision = None        # what was chosen for a card waiting on the bed
        self.rules = None           # the Bins page rules for this run (fixed at the start)
        self.taken = {}             # wanted cards pulled this run: {name key: copies}
        self.found = {}             # cards found for a deck this run (deck_finds.py)
        self.filled = {}            # copies each deck being filled got (deck_fill.py)
        self.owned, self.seen = {}, {}   # {name key: copies} before the run, and saved in it
        self.pictures = {}          # {card number: JPEG} what the camera saw of the cards it couldn't read
        self.record = None          # this run's record on disk (run_log.py)
        # Set once a run's record is whole on disk. The pages see "done" a moment before that
        # (the last cards are still being written): whoever adds the run's cards waits for it.
        self.recorded = threading.Event()
        self.recorded.set()
        self.state = {"running": False, "cards": [], "done": None, "speed": None, "max_cards": 0,
                      "waiting": None}

    # --- control ----------------------------------------------------------------

    def start(self, speed=None, max_cards=None, rules=None, save=True, switches=None, saved_before=False,
              follow=False) -> dict:
        """`rules`: Bins page rules sent with the start (from the server); else the saved ones.
        `switches`: the Scan page's Proxy and Foil switches where the run was started
        ({"proxy": bool, "foil": bool}); this scanner follows them for the run.
        `save` False: the cards are in the collection already (they're being sorted again,
        or it's a later pass of sorting in passes), so they're read and dropped, not saved.
        `saved_before`: it is such a later pass, so the run never offers to add its cards.
        `follow`: the `rules` are the server's Bins page, so a save there mid-run reaches
        this run too (follow_rules)."""
        # Whether the run follows the Bins page when it's saved mid-run: "sent" (the server's
        # bins), "own" (this sorter's own bins) or "fixed" (one step of sorting in passes).
        follows = "sent" if isinstance(rules, dict) and follow else "fixed" if isinstance(rules, dict) else "own"
        if isinstance(rules, dict):
            rules = sort_rules.clean(rules)
        else:
            # Started on the Pi's own page: the site's Bins rules while the server is around
            # (they carry its decks and wishlist), else this sorter's own.
            from .pi_sync import server_rules
            got = server_rules()
            rules = sort_rules.clean(got) if got else sort_rules.machine_rules()
            follows = "sent" if got else "own"
        # Decks, wishlist and copies owned, from here unless the server sent them along.
        try:
            collection = self.scanner.collection()
        except Exception:
            collection = None
        rules = sort_rules.resolve(rules, collection)
        owned = sort_rules.owned_before(rules, collection)
        with self.lock:
            if self.state["running"]:
                raise RuntimeError("A sort run is already going: stop it first")
            speed = round(min(1.0, max(0.1, float(speed or self.machine.feeder_defaults()["speed"]))), 2)
            max_cards = max(0, min(MAX_CARDS, int(max_cards or 0)))
            # Nothing else may move the machine while the run drives it (the Machine page's
            # buttons get 409 until the run has stopped); a tuning run or a card being fed by
            # hand keeps this one from starting.
            claim(self.machine, "sort run")
            self.stop_asked = False
            self.decision = None
            self.rules, self.taken, self.found = rules, {}, {}
            self.follows = follows
            self.pictures = {}
            self.save = bool(save)
            # The page that started the run may be the server's: its Proxy and Foil
            # switches count for these cards, and this scanner's own come back afterwards.
            self._switches_before = {}
            for key in ("proxy", "foil"):
                if isinstance((switches or {}).get(key), bool) and hasattr(self.scanner, key):
                    self._switches_before[key] = getattr(self.scanner, key)
                    setattr(self.scanner, key, switches[key])
            # ...and so do the sets chosen for the pile there (pile.py), with the bin for
            # other sets' cards
            sets = pile.clean_sets((switches or {}).get("sets")) if "sets" in (switches or {}) else None
            if sets is not None and hasattr(self.scanner, "sets"):
                self._switches_before.update(sets=self.scanner.sets, sets_bin=getattr(self.scanner, "sets_bin", None))
                self.scanner.sets, self.scanner.sets_bin = sets, pile.clean_bin(switches.get("sets_bin"))
            # the scanner's own Auto-save mustn't save them either while this run reads them
            self.scanner.hold_saves = not self.save
            self.scanner.sorting = True     # told to the server's scanner with each picture
            # copies of each card before the run, and saved during it ("copies beyond N")
            self.owned, self.seen = owned, {}
            self.filled = deck_fill.load()      # copies the decks got so far, in earlier runs too
            self._model_seen = None          # which machine: asked afresh for each run
            self.state = {"running": True, "cards": [], "done": None, "speed": speed,
                          "max_cards": max_cards, "started_at": time.time(), "waiting": None,
                          "save": self.save, "proxy": bool(getattr(self.scanner, "proxy", False)),
                          "sets": [str(code).upper() for code in getattr(self.scanner, "sets", None) or ()],
                          "sets_bin": getattr(self.scanner, "sets_bin", None)}
            spot, bed = getattr(self.scanner, "card_spot", None), getattr(self.scanner, "bed_box", None)
            # where cards lie, kept with the run so its pictures can be read again later (run_recheck.py)
            self.state["view"] = {"card_spot": None if spot is None else [[float(x), float(y)] for x, y in spot],
                                  "bed_box": None if bed is None else [float(v) for v in bed]}
            if saved_before:
                self.state["saved_before"] = True
            self.record = self._new_record(self.state["started_at"])
            self.state["id"] = getattr(self.record, "id", None)
            self.thread = threading.Thread(target=self._run, args=(speed, max_cards), daemon=True)
            health.event("run", f"Sort run started (speed {speed}" + (f", {max_cards} cards" if max_cards else "") + ")")
            self.recorded.clear()
            try:
                self.thread.start()
            except Exception:
                self.recorded.set()
                self.state["running"] = False
                self.scanner.hold_saves = False
                self.scanner.sorting = False
                release(self.machine, "sort run")
                raise
        return self.status()

    def stop(self) -> dict:
        self.stop_asked = True
        return self.status()

    def decide(self, action, name=None) -> dict:
        """For a card waiting on the bed: "retry" (look again), "fallback" (drop it into
        the unread bin and carry on), "stop", or "name" with the card's name typed by hand
        (it is sorted, and saved, as that card)."""
        if action not in ("retry", "fallback", "stop", "name"):
            raise ValueError("Choose retry, fallback, stop or name")
        waiting = self.state.get("waiting")
        if not waiting:
            raise ValueError("No card is waiting")
        if action == "name":
            if waiting.get("kind") == "full":
                raise ValueError("That card was read: its bin is full")
            from . import card_name
            found = card_name.typed(getattr(self.scanner, "matcher", None), name) if str(name or "").strip() else None
            if found is None:
                raise ValueError(f"No card is called \"{str(name or '').strip()[:60]}\" (or more than one is close): check the spelling")
            self.decision = ("name", found)
            return self.status() | {"named": found}
        self.decision = action
        return self.status()

    def follow_sort_only(self, on: bool):
        """Sort only switched on or off while this run is going: its next cards follow it."""
        with self.lock:
            if not self.state.get("running"):
                return
            self.save = not on or bool(getattr(self.scanner, "proxy", False))
            self.scanner.hold_saves = not self.save
            self.state["save"] = self.save

    def status(self) -> dict:
        with self.lock:
            s = dict(self.state)
            cards = s["cards"]
        rules = self.rules or sort_rules.machine_rules()
        names = rules["names"]
        tally = {}
        for c in cards:
            if c.get("bin") is not None:
                tally[str(c["bin"])] = tally.get(str(c["bin"]), 0) + 1
        s["tally"] = [{"bin": int(b), "label": names.get(b, f"Bin {b}"), "cards": n} for b, n in sorted(tally.items())]
        s["counts"] = {k: sum(1 for c in cards if c.get("status") == k)
                       for k in ("saved", "unsure", "unknown", "none", "stuck", "double", "over", "crowded")}
        want = sort_rules.wanted_counts(rules)
        s["wanted"] = {"bin": rules["wanted"]["bin"], "cards": sum(want.values()), "source": rules["wanted"].get("source") or "",
                       "found": sum(min(self.taken.get(k, 0), q) for k, q in want.items()),
                       "pulled": [c["name"] for c in cards if c.get("wanted")]} if want else None
        s["finds"] = [{"n": c.get("n"), "name": c["name"], "text": c["find"], "kind": c.get("find_kind"),
                       "bin": c.get("bin")} for c in cards if c.get("find")]
        s["value"] = round(sum(c.get("price") or 0 for c in cards if c.get("status") == "saved"), 2)
        # The Mault sorter's sensor pins are its hopper and gates, not bin-full sensors: read
        # as bins they said "Bin 1, 2 is full" whenever a card sat in the hopper or the gate
        # (2026-11-30).
        sensed = None if self._mault() else self._sensed_full()
        if sensed is not None:          # the bins' own sensors say which are full
            s["full"] = sensed
            s["warning"] = (f"Bin {', '.join(map(str, sensed))} is full (its sensor sees cards): empty it"
                            if sensed else None)
            return s
        warn = int(getattr(config, "SORT_BIN_WARN", 0) or 0)
        s["full"] = [t["bin"] for t in s["tally"] if warn and t["cards"] >= warn]
        s["warning"] = (f"Bin {', '.join(map(str, s['full']))} has had {warn}+ cards since the start: "
                        "empty it so the cards keep dropping clear" if s["full"] else None)
        return s

    # --- the bin-full sensors ------------------------------------------------------

    def _bin_sensors(self):
        if self.sensors is None:
            from .bin_sensors import shared
            self.sensors = shared()
        return self.sensors

    def _sensed_full(self):
        """The bins whose full sensor sees cards, or None when those sensors aren't wired."""
        try:
            s = self._bin_sensors().read()
        except Exception:
            return None
        if not (s.get("fitted") or {}).get("full"):
            return None
        return [b["bin"] for b in s.get("bins", []) if b.get("full")]

    def _bin_full(self, tray) -> bool:
        try:
            return self._bin_sensors().is_full(int(tray)) is True
        except Exception:
            return False

    def _keep_stop_up(self, since):
        """While a card waits on the bed for a person, send the stop bar up again every 10 s:
        the machine lets a servo go 30 s after its last move (SERVO_HOLD_LIMIT), and the page
        says the card is being held. Same angle, so nothing moves. After 10 minutes it is
        left alone, so a forgotten run can't keep a servo powered against its end stop."""
        if self._mault():
            return      # the card lies in module 1: nothing to hold up
        now = time.monotonic()
        if now - since > 600 or now - getattr(self, "_stop_sent", 0.0) < 10:
            return
        self._stop_sent = now
        try:
            self.machine.move(self.machine.stop_part(), "up")
        except Exception:
            pass

    def _room_in(self, card: dict, tray: int, fallback: int, rules) -> int:
        """The tray the card really drops into: `tray`, once its bin has room. A full bin
        (its sensor sees cards) keeps the card on the bed, stop bar up, until it's emptied
        and Carry on is pressed ("retry"), the unread bin is chosen ("fallback") or Stop."""
        if not self._bin_full(tray):
            return tray
        card["waited_full"] = tray
        health.event("bins", f"Bin {tray} is full: the sort run waits for it to be emptied", "warn")
        self.decision = None

        def show(message):
            with self.lock:
                self.state["waiting"] = {"n": card["n"], "status": card.get("status"), "name": card.get("name"),
                                         "kind": "full", "bin": tray, "since": time.time(), "message": message}
        show(f"Bin {tray} is full: empty it, slide it back in, then press Carry on "
             "(or send this card to the unread bin).")
        waiting_since = time.monotonic()
        try:
            while True:
                if self.stop_asked:
                    raise StopHere(f"stopped: bin {tray} is full and the card is still on the bed")
                choice, self.decision = self.decision, None
                if choice == "stop":
                    self.stop_asked = True
                    raise StopHere(f"stopped: bin {tray} is full and the card is still on the bed")
                if choice == "retry":
                    if not self._bin_full(tray):
                        return tray
                    show(f"Bin {tray} still looks full to its sensor: empty it, then press Carry on.")
                elif choice == "fallback":
                    if int(fallback) != int(tray) and not self._bin_full(fallback):
                        card.update({"bin": fallback, "bin_label": rules["names"][str(fallback)],
                                     "by_hand": "unread bin (bin full)"})
                        return fallback
                    show(f"The unread bin (bin {fallback}) is full too: empty bin {tray}, then press Carry on.")
                self._keep_stop_up(waiting_since)
                time.sleep(0.2)
        finally:
            with self.lock:
                self.state["waiting"] = None

    # --- the run ----------------------------------------------------------------

    def _run(self, speed, max_cards):
        reason = "finished"
        nothing_in_a_row = self._empty_feeds = 0
        try:
            self.machine.home()
            self._lock_picture(True)
            while not self.stop_asked:
                if max_cards and len(self.state["cards"]) >= max_cards:
                    reason = f"did the {max_cards} cards asked for"
                    return
                blocked = self._blocked_bins()
                if blocked:
                    reason = blocked
                    return
                card = {"n": len(self.state["cards"]) + 1, "status": "none", "bin": None, "name": None}
                t0 = time.monotonic()
                card["fed_at"] = t0
                # Start this card with a clean table: a new card lands where the last one
                # sat, and the scanner would carry on that card's track (and name) for it.
                with self.scanner.lock:
                    self.scanner.forget_tracks()
                # Held servos let go after SERVO_HOLD_LIMIT with no new move, and the
                # trapdoors sag open once they do: tell them "closed" again for every card.
                for part, position in self._resting():
                    try:
                        self.machine.move(part, position)
                    except Exception:
                        pass
                try:
                    if self._mault():
                        out = self._mault_card(card, speed)
                    else:
                        out = self.watcher.sort_one(None, speed=speed, choose=lambda fed, c=card: self._choose(c))
                except (DoubleFeed, StopHere, PusherOff) as e:
                    with self.lock:
                        self.state["cards"].append(card | {"seconds": round(time.monotonic() - t0, 1)})
                    reason = str(e)
                    return
                except (RuntimeError, ValueError) as e:
                    reason = f"error: {e}"
                    return
                card.update({"result": out["result"], "dropped": out.get("dropped"),
                             "drop_tries": out.get("drop_tries", 0), "left_share": out.get("left_share", card.get("left_share")),
                             "seconds": round(time.monotonic() - t0, 1)})
                if out["result"] in ("none", "stuck") or (out["result"] in ("over", "crowded") and not out.get("drop_tries")):
                    card["status"], card["bin"] = out["result"], None
                with self.lock:
                    self.state["cards"].append(card)
                self._record()
                if out["result"] == "stuck":
                    reason = "a card is held in the slot: open the gate a little and take the card off the bed"
                    return
                if card.get("status") == "over":
                    reason = "a card went over the stop bar: take it off and start again"
                    return
                if card.get("status") == "crowded":
                    reason = "the camera saw more than one flat card (a hand, two cards or a card standing up): clear the bed"
                    return
                nothing_in_a_row = nothing_in_a_row + 1 if out["result"] == "none" else 0
                self._empty_feeds = nothing_in_a_row
                if out.get("dropped") is False and self._mault():
                    reason = left_on_module(getattr(self.machine, "mault_eject", lambda: "pusher")() == "flaps")
                    return
                if out.get("dropped") is False:
                    reason = "a card is still on the bed after the retries: take it out and look at what it caught on"
                    return
                if nothing_in_a_row >= 2:
                    reason = "nothing came out twice in a row: the hopper is empty"
                    try:
                        loaded = self._mault() and self.machine.gates().get("hopper") is True
                    except Exception:
                        loaded = False
                    if loaded and nothing_in_a_row < max(2, int(getattr(config, "MAULT_FEED_TRIES", 3))):
                        # Cards in the hopper, and a feed that gives up early (MAULT_FEED_MAX_PULSES)
                        # often leaves the card half out: the next feed brings it the rest of the
                        # way. Seen 2026-12-24: a third of the feeds gave up, cards arriving right
                        # at the last pulse, and nine runs in a row stopped here after 2-27 cards.
                        continue
                    if loaded:
                        # cards in the hopper: the roller slipped, or a card lies on the module
                        # and gate 1's sensor doesn't see it
                        reason = ("the feeder turned and gate 1 saw no card arrive: take any cards off "
                                  "the module and check that gate 1's sensor sees a card lying there "
                                  "(Calibrate > Sensors), then press Start again")
                    return
            reason = "stopped"
        except Exception as e:     # no servo board at the start, an I2C or disk error mid-card
            log.exception("The sort run stopped on an error")
            reason = f"error: {e}"
        finally:
            try:
                self.machine.stop_feeder()      # never leave the motor turning
            except Exception:
                pass
            self.scanner.hold_saves = False
            self.scanner.sorting = False
            self.scanner.any_spot = False
            for key, was in (getattr(self, "_switches_before", None) or {}).items():
                setattr(self.scanner, key, was)
            self._switches_before = {}
            self._pause_looks(False)
            self._lock_picture(False)
            if hasattr(self.scanner, "note_bare_bed"):
                self.scanner.note_bare_bed(False)
            release(self.machine, "sort run")    # free before the page sees "done"
            try:
                health.run_ended(reason)         # (noted before too: whoever reads "done" finds it said)
            finally:
                with self.lock:
                    self.state["running"] = False
                    self.state["waiting"] = None
                    self.state["done"] = reason
                self._record(final=True)
                self.recorded.set()

    # --- the Mault sorter's card (2026-11-30) -------------------------------------

    def _mault(self) -> bool:
        """Is this run driving the Mault sorter? Asked once per run (the model is read from the
        settings file, and _read asks with the scanner's lock held, ten times a second)."""
        cached = getattr(self, "_model_seen", None)
        if cached is None or not self.state.get("running"):
            cached = getattr(self.machine, "model", lambda: "mk1")()
            if self.state.get("running"):
                self._model_seen = cached
        return cached == "mault"

    def _mault_card(self, card: dict, speed) -> dict:
        """One card on the Mault sorter, where the gate sensor (not the camera) says a card
        has arrived and that it has gone: put the module back, feed in pulses until gate 1
        sees the card and pull the next one back (Machine.feed_pulsed), let the camera read
        it for a moment, push it into its bin, and check the gate is clear again. A card the
        camera can't read goes to the unread bin without waiting for anyone: the run is
        meant to carry on by itself. Returns what sort_one returns for the other machines."""
        m = self.machine
        # Nothing to read until the card lies in the module: the scanner takes no looks
        # meanwhile. One started on the bare bed, or on a card still sliding in, read nothing
        # and was still going when the card had landed (2-3 s on the Pi, of the 6 it gets).
        self._pause_looks(True)
        self.scanner.any_spot = True    # the card is looked for in the whole picture, not in the Scan page's slots
        began = time.monotonic()
        spent = card["spent"] = {}      # where this card's seconds went, for the run's record
        m.recentre_mault()
        spent["ready"] = round(time.monotonic() - began, 1)
        gate = m.gates().get(1)
        if gate is None:
            raise StopHere(SENSORS_OFF)
        empty = None
        if gate:
            # a card is lying there already (put on by hand, or it came out late): sort that one.
            # Unless the camera sees the bed bare: then the gate's sensor is reading "card" over
            # nothing, and the run would tip its flaps on an empty module card after card
            # without ever feeding (Nic, 2026-12-20: "it's reading that there's a card in gate 1
            # when there's not").
            if self._camera_sees_bare(card):
                health.event("sort", "Gate 1 reads a card, but the camera sees the bare bed: run stopped", "warn")
                raise StopHere(GATE_STUCK)
            fed = {"result": "landed", "pulses": 0, "seconds": 0.0, "already": True}
        else:
            empty = self._module_picture()       # the empty module, to tell later that the card has gone
            # ...and for the scanner: the card that comes is found by what it changed
            note = getattr(self.scanner, "note_bare_bed", None)
            if note is not None:
                note()
            # The first feed that comes up empty leaves its card half out for the next one;
            # the one after that pulls back again, so a gate that misses cards can't have
            # the feeder push a pile out.
            feeding = time.monotonic()
            fed = m.feed_pulsed(speed=speed, should_stop=lambda: self.stop_asked,
                                **({"keep_half_out": True} if self._empty_feeds == 0 else {}))
            spent["feed"] = round(time.monotonic() - feeding, 1)
            card["pulses"] = fed.get("pulses")
        out = fed | {"bin": None, "dropped": None, "drop_tries": 0}
        if fed["result"] != "landed":
            if fed["result"] == "none" and m.gates().get("hopper") is False:
                raise StopHere("the hopper is empty: load more cards and press Start again")
            out["result"] = "none"          # stopped mid-feed, or nothing came: no card to sort
            return out
        # The card lies in the module: the scanner starts on it with a clean table (whatever
        # it made of the bed while the card slid in is no card), and only what it reads from
        # now on counts.
        with self.scanner.lock:
            self.scanner.forget_tracks()
        card["fed_at"] = time.monotonic()
        self._pause_looks(False)
        choosing = time.monotonic()
        try:
            bin_no = self._choose(card)
            spent["choose"] = round(time.monotonic() - choosing, 1)
        finally:
            self._pause_looks(True)     # while it's pushed out and the next one is fed
        bins = m.bins()
        if bin_no not in bins:
            # the rules name a bin on a module that isn't built (one module: bins 1, 2 and the end bin)
            bin_no = self.real_bin(bin_no, bins)
            card["bin"] = bin_no
        tries = 0
        dropping = time.monotonic()
        limit = max(1, int(getattr(config, "MAULT_DROP_TRIES", 2)))
        while True:
            tries += 1
            m.drop(bin_no)
            where = "in module 1's gate" if not self._mault_clear() else None
            if where is not None and self._camera_sees_bare(card):
                # The gate's sensor read "card" over an empty module and the flap tipped
                # again on nothing, or the run stopped (Nic, 2026-12-16: "it says card is
                # still on the module"). The camera sees the bed he showed it bare.
                health.event("sort", f"Card {card['n']}: gate 1 still reads a card, but the camera sees the bare bed: carrying on", "warn")
                card["gate_overruled"] = True
                where = None
            if where is None and self._module_empty(empty, card) is False:
                where = "on module 1 (the camera still sees it)"
            if where is None:
                dropped = True
                break
            if tries >= limit:
                dropped = False
                break
            health.event("sort", f"Card {card['n']} is still {where} after the push: pushing again", "warn")
        spent["drop"] = round(time.monotonic() - dropping, 1)
        out.update({"bin": bin_no, "dropped": dropped, "drop_tries": tries})
        if fed.get("already") and (not dropped or card.get("gate_overruled")):
            # Nothing was fed: gate 1 already read a card, and it still does after the flap
            # tipped. A real card would have left (or the camera would see it there): the
            # sensor is stuck on "card". Stop, or the next card goes the same way, for ever.
            card.update({"result": out["result"], "bin": bin_no, "dropped": dropped, "drop_tries": tries})
            health.event("sort", "Gate 1 still reads a card after the flap tipped on a card that was never fed: run stopped", "warn")
            raise StopHere(GATE_STUCK)
        return out

    def _keep_picture(self, card: dict):
        """A card wasn't read: keep what the camera saw and what the scanner made of it
        (Scanner.unread_picture), for the page. "Cards are never recognized" used to leave
        nothing to look at afterwards (Nic, 2026-12-14); now the reason is in the picture:
        the card half out of view, a blurred picture, glare, or an outline beside the card."""
        take = getattr(self.scanner, "unread_picture", None)
        try:
            jpeg = take() if take is not None else None
        except Exception:
            jpeg = None
        if self.record is not None and getattr(config, "SORT_RUNS_KEPT", 40):
            self.record.picture(card["n"], jpeg, getattr(self.scanner, "_seen", None))
        if not jpeg:
            return
        with self.lock:
            self.pictures.pop(card["n"], None)
            self.pictures[card["n"]] = jpeg
            while len(self.pictures) > KEEP_PICTURES:
                gone = next(iter(self.pictures))
                self.pictures.pop(gone)
                for old in self.state.get("cards") or ():
                    if old.get("n") == gone:
                        old["picture"] = False     # the page offers no link to a picture that's gone
        card["picture"] = True

    def fill_count(self, deck: str | None = None, cards: dict | None = None) -> dict:
        """What the decks being filled got so far. With `deck`: set that deck's count first."""
        with self.lock:
            filled = self.filled if self.state.get("running") else deck_fill.load()
            if deck is not None:
                filled[deck] = deck_fill.clean_needs({deck: cards}).get(deck, {})
                deck_fill.save(filled)
            return json.loads(json.dumps(filled))

    def follow_rules(self, rules: dict, source: str) -> bool:
        """The Bins page was saved while this run goes: sort by the new rules from the next
        card on. `source`: "sent" (the server's bins) or "own" (this sorter's). A run that
        sorts one step of passes keeps its own. (Nic, 2026-12-19: tokens and lands went by
        price after he put them in bin 5 a minute into a run, as a run kept its first rules.)
        Returns whether the run took them."""
        if not self.state.get("running") or getattr(self, "follows", "fixed") != source:
            return False
        rules = sort_rules.clean(rules)
        try:
            collection = self.scanner.collection()
        except Exception:
            collection = None
        rules = sort_rules.resolve(rules, collection)
        with self.lock:
            if not self.state.get("running"):
                return False
            self.rules = rules
            self.state["rules_changed_at"] = time.time()
        health.event("run", "The sort run follows the Bins rules saved just now")
        return True

    def follow_decks(self, rules: dict) -> bool:
        """The server's rules came in while its run goes (pi_sync.py): the bins change only when
        they are saved (follow_rules), but a deck edited since the start counts from the next
        card on. Returns whether anything changed."""
        if not self.state.get("running") or getattr(self, "follows", "fixed") != "sent":
            return False
        with self.lock:
            finds = deck_finds.new_decks(self.rules.get("finds"), rules.get("finds"))
            if finds is None or not self.state.get("running"):
                return False
            self.rules = {**self.rules, "finds": finds}
        return True

    @staticmethod
    def _new_record(started_at):
        """This run's record on disk (run_log.py), or None when none are kept."""
        if not getattr(config, "SORT_RUNS_KEPT", 40):
            return None
        try:
            from . import system
            return run_log.RunLog(started_at, (system.version() or {}).get("commit"))
        except Exception:
            log.exception("Couldn't start this run's record")
            return None

    def _record(self, final: bool = False):
        if self.record is None:
            return
        try:
            self.record.write(self.status(), final)
        except Exception:
            log.exception("Couldn't write this run's record")

    def picture(self, n) -> bytes | None:
        """The picture kept for card `n` of this run (or the last one), or None."""
        with self.lock:
            return self.pictures.get(int(n))

    def _pause_looks(self, on: bool):
        pause = getattr(self.scanner, "pause_looks", None)
        if pause is not None:
            pause(on)

    def _module_picture(self):
        look = getattr(self.machine, "module_picture", None)
        try:
            return None if look is None else look()
        except Exception:
            return None

    def _module_empty(self, before, card: dict | None = None):
        """The camera's word on whether the card has left module 1 (Machine.module_empty), or
        None when it can't say."""
        check = getattr(self.machine, "module_empty", None)
        try:
            seen = None if check is None or before is None else check(before)
        except Exception:
            seen = None
        if seen is not None:
            return seen
        # Without Camera calibrate the machine can't say: the scanner compares the picture
        # with the bare module it saw before the feed (Scanner.card_gone).
        # Only with config.SORT_CHECK_CARD_GONE: on its first run it took a bare module for
        # a card still lying there and stopped the run on card 1 (2026-12-16), and measuring
        # it all the same held every card up for a second (2026-12-25).
        if not getattr(config, "SORT_CHECK_CARD_GONE", False):
            return None
        measure = getattr(self.scanner, "card_left_share", None)
        if measure is None:
            return None
        time.sleep(float(getattr(config, "CARD_GONE_SETTLE", 0.6)))    # the flaps and doors are back
        try:
            share = measure()
        except Exception:
            log.exception("Looking whether the card has left the module failed")
            return None
        if share is None:
            return None
        if card is not None:
            card["left_share"] = share
        return share < float(getattr(config, "CARD_GONE_SHARE", 0.2))

    def _camera_sees_bare(self, card: dict | None = None) -> bool:
        """Against the gate's word: does the scanner see the bare bed where cards lie? Only
        with a bed shown bare by hand (Bed is empty), and only when next to nothing differs
        from it (config.GATE_OVERRULE_SHARE): a card caught there changes far more."""
        pinned = getattr(self.scanner, "pinned", None)
        measure = getattr(self.scanner, "card_left_share", None)
        try:
            if pinned is None or measure is None or pinned() is None:
                return False
            share = measure()
        except Exception:
            log.exception("Looking whether the module is bare failed")
            return False
        if share is None:
            return False
        if card is not None:
            card["left_share"] = share
        return share < float(getattr(config, "GATE_OVERRULE_SHARE", 0.08))

    def _mault_clear(self) -> bool:
        """Has the card left module 1? Gate 1 gets config.MAULT_CLEAR_SECONDS to read empty."""
        end = time.monotonic() + float(getattr(config, "MAULT_CLEAR_SECONDS", 1.0))
        while True:
            if not self.machine.gates().get(1):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)

    def _double_candidates(self, tracks):
        """The tracks that can show two cards fed together. The Mault sorter's module is one
        card wide: a second card lies on top of the first, never beside it. So there two
        outlines only mean two cards when both are read as different cards; outlines
        nothing was read from are pieces of the one card (a black-bordered card on the
        black bed gave two crooked ones and stopped a run as "two cards", 2026-12-15)."""
        if not self._mault():
            return tracks
        read = [t for t in tracks if t.card is not None and t.status in ("locked", "unsure")]
        if len({t.card.id for t in read}) < 2:
            return []
        return read

    @staticmethod
    def _apart(tracks) -> bool:
        """Two card-sized tracks whose middles are a fifth of a card apart or more. A card
        the scanner sees twice at nearly the same spot doesn't count, and neither does a
        much smaller outline: a borderless card's art or text box found as a "card" of its
        own stopped a run with one card on the bed (Precise Redaction, 2026-11-08)."""
        import itertools
        least = float(getattr(config, "SORT_DOUBLE_MIN_SIZE", 0.8))
        for a, b in itertools.combinations(tracks, 2):
            small, big = sorted((a.size, b.size))
            if big <= 0 or small / big < least:
                continue
            gap = float(abs(a.center - b.center).max())
            if gap > 0.2 * max(a.size, b.size, 1.0):
                return True
        return False

    def _blocked_bins(self) -> str | None:
        """Why the next card can't be fed: a bin full or out (fitted bin sensors only), or
        None. Checked before the feed, so the run stops with the bed empty, not with a card
        waiting for a bin it can't go into."""
        # The Mault sorter's sensor pins are its hopper and gates, not bin sensors (see above).
        if self._mault() or not getattr(config, "SORT_STOP_WHEN_BIN_FULL", True):
            return None
        try:
            b = self._bin_sensors().blocked()
        except Exception:           # a sensor that can't be read never stops a run
            return None
        parts = []
        if b["full"]:
            parts.append(f"bin {', '.join(map(str, b['full']))} {'is' if len(b['full']) == 1 else 'are'} full")
        if b["out"]:
            parts.append(f"bin {', '.join(map(str, b['out']))} {'is' if len(b['out']) == 1 else 'are'} out")
        if not parts:
            return None
        return " and ".join(parts) + ": empty or seat it, then press Start again"

    def _resting(self):
        """Where the held parts go before each card: the trapdoors shut and the stop up.
        Mk2's are its two trapdoors and its stop bar (stop bar first: down, it rests on
        level 1's pusher)."""
        if getattr(self.machine, "model", lambda: "mk1")() == "mault":
            return (("m1_door", "closed"), ("m2_door", "closed"))
        if getattr(self.machine, "model", lambda: "mk1")() == "mk2":
            return (("stop", "up"), ("door_f", "closed"), ("door_b", "closed"))
        return (("door_l", "closed"), ("door_r", "closed"), ("pins", "up"))

    @staticmethod
    def real_bin(bin_no, bins=None) -> int:
        """The rules' bin 0 (unknown price) has no tray: config.SORT_FALLBACK_BIN instead.
        `bins`: the machine's bins (Mk2 has 4), else config.SORT_BINS."""
        if bins is None:
            bins = sort_rules.trays()
        return int(bin_no) if int(bin_no) in bins else int(getattr(config, "SORT_FALLBACK_BIN", 1))

    @staticmethod
    def unread_tray(rules) -> int:
        """The tray an unread card (or one for bin 0) really drops into. The unread bin
        may be bin 0, which has no tray, and the tray it falls back to may be the one
        kept for wanted cards only: then it goes where the wanted bin's other cards go."""
        if rules.get("unread") and int(rules["unread"]) in sort_rules.trays():
            return int(rules["unread"])      # this run's own unread bin (sorting in passes)
        first = SortRun.real_bin(sort_rules.unread_bin(rules))
        return SortRun.real_bin(sort_rules.unread_bin({**rules, "fallback": first}))

    @staticmethod
    def tray_for(rules, bin_no) -> int:
        """The tray a card the rules give `bin_no` drops into (bin 0 has no tray)."""
        real = SortRun.real_bin(bin_no)
        return real if real == int(bin_no) else SortRun.unread_tray({**rules, "fallback": real})

    def _bins(self):
        try:
            return self.machine.bins()
        except Exception:
            return None

    def _lights(self):
        lights = getattr(self.scanner, "lights", None)
        return lights if lights is not None and hasattr(lights, "update") and hasattr(lights, "settings") else None

    def _dim_lights(self):
        """Turn the light bars down for a second look at a card that glares (a foil): the
        card light over the bed as well as the status lights, for a while only (Lights.dim,
        never saved to lights.json). Returns what to put back (DIMMED, or the old brightness
        for bars without dim()), or None when there are no bars to dim."""
        lights = self._lights()
        if lights is None:
            return None
        try:
            level = int(getattr(config, "SORT_FOIL_BRIGHTNESS", 8))
            s = lights.settings
            if callable(getattr(lights, "dim", None)):
                card = s.get("card") or {}
                brightest = max(int(s.get("brightness", 0)),
                                int(card.get("brightness", 0)) if card.get("on") else 0)
                if brightest <= level:
                    return None
                lights.dim(level)
                return DIMMED
            before = int(s.get("brightness", 0))
            if before <= level:
                return None
            lights.update({"brightness": level})
            return before
        except Exception:
            return None

    def _restore_lights(self, brightness):
        lights = self._lights()
        if lights is not None:
            try:
                if brightness == DIMMED:
                    lights.dim(None)
                else:
                    lights.update({"brightness": int(brightness)})
            except Exception:
                pass

    def _lights_settle(self) -> float:
        """Seconds for the picture to be right again once the bars are back up. With the
        camera's exposure held for the run (CAMERA_LOCK_IN_RUNS) nothing has to adjust: only
        a picture taken under the full light has to come. The Mault sorter's drop is checked
        by its gate sensor, not against a picture."""
        settle = float(getattr(config, "SORT_LIGHTS_SETTLE", 1.0))
        if self._mault() and self.state.get("picture_locked"):
            return min(settle, float(getattr(config, "TWO_LIGHT_SETTLE", 0.3)))
        return settle

    def _read(self, card: dict, fed_at: float):
        """The track the scanner has for the card on the teeth right now (locked, unsure or
        "unknown" so far), or None. Raises DoubleFeed. Call with scanner.lock held."""
        height = (self.scanner.frame_size or (0, 0))[1] or 1
        # Only a card recognized since this feed began, in the lower half of the picture
        # (cards come in at the top and stop at the teeth at the bottom): the scanner keeps
        # a dropped card's track, and the next card hanging out of the slot shows at the
        # top, and either would end the wait at once.
        # (The Mault sorter's card lies in its module, wherever the camera has that in the
        # picture, and nothing hangs out of a slot above it: any card seen since the feed counts.)
        low = 0.0 if self._mault() else LANDED_FROM
        tracks = [t for t in self.scanner.tracks
                  if t.status in ("locked", "unsure", "unknown") and t.checked_time >= fed_at
                  and t.streak_key == (t.card.id if t.card else "unknown")   # latest look agrees
                  and not t.missing                                          # ...and it is still there
                  and float(t.center[1]) / height >= low]
        if len(tracks) >= 2 and self._apart(self._double_candidates(tracks)):
            # Two cards on the bed at once: the feeder let a pair through. Sorting the pair
            # as one card puts an unsaved card in the wrong bin, so stop with the pins up
            # and let someone take them off (seen 2026-11-06).
            card.update({"status": "double", "bin": None})
            raise DoubleFeed("two cards came out together: take them off the bed and press Start again")
        # The card that was read, before anything the scanner only took for a card (a screw
        # or a label on the module found as an "unknown" card lower in the picture used to
        # win, and the card read beside it waited out its time unread); then the lowest.
        rank = {"locked": 2, "unsure": 1, "unknown": 0}
        return max(tracks, key=lambda t: (rank[t.status], float(t.center[1])), default=None)

    def _hold_for_decision(self, card: dict, fed_at: float):
        """An unread card stays on the bed, pins up, until it is read after all (returns
        the locked track), or the page says "retry" (returns "retry"), "fallback" (None)
        or "stop" (raises StopHere)."""
        self.decision = None
        message = ("Card not recognized: it stays in the module, nothing is pushed. Straighten it if it lies "
                   "crooked, then Look again, or send it to the unread bin." if self._mault() else
                   "Card not recognized: the pins stay up. Straighten or turn it, "
                   "then Look again, or send it to the unread bin.")
        with self.lock:
            self.state["waiting"] = {"n": card["n"], "status": card.get("status"), "name": card.get("name"),
                                     "since": time.time(), "picture": bool(card.get("picture")),
                                     "message": message}
        waiting_since = time.monotonic()
        try:
            while True:
                if self.stop_asked:
                    raise StopHere("stopped with an unread card on the bed")
                choice, self.decision = self.decision, None
                if choice == "stop":
                    self.stop_asked = True
                    raise StopHere("stopped with an unread card on the bed: take it off")
                if choice in ("retry", "fallback"):
                    return choice if choice == "retry" else None
                if isinstance(choice, tuple) and choice[0] == "name":
                    self._pause_looks(True)     # nothing un-reads the name before it is saved
                    try:
                        track = self.scanner.name_card(choice[1], fed_at)
                    except Exception as e:      # stays waiting: the page shows why
                        self._pause_looks(False)
                        log.warning("Card %s couldn't be named %r: %s", card.get("n"), choice[1], e)
                        with self.lock:
                            if self.state.get("waiting"):
                                self.state["waiting"]["message"] = f"{e}. {message}"
                        continue
                    card["by_hand"] = "named"
                    return track
                with self.scanner.lock:
                    track = self._read(card, fed_at)
                    if track is not None and track.status == "locked":
                        return track            # read after all (moved by hand, say)
                self._keep_stop_up(waiting_since)
                time.sleep(0.2)
        finally:
            with self.lock:
                self.state["waiting"] = None

    def _lock_picture(self, on: bool):
        """The camera's exposure and colour held for the run (config.CAMERA_LOCK_IN_RUNS)."""
        lock = getattr(self.scanner, "lock_picture", None)
        if not callable(lock) or not getattr(config, "CAMERA_LOCK_IN_RUNS", False):
            return
        try:
            locked = lock(on)
        except Exception:
            log.exception("Locking the camera's picture failed")
            return
        if on:
            with self.lock:
                self.state["picture_locked"] = bool(locked)

    def _choose(self, card: dict) -> int:
        """Asked by sort_one once the card is on the stop teeth: wait for the scanner to
        recognize it, save it, and say which bin it goes in. Fills in `card` for the table.
        An unread card waits on the bed for a decision (see the top of this file)."""
        rules = self.rules or sort_rules.machine_rules()
        fallback = self.unread_tray(rules)
        while True:
            track = self._look(card)
            if track is not None and track.status == "locked":
                break
            # (once more after the whole look: the first slide may have met a card still settling)
            slid = None if card.get("slide_tries", 0) >= 2 else self._by_slide(card)
            if slid is not None:
                track = slid
                break
            named = self._by_name(card)
            if named is not None:
                track = named
                break
            with self.scanner.lock:
                shown = track.card if track is not None else None
            card.update({"status": "unsure" if shown is not None else "unknown",
                         "name": shown.name if shown is not None else None})
            self._keep_picture(card)
            if getattr(config, "SORT_DROP_UNREAD", False) or (
                    self._mault() and not getattr(config, "MAULT_HOLD_UNREAD", True)):
                break
            # (The Mault sorter used to push an unread card into the unread bin at once: 6 in
            # 10 cards went into the bins unsaved. Nic, 2026-12-14: "make sure the cards are
            # registered before bumping them". It now waits in the module like on the others.)
            held = self._hold_for_decision(card, card.get("fed_at", 0.0))
            if held == "retry":
                # a fresh look: forget what was seen, so an old "unsure" doesn't end it at once
                card["retries"] = card.get("retries", 0) + 1
                with self.scanner.lock:
                    self.scanner.forget_tracks()
                card["fed_at"] = time.monotonic()
                continue
            track = held                # the locked track, or None for the unread bin
            if track is None:
                card["by_hand"] = "unread bin"
            elif card.get("by_hand") == "named":
                self._pause_looks(True)     # nothing un-reads the name before it is saved
            break
        tilt = self._tilt(track)
        if tilt is not None:
            card["tilt"] = tilt
        aside = self._aside(track)
        if aside is not None:
            card["aside"] = aside
        along = self._aside(track, axis=1)
        if along is not None:
            card["along"] = along
        looking = time.monotonic()
        self._details(card, track)
        if "spent" in card:
            card["spent"]["small_print"] = round(time.monotonic() - looking, 1)
        asking = time.monotonic()
        self._price_first(card, track)
        if "spent" in card and time.monotonic() - asking >= 0.05:
            card["spent"]["price"] = round(time.monotonic() - asking, 1)
        tray = self._finish(card, track, rules, fallback)
        if self._mault():
            # No bin-full sensors on this machine: its sensor pins are the hopper and the gates.
            return tray
        return self._room_in(card, tray, fallback, rules)

    def _look(self, card: dict):
        """Wait up to SORT_RECOGNIZE_SECONDS for the card to be read (dimming the bars for
        a second look); the track found (locked or unsure), or None."""
        started = time.monotonic()
        wait = embedder.timing("MAULT_READ_SECONDS", 3.0) if self._mault() else embedder.timing("SORT_RECOGNIZE_SECONDS", 8.0)
        deadline = started + float(wait)
        foil_after = embedder.timing("SORT_FOIL_AFTER", 3.0)
        track = None
        dimmed = None
        two_light = False
        two_after = embedder.timing("SORT_TWO_LIGHT_AFTER", 2.0)
        slide_after = embedder.timing("SORT_SLIDE_AFTER", 1.5)
        fed_at = card.get("fed_at", 0.0)
        printing_wait = float(getattr(config, "SORT_PRINTING_WAIT", 1.5))
        held, locked_at = None, None     # the track once it was read, and when
        confirm_from, confirm_track = None, None    # since when its read is being checked
        try:
            while time.monotonic() < deadline and not self.stop_asked:
                waited = time.monotonic() - started
                # (The lights change only for a card not read yet. Changing them on a read card
                # made the looks that confirm it slow, and dimmed a third of the cards that
                # were read already: 3-4 s each, 2026-12-25.)
                if held is None and not two_light and waited >= two_after and waited < foil_after + 60:
                    # looks under one light bar at a time: a foil's shine cancels out
                    switch = getattr(self.scanner, "set_two_light", None)
                    two_light = bool(switch(True)) if callable(switch) else False
                    if two_light:
                        card["two_light"] = True
                        foil_after = max(foil_after, embedder.timing("SORT_TWO_LIGHT_DIM_AFTER", 6.5))
                    else:
                        two_after = float("inf")
                if held is None and dimmed is None and waited >= foil_after:
                    dimmed = self._dim_lights()     # a second look with less glare (foils)
                    card["dimmed"] = dimmed is not None
                if (held is None and card.get("slid") is None
                        and waited >= slide_after):
                    # Not read yet: the card's edge is likely lost on the module (slide_search)
                    slid = self._by_slide(card, count=False)
                    if slid is not None:
                        track = slid
                        break
                with self.scanner.lock:
                    seen = self._read(card, fed_at)
                    if ((seen is None or seen.status != "locked") and held is not None
                            and held.status == "locked" and not held.missing
                            and any(t is held for t in self.scanner.tracks)):
                        # Read a moment ago, and one picture since says less: the scanner
                        # keeps a read until it is sure of something else, and so does the
                        # run (a read mustn't get lost while it waits for the printing).
                        seen = held
                    if seen is not None and seen.status == "locked":
                        if seen is not held:
                            held, locked_at = seen, time.monotonic()
                        track = seen
                        # Read. Which printing it is may still wait for the stock pictures
                        # of its look-alikes: a moment more for those, they set the price.
                        if (not getattr(seen, "printing_pending", False)
                                or time.monotonic() - locked_at >= printing_wait):
                            # Read. A few more looks at it first: they must say the same.
                            need = int(getattr(config, "SORT_CONFIRM_LOOKS", 2))
                            if need <= 0 or not hasattr(seen, "looks"):
                                break
                            if confirm_from is None or confirm_track is not seen:
                                confirm_from, confirm_track = time.monotonic(), seen
                                self.scanner.confirming = True
                                deadline = max(deadline, confirm_from + float(getattr(config, "SORT_CONFIRM_SECONDS", 4.0)))
                            verdict = self._confirmed(seen, confirm_from, need)
                            if verdict is not None:
                                agree, total = verdict
                                card["confirm"] = f"{agree}/{total}"
                                if agree >= need:
                                    break
                                # The looks since say something else: not read after all. The
                                # scanner settles on what it is; this keeps looking meanwhile.
                                card["doubted"] = card.get("doubted", 0) + 1
                                held, locked_at, track = None, None, None
                                confirm_from, confirm_track = None, None
                                deadline = max(deadline, time.monotonic() + float(getattr(config, "SORT_CONFIRM_SECONDS", 4.0)))
                    elif seen is not None and seen.status == "unsure":
                        # A guess so far. The time isn't up: a later picture (sharper, or with
                        # the bars dimmed) often reads for sure, and a card left as a guess
                        # stops the whole run until someone comes. It used to end the look.
                        track, held, locked_at = seen, None, None
                    else:
                        # "unknown" so far: the first looks at a card are often while it is
                        # still blurred, so keep waiting for a match until the deadline
                        track, held, locked_at = None, None, None
                time.sleep(0.05)
        finally:
            self.scanner.confirming = False
            if (track is not None and confirm_from is not None and "confirm" not in card
                    and hasattr(track, "looks")):
                # Time ran out before the extra looks came: say how many there were
                agree, total = self._confirmed(track, confirm_from, 0) or (0, 0)
                card["confirm"] = f"{agree}/{total}"
            if two_light:
                try:
                    self.scanner.set_two_light(False)
                except Exception:
                    log.exception("Couldn't put both light bars back on")
                if dimmed is None:
                    time.sleep(self._lights_settle() if self.state.get("picture_locked") else self._lights_settle() / 2)
            # Always put the bars back, also when a double feed stops the run mid-look:
            # left at 8 % the camera crawled at 4 fps and looked frozen (2026-11-08).
            if dimmed is not None:
                self._restore_lights(dimmed)
                # Let the camera's exposure catch up with the bars before the drop: the
                # drop check compares the bed with the bright picture from before the feed,
                # and a still-dark picture read as "card still on the bed" (2026-11-08).
                time.sleep(self._lights_settle())
        card["seconds_reading"] = round(card.get("seconds_reading", 0) + time.monotonic() - started, 1)
        return track

    @staticmethod
    def _confirmed(track, since: float, need: int):
        """(agreeing, all) looks at a read card since `since` once `need` of them agree with
        its read or `need` say something else (another card, or nothing), else None. With
        `need` 0: the count so far. Nic, 2026-12-20: "when it does recognize a card i want
        to try and look again a couple of times as well". A read one look made and the
        next looks don't repeat (a glint, the card still settling) is no read."""
        name = getattr(track.card, "name", None)
        if name is None:
            return None
        from .decks import name_key
        mine = name_key(name)
        after = [n for t, n in list(track.looks) if t > since]
        agree = sum(1 for n in after if n == mine)
        other = len(after) - agree
        if need <= 0 or agree >= need or other >= need:
            return agree, len(after)
        return None

    def _tilt(self, track) -> float | None:
        """How crooked the card lies in the module, in degrees off straight (0: square with
        the picture), from its outline; None without one. Kept with each card in the run's
        record: Nic, 2026-12-16, crooked cards don't fall through the floor door."""
        if track is None:
            return None
        with self.scanner.lock:
            corners = getattr(track, "corners", None)
            if corners is None:
                return None
            quad = np.asarray(corners, np.float32).reshape(-1, 2)
        if quad.shape != (4, 2):
            return None
        edges = [quad[1] - quad[0], quad[3] - quad[0]]
        dx, dy = max(edges, key=lambda e: float(np.hypot(*e)))      # the card's long side
        off = math.degrees(math.atan2(float(dy), float(dx))) % 90.0
        return round(min(off, 90.0 - off), 1)

    def _aside(self, track, axis: int = 0) -> float | None:
        """How far the card lies to the right (+) or left (-) of where cards usually lie
        (Scanner.card_spot), as a share of its width (63 mm); None without an outline or a
        spot. Nic, 2026-12-16: the feeder roller sends cards in a little crooked, off to one
        side. `axis` 1: down (+) or up (-) the picture instead, which on the Mault sorter is
        towards one tilt flap or the other: cards lay up to 12 mm apart that way and slid
        off lopsided (2026-12-16), kept as the card's "along"."""
        spot = getattr(self.scanner, "card_spot", None)
        size = getattr(self.scanner, "frame_size", None)
        if track is None or spot is None or not size:
            return None
        with self.scanner.lock:
            corners = getattr(track, "corners", None)
            if corners is None:
                return None
            quad = np.asarray(corners, np.float32).reshape(-1, 2)
        spot = np.asarray(spot, np.float32).reshape(-1, 2) * np.array(size[:2], np.float32)
        if quad.shape != (4, 2) or spot.shape != (4, 2):
            return None
        width = min(float(np.linalg.norm(quad[1] - quad[0])), float(np.linalg.norm(quad[3] - quad[0])))
        if width <= 0:
            return None
        return round((float(quad[:, axis].mean()) - float(spot[:, axis].mean())) / width, 2)

    def _by_slide(self, card: dict, count: bool = True):
        """The card isn't read yet: slide a card-sized outline over where cards lie until
        it reads (Scanner.read_by_slide). At most twice a card; card["slid"] says whether it read.
        The scanner takes no looks meanwhile, and none after a read, so nothing un-reads it
        before it is saved (as with _by_name)."""
        ask = getattr(self.scanner, "read_by_slide", None)
        if (ask is None or self.stop_asked or not getattr(config, "SORT_SLIDE", True)
                or getattr(self.scanner, "card_spot", None) is None):
            return None     # (without card_spot no card has been read on the module yet: no size to slide)
        started = time.monotonic()
        self._pause_looks(True)
        track = None
        try:
            track = ask(card.get("fed_at", 0.0))
        except Exception:
            log.exception("Sliding the outline over the card failed")
        card["slid"] = track is not None
        card["slide_tries"] = card.get("slide_tries", 0) + 1
        if track is None:
            self._pause_looks(False)
        if count:       # (inside _look its time counts with the look's)
            card["seconds_reading"] = round(card.get("seconds_reading", 0) + time.monotonic() - started, 1)
        return track

    def _by_name(self, card: dict):
        """The card wasn't read by its art in time: read its name (Scanner.read_by_name).
        The scanner takes no looks meanwhile, so nothing un-reads it before it is saved.
        Seen 2026-12-15: foils and extended-art cards lay clear in the picture, name and
        all, and went to the unread bin."""
        ask = getattr(self.scanner, "read_by_name", None)
        if ask is None or self.stop_asked or not getattr(config, "SORT_READ_NAMES", True):
            return None
        started = time.monotonic()
        self._pause_looks(True)
        track = None
        tried = []
        try:
            try:
                track = ask(card.get("fed_at", 0.0), tried)
            except TypeError:
                track = ask(card.get("fed_at", 0.0))
        except Exception:
            log.exception("Reading a card by its name failed")
        if tried:
            card["name_tried"] = tried[:12]     # what was read on the way, for the run's record
        if track is None:
            self._pause_looks(False)
        else:
            card["by_name"] = True
        card["seconds_reading"] = round(card.get("seconds_reading", 0) + time.monotonic() - started, 1)
        return track

    def _other_set(self, shown) -> bool:
        ask = getattr(self.scanner, "other_set", None)
        try:
            return bool(callable(ask) and ask(shown))
        except Exception:
            return False

    def _others_tray(self, fallback: int) -> int:
        """The tray for cards of sets the pile isn't said to hold: the bin picked for them
        on the Scan page when this machine has it, else the unread bin."""
        picked = getattr(self.scanner, "sets_bin", None)
        bins = self._bins() or sort_rules.trays()
        return int(picked) if isinstance(picked, int) and picked in bins else int(fallback)

    def _details(self, card: dict, track):
        """Before a read card is saved: is it foil, and which printing does its small print
        name (Scanner.card_details)? Nic, 2026-12-15: foils were saved and priced as regular
        cards, and a card was saved as its prerelease promo."""
        self._extra = {}
        ask = getattr(self.scanner, "card_details", None)
        if ask is None or track is None or track.status != "locked" or not getattr(config, "SORT_CARD_DETAILS", True):
            return
        try:
            found = ask(track)
        except Exception:
            log.exception("Looking at a card's small print and shine failed")
            return
        # A printing that only comes one way is that, whatever the shine looked like (2026-12-29:
        # five precon lands never made in foil were saved as foils).
        # Only a printing that is sure: named by its small print, or all its look-alikes agree.
        shown = found.card or track.card
        says = getattr(self.scanner, "printing_says", None)
        known = says(shown, track, named=found.card is not None) if says is not None and shown is not None else None
        if known is not None:
            found.foil = known
        if found.foil is not None:
            self._extra["foil"] = card["foil"] = bool(found.foil)
        if found.card is not None:
            self._extra["printing"] = found.card
        if found.line:
            card["small_print"] = found.line

    def _foil(self, shown, track, extra: dict) -> bool:
        """Foil or not, the way the save will say it (Scanner.finish): the price asked for
        and the bin picked are then for the copy that is saved."""
        foil = bool(self.scanner.foil or extra.get("foil"))
        finish = getattr(self.scanner, "finish", None)
        return bool(finish(shown, foil, track)) if finish is not None else foil

    def _price_first(self, card: dict, track):
        """Before a read card is priced and its bin picked: is a current store price at hand
        for this printing? On the sorter's Pi that is the site's price (server_prices.py);
        for a card nobody has one for, the stores are asked now, a few seconds at most
        (price_now.py). Nic, 2026-12-29: "it needs to be 100% accurate at all times", and
        the sorter still picked bins by its own estimates, not by the store prices the site
        shows. Not under the scanner's lock: the camera goes on while the stores answer."""
        if track is None:
            return
        with self.scanner.lock:
            shown = track.card
            if track.status != "locked" or shown is None:
                return
            extra = getattr(self, "_extra", None) or {}     # the same printing and finish _finish goes by
            if extra.get("printing") is not None and not track.saved:
                shown = extra["printing"]
            foil = self._foil(shown, track, extra)
        asker = getattr(self, "_asker", None)
        if asker is None:
            asker = self._asker = price_now.PriceNow(self.scanner)
        try:
            how = asker.ensure(shown, foil)
        except Exception:
            log.exception("Asking for a card's store price failed")
            return
        if how:
            card["price_check"] = how       # the run's record says where its price came from

    def _traded(self, shown, foil, track, rules) -> bool:
        """Whether a rule pulls this card out for an accepted trade. It is in the other
        member's collection since they accepted, so it isn't saved into this one again."""
        if (track.saved or not getattr(self, "save", True) or getattr(self.scanner, "proxy", False)
                or self._other_set(shown) or not sort_rules.uses(rules, "trade")
                or sort_rules.wanted_for(shown, rules, self.taken)):
            return False
        live = getattr(self.scanner, "live", None)
        price = card_price(shown, foil, getattr(self.scanner, "vault", None), live)[0]
        key = sort_rules.name_key(shown.name)
        copy = self.owned.get(key, 0) + self.seen.get(key, 0) + 1
        ask = sort_rules.Ask(shown, foil, price, copy, live, rules.get("finds"), False, self.found, self.filled)
        n = sort_rules.rule_for(shown, foil, price, rules, copy, live, False, self.found, self.filled)
        return bool(n) and any(c["f"] == "trade" and not c["not"] and sort_rules.fits({"conds": [c]}, ask)
                               for c in rules["rules"][n - 1]["conds"])

    def _finish(self, card: dict, track, rules, fallback) -> int:
        """Save a recognized card and pick its bin; anything else goes to the fallback bin."""
        if track is None:
            card.update({"status": card.get("status") if card.get("status") in ("unsure", "unknown") else "unknown",
                         "bin": fallback, "bin_label": rules["names"][str(fallback)]})
            return fallback
        with self.scanner.lock:
            shown = track.card
            if track.status == "locked" and shown is not None:
                # the printing its small print names, and whether it is foil (_details);
                # the Scan page's Foil switch says so for every card when it is on
                extra = getattr(self, "_extra", None) or {}
                if extra.get("printing") is not None and not track.saved:
                    shown = track.card = extra["printing"]
                foil = self._foil(shown, track, extra)
                traded = self._traded(shown, foil, track, rules)
                if not getattr(self, "save", True) or traded:
                    # sorted again, not saved again: only its price is needed, for the rules
                    saved = {"price": card_price(shown, foil, getattr(self.scanner, "vault", None),
                                                 getattr(self.scanner, "live", None))[0],
                             "proxy": bool(getattr(self.scanner, "proxy", False))}
                    card["resort"] = True
                    if traded:
                        card["traded"] = True
                else:
                    if not track.saved:
                        self.scanner._save(shown, foil, track, auto=True)
                    saved = self.scanner.session[-1] if self.scanner.session else {}
                    if saved.get("track") != track.id:
                        saved = {}
                # A proxy (the scanner's Proxy switch) is worth nothing and never a wanted card
                proxy = bool(saved.get("proxy"))
                # this run's rules (and wanted copies left), not the bin the scan was saved with
                wanted = None if proxy else sort_rules.wanted_for(shown, rules, self.taken)
                live, owned = getattr(self.scanner, "live", None), not getattr(self, "save", True)
                key = sort_rules.name_key(shown.name)
                self.seen[key] = self.seen.get(key, 0) + 1
                copy = self.owned.get(key, 0) + self.seen[key]
                price = 0.0 if proxy else saved.get("price")
                mine = {**rules, "wanted": {}, "finds": {}} if proxy else rules
                bin_no, label = sort_rules.pick(shown, foil, price, mine, self.taken, copy,
                                                live, owned, self.found, self.filled)
                hit = (sort_rules.rule_for(shown, foil, price, mine, copy, live, owned, self.found, self.filled)
                       if mine.get("rules") else None)
                if not wanted and not self._other_set(shown) and sort_rules.fills(rules):
                    ask = sort_rules.Ask(shown, foil, price, copy, live, mine.get("finds"), owned, self.found, self.filled)
                    with self.lock:         # (the page may start a deck's count again meanwhile)
                        deck = deck_fill.note(mine, hit, ask, self.filled)
                    if deck:
                        card["fills"] = deck
                        deck_fill.save(self.filled)
                # What it could do for one of the decks, whatever bin it goes to: the page says so
                find = None
                if not proxy:
                    ask = sort_rules.Ask(shown, foil, price, copy, live, rules.get("finds") or {}, owned, self.found, self.filled)
                    hit = None if wanted or self._other_set(shown) else hit
                    find = sort_rules.said_find(rules, hit, ask)
                if find:
                    deck_finds.note(self.found, shown, find)
                    card["find"], card["find_kind"] = find["text"], find["kind"]
                    card["find_decks"] = find["decks"]      # (kept on those decks' lists: deck_found.py)
                if foil:
                    card["foil"] = True
                if wanted:
                    self.taken[wanted] = self.taken.get(wanted, 0) + 1
                    card["wanted"] = True
                real = self.real_bin(bin_no, self._bins())
                if real != bin_no and not wanted:       # bin 0 → the tray for unread cards
                    real = self.unread_tray({**rules, "fallback": real})
                if not wanted and self._other_set(shown):
                    # Not one of the sets this pile was said to hold (pile.py): read and
                    # saved like any card, and dropped where those go, out of the pile's bins.
                    card["other_set"] = True
                    real, bin_no = self._others_tray(fallback), None
                # (its id and finish too: a run that doesn't save can be added later, run_add.py)
                card.update({"status": "saved", "name": shown.name, "set": shown.set_code, "id": shown.id,
                             "at": round(time.time()),      # when: the Scanner page's session list shows it
                             "number": shown.collector_number, "price": saved.get("price"),
                             "bin": real,
                             "bin_label": label if real == bin_no else rules["names"].get(str(real), f"Bin {real}")})
                # The saved row says which bin the card really dropped into (the Places page
                # asks "which box did bin 2 go into"): the scan was saved with the bin of the
                # saved rules, and this run's rules, a wanted list or bin 0 can mean another.
                if saved.get("scanned_at") and saved.get("_csv") and card["bin_label"] != saved.get("bin_label"):
                    try:
                        set_bin(saved["_csv"], shown.id, saved["scanned_at"], card["bin_label"])
                    except OSError:
                        log.warning("Couldn't note the bin of %s", shown.name)
                return real
            card.update({"status": "unsure" if shown is not None else "unknown",
                         "name": shown.name if shown is not None else None,
                         "bin": fallback, "bin_label": rules["names"][str(fallback)]})
            return fallback


def _sort_only_file():
    return config.DATA_DIR / "sort_only.json"


def sort_only() -> bool:
    """Sort only: runs read the cards and drop them into their bins without saving them
    (they are in the collection already). Kept until it is switched off again (Nic,
    2026-12-17: he sorts cards that are saved and in his decks, and had to tick it for
    every run, on one page only)."""
    try:
        return json.loads(_sort_only_file().read_text()).get("on") is True
    except (OSError, ValueError, AttributeError):
        return False


def set_sort_only(on: bool) -> bool:
    config.DATA_DIR.mkdir(exist_ok=True)
    _sort_only_file().write_text(json.dumps({"on": bool(on)}))
    return bool(on)


def add_sort_run_routes(app, watcher, scanner, machine, sensors=None):
    """POST/GET /api/machine/sort and POST /api/machine/sort/stop. On the server (no
    hardware) the calls go to the Pi, which has the motor, the camera and a scanner.
    `sensors`: the bin sensors, shared with the health page (a GPIO pin opens only once)."""
    run = None if watcher is None else SortRun(watcher, scanner, machine, sensors)

    def answer(action, timeout_error=503):
        try:
            return jsonify(action())
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        except RuntimeError as e:
            return jsonify(error=str(e)), timeout_error

    @app.post("/api/machine/sort")
    def sort_start():
        body = request.get_json(silent=True) or {}
        # sort only, until it is switched off again. On the sorter itself it also wins over
        # a server that asks to save (one that doesn't know the choice yet)
        # Proxies are the exception: with the Proxy switch on the cards aren't the ones
        # in the collection, so they are saved (as proxies) even while sort only is on.
        proxies = body.get("proxy") if isinstance(body.get("proxy"), bool) else bool(getattr(scanner, "proxy", False))
        if sort_only() and not proxies and (run is not None or "save" not in body):
            body = body | {"save": False}
        elif sort_only() and proxies and run is not None and body.get("save") is False and "pass" not in body:
            body = body | {"save": True}    # a server that only passed sort only on
        if run is None:
            # the Pi sorts by the rules (and wanted list) on this server's Bins page
            # with the decks, wishlist and copies of the account the machine scans into
            # (machine_account.py) written in: the Pi has its own. The Pi is told that
            # account too, so the cards it saves are filed under it here.
            who = machine_account.for_machine(accounts.current())
            try:
                step_rules, save = passes.from_start(body, machine)   # one step of sorting in passes
            except ValueError as e:
                return jsonify(error=str(e)), 400
            rules = sort_rules.resolve(step_rules or sort_rules.machine_rules(), accounts.collection_csv(who))
            later = passes.later_step(body)
            body = {k: v for k, v in body.items() if k != "pass"} | {"save": save} | ({"saved_before": True} if later else {})
            # the Proxy and Foil switches of the Scan page here, unless the page sent its own
            for key in ("proxy", "foil"):
                if not isinstance(body.get(key), bool):
                    body[key] = bool(getattr(scanner, key, False))
            # ...and the sets chosen for the pile there, with the bin for other sets' cards
            if pile.clean_sets(body.get("sets")) is None or "sets" not in body:
                body["sets"] = list(getattr(scanner, "sets", None) or ())
                body["sets_bin"] = getattr(scanner, "sets_bin", None)

            def start_on_the_pi():
                out = machine.sort_start({**body, "rules": rules, "account": machine_account.header_value()}
                                         | ({} if step_rules else {"follow": True}))
                # Phones that asked for it hear how the run goes (push.py); people's devices
                # are kept here on the server, so the server follows the Pi's run.
                push.watch_run(machine.sort_status)
                return out
            return answer(start_on_the_pi)
        if "account" in body:   # started from the server: whose account its cards are for
            machine_account.heard(body.get("account"))

        try:
            step_rules, save = passes.from_start(body, machine)
        except ValueError as e:
            return jsonify(error=str(e)), 400

        def start_here():
            switches = {k: body[k] for k in ("proxy", "foil") if isinstance(body.get(k), bool)}
            if pile.clean_sets(body.get("sets")) is not None and "sets" in body:
                switches |= {"sets": body["sets"], "sets_bin": body.get("sets_bin")}
            # the server's Bins rules (not one step of passes): a save there reaches this run
            follow = {"follow": True} if body.get("follow") is True and isinstance(body.get("rules"), dict) else {}
            out = run.start(body.get("speed"), body.get("max_cards"), body.get("rules") or step_rules, save, switches,
                            body.get("saved_before") is True or passes.later_step(body), **follow)
            if "account" not in body:   # (a run the server started is followed from there)
                push.watch_run(run.status)
            return out
        return answer(start_here, 409)

    @app.get("/api/machine/sort/fill")
    def sort_fill_get():
        """{"filled": {deck id: {name key: copies}}}: what the decks being filled got."""
        return answer(lambda: {"filled": machine.sort_fill() if run is None else run.fill_count()})

    @app.post("/api/machine/sort/fill")
    def sort_fill_set():
        """{"deck": id, "cards": {name key: copies}}: count that deck from there ({} = again
        from nothing)."""
        body = request.get_json(silent=True) or {}
        if not str(body.get("deck") or "") or not isinstance(body.get("cards"), dict):
            return jsonify(error="Send the deck and its cards"), 400
        deck, cards = str(body["deck"])[:60], body["cards"]
        return answer(lambda: {"filled": machine.sort_fill(deck, cards) if run is None else run.fill_count(deck, cards)})

    @app.get("/api/machine/sort/only")
    def sort_only_get():
        return jsonify(sort_only=sort_only())

    @app.post("/api/machine/sort/only")
    def sort_only_set():
        """{"on": true}: sort runs don't save their cards, until {"on": false}."""
        body = request.get_json(silent=True) or {}
        if not isinstance(body.get("on"), bool):
            return jsonify(error='"on" must be true or false'), 400
        on = set_sort_only(body["on"])
        if run is not None:
            run.follow_sort_only(on)     # a run that is going follows it from its next card on
        tell = getattr(machine, "set_sort_only", None) if run is None else None
        if tell is not None:    # the sorter's own pages show and use the same choice
            try:
                tell(on)
            except Exception as e:
                log.warning("Telling the sorter's Pi about sort only failed: %s", e)
        return jsonify(sort_only=on)

    if run is not None:
        pi_sync.rules_heard["run"] = run.follow_decks

    @app.post("/api/machine/sort/rules")
    def sort_follow_rules():
        """On the Pi: the server's Bins page was saved, {"rules": ...}; a run it started
        sorts by them from the next card. Answers {"following": bool}."""
        if run is None:
            return jsonify(error="Only the sorter's Pi answers this."), 404
        body = request.get_json(silent=True) or {}
        if not isinstance(body.get("rules"), dict):
            return jsonify(error="No rules were sent"), 400
        try:
            took = run.follow_rules(body["rules"], "sent")
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(following=took)

    @sort_rules.on_saved
    def bins_saved():
        """The sorter's bins were saved on the Bins page: a run that is going follows them."""
        if run is not None:
            return "following" if run.follow_rules(sort_rules.machine_rules(), "own") else None
        tell = getattr(machine, "sort_rules", None)
        if tell is None:
            return None
        pi_sync.poke()      # and the Pi keeps them for runs started on its own page
        try:
            if not (machine.sort_status() or {}).get("running"):
                return None
            who = machine_account.for_machine(accounts.current())
            rules = sort_rules.resolve(sort_rules.machine_rules(), accounts.collection_csv(who))
            return "following" if (tell(rules) or {}).get("following") else "kept"
        except Exception as e:
            log.warning("Telling the sort run about the new Bins rules failed: %s", e)
            return "kept"

    @app.get("/api/machine/sort")
    def sort_status():
        return answer(machine.sort_status if run is None else run.status)

    @app.post("/api/machine/sort/stop")
    def sort_stop():
        return answer(machine.sort_stop if run is None else run.stop)

    @app.get("/api/machine/sort/picture/<int:n>")
    def sort_picture(n):
        """What the camera saw of card `n` of the run, kept because it couldn't be read."""
        jpeg = machine.sort_picture(n) if run is None else run.picture(n)
        if not jpeg:
            return jsonify(error="No picture was kept for that card"), 404
        return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/machine/sort/runs")
    def sort_runs():
        """The sort runs kept on the sorter (run_log.py), newest first."""
        if run is not None and not run.state.get("running"):
            run.recorded.wait(RECORD_WAIT)       # a run that just ended is listed whole
        return answer(lambda: {"runs": machine.sort_runs() if run is None else run_log.runs()})

    @app.get("/api/machine/sort/runs/<run_id>")
    def sort_run_record(run_id):
        if run is not None and run.state.get("id") == run_id and not run.state.get("running"):
            run.recorded.wait(RECORD_WAIT)       # just ended: its last cards are still being written
        found = machine.sort_run_record(run_id) if run is None else run_log.read(run_id)
        return jsonify(found) if found else (jsonify(error="No such run is kept"), 404)

    @app.get("/api/machine/sort/runs/<run_id>/<name>")
    def sort_run_picture(run_id, name):
        jpeg = machine.sort_run_picture(run_id, name) if run is None else run_log.picture(run_id, name)
        if not jpeg:
            return jsonify(error="No such picture is kept"), 404
        return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/machine/sort/runs/<run_id>/add")
    def sort_run_add(run_id):
        """Add the cards of a kept run that sorted without saving to the collection
        (run_add.py): all of them, or {"cards": [their numbers]}. {"leave": true}: leave
        them out, so the pages stop asking (they can still be added later)."""
        body = request.get_json(silent=True) or {}
        if run is None:
            def on_the_pi():
                out = machine.sort_run_add(run_id, body | {"account": machine_account.header_value()})
                pi_sync.poke()      # the cards it added come over now, not at the next turn
                return out
            return answer(on_the_pi)
        if "account" in body:   # asked through the server: whose account its cards are for
            machine_account.heard(body.get("account"))
        only = body.get("cards")
        if only is not None and not (isinstance(only, list)
                                     and all(isinstance(n, int) and not isinstance(n, bool) for n in only)):
            return jsonify(error="cards must be a list of card numbers, like [1, 2, 5]"), 400
        with run.lock:
            this = run.state.get("id") == run_id
            going = this and bool(run.state.get("running"))
        if going:
            return jsonify(error="That run is still going. Stop it or wait until it ends, then add its cards."), 409
        # It has only just ended: its last cards are still being written to its record. Adding
        # from the half-written one would miss them, and lose the note of what was added.
        if this and not run.recorded.wait(RECORD_WAIT):
            return jsonify(error="That run's record is still being written. Try again in a moment."), 409
        try:
            if body.get("leave") is True:
                run_add.leave(run_id)
                out = {"added": 0, "numbers": [], "left": True}
            else:
                out = run_add.add(run_id, scanner, only)
        except LookupError as e:
            return jsonify(error=str(e)), 404
        except OSError:
            log.exception("Couldn't add the cards of run %s", run_id)
            return jsonify(error="Couldn't write to the collection file. Nothing was added."), 500
        with run.lock:          # the run still shown on the pages knows too
            if run.state.get("id") == run_id:
                done = set(out["numbers"])
                for c in run.state.get("cards") or []:
                    if c.get("n") in done:
                        c["added"] = out.get("at")
                if out.get("left"):
                    run.state["left"] = True
                elif out["added"]:
                    run.state.pop("left", None)
        return jsonify(out | {"run": run_add.review(run_log.read(run_id) or {})})

    @app.post("/api/machine/sort/runs/<run_id>/recheck")
    def sort_run_recheck(run_id):
        """Read a kept run's unread cards again from their pictures (run_recheck.py), with
        the recognizer as it is now. Nothing is saved: the page shows what each card reads as."""
        from . import run_recheck
        record = machine.sort_run_record(run_id) if run is None else run_log.read(run_id)
        if not record:
            return jsonify(error="No such run is kept"), 404

        def picture(name):
            return machine.sort_run_picture(run_id, name) if run is None else run_log.picture(run_id, name)
        try:
            return jsonify(run_recheck.recheck(record, picture, scanner))
        except Exception:
            log.exception("Reading run %s again failed", run_id)
            return jsonify(error="Couldn't read that run's pictures again"), 500

    @app.post("/api/machine/sort/runs/<run_id>/sold")
    def sort_run_sold(run_id):
        """Scan-out (sold.py): one copy of each card the run read comes off the collection of
        whoever presses it, into Recently deleted. Once per run."""
        if run is not None and run.state.get("id") == run_id and run.state.get("running"):
            return jsonify(error="That run is still going. Stop it or wait until it ends."), 409
        record = machine.sort_run_record(run_id) if run is None else run_log.read(run_id)
        if not record:
            return jsonify(error="No such run is kept"), 404
        cards = sold.read_cards(record, scanner.matcher)
        if not cards:
            return jsonify(error="That run didn't read any cards"), 400
        try:
            with scanner.lock:
                out = sold.take_off(accounts.collection_csv(), run_id, cards)
        except ValueError as e:
            return jsonify(error=str(e)), 409
        return jsonify(out)

    @app.post("/api/machine/sort/decide")
    def sort_decide():
        """For a card waiting on the bed: {"action": "retry" | "fallback" | "stop"}, or
        {"action": "name", "name": "..."}: the card's name, typed by hand."""
        body = request.get_json(silent=True) or {}
        action, name = body.get("action"), body.get("name")
        if run is None:
            return answer(lambda: machine.sort_decide(action, name))
        return answer(lambda: run.decide(action, name))

    return run
