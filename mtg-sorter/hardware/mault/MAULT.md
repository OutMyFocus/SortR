# Mault sorter

The sorter this project runs on now. The machine is **not my design**: it's the
[TCG Card Sorting Machine](https://makerworld.com/en/models/3066180) by **@laundrysoap** on MakerWorld,
from the open [Mault](https://mault.xyz) project (see [Credit](#credit)). Its parts are not
copied into this repository: print them from the designer's page. What is different here is the
electronics: instead of Mault's own controller board and firmware, the Raspberry Pi 5 that runs
SortR drives the servo board directly, and the parts from the [Sorter Mk2](../mk2/MK2.md) are reused.

Two sorting modules give four bins plus the end bin. A third module needs three more servos.

## Credit

| | |
|---|---|
| Design | [TCG Card Sorting Machine](https://makerworld.com/en/models/3066180) by **@laundrysoap** on MakerWorld |
| Project | Mault: [mault.xyz](https://mault.xyz), [build guide](https://mault.xyz/build), [source](https://github.com/maultxyz/mault) |
| Copyright | 3D models © 2026 Kenneth Bass ([licence file](https://github.com/maultxyz/mault/blob/master/3d%20model/LICENSE)) |
| Licence, MakerWorld print files | MakerWorld Exclusive License: no commercial use, and neither the files nor changed versions may be shared outside MakerWorld |
| Licence, models in Mault's source | [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/): share and adapt with credit, not commercially, under the same licence |

The servo channels and the starting timings also follow Mault's build guide and firmware.

**What I changed on mine:** the electronics and software (a Raspberry Pi 5 with SortR in place of
Mault's controller and firmware), and some printed parts, such as tilt flaps in place of the pushers.
Changed versions of Mault's parts stay under the licence of the file they came from, not this
repository's MIT licence, and they are not shared here.
SortR is a separate project, not made or endorsed by Mault.

## What is reused, and where it goes

| Part | In the Mault sorter |
|---|---|
| Raspberry Pi 5 + SortR | The controller. Replaces Mault's ESP32 board, so print plate 14 (its holder) is not needed |
| PCA9685 servo board | Same board Mault uses; wiring to the Pi is unchanged |
| 6 x MG90S servos | Three per module: trapdoor, paddle, pusher. The parts are drawn for SG90: print one module first and test the fit. Print plate 2 has looser and tighter horns |
| 4 x TCRT5000 sensors | One in the hopper, one in each module's gate, one spare |
| Pi Camera Module 3 | Looks down from the shroud in place of a webcam |
| WS2812B light strip | Inside the shroud |
| 5 V 10 A supply + 2 Wagos | Servo board, lights (and the Pi, see Power) |

**To buy:** one 360 degree (continuous rotation) micro servo for the feeder. The Mk2's N20 motor
and DRV8833 driver have no place in the Mault feeder and are not used.

## Servo board channels

The same channels as the Mault build guide.

| Channel | Part | Positions |
|---|---|---|
| 0 | Module 1 trapdoor (`m1_door`) | closed, open |
| 1 | Module 1 paddle (`m1_paddle`) | closed, open |
| 2 | Module 1 pusher (`m1_push`) | centre, left, right |
| 3 | Module 2 trapdoor (`m2_door`) | closed, open |
| 4 | Module 2 paddle (`m2_paddle`) | closed, open |
| 5 | Module 2 pusher (`m2_push`) | centre, left, right |
| 15 | Feeder (360 degree servo) | driven by the feed buttons |

Servo power goes to the board's V+ and GND; the Pi side (3.3 V, GND, SDA, SCL) stays on header
pins 1, 6, 3 and 5.

## Pi pins

| What | GPIO | Header pin |
|---|---|---|
| Hopper sensor DO | 16 | 36 |
| Module 1 gate sensor DO | 20 | 38 |
| Module 2 gate sensor DO | 21 | 40 |
| Spare sensor DO | 12 | 32 |
| Sensor VCC (3.3 V, never 5 V) | | 17 |
| Light strip data | 10 | 19 |

The sensors pull their output low when they see a card. They are read once **Bin-full sensors (TCRT5000) are wired**
is ticked on the Machine health page.

## Bins

| Bin | Where the card goes |
|---|---|
| 1, 2 | Module 1, pushed left / right |
| 3, 4 | Module 2, pushed left / right (module 1's trapdoor opens first) |
| 5 | The end bin: every trapdoor opens |

## Power

One 5 V 10 A supply feeds a +5 V Wago and a GND Wago, and from there the servo board and the light
strip. Never use a supply with a voltage knob on the machine. The Pi can share the supply through a
USB-C plug only over short, thick wire (18 AWG): thin wire dropped it to 4.6 V and the Pi slowed
down. Until then the Pi keeps its own charger, with both on one switched power bar.

## Setting it up in SortR

Use the **Calibrate** page (Machine menu, or `/machine/calibrate`). It works on a phone.

1. **Your build**: pick how many sorting modules are built (1 while testing; module 2's servos on
   channels 3-5 and bins 3 and 4 appear when you pick 2). Wider servo travel must be on.
2. **Servos**: pick a part (floor paddle, side paddles, pusher, per module). Press **Go to closed**
   (the pusher: **Go to centre**) so the servo turns there, hold the part in place and press the horn
   on. Then for each position: slide or tap -1 / +1 until it sits right and press **Save as ...**.
   The dial shows the angle and the saved positions; the number beside it is the same angle in
   Mault's own app percent (ticks 120-490 at 50 Hz), to match the build video. Starting points with
   Wider servo travel on: paddles closed 155 / open 50, pusher centre 90 / left 70 / right 110.
3. **Feeder**: speed, direction, a timed push, and **Feed to the gate** (turns until gate 1 sees a
   card, then keeps pushing for the saved extra time).
4. **Sensors**: tick *My sensors are wired*. Each sensor's light on the page turns green while it
   sees a card, and counts every card that flicks past. Set each one with its blue screw.
5. **Camera check**: the camera learns where the pusher's green dots go, then checks the pusher after
   every card (see [Camera check](#camera-check-the-green-dots) below).
6. **Test moves**: Bin 1, Bin 2 (and 3, 4), pass-through / end bin, Feed, Home and Relax all, without
   feeding or reading a card.

## Camera check (the green dots)

The pusher is a cheap servo on a printed linkage and weak 5 V power. Even gliding, it can come back
from a push a few degrees off its centre, and the horn can slip a tooth. The camera over module 1 sees
that and puts it right (2026-11-30).

**What it does.** Right after the pusher comes back to the middle, with the card gone, the app takes
one picture and reads how far the pusher stands from its centre. Within 3 degrees it is left alone.
Further off, the pusher is nudged back and looked at again, up to 3 tries. 30 % of each nudge that
worked is kept as a **trim** that sits under every angle of that pusher from then on, so a pusher that
is off the same way every time stops needing nudges after a few cards. Trim and nudge together never
go past 15 degrees, and never take the servo outside 10-170. Your saved centre, left and right are
never changed: the page keeps showing the angles you saved. It costs about 0.15 s a card when nothing
is wrong.

**The dots.** One green Sharpie dot, about 5 mm, on each pusher finger where it shows through its slot
in the top plate. They slide along the slots when the pusher turns. A **third dot on the plate itself,
between the two slots**, is what lets the check nudge: it does not move, so if it is somewhere else in
the picture the camera was bumped, and a camera that only gave a few pixels is allowed for. Without
it, a camera knocked along the slots looks exactly the same as a pusher that turned, so the check
**only watches**: it says how far off the pusher reads, and nudges nothing and keeps no trim. Draw the
third dot, press Camera calibrate again, and it nudges.

A finger's dot does not have to show the whole swing. On Nic's module each one only shows through its
slot for about half of it (the bottom one at the low angles, the top one at the high ones), and
Camera calibrate learns each dot where it shows and reads the pusher from whichever one is in view.
Where neither shows, that check is skipped. For the check to work best, one dot should show well
inside its slot with the pusher at centre: Camera calibrate says so when the centre is right at the
end of where a dot shows.

**Camera calibrate.** The app does not know where the dots are in the picture until it has watched
them move. Do it the first time, and again whenever the camera is moved or swapped (the Camera Module
3 going in), a dot is redrawn, the horn is taken off and refitted, or Rotate is changed on the Scan
page.

1. Module 1 empty, light on, the three green dots drawn, the pusher's centre, left and right saved (step 2).
2. Press **Camera calibrate**. The side paddles open and the pusher sweeps slowly from left to right
   and back, stopping every 4 degrees for a picture. About 15 seconds.
3. Read the picture it shows. A yellow line runs along each slot where a dot slid, with a small
   circle at every stop. A green ring is where each dot sits with the pusher at centre. A blue square
   is a dot that stays put (the one on the plate). If it found nothing, the whole picture is shown
   with a red ring on every green spot the camera saw, and the message says what to check.
4. Look at the pusher itself: it now stands exactly where **Go to centre** in step 2 puts it, and
   should be straight in the middle. The camera can't know what straight is, only you can. Straight:
   press **Save**. Not straight: **Cancel**, set its centre in step 2, and press Camera calibrate again.

Nothing is saved until Save, and a result left unsaved for 15 minutes has to be done again.

A trim the check has already learned stays under the pusher during the sweep, the same as it is
under the slider and Go to centre, and Save keeps it: doing Camera calibrate again never moves the
pusher from where it was being held. To start the trim again from 0, turn the switch off first (off,
nothing is under the angles), set centre in step 2, Camera calibrate, Save, and turn it back on.

**The switch.** *Check the pusher with the camera on every card* comes on by itself the first time
Camera calibrate is saved, and can be turned off at any time; off, nothing is added under the pusher's
angles. To try it without a card, press **Bin 1** under Test moves: it runs the real check.

**What the messages mean.**

| Message | What it means | What to do |
|---|---|---|
| ... is 1.2 degrees off centre: fine. | Within 3 degrees. Nothing moved | Nothing |
| ... came back 6.8 degrees off centre after a left push: nudged it back | It was off and the nudge worked. Part of it went into the trim | Nothing. If it says this for every card, the trim is still catching up |
| Couldn't see ...'s green dots (...): check skipped, nothing moved. | No picture, a card over the slots or in the gate, lights off, a dot rubbed away, or the two dots disagreeing. The sort carries on | Nothing for a one-off. If it stays: lights, the camera on the Scan page, redraw the dot |
| The camera hasn't been able to check ... for 5 cards in a row | The same, five cards running | Look at the module and the picture on the Scan page |
| Camera calibrate needs doing again (...) | The dots are in the picture but not where they were learned: the camera moved, the picture's size changed, or centre was saved outside what was swept. Nothing is nudged | Press Camera calibrate |
| ... reads 7.3 degrees off centre, but was not nudged: with no green dot on the plate ... | It reads off, but with only the two finger dots that could just as well be a bumped camera. Nothing moved, the sort carries on | Draw a green dot on the plate between the slots, then Camera calibrate |
| ... no room left to correct it (limit 15 degrees) | More than 15 degrees off: the horn has probably slipped a tooth. **Stops the drop and a sort run** | Horn off, Go to centre, horn back on straight, Camera calibrate, look, Save. The trim it had stays under it the whole time, so straight on the bench is straight in the sort |
| ... did not move when the camera check nudged it | It was told to move and the dots stayed put (also a pusher jammed far out at one side). **Stops** | Something is holding it, or the servo has no power. Clear it, then Bin 1 under Test moves |
| ... is still 6.2 degrees off centre after 3 nudges | It moves, but doesn't settle. **Stops** | A loose horn screw, or a card caught under it. Then Bin 1 under Test moves |

After one of the three that stop, the pusher is put back where it was and no trim is kept.

**Where it shows.** The Calibrate page's Camera check panel has the last check (how far off, what was
done, the trim) and how many checks were fine, nudged, not seen or stopped. Machine health shows every
nudge and every problem as a line in its Events list (they all start with "Module 1's pusher" or
"Camera calibrate"), and shows a stopped pusher, a moved camera, a pusher read as off but not nudged,
or a run of unseen checks as a problem at the top. Checks that were fine are counted, not listed.

**Settings.** `PUSHCAM_*` in `mtgscanner/config.py`: the tolerance (3 degrees), tries (3), the limit
(15 degrees), the share kept as trim (0.3), the waits, and the dots' colour. The colour range was set
with the Brio webcam; another camera may need `PUSHCAM_HUE`, `PUSHCAM_MIN_SAT` or `PUSHCAM_MIN_VAL`
changed (if Camera calibrate finds no dots, the red rings show what it took for green). Lock the Pi
camera's focus on the Scan page so the dots stay sharp.

**Limits.** Only the centre is checked, not where the pusher stops at left and right. The reference is
only as true as the slow sweep on the day, which is why step 4 asks you to look. Without the dot on
the plate nothing is nudged at all. Left and right have to be far enough apart for the dots to slide
about four dot-widths in the picture; if not, Camera calibrate says the dots only moved so many pixels.

Not in yet: full sort runs on this machine (feeding to the first gate, scanning there and sorting
on their own). They need the built machine to place the camera and test the gate sensors.

## Sorting on its own (Start sorting)

Start sorting drives the Mault sorter the way that worked by hand (2026-11-29/30). For every card:

1. **Put the module back**, one part at a time: pusher to the centre, paddles shut, trapdoor shut, then half a
   second to settle. Nothing feeds until all three are back (the 5 V supply sags when two servos start together).
2. **Pulsed feed**: the feeder turns for a twentieth of a second, stops, and gate 1 is read; again and again until
   gate 1 sees the card (usually 7-9 pulses, about a second). One long push overshot and dragged a second card out.
3. **Pull-back**: the moment the card arrives the feeder runs backwards for about half a second, pulling the next
   card back into the hopper.
4. **Read**: the camera gets 3 seconds to read the card. A card it can't read goes to the rules' unread bin without
   waiting for anyone (the run carries on by itself).
5. **Push**: the paddle opens and the pusher jumps out to the bin's side (a jump throws the card clear; a glide was
   too soft), then glides back to the centre (so the centre stays where it was saved).
6. **Check**: gate 1 must read empty within a second, and once Camera calibrate is saved, the camera must see
   module 1 looking as it did before the card came (the gate sensor only sees one spot: cards pushed just off
   it but still lying on the module were counted as sorted). If not, it pushes once more, then stops.

It stops by itself, with the machine put back and the feeder still, when:

| Message | What to do |
|---|---|
| the hopper is empty | Load more cards and press Start again. |
| a card is still on the module after the push | Take it off. If it only moved part way, give the pusher a wider left and right on the Calibrate page; if two cards came out together, turn the hopper's spring screw 1/8 turn. |
| nothing came out twice in a row | The hopper is empty, or the bottom card isn't on the roller. |
| module 1's gate sensor is switched off | On Machine health turn on "Bin-full sensors (TCRT5000) are wired": on the Mault sorter that switch also turns on the hopper and gate sensors, and the run needs gate 1 to know when a card has arrived. |
| Module 1's pusher did not move when the camera check nudged it / is still ... degrees off centre / ... has no room left to correct it | With the camera check on, the camera saw the pusher come back off its centre and couldn't nudge it back. The pusher is put back as it was. See [Camera check](#camera-check-the-green-dots) for what each one means. |

The timings are in `config.py` (`MAULT_FEED_PULSE`, `MAULT_FEED_PAUSE`, `MAULT_PULLBACK_SECONDS`,
`MAULT_PULLBACK_SPEED`, `MAULT_RECENTRE_*`, `MAULT_READ_SECONDS`, `MAULT_DROP_TRIES`). With one module built the bins
are 1 (left), 2 (right) and 5 (the end bin); a rule naming bin 3 or 4 sends its cards to the fallback bin.
