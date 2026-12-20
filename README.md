<h1 align="center">SortR</h1>

<p align="center">
  <b>A Magic: The Gathering card scanner, collection manager and sorting machine.</b><br>
  A camera reads each card, SortR works out exactly which printing it is and what it's worth
  in Canadian dollars, saves it to your collection and drops it into the right bin.
</p>

<p align="center">
  <a href="https://github.com/OutMyFocus/SortR/actions/workflows/mtg-sorter-image.yml"><img alt="Tests and Docker image" src="https://github.com/OutMyFocus/SortR/actions/workflows/mtg-sorter-image.yml/badge.svg"></a>
  <a href="https://github.com/OutMyFocus/SortR/actions/workflows/sortr-panel-apk.yml"><img alt="Tablet app" src="https://github.com/OutMyFocus/SortR/actions/workflows/sortr-panel-apk.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="Flask" src="https://img.shields.io/badge/Flask-3-000000?logo=flask">
  <img alt="OpenCV" src="https://img.shields.io/badge/OpenCV-4-5C3EE8?logo=opencv">
  <img alt="Raspberry Pi 5" src="https://img.shields.io/badge/Raspberry%20Pi-5-C51A4A?logo=raspberrypi">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-green"></a>
</p>

<p align="center">
  <img src="docs/screenshots/tour.gif" alt="A tour of SortR: the Home page, the Collection page and the Bins rule builder" width="900">
</p>

<p align="center">
  <b>Free and open source.</b> No card limits, no ads, no subscription, and your collection stays on your own computer.<br>
  <a href="#try-it">Try it</a> · <a href="#quick-start">Install it</a> · Coming from ManaBox, Moxfield, Archidekt, Deckbox, Dragon Shield or a spreadsheet? Bring your list in on the Collection page.
</p>

## What it does

- **Recognizes any card from a camera picture.** It finds the card, straightens it and
  fingerprints it with perceptual hashes, then matches it against all 108,000 printings on
  Scryfall. Reprints with the same art are told apart by comparing the set symbol and the
  small print.
- **Prices it in Canadian dollars**, for that exact printing and finish, from Montreal game
  stores first (Face to Face Games, Card Brawlers, L'Univers de la Carte), then Scryfall's
  US price at the Bank of Canada's exchange rate.
- **Sorts the physical cards.** A Raspberry Pi 5 drives the servos of a 3D-printed sorter
  and drops each card in a bin. What goes in which bin is set with a rule builder (price,
  colour, type, rarity, the cards your decks need...), no code needed.
- **Manages the collection** in a web app that works on a computer, a phone (installable,
  scans with the phone's own camera) and a tablet: collection with charts and exports to
  Moxfield, ManaBox, Archidekt and TCGplayer, set completion, decks with a Commander deck
  builder and upgrade paths, wishlist, trade binder, trades between members, a life counter
  and game log, Magic news, and collector boosters ranked by their chase cards.
- **Has accounts**: each person gets their own collection, with roles and permissions.
- **Never loses your cards**: a checked backup every day, before every update and before
  every restore, the last good one shown on Home, and 30 days of **Recently deleted** to put
  back a card deleted by mistake.
- **Helps you sell**: a sell-tiers bin setup (bulk, in-between, list singly, ship tracked),
  sell lists for Card Kingdom and Mana Pool, and scan-out: run the sold pile through the
  sorter and it comes off the collection.
- **Tells you what matters** on your phone, in Discord or through ntfy: wishlist deals,
  trade offers and the sorter's news.
- **Looks after itself**: health checks, self-updates and a machine health page. No sorting
  machine? One switch hides its pages.

<table>
  <tr>
    <td width="70%"><img src="docs/screenshots/collection.png" alt="Collection page with value chart, breakdown and most valuable cards"></td>
    <td width="30%"><img src="docs/screenshots/phone_home.png" alt="SortR on a phone"></td>
  </tr>
  <tr>
    <td align="center"><sub>Collection: value over time, breakdown, most valuable cards</sub></td>
    <td align="center"><sub>On a phone, installed as an app</sub></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/bins.png" alt="Bins page: rule builder and ready-made setups"></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><sub>Bins: pick a ready-made setup or build your own rules, and see the split before saving</sub></td>
  </tr>
</table>

## How it fits together

```mermaid
flowchart LR
    subgraph Machine["Sorting machine"]
        CAM["Pi Camera Module 3"] --> PI["Raspberry Pi 5<br/>SortR app"]
        PI --> SERVO["PCA9685 servo board<br/>trapdoors and flaps"]
        SENS["Feed and bin-full sensors"] --> PI
        PI --> LED["WS2812B light strip"]
    end
    subgraph Server["Home server (Unraid, Docker)"]
        APP["SortR app<br/>Flask + SQLite + CSV"]
    end
    PI <-->|"machine API"| APP
    APP -->|"card data, prices"| EXT["Scryfall<br/>Montreal stores<br/>Bank of Canada"]
    WEB["Browser and phone<br/>(installable web app)"] --> APP
    TAB["SortR Panel<br/>React Native tablet app"] --> APP
    KIN["Kindle<br/>KOReader plugin"] --> APP
    GH["GitHub Actions"] -->|"tests, then multi-arch image"| REG["ghcr.io"]
    REG -.->|"auto-update"| PI
    REG -.->|"update"| APP
```

The same Docker image runs on the home server (amd64) and the Pi (arm64), so both always run
the same version. Every push to `main` runs the tests first, and only a passing build is
published.

## Tech stack

| Part | Built with |
|---|---|
| Card recognition | Python, OpenCV, ImageHash (perceptual hashing), NumPy, SQLite fingerprint database |
| Web app and API | Flask, vanilla JavaScript, installable web app (PWA) with Web Push notifications |
| Tablet control panel | React Native (Expo), TypeScript, Node test runner |
| E-reader page | KOReader plugin in Lua |
| Machine | Raspberry Pi 5, Camera Module 3, PCA9685 + MG90S servos, TCRT5000 sensors, WS2812B LEDs |
| Hardware design | OpenSCAD, Bambu Studio projects for a Bambu A1 |
| Deployment | Docker (amd64 + arm64), GitHub Actions, GitHub Container Registry, Unraid, Cloudflare Tunnel |
| Tests | pytest (1,000+ tests), Node test runner, TypeScript type check |

## Repository layout

| Folder | What's in it |
|---|---|
| [`mtg-sorter/`](mtg-sorter/) | The SortR app: scanner, web app, machine control. **Start with its [README](mtg-sorter/README.md)** |
| [`mtg-sorter/mtgscanner/`](mtg-sorter/mtgscanner/) | The Python package: recognition, prices, collection, decks, accounts, machine |
| [`mtg-sorter/webui/`](mtg-sorter/webui/) | The web pages, styles and scripts |
| [`mtg-sorter/tests/`](mtg-sorter/tests/) | The test suite |
| [`mtg-sorter/hardware/`](mtg-sorter/hardware/) | 3D models, print files and picture guides for every machine version |
| [`mtg-sorter/deploy/`](mtg-sorter/deploy/) | Raspberry Pi setup, services, Unraid template, Kindle plugin |
| [`sortr-panel/`](sortr-panel/) | The React Native control panel for a tablet next to the machine |

## Try it

You don't need the machine to use SortR. A webcam or a phone is enough to scan cards, price
them and manage your collection. The sorting machine is optional.

**With Docker** (a home server, a NAS, a Raspberry Pi, or your own computer):

```bash
docker run -d --name sortr --restart unless-stopped -p 5000:5000 \
  -v "$PWD/sortr-data":/data ghcr.io/outmyfocus/mtg-sorter:latest
```

Then open http://localhost:5000. The first time, open **Maintenance** and press
**Download every card** so it can recognize every printing (30 to 60 minutes; scanning works
while it runs). Unraid users: [step-by-step setup](mtg-sorter/deploy/UNRAID.md).

**From source**, if you want to change the code: see the quick start below.

Want a public demo with sample cards, changes off? Run a second container with `MTG_DEMO=1`
([how](mtg-sorter/deploy/UNRAID.md#a-public-demo-optional)).

## Quick start

You need Python 3.11 or newer.

```bash
git clone https://github.com/OutMyFocus/SortR.git
cd SortR/mtg-sorter
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python build_db.py --sets blb      # a card database with one set, to try it out
python app.py                      # then open http://localhost:5000
```

No webcam? `python app.py --demo path/to/photos` uses photos instead. On a home server, run the
Docker image `ghcr.io/outmyfocus/mtg-sorter` ([setup](mtg-sorter/deploy/UNRAID.md)). The full
guide, every page explained, is in [`mtg-sorter/README.md`](mtg-sorter/README.md).

### Run the tests

```bash
cd mtg-sorter && python -m pytest -q
cd sortr-panel && npm ci && npm test
```

## The machines

| Version | Status |
|---|---|
| Mk1: feeder, tilting scan bed, trapdoors, own enclosure | Built and run; retired after its tilting bed broke |
| Mk2: screwless rebuild with slide-in modules | Built and run; kept for reference ([MK2.md](mtg-sorter/hardware/mk2/MK2.md)) |
| Mault sorter with SortR's own electronics and tilt-flap modules | **Current machine** ([MAULT.md](mtg-sorter/hardware/mault/MAULT.md)) |

## Development log

How the project was built, week by week, with pictures: [DEVLOG.md](mtg-sorter/DEVLOG.md).

## Roadmap

- Full sort runs on the Mault sorter with the tilt-flap modules
- More bins with a third sorting module
- Better recognition of foils under glare and of non-English cards

## Feedback and support

SortR gets better from what people tell me, so please do:

- [Report a problem](https://github.com/OutMyFocus/SortR/issues/new?template=bug.yml) or
  [suggest an idea](https://github.com/OutMyFocus/SortR/issues/new?template=idea.yml).
  In the app, **Settings > About SortR** has the same buttons.
- Questions, or pictures of your own build: [Discussions](https://github.com/OutMyFocus/SortR/discussions).
- Want to help with code? See [CONTRIBUTING.md](CONTRIBUTING.md).

SortR is free and stays free. If it saves you time, you can
[leave a tip](https://www.paypal.com/paypalme/nicolastsibanoulis), any amount. A star on the repo helps too.

## Licence and credits

The code in this repository is under the [MIT licence](LICENSE). Some print files come from
other designers and keep their own licences: the Mault sorter's parts (CC BY-NC-SA 4.0, not
copied here, see [MAULT.md](mtg-sorter/hardware/mault/MAULT.md)) and the Card Catalog drawers
in `mtg-sorter/hardware/bambu/`.

Card data and images come from [Scryfall](https://scryfall.com). What's in each booster pack
and its cards' prices (the Boosters page) come from [MTGJSON](https://mtgjson.com). Magic: The
Gathering is a trademark of Wizards of the Coast. SortR is a fan project, not made or endorsed
by Wizards of the Coast, Scryfall or MTGJSON.
