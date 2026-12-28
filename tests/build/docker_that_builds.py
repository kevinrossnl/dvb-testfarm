# SPDX-License-Identifier: GPL-2.0-or-later
"""The docker of tests/pc/fake_docker.py, which can also compile a commit.

The build of a commit is a tar.gz file with its hash, and the diff on top of it.
In FAKE_DOCKER, `slow.txt` makes compiling take that many seconds, and `broken.json`
has the log of commits that do not build.
"""

import gzip
import io
import json
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))
import fake_docker as fake  # noqa: E402

BUILT = "opt/dvb-testfarm/built"


def compile_it(arguments):
    commit, drawing, _, *size = arguments[arguments.index("/compile.sh") + 1 :]
    diff = sys.stdin.buffer.read(int(size[0])).decode() if size else ""
    slow = fake.HOME / "slow.txt"
    if slow.exists():
        time.sleep(float(slow.read_text()))
    if log := fake.load("broken.json").get(commit):
        sys.exit(log)
    content = " ".join(filter(None, [commit, drawing, diff])).encode()
    with (
        gzip.open(sys.stdout.buffer, "wb") as packed,
        tarfile.open(fileobj=packed, mode="w|") as archive,
    ):
        member = tarfile.TarInfo(BUILT)
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    return 0


def main(command, *arguments):
    if command == "cp" and arguments[1].endswith(":/"):
        note(command, arguments)
        target = fake.CONTAINERS / arguments[1].partition(":")[0]
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as archive:
            archive.extractall(target, filter="data")
        return 0
    if command == "run":
        note(command, arguments)
        return compile_it(arguments)
    built = fake.CONTAINERS / arguments[1] / BUILT if command == "exec" else None
    if built and built.exists() and arguments[-1].endswith("/ask.py"):
        names = {"built": built.read_text(), "result": None}
        exec(sys.stdin.read(), names)
        print(json.dumps({"result": names["result"]}))
        return 0
    return fake.main(command, *arguments)


def note(command, arguments):
    with (fake.HOME / "journal.txt").open("a") as journal:
        journal.write(" ".join([command, *arguments]) + "\n")


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
