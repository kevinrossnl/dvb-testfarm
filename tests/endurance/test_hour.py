# SPDX-License-Identifier: GPL-2.0-or-later
"""A long round in the real enigma2. It only runs when you say how long:

    MONKEY_MINUTES=60 python -m pytest tests/endurance/test_hour.py --dut-impact=reversible \
        --dut-config replays/devices.yaml -rP
"""

import os
from pathlib import Path

import pytest

from dvb_testfarm.monkey import Monkey

MINUTES = float(os.environ.get("MONKEY_MINUTES", 0))
SEED = int(os.environ.get("MONKEY_SEED", 1))
# Crashes that must not end the round, such as "Screens/Timers.py:213"; one per line.
KNOWN = os.environ["MONKEY_KNOWN"].split("\n") if "MONKEY_KNOWN" in os.environ else ()
JOURNAL = Path(os.environ.get("MONKEY_JOURNAL", f"monkey-{SEED}.jsonl"))
SKIN = "/usr/share/enigma2/MetrixHD"


@pytest.mark.skipif(not MINUTES, reason="takes long; set MONKEY_MINUTES")
@pytest.mark.dut("enigma2.python", impact="reversible")
def test_random_keys(screens, files, dut):
    # At this resolution the skin lacks the icons of the list of timers. Without
    # them that list crashes, and every round would end there.
    for name in ("wait", "rec", "prep", "done", "rep", "zap", "failed", "off"):
        icon = f"icons/timer_{name}.png"
        files.put(f"{SKIN}/{icon}", dut.read(f"{SKIN}/FHD/{icon}"))

    done = Monkey(screens, SEED, journal=JOURNAL, known=KNOWN).run(minutes=MINUTES)

    print(done.summary(), done.table(), done.counts(), sep="\n\n")
