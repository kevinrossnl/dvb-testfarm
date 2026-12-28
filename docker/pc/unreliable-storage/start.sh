# SPDX-License-Identifier: GPL-2.0-or-later
# Read by ../start.sh, before enigma2 starts.
storage=/opt/dvb-testfarm/unreliable-storage

head -c 4096 /dev/zero >"$storage/state"
echo "$storage/storage.so" >>/etc/ld.so.preload
