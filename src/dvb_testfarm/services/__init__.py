# SPDX-License-Identifier: GPL-2.0-or-later
"""Services for a test, such as network storage, that can go away and come back.

Each service is a container of its own. docs/services.md explains how to use them.
"""

import json
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from ..places.pc import DOCKER_LIMIT, docker, trouble
from .container import INSIDE, Container, build, folder_of, remove_all
from .own import OwnService, control, program

LOOPBACK = "127.0.0.1"
START_LIMIT = 60
REFUSED, SILENT = WAYS = ("refused", "silent")


@dataclass(frozen=True)
class Kind:
    """One kind of service: the program in the container, and what it needs."""

    program: str
    target: str  # in docker/services/Dockerfile
    port: int
    url: str
    rights: tuple = ()  # what Docker calls capabilities; none of them reaches the computer
    needs_files: bool = False  # without files it gets test.ts


# Samba changes to another user for every client, and opens files of others.
STORAGE = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")
KINDS = {
    "https": Kind("https", "python", 443, "https://{host}", needs_files=True),
    "nfs": Kind("nfs", "storage", 2049, "nfs://{host}:{port}/media", STORAGE),
    "packages": Kind("web", "python", 8000, "http://{host}:{port}", needs_files=True),
    "satip": Kind("satip", "python", 554, "rtsp://{host}:{port}"),
    "smb": Kind("smb", "storage", 445, "smb://{host}:{port}/media", STORAGE),
    "stream": Kind("web", "python", 8000, "http://{host}:{port}"),
}


def media(name):
    """Return the path of a test file that belongs to dvb-testfarm, such as `test.ts`."""
    path = folder_of("media") / name
    if not path.is_file():
        raise FileNotFoundError(f"there is no test file {name}")
    return path


class Service:
    """A service that runs. `host` and `port` are how the device reaches it."""

    def __init__(self, name, kind, container, host):
        self.name, self.host, self.port = name, host, kind.port
        self.container = container
        self.away_as = None
        self._kind = kind
        self._said = 0

    @staticmethod
    def check_start(files, beside):
        """Say it before the start when this cannot work."""

    def ready(self, beside, files):
        """Do what the device needs to reach this service. It has just started."""

    def __repr__(self):
        return f"<Service {self.name} at {self.url}>"

    @property
    def url(self):
        return self._kind.url.format(host=self.host, port=self.port)

    def _tell(self, word):
        self._said += 1
        self.container.send(word)
        answer = self.container.expect(self._said, START_LIMIT, f"the service {self.name}")
        if answer != "done":
            raise trouble(f"the service {self.name}: {answer}")

    # Going away and coming back

    def vanish(self, how=REFUSED):
        """Let the service go away now. It returns when the service is gone.

        refused   the program has ended: open connections are closed, new ones refused
        silent    nothing answers any more, and connections stay open
        """
        if how not in WAYS:
            raise ValueError(f"how must be one of {', '.join(WAYS)}")
        if self.away_as is not None:
            raise ValueError(f"the service {self.name} is away already ({self.away_as})")
        self._tell("down" if how == REFUSED else "freeze")
        self.away_as = how

    def come_back(self):
        """Let the service come back, at the same address. It returns when it answers."""
        if self.away_as is None:
            raise ValueError(f"the service {self.name} is not away")
        self._tell("up" if self.away_as == REFUSED else "thaw")
        self.away_as = None

    @contextmanager
    def away(self, how=REFUSED):
        self.vanish(how)
        try:
            yield self
        finally:
            self.come_back()

    def log(self):
        """Return what the program wrote, such as every request."""
        return self.container.execute(["cat", "/tmp/service.log"]).stdout.decode(errors="replace")

    def check(self):
        """Raise NoResult when the service ended by itself."""
        if self.away_as is None:
            self._tell("check")


class Services:
    """Starts services for one test, and removes them all."""

    def __init__(self, prefix="dvb-testfarm-services", address=LOOPBACK):
        self.prefix, self.address = prefix, address
        self.run_id = uuid.uuid4().hex
        self.running = []

    def start(self, name, files=None, beside=None, **options):
        """Start a service and return it when it answers.

        name      one of ours, or an OwnService
        files     what it offers, as {name: bytes or path}; by default test.ts
        beside    the device that uses it, usually `dut`. If that runs in a
                  container, only that container can reach the service.
        options   depend on the kind of service
        """
        own = isinstance(name, OwnService)
        if not own and name not in KINDS:
            raise ValueError(f"there is no service {name}; known: {', '.join(KINDS)}")
        kind, name = (name, name.name) if own else (KINDS[name], name)
        made = Service
        if kind is KINDS["https"]:
            from .https import Https as made  # that module uses this one
        made.check_start(files, beside)
        if files is None:
            if not own and kind.needs_files:
                raise ValueError(f"the service {name} needs files")
            files = {} if own else {"test.ts": media("test.ts")}
        content = {"options.json": json.dumps(options).encode()}
        for path, data in files.items():
            if path.startswith("/") or ".." in Path(path).parts:
                raise ValueError(f"not a name for a file: {path}")
            content[f"files/{path}"] = data if isinstance(data, bytes) else Path(data).read_bytes()

        neighbour = getattr(beside, "container", None)
        if neighbour:
            # They share one network, also when that has no way out.
            host, network = LOOPBACK, [f"--network=container:{neighbour}"]
        else:
            if getattr(beside, "receiver", False) and self.address == LOOPBACK:
                pytest.skip(
                    "a receiver cannot reach a service on this computer; say with"
                    " --services-address which address of this computer it can use"
                )
            host, network = self.address, [f"--publish={self.address}::{kind.port}"]
        rights = [f"--cap-add={right}" for right in kind.rights]
        if own:
            image = build(f"{self.prefix}-{name}", kind.folder)
            command = [f"{INSIDE}/control.sh", str(kind.port), *program(image)]
            rights.append("--entrypoint=sh")
            content["control.sh"] = control()
            # The folder is not in this image, so it comes along.
            content = {f"{INSIDE[1:]}/{path}": data for path, data in content.items()}
        else:
            image = build(self.prefix, folder_of("docker/services"), kind.target)
            command = ["python3", f"{INSIDE}/run.py", kind.program]
        container = Container(f"{self.prefix}-{name}", self.run_id)
        self.running.append(container)
        container.start(
            image,
            *command,
            options=[*network, *rights],
            files=content,
            folder="/" if own else INSIDE,
        )
        service = made(name, kind, container, host)
        service._tell("up")
        container.service = service  # from now on, `stop` looks whether it still runs
        if not neighbour:
            published = docker("port", container.name, f"{kind.port}/tcp", limit=DOCKER_LIMIT)
            service.port = int(published.decode().splitlines()[0].rpartition(":")[2])
        service.ready(beside, files)
        return service

    def stop(self):
        """Remove every service. Tell it when one had ended by itself."""
        problems = []
        try:
            while self.running:
                container = self.running[-1]
                service = getattr(container, "service", None)
                try:
                    if service and container.alive:
                        service.check()
                except pytest.fail.Exception as error:
                    problems.append(error)
                finally:
                    container.remove()
                    self.running.pop()
        except BaseException:
            remove_all(self.run_id)
            raise
        if problems:
            raise problems[0]
