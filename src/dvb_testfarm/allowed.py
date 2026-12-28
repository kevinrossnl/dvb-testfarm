# SPDX-License-Identifier: GPL-2.0-or-later
"""May this test do this to this device? For modules that change something from the outside.

The impact in the mark of a test decides on which receiver it may run, and what is put back
afterwards. A test that says `safe` and then presses a key or cuts the power breaks that.
"""

import pytest

from .needs import Impact


def check(request, dut, action, least=Impact.REVERSIBLE):
    """Return a function that raises an error unless the test may do this.

    action   what devices.yaml can forbid
    least    the impact that a test must state to do this on a receiver
    """
    from .plugin import needs_of  # that module loads the ones that use this

    def check_allowed():
        dut.check_allowed(action)
        impact = needs_of(request.node).impact
        if getattr(dut, "receiver", False) and (impact is None or impact < least):
            pytest.fail(
                f'this changes something on a receiver ({action}): say impact="{least.text}" in'
                " the mark of the test",
                pytrace=False,
            )

    return check_allowed
