#!/bin/sh
# Name: SortR
# Author: NicTsib
# DontUseFBInk
# Opens the SortR panel: starts KOReader straight into the plugin (koreader/plugins/sortr.koplugin).
# Copy into the Kindle's documents folder: it shows up in the library like a book; tap it.
touch /mnt/us/koreader/settings/sortr.autostart
if [ -x /var/local/kmc/bin/kpm ]; then
    /var/local/kmc/bin/kpm launch koreader --asap
else
    /mnt/us/koreader/koreader.sh --asap
fi
