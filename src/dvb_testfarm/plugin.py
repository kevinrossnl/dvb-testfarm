# SPDX-License-Identifier: GPL-2.0-or-later
"""The module pytest loads through the ``pytest11`` entry point.

Only tests that use the `dut` fixture are affected. For those it chooses a
place, takes care of the steps before and after, and reports one of four
outcomes. All other tests run as if this package was not there.
"""

import contextlib
import os
import sys
import warnings
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from _pytest.runner import runtestprotocol  # also used by pytest-rerunfailures

from . import pair, supply
from .config import Config, load_config
from .needs import Impact, MarkError, Need, Needs, NoPlace, Wanted
from .outcome import NoResult, Outcome, Reason, find_no_result, verdict
from .places.base import Visit, build_places, load_kinds
from .secrets import HIDDEN, CleanStream, read_secrets

pytest_plugins = [
    "dvb_testfarm.options",
    "dvb_testfarm.report.plugin",
    "dvb_testfarm.pair",
    "dvb_testfarm.unchanged",
]

CONSENT = "--dut-allow-in-use"
PREFIX = "dut."
VERSIONS = ("version", "commit", "image", "drivers", "python", "shell")


@dataclass
class Farm:
    """The places and what happened to them in this run."""

    places: list
    wanted: Wanted
    set_aside: dict = field(default_factory=dict)
    used: set = field(default_factory=set)
    remarks: list = field(default_factory=list)  # (test, device, text)


FARM = pytest.StashKey[Farm]()
SUPPLY = pytest.StashKey[supply.Watch]()
TOLD = pytest.StashKey[dict]()  # why there was no result: the first test with it


def pytest_addoption(parser):
    group = parser.getgroup("dvb-testfarm", "dvb-testfarm: tests with the `dut` fixture")
    group.addoption(
        "--dut",
        action="append",
        default=[],
        metavar="NAME",
        help="run on this device; may be given more than once",
    )
    group.addoption(
        "--dut-label",
        action="append",
        default=[],
        metavar="LABEL",
        help="run on devices with this label",
    )
    group.addoption(
        "--dut-need",
        action="append",
        default=[],
        metavar="NEED",
        help="run on devices that offer this, such as tuners>=2 or receiver",
    )
    group.addoption(
        "--dut-impact",
        choices=Impact.names(),
        default=Impact.SAFE.text,
        help="run tests up to this impact (default: safe)",
    )
    group.addoption(
        CONSENT,
        action="append",
        default=[],
        metavar="NAME",
        help="agree, for this run only, that this device is used although it is in use",
    )
    group.addoption(
        "--dut-repeat",
        type=int,
        default=1,
        metavar="N",
        help="repeat a test without a result at most N times (default: 1)",
    )
    group.addoption(
        "--dut-config",
        metavar="FILE",
        help="the file with devices (default: devices.yaml in the root directory of pytest)",
    )
    group.addoption(
        "--dut-secrets",
        metavar="FILE",
        help="a file outside git with NAME=value lines; the environment goes first",
    )
    group.addoption(
        "--dut-supply",
        metavar="FILE",
        help="begin no test during a power cut; FILE describes the UPS (default: do not look)",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "dut(*needs, prefer=[], impact=None, does='', actions=[]): "
        "what a test with the `dut` fixture needs, and how disruptive it is",
    )
    for module in ("screens.plugin", "both", "keyseq", "full_disk"):
        config.pluginmanager.import_plugin(f"dvb_testfarm.{module}")


# Before the first test


def is_ours(fixture):
    return getattr(fixture.func, "__module__", None) == __name__


def uses_dut(item):
    """Tell whether this test gets our `dut`, and not one that somebody else made."""
    info = getattr(item, "_fixtureinfo", None)
    for fixture in reversed(info.name2fixturedefs.get("dut", ()) if info else ()):
        if is_ours(fixture):
            return True
        if "dut" not in fixture.argnames:  # it does not build on ours either
            return False
    return False


def needs_of(item):
    nodes = item.listchain()
    pairs = [(-nodes.index(node), mark) for node, mark in item.iter_markers_with_node("dut")]
    try:
        return Needs.from_marks(pairs)
    except MarkError as error:
        raise MarkError(f"{item.nodeid}: {error}") from None


@pytest.hookimpl(tryfirst=True)  # before the terminal asks for the list of disruptive tests
def pytest_collection_finish(session):
    ours = [item for item in session.items if uses_dut(item)]
    for item in session.items:
        if any(mark.name == "dut" for mark in item.own_markers) and (
            "dut" not in getattr(item, "fixturenames", ())
        ):
            warnings.warn(
                pytest.PytestWarning(
                    f"{item.nodeid} has a `dut` mark but does not use the `dut` fixture;"
                    " the mark does nothing"
                ),
                stacklevel=1,
            )
    if ours:
        for item in ours:
            needs_of(item)
        if session.config.option.dut_supply:
            supply_of(session.config)  # a mistake in the file has to show before the first test
        get_farm(session.config)


def get_farm(config):
    """Read the configuration, once, and only when a test needs it."""
    if FARM not in config.stash:
        config.stash[FARM] = make_farm(config)
        if HIDDEN.active:
            cleaner = HIDDEN.in_logs()
            cleaner.__enter__()
            config.add_cleanup(lambda: cleaner.__exit__(None, None, None))
    return config.stash[FARM]


def make_farm(config):
    option = config.option
    if option.dut_repeat < 0:
        raise pytest.UsageError("--dut-repeat: must be 0 or more")
    typed = [str(argument).partition("=")[0] for argument in config.invocation_params.args]
    if option.dut_allow_in_use and CONSENT not in typed:
        raise pytest.UsageError(
            f"{CONSENT}: type it on the command line every time; it cannot be stored"
        )

    path = config.rootpath / "devices.yaml"
    if option.dut_config:
        path = config.invocation_params.dir / option.dut_config
    if option.dut_config or path.exists():
        devices = load_config(path)
    elif asked := asked_for(config):
        raise pytest.UsageError(
            f"{asked}: there is no devices.yaml in {path.parent}, the root directory of pytest;"
            " start pytest in the folder with devices.yaml, or name it with --dut-config=FILE"
        )
    else:
        devices = Config()

    store = read_secrets(option.dut_secrets, os.environ)
    places = build_places(devices, load_kinds(devices), store)
    for place in places:
        place.say = lambda text, name=place.device.name: say(config, f"{name}: {text}")
    known = [place.device.name for place in places]
    for flag, names in (("--dut", option.dut), (CONSENT, option.dut_allow_in_use)):
        for name in names:
            if known and name not in known:
                raise pytest.UsageError(
                    f"{flag}: no device {name} in devices.yaml; known: {', '.join(known)}"
                )
    wanted = Wanted(
        names=tuple(option.dut),
        labels=tuple(option.dut_label),
        needs=tuple(map(Need.parse, option.dut_need)),
        impact=Impact.from_text(option.dut_impact),
        in_use_ok=tuple(option.dut_allow_in_use),
    )
    return Farm(places, wanted)


def asked_for(config):
    """Return an option of ours that somebody gave, on the command line or in `addopts`."""
    default = {"dut_impact": Impact.SAFE.text, "dut_repeat": 1}
    for name, value in vars(config.option).items():
        if name.startswith("dut") and value and value != default.get(name):
            return "--" + name.replace("_", "-")
    return None


def pytest_report_collectionfinish(config, items):
    if FARM not in config.stash:
        return []
    lines = []
    for item in filter(uses_dut, items):
        needs = needs_of(item)
        if needs.impact is Impact.DISRUPTIVE <= config.stash[FARM].wanted.impact:
            lines.append(f"disruptive: {item.nodeid}: {needs.does}")
    return lines


# One test


def say(config, text):
    """Tell the user something now, whatever is captured."""
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    if reporter is None:
        return
    capture = config.pluginmanager.get_plugin("capturemanager")
    streams = sys.stdout, sys.stderr
    with capture.global_and_fixture_disabled() if capture else contextlib.nullcontext():
        reporter.write_line(HIDDEN.clean(text))
        reporter.flush()
    sys.stdout, sys.stderr = streams  # capturing again put its own back, not the clean ones


@pytest.fixture
def dut(request):
    """The device under test: a place that offers what the `dut` marks ask for."""
    config, item = request.config, request.node
    if hasattr(config, "workerinput"):
        pytest.fail(
            "a test with a device does not work with pytest-xdist yet; run it without -n",
            pytrace=False,
        )
    farm, needs = get_farm(config), needs_of(item)
    if needs.impact is not None:
        record(item, impact=needs.impact.text)
    wanted = pair.all_needs(item, needs)
    if config.option.dut_supply:
        supply_of(config).wait(disruptive=needs.impact is Impact.DISRUPTIVE)
    try:
        places = pair.choose_all(
            wanted, farm.places, farm.wanted, datetime.now(UTC), farm.set_aside
        )
    except NoPlace as error:
        pytest.skip(str(error))
    item.stash[pair.PLACES] = places
    devices = zip(places, wanted, ("", "other_"), strict=False)
    for place, each, prefix in sorted(devices, key=lambda device: pair.order(device[0])):
        begin(item, farm, place, each, prefix)
    return places[0]


def supply_of(config):
    if SUPPLY not in config.stash:
        config.stash[SUPPLY] = supply.Watch(supply.load(config.option.dut_supply))
    return config.stash[SUPPLY]


def begin(item, farm, place, needs, prefix=""):
    """Take one device for this test. The names of its properties start with `prefix`."""
    config = item.config

    def note(**properties):
        record(item, **{prefix + key: value for key, value in properties.items()})

    name = place.device.name
    note(place=name, kind=place.device.kind, model=place.device.model)
    note(system=place.system and place.system.name)
    if needs.impact is Impact.DISRUPTIVE:
        say(config, f"{item.nodeid} is disruptive and starts on {name}: {needs.does}")

    def attach(title, text):
        item.add_report_section("teardown", f"{title} of {name}" if prefix else title, text)

    visit = Visit(place, needs, item.nodeid, lambda text: say(config, text), attach)

    def finish():
        try:
            visit.finish()
        finally:
            farm.remarks += [(item.nodeid, name, text) for text in visit.remarks]
            if visit.unhealthy and name not in farm.set_aside:
                farm.set_aside[name] = visit.unhealthy
                say(config, f"{name} is set aside for the rest of this run: {visit.unhealthy}")

    # Before the start, so that a start that fails halfway is also cleaned up. Not
    # request.addfinalizer: pytest skips that one after Ctrl-C during the start.
    item.addfinalizer(finish)
    farm.used.add(name)
    versions = visit.start()
    note(**{key: versions.get(key) for key in VERSIONS})
    # Of what was added to it, such as a plugin.
    note(**{key: value for key, value in versions.items() if key.endswith(".commit")})


def record(item, **properties):
    item.user_properties += [
        (PREFIX + name, str(value)) for name, value in properties.items() if value is not None
    ]


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    """Run a test with a device; repeat it when there is no result."""
    if not uses_dut(item):
        return None
    limit = item.config.option.dut_repeat
    original = list(item.user_properties)
    repeated = []
    item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    while True:
        item.user_properties[:] = original
        item._report_sections.clear()  # what an earlier attempt left behind
        try:
            reports = runtestprotocol(item, log=False, nextitem=nextitem)
        except (KeyboardInterrupt, pytest.exit.Exception):
            log(item, interrupted(item), repeated)
            raise
        outcome, reason = verdict(reports)
        again = (
            outcome is Outcome.NO_RESULT
            and len(repeated) < limit
            and all(report.dut_repeat for report in reports if hasattr(report, "dut_repeat"))
        )
        if not again:
            break
        repeated.append(reason)
        # The same fault for every test, such as Docker that is off, is told in full once.
        first = item.config.stash.setdefault(TOLD, {}).setdefault(reason, item.nodeid)
        why = reason if first == item.nodeid else f"the same as {first}"
        say(
            item.config,
            f"{item.nodeid}: no result: {why}; trying again ({len(repeated)} of {limit})",
        )
    log(item, reports, repeated)
    item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True


def interrupted(item):
    """Clean up after Ctrl-C, and return the reports pytest does not make itself."""
    detail = "stopped before the test was done"
    try:
        item.session._setupstate.teardown_exact(None)
    except BaseException as error:  # the user wants to stop; do not lose the reason
        no_result = find_no_result(error)
        detail += f"; {no_result.detail if no_result else type(error).__name__}"
    no_result = NoResult(Reason.INTERRUPTED, detail)
    reports = []
    for when, outcome, longrepr in (
        ("setup", "failed", str(no_result)),
        ("teardown", "passed", None),
    ):
        reports.append(
            pytest.TestReport(
                nodeid=item.nodeid,
                location=item.location,
                keywords={},
                outcome=outcome,
                longrepr=longrepr,
                when=when,
                sections=[
                    (f"Captured {key} {phase}", text) for phase, key, text in item._report_sections
                ],
                user_properties=list(item.user_properties),
            )
        )
    reports[0].dut_no_result = (str(no_result.reason), detail)
    return HIDDEN.clean_all(reports)


def log(item, reports, repeated):
    """Pass the reports on to pytest, with what belongs to every result."""
    outcome, reason = verdict(reports)
    record(item, outcome=outcome, reason=reason or None, repeated_after="; ".join(repeated) or None)
    farm = item.config.stash.get(FARM, None)  # with the remarks of every attempt
    remarks = [text for test, _, text in farm.remarks if test == item.nodeid] if farm else []
    record(item, remarks="; ".join(remarks) or None)
    properties = HIDDEN.clean_all(list(item.user_properties))
    if outcome is Outcome.NO_RESULT:
        # One outcome per test: drop the phases that went well before it. pytest
        # writes <failure> for the test itself and <error> for what surrounds it.
        while reports[0].passed:
            del reports[0]
        if reports[0].when == "call":
            reports[0].when = "setup"
    if outcome in (Outcome.FAILED, Outcome.NO_RESULT):
        shown = {
            name.removeprefix(PREFIX): value
            for name, value in properties
            if name.startswith(PREFIX)
        }
        if outcome is Outcome.NO_RESULT:
            reason = shown.pop("reason", None)  # it is the line above this
            if repeated and shown.get("repeated_after") == "; ".join([reason] * len(repeated)):
                shown["repeated_after"] = "the same"
        about = "\n".join(f"{name}: {value}" for name, value in shown.items())
        first = next(report for report in reports if not report.passed)
        first.sections.append(("dut", about))
    for report in reports:
        report.user_properties = properties
        item.ihook.pytest_runtest_logreport(report=report)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    report = yield
    no_result = find_no_result(call.excinfo.value) if call.excinfo else None
    if no_result:
        report.outcome = "failed"  # also when the test is expected to fail
        if hasattr(report, "wasxfail"):
            del report.wasxfail
        report.dut_no_result = (str(no_result.reason), no_result.detail)
        report.dut_repeat = no_result.repeat
    return HIDDEN.clean_all(report)


# What pytest shows


def pytest_report_teststatus(report):
    if hasattr(report, "dut_no_result"):
        return "no result", "N", ("NO RESULT", {"yellow": True})
    return None


def pytest_terminal_summary(terminalreporter):
    show_remarks(terminalreporter)
    reports = terminalreporter.stats.get("no result", [])
    if not reports:
        return
    terminalreporter.section("no result")
    told = {}
    for report in reports:
        reason = ": ".join(report.dut_no_result)
        first = told.setdefault(reason, report.nodeid)
        why = reason if first == report.nodeid else f"the same as {first}"
        terminalreporter.write_line(f"{report.nodeid}: {why}")
        for title, text in report.sections:
            if first != report.nodeid and title.startswith("Captured error in "):
                continue  # where it went wrong is above, too
            terminalreporter.write_sep("-", title)
            terminalreporter.write_line(text.rstrip("\n"))


def show_remarks(terminalreporter):
    farm = terminalreporter.config.stash.get(FARM, None)
    if not farm or not farm.remarks:
        return
    terminalreporter.section("device remarks")
    for test, device, text in farm.remarks:
        terminalreporter.write_line(HIDDEN.clean(f"{test}: {device}: {text}"))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session):
    try:
        return (yield)
    finally:
        farm = session.config.stash.get(FARM, None)
        for place in farm.places if farm else ():
            if place.device.name not in farm.used:
                continue
            try:
                place.close()
            except (Exception, NoResult) as error:
                why = f"{error.reason}: {error.detail}" if isinstance(error, NoResult) else error
                say(session.config, f"error: closing {place.device.name} failed: {why}")
                if session.exitstatus == pytest.ExitCode.OK:
                    session.exitstatus = pytest.ExitCode.TESTS_FAILED


# Secrets in output that is not part of a report


@contextlib.contextmanager
def clean_streams():
    """Clean what a test prints, also when pytest does not capture it."""
    if not HIDDEN.active:
        yield
        return
    mine = {}
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        while isinstance(stream, CleanStream):
            stream = stream.stream
        mine[name] = CleanStream(stream, HIDDEN)
        setattr(sys, name, mine[name])
    try:
        yield
    finally:
        for name, stream in mine.items():
            if getattr(sys, name) is stream:
                setattr(sys, name, stream.stream)


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_runtest_setup(item):
    with clean_streams():
        return (yield)


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_runtest_call(item):
    with clean_streams():
        return (yield)


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_runtest_teardown(item, nextitem):
    with clean_streams():
        return (yield)


@pytest.hookimpl(tryfirst=True)
def pytest_warning_recorded(warning_message):
    text = str(warning_message.message)
    if HIDDEN.clean(text) != text:
        warning_message.message = pytest.PytestWarning(HIDDEN.clean(text))


@pytest.hookimpl(tryfirst=True)
def pytest_internalerror(excrepr):
    HIDDEN.clean_all(excrepr)
