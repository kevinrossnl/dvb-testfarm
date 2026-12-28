# SPDX-License-Identifier: GPL-2.0-or-later
"""Skip a whole round when nothing changed since one that passed: `--dut-if-changed`.

What a round is about, is kept as one fingerprint: the commit of the tests, what the
places test, dvb-testfarm itself and the options. When something of that is not
known, the round runs: a round too many costs time, one too few hides a fault.
"""

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from . import own_change, pair
from .needs import NoPlace
from .outcome import NoResult
from .own_plugin import git
from .places.pc import recipe

OPTION = "--dut-if-changed"
ROUND = pytest.StashKey[tuple]()  # the file and the fingerprint of this round


def pytest_addoption(parser):
    parser.getgroup("dvb-testfarm").addoption(
        OPTION,
        action="store_true",
        help="do not run when nothing changed since a round that passed",
    )


def folder():
    state = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    return state / "dvb-testfarm/rounds"


def own_files():
    """Return a fingerprint of dvb-testfarm, also when somebody is working on it."""
    content = hashlib.sha256()
    for top in (Path(__file__).parent, recipe().parent):
        for path in sorted(top.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                name = path.relative_to(top).as_posix()
                content.update(f"{name}\0".encode() + path.read_bytes() + b"\0")
    return content.hexdigest()


def fingerprint(config, items):
    """Return (fingerprint, None), or (None, why the round has to run)."""
    from .plugin import get_farm, needs_of, uses_dut  # that module loads this one

    commit = git(config.rootpath, "rev-parse", "--verify", "--quiet", "HEAD")
    if commit is None:
        return None, "the tests are not in git"
    if git(config.rootpath, "status", "--porcelain") != b"":
        return None, "there are changes that are not in git"
    farm, now, chosen, places = get_farm(config), datetime.now(UTC), {}, {}
    for item in items:
        chosen[item.nodeid] = None
        if not uses_dut(item):
            continue
        try:
            wanted = pair.all_needs(item, needs_of(item))
            found = pair.choose_all(wanted, farm.places, farm.wanted, now, {})
        except NoPlace:
            continue  # it will be skipped
        if any(own_change.is_change(str(need.value)) for one in wanted for need in one.must):
            return None, "a test uses a change that is not published"
        chosen[item.nodeid] = [place.device.name for place in found]
        places |= {place.device.name: place for place in found}
    if not places:
        return None, "no test uses a device"
    tested = {}
    for name, place in places.items():
        try:
            identity = place.identity()
        except (Exception, NoResult) as error:  # the round itself will tell more
            return None, f"{name}: {error}"
        if identity is None:
            return None, f"{name} can have changed by itself"
        tested[name] = [identity, repr(place.device)]
    options = list(map(str, config.invocation_params.args)), os.environ.get("PYTEST_ADDOPTS")
    about = [commit.decode(), own_files(), chosen, tested, options]
    return hashlib.sha256(json.dumps(about, sort_keys=True).encode()).hexdigest(), None


@pytest.hookimpl(trylast=True)  # after the check of the marks, and -k and the like
def pytest_collection_finish(session):
    config = session.config
    if not config.getoption(OPTION) or config.option.collectonly or session.testsfailed:
        return
    from .plugin import say

    found, why = fingerprint(config, session.items)
    if why:
        say(config, f"{OPTION}: this round runs: {why}")
        return
    name = hashlib.sha256(str(config.rootpath).encode()).hexdigest()[:16]
    path = folder() / f"{name}.json"
    try:
        passed = json.loads(path.read_text())
    except (OSError, ValueError):
        passed = {}
    if when := passed.get(found):
        pytest.exit(f"nothing changed since the round of {when}, which passed", returncode=0)
    config.stash[ROUND] = path, passed, found


@pytest.hookimpl(wrapper=True, tryfirst=True)  # around all others: they can change the status
def pytest_sessionfinish(session):
    result = yield
    if ROUND in session.config.stash and session.exitstatus == pytest.ExitCode.OK:
        path, passed, found = session.config.stash[ROUND]
        # The last few: rounds with other options have a fingerprint of their own.
        passed = dict(list(passed.items())[-9:]) | {
            found: f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC"
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(passed))
    return result
