# SPDX-License-Identifier: GPL-2.0-or-later
"""New errors in the logs make a round fail; those with a reference do not."""

import json
import os
import sys
from pathlib import Path

import pytest

LINK = "https://github.com/example/project/issues/12"
TRACE = 'Traceback (most recent call last):\n  File "x.py", line 7, in go\nKeyError: %r\n'
CHECK = "--dut-logcheck=devices"
TEST = """
@pytest.mark.dut()
def test_menu(dut): pass
"""
# Invented, and in parts, so that the privacy check does not find them in this file.
WORD = "sandcastle"
ADDRESS = ".".join(["192", "168", "7", "31"])
HOST = "hidden-server"
TOKEN = "a1b2c3d4" * 5
PRIVATE = f"http://{ADDRESS}/x?token={TOKEN} {WORD} {HOST} password=hunter2 {ADDRESS}"


def known(farm, *entries):
    (farm.path / "known.yaml").write_text(json.dumps(entries))
    return "--dut-known=known.yaml"


def entry(**parts):
    return {"log": "enigma2", "message": "KeyError: 'x'", "reference": LINK} | parts


@pytest.fixture
def desk(farm):
    def make(text, **more):
        farm.device("desk", script={"logs": {"enigma2": text}}, **more)

    return make


# The logs of a device


def test_without_the_option_nothing_changes(farm, desk):
    desk(TRACE % "x")

    assert farm.run(TEST, "--dut-report=out").ret == 0


def test_a_new_error_makes_the_round_fail_and_not_the_test(farm, desk):
    desk(TRACE % "x")

    result = farm.run(TEST, CHECK, "--dut-report=out")

    assert result.ret == 1
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["new in the logs: desk: enigma2: KeyError: 'x'"])
    page = (farm.path / "out/report.html").read_text()
    assert "<h1>1 new error in the logs</h1>" in page
    assert "<h2>In the logs</h2>" in page
    assert "KeyError: &#x27;x&#x27;" in page
    assert "new error in the logs" in (farm.path / "out/statement.md").read_text()


def test_a_known_error_does_not(farm, desk):
    desk(TRACE % "x")

    result = farm.run(TEST, CHECK, known(farm, entry()), "--dut-report=out")

    assert result.ret == 0
    result.stdout.fnmatch_lines([f"known in the logs: desk: enigma2: KeyError: 'x': {LINK}"])
    page = (farm.path / "out/report.html").read_text()
    assert "<h1>No new failures</h1>" in page
    assert f'<a href="{LINK}"' in page


@pytest.mark.parametrize(
    "change", [{"log": "kernel"}, {"message": "KeyError: 'y'"}, {"kind": "tv"}, {"model": "other"}]
)
def test_known_elsewhere_is_still_new(farm, desk, change):
    desk(TRACE % "x", model="example")

    assert farm.run(TEST, CHECK, known(farm, entry(**change))).ret == 1


def test_a_new_error_next_to_a_known_one(farm, desk):
    desk(TRACE % "x" + TRACE % "y")

    result = farm.run(TEST, CHECK, known(farm, entry()))

    assert result.ret == 1
    result.stdout.fnmatch_lines_random(["known in the logs: *'x'*", "new in the logs: *'y'"])


def test_a_crash_report_is_known_when_its_error_is(farm):
    farm.device("desk", script={"logs": {"/tmp/enigma2_crash_1.log": TRACE % "x"}})
    listed = known(farm, entry(log="*crash*"))

    assert farm.run(TEST, CHECK).ret == 1
    assert farm.run(TEST, CHECK, listed).ret == 0
    farm.device("desk", script={"logs": {"/tmp/enigma2_crash_1.log": "FATAL SIGNAL\n"}})
    result = farm.run(TEST, CHECK, listed)
    assert result.ret == 1
    result.stdout.fnmatch_lines(["new in the logs: desk: enigma2_crash_1.log: a crash report"])


def test_the_error_of_a_known_failure_is_known(farm, desk):
    desk(TRACE % "x")
    test = '@pytest.mark.dut()\ndef test_menu(dut): raise KeyError("x")\n'
    listed = known(farm, {"test": "*", "message": "KeyError: 'x'*", "reference": LINK})

    assert farm.run(test, CHECK, listed).ret == 0
    desk(TRACE % "y")
    assert farm.run(test, CHECK, listed).ret == 1


def test_a_known_failure_and_a_new_log_error_stay_apart(farm, desk):
    desk(TRACE % "x")
    test = TEST + "def test_other(): assert 0, 'broken'\n"
    listed = known(farm, {"test": "*::test_other", "message": "*broken*", "reference": LINK})

    assert farm.run(test, CHECK, listed).ret == 1


def test_the_same_error_in_two_tests_is_one_line(farm, desk):
    desk(TRACE % "x")

    result = farm.run(TEST + TEST.replace("menu", "other"), CHECK)

    lines = [line for line in result.outlines if line.startswith("new in the logs")]
    assert lines == ["new in the logs: desk: enigma2: KeyError: 'x' (2 times)"]


def test_the_proposal_fits(farm, desk):
    desk(TRACE % "x")
    farm.run(TEST, CHECK, "--dut-report=out")
    page = (farm.path / "out/report.html").read_text()
    text = page.partition("- log: ")[2].partition("</pre>")[0]
    text = text.replace("&quot;", '"').replace("&#x27;", "'")
    (farm.path / "known.yaml").write_text(
        "- log: " + text.replace("reference:", f"reference: {LINK}")
    )

    assert farm.run(TEST, CHECK, "--dut-known=known.yaml").ret == 0


@pytest.mark.parametrize(
    ("wrong", "message"),
    [
        ({"test": "a"}, "either `test` or `log`"),
        ({"message": "*"}, "fits every"),
        ({"reference": ""}, "must be text"),
    ],
)
def test_a_mistake_in_the_list(farm, desk, wrong, message):
    desk("")
    result = farm.run(TEST, CHECK, known(farm, entry(**wrong)))

    assert result.ret == 4
    result.stderr.fnmatch_lines([f"*{message}*"])


@pytest.mark.parametrize("value", ["", "web", "docker:", "docker:--all", "docker:a b"])
def test_a_mistake_in_the_option(farm, value):
    result = farm.run("def test_a(): pass", f"--dut-logcheck={value}")

    assert result.ret == 4
    result.stderr.fnmatch_lines(["*--dut-logcheck: *devices*docker:NAME*"])


# The logs of containers

DOCKER = '''#!{python}
"""Stands in for docker: `inspect` and `logs`, from a file with what every container printed."""
import json, sys
from pathlib import Path
state = json.loads(Path({state!r}).read_text())
words = sys.argv[1:]
found = state.get(words[-1])
if found is None:
    sys.exit(f"Error: No such container: {{words[-1]}}")
if words[0] == "inspect":
    print(json.dumps(found["about"]))
elif words[0] == "logs":
    if found.get("unreadable"):
        sys.exit("Error: configured logging driver does not support reading")
    since = next((w.partition("=")[2] for w in words if w.startswith("--since=")), "")
    lines = [line for line in found["lines"] if line[1] >= since]
    if "--tail=1" in words:
        lines = lines[-1:]
    for stream, moment, text in lines:
        print(moment, text, file=getattr(sys, stream))
'''


class Docker:
    def __init__(self, farm):
        self.farm = farm
        self.path = farm.path / "docker.json"
        folder = farm.path / "bin"
        folder.mkdir()
        program = folder / "docker"
        program.write_text(DOCKER.format(python=sys.executable, state=str(self.path)))
        program.chmod(0o755)
        farm.setenv("PATH", f"{folder}:{os.environ['PATH']}")
        # A second round in one test writes a file of the same size, often in the same second.
        # Older versions of pytest then run the compiled file of the first round.
        farm.setenv("PYTHONDONTWRITEBYTECODE", "1")
        self.state = {}
        self.clock = 0

    def container(self, name, *lines, id="1" * 64, **more):
        about = {"id": id, "host": HOST, "started": "s1", "running": True, "code": 0}
        self.state[name] = {"about": about, "lines": [], **more}
        self.add(name, *lines)

    def add(self, name, *lines, stream="stderr"):
        for text in lines:
            self.clock += 1
            moment = f"2026-01-01T00:00:{self.clock:02}.000000000Z"
            self.state[name]["lines"].append([stream, moment, text])
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.state))

    def test_that(self, change):
        """Return a test during which something changes in the containers."""
        before = json.dumps(self.state)
        change()
        after = json.dumps(self.state)
        self.state = json.loads(before)
        self.save()
        return (
            f"def test_a():\n    from pathlib import Path\n"
            f"    Path({str(self.path)!r}).write_text({after!r})\n"
        )


@pytest.fixture
def docker(farm):
    return Docker(farm)


WEB = "--dut-logcheck=docker:web"
LINES = (TRACE % "x").splitlines()


def test_only_what_a_container_printed_during_the_round_is_new(farm, docker):
    docker.container("web", *LINES, "ready")

    assert farm.run("def test_a(): pass", WEB).ret == 0
    result = farm.run(docker.test_that(lambda: docker.add("web", *LINES)), WEB, "--dut-report=out")

    assert result.ret == 1
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["new in the logs: container web: docker: KeyError: 'x'"])
    assert "container web" in (farm.path / "out/report.html").read_text()


@pytest.mark.parametrize(
    ("where", "word"),
    [
        ({"container": "w*"}, "known"),
        ({}, "known"),  # in any container
        ({"container": "db"}, "new"),
        ({"model": "x"}, "new"),  # a container has no model
    ],
)
def test_a_known_error_of_a_container(farm, docker, where, word):
    docker.container("web", "ready")
    test = docker.test_that(lambda: docker.add("web", *LINES))

    result = farm.run(test, WEB, known(farm, entry(log="docker", **where)))

    # The line too: a round that found nothing at all also ends with 0.
    result.stdout.fnmatch_lines([f"{word} in the logs: container web: docker: KeyError: 'x'*"])
    assert result.ret == (word == "new")


def test_known_in_one_container_is_new_in_another(farm, docker):
    docker.container("web", "ready")
    docker.container("db", "ready")

    def change():
        docker.add("web", *LINES)
        docker.add("db", *LINES)

    listed = known(farm, entry(log="docker", container="db"))
    result = farm.run(docker.test_that(change), WEB, "--dut-logcheck=docker:db", listed)

    assert result.ret == 1
    found = sorted(line for line in result.outlines if " in the logs: " in line)
    assert found == [
        f"known in the logs: container db: docker: KeyError: 'x': {LINK}",
        "new in the logs: container web: docker: KeyError: 'x'",
    ]


def test_lines_of_the_other_stream_do_not_cut_an_exception(farm, docker):
    docker.container("web")

    def change():
        docker.add("web", *LINES[:2])
        docker.add("web", "GET / 200", stream="stdout")
        docker.add("web", *LINES[2:])

    result = farm.run(docker.test_that(change), WEB)

    result.stdout.fnmatch_lines(["new in the logs: container web: docker: KeyError: 'x'"])


def test_colours_do_not_hide_an_error(farm, docker):
    docker.container("web")
    result = farm.run(
        docker.test_that(lambda: docker.add("web", "\x1b[31mSegmen\x1b[0mtation fault")), WEB
    )
    result.stdout.fnmatch_lines(["new in the logs: container web: docker: Segmentation fault"])


def test_a_container_that_was_made_again_is_read_from_the_start(farm, docker):
    docker.container("web", "ready")
    test = docker.test_that(lambda: docker.container("web", *LINES, id="2" * 64))

    result = farm.run(test, WEB)

    assert result.ret == 1
    result.stdout.fnmatch_lines_random(
        ["container web was made again during the round", "new in the logs: container web: *"]
    )


def test_a_container_that_restarted_or_stopped_is_told(farm, docker):
    docker.container("web", "ready")
    test = docker.test_that(lambda: docker.state["web"]["about"].update(started="s2"))
    result = farm.run(test, WEB)
    assert result.ret == 0
    result.stdout.fnmatch_lines(["container web was restarted during the round"])

    docker.container("web", "ready")
    test = docker.test_that(lambda: docker.state["web"]["about"].update(running=False, code=139))
    result = farm.run(test, WEB)
    result.stdout.fnmatch_lines(["container web stopped during the round, with exit code 139"])


@pytest.mark.parametrize("how", ["gone", "unreadable"])
def test_a_log_that_cannot_be_read_is_never_fine(farm, docker, how):
    docker.container("web", "ready")

    def change():
        if how == "gone":
            del docker.state["web"]
        else:
            docker.state["web"]["unreadable"] = True

    result = farm.run(docker.test_that(change), WEB, "--dut-report=out")

    assert result.ret == 1
    result.stdout.fnmatch_lines(["error: the log of container web could not be read: *"])
    page = (farm.path / "out/report.html").read_text()
    assert "<h1>1 log could not be read</h1>" in page


def test_a_container_that_is_not_there_stops_the_round(farm, docker):
    docker.save()
    result = farm.run("def test_a(): pass", WEB)

    assert result.ret == 4
    result.stderr.fnmatch_lines(["*--dut-logcheck: *No such container*"])


def test_only_a_list_of_tests_needs_no_docker(farm):
    assert farm.run("def test_a(): pass", WEB, "--collect-only").ret == 0


# Nothing private


def test_nothing_private_comes_out(farm, docker):
    """With invented names, addresses and keys."""
    farm.device(WORD, address=ADDRESS, script={"logs": {"enigma2": ""}})
    container = f"{WORD}-cupboard"
    docker.container(container, "ready")
    test = TEST + docker.test_that(
        lambda: docker.add(container, *LINES[:2], f"OSError: cannot reach {PRIVATE}")
    )

    result = farm.run(test, CHECK, f"--dut-logcheck=docker:{container}", "--dut-report=out")

    assert result.ret == 1
    report = (farm.path / "out/report.html").read_text()
    assert "OSError: cannot reach http://***" in report
    for private in (ADDRESS, TOKEN, HOST, "hunter2"):
        assert private not in report, private
        assert private not in result.stdout.str(), private
    for name in ("public.html", "statement.md"):
        text = (farm.path / "out" / name).read_text()
        assert "OSError: cannot reach http://***" in text.replace("&#x27;", "'")
        for private in (ADDRESS, TOKEN, HOST, "hunter2", WORD, "cupboard"):
            assert private not in text, private


def test_a_private_reference_is_not_in_the_public_report(farm, desk):
    desk(TRACE % "x")
    private = f"https://{HOST}.example.net/issues/3"
    farm.run(TEST, CHECK, known(farm, entry(reference=private)), "--dut-report=out")

    assert private in (farm.path / "out/report.html").read_text()
    assert HOST not in (farm.path / "out/public.html").read_text()


def test_the_page_names_everything():
    page = (Path(__file__).resolve().parents[2] / "docs/logcheck.md").read_text()
    for name in ("--dut-logcheck", "devices", "docker:NAME", "--dut-known", "`container`"):
        assert name in page, name
