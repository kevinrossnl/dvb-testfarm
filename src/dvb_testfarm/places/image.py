# SPDX-License-Identifier: GPL-2.0-or-later
"""The image of a receiver in a container. docs/images.md explains how it works.

The user supplies the file with the image. Its own enigma2, Python, shell and
certificates run; the kernel, the drivers and the hardware are not there. Every
test gets a container of its own, like at the place `pc`.
"""

import bz2
import contextlib
import gzip
import hashlib
import io
import json
import lzma
import re
import struct
import subprocess
import sysconfig
import tarfile
import zipfile
import zlib
from pathlib import Path

from ..outcome import NoResult
from ..own_plugin import OwnPlugin
from . import pc
from .base import Place
from .pc import (
    BUILD_LIMIT,
    COMMIT,
    INSIDE,
    REVISION,
    PcPlace,
    docker,
    last_lines,
    short_list,
    trouble,
)

ROOTFS = re.compile(r"(.*/)?rootfs\.tar(\.bz2|\.gz|\.xz)?")
OPENERS = {b"BZh": bz2.open, b"\x1f\x8b": gzip.open, b"\xfd7zXZ": lzma.open}
ARM = 40  # e_machine in the header of a program
MACHINES = {8: "MIPS", 20: "PowerPC", 42: "SuperH", 183: "64-bit ARM"}
PLATFORM = "linux/arm/v7"
EXPORT_LIMIT = 300
RESTART_LIMIT = 120  # OpenViX needs half a minute, on a computer that is not busy

NO_HARDWARE = "a container uses the kernel of this computer"
# What only a receiver has: the first word of a property, and why it is not here.
ABSENT = {
    "tuners": "there is no tuner in a container",
    "satellite": "there is no tuner in a container",
    "kernel": f"{NO_HARDWARE}, not the one of the image",
    "drivers": f"{NO_HARDWARE}, so the drivers of the image cannot be loaded",
    "hdmi": "there is no video output in a container",
    "multiboot": "a container does not start from a boot slot",
}

# Whose enigma2 is in an image, by the name the image gives itself.
REPOSITORIES = {
    "openatv": "openatv/enigma2",
    "openpli": "OpenPLi/enigma2",
    "openvix": "OpenViX/enigma2",
}
TUNER = "pretend-tuner"
GLES = "dvb-testfarm.gles"  # label: enigma2 in this image draws with OpenGL ES

# What tells which image this is, asked with the shell and the Python of the image.
# The last answer counts: not every image has the first files.
ASK = r"""
release=/etc/os-release
test ! -e $release || sed -n 's/^ID=/distro=/p; s/^VERSION_ID=/imageversion=/p' $release
echo
test ! -e /usr/lib/enigma.info || cat /usr/lib/enigma.info
echo
version=$(/bin/sh --version 2>&1 | grep -oE '[A-Za-z]+ v?[0-9]+[.][0-9.]+' | head -n 1)
echo "shell=$(readlink -f /bin/sh) $version"
for python in python3 python2 python; do
  command -v $python >/dev/null || continue
  echo "python=$($python -c 'import platform; print(platform.python_version())')"
  break
done
echo "enigma2=$(opkg status enigma2 2>/dev/null | sed -n 's/^Version: //p' | head -n 1)"
"""


def recipe():
    """Return the folder with the Dockerfile: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / "docker/image"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/docker/image"


def root_file_system(path):
    """Return the tar file with all files of the receiver, as the image holds it."""
    try:
        if not zipfile.is_zipfile(path):
            return path.read_bytes()
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if ROOTFS.fullmatch(name)]
            if len(names) != 1:
                raise trouble(
                    f"{path.name} must hold one rootfs.tar, rootfs.tar.bz2, rootfs.tar.gz or"
                    f" rootfs.tar.xz, but holds {len(names)}. Images for flash memory (ubi, nfi,"
                    " jffs2) do not work yet"
                )
            return archive.read(names[0])
    except (OSError, zipfile.BadZipFile) as error:
        raise trouble(f"settings.file: cannot read the image: {error}") from None


def look_into(content):
    """Return for which processor the programs in this tar file are, and its enigma.info."""
    opener = next((opener for start, opener in OPENERS.items() if content.startswith(start)), None)
    file = opener(io.BytesIO(content)) if opener else io.BytesIO(content)
    found, info = None, ""
    try:
        with tarfile.open(fileobj=file, mode="r|") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                if member.name.lstrip("./") == "usr/lib/enigma.info":
                    info = archive.extractfile(member).read().decode(errors="replace")
                elif found is None and member.size > 20:
                    header = archive.extractfile(member).read(20)
                    if header.startswith(b"\x7fELF"):
                        order = "little" if header[5] == 1 else "big"
                        found = int.from_bytes(header[18:20], order)
    except (tarfile.TarError, OSError, EOFError, lzma.LZMAError) as error:
        raise trouble(f"settings.file: is not an image that can be read: {error}") from None
    return found, info


def png(width, height, colours):
    """Return a PNG of rows with red, green and blue for every pixel."""

    def part(name, data):
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    row = width * 3
    # Every row starts with how it is packed: 0 is not at all.
    rows = b"".join(b"\0" + colours[at : at + row] for at in range(0, row * height, row))
    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            part(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)),
            part(b"IDAT", zlib.compress(rows, 1)),
            part(b"IEND", b""),
        )
    )


class ImagePlace(PcPlace):
    crash_folders = ("/home/root/logs", "/home/root", "/media/hdd", "/tmp")
    limit = (f"{INSIDE}/limit",)
    settings = {
        "file": str,  # the image: a zip file for a usb stick, or its rootfs.tar.*
        "name": str,  # what the names of images and containers start with
        "cpus": int,  # how many processors a test may use
        "variant": str,  # whose image: openatv, openpli or another name it gives itself
        "enigma2": bool,  # false: only the files, the shell and the packages
        **OwnPlugin.settings,
    }

    def __init__(self, device):
        super().__init__(device)
        self.name = device.settings.get("name", "dvb-testfarm-image")
        self.enigma2 = device.settings.get("enigma2", True)
        self.variant = device.settings.get("variant")
        self._digest = None
        self._found = {}  # what the image says about itself; the same for every test

    # Choosing

    def properties(self):
        inside = ("enigma2.python", "enigma2.restart", TUNER) if self.enigma2 else ()
        variant = {"enigma2.variant": self.variant} if self.enigma2 and self.variant else {}
        offered = dict.fromkeys((*inside, "files", "opkg"), True)
        return {**variant, **offered, **self.own.properties()}

    def has(self, need):
        if need.name in self.own.commits and need.sign == "=":
            return bool(REVISION.fullmatch(need.value))
        if need.name == COMMIT and need.sign == "=":
            known = self.enigma2 and (self.variant or "openatv") in REPOSITORIES
            return known and bool(REVISION.fullmatch(need.value))
        return Place.has(self, need)

    def why_not(self, need):
        if not self.enigma2 and need.name.partition(".")[0] in ("enigma2", TUNER):
            return "devices.yaml says `enigma2: false`"
        return ABSENT.get(need.name.partition(".")[0], "")

    def identity(self):
        with Path(self.device.settings["file"]).expanduser().open("rb") as file:
            return f"{super().identity()} {hashlib.file_digest(file, 'sha256').hexdigest()}"

    # Before the test

    def prepare(self, needs, test):
        if self.device.settings.get("cpus", 1) < 1:
            raise trouble("settings.cpus: must be 1 or more")
        self._forget()  # an earlier test may have stopped before it had a container
        wanted = {need.value for need in needs.must if need.name == COMMIT and need.sign == "="}
        if len(wanted) > 1:
            raise trouble(f"the test asks for more than one commit: {', '.join(sorted(wanted))}")
        revision = wanted.pop() if wanted else None
        files = self._own_plugin(needs)
        if not self.enigma2:
            # `docker cp` wants a tar file, and an empty file in it says enough.
            sign = io.BytesIO()
            with tarfile.open(fileobj=sign, mode="w") as archive:
                archive.addfile(tarfile.TarInfo("without-enigma2"))
            self._start(self._image(None), [*files, (INSIDE, sign.getvalue())], test)
            return
        if any(need.name == TUNER for need in needs.must):
            self.plugin_commits[TUNER], content = self._plugin(TUNER, None, None)
            files.append(("/", content))
        self._start(self._image(revision), files, test)
        self._check_variant(revision)
        self.version = self._read_version() if revision else {}
        if paths := self.version.get("needs_build"):
            raise trouble(
                f"commit {self.version['commit']} cannot be tested in an image, because it"
                f" changes files that need a new build: {short_list(paths)}"
            )

    def _check_variant(self, revision):
        """The files of a commit of one project must not end up in the image of another."""
        wanted = self.variant or ("openatv" if revision else None)
        if wanted and (found := self._ask().get("distro")) != wanted:
            says = "settings.variant" if self.variant else "without settings.variant this"
            raise trouble(f"{says} is {wanted}, but the image says that it is {found}")

    def _plugin(self, name, folder, revision):
        """Return the version of the pretended tuner, and a tar file with it."""
        if name not in self._plugins:
            files = docker(
                "build",
                "--quiet",
                f"--target={name}",
                "--output=-",
                f"--build-context=pc={pc.recipe()}",
                str(recipe()),
                limit=BUILD_LIMIT,
            )
            with tarfile.open(fileobj=io.BytesIO(files)) as archive:
                commit = archive.extractfile(f"{INSIDE}/{name}/commit".lstrip("/")).read()
            self._plugins[name] = commit.decode().strip(), files
        return self._plugins[name]

    def _image(self, revision):
        """Return the docker image of this file, made ready. Make it when it is not there."""
        base = self._base()
        content = hashlib.sha256()
        for path in sorted(
            [*filter(Path.is_file, recipe().iterdir())]
            + [pc.recipe() / name for name in ("ask.py", "changes.py", "probe.py", "settings")]
        ):
            content.update(f"{path.name}\0".encode() + path.read_bytes() + b"\0")
        image = f"{self.name}:{base.rpartition(':')[2]}-{content.hexdigest()[:12]}"
        target = "commit" if revision else "image"
        if not self.enigma2:
            image, target = f"{image}-files", "files-only"
        if revision:
            image += "-" + revision.replace("^", ".1").replace("~", ".")
        if image in self._failed:
            raise trouble(self._failed[image])
        if not docker("images", "--quiet", image):
            mesa = self.enigma2 and self._gles(base) == b"1"
            if mesa:
                self.say("this enigma2 draws with OpenGL ES; fetching Mesa for that")
            repository = REPOSITORIES[self.variant or "openatv"] if revision else None
            try:
                docker(
                    "build",
                    "--quiet",
                    f"--target={target}",
                    f"--platform={PLATFORM}",
                    f"--build-context=pc={pc.recipe()}",
                    f"--build-arg=BASE={base}",
                    *(["--build-arg=GLES=mesa"] if mesa else []),
                    *(
                        [f"--build-arg=REVISION={revision}", f"--build-arg=REPOSITORY={repository}"]
                        if revision
                        else []
                    ),
                    f"--tag={image}",
                    str(recipe()),
                    limit=BUILD_LIMIT,
                )
            except NoResult as error:
                self._failed[image] = error.detail
                raise
        return image

    def _base(self):
        """Return the docker image with only the files of the receiver."""
        if "file" not in self.device.settings:
            raise trouble("settings.file: is missing; it names the image to run")
        path = Path(self.device.settings["file"]).expanduser()
        if self._digest is None:
            try:
                with path.open("rb") as file:
                    self._digest = hashlib.file_digest(file, "sha256").hexdigest()
            except OSError as error:
                raise trouble(f"settings.file: cannot read the image: {error}") from None
        base = f"{self.name}-base:{self._digest[:12]}"
        if base in self._failed:
            raise trouble(self._failed[base])
        # An earlier version of this file did not add the label.
        if not docker("images", "--quiet", base) or not self._gles(base):
            try:
                self._import(path, base)
            except NoResult as error:
                self._failed[base] = error.detail
                raise
        return base

    def _gles(self, base):
        """Return b"1" when the enigma2 in it draws with OpenGL ES, and else b"0"."""
        label = f'{{{{index .Config.Labels "{GLES}"}}}}'
        return docker("image", "inspect", f"--format={label}", base).strip()

    def _import(self, path, base):
        content = root_file_system(path)
        found, info = look_into(content)
        if found != ARM:
            name = MACHINES.get(found, "an unknown processor")
            raise trouble(f"{path.name} is for {name}; only 32-bit ARM works for now")
        gles = re.search(r"^e2egl=['\"]?True", info, re.MULTILINE)
        docker(
            "import",
            f"--platform={PLATFORM}",
            f"--change=LABEL {GLES}={1 if gles else 0}",
            "-",
            base,
            input=content,
            limit=BUILD_LIMIT,
        )

    def _start(self, image, files, test):
        try:
            super()._start(image, files, test)
        except NoResult as error:
            if "exec format error" not in error.detail.lower():
                raise
            raise trouble(
                f"Docker on this computer cannot run programs for {PLATFORM}; see docs/images.md"
            ) from None

    def _read_version(self):
        return json.loads(self.read(f"{INSIDE}/version/version.json"))

    def _ask(self):
        """Return what the image says about itself."""
        if not self._found:
            answer = self.run(["/bin/sh", "-c", ASK])
            if "\nshell=" not in answer.stdout:
                raise trouble(f"the shell of the image does not work: {answer.stderr.strip()}")
            pairs = (line.partition("=")[::2] for line in answer.stdout.splitlines())
            values = ((name, value.strip().strip("'\"").strip()) for name, value in pairs)
            self._found = {name: value for name, value in values if value}
        return self._found

    def versions(self):
        found = self._ask()
        # The version of the package ends in the commit: 8.0.1+git1+0123abc+0123abcdef-r1.
        commit = re.search(r"\+([0-9a-f]{7,40})(-r[\d.]+)?$", found.get("enigma2", ""))
        build = found.get("imagebuild") or found.get("compiledate")
        parts = (found.get("distro"), found.get("imageversion"), build, found.get("model"))
        return {
            "version": found.get("imageversion"),
            "commit": self.version.get("commit") or (commit and commit[1]),
            "image": " ".join(part or "?" for part in parts),
            "python": found.get("python"),
            "shell": found.get("shell"),
            **{f"{name}.commit": commit for name, commit in self.plugin_commits.items()},
            **self._own_commit(),
        }

    # After the test

    def logs(self):
        return super().logs() if self.enigma2 else {"version": self._describe()}

    def _describe(self):
        versions = self.versions()
        lines = [f"{name}: {value}" for name, value in versions.items()]
        lines += [
            f"enigma2 in the image: {self._found.get('enigma2', '?')}",
            "not tested: the kernel, the drivers and the hardware of the receiver",
        ]
        lines += self.own_plugin.about if self.own_plugin else ()
        if self.enigma2:
            left_out = self.run(["ls", f"{INSIDE}/left-out"]).stdout.split()
            lines += [f"left out, needs a chip: {name}" for name in left_out]
        else:
            lines.append("not tested either: enigma2, which was not started")
        if self.version:
            skipped = json.loads(self.read(f"{INSIDE}/version/skipped.json"))
            placed = [path for path in self.version["python"] if path not in skipped]
            for title, paths in (
                ("files as in that commit; all others are those of the image", placed),
                ("not in this image, so not placed", skipped),
                ("changed by the commit, but left out", self.version["left_out"]),
            ):
                lines += [f"{title}: {len(paths)}", *(f"  {path}" for path in paths)]
        return "\n".join(lines) + "\n"

    # For the test

    def restart(self, timeout=RESTART_LIMIT):
        super().restart(timeout)

    def start_enigma2(self):
        """Start enigma2 again. `python` waits until it is ready."""
        self.run(["rm", "-f", f"{INSIDE}/ended", f"{INSIDE}/socket"])
        docker("exec", "--detach", self.container, "/bin/sh", f"{INSIDE}/enigma2.sh")

    def picture(self):
        """Return the display as a PNG. Where there would be video it is black."""
        done = self._exec([f"{INSIDE}/picture"], 30)
        size, _, colours = done.stdout.partition(b"\n")
        if done.returncode:
            raise trouble(f"no picture: {last_lines(done.stderr)}")
        width, height = map(int, size.split())
        return png(width, height, colours)

    def files(self):
        """Return {path: what it is}, for every file in the container.

        Two of these show what an action changed, such as installing and removing
        a package. It holds the rights, the owner and the content, not the time.
        """
        process = subprocess.Popen(
            ["docker", "export", self.container],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        found = {}
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for member in archive:
                    what = f"{member.type.decode()} {member.mode:o} {member.uid}:{member.gid}"
                    if member.isfile():
                        content = archive.extractfile(member)
                        what += f" {hashlib.file_digest(content, 'sha256').hexdigest()}"
                    found[f"/{member.name}"] = f"{what} {member.linkname}".strip()
            code = process.wait(EXPORT_LIMIT)
        except (tarfile.TarError, subprocess.TimeoutExpired) as error:
            raise trouble(f"docker export failed: {error}") from None
        finally:
            process.stdout.close()
            with contextlib.suppress(OSError):
                process.kill()
            process.wait()
        if code:
            raise trouble(f"docker export failed with exit code {code}")
        return {path: what for path, what in found.items() if not path.startswith(INSIDE)}
