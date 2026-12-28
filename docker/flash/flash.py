# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs ofgwrite in this container, on disks that are ordinary files.

    flash.py wait       check the container, say "ready", stay until the input ends
    flash.py            read what to do as JSON, do it, answer in JSON

Nothing runs before `dangers` finds nothing. That function does not look at what
we asked Docker for, but at what this process can really reach.
"""

import io
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import uuid
import zlib
from pathlib import Path

PRETEND = Path("/pretend")
PROGRAM = Path(__file__).resolve().parent / "ofgwrite_bin"
LIBRARY = PROGRAM.with_name("pretend.so")
SECTOR = 512
FIRST = 2048  # the sector at which the first partition starts
KERNEL_SIZE, OTHER_SIZE = 1 << 20, 4 << 20
LIMIT = 60

NEW_KERNEL = b"the new kernel\n" * 5000
NEW_FILES = {"etc/image-version": b"version=new\n", "usr/bin/enigma2": b"the new enigma2\n" * 500}
OLD_FILES = {"etc/image-version": b"version=old\n", "etc/only-in-the-old-one": b"old\n"}

# What Docker itself puts in a container, apart from the root, /dev, /proc and /sys.
OF_DOCKER = {"/etc/resolv.conf", "/etc/hostname", "/etc/hosts"}
OF_DOCKER |= {"/sbin/docker-init", "/usr/sbin/docker-init"}  # /sbin can be a link
OF_THE_KERNEL = {"proc", "sysfs", "tmpfs", "devpts", "mqueue", "cgroup2", "cgroup"}


# Is this a place where a program that writes to disks can do no harm?


def dangers(status, mounts, devices, user):
    """Return why ofgwrite must not run here, as a list. Empty means that it may.

    status      the text of /proc/self/status
    mounts      the text of /proc/self/mountinfo
    devices     the paths of all block devices that can be seen
    user        the number of the user
    """
    found = []
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        # Without rights no mount, no restart, no other kernel and no new device.
        if int(fields.get(name, "1").strip(), 16):
            found.append(f"this process has rights: {name}")
    if fields.get("NoNewPrivs", "").strip() != "1":
        found.append("this process can get more rights")
    if fields.get("Seccomp", "").strip() != "2":
        found.append("system calls are not filtered")
    if user == 0:
        found.append("this process runs as root")
    found += [f"there is a disk: {path}" for path in devices]
    for line in mounts.splitlines():
        before, _, after = line.partition(" - ")
        folder, options = before.split()[4:6]
        kind = after.split()[0]
        if folder == "/":
            if "ro" not in options.split(","):
                found.append("the container itself can be written to")
        elif kind not in OF_THE_KERNEL and folder not in OF_DOCKER:
            found.append(f"a folder from outside is mounted: {folder}")
    return found


def block_devices(folder="/dev"):
    """Return every block device below a folder. What cannot be looked at is no device for us."""
    found = []
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            try:
                if stat.S_ISBLK(os.stat(path).st_mode):
                    found.append(path)
            except OSError:
                continue
    return found


def check():
    found = dangers(
        Path("/proc/self/status").read_text(),
        Path("/proc/self/mountinfo").read_text(),
        block_devices(),
        os.geteuid(),
    )
    if found:
        sys.exit("ofgwrite does not run here: " + "; ".join(found))


# The disks


def partition_name(disk, number):
    """Return the name that Linux gives to a partition (disk_name in block/partitions/core.c)."""
    return f"{disk}{'p' if disk[-1].isdigit() else ''}{number}"


def size_of(label):
    return KERNEL_SIZE if "kernel" in label else OTHER_SIZE


def partition_table(labels, name="disk"):
    """Return the start of a disk with a GPT, and the size of the whole disk in bytes."""

    def guid(text):
        return uuid.uuid5(uuid.NAMESPACE_OID, text).bytes_le  # the same in every run

    linux = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4").bytes_le
    entries, start = b"", FIRST
    for number, label in enumerate(labels, 1):
        end = start + size_of(label) // SECTOR - 1
        text = label.encode("utf-16-le")
        if len(text) > 72:
            raise ValueError(f"the name of a partition is too long: {label}")
        entries += linux + guid(f"{name} {number}") + struct.pack("<QQQ72s", start, end, 0, text)
        start = end + 1
    entries = entries.ljust(128 * 128, b"\0")
    total = start + 33  # room for the second table, that nobody reads here

    def header(checksum):
        return struct.pack(
            "<8sIIIIQQQQ16sQIII",
            *(b"EFI PART", 0x10000, 92, checksum, 0, 1, total - 1, 34, start - 1),
            *(guid(name), 2, 128, 128, zlib.crc32(entries)),
        )

    first = struct.pack("<446xB3xB3xII48x2s", 0, 0xEE, 1, total - 1, b"\x55\xaa")
    second = header(zlib.crc32(header(0))).ljust(SECTOR, b"\0")
    return first + second + entries, total * SECTOR


def sparse(path, start, size):
    with path.open("wb") as file:
        file.write(start)
        file.truncate(size)


def fill(folder, files):
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def make(task, root=PRETEND):
    """Make the disks and everything that ofgwrite reads about the receiver."""
    for path in root.iterdir():
        shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
    for name in ("dev", "proc/stb/info", "sys", "newroot", "oldroot_remount", "content", "whole"):
        (root / name).mkdir(parents=True)
    (root / "dev/null").symlink_to("/dev/null")

    listed = ["major minor  #blocks  name", ""]
    for disk in task["disks"]:
        name, labels = disk["name"], disk["partitions"]
        table, size = partition_table(labels, name)
        sparse(root / "dev" / name, table, size)
        (root / "whole" / name).touch()
        listed.append(f"   8        0 {size // 1024:10} {name}")
        for number, label in enumerate(labels, 1):
            part = partition_name(name, number)
            sparse(root / "dev" / part, f"old {label} on {part}\n".encode(), size_of(label))
            listed.append(f"   8 {number:8} {size_of(label) // 1024:10} {part}")
            folder = root / "content" / part
            folder.mkdir()
            if "kernel" not in label:
                for old in disk["folders"].get(label, ["."]):
                    fill(folder / old, OLD_FILES)

    fill(
        root / "proc",
        {
            "partitions": ("\n".join(listed) + "\n").encode(),
            "cmdline": (task["cmdline"] + "\n").encode(),
            "mtd": b"dev:    size   erasesize  name\n",
            "mounts": b"/dev/root / ext4 rw 0 0\ntmpfs /newroot tmpfs rw 0 0\n",
            "stb/info/model": (task["model"] + "\n").encode(),
        },
    )
    image = root / "image"
    fill(image, {"kernel_auto.bin": NEW_KERNEL})
    with tarfile.open(image / "rootfs.tar.bz2", "w:bz2") as archive:
        for name, content in NEW_FILES.items():
            member = tarfile.TarInfo(f"./{name}")
            member.size, member.mode = len(content), 0o644
            archive.addfile(member, io.BytesIO(content))
    return image


def files_in(folder):
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def state(root=PRETEND):
    """Return everything on the disks: the bytes of every device, and the files on it."""
    found = {}
    for path in sorted((root / "dev").iterdir()):
        if path.name == "null":
            continue
        content = root / "content" / path.name
        found[path.name] = path.read_bytes(), files_in(content) if content.is_dir() else {}
    return found


def describe(before, after):
    """Return what was written, by name of the disk or partition.

    `kernel` and `system` mean: exactly what is in the image, and nothing else
    differs. Behind `system in` stands the folder.
    """
    written = {}
    for name in sorted(before.keys() | after.keys()):
        if name not in before:
            written[name] = "a new file, where no disk is"
            continue
        if name not in after:
            written[name] = "gone"
            continue
        (old, old_files), (new, new_files) = before[name], after[name]
        said = []
        if new != old:
            exact = new == NEW_KERNEL + old[len(NEW_KERNEL) :]
            said.append("kernel" if exact else "something else than the kernel")
        if new_files != old_files:
            said.append(describe_files(old_files, new_files))
        if said:
            written[name] = " and ".join(said)
    return written


def describe_files(old, new):
    changed = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
    folders = {name.partition("/")[0] for name in changed}
    if new == NEW_FILES:
        return "system"
    if len(folders) == 1:
        (folder,) = folders
        inside = {
            name.partition("/")[2]: content
            for name, content in new.items()
            if name.startswith(f"{folder}/")
        }
        if inside == NEW_FILES:
            return f"system in {folder}"
    return f"something else than the system: {', '.join(sorted(changed))}"


# The program


def run(arguments):
    """Run ofgwrite and return its exit code, what it printed and what it asked the system."""
    calls = PRETEND / "calls"
    calls.unlink(missing_ok=True)
    done = subprocess.run(
        [str(PROGRAM), *arguments],
        env={"PATH": "/usr/bin:/bin", "LD_PRELOAD": str(LIBRARY)},
        cwd=PRETEND,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=LIMIT,
    )
    noted = calls.read_text().splitlines() if calls.exists() else []
    if noted[:1] != ["pretending"]:
        sys.exit("ofgwrite ran without the library that pretends; the container kept it from harm")
    calls_made = [line for line in noted if line != "pretending"]
    return done.returncode, done.stdout.decode(errors="replace"), calls_made


def flash(task):
    image = make(task)
    # First without any work: if the library is not there, we know it before a disk is named.
    run(["--help"])
    before = state()
    code, output, calls = run([*task["arguments"], str(image)])
    return {
        "code": code,
        "output": output,
        "calls": calls,
        "restarted": "reboot" in calls,
        "written": describe(before, state()),
    }


def main(arguments):
    check()
    if arguments == ["wait"]:
        print("ready", flush=True)
        sys.stdin.buffer.read()
        return
    print(json.dumps(flash(json.load(sys.stdin))))


if __name__ == "__main__":
    main(sys.argv[1:])
