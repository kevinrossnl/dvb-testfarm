#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# The main process of the container, in the shell of the image itself. It ends
# when its input is closed: when the test is over, and also when the run of
# pytest is killed.
here=/opt/dvb-testfarm

if [ ! -e "$here/without-enigma2" ]; then
  if [ -e "$here/version" ]; then
    python3 "$here/place.py" "$here/version" / || exit 1
  fi

  # The driver of Bluetooth is a closed library that ends enigma2 when it finds no chip.
  mkdir -p "$here/left-out"
  for driver in /usr/lib/enigma2/python/Plugins/*/*/_vubt.so; do
    test -e "$driver" && mv "${driver%/*}" "$here/left-out/"
  done

  mkdir -p /dev/input
  # The screen: an empty file that takes no room. See screen.h.
  dd if=/dev/zero of=/dev/fb0 bs=1048576 count=0 seek=33 2>/dev/null || exit 1

  chip=$(sed -n "s/^socfamily='*\([^']*\)'*/\1/p" /usr/lib/enigma.info 2>/dev/null)
  echo "${chip:-unknown}" >"$here/chipset"

  # What a plugin wants to do before enigma2 starts, as in docker/pc/start.sh.
  for extra in "$here"/start.d/*.sh; do
    test -e "$extra" && . "$extra"
  done

  /bin/sh "$here/enigma2.sh" &
fi

echo ready
cat >/dev/null
