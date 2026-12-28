# SPDX-License-Identifier: GPL-2.0-or-later
"""The sweep itself, in a very small enigma2 that lives in this process."""

import json
import sys
import types

import pytest

from dvb_testfarm.findings import sweep_inside as inside

NAMES = ("KEY_OK", "KEY_EXIT", "KEY_1", "KEY_BLUE")


ACTION_MAP = """
class ActionMap:
    def action(self, context, action):
        if action in self.actions:
            self.actions[action]()
        return 1

class NumberActionMap(ActionMap):
    def action(self, contexts, action):
        return ActionMap.action(self, contexts, action)
"""


class Actions:
    """Gives a key to the open screen, like the C++ of enigma2."""

    def __init__(self, session):
        self.session = session
        self.pressed = []

    def keyPressed(self, device, code, flag):
        name = NAMES[code]
        self.pressed.append((type(self.session.current_dialog).__name__, name, flag))
        if flag == inside.MAKE and self.session.in_exec:
            screen = self.session.current_dialog
            screen.map.action("Any", name)


class Screen(dict):
    title = "x"
    keys = ()

    def __init__(self, session):
        self.session = session
        self.map = sys.modules["Components.ActionMap"].ActionMap()
        self.map.actions = {"KEY_EXIT": self.close, **{k: getattr(self, k) for k in self.keys}}

    def close(self):
        self.session.close()

    def hide(self): ...

    def doClose(self): ...

    def execEnd(self): ...


class Lines:
    def __init__(self, *lines):
        self.list = list(lines)
        self.index = 0

    def getCurrent(self):
        return self.list[self.index]


class Picture(Screen):
    def close(self): ...


class Good(Screen):
    keys = ("KEY_BLUE",)

    def KEY_BLUE(self):
        self.session.open(Hidden)


class Hidden(Screen):
    """Only opens from another screen."""

    keys = ("KEY_1",)

    def KEY_1(self):
        raise KeyError("one")


class List(Screen):
    keys = ("KEY_OK",)

    def __init__(self, session):
        super().__init__(session)
        self["list"] = Lines(("text", 1), ("text", 2), ("a line without more",))

    def KEY_OK(self):
        assert len(self["list"].getCurrent()) == 2


class Stays(Screen):
    """Does not close with EXIT, nor with OK."""

    def close(self): ...


class Broken(Screen):
    def __init__(self, session):
        raise ValueError("cannot open")


class NeedsMore(Screen):
    def __init__(self, session, what):
        super().__init__(session)


class Session:
    in_exec = True
    summary = None

    def __init__(self):
        self.summary_stack, self.dialog_stack = [], []
        self.delay_timer = types.SimpleNamespace(stop=lambda: None)
        self.current_dialog = Picture(self)

    def open(self, kind):
        dialog = kind(self)
        self.dialog_stack.append((self.current_dialog, True))
        self.current_dialog = dialog

    def close(self):
        self.current_dialog = self.dialog_stack.pop()[0]

    def execBegin(self, first):
        self.in_exec = True


@pytest.fixture
def small(monkeypatch, tmp_path):
    """Return a function that does a whole sweep and tells what it wrote down."""

    timers = []

    class Timer:
        def __init__(self):
            self.callback = []
            timers.append(self)

        def start(self, milliseconds, once):
            self.started = True

    def module(name, **content):
        made = types.ModuleType(name)
        vars(made).update(content)
        monkeypatch.setitem(sys.modules, name, made)
        return made

    module("Components")
    exec(ACTION_MAP, vars(module("Components.ActionMap")))
    screens = module("small_screens")
    for kind in (Good, List, Stays, Broken, NeedsMore, Picture, Hidden):
        setattr(screens, kind.__name__, kind)
    session = Session()
    actions = Actions(session)
    module("enigma", eTimer=Timer, eActionMap=types.SimpleNamespace(getInstance=lambda: actions))
    module("keyids", KEYIDS={name: number for number, name in enumerate(NAMES)})
    monkeypatch.setitem(sys.modules, inside.HOME, None)

    def run(*names, **more):
        state = {
            **{"keys": ["ok", "exit", "1", "blue", "long blue", "nothing"], "avoid": "zzz"},
            **{"each": 1, "most": 8, "deep": 1, "late": 0, "position": 0, "pressed": 0},
            **{"taken": 0, "seen": [], "opened": {}, "done": False},
            "todo": [[f"class small_screens {name}"] for name in names],
            **more,
        }
        (tmp_path / "state").write_text(json.dumps(state))
        inside.begin(session, str(tmp_path))
        for _ in range(100_000):
            timer = timers[-1]
            timer.started = False
            timer.callback[0]()
            if not timer.started:
                break
        found = tmp_path / "found"
        lines = found.read_text().splitlines() if found.exists() else []
        return json.loads((tmp_path / "state").read_text()), [json.loads(line) for line in lines]

    run.session, run.actions = session, actions
    return run


def test_a_screen_that_only_opens_from_another(small):
    state, found = small("Good")

    assert state["done"] and state["todo"] == []
    assert state["opened"] == {
        "class small_screens Good": "Good",
        "class small_screens Good > /blue": "Hidden",
    }
    assert {(tuple(line["path"][1:]), line["key"]) for line in found} == {(("/blue",), "1")}
    assert "KeyError: 'one'" in found[0]["error"]
    assert type(small.session.current_dialog) is Picture


def test_every_kind_of_line(small):
    _, found = small("List")

    # The third line is another kind; the second one is like the first.
    assert [(line["row"], line["key"]) for line in found] == [(2, "ok")]
    assert "AssertionError" in found[0]["error"]


def test_a_screen_that_does_not_close_is_taken_away(small):
    state, found = small("Stays", "Good")

    assert state["taken"] > 0
    assert found[-1]["key"] == "1"  # it went on with the next one
    assert "class small_screens Good" in state["opened"]


def test_a_screen_that_does_not_open(small):
    state, found = small("Broken")

    assert [(line["key"], "cannot open" in line["error"]) for line in found] == [("open", True)]
    assert state["opened"] == {}


def test_an_error_of_the_sweep_does_not_end_it(small, monkeypatch):
    def fail(*words):
        raise RuntimeError("our own fault")

    monkeypatch.setattr(inside, "rows_to_try", fail)

    state, found = small("Good")

    assert ["our own fault" in line["broken"] for line in found] == [True]
    assert state["done"]
    assert type(small.session.current_dialog) is Picture


def test_it_goes_on_after_the_last_key(small):
    small("Good", position=3)

    keys = [name for screen, name, flag in small.actions.pressed if screen == "Good" and not flag]
    assert keys[0] == "KEY_BLUE"


def test_long_keys(small):
    small("Good")

    flags = [flag for screen, name, flag in small.actions.pressed if name == "KEY_BLUE"]
    assert inside.LONG in flags


@pytest.mark.parametrize(
    "kind, only", [(Good, True), (NeedsMore, False), (List, True), (int, False)]
)
def test_what_needs_only_a_session(kind, only):
    assert inside.needs_only_session(kind) is only


def test_setup_keys_and_modules(tmp_path):
    for name in ("Screens/A.py", "Screens/__init__.py", "Screens/deep/B.pyc", "Other/C.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()

    assert list(inside.modules(str(tmp_path), ["Screens"])) == ["Screens.A", "Screens.deep.B"]
