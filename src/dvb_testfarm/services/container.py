# SPDX-License-Identifier: GPL-2.0-or-later
"""A container that lives as long as somebody holds its input."""

import contextlib
import hashlib
import io
import os
import subprocess
import sysconfig
import tarfile
import tempfile
import uuid
from pathlib import Path

from ..outcome import NoResult, Reason
from ..output import whole
from ..places.pc import (
    BUILD_LIMIT,
    DOCKER_LIMIT,
    MEMORY_OPTIONS,
    call,
    docker,
    last_lines,
    remove,
    trouble,
)
from ..wait import wait_until

LABEL = "dvb-testfarm.services"
INSIDE = "/opt/dvb-testfarm"
FAILED = {}  # why a build failed, by image; trying again takes long


def folder_of(name):
    """Return a folder of this project: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / name
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm" / name


def build(name, recipe, target=None, arguments=()):
    """Return the image of a recipe, a folder with a Dockerfile. Build it when it is not there.

    name        what the name of the image starts with
    target      the stage of the Dockerfile to build; without it, the last one
    arguments   what the Dockerfile gets with ARG, as ("NAME=value", ...)

    An image belongs to every file in the folder, and in the folders below it.
    """
    recipe = Path(recipe)
    content = hashlib.sha256(repr((target, arguments)).encode())
    for path in sorted(recipe.rglob("*")):
        inside = path.relative_to(recipe)
        if path.is_file() and "__pycache__" not in inside.parts:
            can_run = os.access(path, os.X_OK)
            content.update(f"{inside.as_posix()}\0{can_run}\0".encode() + path.read_bytes() + b"\0")
    image = f"{name}:{target or recipe.name}-{content.hexdigest()[:12]}"
    if image in FAILED:
        raise trouble(FAILED[image])
    if not docker("images", "--quiet", image):
        try:
            docker(
                "build",
                "--quiet",
                *([f"--target={target}"] if target else []),
                *(f"--build-arg={argument}" for argument in arguments),
                f"--tag={image}",
                str(recipe),
                limit=BUILD_LIMIT,
            )
        except NoResult as error:
            FAILED[image] = error.detail
            raise
    return image


def packed(files):
    """Return a tar file with {path: content}."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w") as archive:
        for path, content in files.items():
            member = tarfile.TarInfo(path)
            member.size, member.mode = len(content), 0o644
            archive.addfile(member, io.BytesIO(content))
    return result.getvalue()


class Container:
    """One container, removed by `remove` and also when this process is killed."""

    def __init__(self, name, run_id):
        # The name comes first, so that `remove` works whatever happens.
        self.name = f"{name}-{uuid.uuid4().hex[:12]}"
        self.run_id = run_id
        self._process = None
        self._output = tempfile.TemporaryFile()

    def start(self, image, *command, options=(), files=None, folder=INSIDE):
        """Start it, with more `options` for docker, and {path: bytes} below `folder`."""
        docker(
            "create",
            f"--name={self.name}",
            f"--label={LABEL}={self.run_id}",
            "--rm",
            "--init",
            "--interactive",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            *MEMORY_OPTIONS,
            *options,
            image,
            *command,
        )
        if files:
            docker("cp", "-", f"{self.name}:{folder}", input=packed(files))
        self._process = subprocess.Popen(
            ["docker", "start", "--attach", "--interactive", self.name],
            stdin=subprocess.PIPE,
            stdout=self._output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    @property
    def alive(self):
        """Whether it runs."""
        return self._process is not None and self._process.poll() is None

    def printed(self):
        """Return all that its program printed, as bytes."""
        return whole(self._output)

    def expect(self, count, limit, what):
        """Wait until it has printed `count` whole lines, and return the last one."""

        def lines():
            return self.printed().split(b"\n")[:-1]

        try:
            wait_until(lambda: len(lines()) >= count or not self.alive, limit, what, interval=0.05)
        except TimeoutError as error:
            raise trouble(str(error), repeat=True) from None
        if len(lines()) < count:
            raise trouble(f"{what}: the container stopped: {last_lines(self.printed())}")
        return lines()[count - 1].decode(errors="replace")

    def send(self, line):
        """Give its program a line of input."""
        try:
            self._process.stdin.write(line.encode() + b"\n")
            self._process.stdin.flush()
        except (AttributeError, OSError):
            text = last_lines(self.printed())
            raise NoResult(Reason.CONNECTION, f"the container is gone: {text}") from None

    def execute(self, command, timeout=DOCKER_LIMIT, input=None):
        """Run a command in the container and return the finished process."""
        if not self.alive:
            raise NoResult(Reason.CONNECTION, "the container is gone")
        # -s, not --signal: busybox does not know that one.
        inside = ["timeout", "-s", "KILL", f"{timeout + 1:g}", *map(str, command)]
        source = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
        try:
            return call("exec", "--interactive", self.name, *inside, limit=timeout, **source)
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"{command[0]} took more than {timeout:g} s") from None

    def remove(self):
        try:
            remove(self.name)
        finally:
            if self._process:
                with contextlib.suppress(OSError):
                    self._process.stdin.close()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._process.wait(10)
            self._output.close()


def remove_all(run_id):
    """Remove what is left of a run. A second Ctrl-C can stop `remove` halfway."""
    found = call("ps", "--all", "--quiet", f"--filter=label={LABEL}={run_id}", limit=DOCKER_LIMIT)
    if found.returncode:
        raise RuntimeError(f"docker ps failed: {last_lines(found.stderr)}")
    for container in found.stdout.decode().split():
        remove(container)
