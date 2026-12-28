# SPDX-License-Identifier: GPL-2.0-or-later
"""The edges around T9: files with channels that end at any byte, or hold something odd.

    python -m dvb_testfarm.findings.variants tests/findings/series_cut_off.py \
        --dut-config DEVICES --dut-impact=reversible

T9 repaired one place where the list of bouquets can end. Here every file with
channels is cut off at every byte, and enigma2 reads it again without a restart.
"""

import json

import pytest

from . import home

COVERS = ["lib/dvb/db.cpp", "lib/dvb/db.h", "lib/service/service.cpp", "lib/service/iservice.h"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

FOLDER = "/etc/enigma2/"
FILES = {name.rpartition("/")[2]: data for name, data in home.bouquets().items()}
FILES["lamedb"] = home.lamedb()
READ = """
import json
from enigma import eDVBDB

db = eDVBDB.getInstance()
path, versions = json.loads(WORDS)
for number, text in versions:
    with open("/tmp/last", "w") as file:
        file.write(str(number))
    with open(path, "wb") as file:
        file.write(text.encode("latin-1"))
    db.reloadServicelist()
    db.reloadBouquets()
result = len(versions)
"""
ODD = {
    "empty": b"",
    "only #SERVICE": b"#NAME x\n#SERVICE\n#SERVICE \n#SERVICE:\n",
    "only #NAME": b"#NAME\n#NAME \n#DESCRIPTION\n#SORT\n",
    "one quote": b'#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "\n',
    "no quotes": b"#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET userbouquet.one.tv ORDER BY bouquet\n",
    "nothing after FROM BOUQUET": b"#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET \n",
    "long name": b'#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "'
    + b"y" * 5000
    + b'" ORDER BY bouquet\n',
    "itself": b'#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "NAME" ORDER BY bouquet\n',
    "long line": b"#SERVICE " + b"1:" * 5000 + b"\n",
    "bytes": bytes(range(256)) * 8,
    "zeros": b"\0" * 4096,
}


def read(dut, name, versions):
    dut.stop_enigma2()
    dut.write("/tmp/home.tar", home.archive({"etc/enigma2/" + n: d for n, d in FILES.items()}))
    assert dut.run(["tar", "xf", "/tmp/home.tar", "-C", "/"]).code == 0
    dut.start_enigma2()
    words = json.dumps(
        [FOLDER + name, [(number, text.decode("latin-1")) for number, text in versions]]
    )
    try:
        assert dut.python(READ.replace("WORDS", repr(words)), timeout=300) == len(versions)
    except Exception as error:
        last = dut.read("/tmp/last").decode()
        text = dict((str(number), text) for number, text in versions)[last]
        error.add_note(f"it stopped at version {last}, which ends with {text[-80:]!r}")
        raise


@pytest.mark.parametrize("name", FILES)
def test_cut_off_anywhere(dut, name):
    whole = FILES[name]
    read(dut, name, [(size, whole[:size]) for size in range(len(whole) + 1)])


@pytest.mark.parametrize("what", ODD)
@pytest.mark.parametrize("name", ["bouquets.tv", "userbouquet.one.tv", "lamedb"])
def test_odd(dut, name, what):
    read(dut, name, [(what, ODD[what].replace(b"NAME", name.encode()))])
