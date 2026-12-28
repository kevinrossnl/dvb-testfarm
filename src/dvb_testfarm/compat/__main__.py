# SPDX-License-Identifier: GPL-2.0-or-later
"""Run a small set of safe tests on one device, and make one file of the outcome.

Usage: python -m dvb_testfarm.compat DEVICE [--result FILE] [options of pytest]
       python -m dvb_testfarm.compat --models

DEVICE is a name from devices.yaml in this folder; --dut-config names another
file. The outcome is in compat.html, without private things: a file to send.
--models lists the models that are described, and which are comparable.

Exit status: that of pytest; 0 when no test failed.
"""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from .models import comparable, read_models

TESTS = Path(__file__).with_name("test_device.py")
PUBLIC = "public.html"
RAN = (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.INTERRUPTED)


class Quiet:
    """Do not tell where the report is when its folder goes away afterwards."""

    @pytest.hookimpl(tryfirst=True)
    def pytest_terminal_summary(self, config):
        report = config.pluginmanager.get_plugin("dvb-testfarm-report")
        report.lines = [line for line in report.lines if not line.startswith("written: ")]


def table():
    lines = []
    for model in read_models().values():
        same = comparable(model)[1:]
        chip = model.facts.get("chip", "chip not known")
        lines.append(
            f"{model.name:14} {model.title}, {chip}; comparable: {', '.join(same) or 'none known'}"
        )
    return "\n".join(lines)


def main(arguments):
    if not arguments or arguments[0] in ("-h", "--help"):
        print(__doc__.strip())
        return pytest.ExitCode.OK if arguments else pytest.ExitCode.USAGE_ERROR
    if arguments == ["--models"]:
        print(table())
        return pytest.ExitCode.OK
    parser = argparse.ArgumentParser(prog="python -m dvb_testfarm.compat", allow_abbrev=False)
    parser.add_argument("device")
    parser.add_argument("--result", type=Path, default=Path("compat.html"))
    parser.add_argument("--dut-config", type=Path, default=Path("devices.yaml"))
    parser.add_argument("--dut-report", type=Path)
    own, rest = parser.parse_known_args(arguments)
    if own.device.startswith("-"):
        parser.error("the name of the device comes first")
    if not own.dut_config.is_file():
        parser.error(f"there is no {own.dut_config}; see docs/configuration.md")

    own.result.unlink(missing_ok=True)  # an old one must not pass for this one
    # In a folder of their own the tests do not get the configuration of another
    # project, and the report does not show where Python is installed.
    with tempfile.TemporaryDirectory(prefix="dvb-testfarm-") as folder:
        tests = Path(folder, TESTS.name)
        shutil.copyfile(TESTS, tests)
        Path(folder, "pytest.ini").write_text("[pytest]\n")
        report = (own.dut_report or Path(folder, "report")).absolute()
        status = pytest.main(
            [
                str(tests),
                f"--rootdir={folder}",
                "-pno:cacheprovider",
                # Running this module has imported the package already.
                "-Wignore::pytest.PytestAssertRewriteWarning",
                "-rs",
                f"--dut={own.device}",
                f"--dut-config={own.dut_config.absolute()}",
                f"--dut-report={report}",
                *rest,
            ],
            plugins=[] if own.dut_report else [Quiet()],
        )
        if status not in RAN or not Path(report, PUBLIC).is_file():
            return status  # nothing was tested: pytest has said why
        shutil.copyfile(report / PUBLIC, own.result)
    print(f"\nThe outcome is in {own.result}. Read it before you send it to somebody.")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
