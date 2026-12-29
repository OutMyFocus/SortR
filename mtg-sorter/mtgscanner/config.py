"""Settings you can tweak. Start here if you want to change how the scanner behaves."""

import os
from pathlib import Path

# Where data files live (the card database and your collection CSV): the data folder
# next to app.py, or the folder named by MTG_DATA_DIR (the Docker image uses /data).
DATA_DIR = Path(os.environ.get("MTG_DATA_DIR") or Path(__file__).resolve().parent.parent / "data").resolve()
DB_PATH = DATA_DIR / "cards.db"
COLLECTION_CSV = DATA_DIR / "collection.csv"
# Canadian prices saved from Commander Vault (optional, see vault_prices.py).
VAULT_PRICES = DATA_DIR / "vault_prices.json"
# Scans kept to improve recognition (turn on "Collect scans" in the app).
CAPTURES_DIR = DATA_DIR / "captures"
# Stock pictures of printings that look alike, fetched to tell them apart (printings.py).
# Only a cache: safe to delete, and left out of backups.
STOCK_DIR = DATA_DIR / "stock"

# Scryfall asks every app to identify itself. See https://scryfall.com/docs/api
USER_AGENT = "HomeLabMTGSorter/0.1"

# --- Price bins -----------------------------------------------------------
# Cards go into the FIRST bin whose minimum price they meet, checked top to
# bottom. Prices are in Canadian dollars. Bin numbers line up with the physical
# bins on the sorter later.
PRICE_BINS = [
    # (bin number, label, minimum price)
    (3, "$10+ (valuable!)", 10.00),
    (2, "$1 - $10", 1.00),
    (1, "Bulk (under $1)", 0.00),
]
# Cards nobody has a price for (tokens, very old or obscure printings).
NO_PRICE_BIN = (0, "Unknown price")

# Used only for cards Commander Vault hasn't priced: Scryfall's USD price is
# converted with this rate. The apps replace it with the Bank of Canada's rate
# for the day (see exchange.py); this number is only used offline.
USD_TO_CAD = 1.38

# --- Recognition tuning ---------------------------------------------------
# Each card image turns into a fingerprint: 256 bits for the whole card plus 256 for its
# art (vision.py). The distance between two fingerprints is the average number of bits
# that differ in the two (0 means identical). Measured on every card Scryfall has
# (108,000 printings) with simulated phone photos: the right card lands around 20-60,
# while the closest *different* card is rarely under 75 and a thing that isn't a card at
# all is 84 or more. So anything over this is "not a card I know":
MAX_MATCH_DISTANCE = 78
# The scanner also looks at the MARGIN: how many more bits away the closest card
# with a *different* name is. A small margin means two cards look alike to it, so
# the answer is shown as "unsure" (never auto-saved) with the other candidates.
SURE_DISTANCE = 60     # this close, with this much margin, and the card is "sure"...
SURE_MARGIN = 10
LIKELY_DISTANCE = 75   # ...this close with at least LIKELY_MARGIN is "likely", else "unsure"
LIKELY_MARGIN = 5
# A saved card goes on the Check scans page (review.py) when it has look-alike printings and
# their small details chose this one by less than this (0: only the fingerprint chose), or
# when the match was only "likely".
REVIEW_PRINTING_LEAD = 0.05
CANDIDATE_DISTANCE = 90    # other cards no further than this are offered as alternatives
# Scans learned in the Train tab come from your own camera, so they share its light
# and background with every new scan, which can make unrelated cards look a little
# alike. A match to a learned scan therefore has to be closer than this.
MAX_LEARNED_DISTANCE = 60

# The card recognizer network (embedder.py) reads each card before the fingerprint does.
# Measured on 55 real cards the sorter had left unread (2026-12-20): with a lead of 0.07
# over the closest different card it read 42, none wrong; the closest other card often
# trails the right one by only 0.00-0.04, so a smaller lead is only "unsure".
EMBEDDER = True
# One fixed copy of each file (the commit they were tried at), checked after the download:
# "resolve/main" would be whatever is uploaded there next. To move to a newer network or
# catalog, change the commit and both sums together (sha256sum of the downloaded file).
EMBED_COMMIT = "9bcc5e809e936b8c5630d1e7101aae1de1e76621"
EMBED_MODEL_URL = f"https://huggingface.co/HanClinto/milo/resolve/{EMBED_COMMIT}/model.onnx"
EMBED_MODEL_SHA256 = "bd13d8d60383c69da04dce261f32e93fdaeaa8fd618fbc991e7385f71b3d45df"
EMBED_CATALOG_URL = (f"https://huggingface.co/HanClinto/milo/resolve/{EMBED_COMMIT}"
                     "/catalogs/milo1-scryfall-mtg-2026-07-09.npz")
EMBED_CATALOG_SHA256 = "c5cb0dc150eb9f5b183396dd25aecaa9efc5ce3d001dd8bef282fcc73ee778be"
EMBED_THREADS = 2              # 2 was faster than 4 on the Pi 5 with the app running beside it
EMBED_SURE_MARGIN = 0.07       # lead over the closest other card that makes a read sure (a bare bed reached 0.059)
EMBED_UNSURE_MARGIN = 0.02     # below this the read isn't even offered as a guess
EMBED_LEAST = 0.54             # likeness (cosine) a sure read needs on its own...
EMBED_CHECK_LEAST = 0.40       # ...from this up it is sure too when the card's name, read off it, agrees
# (a card-spot crop a few mm off the card read wrong cards "sure" at 0.45-0.52, 2026-12-20:
# every right read but one proxy was 0.54 or more)
EMBED_SHAPE_OFF = 0.06         # outlines further than this from a card's shape (63:88) aren't looked at
EMBED_NAME_SECONDS = 1.5       # time for that name check
# With the network reading, a card it can't read in a few seconds isn't read by waiting
# longer: an unread card used to hold the machine 18-70 s (2026-12-20). These replace the
# sort run's longer waits below while the network is in use (embedder.timing).
# A sort run holds the camera's exposure, gain, white balance and focus where they settled
# when it started (Pi camera only): the lights and bed don't change during a run, and a
# picture that drifts from card to card makes the reads less steady.
CAMERA_LOCK_IN_RUNS = True
# A card named by hand in a sort run, or taught on the Train tab, is kept as one more row of
# the network's catalog (data/embedder/learned.npz): your own light and camera, learned.
EMBED_LEARN = True
# Printings the card database knows and the network's catalog doesn't (sets newer than the
# catalog) get their rows from their stock pictures, in the background (embedder.fill).
# The pause between two pictures leaves the Pi's processor to a sort run going on meanwhile.
EMBED_FILL = True
EMBED_FILL_PAUSE = 0.25
EMBED_FILL_AGAIN = 1.0         # hours until it looks for new printings again (a new set in the database)
EMBED_BEHIND_WARN = 50         # printings a pass couldn't add before the health page says so
EMBED_TIMINGS = {
    "MAULT_READ_SECONDS": 5.0,
    "SORT_RECOGNIZE_SECONDS": 5.0,
    "SORT_SLIDE_AFTER": 1.0,
    "SORT_TWO_LIGHT_AFTER": 1.5,
    "SORT_TWO_LIGHT_DIM_AFTER": 3.0,
    "SORT_FOIL_AFTER": 3.0,
    "SLIDE_SECONDS": 4.0,
    "NAME_READ_SECONDS": 3.0,
}
EMBED_PRINTING_WINDOW = 0.03   # printings of the card this close to the closest are its look-alikes
EMBED_OUTLINES = 3             # outlines of one card looked at (card_spot and the bed box among them)
# A card it isn't sure of is read by its name (card_name.py): the name is taken when the
# picture is at least this alike (cosine) to one of that name's printings.
EMBED_NAME_LEAST = 0.3

# The detector's outline often lands a little inside or outside the card's real edge
# (a sleeve adds a margin), and fingerprints are sensitive to that. Each outline is
# tried scaled by these factors; the closest match wins.
OUTLINE_FACTORS = (1.0, 1.04, 1.08, (1.105, 1.073))
# The last one is the card around its coloured frame: a black border (3 mm of the card's
# 63 x 88) lost against a black table or bed leaves only the frame inside it to outline.

# How many camera frames in a row must agree on a card before we trust it (used by
# scan.py; app.py needs fewer looks the surer the match is, see tracking.py).
STABLE_FRAMES = 3
# A recognized card that hasn't moved is looked at again this often (seconds).
RECHECK_SECONDS = 2.0
# The bed box this close to the remembered bare bed (Scanner.remember_empty_bed) is the
# bed, not a card. Same scale as a match's distance (0-256): the bare bed against itself
# is well under this, a card on it far over.
EMPTY_BED_DISTANCE = 45
# ...or its middle this alike to the bare bed's (-1 to 1, brightness doesn't count): the
# bare bed in dimmer light is well over this, a card lying on it far under.
EMPTY_BED_LIKENESS = 0.75
BED_BOX_RECHECK_SECONDS = 0.5
# The bed box only stands in for a card (or is tried as its second outline) once the bed
# has looked the same this long: grey levels (0-255) of average change, and seconds.
BED_LOOKALIKES = 3   # the bare bed's closest cards: on the bed they only count as sure matches
BED_STILL_LEVEL = 6.0
BED_STILL_SECONDS = 1.0   # a card only the bed box outlines is looked at this often
# A card out of sight for this long (a hand over it is shorter) counts as taken away.
GONE_SECONDS = 0.8
PHONE_GONE_FRAMES = 2     # a phone's pictures in a row without the card (and GONE_SECONDS) = taken away
# Cards are recognized in parallel; 0 means one thread per CPU core (at most 8).
IDENTIFY_THREADS = 0
# While the picture stands still (nothing moving, no card waiting to be recognized) the
# scanner only looks this many times a second, which keeps the Pi cool and the stream
# quick; any change in the picture brings it back to every frame. A picture counts as
# still when its small grey copy differs from the last one by under SCAN_STILL_LEVEL grey
# levels on average.
SCAN_IDLE_FPS = 4
SCAN_STILL_LEVEL = 2.0
# The live picture the pages show (/stream.mjpg): its long side in pixels and JPEG
# quality. The full-size picture (about 400 KB a frame at 1080p) is only sent with
# ?full=1, which the server's RemoteCameraSource uses to recognize cards from it.
# 960 at quality 70 showed card text and foils soft and blocky on the Scanner page (Nic,
# 2026-11-08): the server re-encodes the Pi's full picture, so this is the viewer's size.
STREAM_PREVIEW_PX = 1440
STREAM_PREVIEW_QUALITY = 85
# How fast the live picture moves. The pages get each camera picture as it's taken, on its
# own thread (Scanner._live), at most LIVE_MAX_FPS a second; the Scanner page asks for one
# at a time (/api/live), so a slow link gets fewer but never late pictures. A /stream.mjpg
# preview sends at most STREAM_PREVIEW_FPS, and the full-size stream the server recognizes
# cards from (the Pi's Wi-Fi to the tower) STREAM_FULL_FPS. Before 2026-12-14 the picture
# only moved as fast as the scanner recognized cards: a few times a second on the Pi.
LIVE_MAX_FPS = 30
STREAM_PREVIEW_FPS = 15
STREAM_FULL_FPS = 20
LIVE_IDLE_SECONDS = 3.0    # the live view stops this long after the last page stopped asking
# A card sliding in at the full frame rate changes each picture only a little: the scanner's
# "has the picture moved" check (ARRIVAL_MOTION_LEVEL) also compares with the picture this
# many seconds before.
LIVE_MOTION_GAP = 0.25
# A picture that shows the same as the last one sent goes out every LIVE_STILL_SECONDS only.
# "The same": on a 64 x 48 grey copy, fewer than LIVE_MOVED_PIXELS points differ by
# LIVE_MOVED_LEVEL or more (the camera's noise is under 2 there; a card's corner sliding in
# is 20 points by 30 or more). The server reads the sorter's camera all day: sending it 20
# identical pictures a second kept most of one of the Pi's four cores busy for nothing
# (2026-12-14). A still picture comes 4 times a second, as before that day.
LIVE_STILL_SECONDS = 0.25
LIVE_MOVED_LEVEL = 12
LIVE_MOVED_PIXELS = 15

# The smallest card the camera looks for, as a share of the whole picture. 0.05 (5%)
# suits a camera close to the card, like the scan station. A camera high above a
# table sees each card at about 1-2% of the picture, so it needs a lower number.
MIN_CARD_AREA = 0.01
# "Whole cards only" (the scan bed's camera, app.py): the smallest card becomes this
# share of the card on the bed. Measured on the Pi (2026-11-08): a whole card at the bar
# is 0.36-0.39 of the picture, its art box or half of it 0.18-0.26, the text box 0.04-0.12.
# 0.8 of the card (about 0.30) skips every piece and keeps every whole card.
MIN_CARD_FROM_BED = 0.8
# Where a card lies on the machine's bed (Scanner.card_spot) moves this much toward each card
# read for sure there, and is tried as one more outline of the card on the bed.
CARD_SPOT_WEIGHT = 0.3
# Where cards lie is a rectangle: the camera looks straight down. An outline whose sides
# point more than this many degrees apart isn't learned from, and a saved spot that skewed is
# used as the rectangle it stands for. Seen 2026-12-25: the sorter's spot had crept to a
# shape with its bottom side 6 degrees off its top one, and every card that depends on it
# (black borders: no edge of their own on the black module) took 30 s or went unread.
CARD_SPOT_SKEW = 3.0
# Every card is the same size in the sorter's picture. An outline much larger or smaller than
# where cards lie doesn't move it (the recognizer network reads a card through an outline a
# third too large: 2026-12-25 the spot had grown to card and module together that way).
# Only an outline known to be tight changes the size: one read by its fingerprint, or one
# the slide reader tried at the sizes around it.
CARD_SPOT_SIZE_OFF = 0.12
SLIDE_NETWORK_SIZES = (0.92, 1.08)
SLIDE_NETWORK_RESIZE = (0.85, 1.15)     # the whole slide again at these sizes when it found nothing, while the size is not yet steady
SLIDE_SIZE_EVERY = 10      # once the size has stood for three cards in a row, only every so many cards are tried at other sizes
# A sort run shows the scanner the bare bed before each card (Scanner.note_bare_bed), and the
# card that comes is found by what it changed (Scanner._with_changed):
# * an outline of which less than BARE_SAME_SHARE looks different from the bare bed was there
#   before the card came (a screw, a slot, a label on the module): no card. Only while the
#   light is what it was, give or take (the picture's brightness BARE_GAIN_STEADY times the
#   bare bed's): with the bars dimmed for a second look a dark card changes too little to tell.
# * when what changed has no card's shape, the place where cards were read before
#   (card_spot) is tried once BARE_SPOT_SHARE of it looks different.
BARE_GAIN_STEADY = (0.7, 1.4)
BARE_SAME_SHARE = 0.12
BARE_SPOT_SHARE = 0.5
BARE_THERE_SHARE = 0.15   # this much of card_spot changed: something lies there (outlines are only reordered)
BARE_NOT_BARE = 0.25   # a "bare bed" that differs this much from the last one where cards lie still has a card on it
BARE_KEEP_MAX = 3      # ...but after this many such pictures in a row the new one is kept (the camera moved)
BARE_RECT_MAX = 1.25   # what changed is no card when it is this many times bigger than card_spot
# On the bed, a card-shaped outline down to this share of min_card is the coloured frame
# inside a black border lost against the bed (its 3 mm leave 84% of the card), not a
# card's art box (under 72%). It's tried as an outline of the card, grown to its size.
BED_FRAME_SHARE = 0.9

# A card held so close to the phone that it fills the picture has no edge to find: where
# it would lie (vision.fill_outlines) is tried this often while no card in view reads, and
# only a sure read counts. Outlines inside that spot under FILL_PIECE of it are pieces of
# the card (its art or text box), left out while it's tried.
FILL_TRY_SECONDS = 0.5
FILL_PIECE = 0.6

# --- Slots mode (app.py) ---------------------------------------------------
# Instead of looking for cards anywhere, the app can look only in boxes you draw on
# the picture, one per card position (a tray, an open box, spots marked on the mat).
# Each slot is searched with a little extra around it, as a share of its size.
SLOT_MARGIN = 0.08
# A card has to fill at least this share of its slot. Smaller shapes in a slot (a
# finger, a corner of the box, a dice) aren't cards.
SLOT_MIN_CARD = 0.15
# When the detector can't outline the card in a slot (a card in a box, a glossy
# sleeve), the slot itself is used as the outline, as long as something is in it.
# That's judged by how much of the slot is edges: plain table or cardboard shows
# almost none (under 0.01), a card shows plenty (0.10 and up).
SLOT_OCCUPIED_EDGES = 0.04

# Camera picture size to ask for. A webcam that can't do it picks its closest size.
# Bigger means sharper pictures of small cards, at a bit more work per frame.
CAMERA_SIZE = (1920, 1080)

# --- The machine: servos and feeder (machine.py) ---------------------------
# Wiring: hardware/ASSEMBLY.md, Stage C. The servos plug into the PCA9685 board, which
# the Pi talks to over I2C. Angles are 0-180 with 90 the middle, where each horn was
# fitted. Find them on the Machine page (/machine) and press Save there. Saved angles
# live in data/machine_settings.json (kept through updates, restarts, the switch to Docker,
# and in backups) and win over these, so there's no need to edit this file on the Pi
# (which would stop automatic updates). The numbers below are Nic's own calibration from
# 2026-11-05, so the machine still has them if that file is ever lost or reset.
# Seconds a servo keeps holding after a move before it lets go (0 = hold until told).
# Holding against something it can't push past makes a servo hot.
SERVO_HOLD_SECONDS = 1.5
# The parts in SERVO_KEEP_HOLDING (below) keep holding, but even they let go after this many seconds with no new
# move, so a part jammed against a stop can't burn out its servo (0 = hold forever).
SERVO_HOLD_LIMIT = 30
# Parts that keep holding after a move, because they fall back on their own if let go:
# the stop gate drops under its own weight, and it has to stand firm against the card the
# feeder pushes into it. The chute v3 trapdoors hang from hinges at their outer edges, so
# they sag open if their servos let go (set "closed" a hair short of the door's stop, so the
# servo isn't pushing against it: hardware/CHUTE_V3.md).
SERVO_KEEP_HOLDING = ("pins", "door_r", "door_l")

SERVOS = {
    # part: (PCA9685 channel, {position: angle})        Nic's calibration, 2026-11-05
    "pins":   (0, {"up": 120, "down": 180}),                 # stop pins: up stops the card
    "chute":  (1, {"centre": 40, "left": 70, "right": 20}),   # tilts the tray to bin 1 or 3
    # chute v3 doors turn 95 degrees through a crank and link (needs Wider servo travel on)
    "door_r": (2, {"closed": 180, "open": 70}),               # right trapdoor (bin 2)
    "door_l": (3, {"closed": 69, "open": 180}),               # left trapdoor (bin 2)
}
# Where each part goes when the app starts (and on the Machine page's Home button), in
# this order: doors shut first so the tray can level out, then the gate up ready for a
# card. Saved angles are used. Turn it off on the Machine page.
SERVO_HOME = {"door_r": "closed", "door_l": "closed", "chute": "centre", "pins": "up"}
HOME_AT_STARTUP = True
SERVO_HOME_SPEED = 60          # degrees a second when homing: a slow sweep, not a jump

# --- Sorter Mk2 (hardware/mk2/MK2.md): five servos, picked with "Which machine" on the Machine page.
# Mk1's angles above don't carry over: these are only starting points near the middle, for the
# servos as fitted (horns and door couplers pressed on at 90). Set each one on the Machine page.
SERVOS_MK2 = {
    "stop":   (0, {"up": 90, "down": 108}),                   # stop bar: up stops the card, turns 18 degrees
    "push1":  (1, {"centre": 90, "left": 50, "right": 130}),  # level 1 pusher: bins 1 (left) and 2 (right)
    "door_f": (2, {"closed": 45, "open": 135}),               # front trapdoor (to level 2)
    "door_b": (3, {"closed": 135, "open": 45}),               # back trapdoor
    "push2":  (4, {"centre": 90, "left": 50, "right": 130}),  # level 2 pusher: bins 3 (left) and 4 (right)
}
# The machine the app drives when nothing else was saved: the Mault sorter (below) since
# 2026-11-26. The Sorter Mk2 is the machine before it: its code and docs stay, and the Machine
# page's "Which machine" picker switches back to it. The first machine's code stays for its tests.
MACHINE_MODEL = "mault"
# Home on Mk2: doors shut, pushers to the middle, then the stop bar up (MK2.md).
# Stop bar up FIRST: down, it rests on the pushers (machine.py lifts it before any pusher move anyway).
SERVO_HOME_MK2 = {"stop": "up", "door_f": "closed", "door_b": "closed", "push1": "centre", "push2": "centre"}
MK2_PUSHERS = ("push1", "push2")
SERVO_KEEP_HOLDING_MK2 = ("stop", "door_f", "door_b")
# Mk2 doesn't go home at startup until that's switched on for it: its angles start as guesses,
# and a guessed "closed" could push a door into the frame.
HOME_AT_STARTUP_MK2 = False
# Mk2 bins: number -> (pusher, side). 1 and 2 are off level 1, 3 and 4 off level 2 (the card
# drops through the trapdoors first).
SORT_BINS_MK2 = {1: ("push1", "left"), 2: ("push1", "right"), 3: ("push2", "left"), 4: ("push2", "right")}
MK2_STOP_SECONDS = 1.2        # stop bar down this long at most (the card lands on level 1 in about 0.3 s)
MK2_STOP_MIN_SECONDS = 0.8    # and at least this long: rising sooner caught card tails and left them crooked (Nic, 2026-11-24)
MK2_STOP_CLEAR_SECONDS = 0.3  # after the camera sees the bed empty, wait this much more before raising it
MK2_DOORS_SECONDS = 0.8       # trapdoors open this long (the card drops in about 0.4 s)
# Pushers move slowly so a card is eased off the floor, not shoved into a jam (Nic, 2026-11-24):
# 45 degrees a second is about 40 mm/s at the paddle (it was 130). Every pusher move goes at
# this speed: a sort, the page's buttons, and Home (no faster). They start and stop gently and
# step about MK2_PUSH_STEP degrees at a time, so the servo glides (2 degree steps looked clunky,
# Nic 2026-11-26).
MK2_PUSH_SPEED = 45           # pusher servo degrees a second, on average
MK2_PUSH_STEP = 1             # about this many degrees per step (up to 1.6 mid-move)
MK2_PUSH_HOLD = 0.3           # the pusher waits at the side this long before coming back
# --- Mault sorter, driven by this app instead of its own controller board. The machine was designed
# by @laundrysoap (https://makerworld.com/en/models/3066180, mault.xyz).
# Two sorting modules in a row, each with a floor paddle (the trapdoor: "door"), the side paddles
# ("paddle") and a pusher, on the servo board channels the Mault build guide uses (module 1: 0-2,
# module 2: 3-5, feeder: 15). Starting angles from the build video with Wider servo travel on
# (500-2500 us): Mault's "90 %" closed is about 155 here, open about 50; the pusher is 90 in the
# middle, about 70 left and 110 right (2026-11-29). Set each one on the Calibrate page
# (/machine/calibrate) once the horns are on: what's saved there wins over these.
SERVOS_MAULT = {
    "m1_door":   (0, {"closed": 155, "open": 50}),               # module 1 floor paddle: open lets the card on to module 2
    "m1_paddle": (1, {"closed": 155, "open": 50}),               # module 1 side paddles: open out of the pusher's way
    "m1_push":   (2, {"centre": 90, "left": 70, "right": 110}),  # module 1 pusher: bins 1 (left) and 2 (right)
    "m2_door":   (3, {"closed": 155, "open": 50}),
    "m2_paddle": (4, {"closed": 155, "open": 50}),
    "m2_push":   (5, {"centre": 90, "left": 70, "right": 110}),  # module 2 pusher: bins 3 (left) and 4 (right)
}
# Sorting modules built so far (1 or 2), until the Calibrate page saves another number. Nic tests
# with one module first (2026-11-29): module 2's servos and bins 3 and 4 stay hidden until then,
# and the end bin (5) is wherever a card goes when it drops through module 1's floor.
MAULT_MODULES = 1
# Tilt-flap modules (Nic, 2026-12-08: "the pusher arms are the problem"): the pusher and the side
# paddles are gone. Two flaps lie flat under the card, hinged at their outer edges; lifting one
# tips the card off that side into its bin. Flap A (the right side, bin 2 / 4) is on the old
# pusher servo, Flap B (the left side, bin 1 / 3) on the old side-paddle servo, so the channels
# stay as they were. The Calibrate page's "Card ejector" switch picks these instead of
# SERVOS_MAULT. Starting angles from the build guide: Flap A's crank goes on at 90 and turns
# about 69 degrees, Flap B's at 35 and turns about 110 (Wider servo travel on). Set both on
# the Calibrate page: what's saved there wins.
SERVOS_MAULT_FLAPS = {
    "m1_door":  (0, {"closed": 155, "open": 50}),
    "m1_flapB": (1, {"down": 35, "up": 145}),     # module 1, left: bin 1
    "m1_flapA": (2, {"down": 90, "up": 159}),     # module 1, right: bin 2
    "m2_door":  (3, {"closed": 155, "open": 50}),
    "m2_flapB": (4, {"down": 35, "up": 145}),     # module 2, left: bin 3
    "m2_flapA": (5, {"down": 90, "up": 159}),     # module 2, right: bin 4
}
MAULT_EJECT = "flaps"          # "flaps" (the tilt-flap modules, built 2026-12-09) or "pusher", until the Calibrate page saves one
MAULT_FLAP_FOR_SIDE = {"right": "flapA", "left": "flapB"}
MAULT_FLAPS = ("m1_flapA", "m1_flapB", "m2_flapA", "m2_flapB")
# A flap lifts slowly so the card slides off instead of being flicked (the design's tests: a
# 1.5 s lift landed every card, a 0.8 s one left some behind), waits, and comes back down.
MAULT_FLAP_UP_SECONDS = 1.5
# The flap waits this long at the top before it comes back down. At 0.4 s it came down under
# cards that were still sliding off: four sort runs in a row ended with "a card is still on
# the module" (Nic, 2026-12-14: "the floor flap should stay open longer"). The Calibrate
# page saves another time ("mault_drop" in machine_settings.json).
MAULT_FLAP_HOLD = 1.5
MAULT_FLAP_DOWN_SECONDS = 0.8
MAULT_FLAP_SPEED = 60          # degrees a second for any other flap move (Calibrate page, Home)
SERVO_HOME_MAULT = {"m1_flapA": "down", "m1_flapB": "down", "m2_flapA": "down", "m2_flapB": "down",
                    "m1_push": "centre", "m2_push": "centre", "m1_paddle": "closed", "m2_paddle": "closed",
                    "m1_door": "closed", "m2_door": "closed"}
# The pushers hold too: let go after 1.5 s, a pusher is limp and its linkage, a card or a
# hand drags it off the angle it was sent to, so "Go to" a saved angle looked wrong (2026-11-30).
SERVO_KEEP_HOLDING_MAULT = ("m1_door", "m2_door", "m1_paddle", "m2_paddle", "m1_push", "m2_push",
                            "m1_flapA", "m1_flapB", "m2_flapA", "m2_flapB")
HOME_AT_STARTUP_MAULT = False  # as Mk2: guessed angles could push a part into the frame
# Mault bins: number -> (module, side). Bin 5 is the end bin: the card goes through every trapdoor.
SORT_BINS_MAULT = {1: (1, "left"), 2: (1, "right"), 3: (2, "left"), 4: (2, "right"), 5: (None, "end")}
# Timings from the Mault firmware (seconds): trapdoors open one after the other, the paddle
# opens before the pusher moves, the pusher waits at the side, the card gets time to pass.
MAULT_STAGGER = 0.025         # between two servos starting
# The floor paddle stays open this long for each module the card slides through (to the next
# module, or out the end into bin 5). The Mault firmware's 0.6 s shut the floor on a card
# that was still on its way (Nic, 2026-12-14: "the floor flap should stay open longer").
# The Calibrate page saves another time ("mault_drop" in machine_settings.json).
MAULT_SLIDE_SECONDS = 1.5
MAULT_PADDLE_SECONDS = 0.3    # paddle open this long before the pusher moves, and to shut after
MAULT_PUSH_HOLD = 0.15        # the pusher waits at the side this long before coming back
MAULT_PUSH_SECONDS = 0.3      # time the pusher gets to reach the side, and to come back
# The Mault pushers glide to each position at about this many degrees a second (cosine ease,
# MK2_PUSH_STEP steps) instead of jumping: a jump threw the arm past its angle and it settled
# 5-10 degrees off (Nic, 2026-11-30). 200 = a 45 degree stroke in about 0.23 s. 0 = jump.
MAULT_PUSHERS = ("m1_push", "m2_push")
MAULT_PUSH_SPEED = 200
# The push that throws the card into its bin is a jump all the same: glided out, the pusher
# slowed at the end of its stroke and the card stopped part way off the module (Nic,
# 2026-11-30: "pushed it too softly and it didnt fall in the bin"). Only where it comes back
# to has to be exact, so the way back to the centre still glides. True = glide out as well.
MAULT_PUSH_OUT_GLIDES = False
# Sorting on its own (sort_run.py), with what worked by hand on Nic's machine (2026-11-29/30):
# the feeder turns in short pulses and gate 1 is read in the pause after each, as the
# designer's own firmware does; one long push overshot and dragged a second card out.
MAULT_FEED_PULSE = 0.05        # feeder on this long (seconds)...
MAULT_FEED_PAUSE = 0.1         # ...then off this long, reading gate 1
MAULT_FEED_PULSED_MAX = 5.0    # no card in the gate after this long: nothing came out
# A card takes 3 to 6 pulses. When gate 1's sensor misses the card that arrived, the feeder
# went on for the whole 5 s (about 30 pulses) and pushed a pile of cards out after it, and
# the next feed did the same (Nic, 2026-12-17: "the feeder occasionally spits out a ton of
# cards"). So a feed gives up after this many pulses (the run stops after two such feeds).
MAULT_FEED_MAX_PULSES = 10
MAULT_FEED_CAP_SPEED = 0.3     # ...at this feeder speed; slower, up to twice as many (machine.feed_pulse_cap)
# With cards in the hopper, the feeder may come up empty this many times in a row before the
# run stops and asks for a look at gate 1 (an empty hopper still ends it after two).
MAULT_FEED_TRIES = 3
# The moment the gate sees the card the feeder runs backwards, pulling the next card (which has
# started to follow) back into the hopper. Without it two cards came out ("you need to pull
# back the cards when you feed one out", Nic, 2026-11-30). 0 seconds = no pull-back.
# Tuning on Nic's machine (2026-12-11/12): 0.7 s at full speed bent the cards it pulled back, and
# doubles that come out side by side aren't stopped by any pull-back (the hopper's spring screw
# sets that gap). So the pull-back is short and gentle: just enough to bring a half-out card home.
# A 0.03 s pulse jammed; keep 0.05.
MAULT_PULLBACK_SECONDS = 0.3
MAULT_PULLBACK_SPEED = 0.5
# Before every card the module is put back, one part at a time: pusher to the centre, paddles
# shut, trapdoor shut ("everything to recenter before feeding a new card", Nic, 2026-11-30).
# One at a time because the 5 V supply sags when two servos start together.
# A part that stands there already (after a drop they all do) is told again but not waited
# for: only time since the last real move counts (2026-12-25: 1.4 s a card went by here).
MAULT_RECENTRE_PAUSE = 0.3     # between two parts that move
MAULT_RECENTRE_SETTLE = 0.8    # since the last part moved, before the feeder turns
# The camera gets this long to read a card; then it waits for a decision (or goes to the
# unread bin). 3 s left 6 in 10 unread (Nic, 2026-12-14). 6 s still lost cards on the Pi:
# one look takes it about a second, and a card that needs the bars dimmed (SORT_FOIL_AFTER)
# was read 5 s in or not at all (2 of 5 read at 4.7 and 5.2 s, 3 of 16 unread, same evening).
MAULT_READ_SECONDS = 10.0
# While a sort run waits for a card's name the scanner works for that card alone (2026-12-14):
# * a card not read yet is looked at again in the very next picture, for SORT_EAGER_SECONDS
#   after it landed (it used to wait RECHECK_SECONDS, 2 s, between looks: three looks in the
#   6 s it gets);
# * a look that reads nothing gives up after SORT_LOOK_SECONDS and takes a new picture, and
#   each later look at the same card gets that much longer (0.6, 1.2, 1.8 s...): the first
#   pictures of a card are often blurred or badly lit, and one look at such a picture used
#   to take the Pi 2-3 s of the 6;
# * a card read while the stock pictures that tell its printing from its look-alikes were
#   still on their way waits up to SORT_PRINTING_WAIT more for them, then is saved as read.
SORT_EAGER_SECONDS = 12.0
SORT_LOOK_SECONDS = 0.6
# A sort run's first looks at a card skip the slow edge search (seconds on the Pi).
SORT_QUICK_LOOKS = 1
# A sort run reads each card's small print and looks at its shine before saving it: foil or
# not, and the exact printing (card_details.py).
SORT_CARD_DETAILS = True
# A card nobody has a current store price for (the site hasn't seen it, and no price was
# found for it today) is asked about at the stores before its bin is chosen (price_now.py).
# The run waits this many seconds for them at most, then goes by what it has. 0: never asks.
SORT_PRICE_SECONDS = 4.0
SORT_CHECK_CARD_GONE = False  # let the scanner look whether the card has left the module (left_share) and act on it. Off, it isn't measured either: the look cost every card a second
CARD_GONE_SHARE = 0.2      # ...this much of where cards lie still looking different from the bare module = it's still there
CARD_GONE_SETTLE = 0.6     # ...seconds before that look, for the flaps and doors to be back
GATE_OVERRULE_SHARE = 0.08  # gate 1 reads a card after a drop, but less than this of where cards lie differs from the bed shown bare (Bed is empty): the card has gone
SORT_RUNS_KEPT = 40        # a record of this many sort runs is kept on the sorter (run_log.py); 0: none
# A card not read SORT_SLIDE_AFTER seconds after it landed has a card-sized outline slid
# over where cards lie until it reads (recognize.slide_search, Scanner.read_by_slide): on
# the black module a black-bordered card's own edge is often never found (2026-12-20: 8 of
# 79 clear cards unread, all read this way). At most SLIDE_SECONDS for each slide (about
# 4 s on the server, 2-3 times that on the Pi: only cards not read the usual way pay it).
SORT_SLIDE = True
# A card read in a run gets SORT_CONFIRM_LOOKS more looks (within SORT_CONFIRM_SECONDS)
# that must say the same before it is saved and binned; if as many say something else, it
# isn't read yet and the run keeps looking. Nic, 2026-12-20: look again a couple of times.
SORT_CONFIRM_LOOKS = 2
SORT_CONFIRM_SECONDS = 4.0
SORT_SLIDE_AFTER = 1.5
# The recognizer network looks first, at a few places around where cards lie (about 2 and
# 5 mm away); two of them must read sure as the same card. On real sorter pictures an
# outline up to 7 mm off still read right 7 times in 10 and never wrong (2026-12-25).
# A place only counts when it is this alike and this far ahead: of 391 looks at bare bed and
# at wrong places none reached both (the closest: 0.64 alike, or 0.13 ahead), and half the
# looks at a card lying up to 5 mm off did.
SLIDE_NETWORK_LEAST = 0.62
SLIDE_NETWORK_MARGIN = 0.10
# Only when it can't tell is the fingerprint's slower slide done.
SLIDE_NETWORK_STEPS = (0.0, 0.035, 0.075)   # how far from there, as a share of the card's width
SLIDE_NETWORK_SECONDS = 2.0
SLIDE_SECONDS = 20.0
SORT_READ_NAMES = True     # a card its art didn't read is read by its name before it counts as unread (card_name.py)
NAME_READ_SECONDS = 6.0    # ...for at most this long
NAME_MAX_DISTANCE = 125    # ...and only when the picture isn't further than this from a printing of that name
# A card not read after this long is looked at under one light bar at a time, the two
# pictures put together without the shine (Scanner._two_light_picture); the bars are only
# dimmed (SORT_FOIL_AFTER) if that doesn't read it either.
SORT_TWO_LIGHT_AFTER = 2.0
SORT_TWO_LIGHT_DIM_AFTER = 6.5
TWO_LIGHT_SETTLE = 0.3        # from switching bars to a picture lit by the new one
SMALL_PRINT_SECONDS = 1.5     # how long reading one card's small print may take
SORT_PRINTING_WAIT = 1.5
# A card not read in that time stays in module 1, and the run waits for you on the Machine page
# (Look again, Unread bin, Stop), so no card goes into a bin without being saved (Nic,
# 2026-12-14). False: push it into the unread bin at once and carry on.
MAULT_HOLD_UNREAD = True
# After a push or a flap tip, gate 1 has this long to see the card gone. 1 s stopped a run
# with "a card is still on the module" while the card was still sliding off the flap: a
# moment later gate 1 read clear and the module was empty (2026-12-15).
MAULT_CLEAR_SECONDS = 3.0
MAULT_EMPTY_SHARE = 0.25       # after a push, this much of module 1 looking different from before the card = it's still there
MAULT_EMPTY_SETTLE = 0.4       # s standing still before that picture
# Tips (or pushes) at one card before the run stops with it still there. 2 stopped a run about
# every 40 cards on a card that slid off on a third tip (2026-12-15).
MAULT_DROP_TRIES = 3
# The pusher's camera check (pusher_check.py; Nic, 2026-11-30). The pusher is a cheap servo on a
# printed linkage and weak 5 V power: even gliding it can come back a few degrees off centre, and
# the horn can slip a tooth. There is a green Sharpie dot on each pusher finger where it shows
# through its slot in the top plate; the camera over module 1 looks at the dots after every card
# and the pusher is nudged back when it stands off centre. Where the dots are in the picture is
# learned with Camera calibrate on the Calibrate page, never written here: the camera gets moved
# and swapped.
# A third green dot on the plate between the slots, which doesn't move, is what lets the check
# nudge: without it a camera knocked along the slots looks like a pusher that turned, so the check
# only watches and reports.
PUSHCAM_HUE = (0.30, 0.55)        # the dots' colour as a share of the colour wheel (green Sharpie photographs dark teal)
PUSHCAM_MIN_SAT = 0.25            # grey plastic and white card borders are below this
PUSHCAM_MIN_VAL = 0.20            # the slot itself is near black
PUSHCAM_DOT_SHARE = (0.000004, 0.0004)  # a dot's share of the whole picture (8-830 px at 1080x1920; today's are about 88)
PUSHCAM_TOLERANCE = 3.0           # degrees off centre that are left alone (the fault being fixed is 5-10)
PUSHCAM_TRIES = 3                 # nudges per check at most: more only hammers a pusher that can't get there
PUSHCAM_MAX_TRIM = 15.0           # trim + nudge never past this, either way: further off is a slipped horn, not drift
PUSHCAM_LEARN = 0.3               # share of a nudge that is kept as trim, so a one-off miss doesn't pull every card after it
PUSHCAM_SETTLE = 0.1              # s standing still before the picture (on top of MAULT_PUSH_SECONDS)
PUSHCAM_NUDGE_SETTLE = 0.3        # s after a nudge before looking again
PUSHCAM_FRAME_SECONDS = 0.5       # wait at most this long for a picture, else skip the check for this card
PUSHCAM_STEADY = 1.0              # two looks must agree within this many degrees before anything moves
PUSHCAM_OFF_TRACK = 1.0           # a dot this many dot-widths off its learned line = the camera moved
PUSHCAM_FAR = 30.0                # a dot is still looked for this many degrees past the ends of the sweep (a pusher jammed far out)
PUSHCAM_SKIPS_WARN = 5            # this many checks in a row not done: say so
PUSHCAM_MIN_ANGLES = 4            # Camera calibrate: a dot has to show at this many stops of the sweep to be learned
PUSHCAM_EDGE_SHARE = 0.6          # Camera calibrate: a dot smaller than this share of its usual size is half under the plate
PUSHCAM_SWEEP_STEP = 4            # Camera calibrate: degrees between pictures
PUSHCAM_SWEEP_SETTLE = 0.4        # Camera calibrate: s standing still before each picture
MAULT_FEEDER_CHANNEL = 15     # the feeder's 360 degree (continuous) servo
# The Mault sorter's card sensors (hardware/mault/MAULT.md): the same TCRT5000 modules and Pi pins
# as Mk2's bin sensors, moved. One looks into the hopper, one into each module's gate. They read
# once "Bin-full sensors (TCRT5000) are wired" is on, on the Machine health page (as Mk2's did).
MAULT_GATE_PINS = {"hopper": 16, 1: 20, 2: 21}
MAULT_ARRIVAL_CLEAR = 0.3     # gate 1 clear this long, then a card in it = a new card (the scanner starts afresh)
MAULT_ARRIVAL_POLL = 0.03     # how often gate 1 is read for that
# A count from gate 1 only starts the table afresh once the camera has seen the picture change
# since the last card was saved (a card leaving, a new one sliding in): a gate that flickers
# while a card lies still under the camera made the scanner save that one card again and
# again (Nic, 2026-12-14). The change is a mean grey difference of ARRIVAL_MOTION_LEVEL
# between pictures, and a count waits ARRIVAL_WAIT seconds for it before it's dropped.
ARRIVAL_MOTION_LEVEL = 4.0
ARRIVAL_WAIT = 3.0
MAULT_GATE_TIMEOUT = 3.0      # wait this long at most for a card to reach its module's gate
MAULT_FEED_MAX_SECONDS = 3.0  # "Feed to the gate" turns the feeder this long at most, waiting for gate 1 to see a card
# Mault's own app sets its servos in percent: PCA9685 ticks 120 (0 %) to 490 (100 %) at 50 Hz
# (one tick is 1e6 / 50 / 4096 = 4.88 us). The Calibrate page shows each angle in that percent
# too, so the numbers in Mault's build video can be matched.
MAULT_PERCENT_TICKS = (120, 490)
# Mk2's power relay (MK2.md, Power): servos, feeder motor and lights get their 5 V through it.
# The app closes it (pin high, the module's trigger jumper on HIGH) when it starts on Mk2; when
# the app stops the pin lets go, the module's pull-down opens the relay and everything goes dark.
# Nic's Mk2 runs without the relay (2026-11-25): this pin (header pin 15) drives the motor
# driver's EEP (sleep) input instead, so the feeder wakes once the app has started. Keep it on.
RELAY_PIN = 22
# Servo pulse widths in microseconds for 0 and 180 degrees. The first is ServoKit's
# default, which turns an MG90S only about 130-140 real degrees. "Wider servo travel" on
# the Machine page switches to the second for about the full 180 (some cheap servos buzz
# at the very ends of it). 90 is 1500 in both, so horns fitted at 90 stay where they are.
SERVO_PULSE = (750, 2250)
SERVO_PULSE_WIDE = (500, 2500)
SERVO_WIDE_TRAVEL = True       # until the Machine page's switch is saved (the angles above need it)
# Mk2's bin sensors (hardware/mk2/MK2.md, Pin map), read by the Machine health page. Each bin
# has a TCRT5000 "bin full" module looking through the slot in its back wall, and can have an
# A3144 hall sensor under it that sees the bin's magnet ("bin in"). Until they're wired, the
# page shows them as not connected (turn on "Bin-full sensors (TCRT5000) are wired" there once they are). Power the
# TCRT5000 modules from the Pi's 3.3 V (pin 1 or 17), never 5 V: their DO pin then gives the
# Pi 3.3 V too.
BIN_FULL_PINS = {1: 16, 2: 20, 3: 21, 4: 12}
BIN_SEATED_PINS = {1: 5, 2: 6, 3: 13, 4: 26}
BIN_FULL_ACTIVE_LOW = True     # a TCRT5000's DO goes low (its second LED lights) when it sees cards close by
# A sort run won't drop a card into a bin whose full sensor sees cards: it waits, stop bar up,
# until the bin is emptied (Carry on) or the card goes to the unread bin. "Full" means every
# one of BIN_FULL_SAMPLES reads, BIN_FULL_SAMPLE_GAP seconds apart, saw cards, so a card
# falling past the sensor doesn't count.
BIN_FULL_SAMPLES = 5
BIN_FULL_SAMPLE_GAP = 0.05
BIN_SEATED_ACTIVE_LOW = True   # an A3144 pulls low with a magnet over it
# True: a sort run checks the fitted bin sensors before every card and stops, with nothing on
# the bed, when a bin is full or out. Off by default: the sort run already waits at a full bin
# with the card on the bed (Carry on, or send it to the unread bin). A bin only counts as full
# (or out) when this many readings this many seconds apart agree, so a falling card doesn't.
SORT_STOP_WHEN_BIN_FULL = False
BIN_CONFIRM_READS = 3
BIN_CONFIRM_GAP = 0.1
# Saved servo angles outside this range warn on the Machine and Machine health pages: a servo
# pushed to its own stop at 0 or 180 strains and wears out (a level 1 pusher did, 2026-11-24).
SERVO_SAFE_RANGE = (10, 170)
# The feeder's N20 motor, through the DRV8833 driver: Pi GPIO17 to IN1, GPIO27 to IN2.
FEEDER_PINS = (17, 27)
# How fast the feeder turns (0-1) and how long one push lasts (seconds).
FEEDER_SPEED = 1.0
FEEDER_SECONDS = 1.2
# "Feed one card" on the Machine page runs the motor while watching the camera, and stops
# it the moment a card lands in this box: [x0, y0, x1, y1] as shares of the camera picture
# (after Rotate and Crop), a band across the bed just above the stop teeth. Set it on the
# Machine page; this is only the starting guess. See mtgscanner/feed_watch.py.
FEED_ZONE = (0.2, 0.62, 0.8, 0.70)
FEED_LAND_SHARE = 0.25       # this much of the box looking different = a card is there
FEED_DIFF_LEVEL = 30         # grey levels (0-255) a pixel must change by to count
FEED_MAX_SECONDS = 3.0       # give up (motor off) if no card has landed by then
FEED_PINS_UP_SECONDS = 1.0   # a feed waits until the stop pins were sent up at least this long ago
# (0.6 until 2026-11-09: Nic saw cards fed before the pins were fully up; the servos share
# the 5 V supply with the feeder motor and move slower when it sags)
FEED_SETTLE_SECONDS = 0.8    # then wait this long to see where it came to rest
FEED_LATE_SECONDS = 0.6      # a feed that saw nothing land looks at least this long for a late card
# After a card lands, the wheels turn backwards this long: the next card, which they drove
# part way out of the slot behind the first (they touch it as soon as the first card's tail
# passes them), goes back into the hopper instead of hanging over the landed card and
# pinning it on the bed. Seen in the 2026-11-05 camera tests. 0 turns it off.
FEED_BACKOFF_SECONDS = 0.25
# A feed that brings nothing to the bed (or leaves a card held in the slot) gets one more
# push at this speed before the sort run counts it as empty. None turns it off.
FEED_RETRY_SPEED = 1.0
# Before that back-off, the wheels keep pushing forwards this long after the camera saw
# the card land, so the card's tail clears the gate and the card is free on the bed: a
# card stopped with its tail still under the gate stays short of the stop pins, and a
# back-off then drags it back up (2026-11-07). Both are saved from the Machine page
# ("feeder": {"push", "backoff"} in machine_settings.json); these are the starting values.
FEED_PUSH_SECONDS = 0.1
FEED_BACKOFF_MAX = 2.0
# A card held in the slot (the gate set too tight) shows on the bed above the landing
# zone and stops moving while the motor runs on. When the part of the picture from
# FEED_STUCK_TOP (share of the height) down to the zone has something in it that hasn't
# moved for FEED_STUCK_SECONDS, the motor stops and the feed says "stuck" (2026-11-07:
# the motor ground on for the full 3 s with the card 25 mm short of the pins).
# When the stop is at the right end of the bed box (Mk2, cards come in from the left), the
# part watched is the bed to the left of the zone instead.
FEED_STUCK_TOP = 0.3
FEED_STUCK_SECONDS = 1.5      # (0.6 until 2026-11-26: a card that only hesitates is not stuck)
FEED_STILL_SHARE = 0.02      # frame-to-frame change below this = the card isn't moving
# Dropping a landed card into a bin (Machine.drop, the Machine page's "Sort to bin" buttons,
# and POST /api/machine/sort_one, which feeds a card first). Bins 1 and 3 are the tilted
# tray's sides; bin 2 is under the trapdoors. The stop pins drop first and the card slides
# onto the level tray (1-2 s, up to 4 s for a foil, 2026-11-06 camera tests), so the pins
# stay down SORT_PINS_SECONDS; then the doors open, or the chute tilts to the side for
# SORT_TILT_SECONDS. The chute is sent its angle again every second so it doesn't sag.
SORT_BINS = {1: "left", 2: "centre", 3: "right"}   # bin number: chute position
# The Bins page also has bin 0 ("Unknown price", the rules' usual fallback), which the
# machine has no tray for: the sort run (sort_run.py) drops those cards, and the cards the
# scanner couldn't read, into this real bin instead.
SORT_FALLBACK_BIN = 1
# The sort run gives the scanner this long to recognize a card on the teeth. A card not
# read after SORT_FOIL_AFTER seconds gets a second look with the light bars dimmed to
# SORT_FOIL_BRIGHTNESS percent (foils glare under the bars and hide their art; 2 of 2
# misses on 2026-11-06 were foils); the lights go back up before the drop.
SORT_RECOGNIZE_SECONDS = 8.0
SORT_FOIL_AFTER = 3.0
SORT_FOIL_BRIGHTNESS = 8
SORT_LIGHTS_SETTLE = 1.0   # seconds after the bars come back up, before the drop
# A card still not read after that waits on the bed with the pins up for you to choose
# (Nic, 2026-11-07: "I only want the pins to fall when the card is recognized"). True
# drops it into the fallback bin at once instead, as before.
SORT_DROP_UNREAD = False
# The run warns when this many cards have gone to one bin since it started (the centre
# bin held about 20 before cards piled up on the doors, 2026-11-06).
SORT_DOUBLE_MIN_SIZE = 0.8   # a double feed needs two outlines at least this close in size
SORT_BIN_WARN = 15
SORT_DOOR_BIN = 2             # the bin under the trapdoors
SORT_PINS_SECONDS = 3.0       # pins down at most this long before the doors open / the tilt goes on
SORT_PINS_MIN_SECONDS = 0.5   # and at least this long; sort_one goes on as soon as the camera sees the card leave
SORT_OVER_SECONDS = 0.3       # a card gone from the landing band sooner than this after pins down never rested
                              # on the teeth: it went over them (the feed was too fast)
SORT_DOORS_SECONDS = 2.5      # trapdoors open this long
SORT_TILT_SECONDS = 2.0       # bins 1 and 3: tilted this long for the card to slide off
# Then the tray rocks back half way and tilts again this many times, so a card that stuck
# on the tray (a foil, a curled card) really falls (Nic, 2026-11-07). 0 turns it off.
SORT_PINS_UP_BEFORE_TILT = True   # bins 1 and 3: pins back up before the tray tilts
SORT_PINS_UP_SETTLE = 0.3        # and this long for them to rise
SORT_TILT_SHAKES = 2
SORT_SHAKE_SECONDS = 0.4
SORT_SHAKE_EXTRA = 6.0       # each shake tilts this many degrees further than the saved tilt      # each half-way-back and each tilt again lasts this long
SORT_RETRIES = 1              # drop again this many times if the camera still sees the card
# After a drop, the card counts as gone when less than this share of the picture
# (SORT_CHECK_ZONE, shares like FEED_ZONE: the view below the slot, bed to tray) still looks
# different from the empty bed before the feed. A card is about a tenth of the view, so a
# card the pins pushed up or turned stays well above this, which the landing band missed.
# It starts below the feeder slot: a card left half out of the slot by an empty feed
# (about a fifth of its length over the bed) changed the top of the view and stopped 3
# runs with "still on the bed" on an empty bed (2026-11-08). A card at the bar fills y 0.20-0.79.
SORT_CHECK_ZONE = (0.05, 0.22, 0.95, 0.95)
SORT_GONE_BOX_SHARE = 0.18  # the same inside the saved bed box (used when one is saved): empty 0.03-0.06, card 0.6
SORT_GONE_SHARE = 0.08     # 0.05 called an empty bed "still there" (0.055-0.058) under the rail light, 2026-11-06

# --- The light bars (lights.py) --------------------------------------------
# 5 V addressable RGB bars (WS2812, "3-pin ARGB"). Their data wire goes to GPIO10 (pin 19),
# the SPI MOSI pin, so SPI has to be on (the Lights page has a button for it). Color,
# brightness, effect and how many LEDs there are are set on the Lights page (/lights).
LIGHTS_SPI = (0, 0)            # /dev/spidev0.0
LIGHTS_SPI_HZ = 6_400_000      # 8 SPI bits for each LED bit, at the LEDs' 800 kHz
LIGHTS_ORDER = "GRB"           # the order WS2812 LEDs take their colors in
LIGHTS_COUNT = 14              # a 14-LED piece of 60 LEDs/m strip behind the fascia slots; set it on the Lights page
# The card light: LEDs chained after the status lights, 5 in each scan bed wall's groove.
# They stay one steady color (white) for the camera and never flash. Set on the Lights page.
LIGHTS_CARD_COUNT = 10
LIGHTS_CARD_BRIGHTNESS = 60    # percent
# The bars share the 5 V supply with the Pi, servos and feeder, so the app dims them if
# they'd draw more than this (full white is about 60 mA per LED).
LIGHTS_MAX_AMPS = 1.0
LIGHTS_REFRESH_SECONDS = 1.0   # the same colors go out again this often, so a strip powered late still lights

# The machine camera straightens its own picture (auto_straighten.py) from the cards it
# recognizes for sure: it needs AUTO_STRAIGHT_SAMPLES of them (keeping the latest
# AUTO_STRAIGHT_KEEP), leaves out outlines with a corner more than AUTO_STRAIGHT_MAX_CORNER
# degrees off square, proportions more than AUTO_STRAIGHT_MAX_SHAPE off a card's, or
# within AUTO_STRAIGHT_EDGE of the picture's sides (the light bars), and refuses a
# correction that turns an edge more than AUTO_STRAIGHT_MAX_TURN degrees or stretches it
# more than AUTO_STRAIGHT_MAX_STRETCH (measured 2026-11-07: the camera is about 1° and
# 3 % off). On by default; the Scan page can turn it off.
AUTO_STRAIGHTEN = True
AUTO_STRAIGHT_SAMPLES = 8
AUTO_STRAIGHT_KEEP = 25
AUTO_STRAIGHT_MAX_CORNER = 8.0
AUTO_STRAIGHT_MAX_SHAPE = 0.12
AUTO_STRAIGHT_EDGE = 0.04
AUTO_STRAIGHT_MAX_TURN = 3.0
AUTO_STRAIGHT_MAX_STRETCH = 0.08
AUTO_STRAIGHT_MIN_MOVE = 0.002
