# SPDX-License-Identifier: GPL-2.0-or-later
"""The logs of a real container. Set DVB_TESTFARM_LOG_IMAGE to an image with `sh` to run this."""

import os
import subprocess
import uuid

import pytest

IMAGE = os.environ.get("DVB_TESTFARM_LOG_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="DVB_TESTFARM_LOG_IMAGE is not set")
# It prints a known error at the start, and what it reads from its input after that.
LOOP = 'echo "old: Segmentation fault" >&2; while read -r line; do echo "$line" >&2; done'


def docker(*words, **more):
    return subprocess.run(
        ["docker", *words], check=True, capture_output=True, text=True, **more
    ).stdout.strip()


@pytest.fixture
def container():
    name = f"dvb-testfarm-logcheck-{uuid.uuid4().hex[:12]}"
    docker(
        *("create", "--interactive", f"--name={name}", "--memory=64m", "--memory-swap=64m"),
        *("--network=none", IMAGE, "sh", "-c", LOOP),
    )
    process = subprocess.Popen(
        ["docker", "start", "--attach", "--interactive", name],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        assert process.stdout.readline() == "old: Segmentation fault\n"
        yield name
    finally:
        docker("rm", "--force", name)
        process.stdin.close()
        process.stdout.close()
        process.wait(30)


def test_new_known_and_gone(farm, container):
    option = f"--dut-logcheck=docker:{container}"
    fault = "new: Segmentation fault"
    # /proc/1/fd/2 is where the first program of the container writes its errors.
    test = f"""
import subprocess
def test_a():
    subprocess.run(["docker", "exec", {container!r}, "sh", "-c",
                    "echo '{fault}' >/proc/1/fd/2"], check=True)
"""
    assert farm.run("def test_a(): pass", option).ret == 0  # the old error does not count

    result = farm.run(test, option)
    assert result.ret == 1
    result.stdout.fnmatch_lines([f"new in the logs: container {container}: docker: {fault}"])
    assert "old:" not in result.stdout.str()

    (farm.path / "known.yaml").write_text(
        f"- log: docker\n  container: dvb-testfarm-*\n  message: '{fault}'\n  reference: '#1'\n"
    )
    assert farm.run(test, option, "--dut-known=known.yaml").ret == 0

    stop = f'import subprocess\ndef test_a(): subprocess.run(["docker", "kill", {container!r}])\n'
    result = farm.run(stop, option)
    result.stdout.fnmatch_lines([f"container {container} stopped during the round, with exit*"])
