#!/bin/sh
# SortR on a jailbroken Kindle (KUAL menu > SortR). Copy the whole "sortr" folder into
# the Kindle's extensions folder. Change URL if the sorter's website moves.
URL="https://mtg.outmyfocus.com/kindle"

case "$1" in
  open)
    # the Kindle's own web browser, straight to the sorter panel
    lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser?view=$URL"
    ;;
  awake)
    # no screensaver while the panel is up (until "Let the Kindle sleep again" or a restart)
    lipc-set-prop com.lab126.powerd preventScreenSaver 1
    ;;
  sleep)
    lipc-set-prop com.lab126.powerd preventScreenSaver 0
    ;;
esac
