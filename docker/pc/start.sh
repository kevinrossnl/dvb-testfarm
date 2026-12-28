#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The main process of the container. It ends when its input is closed: when the
# test is over, and also when the run of pytest is killed.
here=/opt/dvb-testfarm

python3 "$here/place.py" "$here/version" / || exit 1

mkdir -p /dev/input
Xvfb "$DISPLAY" -screen 0 1280x720x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
for _ in $(seq 100); do
  test -S "/tmp/.X11-unix/X${DISPLAY#:}" && screen=yes && break
  sleep 0.1
done
test -n "$screen" || { cat /tmp/xvfb.log; exit 1; }

# What a plugin wants to do before enigma2 starts. docs/pc.md explains it.
for extra in "$here"/start.d/*.sh; do
  test -e "$extra" && . "$extra"
done

ulimit -c 0
(
  /usr/bin/enigma2 >/tmp/enigma2.log 2>&1 </dev/null
  echo $? >"$here/ended"
) &

echo ready
cat >/dev/null
