# SPDX-License-Identifier: GPL-2.0-or-later
"""Find a build that fits a commit, and collect the Python files that differ.

Usage: changes.py REPOSITORY OUTPUT CHANGE REVISION BUILD...

CHANGE is a folder. If it has a file `change.diff`, that is put on top of the commit.

It compares the files of the commit with those of every build. Python can be
replaced; anything else that ends up in the installation needs a new build. The
first build where nothing else differs, and the fewest files do, is chosen.

OUTPUT gets `version.json` and the files, in `files/` with their place in the
installation. If no build fits, `version.json` says why, for the closest one. If the
diff does not fit, it has only `does_not_fit`, with what git says about it.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

PYTHON = re.compile(r"lib/python/(?P<path>.+\.py)")
# Python that is only used while building, such as the script that makes enigma.py.
BUILD_ONLY = {"lib/python/enigma_py_patcher.py"}
# What does not change how the installed enigma2 behaves. The translations do,
# but almost every commit in openATV is close to one that updates them.
LEFT_OUT = re.compile(
    r"(\.github|doc|doxy|tests)/.*"
    r"|po/[^/]+\.pot?"
    r"|(.*/)?(\.gitignore|[^/]+\.md)"
    r"|\.clang-format|\.pylintrc|pyproject\.toml|sonar-project\.properties"
    r"|AUTHORS|ChangeLog|Doxyfile\.doxy|INSTALL|LICENSE(\.GPLv2)?|NEWS|README|openatv\.png"
)


def installed(path):
    """Return where a file of the source ends up below the Python folder, if it does."""
    match = PYTHON.fullmatch(path)
    if match is None or path in BUILD_ONLY:
        return None
    return match["path"].replace("/src_py/", "/")


# What git wants to know for a commit that nobody else will see.
NOBODY = {
    f"GIT_{who}_{what}": value
    for who in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "x"), ("EMAIL", "x"), ("DATE", "2000-01-01T00:00:00Z"))
}


class DoesNotFit(Exception):
    """The diff cannot be put on the commit."""


class Repository:
    def __init__(self, path):
        self.path = path

    def git(self, *command, check=True, **options):
        return subprocess.run(
            ["git", "-C", self.path, *command], check=check, stdout=subprocess.PIPE, **options
        )

    def commit(self, revision):
        """Return the full hash. Fetch what is not in the copy we have."""
        name, extra = re.fullmatch(r"([0-9a-f]+)(.*)", revision).groups()
        full = len(name) == 40
        for fetch in ([], ["origin"], ["origin", name] if full else []):
            if fetch:
                self.git("fetch", "--quiet", *fetch, check=False)
            found = self.git("rev-parse", "--quiet", "--verify", f"{name}^{{commit}}", check=False)
            if found.returncode == 0:
                wanted = found.stdout.decode().strip() + extra
                found = self.git("rev-parse", "--quiet", "--verify", wanted, check=False)
                if found.returncode == 0:
                    return found.stdout.decode().strip()
                sys.exit(f"commit {name} has no {extra}")
        sys.exit(f"there is no commit {name} in the source, or its short name fits more than one")

    def with_diff(self, commit, diff, index):
        """Return a commit with the diff on top of `commit`. The files are left alone."""
        environment = {**os.environ, **NOBODY, "GIT_INDEX_FILE": str(index)}
        self.git("read-tree", commit, env=environment)
        command = ["apply", "--cached", "--whitespace=nowarn", str(diff)]
        done = self.git(*command, check=False, env=environment, stderr=subprocess.PIPE)
        message = done.stderr.decode(errors="replace").strip()
        if done.returncode:
            # Without a connection git cannot get the old files. Docker must not keep that.
            if re.search("^fatal: (could not fetch|unable to access)", message, re.MULTILINE):
                sys.exit(message)
            raise DoesNotFit(message)
        # Most files are not in this copy, and `write-tree` would fetch every one.
        tree = self.git("write-tree", "--missing-ok", env=environment).stdout.decode().strip()
        made = self.git("commit-tree", "-p", commit, "-m", "x", tree, env=environment)
        return made.stdout.decode().strip()

    def differences(self, old, new):
        """Return {path: letter}, with A for added, D for deleted, M or T for changed."""
        fields = self.git("diff-tree", "-r", "-z", "--no-renames", "--name-status", old, new)
        fields = fields.stdout.decode().split("\0")
        return dict(zip(fields[1::2], fields[::2], strict=False))

    def content(self, commit, path):
        return self.git("cat-file", "blob", f"{commit}:{path}").stdout


def compare(repository, build, commit, own=()):
    """Compare a build with a commit. `own` are the files that the user changes."""
    result = {"commit": commit, "build": build, "python": {}, "left_out": [], "needs_build": []}
    for path, letter in sorted(repository.differences(build, commit).items()):
        if installed(path):
            result["python"][path] = letter
        elif LEFT_OUT.fullmatch(path) and not (path in own and path.startswith("po/")):
            result["left_out"].append(path)
        else:
            result["needs_build"].append(path)
    return result


def main(source, output, change, revision, *builds):
    repository, output, diff = Repository(source), Path(output), Path(change, "change.diff")
    output.mkdir(parents=True, exist_ok=True)
    base = commit = repository.commit(revision)
    if diff.exists():
        try:
            commit = repository.with_diff(base, diff.absolute(), output.absolute() / "index")
        except DoesNotFit as error:
            text = json.dumps({"commit": base, "does_not_fit": str(error)})
            (output / "version.json").write_text(text)
            return
        finally:
            (output / "index").unlink(missing_ok=True)
    own = repository.differences(base, commit)
    results = [compare(repository, repository.commit(build), commit, own) for build in builds]
    result = min(results, key=lambda found: (len(found["needs_build"]), len(found["python"])))

    if not result["needs_build"]:
        for path, letter in result["python"].items():
            if letter != "D":
                target = output / "files" / installed(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(repository.content(commit, path))
    result["python"] = {installed(path): letter for path, letter in result["python"].items()}
    result["commit"] = base
    (output / "version.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
