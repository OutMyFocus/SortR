#!/bin/bash
# Is a sort run going on this Pi? Exit 0 if so, 1 if not. The timer's updates (update.sh and
# update-docker.sh) ask before they restart the app, so a run is never cut off halfway.
# An app that doesn't answer, or answers with anything else, counts as no run: a broken
# version must never keep its own fix out.
curl -fsS -m 5 http://127.0.0.1:5000/api/machine/sort 2>/dev/null \
    | python3 -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("running") is True else 1)' 2>/dev/null \
    || exit 1
