# SPDX-License-Identifier: GPL-2.0-or-later
"""A recording whose file name is not UTF-8.

    python -m dvb_testfarm.replay fc0e2970f9 replays/t07_file_name_not_utf8.py \
        --dut-config replays/devices.yaml

openATV enigma2, commit fc0e2970f9. A name on a disk can be any row of bytes,
for example from an old camera or another country. Python keeps bytes that are
not UTF-8 as special characters. The C++ of enigma2 refused such a text, so
every screen that made a service of the file crashed, and so did showing its
name in the title or printing it.

The version before is one that has to be built, and so is the commit itself.
"""

import json

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/python/python_service.i", "lib/service/iservice.h", "lib/service/service.cpp"]
pytestmark = pytest.mark.dut("enigma2.python", impact="safe")

BROKEN = "/media/hdd/caf\udce9.ts"  # the byte e9: é in Latin-1, not UTF-8
ORDINARY = "/media/hdd/café.ts"

# The three ways in which enigma2 gives the path of a file to C++, and the title
# of a screen. Nothing is played, so the file does not have to exist.
PATHS = {
    "a new service": "service = eServiceReference(4097, 0, PATH)",
    "a service from text": "service = eServiceReference('4097:0:0:0:0:0:0:0:0:0:' + PATH)",
    "another path": "service = eServiceReference(4097, 0, '/'); service.setPath(PATH)",
}


def path_after(dut, way, path):
    source = f"from enigma import eServiceReference\n{way}\nresult = service.getPath()"
    return dut.python(source.replace("PATH", json.dumps(path)))


@pytest.mark.parametrize("way", PATHS)
def test_path(dut, way):
    assert path_after(dut, PATHS[way], BROKEN) == BROKEN


@control
@pytest.mark.parametrize("way", PATHS)
def test_ordinary_path(dut, way):
    assert path_after(dut, PATHS[way], ORDINARY) == ORDINARY


# A name is only for people to read, so the bytes may be lost there.
NAME = """
from enigma import eServiceReference

service = eServiceReference(4097, 0, "/")
service.setName(NAME)
result = service.getName()
"""


def test_name(dut):
    assert dut.python(NAME.replace("NAME", json.dumps("caf\udce9"))) == "caf?"


@control
def test_ordinary_name(dut):
    assert dut.python(NAME.replace("NAME", json.dumps("café"))) == "café"
