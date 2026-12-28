# SPDX-License-Identifier: GPL-2.0-or-later
"""Stands in for `init` and for enigma2 on the receiver that exists in a directory.

    fake_enigma2.py init ROOT 3|4     start or stop it, as `init` does
    fake_enigma2.py run ROOT          be enigma2, until it is stopped

It keeps its settings in memory and writes them when it stops, like the real one. It
loads the helper with the little of enigma2 and twisted that the helper needs.
"""

import contextlib
import importlib.util
import json
import os
import select
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

PLUGIN = "usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm/plugin.py"


def running(root):
    for path in (root / "proc").glob("[0-9]*/comm"):
        with contextlib.suppress(FileNotFoundError):  # it ended just now
            if path.read_text() == "enigma2\n":
                yield path.parent


def forget(folder):
    for name in ("comm", "stat", "cmdline"):
        (folder / name).unlink(missing_ok=True)


def init(root, level):
    found = list(running(root))
    if level == "4":
        for folder in found:
            process = int(folder.name)
            if folder.name == "321":  # the one that was never a process
                forget(folder)
                continue
            os.kill(process, signal.SIGTERM)
            while folder.joinpath("comm").exists():
                time.sleep(0.02)
    elif level == "3" and not found:
        log = (root.parent / "enigma2.log").open("a")
        done = subprocess.Popen(
            [sys.executable, "-S", __file__, "run", str(root)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        while done.poll() is None and not (root / f"proc/{done.pid}/comm").exists():
            time.sleep(0.02)


class Reactor:
    def __init__(self):
        self.readers = []

    def addReader(self, reader):
        self.readers.append(reader)

    def run(self):
        while True:
            for reader in select.select(self.readers, [], [], 0.2)[0]:
                reader.doRead()


class Config:
    """The settings in memory: what the file says, and what a test changes."""

    def __init__(self, path):
        self.path = path
        lines = path.read_text().splitlines()
        self.values = dict(line.split("=", 1) for line in lines if "=" in line)
        count = int(self.values.get("config.misc.startCounter", 0))
        self.values["config.misc.startCounter"] = str(count + 1)
        self.save()

    def save(self):
        lines = [f"{name}={value}\n" for name, value in sorted(self.values.items())]
        self.path.write_text("".join(lines))


class Element:
    """One setting, with the names that enigma2 has for this."""

    def __init__(self, config, name):
        self.config, self.name = config, name
        self.saved_value = config.values.get(name)

    def load(self):
        self.value = self.saved_value

    def save(self):
        self.config.values[self.name] = self.value


class Tree:
    def __init__(self, config, name="config"):
        self.config, self.name = config, name

    def dict(self):
        return self

    def __getitem__(self, part):
        name = f"{self.name}.{part}"
        inside = any(one.startswith(f"{name}.") for one in self.config.values)
        return (Tree if inside else Element)(self.config, name)


def module(name, **content):
    made = types.ModuleType(name)
    made.__dict__.update(content)
    sys.modules[name] = made


class PluginDescriptor:
    WHERE_SESSIONSTART = 1

    def __init__(self, name, where, fnc):
        self.fnc = fnc


def run(root):
    if (root.parent / "broken").exists():  # it ends again and again
        return
    reactor, config = Reactor(), Config(root / "etc/enigma2/settings")
    folder = root / f"proc/{os.getpid()}"

    def stop(*_):
        config.save()
        forget(folder)
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    module("Plugins")
    module("Plugins.Plugin", PluginDescriptor=PluginDescriptor)
    module("twisted")
    module("twisted.internet", reactor=reactor)
    module("fake_config", config=config)
    module("Components")
    module("Components.config", config=Tree(config), configfile=config)
    module("fake_crash", crash=lambda: (forget(folder), os._exit(1)))
    if (root / PLUGIN).exists():
        spec = importlib.util.spec_from_file_location("helper", root / PLUGIN)
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)
        plugin.Plugins().fnc(0, session="the session")
    folder.mkdir(parents=True, exist_ok=True)
    began = 2000 + os.getpid() % 100000
    (folder / "stat").write_text(
        f"{os.getpid()} (enigma2) S 1 1 1 0 -1 " + "0 " * 13 + f"{began} 0 0\n"
    )
    (root / "proc/stb/avs/0/input").write_text("encoder\n")
    (folder / "comm").write_text("enigma2\n")
    with (root.parent / "starts.jsonl").open("a") as file:
        installed = root / "usr/bin/enigma2"
        file.write(json.dumps({"program": installed.exists() and installed.read_text()}) + "\n")
    reactor.run()


if __name__ == "__main__":
    what, root, *rest = sys.argv[1:]
    {"init": init, "run": run}[what](Path(root), *rest)
