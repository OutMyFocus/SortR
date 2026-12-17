# The scanner on your Unraid server

The app runs as a Docker container on the server. Every device on your network (PC, phone,
tablet) opens the same app, and all scans land in the same collection. The server has no
camera: you scan with the camera of whatever device you're holding, or by uploading photos.
The Raspberry Pi keeps running the sorter machine itself (feeder, servos, Pi camera).

Three steps: start the container, give it an https address (the phone camera needs one),
move your data over from the Pi.

## 1. Start the container

On Unraid, **Docker → Add Container**, and fill in:

| Field | Value |
|---|---|
| Name | `mtg-sorter` |
| Repository | `ghcr.io/outmyfocus/mtg-sorter:latest` |
| Network type | Bridge |
| WebUI | `http://[IP]:[PORT:5000]` |
| Port (Add another Path, Port...) | Container port `5000`, host port `5000` |
| Path (Add another Path, Port...) | Container path `/data`, host path `/mnt/user/appdata/mtg-sorter` |

Press **Apply**. Unraid pulls the image and starts it. Open `http://<server's IP>:5000` on any
device at home: the app is there, with an empty collection for now.

Rather than typing the fields: copy [`unraid/mtg-sorter.xml`](unraid/mtg-sorter.xml) to
`/boot/config/plugins/dockerMan/templates-user/` on the server, then pick **mtg-sorter** in
the template dropdown of Add Container.

> If the pull fails with "denied", the image is still private on GitHub. On
> github.com/OutMyFocus/SortR, open **Packages → mtg-sorter → Package settings → Change
> visibility → Public** (needed once). The image is built by the `mtg-sorter image` workflow
> every time `mtg-sorter/` changes on `main`.

### Updates

Unraid's Docker tab: **Check for updates**, then **Update** next to mtg-sorter. Your data
stays in `/mnt/user/appdata/mtg-sorter` and is never touched by an update. (The app can't
update itself from inside Docker.)

**Let the server do it by itself.** `deploy/unraid/auto-update.sh` does those two presses
every 5 minutes: it downloads the newest image and, when it's new, runs Unraid's own update
for the container, so the Docker tab and the container's settings stay as they are. It waits
while someone is scanning or a price check is running, and the app's Maintenance page shows
what it did under Updates. Switch it on once, in Unraid's terminal (the `>_` button):

```bash
mkdir -p /boot/config/plugins/mtg-sorter
curl -fsSL https://raw.githubusercontent.com/OutMyFocus/SortR/main/mtg-sorter/deploy/unraid/auto-update.sh \
     -o /boot/config/plugins/mtg-sorter/auto-update.sh
bash /boot/config/plugins/mtg-sorter/auto-update.sh install
```

It lives on the flash drive, so it's still there after the server restarts. To switch it off:
`bash /boot/config/plugins/mtg-sorter/auto-update.sh remove`. A container with another
name: put `MTG_CONTAINER=its-name` in front of the commands.

Pages that are open when an update arrives (a phone's home-screen app too) load the new
version by themselves the next time they're out of sight, or from the small "SortR was
updated" bar.

### Backups

The app backs itself up once a day into `/mnt/user/appdata/mtg-sorter/backups` and keeps the
last 30 (the Maintenance page lists them under **Kept on this machine**; more in
[MAINTENANCE.md](../MAINTENANCE.md#backups-it-makes-by-itself)). That folder is on the same
disk as the data. To have them on another disk or share as well, add to the container:

| Field | Value |
|---|---|
| Path | container `/backups`, host e.g. `/mnt/user/backups/mtg-sorter` |
| Variable | `MTG_BACKUP_DIR` = `/backups` |

### If the container stops and stays stopped

Unraid's form sets no Docker restart policy, so a container whose app exits (a crash, or an
older version's Restart button) stays stopped until you press Start. Give it one: **Docker →
mtg-sorter → Edit**, switch to **Advanced view** (top right), and put `--restart=unless-stopped`
in **Extra Parameters**, then Apply. The template in this folder already has it. Also turn the
**Autostart** toggle on next to the container, so it comes back after a server reboot.

### Without Unraid's form

Any Docker host works the same way:

```bash
docker run -d --name mtg-sorter --restart unless-stopped -p 5000:5000 \
  -v /path/for/its/data:/data ghcr.io/outmyfocus/mtg-sorter:latest
```

or, from a checkout of this repository, `cd mtg-sorter && docker compose up -d`
(see [`../docker-compose.yml`](../docker-compose.yml)).

## 2. An https address, so phones can use their camera

Browsers only share the camera with pages on **https** (or `localhost`). `http://server:5000`
is fine for looking at the collection, but the Scan page's **This device's camera** option
stays greyed out on it. The easy fix on Unraid 7 is its Tailscale integration: it gives the
container its own private https address, reachable from any of your devices that run
Tailscale, at home or away, with no port opened on your router.

1. Install the **Tailscale** plugin from Apps if you haven't (recommended, not required), and
   sign the server in.
2. **Docker → mtg-sorter → Edit**. Turn on **Use Tailscale**.
3. **Tailscale hostname:** `mtg` (or anything unique on your tailnet).
4. Leave exit node, userspace networking and SSH alone.
5. **Serve:** on. (Not Funnel: that would put the app, which has no login unless you turn on
   Accounts or set a PIN in Settings, on the public internet.) Leave the port on auto-detect; it uses the WebUI port.
6. **Apply**, then open the container's log and click the **To authenticate, visit...** link
   to approve it on your tailnet.
7. The log (or the Tailscale admin console) shows the address, like
   `https://mtg.<your-tailnet>.ts.net`. Open it on your phone, go to **Scan**, and pick
   **This device's camera** in the camera menu (or the button on the "No camera" panel). The
   phone asks once for camera permission.

If the log says `Couldn't detect persistent Docker directory for .tailscale_state`: Edit the
container, turn on **Show advanced settings**, set **State directory** to
`/data/.tailscale_state`, and restart it.

Tailscale's own guide for this: https://docs.unraid.net/go/tailscale-docker/

**No Tailscale?** A Cloudflare Tunnel with Cloudflare Access in front works too
([REMOTE_ACCESS.md](REMOTE_ACCESS.md), step 3, pointing at `mtg-sorter:5000` instead of the
Pi). For your own PC only, Chrome can be told to treat the plain address as secure:
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://<server's IP>:5000`.

## 3. Move your cards over from the Pi

The server starts with an empty card database and collection. The Pi has both, and they
move in one zip:

1. On the Pi's app (`http://mtgsorter.local:5000`): **Maintenance → Backup → Download** (the
   zip holds the card database with everything it learned, your collection, decks, bins,
   wishlist and settings).
2. On the server's app: **Maintenance → Restore a backup…**, pick that zip. The page sees it
   was made on the Pi and ticks **Cards and collection only**, so the server keeps its own
   camera and login settings. Press **Restore**. The app restarts with your cards in it.

From then on, scan on the server. The Pi keeps its own copy for the sorter; do the same
backup-and-restore the other way whenever the sorter should know about cards you added on
the server (merging the two automatically is a later step). On that return trip, keep
**Cards and collection only** ticked: otherwise the server's backup would replace the Pi's
camera and scan-bed set-up, its servo angles and its logins.

To make the server know every card: **Maintenance → Card database → Download every card**
(30-60 minutes; scanning keeps working). From the server's terminal it's
`docker exec mtg-sorter python build_db.py --all` (stop and resume it any time). When it
finishes, restart the app (**Maintenance → Restart app**, or `docker restart mtg-sorter`) so
the scanner picks up the new cards. The button does that by itself as it goes.

## The sorter's own camera and machine, from the server

Give the container the Pi's address (the **Sorter's Pi** field, `MTG_MACHINE_URL`, e.g.
`http://10.0.0.247:5000`) and the server's pages reach the machine:

- **Scan:** the camera menu gains **Sorter's Pi camera**. The server watches the Pi's live
  stream and recognizes the cards on the scan bed itself, so what you scan on the machine lands
  in the server's collection. With no camera of its own, the server starts on the Pi's camera.
  (The Pi's own page keeps scanning too; turn its Auto-save off if you don't want the Pi's
  separate collection to fill up as well.)
- **Machine** and **Lights:** the servos, feeder and light bars are the Pi's, driven over the
  network.
- **One collection:** a sort run happens on the Pi, so the Pi saves those cards first. Every
  15 seconds the server copies whatever the Pi saved since last time into its own collection
  (the Pi owner's cards to the owner here, another Pi account's to the same username here).
  The first time it only notes where the Pi's collection ends: cards the Pi held before stay
  on the Pi. Maintenance shows the link as **Cards from the sorter**.
- **One address:** while the server keeps asking, opening the Pi's own address
  (`http://10.0.0.247:5000`) sends the browser to the server's site, so there's only one app to
  look at. The server learns its site from the Cloudflare tunnel the first time you open a
  page through it; set `MTG_PUBLIC_URL` (e.g. `https://mtg.example.com`, the **Site address**
  field) to pick it yourself. The Pi's own screen, its API and its camera stream stay as they
  are, the Pi's pages come back by themselves when the server is off, and adding `?stay=1` to
  a Pi address keeps that browser on the Pi (for its Maintenance page, say).

If the Pi has a PIN or accounts on, also set `MTG_MACHINE_KEY` to the Pi's `data/machine_key`
(`mtg machine-key` on the Pi prints it).

## How scanning from a phone works

The phone's browser opens its camera and sends a picture to the server about eight times a
second; the server runs the same recognition the Pi does and sends back what it found, which
the page draws over the live video. Every phone gets a scanner of its own, so several people
can scan at the same time, each with their own table and session, and the machine's camera
(on the Pi) carries on untouched. The name typed under **Scanning as** is saved with each card
in the collection's Source column, so you can tell whose cards are whose on the Collection
page. Closing the page drops its scanner (its cards are already saved); a page left in the
background pauses and picks up again when it comes back. Everything else on the Scan page
(Auto-save, foil, slots, training, the photo upload) works exactly as before.

**Away from home:** the Tailscale address works anywhere your phone has Tailscale on.
**Friends:** they need a way in first. Cloudflare Tunnel with Cloudflare Access (an emailed
code; see [REMOTE_ACCESS.md](REMOTE_ACCESS.md), step 3) is the easy one, since they install
nothing. Before sharing any link, turn on Accounts (Settings, **Accounts**, Turn on accounts)
and give each friend their own login, or an invite link, as a member or viewer. They get their
own cards and can't reach Maintenance. Don't use a PIN for this: it's one shared code that
unlocks everything, Restart, Restore and Wi-Fi included.

## The sorter machine

The servos and feeder are wired to the sorter's Pi. To drive them from this server's Machine
page, fill in **Sorter's Pi** (`MTG_MACHINE_URL`, e.g. `http://10.0.0.247:5000`) on the
container. The Pi can also run this same image, so both have the same version: see
[PI_DOCKER.md](PI_DOCKER.md).

## A public demo (optional)

A second container that anyone can click around in, with sample cards and every change turned
off. It has its own data folder, so it never sees your real collection, accounts or machine.

1. Docker tab, **Add Container**, same image `ghcr.io/outmyfocus/mtg-sorter:latest`, with:

   | Field | Value |
   |---|---|
   | Name | `sortr-demo` |
   | Port | container `5000`, host `5060` |
   | Path | container `/data`, host `/mnt/user/appdata/sortr-demo` (a NEW, empty folder) |
   | Variable | `MTG_DEMO` = `1` |

   On its first start it downloads one set (Bloomburrow, a few minutes) and fills the
   collection with 160 sample cards. Another set: add the variable `MTG_DEMO_SETS`, e.g. `fdn`.
2. In Cloudflare Zero Trust, the same tunnel, **Public Hostname**, add
   `demo.<your domain>` pointing at `http://<server's IP>:5060`. No login: it's meant to be open.

In the demo, the machine, Maintenance and server pages are hidden, and every button that would
change something answers "Changes are off in the demo". A bar at the top of each page says so
and links to this repository.
