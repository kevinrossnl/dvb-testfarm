# SPDX-License-Identifier: GPL-2.0-or-later
"""A client system that does not exist, as a package of somebody else would add it.

It has nothing in common with enigma2: another program, other folders, another way to
start and stop, no web interface, and a parental control that works without a restart.
"""

from dvb_testfarm.systems import ProgramError, System


class Lantern(System):
    name = "lantern"
    program = "lanternd"
    start = "lantern-control start"
    stop = "lantern-control stop"

    settings = {"lantern_colour": str}
    settings_file = "/etc/lantern/lantern.conf"
    folders = {"/etc/lantern": "*"}
    program_folders = ("/usr/lib/lantern",)
    image_files = ("/etc/lantern-release",)
    expected = (
        ("setting:starts", "lantern counts its starts"),
        ("file:/etc/lantern/guide.cache", "lantern stores its guide"),
    )
    skipped = r"/guide\.cache$"
    log_folders = ("/var/lantern",)
    log_names = ("lantern*.log",)
    crash_logs = ("/var/lantern/*.crash",)
    stream_ports = (31339,)
    timers = """\
while read -r begin end; do echo "timer $begin $end 0"; done </etc/lantern/timers 2>/dev/null
"""

    def properties(self):
        return {"lantern.light": True}

    def versions(self, ask):
        return {"version": ask("cat /etc/lantern-release").strip()}

    def asleep(self, dut):
        return dut.run(["lantern-control", "asleep"]).code == 0

    def sleep(self, dut):
        self._control(dut, "sleep")

    def wake(self, dut):
        self._control(dut, "wake")

    def protected(self, dut):
        return dut.run(["lantern-control", "locked"]).code == 0

    def protect(self, dut, services, pin, menus):
        self._control(dut, "lock", pin, *services, *menus)

    def _control(self, dut, *words):
        if dut.run(["lantern-control", *words]).code:
            raise ProgramError(f"lantern-control refused {words[0]}")
