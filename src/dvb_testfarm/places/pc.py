# SPDX-License-Identifier: GPL-2.0-or-later
"""enigma2 built for the pc, in a container. docs/pc.md explains how it works.

Every test gets a container of its own, so there is nothing to put back.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sysconfig
import tarfile
import tempfile
import uuid
from pathlib import Path

from .. import own_change
from ..outcome import NoResult, Reason
from ..output import whole
from ..own_plugin import COMMIT as OWN_COMMIT
from ..own_plugin import OwnPlugin
from ..wait import wait_until
from .base import Place, Result

COMMIT = "enigma2.commit"
REVISION = re.compile(r"[0-9a-f]{7,40}(\^|~[0-9]{1,4})?")
FULL_HASH = re.compile(r"[0-9a-f]{40}")
FLUSH = re.compile(rb".*\] FLUSH\n")  # in the log for every picture; it hides a crash
DEFAULT_BUILD = "f0d43da0b594e17cf28d21ec4783ad75e7c200da"

LABEL = "dvb-testfarm.run"
INSIDE = "/opt/dvb-testfarm"
START_LIMIT = 60
RESTART_LIMIT = 60
DOCKER_LIMIT = 120
BUILD_LIMIT = 2 * 60 * 60
# enigma2 needs a few hundred MB. A broken file can make it take all there is, and then the
# whole computer stops answering, also for what has nothing to do with the tests.
MEMORY = "3g"
MEMORY_OPTIONS = (f"--memory={MEMORY}", f"--memory-swap={MEMORY}")
MEMORY_EVENTS = "/sys/fs/cgroup/memory.events"


class Enigma2Error(Exception):
    """The code of a test failed inside enigma2, or enigma2 itself ended."""


def recipe():
    """Return the folder with the Dockerfile: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / "docker/pc"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/docker/pc"


def plugins():
    """Return the plugins that can be put on a build, by name: the folders in the recipe."""
    return {path.parent.name: path.parent for path in recipe().glob("*/Dockerfile")}


def trouble(detail, repeat=False):
    return NoResult(Reason.ERROR, detail, repeat=repeat)


def last_lines(data, count=15):
    return "\n".join(data.decode(errors="replace").strip().splitlines()[-count:])


def short_list(paths, count=5):
    more = f" and {len(paths) - count} more" if len(paths) > count else ""
    return ", ".join(paths[:count]) + more


def call(*command, limit, **options):
    """Run docker. Ctrl-C stops us, and we stop docker; it does not get the key itself."""
    # Without the part buildx, docker would build in an old way that cannot read our recipes.
    # Now it says that this part is missing.
    environment = {**os.environ, "DOCKER_BUILDKIT": "1"}
    options = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **options}
    try:
        return subprocess.run(
            ["docker", *command],
            timeout=limit,
            start_new_session=True,
            env=environment,
            **options,
        )
    except FileNotFoundError:
        raise trouble("the command docker was not found; see docs/pc.md") from None


def docker(*command, limit=DOCKER_LIMIT, **options):
    """Run docker and return its output. A failure is no result."""
    try:
        done = call(*command, limit=limit, **options)
    except subprocess.TimeoutExpired:
        raise trouble(f"docker {command[0]} took more than {limit} s") from None
    if done.returncode:
        raise trouble(f"docker {command[0]} failed: {last_lines(done.stderr)}")
    return done.stdout


# Take a picture of the virtual screen. The pip of the recipe belongs to this Python.
PICTURE = """
import sys
from PIL import ImageGrab
ImageGrab.grab(xdisplay=":7").save(sys.stdout.buffer, "png")
"""

# Stop enigma2, until the shell around it has written the exit code. That stays
# there, so that `ask.py` knows that nobody will answer.
STOP = f"""
for _ in $(seq 100); do
  test -s {INSIDE}/ended && exec rm -f {INSIDE}/socket
  for file in /proc/[0-9]*/comm; do
    read -r name <"$file" && [ "$name" = enigma2 ] || continue
    number=${{file#/proc/}}; kill -KILL "${{number%/comm}}"
  done 2>/dev/null
  sleep 0.1
done
exit 1
"""

# Stop enigma2 as its menu does, right after the answer. With a timer of enigma2: one
# of Twisted (reactor.callLater) can wait until something else happens.
QUIT = """
from enigma import eTimer, quitMainloop
session.dvb_testfarm_quit = eTimer()
session.dvb_testfarm_quit.callback.append(lambda: quitMainloop(3))
session.dvb_testfarm_quit.start(200, True)
"""

# The same as in start.sh, but it adds to the log.
START = f"""
rm -f {INSIDE}/ended {INSIDE}/socket
ulimit -c 0
(
  /usr/bin/enigma2 >>/tmp/enigma2.log 2>&1 </dev/null
  echo $? >{INSIDE}/ended
) >/dev/null 2>&1 &
"""


class PcPlace(Place):
    receiver = False
    crash_folders = ("/home/root/logs", "/media/hdd", "/tmp")
    limit = ("timeout", "-s", "KILL")  # runs a command for a number of seconds
    settings = {
        "builds": list,  # the commits for which enigma2 is built, as full hashes
        "name": str,  # what the names of images and containers start with
        "cpus": int,  # how many processors a build and a test may use
        "variant": str,  # whose enigma2: openatv, openpli or openvix
        "drawing": str,  # how it draws; a build has one way
        "build": bool,  # build a commit when none of `builds` fits
        "kept_gb": float,  # how much the builds that build.py keeps may take
        **OwnPlugin.settings,
    }

    def __init__(self, device):
        super().__init__(device)
        from ..build import Builds  # that module uses this one

        self.name = device.settings.get("name", "dvb-testfarm-pc")
        self.cpus = device.settings.get("cpus")
        self.own = OwnPlugin(device.settings)
        self.run_id = uuid.uuid4().hex
        self.made = Builds(
            self.name, device.settings, f"{LABEL}={self.run_id}", lambda text: self.say(text)
        )
        self.builds = device.settings.get("builds", [self.made.default])
        self.build = device.settings.get("build", False)
        self._versions = {}  # what changes.py answered, by revision
        self._plugins = {}  # the files of a plugin, by name and revision
        self._failed = {}  # why a build failed, by image; trying again takes minutes
        self._used = False  # whether this run made a container
        self._forget()

    def _forget(self):
        self.container = None
        self.version = {}
        self.plugin_commits = {}
        self.own_plugin = None  # what own_plugin.py found
        self._process = self._output = None

    # Choosing

    def _available(self):
        """Return the plugins for this variant. They are made for the Python of openATV."""
        return plugins() if self.made.variant == "openatv" else {}

    def properties(self):
        return {
            COMMIT: self.builds[:1],
            "enigma2.python": self.made.starts,
            "enigma2.restart": self.made.starts,
            **self.made.properties(),
            **dict.fromkeys(self._available(), True),
            **self.own.properties(),
        }

    def has(self, need):
        commits = {COMMIT, *(f"{name}.commit" for name in self._available()), *self.own.commits}
        if need.name in commits and need.sign == "=":
            if need.name == COMMIT and own_change.is_change(need.value):
                return True
            return bool(REVISION.fullmatch(need.value))
        return super().has(need)

    def identity(self):
        own = self.own.get()
        return f"{self.builds} {own and hashlib.sha256(own.content).hexdigest()}"

    # Before the test

    def prepare(self, needs, test):
        self._check_settings()
        self._forget()  # an earlier test may have stopped before it had a container
        files = []  # of tar files, with the folder each belongs in
        if wanted := self._wanted(needs, COMMIT):
            self.version, changed = self._find(wanted)
            if changed:
                files.append((INSIDE, inside_folder(changed, "version")))
        else:
            self.version = {"commit": self.builds[0], "build": self.builds[0]}
        for name, folder in self._available().items():
            wanted = self._wanted(needs, f"{name}.commit")
            if wanted or any(need.name == name for need in needs.must):
                self.plugin_commits[name], content = self._plugin(name, folder, wanted)
                files.append(("/", content))
        files += self._own_plugin(needs)
        build = self.version["build"]
        if self.made.ordinary and build in self.builds:
            self._start(self._image(build), files, test)
        else:
            with self.made.get(build, self.version.get("build_with", b"")) as installation:
                self._start(self.made.runner(), files, test, installation)

    def _check_settings(self):
        if not self.builds or not all(
            isinstance(build, str) and FULL_HASH.fullmatch(build) for build in self.builds
        ):
            raise trouble(
                "settings.builds: must be a list of commits, as full hashes of 40 characters"
            )
        if self.cpus is not None and self.cpus < 1:
            raise trouble("settings.cpus: must be 1 or more")
        self.made.check_settings()

    def _wanted(self, needs, name):
        """Return the revision that a test asks for with `name=revision`, if it does."""
        wanted = {need.value for need in needs.must if need.name == name and need.sign == "="}
        if len(wanted) > 1:
            raise trouble(f"the test asks for more than one commit: {', '.join(sorted(wanted))}")
        return wanted.pop() if wanted else None

    def _own_plugin(self, needs):
        """Return the plugin of the user, as (folder, tar file) in a list; empty without one."""
        self.own_plugin = self.own.get(self._wanted(needs, OWN_COMMIT))
        return [("/", self.own_plugin.content)] if self.own_plugin else []

    def _plugin(self, name, folder, revision):
        """Return the full commit of a plugin, and a tar file with the installed plugin."""
        if (name, revision) not in self._plugins:
            chosen = [f"--build-arg=REVISION={revision}"] if revision else []
            files = docker(
                "build", "--quiet", "--output=-", *chosen, str(folder), limit=BUILD_LIMIT
            )
            with tarfile.open(fileobj=io.BytesIO(files)) as archive:
                commit = archive.extractfile(f"{INSIDE}/{name}/commit".lstrip("/")).read()
            self._plugins[name, revision] = commit.decode().strip(), files
        return self._plugins[name, revision]

    def _find(self, wanted):
        """Return which build fits this commit, and a tar file with what differs from it."""
        if wanted not in self._versions:
            own = own_change.is_change(wanted)
            change = own_change.read(wanted) if own else own_change.Change(wanted)
            if self.made.ordinary and not any(
                docker("images", "--quiet", self._image_name(build)) for build in self.builds
            ):
                self.say(
                    f"comparing commit {wanted} with the builds; the first time this"
                    " downloads the build environment and the history of enigma2"
                )
            # Python can be placed on a kept build too, instead of building once more.
            bases = dict.fromkeys(self.builds + (self.made.kept() if self.build else []))
            self._versions[wanted] = self._compare(change, wanted, bases)
        version, files = self._versions[wanted]
        if version["needs_build"] and self.build:
            return {
                "commit": version["commit"],
                "build": version["name"],
                "build_with": version["diff"],
            }, None
        if paths := version["needs_build"]:
            raise trouble(
                f"commit {version['commit']} cannot be tested on an existing build. Compared with"
                f" {version['build'][:12]}, the closest one, files differ that need a new build:"
                f" {short_list(paths)}. See `build` in docs/pc.md"
            )
        return version, files

    def _compare(self, change, wanted, bases):
        """Compare a commit, perhaps with a diff on top, with these builds."""
        files = self.made.docker_build(
            "version",
            "--output=-",
            f"--build-arg=REVISION={change.base}",
            f"--build-arg=BASES={' '.join(bases)}",
            change=change.diff,
        )
        with tarfile.open(fileobj=io.BytesIO(files)) as archive:
            version = json.load(archive.extractfile("version.json"))
        if why := version.get("does_not_fit"):
            raise trouble(f"the diff of {wanted} does not fit on {version['commit'][:12]}: {why}")
        if version["needs_build"] and self.build and change.diff and bases != [change.base]:
            # Perhaps only Python differs from the commit itself. Then build that one:
            # the version without the diff can use it as well.
            alone, more = self._compare(change, wanted, [change.base])
            if not alone["needs_build"]:
                return alone, more
        name = change.name(version["commit"])
        return {
            **version,
            "commit": change.commit or name,
            "name": name,
            "diff": change.diff,
        }, files

    def _image_name(self, commit):
        content = hashlib.sha256()
        for path in sorted(filter(Path.is_file, recipe().iterdir())):
            content.update(f"{path.name}\0".encode() + path.read_bytes() + b"\0")
        return f"{self.name}:{commit[:12]}-{content.hexdigest()[:12]}"

    def _image(self, commit):
        """Return the image with enigma2 of this commit. Build it when it is not there."""
        image = self._image_name(commit)
        if image in self._failed:
            raise trouble(self._failed[image])
        if not docker("images", "--quiet", image):
            jobs = [f"--build-arg=JOBS={self.cpus}"] if self.cpus else []
            command = [
                "build",
                "--quiet",
                "--target=pc",
                f"--build-arg=E2_COMMIT={commit}",
                *jobs,
                f"--tag={image}",
                str(recipe()),
            ]
            self.say(f"building enigma2 {commit[:12]}; this takes minutes, but only once")
            try:
                docker(*command, limit=BUILD_LIMIT)
            except NoResult as error:
                self._failed[image] = error.detail
                raise
            self.say("enigma2 is built")
        return image

    def _start(self, image, files, test, installation=None):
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
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            *MEMORY_OPTIONS,
            *([f"--cpus={self.cpus}"] if self.cpus else []),
            image,
        )
        if installation:
            docker("cp", "-", f"{self.container}:/", stdin=installation)
        for folder, content in files:
            docker("cp", "-", f"{self.container}:{folder}", input=content)
        # The container ends when its input closes, and that also happens when
        # this process is killed. `--rm` then removes it.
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
            raise trouble(f"the container stopped: {last_lines(self._printed())}", repeat=True)

    def _printed(self):
        return whole(self._output)

    def health(self):
        # Not whether enigma2 runs: if it does not start, that can be what the test is about.
        return [] if self._process.poll() is None else ["the container stopped"]

    def versions(self):
        commits = {f"{name}.commit": commit for name, commit in self.plugin_commits.items()}
        return {"commit": self.version["commit"], **commits, **self._own_commit()}

    def _own_commit(self):
        commit = self.own_plugin and self.own_plugin.commit
        return {OWN_COMMIT: commit} if commit else {}

    # A container is used once, so there is no state to keep.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    # After the test

    def logs(self):
        return {
            "version": self._describe(),
            "enigma2": self.read("/tmp/enigma2.log").decode(errors="replace") + self._memory(),
        }

    def _memory(self):
        """Say it when the limit stopped a program: that leaves no crash log and no message."""
        try:
            events = self.read(MEMORY_EVENTS).decode()
        except OSError:  # an old kernel does not have this file
            return ""
        stopped = re.search(r"^oom_kill (\d+)$", events, re.MULTILINE)
        if not stopped or stopped[1] == "0":
            return ""
        return (
            f"\ndvb-testfarm: a program was stopped, because it took more than {MEMORY} of memory\n"
        )

    def _describe(self):
        version = self.version
        lines = [
            f"variant: {self.made.variant}, drawing: {self.made.drawing}",
            f"commit: {version['commit']}",
            f"build: {version['build']}",
        ]
        if version.get("name", version["commit"]) != version["commit"]:
            lines.append(f"published commit and the fingerprint of the diff: {version['name']}")
        lines += [f"{name}: {commit}" for name, commit in self.plugin_commits.items()]
        lines += self.own_plugin.about if self.own_plugin else ()
        if "python" in version:
            skipped = json.loads(self.read(f"{INSIDE}/version/skipped.json"))
            for title, paths in (
                ("Python files placed on the build", sorted(set(version["python"]) - set(skipped))),
                ("not in this build, so not placed", skipped),
                ("differs, but was left out", version["left_out"]),
            ):
                lines += [f"{title}: {len(paths)}", *(f"  {path}" for path in paths)]
        return "\n".join(lines) + "\n"

    def release(self):
        container, process, output = self.container, self._process, self._output
        if container is None:
            return
        try:
            remove(container)
        finally:
            if process:
                process.stdin.close()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(10)
            if output:
                output.close()
        self._forget()

    def close(self):
        # Normally there are none. A second Ctrl-C can stop `release` halfway.
        if not self._used:
            return
        mine = f"--filter=label={LABEL}={self.run_id}"
        found = call("ps", "--all", "--quiet", mine, limit=DOCKER_LIMIT)
        if found.returncode:
            raise RuntimeError(f"docker ps failed: {last_lines(found.stderr)}")
        for container in found.stdout.decode().split():
            remove(container)

    # For the test

    def _exec(self, command, timeout, input=None):
        """Run a command in the container. After the time limit it is stopped there too."""
        if self._process is None or self._process.poll() is not None:
            raise NoResult(Reason.CONNECTION, "the container is gone")
        inside = [*self.limit, f"{timeout + 1:g}", *command]
        try:
            done = call(
                "exec",
                "--interactive",
                self.container,
                *inside,
                limit=timeout,
                **({"stdin": subprocess.DEVNULL} if input is None else {"input": input}),
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"{command[0]} took more than {timeout:g} s") from None
        if done.returncode:
            with contextlib.suppress(subprocess.TimeoutExpired):
                # The container may end a moment later than the command in it.
                self._process.wait(0.2)
                raise NoResult(Reason.CONNECTION, f"the container stopped during {command[0]}")
        return done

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
            raise self._file_error(path, done)
        return done.stdout

    def write(self, path, data):
        done = self._exec(["sh", "-c", 'cat >"$1"', "sh", str(path)], DOCKER_LIMIT, input=data)
        if done.returncode:
            raise self._file_error(path, done)

    def _file_error(self, path, done):
        message = done.stderr.decode(errors="replace").strip()
        missing = re.search("No such file|(Directory|directory) nonexistent", message)
        return (FileNotFoundError if missing else OSError)(f"{path}: {message}")

    def python(self, source, timeout=60):
        """Run Python inside enigma2 and return what the code puts in `result`.

        `session` is there too. It waits until enigma2 has started. Ask for it
        with the need `enigma2.python`.
        """
        done = self._exec(["python3", f"{INSIDE}/ask.py"], timeout, input=source.encode())
        if done.returncode:
            raise trouble(f"cannot ask enigma2: {last_lines(done.stderr)}")
        answer = json.loads(done.stdout)
        if "ended" in answer:
            log = last_lines(FLUSH.sub(b"", self.read("/tmp/enigma2.log")), 30)
            raise Enigma2Error(f"enigma2 ended with exit code {answer['ended']}:\n{log}")
        if "error" in answer:
            raise Enigma2Error(f"in enigma2:\n{answer['error']}")
        return answer["result"]

    def picture(self):
        """Return the display as a PNG."""
        done = self._exec([self.made.python, "-c", PICTURE], 30)
        if done.returncode:
            raise trouble(f"cannot take a picture: {last_lines(done.stderr)}")
        return done.stdout

    def restart(self, timeout=RESTART_LIMIT):
        """Stop enigma2 in the usual way if it runs, start it, and wait until it is ready.

        It saves its settings, as after a restart from the menu.
        """
        if not self._has_ended():
            self.python(QUIT, timeout)
            self.wait_for_the_end(timeout)
        self.start_enigma2()
        self.python("", timeout)

    def wait_for_the_end(self, timeout=RESTART_LIMIT):
        """Wait until enigma2 stops, for an action that stops it. `restart` starts it again."""
        wait_until(self._has_ended, timeout, "the end of enigma2")

    def _has_ended(self):
        return self.run(["test", "-s", f"{INSIDE}/ended"]).code == 0

    def stop_enigma2(self):
        """Stop enigma2 at once, so without saving its settings."""
        if self.run(["sh", "-c", STOP]).code:
            raise trouble("enigma2 does not stop")

    def start_enigma2(self):
        """Start enigma2 again. `python` waits until it is ready."""
        if self.run(["bash", "-c", START]).code:
            raise trouble("enigma2 does not start")


def inside_folder(files, folder):
    """Return the same tar file, with everything in it one folder deeper."""
    result = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(files)) as old,
        tarfile.open(fileobj=result, mode="w") as new,
    ):
        top = tarfile.TarInfo(folder)
        top.type, top.mode = tarfile.DIRTYPE, 0o755
        new.addfile(top)
        for member in old:
            content = old.extractfile(member) if member.isfile() else None
            member.name = f"{folder}/{member.name}"
            new.addfile(member, content)
    return result.getvalue()


def remove(container):
    """Remove a container, also when it is still being made or already going away."""
    done = call("rm", "--force", container, limit=DOCKER_LIMIT)
    message = done.stderr.decode(errors="replace")
    if done.returncode and not re.search("No such container|already in progress", message):
        raise RuntimeError(f"docker rm failed: {message.strip()}")
