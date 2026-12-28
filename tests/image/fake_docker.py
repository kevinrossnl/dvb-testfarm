#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A docker for the tests of the place `image`: containers are folders.

The folder FAKE_DOCKER holds everything:

    answers.json      info: what the image says about itself; commits: what
                      commit.py answers, by revision; fail: commands that fail,
                      with their message; start: what the container prints
    journal.txt       every call
    images/, containers/
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HOME = Path(os.environ["FAKE_DOCKER"])
IMAGES, CONTAINERS = HOME / "images", HOME / "containers"
ANSWERS = json.loads((HOME / "answers.json").read_text())
HERE = "opt/dvb-testfarm"


def option(arguments, name):
    values = [text.partition("=")[2] for text in arguments if text.startswith(f"--{name}=")]
    return values[0] if values else None


def path_of(image):
    return IMAGES / image.replace(":", "@")


def build(arguments):
    revision = [text.partition("REVISION=")[2] for text in arguments if "REVISION=" in text]
    answer = json.dumps(ANSWERS["commits"][revision[0]]) if revision else ""
    if option(arguments, "target") == "pretend-tuner":
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
            member = tarfile.TarInfo(f"{HERE}/pretend-tuner/commit")
            member.size = 4
            archive.addfile(member, io.BytesIO(b"abc\n"))
        return
    path_of(option(arguments, "tag")).write_text(answer)


def create(arguments):
    folder = CONTAINERS / option(arguments, "name")
    (folder / HERE).mkdir(parents=True)
    (folder / "tmp").mkdir()
    (folder / "tmp/enigma2.log").write_text("a line of enigma2\n")
    (folder / "label").write_text(option(arguments, "label"))
    if version := path_of(arguments[-1]).read_text():
        (folder / HERE / "version").mkdir()
        (folder / HERE / "version/version.json").write_text(version)
        (folder / HERE / "version/skipped.json").write_text('["Plugins/Other/plugin.py"]')


def start(arguments):
    folder = CONTAINERS / arguments[-1]
    if "start" in ANSWERS:
        shutil.rmtree(folder)
        sys.exit(ANSWERS["start"])
    print("ready", flush=True)
    while folder.exists() and os.read(0, 1) != b"":
        pass
    shutil.rmtree(folder, ignore_errors=True)


def execute(arguments):
    if arguments[0] == "--detach":
        with (HOME / "journal.txt").open("a") as journal:
            journal.write("started again\n")
        return 0
    folder = CONTAINERS / arguments[1]
    command = [
        f"{folder}{word}" if word.startswith(("/opt/", "/tmp/enigma2.log")) else word
        for word in arguments[2:]
    ]
    if command[-1].endswith("/ask.py"):
        source = sys.stdin.read()
        if "quitMainloop" in source:
            (folder / HERE / "ended").write_text("3")
        print(json.dumps({"result": source}))
        return 0
    if "enigma.info" in command[-1]:
        print(f"\n{ANSWERS['info']}")
        print(
            "shell=/bin/example version 5.3\npython=3.13.1\nenigma2=1.2+git5+0123abc+0123abcdef-r1"
        )
        return 0
    if command[0].endswith("/limit"):  # the C program does the same
        command[:1] = ["timeout", "-s", "KILL"]
    if command[-1].endswith("/picture"):
        sys.stdout.buffer.write(b"2 1\n" + bytes((255, 0, 0, 0, 0, 255)))
        return 0
    return subprocess.run(command, cwd=folder).returncode


def export(arguments):
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        archive.add(CONTAINERS / arguments[-1], arcname="")


def main(command, *arguments):
    with (HOME / "journal.txt").open("a") as journal:
        journal.write(" ".join([command, *arguments]) + "\n")
    if message := ANSWERS.get("fail", {}).get(command):
        sys.exit(message)
    match command:
        case "images":
            print("0123abc" if path_of(arguments[-1]).exists() else "", end="")
        case "import":
            path_of(arguments[-1]).write_bytes(sys.stdin.buffer.read())
            (label,) = [text for text in arguments if text.startswith("--change=LABEL")]
            path_of(arguments[-1] + ".label").write_text(label.rpartition("=")[2])
        case "image":
            label = path_of(arguments[-1] + ".label")
            print(label.read_text() if label.exists() else "")
        case "build":
            build(arguments)
        case "create":
            create(arguments)
        case "cp":
            name, _, path = arguments[1].partition(":")
            with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
                archive.extractall(CONTAINERS / name / path.lstrip("/"), filter="data")
        case "start":
            start(arguments)
        case "exec":
            return execute(arguments)
        case "export":
            export(arguments)
        case "rm":
            if not (CONTAINERS / arguments[-1]).exists():
                sys.exit("Error response from daemon: No such container: " + arguments[-1])
            shutil.rmtree(CONTAINERS / arguments[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
