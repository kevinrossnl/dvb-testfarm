# SPDX-License-Identifier: GPL-2.0-or-later
"""A tuner over the network gives up before the server can answer.

    python -m dvb_testfarm.replay satip-client.commit=f54c2d0 \
        replays/t17_satip_tune_timeout.py --dut-config replays/devices.yaml

satip-client of oe-alliance, commit f54c2d0. It has three seconds to get a lock.
That time began when the driver of the virtual tuner asked for the settings of
tuning. Some drivers, such as those of HiSilicon, do not ask. The time was then
never set, or was that of an earlier channel, and the client said "timed out" at
once. enigma2 tuned again and again, and the screen stayed black. For the same
reason the lock of the previous channel was taken for one of the new channel.

This replays what satip-client says to the driver. There is no enigma2 and no
picture here; that takes a receiver with such a driver.
"""

import pytest

from dvb_testfarm.replay import control

pytestmark = pytest.mark.dut("satip-client", impact="safe")

DELAY = 1  # seconds a server needs for a lock; the client allows three


def test_first_channel(dut, services):
    services.start("satip", beside=dut, lock_delay=DELAY)

    found = dut.tune(asks_settings=False)

    assert found["end"] == "lock", f"{found['end']} after {found['after']} s, before the server"
    assert found["after"] > DELAY / 2
    assert dut.listen(1) > 0


def test_next_channel_after_the_time_of_the_first(dut, services):
    services.start("satip", beside=dut, lock_delay=DELAY, frequencies=[11494])
    first = dut.tune(12000, asks_settings=True)
    assert first["end"] == "timed out"  # there is no signal; the time of this one is over

    found = dut.tune(11494, asks_settings=False)

    assert found["end"] == "lock", f"{found['end']} after {found['after']} s, before the server"


def test_no_signal(dut, services):
    """Without a signal it does give up, but not before its time."""
    services.start("satip", beside=dut, frequencies=[])

    found = dut.tune(asks_settings=False)

    assert found["end"] == "timed out"
    assert found["after"] > 2.5, f"gave up after {found['after']} s"


def test_server_that_went_away(dut, services):
    server = services.start("satip", beside=dut)
    assert dut.tune(asks_settings=True)["end"] == "lock"
    server.vanish("silent")

    found = dut.tune(12000, asks_settings=False)

    assert found["end"] == "timed out", "the lock of the previous channel counts for the new one"


@control
def test_driver_that_asks_for_the_settings(dut, services):
    services.start("satip", beside=dut, lock_delay=DELAY)

    found = dut.tune(asks_settings=True)

    assert found["end"] == "lock"
    assert found["after"] > DELAY / 2
    assert dut.listen(1) > 0
