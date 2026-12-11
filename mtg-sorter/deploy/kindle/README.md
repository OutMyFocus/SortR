# SortR on a jailbroken Kindle

A control panel for the sorter on an e-ink Kindle propped next to the machine. Made for a
Kindle Colorsoft with a scriptlet jailbreak (WinterBreak family) and
[KOReader](https://koreader.rocks) installed.

## The app (KOReader plugin)

`sortr.koplugin/` is a KOReader plugin. It logs in to the SortR website once, then shows
what the machine is doing with big buttons:

| The machine is | Buttons |
| --- | --- |
| ready or stopped | **Start sorting**, **Home** |
| sorting | **STOP** |
| waiting on a card | **Look again**, **Unread bin**, **Stop** |
| waiting on a full bin | **Carry on**, **Unread bin**, **Stop** |

Under the buttons: this run's counts, each bin, the machine's health and the collection.
It looks again every 5 seconds during a run (15 when idle) and keeps the screen on while
it is open.

### Install

1. Plug the Kindle into a computer.
2. Copy the `sortr.koplugin` folder into the Kindle's `koreader/plugins` folder.
3. Copy `documents/SortR.sh` into the Kindle's `documents` folder.
4. Eject, then tap **SortR** in the Kindle's library (the home screen, not inside KOReader).
   Or, inside KOReader: top menu > tools (wrench) > **SortR panel**.
5. The first time, type your SortR username and password. The website box is already
   filled in; for the Pi's own page use `10.0.0.247:5000`.

The login is kept in `koreader/settings/sortr.lua`. If the panel ever fails, KOReader keeps
going and writes the reason to `koreader/crash.log`.

### Files

- `sortrlogic.lua`: what to show for each answer from the website (tested in
  `tests/test_kindle_plugin.py`)
- `sortrapi.lua`: the website calls (`/api/login`, `/api/machine/sort`, ...)
- `main.lua`: the screen

## The spare way in (web browser)

`documents/SortR Browser.sh` opens the Kindle's own web browser at the simple page
`https://mtg.outmyfocus.com/kindle` (see `mtgscanner/kindle.py`) and keeps the screen on;
`documents/SortR Sleep Again.sh` lets the Kindle sleep again. If the browser opens on its
start page, type the address once and bookmark it.
