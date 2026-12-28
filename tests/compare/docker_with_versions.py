# SPDX-License-Identifier: GPL-2.0-or-later
"""The docker of tests/build, which can also list versions: `history.json` in FAKE_DOCKER."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import docker_that_builds as builds  # noqa: E402

fake = builds.fake


def main(command, *arguments):
    if command == "build" and "--target=versions" in arguments:
        builds.note(command, arguments)
        recipe = sys.stdin.buffer.read()
        assert b"AS source" in recipe and b"AS versions" in recipe
        fake.output("versions.json", json.dumps(fake.load("history.json")).encode())
        return 0
    return builds.main(command, *arguments)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
