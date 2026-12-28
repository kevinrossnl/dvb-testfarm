# SPDX-License-Identifier: GPL-2.0-or-later
"""Every screen described once: how a test calls it, what enigma2 calls it, how to open it.

`opens` runs inside enigma2, with `session` and `arguments`. See docs/screens.md.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Description:
    name: str
    shows: str | tuple[str, ...]  # the class in enigma2; more than one if it was renamed
    opens: str = ""
    when: str = ""  # an expression with `dialog`, if the class shows several screens

    @property
    def classes(self):
        return (self.shows,) if isinstance(self.shows, str) else tuple(self.shows)

    def __str__(self):
        return f"{self.name!r} ({' or '.join(self.classes)})"


# OpenPLi and OpenViX have no `findMenu`.
OPEN_MENU = """\
import Screens.Menu as module

if hasattr(module, "findMenu"):
    found = module.findMenu({key!r})
else:
    menus = module.mdom.getroot().iter("menu")
    found = next(menu for menu in menus if menu.get("key") == {key!r})
session.open(module.Menu, found)
"""
OPEN_TIMERS = """\
try:
    from Screens.Timers import RecordTimerOverview as Timers
except ImportError:  # OpenPLi and OpenViX
    from Screens.TimerEdit import TimerEditList as Timers
session.open(Timers)
"""
OPEN_LANGUAGES = """\
try:
    from Screens.LocaleSelection import LocaleSelection as Languages
except ImportError:  # OpenPLi and OpenViX
    from Screens.LanguageSelection import LanguageSelection as Languages
session.open(Languages)
"""
OPEN_SLEEP_TIMER = """\
try:
    from Screens.SleepTimer import SleepTimer
except ImportError:  # OpenPLi; OpenViX has no such screen
    from Screens.SleepTimerEdit import SleepTimerEdit as SleepTimer
session.open(SleepTimer)
"""


def menu(name, key):
    """Describe a menu, by its key in menu.xml."""
    return Description(
        name,
        shows=("Menu", "MenuHorizontal", "MainMenu"),  # the last one: OpenPLi and OpenViX
        when=f"dialog.menuID == {key!r}",
        opens=OPEN_MENU.format(key=key),
    )


def simple(name, module, shows):
    """Describe a screen that needs nothing but the session."""
    return Description(
        name, shows=shows, opens=f"from {module} import {shows}\nsession.open({shows})"
    )


DESCRIPTIONS = {
    description.name: description
    for description in (
        menu("main menu", "mainmenu"),
        menu("setup menu", "setup"),
        menu("information menu", "information"),
        # Holding the power key opens it too, and then it behaves a bit differently.
        menu("shutdown menu", "shutdown"),
        Description(
            "setup",
            shows="Setup",
            opens="from Screens.Setup import Setup\nsession.open(Setup, arguments['key'])",
        ),
        Description(
            "message",
            shows=("MessageBox", "MessageBoxSimple"),
            opens="from Screens.MessageBox import MessageBox\n"
            "session.open(MessageBox, arguments.get('text', 'A message'),"
            " MessageBox.TYPE_INFO)",
        ),
        Description(
            "text input",
            shows="VirtualKeyBoard",
            opens="from Screens.VirtualKeyBoard import VirtualKeyBoard\n"
            "session.open(VirtualKeyBoard, title=arguments.get('title', 'Text'),"
            " text=arguments.get('text', ''))",
        ),
        Description("timers", shows=("RecordTimerOverview", "TimerEditList"), opens=OPEN_TIMERS),
        Description("timer log", shows="TimerLog"),
        simple("plugins", "Screens.PluginBrowser", "PluginBrowser"),
        Description(
            "languages", shows=("LocaleSelection", "LanguageSelection"), opens=OPEN_LANGUAGES
        ),
        simple("recordings", "Screens.MovieSelection", "MovieSelection"),
        Description("sleep timer", shows=("SleepTimer", "SleepTimerEdit"), opens=OPEN_SLEEP_TIMER),
        Description("channels", shows=("ChannelSelection",)),
        Description("picture", shows=("InfoBar",)),
        Description("help", shows="HelpMenu"),
    )
}
