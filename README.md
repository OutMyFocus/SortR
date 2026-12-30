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
  <b>Free and open source.</b> No card limits, no ads, no subscription, and your collection stays on your own computer.<br>
  <a href="#what-the-machine-does">The machine</a> · <a href="#what-the-app-does">The app</a> · <a href="#try-it">Try it</a> · <a href="#how-it-fits-together">How it works</a> · <a href="mtg-sorter/DEVLOG.md">How it was built</a>
</p>

<p align="center">
  <img src="docs/sorter_cycle.webp" alt="The sorter with its yellow, green and purple bins: a card lands under the camera, is read, and tips off to the left" width="270">
  <img src="docs/sorter_card_in.webp" alt="Close-up from above: a card slides out of the feeder and stops under the camera" width="360">
</p>
<p align="center"><sub>One card at real speed, from the feeder to its bin, and a close-up of a card sliding in under the camera.<br>
The machine is the <a href="https://makerworld.com/en/models/3066180">TCG Card Sorting Machine</a> by @laundrysoap (<a href="https://mault.xyz">Mault</a>), run by SortR's own software. <a href="#licence-and-credits">Credits</a></sub></p>

<p align="center"><img src="docs/screenshots/scanner.webp" alt="The Scanner page reading a foil card lying in the sorter: its name, set, number and price" width="820"></p>
<p align="center"><sub>A shiny foil lying in the sorter, read down to its set and number, with today's store prices</sub></p>

<table align="center">
  <tr>
    <td align="center"><b>~300 cards an hour</b><br><sub>while it runs</sub></td>
    <td align="center"><b>546 of 547</b><br><sub>cards read in one long run</sub></td>
    <td align="center"><b>109,000+</b><br><sub>printings it knows</sub></td>
    <td align="center"><b>1,700+</b><br><sub>automated tests</sub></td>
  </tr>
</table>

## What the machine does

Drop a pile of cards in the hopper and press **Start sorting**. For each card, the sorter:

1. **Feeds** one card under the camera.
2. **Reads** it: which card, which printing, foil or not.
3. **Prices** it and checks it against your rules, your decks and your wishlist.
4. **Tips** it into one of five bins, and feeds the next one.

It takes 10 to 12.5 seconds a card, which is 290 to 345 cards an hour while it runs. A pile of
1,000 cards is about 3 to 3.5 hours of sorting, plus refilling the hopper and emptying bins.

<p align="center"><img src="docs/screenshots/bins.png" alt="The Bins page: a map of the sorter's five bins and what goes in each" width="820"></p>

- **You decide what goes in each bin.** Build rules from price, color, type, rarity, set, mana
  value, foil, format, extra copies, your wishlist or the cards a deck needs. Or pick a ready-made setup.
- **Finds cards for your decks.** It points out a nicer copy of a card you play, a better card to
  swap in, or one a deck is missing, and can drop them all in a bin of their own.
- **Fills a deck.** The first 17 Swamps go to the deck, the rest go on to the next bin.
- **Makes more piles than it has bins.** *Sort in passes* plans every run: eight color piles, or a
  whole A to Z, by telling you which stack goes back in the hopper.
- **Handles foils**, cards lying upside down, and sets newer than its catalog. A card it can't read
  waits for you, and you can name it by hand.
- **Remembers every run**: what was read, what it's worth, cards an hour, and a picture of every
  card it couldn't read.
- **Calls you when it needs you**: on your phone, in Discord or through ntfy.
- **Has its own remote controls**: a [tablet app](sortr-panel/) and a page for a Kindle, next to the machine.

<details>
<summary><b>See how Sort in passes plans the runs</b></summary>
<br>
<img src="docs/screenshots/sort_in_passes.webp" alt="Sort in passes: eight color piles planned over three runs">
</details>

It's a 3D-printed machine run by a Raspberry Pi 5, a camera and a handful of small servos. **The machine
itself is not my design**: it's the open [TCG Card Sorting Machine](https://makerworld.com/en/models/3066180) by
**@laundrysoap** on MakerWorld, from the [Mault](https://mault.xyz) project. What I made is SortR, the
software that runs it, the Raspberry Pi electronics, and some changed parts such as the tilt flaps:
[parts, wiring and setup](mtg-sorter/hardware/mault/MAULT.md).

## What the app does

**You don't need the machine.** A phone or a webcam is enough for everything below.

### Scan and price

- Reads **a whole table of cards at once** from a webcam, a phone or photos you already took. Several phones can scan together.
- Gets **the exact printing**, telling reprints with the same art apart by the set symbol and the small print.
- Prices **that exact printing and finish**. In Canada, real store prices come first (Face to Face Games,
  Card Brawlers, L'Univers de la Carte). In the US it's TCGplayer, in Europe Cardmarket, in your own money.
- Learns from your corrections, and keeps a list of the scans it wasn't sure about for you to check.

### Your collection

<p align="center"><img src="docs/screenshots/collection.webp" alt="The Collection page: cards as pictures with their prices" width="820"></p>

- Search and filter everything, see its value over time, and which cards moved this week.
- **Knows where each card is**: name your boxes and binders, then ask "where is this card?"
- Brings your list in from **ManaBox, Moxfield, Archidekt, Deckbox, Dragon Shield, Delver Lens, Helvault, TCGplayer**
  or a spreadsheet, and exports it back out for the apps most people use.
- Shows **any set as a binder**, page by page, with the missing cards in grey and what they'd cost.

<p align="center"><img src="docs/screenshots/binder.webp" alt="A set shown as a binder: owned cards in color, missing cards in grey" width="820"></p>

### Decks

<p align="center"><img src="docs/screenshots/deck_upgrades.webp" alt="The Upgrades tab of a goblin deck: which cards to swap, why, and their prices" width="820"></p>

- Paste a decklist and see what you own, what's missing and what it costs to finish.
- **Upgrade path**: which card to cut, which to add, why, and the price, from three quick swaps to a full tune-up.
- **Builds Commander decks from the cards you already have**, best first.
- Checks the mana, the curve, the format's rules and the Commander bracket, finds combos, and shows every token the deck makes.
- **Play it by yourself**: hands, turns, tokens, counters and your commander, with an undo.
- **Bought a deck?** Find it by name and all its cards are in your collection, the right printings. Archidekt links open too.
- Keeps earlier versions of the list, and shares a deck with a link.

<details>
<summary><b>See decks built from your own cards</b></summary>
<br>
<img src="docs/screenshots/decks.webp" alt="The Decks page: saved decks, and Commander decks the collection can make">
</details>

### Boosters, news, card lookup and rules

- **Every card**, joke cards and planes included, with its rulings. Tap a keyword to see what it does.
- **The official rulebook**, searchable, with every keyword in plain words.
- **In English or French**: pick it in Settings, or on the login page.
- **Open to everyone, if you like**: one switch lets anyone make an account, kept apart from your cards and your sorter.
- **Works with no signal**: your collection, decks, life counter, card lookup and rules open from a copy on your phone.

<p align="center"><img src="docs/screenshots/boosters.webp" alt="The Boosters page: collector packs ranked by their chase cards, with odds and prices" width="820"></p>

- **Is that pack worth it?** Every collector booster ranked by its chase cards, with the odds, what a typical pack holds and what it costs.
- Look up any Commander card, with its rulings and its price at each Canadian store.
- Magic news, coming sets, previews and ban announcements in one place.

### Trade, sell and play

- **Trade with friends**: everyone gets their own account and collection, SortR suggests trades that work for both sides, and an accepted trade moves the cards between both collections.
- **Sell**: sort by selling tier, make lists for Card Kingdom and Mana Pool, then run the sold pile through and it comes off your collection.
- **Wishlist** with price alerts, and a trade binder to send around.
- **Game night**: one game on everyone's own phone. Friends join with a code or a QR picture, no account needed. Life,
  commander damage, poison, energy, monarch, a turn timer, dice and Planechase, or one phone for the whole table.
- **Games**: every game logged by itself, with who wins, with which deck, from which seat and how long turns take.

<p align="center"><img src="docs/screenshots/phone.webp" alt="SortR on a phone: home, collection, decks and the life counter" width="860"></p>
<p align="center"><sub>On a phone it installs like an app. The screenshots on this page show a sample collection.</sub></p>

### It looks after itself

- A checked backup every day and before every update, and 30 days to bring back a card deleted by mistake.
- Updates itself, watches its own health and says what needs a look.
- Runs on your own computer, a home server or a Raspberry Pi. No sorting machine? One switch hides its pages.

Every page is explained in the [full guide](mtg-sorter/README.md).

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
| Card recognition | Python, OpenCV, a small neural network (ONNX Runtime), RapidOCR for names, perceptual hashing (ImageHash) as a fallback, SQLite |
| Web app and API | Flask, vanilla JavaScript, installable web app (PWA) with Web Push notifications |
| Tablet control panel | React Native (Expo), TypeScript, Node test runner |
| E-reader page | KOReader plugin in Lua |
| Machine | Raspberry Pi 5, Camera Module 3, PCA9685 + MG90S servos, TCRT5000 sensors, WS2812B LEDs |
| Hardware design | OpenSCAD, Bambu Studio projects for a Bambu A1 |
| Deployment | Docker (amd64 + arm64), GitHub Actions, GitHub Container Registry, Unraid, Cloudflare Tunnel |
| Tests | pytest (1,700+ tests), Node test runner, TypeScript type check |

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
| [Mault sorter](https://makerworld.com/en/models/3066180), designed by @laundrysoap, with SortR's own electronics and tilt-flap modules | **Current machine** ([MAULT.md](mtg-sorter/hardware/mault/MAULT.md)) |

## Development log

How the project was built, week by week, with pictures: [DEVLOG.md](mtg-sorter/DEVLOG.md).

## Roadmap

- Faster sorting that stays as reliable, and fewer double feeds
- More bins with a third sorting module
- Quicker reads of tokens and ad cards, and recognition of non-English cards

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

The code in this repository is under the [MIT licence](LICENSE).

**The sorting machine** is the [TCG Card Sorting Machine](https://makerworld.com/en/models/3066180) by **@laundrysoap** on MakerWorld,
from the open [Mault](https://mault.xyz) project ([build guide](https://mault.xyz/build),
[source](https://github.com/maultxyz/mault)). Its 3D models are copyright © 2026 Kenneth Bass. The print files on
MakerWorld are under the MakerWorld Exclusive License; the models in Mault's own source are under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). None of them are in this repository:
get them from the designer's page. What I changed on mine is listed in
[MAULT.md](mtg-sorter/hardware/mault/MAULT.md#credit). SortR is a separate project, not made or
endorsed by Mault. If you like the machine, please thank and support its designer.

**The storage drawers** that the first machine's dock was sized for are
[Card Catalog](https://makerworld.com/en/models/3016550-card-catalog-v1-0) by **Aspect of Frost** on
MakerWorld. They are not in this repository either: get them from that page.

Card data and images come from [Scryfall](https://scryfall.com). What's in each booster pack
and its cards' prices (the Boosters page) come from [MTGJSON](https://mtgjson.com). Magic: The
Gathering is a trademark of Wizards of the Coast. SortR is a fan project, not made or endorsed
by Wizards of the Coast, Scryfall or MTGJSON.
