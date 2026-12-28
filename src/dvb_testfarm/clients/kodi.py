# SPDX-License-Identifier: GPL-2.0-or-later
"""Kodi in a container, as a client of the TVHeadend under test.

    with Kodi(beside=dut) as kodi:
        assert kodi.channels() == [channel.name for channel in dut.channels()]
        kodi.play("News")

docs/tvheadend.md explains it.
"""

import contextlib
import json
import uuid
from dataclasses import dataclass

from ..services.container import INSIDE, Container, build, folder_of, remove_all, trouble
from ..systems import ProgramError
from ..wait import wait_until

PROGRAM = ["python3", f"{INSIDE}/kodi.py"]
CLIENT = "pvr.hts"
LOG = "/tmp/kodi/.kodi/temp/kodi.log"
CONNECTED = "pvr.hts: Async updates initialised"  # it has the channels by then
ALONE = "pvr.hts: unable to connect"
LIMIT = 90
WIDTH, HEIGHT = "Player.Process(videowidth)", "Player.Process(videoheight)"
NAME, TIME = "VideoPlayer.ChannelName", "Player.Time"


@dataclass(frozen=True)
class Shown:
    """What Kodi showed of a channel."""

    channel: str
    width: int  # of the picture that was sent
    height: int
    seconds: int  # how long it played while we looked
    pictures: int  # how many different ones were on the screen in that time


class Kodi:
    def __init__(self, beside, name="dvb-testfarm-kodi"):
        self.beside, self.name = beside, name
        self.run_id = uuid.uuid4().hex
        self.container = None

    def __enter__(self):
        neighbour = getattr(self.beside, "container", None)
        if not neighbour:
            raise ValueError("Kodi starts beside a TVHeadend that runs in a container")
        image = build(self.name, folder_of("docker/clients/kodi"))
        self.container = Container(self.name, self.run_id)
        try:
            self.container.start(image, options=[f"--network=container:{neighbour}"])
            said = self.container.expect(1, LIMIT, "Kodi")
            if said != "ready":
                raise trouble(f"Kodi did not start: {said}")
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *problem):
        try:
            self.container.remove()
        except BaseException:
            remove_all(self.run_id)
            raise

    def ask(self, method, **parameters):
        """Ask Kodi something with its JSON-RPC, such as "PVR.GetClients"."""
        question = json.dumps([method, parameters]).encode()
        done = self.container.execute([*PROGRAM, "ask"], LIMIT, input=question)
        if done.returncode:
            raise ProgramError(done.stderr.decode(errors="replace").strip())
        return json.loads(done.stdout)

    def log(self):
        done = self.container.execute(["cat", LOG], 30)
        return done.stdout.decode(errors="replace")

    def client(self, limit=20):
        """Return what Kodi says of pvr.hts: `enabled`, `version` and whether it is `connected`."""
        asked = {"addonid": CLIENT, "properties": ["enabled", "version"]}
        about = self.ask("Addons.GetAddonDetails", **asked)["addon"]

        def state():
            log = self.log()
            found = {name: log.rfind(name) for name in (CONNECTED, ALONE)}
            return max(found, key=found.get) if max(found.values()) >= 0 else None

        said = wait_until(state, limit, "pvr.hts to look for its server")
        return {
            "enabled": about["enabled"],
            "version": about["version"],
            "connected": said == CONNECTED,
        }

    def _channels(self):
        """Return (name, number) of all channels, for television and for radio."""
        if not self.client()["connected"]:
            return []
        try:
            self.ask("PVR.GetProperties", properties=["available"])
        except ProgramError:  # it starts a moment after the client
            return []
        found = []
        for group in ("alltv", "allradio"):
            answer = self.ask("PVR.GetChannels", channelgroupid=group)
            found += [(row["label"], row["channelid"]) for row in answer.get("channels", ())]
        return sorted(found)

    def channels(self, count=None, limit=30):
        """Return the names of the channels that Kodi has, by name.

        count   wait until there are this many: they come one by one after the start
        """
        if count is not None:
            with contextlib.suppress(TimeoutError):  # what it does have says more
                wait_until(lambda: len(self._channels()) == count, limit, f"{count} channels")
        return [name for name, _ in self._channels()]

    def play(self, name, seconds=5, limit=30):
        """Play a channel for some seconds, and return what was shown, as `Shown`.

        The test fails when there is no moving picture within `limit` seconds.
        """
        with contextlib.suppress(TimeoutError):
            wait_until(lambda: name in dict(self._channels()), 10, name)
        found = dict(self._channels())
        if name not in found:
            raise ValueError(f"Kodi has no channel {name}; it has: {', '.join(found) or 'none'}")
        self.ask("Player.Open", item={"channelid": found[name]})
        screens, moments = set(), []

        def playing():
            """Without a signal its clock runs too, but then the picture has no size."""
            said = self.ask("XBMC.GetInfoLabels", labels=[NAME, WIDTH, HEIGHT, TIME])
            moment = in_seconds(said[TIME])
            size = said[WIDTH].replace(",", "")
            if said[NAME] != name or size in ("", "0") or moment is None:
                return None
            moments.append(moment)
            done = self.container.execute([*PROGRAM, "screen"], 30)
            screens.add(done.stdout)
            return moments[-1] - moments[0] >= seconds and said

        try:
            said = wait_until(playing, limit + seconds, f"{name} to play")
        except TimeoutError:
            raise AssertionError(f"{name} does not play in Kodi") from None
        width, height = (int(said[label].replace(",", "")) for label in (WIDTH, HEIGHT))
        if len(screens) < 2:
            raise AssertionError(f"{name} does not play in Kodi: the picture stands still")
        self.ask("Player.Stop", playerid=self.ask("Player.GetActivePlayers")[0]["playerid"])
        return Shown(name, width, height, moments[-1] - moments[0], len(screens))


def in_seconds(text):
    """Return a time of Kodi, such as -00:01 or 1:02:03, in seconds; None when it is none."""
    sign, parts = -1 if text.startswith("-") else 1, text.lstrip("-").split(":")
    if not all(part.isdigit() for part in parts):
        return None
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return sign * total
