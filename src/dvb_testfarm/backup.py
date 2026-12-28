# SPDX-License-Identifier: GPL-2.0-or-later
"""A copy of the settings and channel lists of a receiver, without secrets.

The receiver itself picks out what may hold a secret, so that it never comes
over. This computer checks the result again before it is stored. What was left
out is listed in the backup: it is not a complete copy.
"""

import io
import os
import re
import shlex
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from .secrets import HIDDEN
from .state import SECRET_FILE, SECRET_SETTING, SECRET_TEXT, find_files, quoted

KEEP = 20  # backups per receiver
LARGEST_KB = 4096
OWN_NAME = re.compile(r"\d{8}-\d{6}\.tar\.gz")
LEFT_OUT = "LEFT-OUT.txt"

SETTINGS = """\
grep -iE {secret_setting} {file} 2>/dev/null | sed 's/=.*//; s/^/setting /'
"""

LIST = """\
files() {{
{find}}} 2>/dev/null
files | sed 's/^/file /'
files -size +{largest}k | sed 's/^/big /'
files | grep -iE {secret_file} | sed 's/^/secret /'
for folder in {folders}; do
  [ -d $folder ] || continue
  found=$(grep -rliE {secret_text} $folder)
  [ $? -le 1 ] || exit 3  # without this search nothing may come over
  [ -z "$found" ] || echo "$found" | sed 's/^/secret /'
done
"""


class SecretFound(Exception):
    """Something that looks like a secret; the message says where, not what."""


def make(ssh, system, folder):
    """Store a backup in this folder and return its path."""
    names = {"file": [], "big": [], "secret": [], "setting": []}
    if not system.folders:
        return store({LEFT_OUT: b""}, folder)
    script = LIST.format(
        find=find_files(system, ' "$@"'),
        folders=" ".join(system.folders),
        secret_file=quoted(SECRET_FILE),
        secret_text=quoted(SECRET_TEXT),
        largest=LARGEST_KB,
    )
    settings = system.settings_file
    if settings:
        script = SETTINGS.format(secret_setting=quoted(SECRET_SETTING), file=settings) + script
    for line in ssh.ask(script, timeout=120).splitlines():
        kind, _, name = line.partition(" ")
        names[kind].append(name)
    left_out = set(names["big"] + names["secret"]) & set(names["file"])
    plain = [name for name in names["file"] if name not in left_out]
    left_out |= {f"{settings}: {name}" for name in names["setting"]}

    files = {}
    if plain:
        words = " ".join(shlex.quote(name.lstrip("/")) for name in plain)
        answer = ssh.call(f"cd / && tar cf - {words}", timeout=120)
        if answer.code:
            raise RuntimeError(f"tar on the receiver ended with code {answer.code}")
        with tarfile.open(fileobj=io.BytesIO(answer.stdout)) as archive:
            for member in archive:
                files[member.name] = archive.extractfile(member).read()
    if settings:
        answer = ssh.call(f"grep -ivE {quoted(SECRET_SETTING)} {settings}")
        if answer.code == 0:
            files[settings.lstrip("/")] = answer.stdout
    refuse_secrets(files, settings)
    files[LEFT_OUT] = "".join(f"{name}\n" for name in sorted(left_out)).encode()
    return store(files, folder)


def refuse_secrets(files, settings):
    """Raise SecretFound when a file still holds something that looks like a secret."""
    found = []
    for name, data in files.items():
        text = data.decode(errors="replace")
        pattern = SECRET_SETTING if f"/{name}" == settings else SECRET_TEXT
        flags = re.IGNORECASE | re.MULTILINE
        if (
            re.search(SECRET_FILE, f"/{name}", re.IGNORECASE)
            or any(re.search(pattern, line, flags) for line in text.splitlines())
            or HIDDEN.holds(text)
        ):
            found.append(f"/{name}")
    if found:
        raise SecretFound(f"no backup was stored: it would hold a secret from {', '.join(found)}")


def private_folder(folder):
    """Make a folder that only the user can read."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def store(files, folder):
    folder = private_folder(folder)
    path = folder / f"{datetime.now(UTC):%Y%m%d-%H%M%S}.tar.gz"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as file, tarfile.open(fileobj=file, mode="w:gz") as archive:
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o600
            archive.addfile(member, io.BytesIO(data))
    old = sorted(one for one in folder.iterdir() if OWN_NAME.fullmatch(one.name))
    for one in old[:-KEEP]:
        one.unlink()
    return path
