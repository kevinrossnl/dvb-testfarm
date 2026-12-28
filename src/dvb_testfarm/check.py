# SPDX-License-Identifier: GPL-2.0-or-later
"""Look whether this computer and your own repository are ready for a round.

Usage: python -m dvb_testfarm.check [--dut-config FILE] [--dut-secrets FILE] [--dut NAME]

Every part gets a line: `ok`, `WRONG` with what to do about it, or `note` for
something to know. It changes nothing. It contacts a receiver only when you name
it with --dut, and then only logs in and reads. It never shows a secret or an
address.

Exit status: 0 nothing is wrong, 1 something is wrong.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

import pytest

from .config import LOGIN_IN_ADDRESS, load_config
from .outcome import NoResult
from .places.base import OWN_PACKAGE, build_place, load_kinds
from .places.pc import recipe
from .secrets import HIDDEN, Secret, read_secrets

OK, WRONG, NOTE = "ok", "WRONG", "note"
OLDEST_DOCKER = 23
REQUIREMENT = re.compile(rf"^\s*{OWN_PACKAGE}\s*(?:@|==)\s*(\S+)", re.MULTILINE)
PRIVATE_KEY = "-----BEGIN [A-Z ]*PRIVATE KEY-----"


@dataclass(frozen=True)
class Finding:
    state: str
    part: str
    text: str
    todo: str = ""

    def __str__(self):
        line = f"{self.state:<6} {self.part}: {self.text}"
        return line + (f"\n       -> {self.todo}" if self.todo else "")


def ask(*command, folder=None):
    """Return (exit code, output, errors); the code is None without that program."""
    try:
        done = subprocess.run(
            command, cwd=folder, capture_output=True, text=True, errors="replace", timeout=60
        )
    except FileNotFoundError:
        return None, "", ""
    except subprocess.TimeoutExpired:
        return 1, "", "no answer within 60 s"
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def last_line(text):
    return text.splitlines()[-1] if text else "no message"


# The parts


def check_python():
    version = sys.version.split()[0]
    if not recipe().is_dir():
        yield Finding(
            WRONG,
            "python",
            f"{version}, but the files that belong to {OWN_PACKAGE} are missing",
            "install it in a virtual environment, as docs/setup.md does",
        )
    else:
        yield Finding(OK, "python", version)


def installed():
    """Return which version pip installed: a tag or commit, or else the number."""
    package = distribution(OWN_PACKAGE)
    origin = json.loads(package.read_text("direct_url.json") or "{}")
    if origin.get("dir_info", {}).get("editable"):
        return None
    return origin.get("vcs_info", {}).get("requested_revision") or package.version


def check_version(root):
    try:
        found = installed()
    except PackageNotFoundError:  # run from the source, without pip
        found = None
    if found is None:
        yield Finding(NOTE, OWN_PACKAGE, "runs from a folder on this computer, not from a version")
        return
    path = root / "requirements.txt"
    wanted = REQUIREMENT.search(path.read_text(encoding="utf-8")) if path.is_file() else None
    if not wanted:
        yield Finding(OK, OWN_PACKAGE, found)
        return
    if LOGIN_IN_ADDRESS.search(wanted[1]):
        yield Finding(
            WRONG,
            "requirements.txt",
            "holds a login",
            "take it out of the address, and make that login invalid: git keeps it",
        )
        return
    version = wanted[1].partition("#")[0]
    if "://" in version:
        version = version.partition("://")[2].partition("@")[2]
    if not version:
        yield Finding(
            WRONG,
            "requirements.txt",
            f"names no version of {OWN_PACKAGE}",
            "end the address with @ and a version, or every round can be another one",
        )
    elif version != found:
        yield Finding(
            WRONG,
            OWN_PACKAGE,
            f"{found} is installed, but requirements.txt asks for {version}",
            "remove the folder .venv and run ./round.sh",
        )
    else:
        yield Finding(OK, OWN_PACKAGE, found)


def check_git(root):
    """Everything must be in git, and nothing secret may be."""
    code, _, _ = ask("git", "rev-parse", "--show-toplevel", folder=root)
    if code is None:
        yield Finding(WRONG, "git", "is not installed", "install git")
        return
    if code:
        yield Finding(NOTE, "git", "this folder is not in git, so nothing here can be built again")
        return
    code, keys, _ = ask("git", "grep", "-lE", "-e", PRIVATE_KEY, folder=root)
    if code == 0:
        yield Finding(
            WRONG,
            "git",
            f"a private key is in git: {', '.join(keys.splitlines())}",
            "make a new key and stop using this one: git keeps it, also after you remove it",
        )
    _, changed, _ = ask("git", "status", "--porcelain", "--", ".", folder=root)
    _, remotes, _ = ask("git", "remote", folder=root)
    _, unpushed, _ = ask("git", "log", "--branches", "--not", "--remotes", "--oneline", folder=root)
    todo = []
    if changed:
        todo.append(f"{len(changed.splitlines())} files are new or changed and not committed")
    if not remotes:
        todo.append("this repository has no remote, so it is on this computer only")
    elif unpushed:
        todo.append(f"{len(unpushed.splitlines())} commits are not pushed")
    if todo:
        yield Finding(NOTE, "git", "; ".join(todo))
    elif code:
        yield Finding(OK, "git", "everything is committed and pushed")


def check_devices(path, secrets, names):
    """Check devices.yaml, and then every device in it."""
    if not path.exists():
        yield Finding(
            WRONG, "devices.yaml", "there is no such file here", "start in the folder that has it"
        )
        return
    try:
        config = load_config(path)
        store = read_secrets(secrets, os.environ)
        kinds = load_kinds(config)
        known = [device.name for device in config.devices]
        for name in names:
            if name not in known:
                raise pytest.UsageError(f"--dut: no device {name}; known: {', '.join(known)}")
    except pytest.UsageError as error:
        yield Finding(WRONG, "devices.yaml", str(error), "see docs/configuration.md")
        return
    yield Finding(OK, "devices.yaml", f"{len(known)} devices: {', '.join(known)}")
    for device in config.devices:
        part = f"{device.name} ({device.kind})"
        try:
            place = build_place(device, kinds[device.kind], store)
            missing = [
                value.name
                for value in place.device.settings.values()
                if isinstance(value, Secret) and not value.found
            ]
            if missing:
                yield Finding(
                    WRONG,
                    part,
                    f"no value for the secret {', '.join(missing)}",
                    "put it in the environment under that name; see docs/setup.md",
                )
                continue
            look = LOOK.get(device.kind) or getattr(place, "check", None)
            if look is None:
                yield Finding(OK, part, "described well; this kind has no further check")
                continue
            asked = device.name in names
            for state, text, todo in look(place, asked) if device.kind in LOOK else look():
                yield Finding(state, part, text, todo)
        except pytest.UsageError as error:
            yield Finding(WRONG, part, str(error), "see docs/configuration.md")
        except NoResult as error:
            yield Finding(WRONG, part, error.detail, "see docs/setup.md, When it does not work")
        except Exception as error:  # one device must not hide the others
            yield Finding(WRONG, part, f"the check itself failed: {type(error).__name__}: {error}")


def look_at_pc(place, asked):
    code, versions, errors = ask(
        "docker", "version", "--format", "{{.Client.Version}} {{.Server.Version}}"
    )
    if code is None:
        yield WRONG, "the command docker was not found", "install Docker"
        return
    if code:
        denied = "permission denied" in errors.lower()
        yield (
            WRONG,
            f"Docker does not answer: {last_line(errors)}",
            "add yourself to the group docker and log in again" if denied else "start Docker",
        )
        return
    for side, version in zip(("client", "server"), versions.split(), strict=False):
        major = re.match(r"\d+", version)
        if major and int(major[0]) < OLDEST_DOCKER:
            yield (
                WRONG,
                f"the {side} of Docker is {version}",
                f"install Docker {OLDEST_DOCKER} or newer",
            )
            return
    if ask("docker", "buildx", "version")[0]:
        yield WRONG, "Docker has no buildx", "install the package docker-buildx"
        return
    place._check_settings()
    place.own.get()
    built = [
        build
        for build in place.builds
        if ask("docker", "images", "-q", place._image_name(build))[1]
    ]
    yield OK, f"Docker {versions.split()[-1]} answers", ""
    if len(built) < len(place.builds):
        yield (
            NOTE,
            f"enigma2 is built for {len(built)} of {len(place.builds)} commits;"
            " the first test that needs one takes minutes, and about 10 GB of room",
            "",
        )


def look_at_receiver(place, asked):
    if shutil.which("ssh") is None:
        yield WRONG, "the program ssh is not installed", "install the package openssh-client"
        return
    connection = place.ssh  # looks whether the files are there
    if connection.key_file.stat().st_mode & 0o077:
        yield (
            WRONG,
            "other users of this computer can read the login key, and ssh refuses that",
            "run chmod 600 on the file of key_file",
        )
        return
    _ = place.work_dir  # complains when it is inside a git repository
    if not asked:
        yield OK, "described well, and the login key is there", ""
        yield NOTE, f"not contacted; add --dut {place.device.name} to log in", ""
        return
    connection.ask("echo")
    yield OK, "the login works", ""
    if problems := place.health():
        yield WRONG, "; ".join(problems), "repair this first; a round would set it aside"
    else:
        yield OK, "healthy, and nobody is using it", ""


# A kind that is not here can have a method `check` of its own, that yields the
# same: (state, text, what to do).
LOOK = {"pc": look_at_pc, "receiver": look_at_receiver}


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.check",
        description=__doc__.partition("\n\n")[0],
        allow_abbrev=False,
    )
    parser.add_argument("--dut-config", metavar="FILE", default="devices.yaml")
    parser.add_argument("--dut-secrets", metavar="FILE", help="a file with NAME=value lines")
    parser.add_argument(
        "--dut", metavar="NAME", action="append", default=[], help="also log in to this receiver"
    )
    options = parser.parse_args(arguments)
    path = Path(options.dut_config)
    root = path.resolve().parent

    wrong = 0
    parts = (
        check_python(),
        check_version(root),
        check_git(root),
        check_devices(path, options.dut_secrets, options.dut),
    )
    for part in parts:
        for finding in part:
            wrong += finding.state == WRONG
            print(HIDDEN.clean(str(finding)), flush=True)
    print(f"\n{wrong} wrong" if wrong else "\nready")
    return int(bool(wrong))


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        sys.exit(main())
    sys.exit(130)
