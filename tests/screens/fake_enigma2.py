# SPDX-License-Identifier: GPL-2.0-or-later
"""A place with a very small enigma2 in this process.

The part that normally runs inside enigma2 runs here for real, on screens that
only remember what they were told.
"""

import subprocess
import sys
import types
from pathlib import Path

from dvb_testfarm.places.base import Place, Result

KEYIDS = {f"KEY_{name}": number for number, name in enumerate("OK EXIT DOWN MUTE POWER 5".split())}
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108000000003a7e9b55"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


class Text:
    def __init__(self, text):
        self.text = text


class Menu(dict):
    """A screen with a list."""

    def __init__(self, session, title="A menu", lines=("one", "two", "three"), menu_id="first"):
        super().__init__(Title=Text(title), icon=Text("\ue912"), menu=self)
        self.session = session
        self.title, self.menuID = title, menu_id
        self.list = [(line, "\ue912", number) for number, line in enumerate(lines)]
        self.index = 0
        self.keys = []

    def getTitle(self):
        return self.title

    def getCurrent(self):
        return self.list[self.index]

    def getCurrentIndex(self):
        return self.index

    def key(self, name, flag):
        self.keys.append((name, flag))
        if flag != 1:
            return
        if name == "KEY_EXIT":
            self.session.close()
        elif name == "KEY_DOWN":
            self.index += 1
        elif name == "KEY_OK":
            self.session.open(Message, "Really?")
        elif name == "KEY_5":
            self.session.crash()


class Message(Menu):
    def __init__(self, session, text):
        super().__init__(session, title="Question", lines=())
        self["text"] = Text(text)


class Screen(dict):
    """What instantiateDialog gives: a window without keys."""

    instance = True

    def __init__(self, session, text, shown=True, desktop=None):
        super().__init__(text=Text(text))
        self.desktop = desktop or session.desktop
        self.shown = shown

    def getTitle(self):
        return ""


class Toast(Screen):
    pass


class Setting:
    """A setting that takes digits only, and at most four."""

    def __init__(self, value=""):
        self.value = value

    def getText(self):
        return self.value

    def ascii(self, letter):
        if letter.isdigit() and len(self.value) < 4:
            self.value += letter


class InfoBar(Menu):
    def __init__(self, session):
        super().__init__(session, title="Picture", lines=())


class ChannelSelection(Menu):
    pass


class Session:
    desktop = "the display"

    def __init__(self, logs):
        self.logs = logs
        self.stack = [Menu(self, "Start")]
        self.in_exec = True

    @property
    def current_dialog(self):
        return self.stack[-1] if self.stack else None

    def open(self, screen, *arguments):
        self.stack.append(screen(self, *arguments))

    def close(self):
        self.stack.pop()

    def crash(self):
        number = len(list(self.logs.glob("*.log")))
        (self.logs / f"{number}-enigma2-crash.log").write_text(CRASH_LOG)


CRASH_LOG = """\
OpenATV Enigma2 crash log

<   10.100> [Skin] Loading skin
<   10.200> Traceback (most recent call last):
<   10.201>   File "/usr/lib/enigma2/python/Screens/Menu.py", line 571, in keyNumberGlobal
<   10.202>     self.nothing()
<   10.203>     ^^^^^^^^^^^^
<   10.204> AttributeError: 'Menu' object has no attribute 'nothing'
<   10.205> [ePyObject] (PyObject_CallObject(...) failed)

dmesg
"""


def fake_modules(session):
    """Return the modules of enigma2 that inside.py imports."""
    enigma, keyids = types.ModuleType("enigma"), types.ModuleType("keyids")

    class ActionMap:
        @staticmethod
        def getInstance():
            return ActionMap

        @staticmethod
        def keyPressed(remote, number, flag):
            if number == 510:
                import enigma

                session.current_dialog.getCurrent()[1].ascii(chr(enigma.getPrevAsciiCode()))
                return
            name = next(name for name, key in KEYIDS.items() if key == number)
            session.current_dialog.key(name, flag)

    enigma.eActionMap, enigma.eLabel = ActionMap, type("eLabel", (), {})
    enigma.getPrevAsciiCode = lambda: 0
    keyids.KEYIDS = KEYIDS
    screen = types.ModuleType("Screens.Screen")
    screen.Screen = Screen
    return {
        "enigma": enigma,
        "keyids": keyids,
        "Screens": types.ModuleType("Screens"),
        "Screens.Screen": screen,
    }


class FakePlace(Place):
    """Commands run on this computer; the test gives it folders of its own."""

    receiver = False
    settings = {"logs": str}

    def __init__(self, device):
        super().__init__(device)
        self.crash_folders = (device.settings["logs"],)
        self.logs_folder = Path(device.settings["logs"])
        self.session = None
        self.pictures = 0

    def properties(self):
        return {"enigma2.python": True}

    def prepare(self, needs, test):
        self.session = Session(self.logs_folder)
        if not self.receiver:  # a new one for every test
            for log in self.logs_folder.iterdir():
                log.unlink()

    def health(self):
        return []

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    def release(self):
        pass

    def run(self, command, timeout=30):
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return Result(done.returncode, done.stdout, done.stderr)

    def read(self, path):
        return Path(path).read_bytes()

    def write(self, path, data):
        Path(path).write_bytes(data)

    def python(self, source, timeout=60):
        fake = fake_modules(self.session)
        old = {name: sys.modules.get(name) for name in fake}
        sys.modules.update(fake)
        try:
            names = {"session": self.session, "result": None}
            exec(compile(source, "<test>", "exec"), names)
            return names["result"]
        finally:
            for name, module in old.items():
                if module is None:
                    del sys.modules[name]
                else:
                    sys.modules[name] = module

    def picture(self):
        self.pictures += 1
        return PNG

    def stop_enigma2(self):
        self.session = Session(self.logs_folder)
        self.session.in_exec = False

    def start_enigma2(self):
        self.session.in_exec = True


class FakeReceiver(FakePlace):
    receiver = True
