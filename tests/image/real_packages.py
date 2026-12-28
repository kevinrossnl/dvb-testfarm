# SPDX-License-Identifier: GPL-2.0-or-later
"""Install, update and remove a plugin in a real image. test_real_image.py runs this."""

import re

import pytest
from packages import ROOT, example, index, lasting

pytestmark = pytest.mark.dut("opkg", "files", "enigma2.restart", impact="reversible")

NAME = "enigma2-plugin-extensions-example"
# What changes by itself when enigma2 starts again, or opkg looks for updates.
EXPECTED = re.compile(
    r"/var/volatile/tmp(/.*)?|/home/root/logs(/.*)?"
    r"|/etc/enigma2/settings"  # compared without its counters
    r"|/var/local/profile"  # how long each step of the start took
    r"|/var/lib/opkg/lists(/.*)?|/var/volatile/cache/opkg/.*"  # what `opkg update` fetched
)
MENU = """
from Components.PluginComponent import plugins
from Plugins.Plugin import PluginDescriptor

found = plugins.getPlugins(PluginDescriptor.WHERE_PLUGINMENU)
result = sorted(str(plugin.name) for plugin in found)
"""


def opkg(dut, *words):
    done = dut.run(["opkg", *words], timeout=120)
    assert done.code == 0, done.stdout + done.stderr


def menu(dut):
    dut.restart()
    return dut.python(MENU)


def left_behind(before, after):
    return {
        path: (before.get(path), after.get(path))
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path) and not EXPECTED.fullmatch(path)
    }


@pytest.fixture
def started(dut):
    """An image after its first start: it then finishes the packages it came with."""
    opkg(dut, "configure")
    dut.restart()
    return dut


def test_install_update_and_remove(started):
    dut = started
    names = menu(dut)
    kept = lasting(dut.read("/etc/enigma2/settings"))
    assert names and "Example 1" not in names
    before = dut.files()

    dut.write("/tmp/example.ipk", example("1")[1])
    opkg(dut, "install", "/tmp/example.ipk")
    assert menu(dut) == sorted([*names, "Example 1"])
    assert f"{ROOT}/plugin.py" in left_behind(before, dut.files())

    control, content = example("2")
    dut.run(["mkdir", "/tmp/feed"])
    dut.write("/tmp/feed/example.ipk", content)
    dut.write("/tmp/feed/Packages.gz", index("example.ipk", control, content))
    settings = dut.run(["sh", "-c", "cat /etc/opkg/arch.conf /etc/opkg/opkg.conf"]).stdout
    # The lists go in /tmp too: the image itself keeps its own feeds.
    settings += "\nsrc/gz example file:///tmp/feed\noption lists_dir /tmp/lists\n"
    dut.write("/tmp/opkg.conf", settings.encode())
    opkg(dut, "-f", "/tmp/opkg.conf", "update")
    opkg(dut, "-f", "/tmp/opkg.conf", "upgrade", NAME)
    assert menu(dut) == sorted([*names, "Example 2"])

    opkg(dut, "remove", NAME)
    assert menu(dut) == names
    assert left_behind(before, dut.files()) == {}
    assert lasting(dut.read("/etc/enigma2/settings")) == kept


def test_a_package_that_leaves_something_behind(started):
    dut = started
    before = dut.files()
    dut.write("/tmp/example.ipk", example("1", clean=False)[1])
    opkg(dut, "install", "/tmp/example.ipk")
    dut.write(f"{ROOT}/cache", b"made while it was used")
    opkg(dut, "remove", NAME)

    assert set(left_behind(before, dut.files())) == {ROOT, f"{ROOT}/cache"}
