# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin of the user, put next to enigma2 before it starts. docs/your-plugin.md explains it.

The setting `plugin` names a folder or a package (ipk). What comes out is a tar
file with every file at its place, so it works the same for every place that runs
enigma2 in a container.
"""

import io
import os
import posixpath
import re
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .outcome import NoResult, Reason

NAME = "plugin"
COMMIT = f"{NAME}.commit"
PLUGINS = "usr/lib/enigma2/python/Plugins"
AT = re.compile(r"[A-Za-z]+/[A-Za-z_][A-Za-z0-9_]*")
WHOLE = ("usr", "etc")  # what is used of a folder that has the layout of a receiver
GIT_LIMIT = 60


def trouble(detail):
    return NoResult(Reason.ERROR, f"settings.plugin: {detail}", repeat=False)


@dataclass(frozen=True)
class Found:
    """A plugin that is ready to be copied to a container."""

    content: bytes  # a tar file; the paths begin at the root
    commit: str | None
    about: tuple  # lines for the log


class OwnPlugin:
    settings = {
        "plugin": str,  # a folder with the plugin, or a package (ipk)
        "plugin_at": str,  # where a folder with plugin.py belongs: Extensions/Example
    }

    def __init__(self, settings):
        self.path = settings.get("plugin")
        self.at = settings.get("plugin_at")
        self._found = {}  # by revision; one run tests one version of the files

    def properties(self):
        return {NAME: True} if self.path or self.at else {}

    @property
    def commits(self):
        """The names of the needs that ask for a commit."""
        return (COMMIT,) if self.properties() else ()

    def get(self, revision=None):
        """Return the plugin as it is now or at a commit; None when there is none."""
        if not self.properties():
            return None
        if revision not in self._found:
            self._found[revision] = self._read(revision)
        return self._found[revision]

    def _read(self, revision):
        if not self.path:
            raise trouble("is missing; `plugin_at` alone says only where a plugin belongs")
        if self.at and not AT.fullmatch(self.at):
            raise trouble("`plugin_at` must be like Extensions/Example")
        path = Path(self.path).expanduser().absolute()
        try:
            if path.is_dir():
                return self._folder(path, revision)
            data = path.read_bytes()
        except OSError as error:
            raise trouble(f"cannot read {path}: {error.strerror}") from None
        if revision:
            raise trouble("a package has no commits; name the folder of your repository instead")
        if self.at:
            raise trouble("a package knows its own place; leave out `plugin_at`")
        return package(path.name, data)

    def _folder(self, path, revision):
        if revision:
            commit = git(path, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
            if commit is None:
                raise trouble(
                    f"git does not know commit {revision} in {path}; does the clone hold the"
                    " whole history?"
                )
            commit = commit.decode().strip()
            archive = git(path, "archive", "--format=tar", commit)
            if archive is None:
                raise trouble(f"{path} is not in commit {commit}")
            files = read_tar(archive, path.name)
        else:
            commit = git(path, "rev-parse", "--verify", "--quiet", "HEAD")
            commit = commit and commit.decode().strip()
            if commit and git(path, "status", "--porcelain", "--", "."):
                commit += "+changes"
            files = read_folder(path)
        return Found(pack(self._placed(files, path)), commit, (f"plugin: {commit or path.name}",))

    def _placed(self, files, path):
        files = {
            name: file
            for name, file in files.items()
            if not any(part.startswith(".") or part == "__pycache__" for part in name.split("/"))
        }
        if self.at:
            if not {"plugin.py", "plugin.pyc"} & set(files):
                raise trouble(f"{path} has no plugin.py")
            return {f"{PLUGINS}/{self.at}/{name}": file for name, file in files.items()}
        placed = {name: file for name, file in files.items() if name.split("/")[0] in WHOLE}
        if not placed:
            raise trouble(
                f"{path} has no folder `usr`. If it is the folder with plugin.py, say where it"
                " belongs: `plugin_at: Extensions/Example`"
            )
        return placed


# A file is (TarInfo, content); the content of a link is None.


def git(folder, *command):
    """Return what git prints, or None when it fails. The files of the user stay as they are."""
    # In a hook of git these variables point to another repository.
    environment = {name: text for name, text in os.environ.items() if not name.startswith("GIT_")}
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        done = subprocess.run(
            ["git", *command],
            cwd=folder,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_LIMIT,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        raise trouble(f"git took more than {GIT_LIMIT} s") from None
    return None if done.returncode else done.stdout


def read_folder(folder):
    files = {}
    for top, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if not name.startswith(".")]
        links = [name for name in folders if Path(top, name).is_symlink()]
        for name in [*names, *links]:
            path = Path(top, name)
            member = tarfile.TarInfo()
            status = path.lstat()
            member.mode, member.mtime = status.st_mode, int(status.st_mtime)
            content = None
            if path.is_symlink():
                member.type, member.linkname = tarfile.SYMTYPE, os.readlink(path)
            elif path.is_file():
                content = path.read_bytes()
            else:
                continue  # a socket and the like
            files[path.relative_to(folder).as_posix()] = member, content
    return files


def read_tar(data, what):
    files = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for member in archive:
                name = posixpath.normpath(member.name.lstrip("/"))
                if ".." in PurePosixPath(name).parts:
                    raise trouble(f"{what} holds a file outside its folder")
                if member.isfile() or member.islnk():
                    files[name] = member, archive.extractfile(member).read()
                elif member.issym():
                    files[name] = member, None
    except (tarfile.TarError, OSError, EOFError, KeyError) as error:
        raise trouble(f"cannot read {what}: {error}") from None
    return files


def pack(files):
    """Return a tar file with these files, all of them of root.

    There are no folders in it: Docker makes those that are missing, and the
    rights of the others must stay as they are.
    """
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w") as archive:
        for name, (old, content) in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.mtime = old.mtime
            if content is None:
                member.type, member.linkname, member.mode = tarfile.SYMTYPE, old.linkname, 0o777
                archive.addfile(member)
            else:
                member.mode = 0o755 if old.mode & 0o100 else 0o644
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
    return result.getvalue()


def parts_of(data, name):
    """Return the parts of a package: an ar archive, or in old ones a tar file."""
    if not data.startswith(b"!<arch>\n"):
        return {path: content for path, (_, content) in read_tar(data, name).items()}
    parts, at = {}, 8
    while at + 60 <= len(data):
        header = data[at : at + 60]
        try:
            size = int(header[48:58])
        except ValueError:
            raise trouble(f"{name} is damaged") from None
        parts[header[:16].decode("ascii", "replace").strip().rstrip("/")] = data[at + 60 :][:size]
        at += 60 + size + size % 2
    return parts


def package(name, data):
    """Return the files of a package. Its scripts do not run, and nothing else is installed."""
    parts = parts_of(data, name)
    inside = {}
    for wanted in ("control.tar", "data.tar"):
        part = next((part for part in parts if part.startswith(wanted)), None)
        if part is None:
            raise trouble(f"{name} is not a package: it has no {wanted}")
        inside[wanted] = read_tar(parts[part], f"{part} in {name}")
    control = inside["control.tar"]
    text = control["control"][1].decode(errors="replace") if "control" in control else ""
    fields = dict(re.findall(r"^([A-Za-z-]+): *(.*)$", text, re.MULTILINE))
    about = [f"plugin: {name}, version {fields.get('Version', 'unknown')}"]
    if needed := fields.get("Depends"):
        about.append(f"  it needs these packages; they were not installed: {needed}")
    if scripts := sorted({"preinst", "postinst"} & set(control)):
        about.append(f"  its scripts did not run: {', '.join(scripts)}")
    return Found(pack(inside["data.tar"]), None, tuple(about))
