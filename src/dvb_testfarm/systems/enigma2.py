# SPDX-License-Identifier: GPL-2.0-or-later
"""enigma2, with OpenWebif for standby and a helper for Python inside it."""

import re
import shlex

from ..commits import CommitError, find
from ..connect import helper
from ..connect.openwebif import NoAnswer, OpenWebif
from ..places.pc import COMMIT, Enigma2Error
from .base import ProgramError, System

PYTHON = "enigma2.python"

VERSIONS = """\
for file in /usr/lib/enigma.info /etc/image-version; do
  [ -f "$file" ] && sed -n "s/^\\([a-z_]*\\)='*\\([^']*\\)'*$/\\1 \\2/p" "$file"
done
for file in /var/lib/opkg/status /usr/lib/opkg/status /var/lib/dpkg/status; do
  [ -f "$file" ] && sed -n '/^Package: enigma2$/,/^$/s/^Version: /enigma2 /p' "$file"
done
echo end
"""

ENIGMA2 = "/usr/bin/enigma2"
# What belongs to the program itself: the Python that was made together with it.
BELONGS = "/usr/lib/enigma2/python/enigma.py"
LIBRARIES = """\
for loader in /lib/ld-linux*; do
  [ -x "$loader" ] && "$loader" --list /usr/bin/enigma2 2>&1
done
true
"""
MISSING = re.compile(r"([^\s:]+)(?: => not found|: cannot open shared object file)")
STANDBY, ON = "5", "4"  # what OpenWebif calls them

SETTINGS = "/etc/enigma2/settings"
BLACKLIST = "/etc/enigma2/blacklist"  # the protected channels and bouquets, one on a line
SERVICE = re.compile(r"([0-9A-Fa-f]+:){10}[^\r\n]*")
MENU = re.compile(r"[a-z]\w*", re.ASCII)
# Images store it as "True"; what enigma2 takes for true is more.
PROTECTED = """\
grep -qiE '^config[.]ParentalControl[.]configured=(1|enabled?|on|true|yes)$' {settings}
"""
# All earlier lines go away, so that nothing of the owner decides what the test sees. enigma2
# writes its settings when it stops, so it must be off. The files keep their rights.
PROTECT = """\
umask 077
{{ grep -v '^config[.]ParentalControl[.]' {settings}; printf '%s\\n' {lines}; }} >{settings}.new &&
  cat {settings}.new >{settings} && printf %s {services} >{blacklist}
code=$?
rm -f {settings}.new
exit $code
"""


class Enigma2(System):
    name = "enigma2"
    program = "enigma2"
    start = "init 3"
    stop = "init 4"

    error = Enigma2Error
    settings = {"enigma2_source": str}
    kinds = ("pc", "image", "pc-imitation")

    folders = {"/etc/enigma2": "*", "/etc/tuxbox": "*.xml"}
    settings_file = SETTINGS
    skipped = r"/(epg\.dat[^/]*|profile|MetrixWeather\.dat)$"
    program_folders = ("/usr/lib/enigma2",)
    image_files = ("/etc/image-version", "/etc/issue", "/usr/lib/enigma.info")
    expected = (
        ("setting:config.misc.startCounter", "enigma2 counts its starts"),
        ("setting:config.misc.nextWakeup", "enigma2 plans the next time to wake up"),
        ("setting:config.*.shutdownOK", "enigma2 notes that it was shut down properly"),
        ("setting:config.*.lastfulljobtrashtime", "enigma2 notes when it emptied the trash"),
        ("file:/etc/enigma2/epg.dat*", "enigma2 stores the programme guide"),
        ("file:/etc/enigma2/profile", "enigma2 stores how long each step of its start took"),
        ("file:/etc/enigma2/MetrixWeather.dat", "the skin of openATV stores the last weather"),
    )
    by_itself = (
        (("/home/root/logs/**",), "logs; what is new in them is in the report"),
        (("/var/local/profile",), "enigma2 stores how long each step of its start took"),
    )

    log_folders = (
        "/home/root/logs",
        "/home/root",
        "/media/hdd/logs",
        "/media/hdd",
        "/media/usb",
        "/tmp",
    )
    log_names = ("*nigma2*.log", "*rash*.log")
    # With a new one enigma2 starts with a message that takes the keys of the next test.
    crash_logs = (
        "/home/root/logs/*rash*.log",
        "/home/root/*rash*.log",
        "/media/hdd/logs/*rash*.log",
        "/media/hdd/*rash*.log",
        "/tmp/*rash*.log",
    )
    crash_folders = ("/home/root/logs", "/media/hdd", "/tmp")

    timers = """\
grep '<timer ' /etc/enigma2/timers.xml 2>/dev/null |
  sed 's/ name="[^"]*"//; s/ description="[^"]*"//' |
  while read -r line; do
    set --
    for name in begin end disabled; do
      value=$(echo "$line" | sed -n "s/.* $name=\\"\\([0-9]*\\)\\".*/\\1/p")
      set -- "$@" "${value:-0}"
    done
    echo "timer $*"
  done
"""
    stream_ports = (8001, 8002)
    recordings = """\
cat /etc/enigma2/settings $here/files/etc/enigma2/settings 2>/dev/null |
  sed -n 's,^config[.]usage[.][a-z]*_path=\\(/.*\\),\\1,p;
    s,^config[.]movielist[.]last_videodir=\\(/.*\\),\\1,p'
echo /media/hdd/movie
"""

    def properties(self):
        return {PYTHON: True, "enigma2.restart": True}

    def versions(self, ask):
        found = {}
        for line in ask(VERSIONS).splitlines():
            name, _, value = line.partition(" ")
            found.setdefault(name, value.strip())
        version = found.get("enigma2", "")
        commit = re.search(r"\+g?([0-9a-f]{7,40})(?=[-+]|$)", version)
        image = [found.get("distro"), found.get("imageversion"), found.get("imagebuild")]
        return {
            "version": version,
            "commit": commit and commit[1],
            "image": " ".join(filter(None, image)) or found.get("version"),
            "drivers": found.get("driverdate") or found.get("driversdate"),
        }

    def asleep(self, dut):
        try:
            answer = OpenWebif(dut, start_limit=5).get("/api/powerstate")
            return bool(answer.json()["instandby"])
        except (NoAnswer, TimeoutError, ValueError, KeyError):
            return None

    def sleep(self, dut):
        self._power(dut, STANDBY)

    def wake(self, dut):
        self._power(dut, ON)

    def _power(self, dut, state):
        try:
            OpenWebif(dut, changes=True).get("/api/powerstate", newstate=state)
        except NoAnswer as error:
            raise ProgramError(str(error)) from None

    def protected(self, dut):
        done = dut.run(["sh", "-c", PROTECTED.format(settings=SETTINGS)])
        return {0: True, 1: False}.get(done.code)

    def protect(self, dut, services, pin, menus):
        # The first is no pin at all to some images: they then ask for nothing.
        if len(pin) != 4 or pin == "0000":
            raise ValueError("a pin of enigma2 is a text of four digits, and not 0000")
        for service in services:
            if not SERVICE.fullmatch(service):
                raise ValueError(f"not the reference of a service: {service!r}")
        for menu in menus:
            if not MENU.fullmatch(menu):
                raise ValueError(f"not the name of a menu: {menu!r}")
        found = {"configured": True, "servicepin.0": pin}
        if menus:
            found["setuppinactive"] = True
            found |= {f"config_sections.{menu}": True for menu in menus}
        lines = [f"config.ParentalControl.{name}={value}" for name, value in found.items()]
        script = PROTECT.format(
            settings=SETTINGS,
            blacklist=BLACKLIST,
            lines=" ".join(map(shlex.quote, lines)),
            services=shlex.quote("".join(f"{service}\n" for service in services)),
        )
        dut.stop_program()
        try:
            done = dut.run(["sh", "-c", script])
        finally:
            dut.start_program()
        if done.code:
            raise ProgramError(f"the files could not be written: {done.stderr.strip()}")

    # The helper, and the Python of one commit

    file_needs = (PYTHON, COMMIT)

    def offers(self, need, settings):
        return need.name == COMMIT and need.sign == "=" and "enigma2_source" in settings

    def files_for(self, needs, place):
        files, versions = {}, {}
        if any(need.name == PYTHON for need in needs.must):
            files |= helper.files()
        if revisions := {need.value for need in needs.must if need.name == COMMIT}:
            if len(revisions) > 1:
                raise place.wrong("this test asks for more than one commit", ", ".join(revisions))
            try:
                version = find(place.path_of("enigma2_source"), revisions.pop())
            except CommitError as error:
                raise place.wrong(COMMIT, str(error)) from None
            files |= {path: (data, 0o644) for path, data in version.files.items()}
            versions["commit"] = version.commit
        return files, versions

    python_need = PYTHON

    def python(self, ssh, source, timeout, wait):
        return helper.ask(ssh, source, timeout, wait)

    def build_problem(self, files, ask=None):
        if ENIGMA2 not in files:
            return ""
        if ask is None:
            if {BELONGS, f"{BELONGS}c"} & set(files):
                return ""
            return (
                f"has {ENIGMA2} but not {BELONGS}. Those are made together, and the"
                " one of the image may not fit"
            )
        if missing := MISSING.findall(ask(LIBRARIES)):
            names = ", ".join(sorted(set(missing)))
            return f"this build needs what the receiver does not have: {names}"
        return ""
