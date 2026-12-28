# SPDX-License-Identifier: GPL-2.0-or-later
"""The connection point for places: what a place must be able to do.

A place is somewhere a test can run: enigma2 on the pc, an image in a container,
a receiver. For every test the core calls, in this order:

    prepare, health, versions, snapshot, (the test), logs, restore, compare, release

`release` is always called, also when `prepare` failed. `logs` is called when
`prepare` worked, `restore` and `compare` when `snapshot` worked. A step that
fails does not stop the steps after the test, and neither does Ctrl-C. `remarks`
comes right after `logs`.
"""

import dataclasses
import traceback
from abc import ABC, abstractmethod
from importlib.metadata import entry_points

from ..compat.models import model_properties
from ..config import ConfigError
from ..modules import plugs
from ..outcome import NoResult, Reason
from ..secrets import HIDDEN, Secret, SecretError
from ..systems import DEFAULT, registry

GROUP = "dvb_testfarm.places"
OWN_PACKAGE = "dvb-testfarm"


@dataclasses.dataclass(frozen=True)
class Result:
    """What a command on the device answered."""

    code: int
    stdout: str
    stderr: str


class ForbiddenAction(Exception):
    """A test does something that devices.yaml forbids for this device."""


class Place(ABC):
    """One device from devices.yaml. The test gets it as `dut`.

    There is one object for the whole run. Raise NoResult when the test farm
    goes wrong, with the reason. Another exception in one of the steps becomes
    NoResult as well, but in a method that the test calls it means: failed.
    """

    # Whether this is somebody's real receiver. A place that forgets to say so
    # is treated with the most care.
    receiver = True

    # The settings this kind of place knows, with their type: str, int, float,
    # bool, list or Secret. All of them are optional; check in `prepare`.
    settings = {}

    # The system that runs here; None when what this kind tests is no client system.
    # A kind that always runs the same one says so here.
    system = None
    # Whether `system` in devices.yaml chooses it, for a kind that can work with any.
    any_system = False

    def __init__(self, device):
        self.device = device
        if self.any_system:
            self.system = registry.load(device.system or DEFAULT)
        elif self.system is None:
            self.system = registry.of_kind(device.kind)
        self.missing = []  # secrets without a value; such a place is not used

    def __repr__(self):
        return f"<{type(self).__name__} {self.device.name}>"

    def say(self, text):  # noqa: B027 - see the text
        """Tell the user something right away, such as why a step takes minutes.

        The core replaces this by a function that also works while pytest
        captures the output. Outside pytest there is nobody to tell it to.
        """

    # Choosing. Do not contact the device here.

    def properties(self):
        """Return the properties this place has by itself, such as {"skins": True}."""
        return {}

    @property
    def offered(self):
        """All properties. What devices.yaml says wins from the place, and that from the model."""
        return {
            **model_properties(self.device.model),
            **self.properties(),
            **self.device.properties,
            "kind": self.device.kind,
            "model": self.device.model,
            "receiver": self.receiver,
            "system": self.system and self.system.name,
        }

    def has(self, need):
        """Tell whether this place offers what a test needs.

        Extend it for a place that can make something on request, such as any
        commit. `prepare` gets the same needs.
        """
        return need.fits(self.offered)

    def why_not(self, need):
        """Return why this kind of place can never offer a need, or an empty text."""
        return ""

    # Before the test.

    @abstractmethod
    def prepare(self, needs, test):
        """Get hold of the device and make it ready; `test` is the name of the test.

        Wait for at most `self.device.max_wait` seconds, then raise
        NoResult(Reason.BUSY, "by whom and until when").
        """

    def identity(self):
        """Return a text that is another one when this place tests something else.

        It is about what the settings point at, such as the commit of a plugin. None
        means: only the device itself knows. Do not contact the device here.
        """
        return None

    @abstractmethod
    def health(self):
        """Return a list of problems, as text; an empty list means healthy."""

    def recover(self):
        """Try to make the device healthy, for `on_unhealthy: recover`."""
        raise NotImplementedError("this kind of place cannot recover")

    def versions(self):
        """Return what is being tested: version, commit, image, drivers, as far as known.

        `commit` is that of enigma2. For something that was added to it, such as
        a plugin, there is `NAME.commit`.
        """
        return {}

    @abstractmethod
    def snapshot(self):
        """Record the state and return what `restore` and `compare` need."""

    # After the test.

    def logs(self):
        """Return the logs of this test as {name: text}."""
        return {}

    def remarks(self):
        """Return what somebody has to know although the test passed, as a list of texts.

        Such as a new error in the logs. It does not change the outcome.
        """
        return []

    @abstractmethod
    def restore(self, before):
        """Put back the state that `snapshot` returned."""

    @abstractmethod
    def compare(self, before):
        """Return what still differs from `snapshot`, as a list of names."""

    @abstractmethod
    def release(self):
        """Let go of the device. Harmless when this run does not hold it."""

    def close(self):  # noqa: B027 - not every place has something to clean up
        """Clean up at the end of the run, if this place was used."""

    # For the test. These three are the same at every place, so that one test can
    # run anywhere. Raise NoResult(Reason.CONNECTION, ...) when the device is lost.

    def run(self, command, timeout=30):
        """Run a command, given as a list of words, and return a Result.

        Another exit code than 0 is an answer, not an error. After `timeout`
        seconds it raises TimeoutError.
        """
        raise NotImplementedError(f"{self.device.kind} cannot run a command")

    def read(self, path):
        """Return the content of a file on the device as bytes, or raise FileNotFoundError."""
        raise NotImplementedError(f"{self.device.kind} cannot read a file")

    def write(self, path, data):
        """Write bytes to a file on the device. `restore` must put back what was there."""
        raise NotImplementedError(f"{self.device.kind} cannot write a file")

    # The program that is tested, whatever system it is.

    def stop_program(self):
        """Stop the program."""
        self._of_enigma2("stop_enigma2")

    def start_program(self):
        """Start it, and wait until it runs."""
        self._of_enigma2("start_enigma2")

    def _of_enigma2(self, name):
        """Call the older name, for a place that has only that one."""
        method = getattr(self, name, None)
        if method is None:
            raise NotImplementedError(f"{self.device.kind} cannot stop and start its program")
        method()

    def check_allowed(self, action):
        """Call this before an action that devices.yaml can forbid."""
        if action in self.device.forbidden:
            raise ForbiddenAction(
                f"{self.device.name} forbids {action}; name it in the mark of the test:"
                f' actions=["{action}"]'
            )

    def check_change(self, what):
        """Call this before something that a safe test may not do on a receiver.

        Only a receiver objects: what else there is, is made for one test.
        """
        return None


def load_kinds(config, entries=None):
    """Return the kinds of places by name. Those of others only when enabled."""
    if entries is None:
        entries = entry_points(group=GROUP)
    own, others = {}, {}
    for entry in entries:
        if entry.dist is not None and entry.dist.name == OWN_PACKAGE:
            own[entry.name] = entry
        else:
            others.setdefault(entry.name, []).append(entry)

    elsewhere = {**registry.sort()[1], **plugs.others()}
    kinds = {name: entry.load() for name, entry in own.items()}
    for index, name in enumerate(config.enable):
        if name in own:
            continue
        if name not in others:
            if name in elsewhere:  # `check` looks at those
                continue
            raise ConfigError(f"enable[{index}]", "is not installed")
        if len(others[name]) > 1:
            raise ConfigError(f"enable[{index}]", "is offered by more than one package")
        kinds[name] = others[name][0].load()

    for device in config.devices:
        path = f"devices.{device.name}.kind"
        if device.kind in kinds:
            continue
        if device.kind in others:
            package = getattr(others[device.kind][0].dist, "name", "unknown")
            raise ConfigError(
                path, f"comes from the package {package}; allow it with `enable: [{device.kind}]`"
            )
        raise ConfigError(path, f"unknown kind; known: {', '.join(sorted(kinds)) or 'none yet'}")
    registry.check(config)
    plugs.check(config)
    return kinds


def build_places(config, kinds, store):
    registry.check(config)
    plugs.check(config)
    return [build_place(device, kinds[device.kind], store) for device in config.devices]


TYPE_NAMES = {
    str: "text",
    int: "a whole number",
    float: "a number",
    bool: "true or false",
    list: "a list",
}


def build_place(device, kind, store):
    values, missing, settings = {}, [], kind.settings
    if kind.any_system:
        settings = {**settings, **registry.load(device.system or DEFAULT).settings}
    elif device.system is not None:
        raise ConfigError(
            f"devices.{device.name}.system",
            f"a device of the kind {device.kind} has no system to choose",
        )
    for name, value in device.settings.items():
        path = f"devices.{device.name}.settings.{name}"
        if name not in settings:
            known = ", ".join(settings) or "none"
            raise ConfigError(path, f"unknown setting for {device.kind}; known: {known}")
        wanted = settings[name]
        if isinstance(value, Secret):
            if wanted is not Secret:
                raise ConfigError(path, "is not a secret; write the value itself")
            value = Secret(value.name, store.get(value.name))
            if value.found:
                try:
                    HIDDEN.add(value.reveal())
                except SecretError as error:
                    raise ConfigError(path, str(error)) from None
            else:
                missing.append(f"settings.{name}")
        elif wanted is Secret:
            raise ConfigError(path, "is a secret; write {secret: NAME}, not the value")
        else:
            allowed = (int, float) if wanted is float else wanted
            if not isinstance(value, allowed) or (isinstance(value, bool) and wanted is not bool):
                raise ConfigError(path, f"must be {TYPE_NAMES[wanted]}")
        values[name] = value
    place = kind(dataclasses.replace(device, settings=values))
    place.missing = missing
    return place


class Visit:
    """One test at one place: everything before and after it."""

    def __init__(self, place, needs, test, say, attach):
        self.place = place
        self.needs = needs
        self.test = test
        self.say = say  # tells the user something right away
        self.attach = attach  # adds a (title, text) to the report
        self.unhealthy = None  # why the device must be set aside
        self.remarks = []
        self._prepared = self._recorded = False
        self._before = None

    def _step(self, name, *arguments):
        try:
            return getattr(self.place, name)(*arguments)
        except Exception as error:
            self.attach(f"error in {name}", traceback.format_exc())
            raise NoResult(
                Reason.ERROR,
                f"{self.place.device.name}: {name} failed: {type(error).__name__}: {error}",
            ) from error

    def start(self):
        """Do everything before the test and return the versions."""
        self._step("prepare", self.needs, self.test)
        self._prepared = True
        self._check_health()
        versions = self._step("versions")
        self._before = self._step("snapshot")
        self._recorded = True
        return versions

    def _problems(self):
        try:
            return list(self.place.health())
        except Exception as error:
            return [f"the check itself failed: {type(error).__name__}: {error}"]

    def _check_health(self):
        problems = self._problems()
        name, policy = self.place.device.name, self.place.device.on_unhealthy
        if problems and policy == "recover":
            self.say(f"{name} is not healthy ({'; '.join(problems)}); trying to recover")
            self._recover(problems)
            problems = self._problems()
        if not problems:
            return
        text = "; ".join(problems)
        if policy == "warn":
            self.say(f"warning: {name} is not healthy: {text}")
            self.attach("health", text)
            return
        self.unhealthy = text
        raise NoResult(Reason.UNHEALTHY, f"{name}: {text}")

    def _recover(self, problems):
        try:
            self.place.recover()
        except Exception as error:
            problems.append(f"recovery failed: {type(error).__name__}: {error}")
            self.unhealthy = "; ".join(problems)
            raise NoResult(
                Reason.UNHEALTHY, f"{self.place.device.name}: {self.unhealthy}"
            ) from error

    def finish(self):
        """Do everything after the test. Every step gets its turn, whatever happens."""
        problems, interrupt = [], None
        steps = []
        if self._prepared:
            steps += [self._fetch_logs, self._fetch_remarks]
        if self._recorded:
            steps += [self._restore, self._compare]
        steps.append(self._release)
        for step in steps:
            try:
                step(problems)
            except Exception as error:
                self.attach(f"error in {step.__name__.strip('_')}", traceback.format_exc())
                problems.append(
                    f"{step.__name__.strip('_')} failed: {type(error).__name__}: {error}"
                )
            except NoResult as error:
                problems.append(f"{step.__name__.strip('_')} failed: {error.detail}")
            except BaseException as error:  # Ctrl-C again: skip this step only
                problems.append(f"{step.__name__.strip('_')} was interrupted")
                interrupt = error
        if problems:
            self.unhealthy = "; ".join(problems)
            if interrupt:
                self.say(f"{self.place.device.name} may not be as it was: {self.unhealthy}")
        if interrupt:
            raise interrupt
        if problems:
            raise NoResult(Reason.NOT_RESTORED, f"{self.place.device.name}: {self.unhealthy}")

    def _fetch_logs(self, problems):
        try:
            for name, text in self.place.logs().items():
                self.attach(f"device log {name}", text)
        except (Exception, NoResult) as error:  # a missing log does not spoil the result
            self.say(f"warning: no logs from {self.place.device.name}: {error}")
            self.attach("device log", f"not available: {error}")

    def _fetch_remarks(self, problems):
        try:
            self.remarks += self.place.remarks()
        except (Exception, NoResult) as error:
            self.say(f"warning: no remarks from {self.place.device.name}: {error}")

    def _restore(self, problems):
        self.place.restore(self._before)

    def _compare(self, problems):
        if differences := list(self.place.compare(self._before)):
            problems.append(f"differs from before the test: {', '.join(differences)}")

    def _release(self, problems):
        self.place.release()
