"""The pusher's camera check: is the Mault pusher really where it was sent?

The pusher is a cheap hobby servo on a printed linkage and weak 5 V power. After a push it
can come back 5-10 degrees off its centre, and the horn can slip a tooth. The camera over
module 1 can see that: the module's top plate has two slots, one pusher finger shows through
each, and each finger has a green Sharpie dot on it (about 5 mm; it photographs as dark teal
on the grey plastic). When the pusher turns, each dot slides along its slot.

Nothing about WHERE the dots are in the picture is written down anywhere as a number. The
camera gets bumped, and it gets swapped (the Brio webcam today, the Pi camera next). So
"Camera calibrate" on the Calibrate page sweeps the pusher slowly, takes a picture at each
step, and keeps what it saw: the green spots that moved with the pusher, and where each one
was at each angle (the "reference"). After that one picture is enough to say how many
degrees the pusher stands from its centre. A green dot that does NOT move (one drawn on the
plate between the slots) is kept too: it tells a bumped camera from a slipped pusher. Without
one the check only watches and reports; it nudges nothing, because a camera knocked along
the slots looks exactly like a pusher that turned.

Everything here is plain picture work and arithmetic: no servos, no camera, no files, so it
can be tried on made-up pictures (tests/test_pusher_check.py). machine.py does the moving
and the saving (Machine.camera_calibrate, Machine.check_pusher). (Nic, 2026-11-30)
"""

import base64
import itertools
import math

import cv2
import numpy as np

from . import config


# --- finding green dots in a picture ----------------------------------------------------

def green(bgr) -> np.ndarray:
    """A mask of the picture: 255 where the colour is the dots' green (config.PUSHCAM_HUE,
    with enough colour and light to not be grey plastic or the dark slot), else 0."""
    if bgr.ndim != 3:        # a grey picture has no green in it
        return np.zeros(bgr.shape[:2], np.uint8)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    lo = (round(config.PUSHCAM_HUE[0] * 180), round(config.PUSHCAM_MIN_SAT * 255), round(config.PUSHCAM_MIN_VAL * 255))
    hi = (round(config.PUSHCAM_HUE[1] * 180), 255, 255)
    return cv2.inRange(hsv, lo, hi)


def blobs(bgr, box=None, lo=6, hi=float("inf")) -> list[tuple[float, float, float]]:
    """The green spots in the picture (or only inside `box`, (x0, y0, x1, y1) in pixels) that
    could be a dot: between `lo` and `hi` pixels big and roundish, so a green card's edge or a
    long reflection doesn't count. Each is (x, y, area), the middle in whole-picture pixels,
    sorted top to bottom."""
    h, w = bgr.shape[:2]
    x0, y0 = 0, 0
    if box is not None:
        x0, y0 = max(0, int(math.floor(box[0]))), max(0, int(math.floor(box[1])))
        x1, y1 = min(w, int(math.ceil(box[2]))), min(h, int(math.ceil(box[3])))
        if x1 <= x0 or y1 <= y0:
            return []
        bgr = bgr[y0:y1, x0:x1]
    count, _, stats, middles = cv2.connectedComponentsWithStats(green(bgr), 8)
    out = []
    for i in range(1, count):
        bw, bh, area = (int(stats[i, k]) for k in (cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT, cv2.CC_STAT_AREA))
        if not lo <= area <= hi:
            continue
        if not 0.4 <= bw / bh <= 2.5 or area < 0.4 * bw * bh:
            continue
        out.append((float(middles[i][0]) + x0, float(middles[i][1]) + y0, float(area)))
    return sorted(out, key=lambda b: (b[1], b[0]))


def dot_width(area) -> float:
    """How wide a round dot of this many pixels is."""
    return 2.0 * math.sqrt(max(0.0, float(area)) / math.pi)


# --- Camera calibrate: learning where the dots go -----------------------------------------

def sweep_angles(lo, centre, hi, step) -> list[float]:
    """The angles Camera calibrate stops at, going up: the saved left/right ends and the saved
    centre exactly as they are (the check is about the centre, so there must be a picture AT
    it), and every `step` degrees either side of the centre in between. A stop closer than
    half a step to an end is left out: two pictures almost on top of each other teach nothing.
    A narrow sweep takes smaller steps, so there are at least five pictures."""
    lo, centre, hi, step = float(lo), float(centre), float(hi), float(step)
    while True:
        out = {lo, centre, hi}
        k = 1
        while centre - k * step > lo or centre + k * step < hi:
            for a in (centre - k * step, centre + k * step):
                if lo + step / 2 < a < hi - step / 2:
                    out.add(round(a, 1))
            k += 1
        if len(out) >= 5 or step <= 1:
            return sorted(out)
        step = max(1.0, step / 2)


def _median(values) -> float:
    return float(np.median(np.asarray(list(values), dtype=float)))


def _length(points) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def _middle(points) -> tuple[float, float]:
    return (float(np.mean([p[0] for p in points])), float(np.mean([p[1] for p in points])))


def _track(seen, angles) -> tuple[list, list]:
    """A dot's track from where it was seen: `seen` is {angle: {going: [(x, y)]}}, going +1
    for a stop reached going up the angles and -1 for one reached coming down. Returns one
    point per angle, and the (up minus down) steps at the angles that were visited both ways.

    A linkage with play stands a little short of every angle it is sent to, on the side it
    came from. Where an angle was visited both ways the two cancel: the point is half way
    between them. The two ends of the sweep are only ever reached one way (the pusher can't
    go past its saved left and right to come back at them), so their points sit half the play
    inside the track. They are moved out by half the step seen at the nearest angle that
    was visited both ways. Left as they were, a pusher with 6-8 degrees of play had its end
    points on top of their neighbours and its dots thrown away. (Nic, 2026-11-30)"""
    points, lag = {}, {}
    for a in angles:
        up, down = seen[a].get(1), seen[a].get(-1)
        if up and down:
            u, d = _middle(up), _middle(down)
            points[a] = ((u[0] + d[0]) / 2, (u[1] + d[1]) / 2)
            lag[a] = (u[0] - d[0], u[1] - d[1])
        else:
            points[a] = _middle([p for ps in seen[a].values() for p in ps])
    for a in angles:
        one = 0 if a in lag else 1 if seen[a].get(1) else -1 if seen[a].get(-1) else 0
        if one and lag:
            lx, ly = lag[min(lag, key=lambda b: abs(b - a))]
            points[a] = (points[a][0] - one * lx / 2, points[a][1] - one * ly / 2)
    return [points[a] for a in angles], list(lag.values())


def _run(angles, seen) -> list:
    """The longest unbroken stretch of the sweep's angles that a dot was seen at (a dot
    missed in one picture in the middle of its stretch splits it: the longer piece is kept)."""
    best, now = [], []
    for a in angles:
        now = now + [a] if a in seen else []
        if len(now) > len(best):
            best = now
    return best


def dot_angles(ref, dot) -> list:
    """The angles this dot was learned at: the whole sweep, or the part of it where the dot
    shows through its slot."""
    return dot.get("angles") or ref["angles"]


def _point(ref, dot, angle):
    """Where this dot was learned at that angle, or None where it didn't show."""
    mine = dot_angles(ref, dot)
    return dot["xy"][mine.index(angle)] if angle in mine else None


def part_way(ref, dot) -> bool:
    """Does this dot only show for part of the sweep (so it is no surprise when it's missing)?"""
    return dot_angles(ref, dot) != ref["angles"]


def learn(shots, centre) -> dict:
    """Work out the reference from Camera calibrate's pictures. `shots` is [(angle sent,
    picture or None)] in the order taken, starting from the centre: down to the low end, the
    sweep up, then back down.

    A dot is a green spot that is in nearly every picture and slides steadily one way as the
    angle goes up. A green spot that jumps about isn't one (a reflection), and one that stays
    put is kept apart as a "fixed" dot (the dot on the plate) if it is dot-sized and near the
    others. Going up and coming back down the same angle doesn't land the dot on quite the
    same spot (play in the linkage): the difference is the "slack", in degrees, and the
    check never tries to correct less than that. The track is the middle of the two (_track).

    Returns {"ok", "message", "ref" (only when ok), "table", "dots", "fixed", "slack",
    "pixels_per_degree", "seen"}. Nothing is saved here."""
    out = {"ok": False, "message": "", "table": [], "dots": 0, "fixed": 0, "slack": 0.0,
           "pixels_per_degree": 0.0, "seen": []}
    going, was = [], float(centre)     # per picture: +1 reached going up the angles, -1 coming down
    for a, _ in shots:
        going.append(0 if float(a) == was else 1 if float(a) > was else -1)
        was = float(a)
    going = [g for g, (_, pic) in zip(going, shots) if pic is not None]
    shots = [(float(a), pic) for a, pic in shots if pic is not None]
    if not shots:
        return out | {"message": "No picture from the camera."}
    if len({pic.shape[:2] for _, pic in shots}) > 1:
        return out | {"message": "The picture changed size during the sweep: try again."}
    h, w = shots[0][1].shape[:2]
    n = w * h
    lo, hi = max(6.0, config.PUSHCAM_DOT_SHARE[0] * n), config.PUSHCAM_DOT_SHARE[1] * n
    found = [blobs(pic, None, lo, hi) for _, pic in shots]
    at_centre = next((i for i, (a, _) in enumerate(shots) if a == float(centre)), 0)
    out["seen"] = [[round(x, 1), round(y, 1), area] for x, y, area in found[at_centre]]
    if any(len(f) > 200 for f in found):
        return out | {"message": "Too much green in the picture to pick out the dots. "
                                 "Is a green card or a green light in view?"}

    # Follow each green spot of the first picture through the rest: in every later picture
    # it is the nearest spot of about its size, not too far from where it was last seen.
    chains = [[(0, x, y, area)] for x, y, area in found[0]]
    for i in range(1, len(shots)):
        pairs = []
        for c, chain in enumerate(chains):
            _, cx, cy, _ = chain[-1]
            area = _median(p[3] for p in chain)
            reach = 6 * dot_width(area)
            for b, (x, y, a) in enumerate(found[i]):
                d = math.hypot(x - cx, y - cy)
                if d <= reach and 0.4 * area <= a <= 2.5 * area:
                    pairs.append((d, c, b))
        took, taken = set(), set()
        for d, c, b in sorted(pairs):     # the closest pairs first, each spot to one chain
            if c in took or b in taken:
                continue
            took.add(c)
            taken.add(b)
            chains[c].append((i, *found[i][b]))
        # A spot no chain took starts one of its own: a finger's dot comes into its slot only
        # part way through the sweep (on Nic's module each one shows for about half of it).
        chains += [[(i, *spot)] for b, spot in enumerate(found[i]) if b not in taken]

    angles = sorted({a for a, _ in shots})
    moving, still, short, part_way = [], [], [], False
    for chain in chains:
        area = _median(p[3] for p in chain)
        # Half under the plate at the end of its slot a dot is smaller and its middle is off:
        # those pictures are left out of the dot's track.
        chain = [p for p in chain if p[3] >= config.PUSHCAM_EDGE_SHARE * area]
        if len({shots[p[0]][0] for p in chain}) < config.PUSHCAM_MIN_ANGLES:
            continue
        xs, ys = [p[1] for p in chain], [p[2] for p in chain]
        area = _median(p[3] for p in chain)
        travel, width = math.hypot(max(xs) - min(xs), max(ys) - min(ys)), dot_width(area)
        if travel <= 0.5 * width:
            if len(chain) < 0.8 * len(shots):
                continue
            still.append({"area": area, "xy": [_median(xs), _median(ys)], "seen": len(chain)})
            continue
        if travel < 4 * width:
            # Neither still nor sliding far enough to measure with. If it did go somewhere
            # (not just a flicker on the spot) it is most likely a pusher dot on a short stroke.
            low, high = min(chain, key=lambda p: shots[p[0]][0]), max(chain, key=lambda p: shots[p[0]][0])
            if math.hypot(high[1] - low[1], high[2] - low[2]) >= 0.5 * travel:
                short.append(travel)
            continue
        seen = {}
        for i, x, y, _ in chain:
            seen.setdefault(shots[i][0], {}).setdefault(going[i], []).append((x, y))
        if len(angles) < 5:
            continue
        mine = _run(angles, seen)      # the angles it was seen at, one unbroken stretch of the sweep
        if len(mine) < config.PUSHCAM_MIN_ANGLES:
            continue
        points, lag = _track(seen, mine)
        whole = (points[-1][0] - points[0][0], points[-1][1] - points[0][1])
        if any((b[0] - a[0]) * whole[0] + (b[1] - a[1]) * whole[1] <= 0 for a, b in zip(points, points[1:])):
            continue       # it went back on itself: not a dot riding on the pusher
        length = _length(points)
        per_degree = length / (mine[-1] - mine[0])
        if length < 4 * width:
            short.append(length)
            continue
        slack = float(np.mean([math.hypot(*v) for v in lag])) / per_degree if lag else 0.0
        part_way |= mine != angles
        moving.append({"area": area, "points": points, "angles": mine, "length": length,
                       "per_degree": per_degree, "slack": slack})
    if not moving and short:
        return out | {"message": f"The green dots only moved about {max(short):.0f} pixels over the sweep: too little "
                                 "for the camera to measure with. Save the pusher's left and right further apart "
                                 "(step 2), or bring the camera closer."}
    if not moving:
        return out | {"message": "No green dot moved with the pusher. Is module 1 empty, the light on, "
                                 "and a green dot on each pusher finger?"}
    moving = sorted(moving, key=lambda m: -m["length"])[:4]
    moving.sort(key=lambda m: track_at(m["points"], m["angles"], centre)[::-1])     # top to bottom, then left to right
    if not any(m["angles"][0] <= centre <= m["angles"][-1] for m in moving):
        return out | {"message": "No green dot shows through its slot with the pusher at its centre, so the camera "
                                 "can't check it there. Draw each finger's dot where you can see it with the pusher "
                                 "at centre, then press Camera calibrate again."}

    # Dots that stay put: dot-sized, in nearly every picture, and near the module (a green
    # sticker at the far edge of the picture isn't part of it). Near means inside the box
    # around all the tracks, grown by half its longer side or a track and a half, whichever
    # is more: a dot on the plate between the two slots is always inside, however short the
    # dots' travel is. (Measured from the nearest track point it was dropped on a short
    # stroke, and the message then asked for the dot that was already there.)
    area = _median(m["area"] for m in moving)
    longest = max(m["length"] for m in moving)
    marks = [p for m in moving for p in m["points"]]
    x0, y0, x1, y1 = _box(marks, 0)
    x0, y0, x1, y1 = _box(marks, max(1.5 * longest, 0.5 * max(x1 - x0, y1 - y0)))
    fixed = []
    for s in still:
        if s["seen"] < 0.9 * len(shots) or not 0.4 * area <= s["area"] <= 2.5 * area:
            continue
        if x0 <= s["xy"][0] <= x1 and y0 <= s["xy"][1] <= y1:
            near = min(math.hypot(s["xy"][0] - p[0], s["xy"][1] - p[1]) for p in marks)
            fixed.append((near, s))
    fixed = [s for _, s in sorted(fixed, key=lambda f: f[0])[:2]]

    slack = float(np.mean([m["slack"] for m in moving]))
    per_degree = float(np.mean([m["per_degree"] for m in moving]))
    ref = {"size": [w, h], "swept": [angles[0], angles[-1]], "angles": angles,
           "dots": [{"area": round(m["area"], 1), "xy": [[round(x, 1), round(y, 1)] for x, y in m["points"]]}
                    | ({"angles": m["angles"]} if m["angles"] != angles else {}) for m in moving],
           "fixed": [{"area": round(s["area"], 1), "xy": [round(s["xy"][0], 1), round(s["xy"][1], 1)]} for s in fixed],
           "slack": round(slack, 2)}
    message = (f"Found {len(moving)} dot(s) that move with the pusher and {len(fixed)} that stay put. "
               f"1 degree of pusher is about {per_degree:.1f} pixels. Play in the linkage: {slack:.1f} degrees.")
    if not fixed:
        message += (" No dot that stays put: add a green dot on the plate between the slots, so the check "
                    "can tell a bumped camera from a slipped pusher. Until then it only watches: it says how "
                    "far off the pusher is, and nudges nothing.")
    if part_way:
        shown = ", ".join(f"dot {j} from {m['angles'][0]:g} to {m['angles'][-1]:g}" for j, m in enumerate(moving, 1))
        message += f" Each dot only shows for part of the swing ({shown} degrees): it is read where it shows."
        hidden = [a for a in angles if not any(m["angles"][0] <= a <= m["angles"][-1] for m in moving)]
        if hidden:
            where = f"At {hidden[0]:g}" if len(hidden) == 1 else f"Between {hidden[0]:g} and {hidden[-1]:g}"
            message += f" {where} degrees no dot shows: a pusher that stops there can't be read."
        step = float(config.PUSHCAM_SWEEP_STEP)
        if not any(m["angles"][0] + step <= centre <= m["angles"][-1] - step
                   or (m["angles"][0] == angles[0] and centre <= m["angles"][-1] - step)
                   or (m["angles"][-1] == angles[-1] and centre >= m["angles"][0] + step) for m in moving):
            message += (" The centre is right at the end of where a dot shows, so a pusher that comes back a "
                        "few degrees off there goes unread. Drawing the dots so one shows well inside its slot "
                        "with the pusher at centre makes the check work more often.")
    if len(moving) == 1:
        message += " Only one moving dot found: two are safer (is the other finger's dot rubbed off or hidden?)."
    return out | {"ok": True, "message": message, "ref": ref,
                  "table": [{"angle": a, "dots": [_point(ref, d, a) for d in ref["dots"]]} for a in angles],
                  "dots": len(moving), "fixed": len(fixed), "slack": ref["slack"],
                  "pixels_per_degree": round(per_degree, 2)}


def module_box(ref) -> list | None:
    """Module 1's top plate in the picture, as [x0, y0, x1, y1] shares of it: the box around
    the pusher dots' tracks (and the dot on the plate), grown by half its longer side. A card
    still lying on the module covers most of it. None without a reference."""
    if not ref or not ref.get("dots"):
        return None
    marks = [p for d in ref["dots"] for p in d["xy"]] + [d["xy"] for d in ref.get("fixed", [])]
    x0, y0, x1, y1 = _box(marks, 0)
    x0, y0, x1, y1 = _box(marks, max(0.5 * max(x1 - x0, y1 - y0), 4 * dot_width(ref["dots"][0]["area"])))
    w, h = ref["size"]
    box = [max(0.0, x0 / w), max(0.0, y0 / h), min(1.0, x1 / w), min(1.0, y1 / h)]
    return box if box[0] < box[2] and box[1] < box[3] else None


# --- from a dot's place in the picture to the pusher's angle ------------------------------

def on_track(points, angles, xy) -> tuple[float, float]:
    """The pusher angle a dot at `xy` stands for, and how many pixels the dot is OFF its
    track. The track is the reference points joined by straight lines (no curve is fitted:
    the points are 4 degrees apart, and the linkage isn't any tidy curve). Past either end
    the last stretch just carries on straight, so a pusher that is far off still reads as far
    off instead of as nothing."""
    best = None
    last = len(points) - 2
    for k in range(len(points) - 1):
        (ax, ay), (bx, by) = points[k], points[k + 1]
        dx, dy = bx - ax, by - ay
        dd = dx * dx + dy * dy
        if dd <= 0:
            continue
        t = ((xy[0] - ax) * dx + (xy[1] - ay) * dy) / dd
        if k > 0:
            t = max(0.0, t)
        if k < last:
            t = min(1.0, t)
        off = math.hypot(xy[0] - (ax + t * dx), xy[1] - (ay + t * dy))
        if best is None or off < best[1]:
            best = (angles[k] + t * (angles[k + 1] - angles[k]), off)
    if best is None:
        raise ValueError("The reference has no track")
    return best


def track_at(points, angles, angle) -> tuple[float, float]:
    """Where on its track a dot is when the pusher stands at `angle` (the ends, past them)."""
    if angle <= angles[0]:
        return (float(points[0][0]), float(points[0][1]))
    for k in range(len(angles) - 1):
        if angle <= angles[k + 1]:
            t = (angle - angles[k]) / (angles[k + 1] - angles[k])
            (ax, ay), (bx, by) = points[k], points[k + 1]
            return (ax + t * (bx - ax), ay + t * (by - ay))
    return (float(points[-1][0]), float(points[-1][1]))


def _box(points, pad):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _sizes(dot) -> tuple[float, float]:
    """How small and how big a green spot may be and still be this dot. The same two numbers
    everywhere a dot is looked for: with a wider band in one place than another, a dot that
    was "not found" by its track was found again "somewhere else" a moment later."""
    return 0.4 * dot["area"], 2.5 * dot["area"]


def _among(spot, spots) -> bool:
    """Is this green spot one of those? (The same spot found in two cuts of the picture can
    differ in the last decimal, so they are compared by place, not as numbers.)"""
    return any(math.hypot(spot[0] - s[0], spot[1] - s[1]) < 1.0 for s in spots)


def _elsewhere(spots, ref, centre) -> bool:
    """True when two green spots, each the size of its dot, stand as far apart, and the same
    way, as the two pusher dots do: the dots are in the picture, just not where they were
    learned, so it is the camera that moved. A card lying over the slots shows no such pair."""
    dots = [d for d in ref["dots"] if dot_angles(ref, d)[0] <= centre <= dot_angles(ref, d)[-1]]
    if len(dots) < 2:
        return False
    a = track_at(dots[0]["xy"], dot_angles(ref, dots[0]), centre)
    b = track_at(dots[1]["xy"], dot_angles(ref, dots[1]), centre)
    apart = (b[0] - a[0], b[1] - a[1])
    (lo0, hi0), (lo1, hi1) = _sizes(dots[0]), _sizes(dots[1])
    reach = 1.5 * dot_width((dots[0]["area"] + dots[1]["area"]) / 2)
    return any(math.hypot(q[0] - p[0] - apart[0], q[1] - p[1] - apart[1]) <= reach
               for p in spots if lo0 <= p[2] <= hi0 for q in spots if q is not p and lo1 <= q[2] <= hi1)


def measure(frame, ref, centre) -> dict:
    """One picture -> how far the pusher is from `centre` (its saved centre angle), using the
    reference. {"status", "error", "angle", "why", "found"}:
      ok      the dots were found on their tracks: "error" is degrees off centre (+ = towards
              the bigger angles), "angle" the angle the pusher really stands at
      unseen  the dots can't be read right now (no picture, a card over the slots, lights off,
              a dot rubbed away, the two dots disagreeing): "why" says which
      moved   the dots are there but not where Camera calibrate learned them: the camera moved

    The dot on the plate is looked at first. Somewhere else: the camera moved. Where it was
    to within a dot's width: that small shift is taken off the pusher dots before they are
    read, so a camera that gave a few pixels doesn't read as a pusher that turned.

    A pusher dot that isn't by its track is looked for on the track's line carried on past
    its end (up to config.PUSHCAM_FAR degrees): a pusher standing far out (jammed at the side,
    the horn slipped two teeth) is read as far out, and correct() then stops the run, instead
    of being taken for a moved camera and sorted on with.
    Never raises: a picture it can't make sense of is "unseen"."""
    out = {"status": "unseen", "error": None, "angle": None, "why": "", "found": []}
    try:
        if frame is None:
            return out | {"why": "no picture from the camera"}
        h, w = frame.shape[:2]
        if [w, h] != list(ref["size"]):
            return out | {"status": "moved", "why": f"the picture is {w}x{h} now, it was "
                                                    f"{ref['size'][0]}x{ref['size'][1]} at Camera calibrate"}
        if not ref["swept"][0] <= centre <= ref["swept"][1]:
            return out | {"status": "moved", "why": "the pusher's centre was saved outside what Camera calibrate swept"}
        dots, fixed = ref["dots"], ref.get("fixed", [])
        angles = [dot_angles(ref, d) for d in dots]
        partial = [part_way(ref, d) for d in dots]
        widths = [dot_width(d["area"]) for d in dots]
        off_most = [config.PUSHCAM_OFF_TRACK * width for width in widths]
        near = [blobs(frame, _box(d["xy"], 3 * width), *_sizes(d)) for d, width in zip(dots, widths)]

        # The dot on the plate. It is looked for a whole track's length around where it was (a
        # camera knocked along the slots carries it that far and still leaves the pusher dots
        # in their slots), leaving out the spots that ride a pusher track.
        riders = [b for j, d in enumerate(dots) for b in near[j] if on_track(d["xy"], angles[j], b[:2])[1] <= off_most[j]]
        reach = max(_length(d["xy"]) for d in dots)
        shifts, plate, missing = [], [], False
        for dot in fixed:
            width = dot_width(dot["area"])
            x, y = dot["xy"]
            pad = 3 * width + reach
            there = [b for b in blobs(frame, (x - pad, y - pad, x + pad, y + pad), *_sizes(dot)) if not _among(b, riders)]
            if not there:
                missing = True
                continue
            spot = min(there, key=lambda b: math.hypot(b[0] - x, b[1] - y))
            d = math.hypot(spot[0] - x, spot[1] - y)
            if d > config.PUSHCAM_OFF_TRACK * width:
                return out | {"status": "moved",
                              "why": f"the camera has moved: the dot on the plate is {d:.0f} px from where it was"}
            shifts.append((spot[0] - x, spot[1] - y))
            plate.append(spot)
        sx, sy = _middle(shifts) if shifts else (0.0, 0.0)

        def reading(j, spot):
            return on_track(dots[j]["xy"], angles[j], (spot[0] - sx, spot[1] - sy))

        # Where each dot may be read. A dot that shows the whole sweep: on past its ends too
        # (a pusher jammed far out). One that only shows for part of it is hidden under the
        # plate past its ends, so only a little past them: a green spot further along its line
        # is the other finger's dot, the two slots being in line.
        margin = max(float(config.PUSHCAM_SWEEP_STEP), float(ref.get("slack") or 0.0)) + 2.0
        far = [(a[0] - margin, a[-1] + margin) if p else (ref["swept"][0] - config.PUSHCAM_FAR,
                                                          ref["swept"][1] + config.PUSHCAM_FAR)
               for a, p in zip(angles, partial)]

        def fits(j, spot):
            angle, off = reading(j, spot)
            return off <= off_most[j] and far[j][0] <= angle <= far[j][1]

        near = [[b for b in got if not partial[j] or fits(j, b)] for j, got in enumerate(near)]

        if not all(near):
            sizes = [_sizes(d) for d in dots]
            spots = blobs(frame, None, min(lo for lo, _ in sizes), max(hi for _, hi in sizes))
            if len(spots) > 200:
                return out | {"why": "too much green in the picture"}
            for j, (lo, hi) in enumerate(sizes):
                if not near[j]:
                    near[j] = [b for b in spots if lo <= b[2] <= hi and not _among(b, plate) and fits(j, b)]
            lost = [j for j, got in enumerate(near, 1) if not got and not partial[j - 1]]
            if lost or not any(near):
                # With the plate dot where it was, the camera hasn't moved, whatever else is green
                if not shifts and _elsewhere(spots, ref, centre):
                    return out | {"status": "moved",
                                  "why": "the camera has moved: the dots are somewhere else in the picture"}
                if lost:
                    return out | {"why": f"dot {lost[0]} of {len(dots)} not found"}
                return out | {"why": "no dot shows through its slot (the pusher is where neither can be seen)"}
        if missing:
            return out | {"why": "the dot on the plate wasn't found"}
        # Which spot is which dot. Nearly always there is one by each track and that is that.
        # With more (the other finger's dot can lie on this track's line carried on, the two
        # slots being in line), take the set where no spot is two dots, the dots are on their
        # lines, and they agree best: the fingers are one part and turn together.
        # A dot that only shows for part of the sweep may be missing (None): then the others say.
        best = None
        for combo in itertools.product(*(sorted(got, key=lambda b, j=j: reading(j, b)[1])[:6] + [None] * partial[j]
                                         for j, got in enumerate(near))):
            if any(b is not None and _among(b, [c for c in combo[:k] if c is not None]) for k, b in enumerate(combo)):
                continue
            if all(b is None for b in combo):
                continue
            got = [(j, reading(j, b)) for j, b in enumerate(combo) if b is not None]
            at = [angle for _, (angle, _) in got]
            key = (sum(off > off_most[j] for j, (_, off) in got), -len(got), max(at) - min(at), sum(off for _, (_, off) in got))
            if best is None or key < best[0]:
                best = (key, combo, got)
        if best is None:
            return out | {"why": f"dot {len(dots)} of {len(dots)} not found"}
        _, combo, read = best       # read: (dot, (angle, pixels off its track)) for each dot found
        out["found"] = [[round(b[0], 1), round(b[1], 1)] for b in combo if b is not None]
        for j, (_, off) in read:
            if off > off_most[j]:
                return out | {"status": "moved",
                              "why": f"the camera has moved: dot {j + 1} is {off:.0f} px off the line it slid along"}
        errors = [angle - centre for _, (angle, _) in read]
        spread = max(errors) - min(errors)
        if spread > 2 * config.PUSHCAM_TOLERANCE:
            return out | {"why": f"the dots don't agree ({spread:.1f} degrees apart)"}
        error = round(sum(errors) / len(errors), 2)
        return out | {"status": "ok", "error": error, "angle": round(centre + error, 2)}
    except Exception:
        return out | {"found": [], "why": "couldn't read the picture"}


# --- putting it right ---------------------------------------------------------------------

def room(centre) -> tuple[float, float]:
    """How far the offset under a pusher may go, (down, up) in degrees: never more than
    config.PUSHCAM_MAX_TRIM either way, and never taking the centre out of the servo's safe
    range (config.SERVO_SAFE_RANGE)."""
    lo, hi = config.SERVO_SAFE_RANGE
    most = float(config.PUSHCAM_MAX_TRIM)
    return (min(0.0, max(-most, lo - centre)), max(0.0, min(most, hi - centre)))


def offset_angle(angle, offset) -> float:
    """The angle really sent to the servo for an asked angle with the offset under it. The
    offset never pushes an angle out of the servo's safe range; an angle the owner saved
    outside that range is left as asked."""
    lo, hi = config.SERVO_SAFE_RANGE
    return min(max(angle + offset, min(lo, angle)), max(hi, angle))


def correct(look, goto, ref, centre, offset, room) -> dict:
    """One check of a pusher standing at its centre, and the nudges if it is off.

    look(after_move) gives a fresh picture (or None); goto(offset) puts that many degrees
    under the centre and says False when it couldn't (something else moved the pusher).
    `offset` is what is under the centre now (trim plus any nudge), `room` how far it may go.

    Returns {"status", "error", "error_after", "offset", "tries", "why"}:
      ok      within tolerance: nothing moved
      fixed   it was off by "error"; "offset" is now under it and it reads "error_after"
      unseen / moved   couldn't be measured (see measure): nothing moved, or it was put back
      unsure  it reads off by "error", but the reference has no dot on the plate, so it could
              as well be the camera that was knocked along the slots: nothing moved
      stuck   still off after the nudges. The pusher is put back as it was, nothing is kept.
              why "limit": no room left; "deaf": it didn't move when nudged; "tries": it
              moved but not enough.
    This is the only place an offset is ever changed."""
    tol = max(float(config.PUSHCAM_TOLERANCE), float(ref.get("slack") or 0.0))
    start, tries = offset, 0

    def skipped(got, tries=0):
        return got | {"offset": start, "tries": tries, "error_after": None}

    got = measure(look(False), ref, centre)
    if got["status"] != "ok":
        return skipped(got)
    e = got["error"]
    if abs(e) <= tol:
        return {"status": "ok", "error": e, "error_after": e, "offset": start, "tries": 0, "why": ""}
    # Off: look once more before anything moves. A picture caught while the pusher was still
    # swinging back must not start a correction.
    again = measure(look(False), ref, centre)
    if again["status"] != "ok":
        return skipped(again)
    if abs(again["error"] - e) > config.PUSHCAM_STEADY:
        return skipped(again | {"status": "unseen", "error": None, "angle": None,
                                "why": "the pusher was still moving in the picture"})
    first = e = again["error"]
    if abs(e) <= tol:
        return {"status": "ok", "error": e, "error_after": e, "offset": start, "tries": 0, "why": ""}
    if not ref.get("fixed"):
        # Two finger dots can't tell a pusher that turned from a camera that slid along the
        # slots: both move the same way in the picture. Nudging on that walked a pusher that
        # stood right up to the whole limit off, and kept it there as trim. So without a dot
        # that stays put the check says what it reads and leaves the pusher alone.
        return {"status": "unsure", "error": e, "error_after": e, "offset": start, "tries": 0,
                "why": "no dot on the plate"}
    while True:
        want = min(max(offset - e, room[0]), room[1])
        if tries >= config.PUSHCAM_TRIES:
            why = "tries"
            break
        if abs(want - offset) < 0.5:
            why = "limit"
            break
        if not goto(want):
            if offset != start:
                goto(start)
            return skipped({"status": "unseen", "error": None, "angle": None, "found": [],
                            "why": "something else moved the pusher"}, tries)
        offset = want
        tries += 1
        got = measure(look(True), ref, centre)
        if got["status"] != "ok":
            goto(start)
            return skipped(got, tries)
        e = got["error"]
        if abs(e) <= tol:
            return {"status": "fixed", "error": first, "error_after": e, "offset": offset, "tries": tries, "why": ""}
    # Stuck. Put it back where it was and keep nothing: an offset that didn't help is only
    # a servo straining against whatever holds it.
    if offset != start and abs(e - first) < 0.3 * abs(offset - start):
        why = "deaf"     # it was told to move and the dots stayed where they were
    if offset != start:
        goto(start)
    return {"status": "stuck", "why": why, "error": first, "error_after": e, "offset": start, "tries": tries}


def learned(trim, offset) -> float:
    """The trim to keep after a nudge that worked: config.PUSHCAM_LEARN of the way from the
    old trim to the offset that put it right. A horn that slipped moves into the trim over a
    few cards; a one-off miss (the pusher overshoots a little differently after a left push
    than after a right one) doesn't drag the trim back and forth."""
    most = float(config.PUSHCAM_MAX_TRIM)
    return round(min(most, max(-most, trim + config.PUSHCAM_LEARN * (offset - trim))), 1)


def who(part) -> str:
    return f"Module {part[1]}'s pusher"


def describe(part, out, side=None) -> tuple[str, str]:
    """One plain sentence about a check and its level (info, warn or bad), for the health
    log, the Calibrate page and, when it stops a run, the run's reason."""
    name = who(part)
    after = f" after a {side} push" if side in ("left", "right") else ""
    status, why = out.get("status"), out.get("why") or ""
    error, error_after = abs(out.get("error") or 0.0), abs(out.get("error_after") or 0.0)
    if status == "ok":
        return f"{name} is {error:.1f} degrees off centre: fine.", "info"
    if status == "fixed":
        return (f"{name} came back {error:.1f} degrees off centre{after}: nudged it back "
                f"({error_after:.1f} off now)."), "info"
    if status == "unseen":
        return f"Couldn't see {name}'s green dots ({why}): check skipped, nothing moved.", "warn"
    if status == "moved":
        return (f"Camera calibrate needs doing again ({why}): check skipped, nothing moved. "
                "Press Camera calibrate on the Calibrate page."), "warn"
    if status == "unsure":
        return (f"{name} reads {error:.1f} degrees off centre{after}, but was not nudged: with no green dot on the "
                "plate the camera can't tell a pusher that is off from a camera that was bumped. Draw a green dot "
                "on the plate between the slots, then press Camera calibrate."), "warn"
    if why == "limit":
        return (f"{name} is {error:.1f} degrees off centre and the camera check has no room left to correct it "
                f"(limit {config.PUSHCAM_MAX_TRIM:g} degrees). The horn has probably slipped a tooth: take it off, "
                "press Go to centre on the Calibrate page, put it back on straight, then press Camera calibrate."), "bad"
    if why == "deaf":
        return (f"{name} did not move when the camera check nudged it ({error_after:.1f} degrees off centre). "
                "Something is holding it, or its servo has no power. Clear it, then try Bin 1 under Test moves."), "bad"
    return (f"{name} is still {error_after:.1f} degrees off centre after {out.get('tries', 0)} nudges. "
            "Look for a loose horn screw or a card caught under it, then try Bin 1 under Test moves."), "bad"


# --- the picture on the Calibrate page ----------------------------------------------------

def preview(frame, ref=None, centre=None, seen=None) -> str:
    """A small JPEG (a data: address the page can show as it is) of what Camera calibrate
    found, so it can be checked by eye before Save. With a reference: the picture cut down to
    the dots, a yellow line along each track with a small circle at every learned point, a
    green ring where each dot sits with the pusher at centre, and a blue square on each dot
    that stays put. Without one (nothing was learned): the whole picture, with a red ring on
    every green spot the camera saw. "" with no picture."""
    if frame is None:
        return ""
    if frame.ndim != 3:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    h, w = frame.shape[:2]
    if ref:
        marks = [p for d in ref["dots"] for p in d["xy"]] + [d["xy"] for d in ref.get("fixed", [])]
        width = dot_width(_median(d["area"] for d in ref["dots"]))
        x0, y0, x1, y1 = _box(marks, 6 * width)
        x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(w, int(math.ceil(x1))), min(h, int(math.ceil(y1)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            x0, y0, x1, y1 = 0, 0, w, h
        scale = min(480 / (x1 - x0), 640 / (y1 - y0), 3.0)
        img = cv2.resize(frame[y0:y1, x0:x1], (max(1, round((x1 - x0) * scale)), max(1, round((y1 - y0) * scale))),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)

        def at(p):
            return (int(round((p[0] - x0) * scale)), int(round((p[1] - y0) * scale)))
        ring = max(6, int(round(width * scale)))
        for j, dot in enumerate(ref["dots"], 1):
            cv2.polylines(img, [np.array([at(p) for p in dot["xy"]], np.int32)], False, (0, 255, 255), 1, cv2.LINE_AA)
            for p in dot["xy"]:
                cv2.circle(img, at(p), 2, (0, 255, 255), -1, cv2.LINE_AA)
            mine = dot_angles(ref, dot)
            if centre is not None and mine[0] <= centre <= mine[-1]:
                c = at(track_at(dot["xy"], mine, centre))
                cv2.circle(img, c, ring, (0, 255, 0), 2, cv2.LINE_AA)
                cv2.putText(img, str(j), (c[0] + ring + 4, c[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2,
                            cv2.LINE_AA)
        for dot in ref.get("fixed", []):
            c = at(dot["xy"])
            cv2.rectangle(img, (c[0] - ring, c[1] - ring), (c[0] + ring, c[1] + ring), (255, 0, 0), 2, cv2.LINE_AA)
    else:
        scale = min(1.0, 480 / w)
        img = cv2.resize(frame, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        for x, y, area in (seen or [])[:200]:
            cv2.circle(img, (int(round(x * scale)), int(round(y * scale))),
                       max(7, int(round(1.5 * dot_width(area) * scale))), (0, 0, 255), 2, cv2.LINE_AA)
    ok, jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return "data:image/jpeg;base64," + base64.b64encode(jpeg.tobytes()).decode("ascii") if ok else ""


# --- the reference as it is kept in the settings file --------------------------------------

def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pair(v) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(_number(x) for x in v)


def clean_ref(raw) -> dict | None:
    """A reference read back from the settings file, checked piece by piece, or None when it
    isn't one (a file edited by hand, or cut short): the check then counts as not set up
    instead of measuring with nonsense."""
    if not isinstance(raw, dict):
        return None
    size, angles, swept = raw.get("size"), raw.get("angles"), raw.get("swept")
    dots, fixed, slack = raw.get("dots"), raw.get("fixed", []), raw.get("slack", 0)
    if not (_pair(size) and all(isinstance(v, int) and v > 0 for v in size)):
        return None
    if not (isinstance(angles, list) and len(angles) >= 5 and all(_number(a) and 0 <= a <= 180 for a in angles)
            and all(a < b for a, b in zip(angles, angles[1:]))):
        return None
    if not (_pair(swept) and swept[0] < swept[1]):
        return None
    if not (isinstance(dots, list) and 1 <= len(dots) <= 4 and isinstance(fixed, list) and len(fixed) <= 2):
        return None
    for d in dots:
        if not isinstance(d, dict):
            return None
        mine = d.get("angles", angles)
        if not (isinstance(mine, list) and len(mine) >= 2 and all(_number(a) and a in angles for a in mine)
                and all(a < b for a, b in zip(mine, mine[1:]))):
            return None
        if not (_number(d.get("area")) and d["area"] > 0 and isinstance(d.get("xy"), list)
                and len(d["xy"]) == len(mine) and all(_pair(p) for p in d["xy"])):
            return None
    for d in fixed:
        if not (isinstance(d, dict) and _number(d.get("area")) and d["area"] > 0 and _pair(d.get("xy"))):
            return None
    if not (_number(slack) and 0 <= slack <= 20):
        return None
    out = {"size": [int(size[0]), int(size[1])], "swept": [float(swept[0]), float(swept[1])],
           "angles": [float(a) for a in angles],
           "dots": [{"area": float(d["area"]), "xy": [[float(x), float(y)] for x, y in d["xy"]]}
                    | ({"angles": [float(a) for a in d["angles"]]} if "angles" in d else {}) for d in dots],
           "fixed": [{"area": float(d["area"]), "xy": [float(d["xy"][0]), float(d["xy"][1])]} for d in fixed],
           "slack": float(slack)}
    if _number(raw.get("saved_at")):
        out["saved_at"] = float(raw["saved_at"])
    return out
