# SPDX-License-Identifier: GPL-2.0-or-later
# Read by ../start.sh, before enigma2 starts.
clock=/opt/dvb-testfarm/settable-clock

head -c 8 /dev/zero >"$clock/state"
echo "$clock/clock.so" >>/etc/ld.so.preload
