#!/bin/sh
# Name: SortR Panel
# Author: NicTsib
# Opens the sorter's control panel in the Kindle's web browser and keeps the screen on.
# Copy into the Kindle's documents folder: it shows up in the library like a book; tap it.
URL="https://mtg.outmyfocus.com/kindle"

lipc-set-prop com.lab126.powerd preventScreenSaver 1
lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser?view=$URL"
