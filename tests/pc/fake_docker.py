#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A docker for the tests: containers are folders, commands run on this computer.

The folder FAKE_DOCKER holds everything:

    commits.json      what changes.py answers, by revision; with a diff: REVISION+DIFF
    plugins.json      the full commit of a plugin, by revision; "" is the default
    fail.json         commands that fail, with their message
    journal.txt       every call
    buildkit.txt      DOCKER_BUILDKIT during the last build
    images/, containers/
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HOME = Path(os.environ["FAKE_DOCKER"])
IMAGES, CONTAINERS = HOME / "images", HOME / "containers"


def load(name):
    path = HOME / name
    return json.loads(path.read_text()) if path.exists() else {}


def option(arguments, name):
    values = [text.partition("=")[2] for text in arguments if text.startswith(f"--{name}=")]
    return values[0] if values else None


def output(name, content):
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))


def build(arguments):
    (HOME / "buildkit.txt").write_text(os.environ.get("DOCKER_BUILDKIT", ""))
    revisions = [text.partition("REVISION=")[2] for text in arguments if "REVISION=" in text]
    revision = revisions[0] if revisions else ""
    if option(arguments, "target") == "version":
        folders = [text.partition("=change=")[2] for text in arguments if "=change=" in text]
        diff = Path(folders[0], "change.diff")
        revision += f"+{diff.read_text()}" if diff.exists() else ""
        found = load("commits.json")[revision]
        if "any" in found:  # the answer depends on the builds it is compared with
            bases = next(text.partition("BASES=")[2] for text in arguments if "BASES=" in text)
            found = found.get(bases, found["any"])
        output("version.json", json.dumps(found).encode())
    elif option(arguments, "output"):
        name = Path(arguments[-1]).name
        output(f"opt/dvb-testfarm/{name}/commit", f"{load('plugins.json')[revision]}\n".encode())
    else:
        (IMAGES / option(arguments, "tag")).touch()


def create(arguments):
    folder = CONTAINERS / option(arguments, "name")
    (folder / "opt/dvb-testfarm").mkdir(parents=True)
    (folder / "tmp").mkdir()
    (folder / "tmp/enigma2.log").write_text("a line of enigma2\n")
    events = folder / "sys/fs/cgroup/memory.events"
    events.parent.mkdir(parents=True)
    events.write_text(f"max 0\noom 0\noom_kill {load('memory.json') or 0}\n")
    (folder / "label").write_text(option(arguments, "label"))


def start(arguments):
    folder = CONTAINERS / arguments[-1]
    (folder / "opt/dvb-testfarm/version").mkdir(exist_ok=True)
    (folder / "opt/dvb-testfarm/version/skipped.json").write_text("[]")
    print("ready", flush=True)
    while folder.exists() and not (folder / "stop").exists():
        # The real one ends when its input closes.
        if os.read(0, 1) == b"":
            break
    shutil.rmtree(folder, ignore_errors=True)


def execute(arguments):
    folder = CONTAINERS / arguments[1]
    command = [
        f"{folder}{word}" if word.startswith(("/opt/", "/tmp/enigma2.log", "/sys/")) else word
        for word in arguments[2:]
    ]
    if command[-1].endswith("/ask.py"):
        inside = folder / "opt/dvb-testfarm"
        version, plugin = inside / "version/version.json", inside / "openwebif/commit"
        names = {
            "commit": json.loads(version.read_text())["commit"] if version.exists() else None,
            "repaired": version.exists() and json.loads(version.read_text()).get("repaired"),
            "openwebif": plugin.read_text().strip() if plugin.exists() else None,
            "result": None,
        }
        source = sys.stdin.read()
        if "quitMainloop" in source:
            (inside / "ended").write_text("3")
            source = ""
        exec(source, names)
        print(json.dumps({key: names[key] for key in ("result", "error", "ended") if key in names}))
        return 0
    return subprocess.run(command, cwd=folder).returncode


def main(command, *arguments):
    with (HOME / "journal.txt").open("a") as journal:
        journal.write(" ".join([command, *arguments]) + "\n")
    if message := load("fail.json").get(command):
        if message == "hang":
            time.sleep(60)
        sys.exit(message)
    match command:
        case "build":
            build(arguments)
        case "images":
            print("0123abc" if (IMAGES / arguments[-1]).exists() else "", end="")
        case "create":
            create(arguments)
        case "cp":
            name, _, path = arguments[1].partition(":")
            target = CONTAINERS / name / path.lstrip("/")
            with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
                archive.extractall(target, filter="data")
        case "start":
            start(arguments)
        case "exec":
            return execute(arguments)
        case "ps":
            label = option(arguments, "filter").removeprefix("label=")
            for folder in CONTAINERS.iterdir():
                if (folder / "label").read_text() == label:
                    print(folder.name)
        case "rm":
            if not (CONTAINERS / arguments[-1]).exists():
                sys.exit("Error response from daemon: No such container: " + arguments[-1])
            shutil.rmtree(CONTAINERS / arguments[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
