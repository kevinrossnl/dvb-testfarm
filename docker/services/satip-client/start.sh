#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The main process of the container. It ends when its input is closed: when the
# test is over, and also when the run of pytest is killed.
here=/opt/dvb-testfarm

python3 "$here/driver.py" serve >/tmp/driver.log 2>&1 </dev/null &
for _ in $(seq 100); do
  test -S "$here/control" && ready=yes && break
  sleep 0.1
done
test -n "$ready" || { cat /tmp/driver.log; exit 1; }

echo "0=vtuner_type:satip_client,tuner_type:DVB-S,ipaddr:127.0.0.1" >/etc/vtuner.conf
# New memory is filled with zeros. A value that the client never set is then the
# same in every run, and not what happened to be in memory. Without tcache_count=0
# that would not hold for memory that was used before.
export GLIBC_TUNABLES=glibc.malloc.tcache_count=0:glibc.malloc.perturb=255
LD_PRELOAD="$here/vtuner.so" \
  satipclient -l 4 >/tmp/satip-client.log 2>&1 </dev/null &

echo ready
cat >/dev/null
