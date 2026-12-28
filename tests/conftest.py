# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared set-up for the tests of dvb-testfarm itself."""

import re

import pytest

pytest_plugins = ["pytester"]


def pytest_addoption(parser):
    parser.addoption(
        "--part",
        metavar="N/M",
        help="run only part N of M; all parts together are all tests, each of them once",
    )


@pytest.hookimpl(trylast=True)  # after -k and -m
def pytest_collection_modifyitems(config, items):
    """Deal the tests out one by one, as neighbours take about as long.

    First from part 1 to M, and then back. Many tests come in pairs, for two kinds of shell, and
    otherwise a part could get only one kind.
    """
    if not (asked := config.getoption("part")):
        return
    found = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", asked)
    if not found or int(found[1]) > int(found[2]):
        raise pytest.UsageError(f"--part={asked}: must be N/M, such as 1/3")
    number, count = int(found[1]), int(found[2])
    parts = [*range(1, count + 1), *range(count, 0, -1)]
    ours, others = [], []
    for at, item in enumerate(items):
        (ours if parts[at % len(parts)] == number else others).append(item)
    config.hook.pytest_deselected(items=others)
    items[:] = ours
