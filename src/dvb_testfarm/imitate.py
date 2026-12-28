# SPDX-License-Identifier: GPL-2.0-or-later
"""An experiment: enigma2 on the pc that takes itself for another model.

It changes what enigma2 reads about its model, and it adds the storage with the
files that choose an image. Nothing else: no drivers, no /proc of the receiver,
no other processor. docs/compat.md says what that is good for, and what not.
"""

import hashlib
import io
import tarfile

from .compat.models import read_models
from .compat.test_device import SAME_IN_INFO
from .places.pc import INSIDE, PcPlace, docker, recipe, trouble

INFO = "/usr/lib/enigma.info"
IN_INFO = {
    **SAME_IN_INFO,
    "architecture": "architecture",
    "brand.shown": "displaybrand",
    "name.shown": "displaymodel",
    "drivers.date": "driversdate",
}

DOCKERFILE = f"""\
FROM {{base}}
COPY storage {INSIDE}/storage
COPY enigma.info {INFO}
COPY --chmod=755 mount umount /usr/bin/
COPY imitate.sh {INSIDE}/
CMD ["bash", "{INSIDE}/imitate.sh"]
"""
# Docker makes /dev when the container starts, so the storage goes there after that.
START = f"""\
test -z "{{root}}" || cp -r {INSIDE}/storage /dev/{{root}}
exec bash {INSIDE}/start.sh
"""
# A container may not mount anything. These copy a folder and empty it again, so
# what enigma2 writes on a "mounted" storage is lost.
MOUNT = """\
#!/bin/sh
test $# -gt 1 || exec cat /proc/mounts
while [ $# -gt 2 ]; do shift; done
test -d "$1" && test -d "$2" || { echo "mount: $1: no such storage" >&2; exit 32; }
cp -r "$1"/. "$2" && echo "$2" >>/tmp/mounted
"""
UMOUNT = """\
#!/bin/sh
while [ $# -gt 1 ]; do shift; done
grep -qxF "$1" /tmp/mounted 2>/dev/null || { echo "umount: $1: not mounted" >&2; exit 32; }
grep -vxF "$1" /tmp/mounted >/tmp/mounted.new
mv /tmp/mounted.new /tmp/mounted
find "$1" -mindepth 1 -delete
"""
IMAGE_IN_SLOT = "distro='example'\ndisplaydistro='Example'\nimgversion='1.0'\n"


def description(model, base):
    """Return the text of enigma.info: that of the pc, with the facts of the model."""
    values = dict(line.split("=", 1) for line in base.splitlines() if "=" in line)
    values.pop("checksum", None)
    values["machinebuild"] = repr(model.name)
    for fact, name in IN_INFO.items():
        # What is unknown must not look like that of the pc.
        values[name] = repr(model.facts.get(fact, ""))
    values["platform"] = values["model"]  # the same for these models
    values["kexecmb"] = str(model.facts.get("multiboot") == "kexec")
    text = "".join(f"{name}={value}\n" for name, value in values.items())
    return text + f"checksum={hashlib.md5(text.encode()).hexdigest()}\n"


def files_of(model, base_info):
    """Return the files to add, as texts by name."""
    storage = dict(model.start_files)
    for name in model.start_files:
        number = name.removeprefix("STARTUP_")
        if number == "1":  # one slot has an image, the others are empty
            storage["linuxrootfs1/usr/lib/enigma.info"] = IMAGE_IN_SLOT
        elif number.isdigit():
            storage[f"linuxrootfs{number}/.empty"] = ""
    root = model.facts.get("storage.root", "") if storage else ""
    return {
        "enigma.info": description(model, base_info),
        "mount": MOUNT,
        "umount": UMOUNT,
        "imitate.sh": START.format(root=root),
        "storage/.dvb-testfarm": "",  # so that the folder is always there
        **{f"storage/{name}": text for name, text in storage.items()},
    }


def pack(files):
    """Return a tar file. The same files give the same bytes."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w") as archive:
        for name, text in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size = len(text.encode())
            archive.addfile(member, io.BytesIO(text.encode()))
    return result.getvalue()


class ImitationPlace(PcPlace):
    """The pc, with the name and the start files of another model."""

    settings = {**PcPlace.settings, "imitates": str}

    @property
    def _name(self):
        return self.device.settings.get("imitates")

    def properties(self):
        # Not `model`: a test that needs the real one must not come here.
        return {**super().properties(), "imitates": self._name}

    def prepare(self, needs, test):
        if self.device.model:
            raise trouble("an imitation is not a real model; use settings.imitates, not `model`")
        if self._name not in read_models():
            raise trouble(f"settings.imitates: known are {', '.join(read_models())}")
        super().prepare(needs, test)

    def _image(self, commit):
        """Return an image on top of the one of the pc. Making it takes a second."""
        base = super()._image(commit)
        files = files_of(
            read_models()[self._name], (recipe() / "enigma.info").read_text(encoding="utf-8")
        )
        context = pack({**files, "Dockerfile": DOCKERFILE.format(base=base)})
        self._info = files["enigma.info"]
        image = f"{self.name}:imitates-{self._name}-{hashlib.sha256(context).hexdigest()[:12]}"
        if not docker("images", "--quiet", image):
            docker("build", "--quiet", f"--tag={image}", "-", input=context)
        return image

    def health(self):
        problems = super().health()
        if not problems and self.read(INFO).decode() != self._info:
            problems.append(f"enigma2 does not get the description of {self._name}")
        return problems

    def versions(self):
        return {**super().versions(), "image": f"imitates {self._name}"}
