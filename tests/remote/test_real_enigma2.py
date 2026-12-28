# SPDX-License-Identifier: GPL-2.0-or-later
"""CEC and the keys with the real enigma2, on the pc. There is no CEC line and no infrared.

These tests need Docker. They are skipped without it, and on the machines of CI,
where enigma2 would be built again every time.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODELS = sorted((ROOT / "models").glob("*.yaml"))


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

BUILD = "1e628f0827f9645185a5f2a410f7fcb2fcd88729"  # that of replays/t16_tv_stays_on.py
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
DEVICES = f"""
devices:
  pc:
    kind: pc
    impact: reversible
    settings: {{name: {NAME}, builds: [{BUILD}], cpus: {min(6, os.cpu_count())}}}
"""


@pytest.fixture
def run(pytester):
    def run(test):
        path = pytester.path / "devices.yaml"
        path.write_text(DEVICES)
        pytester.makepyfile(test)
        result = pytester.runpytest_subprocess("--dut-impact=reversible", "--dut-report=out")
        result.assert_outcomes(passed=1)
        return (pytester.path / "out/report.html").read_text()

    return run


def test_cec(run):
    report = run(
        """
import pytest
from dvb_testfarm.modules.cec_pc import PcObserver

pytest_plugins = ["dvb_testfarm.modules.cec"]

@pytest.fixture
def cec_observer(dut):
    return PcObserver(dut)

@pytest.mark.dut("enigma2.python", impact="reversible")
def test_who_are_you(dut, cec):
    cec.wait_for("active source", timeout=60)
    asked = cec.send("give osd name", to=3)
    assert cec.wait_for("set osd name", to=0, after=asked).data
"""
    )
    assert "tv (test) &gt; tuner 1: give osd name  [03 46]" in report
    assert "tuner 1 &gt; tv: set osd name  [30 47 and" in report


@pytest.mark.skipif(not MODELS, reason="there are no descriptions of models")
def test_every_key_of_every_model(run):
    """enigma2 knows every key by the same name. The signal itself takes a receiver."""
    run(
        f"""
import pytest
import yaml
from pathlib import Path
from dvb_testfarm.modules.ir import KeyWatch, Remote, Transmitter

class IntoEnigma2(Transmitter):
    # Gives the key to enigma2 at the place where the driver of a receiver would.
    def __init__(self, dut):
        self.dut = dut

    def transmit(self, key, remote, seconds):
        self.dut.python(
            "from enigma import eActionMap; from keyids import KEYIDS\\n"
            f"for flag in (0, 1): eActionMap.getInstance().keyPressed("
            f"'dreambox remote control (native)', KEYIDS[{{key!r}}], flag)"
        )

def keys():
    for path in {[str(path) for path in MODELS]}:
        fact = yaml.safe_load(Path(path).read_text())["facts"].get("remote.keys", "unknown")
        yield from fact["value"] if fact != "unknown" else []

@pytest.mark.dut("enigma2.python", impact="reversible")
def test_keys(dut):
    remote = Remote(IntoEnigma2(dut), sorted(set(keys())))
    assert len(remote.keys) > 30
    with KeyWatch(dut) as watch:
        for key in remote.keys:
            remote.press(key)
            assert watch.wait_for_key() == [key]
"""
    )
