# SPDX-License-Identifier: GPL-2.0-or-later
"""Is a receiver fit for a test, and does nobody need it now?

There are two kinds of answers. A problem makes a receiver unhealthy, and
devices.yaml says what happens then. A recording means that somebody is using
the receiver: that is `busy`, and no setting makes a test run anyway.
"""

import re
import time

from .outcome import NoResult, Reason

CLOCK = 120  # seconds the clock may be off
JUST_STARTED = 60  # seconds; until then the program changes things by itself

# A recording is a file that the program has open for writing. That also finds the
# recordings somebody started with the remote control: they have no timer. Playing a
# recording opens the same file, but for reading.
SCRIPT = """\
echo "time $(date +%s 2>/dev/null)"
read -r uptime rest </proc/uptime
echo "uptime ${uptime%%.*}"
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" || continue
  folder=${file%/comm}
  case $name in
    @PROGRAM@)
      echo "program $(sed 's/.*) //' "$folder/stat" | cut -d ' ' -f 20)"
      for link in "$folder"/fd/*; do
        case $(readlink "$link") in
          *.ts|*.stream|*.mp4|*.mkv|*.m2ts|*.m4a|*.mp3) ;;
          *) continue ;;
        esac
        flags=$(sed -n 's/^flags:[^0-9]*[0-9]*\\([0-9]\\)$/\\1/p' "$folder/fdinfo/${link##*/}")
        case $flags in 1|2|5|6) echo recording ;; esac
      done ;;
    opkg|opkg-cl|dpkg|apt-get|ofgwrite*) echo "installing $name" ;;
  esac
done 2>/dev/null
df -Pk / 2>/dev/null | sed -n '2,$s/^/df /p'
sed -n 's/^[^ ]* \\/ [^ ]* \\([^ ]*\\).*/root \\1/p' /proc/mounts
"""
STREAM = """\
cat /proc/net/tcp /proc/net/tcp6 2>/dev/null |
  sed -n 's/^ *[0-9]*: \\([0-9A-F]*\\):@PORT@ [^ ]* 01 .*/stream \\1/p'
"""
LOOPBACK = re.compile(r"7F$|^0{24}01000000$")


def script(system):
    ports = [STREAM.replace("@PORT@", f"{port:04X}") for port in system.stream_ports]
    return "".join([system.fill(SCRIPT), system.timers, *ports, "true\n"])


def check(ssh, system, min_free_mb, quiet_minutes):
    """Return a list of problems. Raise NoResult when somebody needs the receiver."""
    found = {}
    for line in ssh.ask(script(system)).splitlines():
        name, _, value = line.partition(" ")
        found.setdefault(name, []).append(value)
    now = time.time()

    if "recording" in found:
        raise busy(ssh, "a recording is running")
    if any(not LOOPBACK.search(address) for address in found.get("stream", ())):
        raise busy(ssh, "it streams to another device")
    problems = []
    clock = found["time"][0]
    if not clock.isdigit():
        problems.append("the clock cannot be read")
    elif abs(int(clock) - now) > CLOCK:
        problems.append(
            f"the clock is wrong by {abs(int(clock) - now):.0f} s, so timers cannot be trusted"
        )
    else:
        check_timers(ssh, found.get("timer", ()), int(clock), quiet_minutes)

    uptime = int(found["uptime"][0])
    if "program" not in found:
        problems.append(f"{system.name} is not running")
    elif started := found["program"][0]:
        age = uptime - int(started) // 100  # in ticks, 100 in a second
        if age < JUST_STARTED:
            problems.append(f"{system.name} started only {age} s ago")
    if "installing" in found:
        problems.append(f"software is being installed ({found['installing'][0]})")
    if found.get("root", [""])[-1].split(",")[0] == "ro":
        problems.append("the storage of the image is read-only")
    room = re.findall(r"\s(\d+)\s+\d+%", found.get("df", [""])[-1])
    if not room:
        problems.append("the free room cannot be read")
    elif int(room[0]) < min_free_mb * 1024:
        problems.append(
            f"only {int(room[0]) // 1024} MB free on the storage of the image,"
            f" {min_free_mb} MB needed"
        )
    return problems


def check_timers(ssh, timers, now, quiet_minutes):
    for timer in timers:
        begin, end, disabled = map(int, timer.split())
        if disabled or (end < now and begin < now):
            continue
        if begin <= now:
            raise busy(ssh, "a timer is active")
        if begin <= now + quiet_minutes * 60:
            moment = time.strftime("%H:%M", time.gmtime(begin))
            raise busy(ssh, f"a timer starts at {moment} UTC")


def busy(ssh, why):
    return NoResult(Reason.BUSY, f"{ssh.name}: {why}")
