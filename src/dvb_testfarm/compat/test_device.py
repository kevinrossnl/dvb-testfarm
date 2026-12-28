# SPDX-License-Identifier: GPL-2.0-or-later
"""The small set of tests that anybody can run on any device.

    python -m dvb_testfarm.compat NAME

They only look: nothing on the device changes. What they find out about the
device goes to the report as `dut.found...`, so choose it with care: it must be
the same for every device of this model and image. Never a name of a channel, an
address or a serial number. docs/compat.md lists the tests.
"""

import re
import xml.etree.ElementTree as ElementTree

import pytest

from dvb_testfarm.compat.models import PREFIX
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut(impact="safe")

INFO = "/usr/lib/enigma.info"
# How enigma2 calls a fact of `models` in its own description of the model.
SAME_IN_INFO = {
    "machine": "model",
    "brand": "brand",
    "chip": "socfamily",
    "kernel": "kernel",
    "display": "displaytype",
    "ci": "ci",
    "hdmi.in": "hdmifhdin",
    "transcoding": "transcoding",
    "remote": "rcname",
    "storage.root": "mtdrootfs",
    "storage.kernel": "mtdkernel",
}
# Those that enigma2 itself imports.
MODULES = (
    "ctypes, hashlib, json, socket, ssl, twisted.internet, urllib.request, xml.etree.ElementTree"
)


# Not with pidof: it does not find a program of another processor in a container.
ENIGMA2 = """\
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" && [ "$name" = enigma2 ] && echo "${file%/comm}"
done 2>/dev/null
"""
# The pc has more than one Python, so look which one enigma2 has loaded.
PYTHON = r"sed -n 's/.*libpython\([0-9]*\.[0-9]*\).*/\1/p' FOLDER/maps | head -n 1"


@pytest.fixture
def found(record_property):
    """Tell the report what was found out about the device."""

    def add(name, value):
        record_property(f"dut.found.{name}", str(value))

    return add


@pytest.fixture
def info(dut):
    """The file in which an image describes its model."""
    try:
        text = dut.read(INFO).decode(errors="replace")
    except FileNotFoundError:
        pytest.skip(f"this image has no {INFO}")
    pairs = (line.partition("=") for line in text.splitlines() if "=" in line)
    return {name.strip(): value.strip().strip("'\"") for name, _, value in pairs}


def one_line(dut, path):
    """Return the text in a small file, or an empty text when it is not there."""
    try:
        return dut.read(path).decode(errors="replace").strip()
    except OSError:
        return ""


def find_enigma2(dut):
    """Return the folder in /proc of enigma2."""

    def look():
        return dut.run(["sh", "-c", ENIGMA2]).stdout.split()

    # On the pc and in an image enigma2 starts together with the test.
    return wait_until(look, timeout=30, what="enigma2", interval=1)[0]


def test_enigma2_runs(dut):
    find_enigma2(dut)


def test_model(dut, info, found):
    """The image must be for the model that devices.yaml names."""
    name = info.get("machinebuild")
    found("model", name)
    found("chip", info.get("socfamily"))

    assert name, f"{INFO} does not name the model"
    wanted = dut.device.model
    assert wanted in (None, name), f"devices.yaml says {wanted}, the image is for {name}"


@pytest.mark.dut("model.family")
def test_description(dut, info):
    """What the image says about the model must be what `models` says."""
    # The remote control is the name of a file in the image, and that differs per maker.
    # Those of OE-Alliance use the same one; `models` has that.
    oe = info.get("oe", "OE-Alliance")
    skipped = () if oe.startswith("OE-Alliance") else ("remote",)
    # OpenPLi adds the number of its own package to the kernel: 3.14.28-1.8.
    info["kernel"] = info.get("kernel", "").partition("-")[0]
    different = [
        f"{fact}: models says {dut.offered[PREFIX + fact]}, the image says {info[name]}"
        for fact, name in SAME_IN_INFO.items()
        if PREFIX + fact in dut.offered
        and fact not in skipped
        and info.get(name)  # not every image tells everything
        and info[name].lower() != str(dut.offered[PREFIX + fact]).lower()
    ]
    assert not different, "; ".join(different)


def test_menus(dut):
    """A mistake in one of these files leaves the user without menus or keys."""
    for name in ("menu.xml", "setup.xml", "keymap.xml"):
        content = ElementTree.fromstring(dut.read(f"/usr/share/enigma2/{name}"))
        assert len(content), f"{name} is empty"


def test_python(dut, found):
    """Images split Python in packages, and then a module can be missing."""
    find = PYTHON.replace("FOLDER", find_enigma2(dut))
    version = dut.run(["sh", "-c", find]).stdout.strip() or "3"
    # -B: do not write compiled files.
    script = f"import sys, {MODULES}; print(sys.version.split()[0])"
    answer = dut.run([f"python{version}", "-B", "-c", script])
    if answer.code == 127:
        pytest.skip(f"this image has no program python{version}")

    assert answer.code == 0, answer.stderr
    found("python", answer.stdout.strip())


@pytest.mark.dut("receiver")
def test_drivers(dut, found):
    """Without these devices enigma2 has no picture and cannot receive anything."""
    found("kernel", one_line(dut, "/proc/sys/kernel/osrelease") or "not known")
    found("chipset", one_line(dut, "/proc/stb/info/chipset") or "not known")
    listed = dut.run(["ls", "/dev/dvb/adapter0"]).stdout.split()
    decoders = [name for name in listed if re.fullmatch(r"video\d+", name)]
    found("video-decoders", len(decoders))

    assert dut.run(["ls", "/dev/fb0"]).code == 0, "there is no /dev/fb0"
    assert "demux0" in listed, "there is no /dev/dvb/adapter0/demux0"


@pytest.mark.dut("receiver")
def test_tuners(dut, found):
    text = one_line(dut, "/proc/bus/nim_sockets")
    # A socket without a tuner in it has no type.
    sockets = re.split(r"^NIM Socket \d+:", text, flags=re.MULTILINE)[1:]
    tuners = []
    for socket in sockets:
        parts = dict(re.findall(r"^\s*(Type|Name):[ \t]*(\S.*?)\s*$", socket, re.MULTILINE))
        if parts.get("Type"):
            tuners.append(f"{parts['Type']} {parts.get('Name', '')}".strip())
    kinds = sorted(set(tuners))
    found("tuners", ", ".join(f"{tuners.count(kind)} x {kind}" for kind in kinds) or "none")

    assert tuners, "the drivers offer no tuner"


@pytest.mark.dut("receiver")
def test_picture(dut, found):
    """The drivers must know which picture they send to the television."""
    mode = one_line(dut, "/proc/stb/video/videomode")
    found("video-mode", mode or "not known")

    assert mode, "the drivers have no video mode"
