#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A docker for the tests. A container is a folder, and its service only says `done`.

The folder FAKE_DOCKER holds journal.txt with every call, answers.json with what a
service says instead of `done`, and as `greeting` when it starts, fail.json with commands
that fail, and containers/.
"""

import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

HOME = Path(os.environ["FAKE_DOCKER"])


def load(name):
    path = HOME / name
    return json.loads(path.read_text()) if path.exists() else {}


def option(arguments, name):
    return next(text.partition("=")[2] for text in arguments if text.startswith(f"--{name}="))


def main(command, *arguments):
    with (HOME / "journal.txt").open("a") as journal:
        journal.write(" ".join([command, *arguments]) + "\n")
    if message := load("fail.json").get(command):
        sys.exit(message)
    containers = HOME / "containers"
    match command:
        case "images":
            print("0123abc")
        case "image":
            print(json.dumps(load("answers.json").get("config")))
        case "create":
            (containers / option(arguments, "name")).mkdir()
        case "cp":
            with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
                archive.extractall(containers / arguments[1].partition(":")[0], filter="data")
        case "start":
            if greeting := load("answers.json").get("greeting"):
                print(greeting, flush=True)
            for line in sys.stdin:
                print(load("answers.json").get(line.strip(), "done"), flush=True)
                if "stopped" in load("answers.json").get(line.strip(), ""):
                    break
            shutil.rmtree(containers / arguments[-1], ignore_errors=True)
        case "port":
            print("127.0.0.1:49152")
        case "ps":
            print("\n".join(path.name for path in containers.iterdir()))
        case "rm":
            if not (containers / arguments[-1]).exists():
                sys.exit(f"Error response from daemon: No such container: {arguments[-1]}")
            shutil.rmtree(containers / arguments[-1])


if __name__ == "__main__":
    main(*sys.argv[1:])
