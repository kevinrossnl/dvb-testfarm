# SPDX-License-Identifier: GPL-2.0-or-later
# Read by ../start.sh, before enigma2 starts.
tuner=/opt/dvb-testfarm/pretend-tuner

python3 "$tuner/tuner.py" serve >/tmp/pretend-tuner.log 2>&1 </dev/null &
for _ in $(seq 100); do
  test -S "$tuner/control" && break
  sleep 0.1
done
test -S "$tuner/control" || { cat /tmp/pretend-tuner.log; exit 1; }

# enigma2 looks which files there are. What it opens is not these, but tuner.py.
mkdir -p /dev/dvb/adapter0
for name in frontend0 frontend1 frontend2 demux0 demux1 demux2 demux3; do
  touch "/dev/dvb/adapter0/$name"
done
# For every program from now on, so also for enigma2 when a test starts it again.
echo "$tuner/tuner.so" >/etc/ld.so.preload
cat "$tuner/settings" >>/etc/enigma2/settings
