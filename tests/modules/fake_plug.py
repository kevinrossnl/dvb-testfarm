# SPDX-License-Identifier: GPL-2.0-or-later
"""A plug as somebody else would write one: a package of its own, and no hardware."""

from dvb_testfarm.modules.power import Plug

IDLE = 0.3  # a plug that is on, with a receiver in deep standby


class FakePlug(Plug):
    """`power_switch` is the number of the outlet. `log` has what happened to it."""

    required = ("power_switch",)
    measures = True
    log = []
    moves = staticmethod(lambda on: None)  # what the receiver does when the power changes

    def __init__(self, outlet, token=None):
        self.outlet, self.token, self.state = outlet, token, True

    @classmethod
    def from_settings(cls, settings):
        if not settings["power_switch"].isdecimal():
            raise ValueError("power_switch must be the number of an outlet")
        return cls(settings["power_switch"], settings["power_token"])

    def switch(self, on):
        self.log.append(on)
        self.state = on
        self.moves(on)

    def is_on(self):
        return self.state

    def watts(self, since=0):
        return IDLE if self.state else 0.0
