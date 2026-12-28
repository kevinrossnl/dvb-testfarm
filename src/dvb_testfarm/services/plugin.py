# SPDX-License-Identifier: GPL-2.0-or-later
"""The part of dvb-testfarm that gives a test the `services` fixture."""

import pytest

from . import LOOPBACK, Services


def pytest_addoption(parser):
    group = parser.getgroup("dvb-testfarm-services", "dvb-testfarm: tests with `services`")
    group.addoption(
        "--services-address",
        default=LOOPBACK,
        metavar="ADDRESS",
        help="the address of this computer where a receiver reaches the services;"
        " everybody who can reach that address can use them (default: this computer only)",
    )
    group.addoption(
        "--services-name",
        default="dvb-testfarm-services",
        metavar="PREFIX",
        help="what the names of images and containers start with",
    )


@pytest.fixture
def services(request):
    """Start services such as network storage; they are gone after the test."""
    option = request.config.option
    farm = Services(option.services_name, option.services_address)
    # Not `yield`: this also cleans up after Ctrl-C while a service starts.
    request.node.addfinalizer(farm.stop)
    return farm
