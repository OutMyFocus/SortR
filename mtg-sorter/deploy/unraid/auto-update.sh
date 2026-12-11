#!/bin/bash
# Keeps the mtg-sorter container on an Unraid server on the newest image, by itself: what
# pressing Check for updates and then Update on the Docker tab does, every 5 minutes.
#
# Put it on the flash drive and switch it on (once, in Unraid's terminal):
#
#   mkdir -p /boot/config/plugins/mtg-sorter
#   curl -fsSL https://raw.githubusercontent.com/OutMyFocus/SortR/main/mtg-sorter/deploy/unraid/auto-update.sh \
#        -o /boot/config/plugins/mtg-sorter/auto-update.sh
#   bash /boot/config/plugins/mtg-sorter/auto-update.sh install
#
#   bash /boot/config/plugins/mtg-sorter/auto-update.sh            check now
#   bash /boot/config/plugins/mtg-sorter/auto-update.sh remove     switch it off again
#
# Each run:
#   1. Downloads the image the container was made from. Nothing new: done.
#   2. Waits if the app says it's busy (someone is scanning, or a price check is running):
#      it writes data/update_hold while it is, and the update is tried again 5 minutes later.
#   3. Runs Unraid's own update for the container (the Update button's script), so the
#      Docker tab and the container's settings stay exactly as they are.
#   4. Checks the app answers again.
# What happened is written to the app's data folder (update_status.json): the Maintenance
# page shows it under Updates.
set -uo pipefail

NAME=${MTG_CONTAINER:-mtg-sorter}
SELF=/boot/config/plugins/mtg-sorter/auto-update.sh
CRON=/boot/config/plugins/dynamix/mtg-sorter-update.cron
UPDATE=/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/update_container
HOLD_SECONDS=180

case "${1:-}" in
    install)
        mkdir -p "$(dirname "$CRON")"
        printf '# Keep the %s container on the newest image\n*/5 * * * * MTG_CONTAINER=%s bash %s >/dev/null 2>&1\n' "$NAME" "$NAME" "$SELF" > "$CRON"
        update_cron
        echo "On: $NAME is checked every 5 minutes. Checking now."
        ;;
    remove)
        rm -f "$CRON"
        update_cron
        echo "Off: $NAME updates from the Docker tab again."
        exit 0
        ;;
esac

exec 9>/var/run/mtg-sorter-auto-update.lock
flock -n 9 || exit 0   # the last run is still going

image=$(docker inspect -f '{{.Config.Image}}' "$NAME" 2>/dev/null) || { echo "No container named $NAME"; exit 0; }
data=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$NAME")
port=$(docker inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{(index $b 0).HostPort}} {{end}}' "$NAME" | awk '{print $1}')

image_version() {
    docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null \
        | sed -n 's/^MTG_VERSION=//p' | cut -c1-7
}

status() {
    [ -n "$data" ] && [ -d "$data" ] || return 0
    local msg=${2//\\/\\\\}; msg=${msg//\"/\\\"}
    printf '{"result": "%s", "message": "%s", "time": "%s", "commit": "%s", "by": "unraid"}\n' \
        "$1" "$msg" "$(date -Iseconds)" "$(image_version "$image")" > "$data/update_status.json.tmp" \
        && mv "$data/update_status.json.tmp" "$data/update_status.json"
}

running=$(docker inspect -f '{{.Image}}' "$NAME")
if ! docker pull -q "$image" >/dev/null 2>&1; then
    status failed "Couldn't download the newest version. Is the internet up?"
    exit 1
fi
newest=$(docker image inspect -f '{{.Id}}' "$image")
if [ "$running" = "$newest" ]; then
    status "up to date" "Up to date (version $(image_version "$image"))."
    exit 0
fi

# Something new. Not in the middle of somebody's scanning, though.
hold="$data/update_hold"
if [ -e "$hold" ] && [ $(( $(date +%s) - $(stat -c %Y "$hold") )) -lt "$HOLD_SECONDS" ]; then
    status waiting "A new version is ready. It installs as soon as nobody is scanning."
    exit 0
fi

if [ ! -f "$UPDATE" ]; then
    status failed "A new version is ready, but Unraid's update script wasn't found. Press Update on the Docker tab."
    exit 1
fi
if [ -x "$UPDATE" ]; then "$UPDATE" "$NAME"; else php -q "$UPDATE" "$NAME"; fi >/dev/null 2>&1

# Did it come back?
for _ in $(seq 45); do
    sleep 2
    if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = "true" ] \
        && { [ -z "$port" ] || curl -fsS -m 5 -o /dev/null "http://127.0.0.1:$port/login" \
             || curl -fsS -m 5 -o /dev/null "http://127.0.0.1:$port/"; }; then
        if [ "$(docker inspect -f '{{.Image}}' "$NAME")" = "$newest" ]; then
            status updated "Updated to version $(image_version "$image")."
            exit 0
        fi
        break
    fi
done
status failed "The new version was downloaded but the app didn't come back with it. Look at the container's log on the Docker tab."
exit 1
