# SPDX-License-Identifier: GPL-2.0-or-later
"""Reading what a program prints must not change what it prints."""

import subprocess
import sys
import tempfile
from types import SimpleNamespace

import pytest

from dvb_testfarm.modules.flash import FlashPlace
from dvb_testfarm.places.pc import PcPlace
from dvb_testfarm.services.container import Container

LINES = 20_000
PROGRAM = f"import os\nfor n in range({LINES}): os.write(1, b'%d\\n' % n)"


@pytest.mark.parametrize("read", [Container.printed, PcPlace._printed, FlashPlace._printed])
def test_no_line_is_lost_while_we_read(read):
    with tempfile.TemporaryFile() as output:
        reader = SimpleNamespace(_output=output)
        with subprocess.Popen([sys.executable, "-c", PROGRAM], stdout=output) as process:
            while process.poll() is None:
                read(reader)

        assert read(reader).split() == [b"%d" % n for n in range(LINES)]
