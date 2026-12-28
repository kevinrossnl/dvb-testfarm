# SPDX-License-Identifier: GPL-2.0-or-later
"""Ask the web interface of Neutrino something. docs/neutrino.md explains it.

The call is made on the device itself, with `dut.run` and the `wget` of the device. So it
needs no open port. Python is not needed there: an image with Neutrino often has none.
"""

from urllib.parse import quote, urlencode

CONFIG = "/var/tuxbox/config"
START_LIMIT = 60

# What only reads, whatever is asked. A name that is not here may change something.
READS = set(
    "boxinfo channellist epg epgsearch epgsearchxml getbouquet getbouquets getbouquetsxml"
    " getchannel getchannelid getchannelinfo getdate getepgid getonidsid getservicesxml gettime"
    " getubouquetsxml info osinfo signal statfs version".split()
)
# These read when nothing more is said, and change something otherwise.
READS_ALONE = {"getmode", "standby", "timer", "volume", "zapto"}

# The newer web interface has its own file, and leaves that of the older one where it was.
WEB = f"""\
web() {{
  port=$(sed -n 's/^port=//p' {CONFIG}/ni-web.conf 2>/dev/null | tail -n 1)
  [ -n "$port" ] ||
    port=$(sed -n 's/^WebsiteMain[.]port=//p' {CONFIG}/nhttpd.conf 2>/dev/null | tail -n 1)
  unset http_proxy
  wget -q -O - "http://127.0.0.1:${{port:-80}}$1"
}}
"""
# It starts later than Neutrino itself. A refusal is final: GNU wget says so with 6 and 8, and
# that of busybox in words.
CALL = (
    WEB
    + """\
tries=0
exec 3>&1
until said=$(web "$1" 2>&1 >&3); do
  code=$?
  tries=$((tries + 1))
  case "$code $said" in "6 "*|"8 "*|*"server returned error"*) tries=$(($2 + 1)) ;; esac
  [ $tries -le "$2" ] || { echo "$said" >&2; exit $code; }
  sleep 1
done
"""
)


class NoAnswer(Exception):
    """There was no answer, or the web interface refused the question."""


class NeutrinoWeb:
    """The web interface on a device: `NeutrinoWeb(dut).get("/control/standby")`.

    In a safe test on a receiver only what surely reads is asked, as with OpenWebif; all else
    raises PermissionError. `changes=True` is for dvb-testfarm itself.
    """

    def __init__(self, dut, start_limit=START_LIMIT, changes=False):
        self.dut = dut
        self.start_limit = start_limit
        self._changes = changes

    def get(self, path, *words, timeout=30, **arguments):
        """Return the answer as text. `get(path, "on", name="x")` asks for `path?on&name=x`."""
        parts = [quote(word, safe="") for word in words]
        if arguments:
            parts.append(urlencode(arguments, quote_via=quote, safe=""))
        name = path.removeprefix("/control/")
        reads = name in READS or (name in READS_ALONE and not parts)
        if not self._changes and not (path.startswith("/control/") and reads):
            self.dut.check_change(f"{path.partition('?')[0]} of Neutrino")
        target = path + ("?" + "&".join(parts) if parts else "")
        command = ["sh", "-c", CALL, "sh", target, str(self.start_limit)]
        done = self.dut.run(command, timeout=timeout + self.start_limit)
        if done.code:
            reason = (done.stderr.strip().splitlines() or [f"wget ended with code {done.code}"])[-1]
            raise NoAnswer(f"{target}: {reason}")
        return done.stdout
