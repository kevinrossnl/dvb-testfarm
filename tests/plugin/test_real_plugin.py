# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: the example of docs/your-plugin.md, as somebody would do it.

It needs Docker, and is skipped in CI. With DVB_TESTFARM_IMAGE, the file with the
image of a receiver, the same tests run there as well.
"""

import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml
from pc.test_real_docker import docker_works

from dvb_testfarm.services.packages import Package

from .test_plugin_docs import EXAMPLE

pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

IMAGE = os.environ.get("DVB_TESTFARM_IMAGE")
KINDS = {
    "pc": {"name": os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")},
    "image": {
        "name": os.environ.get("DVB_TESTFARM_IMAGE_NAME", "dvb-testfarm-image"),
        "file": IMAGE,
    },
}


@pytest.fixture(params=KINDS)
def project(request, repository):
    if request.param == "image" and not IMAGE:
        pytest.skip("DVB_TESTFARM_IMAGE does not name an image")
    shutil.copytree(EXAMPLE, repository.path, dirs_exist_ok=True)
    path = repository.path / "devices.yaml"
    devices = yaml.safe_load(path.read_text())
    devices["devices"]["desk"]["kind"] = request.param
    devices["devices"]["desk"]["settings"] |= {**KINDS[request.param], "cpus": 2}
    path.write_text(yaml.safe_dump(devices))
    return repository


def run(project, *command):
    done = subprocess.run(
        [sys.executable, "-m", *command], cwd=project.path, capture_output=True, text=True
    )
    print(done.stdout, done.stderr)
    return done


def test_the_example(project):
    assert "2 passed" in run(project, "pytest").stdout


def test_replay(project):
    source = (project.path / "src/plugin.py").read_text()
    before = project.commit(plugin=source.replace(">= 1024", "> 1024"))
    after = project.commit(plugin=source)

    done = run(project, "dvb_testfarm.replay", f"plugin.commit={after}", "tests", "-k", "words")

    assert done.returncode == 0
    line = rf"::test_words +failed at {before[:12]} +passed at {after[:12]}"
    assert re.search(line, done.stdout)


def test_package(project):
    home = "/usr/lib/enigma2/python/Plugins/Extensions/Room"
    files = {f"{home}/{path.name}": path.read_bytes() for path in (EXAMPLE / "src").glob("*.py")}
    package = Package("enigma2-plugin-extensions-room", "1.0", files)
    (project.path / package.file).write_bytes(package.data)
    path = project.path / "devices.yaml"
    devices = yaml.safe_load(path.read_text())
    settings = devices["devices"]["desk"]["settings"]
    del settings["plugin_at"]
    settings["plugin"] = package.file
    path.write_text(yaml.safe_dump(devices))

    assert "2 passed" in run(project, "pytest").stdout
