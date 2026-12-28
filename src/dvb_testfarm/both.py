# SPDX-License-Identifier: GPL-2.0-or-later
"""The fixture `both`: compare what a test sees before a commit with what it sees after it.

In a replay a test runs twice, as two tests. What the first one keeps here is
there for the second one. See docs/compare.md.
"""

import pytest

from . import imagediff
from .report import evidence


class Both:
    """Pictures and measurements of both versions, for the report."""

    def __init__(self, version=None, kept=None):
        self.version = version  # "before" or "after"; None if this is no replay
        self._kept = {} if kept is None else kept

    def _from_before(self, name, value):
        """Keep the value, or return the one that was kept before the commit."""
        if self.version == "before":
            self._kept[name] = value
        return self._kept.get(name) if self.version == "after" else None

    def picture(self, name, data, **how):
        """Show a picture. After the commit: next to the one before it, with the difference.

        Return that `Difference`, or None when there is nothing to compare with.
        `how` goes to `imagediff.compare`.
        """
        before = self._from_before(("picture", name), data)
        if before is None:
            evidence.picture(name, data)
            return None
        return imagediff.show(name, before, data, imagediff.compare(before, data, **how))

    def measure(self, name, values, unit):
        """Show the values measured before the commit and after it, in one line."""
        values = evidence.numbers(values)
        before = self._from_before(("measurement", name), values)
        if before is not None:
            evidence.measure(name, before=before, after=values, unit=unit)


@pytest.fixture
def both(request):
    """What this test sees before the commit of a replay and after it."""
    from .report.plugin import find_replay

    replay = find_replay(request.config)
    if not replay or request.node.nodeid not in replay.tests:
        return Both()
    pair, version = replay.tests[request.node.nodeid]
    if version == "before":
        pair.kept.clear()  # of an attempt without a result
    return Both(version, pair.kept)
