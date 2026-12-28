# SPDX-License-Identifier: GPL-2.0-or-later
"""A plugin for enigma2 that says how much room there is on the disk."""

from os import statvfs

from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox


def in_words(megabytes):
    return f"{megabytes / 1024:.1f} GB" if megabytes >= 1024 else f"{megabytes} MB"


def main(session, **kwargs):
    disk = statvfs("/")
    free = disk.f_bavail * disk.f_frsize // 1024**2
    session.open(MessageBox, f"Free: {in_words(free)}", MessageBox.TYPE_INFO)


def Plugins(**kwargs):
    return PluginDescriptor(name="Room", where=PluginDescriptor.WHERE_PLUGINMENU, fnc=main)
