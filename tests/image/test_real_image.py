# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: the image of a receiver in a container.

These tests need Docker that can run ARM programs, and an image of openATV 8.0
for the Vu+ Solo 4K. Nobody may pass that on, so get it from its makers, and say
where it is:

    DVB_TESTFARM_IMAGE=/path/to/image_usb.zip pytest tests/image/test_real_image.py
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
IMAGE = os.environ.get("DVB_TESTFARM_IMAGE")
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-image")

pytestmark = pytest.mark.skipif(not IMAGE, reason="DVB_TESTFARM_IMAGE does not name an image")


@pytest.fixture
def devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        f"""
devices:
  image:
    kind: image
    impact: reversible
    settings: {{file: {Path(IMAGE or ".").resolve()}, name: {NAME}, cpus: {min(6, os.cpu_count())}}}
"""
    )
    yield path
    names = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    assert subprocess.run(names, capture_output=True, text=True, check=True).stdout == ""


def test_the_image(pytester, devices):
    pytester.makepyfile(
        r"""
import re
import pytest

pytestmark = pytest.mark.dut(impact="reversible")

def test_what_it_is(dut):
    found = dut.versions()
    print("VERSIONS", found)
    assert re.fullmatch(r"\d+\.\d+(\.\d+)?", found["version"])
    assert re.fullmatch(r"3\.\d+\.\d+", found["python"])
    assert re.fullmatch(r"/\S+ \w+ v?[\d.]+", found["shell"])
    assert re.fullmatch("[0-9a-f]{7,40}", found["commit"])
    assert dut.run(["uname", "-m"]).stdout == "armv7l\n"

def test_its_own_enigma2(dut):
    source = '''
import _enigma, enigma, sys
from Components.SystemInfo import BoxInfo as info
size = enigma.getDesktop(0).size()
result = [_enigma.__spec__.origin, size.width(), type(session).__name__, info.getItem("imgversion")]
'''
    assert dut.python(source) == ["built-in", 1280, "Session", dut.versions()["version"]]

def test_no_network_and_no_rights(dut):
    assert dut.run(["ls", "/sys/class/net"]).stdout.split() == ["lo"]
    status = dut.read("/proc/self/status").decode()
    assert "CapEff:\t0000000000000000" in status
    assert "NoNewPrivs:\t1" in status

def test_its_own_certificates(dut):
    # A certificate the image trusts, and one that nobody knows.
    check = '''
trusted=$(ls /etc/ssl/certs/*.pem | head -n 1)
openssl verify -CApath /etc/ssl/certs "$trusted" || exit 1
openssl req -x509 -newkey rsa:2048 -nodes -subj /CN=example -keyout /tmp/key -out /tmp/own || exit 2
openssl verify -CApath /etc/ssl/certs /tmp/own && exit 3
python3 -c 'import ssl; ssl.create_default_context()' || exit 4
'''
    done = dut.run(["sh", "-c", check], timeout=120)
    assert done.code == 0, done.stdout + done.stderr

def test_restart(dut):
    first = dut.python("import os; result = os.getpid()")
    dut.restart()
    assert dut.python("import os; result = os.getpid()") != first

def test_enigma2_that_ends(dut):
    with pytest.raises(Exception, match="enigma2 ended with exit code 7"):
        dut.python("import os; os._exit(7)")
    dut.restart()
    assert dut.python("result = 1") == 1

@pytest.mark.dut("tuners>=1")
def test_tuner(dut): pass

@pytest.mark.dut("kernel")
def test_kernel(dut): pass

@pytest.mark.dut("drivers")
def test_drivers(dut): pass
"""
    )

    result = pytester.runpytest_subprocess(
        f"--dut-config={devices}", "--dut-impact=reversible", "-rsP"
    )

    result.assert_outcomes(passed=6, skipped=3)
    result.stdout.fnmatch_lines_random(
        ["*does not offer tuners>=1 (*)", "*offer kernel (*)", "*offer drivers (*)"]
    )


def run(devices, *command):
    done = subprocess.run(
        [sys.executable, "-m", *command, f"--dut-config={devices}", "--dut-impact=reversible"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    print(done.stdout)
    return done


@pytest.mark.parametrize("name", ["real_packages.py", "real_backup.py"])
def test_packages_and_backup(devices, name):
    assert run(devices, "pytest", str(HERE / name)).returncode == 0


@pytest.mark.parametrize(
    ("commit", "replay", "message"),
    [
        ("825b2f3a12", "t11_multiboot_slot_scan.py", "enigma2 crashed: .*OSError"),
        ("5700187e43", "t12_lost_name_servers.py", r"\[192, 0, 2, 53\] in \[\[198, 51, 100, 1\]\]"),
    ],
)
def test_replay(devices, commit, replay, message):
    done = run(devices, "dvb_testfarm.replay", commit, f"replays/{replay}")

    assert done.returncode == 0
    assert re.search(rf"::test_\w+ +failed at [0-9a-f]+ +passed at {commit}", done.stdout)
    assert re.search(message, done.stdout)


# What needs more than one image. OpenPLi and OpenViX count too when they are there.

IMAGES = {
    "openatv": IMAGE,
    "openpli": os.environ.get("DVB_TESTFARM_IMAGE_OPENPLI"),
    "openvix": os.environ.get("DVB_TESTFARM_IMAGE_OPENVIX"),
}


@pytest.fixture(params=IMAGES)
def variant(request, tmp_path):
    """Return the options for one image."""
    if not IMAGES[request.param]:
        pytest.skip(f"DVB_TESTFARM_IMAGE_{request.param.upper()} does not name an image")
    path = tmp_path / "devices.yaml"
    file = Path(IMAGES[request.param]).resolve()
    path.write_text(
        f"""
devices:
  {request.param}:
    kind: image
    impact: reversible
    settings: {{file: {file}, name: {NAME}, cpus: 2, variant: {request.param}}}
"""
    )
    return path


@pytest.mark.parametrize("name", ["real_screens.py", "real_tuner.py", "real_update.py"])
def test_every_image(variant, name):
    assert run(variant, "pytest", str(HERE / name)).returncode == 0


def test_only_the_files(pytester):
    (pytester.path / "devices.yaml").write_text(
        f"""
devices:
  files:
    kind: image
    settings: {{file: {Path(IMAGE).resolve()}, name: {NAME}, enigma2: false}}
"""
    )
    pytester.makepyfile(
        """
import pytest

@pytest.mark.dut("files", "opkg", impact="safe")
def test_it(dut):
    assert dut.run(["opkg", "--version"]).code == 0
    assert "/usr/bin/enigma2" in dut.files()
    assert "enigma2" not in dut.run(["sh", "-c", "cat /proc/[0-9]*/comm"]).stdout
"""
    )

    result = pytester.runpytest_subprocess()

    result.assert_outcomes(passed=1)
