#!/bin/sh
# Name: SortR Browser
# Author: NicTsib
# The spare way in: the sorter's simple page (/kindle) in the Kindle's own web browser,
# with the screen kept on. Copy into the Kindle's documents folder and tap it in the library.
URL="https://mtg.outmyfocus.com/kindle"

lipc-set-prop com.lab126.powerd preventScreenSaver 1
lipc-set-prop com.lab126.appmgrd start "app://com.lab126.browser#going?url=$URL"
