# SortR devlog

A week-by-week log of building SortR: the card scanner, the sorting machine and the web
app. Each week covers what I built, the problems I ran into and how I solved them, what I
learned, and screenshots and code from the milestones.

Weeks run Monday to Sunday. Pull request numbers (#NN) link the work to the code.

| Week | Dates | Headline |
|---|---|---|
| [1](#week-1-oct-19-to-25-the-scanner-and-the-first-enclosure) | Oct 19 to 25 | The scanner reads cards; first enclosure design |
| [2](#week-2-oct-26-to-nov-1-the-machine-moves-and-the-web-app-grows) | Oct 26 to Nov 1 | The machine moves; the web app grows to a dozen pages |
| [3](#week-3-nov-2-to-8-a-server-phones-and-a-sorter-that-runs-on-its-own) | Nov 2 to 8 | Home server, phone scanning, accounts, the sorter runs on its own |
| [4](#week-4-nov-9-to-15-ghost-cards-a-broken-bed-mk2-and-sortr) | Nov 9 to 15 | Ghost cards, a broken bed, the Mk2 redesign and the SortR app |
| [5](#week-5-nov-16-to-22-phone-scanning-accuracy-and-the-capstone-plan) | Nov 16 to 22 | Phone scanning accuracy and the capstone plan |
| [6](#week-6-nov-23-to-29-mk2-sorts-then-the-mault-sorter-takes-over) | Nov 23 to 29 | Mk2 sorts, then the Mault sorter takes over; a big week for the app |
| [7](#week-7-nov-30-to-dec-6-exact-prices-trades-and-a-tablet-app) | Nov 30 to Dec 6 | Exact Montreal prices, trades, a React Native tablet app |
| [8](#week-8-dec-7-to-13-tilt-flaps-and-a-tidy-repository) | Dec 7 to 13 | Tilt-flap modules and a tidy repository |
| [9](#week-9-dec-14-to-20-the-sorter-runs-by-itself-and-an-audit-of-the-app) | Dec 14 to 20 | The sorter runs by itself; an audit of the whole app; a recognizer that reads every card |
| [10](#week-10-dec-21-to-27-a-faster-sorter-a-shorter-menu-and-a-binder-for-sets) | Dec 21 to 27 | A faster sorter, a shorter menu, a second audit and a binder view for sets |

---

## Week 1: Oct 19 to 25. The scanner and the first enclosure

**Progress**

- Wrote the scanner: it finds a card in a camera picture, straightens it, and identifies it
  against a database built from [Scryfall](https://scryfall.com) card pictures.
- Ran a full test pass on the scanner software (60 tests by the end of the week).
- Moved the scanner onto the Raspberry Pi 5 with its Camera Module 3, and made the Pi keep
  itself up to date from GitHub (#9, #10).
- Designed a sleek enclosure in OpenSCAD, sized to the Card Catalog storage drawers I use as
  bins, and set it up as one Bambu Studio project with every plate ready to print (#11, #12, #15).
- Wrote PRINTING.md with the print order and slicer settings (#13).

**Challenges and how I solved them**

- *How do you recognise one card out of 100,000+ printings without machine learning?* I
  used perceptual hashes: shrink the straightened card, turn it into a 256-bit fingerprint,
  and find the closest fingerprint in the database. Similar pictures give similar
  fingerprints even with blur or different lighting.
- *A pull request merged into a stale branch* and the test pass never reached main. I
  learned to check the base branch before merging, closed the duplicate and re-merged
  it properly (#9).

**What I learned**

- Perceptual hashing is a simple, fast way to match images and needs no training data.
- Designing in code (OpenSCAD) means one measurement change updates every part that
  depends on it, so the drawers' size lives in one place.

![Enclosure concept, front view](docs/devlog/w1_enclosure.png)

---

## Week 2: Oct 26 to Nov 1. The machine moves and the web app grows

**Progress**

- Printed and assembled the enclosure from a picture assembly guide I made from the model.
- Built the web app around the scanner with Flask: the app starts without a camera and
  says so (#20), a Machine page tests the servos and feeder (#19), and then Maintenance,
  Collection with live Scryfall prices, Decks, Bins (sorting rules), Wishlist, PIN lock,
  Home dashboard, Lights and Sets pages (#22 to #27, #30).
- Folded my older Commander Vault collection app into SortR so there is one app (#29).
- Redesigned the chute: door carriers replaced separate hinge mounts, and the whole chute
  prints on one plate.

**Challenges and how I solved them**

- *The Pi went solid red and wouldn't boot.* A cheap camera-cable extension board had its
  pins mirrored and shorted the Pi. I removed it, reflashed the Pi and redid the setup. The
  extension never goes back in.
- *Servos smoked and the feeder died.* I had plugged a 12 V adapter into the 5 V system.
  The servos and motor driver were gone, but the Pi and the servo board chip survived. I
  replaced the servos and driver, and the rule now is 5 V only, never 12 V without a
  converter.
- *After merging the Lights page, every page showed two headers.* Two pages had added the
  same menu code. I moved the page menu into one shared script used by every page (#28).

**What I learned**

- Check power and cables before blaming code. Both of this week's big failures were wiring.
- Splitting the app into one module per page (`mtgscanner/decks.py`, `bins.py`, and so on,
  each adding its own routes) kept a fast-growing app manageable.

```python
# app.py: each page module registers its own routes on the Flask app
add_collection_routes(app, scanner, WEB)  # the /collection page
add_deck_routes(app, scanner, WEB)        # the /decks page
add_lights_routes(app, scanner.lights, WEB)  # the /lights page
```

![Decks page](docs/devlog/w2_decks_page.png)

---

## Week 3: Nov 2 to 8. A server, phones, and a sorter that runs on its own

**Progress**

- Packaged the app as a Docker image built by GitHub Actions, and ran it on my Unraid home
  server so every device shares one collection (#39).
- Added scanning with any device's own camera: a phone sends pictures to the server, and
  several phones can scan at once (#39, #41, #42).
- Added user accounts with permissions and invite links (#43), phone polish and Add to
  Home Screen icons, and Montreal store prices (#46).
- Made recognition much stronger: a second fingerprint of just the art, exact card edges,
  and a button that downloads every card (108,000 printings) (#47).
- Ran the Pi on the same Docker image as the server (#48 to #50).
- Rebuilt the mechanism (v2) and chute (v3) (#52), then made the sorter fully automatic: feed one
  card while watching the camera (#67), sort it to a bin, a tuning run, and finally
  **Start sorting**, which feeds, recognises, saves and bins cards on its own (#75).
- Added a scan bed (v3) that centres cards, and a "wanted cards" bin that pulls a list out
  of the bulk (#88).

**Challenges and how I solved them**

- *The camera was never detected.* I swapped the camera and checked the software, power and
  I2C lines. It turned out to be a borderline ribbon cable, and then a protective film on
  the lens that made everything foggy. Inside Docker, the camera also needed `/dev/dma_heap`
  passed in, and the app had to release a camera that failed to open (#61).
- *The feeder gave 0, 1 or 3 cards per push.* I recorded the camera at 25 fps during each
  feed and found the wheels sat 20 mm behind the gate, so each card's tail stayed under the
  stack. Instead of a timed push, the feeder now watches the camera, stops when a card
  lands, and backs off to pull the next card back (#67, #69).
- *The Pi kept freezing during runs.* It was at 84 to 86 °C and throttling with no fan, and
  the scanner used about 2.4 CPU cores. An active cooler brought it to 44 °C, and the
  scanner now idles at a low frame rate when nothing is happening (#77).
- *One release broke the whole Scanner page.* A helper was declared twice in `app.js`,
  which stops the entire script. I added a test that parses every page script with Node so
  this can't ship again (#79).
- *Foils weren't recognised.* Glare from the light bars hid the card. The scanner now paints
  over the brightest patches and looks again, and takes a second look with the bars dimmed.
- *Cards were read in pieces.* The art box or text box was being tracked as a card. A
  "Whole cards only" mode measures the card on the bed and ignores anything smaller (#94).

**What I learned**

- Recording and measuring (frame by frame, temperatures, CPU) found causes much faster than
  guessing.
- A closed loop (stop the motor when the camera sees the card) beats a carefully tuned timer.
- Every bug that reached the machine got a test so it stays fixed.

```python
# tests/test_app.py: a syntax error in a page script kills the whole page,
# so every script is parsed with Node on each test run.
for script in sorted(webui.glob("*.js")):
    check = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
    assert check.returncode == 0, f"{script.name}: {check.stderr.strip()}"
```

**Result:** the final run of the week fed 125 cards with 0 double feeds and recognised 83%
of them, with the room lights off.

![Scanning with a phone's camera](docs/devlog/w3_phone_scanning.png)
![Mechanism v2, side view](docs/devlog/w3_mechanism_v2.png)
![Scan bed v3 in the machine](docs/devlog/w3_scan_bed_v3.png)
![Wanted cards bin settings](docs/devlog/w3_wanted_bin.png)

---

## Week 4: Nov 9 to 15. Ghost cards, a broken bed, Mk2 and SortR

**Progress**

- Improved recognition on the bed: try the bed's known card spot as an outline, and boost
  contrast when unsure (#101). A run after these fixes read 54 of 55 cards (98%).
- Measured throughput over 979 cards: about 300 to 400 cards an hour.
- The tilting bed on the first machine broke on Nov 9. Rather than patch it, I designed
  **Mk2**: a full screwless rebuild with slide-in dovetail modules, four bins plus a
  catch-all, a 400-card magazine and one plug (#109 to #111), with print presets and a
  22-step picture assembly guide (#114).
- Renamed the app **SortR** and redesigned it: sidebar, phone tab bar, search everything
  with Ctrl K, and a Home dashboard with charts (#113).
- Fixed a crash in the command-line scanner's webcam mode (#116).

**Challenges and how I solved them**

- *The empty bed was read as a card.* The server's Scanner tab kept saving "Precise
  Redaction" while the bed was empty: the bed's ribs looked like that card's fingerprint.
  I fixed it in steps. First, a bed-only outline had to match a real card (#103). Then the
  app remembered the empty bed's fingerprint (#104, #105). That still failed when the light
  bars dipped, so the final fix compares the *pattern* of the ribs, which stays the same
  whatever the brightness (#108). I removed the 143 ghost copies from the collection after
  backing it up.
- *Some Mk2 plates came out as "G-code beyond plate".* Pressing Arrange in the slicer moved
  parts off the bed. The plates are now centred with room for brims (#112).

```python
# app.py: brightness-proof check for the bare bed (normalised correlation)
def look_likeness(a, b) -> float:
    """How alike two _bed_look pictures are, -1 to 1, whatever their brightness and contrast."""
    a = a.astype(np.float32).ravel()
    b = b.astype(np.float32).ravel()
    a -= a.mean()
    b -= b.mean()
    n = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / n if n > 1e-6 else 0.0
```

**What I learned**

- A fix that works in one light can fail in another. Test the edge cases (dim light,
  moving parts) on purpose.
- Back up data before any clean-up. The ghost copies were removed only after a backup.
- Sometimes a redesign is better than another patch: Mk2 drops every screw that caused
  trouble on the first machine.

![SortR redesign, before and after on a phone](docs/devlog/w4_sortr_before_after.png)
![Mk2 inside view](docs/devlog/w4_mk2_inside.png)

---

## Week 5: Nov 16 to 22. Phone scanning accuracy and the capstone plan

**Progress**

- The phone camera now comes back by itself after the browser pauses it (#118).
- The scanner rebuilds a whole card from its straight sides when a thumb or the picture's
  edge breaks the outline (#119). On 1,176 test photos, right answers went from 77% to 97%.
- It nudges outlines onto the card and tells look-alike printings apart by comparing the
  scan with Scryfall's pictures only where the printings differ (#120). Right card went
  from 97.5% to 99.1%, and right printing from 91% to 95%, with no wrong cards.
- Cleaned up the repository and docs (#122).
- Checked the project against the capstone rubric and wrote the proposal: a React Native
  phone app with a Node and Express API and MongoDB, using the scanner as a service.

**Challenges and how I solved them**

- *The phone scanner kept locking onto pieces of a card.* Given the true outline, the same
  photos were read 99% of the time, so the outline was the whole problem. The fix finds
  the card's straight sides and rebuilds the rectangle from three or four of them.
- *Reprints look almost identical to the fingerprint.* The fix compares the scan with each
  printing's stock picture only where they differ, such as the set symbol and the small
  print at the bottom.

```python
# mtgscanner/vision.py: rebuild a card from the straight sides of a broken outline
def _cards_from_sides(pts, near, min_area, shape):
    """Card-shaped outlines made from the straight stretches of a broken outline, each
    with how well it fits: (fit, corners), best first, two at most."""
```

**What I learned**

- Find the part of the pipeline that fails before tuning it. Testing with the perfect
  outline showed recognition itself was fine.
- Measure on a fixed set of test photos so every change can be compared fairly.

**Next week**

- Get the proposal approved.
- Start the Express API with logins and MongoDB, with tests.

---

## Week 6: Nov 23 to 29. Mk2 sorts, then the Mault sorter takes over

**Progress**

- Brought the Mk2 to life: power relay and power button (#129, #130), sort runs with servo
  end-angle warnings (#131), trapdoors that shut before every drop (#135), pushers that move
  slowly and glide instead of jerking (#133, #136, #152), and runs that wait instead of
  dropping into a full bin (#151, #154).
- A Machine health page that shows everything the sorter reports in one place: temperature,
  power, camera, every servo, feeder and sensor, jams and errors (#139).
- Switched to the open Mault sorter, designed by @laundrysoap
  ([MakerWorld](https://makerworld.com/en/models/3066180)), driven by my own Pi, servo board and SortR
  instead of its own controller (#155, #156), with a Calibrate page (#164).
- A big week for the app: a binder view and multi-select in the Collection (#140), condition,
  language, price paid and tags for every card (#142), a rule builder for the bins (#141),
  price history with this week's movers (#146), proxies (#158), building a deck from the cards
  I own (#160) and a polish pass over every page (#153, #162).
- The scanner reads double-faced cards' backs and has a test bench to measure changes (#157).

**Challenges and how I solved them**

- *Cards jammed when the pushers moved at full speed.* The servos jumped to their angle in
  one step and flicked the card. Moving them in small steps over half a second fixed it, and
  a check makes sure the card really left the bed before the next one comes (#147, #148).
- *The Mk2 kept needing reprints.* After a week of fixes I compared it with the open Mault
  design, which already solves the paper handling, and kept my electronics and software.
  Retiring my own design was hard, but the machine is what matters.

**What I learned**

- Separate the machine's mechanics from its software: because SortR talks to "a machine
  profile", moving from the Mk2 to the Mault sorter was a new profile, not a rewrite.
- A rule builder (conditions joined by all/any/not) is more useful than a dozen fixed
  options, and it was easier to test.

![Bins page: ready-made setups and the rule builder](../docs/screenshots/bins.png)

**Next week**

- Make Start sorting drive the Mault sorter.
- Better prices: the exact printing, from the stores I actually buy from.

---

## Week 7: Nov 30 to Dec 6. Exact prices, trades and a tablet app

**Progress**

- Start sorting drives the Mault sorter, with pushers that hold and glide, and a camera
  calibration that copes with half-hidden dots (#165 to #170).
- Every card is priced by its exact printing and finish, from Montreal stores first (Face to
  Face Games, Card Brawlers, L'Univers de la Carte), then Hobbiesville, then Scryfall's US
  price in Canadian dollars (#182).
- Members can trade cards with each other: offers, counter-offers and filters for what's on
  my wishlist or missing from my decks (#176, #179).
- SortR Panel, a React Native (Expo, TypeScript) control panel for a tablet next to the
  machine, built as an Android APK by GitHub Actions (#177).
- A Kindle control page and a KOReader plugin in Lua (#178, #180, #181).
- Phone improvements: camera options, a smooth scanner video, a Play page table view, the
  screen stays on, and settings that follow your account to every device (#171 to #175,
  #183 to #185).

**Challenges and how I solved them**

- *Store prices were sometimes for the wrong printing.* A search for a card returns every
  printing, and the old code took the first price. The fix reads each store's product title
  and SKU and only accepts a price when the name, set, collector number and finish all match.
  When it can't be sure, the card gets no store price rather than a wrong one.

```python
# mtgscanner/exact.py: does a store's collector number match the card's?
def number_match(shown, wanted) -> int:
    """2 when a store's number is the card's, 1 when it is the card's without its star (the
    stores mostly leave the star out), 0 when it's another number."""
```

**What I learned**

- A wrong answer that looks right is worse than no answer, especially for prices.
- React Native with Expo let me build a real Android app from the same API the website uses,
  and CI builds the APK so I never build it by hand.

**Next week**

- Make the Mault sorter's bins more reliable.
- Clean up the repository for the capstone hand-in.

---

## Week 8: Dec 7 to 13. Tilt flaps and a tidy repository

**Progress**

- Copies of the same card fed back to back now each count (#186).
- Tilt-flap sorting modules: instead of pushing a card sideways, a flap lifts slowly and the
  card slides off into its bin. The Calibrate page has a switch between pushers and flaps,
  and the flaps are the default.
- Polished the repository: a new front page with screenshots and an architecture diagram,
  an MIT licence, and links updated to the new repository name, SortR.
- A Boosters page for people who like opening packs: every collector booster ranked by the
  cards worth the most in it, with each card's odds, what a pack's cards are worth (on average
  and in a typical pack), Face to Face Games' price of the pack and how many packs are worth
  more than they cost.

**Challenges and how I solved them**

- *Pushers kept snapping their posts and flicking cards.* Lifting a flap over 1.5 seconds
  uses gravity instead of force, so there is less to break and the card lands gently.

**What I learned**

- Sometimes the fix for a mechanism is a different mechanism, not a stronger part.

**Next week**

- Print and test the tilt-flap modules, then full sort runs on the Mault sorter.

---

## Week 9: Dec 14 to 20. The sorter runs by itself, and an audit of the app

**Progress**

- The Mault sorter with the tilt-flap modules ran whole piles on its own: it reads each card
  as it lands, tips it into its bin and feeds the next one. Every run is now recorded (each
  card's timings, and a picture of every card the camera couldn't read) and listed under
  **Past runs** on the Machine page, so a bad run can be studied afterwards.
- Foils are told apart from regular cards, a shiny foil is read under one light bar at a
  time, a card whose art can't be matched is read by its name, and one that still can't be
  read can be named by hand while the run waits.
- A run can sort cards that are already in the collection without saving them again, and a
  line beside **Start sorting** says what the run does with its cards (saving, not saving,
  or saving as proxies).
- Card and collection prices keep themselves up to date (#205), and a page-by-page pass
  fixed small mistakes in the interface (#204).
- An audit of the whole app, looking for what would lose someone's cards or leave them stuck:
  - Crash reports reach the log again, and the log is readable (looks that worked are left out).
  - The app backs itself up every day and keeps the last 30; the Maintenance page lists them
    with a **Restore** button each. A backup now holds every file, including each account's.
  - A file the app can't read (a power cut in the middle of a save) is set aside, never
    written over, and a damaged card database no longer stops the app from starting.
  - Imports read files with semicolons, tabs, old line ends and decimal commas, and say
    what is wrong with a file they can't read.
  - Anything unexpected sent to the app gets a plain answer instead of an error 500.
  - A new install shows a first-time guide with the one button that has to be pressed.
  - Ready for Scryfall's picture change on 1 January 2027, and the Commander bracket
    estimate follows the rules of 14 December 2026.
- Three improvements picked from what users of other card apps ask for in their forums and
  reviews:
  - **Sets in this pile**: tell the scanner which sets a pile holds and every card is read
    as one of those sets' printings. A card of another set is still read and marked, and
    a sort run can send those to a bin of their own.
  - A run that sorted without saving keeps what it read, so its cards can be added to the
    collection afterwards, all at once or one tick at a time.
  - Exports carry each card's price, the money it's in and the day the price is from, and
    every export format has a test that reads the file back. An import lists every row it
    can't take as written before anything is added, and gives the rows it leaves out back
    as a file to fix.
- A pass over every page as a member would see it, on a phone:
  - The Decks page was one page about eleven screens long. Now the saved decks sit on top as
    picture tiles, and an open deck shows one tab at a time: Cards, Checks, Upgrades, Test
    hand and Text. The checks show what the deck is made of next to what most Commander
    decks aim for, and the test hand shows the real cards.
  - A deck with two colors or more gets a mana check: each color's share of the symbols on
    the spells next to its share of the cards that make mana, and how many a color is short
    by. Counting what a land makes took the longest: basic types, "any color", fetch lands
    and lands on the back of a spell all count, a Treasure's reminder text doesn't. A
    green-or-white symbol follows the colors the deck already plays, so a green deck gets
    no warning about white.
  - The Boosters page was 20 phone screens long, because every pack showed its five best
    cards in full. Each pack is now one row that opens on a tap, and the whole ranking fits
    in under 4 screens. **Show cards** still opens them all, and that choice stays on the
    device it was made on, so a phone doesn't get the long page a computer asked for.
  - A saved deck keeps its earlier versions. Each time its cards change, the list from before
    is kept (changes within 10 minutes of each other count as one, because the deck builder
    saves after every card), and any version can be brought back without losing the list it
    replaces.
  - **Share** gives one deck a link for a friend with no account: the deck's name and cards,
    as pictures or a list, and a button to copy the list. It's off until it's switched on for
    that deck, shows nothing of the collection, prices or whose deck it is, and switching it
    off kills the link for good.
  - Each account sees only what it can use. A member gets no sorter status, training tab or
    machine buttons, and an account that only looks gets no scanning pages.
  - An empty collection starts with three first steps instead of empty charts, and on a
    phone the Collection page's charts fold away so the cards come first.
- Backups I can trust:
  - Every backup the app makes is read back in full before it counts, and remembers how
    many cards it holds. Home shows the owner the last good one.
  - The app saves a backup by itself the first time a new version starts, before anything
    is changed, and the copy made before a restore is checked like the rest.
  - Deleted cards wait 30 days in **Recently deleted** on the Collection page, and **Put
    back** brings them back with their price paid, tags and place.
- Bins rules saved in the middle of a sort run reach the run from its next card (#206), and
  **Try a card** on the Bins page names the bin and the rule that sends a card there.
- Tools for selling (#208): a **Sell tiers** setup for the bins, a Card Kingdom sell list and
  a Mana Pool listing file, and scan-out: run a sold pile through the sorter, press **Sold**
  on that run, and one copy of each card it read comes off the collection. Past runs show a
  report (what the cards are worth, cards an hour, how many went to each bin), and a Discord
  webhook or an ntfy topic gets the same news as phone notifications.
- A recognizer that reads every card (#207, #209). The fingerprint found 11 of the 55 cards
  the sorter had left unread; a small neural network that compares card pictures (Milo) now
  reads every card first, either way up, and RapidOCR reads the name where the picture alone
  isn't sure. Past runs keep their pictures, and **Read again** reads the unread ones with
  the recognizer as it is today.
- A gate sensor stuck on "card" no longer makes the run tip the flap on nothing over and
  over: the run stops and says which screw to turn.

**Challenges and how I solved them**

- *One run left 20 of 107 cards unread, every one lying flat and clear.* The pictures the
  run had kept showed why: on the black module a black-bordered card has no edge to find,
  so only its art box or text box was tried. Sliding a card-sized outline over the spot
  where cards lie reads all of them, and each read now waits for two more looks that agree
  before it is saved. I replayed the run's own photos through the new code before trusting
  it: 48 right, 0 wrong, 7 unread (4 of those were proxies).
- *A button answered "error 500" and the log said nothing.* Flask only prints a crash report
  when nothing else listens on Python's root logger, and the Machine health page had started
  listening there for its list of problems. From that day no crash was written anywhere. The
  fix is a real handler on the root logger. The test makes a route crash on purpose and
  checks that the reason lands in the log:

```python
# tests/test_applog.py
@app.get("/api/boom")
def boom():
    raise RuntimeError("the reason nobody could find")

r = app.test_client().get("/api/boom")
assert r.status_code == 500 and "App log" in r.get_json()["error"]
assert "the reason nobody could find" in terminal.getvalue()
```

- *Scryfall retires its small JPEG card pictures on 1 January 2027.* The card database is
  built from them, so on that day **Download every card** would have added nothing. Before
  changing anything I measured 40 cards: the fingerprint of the new WebP picture differs from
  the old one's by 3 bits of 256 on average, and two different cards are about 115 bits
  apart. So the database stays valid and only the picture links had to change, with the old
  names kept as a fallback.
- *The feeder sometimes spat out a handful of cards.* When the first gate missed a card that
  had arrived, the feeder kept pulsing for five seconds. It now gives up after 10 pulses and
  says the gate saw nothing, instead of calling the hopper empty.
- *The shared deck page showed nothing private, but carried the owner's settings.* Every page
  the app sends gets the account's settings written into it, so they follow the account to
  every device. With accounts off everyone counts as the owner, so a stranger opening a share
  link got the owner's settings, saved deck draft included, in the page source. The shared
  page is now one of the pages that get nothing written into them, and a test saves a draft,
  opens the shared page and looks for it.

**What I learned**

- Test the code that reports problems. The worst bug of the week was in the part that was
  supposed to tell me about bugs.
- A backup that depends on someone remembering to press a button is not a backup.
- Measure before rebuilding: forty cards were enough to show the picture change needed no
  new database.
- A page for strangers needs its own checklist: whatever the server adds to every page is
  as public as what the page shows.
- Keep the pictures of what went wrong. The unread cards' photos turned "it sometimes
  misses" into a set of cases I could replay until none was read wrong.

![The first-time guide on a new install](docs/devlog/w9_first_time_guide.png)

**Next week**

- Sort a real booster box with **Sets in this pile** on and compare the printings it picks
  with a run without it, and bring my old ManaBox file through the new import preview.

---

## Week 10: Dec 21 to 27. A faster sorter, a shorter menu and a binder for sets

**Progress**

- A faster sorter that stays reliable (#216, #218, #219). I measured 223 cards over four
  runs first: about 20 seconds a card, 6 of them reading and 11 waiting. The waits went
  first: the module only waits for parts that really move, the look whether a card has
  left is only taken when it is acted on, and the lights are only dimmed for a card that
  isn't read yet. A slow feeder gets more pulses before a feed gives up, and the spot where
  cards lie stays a rectangle, so black-bordered cards are found at once.
- Cards from sets newer than the recognizer's catalog are read by it too (#214, #215): the
  printings the card database knows and the catalog lacks get their rows from their stock
  pictures, in the background, whole new sets first.
- A shorter menu (#211): 8 sections instead of 23 pages, each section's other pages as tabs
  at the top of it. Nothing was removed, what is used now and then is one tap further away.
- The owner can open anyone's account from Settings and work as them, with a yellow bar on
  every page saying whose account it is (#210).
- Real store prices for every card again (#213): the stores had started turning the server
  away, so almost every price was a converted US estimate.
- Bins: a rule that can never get a card says so, a deck's bin fills until the deck has its
  cards and the rest go on to the next rule, and **Your last run, by these rules** shows
  where each card of a real run would go under the rules on the page.
- While cards are sorted, SortR points out what each one could do for a deck: a nicer copy
  of a card it plays, a better card to swap in, or a card the deck is missing (#220).
- The Shuffler page came out of the app. The shuffler will be a hand-crank machine with no
  electronics.
- **A set as a binder.** A friend is filling a binder with the Star Trek set by card number,
  so the Sets page can now show a set the way a binder holds it: pages of pockets (9, 12, 4
  or 16 to a page) in the order of the numbers, the cards you have in colour and the
  missing ones grey, a map of all the pages, and a box that gives the page and pocket of any
  card by its number or name. A set that comes with special versions is counted by its main
  cards: Star Trek is 326 cards to collect, not its 587 printings. The Scan page now says
  the page and pocket of each card it reads, so a pile can go from the camera to the binder.
- The Pi's updater can follow main when its history was written again, as long as nothing
  was changed on the Pi itself.
- A second audit of the whole app, this time sending it what it doesn't expect and opening
  every page as each kind of account:
  - A Discord notification address must really be Discord's, and a redirect is never
    followed, so a member can't point the server at something on the home network.
  - A request whose JSON is a list or a number where a form is expected gets a plain
    "400", and answers never carry numbers a page can't read (Infinity).
  - Counts and prices that can't be real (a quantity of 1e999, an endless price) no longer
    break the pages that add them up.
  - Files that hold keys are written so only the app can read them, uploads have a size
    limit, and one account can't hold more than 8 phone scanners open.
  - The recognizer's files are fetched from one fixed version and checked before use.
  - Pages can't be shown inside another site's frame.
  - The Pi setup script no longer reports a camera as missing when it is there.
  - About 300 sets show their real symbol on the Sets page instead of a blank.

**Challenges and how I solved them**

- *Which cards are "the set"?* The card database keeps a card's number, name and prices,
  not whether it is a borderless or showcase version. The numbers turned out to be enough:
  a name that comes a second time further on is a special version of the first, and the
  special versions begin where most of the next ten cards are names seen before. Basic
  lands come in several pictures and stay, a star or dagger after a number marks a version,
  and a set of Commander decks that opens with a few new cards keeps its reprints. I wrote
  the cases as tests first, then ran the rule over all 963 sets Scryfall lists: of the 161
  that print their size on the card, it gives exactly that many main cards for 114 and
  comes within 25 for 39 more.

```python
# tests/test_set_parts.py
def test_special_versions_numbered_after_the_set_are_told_apart():
    cards = run(1, NEW) + run(13, NEW[:10])      # twelve cards, then ten of them again
    assert split(cards) == "m" * 12 + "S" * 10   # m: main card, S: special version
```

- *Where does card 150 go?* A pocket's place is the card's position among the cards in the
  binder, counted like reading: page 17, pocket 6, middle row on the right. A number the
  card list doesn't have yet keeps an empty pocket, so the cards after it are already where
  they will stay, but the jump from 579 to 1701 at the end of Star Trek leaves no thousand
  empty pockets. This runs in the browser, and the tests run the same file through node.
- *A camera that was there was reported missing.* The setup script looked for the camera's
  name with `rpicam-hello --list-cameras | grep -q imx708`. `grep -q` stops at the first
  match, the command before it is cut off while still writing, and with `pipefail` on that
  counts as a failure. The list is now read whole before it is searched, and a test plays
  a slow camera tool to prove it.
- *Where do a card's 20 seconds go?* Each card's record now says where its seconds went
  (ready, feed, choose, small print, drop). More than half was waiting on things that had
  already happened, which no amount of faster reading would have fixed.

**What I learned**

- Measure where the time goes before making anything faster.
- A rule checked against every real set beats one that works for the set in front of me:
  the first version got Star Trek right and token sets wrong, where many cards share a name
  (a Soldier, a Copy) without being versions of each other.
- Sending an app what it doesn't expect finds different bugs than using it does.

![A set as a binder: Star Trek open at card 150](docs/devlog/w10_binder_view.png)

**Next week**

- Fill the real binder from the binder view and note what is still missing from it, and
  run a full box through the sorter with the new timings.

---

## Template for new weeks

```markdown
## Week N: <dates>. <headline>

**Progress**
- What I built, with PR numbers.

**Challenges and how I solved them**
- *The problem.* How I tracked it down, what fixed it.

**What I learned**
- Lessons in my own words.

<screenshot> and a short code snippet from the week's main change.

**Next week**
- What's planned.
```
