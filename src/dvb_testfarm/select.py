# SPDX-License-Identifier: GPL-2.0-or-later
"""Choose the tests that belong to changed files.

Usage: python -m dvb_testfarm.select TEST... --files FILE...
       python -m dvb_testfarm.select TEST... --repo CLONE --commit REVISION

It prints the test files to run, one on a line, for `pytest $(...)`; the reasons go
to the error output. A test file says what it is about:

    COVERS = ["lib/python/Screens/Menu.py", "lib/dvb/*.cpp"]

A test file that does not say so is always chosen: too many tests cost time, too
few hide an error. docs/findings.md explains it.
"""

import argparse
import ast
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

NAME = "COVERS"
# A change here can break any test.
EVERYTHING = ("lib/base/*", "lib/python/enigma*", "lib/python/StartEnigma.py", "main/*")
# No test of behavior notices these.
NOTHING = ("po/*", "doc/*", "*.md", ".github/*", "*/tests/*", "tests/*", "AUTHORS", "LICENSE*")


def covers(path):
    """Return what a test file says it covers, or None. The file is read, not run."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == NAME for target in node.targets
        ):
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                value = None
            if (
                not isinstance(value, (list, tuple))
                or not value
                or not all(isinstance(pattern, str) and pattern for pattern in value)
            ):
                raise ValueError(f"{path}: {NAME} must be a list of file names in quotes")
            return tuple(value)
    return None


def first_fit(changed, patterns):
    """Return the first changed file that fits a pattern, or None."""
    return next(
        (path for path in changed if any(fnmatchcase(path, pattern) for pattern in patterns)),
        None,
    )


def select(tests, changed):
    """Return {test file: why it is chosen} for these changed files."""
    changed = [path for path in changed if first_fit([path], NOTHING) is None]
    if not changed:
        return {}
    broad = first_fit(changed, EVERYTHING)
    chosen = {}
    for test in tests:
        patterns = covers(test)
        if broad:
            chosen[test] = f"{broad} can change everything"
        elif patterns is None:
            chosen[test] = f"does not say what it covers ({NAME})"
        elif path := first_fit(changed, patterns):
            chosen[test] = f"covers {path}"
    return chosen


def changed_in(repo, revision):
    """Return the files that a commit changes, with the old and the new name of a moved one."""
    done = subprocess.run(
        ["git", "-C", str(repo), "diff-tree", "--root", "-m", "--first-parent", "-r", "-z"]
        + ["--no-commit-id", "--no-renames", "--name-only", "--end-of-options", revision],
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise ValueError(f"git: {done.stderr.strip()}")
    return sorted(set(filter(None, done.stdout.split("\0"))))


def test_files(paths):
    """Return the test files in these files and folders."""
    found = []
    for path in map(Path, paths):
        if path.is_dir():
            found += sorted({*path.rglob("test_*.py"), *path.rglob("t[0-9][0-9]_*.py")})
        elif path.is_file():
            found.append(path)
        else:
            raise ValueError(f"{path}: not found")
    return [path.as_posix() for path in found]


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.select",
        description="Print the test files that belong to changed files.",
    )
    parser.add_argument("tests", nargs="+", metavar="TEST", help="test files or folders")
    parser.add_argument("--files", nargs="+", metavar="FILE", help="the changed files")
    parser.add_argument("--repo", metavar="CLONE", help="a clone of the project")
    parser.add_argument("--commit", metavar="REVISION", help="a commit in that clone")
    options = parser.parse_args(arguments)
    if bool(options.files) == bool(options.repo and options.commit):
        parser.error("give either --files, or both --repo and --commit")
    try:
        changed = options.files or changed_in(options.repo, options.commit)
        chosen = select(test_files(options.tests), changed)
    except (OSError, SyntaxError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"{len(changed)} changed files, {len(chosen)} test files", file=sys.stderr)
    for test, why in chosen.items():
        print(f"{test}: {why}", file=sys.stderr)
        print(test)
    return 0


if __name__ == "__main__":
    sys.exit(main())
