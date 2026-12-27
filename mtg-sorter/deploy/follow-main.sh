#!/bin/bash
# Moves the Pi's copy of the repo to the main that was just fetched: follow-main.sh REPO
# (run as the user who owns the copy). Normally that is a plain fast-forward. When main's
# history was written again, the copy can't fast-forward, so it moves over to the new main,
# but only if nothing was made on the Pi: no edited files, and the version it is on is one
# main has had (git keeps that list in the log of origin/main).
set -euo pipefail
cd "$1"

git merge -q --ff-only origin/main 2>/dev/null && exit 0

[ -z "$(git status --porcelain --untracked-files=no)" ] || exit 1
had=$(git log -g --format=%H origin/main)
grep -qx "$(git rev-parse HEAD)" <<<"$had" || exit 1
git reset -q --hard origin/main
echo "main's history was written again: moved over to it"
