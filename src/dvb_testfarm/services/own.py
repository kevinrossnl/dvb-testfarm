# SPDX-License-Identifier: GPL-2.0-or-later
"""A service of the user: a folder with a Dockerfile. docs/services.md explains it."""

import json
from dataclasses import dataclass
from pathlib import Path

from ..places.pc import docker, trouble
from .container import folder_of


@dataclass(frozen=True)
class OwnService:
    """What to start with `services.start`.

    folder   the folder with the Dockerfile
    port     where the program listens
    url      how to write its address
    rights   what Docker calls capabilities, such as SETUID; none without this
    """

    folder: Path
    port: int
    url: str = "http://{host}:{port}"
    rights: tuple = ()

    @property
    def name(self):
        return Path(self.folder).resolve().name.lower()


def program(image):
    """Return the command that the Dockerfile starts."""
    config = json.loads(docker("image", "inspect", "--format={{json .Config}}", image))
    command = [*(config.get("Entrypoint") or ()), *(config.get("Cmd") or ())]
    if not command:
        raise trouble("the Dockerfile of this service has no CMD, so there is nothing to start")
    return command


def control():
    """Return the script that lets the program go away and come back."""
    return (folder_of("docker/services") / "control.sh").read_bytes()
