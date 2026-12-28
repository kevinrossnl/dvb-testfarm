# SPDX-License-Identifier: GPL-2.0-or-later
"""The part of sweep.py that runs inside enigma2: open every screen, press every key.

It works in small steps on a timer, so that enigma2 itself goes on in between. What
it did last is always in a file: enigma2 may end at any key.
"""

import importlib
import inspect
import json
import os
import re
import sys
import traceback
import types

HOME = "dvb_testfarm_sweep"  # where the running sweep is kept between two questions
STEP = 15  # milliseconds between two steps
PATIENCE = 60  # steps to wait for a screen that listens to keys
EXITS = 10  # times EXIT, before the screens are taken away
REMOTE = "dreambox advanced remote control (native)"
MAKE, BREAK, LONG = 0, 1, 3
CAUGHT = """
def action(self, contexts, action):
    return sweep_call({name!r}, self, contexts, action)
"""
FIRST = "picture"  # the screen that is always there, without a menu


# What there is to open


def modules(python, folders):
    for folder in folders:
        for path, _, files in sorted(os.walk(os.path.join(python, folder))):
            for name in sorted(files):
                # A script does its work when it is imported, such as minutes of searching.
                if name.split(".")[0].endswith("_extractor"):
                    continue
                if name.endswith((".py", ".pyc")) and name.split(".")[0] != "__init__":
                    parts = os.path.relpath(path, python).split(os.sep) + [name.split(".")[0]]
                    if "__pycache__" not in parts:
                        yield ".".join(parts)


def needs_only_session(screen):
    """Tell whether a screen opens without anything but the session."""
    try:
        wanted = list(inspect.signature(screen.__init__).parameters.values())[1:]
    except (TypeError, ValueError):
        return False
    must = [p for p in wanted if p.default is p.empty and p.kind in (0, 1, 3)]
    return len(must) == 1 and must[0].name == "session"


def setup_keys():
    """Return the names of all screens with settings."""
    try:
        from Screens.Setup import setupDom
    except ImportError:
        from Components.Setup import setupDom
    dom = setupDom() if callable(setupDom) else setupDom
    return sorted({node.get("key") for node in dom.iter("setup") if node.get("key")})


def menu_names():
    import Screens.Menu as module

    dom = module.menuDom() if hasattr(module, "menuDom") else module.mdom
    root = dom.getroot() if hasattr(dom, "getroot") else dom
    return sorted({node.get("key") for node in root.iter("menu") if node.get("key")})


def everything(python, avoid):
    """Return every way to open a screen, and what could not be looked at."""
    from Components.PluginComponent import plugins
    from Plugins.Plugin import PluginDescriptor
    from Screens.Screen import Screen

    found, trouble = {FIRST: 1}, {}
    for name in modules(python, ("Screens", "Plugins")):
        if name.startswith("Plugins.Extensions.DvbTestfarm"):
            continue
        try:
            module = importlib.import_module(name)
        except BaseException as error:
            trouble[name] = f"{type(error).__name__}: {error}"
            continue
        for part, kind in sorted(vars(module).items()):
            if (
                isinstance(kind, type)
                and issubclass(kind, Screen)
                and kind.__module__ == name
                and needs_only_session(kind)
                and not re.search(avoid, part)
            ):
                found[f"class {name} {part}"] = 1
    for what, names in (("setup", setup_keys), ("menu", menu_names)):
        try:
            found.update(dict.fromkeys(f"{what} {name}" for name in names()))
        except Exception as error:
            trouble[what] = f"{type(error).__name__}: {error}"
    for plugin in plugins.getPlugins(
        [PluginDescriptor.WHERE_PLUGINMENU, PluginDescriptor.WHERE_EXTENSIONSMENU]
    ):
        if not re.search(avoid, str(plugin.name)):
            found[f"plugin {plugin.name}"] = 1
    return {"screens": list(found), "trouble": trouble}


def open_it(session, way):
    kind, _, rest = way.partition(" ")
    if way == FIRST:
        return
    if kind == "class":
        module, name = rest.split(" ")
        kind = getattr(importlib.import_module(module), name)
        more = {}
        if "infobar" in inspect.signature(kind.__init__).parameters:
            from Screens.InfoBar import InfoBar

            more["infobar"] = InfoBar.instance  # not required, but no screen does without
        session.open(kind, **more)
    elif kind == "setup":
        from Screens.Setup import Setup

        session.open(Setup, rest)
    elif kind == "menu":
        import Screens.Menu as module

        if hasattr(module, "findMenu"):
            session.open(module.Menu, module.findMenu(rest))
        else:
            root = module.mdom.getroot()
            node = next(node for node in root.iter("menu") if node.get("key") == rest)
            session.open(module.Menu, node)
    elif kind == "plugin":
        from Components.PluginComponent import plugins
        from Plugins.Plugin import PluginDescriptor

        places = [PluginDescriptor.WHERE_PLUGINMENU, PluginDescriptor.WHERE_EXTENSIONSMENU]
        plugin = next(p for p in plugins.getPlugins(places) if str(p.name) == rest)
        plugin(session=session)


# The lines of a list


def lists_of(dialog):
    for name, part in dialog.items():
        lines = getattr(part, "list", None)
        if isinstance(lines, (list, tuple)) and lines and hasattr(part, "getCurrent"):
            yield name, part, lines


def shape(line):
    """Return what kind of line this is. Lines of one kind behave alike."""
    if isinstance(line, (list, tuple)):
        return f"{len(line)}:" + ",".join(type(item).__name__ for item in line[:4])
    return type(line).__name__


def rows_to_try(dialog, each, most):
    """Return the numbers of some lines: `each` of every kind. None is 'as it opened'."""
    rows, seen = [None], {}
    for _, _, lines in lists_of(dialog):
        for number, line in enumerate(lines):
            kind = shape(line)
            seen[kind] = seen.get(kind, 0) + 1
            if seen[kind] <= each and number and len(rows) < most:
                rows.append(number)
        break
    return rows


def choose(dialog, row):
    for _, part, lines in lists_of(dialog):
        if row >= len(lines):
            return
        instance = getattr(part, "instance", None)
        if instance is not None and hasattr(instance, "moveSelectionTo"):
            instance.moveSelectionTo(row)
        elif hasattr(part, "setIndex"):
            part.setIndex(row)
        else:
            part.index = row
        return


# The sweep


class Sweep:
    def __init__(self, session, work, state):
        from enigma import eActionMap, eTimer
        from keyids import KEYIDS

        self.session, self.work, self.state = session, work, state
        self.keyids, self.actions = KEYIDS, eActionMap.getInstance()
        self.base = session.current_dialog
        self.keys = [key for key in state["keys"] if f"KEY_{key.split()[-1].upper()}" in KEYIDS]
        self.front = session.summary, list(session.summary_stack)  # on the front display
        self.error = None  # what an action raised just now
        self.moves = self.walk()
        self.catch()
        if state["late"]:
            self.slow_programs()
        self.timer = eTimer()
        call = getattr(self.timer, "callback", None)
        call.append(self.step)
        self.timer.start(STEP, True)

    def catch(self):
        """Keep errors in actions for ourselves, or enigma2 shows them for ten seconds.

        C++ knows the function that it calls, and ends enigma2 when it gets another
        one back. So the function stays the same, and only what it does changes.
        """
        import Components.ActionMap as module

        originals = module.__dict__.setdefault("sweep_originals", {})
        for name in ("ActionMap", "NumberActionMap"):
            function = vars(getattr(module, name))["action"]
            if name not in originals:
                originals[name] = types.FunctionType(function.__code__, function.__globals__)
                place = {}
                exec(CAUGHT.format(name=name), place)
                function.__code__ = place["action"].__code__

        def call(name, *words):
            try:
                return originals[name](*words)
            except Exception:
                if self.error is None:
                    self.error = traceback.format_exc()
                return 1

        module.sweep_call = call

    def save(self, **more):
        self.state.update(more)
        new = self.work + "/state.new"
        with open(new, "w") as file:
            json.dump(self.state, file)
        os.replace(new, self.work + "/state")

    def note(self, **line):
        with open(self.work + "/found", "a") as file:
            file.write(json.dumps(line) + "\n")

    def step(self):
        try:
            next(self.moves)
        except StopIteration:
            self.save(done=True)
            return
        except Exception:
            # Our own fault. Go on with the next screen, or this one would come again.
            self.note(broken=traceback.format_exc())
            self.state["todo"][:1] = []
            self.state["position"] = 0
            self.take_away()
            self.moves = self.walk()
        self.timer.start(STEP, True)

    # One screen after the other

    def walk(self):
        state = self.state
        while state["todo"]:
            path = state["todo"][0]
            yield from (self.leave_early(path) if state["late"] else self.explore(path))
            state["todo"].pop(0)
            self.save(position=0)

    def report(self, path, row, key):
        error, self.error = self.error, None
        if error:
            self.note(path=path, row=row, key=key, error=error)
        return bool(error)

    def slow_programs(self):
        """Let every program that enigma2 starts for a screen take some seconds more."""
        import Components.Console as module

        original, late = module.Console.ePopen, self.state["late"]

        def slowly(console, command, *words, **more):
            if isinstance(command, str):
                command = f"sleep {late}; {command}"
            else:  # the program, its name, its words
                script = f'sleep {late}; program=$1; shift 2; exec "$program" "$@"'
                command = ["/bin/sh", "/bin/sh", "-c", script, "sh", *command]
            return original(console, command, *words, **more)

        module.Console.ePopen = slowly

    def leave_early(self, path):
        """Open a screen, leave it before its programs answer, and wait for their answers."""
        self.save(at=[path, None, "open, leave at once, wait"])
        target = yield from self.reach(path)
        failed = self.report(path, None, "open")
        if target is not None and not failed:
            self.state["opened"][" > ".join(path)] = type(target).__name__
        yield from self.go_home()
        for _ in range((self.state["late"] + 1) * 1000 // STEP):
            yield

    def explore(self, path):
        """Press every key on every kind of line of the screen at the end of this path."""
        state = self.state
        self.save(at=[path, None, "open"])
        target = yield from self.reach(path)
        if self.report(path, None, "open") or target is None:
            yield from self.go_home()
            return
        name = type(target).__name__
        state["opened"][" > ".join(path)] = name
        rows = rows_to_try(target, state["each"], state["most"])
        cases = [(row, key) for row in rows for key in self.keys]
        while state["position"] < len(cases):
            row, key = cases[state["position"]]
            if self.session.current_dialog is not target or not self.session.in_exec:
                yield from self.go_home()
                for _ in range(3):
                    target = yield from self.reach(path)
                    self.error = None
                    if target is not None:
                        break
                    yield from self.go_home()
                else:
                    self.note(broken=f"cannot open {path} again")
                    return
            self.save(at=[path, row, key])
            with open(self.work + "/at", "w") as file:
                json.dump([path, row, key], file)
            if row is not None:
                try:
                    choose(target, row)
                except Exception:
                    pass
                yield
            self.press(key)
            yield
            yield from self.settle()
            state["position"] += 1
            state["pressed"] += 1
            if self.report(path, row, key):
                self.take_away()
                continue
            opened = self.session.current_dialog
            if opened is not target and opened is not self.base and self.session.in_exec:
                self.follow(path, row, key, opened)
        yield from self.go_home()

    def follow(self, path, row, key, opened):
        """Look at a screen later that only opens from here."""
        kind = type(opened)
        label = f"{kind.__module__}.{kind.__name__}"
        if kind.__name__.startswith(("Message", "Choice", "Input", "Setup", "Menu")):
            label += f" {type(self.session.dialog_stack[-1][0]).__name__}"
        if (
            len(path) <= self.state["deep"]
            and label not in self.state["seen"]
            and not re.search(self.state["avoid"], label)
        ):
            self.state["seen"].append(label)
            self.state["todo"].append([*path, f"{'' if row is None else row}/{key}"])

    def reach(self, path):
        """Open a screen and go on from there, and return the last one."""
        before = self.session.current_dialog
        try:
            open_it(self.session, path[0])
        except Exception:
            self.error = self.error or traceback.format_exc()
            return None
        yield
        yield from self.settle()
        for step in path[1:]:
            row, _, key = step.partition("/")
            if row:
                choose(self.session.current_dialog, int(row))
                yield
            self.press(key)
            yield
            yield from self.settle()
        found = self.session.current_dialog
        return None if found is before and path != [FIRST] else found

    def settle(self):
        """Wait until a screen listens to keys."""
        for _ in range(PATIENCE):
            if self.session.in_exec:
                return
            yield

    def press(self, key):
        code = self.keyids[f"KEY_{key.split()[-1].upper()}"]
        for flag in (MAKE, LONG, BREAK) if key.startswith("long ") else (MAKE, BREAK):
            self.actions.keyPressed(REMOTE, code, flag)

    def go_home(self):
        for number in range(EXITS):
            if self.session.current_dialog is self.base and self.session.in_exec:
                self.error = None
                return
            if not self.session.in_exec:
                break
            # A question such as "leave without saving?" does not go away with EXIT.
            self.press("ok" if number % 3 == 2 else "exit")
            if self.error:
                current = self.state.get("at") or [[], None, ""]
                self.report(*current[:2], f"{current[2]}, then leave")
                break
            yield
            yield from self.settle()
        self.take_away()
        yield

    def take_away(self):
        """Remove all screens but the first one, without asking them."""
        session = self.session
        session.delay_timer.stop()  # a screen that was closing
        for _ in range(50):
            dialog = session.current_dialog
            if dialog is self.base:
                break
            for name in ("execEnd", "hide", "doClose"):
                try:
                    if name != "execEnd" or session.in_exec:
                        getattr(dialog, name)()
                except Exception:
                    pass
            session.in_exec = False
            if session.dialog_stack:
                session.current_dialog = session.dialog_stack.pop()[0]
            else:
                session.current_dialog = self.base
        del session.dialog_stack[:]
        for front in (session.summary, *session.summary_stack):
            if front is not None and front not in (self.front[0], *self.front[1]):
                try:
                    front.doClose()
                except Exception:
                    pass
        session.summary, session.summary_stack = self.front[0], list(self.front[1])
        if hasattr(session, "pendingCallbacks"):
            session.pendingCallbacks = []
        if not session.in_exec:
            session.execBegin(first=False)
        self.error = None
        self.state["taken"] += 1


def begin(session, work):
    with open(work + "/state") as file:
        state = json.load(file)
    home = sys.modules[HOME] = types.ModuleType(HOME)
    home.sweep = Sweep(session, work, state)
