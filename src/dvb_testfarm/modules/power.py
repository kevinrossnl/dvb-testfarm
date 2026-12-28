# SPDX-License-Identifier: GPL-2.0-or-later
"""Power: switch a receiver off and on at the wall. docs/multiboot.md explains it.

What switches is a Plug. `HomeAssistant` is one; another package can bring others, and
`power_plug` in devices.yaml chooses. In a test the fixture `power` guards it:

    pytest_plugins = ["dvb_testfarm.modules.power"]

Power that goes away while something is being written can damage the storage of a
receiver for good. So `Power` first looks at what is being written, and refuses as
long as that goes on. No argument skips that for a receiver that answers.

And it only does so on a receiver that devices.yaml gives away for it: `check_device`.
"""

import json
import re
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

import pytest

from .. import allowed
from ..connect.ssh import NoConnection
from ..needs import Impact
from ..outcome import NoResult, Reason
from ..report import evidence
from ..secrets import HIDDEN, Secret
from ..wait import wait_until
from . import plugs

ACTION = "power"  # for `forbidden` in devices.yaml
OFF_SECONDS = 10  # so that nothing in the receiver keeps its charge
QUIET_LIMIT = 60  # seconds to wait until nothing is written
LOST_LIMIT = 120  # seconds without an answer before a receiver counts as lost
PLUG_LIMIT = 15
BACK_LIMIT = 60  # seconds to try to switch on again
PAUSE = 5  # between two questions
DEEP_STANDBY = 1.0  # watts

# Programs that write an image, a package or a file system. Some write to flash memory in
# a way that the counters of the disks do not show.
WRITERS = (
    "ofgwrite*|opkg*|dpkg*|apt-get|nandwrite|flash_erase*|flashcp|ubi*format|ubiupdatevol"
    "|mkfs*|mke2fs|fsck*|e2fsck|resize2fs|parted|sgdisk|dd|tar|rsync|unzip|xz"
)
WRITING = """\
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" || continue
  case $name in @WRITERS@) echo "program $name" ;; esac
done 2>/dev/null
disks() {
  while read -r major minor name r1 r2 r3 r4 w1 w2 written w4 now rest; do
    case $name in loop*|ram*|zram*|sr*) continue ;; esac
    echo "$1 $name $written $now"
  done </proc/diskstats
}
sync
disks before
sleep 3
disks after
""".replace("@WRITERS@", WRITERS)


class PowerRefused(Exception):
    """The power stays as it is; the message says why."""


# What switches


class Plug(ABC):
    """The connection point for whatever switches the power.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. A test does not
    use it directly, but through `Power`.
    """

    required = ()  # the names in SETTINGS that it cannot do without

    @classmethod
    def from_settings(cls, settings):
        """Make one from what devices.yaml says: a dict with every name in SETTINGS.

        What is not given is None; what is in `required` is there. Raise ValueError when
        a value cannot be right.
        """
        return cls()

    def open(self):  # noqa: B027 - not every plug has something to do here
        """Get ready."""

    @abstractmethod
    def switch(self, on):
        """Switch on or off, and return when the plug says that it did."""

    @abstractmethod
    def is_on(self):
        """Tell whether the plug is on."""

    def watts(self, since=0):
        """Return the power that is used, measured after `since` (seconds since 1970).

        None: there is no such measurement yet. A plug that cannot measure leaves
        `measures` as it is.
        """
        return None

    measures = False

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token must not travel to another address."""

    def redirect_request(self, *arguments):
        return None


ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+")


class HomeAssistant(Plug):
    """A plug in Home Assistant, through its own interface for programs.

    url      such as https://home-assistant.example.com:8123
    switch   the plug, such as switch.test_receiver
    token    a Secret with an access token
    sensor   what measures its power, such as sensor.test_receiver_power; None without
    """

    required = ("power_url", "power_switch", "power_token")

    @classmethod
    def from_settings(cls, settings):
        names = ("power_url", "power_switch", "power_token", "power_sensor")
        return cls(*(settings[name] for name in names))

    def __init__(self, url, switch, token, sensor=None):
        if not re.fullmatch(r"https?://[^/?#@\s]+/?", url):
            raise ValueError("power_url must be like https://example.com:8123, without a login")
        for name in filter(None, (switch, sensor)):
            if not ENTITY.fullmatch(name):
                raise ValueError(f"not the name of something in Home Assistant: {name!r}")
        if not switch.startswith("switch."):
            raise ValueError(f"power_switch must start with `switch.`, not {switch!r}")
        self._url = url.rstrip("/")
        self._switch, self._sensor, self._token = switch, sensor, token
        self.measures = sensor is not None
        # No proxy either, whatever the environment says: it would get the token.
        self._opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))

    def __repr__(self):
        return "<HomeAssistant>"

    def _ask(self, path, data=None):
        value = self._token.reveal()
        HIDDEN.add(value)
        request = urllib.request.Request(
            f"{self._url}/api/{path}",
            data=None if data is None else json.dumps(data).encode(),
            headers={"Authorization": f"Bearer {value}", "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=10) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            why = {401: "it refuses the token", 404: "it does not know that name"}
            text = why.get(error.code, f"it answers {error.code}")
        except (OSError, ValueError) as error:  # its text can hold the address
            text = f"no answer ({type(error).__name__})"
        raise NoResult(Reason.CONNECTION, f"Home Assistant: {text}") from None

    def _state(self, entity):
        found = self._ask(f"states/{entity}")
        if found.get("state") in (None, "unavailable", "unknown"):
            raise NoResult(Reason.CONNECTION, f"Home Assistant does not know how {entity} is now")
        return found

    def is_on(self):
        return self._state(self._switch)["state"] == "on"

    def switch(self, on):
        self._ask(f"services/switch/turn_{'on' if on else 'off'}", {"entity_id": self._switch})
        try:
            wait_until(lambda: self.is_on() == on, PLUG_LIMIT, "the plug", interval=0.5)
        except TimeoutError:
            raise NoResult(
                Reason.CONNECTION, f"the plug did not go {'on' if on else 'off'}"
            ) from None

    def watts(self, since=0):
        if self._sensor is None:
            return None
        found = self._state(self._sensor)
        moment = found.get("last_reported") or found.get("last_updated")
        if since and (not moment or datetime.fromisoformat(moment).timestamp() < since):
            return None
        factor = {"W": 1, "kW": 1000, "mW": 0.001}.get(
            found.get("attributes", {}).get("unit_of_measurement")
        )
        try:
            return float(found["state"]) * factor
        except (TypeError, ValueError):
            raise NoResult(Reason.ERROR, f"{self._sensor} does not measure power") from None


OWN = {plugs.HOME_ASSISTANT: HomeAssistant}

# The same for every plug, so that devices.yaml can be checked before one is loaded.
SETTINGS = {
    "power_plug": str,
    "power_url": str,
    "power_switch": str,
    "power_sensor": str,
    "power_token": Secret,
}


def kind_of_plug(name):
    """Return the class of the plug with this name, or raise ValueError.

    `plugs.check` says first whether devices.yaml allows it.
    """
    if name in OWN:
        return OWN[name]
    found = plugs.others().get(name)
    if not found:
        raise ValueError(f"settings.power_plug: the plug {name} is not installed")
    about = f"the plug {name} of the package {plugs.package(found[0])}"
    try:
        kind = found[0].load()
    except Exception as error:
        raise ValueError(f"{about} cannot be loaded: {type(error).__name__}: {error}") from None
    if not isinstance(kind, type) or not issubclass(kind, Plug):
        raise ValueError(f"{about} is not a Plug")
    return kind


def plug_of(device):
    """Return the plug that devices.yaml describes; None without one."""
    given = {name: device.settings.get(name) for name in SETTINGS}
    if not any(given.values()):
        return None
    try:
        kind = kind_of_plug(given["power_plug"] or plugs.HOME_ASSISTANT)
        for name in kind.required:
            if not given[name]:
                raise ValueError(f"settings.{name}: is missing")
        token = given["power_token"]
        if token and not token.found:
            raise ValueError(f"the secret {token.name} has no value")
        return kind.from_settings(given)
    except ValueError as error:
        raise NoResult(Reason.ERROR, f"{device.name}: {error}", repeat=False) from None


# What guards it


def check_device(device):
    """Raise PowerRefused unless devices.yaml says that this receiver may lose its power.

    It is the gate of a disruptive test: `impact: disruptive` and `role: free`. Without
    those the answer is no, whatever plug is described and whatever the command line says.
    """
    if device.impact < Impact.DISRUPTIVE:
        why = "it does not say `impact: disruptive`"
    elif device.role != "free":
        why = "it does not say `role: free`, so somebody may use it"
    elif ACTION in device.forbidden:
        why = f"it forbids {ACTION}"
    else:
        return
    raise PowerRefused(f"{device.name} keeps its power: in devices.yaml {why}")


def not_asked():
    raise PowerRefused("nobody said that this receiver may lose its power; see `check_device`")


def writing(ssh):
    """Return what is being written on the receiver now, as a list of texts."""
    found, before = [], {}
    for line in ssh.ask(WRITING, timeout=60).splitlines():
        kind, *words = line.split()
        if kind == "program":
            found.append(f"{words[0]} is running")
            continue
        name, written, now = words
        if kind == "before":
            before[name] = written
        elif written != before.get(name) or now != "0":
            found.append(f"{name} is written to")
    return sorted(set(found))


@dataclass(frozen=True)
class Switched:
    time: float
    on: bool


class Power:
    """The power of one receiver.

    ssh         the connection to the receiver, to see what it writes
    save_logs   called before the power goes away, to fetch the logs
    allowed     raises an error unless this may be done here; without it nothing may
    """

    def __init__(self, plug, ssh, save_logs=lambda: None, allowed=not_asked):
        self._plug, self._ssh = plug, ssh
        self._save_logs, self._allowed = save_logs, allowed
        self.switched = []
        self._dark = False  # whether the power may be off because of us

    @property
    def is_on(self):
        return self._plug.is_on()

    def off(self, lost=False):
        """Switch off. Refused as long as something is written.

        `lost` is for a receiver that does not answer any more. Then nobody can see what
        it writes, so it must be silent for minutes first. If it answers after all, it is
        treated as any other receiver.
        """
        self._allowed()
        if self._answers(LOST_LIMIT if lost else 0):
            self._wait_until_quiet()
            self._save_logs()
            # Fetching the logs takes a while, and it may start to write in the meantime.
            self._wait_until_quiet()
        elif not lost:
            raise PowerRefused(
                "the receiver does not answer, so nobody knows whether it is writing;"
                " wait, or say that it is lost"
            )
        self._switch(False)

    def on(self):
        self._allowed()
        self._switch(True)

    def cycle(self, lost=False):
        """Switch off and on again."""
        try:
            self.off(lost)
            time.sleep(OFF_SECONDS)
        finally:
            # Also when the plug did not confirm that it went off, or after Ctrl-C.
            self.bring_back()

    def bring_back(self):
        """Switch on again if the plug did not say that it is on. Keep trying for a while.

        Never leave a receiver without power: nobody could reach it. So Ctrl-C has to
        wait here as well.
        """
        interrupt, end = None, time.monotonic() + BACK_LIMIT
        while self._dark:
            try:
                self._switch(True)
            except KeyboardInterrupt as error:
                interrupt = error
            except (Exception, NoResult) as error:  # a plug of somebody else can raise anything
                if time.monotonic() >= end:
                    # Any other text than our own can hold the address.
                    why = getattr(error, "detail", None) or type(error).__name__
                    raise NoResult(
                        Reason.NOT_RESTORED,
                        f"the power of the receiver may still be off: {why};"
                        " switch the plug on yourself",
                    ) from None
                time.sleep(PAUSE)
        if interrupt:
            raise interrupt

    def _switch(self, on):
        evidence.step(f"switch the power {'on' if on else 'off'}")
        self._dark = True  # until the plug says that it is on
        self.switched.append(Switched(time.time(), on))
        self._plug.switch(on)
        self._dark = not on

    def _answers(self, limit):
        """Tell whether the receiver answers within `limit` seconds."""
        end = time.monotonic() + limit
        while True:
            try:
                self._ssh.ask("true")
                return True
            except NoConnection as error:
                if error.repeat is False:  # it does answer, but it does not let us in
                    raise PowerRefused(
                        f"it is not possible to see what it writes: {error.detail}"
                    ) from None
            if time.monotonic() >= end:
                return False
            time.sleep(PAUSE)

    def _wait_until_quiet(self):
        end = time.monotonic() + QUIET_LIMIT
        while busy := writing(self._ssh):
            if time.monotonic() >= end:
                raise PowerRefused(f"something is being written: {'; '.join(busy)}")
            time.sleep(PAUSE)

    def watts(self, timeout=180):
        """Return the power that the receiver uses now, in watts.

        It waits for a measurement from after this call. An older one can be from before
        the receiver was switched.
        """
        self._must_measure("the power that it uses is not known")
        for watts in self._measurements(time.time(), timeout):
            if watts is not None:
                return watts
        raise NoResult(
            Reason.ERROR, "the power that it uses is not known: the plug gave no new measurement"
        )

    def _must_measure(self, problem):
        if not self._plug.measures:
            raise NoResult(
                Reason.ERROR, f"{problem}: the plug does not measure power", repeat=False
            )

    def _measurements(self, since, timeout):
        """Yield what the plug measured after `since`, or None, until the time is over."""
        end = time.monotonic() + timeout
        while True:
            yield self._plug.watts(since)
            if time.monotonic() >= end:
                return
            time.sleep(min(PAUSE, timeout))

    def deep_standby(self, below=DEEP_STANDBY, since=None, timeout=180):
        """Return the power in watts once it is below the limit.

        That a receiver does not answer does not prove that it is in deep standby: it can
        hang as well. Only the power it uses does. A plug that cannot measure gives no
        result, never a pass.
        """
        self._must_measure("deep standby cannot be proven")
        seen = None
        for watts in self._measurements(time.time() if since is None else since, timeout):
            if watts is not None:
                seen = watts
                if watts < below:
                    return watts
        if seen is None:
            raise NoResult(
                Reason.ERROR, "deep standby cannot be proven: the plug gave no new measurement"
            )
        raise AssertionError(f"not in deep standby: it still uses {seen:g} W")


@pytest.fixture
def power_plug(dut):
    """Return the Plug to use. Make a fixture with this name for a plug of your own."""
    plug = plug_of(dut.device)
    if plug is None:
        pytest.skip("no plug is connected; see `power_url` in docs/multiboot.md")
    return plug


@pytest.fixture
def power(request, dut, power_plug):
    """The power of the device under test."""
    ssh = getattr(dut, "ssh", None)
    if ssh is None:
        pytest.skip(f"{dut.device.kind} has no power of its own")
    of_the_test = allowed.check(request, dut, ACTION, Impact.DISRUPTIVE)

    def check_allowed():
        of_the_test()
        check_device(dut.device)

    guard = Power(
        power_plug,
        ssh,
        save_logs=getattr(dut, "before_power_off", lambda: None),
        allowed=check_allowed,
    )
    try:
        power_plug.open()
        yield guard
    finally:
        try:
            guard.bring_back()
        finally:
            power_plug.close()
