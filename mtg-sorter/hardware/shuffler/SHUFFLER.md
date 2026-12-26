# Sleeve shuffler

**Not built.** The motorized shuffler and its Shuffler page in SortR were dropped on 2026-12-26 (the page is no longer in the app). The design is kept here for reference.

A side machine that shuffles a deck of **sleeved** cards (up to 144, single or double sleeves).
Cards slide one at a time from a sloped hopper into a 12-pocket wheel; the wheel then empties into a tray.
It runs from the sorter's Pi (same servo board, same 5 V supply) and the **Shuffler** page in SortR
(Machine > Shuffler).

![Build guide](img/shuffler_build_guide.png)

## Shuffles

- **Quick**: one round, about 5 minutes for 100 cards. Each card goes into a random pocket (8 or 9 per pocket).
- **Perfect**: two rounds, about 10 minutes for 100 cards. The Pi picks a random order for the whole deck
  (every order equally likely) and sorts the deck into it in two passes (a radix sort: round 1 by the last digit
  of each card's new place, round 2 by the first, base = square root of the deck size rounded up).
  Between the rounds, pour the tray back into the hopper and press **Continue**.
  How the cards lie inside a pocket does not matter: the result is still perfectly random
  (`tests/test_shuffler.py` checks every order of a small deck comes out equally often).

Set the deck size on the page (40, 60, 99, 100 or any number). If the hopper runs out early or still has cards
at the end, the page says so.

## Print

Open `Sleeve_Shuffler.3mf` in Bambu Studio (Bambu A1): answer **No** to "load as a single object",
don't press Arrange, support stays **off**.

| Plate | Colour | Parts |
|---|---|---|
| 1 | purple | wheel (236 mm, 12 pockets) |
| 2 | black | side plate A: axle tube, shroud, home sensor window |
| 3 | black | side plate B: motor and flap servo mounts |
| 4, 5 | black | hopper arms A and B |
| 6 | green | hopper |
| 7 | green | 4 gap gates: 0.8, 1.0, 1.2, 1.4 mm (gate 1 for single sleeves, gate 2 for double) |
| 8 | red | exit flap and tray |
| 9 | black | roller and card weight |

The STL files are in `stl/`.

## Parts

- 28BYJ-48 5 V stepper + ULN2003 board (wheel)
- 360 (continuous) micro servo, SG92R size (roller), with 2 O-rings 27 x 3.1 mm
- MG90S servo (flap)
- 2 x TCRT5000 sensor modules (home mark, cards in the hopper)
- Screws: 6 x M3x16, 6 x M3x12, 2 x M3x6, 4 x M2x8; 2 zip ties

## Wiring

![Wiring](img/shuffler_wiring.png)

| Part | Goes to |
|---|---|
| ULN2003 IN1, IN2, IN3, IN4 | GPIO18, 23, 24, 25 (pins 12, 16, 18, 22) |
| ULN2003 + and - | the 5 V Wagos (never 12 V) |
| Roller servo | servo board channel 8 |
| Flap servo | servo board channel 9 |
| Home sensor DO | GPIO4 (pin 7) |
| Hopper sensor DO | GPIO19 (pin 35) |
| Both sensors VCC | 3.3 V (pin 1), never 5 V |

The pins can be changed in `config.py` (`SHUFFLER_STEP_PINS`, `SHUFFLER_HOME_PIN`, `SHUFFLER_HOPPER_PIN`).

## First test

On the Shuffler page, Test the parts, in this order: **Home**, **Pocket 1 to the hopper**, **Feed one card**,
**Open the flap**. Wheel turns the wrong way or the roller pulls cards back? Press the matching button under
Settings. Speeds, servo angles and timings are under Settings too and are kept in `data/shuffler.json`.

## Changing the design

The parts are made in Python (`cad/`, needs `manifold3d trimesh shapely numpy`):

```
python3 cad/export.py stl                  # every part, turned for printing
python3 cad/make3mf.py stl Sleeve_Shuffler.3mf
python3 cad/check.py                       # parts don't overlap, wheel and flap turn freely
python3 cad/draw_guide.py img              # the build guide and wiring pictures
```
