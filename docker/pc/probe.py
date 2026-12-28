# SPDX-License-Identifier: GPL-2.0-or-later
"""A plugin for enigma2 that runs Python for a test, inside enigma2 itself.

It listens on a socket in the container only. A request is a netstring with the
source; the answer is JSON. The code runs in the main loop, like all Python in
enigma2, so nothing else happens until it is done.
"""

import json
import traceback

from Plugins.Plugin import PluginDescriptor
from twisted.internet import reactor
from twisted.internet.protocol import Factory
from twisted.protocols.basic import NetstringReceiver

SOCKET = "/opt/dvb-testfarm/socket"


def answer(source, session):
    names = {"__name__": "dvb_testfarm", "session": session, "result": None}
    try:
        exec(compile(source, "<test>", "exec"), names)
        return json.dumps({"result": names["result"]})
    except BaseException:  # SystemExit too: it must not stop enigma2 by accident
        return json.dumps({"error": traceback.format_exc()})


class Probe(NetstringReceiver):
    MAX_LENGTH = 16 * 1024 * 1024

    def stringReceived(self, source):
        self.transport.write(answer(source, self.factory.session).encode())
        self.transport.loseConnection()


def start(reason, session=None, **kwargs):
    if reason == 0 and session:
        factory = Factory.forProtocol(Probe)
        factory.session = session
        reactor.listenUNIX(SOCKET, factory)


def Plugins(**kwargs):
    return PluginDescriptor(
        name="dvb-testfarm", where=PluginDescriptor.WHERE_SESSIONSTART, fnc=start
    )
