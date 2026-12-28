# SPDX-License-Identifier: GPL-2.0-or-later
"""openATV can also draw with OpenGL ES, in a window on the pc."""

from dvb_testfarm.places import pc as place


def test_a_test_can_use_it(versions):
    gles = {"kind": "pc", "settings": {"name": "example", "drawing": "egl"}}
    versions.devices(pc={"kind": "pc", "settings": {"name": "example"}}, gles=gles)

    result = versions.run(
        """
@pytest.mark.dut("enigma2.python", "enigma2.drawing=egl")
def test_it(dut):
    assert dut.device.name == "gles"
    assert dut.python("result = built.split()[1]") == "egl"
"""
    )

    result.assert_outcomes(passed=1)
    assert versions.builds[0].startswith(f"openatv-egl-{place.DEFAULT_BUILD}")
