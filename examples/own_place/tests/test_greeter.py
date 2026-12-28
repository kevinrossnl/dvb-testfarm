# SPDX-License-Identifier: GPL-2.0-or-later
"""The program, with a camera that can go away."""

from pathlib import Path

import pytest

from dvb_testfarm.services import OwnService

pytestmark = pytest.mark.dut("greeter", impact="safe")

CAMERA = OwnService(Path(__file__).parent / "camera", port=8080)


@pytest.mark.parametrize("how", ["refused", "silent"])
def test_camera_that_goes_away(dut, services, how):
    camera = services.start(CAMERA, files={"name": b"front door"}, beside=dut)
    assert dut.run(["greeter", camera.url]).stdout == "Hello, front door\n"

    with camera.away(how):
        assert dut.run(["greeter", camera.url]).stdout == "no camera\n"

    assert dut.run(["greeter", camera.url]).stdout == "Hello, front door\n"
