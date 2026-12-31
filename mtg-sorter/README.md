# SortR: MTG Card Scanner & Sorter

SortR (the app's name) is a machine that looks at your Magic: The Gathering cards, works out which card each one is,
records it in your collection, and drops it into a bin by price.

It has three parts, built in this order:

| Phase | What | Status |
|---|---|---|
| 1. Scanner software | Webcam recognizes cards, saves a collection CSV | **Done (this folder)** |
| 2. Raspberry Pi + camera rig | Same software on a Pi 5 with Camera Module 3 and light bars | **Done** (the Pi can run the same Docker image as the server: [`deploy/PI_DOCKER.md`](deploy/PI_DOCKER.md)) |
| 3. Feeder & sorter, Mk1 | Feeder, scan bed, tilting tray and trapdoors in the enclosure | Built and tested; out of service since its tilting bed broke on 2026-11-09 |
| 4. Sorter Mk2 | Screwless rebuild: slide-in modules, 4 bins, 450-card magazine | Built and run; retired on 2026-11-26 in favour of the Mault sorter. Kept for reference: [`hardware/mk2/MK2.md`](hardware/mk2/MK2.md) |
| 5. Mault sorter | The open [TCG Card Sorting Machine](https://makerworld.com/en/models/3066180) by @laundrysoap ([Mault](https://mault.xyz); two modules, 4 bins + end bin), driven by the Pi and SortR with the Mk2's electronics | **Current machine**, built and sorting about 300 cards an hour: [`hardware/mault/MAULT.md`](hardware/mault/MAULT.md) |

**How it was built:** the week-by-week development log is in [DEVLOG.md](DEVLOG.md).

**On your phone:** open the app's address in Safari or Chrome and pick *Add to Home Screen*
(Safari: the Share button). It gets its own icon and opens full screen like an app, with the
page menu along the bottom.

**Looking after it:** Maintenance, a tab of **Settings** in the page menu (under
More on a phone), has the health check-up, updates, restart, backups and logs. It gets a yellow or red dot
when something needs a look. What to do when something goes wrong:
[MAINTENANCE.md](MAINTENANCE.md).

## How recognition works (plain English)

1. **Find the card.** The code looks for edges in the camera picture and finds the
   biggest 4-cornered shape shaped like a card.
2. **Straighten it.** It stretches that shape into a flat, upright rectangle, as if
   the card had been scanned on a flatbed scanner.
3. **Recognize it.** A small neural network ([Milo](https://huggingface.co/HanClinto/milo),
   5 MB, fetched into `data/embedder/` the first time it's needed) turns the card into 128
   numbers and finds the printing whose numbers are closest, either way up. It shrugs off
   glare, foil sheen and the colour of the light far better than the fingerprint below: on
   55 cards the sorter had left unread it read 48, none wrong. A read it isn't sure of is
   checked against the card's name, read off the picture by RapidOCR. Cards you name by
   hand in a sort run, or teach on the Train tab, are learned as extra catalog rows
   (`data/embedder/learned.npz`), and an unread card goes to the unread bin after about
   5 s instead of 10-70. A sort run holds the Pi camera's exposure, white balance and
   focus steady, and past runs on the Machine page can **Read again** the pictures of
   their unread cards with the recognizer as it is now. Milo is AGPL-3.0
   licensed by its maker and isn't part of this repository; set `EMBEDDER = False` in
   `config.py` to go without it. When it's off, or not fetched yet, the fingerprint reads:
   It shrinks the image and turns it into two 256-bit "perceptual
   hashes", one of the whole card and one of its art. Similar-looking images get similar
   fingerprints, even with blur, glare or different lighting. The art one is what tells
   apart two different cards with the same frame among the 108,000 printings there are.
4. **Look it up.** `build_db.py` already downloaded every card image from
   [Scryfall](https://scryfall.com) and fingerprinted it. The scanner finds the closest
   fingerprint. That gives the card name, set, collector number and price.
5. **Tell the printings apart.** A card and its reprint with the same art and frame look
   alike to the fingerprint. For those, the scan is laid over Scryfall's pictures of each
   printing and compared only where they differ (the set symbol, the small print at the
   bottom). The pictures are fetched the first time such a card is seen and kept in
   `data/stock/` (a cache: safe to delete). With `--offline`, or on the sorter's scan bed
   ("Whole cards only"), the fingerprint's choice stands.

## Setup (once)

You need [Python 3.11 or newer](https://www.python.org/downloads/). In a terminal, from this folder:

```bash
python -m venv .venv
# Windows:      .venv\Scripts\activate
# Mac / Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

## Build the card database

The scanner can only recognize cards that are in its database, so get every card. The
easiest way is the **Download every card** button: a new install shows it in a first-time
guide at the top of the Home page and the Scanner, and it is always on the Maintenance page
(it runs in the background, scanning keeps working, and new cards are recognized as they
arrive). From a terminal it's this, but then the app needs a restart to see the new cards
(see below):

```bash
python build_db.py --all       # every card: an 80 MB list, then 108,000 small pictures, 30-60 minutes
```

To try it out quickly, fetch a few sets, or just the sets of the cards in your collection:

```bash
python build_db.py --sets dmu,one
python build_db.py --mine
```

When one of these finishes, restart the app (Maintenance → **Restart app**, or `mtg restart`
on the Pi) so the scanner picks up the new cards. The button does that by itself as it goes.

Set codes are the 3-letter codes on Scryfall (for example `mkm`, `blb`, `fdn`, `cmm`). You
can stop any of these and run it again to resume. Run it again later to add new sets and
**refresh prices** for cards you already have; cards fingerprinted by an older version get
the newer fingerprint at the same time.

## Scan cards with the app (easiest)

```bash
python app.py
```

Then open **http://localhost:5000** in your browser. You get:

- **Live** tab: point the camera at a table with as many cards as you like. Every card gets
  a number on the picture and a row in **On the table**, with its price (CAD) and bin. Click a
  row to see that card big. **Save all** (Space) saves every recognized card, or save them one
  at a time with the check button. **Foil** (F) and **Auto-save** (A) are toggles: with
  auto-save on, each card is saved as soon as it's recognized. **Proxies** (X) saves every card
  as a proxy while it's on (handy for a proxy deck). **Sets in this pile** is for a pile that
  holds only some sets (a box of boosters, a precon, bulk sorted by set): tick them and every
  card is read as one of those sets' printings, which is quicker and gets the printing right.
  A card of another set is still read, and marked **Not in this pile's sets**; in a sort run
  those cards go to the unread bin, or to a bin you choose. The pick stays until you press
  **Any set**. Spread the cards out so they
  don't overlap. Cards in a pile or cut off at the edge of the picture can't be read.
- **This session**: every card you've saved or sorted, with totals per bin, **Undo last**, and
  **Save this list** (a CSV with every card's value). **Make a deck** turns exactly those cards
  into a deck, in the decks of whoever the cards are for. It starts over with each
  new sort run, with your first scan by hand after one, or with **Clear list**, which only
  empties the list: saved cards stay in your collection.
- **Photos** tab: drag in photos from your computer or phone (one card or a whole table per
  photo) and add the recognized cards to your collection.
- **Camera picker** (top right of the camera view): switch between webcams by name. The app
  remembers your choice for next time.
- **Auto / Slots** (bottom left of the camera view, or S): by default the scanner looks for
  cards anywhere in the picture. In **Slots** mode you drag a box around each card position
  (a tray, an open box, spots marked on the mat) and it looks only there. A card gets its slot's
  number, and a card the detector can't outline, like one sitting in a box, is still read from
  the slot. **Edit slots** to draw more or remove one (the red ×); slots are kept for next time.
- **Wrong card?** (W): pick the right card by name. It's saved instead, and remembered for training.
- **Other printing?** (P): right card, wrong set. Lists every printing of it (Scryfall's full
  list when online) so you can pick the one you really have.
- **Home** (`/`, the logo on every page): the whole machine at a glance. The collection's value
  with its best cards fanned out, whether the camera, servo board, feeder and Pi are OK, a value
  chart (7 days, 30 days or all; hover or drag a finger along it for any day), your colors as a
  donut (by value or by cards; tap one to filter the Collection), cards scanned in the last 14
  days, **Insights** (what stands out: how much the value moved, this week against last week,
  how much of the value sits in bin 3, cards whose price jumped, wishlist cards you already
  own), the newest cards, the most valuable ones, the biggest price changes and each bin's cards
  and value. The scanner itself is at `/scan`.
- **Page menu**: one link per section, and a section's other pages are tabs at the top of it:
  **Home**, **Scanner** (Check scans, Scan history), **Collection** (Sets, Places), **Decks**
  (Play, Games), **Trades** (Wishlist), **Explore** (Card lookup, Boosters, News), **Machine** (Bins,
  Sort in passes, Calibrate, Health, Lights) and **Settings** (Maintenance). Someone
  without the sorter gets no Machine section; their Scan piles are next to the scanner. On a
  computer it's a sidebar, which shows SortR's health at the bottom when something needs a look,
  and shrinks to icons with the button there (it does that by itself on a tablet). On a phone it's
  a bar along the bottom: Home, Scanner, Collection, Decks and More. The bar at the top names the
  page and has the light/dark switch.
- **Folded panels**: what's used now and then shows only its title until you tap it (Home's **More
  about your collection**, every part of Settings). What you leave
  open stays open, on all your devices.
- **Search everything** (Ctrl K, ⌘ K on a Mac, the search box at the top, or M on the scanner):
  one box for the cards you own (with their picture and price), every page, and actions like
  Start scanning, Add a card, Export, New deck or Switch light or dark. Anything else you type
  can be looked up in Card lookup. With no camera connected, the scanner says so and offers **Scan photos instead**.
- **Light or dark**: the moon/sun button at the top switches between matching your device,
  dark and light. The scanner's **Customize** (C) still has the rest: accent color, black
  (OLED) theme, bin colors, font, text size and corners. If SortR can't be reached (it's
  restarting, or the Wi-Fi dropped), a red bar says so at the top until it's back.
- **Collection** (in the menu, or **Whole collection**): everything you've ever saved.
  Search and filter by color, rarity, set, bin, foil and price, sort it, and switch between
  pictures, a list and a **binder** (9-pocket pages, two side by side on a computer: turn them
  with the arrows, the arrow keys or a swipe). The filters fold behind **Filters**, and Import, Export,
  Recently deleted and Refresh prices are under **More**;
  each filter shows as a chip you can take off, and the page's address keeps them, so Back or a
  bookmark comes back to the same cards. **Select** (S) ticks several cards to put in the trade
  binder, export or delete together. In a card's details, the arrows (or ← →, or a swipe on
  the picture) go to the next card. Each card also keeps its **condition** (NM to damaged),
  **language**, what you **paid** for each copy (the page then shows what they gained, card by card
  and in total) and **tags** of your own (Binder 2, Cube, To sell...), all in `collection.csv`, with
  filters, sorts and a breakdown for them. With **Select**, **Tag, condition…** changes all the
  picked cards at once. ManaBox imports bring their condition, language and purchase price, and the
  Moxfield, Archidekt, Deckbox and ManaBox exports send them back out. Tap a card to change how many you have, mark it foil, pick a different
  printing or delete it. **Proxy** marks it as a proxy (Select can mark many at once): proxies are
  kept and shown with a PROXY badge, but left out of the value, its charts, the most valuable
  cards, set completion, spares and the wishlist. **Add a card** adds one you didn't scan. It shows the total value,
  how much it changed since you scanned the cards, a value-over-time chart, a breakdown by
  color, rarity, bin and set, and your 10 most valuable cards. Each printing's price and the total
  value are noted once a day by the server itself, whether or not anyone opens the page, and again
  after every price check (`data/card_prices.json`, about a year kept); a Collection page left open
  picks up new prices by itself, so a card's page shows a small price
  chart and how much it moved this week, the list sorts by **Price went up/down most this week**,
  and Home's **Price changes** shows this week's biggest movers. **Refresh prices** gets today's
  Scryfall price for everything. **Export** downloads (or copies) the collection for Moxfield,
  Archidekt, Deckbox, ManaBox, TCGplayer mass entry, a text list, or a
  spreadsheet with prices, either all of it or just the cards your filters show. The
  spreadsheet has each card's price, the money it's in and the day that price is from (blank
  for a price that came with the card database, which keeps no day). **Add today's prices**
  puts the same three columns at the end of a Moxfield, Archidekt, Deckbox or ManaBox file;
  it is off unless you turn it on, so a site's file stays exactly what that site describes.
  **Sources and imports** (at the bottom) lists where your cards came from. Import another
  app's file as its own source, and remove a bad import with all its cards in one step.
  Before anything is added, the import lists every row it can't take as written: the line
  it's on, what it says, why, and what happens to it (left out, imported under the card's
  real name, another printing used). Rows that aren't cards are left out unless you say
  otherwise, and **Download the rows left out, to fix** gives them back as a file you can
  correct and import. Each row is looked up in the card database first, so an import works
  with no internet and doesn't stop half way when Scryfall does. **For trade**
  on a card puts it in your trade binder.
- **Sets**: how complete each set in the card database is, with a ring and the set's symbol per set. A set that
  comes with special versions (borderless, showcase, extended art) is counted by its main cards, the
  ones a binder of the set holds: Star Trek is 326 cards, not its 587 printings. Open a set to
  see every card in collector-number order, the missing ones greyed out, what they'd cost today,
  and a count by rarity; **Main set**, **With extras** and **Every version** choose which of its
  cards count. **Add the missing cards to my wishlist** or **Copy the missing list**.
  **Binder** shows the set the way a binder filled by card number holds it: pages of pockets (9,
  12, 4 or 16 to a page), the cards you have in colour and the missing ones grey, a map of all the
  pages, and a box that gives the page and pocket of any card by its number or name. A number the
  card list doesn't have yet keeps its empty pocket, so the cards after it don't move later.
  The Scan page says the page and pocket of each card it reads, laid out the way you set the
  binder here (**Binder page and pocket** in its look settings turns that off).
  **Spare copies** lists what you have beyond a playset (or however many you keep), cheapest
  printings first, with their value and a list to copy for a trade or a shop. Basic lands are
  left out unless you ask.
- **News**: Magic news in one place. Articles from the official site (magic.wizards.com) and
  community sites (MTGGoldfish, EDHREC, Hipsters of the Coast; MTG Arena Zone and r/magicTCG can
  be turned on under **Sources**), sets coming out soon or just out (from Scryfall), the newest
  previewed cards, and a red banner when Wizards posts a ban list announcement. Filter by
  Official, Bans, Previews or Arena, or search. The news is fetched every 30 minutes and saved in
  `data/news_cache.json`, so it still shows when the internet is down; `--offline` turns
  fetching off.
- **Boosters** (under Explore): for people who like opening packs. Every collector booster, ranked by
  the cards worth the most in it. Each pack is one row: its best cards in small, its price and the
  number the list is sorted by. Tap a row for the pack's cards and numbers, or press
  **Show cards** to open every pack at once. Looking for one card? Type its name and each row
  shows that card's price and odds in the pack. Each card shows its exact version (borderless,
  surge foil, Japanese...), today's price and its odds ("1 in 1,700 packs"). Each pack shows what
  its cards are worth together: on average, and in a typical pack (half the packs hold less; a few
  big cards pull the average up). In Canada it also shows Face to Face Games' price of the pack,
  whether it's in stock, and how many packs are worth more than they cost. Sort by biggest card,
  average or typical pack, value for the price, odds to beat the price, pack price or newest;
  **All its top cards** lists a pack's 60 most expensive cards and its numbered ones (1 of 500 and
  the like, which are left out of the ranking and the numbers). What's in each pack and the odds
  come from [MTGJSON](https://mtgjson.com) and are estimates; card prices are TCGplayer's
  (Cardmarket's in Europe) for the exact printing and finish, in your account's money. Nothing is
  fetched until someone opens the page. After that card prices are fetched once a day and pack
  prices every 6 hours, all saved in `data/boosters/`, so the page still shows when the internet
  is down; `--offline` turns fetching off.
- **Rules**: the official rulebook, searched by word or rule number, with the rules it names
  as links, and every keyword in plain words. The rules are Wizards of the Coast's own text
  file, looked for once a week and kept in `data/rules.json`; what a keyword means comes from
  the reminder text on the cards. In Card lookup and on the practice table, keywords in a
  card's text are underlined: tap one to see what it does.
- **French**: Settings, Language (and the login page) turn the site to French, for your account.
  `webui/fr.js` holds the phrases and `webui/i18n.js` swaps them in as pages are drawn. Card
  names, rules text and headlines stay as printed, and so do the machine's own pages.
- **No signal**: open SortR over https once and the browser keeps a copy of Home, your
  collection, decks (what each one's Cards tab shows, too), the life counter, Card lookup, the
  rules, games and wishlist. When SortR can't be reached they open from that copy and say how old
  it is. Changing things needs the internet. The copy is on that device only, is renewed when
  you use the site, and goes when you log out (`webui/sw.js`).
- **Decks**: paste a decklist from Moxfield, Archidekt, MTG Arena, MTGO or
  any website. It shows how much of the deck you already own (any printing counts), which cards
  are missing, what they'd cost at today's prices, and which bin your copies are in. **Copy the
  missing cards** gives a shopping list for TCGplayer's Mass Entry or any shop. Save decks to
  check them again later. **Add the missing cards to my wishlist** puts them on your wishlist.
  **Pictures** shows the deck as card pictures, with the cards you still need dimmed and
  marked. Basic lands always count as owned and are never on the shopping list.
  Your saved decks sit at the top of the page as picture tiles, each with its colors, its
  format and how much of it you own. The open deck shows its name and numbers, then one tab
  at a time: **Cards** (as pictures, a list, or by type, where cards are added and removed),
  **Tokens** (a picture of every token the deck makes, with the cards that make it),
  **Checks**, **Upgrades**, **Practice** and **Text** (the list itself, to paste or edit).
  **Practice** plays the deck by yourself: draw a hand (with the odds of a good one, and
  mulligans that put cards on the bottom), then play it out turn by turn. Tap a card to see
  what it says and what it can do (play, tap, counters, graveyard, exile, copy); tap it twice
  to play or tap it straight away. It makes the deck's own tokens or any other, keeps the
  commander's tax, searches and mills the library, and **Undo** takes back up to 80 steps.
  **Get a deck** finds any deck sold in a box since 1993, Commander decks and Secret Lairs
  included (from [MTGJSON](https://mtgjson.com)). **I bought it** adds all its cards to your
  collection, each as the printing in the box and foil where it's foil, and saves the deck;
  they're one source on the Collection page, so they can be taken out again in one go. Paste
  an Archidekt link there to open that deck. (Moxfield turns other apps away: copy the list
  there and paste it.) What it fetched is kept in `data/precons/`.
  A 60-card deck (40 or more, no commander) gets the deck builder too, with its own checks: deck
  size, sideboard of 15 at most, 4 copies at most, and which formats (Standard, Pioneer, Modern,
  Legacy, Vintage, Pauper) every card is legal in.
  A Commander deck (one with a `Commander` line, or 90+ cards) also gets the deck builder:
  deck checks (size, singleton, color identity, lands, ramp, draw, removal), the mana curve,
  Canadian prices, which cards you own, need to buy or proxy, suggestions that fit, a game guide when there is one, and **Copy shopping list**.
  **What it's made of** counts the deck's card types, and for a Commander deck its lands, ramp,
  card draw, removal and board wipes next to the number most decks aim for. From two colors
  up, **Mana by color** puts each color's share of the mana symbols on your spells next to
  its share of the lands, mana rocks and mana creatures that make it, and says how many
  sources a color is short by.
  Each time a saved deck's cards change, the list from before is kept: **N earlier
  versions** in the open deck's top lists them, each with the cards it would bring back or
  take out, and **Bring back** makes one the deck again (the list it replaces is kept too).
  Changes within 10 minutes of each other count as one, and the last 30 are kept.
  **Share** makes a link to one deck: whoever opens it sees the deck's name and cards, as
  pictures or a list, and can copy the list, with no account. It shows nothing else (not
  your collection, prices or whose deck it is). It is off until you switch it on for that
  deck, and switching it off stops the link for good.
  Its **Upgrade path** shows how to make the deck the best version of itself, in four steps
  from the fewest swaps to the most (3, then 7, 10 and 20 more). Each swap names the card to
  cut and the card to add, why, and its Canadian price; cards you already own are free and come
  sooner. It compares the deck with what EDHREC's decks for the same commander play (kept on the
  Pi for a week, in data/edhrec/), or with the most played Commander cards when EDHREC can't be
  reached. Set a most-per-card budget, keep Game Changers out, and press **Swap** or **Make
  these swaps** to change the deck. When a pasted list doesn't say which card is the commander,
  the tab asks, and one press on the right card is enough.
  **Build a deck from your cards** (on the Decks page, under the open deck) suggests Commander decks your
  collection can make, best first: for each commander you own, and the most played ones you
  don't, it picks your cards that fit its colors and theme (a creature type like Goblins, go wide
  with tokens, +1/+1 counters, the graveyard...), covers ramp, card draw, removal and board wipes,
  and fills the mana base with your lands and basics. Each idea shows how ready it is to play.
  Filter by style or colors, only commanders you own, or only spare cards (not already in your
  other decks), or type any commander's name. Open one to see the whole list and choose what goes
  in the slots your cards can't fill (EDHREC's picks to get, more lands, or leave them open);
  **Build this deck** saves it and opens it in the deck builder to change anything.
- **Good finds for your decks**: while cards are sorted (or scanned by hand), SortR says when one is a nicer copy than
  yours of a card a deck plays (special art, foil, or a real card for a proxy), a better card to swap into a Commander
  deck and which card to take out for it, or a card a deck is missing. On the Bins page, **Sort out something else**,
  **Upgrades for decks** gives them a bin of their own. The owner can pick another member's decks in that rule too, to sort out
  cards that would help them; a card your own decks still need is never given away.
- **Card lookup**: search every Commander card (the whole database is on the Pi, so it's
  instant), by name, text, type, color or set and number. Filter by role (ramp, draw, removal…),
  see a card's prices at each Canadian store, every printing, how many you own, which of your
  decks it fits, and add it to a deck or your wishlist.
- **Play**: a life counter for the table (life, poison, commander damage, dice and a coin),
  and a games log with win rates by player and by deck.
- **Wishlist**: cards you want, with the most you'd pay. It shows today's price, marks the ones
  at or under your price, and the ones you've already scanned. When a wishlist card is scanned,
  the scanner page shows a pink banner and chimes. **Copy the ones I still need** gives a
  shopping list. Below it, the **trade binder**: cards you'd trade away, with their value, and
  **Copy my trade binder** to send to a friend.
- **History**: every scanning session (cards saved within half an hour of each other), with a
  chart of cards scanned per day for the last 30 days, your biggest session and best find. Open a
  session to see its cards, download just that session for ManaBox or Moxfield, or remove
  a session you scanned by mistake.
- **Settings**: the valuable-card alert (a banner and chime on the scanner page when a card
  worth at least $20, or whatever you choose, is saved), the wishlist alert, the sound, and the
  **PIN lock**. With a PIN set, other phones and laptops have to type it before they can see or
  change anything, and they stay unlocked for 30 days. The Pi itself is never locked out.
  Forgot the PIN? On the Pi, delete `data/pin.json`.
  **Prices and card data** shows the price watcher (how fresh every store price is, and the
  latest price changes), when the weekly Canadian price check and card database update
  last ran, and buttons to run them now. **Bring in Commander Vault** imports everything from
  a Commander Vault export file (see below).
- **Bins**: choose what goes into each of the sorter's bins with a rule builder, without
  editing any code. A rule is any mix of conditions (all or any of them, each one can be
  turned around with NOT): price, no price, foil, extra copies beyond the first N, card type
  (lands, tokens, creatures...), words in the type line, color, color identity, number of
  colors, mana value, rarity, set, name, rules text, format legality, the cards in your decks
  or that fit a deck's colors, your wishlist, EDHREC rank and Game Changers. Rules are checked
  from the top; the catch-all bin gets the rest and the cards it can't read. Type, mana value,
  text and formats come from the card list (Settings, Update now). Bin 0 (the original price
  bins' "Unknown price") has no tray and drops into another bin; the page says which. Pick a
  ready-made setup (by price, lands in their own bin, tokens out, lands and tokens out, cards
  for my decks, fits my decks' colors, keep 4 and extras out, by rarity, by color...) or
  write your own rules. The
  counts show how your collection would be split before you save. Saved in
  `data/sort_rules.json`; **Back to the original price bins** undoes it.
- **Train** tab: teach the scanner from your own scans (see below).
- **Machine**: move each servo and the feeder by hand, and save the angles that work.
- **Maintenance**: the Pi's health, updates, restart and shut down, Wi-Fi,
  backups (one is made by itself every day) and logs. See [MAINTENANCE.md](MAINTENANCE.md).
- **Customize** (the sliders button, or C): light/dark/black theme, accent color, bin colors,
  layout, spacing, font and which details to show. Saved in your browser, and used by every
  page. Settings has a button for it too.

No webcam yet? `python app.py --demo path/to/photos` pretends the photos are a camera.
On the Raspberry Pi, run `python app.py --host 0.0.0.0` and open `http://<the Pi's address>:5000`
from your laptop or phone.

**Scan with your phone's camera.** On the Scan page, the camera menu has **This device's
camera**: the phone (or laptop) you're holding gets a scanner of its own, next to the
machine's, and its cards go into the same collection with your name (typed under
**Scanning as**) in the Source column. Several phones can scan at once. Browsers only allow
the camera on an https address, such as the Tailscale one
([deploy/REMOTE_ACCESS.md](deploy/REMOTE_ACCESS.md)).

**On a home server** (Unraid, or any Docker host): the app comes as a Docker image,
`ghcr.io/outmyfocus/mtg-sorter`, so every device at home shares one collection without the Pi
being on. Setup: [deploy/UNRAID.md](deploy/UNRAID.md).

## Teach the scanner (Train tab)

Out of the box the scanner knows each card from one clean Scryfall picture. Your camera,
lighting and sleeves make cards look different, so it gets better when it learns from your scans:

1. **Collect.** Turn on **Collect scans** (R). Each card you put down is kept once in
   `data/captures/`: the straightened card, the whole camera picture, and what it guessed.
2. **Confirm.** Saving a card tells it the guess was right. When it's wrong, press
   **Wrong card?** and pick the right one. In the Train tab you can also label scans it
   didn't recognize, confirm guesses, or skip bad pictures.
3. **Train.** With **Keep learning** on (the default), each card you save or correct is
   learned as soon as you take it away. **Train now** catches up on everything else, such as
   scans you labeled in the Train tab. Each confirmed scan becomes an extra fingerprint for its
   card, so that card, and other copies of it, match much more closely from then on.
   **Forget all training** undoes it. It never learns from guesses you didn't check, so its
   mistakes don't become habits.

To measure how recognition is doing (for example after changing `config.py` or the code):

```bash
python evaluate.py --list    # with what it learned
python evaluate.py --plain   # the stock database only, to compare
```

## Scan cards from the command line

```bash
python scan.py
```

Put the card on a **plain, light-colored background** (white paper is perfect, since most
cards have black borders) with even, white light. It also works on a wood table, but
less reliably, especially under warm yellow bulbs. The outline turns green once the card is recognized.

| Key | Does |
|---|---|
| `SPACE` | Save the recognized card to `data/collection.csv` |
| `F` | Toggle foil (uses the foil price) |
| `A` | Auto-save: saves each new card as soon as it's recognized. Swap cards and go. |
| `Q` | Quit |

No webcam yet? Scan photos from your phone instead:

```bash
python scan.py --image card1.jpg card2.jpg --save
```

## Where cards are, sorting in passes, checking scans

- **Places** (`/places`): name your boxes, binders and deck boxes. After a sort run (or a
  session by hand), say which box each bin was emptied into, and every card from that bin
  remembers it. "Where is this card?" then answers with the box. The Collection page can
  filter by place and move picked cards. Each copy's place is the `Location` column of
  `collection.csv`.
- **Sealed and graded** (`/sealed`): booster boxes, bundles and decks still in their wrap, with
  what you paid and what they sell for today (TCGplayer's market price, once a day, in your
  money). Press **Open one**, scan what you pull, and the page compares the pulls with what
  the box cost. Graded cards keep their company, grade, certificate number and what you say
  they're worth; the copy in your collection moves there, so it isn't counted twice.
- **Sort in passes** (`/machine/passes`): more piles than the sorter has bins. Pick a way to
  sort (by color, card type, A to Z, price, mana value or rarity) and the page draws the
  plan: which stack goes in the hopper for each run and which piles land in which bin. Bins
  that hold more than one pile go round again. Eight color piles take three runs on four
  bins. Unread cards drop into a bin of their own. From the second run on (or with "already
  in my collection" ticked, also on the Machine page) cards are sorted but not saved twice.
- **Add a run later**: a run that sorted without saving keeps what it read. When it ends,
  the page asks whether to add its cards (**Review first**, **Add all** or **Leave them
  out**), and **Past runs** on the Machine page keeps an **Add to my collection** link for
  it. The review list shows every card with a tick, so one that isn't yours stays out. A
  card is never added twice from the same run.
- **Check scans** (`/review`): cards the scanner saved without being sure (a printing with
  look-alikes it couldn't tell apart, or a match that was only "likely"). Each is shown next
  to the other cards it could be: tap the right one and that copy is fixed and priced again.
  The doubt is the `Check` column of `collection.csv`, so it comes along from the Pi.
- **Cards found for your decks** (Decks page): every card a sort run, or a scan by hand, found
  for one of your decks stays on that deck's list, with its picture, the bin it dropped in and
  (for a swap) the card to take out, until you tick it off. Sort only runs count too, and the
  owner also sees the lists of the members the sorter pulls cards for.
- **Cards your decks share** (Decks page): which saved decks list the same card, whether you
  own a copy for each, and what is still to buy for real (missing, or a proxy stands in).
- **Bins** (`/bins`): a map of the sorter's bins, each called after what its rules put in it, and one line per rule saying
  what goes where. Tap a bin or a line to change it. A bin's name changes with its rules; type one and it stays.
- **Accepted trades** (Bins page, **Sort out something else**): once a trade is accepted, the sorter pulls the cards you
  owe into the bin you pick. It looks for the exact printing and finish, stops when it has them all, and doesn't save
  them into your collection again. Trades from the last 60 days count; **Already handed over** takes one off the list.
- **Fill a deck** (Bins page): a "card is in this deck" rule can stop once the deck has as many copies as its list
  says, so the first 17 Swamps go to the deck and the rest go on to the next rule. The count carries on over your runs.
- **Your last run, by these rules** (Bins page): which bin each card of a real run went to, and where the rules on the
  page would send it, before you save them.
- **Wanted cards** (Bins page) can be filled from what a deck is still missing, or from the
  cards you give in an open trade.
- **Trades that would work** (Trades page): for each member, their spare cards you are after
  and your spare cards they are after. Spare means in the trade binder, or copies past what
  their own decks use. One button fills in the trade; nothing is sent until you press Send.
- **Import from other apps** (Collection, Sources and imports): pick the file ManaBox,
  Moxfield, Archidekt, Deckbox, TCGplayer, Dragon Shield, Delver Lens or Helvault exported
  and SortR works out which one it is, or paste a list like `4 Lightning Bolt`. Every row
  that can't come in as written is shown first, with its line and the reason.

## Accounts: everyone has their own cards

Settings, **Accounts**, Turn on accounts. You become the owner: an admin with every
permission, and every card, deck, wishlist and trade already in the app stays yours
(nothing is moved; a backup is saved in `data/backups/` first). From then on everyone
logs in, and the login replaces the PIN lock.

Add people under **People and permissions**, or make an **invite link** there (for one person, or up to 5 or 20; it runs out after 1, 7 or 30 days) and text it to them: they pick their own username and password and join as a member or viewer. Only a hash of each link is kept, so copy it when it's shown. Each person gets their own collection,
decks, wishlist, alerts, trade binder, games and value history (in `data/users/<username>/`),
and scans from their phone land in their own collection. Pick a role or tick permissions:

**Anyone can sign up** (the same panel, the owner's switch, off until you turn it on) puts
**Create an account** on the login page. People who join that way are kept apart: they scan with
their phone and keep their own collection and decks, but they and your members don't see each
other's collections, names or trades, they never reach the sorter, and what they scan teaches the
shared scanner nothing. **Let in** makes one a member like the others. To keep the server safe
there are limits: 3 new accounts a day from one place, 50 a day in all and 500 at once, about
60 MB each, and 6 of them scanning live at a time. Store prices are looked up for members' cards;
everyone else sees those too, and Scryfall's for the rest. They can delete their own account, cards
and all, in Settings.

| Permission | Lets them |
|---|---|
| Scan | scan into their own collection with their phone's camera or photos |
| Edit | change their own collection, decks (and share links to them), wishlist, trades and games |
| Machine | run the sorting machine (Machine, Lights, Bins, the machine's camera, training); the machine saves into the cards of whoever is using it |
| Admin | everything, plus Maintenance, price checks and the accounts |

Member = Scan + Edit, Viewer = look only. Each account sees only what it can use: a member
gets no sorter status, training tab or machine buttons, and a viewer gets no scanning pages.

The owner can also **open anyone's account** (Settings, People and permissions, **Open account**)
and use SortR as them: their cards, decks, wishlist, trades, games, places, scan piles and country.
A yellow bar says whose account it is, with **Back to mine**. It lasts for that browser tab. The
scanner, the machine and the server aren't part of a member's account and stay out of the way
until you go back, and each change is noted in the App log on the Maintenance page. Other admins
can't open accounts, and members are told in Settings that the owner can. From the same list
an admin can rename people, log them out everywhere, or give them a new password.

The card database, prices, bins and the machine
are shared. Requests from the Pi or server itself always count as the owner. Locked out?
Delete `data/users.json` and the login is gone (everyone's cards stay; turn accounts on
again to get them back). `data/users.json.bak` next to it is a copy from the last save,
which the app uses by itself if `users.json` gets damaged. If neither can be read, the pages
say "users.json is damaged, so nobody can log in" and only the Pi or server itself gets in:
put back `users.json` from a backup, or delete it to turn accounts off.

### Trading between members

Every member can look at every other member's collection: **Whose cards** at the top of the
Collection page (read-only for members; the owner can change any member's cards from there).
Tap one of their cards and **Ask to trade for this**, or **Select** a few and **Ask to trade**,
or start on the **Trades** page: pick their cards you want and your cards you'd give, add a
note and send the offer. They **Accept**, **Decline** or **Counter** it (a counter is a new
offer back, with the cards already picked); you can cancel yours while it waits. When an
offer is accepted the cards move between the two collections, with their condition, language
and tags (not the price paid), and cards that are gone come off the trade binder. If either
side no longer has a card, nothing is traded. Offers are kept in `data/trade_offers.json`.
On the Trades page each side's list can show only the cards the other person wants: **On my
wishlist**, **Missing from my decks** (cards your saved decks need more copies of), or either;
your own list the same for their wishlist and decks. Wanted cards are marked and listed first.
Viewers (no Edit permission) can look but not trade.

## Commander Vault is part of the app now

Everything Commander Vault did lives here: collection sources, decks with the deck builder,
card lookup, the wishlist, the trade binder, games and the weekly Canadian prices. To move
your Vault data over once, export it from the Vault, then on the **Settings** page under
**Bring in Commander Vault** pick the file and press **Import**. Each Vault collection batch
becomes its own source on the Collection page, decks keep their guides, and the latest
prices come along so you don't wait for the first weekly check. Anything already brought in is
skipped, so importing twice is safe.

Cards come in through `data/collection.csv`, which uses ManaBox's column names (`Name`,
`Quantity`, `Set code`, `Collector number`, `Foil`, plus `Source`). ManaBox and Moxfield can
read it directly.

## Price bins (CAD)

Set the bins on the **Bins** page. Until you save rules there, the bins are `PRICE_BINS`
in `mtgscanner/config.py`. Defaults:

| Bin | Cards |
|---|---|
| 3 | $10 and up |
| 2 | $1 – $10 |
| 1 | Bulk, under $1 |
| 0 | No price known (most tokens) |

### Canadian prices

Once a week the app checks the Near Mint price of every card in your collection, decks,
wishlist and trade binder at Face to Face Games (the main price), then 401 Games, The Mythic
Store, Hobbiesville, Card Brawlers and L'Univers de la Carte, and saves them in `data/vault_prices.json`. Every printing
you own also gets its own price (up to 8,000 printings, the most valuable first), and that
is the price your card is valued at. The stores are asked through Shopify's public Storefront
API, which answers with every copy a store has in one request:

1. **Face to Face Games' price for that exact printing**, in stock or sold out.
2. If Face to Face Games doesn't list that printing: the next Montreal store that does
   (Card Brawlers, then L'Univers de la Carte), then Hobbiesville. A price from a store
   that has none left says "sold out there": it's the store's price, but nobody can buy
   at it today.
3. If no store lists it: Scryfall's US price of that same printing and finish, converted
   with the Bank of Canada's exchange rate for the day. The card's price then says
   "Scryfall US price", so you can tell an estimate from a store's price.

"That exact printing" means the product a store sells has the card's name, its set, its
collector number and its finish, in English and Near Mint (`mtgscanner/exact.py` reads each
store's titles and SKUs). A store price for another printing of the same card is never
used, a foil copy is never priced as a non-foil one, and signed, serial-numbered, oversized
and other-language copies are left out. When the app can't be sure a product is your
printing, the card gets no store price rather than a wrong one. Two limits: a printing sold
as both foil and etched foil under one collector number is priced as the foil, and prices
are for Near Mint copies whatever your copy's condition.

**The price watcher.** Store prices move every day (a sale starts, a card sells out), so the
cards you own are not left for the weekly check: the server watches them all day
(`mtgscanner/price_watch.py`). Every two minutes it reads what Face to Face Games changed
last and reads any of your cards on that list again right away, so a new price or a card
selling out reaches your collection within a few minutes. As a safety net it also reads
every card's store page again at least once an hour, 100 cards in one request, and it
counts whatever the store's list of changes missed. Cards you add (scanned, imported or
typed in) get their store price within a few minutes. A card at a store that holds only a
few of your cards is simply read every five minutes. **Settings, Prices and card data**
shows how fresh every price is and the latest changes, and the Collection page says
"every card checked in the last N minutes".

It is a polite guest: one request at a time with a pause after each, about 3,000 small
requests a day to Face to Face Games for a collection of 5,000 printings (one every half
minute), and only through the stores' Storefront API, never their web pages. A store that
says "too many requests" or stops answering is asked half as often, and half as often
again, until it answers, and the other stores' cards don't wait for it. It never guesses:
when a product's page no longer shows the copy that is your card, the stores are searched
again, and a card loses its store price only after two searches ten minutes apart both
found no store listing it. A store that doesn't answer never costs a card its price: the
last price stays, and the pages say how long ago it was read. The same goes for a card
Scryfall hasn't described yet (foil only? only in Japanese? that decides which product is
looked for): its price from before stays until Scryfall has, a day at most. If the watcher can't keep
up for six hours, the weekly check and the daily check of valuable cards take over as
before. A sorter Pi that a server reads its cards from leaves the watching to the server.

**The sorter sorts by the same prices.** The server hands its store prices to the sorter's
Pi with the check-ins it makes every 15 seconds anyway, once a minute at most when they
changed ([`mtgscanner/server_prices.py`](mtgscanner/server_prices.py)). The Pi prices
with them, so a card's bin, its saved price and a run's value are what the site shows, not
an estimate of the Pi's own. The Pi keeps what it was sent: when the server can't be
reached, sorting goes on with those prices. A card the site has never seen has no store
price anywhere yet, so the run asks the stores about it right before it picks the bin
([`mtgscanner/price_now.py`](mtgscanner/price_now.py)): usually one request to Face to
Face Games. The stores never hold a run up: it waits four seconds at most
(`SORT_PRICE_SECONDS` in `config.py`), then goes by what it has, and a store that doesn't
answer two cards in a row is left alone for five minutes, so a run without internet waits
for two cards, not for every card. While the Pi has the site's prices its own daily store
checks rest, so your internet connection doesn't ask the stores about the same cards twice.

A printing that only exists in Japanese (the Mystical Archive's Japanese paintings,
Kamigawa's full-art lands) is priced with Face to Face Games' "Japanese" product, which is
that card. A Japanese copy of a card that also exists in English is never used.

The per-name prices are only used where there is no printing, like the Commander card list
and decklists. Store prices are kept honest between checks: a printing the stores stopped
listing loses its price, one whose store didn't answer keeps its last price for three weeks
at most, and after an update that changes how printings are matched every saved printing
price is thrown out and looked up again. The same week it
updates the Commander card database (`data/carddb.json`, from Scryfall's bulk data) that Card
lookup and the deck builder use. **Settings, Prices and card data** runs either one now.
While the app runs it also fetches today's Scryfall prices for your whole collection twice
a day, and for each card it recognizes (start it with `--offline` to skip that and use the
database's prices). The rate is fetched once a day and saved in `data/usd_cad.json`. Offline, it uses the
last saved rate, or `USD_TO_CAD` in `config.py`. The `data/` folder is never committed, so
your prices stay on your computer.

### Montreal prices

When the scanner recognizes a card, the card panel shows what it costs in Montreal today:
Face to Face Games first, then Card Brawlers and L'Univers de la Carte. Only that exact
printing counts (the collector number and the set must both match, and the finish): a
store that only has other printings of the card shows nothing rather than a wrong price.
Each price links to the store's page for that printing, and a sold-out copy says so.
Answers are kept for 15 minutes. What the stores say is also saved as that printing's price
right away, so a card you scan today is valued at Montreal's price today instead of waiting
for the weekly check.
The Collection has a **Montreal** column (Face to Face Games' price for that printing, or
the next Montreal store's when Face to Face Games doesn't list it), and each card's details
list every Montreal store.

Carta Magica and L'Expédition run on Crystal Commerce, which refuses automated requests, and
Le Valet d'Coeur sits behind a bot check, so the app can't read their prices. The card panel
links to a search for the card on each of those sites instead. See `mtgscanner/montreal.py`.

### Prices where you live

Everyone picks their country (and city, if they like) when they sign up, and can change it
under **Settings, Where you are**. Only that choice is saved, never a GPS location. It sets:

| Where | Prices come from | Money |
|---|---|---|
| Canada | Canadian stores first (above), then Scryfall's US price | CAD |
| US, Mexico | TCGplayer's market price | USD, MXN |
| Europe | Cardmarket's trend price, then TCGplayer's when Cardmarket has none | EUR, GBP, CHF, SEK, ... |
| Anywhere else | Scryfall's US price | the local money when the Bank of Canada publishes it, else USD |

Every one of them is the price of that exact printing and finish, as above. TCGplayer and
Cardmarket prices come through Scryfall, which publishes them for each printing; no store
site is scraped. Money is converted with the Bank of Canada's daily rates
(`data/fx_rates.json`). An account that never picked a place is in Montreal.

On the Trades page, members in the same city come first, then the same country, then
the same part of the world. Prices on someone else's cards (their collection, a trade)
show in your own money. See `mtgscanner/region.py`.

## Run the tests

```bash
pytest
```

## Known limits (for now)

- **Same art, different set.** Reprints that reuse the exact same art and frame differ only
  in small details. The scanner compares those (step 5 above) and gets most of them right,
  not all: double-check the set on cards that matter.
- **Foil glare** can hide the card. Tilt your light or use a diffuser.
- **Low-contrast art** (hazy, pale artwork) under warm lighting can fail to match.
  The camera rig's white LED and fixed card position fix most of this.
- **Non-English cards** aren't in the default database.

---

## Hardware

The parts list is [SHOPPING.md](SHOPPING.md): a Raspberry Pi 5 with Camera Module 3, four
MG90S servos on a PCA9685 servo board (with its own 5 V supply, apart from the Pi's), and the
feeder motor and its driver. The current machine is the Mault sorter,
designed by @laundrysoap ([MakerWorld](https://makerworld.com/en/models/3066180)): how the same electronics
fit it is in [`hardware/mault/MAULT.md`](hardware/mault/MAULT.md). The machine before it, the
Sorter Mk2, is in [`hardware/mk2/MK2.md`](hardware/mk2/MK2.md).

On the Sorter Mk2 and the first machine, **Machine → Start sorting** feeds each card, scans it,
and drops it into its bin (on the Mault sorter the bin and feed test buttons work; full runs follow) ([`mtgscanner/machine.py`](mtgscanner/machine.py) moves the parts,
[`mtgscanner/sort_run.py`](mtgscanner/sort_run.py) runs the sort).

**Machine → Machine health** (`/machine/health`) shows everything the sorter reports in one
place, live: the Pi's temperature, power and throttling, the camera, where each servo is and
when it last moved (with saved angles outside 10-170° flagged), every feeder pulse and what each
fed card did, the bin-full and bin-in sensors, the lights and power relay, recent scans and
misreads, and the jams and errors since the app started. The same data is JSON at
`/api/machine/health` (`?download=1` saves it as a file). On the server it comes from the Pi
through `MTG_MACHINE_URL` ([`mtgscanner/health.py`](mtgscanner/health.py)).

### Phase 2: camera rig

- Print the scan station in [`hardware/`](hardware/). It holds the Pi camera 12 cm above a white
  card pocket, with LED light from the sides. The card always lands in the same spot, which makes
  recognition very reliable.
- Install Raspberry Pi OS, copy this folder over, and run `scan.py` as-is.

### RGB light bars (optional)

The app can drive 5 V addressable RGB bars (WS2812, sold as "3-pin ARGB" for PC cases)
from the **Lights** page (`/lights`): on/off, color, brightness, effects (solid, breathe,
rainbow, sweep), and a short flash when a card is saved, valuable or on your wishlist,
unsure, or not recognized. The page shows a live preview, so it works on a PC too.

Wiring, in short (the Lights page has the full notes):

- **5V** and **GND** from the bars to the 5 V supply. **Never 12 V.**
- **Data** to **GPIO10, pin 19** on the Pi (the SPI MOSI pin). The bars and the Pi share a ground.
- SPI has to be on: press **Turn SPI on** on the Lights page (or run `deploy/setup.sh`), then reboot.

Full white is about 60 mA per LED, so the app dims the bars to stay under 1 A
(`LIGHTS_MAX_AMPS` in `mtgscanner/config.py`) and starts at 30% brightness. The Pi 5 can't
use the usual `rpi_ws281x` library, so the colors go out over SPI with no extra package.
