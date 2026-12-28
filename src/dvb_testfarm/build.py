# SPDX-License-Identifier: GPL-2.0-or-later
"""Build enigma2 for the pc from any commit, of any variant, and keep the result.

docs/pc.md explains it. A build is a tar file with the installation. It is made
in a container that is used once, so Docker keeps nothing of it. The files are in
a folder of the user, where the oldest ones make room for new ones.
"""

import contextlib
import hashlib
import os
import re
import subprocess
import sysconfig
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from .outcome import NoResult, Reason
from .own_change import short as short_commit
from .places import pc
from .wait import wait_until

GIGABYTE = 10**9
KEPT_GB = 5.0
CCACHE_SIZE = "2G"  # for every variant: what the compiler made of files that did not change
WAIT_LIMIT = 2 * pc.BUILD_LIMIT  # for another run that is building
GIGABYTES_EACH = 2  # of memory, for every processor that compiles
GIGABYTES_LEAST = 4
OUT_OF_MEMORY = "dvb-testfarm: a program was stopped, because the build took too much memory"
# Not in compile.sh: another script means that every build has to be made again.
COMPILE = (
    'bash "$0" "$@"; code=$?;'
    f" ! grep -qs '^oom_kill [1-9]' {pc.MEMORY_EVENTS} || echo '{OUT_OF_MEMORY}' >&2;"
    " exit $code"
)
CAUSE = re.compile(r"error:|fatal:|No package|undefined reference|\*\*\*")


@dataclass(frozen=True)
class Variant:
    default: str  # the commit to build when nobody names one
    drawings: tuple  # the ways of drawing that this source has
    python: str = "python3"  # the Python that has the packages of the recipe
    # Those that work on the pc. The others need the chip of a receiver, and enigma2
    # stops at once without it.
    shown: tuple = ("sdl",)


VARIANTS = {
    # Its `egl` draws in a window on the pc; that of `openvix` needs a receiver.
    "openatv": Variant(
        pc.DEFAULT_BUILD, ("sdl", "framebuffer", "egl"), "python3.13", shown=("sdl", "egl")
    ),
    "openpli": Variant("ed417212d92b0d2c6f46a1fda7f2ee8193d19a55", ("sdl", "framebuffer")),
    "openvix": Variant("036fd16e641deb2c835f59590ebeab95767eec45", ("sdl", "framebuffer", "egl")),
}
DRAWING = "sdl"


def recipes():
    """Return the folder with the recipes: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[2] / "docker/build"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/docker/build"


def store_folder():
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / "dvb-testfarm/builds"


def fingerprint(*parts):
    content = hashlib.sha256()
    for part in parts:
        if isinstance(part, Path):
            part = f"{part.name}\0".encode() + part.read_bytes()
        content.update(part + b"\0")
    return content.hexdigest()[:12]


def memory_for(jobs):
    """Return how many gigabytes a build may take: never all that this computer has."""
    there = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2**30
    return max(GIGABYTES_LEAST, min(GIGABYTES_EACH * jobs, there * 3 // 4))


def short(path):
    """Return a path without the name of the user, for a message that others may read."""
    home = Path.home()
    return f"~/{path.relative_to(home).as_posix()}" if path.is_relative_to(home) else str(path)


def why(log):
    """Return the lines of a log that say why a build failed: the first errors, or the end."""
    lines = log.strip().splitlines()
    return "\n".join([line for line in lines if CAUSE.search(line)][:8] or lines[-8:])


def write_all(pipe, data):
    """Write to a pipe until everything is in it, or nobody reads it any more."""
    with contextlib.suppress(BrokenPipeError):
        while data:
            data = data[os.write(pipe, data) :]


class Store:
    """The folder with builds. The one that was not used for the longest time goes first."""

    def __init__(self, folder, limit):
        self.folder = folder
        self.limit = limit  # in bytes

    def open(self, name):
        """Return the build as an open file, or None. An open file survives a clean-up."""
        path = self.folder / name
        try:
            file = path.open("rb")
        except FileNotFoundError:
            return None
        with contextlib.suppress(FileNotFoundError):
            os.utime(path)
        return file

    @contextlib.contextmanager
    def lock(self):
        """Let one run build at a time. The lock goes away with the process that holds it."""
        import fcntl  # not on Windows, where this place does not work anyway

        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "lock").open("w") as file:

            def free():
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                return True

            try:
                wait_until(free, WAIT_LIMIT, "another build", interval=0.5)
            except TimeoutError as error:
                raise NoResult(Reason.BUSY, str(error)) from None
            yield

    def tidy(self, newest):
        """Remove what is too much; call it with the lock. The newest build always stays."""
        for path in self.folder.glob("*.part"):  # of a run that was killed
            path.unlink()
        files = [(path.stat(), path) for path in self.folder.iterdir() if path.name != "lock"]
        files.sort(key=lambda found: found[0].st_mtime, reverse=True)
        files.sort(key=lambda found: found[1].name != newest)
        total = 0
        for status, path in files:
            total += status.st_size
            if total > self.limit and path.name != newest:
                path.unlink()


class Builds:
    """The builds for one place."""

    def __init__(self, name, settings, run_label, say=lambda text: None):
        self.name = name
        self.variant = settings.get("variant", "openatv")
        self.drawing = settings.get("drawing", DRAWING)
        self.cpus = settings.get("cpus")
        self.kept_gb = settings.get("kept_gb", KEPT_GB)
        self.run_label = run_label
        self.say = say
        self._failed = {}  # why a build failed, by its name; trying again takes minutes

    @property
    def default(self):
        return VARIANTS.get(self.variant, VARIANTS["openatv"]).default

    @property
    def python(self):
        return VARIANTS[self.variant].python

    @property
    def starts(self):
        """Whether enigma2 runs on the pc when it draws like this."""
        return self.variant not in VARIANTS or self.drawing in VARIANTS[self.variant].shown

    @property
    def ordinary(self):
        """Whether docker/pc makes this kind of build as an image, with everything in it."""
        return (self.variant, self.drawing) == ("openatv", DRAWING)

    def properties(self):
        return {"enigma2.variant": self.variant, "enigma2.drawing": self.drawing}

    def check_settings(self):
        if self.variant not in VARIANTS:
            raise pc.trouble(f"settings.variant: must be one of {', '.join(VARIANTS)}")
        if self.drawing not in (known := VARIANTS[self.variant].drawings):
            raise pc.trouble(
                f"settings.drawing: must be one of {', '.join(known)} for {self.variant}"
            )
        if self.kept_gb < 0:
            raise pc.trouble("settings.kept_gb: must be 0 or more")

    # The recipe

    def _dockerfile(self):
        own = (recipes() / self.variant / "Dockerfile").read_bytes()
        if self.variant == "openatv":  # it goes on where docker/pc stops
            return (pc.recipe() / "Dockerfile").read_bytes() + own
        return own

    def docker_build(self, target, *options, more=b"", change=b""):
        """Build a target of the recipe, or of `more` behind it; return what docker answers.

        `change` is a diff to put on top of the commit.
        """
        with tempfile.TemporaryDirectory(prefix="dvb-testfarm-") as folder:
            if change:
                Path(folder, "change.diff").write_bytes(change)
            return pc.docker(
                "build",
                "--quiet",
                f"--target={target}",
                f"--build-context=recipes={recipes()}",
                f"--build-context=change={folder}",
                "--file=-",
                *options,
                str(pc.recipe()),
                input=self._dockerfile() + more,
                limit=pc.BUILD_LIMIT,
            )

    def _image(self, target, content):
        image = f"{self.name}:{self.variant}-{target}-{content}"
        if image in self._failed:
            raise pc.trouble(self._failed[image])
        if not pc.docker("images", "--quiet", image):
            self.say(f"making the {target} for {self.variant}; this takes minutes, but only once")
            try:
                self.docker_build(target, f"--tag={image}")
            except NoResult as error:
                self._failed[image] = error.detail
                raise
        return image

    def runner(self):
        """Return the image in which a build runs."""
        folders = pc.recipe(), recipes() / self.variant
        files = [path for folder in folders for path in sorted(folder.iterdir()) if path.is_file()]
        return self._image("runner", fingerprint(self._dockerfile(), *files))

    # A build

    def _content(self):
        more = recipes() / self.variant / "requirements.txt"
        return fingerprint(
            self._dockerfile(),
            recipes() / "compile.sh",
            pc.recipe() / "requirements.txt",
            *([more] if more.exists() else []),
        )

    def _name(self, commit, content):
        return f"{self.variant}-{self.drawing}-{commit}-{content}.tar.gz"

    def kept(self):
        """Return the commits of the builds that are there, the last used one first."""
        files = store_folder().glob(self._name("[0-9a-f]" * 40, self._content()))
        with contextlib.suppress(FileNotFoundError):  # another run is tidying
            files = sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)
            start = len(f"{self.variant}-{self.drawing}-")
            return [path.name[start : start + 40] for path in files]
        return []

    def get(self, commit, diff=b""):
        """Return the build of a commit, given as a full hash, as an open tar.gz file.

        With a diff on top of it, `commit` ends with the fingerprint of the diff:
        another diff is another build.

        Build it when it is not there. When that does not work, that is no result:
        it says nothing about what the test wanted to know.
        """
        assert bool(diff) == ("+" in commit)
        content = self._content()
        name = self._name(commit, content)
        store = Store(store_folder(), self.kept_gb * GIGABYTE)
        if build := store.open(name):
            return build
        if name in self._failed:
            raise pc.trouble(self._failed[name])
        with store.lock():
            if build := store.open(name):  # another run made it while we waited
                return build
            image = self._image("builder", content)
            self.say(
                f"building {self.variant} {short_commit(commit)} ({self.drawing});"
                " this takes minutes, but only once"
            )
            part = store.folder / f"{name}.part"
            log = store.folder / f"{name}.log"
            try:
                self._compile(image, commit, diff, part, log)
                part.rename(store.folder / name)
                log.unlink()
            except NoResult as error:
                self._failed[name] = error.detail
                raise
            finally:
                part.unlink(missing_ok=True)
                store.tidy(name)
            return store.open(name)

    def _compile(self, image, commit, diff, target, log):
        container = f"{self.name}-build-{uuid.uuid4().hex[:12]}"
        jobs = self.cpus or os.cpu_count() or 1
        memory = memory_for(jobs)
        command = [
            "run",
            f"--name={container}",
            f"--label={self.run_label}",
            "--rm",
            "--init",
            "--interactive",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--env=CCACHE_DIR=/ccache/{self.variant}",
            f"--env=CCACHE_MAXSIZE={CCACHE_SIZE}",
            f"--volume={self.name}-ccache:/ccache",
            f"--memory={memory}g",
            f"--memory-swap={memory}g",
            *([f"--cpus={self.cpus}"] if self.cpus else []),
            image,
            "bash",
            "-c",
            COMPILE,
            "/compile.sh",
            commit.partition("+")[0],
            self.drawing,
            str(jobs),
            *([str(len(diff))] if diff else []),
        ]
        # The container stops when its input closes, and that happens when we are killed.
        # A diff goes in first, from a thread: a pipe does not hold a large one.
        read_end, write_end = os.pipe()
        writer = threading.Thread(target=write_all, args=(write_end, diff), daemon=True)
        writer.start()
        try:
            with target.open("wb") as output, log.open("wb") as errors:
                done = pc.call(
                    *command, limit=pc.BUILD_LIMIT, stdin=read_end, stdout=output, stderr=errors
                )
        except subprocess.TimeoutExpired:
            raise pc.trouble(
                f"building {self.variant} {commit} took more than {pc.BUILD_LIMIT} s"
            ) from None
        finally:
            os.close(read_end)  # the thread stops, if it still had something to write
            writer.join()
            os.close(write_end)
            pc.remove(container)
        if done.returncode:
            text = log.read_text(errors="replace")
            reason = why(text)
            if OUT_OF_MEMORY in text:
                reason = (
                    f"it took more than the {memory} GB of memory that a build with {jobs}"
                    " processors gets; a lower number for settings.cpus needs less at a time"
                )
            raise pc.trouble(
                f"{self.variant} {commit} ({self.drawing}) does not build; the log is in"
                f" {short(log)}\n{reason}"
            )
