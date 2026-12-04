# SortR on a jailbroken Kindle (KUAL)

A KUAL menu for the sorter's Kindle page (`/kindle`, see `mtgscanner/kindle.py`).

1. Plug the Kindle into a computer. It shows up as a drive called Kindle.
2. Copy the `sortr` folder into the Kindle's `extensions` folder (next to KUAL's own).
3. Eject the Kindle. Open KUAL: there is a **SortR** menu with
   - **Open the sorter panel**: the Kindle's web browser at `https://mtg.outmyfocus.com/kindle`
   - **Keep the screen on**: no screensaver while the panel is up
   - **Let the Kindle sleep again**
4. The first time, log in on the page with your SortR username and password.

Change `URL` at the top of `sortr/sortr.sh` if the website moves (the Pi's own page is
`http://10.0.0.247:5000/kindle?stay=1`).

If "Open the sorter panel" only opens the browser's start page, open the web browser from
the Kindle's menu and type the address once; it stays in the browser's bookmarks.
