# SPDX-License-Identifier: GPL-2.0-or-later
"""Neutrino, as in the images of NI, with its own web interface for standby.

docs/neutrino.md explains what this knows, and what was not tried.
"""

import time

from ..connect.neutrino import CONFIG, WEB, NeutrinoWeb, NoAnswer
from .base import ProgramError, System

# Seconds of rest after standby or the way back. A receiver restarted by itself when Neutrino
# went to standby and back a few times in seconds and had to stop right after that.
SETTLE = 15

# The script that starts Neutrino looks at how it ended: it starts it again, or restarts or
# switches off the receiver. So that script has to go first. Asked by its web interface to
# restart, Neutrino saves everything and ends. While it does, the script only stands still:
# if Neutrino does not end after all, everything goes on as it was.
STOP = (
    "(\n"
    + WEB
    + """\
  for file in /proc/[0-9]*/comm; do
    read -r name <"$file" && [ "$name" = neutrino ] && process=${file%/comm} && break
  done 2>/dev/null
  ended() {
    # What ended is still there, as a zombie, until the script looks at it.
    case $(sed -n 's/.*) \\([A-Za-z]\\) .*/\\1/p' "$process/stat" 2>/dev/null) in
      ''|X|Z) return 0 ;;
    esac
    return 1
  }
  parent=$(sed -n 's/.*) [A-Za-z] \\([0-9]*\\) .*/\\1/p' "$process/stat" 2>/dev/null)
  parent=${parent:-1}
  if [ "$parent" -gt 1 ]; then
    grep -q start_neutrino /proc/$parent/cmdline 2>/dev/null || {
      echo "neutrino was not started by start_neutrino, so it is not known what happens" \\
        "when it ends"
      exit 1
    }
    kill -STOP "$parent"
  fi
  if ! ended; then
    web /control/restart >/dev/null 2>&1 &
    tries=0
    while ! ended && [ $tries -lt 50 ]; do tries=$((tries + 1)); sleep 1; done
    if ! ended; then
      [ "$parent" -le 1 ] || kill -CONT "$parent"
      echo "neutrino did not end: there is a question on the screen, or its web interface" \\
        "is off or refused /control/restart"
      exit 1
    fi
  fi
  [ "$parent" -le 1 ] || kill -KILL "$parent"
) || return 1"""
)

# As /etc/inittab does it, and without the marks of the login: whatever has those is stopped
# with it. The sound and picture do not need the console, but the script writes there.
START = """\
(
  unset DVB_TESTFARM_RUN DVB_TESTFARM_ROUND
  console=/dev/null
  (: >/dev/console) 2>/dev/null && console=/dev/console
  trap '' HUP  # the end of the login must not reach it
  /etc/init.d/start_neutrino <$console >$console 2>&1 &
)"""

VERSIONS = """\
for file in /.version /etc/image-version; do
  [ -f "$file" ] && sed -n 's/^\\([a-z_]*\\)=/\\1 /p' "$file"
done
true
"""


class Neutrino(System):
    name = "neutrino"
    program = "neutrino"
    start = START
    stop = STOP

    folders = {CONFIG: "*", "/var/tuxbox/plugins": "*"}
    settings_file = f"{CONFIG}/neutrino.conf"
    program_folders = ("/usr/share/tuxbox",)
    image_files = ("/.version", "/etc/image-version")
    expected = (
        (
            f"file:{CONFIG}/timerd.conf",
            "Neutrino writes its timers again when it starts, with other numbers",
        ),
        (
            f"file:{CONFIG}/zapit/zapit.conf",
            "Neutrino stores the last channel when it goes to standby",
        ),
    )

    log_folders = ("/tmp",)
    log_names = ("neutrino*.log",)
    crash_logs = ("/tmp/core.neutrino.*",)

    # Any timer counts: also one that changes the channel or switches the receiver off.
    timers = f"""\
(
  file={CONFIG}/timerd.conf
  value() {{ sed -n "s/^$1_$id=\\([0-9][0-9]*\\)$/\\1/p" "$file" | tail -n 1; }}
  for id in $(sed -n 's/^IDS=//p' "$file" 2>/dev/null | tr ',' ' '); do
    begin=$(value ALARM_TIME) end=$(value STOP_TIME) early=$(value ANNOUNCE_TIME)
    begin=${{begin:-0}}
    [ "${{early:-0}}" -eq 0 ] || [ "$early" -ge "$begin" ] || begin=$early
    disabled=0
    [ "$(value EVENT_STATE)" != 4 ] || disabled=1  # removed
    echo "timer $begin ${{end:-0}} $disabled"
  done
)
"""
    stream_ports = (31339,)
    recordings = f"""\
cat {CONFIG}/neutrino.conf $here/files{CONFIG}/neutrino.conf 2>/dev/null |
  sed -n 's,^network_nfs_recordingdir=\\(/.*\\),\\1,p; s,^timeshiftdir=\\(/.*\\),\\1,p'
"""

    def versions(self, ask):
        found = {}
        for line in ask(VERSIONS).splitlines():
            name, _, value = line.partition(" ")
            found.setdefault(name, value.strip())
        image = " ".join(filter(None, (found.get("distro"), found.get("imageversion"))))
        # `describe` ends with a commit, but that of the image and not of Neutrino.
        return {"version": found.get("describe") or found.get("version"), "image": image}

    def asleep(self, dut):
        try:
            answer = NeutrinoWeb(dut, start_limit=20).get("/control/standby").strip()
        except (NoAnswer, TimeoutError):
            return None
        return {"on": True, "off": False}.get(answer)

    def sleep(self, dut):
        self._standby(dut, "on")

    def wake(self, dut):
        self._standby(dut, "off")

    def _standby(self, dut, word):
        try:
            NeutrinoWeb(dut, changes=True).get("/control/standby", word)
        except NoAnswer as error:
            raise ProgramError(str(error)) from None
        time.sleep(SETTLE)
