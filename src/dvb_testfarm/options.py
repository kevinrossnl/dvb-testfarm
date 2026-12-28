# SPDX-License-Identifier: GPL-2.0-or-later
"""Our options, written as `--dut-report FOLDER` instead of `--dut-report=FOLDER`.

pytest chooses its root directory before it knows our options. It takes the FOLDER for one
with tests, and can then choose another root: without the pytest.ini and the devices.yaml
of the project. So we start pytest again, with `=`.
"""

import os
import shlex
import sys
from pathlib import Path

import pytest

OURS = ("--dut", "--services-")
FLAGS = ("--dut-if-changed",)  # those without a value


def takes_value(word):
    return word.startswith(OURS) and "=" not in word and word not in FLAGS


def joined(words, folder):
    """Return the words with `=` between an option of ours and a value that is also a path."""
    result, words = [], list(words)
    while words:
        word = words.pop(0)
        if word == "--":  # only tests come after this
            return [*result, word, *words]
        if takes_value(word) and words and is_path(words[0], folder):
            word += f"={words.pop(0)}"
        result.append(word)
    return result


def is_path(word, folder):
    try:
        return not word.startswith("-") and (folder / word).exists()
    except (OSError, ValueError):  # too long, or not a name for a file
        return False


@pytest.hookimpl(wrapper=True, tryfirst=True)  # before pytest starts to capture
def pytest_load_initial_conftests(early_config):
    start_again(early_config)
    return (yield)


def start_again(config):
    """Replace this process when pytest can have been wrong about the root directory."""
    folder = Path(config.invocation_params.dir)
    more = os.environ.get("PYTEST_ADDOPTS", "")
    environment = shlex.split(more)
    better = joined(environment, folder)
    # Not `invocation_params.args`: a replay gives pytest other words than it got itself.
    typed = sys.argv[1:]
    given = list(map(str, config.invocation_params.args))
    words = joined(typed, folder) if joined(given, folder) != given else typed
    if (words, better) == (typed, environment):
        return
    before = sys.orig_argv[1 : len(sys.orig_argv) - len(typed)]
    if sys.orig_argv[len(sys.orig_argv) - len(typed) :] != typed:
        return  # somebody changed sys.argv, so we do not know how to start again
    if better != environment:
        os.environ["PYTEST_ADDOPTS"] = shlex.join(better)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, *before, *words])
