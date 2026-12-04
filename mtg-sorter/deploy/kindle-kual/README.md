# SortR on a jailbroken Kindle

Two ways to open the sorter's Kindle page (`/kindle`, see `mtgscanner/kindle.py`) from the
Kindle's library or launcher.

## Scriptlets (WinterBreak and newer jailbreaks)

Copy the two files in `documents/` into the Kindle's `documents` folder. They show up in the
library like books:

- **SortR Panel**: keeps the screen on and opens the Kindle's web browser at
  `https://mtg.outmyfocus.com/kindle`
- **SortR Sleep Again**: lets the Kindle go to sleep again

## KUAL (older jailbreaks)

Copy the `sortr` folder into the Kindle's `extensions` folder. KUAL then has a **SortR**
menu with the same choices.

## Notes

- The first time, log in on the page with your SortR username and password.
- Change `URL` in the scripts if the website moves (the Pi's own page is
  `http://10.0.0.247:5000/kindle?stay=1`).
- If the browser opens on its start page instead of the panel, type the address once and
  bookmark it.
