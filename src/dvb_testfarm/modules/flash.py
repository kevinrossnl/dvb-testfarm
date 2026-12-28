# SPDX-License-Identifier: GPL-2.0-or-later
"""Writing an image to a receiver. docs/flash.md explains it.

There are two parts:

- `FlashPlace`, a place without a receiver. It runs ofgwrite, the program that
  receivers use for this, on disks that only pretend.
- `reasons_against`, everything that must be in order before an image may be
  written to a real receiver.

Nothing here can write to a real receiver. That comes when there is a tested way
to get a receiver back from a distance.
"""

import datetime
import hashlib
import json
import re
import subprocess
import sysconfig
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..needs import Impact
from ..outcome import NoResult, Reason
from ..output import whole
from ..places.base import Place, Result
from ..places.pc import BUILD_LIMIT, DOCKER_LIMIT, LABEL, call, docker, last_lines, remove, trouble
from ..wait import wait_until

ACTION = "flash"
COMMIT = "ofgwrite.commit"
DEFAULT_COMMIT = "76eefe77b55bc6b34a98550431a49093825074ab"
REVISION = re.compile(r"[0-9a-f]{7,40}(\^|~[0-9]{1,4})?")
INSIDE = "/opt/dvb-testfarm"
START_LIMIT = 60
FLASH_LIMIT = 90


class FlashRefused(Exception):
    """This image must not be written there; the message says why."""


# Which slot


def slot_number(slot):
    """Return the slot if an image may be written to it, or raise FlashRefused.

    Slot 0 is the image that a receiver falls back on. For ofgwrite `-m0` even
    means: do not look at slots at all. Nothing is guessed: a text that could be
    a number is refused as well.
    """
    if isinstance(slot, bool) or not isinstance(slot, int):
        raise FlashRefused(f"the slot must be a whole number, 1 or higher, not {slot!r}")
    if slot == 0:
        raise FlashRefused("slot 0 is the way back when something goes wrong; it is never written")
    if slot < 0:
        raise FlashRefused(f"there is no slot {slot}")
    return slot


# Before an image goes to a real receiver

# What each file in the folder with STARTUP files stands for, apart from STARTUP_1, _2 ...
STARTUP = "STARTUP"
WAYS_BACK = ("STARTUP_RECOVERY", "STARTUP_FLASH", "STARTUP_0")


def slot_of_file(name):
    """Return the number in STARTUP_2 or STARTUP_LINUX_2_BOXMODE_1; None without one."""
    match = re.fullmatch(r"STARTUP(?:_[A-Z]+)*_([0-9]+)(?:_BOXMODE_[0-9]+)?", name)
    return int(match[1]) if match else None


def target(line):
    """Return where a line from a STARTUP file starts from: (root, folder), and the kernel."""
    # Between quotes on some receivers. `userdataroot=` is something else than `root=`.
    words = dict(word.partition("=")[::2] for word in re.split(r"[\s'\"]+", line) if "=" in word)
    return (words.get("root"), words.get("rootsubdir")), words.get("kernel")


@dataclass(frozen=True)
class Image:
    model: str  # the model that this image was made for
    digest: str  # sha256 of the file, so that an approval is for this file only


@dataclass(frozen=True)
class Approval:
    """What a person agreed to: this image, in this slot, of this device, on this day."""

    device: str
    slot: int
    digest: str
    day: datetime.date


@dataclass(frozen=True)
class WayBack:
    """How this device was brought back after an image that did not start, and when."""

    device: str
    how: str
    practised: datetime.date


@dataclass
class Plan:
    """One image for one slot of one real receiver."""

    device: object  # from devices.yaml
    slot: int
    image: Image
    startup: dict  # the STARTUP files of the receiver, {name: text}
    running: tuple  # (root, rootsubdir) from /proc/cmdline
    today: datetime.date
    approval: Approval | None = None
    way_back: WayBack | None = None
    used: set = field(default_factory=set)  # the approvals that were used before


def reasons_against(plan):
    """Return every reason not to write this image, as a list. Empty means: allowed."""
    try:
        slot = slot_number(plan.slot)
    except FlashRefused as error:
        return [str(error)]
    return [
        *_device_reasons(plan),
        *_slot_reasons(plan, slot),
        *_approval_reasons(plan, slot),
        *_way_back_reasons(plan),
    ]


def _device_reasons(plan):
    device = plan.device
    if device.role != "free":
        yield f"{device.name} is not marked as a free test device"
    if device.impact < Impact.DISRUPTIVE:
        yield f"{device.name} does not allow disruptive tests"
    if ACTION in device.forbidden:
        yield f"{device.name} forbids {ACTION}"
    if device.model is None or plan.image.model != device.model:
        yield f"the image is for {plan.image.model}, and {device.name} is {device.model}"


def _slot_reasons(plan, slot):
    lines = [text for name, text in plan.startup.items() if slot_of_file(name) == slot]
    wanted = {target(line) for line in lines}
    if not wanted or any(place[0] is None for place, _ in wanted):
        yield f"the receiver does not say where slot {slot} is"
        return
    if STARTUP not in plan.startup:
        yield f"there is no {STARTUP}, so it is not known what starts by default"
    keep = {name: plan.startup[name] for name in (STARTUP, *WAYS_BACK) if name in plan.startup}
    for name, text in keep.items():
        place, kernel = target(text)
        if place[0] is None:
            # Such as a recovery menu, that has no system of its own on this disk.
            if name == STARTUP:
                yield f"{STARTUP} does not say what starts by default"
            continue
        if any(place == other for other, _ in wanted):
            yield f"slot {slot} is what {name} starts"
        elif kernel and any(kernel == other for _, other in wanted):
            yield f"slot {slot} has the same kernel as {name}"
    if plan.running[0] is None:
        yield "it is not known what runs now"
    elif any(place == tuple(plan.running) for place, _ in wanted):
        yield f"slot {slot} is running now"


def _approval_reasons(plan, slot):
    given = plan.approval
    if given is None:
        yield "nobody approved this"
        return
    for name, wanted in (
        ("device", plan.device.name),
        ("slot", slot),
        ("digest", plan.image.digest),
        ("day", plan.today),
    ):
        if getattr(given, name) != wanted:
            what = "image" if name == "digest" else name
            yield f"the approval is for another {what}"
    if given in plan.used:
        yield "the approval was used already; every time needs a new one"


def _way_back_reasons(plan):
    way = plan.way_back
    if way is None:
        yield "it was never practised how to get this device back"
    elif way.device != plan.device.name:
        yield "the way back was practised on another device"
    elif not way.how.strip():
        yield "it is not written down how to get this device back"
    elif way.practised > plan.today:
        yield "the way back was not practised yet"


def check_real_flash(plan):
    """Raise FlashRefused with all reasons, or take the approval, so that it works only once."""
    if reasons := reasons_against(plan):
        raise FlashRefused("; ".join(reasons))
    plan.used.add(plan.approval)


# Disks that only pretend


@dataclass(frozen=True)
class Disk:
    """A disk with a GPT. The names of the partitions are those in the table."""

    name: str  # such as mmcblk0, for the memory in a receiver, or sda, for a usb disk
    partitions: tuple
    folders: dict = field(default_factory=dict)  # {partition: folders with a system in it}

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9]*", self.name):
            raise ValueError(f"not the name of a disk: {self.name!r}")


@dataclass(frozen=True)
class Flashed:
    """What ofgwrite did.

    written     {name of a partition: "kernel", "system" or what else}; whatever is
                not in it still has every byte it had
    calls       what it asked the system, such as "mount /dev/sda2 /oldroot_remount/ ext4"
    """

    code: int
    output: str
    calls: list
    restarted: bool
    written: dict

    def device(self, what):
        """Return the device that ofgwrite chose for `kernel` or `rootfs`; None without one."""
        found = re.findall(rf"^Using (\S+) as {what} device$", self.output, re.MULTILINE)
        return found[-1] if found else None


def flash_arguments(slot, running, folder, write):
    """Return the command line of the kernel, and the arguments for ofgwrite."""
    if write or slot is not None:
        slot = slot_number(slot)
    cmdline = f"root={running} rootwait rw"
    if folder:
        cmdline += f" rootsubdir={folder}"
    arguments = ["-k", "-r"]
    if slot is not None:
        arguments.append(f"-m{slot}")
    if not write:
        arguments.append("-n")
    return cmdline, arguments


def recipe():
    """Return the folder with the Dockerfile: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / "docker/flash"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/docker/flash"


def image_name(name, revision):
    content = hashlib.sha256(revision.encode())
    for path in sorted(filter(Path.is_file, recipe().iterdir())):
        content.update(f"{path.name}\0".encode() + path.read_bytes() + b"\0")
    return f"{name}:{re.match('[0-9a-f]+', revision)[0][:12]}-{content.hexdigest()[:12]}"


# Together these leave nothing that ofgwrite could damage. docs/flash.md says why.
CLOSED = (
    "--network=none",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--read-only",
    "--user=65534:65534",
    "--tmpfs=/pretend:rw,nosuid,nodev,noexec,size=256m,mode=0700,uid=65534,gid=65534",
    "--pids-limit=64",
    "--memory=512m",
)


def openings(host):
    """Return in what way a container is more open than it must be, from `docker inspect`."""
    found = [
        name
        for name in ("Privileged", "Devices", "DeviceRequests", "DeviceCgroupRules")
        + ("CapAdd", "Binds", "Mounts", "VolumesFrom")
        if host.get(name)
    ]
    wanted = {
        "CapDrop": ["ALL"],
        "NetworkMode": "none",
        "ReadonlyRootfs": True,
        "SecurityOpt": ["no-new-privileges"],
    }
    found += [name for name, value in wanted.items() if host.get(name) != value]
    found += [
        name for name in ("PidMode", "IpcMode", "UTSMode", "UsernsMode") if host.get(name) == "host"
    ]
    return found


class FlashPlace(Place):
    """ofgwrite in a container, with disks that are ordinary files. No receiver at all."""

    receiver = False
    settings = {"name": str}  # what the names of images and containers start with

    def __init__(self, device):
        super().__init__(device)
        self.name = device.settings.get("name", "dvb-testfarm-flash")
        self.run_id = uuid.uuid4().hex
        self._used = False
        self._failed = {}  # why a build failed, by image
        self._last = ""
        self._forget()

    def _forget(self):
        self.container = self._process = self._output = self._commit = None

    # Choosing

    def properties(self):
        return {"flash.pretend": True, COMMIT: DEFAULT_COMMIT}

    def has(self, need):
        if need.name == COMMIT and need.sign == "=":
            return bool(REVISION.fullmatch(need.value))
        return super().has(need)

    # Before the test

    def prepare(self, needs, test):
        wanted = {need.value for need in needs.must if need.name == COMMIT and need.sign == "="}
        if len(wanted) > 1:
            raise trouble(f"the test asks for more than one commit: {', '.join(sorted(wanted))}")
        self._last = ""
        image = self._image(wanted.pop() if wanted else DEFAULT_COMMIT)
        # The name comes first, so that `release` can remove it whatever happens.
        self.container = f"{self.name}-{uuid.uuid4().hex[:12]}"
        self._used = True
        docker(
            "create",
            f"--name={self.container}",
            f"--label={LABEL}={self.run_id}",
            f"--label=dvb-testfarm.test={test}",
            "--rm",
            "--init",
            "--interactive",
            *CLOSED,
            image,
        )
        host = json.loads(docker("inspect", "--format={{json .HostConfig}}", self.container))
        if found := openings(host):
            raise trouble(f"the container is not closed: {', '.join(found)}; nothing was started")
        # It ends when its input closes, also when this process is killed. `--rm` removes it.
        self._output = tempfile.TemporaryFile()
        self._process = subprocess.Popen(
            ["docker", "start", "--attach", "--interactive", self.container],
            stdin=subprocess.PIPE,
            stdout=self._output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            wait_until(
                lambda: b"ready" in self._printed() or self._process.poll() is not None,
                START_LIMIT,
                "the container",
                interval=0.1,
            )
        except TimeoutError as error:
            raise trouble(str(error), repeat=True) from None
        if self._process.poll() is not None:
            raise trouble(f"the container stopped: {last_lines(self._printed())}")
        self._commit = self.read(f"{INSIDE}/commit").decode().strip()

    def _image(self, revision):
        image = image_name(self.name, revision)
        if image in self._failed:
            raise trouble(self._failed[image])
        if not docker("images", "--quiet", image):
            self.say(f"building ofgwrite {revision}; this is needed only once")
            command = ["build", "--quiet", f"--build-arg=REVISION={revision}", f"--tag={image}"]
            try:
                docker(*command, str(recipe()), limit=BUILD_LIMIT)
            except NoResult as error:
                self._failed[image] = error.detail
                raise
        return image

    def _printed(self):
        return whole(self._output)

    def health(self):
        return [] if self._process.poll() is None else ["the container stopped"]

    def versions(self):
        return {COMMIT: self._commit}  # `commit` is that of enigma2, and there is none here

    # A container is used once, so there is no state to keep.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    def logs(self):
        return {"ofgwrite": self._last} if self._last else {}

    def release(self):
        container, process, output = self.container, self._process, self._output
        if container is None:
            return
        try:
            remove(container)
        finally:
            if process:
                process.stdin.close()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
            if output:
                output.close()
        self._forget()

    def close(self):
        # Normally there are none. A second Ctrl-C can stop `release` halfway.
        if not self._used:
            return
        mine = f"--filter=label={LABEL}={self.run_id}"
        for container in docker("ps", "--all", "--quiet", mine).decode().split():
            remove(container)

    # For the test

    def _exec(self, command, timeout, input=None):
        if self._process is None or self._process.poll() is not None:
            raise NoResult(Reason.CONNECTION, "the container is gone")
        inside = ["timeout", "--signal=KILL", f"{timeout + 1:g}", *command]
        given = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
        try:
            return call(
                "exec", "--interactive", self.container, *inside, limit=timeout + 5, **given
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"{command[0]} took more than {timeout:g} s") from None

    def run(self, command, timeout=30):
        done = self._exec([str(word) for word in command], timeout)
        return Result(
            done.returncode,
            done.stdout.decode(errors="replace"),
            done.stderr.decode(errors="replace"),
        )

    def read(self, path):
        done = self._exec(["cat", "--", str(path)], DOCKER_LIMIT)
        if done.returncode:
            raise FileNotFoundError(done.stderr.decode(errors="replace").strip())
        return done.stdout

    def flash(self, *disks, slot=None, running="/dev/mmcblk0p3", folder="", write=True):
        """Let ofgwrite write a small image to these disks, and return what it did.

        slot        the slot to write; None only without `write`, for the slot that runs
        running     the partition that the receiver runs from
        folder      the folder on it, for receivers with more than one system on a partition
        write       False: only let ofgwrite look for the partitions

        The disks are new every time. The system that runs cannot be written: ofgwrite
        would stop enigma2, leave the running system and restart, and none of that is here.
        """
        cmdline, arguments = flash_arguments(slot, running, folder, write)
        task = {
            "disks": [
                {"name": disk.name, "partitions": list(disk.partitions), "folders": disk.folders}
                for disk in disks
            ],
            "cmdline": cmdline,
            "arguments": arguments,
            "model": self.device.model or "pretended",
        }
        command = ["python3", "-I", f"{INSIDE}/flash.py"]
        done = self._exec(command, FLASH_LIMIT, input=json.dumps(task).encode())
        if done.returncode:
            raise trouble(f"cannot run ofgwrite: {last_lines(done.stderr)}")
        flashed = Flashed(**json.loads(done.stdout))
        self._last += f"$ ofgwrite {' '.join(arguments)}\n{flashed.output}\n"
        self._last += "".join(f"asked the system: {line}\n" for line in flashed.calls)
        self._last += f"written: {flashed.written or 'nothing'}\n\n"
        return flashed
