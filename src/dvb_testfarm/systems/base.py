# SPDX-License-Identifier: GPL-2.0-or-later
"""The connection point for client systems: what differs from one to the other.

A place knows how to reach a device, holds the lock, and puts back and compares. For what
is different between enigma2 and another program it asks the system. So a system says
where things are and how to ask for them. It never decides what happens in a round.
"""

GROUP = "dvb_testfarm.systems"  # of the entry points
DEFAULT = "enigma2"  # for a receiver that says nothing, and for a test that says nothing


class ProgramError(Exception):
    """The program does not do what it should. In a test it means: failed."""


class ProgramGone(Exception):
    """The program does not answer, or ended while it did."""


class System:
    """One client system. Only the first four are required; leave out what it does not have.

    Of the texts for the shell, `sh` of the receiver runs them. That can be a very old busybox.
    """

    name = ""  # in devices.yaml, in `system=NAME` and in messages
    program = ""  # the name the kernel gives its process (/proc/N/comm), at most 15 characters
    start = ""  # shell: start the program
    stop = ""  # shell: stop it in the usual way, so that it saves; it may return at once

    error = ProgramError  # what a test gets when the program fails
    settings = {}  # settings of its own in devices.yaml, as in `Place.settings`
    kinds = ()  # kinds of places that always run this system

    # Files. Everything in `folders` is copied before a reversible test, and put back.
    folders = {}  # {folder: which files in it are compared and in the backup, such as "*.xml"}
    settings_file = None  # with NAME=value lines, in one of the folders; compared by name
    skipped = None  # regular expression (grep -E): files there that the program changes itself
    program_folders = ()  # the program itself; compared by size and time
    image_files = ()  # what says which image this is
    expected = ()  # what changes by itself: (name, reason), as in docs/receiver.md
    by_itself = ()  # the same outside the folders: ((path, ...), reason)

    # Logs. /var/log/messages and the kernel are always read.
    log_folders = ()
    log_names = ()  # patterns for in those folders
    crash_logs = ()  # patterns with their folder; a new one is removed after a reversible test
    crash_folders = ()  # where `dvb_testfarm.crash` looks during a test of screens

    # Whether somebody uses the receiver. A recording is seen without help.
    timers = ""  # shell: print "timer BEGIN END DISABLED" for each, in seconds since 1970
    stream_ports = ()  # where it sends a channel to another device
    # shell: print the folders where recordings go. The settings from before the test are
    # below "$here/files", as in "$here/files/etc/example/settings".
    recordings = ""

    def properties(self):
        """Return what a test can ask for, such as {"enigma2.python": True}."""
        return {}

    def versions(self, ask):
        """Return version, commit, image and drivers, as far as known.

        `ask` runs a script on the receiver and returns what it prints.
        """
        return {}

    # Standby. `dut` is the place.

    def asleep(self, dut):
        """Tell whether it is in standby. None: it does not say."""
        return None

    def sleep(self, dut):
        """Put it in standby. Raise ProgramError when that does not work."""
        raise ProgramError(f"{self.name} has no standby here")

    def wake(self, dut):
        """Take it out of standby. Raise ProgramError when that does not work."""
        raise ProgramError(f"{self.name} cannot be woken here")

    # Parental control. It goes off again because `folders` are put back after the test.

    def protected(self, dut):
        """Tell whether parental control is on. None: it does not say."""
        return None

    def protect(self, dut, services, pin, menus):
        """Turn it on with this pin, for these services and menus, and for nothing else.

        `pin` is a text of four digits or more, and hidden in all output. If this only works
        while the program is stopped, stop it and start it again here. Raise ValueError for
        what it cannot be asked, before anything changes.
        """
        raise ProgramError(f"{self.name} has no parental control here")

    # Files that a test can ask for, by a need. The place puts them on the receiver.

    file_needs = ()  # names of needs that put files there, such as "enigma2.commit"

    def offers(self, need, settings):
        """Tell whether it can make this on request, as `Place.has` does."""
        return False

    def files_for(self, needs, place):
        """Return ({path: (bytes, or None for no such file, mode)}, what `versions` says then)."""
        return {}, {}

    # Python inside the program.

    python_need = None  # the need with which a test asks for it

    def python(self, ssh, source, timeout, wait):
        """Run it, and return {"result": ...} or {"error": text}, and "pid".

        Wait at most `wait` seconds until the program listens. Raise ProgramGone when it ends.
        """
        raise NotImplementedError(f"{self.name} cannot run Python")

    # A build of your own.

    def build_problem(self, files, ask=None):
        """Return why this build cannot work, or an empty text.

        `files` are the paths on the receiver. This is asked twice: before anything is
        copied, and with `ask` when it is in its place and has not been started yet.
        """
        return ""

    def fill(self, script):
        """Put the program in a script of our own."""
        for word in ("name", "program", "start", "stop"):
            script = script.replace(f"@{word.upper()}@", getattr(self, word))
        return script
